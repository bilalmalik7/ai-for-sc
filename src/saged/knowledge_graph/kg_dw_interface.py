import json
from typing import Optional

from saged.knowledge_graph.graph_store import Neo4jGraphStore

# from saged.knowledge_graph.schemas.schema_demo import *
from saged.benchmarks.discovery_world.utils import get_all_nearby_objects, get_all_known_objects


def encode_observation_to_kg(g: Neo4jGraphStore, obs: dict, step_idx: Optional[int] = None):
    # NOTE step_idx is tmp for dev/test
    ui = obs["ui"]
    agent_uuid = ui.get("agent_uuid", "agent_1")
    agent_api_idx = ui.get("agent_api_idx", -1)
    step = step_idx or ui.get("world_steps", -1)
    agent_name = f"Player_{agent_api_idx}"

    # add agent node
    g.merge_node(
        "Agent", str(agent_uuid), {"name": agent_name, "api_idx": agent_api_idx, "uuid": agent_uuid}
    )
    # add step node
    g.merge_node("Step", str(step), {"step_id": step})
    # relate agent to location and step
    # g.merge_relationship("Agent", str(agent_uuid), "SEEN_AT_STEP", "Step", str(step))
    g.set_single_target_relationship(
        "Agent", str(agent_uuid), "LAST_SEEN_AT_STEP", "Step", str(step)
    )

    # add inventory objects and relationships
    inv_objects = ui.get("inventoryObjects", [])
    accessible_objects = ui.get("accessibleEnvironmentObjects", [])
    nearby_objects = get_all_nearby_objects(obs)
    all_known_objects = get_all_known_objects(obs)  # all unique from inv, accessible, nearby

    # add nodes for all known objects and relate them to this step (SEEN_AT_STEP)
    for obj in all_known_objects:
        g.merge_node(
            "Object",
            str(obj["uuid"]),
            {"name": obj["name"], "uuid": obj["uuid"], "description": obj.get("description", "")},
        )
        # g.merge_relationship("Object", str(obj["uuid"]), "SEEN_AT_STEP", "Step", str(step))
        g.set_single_target_relationship(
            "Object", str(obj["uuid"]), "LAST_SEEN_AT_STEP", "Step", str(step)
        )

    # for inventory objects, add HAS relationship to agent
    for obj in inv_objects:
        g.merge_relationship("Agent", str(agent_uuid), "HAS", "Object", str(obj["uuid"]))

    # add nearby agents
    nearby_agents = ui.get("nearbyAgents", {}).get("list_of_agents", {})
    for agent_key in nearby_agents.keys():
        name = agent_key.split(" uuid ")[0]
        uuid = agent_key.split(" uuid ")[1]
        g.merge_node("Agent", str(uuid), {"name": name, "api_idx": None, "uuid": uuid})
        # g.merge_relationship("Agent", str(uuid), "LAST_SEEN_AT_STEP", "Step", str(step))
        g.set_single_target_relationship("Agent", str(uuid), "LAST_SEEN_AT_STEP", "Step", str(step))


def encode_action_to_kg(
    g: Neo4jGraphStore,
    action: dict,
    feedback: Optional[dict] = None,
    step_idx: Optional[int] = None,
):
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

    g.merge_node("Step", str(step), {"step_id": step})
    g.merge_node(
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
    g.merge_relationship("Action", action_uid, "AT_STEP", "Step", str(step))

    if agent_api_idx is not None:
        rows = g._run(
            "MATCH (a:Agent) WHERE a.api_idx = $api_idx RETURN a.uid AS uid LIMIT 1",
            {"api_idx": agent_api_idx},
        )
        if rows:
            agent_uid = rows[0]["uid"]
            g.merge_relationship("Agent", agent_uid, "TOOK_ACTION", "Action", action_uid)

    for arg in [arg1, arg2]:
        if isinstance(arg, int):
            g.merge_relationship("Action", action_uid, "ACTED_ON", "Object", str(arg))
        elif isinstance(arg, str) and action_name == "TELEPORT_TO_LOCATION":
            g.merge_relationship("Action", action_uid, "ACTED_ON", "Location", arg)


def encode_tp_locations_to_kg(g: Neo4jGraphStore, tp_locations: dict):
    for loc_name, coords in tp_locations.items():
        g.merge_node("Location", loc_name, {"name": loc_name, "coordinates": json.dumps(coords)})


def ensure_schema(g: Neo4jGraphStore) -> None:
    constraints = [
        # ("object_uid_unique", "Object", "uid"),
        # ("agent_uid_unique", "Agent", "uid"),
        # ("location_uid_unique", "Location", "uid"),
        # ("step_uid_unique", "Step", "uid"),
        # ("mechanism_uid_unique", "Mechanism", "uid"),
        # ("concept_uid_unique", "Concept", "uid"),
        # ("action_uid_unique", "Action", "uid"),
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
        g._run(f"CREATE CONSTRAINT {name} IF NOT EXISTS FOR (n:{label}) REQUIRE n.{prop} IS UNIQUE")

    for name, label, prop in indexes:
        g._run(f"CREATE INDEX {name} IF NOT EXISTS FOR (n:{label}) ON (n.{prop})")
