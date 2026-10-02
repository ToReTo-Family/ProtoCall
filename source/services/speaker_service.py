import shutil
import logging
from pathlib import Path
from typing import Optional, List, Tuple
from datetime import date
import soundfile as sf
import numpy as np

import config
from source.configs.speaker_config import spiker_cfg
from source.models.speaker_models import (
    SpeakerCreate, VoiceSampleCreate, SpeakerProfile, Speaker, VoiceSample
)
from source.database.speaker_repository import SpeakerRepository


class AudioProcessingReport:
    def __init__(self):
        self.files_processed: List[str] = []
        self.resampled_files: List[str] = []
        self.converted_to_mono: List[str] = []
        self.merged_files: List[str] = []
        self.errors: List[str] = []
        self.total_input_files: int = 0
        self.final_duration_sec: float = 0.0
        self.final_sample_rate: int = 0
        self.final_channels: int = 0

    def add_file_processed(self, filename: str): self.files_processed.append(filename)
    def add_resampled(self, filename: str, original_sr: int): self.resampled_files.append(f"{filename} (было {original_sr} Гц → стало {spiker_cfg.target_sample_rate} Гц)")
    def add_converted_to_mono(self, filename: str, original_channels: int): self.converted_to_mono.append(f"{filename} (было {original_channels} каналов → стало 1)")
    def add_merged(self, count: int): self.merged_files.append(f"Объединено {count} файлов в один")
    def add_error(self, error: str): self.errors.append(error)

    def has_transformations(self) -> bool:
        return bool(self.resampled_files or self.converted_to_mono or self.merged_files)

    def get_summary(self) -> str:
        lines = [f"📊 Обработано файлов: {self.total_input_files}"]
        if self.resampled_files:
            lines.append(f"🔄 Ресэмплинг ({len(self.resampled_files)} файлов):")
            lines.extend([f"   • {item}" for item in self.resampled_files])
        if self.converted_to_mono:
            lines.append(f"🔊 Конвертация в моно ({len(self.converted_to_mono)} файлов):")
            lines.extend([f"   • {item}" for item in self.converted_to_mono])
        if self.merged_files:
            lines.append(f"🔗 Объединение:")
            lines.extend([f"   • {item}" for item in self.merged_files])
        if self.errors:
            lines.append(f"❌ Ошибки ({len(self.errors)}):")
            lines.extend([f"   • {item}" for item in self.errors])
        lines.append(f"✅ Итог: {self.final_duration_sec:.1f} сек, {self.final_sample_rate} Гц, {self.final_channels} канал(ов)")
        return "\n".join(lines)


class SpeakerService:
    def __init__(self, repo: SpeakerRepository):
        self.repo = repo
        self.audio_dir = spiker_cfg.get_audio_dir()
        self.logger = logging.getLogger(self.__class__.__name__)
        self.audio_dir.mkdir(parents=True, exist_ok=True)

    def _collect_audio_files(self, sources: List[Path]) -> List[Path]:
        collected = []
        for source in sources:
            if not source.exists():
                raise ValueError(f"Источник не найден: {source}")
            if source.is_file():
                if not spiker_cfg.is_format_allowed(source):
                    raise ValueError(f"Неподдерживаемый формат: {source.suffix}. Разрешены: {', '.join(spiker_cfg.allowed_formats)}")
                collected.append(source)
            elif source.is_dir():
                for ext in spiker_cfg.allowed_formats:
                    collected.extend(sorted(source.rglob(f"*{ext}")))
            else:
                raise ValueError(f"Неизвестный тип источника: {source}")
        collected.sort()
        return collected

    def _process_audio_file(self, file_path: Path, report: AudioProcessingReport) -> Tuple[np.ndarray, int]:
        data, sr = sf.read(str(file_path))
        original_sr = sr
        original_channels = data.ndim if hasattr(data, 'ndim') else (1 if len(data.shape) == 1 else data.shape[1])
        
        if len(data.shape) > 1 and data.shape[1] > 1:
            data = data.mean(axis=1)
            report.add_converted_to_mono(file_path.name, data.shape[1] if len(data.shape) > 1 else original_channels)
        
        if sr != spiker_cfg.target_sample_rate:
            duration = len(data) / sr
            num_samples = int(duration * spiker_cfg.target_sample_rate)
            indices = np.linspace(0, len(data) - 1, num_samples)
            data = np.interp(indices, np.arange(len(data)), data).astype(data.dtype)
            sr = spiker_cfg.target_sample_rate
            report.add_resampled(file_path.name, original_sr)
        
        report.add_file_processed(file_path.name)
        return data, sr

    def _validate_duration(self, duration_sec: float, file_name: str = ""):
        if duration_sec < spiker_cfg.audio_min_duration:
            raise ValueError(f"Аудио {file_name} слишком короткое ({duration_sec:.1f} сек). Минимум {spiker_cfg.audio_min_duration} секунд.")
        if duration_sec > spiker_cfg.audio_max_duration:
            raise ValueError(f"Аудио {file_name} слишком длинное ({duration_sec:.1f} сек). Максимум {spiker_cfg.audio_max_duration} секунд.")

    def process_and_merge_audio(self, sources: List[Path], employee_id: str, report: Optional[AudioProcessingReport] = None) -> Tuple[Path, float]:
        if report is None:
            report = AudioProcessingReport()

        audio_files = self._collect_audio_files(sources)
        report.total_input_files = len(audio_files)
        if not audio_files:
            raise ValueError("Не найдено аудиофайлов для обработки")

        all_audio_segments = []
        final_sr = spiker_cfg.target_sample_rate

        for file_path in audio_files:
            try:
                data, sr = self._process_audio_file(file_path, report)
                all_audio_segments.append(data)
            except Exception as e:
                error_msg = f"Ошибка обработки {file_path.name}: {e}"
                report.add_error(error_msg)
                self.logger.error(error_msg)
                raise

        combined_audio = np.concatenate(all_audio_segments) if len(all_audio_segments) > 1 else all_audio_segments[0]
        if len(all_audio_segments) > 1:
            report.add_merged(len(all_audio_segments))

        total_duration = len(combined_audio) / final_sr
        self._validate_duration(total_duration, "итоговый файл")

        output_filename = f"{employee_id}_merged.wav"
        output_path = self.audio_dir / output_filename
        counter = 1
        while output_path.exists():
            output_filename = f"{employee_id}_merged_{counter}.wav"
            output_path = self.audio_dir / output_filename
            counter += 1

        sf.write(str(output_path), combined_audio, final_sr)
        
        report.final_duration_sec = total_duration
        report.final_sample_rate = final_sr
        report.final_channels = 1

        return output_path, total_duration

    def add_speaker_with_audio(self, speaker: SpeakerCreate, audio_sources: List[Path], recorded_at: Optional[date] = None) -> Tuple[SpeakerProfile, AudioProcessingReport]:
        speaker_id = self.repo.create_speaker(speaker)
        report = AudioProcessingReport()
        
        try:
            output_path, total_duration = self.process_and_merge_audio(audio_sources, speaker.employee_id, report)
        except Exception as e:
            self.repo.delete_speaker_by_employee_id(speaker.employee_id)
            raise

        relative_path = str(output_path.relative_to(config.SPIKER_DB_DIR))
        sample = VoiceSampleCreate(
            speaker_id=speaker_id, file_path=relative_path, duration_sec=total_duration,
            sample_rate=report.final_sample_rate, channels=report.final_channels, recorded_at=recorded_at or date.today()
        )
        self.repo.add_voice_sample(sample)
        return self.get_speaker_profile_by_employee_id(speaker.employee_id), report

    def get_speaker_profile_by_employee_id(self, employee_id: str) -> Optional[SpeakerProfile]:
        speaker_data = self.repo.get_speaker_by_employee_id(employee_id)
        if not speaker_data:
            return None
        samples_data = self.repo.get_samples_by_employee_id(employee_id, active_only=True)
        return SpeakerProfile(speaker=Speaker(**speaker_data), voice_samples=[VoiceSample(**s) for s in samples_data])

    def add_samples_to_speaker(self, employee_id: str, audio_sources: List[Path], recorded_at: Optional[date] = None) -> Tuple[SpeakerProfile, AudioProcessingReport]:
        speaker = self.repo.get_speaker_by_employee_id(employee_id)
        if not speaker:
            raise ValueError(f"Спикер {employee_id} не найден")

        report = AudioProcessingReport()
        output_path, total_duration = self.process_and_merge_audio(audio_sources, employee_id, report)
        relative_path = str(output_path.relative_to(config.SPIKER_DB_DIR))
        
        sample = VoiceSampleCreate(
            speaker_id=speaker['id'], file_path=relative_path, duration_sec=total_duration,
            sample_rate=report.final_sample_rate, channels=report.final_channels, recorded_at=recorded_at or date.today()
        )
        self.repo.add_voice_sample(sample)
        return self.get_speaker_profile_by_employee_id(employee_id), report

    def find_or_create_speaker(self, employee_id: str, full_name: str, **kwargs) -> int:
        existing = self.repo.get_speaker_by_employee_id(employee_id)
        if existing:
            return existing['id']
        speaker = SpeakerCreate(employee_id=employee_id, full_name=full_name, **kwargs)
        return self.repo.create_speaker(speaker)

    def list_all_profiles(self) -> List[SpeakerProfile]:
        speakers = self.repo.get_all_speakers()
        profiles = []
        for s in speakers:
            profile = self.get_speaker_profile_by_employee_id(s['employee_id'])
            if profile:
                profiles.append(profile)
        return profiles