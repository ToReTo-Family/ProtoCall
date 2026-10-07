"""Calibrate configured cosine threshold on labeled company voice trials."""

import argparse
import json
from pathlib import Path

from pydantic import TypeAdapter

from source.evaluation import CalibrationTrial, calibrate_threshold


def main():
    parser = argparse.ArgumentParser(
        description="Калибровка cosine threshold: genuine / impostor scores"
    )
    parser.add_argument("--trials", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    trials = TypeAdapter(list[CalibrationTrial]).validate_json(
        args.trials.read_text(encoding="utf-8")
    )
    report = calibrate_threshold(trials)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"speaker_similarity_threshold: {report['speaker_similarity_threshold']}")


if __name__ == "__main__":
    main()
