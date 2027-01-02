from contextlib import asynccontextmanager
import difflib
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Annotated, Literal
from urllib.parse import urlparse

import anyio
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.exc import IntegrityError

from auth import (
    COOKIE_NAME,
    IS_PROD,
    SECRET_KEY,
    clear_auth_cookie,
    create_access_token,
    decode_access_token,
    get_client_ip,
    get_current_user,
    hash_password,
    set_auth_cookie,
    verify_password_constant_time,
)
from drills import get_cached_drill_hint, get_public_drills
from problem_import import ImportFailed, import_problem
from llm import BYOKError, extract_revision_card, get_configured_providers, stream_tutor_reply
from runner import run_test_suite
from schemas import (
    BUG_CATEGORIES,
    LANGUAGES,
    TOPICS,
    VERDICTS,
    CleanEmail,
    LanguageType,
    NonEmptyPassword,
    NonEmptyUsername,
    RevisionCard,
)
from storage.db import (
    check_and_consume_quota,
    check_db_ready,
    consume_rate_limit,
    create_user,
    delete_account,
    delete_card,
    delete_session,
    export_cards_csv,
    export_cards_markdown,
    get_bug_analytics,
    get_cards,
    get_db_label,
    get_quota_status,
    get_user_by_email,
    get_user_by_id,
    get_user_by_username,
    get_vault_stats,
    init_db,
    list_sessions,
    load_session,
    migrate_demo_workspace,
    purge_expired_demo_workspaces,
    purge_stale_rate_limits,
    refund_quota,
    replace_session_messages,
    rollback_session_turn,
    save_card,
    save_session,
    seed_demo_workspace,
    update_card,
    update_review_schedule,
    update_session_workspace,
)

from resources import match_lectures_for_weaknesses
from storage.db import get_mistake_weaknesses

logging.basicConfig(level=logging.INFO, format='{"ts":"%(asctime)s","level":"%(levelname)s","msg":%(message)s}')
logger = logging.getLogger("hintforge")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
STATIC_DIR.mkdir(exist_ok=True)
INDEX_FILE = STATIC_DIR / "index.html"

MAX_BODY_BYTES = 256 * 1024
ALLOWED_ORIGINS = {o.strip().rstrip("/").lower() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()}
FRAME_ANCESTORS = os.getenv("FRAME_ANCESTORS", "").strip() or "'none'"
CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self' https://cdnjs.cloudflare.com https://cdn.jsdelivr.net 'wasm-unsafe-eval'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdnjs.cloudflare.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' data:; "
    "connect-src 'self' https://cdn.jsdelivr.net; "
    "worker-src 'self' blob:; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    f"frame-ancestors {FRAME_ANCESTORS}"
)
_runner_semaphore = threading.Semaphore(3)
_last_cleanup_ts = 0.0


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    purge_expired_demo_workspaces(24)
    purge_stale_rate_limits(48)
    yield


app = FastAPI(
    title="HintForge API",
    lifespan=lifespan,
    openapi_url=None if IS_PROD else "/openapi.json",
    docs_url=None if IS_PROD else "/docs",
    redoc_url=None if IS_PROD else "/redoc",
)


class SecurityMiddleware:
    """Pure ASGI (not BaseHTTPMiddleware) so client disconnects reach streaming responses directly."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        path, method = request.url.path, request.method

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                if FRAME_ANCESTORS == "'none'":
                    headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
                headers["Content-Security-Policy"] = CSP_HEADER
                if path == "/" or path.startswith("/static/"):
                    headers["Cache-Control"] = "no-cache"
            await send(message)

        rejection = self._reject(request, path, method)
        if rejection is not None:
            return await rejection(scope, receive, send_with_headers)
        await self.app(scope, receive, send_with_headers)

    @staticmethod
    def _reject(request: Request, path: str, method: str) -> JSONResponse | None:
        if method in ("POST", "PUT", "PATCH"):
            if "chunked" in request.headers.get("transfer-encoding", "").lower():
                return JSONResponse({"detail": "Chunked transfer encoding not supported; send Content-Length."}, status_code=411)
            content_length = request.headers.get("content-length")
            if content_length and content_length.isdigit() and int(content_length) > MAX_BODY_BYTES:
                return JSONResponse({"detail": "Payload too large (max 256 KB)."}, status_code=413)

        if path.startswith("/api/") and method in ("POST", "PUT", "PATCH", "DELETE"):
            if request.headers.get("x-requested-with") != "HintForge":
                return JSONResponse({"detail": "Missing CSRF header."}, status_code=403)
            origin = request.headers.get("origin")
            if origin:
                origin_clean = origin.rstrip("/").lower()
                host_clean = request.headers.get("host", "").strip().lower()
                if urlparse(origin_clean).netloc != host_clean and origin_clean not in ALLOWED_ORIGINS:
                    return JSONResponse({"detail": "Origin not allowed."}, status_code=403)
        return None


app.add_middleware(SecurityMiddleware)


class FinalizingStreamingResponse(StreamingResponse):
    """Runs `finalize` when the response ends for any reason, including client disconnect."""

    def __init__(self, content, finalize, **kwargs):
        super().__init__(content, **kwargs)
        self._finalize = finalize

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(self._finalize)


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# --- Request Models ---
class RegisterRequest(BaseModel):
    username: NonEmptyUsername
    email: CleanEmail
    password: NonEmptyPassword
    keep_demo: bool = False


class LoginRequest(BaseModel):
    email: CleanEmail
    password: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class DeleteAccountRequest(BaseModel):
    password: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class TestCasePayload(BaseModel):
    stdin: Annotated[str, StringConstraints(max_length=16000)] = ""
    expected_output: Annotated[str, StringConstraints(max_length=16000)] = ""


class SessionPatchRequest(BaseModel):
    title: Annotated[str, StringConstraints(max_length=160)] = ""
    language: LanguageType = "C++"
    verdict: Annotated[str, StringConstraints(max_length=64)] = "Wrong Output / WA"
    constraints: Annotated[str, StringConstraints(max_length=255)] = ""
    problem_statement: Annotated[str, StringConstraints(max_length=8000)] = ""
    code_snippet: Annotated[str, StringConstraints(max_length=15000)] = ""
    test_cases: list[TestCasePayload] = Field(default_factory=list, max_length=10)


class ChatRequest(BaseModel):
    session_id: int | None = None
    drill_id: Annotated[str, StringConstraints(max_length=64)] | None = None
    use_cache: bool = False
    run_proof: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{0,64}$")] = ""
    problem_title: Annotated[str, StringConstraints(max_length=160)] = ""
    problem_statement: Annotated[str, StringConstraints(max_length=8000)] = ""
    language: LanguageType = "C++"
    verdict: Annotated[str, StringConstraints(max_length=64)] = "Wrong Output / WA"
    constraints: Annotated[str, StringConstraints(max_length=255)] = ""
    code_snippet: Annotated[str, StringConstraints(min_length=1, max_length=15000)]
    previous_code: Annotated[str, StringConstraints(max_length=15000)] | None = None
    test_cases: list[TestCasePayload] = Field(default_factory=list, max_length=10)
    hint_level: int = Field(default=1, ge=1, le=4)
    user_input: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=3000)]


class SuiteRunRequest(BaseModel):
    language: LanguageType = "C++"
    code: Annotated[str, StringConstraints(min_length=1, max_length=15000)]
    test_cases: list[TestCasePayload] = Field(default_factory=list, max_length=10)
    timeout_sec: float = Field(default=2.5, ge=0.5, le=5.0)


class ExtractCardRequest(BaseModel):
    session_id: int | None = None
    problem_title: Annotated[str, StringConstraints(max_length=160)] = ""
    problem_statement: Annotated[str, StringConstraints(max_length=8000)] = ""
    language: LanguageType = "C++"
    verdict: Annotated[str, StringConstraints(max_length=64)] = "Wrong Output / WA"
    constraints: Annotated[str, StringConstraints(max_length=255)] = ""
    code_snippet: Annotated[str, StringConstraints(min_length=1, max_length=15000)]


class SaveCardRequest(BaseModel):
    card: RevisionCard
    due_today: bool = False


class ReviewRequest(BaseModel):
    rating: Literal["forgot", "shaky", "solid"]


class ImportRequest(BaseModel):
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=300)]


def _run_proof(ws: str, code: str) -> str:
    """Signed proof that this workspace ran tests on exactly this code."""
    return hmac.new(SECRET_KEY.encode(), f"{ws}\n{code.strip()}".encode(), hashlib.sha256).hexdigest()


def _require_effort(ws: str, req: ChatRequest, first_code: str, l3_code: str) -> None:
    baseline = l3_code if req.hint_level >= 4 else first_code
    if baseline.strip() == req.code_snippet.strip():
        msg = (
            "Level 4 is locked. Apply the Level 3 killer case (edit your code), then press Run Tests."
            if req.hint_level >= 4
            else "Level 3 is locked. Edit your code using the hints, then press Run Tests."
        )
        raise HTTPException(status_code=400, detail=msg)
    if not hmac.compare_digest(req.run_proof, _run_proof(ws, req.code_snippet)):
        raise HTTPException(
            status_code=400,
            detail=f"Press Run Tests on your edited code to unlock Level {req.hint_level}.",
        )


def _derive_title(statement: str, code: str) -> str:
    for line in (statement or "").splitlines():
        clean = line.strip().lstrip("#").strip()
        if len(clean) >= 3:
            return clean[:60]
    m = re.search(r"\bdef\s+([A-Za-z_]\w*)\s*\(|\b([A-Za-z_]\w*)\s*\([^()]*\)\s*\{", code or "")
    if m:
        name = m.group(1) or m.group(2)
        if name not in ("main", "if", "for", "while", "switch"):
            return name[:60]
    return "Untitled Problem"


def _demo_bucket(request: Request) -> str:
    return f"demo_q:{get_client_ip(request)}"


def _make_diff(buggy: str, fixed: str) -> str:
    lines = difflib.unified_diff(buggy.splitlines(), fixed.splitlines(), fromfile="before", tofile="after", lineterm="")
    return "\n".join(lines) or "(No line differences)"


def _valid_email(email: str) -> bool:
    if " " in email:
        return False
    local, sep, domain = email.partition("@")
    return bool(sep and local and "." in domain and not domain.startswith(".") and not domain.endswith("."))


# --- Health & Root ---
@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/ready")
def ready():
    try:
        check_db_ready()
        return {"status": "ready", "storage": get_db_label()}
    except Exception:
        logger.exception('"readiness check failed"')
        raise HTTPException(status_code=503, detail="Database unavailable.")


@app.get("/")
def serve_index():
    if not INDEX_FILE.is_file():
        raise HTTPException(status_code=404, detail="static/index.html not found.")
    return FileResponse(INDEX_FILE)


# --- Auth Endpoints ---
@app.post("/api/auth/register")
def api_register(req: RegisterRequest, request: Request, response: Response):
    ip = get_client_ip(request)
    ok, msg, _ = consume_rate_limit(f"auth_reg:{ip}", max_requests=5, window_seconds=60)
    if not ok:
        raise HTTPException(status_code=429, detail=msg)

    clean_email = req.email.lower()
    if not _valid_email(clean_email):
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    if get_user_by_email(clean_email):
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    if get_user_by_username(req.username):
        raise HTTPException(status_code=409, detail="That username is already taken.")

    demo_ws = None
    if req.keep_demo:
        tok = request.cookies.get(COOKIE_NAME)
        if tok:
            try:
                sub = str(decode_access_token(tok).get("sub", ""))
                if sub.startswith("demo_") and len(sub) == 13:
                    demo_ws = sub
            except HTTPException:
                pass

    pw_hash = hash_password(req.password)
    try:
        user = create_user(req.username, clean_email, pw_hash)
    except IntegrityError:
        raise HTTPException(status_code=409, detail="Username or email is already registered.")

    new_ws = f"u_{user['id']}"
    if demo_ws:
        migrate_demo_workspace(demo_ws, new_ws)

    token = create_access_token(str(user["id"]), pwd_hash=pw_hash)
    set_auth_cookie(response, request, token)
    u_dict = {**user, "workspace_id": new_ws, "is_demo": False}
    return {"user": u_dict, "quota": get_quota_status(user["id"], False, "")}


@app.post("/api/auth/login")
def api_login(req: LoginRequest, request: Request, response: Response):
    ip = get_client_ip(request)
    ok, msg, _ = consume_rate_limit(f"auth_login:{ip}", max_requests=5, window_seconds=60)
    if not ok:
        raise HTTPException(status_code=429, detail=msg)

    ok, msg, _ = consume_rate_limit(f"auth_acct:{req.email.lower()}"[:160], max_requests=10, window_seconds=900)
    if not ok:
        raise HTTPException(status_code=429, detail=msg)

    user = get_user_by_email(req.email)
    if not verify_password_constant_time(req.password, user):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    token = create_access_token(str(user["id"]), pwd_hash=user["password_hash"])
    set_auth_cookie(response, request, token)
    u_dict = {"id": user["id"], "username": user["username"], "email": user["email"], "workspace_id": f"u_{user['id']}", "is_demo": False}
    return {"user": u_dict, "quota": get_quota_status(user["id"], False, "")}


@app.post("/api/auth/demo")
def api_demo_login(request: Request, response: Response):
    global _last_cleanup_ts
    ip = get_client_ip(request)
    ok, msg, _ = consume_rate_limit(f"auth_demo:{ip}", max_requests=10, window_seconds=3600)
    if not ok:
        raise HTTPException(status_code=429, detail=msg)

    ok, msg, _ = consume_rate_limit("auth_demo:all", max_requests=200, window_seconds=3600)
    if not ok:
        raise HTTPException(status_code=429, detail=msg)

    if time.monotonic() - _last_cleanup_ts > 3600:
        purge_expired_demo_workspaces(24)
        purge_stale_rate_limits(48)
        _last_cleanup_ts = time.monotonic()

    ws = f"demo_{secrets.token_hex(4)}"
    seed_demo_workspace(ws)
    token = create_access_token(ws)
    set_auth_cookie(response, request, token)
    u_dict = {"id": 0, "username": "demo", "email": "demo@hintforge.local", "workspace_id": ws, "is_demo": True}
    return {"user": u_dict, "quota": get_quota_status(0, True, _demo_bucket(request))}


@app.post("/api/auth/logout")
def api_logout(request: Request, response: Response):
    clear_auth_cookie(response, request)
    return {"status": "logged_out"}


@app.post("/api/auth/delete")
def api_delete_account(
    req: DeleteAccountRequest,
    request: Request,
    response: Response,
    user: dict = Depends(get_current_user),
):
    if user["is_demo"]:
        raise HTTPException(status_code=400, detail="Demo workspaces expire on their own.")
    ok, msg, _ = consume_rate_limit(f"auth_delete:{user['id']}", max_requests=5, window_seconds=60)
    if not ok:
        raise HTTPException(status_code=429, detail=msg)
    if not verify_password_constant_time(req.password, get_user_by_id(user["id"])):
        raise HTTPException(status_code=403, detail="Wrong password.")
    delete_account(user["id"])
    clear_auth_cookie(response, request)
    return {"deleted": True}


@app.get("/api/auth/me")
def api_me(request: Request, user: dict = Depends(get_current_user)):
    quota = get_quota_status(user["id"], user["is_demo"], _demo_bucket(request))
    return {"user": user, "quota": quota}


@app.get("/api/meta")
def api_meta():
    try:
        providers = get_configured_providers()
    except Exception:
        providers = []
    return {
        "storage": get_db_label(),
        "providers": providers,
        "languages": LANGUAGES,
        "topics": TOPICS,
        "bug_categories": BUG_CATEGORIES,
        "verdicts": VERDICTS,
        "drills": get_public_drills(),
    }


# --- Sessions ---
@app.get("/api/sessions")
def api_list_sessions(user: dict = Depends(get_current_user), limit: int = Query(default=25, ge=1, le=100)):
    return {"sessions": list_sessions(user["workspace_id"], limit=limit)}


@app.get("/api/sessions/{session_id}")
def api_load_session(session_id: int, user: dict = Depends(get_current_user)):
    data = load_session(user["workspace_id"], session_id)
    if data is None:
        raise HTTPException(status_code=404, detail="Session not found.")
    data["messages"] = [
        {"role": "user" if getattr(m, "type", "") == "human" else "assistant", "content": str(getattr(m, "content", ""))}
        for m in data["messages"]
    ]
    data["first_code"] = data.get("first_code") or data.get("code_snippet") or ""
    data["l3_code"] = data.get("l3_code") or ""
    data["reached_level"] = data["hint_level"] if data["messages"] else 0
    return data


@app.patch("/api/sessions/{session_id}")
def api_patch_session(session_id: int, req: SessionPatchRequest, user: dict = Depends(get_current_user)):
    title = req.title.strip() or _derive_title(req.problem_statement, req.code_snippet)
    ok = update_session_workspace(
        workspace_id=user["workspace_id"],
        session_id=session_id,
        title=title,
        language=req.language,
        verdict=req.verdict,
        constraints=req.constraints,
        problem_statement=req.problem_statement,
        code_snippet=req.code_snippet,
        test_cases=[tc.model_dump() for tc in req.test_cases],
    )
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {"saved": True, "title": title}


@app.delete("/api/sessions/{session_id}")
def api_delete_session(session_id: int, user: dict = Depends(get_current_user)):
    if not delete_session(user["workspace_id"], session_id):
        raise HTTPException(status_code=404, detail="Session not found.")
    return {"deleted": True}


# --- Socratic Coach Streaming ---
@app.post("/api/chat/stream")
def api_chat_stream(
    req: ChatRequest,
    request: Request,
    user: dict = Depends(get_current_user),
    x_user_gemini_key: str | None = Header(default=None),
):
    ws = user["workspace_id"]
    dbucket = _demo_bucket(request)
    byok = (x_user_gemini_key or "").strip() or None

    is_new_session = req.session_id is None
    history = []
    reached = 0
    first_code = ""
    l3_code = ""
    if req.session_id is not None:
        existing = load_session(ws, req.session_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        history = existing["messages"]
        reached = existing["hint_level"] if history else 0
        first_code = existing.get("first_code") or existing.get("code_snippet") or ""
        l3_code = existing.get("l3_code") or existing.get("code_snippet") or ""
    if req.hint_level > reached + 1:
        raise HTTPException(status_code=400, detail=f"Try Level {reached + 1} first. Hints unlock one level at a time.")

    cached_text = (
        get_cached_drill_hint(req.drill_id, req.hint_level, req.code_snippet, req.problem_statement)
        if req.use_cache
        else None
    )

    if cached_text is None and req.hint_level >= 3 and req.hint_level > reached:
        _require_effort(ws, req, first_code, l3_code)

    consumed_quota = False
    if cached_text is not None:
        quota = get_quota_status(user["id"], user["is_demo"], dbucket)
    elif byok:
        ok, msg, _ = consume_rate_limit(f"byok_cd:{ws}", max_requests=1000, window_seconds=3600, cooldown_seconds=3)
        if not ok:
            raise HTTPException(status_code=429, detail=msg)
        quota = get_quota_status(user["id"], user["is_demo"], dbucket)
    else:
        allowed, err_msg, quota = check_and_consume_quota(user["id"], user["is_demo"], dbucket)
        if not allowed:
            raise HTTPException(status_code=429, detail=err_msg)
        consumed_quota = True

    code_diff = ""
    if req.previous_code is not None and req.previous_code.strip() != req.code_snippet.strip():
        code_diff = _make_diff(req.previous_code, req.code_snippet)

    title = req.problem_title.strip() or _derive_title(req.problem_statement, req.code_snippet)
    with_user_turn = history + [HumanMessage(content=req.user_input)]
    new_reached = max(reached, req.hint_level)
    try:
        sid = save_session(
            workspace_id=ws,
            title=title,
            language=req.language,
            code_snippet=req.code_snippet,
            constraints=req.constraints,
            verdict=req.verdict,
            hint_level=new_reached,
            messages=with_user_turn,
            session_id=req.session_id,
            problem_statement=req.problem_statement,
            test_cases=[tc.model_dump() for tc in req.test_cases],
        )
    except Exception as exc:
        if consumed_quota:
            refund_quota(user["id"], user["is_demo"], dbucket)
        if isinstance(exc, ValueError):
            raise HTTPException(status_code=400, detail=str(exc))
        raise

    chunks: list[str] = []
    state = {"completed": False, "finalized": False, "quota": quota, "session_id": sid, "reached_level": new_reached}
    finalize_lock = threading.Lock()

    def finalize() -> None:
        """Idempotent: save generated text, or refund quota and roll back the dangling turn on 0 output."""
        with finalize_lock:
            if state["finalized"]:
                return
            state["finalized"] = True
            try:
                reply = "".join(chunks)
                if not reply.strip():
                    if consumed_quota:
                        refund_quota(user["id"], user["is_demo"], dbucket)
                        state["quota"] = get_quota_status(user["id"], user["is_demo"], dbucket)
                    rolled = rollback_session_turn(
                        ws, sid, with_user_turn, history, reached, delete_if_empty=is_new_session
                    )
                    if rolled:
                        state["reached_level"] = reached
                        if is_new_session:
                            state["session_id"] = None
                else:
                    replace_session_messages(ws, sid, with_user_turn, with_user_turn + [AIMessage(content=reply)])
            except Exception:
                logger.exception('"failed to finalize chat stream"')

    def frame(payload: dict) -> str:
        return json.dumps(payload) + "\n"

    def event_stream():
        yield frame({"type": "meta", "session_id": sid, "quota": quota, "reached_level": new_reached})
        try:
            if cached_text is not None:
                words = cached_text.split(" ")
                for i, w in enumerate(words):
                    piece = w + (" " if i < len(words) - 1 else "")
                    chunks.append(piece)
                    yield frame({"type": "chunk", "text": piece})
                    time.sleep(0.01)
            else:
                for chunk in stream_tutor_reply(
                    problem_title=title,
                    language=req.language,
                    verdict=req.verdict,
                    constraints=req.constraints,
                    code_snippet=req.code_snippet,
                    hint_level=req.hint_level,
                    chat_history=history,
                    user_input=req.user_input,
                    problem_statement=req.problem_statement,
                    code_diff=code_diff,
                    user_gemini_key=byok,
                ):
                    chunks.append(chunk)
                    yield frame({"type": "chunk", "text": chunk})
            state["completed"] = True
            finalize()
            yield frame({
                "type": "done",
                "session_id": state["session_id"],
                "quota": state["quota"],
                "reached_level": state["reached_level"],
                "cached": cached_text is not None,
            })
        except BYOKError as exc:
            logger.warning('"byok chat stream failed"')
            finalize()
            yield frame({
                "type": "error",
                "message": str(exc),
                "session_id": state["session_id"],
                "quota": state["quota"],
                "reached_level": state["reached_level"],
            })
        except Exception:
            logger.exception('"chat stream failed"')
            finalize()
            yield frame({
                "type": "error",
                "message": "The AI providers are busy or unavailable. Please try again.",
                "session_id": state["session_id"],
                "quota": state["quota"],
                "reached_level": state["reached_level"],
            })

    return FinalizingStreamingResponse(
        event_stream(),
        finalize,
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --- Problem import ---
@app.post("/api/problems/import")
def api_import_problem(req: ImportRequest, user: dict = Depends(get_current_user)):
    ok, msg, _ = consume_rate_limit(f"import:{user['workspace_id']}", max_requests=10, window_seconds=60)
    if not ok:
        raise HTTPException(status_code=429, detail=msg)
    try:
        return import_problem(req.url)
    except ImportFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))


# --- Runner ---
@app.post("/api/run/suite")
def api_run_suite(req: SuiteRunRequest, user: dict = Depends(get_current_user)):
    ok, msg, _ = consume_rate_limit(f"run:{user['workspace_id']}", max_requests=30, window_seconds=60)
    if not ok:
        raise HTTPException(status_code=429, detail=msg)
    if not _runner_semaphore.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="Runner is busy. Please retry in a few seconds.")
    try:
        result = run_test_suite(
            language=req.language,
            code=req.code,
            test_cases=[tc.model_dump() for tc in req.test_cases],
            timeout_sec=req.timeout_sec,
        )
        # Only mint run_proof after a real execution or a syntax-verified browser Pyodide fallback.
        if result.get("compile_status") == "OK" or result.get("browser_fallback") is True:
            result["run_proof"] = _run_proof(user["workspace_id"], req.code)
        return result
    finally:
        _runner_semaphore.release()


# --- Revision Vault ---
@app.post("/api/cards/extract")
def api_extract_card(
    req: ExtractCardRequest,
    request: Request,
    user: dict = Depends(get_current_user),
    x_user_gemini_key: str | None = Header(default=None),
):
    ws = user["workspace_id"]
    dbucket = _demo_bucket(request)
    byok = (x_user_gemini_key or "").strip() or None
    messages = []
    code = req.code_snippet
    if req.session_id is not None:
        s = load_session(ws, req.session_id)
        if s is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        messages = s["messages"]
        first = s.get("first_code") or ""
        if first and first.strip() != code.strip():
            code = f"// FIRST submitted version (take buggy_snippet from here)\n{first}\n\n// LATEST version\n{code}"

    if byok:
        ok, msg, _ = consume_rate_limit(f"byok_cd:{ws}", max_requests=1000, window_seconds=3600, cooldown_seconds=3)
        if not ok:
            raise HTTPException(status_code=429, detail=msg)
        quota = get_quota_status(user["id"], user["is_demo"], dbucket)
    else:
        allowed, err_msg, quota = check_and_consume_quota(user["id"], user["is_demo"], dbucket)
        if not allowed:
            raise HTTPException(status_code=429, detail=err_msg)

    try:
        card = extract_revision_card(
            problem_title=req.problem_title,
            language=req.language,
            verdict=req.verdict,
            constraints=req.constraints,
            code_snippet=code,
            messages=messages,
            problem_statement=req.problem_statement,
            user_gemini_key=byok,
        )
        return {"card": card.model_dump(), "quota": quota}
    except BYOKError as exc:
        logger.warning('"byok card extraction failed"')
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        logger.exception('"card extraction failed"')
        if not byok:
            refund_quota(user["id"], user["is_demo"], dbucket)
        raise HTTPException(status_code=502, detail="Card extraction failed. Please try again.")


@app.post("/api/cards/seed")
def api_seed_cards(user: dict = Depends(get_current_user)):
    added = seed_demo_workspace(user["workspace_id"])
    return {"added": added}


@app.get("/api/cards")
def api_get_cards(
    user: dict = Depends(get_current_user),
    due_only: bool = Query(default=False),
    topic: str = Query(default="All"),
    bug_category: str = Query(default="All"),
    search: str = Query(default=""),
):
    ws = user["workspace_id"]
    cards = get_cards(ws, due_only=due_only, topic=topic, bug_category=bug_category, search=search)
    for c in cards:
        c["diff"] = _make_diff(c["buggy_snippet"], c["fixed_snippet"])
    return {"stats": get_vault_stats(ws), "cards": cards}


@app.post("/api/cards")
def api_save_card(req: SaveCardRequest, user: dict = Depends(get_current_user)):
    try:
        cid = save_card(user["workspace_id"], req.card, due_today=req.due_today)
        return {"id": cid, "status": "saved"}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.put("/api/cards/{card_id}")
def api_update_card(card_id: int, card: RevisionCard, user: dict = Depends(get_current_user)):
    if not update_card(user["workspace_id"], card_id, card):
        raise HTTPException(status_code=404, detail="Card not found.")
    return {"id": card_id, "status": "updated"}


@app.delete("/api/cards/{card_id}")
def api_delete_card(card_id: int, user: dict = Depends(get_current_user)):
    if not delete_card(user["workspace_id"], card_id):
        raise HTTPException(status_code=404, detail="Card not found.")
    return {"deleted": True}


@app.post("/api/cards/{card_id}/review")
def api_review_card(card_id: int, req: ReviewRequest, user: dict = Depends(get_current_user)):
    next_date = update_review_schedule(user["workspace_id"], card_id, req.rating)
    if next_date is None:
        raise HTTPException(status_code=404, detail="Card not found.")
    return {"card_id": card_id, "next_review_date": str(next_date)}


@app.get("/api/analytics")
def api_analytics(user: dict = Depends(get_current_user)):
    return get_bug_analytics(user["workspace_id"])

@app.get("/api/recommendations")
def api_recommendations(
    limit: int = 5,
    user: dict = Depends(get_current_user),
):
    safe_limit = max(1, min(limit, 8))
    weaknesses = get_mistake_weaknesses(user["workspace_id"], limit=safe_limit + 3)
    items = match_lectures_for_weaknesses(weaknesses, limit=safe_limit)
    return {
        "recommendations": items,
        "weakness_count": len(weaknesses),
    }


@app.get("/api/vault/export")
def api_export_vault(format: Literal["md", "csv"] = Query(default="md"), user: dict = Depends(get_current_user)):
    ws = user["workspace_id"]
    if format == "csv":
        return PlainTextResponse(
            content=export_cards_csv(ws),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="hintforge_{ws}_anki.csv"'},
        )
    return PlainTextResponse(
        content=export_cards_markdown(ws),
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="hintforge_{ws}_vault.md"'},
    )
