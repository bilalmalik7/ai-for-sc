"""Essential integration tests for DWEnvAPI."""

import pytest
from saged.benchmarks.discovery_world import DWEnvAPI, GateConfig, ActionGate, ObservationGate


@pytest.fixture(scope="module")
def api():
    dw = DWEnvAPI(threadID=9999)
    assert dw.load_tutorial()
    return dw


@pytest.fixture(scope="module")
def api_multi():
    dw = DWEnvAPI(threadID=9998)
    assert dw.load_scenario("Space Sick", "Normal", seed=0, num_user_agents=3)
    return dw


def test_get_observation(api):
    obs = api.get_observation(0)
    assert isinstance(obs, dict)
    assert "vision" in obs and "ui" in obs and "errors" in obs
    assert isinstance(obs["vision"], dict)
    assert isinstance(obs["ui"], dict)
    assert isinstance(obs["errors"], list)


def test_perform_action(api):
    actions = [
        {"action": "CHOOSE_DIALOG_OPTION", "arg1": 1},
        {"action": "TELEPORT_TO_OBJECT", "arg1": 28438},
        {"action": "ROTATE_DIRECTION", "arg1": "west"},
        {"action": "TALK", "arg1": 28438},
        {"action": "CHOOSE_DIALOG_OPTION", "arg1": 1},
        {"action": "CHOOSE_DIALOG_OPTION", "arg1": 1},
    ]
    for i, action in enumerate(actions):
        result = api.perform_action(0, action)
        api.tick_environment()
        print(f"\nAction {i}: {action}, Result: {result}")
        assert "success" in result and isinstance(result["success"], bool)
        if i == 0:
            assert result["success"] is False
        else:
            assert result["success"] is True


def test_add_and_remove_tp_locations():
    api = DWEnvAPI(threadID=9997)
    api.load_tutorial()
    new_location = "TestLocation"
    result_add = api.add_teleport_location(new_location, x=10, y=10)
    assert result_add is True
    locations = api.get_teleport_locations()
    assert new_location in locations
    # move to new location to verify it works
    api.tick_environment()
    result_teleport = api.perform_action(
        0, {"action": "TELEPORT_TO_LOCATION", "arg1": new_location}
    )
    api.tick_environment()
    assert result_teleport["success"] is True

    result_remove = api.remove_teleport_location(new_location)
    assert result_remove is True
    locations_after_removal = api.get_teleport_locations()
    assert new_location not in locations_after_removal
    result_teleport_after_removal = api.perform_action(
        0, {"action": "TELEPORT_TO_LOCATION", "arg1": new_location}
    )
    assert result_teleport_after_removal["success"] is False


def test_single_agent_ids(api):
    assert api.get_api_agents_ids() == [0]
    assert api.isUserAgent_from_idx(0) and not api.isNPC_from_idx(0)


def test_multi_agent_user_and_npc(api_multi):
    users = set(api_multi.get_api_agents_ids())
    npcs = set(api_multi.get_npc_agents_ids())
    assert len(users) == 3 and len(npcs) > 0
    assert users | npcs == set(api_multi.get_all_agents_ids())
    assert users & npcs == set()
