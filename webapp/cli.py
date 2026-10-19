import argparse
import getpass
import hashlib
import shutil
import sqlite3
from pathlib import Path

from sqlalchemy import select

from webapp.db import session_scope
from webapp.models import Audit, Library, Preset, Sample, Speaker, StoredFile, User
from webapp.security import hasher, password_valid, revoke_sessions
from webapp.settings import settings


def main():
    parser = argparse.ArgumentParser(description="ProtoCall administration")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("admin", help="Create or promote an administrator")
    create.add_argument("email")
    password_command = sub.add_parser("set-password", help="Set a password without email; requires privileged server access")
    password_command.add_argument("email")
    migrate = sub.add_parser("import-speakers", help="Import the legacy SQLite speaker database once")
    migrate.add_argument("--source", type=Path, required=True)
    migrate.add_argument("--owner", required=True)
    migrate.add_argument("--name", default="Импортированная база")
    args = parser.parse_args()
    if args.command == "admin":
        from pydantic import TypeAdapter, EmailStr
        email = str(TypeAdapter(EmailStr).validate_python(args.email)).lower()
        with session_scope() as db:
            user = db.scalar(select(User).where(User.email == email))
            if not user:
                password = password_valid(getpass.getpass("Password (not echoed): "))
                if password != getpass.getpass("Repeat password: "):
                    raise SystemExit("Passwords do not match")
                user = User(email=email, name="Администратор", password_hash=hasher.hash(password))
                db.add(user)
                db.flush()
            user.role, user.active = "admin", True
            db.add(Audit(user_id=user.id, action="admin.cli_promote", object_id=user.id, details={}))
        print("Administrator ready")
    elif args.command == "set-password":
        with session_scope() as db:
            user = db.scalar(select(User).where(User.email == args.email.strip().lower()).with_for_update())
            if not user:
                raise SystemExit("User does not exist")
            password = password_valid(getpass.getpass("New password (not echoed): "))
            if password != getpass.getpass("Repeat password: "):
                raise SystemExit("Passwords do not match")
            user.password_hash = hasher.hash(password)
            revoke_sessions(db, user.id)
            db.add(Audit(user_id=user.id, action="admin.cli_password_changed", object_id=user.id, details={"via": "server_cli"}))
        print("Password changed; all sessions revoked")
    else:
        source = args.source.resolve()
        database = source / "metadata.db"
        if not database.is_file():
            raise SystemExit("metadata.db not found")
        fingerprint = hashlib.sha256(database.read_bytes()).hexdigest()
        with session_scope() as db:
            user = db.scalar(select(User).where(User.email == args.owner.lower()))
            if not user:
                raise SystemExit("Owner does not exist")
            if db.scalar(select(Audit.id).where(Audit.action == "legacy.import", Audit.object_id == fingerprint)):
                raise SystemExit("This database was already imported")
            library = Library(owner_id=user.id, name=args.name, description="Импорт из SQLite")
            db.add(library)
            db.flush()
            ids = []
            with sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True) as old:
                old.row_factory = sqlite3.Row
                for item in old.execute("SELECT * FROM speakers"):
                    speaker = Speaker(library_id=library.id, owner_id=user.id, employee_id=item["employee_id"], name=item["full_name"], position=item["position"] or "", department=item["department"] or "")
                    db.add(speaker)
                    db.flush()
                    ids.append(speaker.id)
                    for sample in old.execute("SELECT * FROM voice_samples WHERE speaker_id = ?", (item["id"],)):
                        original = (source / sample["file_path"]).resolve()
                        if not original.is_relative_to(source) or not original.is_file():
                            raise ValueError("Missing or invalid sample: " + str(sample["id"]))
                        relative = f"import/{library.id}/{speaker.id}/{sample['id']}.wav"
                        destination = settings().data_root / relative
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(original, destination)
                        file = StoredFile(owner_id=user.id, name=original.name, path=relative, size=destination.stat().st_size, sha256=hashlib.sha256(destination.read_bytes()).hexdigest(), kind="sample")
                        db.add(file)
                        db.flush()
                        db.add(Sample(speaker_id=speaker.id, file_id=file.id, active=bool(sample["is_active"]), duration=sample["duration_sec"], status="ready"))
            db.add(Preset(library_id=library.id, name="Все участники", description="Создан при импорте", speaker_ids=ids))
            db.add(Audit(user_id=user.id, action="legacy.import", object_id=fingerprint, details={"library_id": library.id, "count": len(ids)}))
        print(f"Imported {len(ids)} speakers; original files unchanged")


if __name__ == "__main__":
    main()
