"""Run an LLM against a known DiscoveryWorld tutorial solution plan.

This is intentionally a sandbox diagnostic, not a benchmark entrypoint:
it gives the model the known solution one step at a time, asks it to emit
the next DiscoveryWorld action JSON, executes that action, and records where
copying/conversion/execution diverges from the plan.

Examples:
    python experiments/dw_test/solution_plan_llm_experiment.py --dry-run
    python experiments/dw_test/solution_plan_llm_experiment.py --mode symbolic --dry-run
    python experiments/dw_test/solution_plan_llm_experiment.py --mode direct
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

def configure_headless_runtime() -> None:
    cache_dir = REPO_ROOT / "clingo test/generated/dw/cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(cache_dir / "matplotlib"))
    os.environ.setdefault("XDG_CACHE_HOME", str(cache_dir / "xdg"))
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    os.environ.setdefault("SDL_AUDIODRIVER", "dummy")


configure_headless_runtime()

try:
    from dotenv import load_dotenv
except ModuleNotFoundError:
    load_dotenv = None

from google.genai import types  # noqa: E402

from saged.agents.config import get_default_model, get_llm_provider  # noqa: E402
from saged.agents.core import create_agent, run_agent, setup_logging  # noqa: E402
from saged.benchmarks.discovery_world import DWEnvAPI, GateConfig  # noqa: E402


DEFAULT_PLAN_PATH = REPO_ROOT / "clingo test/generated/tutorial_plan_dialogue_ordered.json"
DEFAULT_OUT_DIR = REPO_ROOT / "outputs/dw_test/solution_plan_llm"
WAIT_ACTIONS = {"WAIT", "NO_OP", "NOP", "TICK"}


def load_plan(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if "plan" not in data or not isinstance(data["plan"], list):
        raise ValueError(f"Plan file has no list-valued 'plan': {path}")
    return data


def load_gate_config(path: Path) -> GateConfig:
    with path.open("r", encoding="utf-8") as f:
        return GateConfig.from_dict(json.load(f))


def compact_scorecard(scorecard: list[dict[str, Any]]) -> dict[str, Any]:
    if not scorecard:
        return {}
    task = scorecard[0]
    return {
        "taskName": task.get("taskName"),
        "score": task.get("score"),
        "scoreNormalized": task.get("scoreNormalized"),
        "completed": task.get("completed"),
        "completedSuccessfully": task.get("completedSuccessfully"),
    }


def compact_observation(observation: dict[str, Any]) -> dict[str, Any]:
    ui = observation.get("ui", {})
    location = ui.get("agentLocation", {})
    dialog = ui.get("dialog_box") or ui.get("dialogBox") or ui.get("dialog")

    def compact_objects(objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            {
                "name": obj.get("name"),
                "uuid": obj.get("uuid"),
                "description": obj.get("description"),
            }
            for obj in objects[:12]
        ]

    return {
        "worldStep": observation.get("world_step") or ui.get("worldStep"),
        "location": {
            "name": location.get("name"),
            "directions_you_can_move": location.get("directions_you_can_move", []),
        },
        "inDialog": bool(dialog),
        "dialog": dialog,
        "accessibleEnvironmentObjects": compact_objects(
            ui.get("accessibleEnvironmentObjects", [])
        ),
        "inventoryObjects": compact_objects(ui.get("inventoryObjects", [])),
        "lastActions": ui.get("Last_n_actions", []),
    }


def normalize_action(action: Any) -> dict[str, Any] | None:
    if action is None:
        return None
    if not isinstance(action, dict):
        return {"_invalid": action}
    normalized = dict(action)
    name = normalized.get("action")
    if isinstance(name, str):
        normalized["action"] = name.upper()
        if normalized["action"] in WAIT_ACTIONS:
            return None
    if normalized.get("action") == "CHOOSE_DIALOG_OPTION":
        if "chosen_dialog_option_int" in normalized and "arg1" not in normalized:
            normalized["arg1"] = normalized.pop("chosen_dialog_option_int")
    return normalized


def actions_match(expected: dict[str, Any] | None, actual: dict[str, Any] | None) -> bool:
    return normalize_action(expected) == normalize_action(actual)


def parse_action_response(response: str) -> dict[str, Any] | None:
    text = response.strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return None


def expected_for_prompt(step: dict[str, Any]) -> dict[str, Any] | str:
    action = step.get("dw_action")
    return action if action is not None else {"action": "WAIT"}


def build_prompt(
    *,
    mode: str,
    observation_mode: str,
    plan_data: dict[str, Any],
    step: dict[str, Any],
    step_index: int,
    total_steps: int,
    previous_feedback: dict[str, Any] | None,
    scorecard: list[dict[str, Any]],
    observation: dict[str, Any] | None,
) -> str:
    alias_map = plan_data.get("alias_map", {})
    expected_action = expected_for_prompt(step)

    common = {
        "task": "Emit exactly the next DiscoveryWorld action JSON for the tutorial solution.",
        "rules": [
            "Return one JSON object only. No prose, no markdown.",
            "Use integer UUIDs exactly as given.",
            "For tick-only ASP steps, return {\"action\":\"WAIT\"}.",
            "Do not invent, reorder, or skip steps.",
            "CHOOSE_DIALOG_OPTION uses a dialog option number, not an NPC UUID.",
            "For every choose_dialog(self,elder,...) step in this tutorial, arg1 must be 1.",
        ],
        "step_index": step_index,
        "total_steps": total_steps,
        "symbolic_action": step.get("symbolic"),
        "previous_feedback": previous_feedback or {},
        "scorecard": compact_scorecard(scorecard),
    }

    if mode == "direct":
        payload = {
            **common,
            "mode": "direct_copy",
            "next_action_to_emit": expected_action,
        }
    else:
        payload = {
            **common,
            "mode": "symbolic_conversion",
            "alias_map": alias_map,
            "conversion_hints": {
                "move(self,obj)": {"action": "TELEPORT_TO_OBJECT", "arg1": "alias obj uuid"},
                "open(self,obj)": {"action": "OPEN", "arg1": "alias obj uuid"},
                "activate(self,obj)": {"action": "ACTIVATE", "arg1": "alias obj uuid"},
                "take(self,obj,container)": {
                    "action": "PICKUP",
                    "arg1": "alias obj uuid",
                },
                "put(self,obj,container)": {
                    "action": "PUT",
                    "arg1": "alias obj uuid",
                    "arg2": "alias container uuid",
                },
                "give(self,obj,npc)": {
                    "action": "PUT",
                    "arg1": "alias obj uuid",
                    "arg2": "alias npc uuid",
                },
                "talk(self,npc)": {"action": "TALK", "arg1": "alias npc uuid"},
                "choose_dialog(self,npc,option_name)": {
                    "action": "CHOOSE_DIALOG_OPTION",
                    "arg1": 1,
                    "note": "arg1 is the visible dialog option number. It is not the npc UUID.",
                },
                "exit_room(self)": {"action": "MOVE_DIRECTION", "arg1": "south"},
                "nop": {"action": "WAIT"},
            },
        }

    if observation_mode == "compact":
        payload["current_observation"] = compact_observation(observation or {})
    elif observation_mode == "score":
        payload["current_observation"] = {
            "worldStep": (observation or {}).get("world_step"),
            "inDialog": bool(
                ((observation or {}).get("ui", {}).get("dialog_box"))
                or ((observation or {}).get("ui", {}).get("dialogBox"))
            ),
        }

    return json.dumps(payload, indent=2, sort_keys=True)


def ensure_api_key(provider: str) -> None:
    if provider == "kisski" and not os.environ.get("KISSKI_API_KEY"):
        raise RuntimeError("KISSKI_API_KEY is not set. Add it to .env or export it.")
    if provider == "gemini" and not os.environ.get("GOOGLE_API_KEY"):
        raise RuntimeError("GOOGLE_API_KEY is not set. Add it to .env or export it.")


def make_agent(provider: str | None, model: str | None):
    return create_agent(
        name="dw_solution_plan_executor",
        provider=provider,
        model=model,
        description="Copies or converts a known DiscoveryWorld solution plan into action JSON.",
        instruction=(
            "You execute a supplied DiscoveryWorld tutorial solution plan. "
            "Return exactly one JSON object for the requested next action. "
            "Never include explanation text."
        ),
        generate_content_config=types.GenerateContentConfig(temperature=0.0),
    )


async def call_llm(agent, prompt: str, timeout_s: float) -> str:
    return await run_agent(
        agent=agent,
        user_message=prompt,
        max_llm_calls=1,
        timeout=timeout_s,
        retries=1,
    )


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write("\n")


def run(args: argparse.Namespace) -> dict[str, Any]:
    if load_dotenv is not None:
        load_dotenv(REPO_ROOT / ".env")
    setup_logging()

    plan_path = Path(args.plan)
    if not plan_path.is_absolute():
        plan_path = REPO_ROOT / plan_path
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = REPO_ROOT / out_dir

    plan_data = load_plan(plan_path)
    plan = plan_data["plan"]
    if args.max_steps is not None:
        plan = plan[: args.max_steps]

    provider = args.provider or get_llm_provider()
    model = args.model or get_default_model()

    agent = None
    if not args.dry_run:
        ensure_api_key(provider)
        agent = make_agent(args.provider, args.model)

    gate_config = None
    if args.gate_config:
        gate_config_path = Path(args.gate_config)
        if not gate_config_path.is_absolute():
            gate_config_path = REPO_ROOT / gate_config_path
        gate_config = load_gate_config(gate_config_path)
    thread_id = args.thread_id if args.thread_id is not None else 9300 + (os.getpid() % 500)
    api = DWEnvAPI(gate_config=gate_config, threadID=thread_id)
    if not api.load_tutorial():
        raise RuntimeError("Failed to load DiscoveryWorld tutorial scenario.")

    trace: list[dict[str, Any]] = []
    previous_feedback: dict[str, Any] | None = None
    action_matches = 0
    action_successes = 0
    parse_failures = 0
    start = time.time()

    for i, step in enumerate(plan):
        observation = api.get_observation_currAgent()
        scorecard_before = api.get_task_scorecard()
        prompt = build_prompt(
            mode=args.mode,
            observation_mode=args.observations,
            plan_data=plan_data,
            step=step,
            step_index=i,
            total_steps=len(plan),
            previous_feedback=previous_feedback,
            scorecard=scorecard_before,
            observation=observation,
        )

        expected_action = normalize_action(step.get("dw_action"))
        parse_failed = False
        if args.dry_run:
            raw_response = json.dumps(expected_for_prompt(step), sort_keys=True)
            parsed_action = normalize_action(expected_for_prompt(step))
        else:
            raw_response = asyncio.run(call_llm(agent, prompt, args.timeout_s))
            raw_action = parse_action_response(raw_response)
            if raw_action is None:
                parsed_action = {"_invalid": raw_response}
                parse_failed = True
            else:
                parsed_action = normalize_action(raw_action)

        matched = actions_match(expected_action, parsed_action)
        action_matches += int(matched)
        parse_failures += int(parse_failed)

        if parsed_action is None:
            feedback = {
                "success": True,
                "allowed": True,
                "feebackMessage": "tick-only WAIT action",
                "errors": [],
            }
        elif "_invalid" in parsed_action:
            feedback = {
                "success": False,
                "allowed": False,
                "feebackMessage": f"invalid parsed action: {parsed_action['_invalid']!r}",
                "errors": ["invalid parsed action"],
            }
        else:
            feedback = api.perform_action_currAgent(parsed_action)

        action_successes += int(bool(feedback.get("success")))
        tick_feedback = api.tick_environment()
        scorecard_after = api.get_task_scorecard()
        previous_feedback = feedback

        trace.append(
            {
                "step_index": i,
                "plan_time": step.get("time"),
                "symbolic": step.get("symbolic"),
                "expected_action": expected_action,
                "prompt": prompt,
                "raw_response": raw_response,
                "parsed_action": parsed_action,
                "matches_expected": matched,
                "feedback": feedback,
                "tick_feedback": tick_feedback,
                "scorecard_before": compact_scorecard(scorecard_before),
                "scorecard_after": compact_scorecard(scorecard_after),
            }
        )

        print(
            f"[{i + 1:02d}/{len(plan):02d}] {step.get('symbolic')} "
            f"match={matched} success={feedback.get('success')}"
        )

        if args.stop_on_mismatch and not matched:
            break
        if args.stop_on_failure and not feedback.get("success"):
            break

    final_scorecard = api.get_task_scorecard()
    task = final_scorecard[0] if final_scorecard else {}
    summary = {
        "mode": args.mode,
        "observations": args.observations,
        "dry_run": args.dry_run,
        "provider": provider,
        "model": model,
        "thread_id": thread_id,
        "plan_path": str(plan_path.relative_to(REPO_ROOT)),
        "source_lp": plan_data.get("source_lp"),
        "steps_attempted": len(trace),
        "steps_in_plan": len(plan),
        "action_matches": action_matches,
        "action_match_rate": action_matches / len(trace) if trace else 0.0,
        "action_successes": action_successes,
        "action_success_rate": action_successes / len(trace) if trace else 0.0,
        "parse_failures": parse_failures,
        "completed": task.get("completed"),
        "completedSuccessfully": task.get("completedSuccessfully"),
        "scoreNormalized": task.get("scoreNormalized"),
        "final_scorecard": final_scorecard,
        "elapsed_sec": time.time() - start,
    }

    write_json(out_dir / "summary.json", summary)
    write_json(out_dir / "trace.json", trace)
    print(json.dumps(summary, indent=2, sort_keys=True))
    print(f"Wrote logs to {out_dir}")
    return summary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", default=str(DEFAULT_PLAN_PATH.relative_to(REPO_ROOT)))
    parser.add_argument(
        "--gate-config",
        default=None,
        help="Optional GateConfig JSON. Defaults to ungated execution for solution replay.",
    )
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR.relative_to(REPO_ROOT)))
    parser.add_argument("--mode", choices=["direct", "symbolic"], default="direct")
    parser.add_argument("--observations", choices=["none", "score", "compact"], default="none")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--max-steps", type=int)
    parser.add_argument("--provider", choices=["kisski", "gemini"])
    parser.add_argument("--model")
    parser.add_argument("--timeout-s", type=float, default=90.0)
    parser.add_argument(
        "--thread-id",
        type=int,
        default=None,
        help="DiscoveryWorld thread/frame id. Defaults to a process-specific sandbox id.",
    )
    parser.add_argument("--stop-on-mismatch", action="store_true")
    parser.add_argument("--stop-on-failure", action="store_true")
    return parser.parse_args()


if __name__ == "__main__":
    run(parse_args())
