"""Tests for the pluggable KG encoder system."""

import pytest

from saged.knowledge_graph.encoders.base import BaseKGEncoder
from saged.knowledge_graph.encoders import load_encoder, ENCODER_REGISTRY
from saged.knowledge_graph.encoders.default import DefaultEncoder


class MockGraphStore:
    """In-memory stand-in for Neo4jGraphStore — no DB needed."""

    def __init__(self):
        self.nodes = {}
        self.rels = []
        self.queries = []

    def merge_node(self, label, unique_id, properties=None):
        key = f"{label}:{unique_id}"
        props = dict(properties or {})
        props["uid"] = unique_id
        self.nodes[key] = props

    def merge_relationship(self, src_label, src_id, rel_type, tgt_label, tgt_id, properties=None):
        self.rels.append({
            "src": f"{src_label}:{src_id}",
            "rel": rel_type,
            "tgt": f"{tgt_label}:{tgt_id}",
            "props": properties or {},
        })

    def set_single_target_relationship(self, src_label, src_id, rel_type, tgt_label, tgt_id, properties=None):
        # Remove old rels of same type from this source
        self.rels = [r for r in self.rels if not (r["src"] == f"{src_label}:{src_id}" and r["rel"] == rel_type)]
        self.rels.append({
            "src": f"{src_label}:{src_id}",
            "rel": rel_type,
            "tgt": f"{tgt_label}:{tgt_id}",
            "props": properties or {},
        })

    def _run(self, cypher, parameters=None):
        self.queries.append((cypher, parameters or {}))
        return []


class MinimalEncoder(BaseKGEncoder):
    """Example custom encoder for testing."""

    def ensure_schema(self, graph_store):
        graph_store._run("CREATE (schema:Minimal)")

    def encode_observation(self, graph_store, observation, step_idx=None):
        ui = observation.get("ui", {})
        agent = ui.get("agent_uuid", "agent_1")
        graph_store.merge_node("Agent", agent, {"name": "TestAgent"})

    def encode_action(self, graph_store, action, feedback=None, step_idx=None):
        name = action.get("action", "")
        graph_store.merge_node("Action", name, {"name": name})

    def encode_teleport_locations(self, graph_store, locations):
        for loc in locations:
            graph_store.merge_node("Location", loc, {"name": loc})


# ---------------------------------------------------------------------------
# Loader tests
# ---------------------------------------------------------------------------


def test_load_default_encoder():
    enc = load_encoder("default")
    assert isinstance(enc, DefaultEncoder)


def test_load_by_dotted_path():
    enc = load_encoder("tests.knowledge_graph.encoders.test_encoders:MinimalEncoder")
    assert type(enc).__name__ == "MinimalEncoder"
    assert isinstance(enc, BaseKGEncoder)


def test_load_unregistered_name_raises():
    with pytest.raises((KeyError, ImportError)):
        load_encoder("definitely_not_registered_12345")


def test_load_non_encoder_class_raises():
    with pytest.raises(TypeError):
        # str is not a BaseKGEncoder subclass
        load_encoder("builtins:str")


# ---------------------------------------------------------------------------
# DefaultEncoder behaviour
# ---------------------------------------------------------------------------


def test_default_ensure_schema():
    store = MockGraphStore()
    enc = DefaultEncoder()
    enc.ensure_schema(store)
    assert len(store.queries) == 8  # 4 constraints + 4 indexes


def test_default_encode_teleport_locations():
    store = MockGraphStore()
    enc = DefaultEncoder()
    enc.encode_teleport_locations(store, {"Kitchen": [5, 10], "Lab": [1, 2]})
    assert "Location:Kitchen" in store.nodes
    assert "Location:Lab" in store.nodes


def test_default_encode_observation():
    store = MockGraphStore()
    enc = DefaultEncoder()
    obs = {
        "ui": {
            "agent_uuid": "uuid-1",
            "agent_api_idx": 0,
            "world_steps": 5,
            "inventoryObjects": [{"uuid": 101, "name": "Apple"}],
            "accessibleEnvironmentObjects": [],
            "nearbyAgents": {"list_of_agents": {}},
        }
    }
    enc.encode_observation(store, obs, step_idx=5)

    assert "Agent:uuid-1" in store.nodes
    assert "Step:5" in store.nodes
    assert "Object:101" in store.nodes
    # Agent should have LAST_SEEN_AT_STEP to Step:5
    agent_rels = [r for r in store.rels if r["src"] == "Agent:uuid-1"]
    assert any(r["rel"] == "LAST_SEEN_AT_STEP" and r["tgt"] == "Step:5" for r in agent_rels)
    # Inventory HAS relationship
    assert any(r["rel"] == "HAS" and r["tgt"] == "Object:101" for r in store.rels)


def test_default_encode_action():
    store = MockGraphStore()
    enc = DefaultEncoder()
    action = {
        "action": "PICKUP",
        "arg1": 101,
        "arg2": None,
        "agent_idx": 0,
        "explanation": "take the apple",
    }
    feedback = {"success": True, "feedbackMessage": "you picked up the apple"}
    enc.encode_action(store, action, feedback, step_idx=3)

    assert "Action:3:0:PICKUP" in store.nodes
    action_node = store.nodes["Action:3:0:PICKUP"]
    assert action_node["name"] == "PICKUP"
    assert action_node["success"] is True
    # Should link to Step:3
    assert any(r["rel"] == "AT_STEP" and r["tgt"] == "Step:3" for r in store.rels)
    # Should link to Object:101
    assert any(r["rel"] == "ACTED_ON" and r["tgt"] == "Object:101" for r in store.rels)


# ---------------------------------------------------------------------------
# MinimalEncoder behaviour
# ---------------------------------------------------------------------------


def test_minimal_encoder_end_to_end():
    store = MockGraphStore()
    enc = MinimalEncoder()

    enc.ensure_schema(store)
    assert any("Minimal" in q[0] for q in store.queries)

    enc.encode_observation(store, {"ui": {"agent_uuid": "a1"}}, step_idx=1)
    assert "Agent:a1" in store.nodes

    enc.encode_action(store, {"action": "MOVE"}, feedback={}, step_idx=1)
    assert "Action:MOVE" in store.nodes

    enc.encode_teleport_locations(store, ["Kitchen"])
    assert "Location:Kitchen" in store.nodes
