import sys
import argparse
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path: sys.path.insert(0, str(PROJECT_ROOT))

import config
from source.logging_config import setup_root_logger, get_logger
from source.database.db_manager import init_db, get_db_session
from source.database.speaker_repository import SpeakerRepository
from source.models.speaker_models import SpeakerUpdate

def main():
    setup_root_logger(logs_dir=str(config.LOGS_DIR))
    logger = get_logger(name="edit_speaker", log_file=str(config.LOGS_DIR / "edit_speaker.log"))
    parser = argparse.ArgumentParser(description="Редактирование спикера")
    parser.add_argument('employee_id', help='Табельный номер')
    parser.add_argument('--full-name', help='Новое ФИО')
    parser.add_argument('--position', help='Новая должность')
    parser.add_argument('--department', help='Новый отдел')
    args = parser.parse_args()

    update_data = {}
    if args.full_name: update_data['full_name'] = args.full_name
    if args.position is not None: update_data['position'] = args.position
    if args.department is not None: update_data['department'] = args.department

    if not update_data:
        logger.error("Не указаны поля для обновления.")
        sys.exit(1)

    init_db()
    with get_db_session() as session:
        repo = SpeakerRepository(session)
        if not repo.get_speaker_by_employee_id(args.employee_id):
            logger.error(f"Спикер '{args.employee_id}' не найден")
            sys.exit(1)

        if repo.update_speaker_by_employee_id(args.employee_id, SpeakerUpdate(**update_data)):
            logger.info(f"✅ Спикер {args.employee_id} обновлён")
        else:
            logger.error("Ошибка обновления")
            sys.exit(1)

if __name__ == "__main__":
    main()