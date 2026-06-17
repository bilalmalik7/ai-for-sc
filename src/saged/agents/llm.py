"""Project-wide LLM model resolver.

Converts a (model, provider) pair into a concrete model object accepted by
Google ADK's LlmAgent:
  - str           → Gemini model (passed directly to ADK)
  - LiteLlm       → OpenAI-compatible model (e.g. KISSKI/SAIA)

Import this wherever a model object is needed:
    from llm import resolve_model
"""

import logging
import os
from typing import Any, Optional, Union
import litellm
from google.adk.models.lite_llm import LiteLlm, LiteLLMClient

from saged.agents.config import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_KISSKI_MODEL,
    KISSKI_BASE_URL,
    get_llm_provider,
)


logger = logging.getLogger(__name__)


class LiteLLMClientRetryTimeout(LiteLLMClient):
    """
    Client wrapper used by ADK's LiteLlm model.

    This applies per-request timeout/retry defaults at the LiteLLM call layer,
    """

    def __init__(
        self,
        *,
        timeout_s: int = 45,
        num_retries: int = 3,
        fallbacks: Optional[list[Any]] = None,
        extra_completion_kwargs: Optional[dict[str, Any]] = None,
    ) -> None:
        self.timeout_s = timeout_s
        self.num_retries = num_retries
        self.fallbacks = fallbacks or []
        self.extra_completion_kwargs = extra_completion_kwargs or {}

    def _apply_defaults(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        # Only set defaults if ADK/LiteLLM did not already provide them.
        kwargs.setdefault("timeout", self.timeout_s)
        kwargs.setdefault("num_retries", self.num_retries)

        if self.fallbacks:
            kwargs.setdefault("fallbacks", self.fallbacks)

        for key, value in self.extra_completion_kwargs.items():
            kwargs.setdefault(key, value)

        return kwargs

    async def acompletion(self, model, messages, tools, **kwargs):
        kwargs = self._apply_defaults(kwargs)
        kwargs["model"] = model
        kwargs["messages"] = messages
        kwargs["tools"] = tools
        return await litellm.acompletion(**kwargs)

    def completion(self, model, messages, tools, stream=False, **kwargs):
        kwargs = self._apply_defaults(kwargs)
        kwargs["model"] = model
        kwargs["messages"] = messages
        kwargs["tools"] = tools
        kwargs["stream"] = stream
        return litellm.completion(**kwargs)


logger = logging.getLogger(__name__)


def resolve_model(
    model: Optional[str] = None,
    provider: Optional[str] = None,
) -> Union[str, LiteLlm]:
    """Return a model object for the given provider.

    Args:
        model: Model name override. Defaults to the provider's default model.
        provider: Provider override ("kisski" or "gemini"). Auto-detected from
                  environment if omitted.

    Returns:
        A Gemini model string, or a LiteLlm instance for OpenAI-compatible APIs.
    """
    effective_provider = provider or get_llm_provider()

    if effective_provider == "gemini":
        resolved = model or DEFAULT_GEMINI_MODEL
        logger.debug(f"Using Gemini model: {resolved}")
        return resolved

    elif effective_provider == "kisski":
        resolved_model = model or DEFAULT_KISSKI_MODEL
        logger.debug(f"Using KISSKI model: {resolved_model}")
        kisski_api_key = os.environ.get("KISSKI_API_KEY")
        if not kisski_api_key:
            logger.error(
                "KISSKI_API_KEY environment variable is not set. "
                "Cannot use KISSKI provider without an API key."
            )
            raise RuntimeError(
                "KISSKI_API_KEY environment variable must be set to use the KISSKI provider."
            )
        return LiteLlm(
            model=f"openai/{resolved_model}",
            api_base=KISSKI_BASE_URL,
            api_key=kisski_api_key,
        )

    raise ValueError(
        f"Unknown LLM provider: {effective_provider!r}. Expected 'gemini' or 'kisski'."
    )
