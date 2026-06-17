from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import clingo


DEFAULT_ALIAS_MAP: dict[str, int | str] = {
    "elder": 28438,
    "door_uuid": 44287,
    "fridge": 20560,
    "pot": 55148,
    "shroom": 60673,
    "stove": 21044,
    "key": 12689,
    "room": "room",
    "self": "self",
}


@dataclass(frozen=True)
class PlanAction:
    time: int
    symbolic: str
    name: str
    args: tuple[str, ...]


def _symbol_to_python(symbol: clingo.Symbol) -> Any:
    if symbol.type == clingo.SymbolType.Number:
        return symbol.number
    if symbol.type == clingo.SymbolType.String:
        return symbol.string
    if symbol.type == clingo.SymbolType.Function:
        if not symbol.arguments:
            return symbol.name
        return {
            "name": symbol.name,
            "args": [_symbol_to_python(arg) for arg in symbol.arguments],
        }
    return str(symbol)


def _load_alias_map(path: str | None) -> dict[str, int | str]:
    alias_map = dict(DEFAULT_ALIAS_MAP)
    if path is None:
        return alias_map
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    alias_map.update({str(key): value for key, value in data.items()})
    return alias_map


def solve_optimal_symbols(lp_path: Path) -> list[clingo.Symbol]:
    ctl = clingo.Control(["--opt-mode=optN", "-n", "0"])
    ctl.load(str(lp_path))
    ctl.ground([("base", [])])

    last_model: list[clingo.Symbol] = []

    def on_model(model: clingo.Model) -> None:
        nonlocal last_model
        last_model = list(model.symbols(shown=True))

    result = ctl.solve(on_model=on_model)
    if not result.satisfiable:
        raise RuntimeError(f"No satisfiable plan found for {lp_path}")
    return last_model


def extract_occurs(symbols: list[clingo.Symbol]) -> list[PlanAction]:
    actions: list[PlanAction] = []
    for symbol in symbols:
        if symbol.name != "occurs" or len(symbol.arguments) != 2:
            continue
        action_symbol, time_symbol = symbol.arguments
        if action_symbol.type != clingo.SymbolType.Function:
            raise ValueError(f"Expected function action in {symbol}")
        if time_symbol.type != clingo.SymbolType.Number:
            raise ValueError(f"Expected numeric time in {symbol}")
        actions.append(
            PlanAction(
                time=time_symbol.number,
                symbolic=str(action_symbol),
                name=action_symbol.name,
                args=tuple(str(arg) for arg in action_symbol.arguments),
            )
        )
    return sorted(actions, key=lambda action: action.time)


def resolve(alias_map: dict[str, int | str], name: str) -> int | str:
    return alias_map.get(name, name)


def to_dw_action(action: PlanAction, alias_map: dict[str, int | str]) -> dict[str, Any] | None:
    args = action.args
    if action.name == "nop":
        return None
    if action.name == "move":
        return {"action": "TELEPORT_TO_OBJECT", "arg1": resolve(alias_map, args[1])}
    if action.name == "exit_room":
        return {"action": "MOVE_DIRECTION", "arg1": "south"}
    if action.name == "open":
        return {"action": "OPEN", "arg1": resolve(alias_map, args[1])}
    if action.name == "close":
        return {"action": "CLOSE", "arg1": resolve(alias_map, args[1])}
    if action.name == "activate":
        return {"action": "ACTIVATE", "arg1": resolve(alias_map, args[1])}
    if action.name == "deactivate":
        return {"action": "DEACTIVATE", "arg1": resolve(alias_map, args[1])}
    if action.name == "talk":
        return {"action": "TALK", "arg1": resolve(alias_map, args[1])}
    if action.name == "choose_dialog":
        return {"action": "CHOOSE_DIALOG_OPTION", "arg1": 1}
    if action.name == "take":
        return {"action": "PICKUP", "arg1": resolve(alias_map, args[1])}
    if action.name == "put":
        return {
            "action": "PUT",
            "arg1": resolve(alias_map, args[1]),
            "arg2": resolve(alias_map, args[2]),
        }
    if action.name == "give":
        return {
            "action": "PUT",
            "arg1": resolve(alias_map, args[1]),
            "arg2": resolve(alias_map, args[2]),
        }
    return {"action": action.name.upper(), "args": [resolve(alias_map, arg) for arg in args]}


def build_plan(lp_path: Path, alias_map: dict[str, int | str]) -> dict[str, Any]:
    symbols = solve_optimal_symbols(lp_path)
    actions = extract_occurs(symbols)
    executable = []
    for action in actions:
        dw_action = to_dw_action(action, alias_map)
        executable.append(
            {
                "time": action.time,
                "symbolic": action.symbolic,
                "dw_action": dw_action,
                "execution_note": "tick environment only; no API action"
                if dw_action is None
                else "perform action, then tick",
            }
        )
    return {
        "source_lp": str(lp_path),
        "alias_map": alias_map,
        "plan": executable,
    }


def write_markdown(plan: dict[str, Any], path: Path) -> None:
    lines = [
        "# Tutorial Plan Extract",
        "",
        f"Source LP: `{plan['source_lp']}`",
        "",
        "| t | symbolic action | DiscoveryWorld action |",
        "|---:|---|---|",
    ]
    for row in plan["plan"]:
        lines.append(
            f"| {row['time']} | `{row['symbolic']}` | `{json.dumps(row['dw_action'], sort_keys=True)}` "
            f"{row['execution_note']} |"
        )
    lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract an ordered DiscoveryWorld Tutorial plan from tutorial_solution.lp."
    )
    parser.add_argument(
        "--lp",
        default="clingo test/asp/tutorial_solution.lp",
        help="Input tutorial LP.",
    )
    parser.add_argument(
        "--alias-map",
        help="Optional JSON object mapping LP constants to concrete DiscoveryWorld UUIDs.",
    )
    parser.add_argument(
        "--json-out",
        default="clingo test/generated/tutorial_plan_ordered.json",
        help="Output JSON path.",
    )
    parser.add_argument(
        "--md-out",
        default="clingo test/generated/tutorial_plan_ordered.md",
        help="Output Markdown path.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    lp_path = Path(args.lp)
    alias_map = _load_alias_map(args.alias_map)
    plan = build_plan(lp_path, alias_map)

    json_out = Path(args.json_out)
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    write_markdown(plan, Path(args.md_out))

    print(f"Wrote {json_out}")
    print(f"Wrote {args.md_out}")
    print(f"Actions: {len(plan['plan'])}")


if __name__ == "__main__":
    main()
