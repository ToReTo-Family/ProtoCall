"""Evaluate run artifacts against a manually reviewed reference JSON."""

import argparse
import json
from pathlib import Path

from pydantic import TypeAdapter

from source.evaluation import (
    asr_metrics,
    diarization_error_rate,
    fact_metrics,
    identification_metrics,
)
from source.models.asr_models import ASRResult
from source.models.ml_models import DiarizationTurn
from source.models.protocall_models import MeetingTranscript, ProtocolSummary


def evaluate_run(run: Path, reference: dict):
    """Read artifacts without changing them; quality requires explicit references."""
    transcript = MeetingTranscript.model_validate_json(
        (run / "transcript.json").read_text(encoding="utf-8")
    )
    summary = ProtocolSummary.model_validate_json(
        (run / "summary.json").read_text(encoding="utf-8")
    )
    report = {}
    if "text" in reference:
        asr = ASRResult.model_validate_json(
            (run / "asr.json").read_text(encoding="utf-8")
        )
        report["asr"] = asr_metrics(reference["text"], asr.full_text)
        report["transcript_after_refinement"] = asr_metrics(
            reference["text"], transcript.full_text
        )
        before = run / "transcript_before_refinement.json"
        if before.is_file():
            baseline_text = MeetingTranscript.model_validate_json(
                before.read_text(encoding="utf-8")
            )
            report["transcript_before_refinement"] = asr_metrics(
                reference["text"], baseline_text.full_text
            )
    if "turns" in reference:
        adapter = TypeAdapter(list[DiarizationTurn])
        refs = adapter.validate_python(reference["turns"])
        baseline = json.loads((run / "diarization.json").read_text(encoding="utf-8"))
        report["diarization_before"] = diarization_error_rate(
            refs, adapter.validate_python(baseline["turns"])
        )
        report["diarization_after"] = diarization_error_rate(
            refs,
            [
                DiarizationTurn(
                    start=s.start_time, end=s.end_time, speaker_label=s.speaker_label
                )
                for s in transcript.segments
            ],
        )
        before = run / "transcript_before_refinement.json"
        if before.is_file():
            aligned = MeetingTranscript.model_validate_json(
                before.read_text(encoding="utf-8")
            )
            report["diarization_aligned_before"] = diarization_error_rate(
                refs,
                [
                    DiarizationTurn(
                        start=s.start_time,
                        end=s.end_time,
                        speaker_label=s.speaker_label,
                    )
                    for s in aligned.segments
                ],
            )
    if "identities" in reference:
        predicted = json.loads((run / "identities.json").read_text(encoding="utf-8"))
        labels = [i["speaker_label"] for i in predicted]
        if set(labels) != set(reference["identities"]):
            raise ValueError(
                "Reference identity labels must match detected acoustic speakers"
            )
        report["identification"] = identification_metrics(
            [reference["identities"][label] for label in labels],
            [i["speaker_id"] for i in predicted],
        )
    for name, values in [
        ("decisions", summary.key_decisions),
        ("tasks", [i.task for i in summary.action_items]),
        ("responsible", [i.responsible for i in summary.action_items if i.responsible]),
        ("deadlines", [i.deadline for i in summary.action_items if i.deadline]),
    ]:
        if name in reference:
            report[name] = fact_metrics(reference[name], values)
    manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    duration = manifest.get("audio_duration")
    report["performance"] = {
        "total_seconds": manifest["total_seconds"],
        "stages": manifest["stages"],
        "audio_duration": manifest.get("audio_duration"),
        "real_time_factor": manifest["total_seconds"] / duration if duration else None,
        "stage_real_time_factors": {
            name: stage.get("seconds", 0) / duration if duration else None
            for name, stage in manifest["stages"].items()
        },
    }
    report["reference_fields"] = sorted(reference)
    report["llm_output"] = {
        "schema_valid": True,
        "decision_count": len(summary.key_decisions),
        "task_count": len(summary.action_items),
        "fact_matching": "exact after lowercase and whitespace normalization; not semantic entailment",
    }
    report["speaker_similarity_threshold"] = (
        manifest.get("config", {})
        .get("speaker", {})
        .get("speaker_similarity_threshold")
    )
    return report


def main():
    parser = argparse.ArgumentParser(
        description="Оценить ML-пайплайн по эталонной разметке"
    )
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument(
        "--output", type=Path, help="Отдельный отчёт без изменения каталога запуска"
    )
    args = parser.parse_args()
    reference = json.loads(args.reference.read_text(encoding="utf-8"))
    report = evaluate_run(args.run, reference)
    output = args.output or args.run / "evaluation.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
