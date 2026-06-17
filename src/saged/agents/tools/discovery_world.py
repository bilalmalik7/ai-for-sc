"""Discovery World interaction tools."""

import logging
from typing import Any, Optional, Union, List, Callable, cast
from google.adk.tools import FunctionTool, ToolContext
from google.adk.tools.base_toolset import BaseToolset, ToolPredicate
from google.adk.tools.base_tool import BaseTool
from google.adk.agents.readonly_context import ReadonlyContext

from saged.benchmarks.discovery_world import DWEnvAPI

logger = logging.getLogger(__name__)
# NOTE here we need a way to get the tools to oberate in the confines of a specific persistent environment instance (DWEnvAPI)
# hence we either need toolset class or we need to define the tools in each run to theri respective env instance with partial / FunctionTool ... etc.


def _observation_sections_from_env(env: "DWEnvAPI", agent_idx: int = 0) -> list[str]:
    """Derive available observation section names from the environment's current observation."""
    obs = env.get_observation(agentIdx=agent_idx, apply_gating=True)
    sections = list(obs.get("ui", {}).keys())
    if "errors" in obs:
        sections.append("errors")
    return sections


def _compact_observation(obs: dict[str, Any]) -> dict[str, Any]:
    """Reduce a full gated observation to the minimal fields an agent needs.

    The full observation (even with ``vision`` stripped) is ~1.1k tokens per
    step, dominated by the ``nearbyObjects`` direction tree and verbose notes.
    Echoing that every turn quickly fills the context window. This keeps only:
      - task goal + completion flags
      - inventory (uuid + name)
      - directly accessible/usable objects (uuid + name + description)
      - dialog box when in a dialog (so the model can choose an option)
      - the last action message and current location

    Typical size: ~120-250 tokens instead of ~1100.
    """
    ui = obs.get("ui", {}) or {}

    def _slim_objs(objs: Any) -> list[dict[str, Any]]:
        out = []
        for o in objs or []:
            if isinstance(o, dict):
                out.append(
                    {
                        "uuid": o.get("uuid"),
                        "name": o.get("name"),
                        "description": o.get("description"),
                    }
                )
        return out

    task_compact = []
    for t in ui.get("taskProgress") or []:
        if isinstance(t, dict):
            task_compact.append(
                {
                    "taskName": t.get("taskName"),
                    "description": t.get("description"),
                    "completed": t.get("completed"),
                    "completedSuccessfully": t.get("completedSuccessfully"),
                }
            )

    compact: dict[str, Any] = {
        "agentLocation": ui.get("agentLocation"),
        "taskProgress": task_compact,
        "inventoryObjects": _slim_objs(ui.get("inventoryObjects")),
        "accessibleEnvironmentObjects": _slim_objs(ui.get("accessibleEnvironmentObjects")),
        "lastActionMessage": ui.get("lastActionMessage"),
    }
    dialog = ui.get("dialog_box")
    if dialog and isinstance(dialog, dict) and dialog.get("is_in_dialog"):
        compact["dialog_box"] = dialog
    errors = obs.get("errors")
    if errors:
        compact["errors"] = errors
    return compact


class DiscoveryWorldToolset(BaseToolset):
    def __init__(
        self,
        env: DWEnvAPI,
        tool_filter: Optional[Union[ToolPredicate, List[str], Callable]] = None,
        tool_name_prefix: str = "dw",
        max_actions: Optional[int] = None,
        recorder: Optional[Any] = None,
        thought_buffer: Optional[list[str]] = None,
    ):
        super().__init__(tool_filter=tool_filter, tool_name_prefix=tool_name_prefix)
        self.env = env
        self.max_actions = max_actions
        self._action_count = 0
        self._limit_reached = False
        self._observation_sections = _observation_sections_from_env(env)
        self.recorder = recorder
        self.thought_buffer = thought_buffer
        # act and observe tools
        self._perform_action_and_observe = FunctionTool(func=self.perform_action_and_observe)
        self._perform_action_and_observe_compact = FunctionTool(
            func=self.perform_action_and_observe_compact
        )
        self._wait_tick = FunctionTool(func=self.wait_tick)
        self._wait_until_change = FunctionTool(func=self.wait_until_change)
        self._perform_action_and_observe_multiple_agents = FunctionTool(
            func=self.perform_action_and_observe_multiple_agents
        )
        # disjoint action-only and observe-only tools
        self._get_observation = FunctionTool(func=self.get_observation)
        self._perform_action = FunctionTool(func=self.perform_action_explained)
        self._perform_action_multiple_agents = FunctionTool(
            func=self.perfom_action_explained_multiple_agents
        )

        # checks and helpers
        self._get_valid_actions = FunctionTool(func=self.get_valid_actions)
        self._check_task_completion = FunctionTool(func=self.check_task_completion)

        # observation section tools
        self._list_observation_sections = FunctionTool(func=self.list_observation_sections)
        self._get_observation_section = FunctionTool(func=self.get_observation_section)

    async def get_tools(self, readonly_context: Optional[ReadonlyContext] = None) -> list[BaseTool]:
        if self._limit_reached:
            return []
        tools = [
            self._perform_action_and_observe,
            self._perform_action_and_observe_compact,
            self._wait_tick,
            self._wait_until_change,
            self._perform_action_and_observe_multiple_agents,
            self._get_observation,
            self._perform_action,
            self._get_valid_actions,
            self._perform_action_multiple_agents,
            self._check_task_completion,
            self._list_observation_sections,
            self._get_observation_section,
        ]
        if self.tool_filter:
            if isinstance(self.tool_filter, ToolPredicate) or callable(self.tool_filter):
                tools = [tool for tool in tools if self.tool_filter(tool, readonly_context)]
            else:
                tools = [tool for tool in tools if tool.name in self.tool_filter]

        return tools  # type: ignore , FunctionTool is a subclass of BaseTool

    def get_valid_actions(
        self, agent_idx: int = 0, tool_context: Optional[ToolContext] = None
    ) -> dict[str, Any]:
        """
        Get the list of valid actions and theri arguments for the specified agent index.
        Args:
            agent_idx: The index of the agent for which to retrieve valid actions.
        Returns:
            A dictionary of the outcome:
            On success: status is 'success' and includes a list of valid actions and their args for the specified agent.
            On failure: status is 'error' and includes an error message.
        """
        try:
            agent_idx = int(agent_idx)
        except ValueError:
            return {
                "status": "error",
                "message": f"Invalid agent_idx: {agent_idx}. It must be an integer.",
            }

        valid_actions, args_info = self.env.get_valid_actions(agentIdx=agent_idx)
        return {"status": "success", "valid_actions": valid_actions, "args_info": args_info}

    def check_task_completion(self, tool_context: ToolContext) -> dict[str, Any]:
        """checks the current scorecard progress and returns whether the task is complete
        Returns:
            A dictionary of the outcome:
            On success: status is 'success' and includes whether the task is complete.
            On failure: status is 'error' and includes an error message.
        """
        is_task_completed = self.env.is_tasks_complete()
        tool_context.state["dw_task_completed"] = is_task_completed
        return {"status": "success", "is_complete": is_task_completed}

    def perform_action_and_observe(
        self,
        action: str,
        arg1: Optional[Union[str, int, float, bool]] = None,
        arg2: Optional[Union[str, int, float, bool]] = None,
        agent_idx: int = 0,
        explanation: Optional[str] = None,
        tool_context: Optional[ToolContext] = None,
    ) -> dict[str, Any]:
        """
        Perform an action for the specified agent index and return the feedback, new observation, and task completion status.
        Args:
            action: The action to perform.
            arg1: Optional argument 1 for the action.
            arg2: Optional argument 2 for the action.
            agent_idx: The index of the agent for which to perform the action.
            explanation: brief, model-provided action rationale for why this action was chosen.
        Returns:
            A dictionary of the outcome:
            On success: status is 'success' and includes:
                - feedback from the environment after performing the action.
                - the new observation for the agent after performing the action.
                - whether the task is completed after performing this action.
            On failure: status is 'error' and includes an error message.
        """
        try:
            agent_idx = int(agent_idx)
        except ValueError:
            return {
                "status": "error",
                "message": f"Invalid agent_idx: {agent_idx}. It must be an integer.",
            }
        if self.max_actions is not None and self._action_count >= self.max_actions:
            self._limit_reached = True
            if tool_context:
                tool_context.actions.escalate = True
            return {
                "status": "error",
                "message": f"Step limit of {self.max_actions} actions reached. Stopping.",
            }
        self._action_count += 1
        action_kwargs = {"action": action, "arg1": arg1, "arg2": arg2}
        feedback = self.env.perform_action(agentIdx=agent_idx, action_kwargs=action_kwargs)
        self.env.tick_environment()
        obs = self.env.get_observation(agentIdx=agent_idx, apply_gating=True)
        is_task_completed = self.env.is_tasks_complete()
        if is_task_completed:
            if tool_context:
                tool_context.state["dw_task_completed"] = True
        args_str = "".join(f", {v}" for v in [arg1, arg2] if v is not None)
        if isinstance(feedback, dict):
            feedback_msg = feedback.get("feedbackMessage") or feedback.get("message", "")
        else:
            feedback_msg = str(feedback)
        print(
            f"[ACTION {self._action_count}/{self.max_actions or '∞'}] {action}{args_str} → {feedback_msg[:120]}"
        )

        # Pull accumulated thoughts for this action
        thought = ""
        if self.thought_buffer:
            thought = "\n".join(self.thought_buffer)
            self.thought_buffer.clear()

        # Record step if recorder is attached
        if self.recorder is not None:
            scorecard = self.env.get_task_scorecard()
            self.recorder.record_action(
                action=action,
                arg1=arg1,
                arg2=arg2,
                explanation=explanation or thought,
                feedback=feedback,
                observation=obs,
                scorecard=scorecard,
            )

        # add action to action_history if exists
        if tool_context:
            tool_context.state.setdefault("action_history", []).append(
                {
                    "action": action,
                    "arg1": arg1,
                    "arg2": arg2,
                    "agent_idx": agent_idx,
                    "explanation": explanation,
                    "success": feedback.get("success"),
                    "allowed": feedback.get("allowed"),
                    "feedback": feedback.get("feedbackMessage"),
                }
            )

        is_limit_reached = self.max_actions is not None and self._action_count >= self.max_actions
        if is_limit_reached:
            self._limit_reached = True
            if tool_context:
                tool_context.actions.escalate = True
        # Strip vision data before returning to LLM (saves ~95% of JSON size)
        obs_for_agent = dict(obs)
        obs_for_agent.pop("vision", None)
        return {
            "status": "success",
            "feedback": feedback,
            "observation": obs_for_agent,
            "is_task_completed": is_task_completed,
            "is_actions_limit_reached": is_limit_reached,
        }

    def perform_action_and_observe_compact(
        self,
        action: str,
        arg1: Optional[Union[str, int, float, bool]] = None,
        arg2: Optional[Union[str, int, float, bool]] = None,
        agent_idx: int = 0,
        explanation: Optional[str] = None,
        tool_context: Optional[ToolContext] = None,
    ) -> dict[str, Any]:
        """Perform one action and return a *compact*, token-light result.

        Identical semantics to ``perform_action_and_observe`` (it counts toward
        the action-step budget and is recorded), but the returned observation is
        reduced to only the fields needed to decide the next move (task goal,
        inventory, accessible objects, dialog box). Use this as the default
        action tool to avoid filling the context window — typically ~120-250
        tokens per step instead of ~1100.

        Args:
            action: The action to perform (e.g. "PICKUP", "TELEPORT_TO_OBJECT").
            arg1: Optional first argument (e.g. a target object UUID or location name).
            arg2: Optional second argument (e.g. a destination UUID for PUT).
            agent_idx: The agent index to act for (default 0).
            explanation: Brief rationale for why this action was chosen.
        Returns:
            On success: ``status`` 'success' with ``feedback`` (message + flags),
            a compact ``observation``, ``is_task_completed`` and
            ``is_actions_limit_reached``. On failure: ``status`` 'error'.
        """
        result = self.perform_action_and_observe(
            action=action,
            arg1=arg1,
            arg2=arg2,
            agent_idx=agent_idx,
            explanation=explanation,
            tool_context=tool_context,
        )
        if result.get("status") != "success":
            return result
        full_obs = result.get("observation", {})
        # feedback: keep only the message + key boolean flags to stay small.
        fb = result.get("feedback", {})
        if isinstance(fb, dict):
            fb = {
                "feedbackMessage": fb.get("feedbackMessage") or fb.get("message"),
                "success": fb.get("success"),
                "allowed": fb.get("allowed"),
            }
        return {
            "status": "success",
            "feedback": fb,
            "observation": _compact_observation(full_obs),
            "is_task_completed": result.get("is_task_completed"),
            "is_actions_limit_reached": result.get("is_actions_limit_reached"),
        }

    def wait_tick(
        self,
        ticks: int = 1,
        agent_idx: int = 0,
        tool_context: Optional[ToolContext] = None,
    ) -> dict[str, Any]:
        """Advance the environment by one or more ticks without acting.

        Useful for processes that take time to complete (e.g. a meal heating on
        a stove). Does NOT consume the action-step budget. Returns a compact
        observation after ticking.

        Args:
            ticks: Number of environment ticks to advance (default 1, capped at 10).
            agent_idx: The agent index (default 0).
        Returns:
            ``status`` 'success' with a compact ``observation`` and
            ``is_task_completed``.
        """
        try:
            ticks = max(1, min(int(ticks), 10))
        except (TypeError, ValueError):
            ticks = 1
        try:
            agent_idx = int(agent_idx)
        except (TypeError, ValueError):
            agent_idx = 0
        for _ in range(ticks):
            self.env.tick_environment()
        obs = self.env.get_observation(agentIdx=agent_idx, apply_gating=True)
        is_task_completed = self.env.is_tasks_complete()
        if is_task_completed and tool_context:
            tool_context.state["dw_task_completed"] = True
        print(f"[WAIT] ticked {ticks}x")
        return {
            "status": "success",
            "ticks": ticks,
            "observation": _compact_observation(obs),
            "is_task_completed": is_task_completed,
        }

    def _find_object_description(self, uuid: Any, agent_idx: int = 0) -> Optional[str]:
        """Return the current description of an object by UUID, searched across
        inventory, accessible and nearby object lists. None if not visible."""
        obs = self.env.get_observation(agentIdx=agent_idx, apply_gating=True)
        ui = obs.get("ui", {}) or {}
        for grp in ("inventoryObjects", "accessibleEnvironmentObjects"):
            for o in ui.get(grp, []) or []:
                if isinstance(o, dict) and o.get("uuid") == uuid:
                    return o.get("description")
        # nearbyObjects is a by-direction tree of object dicts
        nearby = (ui.get("nearbyObjects") or {}).get("objects") or {}
        if isinstance(nearby, dict):
            for direction_objs in nearby.values():
                for o in direction_objs or []:
                    if isinstance(o, dict) and o.get("uuid") == uuid:
                        return o.get("description")
        return None

    def wait_until_change(
        self,
        uuid: int,
        max_ticks: int = 12,
        agent_idx: int = 0,
        tool_context: Optional[ToolContext] = None,
    ) -> dict[str, Any]:
        """Advance time until a target object's state (description) changes.

        Use this for processes that take an unknown amount of time and whose
        completion is *observable* through the object's description — e.g. food
        heating on a stove changes from "warm pot" to "hot pot". Instead of
        guessing how many ticks to wait, call this with the object's UUID; it
        ticks until the description changes or ``max_ticks`` is reached, then
        returns the before/after descriptions so you can decide what to do next.

        Does NOT consume the action-step budget.

        Args:
            uuid: UUID of the object to watch (e.g. the pot heating on the stove).
            max_ticks: Safety cap on how many ticks to wait (default 12, max 30).
            agent_idx: The agent index (default 0).
        Returns:
            ``status`` 'success' with ``changed`` (bool), ``ticks_waited``,
            ``initial_description``, ``current_description``, and a compact
            ``observation``. ``changed`` is False if the cap was hit or the
            object was not visible.
        """
        try:
            uuid = int(uuid)
        except (TypeError, ValueError):
            return {"status": "error", "message": f"uuid must be an integer, got {uuid!r}"}
        try:
            max_ticks = max(1, min(int(max_ticks), 30))
        except (TypeError, ValueError):
            max_ticks = 12
        try:
            agent_idx = int(agent_idx)
        except (TypeError, ValueError):
            agent_idx = 0

        initial = self._find_object_description(uuid, agent_idx)
        ticks = 0
        changed = False
        current = initial
        for _ in range(max_ticks):
            self.env.tick_environment()
            ticks += 1
            current = self._find_object_description(uuid, agent_idx)
            if current != initial:
                changed = True
                break

        is_task_completed = self.env.is_tasks_complete()
        if is_task_completed and tool_context:
            tool_context.state["dw_task_completed"] = True
        obs = self.env.get_observation(agentIdx=agent_idx, apply_gating=True)
        print(f"[WAIT_UNTIL_CHANGE] uuid={uuid} ticks={ticks} changed={changed} '{initial}' -> '{current}'")
        return {
            "status": "success",
            "uuid": uuid,
            "changed": changed,
            "ticks_waited": ticks,
            "initial_description": initial,
            "current_description": current,
            "observation": _compact_observation(obs),
            "is_task_completed": is_task_completed,
        }

    def get_observation(
        self, agent_idx: int = 0, tool_context: Optional[ToolContext] = None
    ) -> dict[str, Any]:
        """Get the current observation for the specified agent index.
        Args:
            agent_idx: The index of the agent for which to retrieve the observation.
        Returns:
            A dictionary of the outcome:
            On success: status is 'success' and includes current observation for the specified agent.
            On failure: status is 'error' and includes an error message.
        """
        try:
            agent_idx = int(agent_idx)
            obs = self.env.get_observation(agentIdx=agent_idx, apply_gating=True)
            obs_for_agent = dict(obs)
            obs_for_agent.pop("vision", None)
            return {"status": "success", "observation": obs_for_agent}
        except Exception as e:
            return {"status": "error", "message": str(e)}

    def perform_action_explained(
        self,
        action: str,
        arg1: Optional[Union[str, int, float, bool]] = None,
        arg2: Optional[Union[str, int, float, bool]] = None,
        agent_idx: int = 0,
        explanation: Optional[str] = None,
        tool_context: Optional[ToolContext] = None,
    ) -> dict[str, Any]:
        """
        Perform an action for the specified agent index.
        Args:
            action: The action to perform.
            arg1: Optional argument 1 for the action.
            arg2: Optional argument 2 for the action.
            agent_idx: The index of the agent for which to perform the action.
            explanation: explanation for why this action was chosen.
        Returns:
            A dictionary of the outcome:
            On success: status is 'success' and includes:
                - feedback from the environment after performing the action.
                - whether the task is completed after performing this action.
            On failure: status is 'error' and includes an error message.
        """
        try:
            agent_idx = int(agent_idx)
        except ValueError:
            return {
                "status": "error",
                "message": f"Invalid agent_idx: {agent_idx}. It must be an integer.",
            }

        action_kwargs = {"action": action, "arg1": arg1, "arg2": arg2}

        feedback = self.env.perform_action(agentIdx=agent_idx, action_kwargs=action_kwargs)
        self.env.tick_environment()

        is_task_completed = self.env.is_tasks_complete()
        if is_task_completed:
            if tool_context:
                tool_context.state["dw_task_completed"] = True
        return {
            "status": "success",
            "feedback": feedback,
            "is_task_completed": is_task_completed,
        }

    # region multi-api
    def perform_action_and_observe_multiple_agents(
        self,
        actions_dicts: list[dict[str, Any]],
        agent_indevies: List[int],
        explanation: Optional[str] = None,
        tool_context: Optional[ToolContext] = None,
    ) -> dict[str, Any]:
        """
        Perform actions for multiple agents in a single call and return their feedbacks, new observations, and task completion status.
        Args:
            agent_indevies: A list of agent indices for which to perform actions.
            actions_dicts: A list of dictionaries, each containing the action and its arguments for the corresponding agent index in agent_indices. Each dictionary should have the format:
                {
                    "action": "action_name",
                    "arg1": optional_arg1,
                    "arg2": optional_arg2
                }
            explanation: explanation for why these actions were chosen.
        Returns:
            A dictionary of the outcome:
            On success: status is 'success' and includes:
                - dictionary of feedbacks from the environment for each agent after performing their respective actions.
                - dictionary of new observations for each agent after performing their respective actions.
                - whether the task is completed after performing these actions.
            On failure: status is 'error' and includes an error message.
        """
        if len(agent_indevies) != len(actions_dicts):
            return {"error": "Length of agent_indices and actions_dicts must be the same."}

        try:
            agent_indevies = [int(idx) for idx in agent_indevies]
        except ValueError:
            return {
                "status": "error",
                "message": f"Invalid agent_idx in {agent_indevies}. All indices must be integers.",
            }

        feedbacks = {}
        observations = {}
        for agent_idx, action_kwargs in zip(agent_indevies, actions_dicts):
            agent_idx = cast(int, agent_idx)  # ensure agent_idx is an int
            fb = self.env.perform_action(agentIdx=agent_idx, action_kwargs=action_kwargs)
            feedbacks[f"agent_{agent_idx}"] = fb
            obs = self.env.get_observation(agentIdx=agent_idx, apply_gating=True)
            observations[f"agent_{agent_idx}"] = obs
        # NOTE tick once after performing all actions
        self.env.tick_environment()

        is_task_completed = self.env.is_tasks_complete()
        if is_task_completed:
            if tool_context:
                tool_context.state["dw_task_completed"] = True

        # add actions to action_history
        if tool_context:
            for agent_idx, action_kwargs in zip(agent_indevies, actions_dicts):
                tool_context.state.setdefault("action_history", []).append(
                    {
                        "action": action_kwargs.get("action"),
                        "arg1": action_kwargs.get("arg1"),
                        "arg2": action_kwargs.get("arg2"),
                        "agent_idx": agent_idx,
                        "explanation": explanation,
                        "success": feedbacks[f"agent_{agent_idx}"].get("success"),
                        "allowed": feedbacks[f"agent_{agent_idx}"].get("allowed"),
                        "feedback": feedbacks[f"agent_{agent_idx}"].get("feedbackMessage"),
                    }
                )

        return {
            "status": "success",
            "feedbacks": feedbacks,
            "observations": observations,
            "is_task_completed": is_task_completed,
        }

    def perfom_action_explained_multiple_agents(
        self,
        actions_dicts: list[dict[str, Any]],
        agent_indevies: List[int],
        explanation: Optional[str] = None,
        tool_context: Optional[ToolContext] = None,
    ) -> dict[str, Any]:
        """
        Perform actions for multiple agents in a single call.
        Args:
            agent_indevies: A list of agent indices for which to perform actions.
            actions_dicts: A list of dictionaries, each containing the action and its arguments for the corresponding agent index in agent_indices. Each dictionary should have the format:
                {
                    "action": "action_name",
                    "arg1": optional_arg1,
                    "arg2": optional_arg2
                }
            explanation: explanation for why these actions were chosen.
        Returns:
            A dictionary of the outcome:
            On success: status is 'success' and includes:
                - dictionary of feedbacks from the environment for each agent after performing their respective actions.
                - whether the task is completed after performing these actions.
            On failure: status is 'error' and includes an error message.
        """
        if len(agent_indevies) != len(actions_dicts):
            return {"error": "Length of agent_indices and actions_dicts must be the same."}

        try:
            agent_indevies = [int(idx) for idx in agent_indevies]
        except ValueError:
            return {
                "status": "error",
                "message": f"Invalid agent_idx in {agent_indevies}. All indices must be integers.",
            }

        feedbacks = {}
        for agent_idx, action_kwargs in zip(agent_indevies, actions_dicts):
            agent_idx = cast(int, agent_idx)  # ensure agent_idx is an int
            fb = self.env.perform_action(agentIdx=agent_idx, action_kwargs=action_kwargs)
            feedbacks[f"agent_{agent_idx}"] = fb
        # NOTE tick once after performing all actions
        self.env.tick_environment()

        is_task_completed = self.env.is_tasks_complete()
        if is_task_completed:
            if tool_context:
                tool_context.state["dw_task_completed"] = True

        return {
            "status": "success",
            "feedbacks": feedbacks,
            "is_task_completed": is_task_completed,
        }

    def list_observation_sections(self) -> dict[str, Any]:
        """List all observation sections that can be queried with get_observation_section.
        Returns:
            A dictionary with a list of available section names.
        """
        return {"status": "success", "sections": self._observation_sections}

    def get_observation_section(self, section_name: str, agent_idx: int = 0) -> dict[str, Any]:
        """Get a specific section of the current observation for the given agent.
        Args:
            section_name: Name of the section to retrieve. Use list_observation_sections
                          to see all available options.
            agent_idx: The index of the agent (default: 0).
        Returns:
            A dictionary with the section data on success, or an error message.
        """
        if section_name not in self._observation_sections:
            return {
                "status": "error",
                "message": f"Unknown section '{section_name}'. Available: {self._observation_sections}",
            }
        try:
            agent_idx = int(agent_idx)
        except (ValueError, TypeError):
            return {"status": "error", "message": f"Invalid agent_idx: {agent_idx}"}
        obs = self.env.get_observation(agentIdx=agent_idx, apply_gating=True)
        ui = obs.get("ui", {})
        data = obs.get("errors", []) if section_name == "errors" else ui.get(section_name)
        print(f"[OBSERVE] {section_name}")
        return {"status": "success", "section": section_name, "data": data}
