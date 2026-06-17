"""Default Knowledge Graph encoder.

Mirrors the original hardcoded behaviour from ``kg_dw_interface.py``:
- Creates ``Agent``, ``Object``, ``Step``, ``Location``, ``Action`` nodes
- Links objects to steps via ``LAST_SEEN_AT_STEP``
- Links inventory via ``HAS``
- Records actions with feedback
"""

import json
from typing import Any, Optional

from saged.knowledge_graph.encoders.base import BaseKGEncoder
from saged.benchmarks.discovery_world.utils import get_all_nearby_objects, get_all_known_objects


class DefaultEncoder(BaseKGEncoder):
    """Default DiscoveryWorld KG encoder — stores full observation state."""

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------

    def ensure_schema(self, graph_store: Any) -> None:
        constraints = [
            ("object_uuid_unique", "Object", "uuid"),
            ("agent_uuid_unique", "Agent", "uuid"),
            ("step_step_id_unique", "Step", "step_id"),
            ("location_name_unique", "Location", "name"),
        ]
        indexes = [
            ("object_name_idx", "Object", "name"),
            ("agent_name_idx", "Agent", "name"),
            ("action_name_idx", "Action", "name"),
            ("action_step_id_idx", "Action", "step_id"),
        ]
        for name, label, prop in constraints:
            graph_store._run(
                f"CREATE CONSTRAINT {name} IF NOT EXISTS FOR (n:{label}) REQUIRE n.{prop} IS UNIQUE"
            )
        for name, label, prop in indexes:
            graph_store._run(f"CREATE INDEX {name} IF NOT EXISTS FOR (n:{label}) ON (n.{prop})")

    def encode_teleport_locations(self, graph_store: Any, locations: dict[str, Any]) -> None:
        for loc_name, coords in locations.items():
            graph_store.merge_node(
                "Location", loc_name, {"name": loc_name, "coordinates": json.dumps(coords)}
            )

    # ------------------------------------------------------------------
    # Observations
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
        step = step_idx or ui.get("world_steps", -1)
        agent_name = f"Player_{agent_api_idx}"

        # Agent node
        graph_store.merge_node(
            "Agent",
            str(agent_uuid),
            {"name": agent_name, "api_idx": agent_api_idx, "uuid": agent_uuid},
        )

        # Step node
        graph_store.merge_node("Step", str(step), {"step_id": step})

        # Agent -> Step
        graph_store.set_single_target_relationship(
            "Agent", str(agent_uuid), "LAST_SEEN_AT_STEP", "Step", str(step)
        )

        # All known objects (inventory + accessible + nearby)
        all_known_objects = get_all_known_objects(observation)
        inv_objects = ui.get("inventoryObjects", [])
        # nearby_objects = get_all_nearby_objects(observation)
        # accessible_objects = ui.get("accessibleEnvironmentObjects", [])

        for obj in all_known_objects:
            graph_store.merge_node(
                "Object",
                str(obj["uuid"]),
                {
                    "name": obj["name"],
                    "uuid": obj["uuid"],
                    "description": obj.get("description", ""),
                },
            )
            graph_store.set_single_target_relationship(
                "Object", str(obj["uuid"]), "LAST_SEEN_AT_STEP", "Step", str(step)
            )

        # Inventory -> HAS -> Agent
        for obj in inv_objects:
            graph_store.merge_relationship(
                "Agent", str(agent_uuid), "HAS", "Object", str(obj["uuid"])
            )

        # Nearby agents
        nearby_agents = ui.get("nearbyAgents", {}).get("list_of_agents", {})
        for agent_key in nearby_agents.keys():
            name = agent_key.split(" uuid ")[0]
            uuid = agent_key.split(" uuid ")[1]
            graph_store.merge_node(
                "Agent", str(uuid), {"name": name, "api_idx": None, "uuid": uuid}
            )
            graph_store.set_single_target_relationship(
                "Agent", str(uuid), "LAST_SEEN_AT_STEP", "Step", str(step)
            )

    # ------------------------------------------------------------------
    # Actions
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
        step = step_idx if step_idx is not None else -1

        action_uid = f"{step}:{agent_api_idx}:{action_name}"

        feedback = feedback or {}
        feedback_message = feedback.get("feedbackMessage") or json.dumps(feedback.get("errors", []))
        success = feedback.get("success")
        allowed = feedback.get("allowed")

        graph_store.merge_node("Step", str(step), {"step_id": step})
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
        graph_store.merge_relationship("Action", action_uid, "AT_STEP", "Step", str(step))

        # Link to agent
        if agent_api_idx is not None:
            rows = graph_store._run(
                "MATCH (a:Agent) WHERE a.api_idx = $api_idx RETURN a.uid AS uid LIMIT 1",
                {"api_idx": agent_api_idx},
            )
            if rows:
                agent_uid = rows[0]["uid"]
                graph_store.merge_relationship(
                    "Agent", agent_uid, "TOOK_ACTION", "Action", action_uid
                )

        # Link to acted-on objects / locations
        for arg in [arg1, arg2]:
            if isinstance(arg, int):
                graph_store.merge_relationship("Action", action_uid, "ACTED_ON", "Object", str(arg))
            elif isinstance(arg, str) and action_name == "TELEPORT_TO_LOCATION":
                graph_store.merge_relationship("Action", action_uid, "ACTED_ON", "Location", arg)
