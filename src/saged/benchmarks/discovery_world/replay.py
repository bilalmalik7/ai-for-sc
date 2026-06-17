from __future__ import annotations

import datetime
import json
import random
import zipfile
import time
from copy import deepcopy
from pathlib import Path
from typing import Any, Optional, Union, TYPE_CHECKING
import re

if TYPE_CHECKING:
    from saged.knowledge_graph.graph_store import Neo4jGraphStore

from discoveryworld.ScenarioMaker import (
    SCENARIO_NAMES,
    SCENARIO_DIFFICULTY_OPTIONS,
    getInternalScenarioName,
)

from .dw_api import DWEnvAPI
from .config import ChunkLogger, GateConfig

import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# region helper

# direction helpers for deprecated MOVE_FORWARD/BACKWARD and ROTATE_CW/CCW actions
_DIRECTIONS = ["north", "east", "south", "west"]  # clockwise order
_OPPOSITE = {"north": "south", "south": "north", "east": "west", "west": "east"}
_CW = {d: _DIRECTIONS[(i + 1) % 4] for i, d in enumerate(_DIRECTIONS)}
_CCW = {d: _DIRECTIONS[(i - 1) % 4] for i, d in enumerate(_DIRECTIONS)}

# deprecated action types in api but present in human user logs
_DEPRECATED_ACTIONS = {"MOVE_FORWARD", "MOVE_BACKWARD", "ROTATE_CW", "ROTATE_CCW"}


def convert_deprecated_action(action_json: dict, facing: str) -> dict:
    """Convert deprecated relative movement/rotation actions to their absolute equivalents.

    The original keys are preserved with an ``org_`` prefix so the
    provenance is not lost.

    Args:
        action_json: Action dict (must contain ``"action"`` key).
        facing: Current agent facing direction (north/east/south/west).

    Returns:
        A new action dict with the converted action, or the original
        unchanged if no conversion is needed.
    """
    action_type = action_json.get("action", "")
    if action_type not in _DEPRECATED_ACTIONS:
        return action_json

    # preserve overriden original keys under as org_<key>
    converted = deepcopy(action_json)

    if action_type == "MOVE_FORWARD":
        converted["action"] = "MOVE_DIRECTION"
        converted["arg1"] = facing
        converted["org_action"] = action_type
        converted["org_arg1"] = action_json.get("arg1", None)
    elif action_type == "MOVE_BACKWARD":
        converted["action"] = "MOVE_DIRECTION"
        converted["arg1"] = _OPPOSITE[facing]
        converted["org_action"] = action_type
        converted["org_arg1"] = action_json.get("arg1", None)
    elif action_type == "ROTATE_CW":
        converted["action"] = "ROTATE_DIRECTION"
        converted["arg1"] = _CW[facing]
        converted["org_action"] = action_type
        converted["org_arg1"] = action_json.get("arg1", None)
    elif action_type == "ROTATE_CCW":
        converted["action"] = "ROTATE_DIRECTION"
        converted["arg1"] = _CCW[facing]
        converted["org_action"] = action_type
        converted["org_arg1"] = action_json.get("arg1", None)

    return converted


def normalize_action_arg(value: Any) -> Any:
    """Convert '{"objUUID": uuid}' or '{"uuid": uuid}' → uuid for api compatibility."""
    if isinstance(value, dict):
        if "objUUID" in value:
            return value["objUUID"]
        if "uuid" in value:
            return value["uuid"]
    return value


def build_action_json(action: dict) -> dict:
    """Convert a user-log action entry into the JSON api expects."""
    actionType = action.get("actionType") or action.get("action")

    action_json = {"action": actionType}
    for k, v in action.items():
        # normalize arg values from user log format to api format
        if re.match(r"arg\d+", k):
            action_json[k] = normalize_action_arg(v)
        if k == "chosen_dialog_option_int":
            action_json[k] = v  # NOTE can be removed later, kept now for better traceability
            action_json["arg1"] = v
            if action_json["action"] is None:
                # if no action name is given, use CHOOSE_DIALOG_OPTION for dialog options
                action_json["action"] = "CHOOSE_DIALOG_OPTION"

        # keep message key if present
        if k == "message":
            action_json[k] = v

    return action_json


def infer_scenario_and_difficulty(internal_name: str) -> Union[tuple[str, str], tuple[None, None]]:
    """Reverse-map an internal scenario name to (displayName, difficulty)."""
    for scenario_name in SCENARIO_NAMES:
        for difficulty in SCENARIO_DIFFICULTY_OPTIONS.values():
            if getInternalScenarioName(scenario_name, difficulty) == internal_name:
                return scenario_name, difficulty
    return None, None


# region replay logic
def encode_to_kg(
    kg,
    observation: dict,
    action_entry: Optional[dict],
    feedback: Optional[dict],
):
    from saged.knowledge_graph.kg_dw_interface import encode_observation_to_kg, encode_action_to_kg

    encode_observation_to_kg(kg, observation)
    if action_entry is not None:
        step = action_entry.get("step") or observation.get("ui", {}).get("world_steps", -1)
        if action_entry.get("agent_idx") is not None:
            action_entry["agent_idx"] = observation.get("ui", {}).get("agent_api_idx", -1)
        encode_action_to_kg(kg, action_entry, feedback, step_idx=step)


def replay_from_actions(
    api: DWEnvAPI,
    actions: list[dict],
    chunk_logger: Optional[ChunkLogger] = None,
    api_agent_idx: int = 0,
    kg: Optional[Neo4jGraphStore] = None,
) -> list[dict]:
    """Replay a sequence of actions in the DWAPI environment, logging each step with chunk_logger if provided.
    Args:
        api: Initialized DWEnvAPI instance with loaded scenario.
        actions: List of action dicts in DWAPI format to replay.
        chunk_logger: Optional ChunkLogger to log each step.
        api_agent_idx: Which API agent index to execute replayed actions on.
    returns:
        List of dicts containing each action and its resulting feedback.
    """

    all_actions_and_feedbacks = []
    for i, action_entry in enumerate(actions):
        t0 = time.time()
        world_step_before = api.get_step_count()
        observation = api.get_observation(agentIdx=api_agent_idx)

        # for logging
        taskScorecard = api.get_task_scorecard()
        # ensure action is in correct format
        action_json = build_action_json(action_entry)

        # NOTE humane user logs contain some deprecated relative movement/rotation actions.
        # convert to equivalents:
        # MOVE_FORWARD/BACKWARD → MOVE_DIRECTION, ROTATE_CW/CCW → ROTATE_DIRECTION
        # agent's current facing direction is needed to resolve the absolute direction.
        if action_json["action"] in _DEPRECATED_ACTIONS:
            facing = observation["ui"]["agentLocation"]["faceDirection"]
            action_json = convert_deprecated_action(action_json, facing)

        # NOTE the human user log uses TALK with arg2 for explicit dialog text
        # {"action": "TALK", "arg1": "uuid" "arg2": "dialog text"}
        # while the agent api expect a dialog option index when in a dialog and not a TALK action
        # {"chosen_dialog_option_int": int} - original api and api wrapper
        # or {"action": "CHOOSE_DIALOG_OPTION", "chosen_dialog_option_int": int} - wrapper
        # or {"action": "CHOOSE_DIALOG_OPTION", "arg1": int} - wrapper (arg1 for dialog option index)
        # check if agent is in dialogue - wrapper
        if (
            observation["ui"]["dialog_box"]["is_in_dialog"]
            and action_json.get("action") == "TALK"
            and "arg2" in action_json
        ):
            # choose dialog option that matches the one choosen in the log
            dialog_options: dict = observation["ui"]["dialog_box"]["dialogOptions"]
            # get the index of the dialog option that matches the text in arg2 of the log action
            chosen_option_idx = None
            for key, option in dialog_options.items():
                if option == action_json["arg2"]:
                    chosen_option_idx = int(key)
                    break
            if chosen_option_idx is not None:
                action_json = {"action": "CHOOSE_DIALOG_OPTION", "arg1": chosen_option_idx}
            else:
                Warning(
                    f"Warning: Could not find dialog option matching '{action_json['arg2']}' in options: {[opt['optionText'] for opt in dialog_options]}. Action may fail."
                )

        logger.debug(f"[{i + 1}/{len(actions)}] world_step={world_step_before}")
        logger.debug(f"-- replay-action={action_entry}\n-- api-action={action_json}")

        feedback = api.perform_action(agentIdx=api_agent_idx, action_kwargs=action_json)

        # NOTE encode to kg
        if kg is not None:
            encode_to_kg(kg, observation, action_json, feedback)

        dt_action = time.time() - t0

        api.tick_environment()
        world_step_after = api.get_step_count()

        # store action and feedback
        action_and_feedback = action_json.copy()
        # update feedback with action to have them together with priority on action keys
        action_and_feedback["feedback"] = feedback
        all_actions_and_feedbacks.append(action_and_feedback)

        # log step
        if chunk_logger is not None:
            step_entry = {
                "loopStep": i,
                "agentIdx": api_agent_idx,
                "worldStepBefore": world_step_before,
                "timeUnix": time.time(),
                "observation": observation,
                "taskScorecard": taskScorecard,
                "action": action_json,
                "feedback": feedback,
                "worldStepaAfter": world_step_after,
                "dtStepSec": dt_action,
                # Source log metadata
                "sourceLoggedStep": action_entry.get("step", None),
                "sourceLoggedSuccess": action_entry.get("success", None),
                "sourceLoggedMessage": action_entry.get("message", None),
            }
            chunk_logger.add_entry(step_entry)

    # get last opservation to render the last step after last action
    observation = api.get_observation(agentIdx=api_agent_idx)

    if chunk_logger is not None:
        chunk_logger.close()

    # final write of last observation to kg
    if kg is not None:
        encode_to_kg(kg, observation, None, None)  # empty action and feedback for final state

    return all_actions_and_feedbacks


# region replay


def replay_log(
    source_log_path: str,
    source_type: str = "user",
    output_dir: str = "./outputs/dw_test",
    num_steps: Optional[int] = None,
    video: bool = False,
    kg: Optional[Neo4jGraphStore] = None,
    gate_config: Optional[GateConfig] = None,
    replay_agent_idx: int = 0,
    agent_uuid: Optional[int] = None,
    thread_id: Optional[int] = None,
    log_enabled: bool = True,
    log_chunk_steps: int = 50,
    log_compress: bool = False,
) -> tuple[dict, list[dict], list[dict]]:
    """Replay a user or agent log in the DW environment via DWAPI.

    Args:
        source_log_path: Path to log file/directory.
            user: single world-history JSON.
            agent: part file, .meta.json, or directory with part files.
        source_type: 'user' or 'agent'.
        replay_agent_idx: Which API agent index to execute replayed actions on.
        agent_uuid: Explicit source agent UUID (user logs only). Auto-selected if not provided.
        num_steps: Cap on number of actions to replay (default: all).
        thread_id: Thread ID for the DWAPI instance.
        output_dir: Output directory for logs and videos.
        log_chunk_steps: Number of steps per log chunk.
        log_compress: Whether to compress log files.
        video: Whether to record video during replay.
        gate_config: Optional GateConfig to apply during replay.

    Returns:
        Summary dict with replay results.
    """
    if thread_id is None:
        thread_id = random.randint(1, 10_000_000)

    input_path = Path(source_log_path)
    if not input_path.exists():
        raise FileNotFoundError(f"source log not found: {input_path}")

    if source_type not in ("user", "agent"):
        raise ValueError(f"Invalid source_type: {source_type}. Must be 'user' or 'agent'.")

    # Extract actions
    if source_type == "user":
        actions_json, src_actions, log_info, source_uuid, numAgents = extract_user_actions(
            source_log_path, agent_uuid
        )
        internal_scenario = log_info.get("scenario") or log_info.get("scenarioName", "")
        scenario_name, difficulty = infer_scenario_and_difficulty(internal_scenario)
    else:
        actions_json, src_actions, log_info, source_uuid, numAgents = extract_agent_actions(
            source_log_path
        )
        internal_scenario = log_info.get("scenario", None)
        if internal_scenario is not None:
            scenario_name, difficulty = infer_scenario_and_difficulty(internal_scenario)
        else:
            scenario_name = log_info.get("scenarioName", None)
            difficulty = log_info.get("difficultyStr", None)

    # Infer scenario settings
    seed = log_info.get("seed", 0)

    if not scenario_name or not difficulty:
        raise ValueError(
            f"Could not infer scenario/difficulty from '{internal_scenario}'. "
            f"Pass --scenario and --difficulty explicitly."
        )
    logger.info(
        f"inferred scenario: {scenario_name} inferred difficulty: {difficulty} inferred seed: {seed}"
    )

    # Prep output directory
    now_str = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    run_name = (
        f"replay_{source_type}_{scenario_name}-{difficulty}-s{seed}-thread{thread_id}_{now_str}"
    ).replace(" ", "-")

    run_dir = Path(output_dir) / run_name
    logs_dir = run_dir / "interaction_logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    # Load scenario
    logger.info(
        f"Loading scenario '{scenario_name}', difficulty '{difficulty}' and seed {seed} for replay"
    )
    api = DWEnvAPI(threadID=thread_id, gate_config=gate_config)
    logger.info(f"### numagents: {numAgents}")
    load_success = api.load_scenario(
        scenario=scenario_name,
        difficulty=difficulty,
        seed=seed,
        num_user_agents=numAgents,
    )
    if not load_success:
        raise RuntimeError(
            f"failed to load scenario={scenario_name}, difficulty={difficulty}, seed={seed}"
        )
    logger.info(
        f"Scenario loaded.  API agents: {len(api._api.ui)}, step counter: {api.get_step_count()}"
    )

    if replay_agent_idx >= len(api._api.ui):
        raise ValueError(
            f"replay_api_agent_idx={replay_agent_idx} out of range (max {len(api._api.ui) - 1})"
        )
    replay_agent_idx = replay_agent_idx

    # logging - ChunkLogger
    base_name = f"replay_log_agent{replay_agent_idx}"

    task_desc = ""
    scorecard = api.get_task_scorecard()
    if scorecard:
        task_desc = scorecard[0].get("taskDescription", "")

    chunk_logger = None
    if log_enabled:
        session_type = f"replay_{source_type}_log"
        logger_kwargs: dict[str, Any] = {
            "sessionType": session_type,
            "sourceType": source_type,
            "sourceLog": str(input_path.resolve()),
            "scenarioName": scenario_name,
            "difficultyStr": difficulty,
            "scenario": internal_scenario,
            "seed": seed,
            "taskDescription": task_desc,
            "threadId": api._api.THREAD_ID,
            "agentIdx": replay_agent_idx,
            "dateStarted": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
            "gateConfig": api.gate_config.to_dict() if api.gate_config else None,
        }

        if source_uuid is not None:
            logger_kwargs["uuidSourceAgent"] = source_uuid

        chunk_logger = ChunkLogger(
            out_dir=logs_dir,
            base_name=base_name,
            chunk_steps=log_chunk_steps,
            compress=log_compress,
            **logger_kwargs,
        )

    # Cap actions
    if num_steps is not None:
        src_actions = src_actions[:num_steps]
        actions_json = actions_json[:num_steps]

    # Replay loop
    logger.info(f"\nreplaying {len(actions_json)} actions ...\n")
    start_time = time.time()
    all_actions_and_feedbacks = replay_from_actions(
        api=api,
        chunk_logger=chunk_logger,
        actions=actions_json,
        api_agent_idx=replay_agent_idx,
        kg=kg,
    )
    elapsed = time.time() - start_time

    final_scorecard = api.get_task_scorecard()
    norm_score = final_scorecard[0].get("scoreNormalized") if final_scorecard else None
    completed = bool(final_scorecard and final_scorecard[0].get("completed", False))
    completed_ok = bool(final_scorecard and final_scorecard[0].get("completedSuccessfully", False))

    # Video
    if video:
        vidFilenameOut = run_dir / "video.mp4"
        logger.info(f"Exporting video to {vidFilenameOut} ...")
        api.create_video_agentIdx(
            agentIdx=replay_agent_idx, filenameOut=str(vidFilenameOut.resolve())
        )

    actions_seq_path = run_dir / "actions_seq.json"
    actions_seq_original_path = run_dir / "actions_original.json"
    summary_path = run_dir / "summary.json"

    # save original and replay action histories in json
    with open(actions_seq_original_path, "w", encoding="utf-8") as f:
        json.dump(src_actions, f, indent=2, sort_keys=True)
    with open(actions_seq_path, "w", encoding="utf-8") as f:
        json.dump(all_actions_and_feedbacks, f, indent=2, sort_keys=True)

    # summary
    summary: dict[str, Any] = {
        "sourceLogType": source_type,
        "sourceLog": str(input_path.resolve()),
        "numActionsReplayed": len(src_actions),
        "logInfo": log_info,
        "scenarioName": scenario_name,
        "difficulty": difficulty,
        "scenario": internal_scenario,
        "seed": seed,
        "threadId": api._api.THREAD_ID,
        "completed": int(completed),
        "completedSuccessfully": int(completed_ok),
        "finalScorecard": final_scorecard,
        "finalNormalizedScore": norm_score,
        "elapsedSec": round(elapsed, 2),
        "stepsPerSec": round(len(src_actions) / elapsed, 2) if elapsed > 0 else None,
        "outputDir": str(run_dir.resolve()),
        "actionsSeqPath": str(actions_seq_path.resolve()),
    }
    if source_uuid is not None:
        summary["sourceAgentUuid"] = source_uuid

    # save summary
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, sort_keys=True)

    logger.info(f"\nDone - replayed {len(src_actions)} actions in {elapsed:.1f}s")
    logger.info(f"Score: {norm_score}  Completed: {completed_ok}")
    logger.info(f"Output: {run_dir}")

    return summary, all_actions_and_feedbacks, src_actions


# region extract data


def extract_user_actions(
    source_log_path: str,
    agent_uuid: Optional[int] = None,
) -> tuple[list[dict], list[dict], dict, int, int]:
    """Parse a user (world-history) log and return (raw_actions, actions_json, log_info, source_uuid, numAgents).

    Log parts are loaded **one at a time**: each part's heavy
    ``worldHistory`` is reduced to compact agent-data / action-histories
    and then discarded, so memory stays bounded even for large multi-part
    logs.
    """
    merged_agent_data: dict[int, dict[str, Any]] = {}
    log_info: dict = {}

    for part_data in _iter_user_log_parts(source_log_path):
        if not log_info:
            log_info = part_data.get("logInfo", {})

        # Extract the small agent data from this (possibly huge) part
        part_agent_data = _extract_agent_data_from_user_log(part_data)
        del part_data  # allow GC of the large raw worldHistory

        _merge_user_agent_data_into_one(merged_agent_data, part_agent_data)
        logger.debug(
            f"  after part: {len(merged_agent_data)} agent(s), "
            f"action counts: {[len(v.get('actionHistory', [])) for v in merged_agent_data.values()]}"
        )

    # Derive final structures from the merged (small) agent data
    actions_by_agent = _extract_actions_by_uuid_from_user_agent_data(merged_agent_data)
    isAgent_uuids = _extract_isAgent_uuids_from_agent_data(merged_agent_data)
    if not actions_by_agent:
        raise ValueError("No agent actions found in worldHistory.")

    available_uuids = sorted(actions_by_agent.keys())
    available_isAgent_uuids = sorted(set(available_uuids) & isAgent_uuids)
    numAgents = len(available_isAgent_uuids)

    logger.debug(
        f"Found agents: {len(available_uuids)} - {available_uuids}  "
        f"action counts: {[len(actions_by_agent[u]) for u in available_uuids]}"
    )
    logger.debug(
        f"Agents with isAgent=True: {len(available_isAgent_uuids)} - {available_isAgent_uuids}"
    )

    if not available_isAgent_uuids:
        raise ValueError(
            f"No valid agents with isAgent=True found in log. Available agents: {available_uuids}"
        )

    # Select source agent
    if agent_uuid is not None:
        source_uuid = agent_uuid
        if source_uuid not in actions_by_agent:
            raise ValueError(f"Agent UUID {source_uuid} not found. Available: {available_uuids}")
    else:
        source_uuid = available_isAgent_uuids[0]
        logger.debug(
            f"No agent UUID specified. Defaulting to first isAgent=True UUID: {source_uuid}"
        )

    actions_original = actions_by_agent[source_uuid]
    actions_json = [build_action_json(a) for a in actions_original]
    logger.debug(f"Selected agent UUID {source_uuid} -> {len(actions_original)} actions")

    return actions_json, actions_original, log_info, source_uuid, numAgents


def extract_agent_actions(
    source_log_path: str,
) -> tuple[list[dict], list[dict], dict, Optional[int], int]:
    """Parse an agent interaction log (ChunkLogger output) and return (raw_actions, actions_json, log_info, source_uuid, numAgents)."""
    logger.debug(f"Loading agent interaction log: {source_log_path}")
    log_info, entries = _load_agent_interaction_log(source_log_path)

    if not entries:
        raise ValueError(f"No interactHistory entries found in {source_log_path}")

    # Each entry has an "action" dict already in api format
    actions_original = [e["action"] for e in entries if "action" in e]
    actions_json = [build_action_json(a) for a in actions_original]

    source_uuid = log_info.get("uuidSourceAgent")
    numAgents = 1  # agent logs are per-agent

    logger.debug(f"Loaded {len(actions_original)} actions from agent log")
    return actions_json, actions_original, log_info, source_uuid, numAgents


def _iter_user_log_parts(source_log_path: str):
    """Yield individual log-part dicts one at a time.

    supports:
    - A single .json file  → yielded directly.
    - A directory containing part files → each part file is loaded and yielded.
    - A .zip file containing part files → each part file is loaded and yielded.

    when multiple parts are present, load one at a time.
    the entire worldHistory (all chunked logs) of long runs can get very large.
    """
    input_path = Path(source_log_path)

    # logs folder containing part files (.json)
    # the json files here are zipped (.zip), unzip first and then read the json files inside
    # example. xyz.zip -> unzip -> xyz.json
    if input_path.is_dir():
        part_paths = sorted(
            p
            for p in input_path.iterdir()
            if p.is_file() and (p.suffix == ".zip" or p.suffix == ".json")
        )
        if not part_paths:
            raise FileNotFoundError(f"No log part files found in directory: {input_path}")

        for part_path in part_paths:
            if part_path.suffix == ".json":
                with open(part_path, "r", encoding="utf-8") as f:
                    yield json.load(f)
                continue

            with zipfile.ZipFile(part_path, "r") as zf:
                json_members = sorted(n for n in zf.namelist() if n.endswith(".json"))
                for member in json_members:
                    yield json.loads(zf.read(member))
        return

    # single file (.json)
    if input_path.is_file() and input_path.suffix == ".json":
        logger.debug(f"Loading single user log file: {input_path}")
        with open(input_path, "r", encoding="utf-8") as f:
            yield json.load(f)
        return

    raise FileNotFoundError(f"Source log not found: {input_path}")


def _merge_user_agent_data_into_one(
    merged: dict[int, dict[str, Any]],
    new_part: dict[int, dict[str, Any]],
) -> None:
    """Merge (new_part) agent-data into (merged).

    For each agent UUID, the action histories are combined and
    de-duplicated by step number (later parts overwrite on collision).
    Non-actionHistory attributes are updated from the newer part so that
    the final merged dict reflects the latest state.
    """
    for uuid, obj in new_part.items():
        if uuid not in merged:
            merged[uuid] = obj
        else:
            # Merge action histories by step number
            existing_actions = merged[uuid].get("actionHistory", [])
            new_actions = obj.get("actionHistory", [])
            by_step = {a.get("step"): a for a in existing_actions}
            for a in new_actions:
                by_step[a.get("step")] = a  # newer overwrites duplicates
            merged[uuid]["actionHistory"] = sorted(by_step.values(), key=lambda a: a.get("step", 0))
            # Keep latest attributes from the new part
            if "attributes" in obj:
                merged[uuid]["attributes"] = obj["attributes"]


def _extract_agent_data_from_user_log(data: dict) -> dict[int, dict[str, Any]]:
    """Extract agent data (including action histories) from the last worldHistory snapshot in the log."""
    world_history = data.get("worldHistory", [])
    if not world_history:
        return {}

    last_snapshot = world_history[-1]
    agent_data: dict[int, dict[str, Any]] = {}

    for col in last_snapshot.get("grid", []):
        for tile in col:
            for obj in tile:
                attrs = obj.get("attributes", {})
                if not attrs.get("isAgent", False):
                    continue

                uuid = obj["uuid"]
                history = obj.get("actionHistory") or []
                if history:
                    history = sorted(history, key=lambda a: a.get("step", 0))
                    obj["actionHistory"] = history
                    agent_data[uuid] = obj

    return agent_data


def _extract_actions_by_uuid_from_user_agent_data(
    agent_data: dict[int, dict[str, Any]],
) -> dict[int, list[dict]]:
    """Extract action histories from agent data dict."""
    action_by_uuid = {}
    for uuid, data in agent_data.items():
        history = data.get("actionHistory") or []
        if history:
            history = sorted(history, key=lambda a: a.get("step", 0))
            action_by_uuid[uuid] = history
    return action_by_uuid


def _extract_isAgent_uuids_from_agent_data(agent_data: dict[int, dict[str, Any]]) -> set[int]:
    """Extract UUIDs of objects with isAgent=True from agent data dict."""
    api_agent_uuids = set()  # isAgent and not isNPC

    for uuid, data in agent_data.items():
        isAgent = data.get("attributes", {}).get("isAgent", False)
        isNPC = data.get("attributes", {}).get("isNPC", False)

        if isAgent and not isNPC:
            api_agent_uuids.add(uuid)
    return api_agent_uuids


def _load_agent_interaction_log(file_name: str) -> tuple[dict, list[dict]]:
    """Load agent interaction log from a part file, meta file, or directory.

    Returns:
        (logInfo dict, flat list of interactHistory step entries)
    """
    input_path = Path(file_name)

    # if a directory or .meta.json file is given collecet all part files
    if input_path.is_dir():
        part_paths = sorted(input_path.glob("*.part*.json"))
    elif input_path.name.endswith(".meta.json"):
        part_dir = input_path.parent
        with open(input_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
        chunks = meta.get("metadata", {}).get("chunks", [])
        if chunks:
            part_paths = [Path(c["verboseLogFilename"]) for c in chunks]
        else:
            base = input_path.name.replace(".meta.json", "")
            part_paths = sorted(part_dir.glob(f"{base}.part*"))
    else:
        # single part file
        part_paths = [input_path]

    if not part_paths:
        raise FileNotFoundError(f"No interaction log part files found at {input_path}")

    # Load and concatenate
    log_info: dict = {}
    all_entries: list[dict] = []

    for pp in sorted(part_paths):
        pp = Path(pp)
        if pp.suffix == ".zip":
            with zipfile.ZipFile(pp, "r") as zf:
                json_members = sorted(n for n in zf.namelist() if n.endswith(".json"))
                if not json_members:
                    raise FileNotFoundError(f"No .json file found in zip: {pp}")
                # assume there's only one .json file per zip
                chunk_data = json.loads(zf.read(json_members[0]).decode("utf-8"))
                if len(json_members) > 1:
                    logger.warning(
                        f"Multiple .json files found in {pp}. Only one loaded {json_members[0]}."
                    )
        else:
            with open(pp, "r", encoding="utf-8") as f:
                chunk_data = json.load(f)

        if not log_info:
            log_info = chunk_data.get("logInfo", {})
        all_entries.extend(chunk_data.get("interactHistory", []))

    return log_info, all_entries
