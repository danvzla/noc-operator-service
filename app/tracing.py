"""Optional Langfuse tracing: active only when LANGFUSE keys are configured."""
import contextlib
import os

import app.config  # noqa: F401  (loads .env before reading the keys)

ENABLED = bool(os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"))

if ENABLED:
    from langfuse import get_client, propagate_attributes
    _lf = get_client()


class _Noop:
    def update(self, **kwargs):
        pass


@contextlib.contextmanager
def span(name: str, as_type: str = "span", **kwargs):
    if not ENABLED:
        yield _Noop()
        return
    with _lf.start_as_current_observation(as_type=as_type, name=name, **kwargs) as obs:
        yield obs


@contextlib.contextmanager
def run_context(user_id: str, session_id: str):
    if not ENABLED:
        yield
        return
    with propagate_attributes(user_id=user_id, session_id=session_id):
        yield


def flush() -> None:
    if ENABLED:
        _lf.flush()
