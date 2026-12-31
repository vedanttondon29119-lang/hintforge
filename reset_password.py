"""Owner CLI for forgotten passwords: python reset_password.py user@example.com"""
import secrets
import sys

from sqlalchemy import update

from auth import hash_password
from storage.db import engine, users

if len(sys.argv) != 2:
    sys.exit("Usage: python reset_password.py user@example.com")

email = sys.argv[1].strip().lower()
temporary = secrets.token_urlsafe(12)
with engine.begin() as conn:
    res = conn.execute(
        update(users)
        .where(users.c.email == email)
        .values(password_hash=hash_password(temporary))
    )

print(f"Temporary password for {email}: {temporary}" if res.rowcount else "No account with that email.")
