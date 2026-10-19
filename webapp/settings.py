from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", ".env.web"), extra="ignore")
    database_url: str = "postgresql+psycopg://protocall:protocall@postgres/protocall"
    redis_url: str = "redis://redis:6379/0"
    app_base_url: str = "http://localhost:8080"
    cookie_secure: bool = False
    data_root: Path = Path("data/web")
    pipeline_config: Path = Path("pipeline.yaml")
    session_hours: int = Field(default=24, ge=1, le=720)
    max_upload_mb: int = Field(default=1024, ge=1, le=1024)
    user_storage_mb: int = Field(default=10240, ge=1)
    protocall_ollama_host: str = "http://host.docker.internal:11434"
    chat_model: str = "qwen3.5:9b"
    chat_context_chars: int = Field(default=12000, ge=1000, le=16000)
    task_timeout_seconds: int = Field(default=21600, ge=600)
    log_retention_days: int = Field(default=30, ge=1, le=3650)


@lru_cache
def settings():
    return Settings()
