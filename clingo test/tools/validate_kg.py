from __future__ import annotations

import argparse
import os
import re
import sys

from neo4j_config import load_local_env

load_local_env()


CHECKS = [
    (
        "no has_type predicate node",
        "MATCH (p:Predicate {name:'has_type'}) RETURN count(p) AS failures",
    ),
    (
        "no DOMAIN_TYPE edges",
        "MATCH ()-[r:DOMAIN_TYPE]->() RETURN count(r) AS failures",
    ),
    (
        "no APPLIES_TO edges",
        "MATCH ()-[r:APPLIES_TO]->() RETURN count(r) AS failures",
    ),
    (
        "no AT_TIME edges",
        "MATCH ()-[r:AT_TIME]->() RETURN count(r) AS failures",
    ),
    (
        "no ActionSchema nodes",
        "MATCH (a:ActionSchema) RETURN count(a) AS failures",
    ),
    (
        "no Action ARG_n edges",
        "MATCH (:Action)-[r]->() WHERE type(r) STARTS WITH 'ARG_' RETURN count(r) AS failures",
    ),
    (
        "no old action schema links",
        "MATCH ()-[r:INSTANCE_OF_SCHEMA]->() RETURN count(r) AS failures",
    ),
    (
        "no Prop nodes held directly by Timepoints",
        "MATCH (:Timepoint)-[:HOLDS]->(:Prop) RETURN count(*) AS failures",
    ),
    (
        "rules have exactly one USCOPE",
        "MATCH (r:Prop:Rule) OPTIONAL MATCH (r)-[:USCOPE]->(s:Prop) WITH r, count(s) AS c WHERE c <> 1 RETURN count(r) AS failures",
    ),
    (
        "implications have exactly one IF and THEN",
        "MATCH (i:Prop:Implication) "
        "OPTIONAL MATCH (i)-[:IF]->(ifp:Prop) "
        "OPTIONAL MATCH (i)-[:THEN]->(thenp:Prop) "
        "WITH i, count(DISTINCT ifp) AS if_count, count(DISTINCT thenp) AS then_count "
        "WHERE if_count <> 1 OR then_count <> 1 RETURN count(i) AS failures",
    ),
    (
        "Prop atoms have exactly one predicate",
        "MATCH (a:Prop:Atom) OPTIONAL MATCH (a)-[:PREDICATE]->(p:Predicate) "
        "WITH a, count(p) AS c WHERE c <> 1 RETURN count(a) AS failures",
    ),
    (
        "state fluents have exactly one predicate",
        "MATCH (f:Fluent) WHERE NOT f:ActionOccurrence AND NOT f:ActionPossible "
        "OPTIONAL MATCH (f)-[:PREDICATE]->(p:Predicate) "
        "WITH f, count(p) AS c WHERE c <> 1 RETURN count(f) AS failures",
    ),
    (
        "action occurrence fluents have exactly one action",
        "MATCH (f:Fluent:ActionOccurrence) OPTIONAL MATCH (f)-[:ACTION]->(a:Action) "
        "WITH f, count(a) AS c WHERE c <> 1 RETURN count(f) AS failures",
    ),
    (
        "action possible fluents have exactly one action",
        "MATCH (f:Fluent:ActionPossible) OPTIONAL MATCH (f)-[:ACTION]->(a:Action) "
        "WITH f, count(a) AS c WHERE c <> 1 RETURN count(f) AS failures",
    ),
    (
        "non-nop actions have possibility, initiation, and termination rules",
        "MATCH (a:Action) WHERE coalesce(a.name, '') <> 'nop' "
        "OPTIONAL MATCH (a)-[:POSSIBILITY_RULE]->(p:Prop:Rule) "
        "OPTIONAL MATCH (a)-[:INITIATION_RULE]->(i:Prop:Rule) "
        "OPTIONAL MATCH (a)-[:TERMINATION_RULE]->(t:Prop:Rule) "
        "WITH a, count(DISTINCT p) AS p_count, count(DISTINCT i) AS i_count, count(DISTINCT t) AS t_count "
        "WHERE p_count = 0 OR i_count = 0 OR t_count = 0 RETURN count(a) AS failures",
    ),
    (
        "goals have a satisfying rule",
        "MATCH (g:Goal) OPTIONAL MATCH (g)-[:SATISFIED_BY]->(r:Prop:Rule) "
        "WITH g, count(r) AS c WHERE c <> 1 RETURN count(g) AS failures",
    ),
    (
        "constraints have exactly one violation condition",
        "MATCH (c:Constraint) OPTIONAL MATCH (c)-[:VIOLATION_CONDITION]->(body:Prop:Conjunction) "
        "WITH c, count(body) AS body_count WHERE body_count <> 1 RETURN count(c) AS failures",
    ),
    (
        "there is at least one constraint",
        "MATCH (c:Constraint) WITH count(c) AS c RETURN CASE WHEN c = 0 THEN 1 ELSE 0 END AS failures",
    ),
    (
        "quantified variables have inferred type labels",
        "MATCH (:Prop:Rule)-[r]->(v:Variable) WHERE type(r) IN ['UDOMAIN', 'EDOMAIN'] "
        "WITH DISTINCT v WHERE size([label IN labels(v) WHERE label <> 'Variable']) = 0 "
        "RETURN count(v) AS failures",
    ),
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate the generated Neo4j KG schema shape.")
    parser.add_argument("--uri", default=os.environ.get("NEO4J_URI", "bolt://localhost:7687"))
    parser.add_argument("--user", default=os.environ.get("NEO4J_USER", "neo4j"))
    parser.add_argument("--password", default=os.environ.get("NEO4J_PASSWORD"))
    parser.add_argument("--database", default=os.environ.get("NEO4J_DATABASE", "neo4j"))
    return parser.parse_args()


def check_arg_edges(session) -> list[str]:
    failures: list[str] = []
    query = (
        "MATCH (n) WHERE n:Fluent OR n:Prop OR n:ActionTemplate OR n:TermTemplate "
        "OPTIONAL MATCH (n)-[r]->() WHERE type(r) STARTS WITH 'ARG_' "
        "WITH n, collect(type(r)) AS arg_types "
        "RETURN labels(n) AS labels, coalesce(n.id, n.name) AS id, arg_types"
    )
    for row in session.run(query):
        arg_types = [value for value in row["arg_types"] if value is not None]
        if not arg_types:
            continue
        positions: list[int] = []
        invalid = []
        for rel_type in arg_types:
            match = re.fullmatch(r"ARG_(\d+)", rel_type)
            if match is None:
                invalid.append(rel_type)
            else:
                positions.append(int(match.group(1)))

        expected = list(range(1, max(positions) + 1)) if positions else []
        if invalid or sorted(set(positions)) != expected or len(positions) != len(set(positions)):
            failures.append(
                f"{row['id']} {row['labels']} has invalid argument edges {sorted(arg_types)}"
            )
    return failures


def main() -> int:
    args = parse_args()
    if not args.password:
        print("Missing password. Pass --password or set NEO4J_PASSWORD.", file=sys.stderr)
        return 2

    try:
        from neo4j import GraphDatabase
    except ModuleNotFoundError:
        print(
            "Missing Python package: neo4j. Install dependencies with "
            "`python3 -m pip install -r requirements.txt`.",
            file=sys.stderr,
        )
        return 2

    failed = False
    driver = GraphDatabase.driver(args.uri, auth=(args.user, args.password))
    try:
        try:
            driver.verify_connectivity()
        except Exception as error:
            print(
                f"Could not connect to Neo4j at {args.uri}/{args.database}: {error}",
                file=sys.stderr,
            )
            return 2
        with driver.session(database=args.database) as session:
            for name, query in CHECKS:
                failures = session.run(query).single()["failures"]
                status = "ok" if failures == 0 else f"FAIL ({failures})"
                print(f"{status}: {name}")
                failed = failed or failures != 0

            arg_failures = check_arg_edges(session)
            if arg_failures:
                print(f"FAIL ({len(arg_failures)}): contiguous unique ARG_n edges")
                for failure in arg_failures[:20]:
                    print(f"  - {failure}")
                failed = True
            else:
                print("ok: contiguous unique ARG_n edges")
    finally:
        driver.close()

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
