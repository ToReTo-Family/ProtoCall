"""Isolated, reference-based pipeline experiments; never promotes models to production."""

import argparse
import hashlib
import json
import platform
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from source.configs.pipeline_config import PipelineConfig
from source.evaluation import CalibrationTrial, calibrate_threshold, threshold_metrics
from source.scripts.evaluate_meeting import evaluate_run

MARKER = ".protocall-lab"


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]+$")
    audio: str
    reference: str | None = None
    split: str = Field(default="validation", pattern=r"^(train|validation|test)$")


class Voice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    samples: list[str] = Field(min_length=1)


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False),
        encoding="utf-8",
    )
    temporary.replace(path)


def fingerprint(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def inside(root, value):
    path = (root / value).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"Path must remain inside experiment workspace: {value}")
    return path


def workspace(path):
    root = path.resolve()
    if not (root / MARKER).is_file():
        raise ValueError(
            "Not an experiment workspace; run init in a new directory first"
        )
    return root


def initialize(root, config_path):
    root = root.resolve()
    if root.exists() and any(root.iterdir()):
        raise ValueError(
            "init requires a new or empty directory; existing files are never replaced"
        )
    config = PipelineConfig.load(config_path)
    values = config.model_dump(mode="json")
    values["output_dir"] = "runs"
    values["speaker"]["cache_dir"] = "cache"
    values["template_path"] = "unused-template.docx"
    root.mkdir(parents=True, exist_ok=True)
    (root / MARKER).write_text("Isolated experiment workspace v1\n", encoding="utf-8")
    (root / "pipeline.yaml").write_text(
        yaml.safe_dump(values, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    save(root / "dataset.json", [])
    save(root / "gallery.json", [])
    for name in ("audio", "references", "voices", "runs", "reports"):
        (root / name).mkdir()
    print(root)


class ExperimentIdentifier:
    """Explicit local enrollment, without SQLite/Postgres or webapp imports."""

    def __init__(self, config, root, voices, destination):
        self.config, self.root, self.voices, self.destination = (
            config,
            root,
            voices,
            destination,
        )

    def identify(self, speech):
        from source.services.speaker_identification_service import (
            SpeakerIdentificationService,
            normalize,
        )

        owner = self

        class Identifier(SpeakerIdentificationService):
            def load_database(service):
                service.speaker_embeddings = {}
                enrollment = []
                for voice in owner.voices:
                    files = [inside(owner.root, path) for path in voice.samples]
                    vector = service.embed_paths(voice.id, files)
                    service.speaker_embeddings[voice.id] = (
                        voice.name,
                        normalize(vector.vector),
                    )
                    enrollment.append(vector.model_dump(mode="json"))
                save(owner.destination / "enrollment.json", enrollment)

        service = Identifier(self.config)
        segments, identities, embeddings = service.identify(speech)
        scores = []
        for vector in embeddings:
            query = normalize(vector.vector)
            candidates = []
            for speaker_id, (_, reference) in service.speaker_embeddings.items():
                if query.shape != reference.shape:
                    raise ValueError("Incompatible embedding dimensions")
                score = max(-1.0, min(1.0, float(query @ reference)))
                candidates.append({"speaker_id": speaker_id, "similarity": score})
            candidates.sort(key=lambda item: item["similarity"], reverse=True)
            scores.append(
                {
                    "speaker_label": vector.speaker_label,
                    "candidates": candidates,
                    "top1_top2_margin": candidates[0]["similarity"]
                    - candidates[1]["similarity"]
                    if len(candidates) > 1
                    else None,
                    "threshold": self.config.speaker_similarity_threshold,
                }
            )
        save(self.destination / "speaker_scores.json", scores)
        return segments, identities, embeddings


class ExperimentOllamaClient:
    """Use the configured endpoint without changing shared model lifetime."""

    def __init__(self, config):
        from source.services.ollama_runtime import create_client

        self.client = create_client(config)

    def list(self):
        return self.client.list()

    def chat(self, **kwargs):
        kwargs.pop("keep_alive", None)
        return self.client.chat(**kwargs)

    def generate(self, **kwargs):
        if kwargs.get("keep_alive") == 0 and not kwargs.get("prompt"):
            return {"response": ""}
        kwargs.pop("keep_alive", None)
        return self.client.generate(**kwargs)


def score_trials(reference, scores):
    if "identities" not in reference:
        return []
    if set(reference["identities"]) != {item["speaker_label"] for item in scores}:
        raise ValueError(
            "Reference identities must match acoustic labels; inspect diarization.json first"
        )
    return [
        {
            "similarity": candidate["similarity"],
            "same_speaker": reference["identities"][item["speaker_label"]]
            == candidate["speaker_id"],
        }
        for item in scores
        for candidate in item["candidates"]
    ]


def run_experiment(root, config_name, split):
    from source.services.pipeline_service import PipelineService

    config_path = inside(root, config_name)
    config = PipelineConfig.load(config_path)
    entries = TypeAdapter(list[Entry]).validate_json(
        (root / "dataset.json").read_text(encoding="utf-8")
    )
    voices = TypeAdapter(list[Voice]).validate_json(
        (root / "gallery.json").read_text(encoding="utf-8")
    )
    if len({e.id for e in entries}) != len(entries) or len(
        {v.id for v in voices}
    ) != len(voices):
        raise ValueError("Duplicate dataset or gallery IDs")
    selected = [entry for entry in entries if entry.split == split]
    if not selected:
        raise ValueError(f"No recordings for split {split}")
    # Validate all paths before making model requests.
    for name in (
        [e.audio for e in selected]
        + [e.reference for e in selected if e.reference]
        + [p for v in voices for p in v.samples]
    ):
        if not inside(root, name).is_file():
            raise FileNotFoundError(name)
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    destination = inside(root, "runs/" + run_id)
    destination.mkdir(parents=True)
    config.output_dir = destination
    config.speaker.cache_dir = destination / "cache"
    try:
        revision = (
            subprocess.run(
                ["git", "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            ).stdout.strip()
            or None
        )
        dirty = bool(
            subprocess.run(
                ["git", "status", "--porcelain"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            ).stdout.strip()
        )
    except (OSError, subprocess.TimeoutExpired):
        revision, dirty = None, None
    metadata = {
        "id": run_id,
        "split": split,
        "status": "running",
        "python": platform.python_version(),
        "git_revision": revision,
        "git_dirty": dirty,
        "config": config.model_dump(mode="json"),
        "config_sha256": fingerprint(config_path),
        "dataset_sha256": fingerprint(root / "dataset.json"),
        "gallery_sha256": fingerprint(root / "gallery.json"),
        "voice_sample_sha256": {
            p: fingerprint(inside(root, p)) for v in voices for p in v.samples
        },
        "records": [],
    }
    save(destination / "experiment.json", metadata)
    trials = []
    try:
        for entry in selected:
            folder = destination / entry.id
            folder.mkdir()
            record = {
                "id": entry.id,
                "status": "running",
                "audio_sha256": fingerprint(inside(root, entry.audio)),
            }
            metadata["records"].append(record)
            try:
                pipeline = PipelineService(
                    config.model_copy(deep=True),
                    speaker_service=ExperimentIdentifier(
                        config.speaker, root, voices, folder
                    ),
                    ollama_client=ExperimentOllamaClient(config),
                )
                pipeline.process_meeting(
                    inside(root, entry.audio),
                    "01.01.2000",
                    entry.id,
                    draft_only=True,
                    run_directory=folder,
                    stage_callback=lambda name, _folder, entry_id=entry.id: print(
                        f"[{entry_id}] {name}", flush=True
                    ),
                )
                reference = (
                    json.loads(
                        inside(root, entry.reference).read_text(encoding="utf-8")
                    )
                    if entry.reference
                    else {}
                )
                if entry.reference:
                    record["reference_sha256"] = fingerprint(
                        inside(root, entry.reference)
                    )
                    save(folder / "reference.json", reference)
                report = evaluate_run(folder, reference)
                report["quality_reference_available"] = bool(reference)
                save(folder / "evaluation.json", report)
                trials.extend(
                    score_trials(
                        reference,
                        json.loads(
                            (folder / "speaker_scores.json").read_text(encoding="utf-8")
                        ),
                    )
                )
                record["status"] = "completed"
            except Exception as exc:
                record.update(status="failed", error=str(exc))
                raise
            finally:
                save(destination / "experiment.json", metadata)
        save(destination / "calibration_trials.json", trials)
        metadata["status"] = "completed"
        print(destination)
    except Exception:
        metadata["status"] = "failed"
        raise
    finally:
        save(destination / "experiment.json", metadata)


def calibrate(root, run_name):
    run = inside(root, "runs/" + run_name)
    metadata = json.loads((run / "experiment.json").read_text(encoding="utf-8"))
    if metadata["split"] == "test":
        raise ValueError("Do not select thresholds on the test split; use validation")
    trials = TypeAdapter(list[CalibrationTrial]).validate_json(
        (run / "calibration_trials.json").read_text(encoding="utf-8")
    )
    report = calibrate_threshold(trials)
    report["current"] = threshold_metrics(
        trials, metadata["config"]["speaker"]["speaker_similarity_threshold"]
    )
    report["source_run"] = run_name
    save(root / "reports" / (run_name + "-calibration.json"), report)
    print(json.dumps(report["selected"], indent=2))


def compare(root, run_names):
    output = []
    for name in run_names:
        run = inside(root, "runs/" + name)
        metadata = json.loads((run / "experiment.json").read_text(encoding="utf-8"))
        records = []
        for record in metadata["records"]:
            path = run / record["id"] / "evaluation.json"
            records.append(
                {
                    **record,
                    "metrics": json.loads(path.read_text(encoding="utf-8"))
                    if path.is_file()
                    else None,
                }
            )
        output.append(
            {
                "run": name,
                "split": metadata["split"],
                "config": metadata["config"],
                "status": metadata["status"],
                "records": records,
            }
        )
    # Preserve per-record metrics; averaging WER/DER without denominators is misleading.
    save(root / "reports" / ("comparison-" + uuid.uuid4().hex[:8] + ".json"), output)
    print(json.dumps(output, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(
        description="Изолированные эксперименты и калибровка; веса моделей не изменяются"
    )
    parser.add_argument("--workspace", type=Path, default=Path("experiments"))
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init")
    init.add_argument("--config", type=Path, default=Path("pipeline.yaml"))
    run = commands.add_parser("run")
    run.add_argument("--config", default="pipeline.yaml")
    run.add_argument(
        "--split", choices=["train", "validation", "test"], default="validation"
    )
    calibration = commands.add_parser("calibrate")
    calibration.add_argument("--run", required=True)
    comparison = commands.add_parser("compare")
    comparison.add_argument("--runs", nargs="+", required=True)
    args = parser.parse_args()
    if args.command == "init":
        initialize(args.workspace, args.config)
        return
    root = workspace(args.workspace)
    if args.command == "run":
        run_experiment(root, args.config, args.split)
    elif args.command == "calibrate":
        calibrate(root, args.run)
    else:
        compare(root, args.runs)


if __name__ == "__main__":
    main()
