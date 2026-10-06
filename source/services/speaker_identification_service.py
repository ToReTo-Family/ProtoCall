"""Сервис идентификации спикеров по голосовым эмбеддингам."""

import logging
import torch
import numpy as np
from pathlib import Path
from typing import Dict, List, Tuple, Optional
from speechbrain.inference.speaker import EncoderClassifier
from source.configs.speaker_config import SpeakerConfig
from source.models.asr_models import ASRSegment
from source.models.protocol_models import IdentifiedSegment

logger = logging.getLogger(__name__)


class SpeakerIdentificationService:
    """Сервис для идентификации спикеров на основе голосовых эмбеддингов."""
    
    def __init__(self, config: Optional[SpeakerConfig] = None):
        """
        Инициализация сервиса идентификации спикеров.
        
        Args:
            config: Конфигурация сервиса.
        """
        self.config = config or SpeakerConfig()
        self.classifier: Optional[EncoderClassifier] = None
        self.speaker_embeddings: Dict[str, torch.Tensor] = {}
        self._load_model()
        self._load_speaker_database()
    
    def _load_model(self) -> None:
        """Загрузка модели аудио-эмбеддингов."""
        logger.info("Загрузка модели Speaker Recognition (ECAPA-TDNN)...")
        
        try:
            self.classifier = EncoderClassifier.from_hparams(
                source="speechbrain/spkrec-ecapa-voxceleb",
                savedir="tmp/spkrec-ecapa-voxceleb",
                run_opts={"device": "cuda"}
            )
            logger.info("Модель загружена успешно")
        except Exception as e:
            logger.error(f"Ошибка загрузки модели: {e}")
            raise
    
    def _load_speaker_database(self) -> None:
        """Загрузка эмбеддингов из БД спикеров."""
        logger.info("Загрузка базы голосовых эмбеддингов...")
        
        # Здесь интеграция с существующей speaker_database.py
        # Пример загрузки из директории с аудио
        reference_dir = Path("data/raw/personal_audio_data")
        
        if not reference_dir.exists():
            logger.warning(f"Директория с референсными аудио не найдена: {reference_dir}")
            return
        
        for speaker_dir in reference_dir.iterdir():
            if speaker_dir.is_dir():
                speaker_name = speaker_dir.name
                embeddings = []
                
                for audio_file in speaker_dir.glob("*.wav"):
                    try:
                        waveform = self.classifier.load_audio(str(audio_file))
                        embedding = self.classifier.encode_batch(waveform).squeeze(0)
                        embeddings.append(embedding)
                    except Exception as e:
                        logger.warning(f"Ошибка обработки {audio_file}: {e}")
                
                if embeddings:
                    # Усредняем эмбеддинги для одного спикера
                    avg_embedding = torch.stack(embeddings).mean(dim=0)
                    self.speaker_embeddings[speaker_name] = avg_embedding
                    logger.info(f"Загружен эмбеддинг для: {speaker_name}")
        
        logger.info(f"Всего загружено спикеров: {len(self.speaker_embeddings)}")
    
    def identify_speaker(self, audio_segment_path: Path) -> Tuple[str, float]:
        """
        Идентификация спикера по аудио сегменту.
        
        Args:
            audio_segment_path: Путь к аудио сегменту.
            
        Returns:
            Кортеж (имя спикера, уверенность).
        """
        if not audio_segment_path.exists():
            logger.error(f"Аудио сегмент не найден: {audio_segment_path}")
            return "Неизвестный спикер", 0.0
        
        try:
            waveform = self.classifier.load_audio(str(audio_segment_path))
            segment_embedding = self.classifier.encode_batch(waveform).squeeze(0)
            
            best_match = "Неизвестный спикер"
            max_similarity = 0.0
            
            for speaker_name, ref_embedding in self.speaker_embeddings.items():
                similarity = torch.nn.functional.cosine_similarity(
                    segment_embedding, ref_embedding, dim=0
                ).item()
                
                if similarity > max_similarity:
                    max_similarity = similarity
                    best_match = speaker_name
            
            if max_similarity >= self.config.threshold:
                logger.debug(f"Идентифицирован: {best_match} (confidence: {max_similarity:.3f})")
                return best_match, max_similarity
            else:
                logger.debug(f"Не идентифицирован (max similarity: {max_similarity:.3f})")
                return "Неизвестный спикер", max_similarity
                
        except Exception as e:
            logger.error(f"Ошибка идентификации: {e}")
            return "Ошибка обработки", 0.0
    
    def identify_from_embedding(self, segment_embedding: torch.Tensor) -> Tuple[str, float]:
        """
        Идентификация спикера по готовому эмбеддингу.
        
        Args:
            segment_embedding: Эмбеддинг сегмента.
            
        Returns:
            Кортеж (имя спикера, уверенность).
        """
        best_match = "Неизвестный спикер"
        max_similarity = 0.0
        
        for speaker_name, ref_embedding in self.speaker_embeddings.items():
            similarity = torch.nn.functional.cosine_similarity(
                segment_embedding, ref_embedding, dim=0
            ).item()
            
            if similarity > max_similarity:
                max_similarity = similarity
                best_match = speaker_name
        
        if max_similarity >= self.config.threshold:
            return best_match, max_similarity
        else:
            return "Неизвестный спикер", max_similarity
    
    def process_segments(
        self,
        asr_segments: List[ASRSegment],
        audio_path: Path
    ) -> List[IdentifiedSegment]:
        """
        Обработка всех сегментов ASR для идентификации спикеров.
        
        Args:
            asr_segments: Список сегментов из ASR.
            audio_path: Путь к исходному аудиофайлу.
            
        Returns:
            Список сегментов с идентифицированными спикерами.
        """
        logger.info(f"Начинаю идентификацию спикеров для {len(asr_segments)} сегментов")
        
        identified_segments = []
        
        for idx, segment in enumerate(asr_segments):
            # Извлекаем аудио сегмент из исходного файла
            segment_audio_path = self._extract_audio_segment(
                audio_path, segment.start, segment.end
            )
            
            if segment_audio_path and segment_audio_path.exists():
                speaker_name, confidence = self.identify_speaker(segment_audio_path)
                
                identified_segments.append(IdentifiedSegment(
                    start_time=segment.start,
                    end_time=segment.end,
                    speaker_name=speaker_name,
                    text=segment.text,
                    confidence=confidence
                ))
                
                # Удаляем временный файл
                segment_audio_path.unlink(missing_ok=True)
            else:
                logger.warning(f"Не удалось извлечь сегмент {idx}")
                identified_segments.append(IdentifiedSegment(
                    start_time=segment.start,
                    end_time=segment.end,
                    speaker_name="Неизвестный спикер",
                    text=segment.text,
                    confidence=0.0
                ))
            
            if (idx + 1) % 10 == 0:
                logger.info(f"Обработано сегментов: {idx + 1}/{len(asr_segments)}")
        
        logger.info("Идентификация спикеров завершена")
        return identified_segments
    
    def _extract_audio_segment(
        self,
        audio_path: Path,
        start: float,
        end: float
    ) -> Optional[Path]:
        """
        Извлечение аудио сегмента из файла.
        
        Args:
            audio_path: Путь к аудиофайлу.
            start: Время начала в секундах.
            end: Время конца в секундах.
            
        Returns:
            Путь к временному файлу с сегментом.
        """
        try:
            import soundfile as sf
            import librosa
            
            # Загружаем аудио
            audio, sr = librosa.load(str(audio_path), sr=16000, mono=True)
            
            # Вычисляем сэмплы
            start_sample = int(start * sr)
            end_sample = int(end * sr)
            
            # Извлекаем сегмент
            segment = audio[start_sample:end_sample]
            
            # Сохраняем во временный файл
            temp_path = Path("tmp") / f"segment_{start:.2f}_{end:.2f}.wav"
            temp_path.parent.mkdir(parents=True, exist_ok=True)
            sf.write(str(temp_path), segment, sr)
            
            return temp_path
            
        except Exception as e:
            logger.error(f"Ошибка извлечения сегмента: {e}")
            return None
    
    def merge_consecutive_segments(
        self,
        segments: List[IdentifiedSegment],
        max_pause: float = 2.0
    ) -> List[IdentifiedSegment]:
        """
        Склейка последовательных сегментов одного спикера.
        
        Args:
            segments: Список сегментов.
            max_pause: Максимальная пауза между сегментами для склейки (в секундах).
            
        Returns:
            Список склеенных сегментов.
        """
        if not segments:
            return segments
        
        merged = [segments[0].model_copy()]
        
        for i in range(1, len(segments)):
            current = segments[i]
            previous = merged[-1]
            
            pause = current.start_time - previous.end_time
            
            # Если тот же спикер и пауза небольшая - склеиваем
            if (current.speaker_name == previous.speaker_name and 
                pause <= max_pause):
                previous.end_time = current.end_time
                previous.text = previous.text + " " + current.text
                previous.confidence = (previous.confidence + current.confidence) / 2
            else:
                merged.append(current.model_copy())
        
        logger.info(f"Склейка сегментов: {len(segments)} -> {len(merged)}")
        return merged