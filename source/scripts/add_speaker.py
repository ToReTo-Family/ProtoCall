import sys
import argparse
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import config
from source.logging_config import setup_root_logger, get_logger
from source.database.db_manager import init_db, get_db_session
from source.database.speaker_repository import SpeakerRepository
from source.services.speaker_service import SpeakerService
from source.models.speaker_models import SpeakerCreate

def format_duration(seconds: float) -> str:
    if seconds < 60: return f"{seconds:.1f} сек"
    elif seconds < 3600: return f"{seconds / 60:.1f} мин"
    else: return f"{int(seconds // 3600)} ч {int((seconds % 3600) // 60)} мин"

def main():
    setup_root_logger(logs_dir=str(config.LOGS_DIR))
    logger = get_logger(name="add_speaker", log_file=str(config.LOGS_DIR / "add_speaker.log"))

    parser = argparse.ArgumentParser(description="Добавление нового спикера с аудиофайлами")
    parser.add_argument('--employee-id', required=True, help='Табельный номер')
    parser.add_argument('--full-name', required=True, help='ФИО')
    parser.add_argument('--position', help='Должность')
    parser.add_argument('--department', help='Отдел')
    parser.add_argument('--audio', nargs='+', type=Path, help='Аудиофайлы и/или папки')
    parser.add_argument('--audio-dir', type=Path, help='Папка с аудио')
    args = parser.parse_args()

    audio_sources = []
    if args.audio: audio_sources.extend(args.audio)
    if args.audio_dir: audio_sources.append(args.audio_dir)

    if not audio_sources or not all(source.exists() for source in audio_sources):
        logger.error("Необходимо указать существующие источники аудио.")
        sys.exit(1)

    init_db()
    with get_db_session() as session:
        repo = SpeakerRepository(session)
        service = SpeakerService(repo)
        speaker = SpeakerCreate(employee_id=args.employee_id, full_name=args.full_name, position=args.position, department=args.department)

        try:
            profile, report = service.add_speaker_with_audio(speaker=speaker, audio_sources=audio_sources)
            logger.info(f"✅ Спикер успешно добавлен! ID: {profile.speaker.id}, Длительность: {format_duration(profile.total_audio_duration)}")
            if report.has_transformations():
                logger.info("\n📊 ОТЧЁТ:\n" + report.get_summary())
        except Exception as e:
            logger.error(f"Ошибка: {e}")
            sys.exit(1)

if __name__ == "__main__":
    main()