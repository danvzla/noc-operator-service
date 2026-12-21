"""Token hashing: only the SHA-256 hash of an API token is ever stored."""
import hashlib


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
