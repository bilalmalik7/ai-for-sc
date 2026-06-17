from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Iterable


IDENT_RE = re.compile(r"[^a-zA-Z0-9_]+")
IGNORED_OBSERVATION_NAMES = {"floor", "wall", "fence", "grass", "path"}
DESCRIPTION_PREFIX_FLUENTS = {
    "closed": "closed",
    "open": "open",
    "inactive": "off",
    "active": "on",
    "locked": "locked",
    "unlocked": "unlocked",
}


def clingo_const(value: Any) -> str:
    text = str(value).strip()
    text = IDENT_RE.sub("_", text)
    text = re.sub(r"_+", "_", text).strip("_").lower()
    if not text:
        text = "unknown"
    if text[0].isdigit():
        text = f"v_{text}"
    return text


def clingo_string(value: Any) -> str:
    return json.dumps(str(value), ensure_ascii=True)


def fact(name: str, *args: Any) -> str:
    return f"{name}({','.join(str(arg) for arg in args)})."


def fluent_fact(fluent: str, *args: Any, time: int) -> str:
    return fact("holds", f"{fluent}({','.join(str(arg) for arg in args)})", time)


def description_fluents(description: str) -> list[str]:
    words = description.strip().lower().split()
    if not words:
        return []
    inferred = DESCRIPTION_PREFIX_FLUENTS.get(words[0])
    return [inferred] if inferred else []


def iter_history_steps(data: Any) -> list[dict]:
    if isinstance(data, dict) and isinstance(data.get("worldHistory"), list):
        return data["worldHistory"]
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and "grid" in data:
        return [data]
    raise ValueError("Expected a DiscoveryWorld world-history JSON object, step object, or list of steps.")


def iter_grid_objects(step: dict) -> Iterable[tuple[int, int, dict]]:
    grid = step.get("grid", [])
    for x, column in enumerate(grid):
        if not isinstance(column, list):
            continue
        for y, objects in enumerate(column):
            if not isinstance(objects, list):
                continue
            for obj in objects:
                if isinstance(obj, dict) and "uuid" in obj:
                    yield x, y, obj


def primitive_attribute_value(value: Any) -> tuple[str, str] | None:
    if isinstance(value, bool):
        return "bool", "true" if value else "false"
    if isinstance(value, int) and not isinstance(value, bool):
        return "num", str(value)
    if isinstance(value, float):
        return "real", clingo_string(repr(value))
    if isinstance(value, str):
        return "str", clingo_string(value)
    return None


def world_history_to_facts(data: Any, max_steps: int | None = None) -> list[str]:
    lines: list[str] = [
        "% Generated from DiscoveryWorld world-history JSON by tools/dw_json_to_clingo.py",
        "",
    ]
    steps = iter_history_steps(data)
    if max_steps is not None:
        steps = steps[:max_steps]

    seen_objects: set[int] = set()
    for index, step in enumerate(steps):
        t = int(step.get("step", index))
        lines.append(f"% Step {t}")
        lines.append(fact("time", t))
        if "sizeX" in step and "sizeY" in step:
            lines.append(fact("world_size", int(step["sizeX"]), int(step["sizeY"]), t))

        for x, y, obj in iter_grid_objects(step):
            uuid = int(obj["uuid"])
            if uuid not in seen_objects:
                seen_objects.add(uuid)
                lines.append(fact("object", uuid))
                if "type" in obj:
                    lines.append(fact("object_type", uuid, clingo_const(obj["type"])))
                if "name" in obj:
                    lines.append(fact("object_name", uuid, clingo_string(obj["name"])))

            attr = obj.get("attributes", {})
            if isinstance(attr, dict):
                x = int(attr.get("gridX", x))
                y = int(attr.get("gridY", y))
            lines.append(fact("at", uuid, x, y, t))

            for child in obj.get("contents", []):
                if isinstance(child, dict) and "objUUID" in child:
                    lines.append(fact("contains", uuid, int(child["objUUID"]), t))
            for part in obj.get("parts", []):
                if isinstance(part, dict) and "objUUID" in part:
                    lines.append(fact("part_of", uuid, int(part["objUUID"]), t))

            if isinstance(attr, dict):
                for key, value in sorted(attr.items()):
                    primitive = primitive_attribute_value(value)
                    if primitive is None:
                        continue
                    kind, encoded = primitive
                    lines.append(fact(f"attr_{kind}", uuid, clingo_const(key), encoded, t))

        lines.append("")

    return lines


def observation_to_facts(data: dict, include_spatial: bool = False) -> list[str]:
    lines = [
        "% Generated from DiscoveryWorld agent-observation JSON by tools/dw_json_to_clingo.py",
        "",
        fact("observation", 0),
    ]
    emitted_object_details: set[int] = set()
    emitted_relations: set[tuple[str, int]] = set()

    def add_observed_object(obj: dict, relation: str) -> None:
        if "uuid" not in obj:
            return
        observed_name = str(obj.get("name", "")).strip().lower()
        if observed_name in IGNORED_OBSERVATION_NAMES:
            return
        uuid = int(obj["uuid"])
        relation_key = (relation, uuid)
        if relation_key not in emitted_relations:
            emitted_relations.add(relation_key)
            if relation == "inventory":
                lines.append(fluent_fact("has", "self", uuid, time=0))
            else:
                lines.append(fluent_fact(relation, uuid, time=0))
        if uuid in emitted_object_details:
            return
        emitted_object_details.add(uuid)
        if observed_name == "agent":
            lines.append(fact("has_type", uuid, "agent"))
        else:
            lines.append(fact("has_type", uuid, "object"))
        if "name" in obj:
            lines.append(fact("name", uuid, clingo_string(obj["name"])))
        if "description" in obj:
            description = str(obj["description"])
            lines.append(fluent_fact("description", uuid, clingo_string(description), time=0))
            for fluent in description_fluents(description):
                lines.append(fluent_fact(fluent, uuid, time=0))

    for error in data.get("errors", []):
        lines.append(fact("obs_error", clingo_string(error), 0))

    ui = data.get("ui", {})
    if isinstance(ui, dict):
        for key, value in sorted(ui.items()):
            primitive = primitive_attribute_value(value)
            if primitive is None:
                continue
            kind, encoded = primitive
            lines.append(fact(f"obs_ui_{kind}", clingo_const(key), encoded, 0))

        location = ui.get("agentLocation", {})
        if include_spatial and isinstance(location, dict):
            if "x" in location and "y" in location:
                lines.append(fact("obs_agent_at", int(location["x"]), int(location["y"]), 0))
            if "faceDirection" in location:
                lines.append(fact("obs_agent_facing", clingo_const(location["faceDirection"]), 0))
            for direction in location.get("directions_you_can_move", []):
                lines.append(fact("obs_can_move", clingo_const(direction), 0))
            for direction in location.get("directions_blocked", []):
                lines.append(fact("obs_direction_blocked", clingo_const(direction), 0))

        for obj in ui.get("accessibleEnvironmentObjects", []):
            if isinstance(obj, dict):
                add_observed_object(obj, "observed")

        for obj in ui.get("inventoryObjects", []):
            if isinstance(obj, dict):
                add_observed_object(obj, "inventory")
                add_observed_object(obj, "observed")

        nearby = ui.get("nearbyObjects", {})
        nearby_objects = nearby.get("objects", {}) if isinstance(nearby, dict) else {}
        if isinstance(nearby_objects, dict):
            for direction, objects in sorted(nearby_objects.items()):
                if not isinstance(objects, list):
                    continue
                for obj in objects:
                    if not isinstance(obj, dict) or "uuid" not in obj:
                        continue
                    add_observed_object(obj, "observed")
                    if include_spatial:
                        distance = int(obj.get("distance", -1))
                        lines.append(
                            fact("obs_nearby_object", int(obj["uuid"]), clingo_const(direction), distance, 0)
                        )

        task_progress = ui.get("taskProgress", [])
        if isinstance(task_progress, list):
            for idx, task in enumerate(task_progress):
                if not isinstance(task, dict):
                    continue
                if "taskName" in task:
                    lines.append(fact("obs_task_name", idx, clingo_string(task["taskName"]), 0))
                if "completed" in task:
                    lines.append(fact("obs_task_completed", idx, "true" if task["completed"] else "false", 0))
                if "scoreNormalized" in task:
                    lines.append(fact("obs_task_score", idx, clingo_string(repr(float(task["scoreNormalized"]))), 0))

    return lines


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Translate tiny DiscoveryWorld JSON fixtures to Clingo facts.")
    parser.add_argument("input", help="DiscoveryWorld JSON file")
    parser.add_argument("-o", "--output", required=True, help="Output .lp path")
    parser.add_argument("--kind", choices=["world", "observation"], default="world")
    parser.add_argument("--max-steps", type=int)
    parser.add_argument(
        "--include-spatial",
        action="store_true",
        help="For observations, include coordinates, facing, movement directions, and nearby-object direction/distance.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    if args.kind == "world":
        lines = world_history_to_facts(data, max_steps=args.max_steps)
    else:
        lines = observation_to_facts(data, include_spatial=args.include_spatial)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {output}")
    print(f"Facts: {sum(1 for line in lines if line.endswith('.'))}")


if __name__ == "__main__":
    main()
