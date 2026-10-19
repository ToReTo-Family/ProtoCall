"""Verify CSV provenance and locate source audio in combined.wav by waveform."""
import csv
from collections import OrderedDict
from pathlib import Path

from scripts.rzd_evaluation.common import (
    LOG, child, load_database, read_audio, save_csv, save_json, sha256, speaker_key, wave_info,
)


def interval_union(intervals):
    merged = []
    for start, end in sorted(intervals):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(end, merged[-1][1])
        else:
            merged.append([start, end])
    return merged


def source_turns(path):
    """Original annotation exports have nine columns and no header."""
    turns = []
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        for index, row in enumerate(csv.reader(stream), 1):
            if len(row) < 9 or not speaker_key(row[0]).startswith("спикер"):
                continue
            try:
                start, end = float(row[3]), float(row[5])
            except ValueError:
                continue
            turns.append({"speaker": row[0], "start": start, "end": end, "text": ",".join(row[8:]).strip(), "line": index})
    return turns


def match_rows(rows, originals):
    """Match exact text/label, then use relative times to resolve repeated phrases."""
    candidates = []
    for row in rows:
        matches = [i for i, ref in enumerate(originals)
                   if speaker_key(ref["speaker"]) == speaker_key(row["speaker"])
                   and ref["text"].strip() == row["text"].strip()]
        candidates.append(matches)
    anchors = [float(row["start_sec"]) - originals[indices[0]]["start"]
               for row, indices in zip(rows, candidates) if len(indices) == 1]
    if not anchors:
        return [], "no_unique_text_anchor"
    import numpy as np
    offset = float(np.median(anchors))
    result, used = [], set()
    for row, indices in zip(rows, candidates):
        matches = [i for i in indices if i not in used
                   and abs(float(row["start_sec"]) - originals[i]["start"] - offset) < 0.03
                   and abs(float(row["end_sec"]) - originals[i]["end"] - offset) < 0.03]
        if len(matches) != 1:
            return [], "ambiguous_or_inconsistent_source_transcript"
        used.add(matches[0])
        result.append((row, originals[matches[0]]))
    if len(used) != len(originals):
        return [], "combined_csv_omits_source_speaker_turns"
    return result, None


def locate_source(combined, source, *, earliest, expected, min_correlation):
    """Coarse FFT search at 1kHz, then sample-accurate verification at 16kHz.

    Only a high-correlation, unambiguous waveform match authorizes new timestamps.
    Speaker embeddings are deliberately not used to validate the audio timeline.
    """
    import numpy as np
    from scipy.signal import correlate, find_peaks, resample_poly
    rate = 16000
    if len(source) > len(combined):
        return {"verified": False, "reason": "source_longer_than_combined"}
    # Select an energetic window; silence cannot prove correspondence.
    length = min(len(source), 4 * rate)
    positions = list(range(0, max(1, len(source) - length + 1), rate))
    positions.append(len(source) - length)
    local = max(positions, key=lambda i: float(np.dot(source[i:i+length], source[i:i+length])))
    probe = source[local:local+length].astype("float64")
    probe -= probe.mean()
    if float(np.dot(probe, probe)) < 1e-8:
        return {"verified": False, "reason": "silent_source"}

    def score_at(position):
        position = round(position)
        if position < earliest * rate - 32 or position < 0 or position + len(source) > len(combined):
            return -1.0
        actual = combined[position+local:position+local+length].astype("float64")
        actual -= actual.mean()
        return float(np.dot(actual, probe) / max(np.linalg.norm(actual) * np.linalg.norm(probe), 1e-12))

    # Exact CSV-predicted position is an independent, unique anchor if verified.
    expected_sample = round(expected * rate)
    expected_score = score_at(expected_sample)
    if expected_score >= min_correlation:
        start = expected_sample
        method, alternative_count = "csv_position_verified_by_waveform", 0
    else:
        low = max(0, int(earliest * rate) - rate // 50)
        coarse = resample_poly(combined[low:], 1, 16).astype("float64")
        small = resample_poly(probe, 1, 16)
        small -= small.mean()
        if len(coarse) < len(small):
            return {"verified": False, "reason": "no_remaining_audio"}
        dots = correlate(coarse, small, mode="valid", method="fft")
        sums = np.r_[0.0, np.cumsum(coarse)]
        squares = np.r_[0.0, np.cumsum(coarse ** 2)]
        n = len(small)
        energy = squares[n:] - squares[:-n] - (sums[n:] - sums[:-n]) ** 2 / n
        scores = dots / np.sqrt(np.maximum(energy * np.dot(small, small), 1e-20))
        peaks, _ = find_peaks(scores, distance=50)
        peaks = np.unique(np.r_[peaks, np.argmax(scores)])
        peaks = sorted(peaks, key=lambda i: scores[i], reverse=True)[:12]
        hits = []
        for peak in peaks:
            center = low + int(peak) * 16 - local
            choices = [(score_at(center+delta), center+delta) for delta in range(-40, 41)]
            score, position = max(choices)
            if score >= min_correlation and not any(abs(position - p) < rate // 20 for _, p in hits):
                hits.append((score, position))
        if len(hits) != 1:
            return {"verified": False, "reason": "ambiguous_waveform" if hits else "waveform_mismatch",
                    "candidate_count": len(hits), "expected_correlation": expected_score}
        _, start = hits[0]
        method, alternative_count = "fft_search_then_sample_verification", len(hits)-1
    # Check across the entire source, not just a repeated short phrase.
    actual = combined[start:start+len(source)].astype("float64")
    ref = source.astype("float64")
    actual -= actual.mean()
    ref -= ref.mean()
    full_score = float(np.dot(actual, ref) / max(np.linalg.norm(actual) * np.linalg.norm(ref), 1e-12))
    return {"verified": full_score >= min_correlation, "start": start/rate,
            "end": (start+len(source))/rate, "full_correlation": full_score,
            "method": method, "alternative_count": alternative_count,
            "reason": None if full_score >= min_correlation else "full_source_waveform_mismatch"}


def audit(args, output):
    import math
    import numpy as np
    output.mkdir(parents=True, exist_ok=True)
    with args.csv.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"speaker", "start_sec", "end_sec", "text", "source_file", "source_folder"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError("combined.csv must contain: " + ", ".join(sorted(required)))
        rows = [dict(row, row_id=i) for i, row in enumerate(reader, 2)]
    combined = read_audio(args.audio)
    audio_duration = len(combined)/16000
    groups, issues = OrderedDict(), []
    for row in rows:
        try:
            start, end = float(row["start_sec"]), float(row["end_sec"])
            if not math.isfinite(start+end) or not 0 <= start < end <= audio_duration + .03 or not row["text"].strip():
                raise ValueError("Invalid time or empty text")
            groups.setdefault((row["source_folder"], row["source_file"]), []).append(row)
        except (ValueError, TypeError):
            issues.append({"row_id": row["row_id"], "reason": "invalid_csv_row"})
    sources, reference, uem, cursor = [], [], [], 0.0
    for index, ((folder, name), group) in enumerate(groups.items()):
        LOG.info("Audit source %s/%s: %s / %s", index+1, len(groups), folder, name)
        record = {"source_folder": folder, "source_file": name, "rows": len(group)}
        try:
            source = child(args.sources, folder, "audio", name)
            original_csv = child(args.sources, folder, "transcripts", Path(name).with_suffix(".csv").name)
            paired, error = match_rows(group, source_turns(original_csv))
            if error:
                raise ValueError(error)
            source_audio = read_audio(source)
            expected = float(paired[0][0]["start_sec"]) - paired[0][1]["start"]
            alignment = locate_source(combined, source_audio, earliest=cursor, expected=expected,
                                      min_correlation=args.min_correlation)
            record.update(path=str(source), sha256=sha256(source), alignment=alignment)
            if not alignment["verified"]:
                raise ValueError(alignment["reason"])
            offset = alignment["start"]
            record["timeline_shift_seconds"] = offset - expected
            for row, original in paired:
                start, end = offset+original["start"], offset+original["end"]
                if not 0 <= original["start"] < original["end"] <= len(source_audio)/16000 + .03:
                    raise ValueError("Source annotation outside audio")
                reference.append({"row_id": row["row_id"], "start": start, "end": min(end, alignment["end"]),
                                  "original_start": float(row["start_sec"]), "original_end": float(row["end_sec"]),
                                  "text": row["text"], "speaker": row["speaker"], "source_file": name, "source_folder": folder,
                                  "local_speaker": f"{folder}/{name}/{speaker_key(row['speaker'])}"})
            uem.append([alignment["start"], alignment["end"]])
            cursor = alignment["end"]
            record["status"] = "verified"
        except (OSError, ValueError, KeyError) as exc:
            record.update(status="excluded", error=str(exc))
            # Do not retain a partially validated source.
            reference = [r for r in reference if (r["source_folder"], r["source_file"]) != (folder, name)]
            issues.append({"source_folder": folder, "source_file": name, "reason": str(exc)})
        sources.append(record)
    database = load_database(args.database, allow_renamed=args.allow_renamed_samples)
    if any(s["is_active"] and not s["exists"] for s in database["samples"]):
        issues.append({"reason": "missing_active_voice_samples", "action": "Supply corrected database copy or --allow-renamed-samples for a unique numbered filename candidate"})
    for sample in database["samples"]:
        if sample["exists"]:
            sample["duration_difference_seconds"] = sample["audio"]["seconds"] - sample["duration_sec"]
    intervals = interval_union(uem)
    report = {"schema_version": 1, "audio": {"path": str(args.audio), "sha256": sha256(args.audio), **wave_info(args.audio)},
              "csv": {"path": str(args.csv), "sha256": sha256(args.csv), "rows": len(rows)},
              "sources": sources, "database": database, "issues": issues, "evaluation_regions": intervals,
              "verified_source_count": sum(s["status"] == "verified" for s in sources),
              "verified_rows": len(reference), "excluded_rows": len(rows)-len(reference),
              "verified_audio_seconds": sum(b-a for a, b in intervals),
              "annotation_speech_seconds": sum(b-a for a, b in interval_union((r["start"], r["end"]) for r in reference)),
              "timeline_shifted_sources": sum(abs(s.get("timeline_shift_seconds", 0)) > .03 for s in sources),
              "template": {"path": str(args.template), "exists": args.template.is_file()},
              "reference_status": "manual_text_and_local_labels; waveform_verified_timing; identity_not_yet_assigned",
              "ready_for_mapping": bool(reference) and not any(s["is_active"] and not s["exists"] for s in database["samples"])}
    reference.sort(key=lambda row: (row["start"], row["end"], row["row_id"]))
    save_json(output / "audit.json", report)
    save_json(output / "reference.local.json", reference)
    save_csv(output / "reference.corrected.csv", reference)
    save_csv(output / "sources.csv", sources)
    np.save(output / "_combined_mono16k.npy", combined, allow_pickle=False)
    return report
