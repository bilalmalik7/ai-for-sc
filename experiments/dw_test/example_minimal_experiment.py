import json
from typing import Iterator

from saged.benchmarks.discovery_world import DWEnvAPI, GateConfig
from saged.benchmarks.discovery_world import sel_random_valid_action

from initial_experiment_runner import run_experiment

# NOTE one or multiple agents simple example run / test an  in the environment:
# define a function selection function/wrapper and use it in run_experiment or run_parallel_agents:
# action selection function :
# callable: takes in (agentIdx, observations, feedback, + any additional kwargs needed)
# returns: dict with action name and arguments as keys, example:
# {
#     "action": "TELEPORT_TO_LOCATION",
#     "arg1": "Kitchen"
# }


# region define agent
# -----------------------------------------------------------------------
# simplest example - agent selects randomly from all available and valid actions in the environment
# -----------------------------------------------------------------------
# NOTE agent is defined arbitrary, here as random selection from valid actions
def random_constrained_agent(
    agentIdx: int,
    observation: dict,
    feedback: dict,
    possible_actions_desc: dict,
    tp_locations: dict,
) -> dict:
    selected_action = sel_random_valid_action(observation, possible_actions_desc, tp_locations)
    print(f"Selected random valid action: {selected_action}")
    return selected_action


# test/run the agent in the environment with run_experiment
# NOTE can run scenarios with multiple-agents the same way.

# region experiment
# experiment parameters
num_steps = 25
export_video = True
log_enabled = True

dir_out = "outputs/dw_test/example_minimal_experiment/tutorial_valid_random/"

# NOTE create new env api
# when no gatting config is paased, environment uses defaults of ObservationGate and ActionGate
dw_api = DWEnvAPI()
success = dw_api.load_tutorial()
# NOTE uncomment the next line for example with multiple agents
# corresponding observation to each agent will then be passed to random valid selection agent.
# success = dw_api.load_scenario(scenario="Plant Nutrients", difficulty="Normal", num_user_agents=3)
if not success:
    raise Exception("Failed to load scenario.")

# NOTE optionally, create a and set gate config to set up possible observations and actions in the environment.
# this ensures all components (agents, KG ...) have access to the EXACT same information and action space.
# load from json config:
# see in example. filter_mode = 0 -> blacklist, 1 -> whitelist
# with open("experiments/dw_test/example_gate_config.json", "r") as f:
#     gate_config = GateConfig.from_dict(json.load(f))
# or define a new one here directly
gate_config = GateConfig.from_dict(
    {
        "action_gate": {
            "filter_mode": 1,
            "filter_tags": [
                "TELEPORT_TO_LOCATION",
                "TELEPORT_TO_OBJECT",
                "MOVE_DIRECTION",
                "ROTATE_DIRECTION",
                "OPEN",
                "PICKUP",
                "TALK",
                "CHOOSE_DIALOG_OPTION",
                "PUT",
                "ACTIVATE",
            ],
            "allow_teleport": True,
            "allow_free_movement": True,
            "allow_discovery_feed": False,
            "ignore_inventory_constraints": False,
            "ignore_location_constraints": False,
        },
        "observation_gate": {
            "filter_mode": 0,
            "filter_tags": ["discoveryFeed", "last_n_actions"],
            "include_vision": False,
            "include_errors": True,
            "include_ui": True,
            "max_distance_nearby_objects": 8,
            "max_n_last_actions": 3,
        },
    }
)
# set gate config in the environment
dw_api.set_gate_config(gate_config)

# NOTE needed additional arguments for agents go into kwargs
# random_valid agent
possible_actions_desc = dw_api.get_known_actions_desc()
teleport_locations = dw_api.get_teleport_locations()
# deterministic agent

# NOTE change agent and kwargs here to test your/different agents
sel_action_agent = random_constrained_agent
sel_action_agent_kwargs = {
    "possible_actions_desc": possible_actions_desc,
    "tp_locations": teleport_locations,
}

# run experiment with the defined agent
summary, actions_and_feedbacks = run_experiment(
    api=dw_api,
    sel_action_fn=sel_action_agent,
    sel_action_kwargs=sel_action_agent_kwargs,
    num_steps=num_steps,
    export_video=export_video,
    log_enabled=True,
    dir_nameOut=dir_out,
)

# region results
# save run summary and actions/feedback sequence
with open(f"{dir_out}/summary.json", "w") as f:
    json.dump(summary, f, indent=2)
with open(f"{dir_out}/actions_and_feedbacks.json", "w") as f:
    json.dump(actions_and_feedbacks, f, indent=2)
print(f"Experiment summary: {json.dumps(summary, indent=2)}")
print(f"Experiment logs and video (if enabled) saved to: {dir_out}")


# region 2nd example
# -----------------------------------------------------------------------
# example for test/debug runs from a predetermined sequence of actions (human replay or custom defined)
# -----------------------------------------------------------------------
# deterministic sequence of actions
# generates actions from the list and repeats if asked for more.
def generate_action_from_sequence(action_sequence: list[dict]) -> Iterator[dict]:
    while True:
        for idx, action in enumerate(action_sequence):
            print(f"Selected action {idx} from sequence {action}")
            yield action


def deterministic_agent(agentIdx, observation, feedback, action_generator) -> dict:
    return next(action_generator)


custom_action_seq = [
    {
        "action": "OPEN",
        "arg1": 22284,
    },
    {
        "action": "TELEPORT_TO_OBJECT",
        "arg1": 28438,
    },
    # {"action": "MOVE_DIRECTION", "arg1": "north"},
    # {"action": "TELEPORT_TO_LOCATION", "arg1": "Near Elder"},
    # {"action": "ROTATE_DIRECTION", "arg1": "west"},
    # {"action": "TALK", "arg1": 28438},
    # {"action": "CHOOSE_DIALOG_OPTION", "arg1": 1},
    # {"action": "CHOOSE_DIALOG_OPTION", "arg1": 1},
    # {"action": "TELEPORT_TO_LOCATION", "arg1": "Kitchen"},
]

# costum sequence of a human-user run replayed as agent though the api
action_seq_file_path = "logs/tutorial_solved_action_seq.json"
with open(action_seq_file_path, "r") as f:
    custom_action_seq = json.load(f)

# or get action sequence directly from raw log files
# path to log file or log files directory
# log_path = "paths/to/log.json/or/logsdir"
# _, custom_action_seq, _ = replay_log(
#     source_log_path=log_path,
#     source_type="user",
#     log_enabled=False,
# )

# test/run the agent in the environment with run_experiment

# experiment parameters
num_steps = len(custom_action_seq) + 1
export_video = True
log_enabled = True

dir_out = "outputs/dw_test/example_minimal_experiment/tutorial_cotum_seq/"

# env
dw_api = DWEnvAPI()
success = dw_api.load_tutorial()
# success = dw_api.load_scenario(scenario="Plant Nutrients", difficulty="Normal", num_user_agents=3)
if not success:
    raise Exception("Failed to load scenario.")

# set gate config
dw_api.set_gate_config(gate_config)

# deterministic agent
action_generator = generate_action_from_sequence(custom_action_seq)

sel_action_agent = deterministic_agent
sel_action_agent_kwargs = {"action_generator": action_generator}

# run experiment with the defined agent
summary, actions_and_feedbacks = run_experiment(
    api=dw_api,
    sel_action_fn=sel_action_agent,
    sel_action_kwargs=sel_action_agent_kwargs,
    num_steps=num_steps,
    export_video=export_video,
    log_enabled=True,
    dir_nameOut=dir_out,
)
# save run summary and actions/feedback sequence
with open(f"{dir_out}/summary.json", "w") as f:
    json.dump(summary, f, indent=2)
with open(f"{dir_out}/actions_and_feedbacks.json", "w") as f:
    json.dump(actions_and_feedbacks, f, indent=2)
print(f"Experiment summary: {json.dumps(summary, indent=2)}")
print(f"Experiment logs and video (if enabled) saved to: {dir_out}")

# region dev example
# -----------------------------------------------------------------------
# exmple three, do some predetermined stuff and then switch agent
# -----------------------------------------------------------------------

our_action_list = [
    {
        "action": "OPEN",
        "arg1": 22284,
    },
    {
        "action": "TELEPORT_TO_OBJECT",
        "arg1": 28438,
    },
    {"action": "MOVE_DIRECTION", "arg1": "north"},
]

# with open("./experiments/dw_test/actions_replay.json", "r") as f:
#     our_action_list = json.load(f)

counter = -1


def agent_switch_after_sequence(
    agentIdx, observation, feedback, pre_determ_list, switch_agent, switch_agent_kwargs
):
    global counter
    counter += 1
    if counter < len(pre_determ_list):
        return pre_determ_list[counter]
    else:
        return switch_agent(agentIdx, observation, feedback, **switch_agent_kwargs)


num_step_switch_agent = 3
num_step_from_list = len(our_action_list)
num_step_from_list = 0
num_steps = num_step_from_list + num_step_switch_agent

export_video = True
log_enabled = True
dir_out = "outputs/dw_test/example_minimal_experiment/tutorial_cotum_seq_then_agent/"

# env
dw_api = DWEnvAPI()
success = dw_api.load_tutorial()
# success = dw_api.load_scenario(scenario="Plant Nutrients", difficulty="Normal", num_user_agents=3)
if not success:
    raise Exception("Failed to load scenario.")

# with open("experiments/dw_test/example_gate_config.json", "r") as f:
#     gate_config = GateConfig.from_dict(json.load(f))
# set gate config
dw_api.set_gate_config(gate_config)

possible_actions_desc = dw_api.get_known_actions_desc()
teleport_locations = dw_api.get_teleport_locations()

sel_action_agent_kwargs = {
    "pre_determ_list": our_action_list[:num_step_from_list],
    "switch_agent": random_constrained_agent,
    "switch_agent_kwargs": {
        "possible_actions_desc": possible_actions_desc,
        "tp_locations": teleport_locations,
    },
}

# run experiment with the defined agent
summary, actions_and_feedbacks = run_experiment(
    api=dw_api,
    sel_action_fn=agent_switch_after_sequence,
    sel_action_kwargs=sel_action_agent_kwargs,
    num_steps=num_steps,
    export_video=export_video,
    log_enabled=log_enabled,
    dir_nameOut=dir_out,
)

with open(f"{dir_out}/summary.json", "w") as f:
    json.dump(summary, f, indent=2)
with open(f"{dir_out}/actions_and_feedbacks.json", "w") as f:
    json.dump(actions_and_feedbacks, f, indent=2)
print(f"Experiment summary: {json.dumps(summary, indent=2)}")
print(f"Experiment logs and video (if enabled) saved to: {dir_out}")
