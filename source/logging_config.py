import logging
from pathlib import Path

# Глобальный флаг для предотвращения повторной настройки корневого логгера
_ROOT_LOGGER_CONFIGURED = False


def setup_logging(level: int = logging.INFO) -> None:
    """CLI logging without modifying LogRecords shared with file handlers."""
    logging.basicConfig(level=level, format='%(asctime)s | %(levelname)s | %(name)s | %(message)s')

def setup_root_logger(logs_dir: str = "logs") -> None:
    """
    Настраивает корневой логгер ОДИН РАЗ для всего приложения.
    Добавляет консольный хэндлер с цветами для удобства отладки.
    """
    global _ROOT_LOGGER_CONFIGURED
    if _ROOT_LOGGER_CONFIGURED:
        return
    
    logs_dir = Path(logs_dir)
    logs_dir.mkdir(parents=True, exist_ok=True)
    
    # Корневой логгер — минимальный уровень DEBUG
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG)
    
    # Очищаем существующие хэндлеры
    if root_logger.handlers:
        root_logger.handlers.clear()
    
    # === Консольный хэндлер с цветами ===
    class ColoredFormatter(logging.Formatter):
        COLORS = {
            'DEBUG': '\033[36m',    # Cyan
            'INFO': '\033[32m',     # Green
            'WARNING': '\033[33m',  # Yellow
            'ERROR': '\033[31m',    # Red
            'CRITICAL': '\033[35m', # Magenta
            'RESET': '\033[0m'
        }
        
        def format(self, record):
            levelname = record.levelname
            if levelname in self.COLORS:
                record.levelname = f"{self.COLORS[levelname]}{levelname}{self.COLORS['RESET']}"
                # Применяем цвет к сообщению только если оно не начинается с отступа (для многострочных логов)
                if not str(record.msg).startswith(' '):
                    record.msg = f"{self.COLORS[levelname]}{record.msg}{self.COLORS['RESET']}"
            return super().format(record)
    
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_formatter = ColoredFormatter(
        '%(asctime)s | %(levelname)-18s | %(message)s',
        datefmt='%H:%M:%S'
    )
    console_handler.setFormatter(console_formatter)
    root_logger.addHandler(console_handler)
    
    _ROOT_LOGGER_CONFIGURED = True
    logging.info("Корневой логгер настроен (консоль + цвета)")


def get_logger(name: str, log_file: str, level: int = logging.INFO, mode: str = 'w') -> logging.Logger:
    """ Создаёт или возвращает настроенный логгер для конкретного модуля/этапа. """
    
    setup_root_logger()
    
    logger = logging.getLogger(name)
    logger.setLevel(level)
    
    log_path = Path(log_file).resolve()
    if any(
        isinstance(h, logging.FileHandler) and Path(h.baseFilename).resolve() == log_path
        for h in logger.handlers
    ):
        return logger
    
    log_path.parent.mkdir(parents=True, exist_ok=True)
    
    # Форматтер БЕЗ параметра encoding (его нет в Formatter!)
    file_formatter = logging.Formatter(
        '%(asctime)s -- %(levelname)s -- [%(name)s] -- %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    
    file_handler = logging.FileHandler(
        log_path,
        mode=mode,
        encoding='utf-8'
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(file_formatter)
    
    logger.addHandler(file_handler)
    
    logger.propagate = True
    
    return logger
