from collections import Counter
import csv
from datetime import date, datetime, timedelta, timezone
import html
import io
import json
import os
from pathlib import Path
import re

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import (
    Column,
    Date,
    DateTime,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    and_,
    case,
    create_engine,
    delete,
    desc,
    event,
    func,
    inspect,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.exc import IntegrityError, OperationalError

from schemas import RevisionCard, normalize_card_dict, normalize_language

load_dotenv()

IS_PROD = os.getenv("ENV", "dev").strip().lower() == "production"
MAX_SESSIONS_PER_WORKSPACE = 100
MAX_CARDS_PER_WORKSPACE = 300
MAX_STORED_MESSAGES = 60


def _parse_day_offset() -> int:
    raw = os.getenv("DAY_OFFSET_MINUTES", "330").strip()
    try:
        return max(-720, min(840, int(raw)))
    except ValueError:
        return 330


# Day boundary for daily quotas and review schedules. 330 = IST (UTC+5:30).
DAY_OFFSET_MINUTES = _parse_day_offset()


def _resolve_db_url() -> tuple[str, bool]:
    raw = os.getenv("DATABASE_URL", "").strip()
    if raw.startswith("sqlite:"):
        if IS_PROD:
            raise RuntimeError("DATABASE_URL (PostgreSQL) is required when ENV=production.")
        return raw, False
    if raw:
        if raw.startswith("postgres://"):
            raw = "postgresql+psycopg://" + raw[len("postgres://"):]
        elif raw.startswith("postgresql://") and "+psycopg" not in raw:
            raw = "postgresql+psycopg://" + raw[len("postgresql://"):]
        return raw, True

    if IS_PROD:
        raise RuntimeError("DATABASE_URL (PostgreSQL) is required when ENV=production.")

    local_path = Path("hintforge.db")
    try:
        local_path.parent.mkdir(parents=True, exist_ok=True)
        probe = local_path.parent / ".write_probe"
        probe.touch()
        probe.unlink(missing_ok=True)
        return f"sqlite:///{local_path.as_posix()}", False
    except OSError:
        return "sqlite:////tmp/hintforge.db", False


DATABASE_URL, IS_POSTGRES = _resolve_db_url()

engine_kwargs = {"future": True}
if IS_POSTGRES:
    engine_kwargs.update({"pool_pre_ping": True, "pool_recycle": 280})
else:
    engine_kwargs.update({"connect_args": {"check_same_thread": False}})

engine = create_engine(DATABASE_URL, **engine_kwargs)

if not IS_POSTGRES:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_conn, _conn_record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA busy_timeout=5000;")
        cursor.close()


metadata = MetaData()

users = Table(
    "users",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("username", String(60), nullable=False),
    Column("username_lower", String(60), unique=True, index=True, nullable=False),
    Column("email", String(160), unique=True, index=True, nullable=False),
    Column("password_hash", String(255), nullable=False),
    Column("daily_requests", Integer, nullable=False, default=0),
    Column("last_request_date", Date, nullable=True),
    Column("last_request_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

chat_sessions = Table(
    "chat_sessions",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("workspace_id", String(64), nullable=False),
    Column("title", String(160), nullable=False),
    Column("language", String(32), nullable=False, default="C++"),
    Column("verdict", String(64), nullable=False, default="Wrong Output / WA"),
    Column("constraints", String(255), nullable=False, default=""),
    Column("problem_statement", Text, nullable=False, default=""),
    Column("code_snippet", Text, nullable=False, default=""),
    Column("first_code", Text, nullable=False, default=""),
    Column("l3_code", Text, nullable=False, default=""),
    Column("test_cases_json", Text, nullable=False, default="[]"),
    Column("hint_level", Integer, nullable=False, default=1),
    Column("messages_json", Text, nullable=False, default="[]"),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Index("ix_sessions_ws_updated", "workspace_id", "updated_at"),
)

revision_cards = Table(
    "revision_cards",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("workspace_id", String(64), nullable=False),
    Column("problem_title", String(160), nullable=False),
    Column("topic", String(64), nullable=False),
    Column("bug_category", String(64), nullable=False),
    Column("language", String(32), nullable=False),
    Column("buggy_snippet", Text, nullable=False),
    Column("fixed_snippet", Text, nullable=False),
    Column("killer_test_case", Text, nullable=False),
    Column("one_line_rule", Text, nullable=False),
    Column("complexity_note", String(200), nullable=False, default=""),
    Column("interval_days", Integer, nullable=False, default=1),
    Column("next_review_date", Date, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Index("ix_cards_ws_review", "workspace_id", "next_review_date"),
)

rate_limits = Table(
    "rate_limits",
    metadata,
    Column("bucket_key", String(160), primary_key=True),
    Column("window_start", DateTime(timezone=True), nullable=False),
    Column("count", Integer, nullable=False, default=0),
    Column("last_at", DateTime(timezone=True), nullable=False),
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_today() -> date:
    """App calendar date: UTC shifted by DAY_OFFSET_MINUTES (default IST, UTC+5:30)."""
    return (utc_now() + timedelta(minutes=DAY_OFFSET_MINUTES)).date()


def seconds_until_reset() -> int:
    """Seconds until next midnight in the configured DAY_OFFSET_MINUTES timezone."""
    shifted = utc_now() + timedelta(minutes=DAY_OFFSET_MINUTES)
    next_day = (shifted + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(0, int((next_day - shifted).total_seconds()))


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def get_db_label() -> str:
    return "PostgreSQL" if IS_POSTGRES else "SQLite (WAL Local)"


def init_db() -> None:
    metadata.create_all(engine)
    insp = inspect(engine)
    if "chat_sessions" in insp.get_table_names():
        existing = {c["name"] for c in insp.get_columns("chat_sessions")}
        migrations = [
            ("problem_statement", "TEXT NOT NULL DEFAULT ''"),
            ("test_cases_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("first_code", "TEXT NOT NULL DEFAULT ''"),
            ("l3_code", "TEXT NOT NULL DEFAULT ''"),
        ]
        for col_name, col_def in migrations:
            if col_name not in existing:
                stmt = (
                    f"ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS {col_name} {col_def}"
                    if IS_POSTGRES
                    else f"ALTER TABLE chat_sessions ADD COLUMN {col_name} {col_def}"
                )
                try:
                    with engine.begin() as conn:
                        conn.execute(text(stmt))
                except OperationalError:
                    pass


def check_db_ready() -> bool:
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return True


def consume_rate_limit(
    bucket_key: str,
    max_requests: int,
    window_seconds: int,
    cooldown_seconds: int = 0,
) -> tuple[bool, str, dict]:
    now = utc_now()
    for _attempt in range(2):
        try:
            with engine.begin() as conn:
                conn.execute(
                    update(rate_limits)
                    .where(rate_limits.c.bucket_key == bucket_key)
                    .values(count=rate_limits.c.count)
                )
                row = conn.execute(select(rate_limits).where(rate_limits.c.bucket_key == bucket_key)).mappings().first()
                if row is None:
                    conn.execute(
                        rate_limits.insert().values(
                            bucket_key=bucket_key, window_start=now, count=1, last_at=now
                        )
                    )
                    return True, "", {"used": 1, "limit": max_requests, "remaining": max(0, max_requests - 1), "resets_in_seconds": window_seconds}

                win_start = _as_utc(row["window_start"])
                last_at = _as_utc(row["last_at"])
                elapsed = (now - win_start).total_seconds()
                expired = elapsed >= window_seconds
                rem_sec = max(0, int(window_seconds - elapsed)) if not expired else window_seconds

                if not expired and cooldown_seconds > 0 and (now - last_at).total_seconds() < cooldown_seconds:
                    used = row["count"]
                    return False, f"Slow down — wait {cooldown_seconds}s between requests.", {
                        "used": used, "limit": max_requests, "remaining": max(0, max_requests - used), "resets_in_seconds": rem_sec,
                    }

                if expired:
                    conn.execute(
                        update(rate_limits)
                        .where(rate_limits.c.bucket_key == bucket_key)
                        .values(window_start=now, count=1, last_at=now)
                    )
                    return True, "", {"used": 1, "limit": max_requests, "remaining": max(0, max_requests - 1), "resets_in_seconds": window_seconds}

                if row["count"] >= max_requests:
                    return False, "Rate limit reached. Please try again later.", {
                        "used": row["count"], "limit": max_requests, "remaining": 0, "resets_in_seconds": rem_sec,
                    }

                new_count = row["count"] + 1
                conn.execute(
                    update(rate_limits)
                    .where(rate_limits.c.bucket_key == bucket_key)
                    .values(count=new_count, last_at=now)
                )
                return True, "", {"used": new_count, "limit": max_requests, "remaining": max(0, max_requests - new_count), "resets_in_seconds": rem_sec}
        except IntegrityError:
            continue
    return False, "Rate limit busy. Please retry.", {"used": max_requests, "limit": max_requests, "remaining": 0, "resets_in_seconds": window_seconds}


def get_rate_limit_status(bucket_key: str, max_requests: int, window_seconds: int) -> dict:
    now = utc_now()
    with engine.connect() as conn:
        row = conn.execute(select(rate_limits).where(rate_limits.c.bucket_key == bucket_key)).mappings().first()
    if not row:
        return {"used": 0, "limit": max_requests, "remaining": max_requests, "resets_in_seconds": window_seconds}
    elapsed = (now - _as_utc(row["window_start"])).total_seconds()
    if elapsed >= window_seconds:
        return {"used": 0, "limit": max_requests, "remaining": max_requests, "resets_in_seconds": window_seconds}
    used = row["count"]
    return {
        "used": used,
        "limit": max_requests,
        "remaining": max(0, max_requests - used),
        "resets_in_seconds": max(0, int(window_seconds - elapsed)),
    }


def refund_rate_limit(bucket_key: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(rate_limits)
            .where(and_(rate_limits.c.bucket_key == bucket_key, rate_limits.c.count > 0))
            .values(count=rate_limits.c.count - 1)
        )


def purge_stale_rate_limits(max_age_hours: int = 48) -> None:
    cutoff = utc_now() - timedelta(hours=max_age_hours)
    with engine.begin() as conn:
        conn.execute(delete(rate_limits).where(rate_limits.c.last_at < cutoff))


def purge_expired_demo_workspaces(max_age_hours: int = 24) -> None:
    cutoff = utc_now() - timedelta(hours=max_age_hours)
    with engine.begin() as conn:
        conn.execute(
            delete(chat_sessions).where(
                and_(
                    chat_sessions.c.workspace_id.like("demo\\_%", escape="\\"),
                    chat_sessions.c.updated_at < cutoff,
                )
            )
        )
        conn.execute(
            delete(revision_cards).where(
                and_(
                    revision_cards.c.workspace_id.like("demo\\_%", escape="\\"),
                    revision_cards.c.created_at < cutoff,
                )
            )
        )


def migrate_demo_workspace(demo_ws: str, new_ws: str) -> None:
    """Move sessions and revision cards from a demo sandbox to a newly registered account."""
    if not demo_ws.startswith("demo_") or not new_ws.startswith("u_"):
        return
    with engine.begin() as conn:
        conn.execute(
            update(chat_sessions)
            .where(chat_sessions.c.workspace_id == demo_ws)
            .values(workspace_id=new_ws)
        )
        conn.execute(
            update(revision_cards)
            .where(revision_cards.c.workspace_id == demo_ws)
            .values(workspace_id=new_ws)
        )


def create_user(username: str, email: str, password_hash: str) -> dict:
    clean_user = username.strip()
    clean_email = email.strip().lower()
    with engine.begin() as conn:
        res = conn.execute(
            users.insert().values(
                username=clean_user,
                username_lower=clean_user.lower(),
                email=clean_email,
                password_hash=password_hash,
                daily_requests=0,
                created_at=utc_now(),
            )
        )
        uid = res.inserted_primary_key[0]
    return {"id": uid, "username": clean_user, "email": clean_email}


def get_user_by_email(email: str) -> dict | None:
    with engine.connect() as conn:
        row = conn.execute(select(users).where(users.c.email == email.strip().lower())).mappings().first()
    return dict(row) if row else None


def get_user_by_username(username: str) -> dict | None:
    with engine.connect() as conn:
        row = conn.execute(
            select(users).where(users.c.username_lower == username.strip().lower())
        ).mappings().first()
    return dict(row) if row else None


def get_user_by_id(user_id: int) -> dict | None:
    with engine.connect() as conn:
        row = conn.execute(select(users).where(users.c.id == user_id)).mappings().first()
    return dict(row) if row else None


def get_quota_status(
    user_id: int,
    is_demo: bool,
    demo_bucket: str,
    daily_limit: int = 20,
    demo_limit: int = 8,
) -> dict:
    if is_demo:
        return get_rate_limit_status(demo_bucket, demo_limit, 86400)
    user = get_user_by_id(user_id)
    resets = seconds_until_reset()
    if not user:
        return {"used": 0, "limit": daily_limit, "remaining": daily_limit, "resets_in_seconds": resets}
    used = user["daily_requests"] if user["last_request_date"] == utc_today() else 0
    return {"used": used, "limit": daily_limit, "remaining": max(0, daily_limit - used), "resets_in_seconds": resets}


def check_and_consume_quota(
    user_id: int,
    is_demo: bool,
    demo_bucket: str,
    daily_limit: int = 20,
    demo_limit: int = 8,
    cooldown_sec: int = 3,
) -> tuple[bool, str, dict]:
    if is_demo:
        return consume_rate_limit(demo_bucket, demo_limit, 86400, cooldown_seconds=cooldown_sec)

    today = utc_today()
    now = utc_now()
    cooldown_cutoff = now - timedelta(seconds=cooldown_sec)
    resets = seconds_until_reset()

    with engine.begin() as conn:
        res = conn.execute(
            update(users)
            .where(
                and_(
                    users.c.id == user_id,
                    or_(users.c.last_request_at.is_(None), users.c.last_request_at <= cooldown_cutoff),
                    or_(
                        users.c.last_request_date.is_(None),
                        users.c.last_request_date != today,
                        users.c.daily_requests < daily_limit,
                    ),
                )
            )
            .values(
                daily_requests=case(
                    (users.c.last_request_date == today, users.c.daily_requests + 1),
                    else_=1,
                ),
                last_request_date=today,
                last_request_at=now,
            )
        )
        row = conn.execute(select(users).where(users.c.id == user_id)).mappings().first()

    if not row:
        return False, "User not found.", {"used": 0, "limit": daily_limit, "remaining": 0, "resets_in_seconds": resets}

    used = row["daily_requests"] if row["last_request_date"] == today else 0
    quota = {"used": used, "limit": daily_limit, "remaining": max(0, daily_limit - used), "resets_in_seconds": resets}

    if res.rowcount == 0:
        last_at = _as_utc(row["last_request_at"])
        if last_at and (now - last_at).total_seconds() < cooldown_sec:
            return False, f"Please wait {cooldown_sec}s before sending another prompt.", quota
        hrs, mins = divmod(resets // 60, 60)
        return False, f"Daily limit reached ({daily_limit}/{daily_limit}). Resets in {hrs}h {mins}m, or add your Gemini key in Settings.", quota

    return True, "", quota


def refund_quota(user_id: int, is_demo: bool, demo_bucket: str) -> None:
    if is_demo:
        refund_rate_limit(demo_bucket)
        return
    with engine.begin() as conn:
        conn.execute(
            update(users)
            .where(
                and_(
                    users.c.id == user_id,
                    users.c.last_request_date == utc_today(),
                    users.c.daily_requests > 0,
                )
            )
            .values(daily_requests=users.c.daily_requests - 1)
        )


def _serialize_messages(messages: list) -> str:
    data = []
    for m in messages:
        role = "user" if getattr(m, "type", "") == "human" else "assistant"
        data.append({"role": role, "content": str(getattr(m, "content", ""))})
    return json.dumps(data[-MAX_STORED_MESSAGES:])


def _deserialize_messages(raw: str) -> list:
    try:
        items = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    return [
        HumanMessage(content=str(i.get("content", "")))
        if i.get("role") == "user"
        else AIMessage(content=str(i.get("content", "")))
        for i in items
    ]


def save_session(
    workspace_id: str,
    title: str,
    language: str,
    code_snippet: str,
    constraints: str,
    verdict: str,
    hint_level: int,
    messages: list,
    session_id: int | None = None,
    problem_statement: str = "",
    test_cases: list[dict] | None = None,
) -> int:
    now = utc_now()
    clean_lang = normalize_language(language)
    msg_json = _serialize_messages(messages)
    tc_json = json.dumps(test_cases if test_cases is not None else [])

    with engine.begin() as conn:
        if session_id is not None:
            res = conn.execute(
                update(chat_sessions)
                .where(and_(chat_sessions.c.id == session_id, chat_sessions.c.workspace_id == workspace_id))
                .values(
                    title=title,
                    language=clean_lang,
                    verdict=verdict,
                    constraints=constraints,
                    problem_statement=problem_statement,
                    code_snippet=code_snippet,
                    first_code=case(
                        (chat_sessions.c.first_code == "", code_snippet),
                        else_=chat_sessions.c.first_code,
                    ),
                    l3_code=case(
                        (and_(chat_sessions.c.l3_code == "", hint_level >= 3), code_snippet),
                        else_=chat_sessions.c.l3_code,
                    ),
                    test_cases_json=tc_json,
                    hint_level=hint_level,
                    messages_json=msg_json,
                    updated_at=now,
                )
            )
            if res.rowcount > 0:
                return session_id

        count = conn.execute(
            select(func.count()).select_from(chat_sessions).where(chat_sessions.c.workspace_id == workspace_id)
        ).scalar_one()
        if count >= MAX_SESSIONS_PER_WORKSPACE:
            raise ValueError(f"Session limit reached ({MAX_SESSIONS_PER_WORKSPACE}). Delete an old session first.")

        res = conn.execute(
            chat_sessions.insert().values(
                workspace_id=workspace_id,
                title=title,
                language=clean_lang,
                verdict=verdict,
                constraints=constraints,
                problem_statement=problem_statement,
                code_snippet=code_snippet,
                first_code=code_snippet,
                l3_code=code_snippet if hint_level >= 3 else "",
                test_cases_json=tc_json,
                hint_level=hint_level,
                messages_json=msg_json,
                updated_at=now,
            )
        )
        return res.inserted_primary_key[0]


def update_session_workspace(
    workspace_id: str,
    session_id: int,
    title: str,
    language: str,
    verdict: str,
    constraints: str,
    problem_statement: str,
    code_snippet: str,
    test_cases: list[dict],
) -> bool:
    """Save workspace edits (title, code, tests) without consuming AI quota."""
    with engine.begin() as conn:
        res = conn.execute(
            update(chat_sessions)
            .where(and_(chat_sessions.c.id == session_id, chat_sessions.c.workspace_id == workspace_id))
            .values(
                title=title,
                language=normalize_language(language),
                verdict=verdict,
                constraints=constraints,
                problem_statement=problem_statement,
                code_snippet=code_snippet,
                test_cases_json=json.dumps(test_cases),
                updated_at=utc_now(),
            )
        )
    return res.rowcount > 0


def replace_session_messages(workspace_id: str, session_id: int, expected: list, messages: list) -> bool:
    """Compare-and-swap: write only if nobody changed or deleted the session since `expected` was stored."""
    with engine.begin() as conn:
        res = conn.execute(
            update(chat_sessions)
            .where(
                and_(
                    chat_sessions.c.id == session_id,
                    chat_sessions.c.workspace_id == workspace_id,
                    chat_sessions.c.messages_json == _serialize_messages(expected),
                )
            )
            .values(messages_json=_serialize_messages(messages), updated_at=utc_now())
        )
    return res.rowcount > 0


def rollback_session_turn(
    workspace_id: str,
    session_id: int,
    expected: list,
    prior_messages: list,
    prior_hint_level: int,
    delete_if_empty: bool = False,
) -> bool:
    """Compare-and-swap rollback when a stream fails or cancels before producing any output."""
    expected_json = _serialize_messages(expected)
    with engine.begin() as conn:
        if delete_if_empty and not prior_messages:
            res = conn.execute(
                delete(chat_sessions).where(
                    and_(
                        chat_sessions.c.id == session_id,
                        chat_sessions.c.workspace_id == workspace_id,
                        chat_sessions.c.messages_json == expected_json,
                    )
                )
            )
            return res.rowcount > 0

        res = conn.execute(
            update(chat_sessions)
            .where(
                and_(
                    chat_sessions.c.id == session_id,
                    chat_sessions.c.workspace_id == workspace_id,
                    chat_sessions.c.messages_json == expected_json,
                )
            )
            .values(
                messages_json=_serialize_messages(prior_messages),
                hint_level=max(1, prior_hint_level),
                updated_at=utc_now(),
            )
        )
    return res.rowcount > 0


def list_sessions(workspace_id: str, limit: int = 25) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                chat_sessions.c.id,
                chat_sessions.c.title,
                chat_sessions.c.language,
                chat_sessions.c.hint_level,
                chat_sessions.c.updated_at,
            )
            .where(chat_sessions.c.workspace_id == workspace_id)
            .order_by(chat_sessions.c.updated_at.desc())
            .limit(limit)
        ).mappings().all()
    out = []
    for r in rows:
        item = dict(r)
        item["language"] = normalize_language(item.get("language"))
        out.append(item)
    return out


def load_session(workspace_id: str, session_id: int) -> dict | None:
    with engine.connect() as conn:
        row = conn.execute(
            select(chat_sessions).where(
                and_(chat_sessions.c.id == session_id, chat_sessions.c.workspace_id == workspace_id)
            )
        ).mappings().first()
    if not row:
        return None
    data = dict(row)
    data["language"] = normalize_language(data.get("language"))
    data["first_code"] = data.get("first_code") or data.get("code_snippet") or ""
    data["l3_code"] = data.get("l3_code") or ""
    data["messages"] = _deserialize_messages(data.pop("messages_json", "[]"))
    try:
        data["test_cases"] = json.loads(data.pop("test_cases_json", "[]") or "[]")
    except json.JSONDecodeError:
        data["test_cases"] = []
    return data


def delete_session(workspace_id: str, session_id: int) -> bool:
    with engine.begin() as conn:
        res = conn.execute(
            delete(chat_sessions).where(
                and_(chat_sessions.c.id == session_id, chat_sessions.c.workspace_id == workspace_id)
            )
        )
    return res.rowcount > 0


def save_card(workspace_id: str, card: RevisionCard, due_today: bool = False) -> int:
    today = utc_today()
    next_rev = today if due_today else today + timedelta(days=1)
    with engine.begin() as conn:
        count = conn.execute(
            select(func.count()).select_from(revision_cards).where(revision_cards.c.workspace_id == workspace_id)
        ).scalar_one()
        if count >= MAX_CARDS_PER_WORKSPACE:
            raise ValueError(f"Vault limit reached ({MAX_CARDS_PER_WORKSPACE} cards). Delete old cards first.")

        res = conn.execute(
            revision_cards.insert().values(
                workspace_id=workspace_id,
                problem_title=card.problem_title,
                topic=card.topic,
                bug_category=card.bug_category,
                language=card.language,
                buggy_snippet=card.buggy_snippet,
                fixed_snippet=card.fixed_snippet,
                killer_test_case=card.killer_test_case,
                one_line_rule=card.one_line_rule,
                complexity_note=card.complexity_note,
                interval_days=1,
                next_review_date=next_rev,
                created_at=utc_now(),
            )
        )
        return res.inserted_primary_key[0]


def seed_demo_workspace(workspace_id: str) -> int:
    with engine.connect() as conn:
        existing = conn.execute(
            select(func.count()).select_from(revision_cards).where(revision_cards.c.workspace_id == workspace_id)
        ).scalar_one()
    if existing > 0:
        return 0
    starter = [
        RevisionCard(
            problem_title="Upper Bound Binary Search",
            topic="Binary Search",
            bug_category="Infinite Loop",
            language="C++",
            buggy_snippet="int mid = l + (r - l) / 2;\nif (a[mid] <= target) l = mid;",
            fixed_snippet="int mid = l + (r - l + 1) / 2;\nif (a[mid] <= target) l = mid;",
            killer_test_case="n=2, target=5, a=[5, 10]",
            one_line_rule="When updating l = mid, round mid UP with (r - l + 1) / 2.",
            complexity_note="O(log N) time, O(1) space",
        ),
        RevisionCard(
            problem_title="Prefix Sum Range Queries",
            topic="Arrays & Strings",
            bug_category="Integer Overflow / Precision",
            language="C++",
            buggy_snippet="vector<int> pref(n + 1, 0);",
            fixed_snippet="vector<long long> pref(n + 1, 0);",
            killer_test_case="n=3, a=[1e9, 1e9, 1e9]",
            one_line_rule="Prefix sums over 1e5 x 1e9 reach 1e14 — always use 64-bit long long.",
            complexity_note="O(N) build, O(1) query",
        ),
    ]
    for card in starter:
        save_card(workspace_id, card, due_today=True)
    return len(starter)


def get_cards(
    workspace_id: str,
    due_only: bool = False,
    topic: str = "All",
    bug_category: str = "All",
    search: str = "",
) -> list[dict]:
    conds = [revision_cards.c.workspace_id == workspace_id]
    if due_only:
        conds.append(revision_cards.c.next_review_date <= utc_today())
    if topic and topic != "All":
        conds.append(revision_cards.c.topic == topic)
    if bug_category and bug_category != "All":
        conds.append(revision_cards.c.bug_category == bug_category)
    if search.strip():
        escaped = search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pat = f"%{escaped}%"
        conds.append(
            or_(
                revision_cards.c.problem_title.ilike(pat, escape="\\"),
                revision_cards.c.one_line_rule.ilike(pat, escape="\\"),
                revision_cards.c.topic.ilike(pat, escape="\\"),
            )
        )

    with engine.connect() as conn:
        rows = conn.execute(
            select(revision_cards)
            .where(and_(*conds))
            .order_by(revision_cards.c.next_review_date.asc(), revision_cards.c.id.desc())
        ).mappings().all()
    return [normalize_card_dict(dict(r)) for r in rows]


def get_vault_stats(workspace_id: str) -> dict:
    cards = get_cards(workspace_id)
    today = utc_today()
    due_today = sum(1 for c in cards if c["next_review_date"] <= today)
    counts = Counter(c["bug_category"] for c in cards)
    top_bug = counts.most_common(1)[0] if counts else ("None yet", 0)
    return {"total": len(cards), "due_today": due_today, "top_bug": top_bug}


def update_card(workspace_id: str, card_id: int, card: RevisionCard) -> bool:
    with engine.begin() as conn:
        res = conn.execute(
            update(revision_cards)
            .where(and_(revision_cards.c.id == card_id, revision_cards.c.workspace_id == workspace_id))
            .values(
                problem_title=card.problem_title,
                topic=card.topic,
                bug_category=card.bug_category,
                language=card.language,
                buggy_snippet=card.buggy_snippet,
                fixed_snippet=card.fixed_snippet,
                killer_test_case=card.killer_test_case,
                one_line_rule=card.one_line_rule,
                complexity_note=card.complexity_note,
            )
        )
    return res.rowcount > 0


def delete_card(workspace_id: str, card_id: int) -> bool:
    with engine.begin() as conn:
        res = conn.execute(
            delete(revision_cards).where(
                and_(revision_cards.c.id == card_id, revision_cards.c.workspace_id == workspace_id)
            )
        )
    return res.rowcount > 0


def update_review_schedule(workspace_id: str, card_id: int, rating: str) -> date | None:
    today = utc_today()
    with engine.begin() as conn:
        row = conn.execute(
            select(revision_cards.c.interval_days, revision_cards.c.next_review_date).where(
                and_(revision_cards.c.id == card_id, revision_cards.c.workspace_id == workspace_id)
            )
        ).mappings().first()
        if not row:
            return None

        cur_interval = row["interval_days"]
        is_early = row["next_review_date"] > today

        if rating == "forgot":
            new_interval = 1
        elif rating == "shaky":
            new_interval = 3 if not is_early else min(cur_interval, 3)
        else:  # solid
            new_interval = cur_interval if is_early else max(7, min(cur_interval * 2, 180))

        next_date = today + timedelta(days=new_interval)
        conn.execute(
            update(revision_cards)
            .where(and_(revision_cards.c.id == card_id, revision_cards.c.workspace_id == workspace_id))
            .values(interval_days=new_interval, next_review_date=next_date)
        )
    return next_date


def get_bug_analytics(workspace_id: str) -> dict:
    cards = get_cards(workspace_id)
    stats = get_vault_stats(workspace_id)
    bug_counts = Counter(c["bug_category"] for c in cards)
    topic_counts = Counter(c["topic"] for c in cards)
    lang_counts = Counter(c["language"] for c in cards)

    top_bug = bug_counts.most_common(1)[0][0] if bug_counts else None
    top_topic_for_bug = None
    if top_bug:
        joint_topics = Counter(c["topic"] for c in cards if c["bug_category"] == top_bug)
        top_topic_for_bug = joint_topics.most_common(1)[0][0] if joint_topics else None

    focus_tip = (
        f"Your #1 recurring trap is {top_bug} (most often in {top_topic_for_bug}). Dry-run boundary values before submitting."
        if top_bug and top_topic_for_bug
        else "Save Revision Cards after debugging sessions to unlock personalized bug pattern insights."
    )
    return {
        "total_cards": stats["total"],
        "due_today": stats["due_today"],
        "by_bug_category": [{"label": k, "count": v} for k, v in bug_counts.most_common()],
        "by_topic": [{"label": k, "count": v} for k, v in topic_counts.most_common()],
        "by_language": [{"label": k, "count": v} for k, v in lang_counts.most_common()],
        "focus_tip": focus_tip,
    }


def _csv_safe(val: str) -> str:
    if val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + val
    return val


def _md_fence(code: str, lang: str) -> str:
    tag = "python" if lang == "Python" else "cpp"
    runs = [len(m.group(0)) for m in re.finditer(r"`+", code or "")]
    fence = "`" * max(3, (max(runs) + 1) if runs else 3)
    return f"{fence}{tag}\n{code}\n{fence}"


def export_cards_csv(workspace_id: str) -> str:
    cards = get_cards(workspace_id)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Front", "Back"])
    for c in cards:
        title = _csv_safe(html.escape(c["problem_title"]))
        front = (
            f"<b>[{html.escape(c['topic'])} · {html.escape(c['language'])}] {title}</b><br><br>"
            f"Buggy Code:<pre><code>{html.escape(c['buggy_snippet'])}</code></pre>"
            f"Killer Case: <code>{html.escape(c['killer_test_case'])}</code>"
        )
        back = (
            f"<b>Bug:</b> {html.escape(c['bug_category'])}<br>"
            f"<b>Rule:</b> {_csv_safe(html.escape(c['one_line_rule']))}<br>"
            f"<b>Complexity:</b> {html.escape(c['complexity_note'])}<br><br>"
            f"Fixed Code:<pre><code>{html.escape(c['fixed_snippet'])}</code></pre>"
        )
        writer.writerow([_csv_safe(front), _csv_safe(back)])
    return buf.getvalue()


def export_cards_markdown(workspace_id: str) -> str:
    cards = get_cards(workspace_id)
    lines = [f"# HintForge Revision Vault ({workspace_id})\n"]
    for c in cards:
        buggy_block = _md_fence(c["buggy_snippet"], c["language"])
        fixed_block = _md_fence(c["fixed_snippet"], c["language"])
        lines.append(
            f"## {c['problem_title']} ({c['topic']} · {c['bug_category']} · {c['language']})\n"
            f"- **Rule:** {c['one_line_rule']}\n"
            f"- **Killer Case:** `{c['killer_test_case']}`\n"
            f"- **Complexity:** {c['complexity_note'] or 'N/A'}\n\n"
            f"### Buggy\n{buggy_block}\n"
            f"### Fixed\n{fixed_block}\n---\n"
        )
    return "\n".join(lines)


def delete_account(user_id: int) -> None:
    ws = f"u_{user_id}"
    with engine.begin() as conn:
        conn.execute(delete(chat_sessions).where(chat_sessions.c.workspace_id == ws))
        conn.execute(delete(revision_cards).where(revision_cards.c.workspace_id == ws))
        conn.execute(
            delete(rate_limits).where(
                rate_limits.c.bucket_key.in_(
                    [f"run:{ws}", f"byok_cd:{ws}", f"import:{ws}", f"auth_delete:{user_id}"]
                )
            )
        )
        conn.execute(delete(users).where(users.c.id == user_id))

def get_mistake_weaknesses(workspace_id: str, limit: int = 8) -> list[dict]:
    """Aggregate recurring (topic, bug_category) weaknesses from Revision Vault cards."""
    cols = revision_cards.c

    struggle_parts = [func.count(cols.id) * 1.0]
    if "lapses" in cols:
        struggle_parts.append(func.coalesce(func.sum(cols.lapses), 0) * 1.5)
    if "interval_days" in cols:
        struggle_parts.append(
            func.sum(case((cols.interval_days <= 1, 1), else_=0)) * 0.75
        )
    if "ease_factor" in cols:
        struggle_parts.append(
            func.sum(case((cols.ease_factor < 2.2, 1), else_=0)) * 0.5
        )

    struggle_expr = struggle_parts[0]
    for part in struggle_parts[1:]:
        struggle_expr = struggle_expr + part

    stmt = (
        select(
            cols.topic,
            cols.bug_category,
            func.count(cols.id).label("card_count"),
            struggle_expr.label("struggle_score"),
        )
        .where(cols.workspace_id == workspace_id)
        .group_by(cols.topic, cols.bug_category)
        .order_by(desc("struggle_score"), desc("card_count"))
        .limit(limit)
    )

    with engine.connect() as conn:
        rows = conn.execute(stmt).mappings().all()
        if not rows:
            return []

        ctx_cols = [cols.topic, cols.bug_category, cols.problem_title, cols.one_line_rule]
        has_lang = "language" in cols
        if has_lang:
            ctx_cols.append(cols.language)

        ctx_rows = conn.execute(
            select(*ctx_cols)
            .where(cols.workspace_id == workspace_id)
            .limit(200)
        ).mappings().all()

    ctx_map: dict[tuple[str, str], list[str]] = {}
    lang_map: dict[tuple[str, str], str] = {}
    for r in ctx_rows:
        key = (r["topic"] or "", r["bug_category"] or "")
        ctx_map.setdefault(key, []).append(
            f"{r['problem_title'] or ''} {r['one_line_rule'] or ''}"
        )
        if has_lang and r.get("language") and key not in lang_map:
            lang_map[key] = r["language"]

    return [
        {
            "topic": r["topic"] or "General",
            "bug_category": r["bug_category"] or "Logic / Edge Case",
            "card_count": int(r["card_count"]),
            "struggle_score": float(r["struggle_score"] or r["card_count"]),
            "context_text": " ".join(
                ctx_map.get((r["topic"] or "", r["bug_category"] or ""), [])[:10]
            ),
            "language": lang_map.get((r["topic"] or "", r["bug_category"] or ""), ""),
        }
        for r in rows
    ]