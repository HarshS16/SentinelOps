"""Optional LLM observability via Langfuse (SRD Phase 8).

No-op unless LANGFUSE_PUBLIC_KEY + LANGFUSE_SECRET_KEY are configured and the
`langfuse` package is installed. CrewAI crews are wrapped in a span per
agent-stage call so token usage, latency and outputs are traceable.
"""

import logging
import os
from contextlib import contextmanager
from typing import Any, Iterator

from app.config import get_settings

logger = logging.getLogger(__name__)


def _langfuse_enabled() -> bool:
    s = get_settings()
    if not (s.langfuse_public_key and s.langfuse_secret_key):
        return False
    try:
        import langfuse  # noqa: F401
    except ImportError:
        logger.warning("LANGFUSE_* set but langfuse package not installed; tracing disabled")
        return False
    # the SDK reads credentials from env vars; mirror settings into env once
    s = get_settings()
    os.environ.setdefault("LANGFUSE_PUBLIC_KEY", s.langfuse_public_key or "")
    os.environ.setdefault("LANGFUSE_SECRET_KEY", s.langfuse_secret_key or "")
    os.environ.setdefault("LANGFUSE_HOST", s.langfuse_host)
    return True


@contextmanager
def llm_trace(name: str, metadata: dict[str, Any] | None = None) -> Iterator[Any]:
    """Wrap an LLM stage; yields a span handle or None when disabled."""
    if not _langfuse_enabled():
        yield None
        return
    try:
        from langfuse import get_client

        client = get_client()
        with client.start_as_current_observation(
            name=name, as_type="span", metadata=metadata or {}
        ) as span:
            yield span
    except Exception:
        logger.exception("langfuse tracing failed; continuing without trace")
        yield None
