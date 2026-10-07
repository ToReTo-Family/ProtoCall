"""EmbeddingGemma audio vectors matched to the existing SpeakerRepository."""

import hashlib
import json
from pathlib import Path

import numpy as np

import config as paths
from source.models.ml_models import SpeakerIdentity, VoiceEmbedding
from source.models.protocall_models import IdentifiedSegment
from source.services.audio_service import audio_chunks


def normalize(vector):
    vector = np.asarray(vector, dtype=np.float64).reshape(-1)
    if not np.isfinite(vector).all() or np.linalg.norm(vector) == 0:
        raise ValueError("Invalid voice embedding")
    return vector / np.linalg.norm(vector)


class EmbeddingGemmaEncoder:
    def __init__(self, config):
        self.config = config
        self.model = None
        self.resolved_revision = None

    def __call__(self, samples):
        if self.model is None:
            import torch
            from huggingface_hub import snapshot_download
            from sentence_transformers import SentenceTransformer

            snapshot = snapshot_download(
                self.config.model_id, revision=self.config.revision
            )
            self.resolved_revision = Path(snapshot).name
            dtype = (
                torch.bfloat16
                if self.config.device.startswith("cuda")
                and torch.cuda.is_bf16_supported()
                else torch.float32
            )
            self.model = SentenceTransformer(
                snapshot,
                device=self.config.device,
                model_kwargs={"torch_dtype": dtype},
                config_kwargs={"vision_config": None},
            )
        return self.model.encode(
            {"audio": samples}, normalize_embeddings=True, convert_to_numpy=True
        )


class SpeakerIdentificationService:
    def __init__(self, config, repository=None, encoder=None):
        self.config = config
        self.repository = repository
        self.encoder = encoder or EmbeddingGemmaEncoder(config)
        self.speaker_embeddings = {}

    def embed_paths(self, label: str, files: list[Path]) -> VoiceEmbedding:
        vectors, weights = [], []
        for path in files:
            for samples in audio_chunks(path, self.config.chunk_seconds):
                vectors.append(normalize(self.encoder(samples)))
                weights.append(len(samples))
        if not vectors:
            raise ValueError(f"No audio for {label}")
        return VoiceEmbedding(
            speaker_label=label,
            model_id=self.config.model_id,
            revision=getattr(self.encoder, "resolved_revision", self.config.revision),
            vector=normalize(np.average(vectors, axis=0, weights=weights)).tolist(),
        )

    def load_database(self):
        if self.repository is None:
            raise ValueError("SpeakerRepository required")
        self.speaker_embeddings = {}
        self.config.cache_dir.mkdir(parents=True, exist_ok=True)
        for speaker in self.repository.get_all_speakers():
            samples = self.repository.get_speaker_samples(
                speaker["id"], active_only=True
            )
            if not samples:
                continue
            files = [(paths.SPIKER_DB_DIR / s["file_path"]).resolve() for s in samples]
            for file in files:
                if not file.is_relative_to(paths.SPIKER_DB_DIR.resolve()):
                    raise ValueError("Voice sample outside voice database")
            digest = hashlib.sha256(
                json.dumps(
                    {
                        "model": self.config.model_id,
                        "revision": self.config.revision,
                        "chunk": self.config.chunk_seconds,
                        "preprocessing": "mono16k-weighted-v1",
                    },
                    sort_keys=True,
                ).encode()
            )
            for file in files:
                with file.open("rb") as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(block)
            cache = self.config.cache_dir / f"{speaker['id']}_{digest.hexdigest()}.json"
            if self.config.revision and cache.exists():
                embedding = VoiceEmbedding.model_validate_json(
                    cache.read_text(encoding="utf-8")
                )
            else:
                embedding = self.embed_paths(str(speaker["id"]), files)
                cache.write_text(embedding.model_dump_json(indent=2), encoding="utf-8")
            self.speaker_embeddings[str(speaker["id"])] = (
                speaker["full_name"],
                normalize(embedding.vector),
            )

    def match(self, embedding: VoiceEmbedding, unknown_number: int) -> SpeakerIdentity:
        vector = normalize(embedding.vector)
        best_id, score = None, -1.0
        for speaker_id, (_, reference) in self.speaker_embeddings.items():
            if reference.shape != vector.shape:
                raise ValueError("Incompatible embedding dimensions")
            similarity = float(np.clip(np.dot(vector, reference), -1, 1))
            if best_id is None or similarity > score:
                best_id, score = speaker_id, similarity
        known = (
            best_id is not None and score >= self.config.speaker_similarity_threshold
        )
        return SpeakerIdentity(
            speaker_label=embedding.speaker_label,
            speaker_id=best_id if known else None,
            speaker_name=self.speaker_embeddings[best_id][0]
            if known
            else f"Неизвестный спикер {unknown_number}",
            similarity=score,
        )

    def identify(self, speech):
        self.load_database()
        identities, embeddings = [], []
        unknown_number = 1
        for label in dict.fromkeys(s.speaker_label for s in speech.segments):
            embedding = self.embed_paths(
                label,
                [s.audio_path for s in speech.segments if s.speaker_label == label],
            )
            identity = self.match(embedding, unknown_number)
            if identity.speaker_id is None:
                unknown_number += 1
            identities.append(identity)
            embeddings.append(embedding)
        mapping = {i.speaker_label: i for i in identities}
        segments = [
            IdentifiedSegment(
                start_time=s.start,
                end_time=s.end,
                text=s.text,
                speaker_label=s.speaker_label,
                speaker_name=mapping[s.speaker_label].speaker_name,
                speaker_id=mapping[s.speaker_label].speaker_id,
                words=s.words,
                timing_source=s.timing_source,
                confidence=mapping[s.speaker_label].similarity,
            )
            for s in speech.segments
        ]
        return segments, identities, embeddings
