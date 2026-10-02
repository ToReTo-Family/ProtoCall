"""
Чтение и кэширование настроек из config.yaml.
Используется как единый источник бизнес-правил для всей системы.
"""

import yaml
from pathlib import Path
from typing import List
import logging

import config

logger = logging.getLogger(__name__)


class SpikerConfig:
    """
    Синглтон-конфигурация базы данных спикеров.
    Загружает параметры из config.yaml один раз при первом обращении.
    """
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(SpikerConfig, cls).__new__(cls)
            cls._instance._load_config()
        return cls._instance

    def _load_config(self):
        """Загружает конфигурацию из YAML файла."""
        config_path = config.SPIKER_CONFIG_FILE
        
        if not config_path.exists():
            logger.warning(f"Файл конфигурации не найден: {config_path}. Используются значения по умолчанию.")
            self._set_defaults()
            return

        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                data = yaml.safe_load(f)

            # Аудио параметры
            audio_cfg = data.get('audio', {})
            self.target_sample_rate = audio_cfg.get('target_sample_rate', 16000)
            self.target_channels = audio_cfg.get('target_channels', 1)
            self.allowed_formats = [
                fmt.lower() for fmt in audio_cfg.get('allowed_formats', ['.wav'])
            ]
            self.audio_min_duration = audio_cfg.get('min_duration_sec', 1)
            self.audio_max_duration = audio_cfg.get('max_duration_sec', 600)

            # Требования диаризации
            diarization_cfg = data.get('diarization_requirements', {})
            self.min_total_duration = diarization_cfg.get('min_total_duration_sec', 90)

            # Хранение
            storage_cfg = data.get('storage', {})
            self.audio_subfolder = storage_cfg.get('audio_subfolder', 'audio_samples')

            logger.info(f"Конфигурация загружена из {config_path}")
            logger.info(f"  Target SR: {self.target_sample_rate} Гц")
            logger.info(f"  Channels: {self.target_channels}")
            logger.info(f"  Min duration: {self.audio_min_duration} сек")
            logger.info(f"  Max duration: {self.audio_max_duration} сек")
            logger.info(f"  Min total duration: {self.min_total_duration} сек")

        except Exception as e:
            logger.error(f"Ошибка загрузки конфигурации: {e}. Используются значения по умолчанию.")
            self._set_defaults()

    def _set_defaults(self):
        """Устанавливает значения по умолчанию."""
        self.target_sample_rate = 16000
        self.target_channels = 1
        self.allowed_formats = ['.wav']
        self.audio_min_duration = 1
        self.audio_max_duration = 600
        self.min_total_duration = 90
        self.audio_subfolder = 'audio_samples'

    def is_format_allowed(self, file_path: Path) -> bool:
        """Проверяет, разрешён ли формат файла."""
        return file_path.suffix.lower() in self.allowed_formats

    def get_audio_dir(self) -> Path:
        """Возвращает путь к директории хранения аудио."""
        return config.SPIKER_DB_DIR / self.audio_subfolder


# Глобальный экземпляр для импорта
spiker_cfg = SpikerConfig()