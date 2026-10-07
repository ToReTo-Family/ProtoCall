"""Explicitly download and initialize Python models before the first meeting."""

import argparse
from pathlib import Path

from source.configs.pipeline_config import PipelineConfig


def main():
    parser = argparse.ArgumentParser(
        description="Подготовить Python-модели (не Ollama)"
    )
    parser.add_argument("--config", type=Path)
    parser.add_argument(
        "--stage", choices=["all", "asr", "diarization", "speaker"], default="all"
    )
    args = parser.parse_args()
    config = PipelineConfig.load(args.config)
    if args.stage in {"all", "asr"}:
        from faster_whisper.utils import download_model

        path = config.asr.model_size
        if not Path(path).is_dir():
            path = download_model(path, revision=config.asr.revision)
        print(f"ASR: {path}")
    if args.stage in {"all", "diarization"}:
        import os

        from huggingface_hub import snapshot_download
        from pyannote.audio import Pipeline

        path = snapshot_download(
            config.diarization.model_id,
            revision=config.diarization.revision,
            token=os.environ.get("HF_TOKEN"),
        )
        pipeline = Pipeline.from_pretrained(
            Path(path) / "config.yaml", token=os.environ.get("HF_TOKEN")
        )
        if pipeline is None:
            raise RuntimeError(
                "pyannote model access unavailable; accept the Hugging Face model terms"
            )
        del pipeline
        print(f"Diarization (including referenced weights): {path}")
    if args.stage in {"all", "speaker"}:
        import numpy as np

        from source.services.speaker_identification_service import (
            SpeakerIdentificationService,
        )

        # A short synthetic signal verifies the audio API; it is not an accuracy test.
        settings = config.speaker.model_copy(update={"device": "cpu"})
        encoder = SpeakerIdentificationService(settings).encoder
        samples = np.sin(np.arange(32000, dtype=np.float32) * 0.02) * 0.1
        vector = encoder(samples)
        print(
            f"Speaker: {settings.model_id}; revision={encoder.resolved_revision}; dimension={vector.size}"
        )
    print(
        "Python models prepared. Ollama models are checked by diagnose-server --probe."
    )


if __name__ == "__main__":
    main()
