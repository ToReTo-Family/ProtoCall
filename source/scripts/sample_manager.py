import sys
import argparse
from pathlib import Path
from datetime import datetime

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path: sys.path.insert(0, str(PROJECT_ROOT))

import config
from source.logging_config import setup_root_logger, get_logger
from source.database.db_manager import init_db, get_db_session
from source.database.speaker_repository import SpeakerRepository
from source.services.speaker_service import SpeakerService

def format_duration(seconds: float) -> str:
    if seconds < 60: return f"{seconds:.1f} сек"
    elif seconds < 3600: return f"{seconds / 60:.1f} мин"
    else: return f"{int(seconds // 3600)} ч {int((seconds % 3600) // 60)} мин"

def cmd_add(args, service: SpeakerService, logger):
    audio_sources = []
    if args.audio: audio_sources.extend(args.audio)
    if args.audio_dir: audio_sources.append(args.audio_dir)
    
    if not audio_sources or not all(s.exists() for s in audio_sources):
        logger.error("Необходимо указать существующие источники аудио.")
        sys.exit(1)

    try:
        profile, report = service.add_samples_to_speaker(args.employee_id, audio_sources, recorded_at=args.recorded_at)
        logger.info(f"✅ Образец добавлен! Всего: {profile.active_samples_count}, Длительность: {format_duration(profile.total_audio_duration)}")
    except Exception as e:
        logger.error(f"Ошибка: {e}")
        sys.exit(1)

def cmd_list(args, repo: SpeakerRepository, logger):
    speaker = repo.get_speaker_by_employee_id(args.employee_id)
    if not speaker:
        logger.error(f"Спикер '{args.employee_id}' не найден")
        sys.exit(1)

    samples = repo.get_samples_by_employee_id(args.employee_id, active_only=not args.all)
    logger.info(f"Образцы: {speaker['full_name']} ({len(samples)} шт.)")
    for s in samples:
        status = "✅" if s['is_active'] else "❌"
        logger.info(f"  ID:{s['id']} | {format_duration(s['duration_sec'])} | {s['sample_rate']}Гц | {status}")

def cmd_deactivate(args, repo: SpeakerRepository, logger):
    sample = repo.get_sample_by_id(args.sample_id)
    if not sample:
        logger.error(f"Образец ID={args.sample_id} не найден")
        sys.exit(1)
    if not args.force and input(f"Деактивировать образец {sample['file_path']}? (да/нет): ").strip().lower() not in ['да', 'y']:
        return
    if repo.deactivate_sample(args.sample_id):
        logger.info(f"✅ Образец ID={args.sample_id} деактивирован")

def cmd_activate(args, repo: SpeakerRepository, logger):
    sample = repo.get_sample_by_id(args.sample_id)
    if not sample:
        logger.error(f"Образец ID={args.sample_id} не найден")
        sys.exit(1)
    if repo.activate_sample(args.sample_id):
        logger.info(f"✅ Образец ID={args.sample_id} активирован")
    else:
        logger.info("Образец уже активен или не найден")

def main():
    setup_root_logger(logs_dir=str(config.LOGS_DIR))
    logger = get_logger(name="sample_manager", log_file=str(config.LOGS_DIR / "sample_manager.log"))
    parser = argparse.ArgumentParser(description="Управление образцами")
    subparsers = parser.add_subparsers(dest='command')

    add_p = subparsers.add_parser('add')
    add_p.add_argument('employee_id')
    add_p.add_argument('--audio', nargs='+', type=Path)
    add_p.add_argument('--audio-dir', type=Path)
    add_p.add_argument('--recorded-at', type=lambda d: datetime.strptime(d, '%Y-%m-%d').date())

    list_p = subparsers.add_parser('list')
    list_p.add_argument('employee_id')
    list_p.add_argument('--all', action='store_true')

    deact_p = subparsers.add_parser('deactivate')
    deact_p.add_argument('sample_id', type=int)
    deact_p.add_argument('--force', action='store_true')

    act_p = subparsers.add_parser('activate')
    act_p.add_argument('sample_id', type=int)
    act_p.add_argument('--force', action='store_true')

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(1)

    init_db()
    with get_db_session() as session:
        repo = SpeakerRepository(session)
        service = SpeakerService(repo)
        
        if args.command == 'add': cmd_add(args, service, logger)
        elif args.command == 'list': cmd_list(args, repo, logger)
        elif args.command == 'deactivate': cmd_deactivate(args, repo, logger)
        elif args.command == 'activate': cmd_activate(args, repo, logger)

if __name__ == "__main__":
    main()