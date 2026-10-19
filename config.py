from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).parent.resolve()

load_dotenv(dotenv_path=PROJECT_ROOT / ".env", override=False)

# Основные папки
DATA_DIR = PROJECT_ROOT / 'data'
LOGS_DIR = PROJECT_ROOT / 'logs'

# Данные
RAW_DIR = DATA_DIR / 'raw'
DOCS_RAW_DIR = RAW_DIR / 'docs'

# Обработанные данные
PROCESSED_DIR = DATA_DIR / 'processed'

# База данных спикеров
SPIKER_DB_DIR = DATA_DIR / 'spiker_db'
SPIKER_AUDIO_DIR = SPIKER_DB_DIR / 'audio_samples'
SPIKER_DB_FILE = SPIKER_DB_DIR / 'metadata.db'
SPIKER_CONFIG_FILE = SPIKER_DB_DIR / 'config.yaml'
