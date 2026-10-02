import sys
import json
import csv
import argparse
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import config
from source.logging_config import setup_root_logger, get_logger
from source.database.db_manager import init_db, get_db_session
from source.database.speaker_repository import SpeakerRepository

def format_duration(seconds: float) -> str:
    if seconds < 60: return f"{seconds:.1f} сек"
    elif seconds < 3600: return f"{seconds / 60:.1f} мин"
    else: return f"{int(seconds // 3600)} ч {int((seconds % 3600) // 60)} мин"

def cmd_stats(args, repo: SpeakerRepository, logger):
    stats = repo.get_db_summary()
    logger.info(f"Всего спикеров: {stats['total_speakers']} | Образцов: {stats['total_samples']} | Длительность: {format_duration(stats['total_duration_sec'])}")

def cmd_export(args, repo: SpeakerRepository, logger):
    speakers = repo.get_all_speakers()
    if not speakers:
        logger.info("База данных пуста.")
        return

    output_path = args.output or Path(f"speakers_export.{args.format}")
    if args.format == 'json':
        data = []
        for s in speakers:
            profile_data = dict(s)
            profile_data['voice_samples'] = repo.get_samples_by_employee_id(s['employee_id'], active_only=True)
            data.append(profile_data)
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2, default=str)
    elif args.format == 'csv':
        with open(output_path, 'w', encoding='utf-8', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['employee_id', 'full_name', 'position', 'department', 'sample_count', 'total_duration_sec'])
            for s in speakers:
                stats = repo.get_speaker_stats(s['id'])
                writer.writerow([s['employee_id'], s['full_name'], s.get('position', ''), s.get('department', ''), stats.get('sample_count', 0), stats.get('total_duration', 0)])
    logger.info(f"✅ Экспортировано в {output_path}")

def main():
    setup_root_logger(logs_dir=str(config.LOGS_DIR))
    logger = get_logger(name="db_tools", log_file=str(config.LOGS_DIR / "db_tools.log"))
    parser = argparse.ArgumentParser(description="Утилиты для работы с БД")
    subparsers = parser.add_subparsers(dest='command')
    subparsers.add_parser('stats', help='Статистика БД')
    export_parser = subparsers.add_parser('export', help='Экспорт данных')
    export_parser.add_argument('--format', choices=['json', 'csv'], default='json')
    export_parser.add_argument('--output', type=Path)
    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    init_db()
    with get_db_session() as session:
        repo = SpeakerRepository(session)
        if args.command == 'stats': cmd_stats(args, repo, logger)
        elif args.command == 'export': cmd_export(args, repo, logger)

if __name__ == "__main__":
    main()