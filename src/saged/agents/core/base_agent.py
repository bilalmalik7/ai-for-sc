"""Base agent module using Google ADK."""

import asyncio
import logging
from typing import Optional, Literal

from google.adk.models.lite_llm import LiteLlm, LiteLLMClient
from google.adk.agents import LlmAgent
from google.adk.agents.run_config import RunConfig
from google.adk.sessions import Session, InMemorySessionService
from google.adk.memory import InMemoryMemoryService
from google.adk.apps.app import App, ResumabilityConfig
from google.adk.runners import Runner
from google.adk.agents.invocation_context import LlmCallsLimitExceededError
from google.genai import types
from pydantic import BaseModel

from saged.agents.llm import resolve_model, LiteLLMClientRetryTimeout

logger = logging.getLogger(__name__)


def create_agent(
    name: str,
    model: Optional[str] = None,
    provider: Optional[str] = None,
    description: str = "",
    instruction: str = "",
    tools: Optional[list] = None,
    sub_agents: Optional[list] = None,
    output_schema: Optional[type[BaseModel]] = None,
    generate_content_config: Optional[types.GenerateContentConfig] = None,
    llm_client_config: Optional[dict] = None,
    include_contents: Literal["default", "none"] = "default",
    **kwargs_llmAgent,
) -> LlmAgent:
    """Create an LLM agent with the given configuration.

    Args:
        name: Unique identifier for the agent.
        model: Model name to use. If omitted, the model is resolved by
               `resolve_model()` based on the provider and environment configuration.
        provider: Override the LLM provider (for example, "kisski" or "gemini").
                  Auto-detected from environment if omitted.
        description: Human-readable description of the agent's purpose.
        instruction: System prompt defining the agent's behavior.
        tools: List of tools available to the agent.
        sub_agents: List of sub-agents for multi-agent coordination.
        output_schema: Optional Pydantic BaseModel subclass. When provided, the
                       LLM is constrained to return valid JSON matching this schema.
                       The response text is guaranteed to be parseable JSON.
        generate_content_config: Optional GenerateContentConfig for fine-grained
                                 control over the LLM generation parameters.

    Returns:
        Configured LlmAgent instance.
    """
    logger.info(f"Creating agent: {name}")

    resolved_model = resolve_model(model, provider)
    if isinstance(resolved_model, LiteLlm) and llm_client_config is not None:
        resolved_model.llm_client = LiteLLMClientRetryTimeout(
            timeout_s=llm_client_config.get("timeout_s", 45),
            num_retries=llm_client_config.get("num_retries", 3),
            fallbacks=llm_client_config.get("fallbacks"),
            extra_completion_kwargs=llm_client_config.get("extra_completion_kwargs", {}),
        )
        logger.debug("Using liteLlm with RetryingLiteLLMClient")

    agent = LlmAgent(
        name=name,
        model=resolved_model,
        description=description,
        instruction=instruction,
        tools=tools or [],
        sub_agents=sub_agents or [],
        output_schema=output_schema,
        generate_content_config=generate_content_config,
        include_contents=include_contents,
        **kwargs_llmAgent,
    )

    model_label = resolved_model if isinstance(resolved_model, str) else resolved_model.model
    logger.debug(f"Agent '{name}' created with model '{model_label}'")
    return agent


class AgentRunnerError(RuntimeError):
    """Raised when an agent invocation fails, carrying any partial response and state."""

    def __init__(
        self,
        message: str,
        partial_response: Optional[str] = None,
        invocation_interrupted: Optional[bool] = False,
        last_invocation_id: Optional[str] = None,
    ):
        super().__init__(message)
        self.partial_response = partial_response
        self.invocation_interrupted = invocation_interrupted
        self.last_invocation_id = last_invocation_id


async def run_agent(
    agent: LlmAgent,
    runner: Optional[Runner] = None,
    user_message: str = "",
    session: Optional[Session] = None,
    user_id: str = "default_user",


    resume_invocation_id: Optional[str] = None,
    max_llm_calls: int = 10,
    timeout: Optional[float] = None,
    thought_collector: Optional[list[str]] = None,
) -> tuple[str, bool, Optional[str]]:
    """Run one invocation of the agent.

    Args:
        agent: The LlmAgent instance to run.
        user_message: Input message sent to the agent (ignored when resuming).
        runner: Runner to use. Created internally if not provided.
        session: Session to use. Created internally if not provided.
        user_id: User identifier for session creation.
        resume_invocation_id: ID of a previously interrupted invocation to resume.
            When set, ``user_message`` is not sent — the invocation continues
            from where it left off.
        max_llm_calls: LLM call budget for this invocation.
        timeout: Seconds before the invocation is abandoned with TimeoutError.
        thought_collector: Optional list to append LLM thinking text to.

    Returns:
        ``(response_text, invocation_interrupted, last_invocation_id)``
        ``invocation_interrupted`` is True when the invocation was stopped by the
        LLM call limit rather than a natural completion.

    Raises:
        AgentRunnerError: On any error during execution.
        asyncio.TimeoutError: If ``timeout`` fires before the invocation finishes.
    """
    if runner is None:
        runner = Runner(
            app=App(
                name="discovery_world_agents",
                root_agent=agent,
                resumability_config=ResumabilityConfig(is_resumable=True),
            ),
            session_service=InMemorySessionService(),
            memory_service=InMemoryMemoryService(),
        )
        session = await runner.session_service.create_session(
            app_name="discovery_world_agents",
            user_id=user_id,
        )
        logger.info(f"Created new runner and session for agent '{agent.name}'")

    if session is None:
        session = await runner.session_service.create_session(
            app_name=runner.app_name,
            user_id=user_id,
        )
        logger.info(f"Created new session for agent '{agent.name}' in existing runner")

    user_content = types.Content(
        role="user",
        parts=[types.Part.from_text(text=user_message)],



    )
    content_to_send = user_content if resume_invocation_id is None else None

    log_user_message = user_message[:60] if len(user_message) > 60 else user_message
    logger.info(
        "Running agent '%s' — resume_id=%s message='%s'",
        agent.name,
        resume_invocation_id,
        (log_user_message + "...") if content_to_send else "",
    )

    async def _run_once() -> tuple[str, bool, Optional[str]]:
        final_response = ""
        invocation_interrupted = False
        last_invocation_id = None
        try:
            async for event in runner.run_async(
                user_id=session.user_id,
                session_id=session.id,
                invocation_id=resume_invocation_id,
                new_message=content_to_send,
                run_config=RunConfig(max_llm_calls=max_llm_calls),
            ):
                inv_id = getattr(event, "invocation_id", None)
                if inv_id:
                    last_invocation_id = inv_id

                parts = getattr(getattr(event, "content", None), "parts", None) or []
                for part in parts:
                    text = getattr(part, "text", None)
                    is_thought = getattr(part, "thought", False)
                    fn_call = getattr(part, "function_call", None)
                    fn_resp = getattr(part, "function_response", None)
                    if text:
                        if is_thought and thought_collector is not None:
                            thought_collector.append(text.strip())
                        logger.debug(
                            "[%s%s] %s",
                            event.author,
                            " (thought)" if is_thought else "",
                            text.strip(),
                        )
                    elif fn_call:
                        logger.debug("[TOOL CALL] %s(%s)", fn_call.name, fn_call.args)
                    elif fn_resp:
                        preview = str(fn_resp.response)[:300]
                        logger.debug("[TOOL RESULT] %s: %s", fn_resp.name, preview)

                if event.is_final_response() and event.content:
                    for part in parts:
                        text = getattr(part, "text", None)
                        if text:
                            final_response += text

        except LlmCallsLimitExceededError:
            logger.warning(
                "Agent '%s' reached max_llm_calls limit (%d) — invocation interrupted",
                agent.name,
                max_llm_calls,
            )
            return final_response, True, last_invocation_id

        except Exception as e:
            raise AgentRunnerError(
                f"Error during execution of agent '{agent.name}': {repr(e)}",
                partial_response=final_response,
                invocation_interrupted=invocation_interrupted,
                last_invocation_id=last_invocation_id,
            ) from e

        logger.info("Agent '%s' invocation completed normally", agent.name)
        return final_response, False, last_invocation_id

    if timeout:
        return await asyncio.wait_for(_run_once(), timeout=timeout)
    return await _run_once()


def _format_events_for_summary(events: list) -> str:
    """Convert session events into a concise text for summarization."""
    lines = []
    for event in events:
        author = getattr(event, "author", "?")
        parts = getattr(getattr(event, "content", None), "parts", None) or []
        for part in parts:
            text = getattr(part, "text", None)
            if text:
                label = "Thought" if getattr(part, "thought", False) else "Text"
                lines.append(f"[{author}] {label}: {text[:500]}")
            fn_call = getattr(part, "function_call", None)
            if fn_call:
                lines.append(f"[{author}] Tool call: {fn_call.name}({fn_call.args})")
            fn_resp = getattr(part, "function_response", None)
            if fn_resp:
                preview = str(fn_resp.response)[:300]
                lines.append(f"[{author}] Tool result: {preview}")
    return "\n".join(lines)


async def summarize_session(
    agent: LlmAgent,
    session: Session,
    max_llm_calls=3,
    timeout=120,
) -> str:
    """Summarize the conversation history.
    Extracts all events from the current session, asks the LLM to produce a
    concise summary.

    Returns:
        summary string
    """
    events = session.events
    conversation = _format_events_for_summary(events)

    summarizer = LlmAgent(
        name="conversation_summarizer",
        model=agent.model,
        instruction=(
            "You are a context-preservation assistant. Your job is to read a long "
            "agent-environment conversation and distill it into a compact, actionable "
            "summary so the agent can resume work without re-reading the full history.\n\n"
            "Output your summary in the following sections:\n"
            "1. TASK GOAL — What the agent is ultimately trying to achieve.\n"
            "2. WHAT HAS BEEN DONE — Key actions taken and their outcomes (success/failure/what was learned).\n"
            "3. CURRENT STATE — Where the agent is now, what it has (inventory, resources), and the immediate situation.\n"
            "4. KEY DISCOVERIES — Important observations, facts, or relationships uncovered so far.\n"
            "5. NEXT STEPS / PLAN — What the agent should do next, based on its own reasoning.\n"
            "6. REMAINING WORK — What still needs to be done to complete the task.\n\n"
            "Be concise but preserve all information the agent would need to continue "
            "effectively. Drop redundant observations, repeated failed attempts (unless "
            "they reveal something important), and overly verbose raw text. Keep the "
            "original agent's own plans and reasoning when they are useful."
        ),
    )

    summary, _, _ = await run_agent(
        agent=summarizer,
        user_message=conversation,
        max_llm_calls=max_llm_calls,
        timeout=timeout,
    )

    logger.info(
        "summarized session conversation: %d events → summary (%d chars)",
        len(events),
        len(summary),
    )

    return summary


async def compact_conversation(
    agent: LlmAgent,
    runner: Runner,
    session: Session,
    new_session_id=None,
) -> tuple[Session, str]:
    """Summarize the conversation history and start a fresh session.

    Extracts all events from the current session, asks the LLM to produce a
    concise summary, then creates a new runner and session seeded with that
    summary. The session state is preserved.

    Returns:
        ``(new_session, summary_text)``
    """
    summary = await summarize_session(agent, session)

    # Create fresh session
    new_session = await runner.session_service.create_session(
        app_name=runner.app_name, user_id=session.user_id, session_id=new_session_id
    )

    # Preserve session state
    new_session.state.update(session.state)

    # Seed with structured context message
    summary_msg = (
        "The conversation history has been summarized to save context space. "
        "Here is everything you need to know to continue from where you left off:\n\n"
        f"{summary}\n\n"
        "Continue working on the task. Use the information above as your working memory."
    )

    return new_session, summary_msg