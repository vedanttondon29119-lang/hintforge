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
