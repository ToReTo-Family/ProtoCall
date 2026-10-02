import sys
import argparse
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path: sys.path.insert(0, str(PROJECT_ROOT))

import config
from source.logging_config import setup_root_logger, get_logger
from source.database.db_manager import init_db, get_db_session
from source.database.speaker_repository import SpeakerRepository
from source.services.speaker_service import SpeakerService

def cmd_list(args, repo: SpeakerRepository, logger):
    speakers = repo.get_all_speakers()
    logger.info(f"Всего спикеров: {len(speakers)}")
    for s in speakers:
        logger.info(f"  {s['employee_id']} | {s['full_name']} | {s.get('position') or '-'}")

def cmd_show(args, service: SpeakerService, logger):
    profile = service.get_speaker_profile_by_employee_id(args.employee_id)
    if not profile:
        logger.error(f"Спикер '{args.employee_id}' не найден")
        sys.exit(1)
    s = profile.speaker
    logger.info(f"=== {s.full_name} ({s.employee_id}) ===")
    logger.info(f"Должность: {s.position or '-'} | Отдел: {s.department or '-'}")
    logger.info(f"Образцов: {profile.active_samples_count} | Длительность: {profile.total_audio_duration/60:.1f} мин")
    logger.info(f"Достаточно данных: {'✅' if profile.has_enough_data else '❌'}")

def cmd_search(args, repo: SpeakerRepository, logger):
    query = args.query.lower()
    speakers = [s for s in repo.get_all_speakers() if query in s['full_name'].lower() or query in s['employee_id'].lower()]
    logger.info(f"Найдено: {len(speakers)}")
    for s in speakers:
        logger.info(f"  {s['employee_id']} | {s['full_name']}")

def main():
    setup_root_logger(logs_dir=str(config.LOGS_DIR))
    logger = get_logger(name="speaker_info", log_file=str(config.LOGS_DIR / "speaker_info.log"))
    parser = argparse.ArgumentParser(description="Информация о спикерах")
    subparsers = parser.add_subparsers(dest='command')
    subparsers.add_parser('list')
    show_p = subparsers.add_parser('show')
    show_p.add_argument('employee_id')
    search_p = subparsers.add_parser('search')
    search_p.add_argument('query')
    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    init_db()
    with get_db_session() as session:
        repo = SpeakerRepository(session)
        service = SpeakerService(repo)
        
        if args.command == 'list': cmd_list(args, repo, logger)
        elif args.command == 'show': cmd_show(args, service, logger)
        elif args.command == 'search': cmd_search(args, repo, logger)

if __name__ == "__main__":
    main()