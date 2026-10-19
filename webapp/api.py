import json
import time
from datetime import datetime

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from webapp import schemas as s
from webapp.db import SessionLocal, get_db
from webapp.domain import add_revision, latest_revision, library_access, library_speakers, locked_job, meeting_access, public, public_user, snapshot_library, speaker_access, template_access
from webapp.models import Audit, Job, Library, LibrarySpeaker, LoginSession, Meeting, Message, Revision, Sample, Speaker, StoredFile, Template, TranscriptRevision, User, uid
from webapp.security import DUMMY_HASH, admin, audit, current_user, hasher, new_session, password_valid, rate_limit, revoke_sessions, verify_password
from webapp.settings import settings
from webapp.storage import AUDIO_EXTENSIONS, extract_template, file_path, store_upload

app = FastAPI(title="ProtoCall API", version="1.0.0", docs_url=None, redoc_url=None)

from webapp.management import router as management_router
from webapp.processing_api import router as processing_router
app.include_router(processing_router)
app.include_router(management_router)


@app.middleware("http")
async def request_logging(request, call_next):
    import logging
    from webapp.db import session_scope
    from webapp.observability import emit
    identifier, started = uid(), time.perf_counter()
    request.state.request_id = identifier
    status, error_type = 500, None
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = identifier
        return response
    except Exception as exc:
        error_type = type(exc).__name__
        raise
    finally:
        # Successful polling is deliberately omitted to keep the journal useful.
        if request.method != "GET" or status >= 400:
            route = request.scope.get("route")
            details = {"request_id": identifier, "method": request.method,
                       "route": getattr(route, "path", "unmatched"), "status": status,
                       "seconds": time.perf_counter() - started, "error_type": error_type}
            try:
                with session_scope() as connection:
                    emit(connection, "http", "HTTP-запрос завершён", user_id=getattr(request.state, "user_id", None),
                         level="ERROR" if status >= 500 else "WARNING" if status >= 400 else "INFO", details=details)
            except Exception:
                logging.getLogger(__name__).error("Request journal unavailable; request_id=%s", identifier)


@app.middleware("http")
async def security_headers(request, call_next):
    origin = request.headers.get("origin")
    if request.method not in {"GET", "HEAD", "OPTIONS"} and origin and origin.rstrip("/") != settings().app_base_url.rstrip("/"):
        return Response("Origin forbidden", status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(IntegrityError)
async def conflict(request, exc):
    from fastapi.responses import JSONResponse
    return JSONResponse({"detail": "Такая запись уже существует или используется другими объектами"}, status_code=409)


@app.exception_handler(Exception)
async def unexpected_error(request, exc):
    from fastapi.responses import JSONResponse
    identifier = getattr(request.state, "request_id", "unknown")
    return JSONResponse({"detail": f"Ошибка сервера. Код запроса: {identifier}. Подробности доступны администратору в журнале."},
                        status_code=500, headers={"X-Request-ID": identifier})


def enqueue(db, user, kind, meeting_id=None, **payload):
    row = Job(owner_id=user.id, kind=kind, meeting_id=meeting_id, payload=payload)
    db.add(row)
    db.flush()
    from webapp.observability import emit
    emit(db, "queued", "Задание поставлено в очередь", job=row, details={"kind": kind})
    return public(row)


@app.get("/api/health")
def health(db=Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok"}


@app.post("/api/auth/register")
def register(body: s.Register, request: Request, response: Response, db=Depends(get_db)):
    rate_limit(db, f"register:{request.client.host}", 10, 3600)
    password_valid(body.password)
    if not body.name.strip():
        raise HTTPException(422, "Укажите имя")
    user = User(email=str(body.email).lower(), name=body.name, password_hash=hasher.hash(body.password), role="user")
    db.add(user)
    db.flush()
    csrf = new_session(db, user, response)
    audit(db, user, "auth.register")
    return {"user": public_user(user), "csrf": csrf}


@app.post("/api/auth/login")
def login(body: s.Login, request: Request, response: Response, db=Depends(get_db)):
    rate_limit(db, f"login-ip:{request.client.host}", 60)
    rate_limit(db, f"login-email:{str(body.email).lower()}", 15)
    user = db.scalar(select(User).where(User.email == str(body.email).lower()))
    valid = verify_password(body.password, user.password_hash if user else DUMMY_HASH)
    if not user or not valid or not user.active:
        audit(db, user, "auth.login_failed")
        db.commit()
        raise HTTPException(401, "Неверная почта или пароль")
    csrf = new_session(db, user, response)
    audit(db, user, "auth.login")
    return {"user": public_user(user), "csrf": csrf}


@app.get("/api/auth/me")
def me(request: Request, user=Depends(current_user)):
    return {"user": public_user(user), "csrf": request.state.login_session.csrf}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response, user=Depends(current_user), db=Depends(get_db)):
    db.delete(request.state.login_session)
    response.delete_cookie("pc_session", path="/")
    audit(db, user, "auth.logout")
    return {"ok": True}


@app.post("/api/auth/logout-all")
def logout_all(response: Response, user=Depends(current_user), db=Depends(get_db)):
    revoke_sessions(db, user.id)
    response.delete_cookie("pc_session", path="/")
    return {"ok": True}


@app.patch("/api/auth/profile")
def profile(body: s.Profile, user=Depends(current_user), db=Depends(get_db)):
    user.name, user.theme = body.name, body.theme
    audit(db, user, "profile.update")
    return public_user(user)


@app.post("/api/auth/password")
def change_password(body: s.PasswordChange, user=Depends(current_user), db=Depends(get_db)):
    if not verify_password(body.old_password, user.password_hash):
        raise HTTPException(422, "Текущий пароль неверен")
    user.password_hash = hasher.hash(password_valid(body.password))
    revoke_sessions(db, user.id)
    audit(db, user, "auth.password_changed")
    return {"ok": True}


@app.get("/api/libraries")
def libraries(user=Depends(current_user), db=Depends(get_db)):
    rows = db.scalars(select(Library).order_by(Library.created.desc()))
    return [{**public(r), "can_edit": user.role == "admin" or r.owner_id == user.id} for r in rows if not r.deleted and (user.role == "admin" or r.owner_id == user.id or user.id in r.grants)]


@app.post("/api/libraries")
def create_library(body: s.LibraryInput, user=Depends(current_user), db=Depends(get_db)):
    row = Library(owner_id=user.id, **body.model_dump())
    db.add(row)
    db.flush()
    audit(db, user, "library.create", row.id)
    return public(row)


@app.patch("/api/libraries/{identifier}")
def update_library(identifier: str, body: s.LibraryInput, user=Depends(current_user), db=Depends(get_db)):
    row = library_access(db, identifier, user, True)
    for key, value in body.model_dump().items():
        setattr(row, key, value)
    audit(db, user, "library.update", row.id)
    return public(row)


@app.post("/api/libraries/{identifier}/grants")
def grant_library(identifier: str, body: s.Grant, user=Depends(current_user), db=Depends(get_db)):
    row = library_access(db, identifier, user, True)
    if row.owner_id != user.id and user.role != "admin":
        raise HTTPException(403, "Доступ выдаёт владелец")
    other = db.scalar(select(User).where(User.email == str(body.email).lower()))
    if not other:
        raise HTTPException(404, "Пользователь не найден")
    grants = dict(row.grants)
    if body.permission == "remove":
        grants.pop(other.id, None)
    else:
        grants[other.id] = body.permission
    row.grants = grants
    audit(db, user, "library.grant", row.id, target=other.id, permission=body.permission)
    return public(row)


@app.get("/api/libraries/{identifier}")
def library_detail(identifier: str, user=Depends(current_user), db=Depends(get_db)):
    row = library_access(db, identifier, user)
    speakers = []
    for speaker in db.scalars(library_speakers(db, identifier).order_by(Speaker.name)):
        speakers.append(speaker_detail(db, speaker, user))
    return {**public(row), "can_edit": user.role == "admin" or row.owner_id == user.id, "speakers": speakers}


@app.post("/api/libraries/{identifier}/speakers")
def add_speaker(identifier: str, body: s.SpeakerInput, user=Depends(current_user), db=Depends(get_db)):
    library_access(db, identifier, user, True)
    row = Speaker(library_id=identifier, owner_id=user.id, **body.model_dump())
    db.add(row)
    db.flush()
    audit(db, user, "speaker.create", row.id)
    return public(row)


def get_speaker(db, identifier, user):
    return speaker_access(db, identifier, user, write=True)


def speaker_detail(db, row, user):
    item = public(row)
    item["shared"] = row.library_id is None
    item["can_edit"] = user.role == "admin" or row.owner_id == user.id
    item["samples"] = [public(x) for x in db.scalars(select(Sample).where(Sample.speaker_id == row.id))]
    return item


@app.get("/api/speakers")
def shared_speakers(user=Depends(current_user), db=Depends(get_db)):
    return [speaker_detail(db, row, user) for row in db.scalars(
        select(Speaker).where(Speaker.library_id.is_(None), Speaker.deleted.is_(False)).order_by(Speaker.name))]


@app.post("/api/speakers")
def add_shared_speaker(body: s.SpeakerInput, user=Depends(current_user), db=Depends(get_db)):
    row = Speaker(library_id=None, owner_id=user.id, **body.model_dump())
    db.add(row)
    db.flush()
    audit(db, user, "speaker.shared_create", row.id)
    return speaker_detail(db, row, user)


def attach_shared_speakers(db, identifier, ids):
    for speaker_id in set(ids):
        speaker = db.get(Speaker, speaker_id)
        if not speaker or speaker.deleted or speaker.library_id is not None or speaker.archived:
            raise HTTPException(422, "Выберите активных спикеров из общего справочника")
        if not db.get(LibrarySpeaker, (identifier, speaker_id)):
            db.add(LibrarySpeaker(library_id=identifier, speaker_id=speaker_id))
    db.flush()


@app.post("/api/libraries/{identifier}/catalog-speakers")
def select_shared_speakers(identifier: str, body: s.SpeakerSelection, user=Depends(current_user), db=Depends(get_db)):
    db.scalar(select(Library).where(Library.id == identifier).with_for_update())
    library_access(db, identifier, user, True)
    attach_shared_speakers(db, identifier, body.speaker_ids)
    audit(db, user, "library.speakers_attach", identifier, speaker_ids=body.speaker_ids)
    return library_detail(identifier, user, db)


@app.patch("/api/speakers/{identifier}")
def edit_speaker(identifier: str, body: s.SpeakerInput, user=Depends(current_user), db=Depends(get_db)):
    row = get_speaker(db, identifier, user)
    for key, value in body.model_dump().items():
        setattr(row, key, value)
    audit(db, user, "speaker.update", identifier)
    return public(row)


@app.delete("/api/speakers/{identifier}")
def delete_speaker(identifier: str, user=Depends(current_user), db=Depends(get_db)):
    row = get_speaker(db, identifier, user)
    from webapp.management import mark_speaker_deleted
    mark_speaker_deleted(db, row)
    audit(db, user, "speaker.delete", identifier)
    return {"ok": True}


@app.post("/api/speakers/{identifier}/samples")
def upload_sample(identifier: str, file: UploadFile, user=Depends(current_user), db=Depends(get_db)):
    get_speaker(db, identifier, user)
    stored = store_upload(db, user, file, "sample", AUDIO_EXTENSIONS)
    row = Sample(speaker_id=identifier, file_id=stored.id)
    db.add(row)
    db.flush()
    enqueue(db, user, "sample", sample_id=row.id)
    audit(db, user, "sample.upload", row.id)
    return public(row)


@app.patch("/api/samples/{identifier}")
def edit_sample(identifier: str, body: s.Flag, user=Depends(current_user), db=Depends(get_db)):
    row = db.get(Sample, identifier)
    if not row:
        raise HTTPException(404, "Образец не найден")
    get_speaker(db, row.speaker_id, user)
    row.active = body.active
    audit(db, user, "sample.active", identifier, active=body.active)
    return public(row)


@app.delete("/api/samples/{identifier}")
def delete_sample(identifier: str, user=Depends(current_user), db=Depends(get_db)):
    row = db.get(Sample, identifier)
    if not row:
        raise HTTPException(404, "Образец не найден")
    get_speaker(db, row.speaker_id, user)
    row.active, row.status = False, "deleted"
    audit(db, user, "sample.delete", identifier)
    return {"ok": True}


@app.get("/api/libraries/{identifier}/export")
def export_library(identifier: str, user=Depends(current_user), db=Depends(get_db)):
    result = library_detail(identifier, user, db)
    audit(db, user, "library.export", identifier)
    return result


@app.post("/api/libraries/{identifier}/import")
def import_library(identifier: str, body: list[s.SpeakerInput], user=Depends(current_user), db=Depends(get_db)):
    library_access(db, identifier, user, True)
    if len(body) > 1000:
        raise HTTPException(422, "Не более 1000 спикеров за импорт")
    for item in body:
        db.add(Speaker(library_id=identifier, owner_id=user.id, **item.model_dump()))
    audit(db, user, "library.import", identifier, count=len(body))
    return {"count": len(body)}


@app.get("/api/templates")
def templates(user=Depends(current_user), db=Depends(get_db)):
    return [public(r) for r in db.scalars(select(Template).order_by(Template.created.desc())) if r.owner_id == user.id or r.shared or user.role == "admin"]


@app.post("/api/templates")
def create_template(name: str = Form(..., max_length=200), kind: str = Form("content"), description: str = Form("", max_length=10000), text_value: str = Form("", max_length=50000), shared: bool = Form(False), file: UploadFile | None = File(None), user=Depends(current_user), db=Depends(get_db)):
    if kind not in {"content", "word"} or not name.strip():
        raise HTTPException(422, "Укажите название и тип шаблона")
    stored = store_upload(db, user, file, "template", {".docx"} if kind == "word" else {".docx", ".txt", ".md"}) if file else None
    extracted = extract_template(stored) if stored else ""
    if kind == "word":
        if not stored:
            raise HTTPException(422, "Загрузите DOCX")
        from webapp.documents import validate_word_template
        validate_word_template(file_path(stored))
    if not text_value.strip() and not extracted.strip():
        raise HTTPException(422, "Шаблон пуст")
    row = Template(owner_id=user.id, name=name.strip(), kind=kind, description=description,
                   text=text_value or extracted, file_id=stored.id if stored else None, shared=shared)
    db.add(row)
    db.flush()
    audit(db, user, "template.create", row.id)
    return public(row)


@app.patch("/api/templates/{identifier}")
def archive_template(identifier: str, body: s.Flag, user=Depends(current_user), db=Depends(get_db)):
    row = template_access(db, identifier, user)
    if row.owner_id != user.id and user.role != "admin":
        raise HTTPException(403, "Только владелец может изменить шаблон")
    row.archived = not body.active
    audit(db, user, "template.archive", row.id, archived=row.archived)
    return public(row)


@app.post("/api/meetings")
def create_meeting(file: UploadFile, title: str = Form(..., max_length=250), meeting_date: str = Form(...), meeting_number: str = Form(..., max_length=100), location: str = Form("", max_length=250), secretary_name: str = Form("", max_length=200), library_id: str = Form(""), diarization_lm_enabled: bool | None = Form(None), user=Depends(current_user), db=Depends(get_db)):
    from webapp.processing import default_options, pipeline_snapshot
    options = default_options(db) if diarization_lm_enabled is None else {"diarization_lm_enabled": diarization_lm_enabled}
    try:
        datetime.strptime(meeting_date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(422, "Некорректная дата")
    if not title.strip() or not meeting_number.strip():
        raise HTTPException(422, "Укажите название и номер")
    pending = db.scalar(select(func.count()).select_from(Job).where(Job.owner_id == user.id, Job.status.in_(["pending", "queued", "running"]), Job.kind == "pipeline"))
    if pending >= 5:
        raise HTTPException(429, "Можно поставить в очередь не более пяти записей")
    snapshot = snapshot_library(db, library_id, user)
    stored = store_upload(db, user, file, "audio", AUDIO_EXTENSIONS)
    row = Meeting(owner_id=user.id, title=title, audio_id=stored.id, library_snapshot=snapshot,
                  processing_options=options,
                  metadata_json={"meeting_date": meeting_date, "meeting_number": meeting_number, "location": location, "secretary_name": secretary_name})
    db.add(row)
    db.flush()
    enqueue(db, user, "pipeline", row.id, pipeline_config=pipeline_snapshot(db, options))
    audit(db, user, "meeting.create", row.id)
    return public(row)


@app.get("/api/meetings")
def meetings(q: str = "", offset: int = 0, limit: int = 50, user=Depends(current_user), db=Depends(get_db)):
    query = select(Meeting).where(Meeting.deleted.is_(False))
    if user.role != "admin":
        query = query.where(Meeting.owner_id == user.id)
    if q:
        query = query.where(Meeting.title.ilike(f"%{q[:200]}%"))
    rows = db.scalars(query.order_by(Meeting.created.desc()).offset(max(0, offset)).limit(min(max(1, limit), 100)))
    return [public(r, ("transcript", "library_snapshot", "run_dir")) for r in rows]


@app.get("/api/meetings/{identifier}")
def meeting(identifier: str, user=Depends(current_user), db=Depends(get_db)):
    row = meeting_access(db, identifier, user)
    if user.id != row.owner_id:
        audit(db, user, "admin.meeting_view", identifier)
    versions = list(db.scalars(select(Revision).where(Revision.meeting_id == identifier).order_by(Revision.version.desc())))
    return {**public(row, ("run_dir",)), "revisions": [public(x) for x in versions],
            "messages": [public(x) for x in db.scalars(select(Message).where(Message.meeting_id == identifier).order_by(Message.created))],
            "jobs": [public(x, ("payload",)) for x in db.scalars(select(Job).where(Job.meeting_id == identifier).order_by(Job.created.desc()))]}


@app.patch("/api/meetings/{identifier}/archive")
def archive_meeting(identifier: str, body: s.Flag, user=Depends(current_user), db=Depends(get_db)):
    row = meeting_access(db, identifier, user)
    row.archived = not body.active
    audit(db, user, "meeting.archive", identifier, archived=row.archived)
    return {"ok": True}


@app.put("/api/meetings/{identifier}/transcript")
def edit_transcript(identifier: str, body: s.TranscriptInput, user=Depends(current_user), db=Depends(get_db)):
    from source.models.protocall_models import MeetingTranscript
    row = meeting_access(db, identifier, user, True)
    if not row.transcript or row.transcript_version != body.base_version:
        raise HTTPException(409, "Стенограмма изменена или ещё не готова")
    data = {**row.transcript, "segments": body.segments}
    try:
        data = MeetingTranscript.model_validate(data).model_dump(mode="json")
    except ValueError:
        raise HTTPException(422, "Некорректные интервалы или текст стенограммы")
    row.transcript, row.transcript_version = data, row.transcript_version + 1
    row.approved_version = None
    db.add(TranscriptRevision(meeting_id=row.id, author_id=user.id, version=row.transcript_version, data=data))
    audit(db, user, "transcript.update", identifier, version=row.transcript_version)
    return {"version": row.transcript_version}


@app.post("/api/meetings/{identifier}/revisions")
def save_revision(identifier: str, body: s.RevisionInput, user=Depends(current_user), db=Depends(get_db)):
    row = meeting_access(db, identifier, user, True)
    if row.current_version != body.base_version:
        raise HTTPException(409, "Документ изменён. Сохраните свой текст и обновите страницу")
    if body.message_id:
        message = db.get(Message, body.message_id)
        if not message or message.meeting_id != row.id or message.base_version != row.current_version or message.proposal != body.text:
            raise HTTPException(409, "Предложение относится к другой версии документа")
        if message.details.get("transcript_version") != row.transcript_version:
            raise HTTPException(409, "Стенограмма изменена после ответа модели. Запросите новые правки")
    revision = add_revision(db, row, user.id, body.text, "llm_accepted" if body.message_id else "user")
    db.flush()
    audit(db, user, "protocol.revision", identifier, version=revision.version, source=revision.source)
    return public(revision)


@app.post("/api/meetings/{identifier}/approve")
def approve(identifier: str, body: s.VersionInput, user=Depends(current_user), db=Depends(get_db)):
    row = meeting_access(db, identifier, user, True)
    revision = latest_revision(db, row)
    if not revision or body.version != row.current_version or revision.transcript_version != row.transcript_version:
        raise HTTPException(409, "Обновите протокол по актуальной стенограмме")
    row.approved_version = body.version
    audit(db, user, "protocol.approve", identifier, version=body.version)
    return {"ok": True}


@app.post("/api/meetings/{identifier}/chat")
def chat(identifier: str, body: s.ChatInput, user=Depends(current_user), db=Depends(get_db)):
    row = meeting_access(db, identifier, user, True)
    rate_limit(db, "chat:" + user.id, 60, 3600)
    row = meeting_access(db, identifier, user, True)
    if db.scalar(select(Job.id).where(Job.meeting_id == row.id, Job.kind == "chat", Job.status.in_(["pending", "queued", "running"]))):
        raise HTTPException(409, "Дождитесь ответа на предыдущее сообщение")
    instructions, template_name, template_id = "", "", body.template_id
    if body.template_id:
        template = template_access(db, body.template_id, user)
        if template.archived or template.kind != "content":
            raise HTTPException(422, "Для чата выберите активный шаблон содержания")
        instructions = template.text
        template_name = template.name
    else:
        previous = db.scalar(select(Message).where(Message.meeting_id == row.id, Message.role == "user")
                             .order_by(Message.created.desc()).limit(1))
        if previous:
            instructions = previous.details.get("template_text", "")
            template_name = previous.details.get("template_name", "")
            template_id = previous.details.get("template_id")
    message = Message(meeting_id=row.id, author_id=user.id, role="user", text=body.text,
                      base_version=row.current_version, details={"template_id": template_id, "template_text": instructions, "template_name": template_name})
    db.add(message)
    db.flush()
    job = enqueue(db, user, "chat", row.id, message_id=message.id, base_version=row.current_version, transcript_version=row.transcript_version)
    audit(db, user, "chat.send", identifier, message_id=message.id)
    return job


@app.post("/api/meetings/{identifier}/summarize")
def summarize(identifier: str, user=Depends(current_user), db=Depends(get_db)):
    row = meeting_access(db, identifier, user, True)
    if not row.transcript:
        raise HTTPException(409, "Стенограмма ещё не готова")
    if db.scalar(select(Job.id).where(Job.meeting_id == row.id, Job.status.in_(["pending", "queued", "running"]))):
        raise HTTPException(409, "У совещания уже есть активная задача")
    return enqueue(db, user, "summarize", row.id, transcript_version=row.transcript_version, base_version=row.current_version)


@app.post("/api/meetings/{identifier}/export")
def export(identifier: str, body: s.ExportInput, user=Depends(current_user), db=Depends(get_db)):
    row = meeting_access(db, identifier, user, True)
    if row.approved_version != body.version or row.current_version != body.version:
        raise HTTPException(409, "Сначала утвердите текущую версию")
    template_file = None
    if body.template_id:
        template = template_access(db, body.template_id, user)
        if template.kind != "word":
            raise HTTPException(422, "Выберите Word-шаблон")
        template_file = template.file_id
    audit(db, user, "export.request", identifier, version=body.version)
    return enqueue(db, user, "export", row.id, version=body.version, template_file=template_file, template_id=body.template_id)


@app.post("/api/jobs/{identifier}/cancel")
def cancel_job(identifier: str, user=Depends(current_user), db=Depends(get_db)):
    row = locked_job(db, identifier)
    if not row or (row.owner_id != user.id and user.role != "admin"):
        raise HTTPException(404, "Задание не найдено")
    if row.status not in {"pending", "queued", "running"}:
        raise HTTPException(409, "Задание уже завершено")
    row.cancel = True
    if row.status in {"pending", "queued"}:
        row.status = "cancelled"
        if row.kind == "pipeline" and row.meeting_id and not row.payload.get("comparison"):
            db.get(Meeting, row.meeting_id).status = "cancelled"
    audit(db, user, "job.cancel", identifier)
    return {"ok": True}


@app.post("/api/jobs/{identifier}/retry")
def retry_job(identifier: str, user=Depends(current_user), db=Depends(get_db)):
    row = locked_job(db, identifier)
    if not row or (row.owner_id != user.id and user.role != "admin"):
        raise HTTPException(404, "Задание не найдено")
    if row.status not in {"failed", "cancelled"}:
        raise HTTPException(409, "Задание ещё выполняется")
    if row.started_at and not row.settled_at and time.time() < row.started_at + settings().task_timeout_seconds + 60:
        raise HTTPException(409, "Обработчик сохраняет результаты. Повторите запрос через несколько секунд")
    if row.kind not in {"pipeline", "sample", "chat", "summarize", "export"}:
        raise HTTPException(409, "Этот тип задания больше не поддерживается")
    if row.meeting_id:
        target = meeting_access(db, row.meeting_id, user)
        if row.kind == "pipeline" and not row.payload.get("comparison") and target.current_version:
            raise HTTPException(409, "У совещания уже есть протокол. Создайте отдельное сравнение в результатах обработки")
    if row.kind == "sample":
        sample = db.get(Sample, row.payload["sample_id"])
        if not sample or sample.status == "deleted":
            raise HTTPException(409, "Образец удалён")
    row.status, row.cancel, row.error = "pending", False, None
    if row.kind == "pipeline" and row.meeting_id and not row.payload.get("comparison"):
        meeting = db.get(Meeting, row.meeting_id)
        meeting.status, meeting.stage = "queued", "queued"
    audit(db, user, "job.retry", identifier)
    return public(row, ("payload",))


@app.get("/api/meetings/{identifier}/events")
def events(identifier: str, request: Request, user=Depends(current_user), db=Depends(get_db)):
    meeting_access(db, identifier, user)
    session_id = request.state.login_session.id
    db.commit()
    db.close()  # Do not hold a pool connection for the lifetime of the SSE stream.
    def generate():
        # Recheck authorization during long-lived streams, including session revocation.
        for _ in range(150):
            with SessionLocal() as connection:
                session = connection.get(LoginSession, session_id)
                account = connection.get(User, user.id)
                row = connection.get(Meeting, identifier)
                if not session or session.expires < time.time() or not account or not account.active or not row or (row.owner_id != account.id and account.role != "admin"):
                    return
                if row.deleted:
                    yield 'data: {"deleted": true}\n\n'
                    return
                jobs = [public(x, ("payload",)) for x in connection.scalars(select(Job).where(Job.meeting_id == identifier))]
                payload = {"status": row.status, "stage": row.stage, "current_version": row.current_version, "jobs": jobs}
            yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
            time.sleep(2)
    return StreamingResponse(generate(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})


@app.get("/api/files/{identifier}")
def download_file(identifier: str, user=Depends(current_user), db=Depends(get_db)):
    file = db.get(StoredFile, identifier)
    if not file:
        raise HTTPException(404, "Файл не найден")
    if file.kind == "audio" and not db.scalar(select(Meeting.id).where(Meeting.audio_id == file.id, Meeting.deleted.is_(False))):
        raise HTTPException(404, "Файл удалён")
    if file.kind == "export":
        exports = db.scalars(select(Job).join(Meeting, Job.meeting_id == Meeting.id).where(Meeting.deleted.is_(False), Job.kind == "export"))
        if not any(j.result.get("file_id") == file.id for j in exports):
            raise HTTPException(404, "Файл удалён")
    allowed = file.owner_id == user.id or user.role == "admin"
    if not allowed:
        sample = db.scalar(select(Sample).where(Sample.file_id == file.id))
        template = db.scalar(select(Template).where(Template.file_id == file.id, Template.shared.is_(True)))
        if sample and sample.status != "deleted":
            speaker_access(db, sample.speaker_id, user)
            allowed = True
        elif template:
            allowed = True
    if not allowed or not file_path(file).is_file():
        raise HTTPException(404, "Файл не найден")
    audit(db, user, "file.download", identifier)
    return FileResponse(file_path(file), filename=file.name)


@app.get("/api/admin/users")
def admin_users(user=Depends(admin), db=Depends(get_db)):
    return [public_user(x) for x in db.scalars(select(User).order_by(User.created.desc()))]


@app.patch("/api/admin/users/{identifier}")
def edit_user(identifier: str, body: s.AdminUserInput, user=Depends(admin), db=Depends(get_db)):
    admins = list(db.scalars(select(User).where(User.role == "admin", User.active.is_(True)).order_by(User.id).with_for_update()))
    row = db.get(User, identifier)
    if not row:
        raise HTTPException(404, "Пользователь не найден")
    if row.role == "admin" and row.active and (not body.active or body.role != "admin") and len(admins) <= 1:
        raise HTTPException(409, "Нельзя отключить последнего администратора")
    row.active, row.role = body.active, body.role
    revoke_sessions(db, row.id)
    audit(db, user, "admin.user_update", row.id, **body.model_dump())
    return public_user(row)


@app.post("/api/admin/users/{identifier}/password")
def admin_password(identifier: str, body: s.AdminPasswordInput, user=Depends(admin), db=Depends(get_db)):
    password_valid(body.password)
    rate_limit(db, "admin-password:" + user.id, 30, 3600)
    target = db.scalar(select(User).where(User.id == identifier).with_for_update())
    if not target:
        raise HTTPException(404, "Пользователь не найден")
    target.password_hash = hasher.hash(body.password)
    revoke_sessions(db, target.id)
    audit(db, user, "admin.password_changed", target.id)
    return {"ok": True, "sessions_revoked": True}


@app.get("/api/admin/audit")
def audit_list(offset: int = 0, user_id: str = "", user=Depends(admin), db=Depends(get_db)):
    query = select(Audit)
    if user_id:
        query = query.where(Audit.user_id == user_id)
    return [public(x) for x in db.scalars(query.order_by(Audit.created.desc()).offset(max(0, offset)).limit(100))]


@app.get("/api/admin/status")
def admin_status(user=Depends(admin), db=Depends(get_db)):
    import httpx
    from redis import Redis
    checks = {"database": "ok"}
    try:
        Redis.from_url(settings().redis_url, socket_connect_timeout=2).ping()
        checks["redis"] = "ok"
    except Exception:
        checks["redis"] = "unavailable"
    try:
        result = httpx.get(settings().protocall_ollama_host + "/api/tags", timeout=3)
        result.raise_for_status()
        checks["ollama"] = [x["name"] for x in result.json().get("models", [])]
    except Exception:
        checks["ollama"] = "unavailable"
    checks["storage_bytes"] = db.scalar(select(func.coalesce(func.sum(StoredFile.size), 0)))
    checks["jobs"] = [public(x, ("payload",)) for x in db.scalars(select(Job).order_by(Job.created.desc()).limit(100))]
    return checks
