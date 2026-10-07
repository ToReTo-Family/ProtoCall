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
from source.models.ml_models import DiarizationTurn
from source.models.protocall_models import MeetingTranscript, ProtocolSummary


def main():
    parser = argparse.ArgumentParser(
        description="Оценить ML-пайплайн по эталонной разметке"
    )
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    args = parser.parse_args()
    reference = json.loads(args.reference.read_text(encoding="utf-8"))
    transcript = MeetingTranscript.model_validate_json(
        (args.run / "transcript.json").read_text(encoding="utf-8")
    )
    summary = ProtocolSummary.model_validate_json(
        (args.run / "summary.json").read_text(encoding="utf-8")
    )
    report = {}
    if "text" in reference:
        report["asr"] = asr_metrics(reference["text"], transcript.full_text)
    if "turns" in reference:
        adapter = TypeAdapter(list[DiarizationTurn])
        refs = adapter.validate_python(reference["turns"])
        baseline = json.loads(
            (args.run / "diarization.json").read_text(encoding="utf-8")
        )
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
    if "identities" in reference:
        predicted = json.loads(
            (args.run / "identities.json").read_text(encoding="utf-8")
        )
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
    manifest = json.loads((args.run / "manifest.json").read_text(encoding="utf-8"))
    report["performance"] = {
        "total_seconds": manifest["total_seconds"],
        "stages": manifest["stages"],
        "audio_duration": manifest.get("audio_duration"),
    }
    (args.run / "evaluation.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
