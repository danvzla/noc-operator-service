import secrets
import sys

from app.auth import hash_token
from app.db import pool

user = sys.argv[1] if len(sys.argv) > 1 else "daniel"
token = secrets.token_urlsafe(24)
with pool.connection() as conn:
    conn.execute(
        "INSERT INTO api_tokens (token_hash, user_id) VALUES (%s, %s)",
        (hash_token(token), user),
    )
print(f"Token for {user}: {token}")
print("Save it now: only its hash is stored in the database.")
