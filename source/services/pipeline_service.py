"""Оркестратор полного процесса обработки протокола."""

import logging
from pathlib import Path
from typing import Optional
from source.services.asr_service import ASRService
from source.services.speaker_identification_service import SpeakerIdentificationService
from source.services.llm_service import LLMService
from source.services.document_service import DocumentService
from source.models.protocol_models import ProtocolDocument, MeetingTranscript

logger = logging.getLogger(__name__)


class PipelineService:
    """Оркестратор полного процесса обработки протокола заседания."""
    
    def __init__(self):
        """Инициализация всех сервисов пайплайна."""
        logger.info("Инициализация пайплайна обработки протоколов...")
        
        self.asr_service = ASRService()
        self.speaker_service = SpeakerIdentificationService()
        self.llm_service = LLMService()
        self.doc_service = DocumentService()
        
        logger.info("Пайплайн инициализирован успешно")
    
    def process_meeting(
        self,
        audio_path: Path,
        meeting_date: str,
        meeting_number: str,
        meeting_title: str = "",
        secretary_name: str = "",
        location: str = ""
    ) -> Path:
        """
        Полный процесс обработки заседания.
        
        Args:
            audio_path: Путь к аудиофайлу.
            meeting_date: Дата заседания.
            meeting_number: Номер протокола.
            meeting_title: Название заседания.
            secretary_name: ФИО секретаря.
            location: Место проведения.
            
        Returns:
            Путь к сгенерированному документу.
        """
        logger.info(f"=== Начало обработки: {audio_path.name} ===")
        logger.info(f"Дата: {meeting_date}, Номер: {meeting_number}")
        
        try:
            # Шаг 1: ASR транскрипция
            logger.info("Шаг 1/5: Транскрипция аудио...")
            asr_result = self.asr_service.transcribe_audio(audio_path)
            asr_output_path = self.asr_service.save_result(asr_result)
            logger.info(f"ASR результат сохранен: {asr_output_path}")
            
            # Шаг 2: Идентификация спикеров
            logger.info("Шаг 2/5: Идентификация спикеров...")
            identified_segments = self.speaker_service.process_segments(
                asr_result.segments,
                audio_path
            )
            
            # Склейка последовательных сегментов
            identified_segments = self.speaker_service.merge_consecutive_segments(
                identified_segments
            )
            
            # Создаем объект транскрипции
            transcript = MeetingTranscript(
                meeting_id=f"{meeting_number}_{meeting_date}",
                audio_file=audio_path.name,
                segments=identified_segments,
                total_duration=asr_result.duration
            )
            
            logger.info(f"Идентифицировано спикеров: {len(transcript.unique_speakers)}")
            
            # Шаг 3: Генерация саммари через LLM
            logger.info("Шаг 3/5: Генерация саммари...")
            summary = self.llm_service.generate_summary(transcript.full_text)
            
            # Сохраняем саммари
            summary_output_path = Path("data/processed/summaries") / f"{meeting_number}_{meeting_date}_summary.json"
            self.llm_service.save_summary(summary, summary_output_path)
            
            # Шаг 4: Формирование объекта протокола
            logger.info("Шаг 4/5: Формирование протокола...")
            protocol = ProtocolDocument(
                meeting_date=meeting_date,
                meeting_number=meeting_number,
                meeting_title=meeting_title,
                secretary_name=secretary_name,
                location=location,
                summary=summary,
                transcript=transcript
            )
            
            # Шаг 5: Генерация Word-документа
            logger.info("Шаг 5/5: Генерация Word-документа...")
            output_path = self.doc_service.generate_protocol(protocol)
            
            logger.info(f"=== Обработка завершена успешно ===")
            logger.info(f"Результат: {output_path}")
            
            return output_path
            
        except Exception as e:
            logger.error(f"Ошибка в пайплайне: {e}", exc_info=True)
            raise
    
    def process_batch(
        self,
        audio_paths: list[Path],
        meeting_date: str,
        meeting_numbers: list[str],
        **kwargs
    ) -> list[Path]:
        """
        Пакетная обработка нескольких заседаний.
        
        Args:
            audio_paths: Список путей к аудиофайлам.
            meeting_date: Дата заседаний.
            meeting_numbers: Список номеров протоколов.
            **kwargs: Дополнительные параметры.
            
        Returns:
            Список путей к сгенерированным документам.
        """
        if len(audio_paths) != len(meeting_numbers):
            raise ValueError("Количество аудиофайлов и номеров должно совпадать")
        
        results = []
        for audio_path, meeting_number in zip(audio_paths, meeting_numbers):
            try:
                output_path = self.process_meeting(
                    audio_path=audio_path,
                    meeting_date=meeting_date,
                    meeting_number=meeting_number,
                    **kwargs
                )
                results.append(output_path)
            except Exception as e:
                logger.error(f"Ошибка обработки {audio_path.name}: {e}")
                results.append(None)
        
        return results