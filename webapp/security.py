import hashlib
import secrets
import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request
from sqlalchemy import delete, select

from webapp.db import get_db
from webapp.models import Audit, LoginSession, RateLimit, User
from webapp.settings import settings

hasher = PasswordHasher()
DUMMY_HASH = hasher.hash(secrets.token_urlsafe(32))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_valid(value):
    if not 8 <= len(value) <= 128 or not any(c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ" for c in value):
        raise HTTPException(422, "Пароль: 8–128 символов и хотя бы одна латинская буква")
    return value


def verify_password(password, hashed):
    try:
        return hasher.verify(hashed, password)
    except (VerificationError, InvalidHashError):
        return False


def audit(db, user, action, object_id=None, **details):
    db.add(Audit(user_id=user.id if user else None, action=action, object_id=object_id, details=details))


def rate_limit(db, key, maximum, seconds=900):
    # PostgreSQL transaction lock also serializes creation of a new rate bucket.
    key = digest(key)
    if db.bind.dialect.name == "postgresql":
        from sqlalchemy import text
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": int(key[:15], 16)})
    row = db.get(RateLimit, key)
    now = time.time()
    if not row:
        row = RateLimit(key=key, count=0, expires=now + seconds)
        db.add(row)
    if row.expires <= now:
        row.count, row.expires = 0, now + seconds
    if row.count >= maximum:
        db.commit()
        raise HTTPException(429, "Слишком много запросов. Попробуйте позже")
    row.count += 1
    db.commit()  # Failed authentication must not roll back the rate counter.


def current_user(request: Request, db=Depends(get_db)):
    raw = request.cookies.get("pc_session", "")
    session = db.scalar(select(LoginSession).where(LoginSession.token_hash == digest(raw)))
    if not session or session.expires < time.time():
        raise HTTPException(401, "Войдите в приложение")
    user = db.get(User, session.user_id)
    if not user or not user.active:
        raise HTTPException(401, "Учётная запись недоступна")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        if not secrets.compare_digest(request.headers.get("X-CSRF-Token", ""), session.csrf):
            raise HTTPException(403, "Недействительный CSRF-токен")
    request.state.login_session = session
    request.state.user_id = user.id
    return user


def admin(user=Depends(current_user)):
    if user.role != "admin":
        raise HTTPException(403, "Требуются права администратора")
    return user


def new_session(db, user, response):
    raw = secrets.token_urlsafe(48)
    row = LoginSession(user_id=user.id, token_hash=digest(raw), csrf=secrets.token_hex(32), expires=time.time() + settings().session_hours * 3600)
    db.add(row)
    response.set_cookie("pc_session", raw, max_age=settings().session_hours * 3600,
                        httponly=True, secure=settings().cookie_secure, samesite="lax", path="/")
    return row.csrf


def revoke_sessions(db, user_id):
    db.execute(delete(LoginSession).where(LoginSession.user_id == user_id))
