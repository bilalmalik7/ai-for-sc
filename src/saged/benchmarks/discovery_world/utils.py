from copy import deepcopy
import random
from typing import Any
import json
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def get_valid_actions(
    observation: dict, possible_actions_disc: dict, teleport_locations: dict
) -> tuple[list[dict], dict]:
    """
    Get all valid actions and their possible argument values for the given agent.
    Args:
        observation: Current observation dict for the agent
        possible_actions_disc: Dict of possible actions and their argument descriptions from the environment
        teleport_locations: Dict of teleport location names and their corresponding coordinates
    Returns:
        List of dicts, each with keys 'action', 'args', and 'desc' for a valid action.
        dict of specific args to info about them.
    """

    teleport_locations_names = list(teleport_locations.keys())

    is_agent_in_dialog = observation["ui"].get("dialog_box", {}).get("is_in_dialog", False)

    valid_actions: list[dict] = []
    args_info = {}
    # example action
    possible_args_values_example: dict[str, list] = {
        "argi": ["possible_argi", "..."],
        "argj": ["possible_argj", "..."],
    }
    action: dict[str, Any] = {
        "action": "action_name",
        "args": possible_args_values_example,
        "desc": "description of the action and its args",
    }

    # dialog state
    if is_agent_in_dialog and "CHOOSE_DIALOG_OPTION" in possible_actions_disc:
        dialog = observation["ui"]["dialog_box"]
        possibleOptions = list(dialog["dialogOptions"].keys())

        action_name = "CHOOSE_DIALOG_OPTION"
        # action_args = "chosen_dialog_option_int"
        # action_desc = ""
        dialog_option_ints = []
        for opt in possibleOptions:
            try:
                dialog_option_ints.append(int(opt))
            except Exception:
                # fallback: 1_based index
                dialog_option_ints.append(possibleOptions.index(opt) + 1)

        action = {
            "action": action_name,
            # "args": {"chosen_dialog_option_int": dialog_option_ints},
            "args": {"arg1": dialog_option_ints},
            "desc": "Choose a dialog option from the dialog box.",
        }
        valid_actions.append(action)

        args_info = dialog["dialogOptions"].copy()

    # noraml / non-dialog state
    else:
        # NOTE
        # CHOOSE_DIALOG_OPTION is not a recognized actiontype by DW
        # so execulding it does nothing now but it doesn't hurt either as reminder
        # take out CHOOSE_DIALOG_OPTION if it exists in possible actions
        possible_actions_disc_no_dialog = deepcopy(possible_actions_disc)
        possible_actions_disc_no_dialog.pop("CHOOSE_DIALOG_OPTION", None)

        inv_objects = observation["ui"].get("inventoryObjects", [])
        accessible_env_objects = observation["ui"].get("accessibleEnvironmentObjects", [])
        all_accessible_objects = inv_objects + accessible_env_objects

        inv_objects_uuids = [obj["uuid"] for obj in inv_objects]
        accessible_env_objects_uuids = [obj["uuid"] for obj in accessible_env_objects]
        all_acceess_object_uuids = list(set(inv_objects_uuids + accessible_env_objects_uuids))

        # valid actions with their possible argument values
        for action_name, action_info in possible_actions_disc_no_dialog.items():
            args = action_info.get("args", [])
            possible_arg_values: dict[str, list] = {}
            action_desc = action_info.get("desc", "")

            # Default: every arg can take any accessible object UUID
            for arg in args:
                possible_arg_values[arg] = all_acceess_object_uuids

            # Override for special-case actions
            if action_name in ["MOVE_DIRECTION", "ROTATE_DIRECTION"]:
                directions = ["north", "east", "south", "west"]
                possible_arg_values["arg1"] = directions
                args_info = {arg: "a direction" for arg in possible_arg_values["arg1"]}
            elif action_name == "TELEPORT_TO_LOCATION":
                possible_arg_values["arg1"] = teleport_locations_names
                args_info = {arg: "a teleport location name" for arg in possible_arg_values["arg1"]}
            elif action_name == "TELEPORT_TO_OBJECT":
                all_known_object = get_all_known_objects(observation)
                possible_arg_values["arg1"] = [obj["uuid"] for obj in all_known_object]
                args_info = {obj["uuid"]: obj for obj in all_known_object}
            elif action_name == "DISCOVERY_FEED_GET_POST_BY_ID":
                feed = observation["ui"].get("discoveryFeed", {})
                feed_posts = feed.get("posts", [])
                # post_ids = list(range(1, len(feed_posts) + 1))
                post_ids = [p["postID"] for p in feed_posts]
                possible_arg_values["arg1"] = post_ids
                args_info = {arg: "post id" for arg in possible_arg_values["arg1"]}
            elif action_name in ["DROP"]:
                # possible_arg_values["arg1"] = all_acceess_object_uuids
                possible_arg_values["arg1"] = inv_objects_uuids
                args_info = {obj["uuid"]: obj for obj in inv_objects}
            elif action_name in ["PUT"]:
                # possible_arg_values["arg1"] = all_acceess_object_uuids
                possible_arg_values["arg1"] = inv_objects_uuids
                possible_arg_values["arg2"] = all_acceess_object_uuids
                args_info = {obj["uuid"]: obj for obj in all_accessible_objects}
            # include action: either no args or args with possible values
            if len(args) == 0 or all(len(vals) > 0 for vals in possible_arg_values.values()):
                action = {
                    "action": action_name,
                    "args": possible_arg_values,
                    "desc": action_desc,
                }

                valid_actions.append(action)

    if len(valid_actions) == 0:
        logger.info("No valid actions found for the observation and possible actions.")

    return valid_actions, args_info


def sel_random_valid_action(
    observation: dict, possible_actions_desc: dict, teleport_locations: dict
):
    """Select an action for the given agent index using a random policy.
    Args:
        observation: Current observation dict for the agent
        possible_actions_desc: Dict of possible actions and their argument descriptions from the environment
        teleport_locations: Dict of teleport location names and their corresponding coordinates
    Returns:
        Dict with keys 'action' and arg names for the selected action, example:
        {
            "action": "TELEPORT_TO_LOCATION",
            "arg1": "Kitchen"
        }
    """

    valid_actions, _ = get_valid_actions(observation, possible_actions_desc, teleport_locations)

    r = random.Random()
    sel_action = r.choice(valid_actions)

    sel_action_name = sel_action["action"]
    sel_action_args = sel_action.get("args", {})
    actionJSONOut: dict[str, Any] = {"action": sel_action_name}
    for arg, possible_values in sel_action_args.items():
        if possible_values:
            actionJSONOut[arg] = r.choice(possible_values)

    logger.debug("Random action: " + json.dumps(actionJSONOut))

    return actionJSONOut


def get_all_known_objects(observation: dict) -> list[dict]:
    all_known_objects = []
    inv_objects = observation["ui"].get("inventoryObjects", [])
    accessible_env_objects = observation["ui"].get("accessibleEnvironmentObjects", [])
    nearby_objects_info = get_all_nearby_objects(observation)

    all_known_objects.extend(inv_objects)
    all_known_objects.extend(accessible_env_objects)
    all_known_objects.extend(nearby_objects_info)

    # remove duplicates by uuid
    unique_objects_uuid = set()
    unique_known_objects = []
    for obj in all_known_objects:
        if obj["uuid"] not in unique_objects_uuid:
            unique_known_objects.append(obj)
            unique_objects_uuid.add(obj["uuid"])

    return unique_known_objects


# get a list of all nearby objects in the observation
def get_all_nearby_objects(observation: dict) -> list[dict]:
    nearby_objects = []
    nearby_objects_info = observation["ui"].get("nearbyObjects", {}).get("objects", {})
    unique_objects_uuid = set()
    for direction, objects in nearby_objects_info.items():
        for obj in objects:
            if obj["uuid"] not in unique_objects_uuid:
                nearby_objects.append(obj)
                unique_objects_uuid.add(obj["uuid"])

    return nearby_objects


def get_visibale_object_by_uuid(uuid, observation, with_nearby=False):
    for obj in observation["ui"]["inventoryObjects"]:
        if obj["uuid"] == uuid:
            return obj
    for obj in observation["ui"]["accessibleEnvironmentObjects"]:
        if obj["uuid"] == uuid:
            return obj
    # include 'nearbyObjects'
    if with_nearby:
        for direction in observation["ui"]["nearbyObjects"]["objects"]:
            for obj in direction:
                if obj["uuid"] == uuid:
                    return obj
    # if not found return None
    return None


# from @https://github.com/allenai/discoveryworld/blob/main/agents/HypothesizerAgent.py
# A short, single-line string, of just the immediately interactable objects
def mkShortInteractableObjectList(observation):
    objStrs = []
    for obj in observation["ui"]["inventoryObjects"]:
        name = obj["name"]
        uuid = obj["uuid"]
        strOut = '{"name": "' + name + '", "uuid": ' + str(uuid) + "}"
        objStrs.append(strOut)

    for obj in observation["ui"]["accessibleEnvironmentObjects"]:
        name = obj["name"]
        uuid = obj["uuid"]
        strOut = '{"name": "' + name + '", "uuid": ' + str(uuid) + "}"
        objStrs.append(strOut)

    jsonOut = "[" + ", ".join(objStrs) + "]"
    return jsonOut
