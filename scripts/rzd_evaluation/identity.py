"""Automatic, explicitly non-independent speaker references from voice samples."""
import gc
from collections import defaultdict
from pathlib import Path

from scripts.rzd_evaluation.common import LOG, load_database, read_json, save_csv, save_json


def database_identifier(config, database):
    from source.services.speaker_identification_service import SpeakerIdentificationService, normalize
    class ReadOnlyIdentifier(SpeakerIdentificationService):
        def load_database(self):
            self.speaker_embeddings = {}
            for person in database["speakers"]:
                samples = [Path(sample["resolved_path"]) for sample in database["samples"]
                           if sample["speaker_id"] == person["id"] and sample["is_active"] and sample["exists"]]
                if samples:
                    value = self.embed_paths(str(person["id"]), samples)
                    self.speaker_embeddings[str(person["id"])] = person["full_name"], normalize(value.vector)
    return ReadOnlyIdentifier(config)


def make_identifier(config, database, cache_dir):
    """Use the production algorithm, but release its encoder before Ollama runs."""
    class Identifier:
        def identify(self, speech):
            copied = config.model_copy(deep=True)
            copied.cache_dir = cache_dir
            service = database_identifier(copied, database)
            try:
                segments, identities, embeddings = service.identify(speech)
                unknown = [item for item in identities if item.speaker_id is None]
                names = {item.speaker_label: ("Неизвестный спикер" if len(unknown) == 1
                                              else f"Неизвестный спикер {index}")
                         for index, item in enumerate(unknown, 1)}
                identities = [item.model_copy(update={"speaker_name": names[item.speaker_label]})
                              if item.speaker_label in names else item for item in identities]
                segments = [item.model_copy(update={"speaker_name": names[item.speaker_label]})
                            if item.speaker_label in names else item for item in segments]
                return segments, identities, embeddings
            finally:
                del service
                release_models()
    return Identifier()


def release_models():
    gc.collect()
    import torch
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def map_speakers(args, output, config):
    import numpy as np
    from scipy.cluster.hierarchy import fcluster, linkage
    from scipy.spatial.distance import pdist
    from source.services.speaker_identification_service import normalize

    report = read_json(output / "audit.json")
    if not report["ready_for_mapping"]:
        raise ValueError("Audit is not ready for mapping. See audit.json; unresolved paths require a corrected DB copy or --allow-renamed-samples.")
    # Re-read paths and fingerprints: never trust an old report after samples change.
    database = load_database(args.database, allow_renamed=args.allow_renamed_samples)
    for previous, current in zip(report["database"]["samples"], database["samples"]):
        if previous.get("sha256") != current.get("sha256"):
            raise ValueError("Voice samples changed after audit; run audit again")
    reference = read_json(output / "reference.local.json")
    groups = defaultdict(list)
    for row in reference:
        groups[row["local_speaker"]].append(row)
    combined = np.load(output / "_combined_mono16k.npy", mmap_mode="r", allow_pickle=False)
    service = database_identifier(config.speaker, database)
    mapping, vectors = [], {}
    try:
        service.load_database()
        if not service.speaker_embeddings:
            raise ValueError("No usable active voice samples in database")
        for number, (label, rows) in enumerate(sorted(groups.items()), 1):
            LOG.info("Speaker mapping %s/%s", number, len(groups))
            candidates = []
            for row in rows:
                # Exclude overlapping voices from the automatically built reference.
                overlap = any(other["local_speaker"] != label and min(row["end"], other["end"]) > max(row["start"], other["start"])
                              for other in reference)
                if not overlap and row["end"]-row["start"] >= args.min_clip_seconds:
                    candidates.append(row)
            candidates.sort(key=lambda row: row["end"]-row["start"], reverse=True)
            embeddings, weights, clip_results, budget = [], [], [], args.mapping_seconds
            for row in candidates:
                if budget < args.min_clip_seconds:
                    break
                length = min(budget, row["end"]-row["start"], config.speaker.chunk_seconds)
                audio = np.asarray(combined[round(row["start"]*16000):round((row["start"]+length)*16000)])
                vector = normalize(service.encoder(audio))
                scores = sorted(((sid, float(np.clip(np.dot(vector, ref), -1, 1)))
                                 for sid, (_, ref) in service.speaker_embeddings.items()), key=lambda pair: pair[1], reverse=True)
                clip_results.append({"row_id": row["row_id"], "start": row["start"], "end": row["start"]+length,
                                     "top_candidate": scores[0][0], "similarity": scores[0][1]})
                embeddings.append(vector)
                weights.append(length)
                budget -= length
            result = {"local_speaker": label, "source_folder": rows[0]["source_folder"], "source_file": rows[0]["source_file"],
                      "csv_speaker": rows[0]["speaker"], "usable_seconds": sum(weights), "clips": clip_results,
                      "status": "ambiguous", "speaker_id": None, "speaker_name": "Недостаточно данных", "pseudo_label": None}
            if embeddings:
                vector = normalize(np.average(embeddings, axis=0, weights=weights))
                vectors[label] = vector
                scores = sorted(((sid, float(np.clip(np.dot(vector, ref), -1, 1)))
                                 for sid, (_, ref) in service.speaker_embeddings.items()), key=lambda pair: pair[1], reverse=True)
                top, best = scores[0]
                margin = best-scores[1][1] if len(scores) > 1 else None
                agreement = sum(w for w, clip in zip(weights, clip_results) if clip["top_candidate"] == top) / sum(weights)
                result.update(scores=dict(scores), best_candidate=top, best_similarity=best, margin=margin, agreement=agreement)
                if sum(weights) >= args.min_mapping_seconds and agreement >= args.min_agreement:
                    if best >= config.speaker.speaker_similarity_threshold and (margin is None or margin >= args.min_margin):
                        result.update(status="known", speaker_id=top, speaker_name=service.speaker_embeddings[top][0], pseudo_label="db:"+top)
                    elif best < config.speaker.speaker_similarity_threshold:
                        result.update(status="unknown", speaker_name="Неизвестный спикер")
            mapping.append(result)
        unknowns = [row for row in mapping if row["status"] == "unknown"]
        if len(unknowns) > 1:
            array = np.stack([vectors[row["local_speaker"]] for row in unknowns])
            distances = np.clip(pdist(array, metric="cosine"), 0, 2)
            clusters = fcluster(linkage(distances, method="complete"), t=1-args.unknown_cluster_similarity, criterion="distance")
        else:
            clusters = [1] * len(unknowns)
        for row, cluster in zip(unknowns, clusters):
            row.update(pseudo_label=f"unknown:{int(cluster)}", speaker_name=f"Неизвестный спикер {int(cluster)}")
        save_json(output / "speaker_mapping.json", {
            "reference_type": "automatic_pseudo_reference_not_independent_ground_truth",
            "same_embedding_model_as_system": True,
            "threshold": config.speaker.speaker_similarity_threshold,
            "margin": args.min_margin, "min_agreement": args.min_agreement,
            "unknown_cluster_similarity": args.unknown_cluster_similarity,
            "unknown_cluster_count": len(set(int(c) for c in clusters)),
            "expected_unknown_count_is_not_enforced": True,
            "mapping": mapping, "embedding_revision": getattr(service.encoder, "resolved_revision", None),
        })
        save_csv(output / "speaker_mapping.csv", mapping)
        index = {row["local_speaker"]: row for row in mapping}
        save_json(output / "reference.automatic.json", [
            {**row, "automatic_identity": {key: index[row["local_speaker"]][key] for key in
                                          ("status", "speaker_id", "speaker_name", "pseudo_label")}}
            for row in reference
        ])
        # Persist every vector and pair score for diagnosis, without modifying SQLite.
        save_json(output / "speaker_vectors.json", {"model": config.speaker.model_id,
                  "revision": getattr(service.encoder, "resolved_revision", None),
                  "local_speakers": {key: vector.tolist() for key, vector in vectors.items()},
                  "database": {sid: {"name": name, "vector": vector.tolist()}
                               for sid, (name, vector) in service.speaker_embeddings.items()}})
        return mapping
    finally:
        del service
        release_models()
