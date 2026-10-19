from fastapi import HTTPException
from sqlalchemy import or_, select

from webapp.models import Library, LibrarySpeaker, Meeting, Preset, Revision, Sample, Speaker, StoredFile, Template
from webapp.security import audit


def public(row, exclude=()):
    return {c.name: getattr(row, c.name) for c in row.__table__.columns if c.name not in exclude}


def public_user(user):
    return public(user, ("password_hash",))


def library_access(db, identifier, user, write=False):
    row = db.get(Library, identifier)
    if not row:
        raise HTTPException(404, "База не найдена")
    if user.role == "admin" or row.owner_id == user.id:
        return row
    grant = row.grants.get(user.id)
    if grant not in ({"write"} if write else {"read", "write"}):
        raise HTTPException(404, "База не найдена")
    return row


def meeting_access(db, identifier, user, lock=False):
    query = select(Meeting).where(Meeting.id == identifier)
    row = db.scalar(query.with_for_update() if lock else query)
    if not row or (user.role != "admin" and row.owner_id != user.id):
        raise HTTPException(404, "Совещание не найдено")
    return row


def template_access(db, identifier, user):
    row = db.get(Template, identifier)
    if not row or not (row.owner_id == user.id or row.shared or user.role == "admin"):
        raise HTTPException(404, "Шаблон не найден")
    return row


def library_speakers(db, identifier):
    linked = select(LibrarySpeaker.speaker_id).where(LibrarySpeaker.library_id == identifier)
    return select(Speaker).where(or_(Speaker.library_id == identifier, Speaker.id.in_(linked)))


def speaker_access(db, identifier, user, write=False):
    row = db.get(Speaker, identifier)
    if not row:
        raise HTTPException(404, "Спикер не найден")
    if row.library_id is None:
        if write and row.owner_id != user.id and user.role != "admin":
            raise HTTPException(403, "Общего спикера редактирует его автор или администратор")
    else:
        library_access(db, row.library_id, user, write)
    return row


def snapshot_preset(db, identifier, user):
    if not identifier:
        return {"speakers": []}
    preset = db.get(Preset, identifier)
    if not preset or preset.archived:
        raise HTTPException(404, "Пресет не найден")
    library = library_access(db, preset.library_id, user)
    if library.archived:
        raise HTTPException(409, "База архивирована")
    speakers = []
    for speaker_id in preset.speaker_ids:
        speaker = db.get(Speaker, speaker_id)
        if not speaker or speaker.archived or not (
            speaker.library_id == library.id or
            (speaker.library_id is None and db.get(LibrarySpeaker, (library.id, speaker.id)))
        ):
            continue
        samples = []
        for sample in db.scalars(select(Sample).where(Sample.speaker_id == speaker.id, Sample.active.is_(True), Sample.status == "ready")):
            file = db.get(StoredFile, sample.file_id)
            samples.append({"file_id": file.id, "path": file.path, "sha256": file.sha256})
        speakers.append({"id": speaker.id, "name": speaker.name, "employee_id": speaker.employee_id, "position": speaker.position, "samples": samples})
    return {"id": preset.id, "name": preset.name, "version": preset.version, "library_id": library.id, "speakers": speakers}


def add_revision(db, meeting, author_id, text, source):
    meeting.current_version += 1
    meeting.approved_version = None
    row = Revision(meeting_id=meeting.id, author_id=author_id, version=meeting.current_version,
                   transcript_version=meeting.transcript_version, text=text, source=source)
    db.add(row)
    return row


def latest_revision(db, meeting):
    return db.scalar(select(Revision).where(Revision.meeting_id == meeting.id, Revision.version == meeting.current_version))
