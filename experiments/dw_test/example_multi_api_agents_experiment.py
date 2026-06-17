import json
import random

from saged.benchmarks.discovery_world import DWEnvAPI, GateConfig
from saged.benchmarks.discovery_world import sel_random_valid_action
from saged.benchmarks.discovery_world.utils import get_all_nearby_objects

from initial_experiment_runner import run_experiment

# -----------------------------------------------------------------------
# NOTE example test/run for single/multiple (decision)-agent with multiple api-agents
# cooperative run with naive shared memory between agents
# each perforing different strategy based on its current observations and the shared memory state.
# -----------------------------------------------------------------------
# one api-agent teleports around and adds observed closed doors to memory
# another agent opens accessible doors and teleports to found closed doors by other agents
# other agents follow the opener agent each few steps, also open doors

naive_memory = {
    "seen_objects": {},  # uuid -> obj dict
    "visited_tp_locations": set(),
    "found_closed_doors": {},
    "visited_doors": {},
    "opened_doors": {},
    "followed_agent": None,
    "folower_step": 0,
}


def closed_doors_from_objects(objects):
    closed_doors = []
    unique_objects_uuid = set()
    for obj in objects:
        if obj["uuid"] not in unique_objects_uuid:
            if obj["name"].lower() == "door".lower() and obj["description"] == "closed door":
                closed_doors.append(obj)
            unique_objects_uuid.add(obj["uuid"])
    return closed_doors


# region define agent


def collective_agent(
    agentIdx,
    observation,
    feedback,
    possible_actions_desc,
    teleport_locations,
    memory,
    follow_each=5,
):
    # all agents update memory with found closed doors and seen objects
    ui = observation["ui"]
    current_step = ui["world_steps"]

    inv_objects = ui.get("inventoryObjects", [])
    accessible_objects = ui.get("accessibleEnvironmentObjects", [])
    nearby_objects = get_all_nearby_objects(observation)
    all_observed_objects = inv_objects + accessible_objects + nearby_objects

    memory["seen_objects"].update({obj["uuid"]: obj for obj in all_observed_objects})
    closed_door_opjects = closed_doors_from_objects(all_observed_objects)
    memory["found_closed_doors"].update({obj["uuid"]: obj for obj in closed_door_opjects})

    # agent teleports to unvisited locations or to seen objects
    if agentIdx == 0:
        # teleport to random unvited location
        unvisited_tp_locations = set(teleport_locations.keys()) - memory["visited_tp_locations"]
        if unvisited_tp_locations:
            chosen_location = random.choice(list(unvisited_tp_locations))
            memory["visited_tp_locations"].add(chosen_location)
            action = {
                "action": "TELEPORT_TO_LOCATION",
                "arg1": chosen_location,
            }
        # teleport to random seen object
        else:
            action = {
                "action": "TELEPORT_TO_OBJECT",
                "arg1": random.choice(list(memory["seen_objects"].keys())),
            }
    # agent opens closed door if any accessible
    # or teleports to random found closed doors
    # or random walk in not blocked directions
    elif agentIdx == 1:
        # set followed agent as the obj dict of this agent
        if memory["followed_agent"] is None:
            memory["followed_agent"] = {"uuid": ui["agent_uuid"]}

        # open first closed door accessible
        closed_doors = closed_doors_from_objects(accessible_objects)
        if closed_doors:
            door_uuid = closed_doors[0]["uuid"]
            memory["opened_doors"][door_uuid] = closed_doors[0]
            action = {
                "action": "OPEN",
                "arg1": door_uuid,
            }
        # teleport to closed doors
        else:
            unvisited_doors_uuids = set(memory["found_closed_doors"].keys()) - set(
                memory["opened_doors"].keys()
            )
            unvisited_doors = {
                uuid: memory["found_closed_doors"][uuid] for uuid in unvisited_doors_uuids
            }

            if unvisited_doors:
                door_uuid = random.choice(list(unvisited_doors.keys()))
                memory["visited_doors"][door_uuid] = unvisited_doors[door_uuid]
                action = {
                    "action": "TELEPORT_TO_OBJECT",
                    "arg1": door_uuid,
                }
            # random walk
            else:
                action = {
                    "action": "MOVE_DIRECTION",
                    "arg1": random.choice(ui["agentLocation"]["directions_you_can_move"]),
                }
    # other agents follow the opener agent each few steps
    # open dooors if any closed ones are accessible
    # otherwise random valid action
    else:
        memory["folower_step"] += 1
        closed_doors = closed_doors_from_objects(accessible_objects)

        if memory["folower_step"] % follow_each == 0 and memory["followed_agent"]:
            action = {
                "action": "TELEPORT_TO_OBJECT",
                "arg1": memory["followed_agent"]["uuid"],
            }
        elif closed_doors:
            door_uuid = closed_doors[0]
            memory["opened_doors"][door_uuid] = memory["seen_objects"][door_uuid]
            action = {
                "action": "OPEN",
                "arg1": door_uuid,
            }
        else:
            action = sel_random_valid_action(observation, possible_actions_desc, teleport_locations)

    print(f"### step {current_step} - agent {agentIdx} - selected action:\n{action}")
    return action


# region experiment
# load example gate config
with open("experiments/dw_test/example_gate_config.json", "r") as f:
    gate_config = GateConfig.from_dict(json.load(f))

# run experiment
num_steps = 100
num_agents = 3
dir_out = "outputs/dw_test/example_minimal_experiment/coop_multi_api_agent_scenario/"

# uses same config as above
dw_api = DWEnvAPI(gate_config)
success = dw_api.load_scenario(
    scenario="Space Sick", difficulty="Normal", num_user_agents=num_agents
)
if not success:
    raise Exception("Failed to load scenario.")

# get number of created agents as the requested number might exceed the environment limits.
num_api_agents_created = len(dw_api.get_api_agents_ids())
if num_agents != num_api_agents_created:
    print(
        f"Requested num_api_agents: {num_agents}, created num_api_agents: {num_api_agents_created}"
    )

# get the new env possible action and teleport location
possible_actions_desc = dw_api.get_known_actions_desc()
teleport_locations = dw_api.get_teleport_locations()

sel_action_agent = collective_agent
# pass kwargs needed
sel_action_agent_kwargs = {
    "possible_actions_desc": possible_actions_desc,
    "teleport_locations": teleport_locations,
    "memory": naive_memory,
    "follow_each": 5,
}
# run experiment with the defined agent
summary, actions_and_feedbacks = run_experiment(
    api=dw_api,
    sel_action_fn=collective_agent,
    sel_action_kwargs=sel_action_agent_kwargs,
    num_steps=num_steps,
    export_video=True,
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

# prepare memory for serialization (convert sets/dicts to lists, add summary)
naive_memory_to_save = {
    "seen_objects": list(naive_memory["seen_objects"].values()),
    "visited_tp_locations": list(naive_memory["visited_tp_locations"]),
    "found_closed_doors": list(naive_memory["found_closed_doors"].values()),
    "visited_doors": list(naive_memory["visited_doors"].values()),
    "opened_doors": list(naive_memory["opened_doors"].values()),
    "followed_agent": naive_memory["followed_agent"],
    "folower_step": naive_memory["folower_step"],
    "summary": {
        "num_seen_objects": len(naive_memory["seen_objects"]),
        "num_visited_tp_locations": len(naive_memory["visited_tp_locations"]),
        "num_found_closed_doors": len(naive_memory["found_closed_doors"]),
        "num_visited_doors": len(naive_memory["visited_doors"]),
        "num_opened_doors": len(naive_memory["opened_doors"]),
    },
}

# save memory content
with open(f"{dir_out}/naive_memory.json", "w") as f:
    json.dump(naive_memory_to_save, f, indent=2)

print("naive memory content with full objects:")
print(f"seen objects:\n{naive_memory['seen_objects']}")
print(f"visited tp locations:\n{naive_memory_to_save['visited_tp_locations']}")
print(f"found closed doors:\n{naive_memory_to_save['found_closed_doors']}")
print(f"visited doors:\n{naive_memory_to_save['visited_doors']}")
print(f"opened doors:\n{naive_memory_to_save['opened_doors']}")
print(f"followed_agennt:\n{naive_memory_to_save['followed_agent']}")
print(f"summary:\n{naive_memory_to_save['summary']}")
