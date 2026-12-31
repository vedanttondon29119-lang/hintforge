from datetime import timedelta
import hashlib
import hmac
import os
import secrets
import threading
import warnings

from dotenv import load_dotenv
from fastapi import HTTPException, Request, Response, status
import jwt
from jwt.exceptions import InvalidTokenError
from pwdlib import PasswordHash

from storage.db import get_user_by_id, utc_now

load_dotenv()

IS_PROD = os.getenv("ENV", "dev").strip().lower() == "production"
ALGORITHM = "HS256"
COOKIE_NAME = "hintforge_token"
ACCESS_TOKEN_EXPIRE_DAYS = 7

_raw_samesite = os.getenv("COOKIE_SAMESITE", "lax").strip().lower()
COOKIE_SAMESITE = _raw_samesite if _raw_samesite in ("lax", "strict", "none") else "lax"
TRUSTED_PROXY_HEADER = os.getenv("TRUSTED_PROXY_HEADER", "").strip().lower()
try:
    TRUSTED_PROXY_COUNT = max(0, int(os.getenv("TRUSTED_PROXY_COUNT", "1" if IS_PROD else "0").strip()))
except ValueError:
    TRUSTED_PROXY_COUNT = 1 if IS_PROD else 0

_raw_secret = os.getenv("JWT_SECRET_KEY", "").strip()
if IS_PROD and len(_raw_secret) < 32:
    raise RuntimeError("JWT_SECRET_KEY (>= 32 chars) is mandatory when ENV=production.")
if not _raw_secret:
    warnings.warn("JWT_SECRET_KEY not set — using ephemeral dev secret.", stacklevel=1)
    _raw_secret = secrets.token_hex(32)
SECRET_KEY = _raw_secret

_password_hash = PasswordHash.recommended()
_argon2_semaphore = threading.Semaphore(2)
DUMMY_ARGON2_HASH = _password_hash.hash("hintforge-dummy-timing-shield-2026")
_HEX_CHARS = frozenset("0123456789abcdef")


def _pwd_fingerprint(password_hash: str) -> str:
    """Short keyed fingerprint of the stored password hash; changes on password reset."""
    return hmac.new(SECRET_KEY.encode(), password_hash.encode(), hashlib.sha256).hexdigest()[:16]


def hash_password(plain_password: str) -> str:
    with _argon2_semaphore:
        return _password_hash.hash(plain_password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    with _argon2_semaphore:
        return _password_hash.verify(plain_password, hashed_password)


def verify_password_constant_time(plain_password: str, user: dict | None) -> bool:
    target_hash = user["password_hash"] if user else DUMMY_ARGON2_HASH
    matched = verify_password(plain_password, target_hash)
    return bool(user) and matched


def get_client_ip(request: Request) -> str:
    if TRUSTED_PROXY_HEADER:
        val = request.headers.get(TRUSTED_PROXY_HEADER, "").strip()
        if val:
            return val
    if TRUSTED_PROXY_COUNT > 0:
        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            idx = max(0, len(parts) - TRUSTED_PROXY_COUNT)
            return parts[idx]
    return request.client.host if request.client else "127.0.0.1"


def create_access_token(
    subject: str,
    expires_days: int = ACCESS_TOKEN_EXPIRE_DAYS,
    pwd_hash: str | None = None,
) -> str:
    now = utc_now()
    payload = {
        "sub": str(subject),
        "jti": secrets.token_hex(8),
        "iat": now,
        "exp": now + timedelta(days=expires_days),
    }
    if pwd_hash is not None:
        payload["pwv"] = _pwd_fingerprint(pwd_hash)
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict:
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session. Please sign in again.",
        ) from exc


def _cookie_is_secure(request: Request | None = None) -> bool:
    if IS_PROD or COOKIE_SAMESITE == "none":
        return True
    if request is not None and request.headers.get("x-forwarded-proto", "").lower() == "https":
        return True
    return False


def set_auth_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        secure=_cookie_is_secure(request),
        samesite=COOKIE_SAMESITE,
        max_age=ACCESS_TOKEN_EXPIRE_DAYS * 24 * 3600,
        path="/",
    )


def clear_auth_cookie(response: Response, request: Request | None = None) -> None:
    response.delete_cookie(
        key=COOKIE_NAME,
        path="/",
        secure=_cookie_is_secure(request),
        httponly=True,
        samesite=COOKIE_SAMESITE,
    )


def get_current_user(request: Request) -> dict:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")

    payload = decode_access_token(token)
    sub = str(payload.get("sub", ""))
    jti = str(payload.get("jti", ""))

    if sub.startswith("demo_") and len(sub) == 13 and all(c in _HEX_CHARS for c in sub[5:]):
        return {
            "id": 0,
            "username": "demo",
            "email": "demo@hintforge.local",
            "workspace_id": sub,
            "jti": jti,
            "is_demo": True,
        }

    try:
        user_id = int(sub)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token subject.") from exc

    user = get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User account not found.")

    pwv = payload.get("pwv")
    expected_pwv = _pwd_fingerprint(user["password_hash"])
    if not isinstance(pwv, str) or not hmac.compare_digest(pwv, expected_pwv):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session invalidated. Please sign in again.",
        )

    return {
        "id": user["id"],
        "username": user["username"],
        "email": user["email"],
        "workspace_id": f"u_{user['id']}",
        "jti": jti,
        "is_demo": False,
    }
