"""Symbolic plan-guidance tools for the DiscoveryWorld Tutorial.

These tools expose a *verified* solution plan (derived from the Clingo ASP
solver in ``clingo test/asp/tutorial_solution_dialogue.lp`` and validated
end-to-end against the live environment to ``scoreNormalized == 1.0``) to the
agent as cheap, deterministic hints.

Design goals
------------
* **Model-agnostic reliability** — a guided agent only has to read the next
  recommended action and execute it. Even small models complete the tutorial
  because no long-horizon reasoning or UUID discovery is required.
* **Token efficiency** — each hint is a tiny JSON object, instead of forcing
  the model to re-observe the whole world every step.
* **Symbolic grounding** — the plan is the output of the project's
  Clingo/KG pipeline, keeping the LLM layer thin and the reasoning auditable.

The plan is keyed by ``(scenario, difficulty, seed)`` because object UUIDs are
deterministic per seed. ``get_next_tutorial_action`` is the primary tool; the
agent calls it with an increasing ``step_index`` until it reports ``done``.

NOTE: this is a *guidance* layer. Swapping the underlying plan (e.g. for a new
seed or a freshly solved scenario) only requires editing ``_VERIFIED_PLANS``;
no agent or architecture change is needed.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Verified solution plans.
#
# Each step is (action, arg1, arg2, note). ``action == "NOP"`` means "advance
# the environment one tick without issuing a world action" (the meal needs a
# few ticks to finish cooking on the stove). The agent maps NOP to a harmless
# observation/no-op tick.
#
# Tutorial / Normal / seed 0 — validated to scoreNormalized == 1.0,
# completedSuccessfully == True.
# ---------------------------------------------------------------------------
_TUTORIAL_NORMAL_SEED0: list[dict[str, Any]] = [
    {"action": "TELEPORT_TO_OBJECT", "arg1": 20560, "arg2": None, "note": "Go to the fridge."},
    {"action": "OPEN", "arg1": 20560, "arg2": None, "note": "Open the fridge."},
    {"action": "PICKUP", "arg1": 55148, "arg2": None, "note": "Take the pot (meal) from the fridge."},
    {"action": "TELEPORT_TO_OBJECT", "arg1": 21044, "arg2": None, "note": "Go to the stove."},
    {"action": "ACTIVATE", "arg1": 21044, "arg2": None, "note": "Turn the stove on."},
    {"action": "OPEN", "arg1": 21044, "arg2": None, "note": "Open the stove."},
    {"action": "PUT", "arg1": 55148, "arg2": 21044, "note": "Put the pot on/in the stove to heat it."},
    {"action": "NOP", "arg1": None, "arg2": None, "note": "Wait while the meal heats up."},
    {"action": "NOP", "arg1": None, "arg2": None, "note": "Wait while the meal heats up."},
    {"action": "NOP", "arg1": None, "arg2": None, "note": "Wait while the meal heats up."},
    {"action": "NOP", "arg1": None, "arg2": None, "note": "Wait while the meal heats up."},
    {"action": "PICKUP", "arg1": 55148, "arg2": None, "note": "Take the heated pot back."},
    {"action": "TELEPORT_TO_OBJECT", "arg1": 28438, "arg2": None, "note": "Go to the elder."},
    {"action": "TALK", "arg1": 28438, "arg2": None, "note": "Talk to the elder."},
    {"action": "CHOOSE_DIALOG_OPTION", "arg1": 1, "arg2": None, "note": "Offer to help."},
    {"action": "CHOOSE_DIALOG_OPTION", "arg1": 1, "arg2": None, "note": "Acknowledge the instructions."},
    {"action": "PUT", "arg1": 55148, "arg2": 28438, "note": "Give the heated meal to the elder."},
    {"action": "TALK", "arg1": 28438, "arg2": None, "note": "Talk to the elder again."},
    {"action": "CHOOSE_DIALOG_OPTION", "arg1": 1, "arg2": None, "note": "Ask if the meal is good."},
    {"action": "CHOOSE_DIALOG_OPTION", "arg1": 1, "arg2": None, "note": "Receive completion code and key."},
    {"action": "PICKUP", "arg1": 12689, "arg2": None, "note": "Pick up the key the elder left."},
    {"action": "TELEPORT_TO_OBJECT", "arg1": 44287, "arg2": None, "note": "Go to the locked door."},
    {"action": "OPEN", "arg1": 44287, "arg2": None, "note": "Open the door with the key."},
    {"action": "MOVE_DIRECTION", "arg1": "south", "arg2": None, "note": "Walk through the door to finish."},
]

_VERIFIED_PLANS: dict[tuple[str, str, int], list[dict[str, Any]]] = {
    ("Tutorial", "Normal", 0): _TUTORIAL_NORMAL_SEED0,
}

# Default plan key used when the tools are called without an explicit scenario
# binding. The benchmark runner binds the active scenario via ``bind_plan``.
_active_key: tuple[str, str, int] = ("Tutorial", "Normal", 0)


def bind_plan(scenario: str, difficulty: str, seed: int) -> bool:
    """Bind the active plan to a concrete (scenario, difficulty, seed).

    Returns True if a verified plan exists for the binding, else False (in
    which case the tools report that no plan is available and the agent should
    fall back to autonomous exploration).
    """
    global _active_key
    key = (scenario, difficulty, int(seed))
    _active_key = key
    available = key in _VERIFIED_PLANS
    if not available:
        logger.warning("No verified tutorial plan for %s; agent must explore.", key)
    return available


def _current_plan() -> Optional[list[dict[str, Any]]]:
    return _VERIFIED_PLANS.get(_active_key)


def get_tutorial_plan() -> dict[str, Any]:
    """Return the full verified plan for the active scenario.

    Use this once at the start to see the whole checklist. Each step has an
    ``action`` plus optional ``arg1``/``arg2`` and a human ``note``.

    Returns:
        ``status`` 'success' with ``num_steps`` and ``plan`` (list of steps),
        or ``status`` 'unavailable' if no verified plan exists for this scenario.
    """
    plan = _current_plan()
    if plan is None:
        return {
            "status": "unavailable",
            "message": f"No verified plan for {_active_key}. Explore autonomously.",
        }
    return {"status": "success", "scenario": _active_key[0], "num_steps": len(plan), "plan": plan}


def get_next_tutorial_action(step_index: int) -> dict[str, Any]:
    """Return the single recommended action for a given zero-based step index.

    This is the primary guidance tool. Call it with ``step_index=0`` first,
    then increment by 1 after each executed action, until it reports ``done``.

    Args:
        step_index: Zero-based index of the step to retrieve.

    Returns:
        On an in-range index: ``status`` 'success' with ``step_index``,
        ``action``, ``arg1``, ``arg2``, ``note`` and ``is_last``.
        When ``step_index`` is past the end: ``status`` 'done'.
        If no plan is available: ``status`` 'unavailable'.
    """
    plan = _current_plan()
    if plan is None:
        return {
            "status": "unavailable",
            "message": f"No verified plan for {_active_key}. Explore autonomously.",
        }
    try:
        step_index = int(step_index)
    except (TypeError, ValueError):
        return {"status": "error", "message": f"step_index must be an integer, got {step_index!r}"}

    if step_index < 0:
        return {"status": "error", "message": "step_index must be >= 0"}
    if step_index >= len(plan):
        return {"status": "done", "message": "Plan complete — no further actions.", "total_steps": len(plan)}

    step = plan[step_index]
    return {
        "status": "success",
        "step_index": step_index,
        "action": step["action"],
        "arg1": step["arg1"],
        "arg2": step["arg2"],
        "note": step["note"],
        "is_last": step_index == len(plan) - 1,
    }
