"""Pydantic модели для протокола заседания."""

from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime


class IdentifiedSegment(BaseModel):
    """Сегмент речи с идентифицированным спикером."""
    start_time: float
    end_time: float
    speaker_name: str  # "Иванов И.И." или "Неизвестный спикер"
    speaker_id: Optional[str] = None  # ID из БД
    text: str
    confidence: float = 0.0  # Уверенность идентификации (0-1)
    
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
    segments: List[IdentifiedSegment]
    total_duration: float
    processed_at: datetime = Field(default_factory=datetime.now)
    
    @property
    def unique_speakers(self) -> List[str]:
        """Уникальные спикеры."""
        return list(set([seg.speaker_name for seg in self.segments]))
    
    @property
    def full_text(self) -> str:
        """Полный текст транскрипции."""
        return " ".join([seg.text for seg in self.segments])
    
    def get_speaker_segments(self, speaker_name: str) -> List[IdentifiedSegment]:
        """Получить все сегменты конкретного спикера."""
        return [seg for seg in self.segments if seg.speaker_name == speaker_name]
    
    def get_segments_by_time_range(self, start: float, end: float) -> List[IdentifiedSegment]:
        """Получить сегменты в заданном временном диапазоне."""
        return [
            seg for seg in self.segments
            if seg.start_time >= start and seg.end_time <= end
        ]


class ProtocolSummary(BaseModel):
    """Саммари протокола от LLM."""
    key_decisions: List[str] = Field(default_factory=list)
    action_items: List[str] = Field(default_factory=list)
    participants: List[str] = Field(default_factory=list)
    summary_text: str = ""
    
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
    
    @property
    def output_filename(self) -> str:
        """Имя выходного файла."""
        return f"Протокол_№{self.meeting_number}_{self.meeting_date}.docx"