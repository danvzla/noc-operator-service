"""Unit tests for token hashing: tokens are stored only as SHA-256 hashes."""
from app.security import hash_token


def test_hash_is_sha256_hex():
    h = hash_token("example-token")
    assert len(h) == 64 and all(c in "0123456789abcdef" for c in h)


def test_hash_is_deterministic_and_never_the_token():
    assert hash_token("abc") == hash_token("abc")
    assert hash_token("abc") != "abc"
    assert hash_token("abc") != hash_token("abd")
