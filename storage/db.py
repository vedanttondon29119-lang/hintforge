import datetime
import json
import os
from dotenv import load_dotenv
from langchain_core.messages import messages_from_dict, messages_to_dict
from sqlalchemy import (
    Column,
    Date,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    desc,
    func,
    insert,
    select,
    update,
)
from schemas import RevisionCard

load_dotenv()

metadata = MetaData()
_engine = None

revision_cards = Table(
    "revision_cards",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("workspace_id", String(64), nullable=False, index=True),
    Column("problem_title", String(150), nullable=False),
    Column("topic", String(50), nullable=False),
    Column("bug_category", String(50), nullable=False),
    Column("language", String(20), nullable=False),
    Column("buggy_snippet", Text, nullable=False),
    Column("fixed_snippet", Text, nullable=False),
    Column("killer_test_case", Text, nullable=False),
    Column("one_line_rule", Text, nullable=False),
    Column("complexity_note", String(120), nullable=False, default=""),
    Column("interval_days", Integer, nullable=False, default=1),
    Column("next_review_date", Date, nullable=False),
    Column("created_at", DateTime, nullable=False, default=datetime.datetime.utcnow),
)

chat_sessions = Table(
    "chat_sessions",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("workspace_id", String(64), nullable=False, index=True),
    Column("title", String(150), nullable=False),
    Column("language", String(20), nullable=False),
    Column("code_snippet", Text, nullable=False),
    Column("constraints", String(255), nullable=False, default=""),
    Column("verdict", String(50), nullable=False, default="Wrong Answer"),
    Column("hint_level", Integer, nullable=False, default=1),
    Column("messages_json", Text, nullable=False),
    Column("updated_at", DateTime, nullable=False, default=datetime.datetime.utcnow),
)


def _resolve_database_url() -> str:
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        try:
            import streamlit as st
            url = st.secrets.get("DATABASE_URL", "").strip()
        except Exception:
            url = ""
    if not url:
        return "sqlite:///hintforge.db"
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def get_engine():
    global _engine
    if _engine is None:
        url = _resolve_database_url()
        _engine = create_engine(url, pool_pre_ping=True)
    return _engine


def get_db_label() -> str:
    url = _resolve_database_url()
    return "SQLite" if url.startswith("sqlite") else "Neon Postgres"


def init_db() -> None:
    metadata.create_all(get_engine())


def save_card(workspace_id: str, card: RevisionCard, due_today: bool = False) -> int:
    today = datetime.date.today()
    if due_today:
        next_date = today
    else:
        next_date = today + datetime.timedelta(days=1)

    with get_engine().begin() as conn:
        stmt = insert(revision_cards).values(
            workspace_id=workspace_id,
            **card.model_dump(),
            interval_days=1,
            next_review_date=next_date,
            created_at=datetime.datetime.utcnow(),
        )
        result = conn.execute(stmt)
        return result.inserted_primary_key[0]


def seed_demo_workspace(workspace_id: str = "demo") -> None:
    with get_engine().connect() as conn:
        count = conn.execute(
            select(func.count())
            .select_from(revision_cards)
            .where(revision_cards.c.workspace_id == workspace_id)
        ).scalar_one()

    if count > 0:
        return

    starter_cards = [
        RevisionCard(
            problem_title="Upper Bound Binary Search",
            topic="Binary Search",
            bug_category="Infinite Loop",
            language="C++",
            buggy_snippet="while (l < r) {\n    int mid = l + (r - l) / 2;\n    if (ok(mid)) l = mid;\n    else r = mid - 1;\n}",
            fixed_snippet="while (l < r) {\n    int mid = l + (r - l + 1) / 2;\n    if (ok(mid)) l = mid;\n    else r = mid - 1;\n}",
            killer_test_case="l = 0, r = 1, ok(0) = true, ok(1) = false",
            one_line_rule="When assigning l = mid, bias mid upward with (l + r + 1) / 2 to avoid getting stuck at l.",
            complexity_note="O(log N) time, O(1) space",
        ),
        RevisionCard(
            problem_title="Fast & Slow Pointer Cycle Detection",
            topic="Linked List",
            bug_category="Segfault / Pointer",
            language="C",
            buggy_snippet="while (fast->next != NULL) {\n    slow = slow->next;\n    fast = fast->next->next;\n}",
            fixed_snippet="while (fast != NULL && fast->next != NULL) {\n    slow = slow->next;\n    fast = fast->next->next;\n}",
            killer_test_case="Even-length list: 1 -> 2 -> NULL (fast becomes NULL before checking fast->next)",
            one_line_rule="Always check fast != NULL before dereferencing fast->next in two-step pointer loops.",
            complexity_note="O(N) time, O(1) space",
        ),
    ]

    for card in starter_cards:
        save_card(workspace_id, card, due_today=True)


def get_cards(
    workspace_id: str,
    due_only: bool = False,
    topic: str = "All",
    bug_category: str = "All",
    search: str = "",
) -> list[dict]:
    stmt = select(revision_cards).where(revision_cards.c.workspace_id == workspace_id)

    if due_only:
        stmt = stmt.where(revision_cards.c.next_review_date <= datetime.date.today())
    if topic and topic != "All":
        stmt = stmt.where(revision_cards.c.topic == topic)
    if bug_category and bug_category != "All":
        stmt = stmt.where(revision_cards.c.bug_category == bug_category)
    if search.strip():
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            revision_cards.c.problem_title.ilike(pattern)
            | revision_cards.c.one_line_rule.ilike(pattern)
            | revision_cards.c.topic.ilike(pattern)
        )

    stmt = stmt.order_by(
        revision_cards.c.next_review_date.asc(),
        revision_cards.c.id.desc(),
    )

    with get_engine().connect() as conn:
        rows = conn.execute(stmt).mappings().all()
        return [dict(r) for r in rows]


def get_vault_stats(workspace_id: str) -> dict:
    today = datetime.date.today()

    with get_engine().connect() as conn:
        total = conn.execute(
            select(func.count())
            .select_from(revision_cards)
            .where(revision_cards.c.workspace_id == workspace_id)
        ).scalar_one()

        due_today = conn.execute(
            select(func.count())
            .select_from(revision_cards)
            .where(revision_cards.c.workspace_id == workspace_id)
            .where(revision_cards.c.next_review_date <= today)
        ).scalar_one()

        top_row = conn.execute(
            select(revision_cards.c.bug_category, func.count().label("cnt"))
            .where(revision_cards.c.workspace_id == workspace_id)
            .group_by(revision_cards.c.bug_category)
            .order_by(desc("cnt"))
            .limit(1)
        ).first()

    if top_row:
        top_bug = (top_row[0], top_row[1])
    else:
        top_bug = ("None yet", 0)

    return {
        "due_today": due_today,
        "total": total,
        "top_bug": top_bug,
    }


def update_review_schedule(card_id: int, rating: str) -> datetime.date:
    with get_engine().begin() as conn:
        current_interval = conn.execute(
            select(revision_cards.c.interval_days).where(revision_cards.c.id == card_id)
        ).scalar_one()

        if rating == "forgot":
            new_interval = 1
        elif rating == "shaky":
            new_interval = 3
        else:
            if current_interval < 7:
                new_interval = 7
            elif current_interval < 14:
                new_interval = 14
            else:
                new_interval = 30

        next_date = datetime.date.today() + datetime.timedelta(days=new_interval)

        conn.execute(
            update(revision_cards)
            .where(revision_cards.c.id == card_id)
            .values(interval_days=new_interval, next_review_date=next_date)
        )

    return next_date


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
) -> int:
    now = datetime.datetime.utcnow()
    messages_json = json.dumps(messages_to_dict(messages))

    with get_engine().begin() as conn:
        if session_id is not None:
            conn.execute(
                update(chat_sessions)
                .where(
                    chat_sessions.c.id == session_id,
                    chat_sessions.c.workspace_id == workspace_id,
                )
                .values(
                    title=title,
                    language=language,
                    code_snippet=code_snippet,
                    constraints=constraints,
                    verdict=verdict,
                    hint_level=hint_level,
                    messages_json=messages_json,
                    updated_at=now,
                )
            )
            return session_id

        result = conn.execute(
            insert(chat_sessions).values(
                workspace_id=workspace_id,
                title=title,
                language=language,
                code_snippet=code_snippet,
                constraints=constraints,
                verdict=verdict,
                hint_level=hint_level,
                messages_json=messages_json,
                updated_at=now,
            )
        )
        return result.inserted_primary_key[0]


def list_sessions(workspace_id: str, limit: int = 20) -> list[dict]:
    stmt = (
        select(
            chat_sessions.c.id,
            chat_sessions.c.title,
            chat_sessions.c.language,
            chat_sessions.c.verdict,
            chat_sessions.c.hint_level,
            chat_sessions.c.updated_at,
        )
        .where(chat_sessions.c.workspace_id == workspace_id)
        .order_by(chat_sessions.c.updated_at.desc(), chat_sessions.c.id.desc())
        .limit(limit)
    )

    with get_engine().connect() as conn:
        rows = conn.execute(stmt).mappings().all()
        return [dict(r) for r in rows]


def load_session(session_id: int) -> dict | None:
    stmt = select(chat_sessions).where(chat_sessions.c.id == session_id)

    with get_engine().connect() as conn:
        row = conn.execute(stmt).mappings().first()

    if row is None:
        return None

    data = dict(row)
    data["messages"] = messages_from_dict(json.loads(data["messages_json"]))
    return data


def export_cards_markdown(workspace_id: str) -> str:
    cards = get_cards(workspace_id)
    if not cards:
        return "# HintForge Revision Vault\n\nNo revision cards saved yet.\n"

    lang_map = {
        "C++": "cpp",
        "C": "c",
        "Python": "python",
    }

    sections = [f"# HintForge Revision Vault ({workspace_id})\n"]

    for card in cards:
        fence = lang_map.get(card["language"], "")
        block = (
            f"## {card['problem_title']}\n"
            f"- **Topic:** {card['topic']} | **Bug:** {card['bug_category']} | **Language:** {card['language']}\n"
            f"- **Next Review:** {card['next_review_date']} (interval: {card['interval_days']}d)\n"
            f"- **Rule:** {card['one_line_rule']}\n"
            f"- **Killer Test Case:** `{card['killer_test_case']}`\n"
            f"- **Complexity:** {card['complexity_note']}\n\n"
            f"**Buggy Snippet**\n```{fence}\n{card['buggy_snippet']}\n```\n\n"
            f"**Fixed Snippet**\n```{fence}\n{card['fixed_snippet']}\n```\n"
        )
        sections.append(block)

    return "\n---\n\n".join(sections)