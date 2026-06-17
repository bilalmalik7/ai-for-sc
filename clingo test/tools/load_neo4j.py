from __future__ import annotations

import argparse
import os
from pathlib import Path

from neo4j_config import load_local_env

load_local_env()


GENERATED_LABELS = [
    "ActionOccurrence",
    "ActionPossible",
    "ActionSchema",
    "ActionTemplate",
    "Action",
    "Atom",
    # Legacy labels kept here so reloads can clear earlier export shapes.
    "Class",
    "Constraint",
    "DynamicConstraint",
    "Effect",
    "Entity",
    "Holds",
    "Fluent",
    "Goal",
    "GoalConstraint",
    "ExogenousMechanism",
    "Mechanism",
    "MechanismSchema",
    "Model",
    "Occurs",
    "Predicate",
    "Prop",
    "Variable",
    "TermTemplate",
    "Term",
    "Timepoint",
    "action",
    "agent",
    "object",
]

STALE_CONSTRAINTS = [
    "kg_atom_id",
    "kg_class_name",
    "kg_effect_id",
    "kg_entity_name",
    "kg_holds_id",
    "kg_proposition_id",
    "kg_term_id",
]


def read_statements(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    statements = []
    current_block: list[str] = []

    def flush_block() -> None:
        if not current_block:
            return
        statement = "\n".join(current_block).strip()
        if statement.endswith(";"):
            statement = statement[:-1].strip()
        statements.append(statement)
        current_block.clear()

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("//"):
            flush_block()
            continue

        if stripped.endswith(";"):
            flush_block()
            statements.append(stripped[:-1].strip())
            continue

        current_block.append(line)

    flush_block()
    return statements


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Load a generated Cypher KG file into Neo4j.")
    parser.add_argument("cypher_file", nargs="?", default="generated/tutorial_full_kg.cypher")
    parser.add_argument("--uri", default=os.environ.get("NEO4J_URI", "bolt://localhost:7687"))
    parser.add_argument("--user", default=os.environ.get("NEO4J_USER", "neo4j"))
    parser.add_argument("--password", default=os.environ.get("NEO4J_PASSWORD"))
    parser.add_argument("--database", default=os.environ.get("NEO4J_DATABASE", "neo4j"))
    parser.add_argument(
        "--clear-generated",
        action="store_true",
        help="Delete nodes with generated KG labels before loading the Cypher file.",
    )
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    statements = read_statements(Path(args.cypher_file))

    print(f"Cypher file: {args.cypher_file}")
    print(f"Statements: {len(statements)}")
    if args.clear_generated:
        print("Clear generated KG labels: yes")

    if args.dry_run:
        print("Dry run only; no Neo4j connection opened.")
        return

    if not args.password:
        raise SystemExit("Missing password. Pass --password or set NEO4J_PASSWORD.")

    try:
        from neo4j import GraphDatabase
    except ModuleNotFoundError as error:
        raise SystemExit(
            "Missing Python package: neo4j. Install dependencies with "
            "`python3 -m pip install -r requirements.txt`."
        ) from error

    driver = GraphDatabase.driver(args.uri, auth=(args.user, args.password))
    try:
        try:
            driver.verify_connectivity()
        except Exception as error:
            raise SystemExit(
                f"Could not connect to Neo4j at {args.uri}/{args.database}: {error}"
            ) from error
        with driver.session(database=args.database) as session:
            if args.clear_generated:
                for constraint in STALE_CONSTRAINTS:
                    session.run(f"DROP CONSTRAINT {constraint} IF EXISTS").consume()

                for label in GENERATED_LABELS:
                    result = session.run(
                        f"MATCH (n:{label}) DETACH DELETE n RETURN count(n) AS deleted"
                    ).single()
                    deleted = result["deleted"] if result else 0
                    if deleted:
                        print(f"Deleted {deleted} :{label} nodes")

            for index, statement in enumerate(statements, start=1):
                session.run(statement).consume()
                if index % 250 == 0:
                    print(f"Loaded {index}/{len(statements)} statements")
        print(f"Loaded {len(statements)} statements into {args.uri}/{args.database}")
    finally:
        driver.close()


if __name__ == "__main__":
    main()
