from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.resolve()

# Основные папки
DATA_DIR = PROJECT_ROOT / 'data'
LOGS_DIR = PROJECT_ROOT / 'logs'

# Данные
RAW_DIR = DATA_DIR / 'raw'
DOCS_RAW_DIR = RAW_DIR / 'docs'
RZD_LABELING_DIR = RAW_DIR / 'rzd_labeling'

# Обработанные данные
PROCESSED_DIR = DATA_DIR / 'processed'
RZD_RESULTS_DIR = PROCESSED_DIR / 'rzd_results'

# База данных спикеров
SPIKER_DB_DIR = DATA_DIR / 'spiker_db'
SPIKER_AUDIO_DIR = SPIKER_DB_DIR / 'audio_samples'
SPIKER_DB_FILE = SPIKER_DB_DIR / 'metadata.db'
SPIKER_CONFIG_FILE = SPIKER_DB_DIR / 'config.yaml'
