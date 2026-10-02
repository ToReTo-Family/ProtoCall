from typing import Optional, List, Dict, Any
import logging

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from source.models.speaker_models import (
    SpeakerCreate, SpeakerUpdate, VoiceSampleCreate,
    Speaker, VoiceSample
)
from .models import Speaker as SpeakerORM, VoiceSample as VoiceSampleORM


class SpeakerRepository:
    """Репозиторий для работы с данными спикеров через SQLAlchemy."""

    def __init__(self, session: Session):
        self.session = session
        self.logger = logging.getLogger(self.__class__.__name__)

    # =========================================================================
    # Работа со спикерами
    # =========================================================================

    def create_speaker(self, speaker: SpeakerCreate) -> int:
        orm_speaker = SpeakerORM(
            employee_id=speaker.employee_id.upper(),
            full_name=speaker.full_name,
            position=speaker.position,
            department=speaker.department
        )
        self.session.add(orm_speaker)
        self.session.flush() # Получаем ID до коммита
        self.logger.info(f"Создан спикер ID={orm_speaker.id}: {orm_speaker.full_name}")
        return orm_speaker.id

    def get_speaker_by_id(self, speaker_id: int) -> Optional[Dict[str, Any]]:
        orm_speaker = self.session.get(SpeakerORM, speaker_id)
        return Speaker.model_validate(orm_speaker).model_dump() if orm_speaker else None

    def get_speaker_by_employee_id(self, employee_id: str) -> Optional[Dict[str, Any]]:
        orm_speaker = self.session.query(SpeakerORM).filter(
            SpeakerORM.employee_id == employee_id.upper()
        ).first()
        return Speaker.model_validate(orm_speaker).model_dump() if orm_speaker else None

    def get_all_speakers(self) -> List[Dict[str, Any]]:
        speakers = self.session.query(SpeakerORM).order_by(SpeakerORM.full_name).all()
        return [Speaker.model_validate(s).model_dump() for s in speakers]

    def update_speaker_by_employee_id(self, employee_id: str, update: SpeakerUpdate) -> bool:
        update_data = update.model_dump(exclude_none=True)
        if not update_data:
            return False

        update_data['updated_at'] = func.now()
        
        result = self.session.query(SpeakerORM).filter(
            SpeakerORM.employee_id == employee_id.upper()
        ).update(update_data)
        
        if result > 0:
            self.logger.info(f"Обновлён спикер {employee_id}: {update_data}")
        return result > 0

    def delete_speaker_by_employee_id(self, employee_id: str) -> bool:
        # cascade="all, delete-orphan" в модели автоматически удалит voice_samples
        result = self.session.query(SpeakerORM).filter(
            SpeakerORM.employee_id == employee_id.upper()
        ).delete()
        if result > 0:
            self.logger.info(f"Удалён спикер {employee_id} и все его образцы")
        return result > 0

    # =========================================================================
    # Работа с образцами голоса
    # =========================================================================

    def add_voice_sample(self, sample: VoiceSampleCreate) -> int:
        orm_sample = VoiceSampleORM(
            speaker_id=sample.speaker_id,
            file_path=sample.file_path,
            duration_sec=sample.duration_sec,
            sample_rate=sample.sample_rate,
            channels=sample.channels,
            recorded_at=sample.recorded_at.strftime('%Y-%m-%d') if sample.recorded_at else None
        )
        self.session.add(orm_sample)
        self.session.flush()
        self.logger.info(f"Добавлен образец ID={orm_sample.id} для спикера ID={sample.speaker_id}")
        return orm_sample.id

    def get_speaker_samples(self, speaker_id: int, active_only: bool = True) -> List[Dict[str, Any]]:
        query = self.session.query(VoiceSampleORM).filter(VoiceSampleORM.speaker_id == speaker_id)
        if active_only:
            query = query.filter(VoiceSampleORM.is_active == True)
        
        samples = query.order_by(VoiceSampleORM.created_at).all()
        return [VoiceSample.model_validate(s).model_dump() for s in samples]

    def get_samples_by_employee_id(self, employee_id: str, active_only: bool = True) -> List[Dict[str, Any]]:
        query = self.session.query(VoiceSampleORM).join(SpeakerORM).filter(
            SpeakerORM.employee_id == employee_id.upper()
        )
        if active_only:
            query = query.filter(VoiceSampleORM.is_active == True)
            
        samples = query.order_by(VoiceSampleORM.created_at).all()
        return [VoiceSample.model_validate(s).model_dump() for s in samples]

    def deactivate_sample(self, sample_id: int) -> bool:
        result = self.session.query(VoiceSampleORM).filter(
            VoiceSampleORM.id == sample_id
        ).update({"is_active": False})
        return result > 0

    def activate_sample(self, sample_id: int) -> bool:
        sample = self.session.get(VoiceSampleORM, sample_id)
        if not sample or sample.is_active:
            return False
            
        sample.is_active = True
        self.logger.info(f"Образец ID={sample_id} восстановлен")
        return True

    def get_sample_by_id(self, sample_id: int) -> Optional[Dict[str, Any]]:
        sample = self.session.query(VoiceSampleORM).options(
            joinedload(VoiceSampleORM.speaker)
        ).filter(VoiceSampleORM.id == sample_id).first()
        
        if not sample:
            return None
            
        result = VoiceSample.model_validate(sample).model_dump()
        result['full_name'] = sample.speaker.full_name
        result['employee_id'] = sample.speaker.employee_id
        return result

    # =========================================================================
    # Аналитика и статистика
    # =========================================================================

    def get_speaker_stats(self, speaker_id: int) -> Dict[str, Any]:
        stats = self.session.query(
            func.count(VoiceSampleORM.id).label('sample_count'),
            func.coalesce(func.sum(VoiceSampleORM.duration_sec), 0).label('total_duration'),
            func.coalesce(func.avg(VoiceSampleORM.duration_sec), 0).label('avg_duration'),
            func.min(VoiceSampleORM.recorded_at).label('first_record'),
            func.max(VoiceSampleORM.recorded_at).label('last_record')
        ).filter(
            VoiceSampleORM.speaker_id == speaker_id,
            VoiceSampleORM.is_active == True
        ).first()
        
        return {
            'sample_count': stats.sample_count,
            'total_duration': stats.total_duration,
            'avg_duration': stats.avg_duration,
            'first_record': stats.first_record,
            'last_record': stats.last_record
        }

    def get_db_summary(self) -> Dict[str, Any]:
        total_speakers = self.session.query(func.count(SpeakerORM.id)).scalar()
        
        samples_stats = self.session.query(
            func.count(VoiceSampleORM.id).label('total_samples'),
            func.coalesce(func.sum(VoiceSampleORM.duration_sec), 0).label('total_duration')
        ).filter(VoiceSampleORM.is_active == True).first()
        
        total_duration = samples_stats.total_duration or 0.0
        
        return {
            'total_speakers': total_speakers,
            'total_samples': samples_stats.total_samples,
            'total_duration_sec': total_duration,
            'total_duration_min': round(total_duration / 60, 2)
        }