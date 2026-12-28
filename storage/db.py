import datetime,os
from dotenv import load_dotenv
from sqlalchemy import Column,Date,DateTime,Integer,MetaData,String,Table,Text,create_engine
load_dotenv()
metadata=MetaData()
_engine=None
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
    Column("updated_at", DateTime, nullable=False, default=datetime.datetime.utcnow)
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




