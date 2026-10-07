"""Сервис генерации Word-документов."""

import logging
from pathlib import Path

from docxtpl import DocxTemplate
from jinja2 import Environment, StrictUndefined

from source.configs.document_config import DocumentConfig
from source.models.protocol_models import ProtocolDocument

logger = logging.getLogger(__name__)


class DocumentService:
    """Сервис для генерации Word-документов из шаблонов."""

    def __init__(self, config: DocumentConfig | None = None):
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
        protocol = ProtocolDocument.model_validate(protocol.model_dump())
        logger.info(f"Генерация документа: {protocol.output_filename}")

        try:
            doc = DocxTemplate(str(self.config.template_path))

            context = {
                "meeting_date": protocol.meeting_date,
                "meeting_number": protocol.meeting_number,
                "meeting_title": protocol.meeting_title,
                "secretary_name": protocol.secretary_name,
                "location": protocol.location,
                "summary_text": protocol.summary.summary_text,
                "key_decisions": self._format_list(protocol.summary.key_decisions),
                "action_items": self._format_list(
                    [
                        f"{item.task}\nОтветственный: {item.responsible or 'Не указан'}; "
                        f"Срок: {item.deadline or 'Не указан'}"
                        for item in protocol.summary.action_items
                    ]
                ),
                "agenda": self._format_list(protocol.summary.agenda),
                "discussed_topics": "\n".join(
                    t.title + "\n" + self._format_list(t.theses)
                    for t in protocol.summary.discussed_topics
                ),
                "protocol": protocol.model_dump(mode="json"),
                "participants": ", ".join(protocol.summary.participants),
                "transcript_text": self._format_transcript(protocol.transcript),
                "total_duration": self._format_duration(
                    protocol.transcript.total_duration
                ),
                "speakers_count": len(protocol.transcript.unique_speakers),
            }

            environment = Environment(undefined=StrictUndefined)
            variables = doc.get_undeclared_template_variables(jinja_env=environment)
            if not variables:
                raise ValueError("DOCX contains no template fields")
            doc.render(context, jinja_env=environment, autoescape=True)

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
        return "\n".join([f"• {item}" for item in items])

    def _format_transcript(self, transcript) -> str:
        """Форматирование транскрипции для шаблона."""
        lines = []
        for segment in transcript.segments:
            line = f"[{segment.time_str}] {segment.speaker_name}: {segment.text}"
            lines.append(line)
        return "\n".join(lines)

    def _format_duration(self, seconds: float) -> str:
        """Форматирование длительности."""
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        secs = int(seconds % 60)
        return f"{hours} ч {minutes} мин {secs} сек"

    @staticmethod
    def create_template(output_path: Path, source_path: Path | None = None) -> None:
        """
        Создание базового шаблона документа.

        Args:
            output_path: Путь для сохранения шаблона.
        """
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH

        output_path.parent.mkdir(parents=True, exist_ok=True)
        if source_path is not None:
            doc = Document(source_path)
            # Prepared from the example shipped with this repository; keep styles,
            # letterhead, table layout, margins, headers and footers.
            replacements = {
                4: "{{meeting_title}} № {{meeting_number}}",
                6: "{{meeting_date}}                                      {{location}}",
                11: "{{agenda}}",
                14: "{{discussed_topics}}",
                15: "{{summary_text}}",
                16: "РЕШИЛИ:",
                17: "{{key_decisions}}",
                18: "ПОРУЧЕНИЯ:",
                19: "{{action_items}}",
                30: "",
                34: "{{secretary_name}}",
            }
            for i in range(20, 29):
                replacements[i] = ""
            paragraphs = doc.paragraphs
            if len(paragraphs) < 40 or "ПОВЕСТКА" not in paragraphs[9].text:
                raise ValueError(
                    "Unrecognized company example; supply a DOCX with Jinja fields"
                )
            for index, text in replacements.items():
                paragraph = paragraphs[index]
                if paragraph.runs:
                    paragraph.runs[0].text = text
                    for run in paragraph.runs[1:]:
                        run.text = ""
                else:
                    paragraph.add_run(text)
            if doc.tables:
                for row in doc.tables[0].rows:
                    row.cells[1].text = ""
                doc.tables[0].rows[1].cells[1].text = "{{participants}}"
                doc.tables[0].rows[2].cells[1].text = "{{secretary_name}}"
            doc.save(str(output_path))
            return
        doc = Document()

        # Заголовок
        title = doc.add_heading("ПРОТОКОЛ ЗАСЕДАНИЯ", 0)
        title.alignment = WD_ALIGN_PARAGRAPH.CENTER

        # Метаданные
        doc.add_paragraph("{{meeting_title}}")
        doc.add_paragraph("Дата: {{meeting_date}}")
        doc.add_paragraph("Номер: {{meeting_number}}")
        doc.add_paragraph("Место: {{location}}")
        doc.add_paragraph("Секретарь: {{secretary_name}}")
        doc.add_heading("ПОВЕСТКА", level=1)
        doc.add_paragraph("{{agenda}}")
        doc.add_heading("ОБСУЖДАЕМЫЕ ВОПРОСЫ", level=1)
        doc.add_paragraph("{{discussed_topics}}")

        # Краткое содержание
        doc.add_heading("КРАТКОЕ СОДЕРЖАНИЕ", level=1)
        doc.add_paragraph("{{summary_text}}")

        # Ключевые решения
        doc.add_heading("КЛЮЧЕВЫЕ РЕШЕНИЯ", level=1)
        doc.add_paragraph("{{key_decisions}}")

        # Задачи
        doc.add_heading("ЗАДАЧИ", level=1)
        doc.add_paragraph("{{action_items}}")

        # Участники
        doc.add_heading("УЧАСТНИКИ", level=1)
        doc.add_paragraph("{{participants}}")

        # Стенограмма
        doc.add_heading("СТЕНОГРАММА", level=1)
        doc.add_paragraph("{{transcript_text}}")

        doc.save(str(output_path))
        logger.info(f"Шаблон создан: {output_path}")
