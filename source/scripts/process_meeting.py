#!/usr/bin/env python3
"""Скрипт для запуска полного пайплайна обработки заседания."""

import argparse
import logging
import sys
from pathlib import Path

# Добавляем корень проекта в путь
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from source.services.pipeline_service import PipelineService
from source.logging_config import setup_logging


def parse_args():
    """Парсинг аргументов командной строки."""
    parser = argparse.ArgumentParser(
        description='Обработка протокола заседания',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Пример использования:
  python process_meeting.py --audio data/raw/meeting.mp3 --date 17.08.2026 --number 31
  python process_meeting.py --audio data/raw/meeting.mp3 --date 17.08.2026 --number 31 --secretary "Иванов И.И."
        """
    )
    
    parser.add_argument(
        '--audio',
        type=str,
        required=True,
        help='Путь к аудиофайлу заседания'
    )
    
    parser.add_argument(
        '--date',
        type=str,
        required=True,
        help='Дата заседания в формате ДД.ММ.ГГГГ'
    )
    
    parser.add_argument(
        '--number',
        type=str,
        required=True,
        help='Номер протокола'
    )
    
    parser.add_argument(
        '--title',
        type=str,
        default='',
        help='Название заседания'
    )
    
    parser.add_argument(
        '--secretary',
        type=str,
        default='',
        help='ФИО секретаря'
    )
    
    parser.add_argument(
        '--location',
        type=str,
        default='',
        help='Место проведения заседания'
    )
    
    parser.add_argument(
        '--verbose',
        action='store_true',
        help='Подробный вывод логов'
    )
    parser.add_argument('--config', type=Path, help='Путь к pipeline.yaml')
    
    return parser.parse_args()


def main():
    """Главная функция скрипта."""
    args = parse_args()
    
    # Настройка логирования
    log_level = logging.DEBUG if args.verbose else logging.INFO
    setup_logging(level=log_level)
    
    logger = logging.getLogger(__name__)
    
    # Проверка существования аудиофайла
    audio_path = Path(args.audio)
    if not audio_path.exists():
        logger.error(f"Аудиофайл не найден: {audio_path}")
        sys.exit(1)
    
    # Проверка формата даты
    from datetime import datetime
    try:
        datetime.strptime(args.date, "%d.%m.%Y")
    except ValueError:
        logger.error("Неверный формат даты. Используйте ДД.ММ.ГГГГ")
        sys.exit(1)
    
    # Запуск пайплайна
    try:
        from source.configs.pipeline_config import PipelineConfig
        pipeline = PipelineService(PipelineConfig.load(args.config))
        logger.info(f"Начинаю обработку: {audio_path.name}")
        
        output_path = pipeline.process_meeting(
            audio_path=audio_path,
            meeting_date=args.date,
            meeting_number=args.number,
            meeting_title=args.title,
            secretary_name=args.secretary,
            location=args.location
        )
        
        logger.info(f"Протокол успешно сохранен: {output_path}")
        print(f"\nГотово! Файл сохранен: {output_path}")
        
    except Exception as e:
        logger.error(f"Ошибка обработки: {e}", exc_info=True)
        print(f"\nОшибка: {e}")
        sys.exit(1)


if __name__ == '__main__':
    main()
