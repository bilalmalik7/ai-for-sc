from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

from neo4j_config import load_local_env

load_local_env()


TYPE_LABELS = {"agent", "object"}
INFRA_LABELS = {
    "Action",
    "ActionOccurrence",
    "ActionPossible",
    "ActionTemplate",
    "Atom",
    "Comparison",
    "Conjunction",
    "Constraint",
    "ExogenousMechanism",
    "Fluent",
    "Goal",
    "Implication",
    "Mechanism",
    "MechanismSchema",
    "Model",
    "Negation",
    "Predicate",
    "Prop",
    "Rule",
    "Term",
    "TermTemplate",
    "Timepoint",
    "Universal",
    "Variable",
}


def atom(name: str, args: list[str]) -> str:
    return name if not args else f"{name}({','.join(args)})"


def primary_label(labels: list[str]) -> str:
    for label in [
        "Variable",
        "ActionTemplate",
        "TermTemplate",
        "Prop",
        "Fluent",
        "Action",
        "Predicate",
        "Constraint",
        "Goal",
        "Mechanism",
        "Timepoint",
    ]:
        if label in labels:
            return label
    return labels[0] if labels else ""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Compile the current Neo4j KG into a Clingo .lp file.")
    parser.add_argument("--uri", default=os.environ.get("NEO4J_URI", "bolt://localhost:7687"))
    parser.add_argument("--user", default=os.environ.get("NEO4J_USER", "neo4j"))
    parser.add_argument("--password", default=os.environ.get("NEO4J_PASSWORD"))
    parser.add_argument("--database", default=os.environ.get("NEO4J_DATABASE", "neo4j"))
    parser.add_argument("-o", "--output", default="generated/kg_roundtrip.lp")
    parser.add_argument(
        "--include-action-possibilities",
        action="store_true",
        help="Emit concrete can_do(Action,T) facts in addition to possibility rules.",
    )
    parser.add_argument(
        "--no-occurrences",
        action="store_true",
        help="Do not emit concrete occurs(Action,T) facts from ActionOccurrence fluents.",
    )
    return parser.parse_args()


def one(session, query: str):
    row = session.run(query).single()
    return row[0] if row else None


def node_ref(session, label: str, node_id: str) -> str:
    row = session.run(
        f"MATCH (n:{label} {{id:$id}}) RETURN labels(n) AS labels, n.name AS name, n.signature AS signature",
        id=node_id,
    ).single()
    if row is None:
        raise ValueError(f"Missing {label} node {node_id}")
    labels = set(row["labels"])
    if "Variable" in labels:
        return row["name"]
    if "ActionTemplate" in labels or "TermTemplate" in labels:
        return function_template(session, label, node_id)
    return row["name"] or row["signature"] or node_id


def function_template(session, label: str, node_id: str) -> str:
    row = session.run(
        f"""
        MATCH (n:{label} {{id:$id}})
        OPTIONAL MATCH (n)-[r]->(arg)
        WHERE type(r) STARTS WITH 'ARG_'
        RETURN n.name AS name, n.arity AS arity,
               collect({{rel:type(r), labels:labels(arg), id:arg.id, name:arg.name}}) AS args
        """,
        id=node_id,
    ).single()
    if row is None:
        raise ValueError(f"Missing {label} node {node_id}")
    args = sorted(
        (item for item in row["args"] if item["rel"] is not None),
        key=lambda item: int(item["rel"].split("_")[1]),
    )
    arg_terms = [
        node_ref(session, primary_label(item["labels"]), item["id"]) if item["id"] else item["name"]
        for item in args
    ]
    return atom(row["name"], arg_terms) if int(row["arity"] or 0) else row["name"]


def prop_arg_refs(session, prop_id: str) -> list[str]:
    rows = session.run(
        """
        MATCH (p:Prop {id:$id})-[r]->(arg)
        WHERE type(r) STARTS WITH 'ARG_'
        RETURN type(r) AS rel, labels(arg) AS labels, arg.id AS id, arg.name AS name
        ORDER BY rel
        """,
        id=prop_id,
    )
    args = []
    for row in sorted(rows, key=lambda r: int(r["rel"].split("_")[1])):
        if row["id"]:
            args.append(node_ref(session, primary_label(row["labels"]), row["id"]))
        else:
            args.append(row["name"])
    return args


def single_ref(session, from_label: str, node_id: str, rel_type: str) -> tuple[str, str | None] | None:
    row = session.run(
        f"""
        MATCH (n:{from_label} {{id:$id}})-[:{rel_type}]->(target)
        RETURN labels(target) AS labels, target.id AS id, target.name AS name
        LIMIT 1
        """,
        id=node_id,
    ).single()
    if row is None:
        return None
    if row["id"]:
        return node_ref(session, primary_label(row["labels"]), row["id"]), row["id"]
    return row["name"], None


def serialize_prop(session, prop_id: str) -> str:
    row = session.run(
        """
        MATCH (p:Prop {id:$id})
        OPTIONAL MATCH (p)-[:PREDICATE]->(pred:Predicate)
        RETURN labels(p) AS labels, p.operator AS operator, p.temporal AS temporal,
               pred.name AS predicate
        """,
        id=prop_id,
    ).single()
    if row is None:
        raise ValueError(f"Missing Prop {prop_id}")
    labels = set(row["labels"])

    if "Negation" in labels:
        child = single_ref(session, "Prop", prop_id, "NEG")
        return f"not {serialize_prop(session, child[1])}" if child and child[1] else "not #false"

    if "Comparison" in labels:
        args = prop_arg_refs(session, prop_id)
        return f"{args[0]} {row['operator']} {args[1]}"

    if "Conjunction" in labels:
        return ", ".join(serialize_conjunction(session, prop_id))

    predicate = row["predicate"]
    if predicate is None:
        raise ValueError(f"Prop {prop_id} has no predicate")

    time_ref = single_ref(session, "Prop", prop_id, "TIME_ARG")
    time_arg = time_ref[0] if time_ref else None
    action_ref = single_ref(session, "Prop", prop_id, "ACTION")
    effect_ref = single_ref(session, "Prop", prop_id, "EFFECT")

    if predicate in {"can_do", "occurs"} and action_ref and time_arg:
        return atom(predicate, [action_ref[0], time_arg])
    if predicate in {"initiates", "terminates"} and action_ref and effect_ref and time_arg:
        return atom(predicate, [action_ref[0], serialize_prop(session, effect_ref[1]), time_arg])
    if predicate in {"exo_initiates", "exo_terminates"} and effect_ref and time_arg:
        return atom(predicate, [serialize_prop(session, effect_ref[1]), time_arg])

    args = prop_arg_refs(session, prop_id)
    inner = atom(predicate, args)
    if row["temporal"] and time_arg:
        return f"holds({inner},{time_arg})"
    return inner


def serialize_conjunction(session, prop_id: str) -> list[str]:
    rows = session.run(
        """
        MATCH (:Prop {id:$id})-[r:AND]->(child:Prop)
        RETURN child.id AS id, r.position AS position
        ORDER BY position
        """,
        id=prop_id,
    )
    return [serialize_prop(session, row["id"]) for row in rows]


def collect_entity_types(session) -> list[str]:
    query = """
    MATCH (n)
    WHERE n.name IS NOT NULL
      AND NOT n:Variable
      AND NOT n:Prop
      AND NOT n:Fluent
      AND NOT n:Action
      AND NOT n:ActionTemplate
      AND NOT n:Predicate
      AND NOT n:Constraint
      AND NOT n:Goal
      AND NOT n:Mechanism
      AND NOT n:Timepoint
    RETURN n.name AS name, labels(n) AS labels
    ORDER BY name
    """
    facts: set[str] = set()
    for row in session.run(query):
        labels = set(row["labels"])
        for label in sorted(TYPE_LABELS & labels):
            facts.add(f"has_type({row['name']},{label}).")
    return sorted(facts)


def collect_static_facts(session) -> list[str]:
    query = """
    MATCH (:Model)-[:HAS_FACT]->(fact:Prop:Atom)-[:PREDICATE]->(p:Predicate)
    OPTIONAL MATCH (fact)-[r]->(arg)
    WHERE type(r) STARTS WITH 'ARG_'
    RETURN fact.id AS id, p.name AS predicate, collect({rel:type(r), name:arg.name}) AS args
    ORDER BY id
    """
    facts: set[str] = set()
    for row in session.run(query):
        if row["predicate"] in TYPE_LABELS:
            continue
        args = sorted(
            (item for item in row["args"] if item["rel"] is not None),
            key=lambda item: int(item["rel"].split("_")[1]),
        )
        facts.add(f"{atom(row['predicate'], [item['name'] for item in args])}.")
    return sorted(facts)


def collect_initial_holds(session) -> list[str]:
    query = """
    MATCH (:Timepoint {t:0})-[:HOLDS]->(f:Fluent)-[:PREDICATE]->(p:Predicate)
    WHERE NOT f:ActionOccurrence AND NOT f:ActionPossible
    OPTIONAL MATCH (f)-[r]->(arg)
    WHERE type(r) STARTS WITH 'ARG_'
    RETURN f.id AS id, p.name AS predicate, collect({rel:type(r), name:arg.name}) AS args
    ORDER BY id
    """
    facts = []
    for row in session.run(query):
        args = sorted(
            (item for item in row["args"] if item["rel"] is not None),
            key=lambda item: int(item["rel"].split("_")[1]),
        )
        facts.append(f"holds({atom(row['predicate'], [item['name'] for item in args])},0).")
    return sorted(set(facts))


def action_term_rows(session, labels: list[str]) -> list[tuple[str, int, list[dict[str, str]], int | None]]:
    label_filter = " OR ".join(f"f:{label}" for label in labels)
    query = """
    MATCH (f:Fluent)-[:ACTION]->(a:Action)
    WHERE LABEL_FILTER
    OPTIONAL MATCH (f)-[r]->(arg)
    WHERE type(r) STARTS WITH 'ARG_'
    RETURN f.id AS id, f.time AS time, a.name AS action, a.arity AS arity,
           collect({rel:type(r), name:arg.name}) AS args
    ORDER BY id
    """.replace("LABEL_FILTER", label_filter)
    rows = []
    for row in session.run(query):
        args = sorted(
            (item for item in row["args"] if item["rel"] is not None),
            key=lambda item: int(item["rel"].split("_")[1]),
        )
        rows.append((row["action"], int(row["arity"]), args, row["time"]))
    return rows


def action_term(action_name: str, arity: int, args: list[dict[str, str]]) -> str:
    arg_names = [item["name"] for item in args]
    return action_name if arity == 0 else atom(action_name, arg_names)


def collect_action_terms(session, include_possible: bool) -> list[str]:
    labels = ["ActionOccurrence"]
    if include_possible:
        labels.append("ActionPossible")
    terms: set[str] = set()
    for action_name, arity, args, _ in action_term_rows(session, labels):
        terms.add(action_term(action_name, arity, args))
    return [f"has_type({term},action)." for term in sorted(terms)]


def collect_occurrences(session) -> list[str]:
    facts = []
    for action_name, arity, args, time in action_term_rows(session, ["ActionOccurrence"]):
        facts.append(f"occurs({action_term(action_name, arity, args)},{time}).")
    return sorted(set(facts))


def collect_action_possibilities(session) -> list[str]:
    facts = []
    for action_name, arity, args, time in action_term_rows(session, ["ActionPossible"]):
        facts.append(f"can_do({action_term(action_name, arity, args)},{time}).")
    return sorted(set(facts))


def collect_rules(session) -> list[str]:
    query = """
    MATCH (r:Prop:Rule)-[:USCOPE]->(:Prop:Implication)-[:IF]->(body:Prop:Conjunction)
    MATCH (r)-[:USCOPE]->(:Prop:Implication)-[:THEN]->(head:Prop)
    RETURN r.id AS id, r.source_line AS line, body.id AS body_id, head.id AS head_id
    ORDER BY line, r.id
    """
    rules = []
    for row in session.run(query):
        head = serialize_prop(session, row["head_id"])
        body = inferred_type_literals_for_rule(session, row["id"]) + serialize_conjunction(session, row["body_id"])
        if body:
            rules.append(f"{head} :- {', '.join(body)}.")
        else:
            rules.append(f"{head}.")
    return rules


def inferred_type_literals_for_rule(session, rule_id: str) -> list[str]:
    rows = session.run(
        """
        MATCH (:Prop:Rule {id:$id})-[r]->(v:Variable)
        WHERE type(r) IN ['UDOMAIN', 'EDOMAIN']
        RETURN DISTINCT v.name AS name, labels(v) AS labels
        ORDER BY v.name
        """,
        id=rule_id,
    )
    literals: set[str] = set()
    for row in rows:
        labels = set(row["labels"])
        for type_name in sorted(TYPE_LABELS & labels):
            literals.add(f"has_type({row['name']},{type_name})")
    return sorted(literals)


def collect_constraints(session) -> list[str]:
    query = """
    MATCH (c:Constraint)-[:VIOLATION_CONDITION]->(body:Prop:Conjunction)
    RETURN c.source_line AS line, body.id AS body_id
    ORDER BY line, c.id
    """
    constraints = []
    for row in session.run(query):
        body = serialize_conjunction(session, row["body_id"])
        constraints.append(f":- {', '.join(body)}.")
    return constraints


def horizon(session) -> int:
    return int(one(session, "MATCH (t:Timepoint) RETURN max(t.t)") or 0)


def write_section(lines: list[str], title: str, body: list[str]) -> None:
    if not body:
        return
    lines.append("")
    lines.append(f"% =====================================")
    lines.append(f"% {title}")
    lines.append(f"% =====================================")
    lines.extend(body)


def compile_lp(session, include_occurrences: bool = True, include_action_possibilities: bool = False) -> str:
    lines: list[str] = [
        "% Generated from Neo4j KG by kg_to_clingo.py",
        f"#const h={horizon(session)}.",
        "time(0..h).",
        "step(0..h-1).",
    ]

    write_section(lines, "Node and Type Declarations", collect_entity_types(session))
    write_section(lines, "Global Predicates", collect_static_facts(session))
    write_section(lines, "Initial State", collect_initial_holds(session))

    write_section(lines, "Query Mode", ["mode(plan)."])
    write_section(lines, "Grounded Action Vocabulary", collect_action_terms(session, include_action_possibilities))
    if include_occurrences:
        write_section(lines, "Selected Actions", collect_occurrences(session))
    if include_action_possibilities:
        write_section(lines, "Concrete Action Possibilities", collect_action_possibilities(session))

    write_section(
        lines,
        "Planning Choice",
        [
            "1 { occurs(A,T) : has_type(A,action) } 1 :-",
            "    mode(plan),",
            "    step(T).",
        ],
    )

    write_section(lines, "Schematic Rules", collect_rules(session))

    write_section(
        lines,
        "Unified Inertia",
        [
            "holds(F,T+1) :-",
            "    initiates(_,F,T).",
            "",
            "holds(F,T+1) :-",
            "    exo_initiates(F,T).",
            "",
            "holds(F,T+1) :-",
            "    holds(F,T),",
            "    step(T),",
            "    not terminates(_,F,T),",
            "    not exo_terminates(F,T).",
        ],
    )

    write_section(lines, "Constraints", collect_constraints(session))

    write_section(
        lines,
        "Optimization",
        [
            "cost(T) :-",
            "    occurs(X,T),",
            "    X != nop.",
            "",
            "bad(T) :-",
            "    occurs(X,T),",
            "    not can_do(X,T).",
            "",
            "#minimize { 10@3,T : bad(T) }.",
            "#minimize { 1@2,T : cost(T) }.",
            "#minimize { (h-T)@1,T : occurs(nop,T) }.",
        ],
    )

    write_section(lines, "Show", ["#show occurs/2.", "#show goal_reached/0."])
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    args = parse_args()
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
            text = compile_lp(
                session,
                include_occurrences=not args.no_occurrences,
                include_action_possibilities=args.include_action_possibilities,
            )
    finally:
        driver.close()

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8")
    print(f"Wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
