"""Validated, serializable settings for the local ML pipeline."""

import os
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

import config as paths


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class ASRSettings(Settings):
    model_size: str = "large-v3"
    revision: str | None = None
    device: str = "cpu"
    compute_type: str = "int8"
    language: str = "ru"
    beam_size: int = Field(default=5, ge=1)
    temperature: float = Field(default=0, ge=0)
    vad_filter: bool = True
    word_timestamps: bool = True
    vad_parameters: dict = Field(
        default_factory=lambda: {"min_silence_duration_ms": 500}
    )


class DiarizationSettings(Settings):
    model_id: str = "pyannote/speaker-diarization-community-1"
    revision: str | None = None
    device: str = "cpu"
    min_speakers: int | None = Field(default=None, ge=1)
    max_speakers: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def bounds(self):
        if (
            self.min_speakers
            and self.max_speakers
            and self.min_speakers > self.max_speakers
        ):
            raise ValueError("min_speakers exceeds max_speakers")
        return self


class SpeakerSettings(Settings):
    model_id: str = "google/embeddinggemma-2"
    revision: str | None = None
    device: str = "cpu"
    speaker_similarity_threshold: float = Field(ge=-1, le=1)
    chunk_seconds: float = Field(default=30, gt=0, le=300)
    cache_dir: Path = paths.PROCESSED_DIR / "speaker_embeddings"


class DiarizationLMSettings(Settings):
    model_id: str = "google/DiarizationLM-Gemma-4-E4B-v1"
    ollama_model: str = "hf.co/mradermacher/DiarizationLM-Gemma-4-E4B-v1-GGUF:Q4_K_M"
    enabled: bool = True
    keep_alive: str | int = "5m"
    chunk_chars: int = Field(default=4000, ge=100, le=4000)
    max_tokens: int = Field(default=4096, ge=1)
    num_ctx: int = Field(default=8192, ge=4096)


class QwenSettings(Settings):
    model_name: str = "qwen3.5:9b"
    keep_alive: str | int = "5m"
    chunk_chars: int = Field(default=16000, ge=100)
    overlap_chars: int = Field(default=1000, ge=0)
    temperature: float = Field(default=0, ge=0)
    max_tokens: int = Field(default=8192, ge=1)
    num_ctx: int = Field(default=32768, ge=4096)


class PipelineConfig(Settings):
    asr: ASRSettings = Field(default_factory=ASRSettings)
    diarization: DiarizationSettings = Field(default_factory=DiarizationSettings)
    speaker: SpeakerSettings
    diarization_lm: DiarizationLMSettings = Field(default_factory=DiarizationLMSettings)
    qwen: QwenSettings = Field(default_factory=QwenSettings)
    ollama_host: str = "http://localhost:11434"
    request_timeout: float = Field(default=600, gt=0)
    output_dir: Path = paths.PROCESSED_DIR / "meetings"
    template_path: Path = paths.DATA_DIR / "templates" / "protocol_template.docx"

    release_python_models: bool = True

    @field_validator("ollama_host")
    @classmethod
    def validate_host(cls, value):
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError(
                "ollama_host must be an HTTP(S) URL, e.g. http://localhost:11434"
            )
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError(
                "ollama_host must not contain credentials, query or fragment"
            )
        _ = parsed.port
        return value.rstrip("/")

    @classmethod
    def load(cls, path: Path | None = None):
        path = path or paths.PROJECT_ROOT / "pipeline.yaml"
        values = yaml.safe_load(path.read_text(encoding="utf-8"))
        if os.environ.get("PROTOCALL_OLLAMA_HOST"):
            values["ollama_host"] = os.environ["PROTOCALL_OLLAMA_HOST"]
        result = cls.model_validate(values)
        # Paths in configuration are relative to its location, independent of cwd.
        for obj, attr in [
            (result, "output_dir"),
            (result, "template_path"),
            (result.speaker, "cache_dir"),
        ]:
            value = getattr(obj, attr)
            if not value.is_absolute():
                setattr(obj, attr, (path.resolve().parent / value).resolve())
        return result
