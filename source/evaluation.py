"""Reference-based ML metrics and threshold calibration (no invented ground truth)."""

import math
from itertools import pairwise

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from source.models.ml_models import DiarizationTurn


def edit_distance(reference, hypothesis):
    previous = list(range(len(hypothesis) + 1))
    for i, expected in enumerate(reference, 1):
        current = [i]
        for j, actual in enumerate(hypothesis, 1):
            current.append(
                min(
                    current[-1] + 1,
                    previous[j] + 1,
                    previous[j - 1] + (expected != actual),
                )
            )
        previous = current
    return previous[-1]


def error_rate(reference, hypothesis):
    if not reference:
        if hypothesis:
            raise ValueError("Error rate undefined with empty reference")
        return 0.0
    return edit_distance(reference, hypothesis) / len(reference)


def asr_metrics(reference: str, hypothesis: str):
    reference, hypothesis = " ".join(reference.split()), " ".join(hypothesis.split())
    return {
        "wer": error_rate(reference.split(), hypothesis.split()),
        "cer": error_rate(reference, hypothesis),
    }


def diarization_error_rate(
    reference: list[DiarizationTurn], hypothesis: list[DiarizationTurn]
):
    """Exact interval scoring, optimal global label mapping, collar=0, overlap included."""
    from scipy.optimize import linear_sum_assignment

    if not reference:
        raise ValueError("DER requires reference speech")
    ref_labels = list(dict.fromkeys(t.speaker_label for t in reference))
    hyp_labels = list(dict.fromkeys(t.speaker_label for t in hypothesis))
    points = sorted({x for t in reference + hypothesis for x in (t.start, t.end)})
    intervals = []
    matrix = np.zeros((len(ref_labels), len(hyp_labels)))
    for start, end in pairwise(points):
        midpoint, duration = (start + end) / 2, end - start
        refs = {t.speaker_label for t in reference if t.start <= midpoint < t.end}
        hyps = {t.speaker_label for t in hypothesis if t.start <= midpoint < t.end}
        intervals.append((duration, refs, hyps))
        for r in refs:
            for h in hyps:
                matrix[ref_labels.index(r), hyp_labels.index(h)] += duration
    rows, cols = linear_sum_assignment(-matrix)
    mapping = {hyp_labels[c]: ref_labels[r] for r, c in zip(rows, cols)}
    missed = false_alarm = confusion = total = 0.0
    for duration, refs, hyps in intervals:
        correct = len(refs & {mapping[h] for h in hyps if h in mapping})
        total += duration * len(refs)
        missed += duration * max(0, len(refs) - len(hyps))
        false_alarm += duration * max(0, len(hyps) - len(refs))
        confusion += duration * (min(len(refs), len(hyps)) - correct)
    return {
        "der": (missed + false_alarm + confusion) / total,
        "missed_seconds": missed,
        "false_alarm_seconds": false_alarm,
        "confusion_seconds": confusion,
        "reference_speaker_seconds": total,
        "collar": 0,
        "overlap_included": True,
    }


class CalibrationTrial(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    similarity: float = Field(ge=-1, le=1)
    same_speaker: bool


def threshold_metrics(trials: list[CalibrationTrial], threshold: float):
    genuine = [t for t in trials if t.same_speaker]
    impostors = [t for t in trials if not t.same_speaker]
    if not genuine or not impostors:
        raise ValueError("Calibration requires genuine and impostor trials")
    far = sum(t.similarity >= threshold for t in impostors) / len(impostors)
    frr = sum(t.similarity < threshold for t in genuine) / len(genuine)
    return {
        "threshold": threshold,
        "false_accept_rate": far,
        "false_reject_rate": frr,
        "balanced_error_rate": (far + frr) / 2,
        "genuine_trials": len(genuine),
        "impostor_trials": len(impostors),
    }


def calibrate_threshold(trials: list[CalibrationTrial]):
    if not trials:
        raise ValueError("Empty calibration dataset")
    candidates = sorted(
        {-1.0, 1.0}
        | {t.similarity for t in trials}
        | {math.nextafter(t.similarity, math.inf) for t in trials if t.similarity < 1}
    )
    curve = [threshold_metrics(trials, t) for t in candidates]
    best = min(
        curve,
        key=lambda m: (
            m["balanced_error_rate"],
            m["false_accept_rate"],
            -m["threshold"],
        ),
    )
    return {
        "speaker_similarity_threshold": best["threshold"],
        "selected": best,
        "curve": curve,
        "criterion": "minimum balanced error, then minimum FAR",
    }


def identification_metrics(truth, predicted):
    if len(truth) != len(predicted) or not truth:
        raise ValueError("Identification references must have matching nonempty length")
    unknown = [i for i, value in enumerate(truth) if value is None]
    known = [i for i, value in enumerate(truth) if value is not None]
    return {
        "accuracy": sum(a == b for a, b in zip(truth, predicted)) / len(truth),
        "false_accept_rate": sum(predicted[i] is not None for i in unknown)
        / len(unknown)
        if unknown
        else None,
        "false_reject_rate": sum(predicted[i] is None for i in known) / len(known)
        if known
        else None,
        "wrong_known_identity_rate": sum(
            predicted[i] is not None and predicted[i] != truth[i] for i in known
        )
        / len(known)
        if known
        else None,
    }


def fact_metrics(reference: list[str], predicted: list[str]):
    """Exact normalized fact matching; this is not a semantic faithfulness score."""
    refs = {" ".join(x.lower().split()) for x in reference}
    hyps = {" ".join(x.lower().split()) for x in predicted}
    matched = len(refs & hyps)
    return {
        "f1": 2 * matched / (len(refs) + len(hyps)) if refs or hyps else None,
        "recall": matched / len(refs) if refs else None,
        "precision": matched / len(hyps) if hyps else None,
        "missing": sorted(refs - hyps),
        "unsupported": sorted(hyps - refs),
    }
