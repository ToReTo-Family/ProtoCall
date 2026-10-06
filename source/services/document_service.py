"""Сервис генерации Word-документов."""

import logging
from pathlib import Path
from typing import Optional
from docxtpl import DocxTemplate
from source.configs.document_config import DocumentConfig
from source.models.protocol_models import ProtocolDocument

logger = logging.getLogger(__name__)


class DocumentService:
    """Сервис для генерации Word-документов из шаблонов."""
    
    def __init__(self, config: Optional[DocumentConfig] = None):
        """
        Инициализация сервиса документов.
        
        Args:
            config: Конфигурация сервиса.
        """
        self.config = config or DocumentConfig()
    
    def generate_protocol(self, protocol: ProtocolDocument) -> Path:
        """
        Генерация Word-документа протокола.
        
        Args:
            protocol: Данные протокола.
            
        Returns:
            Путь к сгенерированному файлу.
        """
        logger.info(f"Генерация документа: {protocol.output_filename}")
        
        try:
            doc = DocxTemplate(str(self.config.template_path))
            
            context = {
                'meeting_date': protocol.meeting_date,
                'meeting_number': protocol.meeting_number,
                'meeting_title': protocol.meeting_title,
                'secretary_name': protocol.secretary_name,
                'location': protocol.location,
                'summary_text': protocol.summary.summary_text,
                'key_decisions': self._format_list(protocol.summary.key_decisions),
                'action_items': self._format_list(protocol.summary.action_items),
                'participants': ', '.join(protocol.summary.participants),
                'transcript_text': self._format_transcript(protocol.transcript),
                'total_duration': self._format_duration(protocol.transcript.total_duration),
                'speakers_count': len(protocol.transcript.unique_speakers)
            }
            
            doc.render(context)
            
            output_path = self.config.output_dir / protocol.output_filename
            doc.save(str(output_path))
            
            logger.info(f"Документ сохранен: {output_path}")
            return output_path
            
        except Exception as e:
            logger.error(f"Ошибка генерации документа: {e}")
            raise
    
    def _format_list(self, items: list) -> str:
        """Форматирование списка для шаблона."""
        if not items:
            return "Не определено"
        return '\n'.join([f"• {item}" for item in items])
    
    def _format_transcript(self, transcript) -> str:
        """Форматирование транскрипции для шаблона."""
        lines = []
        for segment in transcript.segments:
            line = f"[{segment.time_str}] {segment.speaker_name}: {segment.text}"
            lines.append(line)
        return '\n'.join(lines)
    
    def _format_duration(self, seconds: float) -> str:
        """Форматирование длительности."""
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        secs = int(seconds % 60)
        return f"{hours} ч {minutes} мин {secs} сек"
    
    def create_template(self, output_path: Path) -> None:
        """
        Создание базового шаблона документа.
        
        Args:
            output_path: Путь для сохранения шаблона.
        """
        from docx import Document
        from docx.shared import Pt, Inches
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        
        doc = Document()
        
        # Заголовок
        title = doc.add_heading('ПРОТОКОЛ ЗАСЕДАНИЯ', 0)
        title.alignment = WD_ALIGN_PARAGRAPH.CENTER
        
        # Метаданные
        doc.add_paragraph(f'Дата: {{meeting_date}}')
        doc.add_paragraph(f'Номер: {{meeting_number}}')
        doc.add_paragraph(f'Место: {{location}}')
        doc.add_paragraph(f'Секретарь: {{secretary_name}}')
        
        # Краткое содержание
        doc.add_heading('КРАТКОЕ СОДЕРЖАНИЕ', level=1)
        doc.add_paragraph('{{summary_text}}')
        
        # Ключевые решения
        doc.add_heading('КЛЮЧЕВЫЕ РЕШЕНИЯ', level=1)
        doc.add_paragraph('{{key_decisions}}')
        
        # Задачи
        doc.add_heading('ЗАДАЧИ', level=1)
        doc.add_paragraph('{{action_items}}')
        
        # Участники
        doc.add_heading('УЧАСТНИКИ', level=1)
        doc.add_paragraph('{{participants}}')
        
        # Стенограмма
        doc.add_heading('СТЕНОГРАММА', level=1)
        doc.add_paragraph('{{transcript_text}}')
        
        doc.save(str(output_path))
        logger.info(f"Шаблон создан: {output_path}")