import glob
import re
import subprocess
from typing import Any, Optional

from discoveryworld.DiscoveryWorldAPI import DiscoveryWorldAPI
from discoveryworld.Agent import NPC, Agent

from .config import GateConfig, ActionGate, ObservationGate
from .config import OBS_MAX_DIST_NEARBY_OBJECTS, OBS_MAX_N_ACTION_HISTORY

from .utils import get_valid_actions, sel_random_valid_action
import logging

# set logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# NOTE just to keep track of the added action name
# I thought of adding a costume ActionTypeDW enum but we manage without for now.
__CHOOSE_DIALOG_OPTION_ACTION_NAME = "CHOOSE_DIALOG_OPTION"


class DWEnvAPI:
    """
    Discovery World API wrapper.
    extends the base DiscoveryWorldAPI to provide more costumizable interface and simplified methods.
    gate_config can be set to apply gating to observations and actions available to the agent.
    """

    def __init__(self, gate_config: Optional[GateConfig] = None, threadID: int = 1, auto_teleport = False):
        self._api: DiscoveryWorldAPI = DiscoveryWorldAPI(threadID)
        self.gate_config: Optional[GateConfig] = gate_config
        self.auto_teleport = auto_teleport 
        self._current_agentIdx: int = 0  # default to first agent
        # current scenario info
        self._current_scenarioName: Optional[str] = None
        self._current_difficultyStr: Optional[str] = None
        self._current_seed: Optional[int] = None
        self._is_loaded_scenario = False

        # Operation log for deterministic resume (#159): when enabled, every
        # world-mutating call (perform_action, tick) is recorded in order so the
        # exact env state can be rebuilt later by replaying the log against a
        # freshly loaded scenario (DiscoveryWorld is deterministic per seed).
        self.op_log_enabled: bool = False
        self.op_log: list[dict[str, Any]] = []

        if self.auto_teleport == True and self.gate_config:
            self.gate_config.action_gate.allow_teleport = False
            self.gate_config.action_gate.allow_free_movement = False
            self.gate_config.observation_gate.max_distance_nearby_objects = -1 # no limit on nearby objects when auto teleporting

        if self.auto_teleport == True and self.gate_config is None:
            self.gate_config = GateConfig()
            self.gate_config.action_gate.allow_teleport = False
            self.gate_config.action_gate.allow_free_movement = False
            self.gate_config.observation_gate.max_distance_nearby_objects = -1 # no limit on nearby objects when auto teleporting

    # region convenience
    def load_tutorial(self):
        """Load the tutorial scenario."""
        # tutorial supports only 1 user agent and fixed seed.
        return self.load_scenario("Tutorial", "Normal", seed=0, num_user_agents=1)

    def get_observation_currAgent(self) -> dict:
        """Get gated observation for current agent."""
        return self.get_observation(agentIdx=self._current_agentIdx, apply_gating=True)

    def perform_action_currAgent(self, action_kwargs: dict[str, Any]) -> dict:
        """Perform an action for the current agent, with gating checks.
        Args:
            action_kwargs: Dict with keys 'action' and optional 'arg1', 'arg2'... for action arguments.
        Returns:
            Dict with success and allowed signals, errors and feedback message.
        """
        return self.perform_action(agentIdx=self._current_agentIdx, action_kwargs=action_kwargs)

    def get_valid_actions_currAgent(self) -> tuple[list[dict], dict]:
        """Get all valid actions for the current agent."""
        return self.get_valid_actions(agentIdx=self._current_agentIdx, apply_gating=True)

    def get_known_actions_names(self, apply_gating: bool = True) -> list[str]:
        """Get a list of known action names, optionally filtered by gating config."""
        return list(self.get_known_actions_desc(apply_gating).keys())

    def get_teleport_locations_names(self) -> list[str]:
        """Get available teleport locations."""
        return list(self.get_teleport_locations().keys())

    def is_in_dialog_currAgent(self) -> bool:
        """Check if the current agent is currently in a dialog."""
        return self.is_in_dialog(self._current_agentIdx)

    def sel_random_valid_action_currAgent(self) -> dict:
        """Select a random valid action for the current agent (gated)."""
        return self.sel_random_valid_action(agentIdx=self._current_agentIdx)

    def get_last_n_action_currAgent(self, n: int) -> list[dict]:
        """Get the last N actions dict taken by the current agent.
        Args:
            n: Number of last actions to retrieve
        Returns:
            List of dicts with keys: 'action', 'argi':uuid/value...'argn':uuid/value, 'result', 'success', 'step'"""
        return self.get_last_n_action(self._current_agentIdx, n)

    # region core mehtods

    def load_scenario(self, scenario: str, difficulty: str, seed: int = 0, num_user_agents=1):
        """Load scenario into the environment.
        Args:
            scenarioName: Name of the scenario to load SEE getValidScenarios()
            difficultyStr: Difficulty level to load (e.g. "easy", "medium", "hard") SEE getValidScenarios()
            randomSeed: Random seed for scenario generation (if applicable)
            numUserAgents: Number of user agents to include in the scenario (default: 1)
        Returns:
            success: True if scenario loaded successfully, False otherwise
        """
        success = self._api.loadScenario(scenario, difficulty, seed, num_user_agents)
        if success:
            self._current_scenarioName = scenario
            self._current_difficultyStr = difficulty
            self._current_seed = seed
            self._is_loaded_scenario = True

        num_agents_ui_created = len(self._api.ui)
        num_user_agents = len(self.get_api_agents_ids())

        if num_user_agents != num_agents_ui_created:
            logger.warning(
                f"Warning: Requested numApiAgents={num_user_agents}, but {num_agents_ui_created} ui agents were created in the UI."
            )

        return success

    # NOTE currently an image (frame) is rendered and saved to disk in every call to self._api.getAgentObservation()
    # needs complete override for avoid the issue (make frames when requisted)
    def get_observation(
        self,
        agentIdx: int,
        apply_gating: bool = True,
    ) -> dict:
        """
        Get agent observation, optionally filtered by gating config (no effect on world state).

        Args:
            agentIdx: [Optional] defaults to self._current_agentIdx. The agent index for which to get the observation.
            apply_gating: If True, filter observation through gate config

        Returns:
            Observation dict
        """
        obs = self._api.getAgentObservation(agentIdx)

        obs_gate = self.get_observation_gate()
        if apply_gating and obs_gate:
            max_dist_nearbyObjects = obs_gate.max_distance_nearby_objects
            max_action_history = obs_gate.max_n_last_actions
        # defaults if no gating or no observation gate specified
        else:
            max_dist_nearbyObjects = OBS_MAX_DIST_NEARBY_OBJECTS
            max_action_history = OBS_MAX_N_ACTION_HISTORY

        # add nearby objects with flexible max distance
        # NOTE max_dist_nearbyObjects was hardcoded to 3 in base UI (called from base API)
        _, nearbyObjects, nearbyObjectsByDirection = self._api.ui[
            agentIdx
        ].currentAgent.getNearbyVisibleObjects(maxDistance=max_dist_nearbyObjects, includeUUID=True)
        obs["ui"]["nearbyObjects"]["objects"] = nearbyObjectsByDirection
        obs["ui"]["nearbyObjects"]["note"] = (
            f"The objects below are within {max_dist_nearbyObjects} tiles of the agent, but may not neccesarily be usable if they're not in the agent inventory, or directly in front of the agent.  This list should help in navigating to objects you'd like to interact with or use.  Objects to interact with or use should be in the 'accessibleEnvironmentObjects' or 'inventoryObjects' lists.",
        )
        obs["ui"]["nearbyObjects"]["distance"] = max_dist_nearbyObjects

        # add last N action history
        obs["ui"]["Last_n_actions"] = self.get_last_n_action(agentIdx, n=max_action_history)

        # add agent uuid
        obs["ui"]["agent_uuid"] = self._api.ui[agentIdx].currentAgent.uuid
        obs["ui"]["agent_api_idx"] = agentIdx

        # apply gating to the observation if specified
        if apply_gating and obs_gate:
            return obs_gate.filter_observation(obs)

        return obs

    def perform_action(
        self, agentIdx: int, action_kwargs: dict[str, Any], apply_gating: bool = True
    ) -> dict:
        """
        Perform agent action in environment.
        Args:
            agentIdx: Agent index
            action_kwargs: Dict for an action (e.g. {"action": "ACTION_NAME", "arg1": value1, "arg2": value2})
            apply_gating: If True, check action against gate config before performing and return error if not allowed
        Returns:
            Dict with success and allowed signals, errors and feedback message.
        """
        if not isinstance(action_kwargs, dict):
            logger.warning(f"Invalid action_kwargs format. recideved: {action_kwargs}")
            return {
                "errors": [
                    f"Invalid action_kwargs format. Expected a dict with keys 'action' and optional 'arg1', 'arg2'... for action arguments."
                    f" Received: {action_kwargs}"
                ],
                "success": False,
                "allowed": False,
                "feedbackMessage": f"Invalid action_kwargs format. Expected a dict with keys 'action' and optional 'arg1', 'arg2'... for action arguments."
                f" Received: {action_kwargs}",
            }

        if self.op_log_enabled:
            self.op_log.append({"op": "perform", "agentIdx": agentIdx, "action_kwargs": dict(action_kwargs)})

        action = {**action_kwargs}
        action_name = action_kwargs.get("action", "NO_ACTION_NAME_PROVIDED")

        # NOTE dialog action is not a standard ActionType it is handeled differently when action is in dialog
        # and is expected to be as: {"chosen_dialog_option_int": action_kwargs["chosen_dialog_option_int"]}
        # handle more intuitive format for dialog action
        # {"action": "CHOOSE_DIALOG_OPTION", "arg1": option_int}
        # or {"action": "CHOOSE_DIALOG_OPTION", "chosen_dialog_option_int": option_int}
        if action_name == "CHOOSE_DIALOG_OPTION":
            if "chosen_dialog_option_int" in action_kwargs:
                action = {"chosen_dialog_option_int": action_kwargs["chosen_dialog_option_int"]}
            else:
                action = {"chosen_dialog_option_int": action_kwargs.get("arg1", None)}
                if action["chosen_dialog_option_int"] is None:
                    logger.warning(
                        f"Dialog action 'CHOOSE_DIALOG_OPTION' missing argument. Expected arg1 or chosen_dialog_option_int. Received: {action_kwargs}"
                    )
        # set action name for dialog action if not provided
        if "chosen_dialog_option_int" in action_kwargs and action_name == "NO_ACTION_NAME_PROVIDED":
            action_name = "CHOOSE_DIALOG_OPTION"

        action_feedback = {
            "errors": [],
            "success": False,
            "allowed": False,
            "feedbackMessage": "",
        }

        action_gate = self.get_action_gate()
        if apply_gating and action_gate:
            # check gating
            allowed, reason = action_gate.is_action_allowed(action_name)

            if not allowed:
                action_feedback["success"] = False
                action_feedback["errors"].append(f"Action '{action_name}' is not allowed. {reason}")
                action_feedback["allowed"] = False
                action_feedback["feedbackMessage"] = (
                    f"Action '{action_name}' is not allowed for reason: {reason}.\nallowed actions are: {self.get_known_actions_names(apply_gating)}"
                )
                return action_feedback

        observation = self.get_observation_currAgent()
        inventory_objects = observation["ui"].get("inventoryObjects", [])


        if self.auto_teleport == True and str(action["arg1"]).isdigit() and not any(obj["uuid"] == action["arg1"] for obj in inventory_objects):
            response = self._api.performAgentAction(agentIdx, {
                "action": "TELEPORT_TO_OBJECT",
                "arg1": action["arg1"]
            })
            self.tick_environment()


            observation = self.get_observation_currAgent()
            nearby = observation["ui"].get("nearbyObjects", [])
            objects_with_directio = nearby.get("objects", []) 
            # keys are deirections, values are objects
            rotate_direction = None
            for direction, objects in objects_with_directio.items():
                if any(obj["uuid"] == action["arg1"] for obj in objects):
                    rotate_direction = direction
                    break
            
            response =self._api.performAgentAction(agentIdx, {
                "action": "ROTATATE_DIRECTION",
                "arg1": rotate_direction
            })
            self.tick_environment()
            
        
        response = self._api.performAgentAction(agentIdx, action)
        
        
        action_feedback["errors"] = response.get("errors", [])
        action_feedback["success"] = response.get("success", False)

        action_feedback["allowed"] = True
        action_feedback["feedbackMessage"] = (
            f"action is {'successfull' if action_feedback['success'] else 'unsuccessfull'}"
        )

        return action_feedback

    def tick_environment(self) -> dict:
        """Advance the environment by one tick."""
        if self.op_log_enabled:
            self.op_log.append({"op": "tick"})
        return self._api.tick()

    # region resume (#159): deterministic save/restore via operation replay

    def enable_op_logging(self) -> None:
        """Start recording world-mutating operations for later resume."""
        self.op_log_enabled = True

    def get_resume_state(self) -> dict[str, Any]:
        """Serializable snapshot for resuming this run later (scenario + op log)."""
        return {
            "scenario": self._current_scenarioName,
            "difficulty": self._current_difficultyStr,
            "seed": self._current_seed,
            "num_user_agents": len(self.get_api_agents_ids()),
            "op_log": self.op_log,
        }

    def replay_ops(self, ops: list[dict[str, Any]]) -> int:
        """Re-apply a recorded operation log against the (freshly loaded) scenario
        to rebuild the exact world state. Returns the number of ops replayed.

        Must be called right after load_scenario with the SAME scenario/difficulty/
        seed the log was recorded with. Op logging is suspended during replay so the
        replayed ops are not double-counted; it is re-enabled afterwards and the log
        is restored to the replayed ops so the run can keep checkpointing seamlessly.
        """
        was_enabled = self.op_log_enabled
        self.op_log_enabled = False
        n = 0
        for op in ops or []:
            kind = op.get("op")
            if kind == "perform":
                self.perform_action(
                    agentIdx=op.get("agentIdx", 0), action_kwargs=op.get("action_kwargs", {})
                )
                n += 1
            elif kind == "tick":
                self.tick_environment()
                n += 1
        # Resume checkpointing from where the replayed log left off.
        self.op_log = list(ops or [])
        self.op_log_enabled = was_enabled or True
        return n

    def get_known_actions_desc(self, apply_gating: bool = True) -> dict:
        """
        List all known actions, optionally filtered by gating config.

        Args:
            apply_gating: If True, filter actions through gate config
            limited: depricated in original API, has no effect, kept only for compatibility

        Returns:
            Dict of action_name -> {args, desc} for available actions
        """

        # get all action discriptions
        actionDescriptions = self._api.listKnownActions(limited=False)

        # add "CHOOSE_DIALOG_OPTION" as a possible action
        actionDescriptions["CHOOSE_DIALOG_OPTION"] = {
            "action": "CHOOSE_DIALOG_OPTION",
            # "args": ["chosen_dialog_option_int"],
            "args": ["arg1"],
            "desc": "Choose a dialog option from the dialog box when in a dialog.  arg1 should be the integer corresponding to the dialog option to choose.  This action is only valid when the agent is currently in a dialog, and the integer should correspond to one of the available dialog options listed in the observation.",
        }

        action_gate = self.get_action_gate()
        if apply_gating and action_gate:
            filtered = {}
            for action_name, action_info in actionDescriptions.items():
                allowed, _ = action_gate.is_action_allowed(action_name)
                if allowed:
                    filtered[action_name] = action_info
            return filtered

        return actionDescriptions

    def get_teleport_locations(self) -> dict[str, Any]:
        """Get available teleport locations with their details."""
        return self._api.listTeleportLocationsDict()

    def get_task_scorecard(self) -> list:
        """Get task scorecard, shared across all agents in the environment."""
        if len(self._api.ui) <= 0:
            logger.warning("No agents found when calling get_task_scorecard. Returning empty dict.")
            return []
        ui = self._api.ui[0]
        return ui.getFullTaskProgressJSON()

    def is_tasks_complete(self) -> bool:
        """Check if tasks are complete."""
        return self._api.areTasksComplete()

    def get_step_count(self) -> int:
        """Get the current world step count."""
        return self._api.getStepCounter()

    def is_in_dialog(self, agentIdx: int) -> bool:
        """Check if the given agent index is currently in a dialog."""
        return self._api.isAgentInDialog(agentIdx)

    # region helpers

    def get_valid_actions(
        self, agentIdx: int, apply_gating: bool = True
    ) -> tuple[list[dict], dict]:
        """
        Get all valid actions and their possible argument values for the given agent.
        Args:
            agentIdx: Agent index
            apply_gating: If True, filter actions through gate config
        Returns:
            List of dicts with keys 'action', 'args', and 'desc' for each valid action.
            where 'args' is a dict of arg name to list of possible values for that arg.
        """
        observation = self.get_observation(agentIdx=agentIdx, apply_gating=False)
        all_possible_actions_desc = self.get_known_actions_desc(apply_gating=apply_gating)
        teleport_locations = self.get_teleport_locations()
        return get_valid_actions(observation, all_possible_actions_desc, teleport_locations)

    def sel_random_valid_action(self, agentIdx: int, apply_gating: bool = True) -> dict:
        """
        Get all valid actions and their possible argument values for the given agent.
        Args:
            agentIdx: Agent index
            apply_gating: If True, filter actions through gate config
        Returns:
            Dict with keys 'action', 'args', and 'desc' for a randomly selected valid action.
            where 'args' is a dict of arg name to list of possible values for that arg.
        """
        observation = self.get_observation(agentIdx=agentIdx, apply_gating=False)
        all_possible_actions_desc = self.get_known_actions_desc(apply_gating=apply_gating)
        teleport_locations = self.get_teleport_locations()
        randome_valid_actions = sel_random_valid_action(
            observation, all_possible_actions_desc, teleport_locations
        )
        return randome_valid_actions      

    def get_last_n_action(self, agentIdx: int, n: int) -> list[dict]:
        """Get the last N actions dict taken by the agent.
        Args:
            agentIdx: Agent index
            n: Number of last actions to retrieve
        Returns:
            List of dicts with keys: 'action', 'argi':uuid/value...'argn':uuid/value, 'result', 'success', 'step'
        """
        # if n is -1 get all actions
        if n == -1:
            n = self.get_step_count() + 1

        ui = self._api.ui[agentIdx]
        # NOTE
        # dialog actions are saved as it would be handled for humane users
        # TALK with arg1 and arg2 (arg2 is exact dialog text)
        # but api handels dialog options with "CHOOSE_DIALOG_OPTION"
        # keys: 'actionType', 'argi':{'objUUID':uuid}...'argn':{'objUUID':uuid}, 'message', 'success', 'step'
        last_n_actions = ui.currentAgent.actionHistory.exportToJSONAbleListHumanReadable(
            lastNSteps=n + 1
        )

        all_action_json = []
        for action in last_n_actions:
            actionType = action.get("actionType") or action.get("action")

            action_json = {"action": actionType}
            for k, v in action.items():
                if re.match(r"arg\d+", k) and isinstance(v, dict):
                    action_json[k] = v.get("objUUID") or v.get("uuid")
                else:
                    action_json[k] = v
            all_action_json.append(action_json)

        # sort by step
        all_action_json = sorted(all_action_json, key=lambda x: x.get("step", 0))
        # keys: 'action', 'argi':uuid...'argn':uuid, 'message', 'success', 'step'
        return all_action_json

    # region dev/debug
    def add_teleport_location(self, locationName: str, x: int, y: int) -> bool:
        """Add a teleport location to the environment."""
        if self._api.world is None:
            logger.warning(
                "self._api.world not found when calling add_teleport_location. Teleport location not added."
            )
            return False
        self._api.world.addTeleportLocation(locationName, x, y)
        return True

    def remove_teleport_location(self, locationName: str) -> bool:
        """Remove a teleport location from the environment."""
        if self._api.world is None:
            logger.warning(
                "self._api.world not found when calling remove_teleport_location. Teleport location not removed."
            )
            return False
        self._api.world.teleportLocations.pop(locationName, None)
        return True

    def get_scenario_info(self) -> dict:
        """Get the current scenario information."""
        if not self._is_loaded_scenario:
            return {}
        return {
            "scenarioName": self._current_scenarioName,
            "difficultyStr": self._current_difficultyStr,
            "randomSeed": self._current_seed,
            "threadId": self._api.THREAD_ID,
        }

    def _get_agent_object(self, agentIdx: int) -> Agent | None:
        """Get the underlying Agent object for the given UI index."""
        if 0 <= agentIdx < len(self._api.ui):
            return self._api.ui[agentIdx].currentAgent
        return None

    # NOTE in the base API, some scenarios have faulty defined NPC agent classes.
    # this leads to some NPC having their isNPC attribute set to False
    # causes issue when trying to filter user agents vs NPC agents for those scenarios.
    # issue @https://github.com/allenai/discoveryworld/issues/10
    def isUserAgent_from_idx(self, agentIdx: int) -> bool:
        """
        Check if the given agent index corresponds to a user-controlled agent and not an NPC.
        true if either
        - the agent class is not NPC subclass
        - or if attributes isAgent=true and isNPC=false
        """
        agent = self._get_agent_object(agentIdx)

        is_not_NPC_class = agent is not None and not isinstance(agent, NPC)
        # NOTE can't rely on isNPC attribute of NPC agents to be set to true
        # kept commented to replicate the issue
        # isAgent = agent is not None and agent.attributes.get("isAgent", False)
        # isNPC = agent is not None and agent.attributes.get("isNPC", False)
        # isAgent_not_isNPC = isAgent and not isNPC

        # isUserAgent = is_not_NPC_class or isAgent_not_isNPC
        # return isUserAgent

        return is_not_NPC_class

    def isNPC_from_idx(self, agentIdx: int) -> bool:
        """
        Check if the given agent index corresponds to an NPC (not a user-controlled agent).
        true if either
        - the agent class is an NPC subclass
        - or if attributes isAgent=true and isNPC=true
        """
        agent = self._get_agent_object(agentIdx)

        # NOTE isNPC attribute issue mentioned in isUserAgent_from_idx doesn't apply here.
        is_NPC_class = agent is not None and isinstance(agent, NPC)

        isAgent = agent is not None and agent.attributes.get("isAgent", False)
        isNPC = agent is not None and agent.attributes.get("isNPC", False)
        isAgent_isNPC = isAgent and isNPC

        isNPCAgent = is_NPC_class or isAgent_isNPC
        return isNPCAgent

    def get_npc_agents_ids(self) -> list[int]:
        """Get a list of NPC agent indices."""
        return [i for i in range(len(self._api.ui)) if self.isNPC_from_idx(i)]

    def get_api_agents_ids(self) -> list[int]:
        """Get a list of user-controlled agent indices."""
        return [i for i in range(len(self._api.ui)) if self.isUserAgent_from_idx(i)]

    def get_all_agents_ids(self) -> list[int]:
        """Get a list of all agent indices."""
        return list(range(len(self._api.ui)))

    def set_frame_save_directory(self, frame_dir: str) -> None:
        """Set the directory where frames will be saved when rendering the environment."""
        logger.info(
            f"changing frame save directory:\nfrom default: {self._api.FRAME_DIR}\nto: {frame_dir}"
        )
        self._api.FRAME_DIR = frame_dir

    # fixed from DiscoveryWorldAPI. works for multiple api-agent runs
    def create_video_agentIdx(self, agentIdx: int, filenameOut: str) -> None:
        """Create a video of the agent's UI frames"""
        # self._api.createAgentVideo(agentIdx, filenameOut)
        # Detect the first frame number so ffmpeg can find the files
        # (frames are numbered by world step which may not start at 0).

        frame_glob = f"{self._api.FRAME_DIR}/ui_agent_{agentIdx}_frame_*.png"
        frame_files = glob.glob(frame_glob)
        nums = [int(m.group(1)) for f in frame_files if (m := re.search(r"_frame_(\d+)\.png$", f))]
        start_number = str(min(nums)) if nums else "0"

        filenameInPrefix = f"{self._api.FRAME_DIR}/ui_agent_{agentIdx}_frame_%d.png"
        subprocess.call(
            [
                "ffmpeg",
                "-y",
                "-framerate",
                "2",
                "-start_number",
                start_number,
                "-i",
                filenameInPrefix,
                "-c:v",
                "libx264",
                "-profile:v",
                "high",
                "-crf",
                "20",
                "-pix_fmt",
                "yuv420p",
                filenameOut,
            ]
        )

    # region set/get attr

    def set_gate_config(self, config: GateConfig) -> None:
        """Set the gating configuration."""
        self.gate_config = config
        if self.auto_teleport == True and self.gate_config: 
            self.gate_config.action_gate.allow_teleport = False
            self.gate_config.action_gate.allow_free_movement = False
            self.gate_config.observation_gate.max_distance_nearby_objects = -1 # no limit on nearby objects when auto teleporting

    def update_observation_gate(self, obs_gate_config: ObservationGate) -> None:
        """Update observation gate in gate config"""
        if self.gate_config is not None:
            self.gate_config.observation_gate = obs_gate_config
        else:
            logger.warning("No existing gate_config found when calling update_observation_gate.")

    def update_action_gate(self, action_gate_config: ActionGate) -> None:
        """Update action gate in gate config"""
        if self.gate_config is None:
            logger.warning("No existing gate_config found when calling update_action_gate.")
            return
        self.gate_config.action_gate = action_gate_config

    def get_observation_gate(self) -> Optional[ObservationGate]:
        """return the observation gate config if it exists, otherwise None."""
        return self.gate_config.observation_gate if self.gate_config is not None else None

    def get_action_gate(self) -> Optional[ActionGate]:
        """return the action gate config if it exists, otherwise None."""
        return self.gate_config.action_gate if self.gate_config is not None else None

    def set_currAgent_idx(self, agentIdx: int) -> None:
        """Set the current agent index."""
        if agentIdx not in self.get_api_agents_ids():
            logger.warning(
                f"Attempting to set current agent index to {agentIdx},valid user agent indecies: {self.get_api_agents_ids()}"
            )
            return
        self._current_agentIdx = agentIdx
