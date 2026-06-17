"""Project-wide configuration.

LLM provider selection is controlled by environment variables:
  - KISSKI_API_KEY: API key for the KISSKI/SAIA service (https://chat-ai.academiccloud.de)
  - GOOGLE_API_KEY: API key for Google Gemini models
  - LLM_PROVIDER: Explicit provider override ("kisski" or "gemini")

KISSKI is the default provider when KISSKI_API_KEY is present.
"""

import logging
import os

import httpx

logger = logging.getLogger(__name__)

# KISSKI / SAIA LLM service
KISSKI_BASE_URL = "https://chat-ai.academiccloud.de/v1"
DEFAULT_KISSKI_MODEL = "llama-3.3-70b-instruct"

# Gemini fallback
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


def get_llm_provider() -> str:
    """Return the active LLM provider ("kisski" or "gemini")."""
    explicit = os.environ.get("LLM_PROVIDER")
    if explicit:
        provider = explicit.lower()
        if provider in {"kisski", "gemini"}:
            return provider
        raise ValueError(
            f"Invalid LLM_PROVIDER value: {explicit!r}. Expected 'kisski' or 'gemini'."
        )
    return "kisski" if os.environ.get("KISSKI_API_KEY") else "gemini"


def get_default_model() -> str:
    """Return the default model name for the active provider."""
    return DEFAULT_KISSKI_MODEL if get_llm_provider() == "kisski" else DEFAULT_GEMINI_MODEL
