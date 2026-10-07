"""Pydantic модели для ASR результатов."""

from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator


class WordTimestamp(BaseModel):
    """Таймкод отдельного слова."""

    word: str
    start: float
    end: float
    probability: float = 0.0
    model_config = ConfigDict(
        allow_inf_nan=False, extra="forbid", revalidate_instances="always"
    )

    @model_validator(mode="after")
    def valid_times(self):
        if not (0 <= self.start <= self.end) or not (0 <= self.probability <= 1):
            raise ValueError("Invalid word timestamps or probability")
        return self


class ASRSegment(BaseModel):
    """Сегмент речи из ASR."""

    id: int
    start: float
    end: float
    text: str
    avg_logprob: float = 0.0
    compression_ratio: float = 0.0
    no_speech_prob: float = 0.0
    words: list[WordTimestamp] | None = None

    model_config = ConfigDict(
        allow_inf_nan=False, extra="forbid", revalidate_instances="always"
    )

    @model_validator(mode="after")
    def valid_times(self):
        if not 0 <= self.start < self.end:
            raise ValueError("Invalid ASR interval")
        if self.words and any(
            w.start < self.start - 0.1 or w.end > self.end + 0.1 for w in self.words
        ):
            raise ValueError("Word outside segment")
        return self

    @property
    def duration(self) -> float:
        """Длительность сегмента в секундах."""
        return self.end - self.start


class ASRResult(BaseModel):
    """Результат транскрипции аудиофайла."""

    audio_file: str
    language: str = "ru"
    language_probability: float = 0.0
    duration: float
    segments: list[ASRSegment]
    processed_at: datetime = Field(default_factory=datetime.now)
    model_config = ConfigDict(
        allow_inf_nan=False, extra="forbid", revalidate_instances="always"
    )

    @model_validator(mode="after")
    def timeline(self):
        if self.duration <= 0 or any(
            s.end > self.duration + 0.1 for s in self.segments
        ):
            raise ValueError("Invalid ASR duration or segment bounds")
        if any(b.start < a.start for a, b in zip(self.segments, self.segments[1:])):
            raise ValueError("ASR segments must be chronological")
        return self

    @property
    def total_segments(self) -> int:
        """Общее количество сегментов."""
        return len(self.segments)

    @property
    def full_text(self) -> str:
        """Полный текст транскрипции."""
        return " ".join([seg.text for seg in self.segments])

    def get_segments_by_time_range(self, start: float, end: float) -> list[ASRSegment]:
        """Получить сегменты в заданном временном диапазоне."""
        return [seg for seg in self.segments if seg.start >= start and seg.end <= end]

    def save_to_json(self, output_path: Path) -> None:
        """Сохранить результат в JSON файл."""
        import json

        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(self.model_dump(mode="json"), f, ensure_ascii=False, indent=2)
