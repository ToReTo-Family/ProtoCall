"""Pydantic модели для ASR результатов."""

from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime


class WordTimestamp(BaseModel):
    """Таймкод отдельного слова."""
    word: str
    start: float
    end: float
    probability: float = 0.0


class ASRSegment(BaseModel):
    """Сегмент речи из ASR."""
    id: int
    start: float
    end: float
    text: str
    avg_logprob: float = 0.0
    compression_ratio: float = 0.0
    no_speech_prob: float = 0.0
    words: Optional[List[WordTimestamp]] = None
    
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
    segments: List[ASRSegment]
    processed_at: datetime = Field(default_factory=datetime.now)
    
    @property
    def total_segments(self) -> int:
        """Общее количество сегментов."""
        return len(self.segments)
    
    @property
    def full_text(self) -> str:
        """Полный текст транскрипции."""
        return " ".join([seg.text for seg in self.segments])
    
    def get_segments_by_time_range(self, start: float, end: float) -> List[ASRSegment]:
        """Получить сегменты в заданном временном диапазоне."""
        return [
            seg for seg in self.segments
            if seg.start >= start and seg.end <= end
        ]
    
    def save_to_json(self, output_path: Path) -> None:
        """Сохранить результат в JSON файл."""
        import json
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(self.model_dump(), f, ensure_ascii=False, indent=2)