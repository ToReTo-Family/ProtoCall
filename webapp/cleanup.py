"""Deletion waits for active workers, then collects unreferenced storage."""
import shutil
import time

from sqlalchemy import delete, select, text

from webapp.models import (
    Job,
    Library,
    LibrarySpeaker,
    Meeting,
    Message,
    ProcessingEvent,
    Revision,
    Sample,
    Speaker,
    StoredFile,
    Template,
    TranscriptRevision,
    User,
)
from webapp.settings import settings
from webapp.storage import file_path

ACTIVE = {"pending", "queued", "running"}


def cancel(db, jobs):
    for job in jobs:
        job.cancel = True
        if job.status != "running":
            job.status = "cancelled"


def collect(db):
    """Called by scheduler; filesystem deletion is idempotent and retried."""
    if db.bind.dialect.name == "postgresql" and not db.scalar(text("SELECT pg_try_advisory_xact_lock(746382191)")):
        return
    for meeting in db.scalars(select(Meeting).where(Meeting.deleted.is_(True))):
        jobs = list(db.scalars(select(Job).where(Job.meeting_id == meeting.id)))
        cancel(db, [j for j in jobs if j.status in ACTIVE])
        if any(j.status == "running" or (j.cleanup_after or 0) > time.time() or
               (j.started_at and not j.settled_at and time.time() < j.started_at + settings().task_timeout_seconds + 60)
               for j in jobs):
            continue
        root = settings().data_root.resolve()
        for folder in ("runs", "exports"):
            target = (root / folder / meeting.id).resolve()
            if target.is_relative_to(root / folder):
                shutil.rmtree(target, ignore_errors=False) if target.exists() else None
        for model in (Message, Revision, TranscriptRevision, Job, ProcessingEvent):
            db.execute(delete(model).where(model.meeting_id == meeting.id))
        db.delete(meeting)
    db.flush()
    # Immutable meeting snapshots keep samples available for historical retries.
    referenced = set()
    for meeting in db.scalars(select(Meeting)):
        referenced.add(meeting.audio_id)
        for speaker in meeting.library_snapshot.get("speakers", []):
            referenced.update(s["file_id"] for s in speaker.get("samples", []))
    jobs = list(db.scalars(select(Job)))
    sample_jobs = {}
    for job in jobs:
        if job.kind == "sample":
            sample_jobs.setdefault(job.payload.get("sample_id"), []).append(job)
        referenced.update(v for k, v in job.payload.items() if k.endswith("file") and isinstance(v, str))
        if job.result.get("file_id"):
            referenced.add(job.result["file_id"])
    for sample in db.scalars(select(Sample)):
        speaker = db.get(Speaker, sample.speaker_id)
        active_job = any(j.status in ACTIVE for j in sample_jobs.get(sample.id, []))
        if (sample.status != "deleted" and not speaker.deleted) or active_job:
            referenced.add(sample.file_id)
        elif sample.file_id not in referenced:
            # Completed sample jobs must not retain a dangling sample reference.
            for job in sample_jobs.get(sample.id, []):
                db.delete(job)
            db.delete(sample)
    referenced.update(x for x in db.scalars(select(Template.file_id)) if x)
    referenced.update(x for x in db.scalars(select(User.avatar_file_id)) if x)
    db.flush()
    for file in db.scalars(select(StoredFile)):
        if file.id not in referenced:
            path = file_path(file)
            path.unlink(missing_ok=True)
            if file.kind == "sample":
                path.with_name(path.stem + ".normalized.wav").unlink(missing_ok=True)
            db.delete(file)
    for speaker in db.scalars(select(Speaker).where(Speaker.deleted.is_(True))):
        if not db.scalar(select(Sample.id).where(Sample.speaker_id == speaker.id).limit(1)):
            db.execute(delete(LibrarySpeaker).where(LibrarySpeaker.speaker_id == speaker.id))
            db.delete(speaker)
    db.flush()
    for library in db.scalars(select(Library).where(Library.deleted.is_(True))):
        if not db.scalar(select(Speaker.id).where(Speaker.library_id == library.id).limit(1)):
            db.execute(delete(LibrarySpeaker).where(LibrarySpeaker.library_id == library.id))
            db.delete(library)
    db.execute(delete(ProcessingEvent).where(ProcessingEvent.created < time.time() - settings().log_retention_days * 86400))
