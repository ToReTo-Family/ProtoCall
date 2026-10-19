"""Check environment without downloading weights; optional real Ollama probes."""

import argparse
import importlib.util
import json
from pathlib import Path

from source.configs.pipeline_config import PipelineConfig
from source.services.ollama_runtime import (
    check_models,
    create_client,
    required_models,
    unload_model,
)


def diagnose(config, *, client=None, probe=False):
    report = {"ok": True, "ollama_host": config.ollama_host, "checks": {}}

    def check(name, operation):
        try:
            report["checks"][name] = {"ok": True, "result": operation()}
        except Exception as exc:  # noqa: BLE001 - report independent checks
            report["ok"] = False
            report["checks"][name] = {"ok": False, "error": str(exc)}

    def dependencies():
        names = [
            "faster_whisper",
            "pyannote.audio",
            "sentence_transformers",
            "diarizationlm",
            "ollama",
        ]
        missing = []
        for name in names:
            try:
                found = importlib.util.find_spec(name) is not None
            except ModuleNotFoundError:
                found = False
            if not found:
                missing.append(name)
        if missing:
            raise RuntimeError(
                "Missing: "
                + ", ".join(missing)
                + "; run uv sync --locked --extra ml --group dev"
            )
        return names

    def devices():
        import ctranslate2
        import torch

        needs_cuda = any(
            s.device.startswith("cuda")
            for s in [config.asr, config.diarization, config.speaker]
        )
        count = torch.cuda.device_count()
        if needs_cuda and not torch.cuda.is_available():
            raise RuntimeError(
                "CUDA selected but PyTorch cannot see GPU; install matching CUDA torch/torchaudio wheels or select cpu"
            )
        if (
            config.asr.device.startswith("cuda")
            and ctranslate2.get_cuda_device_count() == 0
        ):
            raise RuntimeError("CTranslate2 cannot see CUDA GPU for faster-whisper")
        supported = sorted(ctranslate2.get_supported_compute_types(config.asr.device))
        if config.asr.compute_type not in supported:
            raise RuntimeError(
                f"ASR compute_type {config.asr.compute_type} unsupported; available: {supported}"
            )
        return {
            "torch": torch.__version__,
            "cuda": torch.version.cuda,
            "gpu_count": count,
            "asr_compute_types": supported,
        }

    def template():
        if not config.template_path.is_file():
            raise FileNotFoundError(f"{config.template_path}; run generate-template")
        return str(config.template_path)

    check("dependencies", dependencies)
    check("devices", devices)
    check("template", template)
    list_client = client or create_client(
        config, timeout=min(10, config.request_timeout)
    )
    client = client or create_client(config)
    names = required_models(config)
    check("ollama_models", lambda: check_models(list_client, names))
    server_ready = report["checks"]["ollama_models"]["ok"]
    if probe and server_ready:
        from source.models.protocall_models import IdentifiedSegment, MeetingTranscript
        from source.services.diarization_lm_service import DiarizationLMService
        from source.services.llm_service import LLMService

        transcript = MeetingTranscript(
            meeting_id="diagnostic",
            audio_file="synthetic-text",
            total_duration=4,
            segments=[
                IdentifiedSegment(
                    start_time=0,
                    end_time=4,
                    speaker_name="Неизвестный спикер 1",
                    speaker_label="A",
                    text="Обсудили поставки оборудования. Решений сегодня не принимали.",
                )
            ],
        )
        if config.diarization_lm.enabled:

            def refinement():
                try:
                    result = DiarizationLMService(config.diarization_lm, client).refine(
                        transcript
                    )
                    if result.full_text.split() != transcript.full_text.split():
                        raise ValueError("DiarizationLM changed source words")
                    return {
                        "segments": len(result.segments),
                        "source_words_preserved": True,
                    }
                finally:
                    unload_model(client, config.diarization_lm.ollama_model)

            check("diarization_lm_probe", refinement)

        def summary():
            try:
                return (
                    LLMService(config.qwen, client)
                    .generate_summary(transcript)
                    .model_dump(mode="json")
                )
            finally:
                unload_model(client, config.qwen.model_name)

        check("qwen_probe", summary)
    return report


def main():
    parser = argparse.ArgumentParser(
        description="Проверить готовность сервера ProtoCall"
    )
    parser.add_argument("--config", type=Path)
    parser.add_argument(
        "--probe",
        action="store_true",
        help="Реальные запросы DiarizationLM/Qwen; загрузка весов в Ollama",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = diagnose(
        PipelineConfig.load(args.config),
        probe=args.probe,
    )
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text)
    raise SystemExit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
