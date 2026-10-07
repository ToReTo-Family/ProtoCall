"""Сервис автоматического распознавания речи (ASR)."""

import logging
from pathlib import Path
from typing import List, Optional
from faster_whisper import WhisperModel
from faster_whisper.utils import download_model
from source.configs.asr_config import ASRConfig
from source.models.asr_models import ASRResult, ASRSegment, WordTimestamp

logger = logging.getLogger(__name__)


class ASRService:
    """Сервис для транскрипции аудио с использованием Faster-Whisper."""
    
    def __init__(self, config: Optional[ASRConfig] = None):
        """
        Инициализация ASR сервиса.
        
        Args:
            config: Конфигурация ASR. Если None, используется конфигурация по умолчанию.
        """
        self.config = config or ASRConfig()
        self.model: Optional[WhisperModel] = None
        self._load_model()
    
    def _load_model(self) -> None:
        """Загрузка модели Whisper в VRAM."""
        logger.info(f"Загрузка Faster-Whisper модели: {self.config.model_size}")
        logger.info(f"Устройство: {self.config.device}, тип вычислений: {self.config.compute_type}")
        
        try:
            model_path = self.config.model_size
            if not Path(model_path).is_dir():
                model_path = download_model(model_path, revision=self.config.revision)
            self.resolved_revision = Path(model_path).name
            self.model = WhisperModel(
                model_path,
                device=self.config.device,
                compute_type=self.config.compute_type
            )
            logger.info("Модель загружена успешно")
        except Exception as e:
            logger.error(f"Ошибка загрузки модели: {e}")
            raise
    
    def transcribe_audio(self, audio_path: Path) -> ASRResult:
        """
        Транскрипция аудиофайла с встроенным VAD.
        
        Args:
            audio_path: Путь к аудиофайлу.
            
        Returns:
            ASRResult с результатами транскрипции.
        """
        if not audio_path.exists():
            raise FileNotFoundError(f"Аудиофайл не найден: {audio_path}")
        
        logger.info(f"Начинаю транскрибацию: {audio_path.name}")
        
        try:
            segments, info = self.model.transcribe(
                str(audio_path),
                language=self.config.language,
                vad_filter=self.config.vad_filter,
                vad_parameters=self.config.vad_parameters,
                word_timestamps=self.config.word_timestamps,
                beam_size=self.config.beam_size,
                temperature=self.config.temperature
            )
            
            logger.info(f"Определен язык: {info.language} (вероятность: {info.language_probability:.2f})")
            logger.info(f"Длительность аудио: {info.duration:.2f} сек")
            
            # Обработка сегментов
            asr_segments = []
            for idx, segment in enumerate(segments):
                words = None
                if self.config.word_timestamps and segment.words:
                    words = [
                        WordTimestamp(
                            word=w.word,
                            start=w.start,
                            end=w.end,
                            probability=w.probability
                        )
                        for w in segment.words
                    ]
                
                asr_segments.append(ASRSegment(
                    id=idx,
                    start=segment.start,
                    end=segment.end,
                    text=segment.text.strip(),
                    avg_logprob=segment.avg_logprob,
                    compression_ratio=segment.compression_ratio,
                    no_speech_prob=segment.no_speech_prob,
                    words=words
                ))
            
            result = ASRResult(
                audio_file=audio_path.name,
                language=info.language,
                language_probability=info.language_probability,
                duration=info.duration,
                segments=asr_segments
            )
            
            logger.info(f"Транскрипция завершена. Сегментов: {len(asr_segments)}")
            return result
            
        except Exception as e:
            logger.error(f"Ошибка транскрипции: {e}")
            raise
    
    def save_result(self, result: ASRResult, output_path: Optional[Path] = None) -> Path:
        """
        Сохранение результатов транскрипции в JSON.
        
        Args:
            result: Результат транскрипции.
            output_path: Путь для сохранения. Если None, используется путь из конфига.
            
        Returns:
            Путь к сохраненному файлу.
        """
        if output_path is None:
            import config as paths

            output_dir = getattr(self.config, "output_dir", paths.PROCESSED_DIR / "asr_results")
            output_path = output_dir / f"{Path(result.audio_file).stem}_asr.json"
        
        result.save_to_json(output_path)
        logger.info(f"Результат сохранен: {output_path}")
        return output_path
    
    def transcribe_and_save(self, audio_path: Path) -> tuple[ASRResult, Path]:
        """
        Транскрипция и сохранение результата.
        
        Args:
            audio_path: Путь к аудиофайлу.
            
        Returns:
            Кортеж (результат, путь к файлу).
        """
        result = self.transcribe_audio(audio_path)
        output_path = self.save_result(result)
        return result, output_path
