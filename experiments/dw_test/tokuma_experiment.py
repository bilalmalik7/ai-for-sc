import asyncio
import logging
import os
from typing import Optional

from google.adk.sessions import InMemorySessionService
from google.adk.runners import Runner
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest

from saged.benchmarks.discovery_world import DWEnvAPI
from saged.agents.core.base_agent import run_agent
from saged.agents.llm import resolve_model

from tokuma.agent import get_agent, _dw_api, OUT_DIR
from tokuma.agent import root_agent as tokuma_agent

logger = logging.getLogger(__name__)


class LlmCallConstrainPlugin(BasePlugin):
    def __init__(
        self,
        name="llm_call_count",
        max_llm_calls: Optional[int] = None,
        max_action_steps: Optional[int] = None,
    ):
        super().__init__(name=name)
        self.max_llm_calls = max_llm_calls
        self.max_action_steps = max_action_steps

    async def before_model_callback(
        self, *, callback_context: CallbackContext, llm_request: LlmRequest
    ):
        if (
            self.max_llm_calls is not None
            and callback_context.state.get("llm_calls", 0) > self.max_llm_calls
        ):
            callback_context._invocation_context.end_invocation = True

        if (
            self.max_action_steps is not None
            and callback_context.state.get("action_steps", 0) >= self.max_action_steps
        ):
            callback_context._invocation_context.end_invocation = True

        return None


def create_video_after_run(dw_api: DWEnvAPI, out_dir: str) -> None:
    for idx in dw_api.get_api_agents_ids():
        filename = f"agent_{idx}_video.mp4"
        dw_api.create_video_agentIdx(agentIdx=idx, filenameOut=os.path.join(out_dir, filename))


if __name__ == "__main__":
    provider = "kisski"
    model = "mistral-large-3-675b-instruct-2512"

    tokuma_agent.model = resolve_model(model, provider)

    user_message = "Start exploring discovery world and solve the task!"

    max_env_actions = 100
    max_llm_calls_per_response = 100
    max_total_llm_calls = 300

    app_name = "tokuma_agents"
    user_id = "test_user"
    session_id = "tokuma_session"

    session_service = InMemorySessionService()

    runner = Runner(
        agent=tokuma_agent,
        app_name=app_name,
        session_service=session_service,
        plugins=[
            LlmCallConstrainPlugin(
                max_llm_calls=max_llm_calls_per_response,
                max_action_steps=max_env_actions,
            )
        ],
    )

    session = asyncio.run(
        session_service.create_session(app_name=app_name, user_id=user_id, session_id=session_id)
    )

    final_responses = []
    exit_loop = False
    while not exit_loop:
        final_response = asyncio.run(
            run_agent(
                agent=tokuma_agent,
                runner=runner,
                session=session,
                user_message=user_message,
                max_llm_calls=max_llm_calls_per_response,
            )
        )
        session = asyncio.run(
            session_service.get_session(app_name=app_name, user_id=user_id, session_id=session_id)
        )
        if session is None:
            logger.error("Session not found after running agent.")
            break

        state = session.state
        is_completed = state.get("dw_task_completed", False)
        llm_calls = state.get("llm_calls", 0)
        env_actions = state.get("action_steps", 0)

        logger.info(f"Agent response:\n{final_response}")
        logger.info(f"LLM calls so far: {llm_calls}")
        logger.info(f"Task completed: {is_completed}")
        logger.info(f"Action steps so far: {env_actions}")

        final_responses.append(
            {
                "response": final_response,
                "llm_calls": llm_calls,
                "env_actions": env_actions,
                "is_completed": is_completed,
            }
        )

        if is_completed or llm_calls >= max_total_llm_calls or env_actions >= max_env_actions:
            exit_loop = True
            logger.info(
                f"Exiting. completed={is_completed}, "
                f"actions={env_actions}/{max_env_actions}, "
                f"llm_calls={llm_calls}/{max_total_llm_calls}"
            )

        user_message = (
            "Continue working on the discovery world task. "
            "The task has not been completed yet — keep going! "
            "Revise your hypothesis, update your plan, and record new scientific knowledge gained."
        )

    create_video_after_run(dw_api=_dw_api, out_dir=OUT_DIR)

    with open(os.path.join(OUT_DIR, "final_responses.txt"), "w") as f:
        for idx, response in enumerate(final_responses):
            f.write(f"Response {idx + 1}:\n{response}\n{'=' * 50}\n")

    logger.info(f"Experiment completed. outputs at: {OUT_DIR}")
