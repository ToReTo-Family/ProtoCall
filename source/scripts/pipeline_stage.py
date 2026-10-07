"""Run independent stages against the same validated pipeline configuration."""

import argparse
import json
from pathlib import Path

from source.configs.pipeline_config import PipelineConfig
from source.services.ollama_runtime import create_client, unload_model


def main():
    parser = argparse.ArgumentParser(description="Отдельные этапы ProtoCall")
    parser.add_argument("--config", type=Path)
    parser.add_argument(
        "stage", choices=["transcribe", "refine", "summarize", "document"]
    )
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    config = PipelineConfig.load(args.config)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.stage == "transcribe":
        from source.services.asr_service import ASRService

        service = ASRService(config.asr)
        result = service.transcribe_audio(args.input)
    elif args.stage == "document":
        from source.configs.document_config import DocumentConfig
        from source.models.protocall_models import ProtocolDocument
        from source.services.document_service import DocumentService

        protocol = ProtocolDocument.model_validate_json(
            args.input.read_text(encoding="utf-8")
        )
        # output is a directory; filename comes from the validated protocol.
        result_path = DocumentService(
            DocumentConfig(template_path=config.template_path, output_dir=args.output)
        ).generate_protocol(protocol)
        print(result_path)
        return
    else:
        client = create_client(config)
        from source.models.protocall_models import MeetingTranscript

        transcript = MeetingTranscript.model_validate_json(
            args.input.read_text(encoding="utf-8")
        )
        artifacts = args.output.parent / (args.output.stem + "_artifacts")
        artifacts.mkdir(parents=True, exist_ok=True)
        if args.stage == "refine":
            from source.services.diarization_lm_service import DiarizationLMService

            if not config.diarization_lm.enabled:
                result = transcript
            else:
                try:
                    result = DiarizationLMService(
                        config.diarization_lm, client
                    ).refine(transcript, artifacts)
                finally:
                    unload_model(client, config.diarization_lm.ollama_model)
        else:
            from source.services.llm_service import LLMService

            try:
                result = LLMService(config.qwen, client).generate_summary(
                    transcript, artifact_dir=artifacts
                )
            finally:
                unload_model(client, config.qwen.model_name)
    if hasattr(result, "model_dump"):
        result = result.model_dump(mode="json")
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(args.output)


if __name__ == "__main__":
    main()
