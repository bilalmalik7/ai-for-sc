"""tests for config: GateConfig, ActionGate, ObservationGate."""

import pytest

from saged.benchmarks.discovery_world.config import (
    ActionGate,
    GateConfig,
    ObservationGate,
)
from saged.benchmarks.discovery_world.dw_api import DWEnvAPI


# NOTE all gates work with stacked filtering logic, i.e. X passes only if both mode+tags and allow flags are satisfied.
# ActionGate
class TestActionGate:
    def test_blacklist_blocks(self):
        gate = ActionGate(filter_mode=0, filter_tags={"MOVE_DIRECTION"})
        assert gate.is_action_allowed("MOVE_DIRECTION")[0] is False
        assert gate.is_action_allowed("TELEPORT_LOCATION")[0] is True

    def test_whitelist_allows_only_listed(self):
        gate = ActionGate(filter_mode=1, filter_tags={"TELEPORT_LOCATION"})
        assert gate.is_action_allowed("TELEPORT_LOCATION")[0] is True
        assert gate.is_action_allowed("OPEN")[0] is False

    def test_feature_gates(self):
        gate = ActionGate(
            allow_teleport=True, allow_free_movement=False, allow_discovery_feed=False
        )
        gate.filter_mode = 1
        gate.filter_tags = {"TELEPORT_TO_LOCATION", "MOVE_DIRECTION", "OPEN"}

        assert gate.is_action_allowed("DISCOVERY_FEED_GET_POST_BY_ID")[0] is False
        assert gate.is_action_allowed("MOVE_DIRECTION")[0] is False
        assert gate.is_action_allowed("TELEPORT_TO_LOCATION")[0] is True
        assert gate.is_action_allowed("OPEN")[0] is True

    def test_from_and_to_dict_initialization(self):
        gate = ActionGate(filter_mode=1, filter_tags={"OPEN"}, allow_teleport=False)
        restored = ActionGate.from_dict(gate.to_dict())
        assert restored.filter_tags == {"OPEN"}
        assert restored.allow_teleport is False


# ObservationGate
class TestObservationGate:
    @pytest.fixture
    def obs(self):
        dw = DWEnvAPI()
        assert dw.load_tutorial()  # load any scenario to get a sample observation structure
        obs = dw.get_observation(0)
        return obs

    def test_filters_vision_and_errors_ui(self, obs):
        gate_all_out = ObservationGate(include_vision=False, include_errors=False, include_ui=False)
        gat_all_in = ObservationGate(include_vision=True, include_errors=True, include_ui=True)
        filtered_out = gate_all_out.filter_observation(obs)
        filtered_in = gat_all_in.filter_observation(obs)
        assert "vision" in obs and "vision" in filtered_in and "vision" not in filtered_out
        assert "errors" in obs and "errors" in filtered_in and "errors" not in filtered_out
        assert "ui" in obs and "ui" in filtered_in and "ui" not in filtered_out
        assert filtered_in["vision"] == obs["vision"]
        assert filtered_in["errors"] == obs["errors"]
        assert filtered_in["ui"] == obs["ui"]

    def test_filters_ui_fields(self, obs):
        gate = ObservationGate(
            include_vision=False,
            include_errors=False,
            include_ui=True,
            filter_mode=0,  # blacklist
            filter_tags={"discoveryFeed", "nearbyObjects"},
        )
        filtered = gate.filter_observation(obs)
        assert "discoveryFeed" in obs["ui"] and "nearbyObjects" in obs["ui"]
        assert "discoveryFeed" not in filtered["ui"] and "nearbyObjects" not in filtered["ui"]

    def test_nearby_distance_filter(self, obs):
        gate = ObservationGate(max_distance_nearby_objects=2)
        filtered = gate.filter_observation(obs)
        north = filtered["ui"]["nearbyObjects"]["objects"]["north"]
        assert all(obj["distance"] <= 2 for obj in north)

    def test_max_n_last_actions(self):
        n = 4
        gate = ObservationGate(max_n_last_actions=4)
        # perform n + 1 actions to ensure we have more than n in the history
        dw = DWEnvAPI()
        dw.load_tutorial()
        for i in range(n + 1):
            dw.perform_action(0, {"action": "TELEPORT_TO_LOCATION", "arg1": "Kitchen"})
            dw.tick_environment()
        dw.set_gate_config(GateConfig(observation_gate=gate))
        obs = dw.get_observation(0, apply_gating=True)
        filtered = gate.filter_observation(obs)
        assert len(filtered["ui"]["Last_n_actions"]) == n
        dw.gate_config.observation_gate.max_n_last_actions = -1  # type: ignore
        filtered_all = gate.filter_observation(obs)
        assert len(filtered_all["ui"]["Last_n_actions"]) == len(obs["ui"]["Last_n_actions"])

    def test_roundtrip_dict(self):
        gate = ObservationGate(include_vision=True, max_distance_nearby_objects=5)
        restored = ObservationGate.from_dict(gate.to_dict())
        assert restored.include_vision is True
        assert restored.max_distance_nearby_objects == 5


# GateConfig
class TestGateConfig:
    def test_roundtrip_dict(self):
        cfg = GateConfig(
            action_gate=ActionGate(filter_mode=1, filter_tags={"OPEN"}),
            observation_gate=ObservationGate(max_distance_nearby_objects=5),
        )
        restored = GateConfig.from_dict(cfg.to_dict())
        assert restored.action_gate.filter_tags == {"OPEN"}
        assert restored.observation_gate.max_distance_nearby_objects == 5
