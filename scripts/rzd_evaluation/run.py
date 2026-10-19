"""Standalone RZD data audit and full pipeline evaluation; no production files are changed."""
import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.rzd_evaluation.common import LOG, read_json, save_json


def parser():
    value = argparse.ArgumentParser(description=__doc__)
    value.add_argument("action", choices=("audit", "map", "run", "metrics"))
    value.add_argument("--audio", type=Path, default=ROOT / "data/processed/rzd_results/combined.wav")
    value.add_argument("--csv", type=Path, default=ROOT / "data/processed/rzd_results/combined.csv")
    value.add_argument("--sources", type=Path, default=ROOT / "data/raw/rzd_labeling")
    value.add_argument("--database", type=Path, default=ROOT / "data/spiker_db/metadata.db")
    value.add_argument("--template", type=Path, default=ROOT / "data/templates/protocol_template.docx")
    value.add_argument("--config", type=Path, default=ROOT / "pipeline.yaml")
    value.add_argument("--output", type=Path, default=ROOT / "data/processed/rzd_evaluation/current")
    value.add_argument("--min-correlation", type=float, default=.995)
    value.add_argument("--allow-renamed-samples", action="store_true")
    value.add_argument("--min-clip-seconds", type=float, default=2.0)
    value.add_argument("--min-mapping-seconds", type=float, default=8.0)
    value.add_argument("--mapping-seconds", type=float, default=45.0)
    value.add_argument("--min-agreement", type=float, default=.65)
    value.add_argument("--min-margin", type=float, default=.03)
    value.add_argument("--unknown-cluster-similarity", type=float, default=.80)
    value.add_argument("--date", default="17.08.2026", help="Protocol date, DD.MM.YYYY")
    value.add_argument("--number", default="RZD-EVAL")
    value.add_argument("--title", default="Оценка протоколирования диалогов сотрудников РЖД")
    value.add_argument("--secretary", default="")
    value.add_argument("--location", default="")
    value.add_argument("--disable-diarization-lm", action="store_true")
    return value


def main():
    args = parser().parse_args()
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(),
                  logging.FileHandler(args.output / "rzd_evaluation.log", encoding="utf-8")],
    )
    if args.action == "audit":
        from scripts.rzd_evaluation.audit import audit
        report = audit(args, args.output)
        print(f"Проверено источников: {report['verified_source_count']}/{len(report['sources'])}; "
              f"строк CSV подтверждено: {report['verified_rows']}/{report['csv']['rows']}")
        print(f"Отчет сверки: {args.output / 'audit.json'}")
        return 0 if report["ready_for_mapping"] else 2
    if args.action == "map":
        from source.configs.pipeline_config import PipelineConfig
        from scripts.rzd_evaluation.identity import map_speakers
        config = PipelineConfig.load(args.config)
        mapping = map_speakers(args, args.output, config)
        counts = {status: sum(item["status"] == status for item in mapping)
                  for status in ("known", "unknown", "ambiguous")}
        print(f"Спикеры по статусам: {counts}; сверка: {args.output / 'speaker_mapping.csv'}")
        return 0
    if args.action == "run":
        audit_path, mapping_path = args.output / "audit.json", args.output / "speaker_mapping.json"
        if not audit_path.is_file() or not mapping_path.is_file():
            raise SystemExit("Сначала выполните actions audit и map для этого --output.")
        audit_report = read_json(audit_path)
        if not audit_report.get("ready_for_mapping"):
            raise SystemExit("Сверка не готова к запуску; см. audit.json.")
        import shutil
        from source.configs.pipeline_config import PipelineConfig
        from source.services.pipeline_service import PipelineService
        from scripts.rzd_evaluation.identity import make_identifier
        from scripts.rzd_evaluation.metrics import evaluate_run

        config = PipelineConfig.load(args.config)
        config.output_dir = args.output / "pipeline"
        config.template_path = args.template.resolve()
        config.speaker.cache_dir = args.output / "speaker-cache"
        config.diarization_lm.enabled = not args.disable_diarization_lm
        run_dir = args.output / "pipeline"
        run_dir.mkdir(parents=True, exist_ok=True)
        # Isolate only this experiment's embeddings and artifacts. SQLite is opened read-only.
        database = read_json(args.output / "audit.json")["database"]
        identifier = make_identifier(config.speaker, database, config.speaker.cache_dir)
        started = datetime.now().astimezone().isoformat()
        try:
            pipeline = PipelineService(config, speaker_service=identifier)
            result = pipeline.process_meeting(
                audio_path=args.audio.resolve(), meeting_date=args.date, meeting_number=args.number,
                meeting_title=args.title, secretary_name=args.secretary, location=args.location,
                run_directory=run_dir,
                stage_callback=lambda name, folder: LOG.info("Stage started: %s (%s)", name, folder),
                stage_finished_callback=lambda name, state: LOG.info("Stage finished: %s %s", name, state),
            )
        except Exception as exc:
            LOG.exception("Pipeline evaluation failed")
            save_json(args.output / "evaluation_error.json", {"started_at": started, "error_type": type(exc).__name__, "error": str(exc)})
            return 1
        result_path = Path(result)
        if result_path.suffix.lower() == ".docx" and result_path.resolve() != (args.output / "protocol.docx").resolve():
            shutil.copy2(result_path, args.output / "protocol.docx")
        report = evaluate_run(args.output, run_dir, "with_diarization_lm" if config.diarization_lm.enabled else "without_diarization_lm")
        report["started_at"] = started
        report["docx"] = str(args.output / "protocol.docx") if (args.output / "protocol.docx").is_file() else str(result_path)
        save_json(args.output / "metrics.json", report)
        print(f"DOCX: {report['docx']}\nМетрики: {args.output / 'metrics.json'}")
        return 0
    if args.action == "metrics":
        from scripts.rzd_evaluation.metrics import evaluate_run
        report = evaluate_run(args.output, args.output / "pipeline", "latest")
        save_json(args.output / "metrics.json", report)
        print(f"Метрики: {args.output / 'metrics.json'}")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
