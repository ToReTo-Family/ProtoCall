"""Конфигурация для сервиса генерации документов."""

from dataclasses import dataclass
from pathlib import Path


@dataclass
class DocumentConfig:
    """Конфигурация генерации Word-документов."""
    
    # Пути
    template_path: Path = Path("data/templates/protocol_template.docx")
    output_dir: Path = Path("data/processed/final_docs")
    
    # Параметры форматирования
    default_font: str = "Times New Roman"
    default_font_size: int = 14
    heading_font_size: int = 16
    
    # Формат даты
    date_format: str = "%d.%m.%Y"
    
    def __post_init__(self):
        """Создание директорий при инициализации."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        
        # Проверка существования шаблона
        # Existence is checked at pipeline preflight/render time so a template
        # can be generated before the first processing run.
