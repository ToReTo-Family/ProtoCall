"""Server-side metrics with explicit scoring regions and reference provenance."""
from collections import Counter
from itertools import pairwise

from scripts.rzd_evaluation.audit import interval_union
from scripts.rzd_evaluation.common import normalized_text, read_json, save_csv, save_json


def word_errors(reference, hypothesis):
    """Exact Levenshtein counts; ties prefer substitution, then deletion/insertion."""
    previous = [(j, 0, 0, j) for j in range(len(hypothesis)+1)]
    for i, expected in enumerate(reference, 1):
        current = [(i, 0, i, 0)]
        for j, actual in enumerate(hypothesis, 1):
            if expected == actual:
                current.append(previous[j-1])
                continue
            cost, substitutions, deletions, insertions = previous[j-1]
            substitution = (cost+1, substitutions+1, deletions, insertions)
            cost, substitutions, deletions, insertions = previous[j]
            deletion = (cost+1, substitutions, deletions+1, insertions)
            cost, substitutions, deletions, insertions = current[j-1]
            insertion = (cost+1, substitutions, deletions, insertions+1)
            current.append(min((substitution, deletion, insertion), key=lambda value: value[0]))
        previous = current
    total, substitutions, deletions, insertions = previous[-1]
    return {"reference_words": len(reference), "hypothesis_words": len(hypothesis), "errors": total,
            "substitutions": substitutions, "deletions": deletions, "insertions": insertions,
            "wer": total/len(reference) if reference else None}


def character_distance(reference, hypothesis):
    """Exact bit-vector Levenshtein distance, linear in hypothesis length in Python."""
    if not reference:
        return len(hypothesis)
    masks = {}
    for index, character in enumerate(reference):
        masks[character] = masks.get(character, 0) | (1 << index)
    positive, negative, score = ~0, 0, len(reference)
    last = 1 << (len(reference)-1)
    for character in hypothesis:
        equal = masks.get(character, 0)
        vertical = equal | negative
        horizontal = (((equal & positive) + positive) ^ positive) | equal
        plus = negative | ~(horizontal | positive)
        minus = positive & horizontal
        if plus & last:
            score += 1
        elif minus & last:
            score -= 1
        plus = (plus << 1) | 1
        minus <<= 1
        positive = minus | ~(vertical | plus)
        negative = plus & vertical
    return score


def text_metrics(reference, hypothesis, normalize=True):
    reference = normalized_text(reference) if normalize else " ".join(reference.split())
    hypothesis = normalized_text(hypothesis) if normalize else " ".join(hypothesis.split())
    result = word_errors(reference.split(), hypothesis.split())
    distance = character_distance(reference, hypothesis)
    return {**result, "reference_characters": len(reference), "character_errors": distance,
            "cer": distance/len(reference) if reference else None}


def clip_turns(turns, regions):
    return [{**turn, "start": max(turn["start"], start), "end": min(turn["end"], end)}
            for turn in turns for start, end in regions if min(turn["end"], end) > max(turn["start"], start)]


def subtract_regions(regions, excluded):
    output = []
    for left, right in regions:
        for start, end in interval_union(excluded):
            if end <= left or start >= right:
                continue
            if start > left:
                output.append([left, start])
            left = max(left, end)
            if left >= right:
                break
        if left < right:
            output.append([left, right])
    return output


def diarization_metrics(reference, hypothesis, regions, collar=0):
    """DER with optimal label permutation, JER, and speech detection metrics."""
    import numpy as np
    from scipy.optimize import linear_sum_assignment
    if collar:
        excluded = [(point-collar, point+collar) for turn in reference for point in (turn["start"], turn["end"])]
        regions = subtract_regions(regions, excluded)
    reference, hypothesis = clip_turns(reference, regions), clip_turns(hypothesis, regions)
    ref_names = sorted({turn["label"] for turn in reference})
    hyp_names = sorted({turn["label"] for turn in hypothesis})
    ri, hi = {name: i for i, name in enumerate(ref_names)}, {name: i for i, name in enumerate(hyp_names)}
    matrix = np.zeros((len(ref_names), len(hyp_names)))
    ref_duration, hyp_duration = np.zeros(len(ref_names)), np.zeros(len(hyp_names))
    events = {}
    for kind, turns in (("ref", reference), ("hyp", hypothesis)):
        for turn in turns:
            events.setdefault(turn["start"], []).append((kind, turn["label"], 1))
            events.setdefault(turn["end"], []).append((kind, turn["label"], -1))
    refs, hyps, spans = Counter(), Counter(), []
    for left, right in pairwise(sorted(events)):
        for kind, label, delta in events[left]:
            state = refs if kind == "ref" else hyps
            state[label] += delta
            if not state[label]:
                del state[label]
        ref_set, hyp_set, duration = set(refs), set(hyps), right-left
        spans.append((duration, ref_set, hyp_set))
        for label in ref_set:
            ref_duration[ri[label]] += duration
        for label in hyp_set:
            hyp_duration[hi[label]] += duration
        for expected in ref_set:
            for actual in hyp_set:
                matrix[ri[expected], hi[actual]] += duration
    rows, cols = linear_sum_assignment(-matrix)
    mapping = {hyp_names[c]: ref_names[r] for r, c in zip(rows, cols)}
    missed = false_alarm = confusion = total = tp = fp = fn = overlap = 0.0
    for duration, expected, actual in spans:
        correct = len(expected & {mapping[label] for label in actual if label in mapping})
        total += duration*len(expected)
        missed += duration*max(0, len(expected)-len(actual))
        false_alarm += duration*max(0, len(actual)-len(expected))
        confusion += duration*(min(len(expected), len(actual))-correct)
        tp += duration if expected and actual else 0
        fp += duration if actual and not expected else 0
        fn += duration if expected and not actual else 0
        overlap += duration if len(expected) > 1 else 0
    union = ref_duration[:, None] + hyp_duration[None, :] - matrix
    iou = np.divide(matrix, union, out=np.zeros_like(matrix), where=union > 0)
    jr, jc = linear_sum_assignment(-iou)
    jer = (len(ref_names)-float(iou[jr, jc].sum()))/len(ref_names) if ref_names else None
    return {"der": (missed+false_alarm+confusion)/total if total else None, "jer": jer,
            "missed_seconds": missed, "false_alarm_seconds": false_alarm, "confusion_seconds": confusion,
            "reference_speaker_seconds": total, "reference_speakers": len(ref_names), "hypothesis_speakers": len(hyp_names),
            "speech_true_positive_seconds": tp, "speech_false_positive_seconds": fp, "speech_false_negative_seconds": fn,
            "speech_precision": tp/(tp+fp) if tp+fp else None, "speech_recall": tp/(tp+fn) if tp+fn else None,
            "speech_f1": 2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None, "reference_overlap_seconds": overlap,
            "collar_seconds": collar, "overlap_included": True, "speaker_mapping": mapping,
            "scoring_seconds": sum(end-start for start, end in regions)}


def transcript_turns(value):
    return [{"start": row["start_time"], "end": row["end_time"], "label": row["speaker_label"],
             "speaker_id": str(row["speaker_id"]) if row.get("speaker_id") is not None else None,
             "text": row["text"]} for row in value.get("segments", [])]


def timed_words(value, *, asr=False):
    output, estimated = [], 0
    for row in value.get("segments", []):
        words = row.get("words", [])
        text = row["text"].split()
        if words and len(words) == len(text) and [word["word"].strip() for word in words] == text:
            output.extend({"time": (word["start"]+word["end"])/2, "text": word["word"].strip()} for word in words)
        else:
            start, end = (row["start"], row["end"]) if asr else (row["start_time"], row["end_time"])
            output.extend({"time": start+(end-start)*(i+.5)/len(text), "text": word} for i, word in enumerate(text))
            estimated += len(text)
    return output, estimated


def identification_metrics(reference, hypothesis):
    """Dominant-overlap classification per reference turn, not cluster-ID matching."""
    rows = []
    for turn in reference:
        identity = turn["automatic_identity"]
        if identity["status"] == "ambiguous":
            continue
        expected = identity["speaker_id"] if identity["status"] == "known" else "__unknown__"
        votes = Counter()
        coverage = []
        for pred in hypothesis:
            left, right = max(turn["start"], pred["start"]), min(turn["end"], pred["end"])
            if left < right:
                votes[pred.get("speaker_id") or "__unknown__"] += right-left
                coverage.append([left, right])
        predicted = votes.most_common(1)[0][0] if votes else "__no_prediction__"
        rows.append({"row_id": turn["row_id"], "expected": expected, "predicted": predicted,
                     "seconds": turn["end"]-turn["start"], "correct": expected == predicted,
                     "covered_fraction": sum(b-a for a, b in interval_union(coverage))/(turn["end"]-turn["start"])})
    known = [row for row in rows if row["expected"] != "__unknown__"]
    unknown = [row for row in rows if row["expected"] == "__unknown__"]
    confusion = Counter((row["expected"], row["predicted"]) for row in rows)
    classes = sorted({row["expected"] for row in rows})
    f1s = []
    for label in classes:
        tp = confusion[(label, label)]
        fp = sum(count for (expected, actual), count in confusion.items() if actual == label and expected != label)
        fn = sum(count for (expected, actual), count in confusion.items() if expected == label and actual != label)
        f1s.append(2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else 0)
    seconds = sum(row["seconds"] for row in rows)
    return {"reference_type": "automatic_pseudo_reference_not_independent_ground_truth",
            "unit": "one_reference_turn; dominant_predicted_identity_by_temporal_overlap",
            "scored_turns": len(rows), "excluded_ambiguous_turns": len(reference)-len(rows),
            "accuracy": sum(row["correct"] for row in rows)/len(rows) if rows else None,
            "duration_weighted_turn_accuracy": sum(row["seconds"] for row in rows if row["correct"])/seconds if seconds else None,
            "macro_f1": sum(f1s)/len(f1s) if f1s else None,
            "known_turns": len(known), "unknown_turns": len(unknown),
            "unknown_false_accept_rate": sum(row["predicted"] not in {"__unknown__", "__no_prediction__"} for row in unknown)/len(unknown) if unknown else None,
            "unknown_recall": sum(row["correct"] for row in unknown)/len(unknown) if unknown else None,
            "known_false_reject_rate": sum(row["predicted"] == "__unknown__" for row in known)/len(known) if known else None,
            "known_wrong_identity_rate": sum(row["predicted"] not in {row["expected"], "__unknown__", "__no_prediction__"} for row in known)/len(known) if known else None,
            "missing_prediction_turns": sum(row["predicted"] == "__no_prediction__" for row in rows),
            "confusion_matrix": [{"expected": key[0], "predicted": key[1], "count": count} for key, count in sorted(confusion.items())],
            "turns": rows}


def evaluate_run(output, run, name):
    audit = read_json(output / "audit.json")
    reference = read_json(output / "reference.automatic.json")
    manifest = read_json(run / "manifest.json")
    report = {"run": name, "status": manifest["status"], "stages": manifest.get("stages", {}),
              "reference_provenance": {"text": "provided_csv; waveform_verified_timestamps", "local_speakers": "provided_csv_scoped_to_source_file",
                                       "identity": "automatic_pseudo_reference_not_independent_ground_truth"},
              "performance": {"audio_seconds": audit["audio"]["seconds"], "total_seconds": manifest.get("total_seconds"),
                              "real_time_factor": manifest.get("total_seconds", 0)/audit["audio"]["seconds"],
                              "stages": {key: {**value, "rtf": value.get("seconds", 0)/audit["audio"]["seconds"]}
                                         for key, value in manifest.get("stages", {}).items()}},
              "reference_quality": {key: audit[key] for key in ("verified_rows", "excluded_rows", "verified_audio_seconds", "annotation_speech_seconds")}}
    variants = {}
    if (run / "asr.json").is_file():
        variants["asr"] = timed_words(read_json(run / "asr.json"), asr=True)
    for key, filename in (("before", "transcript_before_refinement.json"), ("after", "transcript.json")):
        if (run / filename).is_file():
            variants[key] = timed_words(read_json(run / filename))
    grouped = {}
    for row in reference:
        grouped.setdefault((row["source_folder"], row["source_file"]), []).append(row)
    source_lookup = {(row["source_folder"], row["source_file"]): row for row in audit["sources"] if row["status"] == "verified"}
    per_dialogue = []
    for variant, (words, estimated) in variants.items():
        totals = {normal: Counter() for normal in ("raw", "normalized")}
        for key, rows in grouped.items():
            region = source_lookup[key]["alignment"]
            expected = " ".join(row["text"] for row in rows)
            actual = " ".join(word["text"] for word in words if region["start"] <= word["time"] < region["end"])
            for normal in totals:
                scores = text_metrics(expected, actual, normal == "normalized")
                per_dialogue.append({"variant": variant, "normalization": normal, "source_folder": key[0], "source_file": key[1], **scores})
                totals[normal].update({k: v for k, v in scores.items() if isinstance(v, int)})
        report.setdefault("asr", {})[variant] = {normal: {**dict(values),
            "wer": values["errors"]/values["reference_words"] if values["reference_words"] else None,
            "cer": values["character_errors"]/values["reference_characters"] if values["reference_characters"] else None,
            "aggregation": "micro_sum_of_edit_counts_per_verified_source_file"} for normal, values in totals.items()}
        report["asr"][variant]["estimated_word_times"] = estimated
    save_csv(run / "metrics.by_dialogue.csv", per_dialogue)
    local_scores = []
    hypotheses = {}
    if (run / "diarization.json").is_file():
        hypotheses["acoustic"] = [{"start": row["start"], "end": row["end"], "label": row["speaker_label"]}
                                  for row in read_json(run / "diarization.json")["turns"]]
    for variant, filename in (("before", "transcript_before_refinement.json"), ("after", "transcript.json")):
        if (run / filename).is_file():
            hypotheses[variant] = transcript_turns(read_json(run / filename))
    for variant, turns in hypotheses.items():
        for key, rows in grouped.items():
            region = source_lookup[key]["alignment"]
            refs = [{**row, "label": row["local_speaker"]} for row in rows]
            for collar in (0, .25):
                score = diarization_metrics(refs, turns, [[region["start"], region["end"]]], collar)
                local_scores.append({"variant": variant, "source_folder": key[0], "source_file": key[1], **score})
    report["local_diarization"] = {}
    for variant in hypotheses:
        report["local_diarization"][variant] = {}
        for collar in (0, .25):
            scores = [row for row in local_scores if row["variant"] == variant and row["collar_seconds"] == collar]
            totals = {key: sum(row[key] for row in scores) for key in
                      ("missed_seconds", "false_alarm_seconds", "confusion_seconds", "reference_speaker_seconds",
                       "speech_true_positive_seconds", "speech_false_positive_seconds", "speech_false_negative_seconds")}
            speaker_seconds = totals["reference_speaker_seconds"]
            tp, fp, fn = (totals[key] for key in ("speech_true_positive_seconds", "speech_false_positive_seconds", "speech_false_negative_seconds"))
            report["local_diarization"][variant][str(collar)] = {**totals,
                "der": sum(totals[k] for k in ("missed_seconds", "false_alarm_seconds", "confusion_seconds"))/speaker_seconds if speaker_seconds else None,
                "macro_jer": sum(row["jer"] for row in scores if row["jer"] is not None)/sum(row["jer"] is not None for row in scores) if any(row["jer"] is not None for row in scores) else None,
                "speech_precision": tp/(tp+fp) if tp+fp else None, "speech_recall": tp/(tp+fn) if tp+fn else None,
                "speech_f1": 2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None,
                "global_speaker_consistency_is_not_measured": True}
    save_csv(run / "metrics.diarization_by_dialogue.csv", local_scores)
    confident = [row for row in reference if row["automatic_identity"]["pseudo_label"] is not None]
    # Whole files are excluded if any identity is ambiguous: unknown regions are not silence.
    allowed_sources = {key for key, rows in grouped.items() if all(row["automatic_identity"]["pseudo_label"] is not None for row in rows)}
    proxy_regions = [[row["alignment"]["start"], row["alignment"]["end"]] for key, row in source_lookup.items() if key in allowed_sources]
    confident = [row for row in confident if (row["source_folder"], row["source_file"]) in allowed_sources]
    refs = [{**row, "label": row["automatic_identity"]["pseudo_label"]} for row in confident]
    report["global_pseudo_diarization"] = {variant: diarization_metrics(refs, turns, proxy_regions)
                                            for variant, turns in hypotheses.items()}
    report["global_pseudo_diarization_scoring_seconds"] = sum(b-a for a, b in interval_union(proxy_regions))
    for variant in ("before", "after"):
        if variant in hypotheses:
            score = identification_metrics(reference, hypotheses[variant])
            rows = score.pop("turns")
            save_csv(run / f"metrics.identification_{variant}.csv", rows)
            report.setdefault("pseudo_identification", {})[variant] = score
    if (run / "summary.json").is_file():
        summary = read_json(run / "summary.json")
        source_text = " ".join(row["text"] for row in read_json(run / "transcript.json")["segments"])
        evidence = list(summary["decision_evidence"]) + [row["evidence"] for row in summary["action_items"]]
        tasks = summary["action_items"]
        citations = [{"quote": quote, "found_in_transcript": normalized_text(quote) in normalized_text(source_text)} for quote in evidence]
        save_csv(run / "metrics.evidence.csv", citations)
        report["protocol"] = {"schema_valid": True, "decisions": len(summary["key_decisions"]), "tasks": len(tasks),
            "participants": len(summary["participants"]), "topics": len(summary["discussed_topics"]),
            "tasks_with_responsible": sum(bool(row["responsible"]) for row in tasks),
            "tasks_with_deadline": sum(bool(row["deadline"]) for row in tasks),
            "evidence_count": len(citations), "evidence_found_fraction": sum(row["found_in_transcript"] for row in citations)/len(citations) if citations else None,
            "summary_word_count": len(summary["summary_text"].split()),
            "summary_compression_ratio": len(summary["summary_text"].split())/len(source_text.split()) if source_text.split() else None,
            "semantic_precision": None, "semantic_recall": None,
            "reason": "No reviewed protocol/fact reference. Citation presence does not prove correctness or completeness."}
    save_json(run / "metrics.json", report)
    return report
