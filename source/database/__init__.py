"""
Экспорт компонентов базы данных для удобного импорта.
"""
from .models import Base, Speaker, VoiceSample
from .db_manager import get_db_session, init_db, engine
from .speaker_repository import SpeakerRepository

__all__ = [
    "Base", "Speaker", "VoiceSample",
    "get_db_session", "init_db", "engine",
    "SpeakerRepository"
]