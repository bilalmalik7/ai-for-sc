import asyncio
import json
import os
import re

from dotenv import load_dotenv
from saged.benchmarks.discovery_world import DWEnvAPI, GateConfig
from saged.benchmarks.discovery_world import sel_random_valid_action
from google.adk.agents.invocation_context import LlmCallsLimitExceededError

from saged.agents.core import create_agent, run_agent, setup_logging
from saged.agents.config import get_llm_provider, get_default_model
from initial_experiment_runner import run_experiment

# NOTE LLM agent example - single agent using an LLM (KISSKI or Gemini) to select actions
# at each step the agent receives a text summary of its observation and available actions,
# and the LLM responds with a JSON action dict.
#
# requires API key in .env:
#   KISSKI_API_KEY=...  (default, from https://chat-ai.academiccloud.de)
#   GOOGLE_API_KEY=...  (fallback)

load_dotenv()
setup_logging()

provider = get_llm_provider()
model = get_default_model()
print(f"Using provider: {provider} | model: {model}")

if provider == "kisski" and not os.environ.get("KISSKI_API_KEY"):
    raise RuntimeError("KISSKI_API_KEY not set. Add it to .env")
if provider == "gemini" and not os.environ.get("GOOGLE_API_KEY"):
    raise RuntimeError("GOOGLE_API_KEY not set. Add it to .env")


# region define agent


def format_observation(
    observation: dict, possible_actions_desc: dict, teleport_locations: dict
) -> str:
    """Convert a raw DWEnvAPI observation to a readable text prompt for the LLM."""
    ui = observation.get("ui", {})
    location = ui.get("agentLocation", {})
    task_progress = ui.get("taskProgress", [{}])
    task = task_progress[0] if task_progress else {}

    accessible = ui.get("accessibleEnvironmentObjects", [])
    inventory = ui.get("inventoryObjects", [])

    accessible_str = ", ".join(
        f"{o['name']} (uuid:{o['uuid']})" for o in accessible[:10]
    ) or "none"
    inventory_str = ", ".join(
        f"{o['name']} (uuid:{o['uuid']})" for o in inventory
    ) or "empty"
    directions_str = ", ".join(location.get("directions_you_can_move", [])) or "none"
    tp_locations_str = ", ".join(list(teleport_locations.keys())[:15])
    actions_str = "\n".join(
        f"  {name}: {desc}" for name, desc in list(possible_actions_desc.items())[:20]
    )

    return f"""TASK: {task.get('taskDescription', 'No description')}
Current score: {task.get('score', 0)}

LOCATION: {location.get('name', 'unknown')}
Directions you can move: {directions_str}
Teleport locations: {tp_locations_str}

ACCESSIBLE OBJECTS: {accessible_str}
INVENTORY: {inventory_str}

AVAILABLE ACTIONS:
{actions_str}

Choose one action and respond with a single JSON object only. Examples:
{{"action": "TELEPORT_TO_LOCATION", "arg1": "Kitchen"}}
{{"action": "MOVE_DIRECTION", "arg1": "north"}}
{{"action": "TALK", "arg1": 12345}}
{{"action": "PICKUP", "arg1": 67890}}
Output ONLY the JSON, no explanation."""


def parse_action(response: str) -> dict | None:
    """Extract a JSON action dict from the LLM's text response."""
    match = re.search(r"\{[^{}]+\}", response.strip())
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass
    try:
        return json.loads(response.strip())
    except json.JSONDecodeError:
        return None


# NOTE the LLM agent needs no tools here - it reads the formatted observation and
# outputs a JSON action. create_agent() picks the right provider from the environment.
llm_agent = create_agent(
    name="dw_action_selector",
    description="Selects actions in DiscoveryWorld based on observations",
    instruction=(
        "You are an agent playing in DiscoveryWorld. "
        "At each step you receive a description of your surroundings and must choose one action. "
        "Always respond with a single valid JSON action object and nothing else."
    ),
)


def llm_action_agent(
    agentIdx: int,
    observation: dict,
    feedback: dict,
    possible_actions_desc: dict,
    teleport_locations: dict,
) -> dict:
    """Action selection function wrapping the async LLM agent call."""
    prompt = format_observation(observation, possible_actions_desc, teleport_locations)

    try:
        # NOTE asyncio.run() bridges the async run_agent into the sync experiment runner.
        # each step is a fresh LLM call (no conversation history between steps).
        response = asyncio.run(
            run_agent(agent=llm_agent, user_message=prompt, max_llm_calls=3)
        )
    except LlmCallsLimitExceededError:
        print(f"Warning: LLM call limit reached for agent {agentIdx}, falling back to random.")
        return sel_random_valid_action(observation, possible_actions_desc, teleport_locations)

    action = parse_action(response)
    if action is None:
        print(f"Warning: could not parse action from response: {response!r}, falling back to random.")
        action = sel_random_valid_action(observation, possible_actions_desc, teleport_locations)

    print(f"### step - agent {agentIdx} - LLM selected action: {action}")
    return action


# region experiment

num_steps = 25
export_video = False
log_enabled = True

dir_out = "outputs/dw_test/example_llm_agent_experiment/tutorial_llm/"

# load gate config (same as other examples)
with open("experiments/dw_test/example_gate_config.json", "r") as f:
    gate_config = GateConfig.from_dict(json.load(f))

dw_api = DWEnvAPI(gate_config)
success = dw_api.load_tutorial()
if not success:
    raise Exception("Failed to load tutorial scenario.")

possible_actions_desc = dw_api.get_known_actions_desc()
teleport_locations = dw_api.get_teleport_locations()

summary, actions_and_feedbacks = run_experiment(
    api=dw_api,
    sel_action_fn=llm_action_agent,
    sel_action_kwargs={
        "possible_actions_desc": possible_actions_desc,
        "teleport_locations": teleport_locations,
    },
    num_steps=num_steps,
    export_video=export_video,
    log_enabled=log_enabled,
    dir_nameOut=dir_out,
)

# region results
with open(f"{dir_out}/summary.json", "w") as f:
    json.dump(summary, f, indent=2)
with open(f"{dir_out}/actions_and_feedbacks.json", "w") as f:
    json.dump(actions_and_feedbacks, f, indent=2)
print(f"Experiment summary: {json.dumps(summary, indent=2)}")
print(f"Experiment logs and video (if enabled) saved to: {dir_out}")
