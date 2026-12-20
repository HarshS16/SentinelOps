"""Pluggable LLM provider abstraction.

Returns a litellm-style model string ("provider/model") when a real provider
is configured, or None in mock mode (deterministic fallbacks are used).
CrewAI agents accept these strings directly.
"""

import logging
import os

from app.config import get_settings

logger = logging.getLogger(__name__)


def get_llm() -> str | None:
    settings = get_settings()
    provider = settings.llm_provider.lower()

    if provider == "mock":
        logger.info("LLM_PROVIDER=mock: using deterministic fallback agents")
        return None

    if provider == "openai":
        if not settings.openai_api_key:
            logger.warning("OPENAI_API_KEY missing; falling back to mock mode")
            return None
        os.environ.setdefault("OPENAI_API_KEY", settings.openai_api_key)
        return f"openai/{settings.openai_model}"

    if provider == "anthropic":
        if not settings.anthropic_api_key:
            logger.warning("ANTHROPIC_API_KEY missing; falling back to mock mode")
            return None
        os.environ.setdefault("ANTHROPIC_API_KEY", settings.anthropic_api_key)
        return f"anthropic/{settings.anthropic_model}"

    logger.warning("Unknown LLM_PROVIDER=%s; falling back to mock mode", provider)
    return None
