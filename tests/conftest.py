"""Isolate tests from the developer's database, API keys, and environment."""
import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="hintforge_test_")
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{_tmp}/test.db"
os.environ["ENV"] = "dev"
os.environ["JWT_SECRET_KEY"] = "test-secret-" + "x" * 40
for _key in ("GOOGLE_API_KEY", "GEMINI_API_KEY", "NVIDIA_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "RUNNER_API_URL"):
    os.environ[_key] = ""
os.environ["ALLOW_PROD_PYTHON"] = ""
os.environ["FRAME_ANCESTORS"] = ""

if os.environ.get("TEST_DATABASE_URL"):
    from storage import db as _db

    _db.metadata.drop_all(_db.engine)

import pytest


import pytest


@pytest.fixture(autouse=True)
def _isolate_test_quotas(monkeypatch):
    """Keep quota/rate-limit logic active while removing the 3s wall-clock cooldown in tests."""
    from sqlalchemy import inspect
    import server
    from storage import db

    orig_check = db.check_and_consume_quota

    def _no_cooldown_check(user_id, is_demo, demo_bucket, daily_limit=20, demo_limit=8, cooldown_sec=0):
        return orig_check(
            user_id,
            is_demo,
            demo_bucket,
            daily_limit=daily_limit,
            demo_limit=demo_limit,
            cooldown_sec=0,
        )

    monkeypatch.setattr(db, "check_and_consume_quota", _no_cooldown_check)
    monkeypatch.setattr(server, "check_and_consume_quota", _no_cooldown_check)

    with db.engine.begin() as conn:
        existing = set(inspect(conn).get_table_names())
        for name, tbl in db.metadata.tables.items():
            if "rate" in name and name in existing:
                conn.execute(tbl.delete())