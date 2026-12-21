from fastapi import Header, HTTPException

from app.db import pool
from app.security import hash_token  # noqa: F401  (re-exported for scripts/create_token.py)


def require_user(authorization: str = Header(default="")) -> str:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    token_hash = hash_token(authorization.removeprefix("Bearer ").strip())
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT user_id FROM api_tokens WHERE token_hash = %s", (token_hash,)
        ).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="Invalid token")
    return row["user_id"]
