"""End-to-end (LLM-free) verification of the plan-guided tutorial pipeline.

This drives the real DiscoveryWorld environment through exactly the same tools
the ``dw_tutorial_guide`` agent uses (``get_next_tutorial_action`` +
``perform_action_and_observe_compact`` + ``wait_tick``) and asserts the
Tutorial is solved (scoreNormalized == 1.0, completedSuccessfully). It also
checks that the compact observation is dramatically smaller than the full one.

Because no LLM is involved, this is a deterministic regression test for the
plan + tools data path. It is skipped automatically if ``discoveryworld`` is
not installed.
"""

import json
import os
from pathlib import Path

import pytest

discoveryworld = pytest.importorskip("discoveryworld")

from saged.agents.tools.discovery_world import DiscoveryWorldToolset, _compact_observation
from saged.agents.tools.tutorial_plan import bind_plan, get_next_tutorial_action
from saged.benchmarks.discovery_world.dw_api import DWEnvAPI
from saged.benchmarks.discovery_world.config import GateConfig

_GATE_PATH = Path(__file__).resolve().parents[3] / "experiments/dw_test/example_gate_config.json"


def _make_env(tmp_path) -> DWEnvAPI:
    gate = GateConfig.from_dict(json.loads(_GATE_PATH.read_text()))
    # run inside a writable temp cwd so frame files can be cleaned up
    os.chdir(tmp_path)
    env = DWEnvAPI(gate, threadID=42)
    assert env.load_scenario("Tutorial", "Normal", seed=0, num_user_agents=1)
    return env


def test_guided_plan_completes_tutorial(tmp_path):
    env = _make_env(tmp_path)
    bind_plan("Tutorial", "Normal", 0)
    toolset = DiscoveryWorldToolset(env=env, max_actions=None, tool_filter=None)

    compact_sizes, full_sizes = [], []
    step_index = 0
    for _ in range(100):  # generous upper bound; plan is ~24 steps
        nxt = get_next_tutorial_action(step_index)
        if nxt["status"] == "done":
            break
        assert nxt["status"] == "success", nxt
        action, arg1, arg2 = nxt["action"], nxt["arg1"], nxt["arg2"]

        if action == "NOP":
            res = toolset.wait_tick(ticks=1)
        else:
            res = toolset.perform_action_and_observe_compact(
                action=action, arg1=arg1, arg2=arg2, explanation=nxt["note"]
            )
        assert res["status"] == "success", res

        compact_sizes.append(len(json.dumps(res["observation"])))
        full = env.get_observation(0, apply_gating=True)
        full.pop("vision", None)
        full_sizes.append(len(json.dumps(full)))

        if res.get("is_task_completed"):
            break
        step_index += 1

    scorecard = env.get_task_scorecard()[0]
    assert scorecard["scoreNormalized"] == 1.0, scorecard
    assert scorecard["completedSuccessfully"] is True, scorecard

    # Token-efficiency assertion: compact obs must be far smaller than full obs.
    avg_compact = sum(compact_sizes) / len(compact_sizes)
    avg_full = sum(full_sizes) / len(full_sizes)
    assert avg_compact < avg_full * 0.5, (avg_compact, avg_full)


def test_compact_observation_drops_heavy_fields():
    sample = {
        "ui": {
            "agentLocation": "Kitchen",
            "taskProgress": [{"taskName": "T", "description": "d", "completed": False}],
            "inventoryObjects": [{"uuid": 1, "name": "pot", "description": "a pot", "extra": "x" * 500}],
            "accessibleEnvironmentObjects": [{"uuid": 2, "name": "stove", "description": "a stove"}],
            "nearbyObjects": {"objects": {"north": ["..." * 1000]}, "note": "x" * 2000},
            "Last_n_actions": [{"a": "b"} for _ in range(50)],
        }
    }
    compact = _compact_observation(sample)
    assert "nearbyObjects" not in compact
    assert "Last_n_actions" not in compact
    assert compact["inventoryObjects"][0] == {"uuid": 1, "name": "pot", "description": "a pot"}
    assert len(json.dumps(compact)) < len(json.dumps(sample)) / 2
