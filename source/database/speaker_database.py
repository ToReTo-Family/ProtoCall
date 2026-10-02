"""
Модуль для работы с SQLite базой данных спикеров.
"""

import sqlite3
from pathlib import Path
from typing import Optional, List, Dict, Any
from contextlib import contextmanager
from datetime import datetime
import logging

from source.models.speaker_models import (
    SpeakerCreate, SpeakerUpdate, VoiceSampleCreate
)


class SpeakerDatabase:
    """Класс-обёртка над SQLite для управления данными спикеров."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.logger = logging.getLogger(self.__class__.__name__)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.logger.info(f"Инициализация базы данных: {self.db_path}")

    @contextmanager
    def get_connection(self):
        """Контекстный менеджер для безопасного подключения к БД."""
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
            self.logger.debug("Транзакция успешно завершена (commit)")
        except Exception as e:
            conn.rollback()
            self.logger.error(f"Транзакция отменена (rollback): {e}")
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        """Создаёт таблицы и индексы если они ещё не существуют."""
        with self.get_connection() as conn:
            cursor = conn.cursor()

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS speakers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    employee_id VARCHAR(50) UNIQUE NOT NULL,
                    full_name VARCHAR(200) NOT NULL,
                    position VARCHAR(200),
                    department VARCHAR(100),
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS voice_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    speaker_id INTEGER NOT NULL,
                    file_path VARCHAR(500) NOT NULL,
                    duration_sec REAL NOT NULL,
                    sample_rate INTEGER NOT NULL,
                    channels INTEGER NOT NULL DEFAULT 1,
                    recorded_at DATE,
                    is_active BOOLEAN DEFAULT 1,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (speaker_id) REFERENCES speakers(id) ON DELETE CASCADE
                )
            """)

            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_speakers_employee_id 
                ON speakers(employee_id)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_voice_samples_speaker_id 
                ON voice_samples(speaker_id)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_voice_samples_active 
                ON voice_samples(speaker_id, is_active)
            """)

            self.logger.info("Схема базы данных инициализирована")

    # =========================================================================
    # Работа со спикерами
    # =========================================================================

    def create_speaker(self, speaker: SpeakerCreate) -> int:
        """Создаёт нового спикера в БД. Возвращает ID."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO speakers (employee_id, full_name, position, department)
                VALUES (?, ?, ?, ?)
            """, (
                speaker.employee_id,
                speaker.full_name,
                speaker.position,
                speaker.department
            ))
            speaker_id = cursor.lastrowid
            self.logger.info(f"Создан спикер ID={speaker_id}: {speaker.full_name} ({speaker.employee_id})")
            return speaker_id

    def get_speaker_by_id(self, speaker_id: int) -> Optional[Dict[str, Any]]:
        """Получает спикера по внутреннему ID."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM speakers WHERE id = ?", (speaker_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_speaker_by_employee_id(self, employee_id: str) -> Optional[Dict[str, Any]]:
        """Получает спикера по табельному номеру."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM speakers WHERE employee_id = ?", 
                (employee_id.upper(),)
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_all_speakers(self) -> List[Dict[str, Any]]:
        """Возвращает список всех спикеров."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM speakers ORDER BY full_name")
            return [dict(row) for row in cursor.fetchall()]

    def update_speaker_by_employee_id(self, employee_id: str, update: SpeakerUpdate) -> bool:
        """Обновляет данные спикера по табельному номеру."""
        update_data = update.model_dump(exclude_none=True)
        if not update_data:
            self.logger.warning("Пустой объект обновления — ничего не делаем")
            return False

        set_clause = ", ".join(f"{k} = ?" for k in update_data.keys())
        set_clause += ", updated_at = CURRENT_TIMESTAMP"
        values = list(update_data.values()) + [employee_id.upper()]

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"UPDATE speakers SET {set_clause} WHERE employee_id = ?",
                values
            )
            updated = cursor.rowcount > 0
            if updated:
                self.logger.info(f"Обновлён спикер {employee_id}: {update_data}")
            else:
                self.logger.warning(f"Спикер {employee_id} не найден для обновления")
            return updated

    def delete_speaker_by_employee_id(self, employee_id: str) -> bool:
        """Удаляет спикера и все его образцы по табельному номеру."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM speakers WHERE employee_id = ?", (employee_id.upper(),))
            deleted = cursor.rowcount > 0
            if deleted:
                self.logger.info(f"Удалён спикер {employee_id} и все его образцы")
            return deleted

    # =========================================================================
    # Работа с образцами голоса
    # =========================================================================

    def add_voice_sample(self, sample: VoiceSampleCreate) -> int:
        """Добавляет новый образец голоса для спикера."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO voice_samples 
                (speaker_id, file_path, duration_sec, sample_rate, channels, recorded_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                sample.speaker_id,
                sample.file_path,
                sample.duration_sec,
                sample.sample_rate,
                sample.channels,
                sample.recorded_at
            ))
            sample_id = cursor.lastrowid
            self.logger.info(
                f"Добавлен образец ID={sample_id} для спикера ID={sample.speaker_id}"
            )
            return sample_id

    def get_speaker_samples(
        self, 
        speaker_id: int, 
        active_only: bool = True
    ) -> List[Dict[str, Any]]:
        """Возвращает все образцы голоса спикера по его ID."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if active_only:
                cursor.execute("""
                    SELECT * FROM voice_samples 
                    WHERE speaker_id = ? AND is_active = 1
                    ORDER BY created_at
                """, (speaker_id,))
            else:
                cursor.execute("""
                    SELECT * FROM voice_samples 
                    WHERE speaker_id = ?
                    ORDER BY created_at
                """, (speaker_id,))
            return [dict(row) for row in cursor.fetchall()]

    def get_samples_by_employee_id(
        self,
        employee_id: str,
        active_only: bool = True
    ) -> List[Dict[str, Any]]:
        """Возвращает все образцы голоса спикера по табельному номеру."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if active_only:
                cursor.execute("""
                    SELECT vs.* FROM voice_samples vs
                    JOIN speakers s ON vs.speaker_id = s.id
                    WHERE s.employee_id = ? AND vs.is_active = 1
                    ORDER BY vs.created_at
                """, (employee_id.upper(),))
            else:
                cursor.execute("""
                    SELECT vs.* FROM voice_samples vs
                    JOIN speakers s ON vs.speaker_id = s.id
                    WHERE s.employee_id = ?
                    ORDER BY vs.created_at
                """, (employee_id.upper(),))
            return [dict(row) for row in cursor.fetchall()]

    def deactivate_sample(self, sample_id: int) -> bool:
        """Помечает образец как неактивный (мягкое удаление)."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE voice_samples SET is_active = 0 WHERE id = ?", 
                (sample_id,)
            )
            return cursor.rowcount > 0

    def activate_sample(self, sample_id: int) -> bool:
        """Восстанавливает деактивированный образец."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            
            cursor.execute(
                "SELECT is_active FROM voice_samples WHERE id = ?", 
                (sample_id,)
            )
            row = cursor.fetchone()
            
            if not row:
                self.logger.warning(f"Образец ID={sample_id} не найден")
                return False
            
            if row['is_active']:
                self.logger.warning(f"Образец ID={sample_id} уже активен")
                return False
            
            cursor.execute(
                "UPDATE voice_samples SET is_active = 1 WHERE id = ?", 
                (sample_id,)
            )
            activated = cursor.rowcount > 0
            
            if activated:
                self.logger.info(f"Образец ID={sample_id} восстановлен (активирован)")
            
            return activated

    def get_sample_by_id(self, sample_id: int) -> Optional[Dict[str, Any]]:
        """Получает образец по ID с информацией о спикере."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT vs.*, s.full_name, s.employee_id
                FROM voice_samples vs
                JOIN speakers s ON vs.speaker_id = s.id
                WHERE vs.id = ?
            """, (sample_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    # =========================================================================
    # Аналитика и статистика
    # =========================================================================

    def get_speaker_stats(self, speaker_id: int) -> Dict[str, Any]:
        """Возвращает статистику по спикеру."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT 
                    COUNT(*) as sample_count,
                    COALESCE(SUM(duration_sec), 0) as total_duration,
                    COALESCE(AVG(duration_sec), 0) as avg_duration,
                    MIN(recorded_at) as first_record,
                    MAX(recorded_at) as last_record
                FROM voice_samples
                WHERE speaker_id = ? AND is_active = 1
            """, (speaker_id,))
            row = cursor.fetchone()
            return dict(row) if row else {}

    def get_db_summary(self) -> Dict[str, Any]:
        """Общая статистика по всей базе данных."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            
            cursor.execute("SELECT COUNT(*) as total_speakers FROM speakers")
            total_speakers = cursor.fetchone()['total_speakers']
            
            cursor.execute("""
                SELECT COUNT(*) as total_samples, 
                       COALESCE(SUM(duration_sec), 0) as total_duration
                FROM voice_samples WHERE is_active = 1
            """)
            samples_row = cursor.fetchone()
            
            return {
                'total_speakers': total_speakers,
                'total_samples': samples_row['total_samples'],
                'total_duration_sec': samples_row['total_duration'],
                'total_duration_min': round(samples_row['total_duration'] / 60, 2)
            }