import asyncio
import logging
import os
from typing import Optional

from google.adk.sessions import BaseSessionService, InMemorySessionService
from google.adk.runners import Runner
from google.adk.apps.app import ResumabilityConfig
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest

from saged.benchmarks.discovery_world import DWEnvAPI
from saged.agents.core.base_agent import run_agent, AgentRunnerError

from dw_tools_agent.agent import (
    get_agent,
    _dw_api,
    _dw_toolset,
    _INSTRUCTION,
    # lite_llm_client_config,
    OUT_DIR,
)
from dw_tools_agent.agent import root_agent as dw_tools_agent, _kg_toolset

logger = logging.getLogger(__name__)


# keep track of total LLM calls and end invocation if exceeding control limits
class LlmCallConstrainPlugin(BasePlugin):
    def __init__(
        self,
        name="llm_call_constrains_plugin",
        max_llm_calls: Optional[int] = None,
        max_action_steps: Optional[int] = None,
    ):
        super().__init__(name=name)
        self.max_llm_calls = max_llm_calls
        self.max_action_steps = max_action_steps

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> None:
        if (
            self.max_llm_calls is not None
            and callback_context.state.get("llm_calls", 0) > self.max_llm_calls
        ):
            # NOTE https://github.com/google/adk-python/discussions/4641
            # a way to stop current invocation "gracefully"
            callback_context._invocation_context.end_invocation = True

        # same for action steps
        if (
            self.max_action_steps is not None
            and callback_context.state.get("action_steps", 0) >= self.max_action_steps
        ):
            callback_context._invocation_context.end_invocation = True

        return None


def create_video_after_run(dw_api: DWEnvAPI, out_dir) -> None:
    if not os.path.exists(out_dir):
        logger.warning(
            f"Output directory of frames does not exist at: {out_dir}. Cannot create video."
        )
        return
    for idx in dw_api.get_api_agents_ids():
        filename = f"agent_{idx}_video.mp4"
        dw_api.create_video_agentIdx(agentIdx=idx, filenameOut=os.path.join(out_dir, filename))


if __name__ == "__main__":
    agent_name = "DW_ToolAgent"
    provider = "kisski"
    # model = "meta-llama-3.1-8b-instruct"
    # model = "qwen3-vl-30b-a3b-instruct"
    # model = "llama-3.3-70b-instruct"
    # model = "openai-gpt-oss-120b"
    # model = "qwen3-235b-a22b"
    model = "mistral-large-3-675b-instruct-2512"

    # dw_tools_agent.model = resolve_model(model, provider)
    # dw_tools_agent.name = agent_name
    # NOTE change agent instruction here
    # dw_tools_agent.instruction = ""

    # hyperparameters for the run
    user_message = "Start exploring discovery world and solve the task!"

    max_env_actions = 100
    max_llm_calls_per_response = 10
    max_total_llm_calls = 300
    # NOTE to avoid rate limits, specificlly our current per-minute limits.
    time_out_per_response = 61
    max_retries_per_response = 3
    llm_client_config = {
        "timeout_s": time_out_per_response,
        "num_retries": max_retries_per_response,
    }
    include_contents = "none"  # "default" or "none"

    # NOTE initialize an agent as as defined in dw_tools_agent.py
    dw_tools_agent = get_agent(
        agent_name,
        provider,
        model,
        _INSTRUCTION,
        _dw_toolset,
        _kg_toolset,
        llm_client_config=llm_client_config,
        include_contents=include_contents,
    )

    # runner and session setup
    app_name = "discovery_world_agents"
    user_id = "test_user"
    session_id = "test_session"

    # initialize runner and session service
    session_service = InMemorySessionService()

    runner = Runner(
        agent=dw_tools_agent,
        app_name=app_name,
        session_service=session_service,
        # plugins=[
        #     LlmCallConstrainPlugin(
        #         max_llm_calls=max_llm_calls_per_response, max_action_steps=max_env_actions
        #     )
        # ],
    )

    runner.resumability_config = ResumabilityConfig(is_resumable=True)

    session = asyncio.run(
        runner.session_service.create_session(
            app_name=app_name, user_id=user_id, session_id=session_id
        )
    )

    # NOTE run agent loop
    final_responses = []
    inv_interrupted = False
    last_inv_id = None

    exit_loop = False
    while not exit_loop:
        try:
            # NOTE if invocation is interrupted due to constraints, resume with the same invocation id
            # else start a new invocation with the user message
            final_response, inv_interrupted, last_inv_id = asyncio.run(
                run_agent(
                    agent=dw_tools_agent,
                    runner=runner,
                    user_message=user_message,
                    session=session,
                    resume_invocation_id=last_inv_id if inv_interrupted else None,
                    max_llm_calls=max_llm_calls_per_response,
                    # timeout=time_out_per_response,
                    # retries=max_retries_per_response,
                )
            )

        # NOTE catch runner execution errors and get partial responses and logs before raising
        except Exception as e:
            logger.error("Error during agent execution")
            if isinstance(e, AgentRunnerError):
                final_responses.append(
                    {
                        "response": e,
                        "llm_calls": session.state.get("llm_calls", 0) if session else "N/A",
                        "env_actions": session.state.get("action_steps", 0) if session else "N/A",
                        "is_completed": session.state.get("dw_task_completed", False)
                        if session
                        else "N/A",
                    }
                )
                last_inv_id = e.last_invocation_id

            # log final results before raising
            create_video_after_run(dw_api=_dw_api, out_dir=OUT_DIR)
            with open(os.path.join(OUT_DIR, "final_responses.txt"), "w") as f:
                for idx, response in enumerate(final_responses):
                    f.write(f"Response {idx + 1}:\n{response}\n{'=' * 50}\n")
            raise e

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
        logger.info(f"LLM calls made so far: {llm_calls}")
        logger.info(f"task completion status: {is_completed}")
        logger.info(f"Environment actions taken so far: {env_actions}")

        final_responses.append(
            {
                "response": final_response,
                "llm_calls": llm_calls,
                "env_actions": env_actions,
                "is_completed": is_completed,
            }
        )

        # exit if task is completed or if total LLM calls exceed the max allowed
        if is_completed or llm_calls >= max_total_llm_calls or env_actions >= max_env_actions:
            exit_loop = True
            logger.info(
                f"Exiting loop. Final task completion status: {is_completed}, action steps: {env_actions}/{max_env_actions}, total LLM calls: {llm_calls}/{max_total_llm_calls}"
            )
        # after each invocation, if not completed or end conditions met, ask the agent to keep going
        user_message = "Continue working on the discovery world task. the task has not been yet properly completed, keep going!"
        user_message += "\nremember the original task and workflow, revise your hypothesis and plan and keep track of important cues and knowledge gained"

    # create video after run
    create_video_after_run(dw_api=_dw_api, out_dir=OUT_DIR)
    with open(os.path.join(OUT_DIR, "final_responses.txt"), "w") as f:
        for idx, response in enumerate(final_responses):
            f.write(f"Response {idx + 1}:\n{response}\n{'=' * 50}\n")

    logger.info(f"Experiment completed. outputs at: {OUT_DIR}")
