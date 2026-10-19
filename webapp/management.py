"""Owner-scoped deletion, avatars and authorized processing reports."""
# FastAPI deliberately evaluates dependency declarations as parameter defaults.
# ruff: noqa: B008
import io
import json

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy import delete, select

from webapp.cleanup import ACTIVE, cancel
from webapp.db import get_db
from webapp.domain import library_access, meeting_access, public, public_user
from webapp.models import (
    Job,
    LibrarySpeaker,
    ProcessingEvent,
    Sample,
    Speaker,
)
from webapp.observability import (
    available_artifacts,
    read_json,
    run_directory,
    safe_artifact,
)
from webapp.security import admin, audit, current_user
from webapp.storage import store_upload

router = APIRouter(prefix="/api")


def mark_speaker_deleted(db, row):
    row.deleted = True
    # Retained historical samples must not reserve a deleted employee number.
    if row.library_id is not None:
        row.employee_id = "deleted:" + row.id
    db.execute(delete(LibrarySpeaker).where(LibrarySpeaker.speaker_id == row.id))
    samples = list(db.scalars(select(Sample).where(Sample.speaker_id == row.id)))
    ids = {s.id for s in samples}
    for sample in samples:
        sample.active, sample.status = False, "deleted"
    cancel(db, [j for j in db.scalars(select(Job).where(Job.kind == "sample", Job.status.in_(ACTIVE)))
                if j.payload.get("sample_id") in ids])


@router.delete("/libraries/{identifier}")
def delete_library(identifier: str, user=Depends(current_user), db=Depends(get_db)):
    row = library_access(db, identifier, user, True)
    row.deleted = True
    for speaker in db.scalars(select(Speaker).where(Speaker.library_id == row.id)):
        mark_speaker_deleted(db, speaker)
    db.execute(delete(LibrarySpeaker).where(LibrarySpeaker.library_id == row.id))
    audit(db, user, "library.delete", identifier)
    return {"ok": True, "cleanup": "scheduled"}


@router.delete("/libraries/{identifier}/speakers/{speaker_id}")
def remove_member(identifier: str, speaker_id: str, user=Depends(current_user), db=Depends(get_db)):
    library_access(db, identifier, user, True)
    link = db.get(LibrarySpeaker, (identifier, speaker_id))
    if not link:
        raise HTTPException(404, "Подключённый спикер не найден")
    db.delete(link)
    audit(db, user, "library.speaker_detach", identifier, speaker_id=speaker_id)
    return {"ok": True}


@router.delete("/meetings/{identifier}")
def delete_meeting(identifier: str, user=Depends(current_user), db=Depends(get_db)):
    row = meeting_access(db, identifier, user, True)
    row.deleted, row.status = True, "deleting"
    cancel(db, list(db.scalars(select(Job).where(Job.meeting_id == identifier, Job.status.in_(ACTIVE)))))
    audit(db, user, "meeting.delete", identifier)
    return {"ok": True, "cleanup": "scheduled"}


@router.post("/auth/avatar")
def avatar(file: UploadFile, user=Depends(current_user), db=Depends(get_db)):
    from PIL import Image, ImageOps, UnidentifiedImageError
    raw = file.file.read(5 * 1048576 + 1)
    if len(raw) > 5 * 1048576:
        raise HTTPException(413, "Аватар: не более 5 МБ")
    try:
        image = Image.open(io.BytesIO(raw))
        if image.format not in {"JPEG", "PNG", "WEBP"} or image.width * image.height > 16_000_000:
            raise ValueError("Unsupported image")
        image = ImageOps.exif_transpose(image)
        image = ImageOps.fit(image.convert("RGB"), (512, 512))
        encoded = io.BytesIO()
        image.save(encoded, format="JPEG", quality=90)
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "Выберите корректное изображение JPEG, PNG или WebP до 16 мегапикселей") from exc
    encoded.seek(0)
    stored = store_upload(db, user, UploadFile(file=encoded, filename="avatar.jpg"), "avatar", {".jpg"})
    user.avatar_file_id = stored.id
    audit(db, user, "profile.avatar_update")
    return public_user(user)


@router.delete("/auth/avatar")
def remove_avatar(user=Depends(current_user), db=Depends(get_db)):
    user.avatar_file_id = None
    audit(db, user, "profile.avatar_delete")
    return public_user(user)


@router.get("/meetings/{identifier}/logs")
def meeting_logs(identifier: str, offset: int = 0, run_id: str = "", user=Depends(current_user), db=Depends(get_db)):
    meeting_access(db, identifier, user)
    query = select(ProcessingEvent).where(ProcessingEvent.meeting_id == identifier)
    if run_id:
        query = query.where(ProcessingEvent.run_id == run_id)
    rows = [public(e) for e in db.scalars(query.order_by(ProcessingEvent.created.desc(), ProcessingEvent.id).offset(max(0, offset)).limit(100))]
    if user.role != "admin":
        for row in rows:
            row["details"] = {k: v for k, v in row["details"].items() if k != "trace"}
    return rows


@router.get("/admin/logs")
def admin_logs(offset: int = 0, level: str = "", meeting_id: str = "", job_id: str = "",
               stage: str = "", user_id: str = "", since: float = 0, until: float = 0,
               user=Depends(admin), db=Depends(get_db)):
    query = select(ProcessingEvent)
    for column, value in ((ProcessingEvent.level, level), (ProcessingEvent.meeting_id, meeting_id),
                          (ProcessingEvent.job_id, job_id), (ProcessingEvent.stage, stage), (ProcessingEvent.user_id, user_id)):
        if value:
            query = query.where(column == value)
    if since:
        query = query.where(ProcessingEvent.created >= since)
    if until:
        query = query.where(ProcessingEvent.created <= until)
    return [public(e) for e in db.scalars(query.order_by(ProcessingEvent.created.desc(), ProcessingEvent.id).offset(max(0, offset)).limit(100))]


def authorized_run(db, meeting_id, identifier, user):
    meeting_access(db, meeting_id, user)
    # A real job relationship authorizes a run; no arbitrary path from a URL.
    jobs = db.scalars(select(Job).where(Job.meeting_id == meeting_id))
    if not any(identifier.startswith(j.id + "-") for j in jobs):
        raise HTTPException(404, "Запуск не найден")
    if "/" in identifier or "\\" in identifier or ".." in identifier:
        raise HTTPException(404, "Запуск не найден")
    return run_directory(meeting_id, identifier)


@router.get("/meetings/{identifier}/runs")
def reports(identifier: str, user=Depends(current_user), db=Depends(get_db)):
    meeting_access(db, identifier, user)
    rows = []
    for job in db.scalars(select(Job).where(Job.meeting_id == identifier)):
        root = run_directory(identifier, job.id + "-placeholder").parent
        if root.is_dir():
            for path in root.glob(job.id + "-*/report.json"):
                row = read_json(path)
                if row:
                    rows.append(row)
    return sorted(rows, key=lambda r: r["started_at"], reverse=True)


@router.get("/meetings/{identifier}/runs/{run_id}/{name}")
def run_artifact(identifier: str, run_id: str, name: str, user=Depends(current_user), db=Depends(get_db)):
    work = authorized_run(db, identifier, run_id, user)
    if name == "journal.json":
        events = [public(e) for e in db.scalars(select(ProcessingEvent).where(
            ProcessingEvent.meeting_id == identifier, ProcessingEvent.run_id == run_id).order_by(ProcessingEvent.created))]
        value = read_json(work / "journal.json", events)
        if user.role != "admin":
            for row in value:
                row["details"] = {k: v for k, v in row.get("details", {}).items() if k != "trace"}
    else:
        if name != "report.json" and name not in available_artifacts(work):
            raise HTTPException(404, "Файл не найден")
        if name.endswith(".txt"):
            audit(db, user, "run.download", identifier, run_id=run_id, name=name)
            return Response((work / name).read_text(encoding="utf-8"), media_type="text/plain",
                            headers={"Content-Disposition": f'attachment; filename="{name}"'})
        value = read_json(work / name)
        if value is None:
            raise HTTPException(404, "Файл не найден")
        value = safe_artifact(value)
    audit(db, user, "run.download", identifier, run_id=run_id, name=name)
    return Response(json.dumps(value, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
