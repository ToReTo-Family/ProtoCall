"""
Скрипт подготовки датасета для обучения модели диаризации речи.

Объединяет ВСЕ аудиофайлы из подпапок, указанных в config.RZD_LABELING_DIR,
в ОДИН аудиофайл и ОДИН CSV файл с корректными временными метками.

Результат сохраняется в config.RZD_RESULTS_DIR.
Логи сохраняются в config.LOGS_DIR.
"""

import sys
import csv
import re
from pathlib import Path
from typing import List
import logging
import soundfile as sf
import numpy as np
from pydantic import BaseModel, Field, field_validator, model_validator, ValidationError


PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import LOGS_DIR, RZD_LABELING_DIR, RZD_RESULTS_DIR
from source.logging_config import get_logger, setup_root_logger


# =============================================================================
# 1. Pydantic модели для валидации данных
# =============================================================================

class TimeRange(BaseModel):
    """Валидация временного диапазона."""
    start_str: str = Field(..., description="Время начала в формате HH:MM:SS.mmm")
    start_sec: float = Field(..., description="Время начала в секундах")
    end_str: str = Field(..., description="Время конца в формате HH:MM:SS.mmm")
    end_sec: float = Field(..., description="Время конца в секундах")

    @field_validator('start_str', 'end_str')
    @classmethod
    def validate_time_format(cls, v: str) -> str:
        v = v.strip()
        if re.match(r'^\d{1,2}:\d{2}:\d{2}\.\d{1,3}$', v) or re.match(r'^\d{1,2}:\d{2}\.\d{1,3}$', v):
            return v
        raise ValueError(f"Неверный формат времени: '{v}'. Ожидается HH:MM:SS.mmm или MM:SS.mmm")

    @field_validator('start_sec', 'end_sec')
    @classmethod
    def validate_non_negative(cls, v: float) -> float:
        if v < 0:
            raise ValueError(f"Время не может быть отрицательным: {v}")
        return v

    @model_validator(mode='after')
    def validate_time_order(self) -> 'TimeRange':
        if self.end_sec < self.start_sec:
            raise ValueError(f"Время конца ({self.end_sec}) меньше времени начала ({self.start_sec})")
        return self


class TranscriptRow(BaseModel):
    """Строка транскрипции для спикера."""
    speaker_label: str = Field(..., description="Метка спикера (например, Спикер1)")
    time_range: TimeRange = Field(..., description="Временной диапазон")
    text: str = Field(..., description="Текст транскрипции")
    source_file: str = Field(..., description="Имя исходного wav файла")
    source_folder: str = Field(..., description="Имя папки в raw/")

    @field_validator('speaker_label')
    @classmethod
    def validate_speaker_label(cls, v: str) -> str:
        v = v.strip()
        if not v.startswith("Спикер"):
            raise ValueError(f"Метка должна начинаться с 'Спикер': '{v}'")
        return v

    @field_validator('text')
    @classmethod
    def validate_non_empty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Текст транскрипции не может быть пустым")
        return v


class AudioSegment(BaseModel):
    """Аудиосегмент с привязанной транскрипцией."""
    wav_path: Path = Field(..., description="Путь к wav файлу")
    duration_sec: float = Field(..., description="Длительность в секундах")
    transcript_rows: List[TranscriptRow] = Field(..., description="Список строк транскрипции")
    folder_name: str = Field(..., description="Имя папки источника")

    @field_validator('duration_sec')
    @classmethod
    def validate_positive_duration(cls, v: float) -> float:
        if v <= 0:
            raise ValueError(f"Длительность должна быть положительной: {v}")
        return v


# =============================================================================
# 2. Утилиты
# =============================================================================

def time_str_to_seconds(time_str: str) -> float:
    """Преобразует строку времени в секунды."""
    parts = time_str.strip().split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    elif len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    return float(time_str)


def seconds_to_time_str(seconds: float) -> str:
    """Преобразует секунды в строку 'HH:MM:SS.mmm'."""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}"


# =============================================================================
# 3. Обработка данных
# =============================================================================

def parse_transcript_csv(csv_path: Path, folder_name: str, wav_filename: str, logger: logging.Logger) -> List[TranscriptRow]:
    """Парсит CSV-файл транскрипции с валидацией через Pydantic."""
    rows: List[TranscriptRow] = []
    validation_errors_count = 0

    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.reader(f)
        for row_num, row in enumerate(reader, start=1):
            try:
                if len(row) < 9:
                    continue

                col_a = row[0].strip()
                if not col_a.startswith("Спикер"):
                    continue

                start_str = row[2].strip()
                start_sec_str = row[3].strip()
                end_str = row[4].strip()
                end_sec_str = row[5].strip()
                text = row[8].strip()

                start_sec = float(start_sec_str) if start_sec_str else time_str_to_seconds(start_str)
                end_sec = float(end_sec_str) if end_sec_str else time_str_to_seconds(end_str)

                transcript_row = TranscriptRow(
                    speaker_label=col_a,
                    time_range=TimeRange(
                        start_str=start_str,
                        start_sec=start_sec,
                        end_str=end_str,
                        end_sec=end_sec,
                    ),
                    text=text,
                    source_file=wav_filename,
                    source_folder=folder_name,
                )
                rows.append(transcript_row)

            except ValidationError as e:
                validation_errors_count += 1
                logger.debug(f"Пропуск строки {row_num} в {csv_path.name}: {e.errors()[0]['msg']}")
            except Exception as e:
                logger.warning(f"Непредвиденная ошибка парсинга строки {row_num} в {csv_path.name}: {str(e)}")

    if validation_errors_count > 0:
        logger.debug(f"Файл {csv_path.name}: пропущено строк из-за валидации: {validation_errors_count}")

    return rows


def get_audio_duration(wav_path: Path) -> float:
    """Возвращает длительность аудиофайла в секундах."""
    info = sf.info(str(wav_path))
    return info.duration


def concatenate_audio_files(wav_paths: List[Path], output_path: Path, sample_rate: int = 16000, logger: logging.Logger = None) -> List[float]:
    """Склеивает список wav-файлов в один."""
    all_audio = []
    durations = []
    total_files = len(wav_paths)

    for i, wav_path in enumerate(wav_paths):
        data, sr = sf.read(str(wav_path))

        # Приведение к моно
        if len(data.shape) > 1:
            data = data.mean(axis=1)

        # Ресэмплинг если нужно
        if sr != sample_rate:
            duration = len(data) / sr
            num_samples = int(duration * sample_rate)
            indices = np.linspace(0, len(data) - 1, num_samples)
            data = np.interp(indices, np.arange(len(data)), data).astype(data.dtype)

        duration_sec = len(data) / sample_rate
        durations.append(duration_sec)
        all_audio.append(data)
        
        if (i + 1) % 10 == 0 or i == total_files - 1:
            logger.info(f"Обработано аудиофайлов: {i + 1}/{total_files}")

    logger.info("Объединение аудио массивов в памяти...")
    combined_audio = np.concatenate(all_audio)

    logger.info(f"Сохранение объединенного аудио: {output_path}")
    sf.write(str(output_path), combined_audio, sample_rate)

    return durations


def build_combined_csv(all_segments: List[AudioSegment], durations: List[float], output_csv_path: Path, logger: logging.Logger) -> int:
    """Создаёт объединённый CSV с корректно сдвинутыми временными метками."""
    csv_rows = []
    cumulative_offset = 0.0

    for segment, duration in zip(all_segments, durations):
        for row in segment.transcript_rows:
            new_start = row.time_range.start_sec + cumulative_offset
            new_end = row.time_range.end_sec + cumulative_offset

            csv_rows.append({
                "speaker": row.speaker_label,
                "start_str": seconds_to_time_str(new_start),
                "start_sec": round(new_start, 3),
                "end_str": seconds_to_time_str(new_end),
                "end_sec": round(new_end, 3),
                "text": row.text,
                "source_file": row.source_file,
                "source_folder": row.source_folder,
            })
        cumulative_offset += duration

    fieldnames = ["speaker", "start_str", "start_sec", "end_str", "end_sec", "text", "source_file", "source_folder"]

    with open(output_csv_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(csv_rows)

    logger.info(f"Сохранён объединенный CSV: {output_csv_path} ({len(csv_rows)} строк)")
    return len(csv_rows)


# =============================================================================
# 4. Основная логика
# =============================================================================

def main():
    # 1. Инициализация логгера
    setup_root_logger(logs_dir=str(LOGS_DIR))
    logger = get_logger(
        name="dataset_preparer", 
        log_file=str(LOGS_DIR / "dataset_preparer.log"), 
        level=logging.INFO
    )
    
    logger.info("=" * 70)
    logger.info("ЗАПУСК СКРИПТА ПОДГОТОВКИ ДАТАСЕТА")
    logger.info(f"Исходная директория: {RZD_LABELING_DIR}")
    logger.info(f"Директория результата: {RZD_RESULTS_DIR}")
    logger.info("=" * 70)

    # 2. Проверка существования директорий
    if not RZD_LABELING_DIR.exists():
        logger.error(f"❌ Исходная директория не найдена: {RZD_LABELING_DIR}")
        sys.exit(1)

    RZD_RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    # 3. Сбор данных
    subfolders = sorted([
        d for d in RZD_LABELING_DIR.iterdir()
        if d.is_dir() and not d.name.startswith(".")
    ])

    logger.info(f"Найдено подпапок для обработки: {len(subfolders)}")

    all_segments: List[AudioSegment] = []
    total_wavs_found = 0
    total_wavs_valid = 0

    for folder in subfolders:
        audio_dir = folder / "audio"
        transcripts_dir = folder / "transcripts"

        if not audio_dir.exists():
            logger.warning(f"Пропуск '{folder.name}': нет папки 'audio'")
            continue
        if not transcripts_dir.exists():
            logger.warning(f"Пропуск '{folder.name}': нет папки 'transcripts'")
            continue

        wav_files = sorted(audio_dir.glob("*.wav"))
        total_wavs_found += len(wav_files)
        logger.debug(f"Обработка папки '{folder.name}': найдено {len(wav_files)} wav файлов")

        for wav_path in wav_files:
            stem = wav_path.stem
            csv_path = transcripts_dir / f"{stem}.csv"

            if not csv_path.exists():
                logger.debug(f"Пропуск '{wav_path.name}': отсутствует парный CSV файл")
                continue

            transcript_rows = parse_transcript_csv(csv_path, folder.name, wav_path.name, logger)
            
            if not transcript_rows:
                logger.debug(f"Пропуск '{wav_path.name}': CSV не содержит валидных строк спикеров")
                continue

            try:
                duration = get_audio_duration(wav_path)
                segment = AudioSegment(
                    wav_path=wav_path,
                    duration_sec=duration,
                    transcript_rows=transcript_rows,
                    folder_name=folder.name,
                )
                all_segments.append(segment)
                total_wavs_valid += 1
            except ValidationError as e:
                logger.warning(f"Ошибка валидации сегмента {wav_path.name}: {e.errors()[0]['msg']}")
            except Exception as e:
                logger.error(f"Критическая ошибка при обработке {wav_path.name}: {str(e)}")

    if not all_segments:
        logger.error("❌ Нет валидных сегментов для обработки. Проверьте исходные данные.")
        sys.exit(1)

    logger.info("-" * 70)
    logger.info(f"СТАТИСТИКА СБОРА ДАННЫХ:")
    logger.info(f"  Найдено wav файлов: {total_wavs_found}")
    logger.info(f"  Успешно валидировано сегментов: {total_wavs_valid}")
    logger.info(f"  Обработано папок: {len(subfolders)}")
    logger.info("-" * 70)

    # 4. Сортировка и обработка
    all_segments.sort(key=lambda s: (s.folder_name, s.wav_path.name))
    wav_paths = [seg.wav_path for seg in all_segments]

    logger.info("Начало склеивания аудиофайлов...")
    combined_wav_path = RZD_RESULTS_DIR / "combined.wav"
    durations = concatenate_audio_files(wav_paths, combined_wav_path, logger=logger)
    
    total_duration = sum(durations)
    logger.info(f"✅ Аудио успешно создано. Длительность: {total_duration / 60:.2f} мин ({total_duration:.2f} сек)")

    logger.info("Начало формирования объединенного CSV...")
    combined_csv_path = RZD_RESULTS_DIR / "combined.csv"
    total_rows = build_combined_csv(all_segments, durations, combined_csv_path, logger)
    
    # 5. Финальный отчет
    logger.info("=" * 70)
    logger.info("✅ ПОДГОТОВКА ДАТАСЕТА УСПЕШНО ЗАВЕРШЕНА!")
    logger.info(f"  🎵 Аудио: {combined_wav_path}")
    logger.info(f"  📄 CSV:   {combined_csv_path}")
    logger.info(f"  ⏱  Длительность: {total_duration / 3600:.2f} ч ({total_duration / 60:.2f} мин)")
    logger.info(f"  📝 Строк транскрипции: {total_rows}")
    logger.info("=" * 70)


if __name__ == "__main__":
    main()