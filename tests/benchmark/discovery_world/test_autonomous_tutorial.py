"""LLM-free verification that the Tutorial is solvable *autonomously*.

Unlike ``test_tutorial_guided_plan`` (which replays a fixed Clingo plan), this
test uses NO hard-coded step list and NO hard-coded UUIDs. It drives the real
environment with a sense-act policy that:

  * navigates by named areas (TELEPORT_TO_LOCATION) and then approaches the
    specific object (TELEPORT_TO_OBJECT) using a uuid it *discovers by name*
    from the observation,
  * times the cooking step purely by observation via ``wait_until_change``
    (no magic tick count), and
  * resolves the elder / key / door dynamically.

It asserts the task is solved (score 1.0) AND that ``wait_until_change`` truly
detected the food becoming cooked. This is the property the autonomous agent
relies on, proven independently of any particular model.

Skipped automatically if ``discoveryworld`` is not installed.
"""

import json
import os
from pathlib import Path

import pytest

pytest.importorskip("discoveryworld")

from saged.agents.tools.discovery_world import DiscoveryWorldToolset
from saged.benchmarks.discovery_world.dw_api import DWEnvAPI
from saged.benchmarks.discovery_world.config import GateConfig

_GATE_PATH = Path(__file__).resolve().parents[3] / "experiments/dw_test/example_gate_config.json"


def _scan(env):
    obs = env.get_observation(0, apply_gating=True)
    ui = obs.get("ui", {})
    objs = []
    for grp in ("accessibleEnvironmentObjects", "inventoryObjects"):
        objs.extend(ui.get(grp, []) or [])
    nearby = (ui.get("nearbyObjects") or {}).get("objects") or {}
    if isinstance(nearby, dict):
        for direction_objs in nearby.values():
            objs.extend(direction_objs or [])
    return objs


def _find(env, sub):
    for o in _scan(env):
        text = f"{o.get('name', '')} {o.get('description', '')}".lower()
        if sub.lower() in text:
            return o.get("uuid")
    return None


def test_tutorial_solvable_autonomously(tmp_path):
    os.chdir(tmp_path)
    gate = GateConfig.from_dict(json.loads(_GATE_PATH.read_text()))
    env = DWEnvAPI(gate, threadID=88)
    assert env.load_scenario("Tutorial", "Normal", seed=0, num_user_agents=1)
    ts = DiscoveryWorldToolset(env=env, max_actions=None, tool_filter=None)

    def act(a, a1=None, a2=None):
        return ts.perform_action_and_observe_compact(a, a1, a2, explanation="auto")

    def approach(sub):
        uuid = _find(env, sub)
        if uuid is not None:
            act("TELEPORT_TO_OBJECT", uuid)
        return uuid

    # --- Kitchen: cook the meal ---
    act("TELEPORT_TO_LOCATION", "Kitchen")
    fridge = approach("fridge")
    assert fridge is not None
    act("OPEN", fridge)
    pot = _find(env, "pot")
    assert pot is not None, "meal/pot not discoverable after opening the fridge"
    act("PICKUP", pot)

    stove = approach("stove")
    assert stove is not None
    act("ACTIVATE", stove)
    act("OPEN", stove)
    act("PUT", pot, stove)

    # Observation-timed wait: no magic number, the world tells us when it's done.
    wait = ts.wait_until_change(uuid=pot)
    assert wait["changed"] is True, wait
    assert "cook" in str(wait["current_description"]).lower(), wait

    act("PICKUP", pot)

    # --- Elder: deliver meal, get code + key via dialog ---
    act("TELEPORT_TO_LOCATION", "Near Elder")
    elder = approach("elder")
    assert elder is not None
    act("TALK", elder)
    guard = 0
    while env.is_in_dialog(0) and guard < 8:
        act("CHOOSE_DIALOG_OPTION", 1)
        guard += 1
    act("PUT", pot, elder)
    act("TALK", elder)
    guard = 0
    while env.is_in_dialog(0) and guard < 8:
        act("CHOOSE_DIALOG_OPTION", 1)
        guard += 1

    key = _find(env, "key")
    assert key is not None
    act("PICKUP", key)

    # --- Front Door: open and exit ---
    act("TELEPORT_TO_LOCATION", "Front Door")
    door = approach("door")
    assert door is not None
    act("OPEN", door)
    act("MOVE_DIRECTION", "south")

    sc = env.get_task_scorecard()[0]
    assert sc["scoreNormalized"] == 1.0, sc
    assert sc["completedSuccessfully"] is True, sc
