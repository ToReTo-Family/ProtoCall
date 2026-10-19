import time
import uuid

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from webapp.db import Base


def uid():
    return uuid.uuid4().hex


class Record:
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    created: Mapped[float] = mapped_column(Float, default=time.time)


class User(Record, Base):
    __tablename__ = "web_users"
    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(16), default="user")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    theme: Mapped[str] = mapped_column(String(16), default="light")
    avatar_file_id: Mapped[str | None] = mapped_column(String(32))


class LoginSession(Record, Base):
    __tablename__ = "web_sessions"
    user_id: Mapped[str] = mapped_column(ForeignKey("web_users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    csrf: Mapped[str] = mapped_column(String(64))
    expires: Mapped[float] = mapped_column(Float)


class Library(Record, Base):
    __tablename__ = "web_libraries"
    owner_id: Mapped[str] = mapped_column(ForeignKey("web_users.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    grants: Mapped[dict] = mapped_column(JSON, default=dict)


class Speaker(Record, Base):
    __tablename__ = "web_speakers"
    __table_args__ = (UniqueConstraint("library_id", "employee_id"),)
    library_id: Mapped[str | None] = mapped_column(ForeignKey("web_libraries.id"), index=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("web_users.id"), index=True)
    employee_id: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(200))
    position: Mapped[str] = mapped_column(String(200), default="")
    department: Mapped[str] = mapped_column(String(200), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)


class LibrarySpeaker(Base):
    __tablename__ = "web_library_speakers"
    library_id: Mapped[str] = mapped_column(ForeignKey("web_libraries.id"), primary_key=True)
    speaker_id: Mapped[str] = mapped_column(ForeignKey("web_speakers.id"), primary_key=True)


class StoredFile(Record, Base):
    __tablename__ = "web_files"
    owner_id: Mapped[str] = mapped_column(ForeignKey("web_users.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    path: Mapped[str] = mapped_column(Text)
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(32))


class Sample(Record, Base):
    __tablename__ = "web_samples"
    speaker_id: Mapped[str] = mapped_column(ForeignKey("web_speakers.id"), index=True)
    file_id: Mapped[str] = mapped_column(ForeignKey("web_files.id"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    duration: Mapped[float] = mapped_column(Float, default=0)
    status: Mapped[str] = mapped_column(String(24), default="queued")


class Template(Record, Base):
    __tablename__ = "web_templates"
    owner_id: Mapped[str] = mapped_column(ForeignKey("web_users.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text, default="")
    file_id: Mapped[str | None] = mapped_column(ForeignKey("web_files.id"))
    shared: Mapped[bool] = mapped_column(Boolean, default=False)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)


class Meeting(Record, Base):
    __tablename__ = "web_meetings"
    owner_id: Mapped[str] = mapped_column(ForeignKey("web_users.id"), index=True)
    title: Mapped[str] = mapped_column(String(250))
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    processing_options: Mapped[dict] = mapped_column(JSON, default=dict)
    audio_id: Mapped[str] = mapped_column(ForeignKey("web_files.id"))
    library_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(32), default="queued")
    stage: Mapped[str] = mapped_column(String(100), default="queued")
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    run_dir: Mapped[str | None] = mapped_column(Text)
    transcript: Mapped[dict | None] = mapped_column(JSON)
    transcript_version: Mapped[int] = mapped_column(Integer, default=0)
    current_version: Mapped[int] = mapped_column(Integer, default=0)
    approved_version: Mapped[int | None] = mapped_column(Integer)


class TranscriptRevision(Record, Base):
    __tablename__ = "web_transcript_versions"
    meeting_id: Mapped[str] = mapped_column(ForeignKey("web_meetings.id"), index=True)
    author_id: Mapped[str] = mapped_column(ForeignKey("web_users.id"))
    version: Mapped[int] = mapped_column(Integer)
    data: Mapped[dict] = mapped_column(JSON)


class Revision(Record, Base):
    __tablename__ = "web_revisions"
    __table_args__ = (UniqueConstraint("meeting_id", "version"),)
    meeting_id: Mapped[str] = mapped_column(ForeignKey("web_meetings.id"), index=True)
    author_id: Mapped[str] = mapped_column(ForeignKey("web_users.id"))
    version: Mapped[int] = mapped_column(Integer)
    transcript_version: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(32))


class Message(Record, Base):
    __tablename__ = "web_messages"
    meeting_id: Mapped[str] = mapped_column(ForeignKey("web_meetings.id"), index=True)
    author_id: Mapped[str] = mapped_column(ForeignKey("web_users.id"))
    role: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    proposal: Mapped[str | None] = mapped_column(Text)
    base_version: Mapped[int] = mapped_column(Integer)
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class Job(Record, Base):
    __tablename__ = "web_jobs"
    owner_id: Mapped[str] = mapped_column(ForeignKey("web_users.id"), index=True)
    meeting_id: Mapped[str | None] = mapped_column(ForeignKey("web_meetings.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    heartbeat: Mapped[float] = mapped_column(Float, default=time.time)
    cancel: Mapped[bool] = mapped_column(Boolean, default=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    lease_token: Mapped[str | None] = mapped_column(String(32))
    started_at: Mapped[float | None] = mapped_column(Float)
    settled_at: Mapped[float | None] = mapped_column(Float)
    cleanup_after: Mapped[float | None] = mapped_column(Float)


class Audit(Record, Base):
    __tablename__ = "web_audit"
    user_id: Mapped[str | None] = mapped_column(ForeignKey("web_users.id"), index=True)
    action: Mapped[str] = mapped_column(String(100))
    object_id: Mapped[str | None] = mapped_column(String(100))
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class ProcessingEvent(Record, Base):
    __tablename__ = "web_processing_events"
    created: Mapped[float] = mapped_column(Float, default=time.time, index=True)
    user_id: Mapped[str | None] = mapped_column(String(32), index=True)
    meeting_id: Mapped[str | None] = mapped_column(String(32), index=True)
    job_id: Mapped[str | None] = mapped_column(String(32), index=True)
    run_id: Mapped[str | None] = mapped_column(String(80), index=True)
    stage: Mapped[str] = mapped_column(String(100))
    level: Mapped[str] = mapped_column(String(16), default="INFO")
    message: Mapped[str] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class RateLimit(Base):
    __tablename__ = "web_rate_limits"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=0)
    expires: Mapped[float] = mapped_column(Float)


class ApplicationSetting(Base):
    __tablename__ = "web_application_settings"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
