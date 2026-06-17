from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

from load_neo4j import read_statements


REPO_ROOT = Path(__file__).resolve().parents[1]


REQUIRED_FILES = [
    "asp/tutorial_full_better.lp",
    "generated/tutorial_full_better_kg.cypher",
    "generated/kg_roundtrip_pruned.lp",
    "fixtures/opaque_take_kg.cypher",
    "fixtures/opaque_take_roundtrip.lp",
    "docs/SCHEMA_TRANSLATION_REPORT.md",
    "docs/PRESENTATION_RUNBOOK.md",
]


def status(ok: bool) -> str:
    return "ok" if ok else "MISSING"


def command_available(command: list[str]) -> bool:
    try:
        subprocess.run(command, check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError):
        return False
    return True


def main() -> int:
    failed = False

    print("Presentation preflight")
    print("======================")

    print("\nFiles")
    for relative in REQUIRED_FILES:
        path = REPO_ROOT / relative
        ok = path.exists()
        failed = failed or not ok
        detail = f"{path.stat().st_size:,} bytes" if ok else "not found"
        print(f"{status(ok):7} {relative} ({detail})")

    cypher_path = REPO_ROOT / "generated/tutorial_full_better_kg.cypher"
    if cypher_path.exists():
        statements = read_statements(cypher_path)
        print(f"ok      generated/tutorial_full_better_kg.cypher parses into {len(statements):,} Cypher statements")

    print("\nPython packages")
    for package in ["clingo", "neo4j"]:
        ok = importlib.util.find_spec(package) is not None
        failed = failed or not ok
        print(f"{status(ok):7} {package}")

    print("\nCommand line")
    clingo_cli = command_available(["python3", "-m", "clingo", "--version"])
    print(f"{status(clingo_cli):7} python3 -m clingo")
    failed = failed or not clingo_cli

    print("\nNeo4j")
    print("info    Live database checks require NEO4J_PASSWORD or --password on the individual scripts.")
    print("info    Offline demo path is available through generated files and loader --dry-run.")

    if failed:
        print("\nNext step: python3 -m pip install -r requirements.txt")
        return 1

    print("\nReady for the scripted demo.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
