from __future__ import annotations

import argparse
import importlib.util
import os
import subprocess
import sys

from neo4j_config import load_local_env

load_local_env()

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Regenerate the Clingo-derived KG Cypher and reload it into Neo4j."
    )
    parser.add_argument("--input", default="asp/tutorial_full.lp")
    parser.add_argument("--output", default="generated/tutorial_full_kg.cypher")
    parser.add_argument("--view", choices=["semantic", "full"], default="semantic")
    parser.add_argument("--uri", default=os.environ.get("NEO4J_URI", "bolt://localhost:7687"))
    parser.add_argument("--user", default=os.environ.get("NEO4J_USER", "neo4j"))
    parser.add_argument("--password", default=os.environ.get("NEO4J_PASSWORD"))
    parser.add_argument("--database", default=os.environ.get("NEO4J_DATABASE", "neo4j"))
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Regenerate/check the Cypher file but do not open a Neo4j connection.",
    )
    return parser.parse_args()


def run(command: list[str]) -> None:
    print("+ " + " ".join(command))
    subprocess.run(command, check=True)


def main() -> None:
    args = parse_args()
    if importlib.util.find_spec("clingo") is None:
        raise SystemExit(
            "Missing Python package: clingo. Install dependencies with "
            "`python3 -m pip install -r requirements.txt`."
        )
    if not args.dry_run and importlib.util.find_spec("neo4j") is None:
        raise SystemExit(
            "Missing Python package: neo4j. Install dependencies with "
            "`python3 -m pip install -r requirements.txt`."
        )
    if not args.dry_run and not args.password:
        raise SystemExit("Missing password. Pass --password or set NEO4J_PASSWORD.")

    run(
        [
            sys.executable,
            os.path.join(TOOL_DIR, "clingo_to_neo4j.py"),
            args.input,
            "--output",
            args.output,
            "--view",
            args.view,
        ]
    )
    load_command = [
        sys.executable,
        os.path.join(TOOL_DIR, "load_neo4j.py"),
        args.output,
        "--clear-generated",
        "--uri",
        args.uri,
        "--user",
        args.user,
        "--database",
        args.database,
    ]
    if args.dry_run:
        load_command.append("--dry-run")
    else:
        load_command.extend(["--password", args.password])
    run(load_command)


if __name__ == "__main__":
    main()
