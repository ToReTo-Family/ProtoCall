from pydantic import BaseModel, Field, field_validator, ConfigDict
from datetime import datetime, date
from typing import Optional, List
import re

from source.configs.speaker_config import spiker_cfg


class SpeakerBase(BaseModel):
    employee_id: str = Field(..., min_length=1, max_length=50, description="Табельный номер")
    full_name: str = Field(..., min_length=2, max_length=200, description="ФИО сотрудника")
    position: Optional[str] = Field(None, max_length=200, description="Должность")
    department: Optional[str] = Field(None, max_length=100, description="Подразделение")

    @field_validator('employee_id')
    @classmethod
    def validate_employee_id(cls, v: str) -> str:
        v = v.strip().upper()
        if not re.match(r'^[A-ZА-ЯЁ0-9_-]+$', v):
            raise ValueError(f"Недопустимые символы в табельном номере: '{v}'")
        return v

    @field_validator('full_name')
    @classmethod
    def validate_full_name(cls, v: str) -> str:
        v = v.strip()
        if len(v.split()) < 2:
            raise ValueError(f"ФИО должно содержать минимум фамилию и имя: '{v}'")
        return v.title()


class SpeakerCreate(SpeakerBase): pass

class SpeakerUpdate(BaseModel):
    full_name: Optional[str] = Field(None, min_length=2, max_length=200)
    position: Optional[str] = Field(None, max_length=200)
    department: Optional[str] = Field(None, max_length=100)


class Speaker(SpeakerBase):
    id: int
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True)


class VoiceSampleBase(BaseModel):
    file_path: str = Field(..., min_length=1, max_length=500)
    duration_sec: float = Field(..., gt=0)
    sample_rate: int = Field(..., gt=0)
    channels: int = Field(default=1, gt=0)
    recorded_at: Optional[date] = Field(None)

    @field_validator('file_path')
    @classmethod
    def validate_file_path(cls, v: str) -> str:
        if not v.lower().endswith('.wav'):
            raise ValueError(f"Файл должен быть в формате WAV: '{v}'")
        return v


class VoiceSampleCreate(VoiceSampleBase):
    speaker_id: int = Field(..., gt=0)


class VoiceSample(VoiceSampleBase):
    id: int
    speaker_id: int
    is_active: bool = True
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class SpeakerProfile(BaseModel):
    speaker: Speaker
    voice_samples: List[VoiceSample] = []

    @property
    def total_audio_duration(self) -> float:
        return sum(s.duration_sec for s in self.voice_samples if s.is_active)

    @property
    def active_samples_count(self) -> int:
        return sum(1 for s in self.voice_samples if s.is_active)

    @property
    def has_enough_data(self) -> bool:
        return self.total_audio_duration >= spiker_cfg.min_total_duration