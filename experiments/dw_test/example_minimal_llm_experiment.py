from datetime import datetime
import json
import asyncio
import os
from typing import Optional, Any
import logging
from contextlib import contextmanager, redirect_stdout, redirect_stderr

from dotenv import load_dotenv
import tiktoken
from google.adk.sessions import InMemorySessionService
from google.adk.runners import Runner
from pydantic import BaseModel, ConfigDict


# env
from saged.benchmarks.discovery_world import DWEnvAPI, GateConfig
from saged.benchmarks.discovery_world import get_valid_actions
from initial_experiment_runner import run_experiment

# agents
from saged.agents.core.base_agent import create_agent, run_agent

# NOTE one or multiple agents simple example run / test an  in the environment:
# define a function selection function/wrapper and use it in run_experiment or run_parallel_agents:
# action selection function :
# callable: takes in (agentIdx, observations, feedback, + any additional kwargs needed)
# returns: dict with action name and arguments as keys, example:
# {
#     "action": "TELEPORT_TO_LOCATION",
#     "arg1": "Kitchen"
# }

load_dotenv()

log_file_name = os.path.join(os.path.dirname(__file__), "example_minimal_llm_experiment.log")
prompt_response_log_file = os.path.join(
    os.path.dirname(__file__), "example_minimal_llm_prompt_response.log"
)

log_level = logging.INFO
logger = logging.getLogger(__name__)
logger.setLevel(log_level)
# logger.propagate = False

fh = logging.FileHandler(log_file_name, mode="w", encoding="utf-8")
fh.setLevel(log_level)
fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))

logger.handlers.clear()
logger.addHandler(fh)

# make conversation logger
logger_conv = logging.getLogger("conversation_logger")
logger_conv.setLevel(logging.INFO)
conv_fh = logging.FileHandler(prompt_response_log_file, mode="w", encoding="utf-8")
conv_fh.setLevel(logging.INFO)
conv_fh.setFormatter(logging.Formatter("%(message)s"))
logger_conv.handlers.clear()
logger_conv.addHandler(conv_fh)
logger_conv.propagate = False

run_id = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
logger.info("\n" + "#" * 80)
logger.info(f"RUN START  id={run_id}  pid={os.getpid()}")
logger.info("\n" + "#" * 80)

_enc = tiktoken.get_encoding("cl100k_base")
TOKEN_USAGE = []


# region helpers
@contextmanager
def suppress_prints():
    with open(os.devnull, "w") as devnull:
        with redirect_stdout(devnull), redirect_stderr(devnull):
            yield


def count_tokens(text: str) -> int:
    """Return the number of tokens in *text* using cl100k_base encoding."""
    return len(_enc.encode(str(text)))


class ActionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str
    arg1: Optional[Any] = None
    arg2: Optional[Any] = None
    explanation: Optional[str] = None


class ResponseSchemaDW(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action_out: ActionOut
    runnig_hypothesis: Optional[str] = None
    runnig_plan: Optional[str] = None


# region llm

provider = "kisski"
# model = "meta-llama-3.1-8b-instruct"
# model = "qwen3-vl-30b-a3b-instruct"
# model = "llama-3.3-70b-instruct"
# model = "openai-gpt-oss-120b"
# model = "qwen3-235b-a22b"
model = "mistral-large-3-675b-instruct-2512"
# model = f"openai/{model}" if provider == "kisski" else model

logger.info(f"Provider: {provider}, Selected model: {model}")


AGENT_INSTRUCTION = """You are playing a video game about making scientific discoveries.
        Your goal is to complete the assigned task by performing actions in the discovery world game.
        Exploring and gathering knowledge can help you complete your task, bu t your main focus should be on completing the task by performing the right actions.
        The game is in the style of a 2D top-down RPG and you are controlling an agent in it.
        As input you get information from the user interface (observation, formatted as json) that describes your location, inventory, objects in front of you, the result of your last action, and the task that you're assigned to complete,
        you also get feedback on your previous action.
        Based on this information, you need to choose the next best action to perform in the game to get closer to completing your task.
        VERY IMPORTANT: Your response should be structured in a JSON format that strictly follows the schema provided to you.
        Your response JSON should have the following format:
        {"action_out": {"action": "<ACTION_NAME>", "arg1": <value>, "arg2": <value>, "explanation": "optional explanation of the action choice"}, 
        "running_hypothesis": "your current hypothesis of how the world works based on your observations and interactions so far", "running_plan": "the plan you are currently following to complete the task, which may be updated based on new observations and feedback"}
        """

# agent definition
agent = create_agent(
    name="SAGED_LLM_Agent",
    model=model,
    provider=provider,
    instruction=(AGENT_INSTRUCTION),
    output_schema=ResponseSchemaDW,  # enforced by ADK on final output
    output_key="response_json",  # store final JSON string in session state
)

# session and runner setup
session_service = InMemorySessionService()
# memory_service = InMemoryMemoryService()

runner = Runner(
    agent=agent,
    app_name="discovery_world_agents",
    session_service=session_service,
    # memory_service=memory_service,
)

session = asyncio.run(
    session_service.create_session(
        app_name="discovery_world_agents", user_id="test_user", session_id="test_session"
    )
)


def construct_user_message(observation, feedback, naive_memory, valid_actions):
    user_message = "Solve your tasks by choosing the next best action to perform."
    user_message += (
        f"\nTask name: {naive_memory.get('task_name', 'No specifed task, explore and discover!')}\n"
    )
    user_message += (
        f"\nTask: {naive_memory.get('task', 'No specifed task, explore and discover!')}\n"
    )
    user_message += (
        f"\nAdditional hints: {naive_memory.get('task hints', 'No additional hints.')}\n"
    )
    user_message += f"\nYour last action was:\n {naive_memory.get('last_action', {})}"
    # include feedback and observation
    user_message += f"\n\nFeedback on your previous action was:\n {feedback}"
    user_message += f"\n\nYour current observation:\n {json.dumps(observation, indent=2)}"
    user_message += "\nChoose an action from the list below. one action name and its arguments if needed (one value out of the list of possible values for each argument)"
    user_message += f"\n\nYour possible actions are:\n {valid_actions}"
    user_message += (
        "\nRemember to respond with ONLY a JSON object as specified in the instructions:"
    )
    user_message += """\n{"action_out": {"action": "<ACTION_NAME>", "arg1": <value>, "arg2": <value>, "explanation": "optional explanation of the action choice"},
    "running_hypothesis": "your current hypothesis of how the world works based on your observations and interactions so far", "running_plan": "the plan you are currently following to complete the task, which may be updated based on new observations and feedback"}"""

    return user_message


# region agent def.


def llm_agent(
    agentIdx,
    observation,
    feedback,
    agent,
    agent_runner,
    agent_session,
    naive_memory,
    possible_actions_desc,
    teleport_locations,
):
    global _event_loop, TOKEN_USAGE, PROMPT_RESPONSE_LOGS

    valid_actions, _ = get_valid_actions(observation, possible_actions_desc, teleport_locations)
    obs_ui = observation.get("ui", {})
    step = obs_ui.get("world_steps", None)

    user_message = construct_user_message(observation, feedback, naive_memory, valid_actions)

    logger.info(f"Agent turn {agentIdx}, step {step}, user message:\n{user_message[:50]} ...")
    logger.info(f"session id : {agent_session.id}")

    # get the agent's response
    response_raw, _, _ = asyncio.run(
        run_agent(
            agent,
            agent_runner,
            user_message,
            session=agent_session,
        )
    )
    logger.info(f"LLM response raw:\n {response_raw}")
    TOKEN_USAGE.append((count_tokens(user_message), count_tokens(response_raw)))
    # try:
    #     response_dict = parse_action_response(response_raw)
    # except Exception as e:
    #     logger.error(f"Failed to parse LLM response into action dict. Response was: {response_raw}")
    #     raise e

    agent_session = asyncio.run(
        agent_runner.session_service.get_session(
            app_name=agent_session.app_name,
            user_id=agent_session.user_id,
            session_id=agent_session.id,
        )
    )

    response_structured = agent_session.state.get("response_json", {})
    response_structured_validated = ResponseSchemaDW.model_validate(response_structured)

    # action_out_from_parse = response_dict.get("action_out", {})
    action_out_from_state = response_structured.get("action_out", {})
    action_out_from_state_validated = response_structured_validated.action_out

    action_out = action_out_from_state_validated.model_dump()

    # update naive memory with last action
    naive_memory["last_action"] = action_out
    logger_conv.info("#" * 20 + "STEP " + str(step) + "#" * 20)
    logger_conv.info(f"USER MESSAGE:\n{user_message}")
    logger_conv.info(f"LLM RESPONSE RAW:\n {response_raw}")
    logger_conv.info(f"LLM RESPONSE STRUCTURED:\n {response_structured}")

    return action_out


def main():
    # region experiment
    num_steps = 100
    export_video = True
    log_enabled = True
    dir_out = "outputs/dw_test/example_minimal_experiment/llm_agent"

    # env
    dw_api = DWEnvAPI()
    with suppress_prints():
        success = dw_api.load_tutorial()
        # success = dw_api.load_scenario(scenario="Plant Nutrients", difficulty="Normal", num_user_agents=3)

    if not success:
        raise Exception("Failed to load scenario.")

    # set gate config
    with open("experiments/dw_test/example_gate_config.json", "r") as f:
        gate_config = GateConfig.from_dict(json.load(f))
    dw_api.set_gate_config(gate_config)

    sample_observation = dw_api.get_observation_currAgent()

    logger.info(f"Using gate config: {dw_api.gate_config}")
    logger.info(f"possible actions after gate config applied:\n{dw_api.get_known_actions_names()}")
    logger.info(
        f"sample observation keys:\n{list(sample_observation.keys())}\nui keys:\n {list(sample_observation.get('ui', {}).keys())}"
    )
    # logger.info(f"sample observation after gate config applied:\n{json.dumps(sample_observation, indent=2)}")

    # NOTE set up agent kwargs
    possible_actions_desc = dw_api.get_known_actions_desc()
    teleport_locations = dw_api.get_teleport_locations()
    task_scorecard = dw_api.get_task_scorecard()
    NAIVE_MEMORY = {
        "task_name": task_scorecard[0].get("taskName", "explore and discover!"),
        "task": task_scorecard[0].get("taskDescription", "No specifed task, explore and discover!"),
        # "task": f"Your tasks are {task_scorecard[0].get('scoreCard', [])}. ",
        "task hints": """if available, you can use teleport to object or teleport to location actions to directly get to where you want. 
        You can interact with objects only if you are facing them, make sure you are in the right orantation.
        Pay close attention to what the elder says as he might have the key to solving your task!
        You need to give the elder cooked food in order for him to drop the key that you need to open the exit door and complete your task!
        in order for food to be cooked, it needs to stay in the oven for at least one step, where you need to do something else to pass the time.
        """,
        # "task hints": "when teleporting to an object or charackter, you need to make sure that you are facing it in order to be able to interact with it.",
        "last_action": {},
    }

    sel_action_agent_kwargs = {
        "agent": agent,
        "agent_runner": runner,
        "agent_session": session,
        "naive_memory": NAIVE_MEMORY,
        "possible_actions_desc": possible_actions_desc,
        "teleport_locations": teleport_locations,
    }

    logger.info(f"Starting experiment with LLM agent kwargs: {sel_action_agent_kwargs.keys()}")

    # run experiment with the defined agent
    logger.info(f"===== start experiment: LLM agent =====")
    logger_conv.info(f"RUN START  id={run_id}  pid={os.getpid()}")

    with suppress_prints():
        summary, actions_and_feedbacks = run_experiment(
            api=dw_api,
            sel_action_fn=llm_agent,
            sel_action_kwargs=sel_action_agent_kwargs,
            num_steps=num_steps,
            export_video=export_video,
            log_enabled=log_enabled,
            dir_nameOut=dir_out,
        )

    summary["total_llm_tokens_used"] = sum(user + response for user, response in TOKEN_USAGE)
    summary["average_user_message_tokens"] = (
        sum(user for user, response in TOKEN_USAGE) / len(TOKEN_USAGE) if TOKEN_USAGE else 0
    )
    summary["average_response_tokens"] = (
        sum(response for user, response in TOKEN_USAGE) / len(TOKEN_USAGE) if TOKEN_USAGE else 0
    )

    example_user_message = construct_user_message(
        observation=sample_observation,
        feedback="This is an example feedback.",
        naive_memory=NAIVE_MEMORY,
        valid_actions=get_valid_actions(
            sample_observation, possible_actions_desc, teleport_locations
        ),
    )
    # append it to the agent instruction
    example_user_message_full = (
        f"agent instruction:\n{AGENT_INSTRUCTION}\n\nuser message example:\n{example_user_message}"
    )
    with open(f"{dir_out}/example_user_message.txt", "w") as f:
        f.write(example_user_message_full)

    with open(f"{dir_out}/summary.json", "w") as f:
        json.dump(summary, f, indent=2)
    with open(f"{dir_out}/actions_and_feedbacks.json", "w") as f:
        json.dump(actions_and_feedbacks, f, indent=2)

    logger.info(f"Experiment summary: {json.dumps(summary, indent=2)}")
    logger.info(f"Experiment logs and video (if enabled) saved to: {dir_out}")


if __name__ == "__main__":
    main()
