import json
from typing import Any, Optional

from saged.knowledge_graph.encoders.base import BaseKGEncoder
from saged.benchmarks.discovery_world import DWEnvAPI
from saged.benchmarks.discovery_world.utils import get_all_nearby_objects, get_all_known_objects


class MzKgEncoder(BaseKGEncoder):
    """
    Structured KG encoder following DefaultEncoder architecture,
    but extended with richer semantics (actions, valid actions, events).
    """

    # ------------------------------------------------------------------
    # OBSERVATIONS (STATE ENCODING)
    # ------------------------------------------------------------------

    def encode_observation(
        self,
        graph_store: Any,
        observation: dict[str, Any],
        step_idx: Optional[int] = None,
    ) -> None:

        ui = observation["ui"]

        agent_uuid = ui.get("agent_uuid", "agent_1")
        agent_api_idx = ui.get("agent_api_idx", -1)
        step = str(step_idx or ui.get("world_steps", 0))

        # -----------------------------
        # Agent node
        # -----------------------------
        graph_store.merge_node(
            "Agent",
            str(agent_uuid),
            {
                "name": f"Player_{agent_api_idx}",
                "api_idx": agent_api_idx,
                "uuid": agent_uuid,
            },
        )

        # -----------------------------
        # Step node
        # -----------------------------
        graph_store.merge_node(
            "Step",
            step,
            {"step_id": int(step)},
        )

        graph_store.set_single_target_relationship(
            "Agent", str(agent_uuid), "LAST_SEEN_AT_STEP", "Step", step
        )

        # -----------------------------
        # Objects (full world state)
        # -----------------------------
        all_known_objects = get_all_known_objects(observation)
        inv_objects = ui.get("inventoryObjects", [])

        for obj in all_known_objects:
            obj_id = str(obj["uuid"])

            graph_store.merge_node(
                "Object",
                obj_id,
                {
                    "name": obj["name"],
                    "uuid": obj["uuid"],
                    "description": obj.get("description", ""),
                },
            )

            graph_store.set_single_target_relationship(
                "Object", obj_id, "LAST_SEEN_AT_STEP", "Step", step
            )

        # Inventory
        for obj in inv_objects:
            graph_store.merge_relationship(
                "Agent", str(agent_uuid), "HAS", "Object", str(obj["uuid"])
            )

        # -----------------------------
        # Nearby agents
        # -----------------------------
        nearby_agents = ui.get("nearbyAgents", {}).get("list_of_agents", {})

        for agent_key in nearby_agents.keys():
            name = agent_key.split(" uuid ")[0]
            uuid = agent_key.split(" uuid ")[1]

            graph_store.merge_node(
                "Agent",
                str(uuid),
                {
                    "name": name,
                    "uuid": uuid,
                    "type": "external_agent",
                },
            )

            graph_store.set_single_target_relationship(
                "Agent", str(uuid), "LAST_SEEN_AT_STEP", "Step", step
            )

    # ------------------------------------------------------------------
    # ACTIONS (DYNAMICS + FEEDBACK)
    # ------------------------------------------------------------------

    def encode_action(
        self,
        graph_store: Any,
        action: dict[str, Any],
        feedback: Optional[dict[str, Any]] = None,
        step_idx: Optional[int] = None,
    ) -> None:

        action_name = action.get("action", "")
        arg1 = action.get("arg1")
        arg2 = action.get("arg2")

        agent_api_idx = action.get("agent_idx", -1)
        explanation = action.get("explanation", "")

        step = str(step_idx or -1)
        action_uid = f"{step}:{agent_api_idx}:{action_name}"

        feedback = feedback or {}
        feedback_message = feedback.get("feedbackMessage") or json.dumps(feedback.get("errors", []))
        success = feedback.get("success")
        allowed = feedback.get("allowed")

        # -----------------------------
        # Step node (ensure exists)
        # -----------------------------
        graph_store.merge_node("Step", step, {"step_id": int(step)})

        # -----------------------------
        # Action node
        # -----------------------------
        graph_store.merge_node(
            "Action",
            action_uid,
            {
                "name": action_name,
                "step_id": step,
                "arg1": json.dumps(arg1) if isinstance(arg1, (dict, list)) else arg1,
                "arg2": json.dumps(arg2) if isinstance(arg2, (dict, list)) else arg2,
                "api_idx": agent_api_idx,
                "explanation": explanation,
                "success": success,
                "allowed": allowed,
                "feedback": feedback_message,
            },
        )

        graph_store.merge_relationship(
            "Action", action_uid, "AT_STEP", "Step", step
        )

        # -----------------------------
        # Link to agent
        # -----------------------------
        if agent_api_idx is not None:
            rows = graph_store._run(
                "MATCH (a:Agent) WHERE a.api_idx = $api_idx RETURN a.uid AS uid LIMIT 1",
                {"api_idx": agent_api_idx},
            )

            if rows:
                graph_store.merge_relationship(
                    "Agent",
                    rows[0]["uid"],
                    "TOOK_ACTION",
                    "Action",
                    action_uid,
                )

        # -----------------------------
        # ACTED_ON edges
        # -----------------------------
        for arg in [arg1, arg2]:

            if isinstance(arg, int):
                graph_store.merge_relationship(
                    "Action",
                    action_uid,
                    "ACTED_ON",
                    "Object",
                    str(arg),
                )

            elif isinstance(arg, str) and action_name == "TELEPORT_TO_LOCATION":
                graph_store.merge_relationship(
                    "Action",
                    action_uid,
                    "ACTED_ON",
                    "Location",
                    arg,
                )