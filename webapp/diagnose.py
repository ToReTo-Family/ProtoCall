"""Run the existing diagnostics with a temporary CLI template, without secrets."""
import argparse
import json

from source.configs.pipeline_config import PipelineConfig
from source.scripts.diagnose_server import diagnose
from source.services.document_service import DocumentService
from webapp.settings import settings
from webapp.ollama_client import SharedOllamaClient


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args()
    cfg = PipelineConfig.load(settings().pipeline_config)
    cfg.ollama_host = settings().protocall_ollama_host
    directory = settings().data_root / "diagnostics"
    directory.mkdir(parents=True, exist_ok=True)
    cfg.template_path = directory / "diagnostic-template.docx"
    DocumentService.create_template(cfg.template_path)
    result = diagnose(cfg, client=SharedOllamaClient(timeout=cfg.request_timeout), probe=args.probe)
    serialized = json.dumps(result, ensure_ascii=False, indent=2)
    (directory / "report.json").write_text(serialized, encoding="utf-8")
    print(serialized)
    raise SystemExit(0 if result["ok"] else 1)


if __name__ == "__main__":
    main()
