"""Конфигурация для ASR сервиса (Faster-Whisper)."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class ASRConfig:
    """Конфигурация модели автоматического распознавания речи."""
    
    # Параметры модели
    model_size: str = "large-v3"
    revision: Optional[str] = None
    compute_type: str = "float16"  # float16 для A100
    device: str = "cuda"
    
    # Параметры транскрипции
    language: str = "ru"
    vad_filter: bool = True
    word_timestamps: bool = True
    
    # Параметры VAD
    vad_parameters: dict = field(default_factory=lambda: {
        "min_speech_duration_ms": 250,
        "max_speech_duration_s": float("inf"),
        "min_silence_duration_ms": 2000,
        "speech_pad_ms": 400,
        "threshold": 0.5
    })
    
    # Параметры диаризации (если используется встроенная)
    diarization: bool = False
    min_speakers: Optional[int] = None
    max_speakers: Optional[int] = None
    
    # Пути к данным
    input_dir: Path = Path("data/raw/personal_audio_data")
    output_dir: Path = Path("data/processed/asr_results")
    
    # Параметры обработки
    batch_size: int = 1
    beam_size: int = 5
    temperature: float = 0.0
    
    def __post_init__(self):
        """Создание директорий при инициализации."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
