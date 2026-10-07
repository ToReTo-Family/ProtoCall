"""Pydantic модели для протокола заседания."""

import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from source.models.asr_models import WordTimestamp


class IdentifiedSegment(BaseModel):
    """Сегмент речи с идентифицированным спикером."""

    start_time: float
    end_time: float
    speaker_name: str  # "Иванов И.И." или "Неизвестный спикер"
    speaker_id: str | None = None  # ID из БД
    text: str
    confidence: float = 0.0  # Уверенность идентификации (0-1)
    speaker_label: str = ""
    timing_source: str = "word"
    words: list[WordTimestamp] = Field(default_factory=list)
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    @model_validator(mode="after")
    def valid_segment(self):
        if (
            not 0 <= self.start_time < self.end_time
            or not self.text.strip()
            or not self.speaker_name.strip()
        ):
            raise ValueError("Invalid identified segment")
        if not -1 <= self.confidence <= 1:
            raise ValueError("Invalid cosine similarity")
        return self

    @property
    def duration(self) -> float:
        """Длительность сегмента."""
        return self.end_time - self.start_time

    @property
    def time_str(self) -> str:
        """Время в формате ЧЧ:ММ:СС."""
        hours = int(self.start_time // 3600)
        minutes = int((self.start_time % 3600) // 60)
        seconds = int(self.start_time % 60)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


class MeetingTranscript(BaseModel):
    """Полная транскрипция заседания."""

    meeting_id: str
    audio_file: str
    segments: list[IdentifiedSegment]
    total_duration: float
    processed_at: datetime = Field(default_factory=datetime.now)
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, revalidate_instances="always"
    )

    @model_validator(mode="after")
    def valid_transcript(self):
        if self.total_duration <= 0 or not self.segments:
            raise ValueError("Transcript must contain speech")
        if any(s.end_time > self.total_duration + 0.1 for s in self.segments):
            raise ValueError("Segment outside recording")
        if any(
            b.start_time < a.start_time
            for a, b in zip(self.segments, self.segments[1:])
        ):
            raise ValueError("Transcript is not chronological")
        return self

    @property
    def unique_speakers(self) -> list[str]:
        """Уникальные спикеры."""
        return list(dict.fromkeys(seg.speaker_name for seg in self.segments))

    @property
    def full_text(self) -> str:
        """Полный текст транскрипции."""
        return " ".join([seg.text for seg in self.segments])

    def get_speaker_segments(self, speaker_name: str) -> list[IdentifiedSegment]:
        """Получить все сегменты конкретного спикера."""
        return [seg for seg in self.segments if seg.speaker_name == speaker_name]

    def get_segments_by_time_range(
        self, start: float, end: float
    ) -> list[IdentifiedSegment]:
        """Получить сегменты в заданном временном диапазоне."""
        return [
            seg
            for seg in self.segments
            if seg.start_time >= start and seg.end_time <= end
        ]


class ActionItem(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    task: str = Field(min_length=1)
    responsible: str | None = None
    deadline: str | None = None
    evidence: str = Field(min_length=1)


class DiscussionTopic(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1)
    theses: list[str]


class ProtocolSummary(BaseModel):
    """Саммари протокола от LLM."""

    model_config = ConfigDict(extra="forbid", revalidate_instances="always")
    key_decisions: list[str]
    action_items: list[ActionItem]
    participants: list[str]
    summary_text: str
    agenda: list[str]
    discussed_topics: list[DiscussionTopic]
    decision_evidence: list[str]

    @model_validator(mode="after")
    def evidence_count(self):
        if len(self.key_decisions) != len(self.decision_evidence):
            raise ValueError("Each decision needs source evidence")
        return self

    @property
    def decisions_count(self) -> int:
        """Количество решений."""
        return len(self.key_decisions)

    @property
    def action_items_count(self) -> int:
        """Количество задач."""
        return len(self.action_items)


class ProtocolDocument(BaseModel):
    """Итоговый протокол для генерации Word."""

    meeting_date: str
    meeting_number: str
    meeting_title: str = ""
    secretary_name: str = ""
    location: str = ""
    summary: ProtocolSummary
    transcript: MeetingTranscript
    created_at: datetime = Field(default_factory=datetime.now)
    model_config = ConfigDict(extra="forbid", revalidate_instances="always")

    @property
    def output_filename(self) -> str:
        """Имя выходного файла."""
        name = f"Протокол_№{self.meeting_number}_{self.meeting_date}"
        return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)[:180] + ".docx"
