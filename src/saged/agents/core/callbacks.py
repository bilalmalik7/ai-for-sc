"""Reusable ADK callbacks for benchmark agents.

These callbacks can be referenced by dotted path in agent YAML configs, e.g.:

callbacks:
  before_agent: saged.agents.core.callbacks.init_context_state
  before_model:
    - saged.agents.core.callbacks.increment_llm_call_count
  after_tool:
    - saged.agents.core.callbacks.update_scoring_feedback
    - saged.agents.core.callbacks.write_obs_to_kg  # bound at runtime with (store, encoder)
"""

import asyncio
import logging
import os
import time
from collections import deque
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.tools import BaseTool
from google.adk.tools import ToolContext

try:
    import tiktoken

    _enc = tiktoken.get_encoding("cl100k_base")
except Exception:
    _enc = None

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Provider-agnostic token-rate limiter
# ---------------------------------------------------------------------------
# Free-tier Gemini and KISSKI enforce an *input tokens per minute* quota
# (e.g. 250k/min on the Gemini free tier). When the agent re-sends a growing
# conversation history on every call, that quota is exceeded and the run dies
# with HTTP 429 RESOURCE_EXHAUSTED. This callback paces calls to stay under a
# configurable budget so the run slows down instead of crashing.
#
# Configure via environment (so no signature/config plumbing is needed):
#   LLM_TOKENS_PER_MIN       budget of input tokens per rolling 60s (0 = off)
#   LLM_MIN_CALL_INTERVAL_SEC minimum seconds between calls (0 = off)
#
# Works for BOTH providers because before_model_callback fires for every model
# call regardless of whether it is a Gemini (native) or KISSKI (LiteLLM) model.

_rate_window: deque[tuple[float, int]] = deque()  # (timestamp, est_input_tokens)
_rate_last_call_ts: float = 0.0
_rate_lock = asyncio.Lock()


def _estimate_request_tokens(llm_request: LlmRequest) -> int:
    try:
        text = llm_request.model_dump_json()
    except Exception:
        text = str(getattr(llm_request, "contents", ""))
    if _enc is not None:
        try:
            return len(_enc.encode(text))
        except Exception:
            pass
    # Fallback heuristic: ~4 characters per token.
    return max(1, len(text) // 4)


async def throttle_token_rate(
    callback_context: CallbackContext, llm_request: LlmRequest
) -> None:
    """Pace model calls to stay under an input-tokens-per-minute budget.

    No-op unless ``LLM_TOKENS_PER_MIN`` (and/or ``LLM_MIN_CALL_INTERVAL_SEC``)
    is set in the environment. Returns None and never modifies the request.
    """
    global _rate_last_call_ts

    try:
        budget = int(float(os.environ.get("LLM_TOKENS_PER_MIN", "0") or "0"))
    except ValueError:
        budget = 0
    try:
        min_interval = float(os.environ.get("LLM_MIN_CALL_INTERVAL_SEC", "0") or "0")
    except ValueError:
        min_interval = 0.0

    if budget <= 0 and min_interval <= 0:
        return None

    est = _estimate_request_tokens(llm_request)

    async with _rate_lock:
        now = time.monotonic()

        # Minimum spacing between consecutive calls.
        if min_interval > 0 and _rate_last_call_ts:
            wait = min_interval - (now - _rate_last_call_ts)
            if wait > 0:
                await asyncio.sleep(wait)
                now = time.monotonic()

        if budget > 0:
            # Evict entries older than 60s, then wait until this request fits.
            while True:
                cutoff = now - 60.0
                while _rate_window and _rate_window[0][0] < cutoff:
                    _rate_window.popleft()
                used = sum(t for _, t in _rate_window)
                if used + est <= budget or not _rate_window:
                    break
                # Sleep until the oldest entry falls out of the 60s window.
                sleep_for = max(0.05, _rate_window[0][0] + 60.0 - now)
                logger.info(
                    "Token rate limit: %d+%d>%d/min — sleeping %.1fs",
                    used,
                    est,
                    budget,
                    sleep_for,
                )
                await asyncio.sleep(sleep_for)
                now = time.monotonic()
            _rate_window.append((now, est))

        _rate_last_call_ts = now

    return None

# ---------------------------------------------------------------------------
# before_agent callbacks
# ---------------------------------------------------------------------------


def init_context_state(callback_context: CallbackContext) -> None:
    """Initialize working memory and counters in agent state."""
    callback_context.state.setdefault("running_hypothesis", "")
    callback_context.state.setdefault("running_plan", "")
    callback_context.state.setdefault("gained_knowledge", [])

    callback_context.state.setdefault("dw_task_completed", False)
    callback_context.state.setdefault("dw_task_completed_successfully", False)
    callback_context.state.setdefault("dw_normalized_score", 0.0)
    callback_context.state.setdefault("dw_score_card", [])

    callback_context.state.setdefault("action_steps", 0)
    callback_context.state.setdefault("tool_calls", 0)
    callback_context.state.setdefault("llm_calls", 0)

    callback_context.state.setdefault("total_tokens", 0)
    callback_context.state.setdefault("total_request_tokens", 0)
    callback_context.state.setdefault("total_response_tokens", 0)
    callback_context.state.setdefault("request_tokens", [])
    callback_context.state.setdefault("response_tokens", [])

    callback_context.state.setdefault("action_history", [])


# ---------------------------------------------------------------------------
# before_model callbacks
# ---------------------------------------------------------------------------


def increment_llm_call_count(callback_context: CallbackContext, llm_request: LlmRequest) -> None:
    """Increment the LLM call counter in agent state."""
    callback_context.state["llm_calls"] = callback_context.state.get("llm_calls", 0) + 1


def estimate_model_request_tokens(
    callback_context: CallbackContext, llm_request: LlmRequest
) -> None:
    """Rough token estimation for the outgoing LLM request."""
    if _enc is None:
        return
    prompt_tokens = _enc.encode(llm_request.model_dump_json())
    num_prompt_tokens = len(prompt_tokens)
    callback_context.state.setdefault("request_tokens", []).append(num_prompt_tokens)
    callback_context.state["total_request_tokens"] = (
        callback_context.state.get("total_request_tokens", 0) + num_prompt_tokens
    )
    callback_context.state["total_tokens"] = (
        callback_context.state.get("total_tokens", 0) + num_prompt_tokens
    )


# ---------------------------------------------------------------------------
# after_model callbacks
# ---------------------------------------------------------------------------


def estimate_model_response_tokens(
    callback_context: CallbackContext, llm_response: LlmResponse
) -> None:
    """Rough token estimation for the incoming LLM response."""
    if _enc is None:
        return
    response_tokens = _enc.encode(llm_response.model_dump_json())
    num_response_tokens = len(response_tokens)
    callback_context.state.setdefault("response_tokens", []).append(num_response_tokens)
    callback_context.state["total_response_tokens"] = (
        callback_context.state.get("total_response_tokens", 0) + num_response_tokens
    )
    callback_context.state["total_tokens"] = (
        callback_context.state.get("total_tokens", 0) + num_response_tokens
    )


# ---------------------------------------------------------------------------
# after_tool callbacks
# ---------------------------------------------------------------------------


def log_tool_call(
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
    tool_response: dict,
    prefix: str = "dw",
) -> None:
    """Log tool calls and action steps to the standard logger."""
    tool_context.state["tool_calls"] = tool_context.state.get("tool_calls", 0) + 1
    num_tool_calls = tool_context.state["tool_calls"]

    if tool.name.startswith(f"{prefix}_perform_action"):
        tool_context.state["action_steps"] = tool_context.state.get("action_steps", 0) + 1
    num_action_steps = tool_context.state.get("action_steps", 0)

    is_task_completed = tool_context.state.get("dw_task_completed", False)
    logger.info(
        "tool_calls=%d, action_steps=%d, task_complete=%s, tool=%s",
        num_tool_calls,
        num_action_steps,
        is_task_completed,
        tool.name,
    )
    if tool.name.startswith(f"{prefix}_perform_action"):
        feedback = tool_response.get("feedback", "") or tool_response.get("feedbacks", "")
        logger.info("action feedback: %s", feedback)


def update_scoring_feedback(
    dw_api,
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
    tool_response: dict,
    prefix: str = "dw",
) -> None:
    """Update task progress in agent state after each action.

    Use ``functools.partial`` to bind ``dw_api`` at runtime, e.g.:
        partial(update_scoring_feedback, dw_api)
    """
    if not tool.name.startswith(f"{prefix}_perform_action"):
        return
    try:
        task_info = dw_api.get_task_scorecard()[0]
    except Exception:
        return
    if task_info:
        tool_context.state["dw_task_completed"] = task_info.get("completed", False)
        tool_context.state["dw_task_completed_successfully"] = task_info.get(
            "completedSuccessfully", False
        )
        tool_context.state["dw_normalized_score"] = task_info.get("scoreNormalized", 0.0)
        tool_context.state["dw_score_card"] = task_info.get("scoreCard", {})
        logger.info("Updated scoring feedback in tool context")


def write_obs_to_kg(
    graph_store,
    encoder,
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
    tool_response: dict,
    prefix: str = "dw",
) -> None:
    """Auto-write observations and actions to the knowledge graph via encoder.

    Use ``functools.partial`` to bind ``graph_store`` and ``encoder`` at runtime::

        partial(write_obs_to_kg, kg_toolset.graph_store, kg_toolset._kg_encoder)
    """
    if tool.name in [f"{prefix}_perform_action_and_observe", f"{prefix}_get_observation"]:
        observation = tool_response.get("observation") or tool_response.get("observations")
        if observation:
            step = tool_context.state.get("action_steps", 0)
            try:
                encoder.encode_observation(graph_store, observation, step_idx=step)
            except Exception:
                logger.exception("KG auto-write (observation) failed")

    if tool.name == f"{prefix}_perform_action_and_observe":
        action_dict = {
            "agent_idx": args.get("agent_idx"),
            "action": args.get("action"),
            "arg1": args.get("arg1"),
            "arg2": args.get("arg2"),
            "explanation": args.get("explanation"),
        }
        feedback = tool_response.get("feedback", "") or tool_response.get("feedbacks", "")
        if action_dict["action"] and feedback is not None:
            action_step = tool_context.state.get("action_steps", 0)
            try:
                encoder.encode_action(graph_store, action_dict, feedback, step_idx=action_step)
            except Exception:
                logger.exception("KG auto-write (action) failed")
