#!/usr/bin/env python3
"""Скрипт для создания базового шаблона Word-документа."""

import sys
from pathlib import Path

# Добавляем корень проекта в путь
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from source.services.document_service import DocumentService
from source.services.logging_config import setup_logging


def main():
    """Создание шаблона документа."""
    setup_logging()
    
    logger = __import__('logging').getLogger(__name__)
    
    template_path = Path("data/templates/protocol_template.docx")
    template_path.parent.mkdir(parents=True, exist_ok=True)
    
    doc_service = DocumentService()
    
    try:
        doc_service.create_template(template_path)
        logger.info(f"✅ Шаблон создан: {template_path}")
        print(f"✅ Шаблон создан: {template_path}")
        print("\nТеперь вы можете отредактировать шаблон в Microsoft Word,")
        print("сохранить форматирование и использовать его для генерации протоколов.")
        
    except Exception as e:
        logger.error(f"❌ Ошибка создания шаблона: {e}")
        print(f"❌ Ошибка: {e}")
        sys.exit(1)


if __name__ == '__main__':
    main()