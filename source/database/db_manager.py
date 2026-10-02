import logging
from contextlib import contextmanager
from pathlib import Path
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.engine import Engine

import config
from .models import Base

logger = logging.getLogger(__name__)

config.SPIKER_DB_FILE.parent.mkdir(parents=True, exist_ok=True)

DATABASE_URL = f"sqlite:///{config.SPIKER_DB_FILE}"

engine = create_engine(
    DATABASE_URL, 
    connect_args={"check_same_thread": False},
    echo=False
)

# Включаем внешние ключи в SQLite (критически важно для cascade delete)
@event.listens_for(Engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@contextmanager
def get_db_session():
    """Контекстный менеджер для безопасного получения сессии."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
        logger.debug("Транзакция успешно завершена (commit)")
    except Exception as e:
        db.rollback()
        logger.error(f"Транзакция отменена (rollback): {e}")
        raise
    finally:
        db.close()


def init_db() -> None:
    """Создает все таблицы, если их еще не существует."""
    logger.info(f"Инициализация БД: {config.SPIKER_DB_FILE}")
    Base.metadata.create_all(bind=engine)
    logger.info("Схема базы данных успешно инициализирована")