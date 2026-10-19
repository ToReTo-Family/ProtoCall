import hashlib
import zipfile
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import func, select

from webapp.models import StoredFile, User, uid
from webapp.settings import settings

AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".ogg", ".flac", ".mp4", ".webm"}


def file_path(file):
    root = settings().data_root.resolve()
    path = (root / file.path).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Invalid storage path")
    return path


def store_upload(db, user, upload, kind, extensions=None):
    name = Path((upload.filename or "file").replace("\\", "/")).name[:255]
    extension = Path(name).suffix.lower()
    if extensions and extension not in extensions:
        raise HTTPException(422, "Неподдерживаемый формат файла")
    # Serialize per-user uploads to enforce quotas under concurrent requests.
    db.scalar(select(User).where(User.id == user.id).with_for_update())
    used = db.scalar(select(func.coalesce(func.sum(StoredFile.size), 0)).where(StoredFile.owner_id == user.id))
    limit = min(settings().max_upload_mb * 1048576, settings().user_storage_mb * 1048576 - used)
    if kind == "template":
        limit = min(limit, 20 * 1048576)
    elif kind == "sample":
        limit = min(limit, 50 * 1048576)
    elif kind == "avatar":
        limit = min(limit, 5 * 1048576)
    identifier = uid()
    relative = f"files/{user.id}/{identifier}{extension}"
    path = settings().data_root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    size, digest = 0, hashlib.sha256()
    try:
        with path.open("xb") as output:
            while block := upload.file.read(1024 * 1024):
                size += len(block)
                if size > limit:
                    raise HTTPException(413, "Превышен размер загрузки или квота хранилища")
                digest.update(block)
                output.write(block)
        if size == 0:
            raise HTTPException(422, "Пустой файл")
        if extension == ".docx":
            validate_docx(path)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    row = StoredFile(id=identifier, owner_id=user.id, name=name, path=relative, size=size, sha256=digest.hexdigest(), kind=kind)
    db.add(row)
    db.info.setdefault("created_paths", []).append(path)
    db.flush()
    return row


def validate_docx(path):
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > 2000 or sum(e.file_size for e in entries) > 50 * 1048576:
                raise ValueError("DOCX too large")
            if "word/document.xml" not in archive.namelist():
                raise ValueError("Not a DOCX")
            for entry in entries:
                if "vbaProject" in entry.filename or entry.filename.startswith("word/embeddings/"):
                    raise ValueError("Embedded objects are not supported")
                if entry.filename.endswith(".rels"):
                    content = archive.read(entry)
                    if b'TargetMode="External"' in content and b"/image" in content:
                        raise ValueError("External images are not supported")
    except (ValueError, zipfile.BadZipFile, RuntimeError) as exc:
        raise HTTPException(422, "Некорректный DOCX или неподдерживаемые вложенные объекты") from exc


def extract_template(file):
    path = file_path(file)
    if path.suffix.lower() == ".docx":
        from docx import Document
        doc = Document(path)
        text = "\n".join([p.text for p in doc.paragraphs] + [" | ".join(c.text for c in row.cells) for table in doc.tables for row in table.rows])
    else:
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeError as exc:
            raise HTTPException(422, "Текстовый шаблон должен быть в UTF-8") from exc
    if len(text) > 50000:
        raise HTTPException(422, "Шаблон содержит более 50 000 символов")
    return text
