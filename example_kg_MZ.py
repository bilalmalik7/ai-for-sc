import os
import json
import sys

from typing import Optional
from saged.knowledge_graph.graph_store import Neo4jGraphStore

from saged.knowledge_graph.schemas.schema_demo import *
from dotenv import load_dotenv

from saged.benchmarks.discovery_world import DWEnvAPI, GateConfig
from saged.benchmarks.discovery_world.utils import get_all_nearby_objects, get_all_known_objects

env_config = GateConfig.from_dict(
    {
        "observation_gate": {
            "filter_mode": 1,
            "filter_tags": [
                "world_steps",
                "agentLocation",
                "agent_uuid",
                "agent_api_idx",
                "inventoryObjects",
                "accessibleEnvironmentObjects",
                "nearbyObjects",
                "nearbyAgents",
            ],
            "include_vision": False,
            "include_errors": False,
            "include_ui": True,
            "max_distance_nearby_objects": 2,
            "max_n_last_actions": 1,
        },
    }
)
dw_api = DWEnvAPI()
# NOTE don't use config to include everything
# dw_api.set_gate_config(env_config)
success = dw_api.load_tutorial()
if not success:
    raise RuntimeError("Failed to load scenario into Discovery World environment.")
print("dw scenario loaded successfully")
print("api instante:", dw_api._api)
# dict of {<tp_location_name>: {gridX: int, gridY: int}, ...}
if dw_api._api is None:
    raise RuntimeError("DW API not initialized properly.")

tp_locations = dw_api.get_teleport_locations()

observations = []
feedbacks = []
valid_actions_list = []
# predetermined sequence of actions for testing
actions = [
    {"action": "TELEPORT_TO_LOCATION", "arg1": "Kitchen"},
    # {"action": "TELEPORT_TO_LOCATION", "arg1": "Near Elder"},
    {"action": "TELEPORT_TO_OBJECT", "arg1": 20560},  # fridge
    {"action": "ROTATE_DIRECTION", "arg1": "north"},
    {"action": "OPEN", "arg1": 20560},  # fridge
    # teleport to elder and talk to it
    {"action": "TELEPORT_TO_OBJECT", "arg1": 28438},  # elder
    {"action": "ROTATE_DIRECTION", "arg1": "west"},
    {"action": "TALK", "arg1": 28438},  # elder
    {"action": "CHOOSE_DIALOG_OPTION", "arg1": 1},  # choose first dialog option
    {"action": "CHOOSE_DIALOG_OPTION", "arg1": 1},
]

# initial observation
obs_0 = dw_api.get_observation_currAgent()
# add some arbitrary objects to inventory
# NOTE add some objects to inventory to test encoding
obs_0["ui"]["inventoryObjects"].extend(
    [
        {"name": "key", "uuid": 1234, "description": "not rusty key"},
        {"name": "mushroom", "uuid": 5678, "description": "red mushroom with"},
    ]
)
observations.append(obs_0)
for action in actions:

    result, _ = dw_api.get_valid_actions_currAgent()

    print("RETURNED FROM API:")

    print(result)

    print("TYPE:", type(result))

    if isinstance(result, (tuple, list)):

        print("LENGTH:", len(result))

    valid_actions = result

    fb = dw_api.perform_action_currAgent(action)

    dw_api.tick_environment()

    obs = dw_api.get_observation_currAgent()

    observations.append(obs)

    feedbacks.append(fb)

    valid_actions_list.append(valid_actions)


# encode teleport locations to kg
def encode_tp_locations_to_kg(g, tp_locations):
    for name, loc in tp_locations.items():
        g.merge_node("Location", name, {"gridX": loc["gridX"], "gridY": loc["gridY"]})


# 1. ENCODE STEP + BASIC OUTPUT INFO


def encode_step(g, ui, scenario_info=None):

    step_id = str(ui.get("world_steps", 0))

    g.merge_node("Step", step_id, {"step_id": int(step_id)})

    # scenario info (static)

    if scenario_info:
        g.merge_node("Scenario", "scenario", scenario_info)

        g.merge_relationship("Step", step_id, "IN_SCENARIO", "Scenario", "scenario")

    return step_id


# 2. ENCODE OBSERVATION




    # vision

def encode_vision(g, step_id, observation):
    #Encode vision data for a step.
    
    vision = observation.get("vision", {})

    if not vision:
        return

    vision_id = f"vision_{step_id}"

    g.merge_node(
            "Vision",
            vision_id,
            {
                # Recommended:
                "frame_id": vision.get("frame_id"),  # if available
                "path": vision.get("path"),          # if you save frames externally

                # Optional fallback (NOT recommended long-term)
                # "base64_no_grid": vision.get("base64_no_grid"),
                # "base64_with_grid": vision.get("base64_with_grid"),
            },
        )

    g.merge_relationship(
            "Vision",
            vision_id,
            "AT_STEP",
            "Step",
            step_id,
        )

        # UI

    ui = observation.get("ui", {})

    encode_ui(g, ui)


# 3. ENCODE UI

def encode_ui(g, ui):

    # agent

    # NOTE name the agent differently ( for example self or f"agent_{agent_uuid"})#done!
    agent_uuid = str(ui.get("agent_uuid", "agent_1"))

    g.merge_node(
        "Agent",
        agent_uuid,
        {
            "label": f"agent_{agent_uuid}",
        },
    )
    encode_nearby_agents(g, ui)
    # location

    # NOTE need good id name to differnetiate different locations.#done

def encode_agent_location(g, ui, agent_uuid):
    loc = ui.get("agentLocation", {})
    step = ui.get("world_steps", -1)

    x = loc.get("x")
    y = loc.get("y")

    # LocationState ID: unique per agent + time + position
    loc_id = f"locstate_{agent_uuid}_step{step}_x{x}_y{y}"

    # Create LocationState node
    g.merge_node(
        "LocationState",
        loc_id,
        {
            "x": x,
            "y": y,
            "faceDirection": loc.get("faceDirection"),
            "can_move": loc.get("directions_you_can_move", []),
            "blocked": loc.get("directions_blocked", []),
            "step": step,
        },
    )

    # Agent → LocationState (temporal state)
    g.merge_relationship(
        "Agent",
        agent_uuid,
        "AT_LOCATION",
        "LocationState",
        loc_id,
    )

    # LocationState → Step (temporal grounding)
    g.merge_relationship(
        "LocationState",
        loc_id,
        "AT_STEP",
        "Step",
        str(step),
    )

    # inventory

    for obj in ui.get("inventoryObjects", []):
        obj_id = str(obj["uuid"])

        g.merge_node("Object", obj_id, obj)

        g.merge_relationship("Agent", agent_uuid, "HAS", "Object", obj_id)

    # accessible objects

    for obj in ui.get("accessibleEnvironmentObjects", []):
        obj_id = str(obj["uuid"])

        g.merge_node("Object", obj_id, obj)

        g.merge_relationship("Agent", agent_uuid, "CAN_ACCESS", "Object", obj_id)

    # nearby objects

    nearby = ui.get("nearbyObjects", {}).get("objects", {})

    for direction, objs in nearby.items():
        for obj in objs:
            obj_id = str(obj["uuid"])

            g.merge_node("Object", obj_id, obj)

            g.merge_relationship(
                "Agent",
                agent_uuid,
                "NEAR",
                "Object",
                obj_id,
                {"direction": direction, "distance": obj.get("distance")},
            )

    # dialog

    # NOTE good addition
    # better dialog id , this is not unique enough

    dialog = ui.get("dialog_box", {})

    dialog_id = f"dialog_{agent_uuid}"

    g.merge_node(
        "Dialog",
        dialog_id,
        {"is_in_dialog": dialog.get("is_in_dialog", False), "text": dialog.get("dialogIn")},
    )

    g.merge_relationship("Agent", agent_uuid, "IN_DIALOG", "Dialog", dialog_id)

    for idx, text in dialog.get("dialogOptions", {}).items():
        opt_id = f"{dialog_id}_opt_{idx}"

        g.merge_node("DialogOption", opt_id, {"text": text})

        g.merge_relationship("Dialog", dialog_id, "HAS_OPTION", "DialogOption", opt_id)

    # last actions
   

    for act in ui.get("Last_n_actions", []):
        act_id = f"{act.get('step')}_{act.get('action')}"

        g.merge_node(
            "ActionHistory",
            act_id,
            {
                "action": act.get("action"),
                "step": act.get("step"),
                "success": act.get("success"),
                "message": act.get("message"),
            },
        )

        g.merge_relationship("Agent", agent_uuid, "DID", "ActionHistory", act_id)


# 4. ENCODE FEEDBACK


def encode_feedback(g, step_id, feedback):

    fb_id = f"{step_id}_feedback"

    g.merge_node(
        "Feedback",
        fb_id,
        {
            "success": feedback.get("success"),
            "allowed": feedback.get("allowed"),
            "message": feedback.get("feedbackMessage"),
            "errors": json.dumps(feedback.get("errors", [])),
        },
    )

    g.merge_relationship("Step", step_id, "HAS_FEEDBACK", "Feedback", fb_id)


# 5. ENCODE SCORING


def encode_scoring(g, step_id, scoring):

    # NOTE no need for step id for task for now#Done
    for task in scoring:
        task_id = f"{task['taskName']}"

        g.merge_node(
           "Task",
           task_id,
           {
               "name": task.get("taskName"),
               "score": task.get("score"),
               "maxScore": task.get("maxScore"),
               "completed": task.get("completed"),
           },
        )

        g.merge_relationship("Step", step_id, "HAS_TASK", "Task", task_id)


#  MAIN FUNCTION


def encode_environment_step(g, observation, feedback, scenario_info=None):

    ui = observation.get("ui", {})
    scoring = ui.get("taskProgress")
    step_id = encode_step(g, ui, scenario_info)

    # encode_observation(g, step_id, observation)
    encode_scoring(g, step_id, scoring)

    encode_ui(g, ui)
# DEFINE ALL ACTION TYPES


def encode_action_types(g, dw_api: DWEnvAPI | None = None):
    # possible_actions = [
    #     "PICKUP",
    #     "DROP",
    #     "PUT",
    #     "OPEN",
    #     "CLOSE",
    #     "ACTIVATE",
    #     "DEACTIVATE",
    #     "TALK",
    #     "EAT",
    #     "READ",
    #     "USE",
    #     "MOVE_DIRECTION",
    #     "ROTATE_DIRECTION",
    #     "TELEPORT_TO_LOCATION",
    #     "TELEPORT_TO_OBJECT",
    #     "DISCOVERY_FEED_GET_UPDATES",
    #     "DISCOVERY_FEED_GET_POST_BY_ID",
    #     "CHOOSE_DIALOG_OPTION",
    # ]
    # for action in POSSIBLE_ACTIONS:
    #     g.merge_node("ActionType", action, {"name": action})

    if dw_api is not None:
        possible_actions = dw_api.get_known_actions_desc()
    else:
        tmp_api = DWEnvAPI()
        possible_actions = tmp_api.get_known_actions_desc()

    for action, props in possible_actions.items():
        g.merge_node("ActionType", action, props)


# ENCODE VALID ACTIONS (PER STEP)


def encode_valid_actions(g, step_id, valid_actions):
    for va in valid_actions:
        action_name = va["action"]
        valid_id = f"{step_id}_{action_name}"

        # Create ValidAction node
        g.merge_node("ValidAction", valid_id, {"name": action_name})

        # Link Step → ValidAction
        g.merge_relationship("Step", str(step_id), "HAS_VALID_ACTION", "ValidAction", valid_id)

        # Link ValidAction → ActionType
        g.merge_relationship("ValidAction", valid_id, "INSTANCE_OF", "ActionType", action_name)

        # Encode arguments
        for arg_name, values in va.get("args", {}).items():
            arg_id = f"{valid_id}_{arg_name}"

            g.merge_node("Argument", arg_id, {"name": arg_name})

            g.merge_relationship("ValidAction", valid_id, "HAS_ARGUMENT", "Argument", arg_id)

            for val in values:
                val_str = str(val)  # convert to string

                # OBJECT (numbers)

                if isinstance(val, int):
                    g.merge_node("Object", val_str, {"name": f"object_{val_str}"})

                    g.merge_relationship("Argument", arg_id, "HAS_VALUE", "Object", val_str)

                # STRING (direction or location)

                else:
                    g.merge_node("Concept", val_str, {"type": "direction_or_location"})

                    g.merge_relationship("Argument", arg_id, "HAS_VALUE", "Concept", val_str)


#  ENCODE EXECUTED ACTION


def encode_executed_action(g, step_id, agent_uuid, action_input):
    action_id = f"{step_id}_action"

    action_name = action_input.get("action")
    arg1 = action_input.get("arg1")
    arg2 = action_input.get("arg2")

    # Create Action node
    g.merge_node(
        "Action",
        action_id,
        {
            "name": action_name,
        },
    )

    # Agent → Action
    g.merge_relationship(
        "Agent",
        str(agent_uuid),
        "PERFORMED",
        "Action",
        action_id,
    )

    # Action → ActionType
    g.merge_relationship(
        "Action",
        action_id,
        "INSTANCE_OF",
        "ActionType",
        action_name,
    )

    # ARG1 RELATION
    

    if arg1 is not None:

        # OBJECT UUID
        if isinstance(arg1, int):
            obj_id = str(arg1)

            # ensure object node exists
            g.merge_node(
                "Object",
                obj_id,
                {"uuid": arg1},
            )

            g.merge_relationship(
                "Action",
                action_id,
                "HAS_ARG1",
                "Object",
                obj_id,
            )

        # LOCATION / DIRECTION / CONCEPT
        else:
            concept_id = str(arg1)

            g.merge_node(
                "Concept",
                concept_id,
                {"name": concept_id},
            )

            g.merge_relationship(
                "Action",
                action_id,
                "HAS_ARG1",
                "Concept",
                concept_id,
            )
    # ARG2 RELATION

    if arg2 is not None:

        if isinstance(arg2, int):
            obj_id = str(arg2)

            g.merge_node(
                "Object",
                obj_id,
                {"uuid": arg2},
            )

            g.merge_relationship(
                "Action",
                action_id,
                "HAS_ARG2",
                "Object",
                obj_id,
            )

        else:
            concept_id = str(arg2)

            g.merge_node(
                "Concept",
                concept_id,
                {"name": concept_id},
            )

            g.merge_relationship(
                "Action",
                action_id,
                "HAS_ARG2",
                "Concept",
                concept_id,
            )

    return action_id


#  ENCODE ACTION FEEDBACK


def encode_action_feedback(g, feedback, action_id, step_id):
    fb_id = f"{action_id}_feedback"

    g.merge_node(
        "Feedback",
        fb_id,
        {
            "success": feedback.get("success"),
            "allowed": feedback.get("allowed"),
            "message": feedback.get("feedbackMessage"),
            "errors": json.dumps(feedback.get("errors", [])),
        },
    )

    g.merge_relationship("Action", action_id, "HAS_FEEDBACK", "Feedback", fb_id)
    g.merge_relationship("Feedback", fb_id, "AT_STEP", "Step", step_id)


# NOTE this could be maybe added later
def encode_valid_actions_schema(
    g: Neo4jGraphStore, valid_actions: list, object_lookup: dict, location_lookup: dict
):
    """
    valid_actions: list from API
    object_lookup: {uuid: {"name": ..., "description": ...}}
    location_lookup: {name: {gridX, gridY}}
    """

    for act in valid_actions:
        action_name = act["action"]

        # ACTION TYPE NODE

        g.merge_node("ActionType", action_name, {"description": act.get("desc", "")})

        args = act.get("args", {})

        # ARG1 (OBJECTS or LOCATIONS or DIRECTIONS)

        if "arg1" in args:
            for val in args["arg1"]:
                # CASE 1: OBJECT UUID
                if isinstance(val, int):
                    obj = object_lookup.get(str(val), {"name": f"object_{val}"})

                    g.merge_node(
                        "Object",
                        str(val),
                        {"name": obj["name"], "description": obj.get("description", "")},
                    )

                    g.merge_relationship(
                        "ActionType", action_name, "VALID_ARG1", "Object", str(val)
                    )

                # CASE 2: STRING (location or direction)
                else:
                    # location
                    if val in location_lookup:
                        g.merge_node("Location", val, location_lookup[val])

                        g.merge_relationship(
                            "ActionType", action_name, "VALID_ARG1", "Location", val
                        )

                    # direction (north, south, etc.)
                    else:
                        g.merge_node("Concept", val, {"type": "direction"})

                        g.merge_relationship(
                            "ActionType", action_name, "VALID_ARG1", "Concept", val
                        )

        # ARG2 (for USE action)

        if "arg2" in args:
            for val in args["arg2"]:
                obj = object_lookup.get(str(val), {"name": f"object_{val}"})

                g.merge_node(
                    "Object",
                    str(val),
                    {"name": obj["name"], "description": obj.get("description", "")},
                )

                g.merge_relationship("ActionType", action_name, "VALID_ARG2", "Object", str(val))

#agents
def encode_nearby_agents(g, ui):
    nearby_agents = ui.get("nearbyAgents", {}).get("list_of_agents", {})

    for agent_key, actions in nearby_agents.items():

        # FORMAT: "<agent_type> <idx> uuid <uuid>"
        parts = agent_key.split(" uuid ")

        if len(parts) == 2:
            name = parts[0]              # "<agent_type> <idx>"
            uuid = parts[1]              # real unique id
        else:
            name = agent_key
            uuid = agent_key  # fallback safety

        player_uuid = ui.get("agent_uuid")
  
        is_player = (uuid == player_uuid)

        agent_label = "player_agent" if is_player else name

        agent_type = "player_agent" if is_player else "external_agent"


        # Agent node should use UUID (IMPORTANT for graph consistency)
        g.merge_node(
            "Agent",
            uuid,
            {
                "label": name,
                "uuid": uuid,
                "type": "external_agent",
            },
        )

        # encode their recent actions
        for act in actions:
            step = act.get("step")
            action_type = act.get("actionType")
            success = act.get("success")
            message = act.get("message")

            action_event_id = f"{uuid}_step{step}_{action_type}"

            g.merge_node(
                "ActionEvent",
                action_event_id,
                {
                    "actionType": action_type,
                    "success": success,
                    "message": message,
                    "step": step,
                },
            )

            g.merge_relationship(
                "Agent",
                uuid,
                "PERFORMED",
                "ActionEvent",
                action_event_id,
            )

            g.merge_relationship(
                "ActionEvent",
                action_event_id,
                "INSTANCE_OF",
                "ActionType",
                action_type,
            )










###### NOTE encoding action function
# MAIN FUNCTION (CALL THIS EACH STEP)


def encode_actions_step(g, obs, action_input, feedback, valid_actions=None):
    ui = obs.get("ui")
    step_id = str(ui.get("world_steps", 0))
    agent_uuid = ui.get("agent_uuid", "agent_1")

    # Create Step node
    g.merge_node("Step", step_id, {"step_id": int(step_id)})

    # Encode valid actions
    if valid_actions is not None:
        encode_valid_actions(g, step_id, valid_actions)

    # Encode executed action
    action_id = encode_executed_action(g, step_id, agent_uuid, action_input)

    # Encode feedback
    encode_action_feedback(g, feedback, action_id, step_id)


def main() -> None:

    load_dotenv(dotenv_path=".env", override=True)

    uri = os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687")

    user = os.getenv("NEO4J_USER", "neo4j")

    pwd = os.getenv("NEO4J_PASSWORD", "neo4j_password")

    database = os.getenv("NEO4J_DATABASE", "neo4j")

    with Neo4jGraphStore(uri, auth=(user, pwd), database=database) as g:

        g.clear()
        
        # ensure_schema(g)
        # add tp locations
        encode_tp_locations_to_kg(g, tp_locations)
        # add action types
        encode_action_types(g)
        for idx, (obs, action, feedback, valid_actions) in enumerate(
            zip(observations, actions, feedbacks, valid_actions_list)
        ):
            encode_environment_step(g, obs, feedback, {"name": "tutorial"})
            # with valid actions
            encode_actions_step(g, obs, action, feedback, valid_actions)
            # without valid actions
            # encode_actions_step(g, obs, action, feedback, valid_actions=None)
            # encode_valid_actions_schema(...)

        print(g.summary())
        # print("Nodes:", g.get_nodes())
        # print("Rels:", g.get_relationships())
        # nodes and rel counts

    # get the relative path of the file of this script
    video_path = os.path.join(os.path.dirname(__file__), "kg_example_video_mahnaz.mp4")

    # dw_api.create_video_agentIdx(0, video_path)


if __name__ == "__main__":
    main()
