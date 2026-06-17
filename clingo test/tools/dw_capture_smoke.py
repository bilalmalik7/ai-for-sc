from __future__ import annotations

import argparse
import json
import os
from pathlib import Path


def configure_headless_runtime() -> None:
    cache_dir = Path("generated/dw/cache").resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(cache_dir / "matplotlib"))
    os.environ.setdefault("XDG_CACHE_HOME", str(cache_dir / "xdg"))
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    os.environ.setdefault("SDL_AUDIODRIVER", "dummy")


def strip_large_observation_fields(observation: dict) -> dict:
    compact = dict(observation)
    vision = compact.get("vision")
    if isinstance(vision, dict):
        compact["vision"] = {
            key: f"<base64 image omitted: {len(value)} chars>"
            if isinstance(value, str) and value.startswith("data:image/")
            else value
            for key, value in vision.items()
        }
    return compact


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Capture a tiny DiscoveryWorld smoke fixture for JSON-to-Clingo translation."
    )
    parser.add_argument("--scenario", default="Tutorial")
    parser.add_argument("--difficulty", default="Normal")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--steps", type=int, default=2, help="Number of world-history steps to capture.")
    parser.add_argument("--agent", type=int, default=0)
    parser.add_argument("--out-dir", default="generated/dw")
    return parser.parse_args()


def main() -> None:
    configure_headless_runtime()

    from discoveryworld.DiscoveryWorldAPI import DiscoveryWorldAPI
    from discoveryworld.JSONEncoder import CustomJSONEncoder

    args = parse_args()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    api = DiscoveryWorldAPI(threadID=91)
    if not api.loadScenario(args.scenario, args.difficulty, randomSeed=args.seed, numUserAgents=1):
        raise SystemExit(f"Failed to load scenario {args.scenario!r} at difficulty {args.difficulty!r}")

    while len(api.world.worldHistory) < args.steps:
        api.tick()

    observation = api.getAgentObservation(args.agent)
    observation_step = api.world.getStepCounter()
    observation_path = out_dir / f"tutorial_agent_observation_step{observation_step}.json"
    observation_path.write_text(
        json.dumps(strip_large_observation_fields(observation), indent=2, sort_keys=True),
        encoding="utf-8",
    )

    history = {
        "logInfo": {
            "scenario": args.scenario,
            "difficulty": args.difficulty,
            "seed": args.seed,
            "stepsRequested": args.steps,
        },
        "worldHistory": [
            api.world.getWorldHistoryAtStep(step)
            for step in range(min(args.steps, len(api.world.worldHistory)))
        ],
    }
    history_path = out_dir / "tutorial_world_history_2steps.json"
    history_path.write_text(
        json.dumps(history, indent=2, sort_keys=True, cls=CustomJSONEncoder),
        encoding="utf-8",
    )

    print(f"Wrote {observation_path}")
    print(f"Wrote {history_path}")
    print(f"Captured history steps: {len(history['worldHistory'])}")
    print(f"Observation top-level keys: {', '.join(sorted(observation))}")


if __name__ == "__main__":
    main()
