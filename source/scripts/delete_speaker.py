import sys
import argparse
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path: sys.path.insert(0, str(PROJECT_ROOT))

import config
from source.logging_config import setup_root_logger, get_logger
from source.database.db_manager import init_db, get_db_session
from source.database.speaker_repository import SpeakerRepository

def main():
    setup_root_logger(logs_dir=str(config.LOGS_DIR))
    logger = get_logger(name="delete_speaker", log_file=str(config.LOGS_DIR / "delete_speaker.log"))
    parser = argparse.ArgumentParser(description="Удаление спикера")
    parser.add_argument('employee_id', help='Табельный номер')
    parser.add_argument('--force', action='store_true', help='Пропустить подтверждение')
    args = parser.parse_args()

    init_db()
    with get_db_session() as session:
        repo = SpeakerRepository(session)
        speaker = repo.get_speaker_by_employee_id(args.employee_id)
        if not speaker:
            logger.error(f"Спикер '{args.employee_id}' не найден")
            sys.exit(1)

        if not args.force:
            samples = repo.get_samples_by_employee_id(args.employee_id, active_only=False)
            logger.warning(f"Удалить: {speaker['full_name']} ({len(samples)} образцов)?")
            if input("Продолжить? (да/нет): ").strip().lower() not in ['да', 'yes', 'y']:
                logger.info("Отменено")
                return

        if repo.delete_speaker_by_employee_id(args.employee_id):
            logger.info(f"✅ Спикер {args.employee_id} удален")
        else:
            logger.error("Ошибка удаления")
            sys.exit(1)

if __name__ == "__main__":
    main()