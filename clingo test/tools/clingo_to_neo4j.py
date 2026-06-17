from __future__ import annotations

import argparse
import clingo.ast as clingo_ast
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Iterable

import clingo


TYPE_OR_CATEGORY_PREDICATES = {
    "appliance",
    "character",
    "container",
    "door",
    "item",
    "npc",
    "object",
    "place",
}

SCHEMATIC_RULE_PREDICATES = {
    "can_do",
    "initiates",
    "terminates",
    "exo_initiates",
    "exo_terminates",
    "goal_reached",
}

ACTION_RULE_RELS = {
    "can_do": "POSSIBILITY_RULE",
    "initiates": "INITIATION_RULE",
    "terminates": "TERMINATION_RULE",
}

EXO_RULE_RELS = {
    "exo_initiates": "INITIATION_RULE",
    "exo_terminates": "TERMINATION_RULE",
}

ACTION_NAMES = {
    "activate",
    "close",
    "deactivate",
    "give",
    "move",
    "open",
    "put",
    "take",
}

PREDICATE_ARG_TYPES = {
    "appliance": ("object",),
    "closed": ("object",),
    "cold": ("object",),
    "container": ("object",),
    "contains": ("object", "object"),
    "door": ("object",),
    "hot": ("object",),
    "item": ("object",),
    "locked": ("object",),
    "next_to": ("agent", "object"),
    "npc": ("object",),
    "off": ("object",),
    "on": ("object",),
    "open": ("object",),
    "place": ("object",),
    "warm": ("object",),
}


@dataclass(frozen=True)
class TermRecord:
    id: str
    kind: str
    name: str
    signature: str
    arity: int
    args: tuple["TermRecord", ...] = ()


@dataclass(frozen=True)
class AtomRecord:
    id: str
    predicate: str
    signature: str
    arity: int
    args: tuple[TermRecord, ...] = ()


@dataclass
class GraphBuilder:
    view: str = "semantic"
    statements: list[str] = field(default_factory=list)
    seen_nodes: set[tuple[str, str]] = field(default_factory=set)
    seen_rels: set[tuple[str, str, str, str, str]] = field(default_factory=set)

    def line(self, text: str = "") -> None:
        self.statements.append(text)

    def node(self, label: str, key: str, props: dict[str, object]) -> None:
        unique = (label, key)
        if unique in self.seen_nodes:
            return
        self.seen_nodes.add(unique)
        label_part = f":{label}" if label else ""
        self.line(f"MERGE (n{label_part} {{id: {cypher_string(key)}}})")
        clean_props = {k: v for k, v in props.items() if k != "id"}
        if clean_props:
            self.line(f"SET n += {cypher_map(clean_props)}")
        self.line()

    def keyed_node(self, label: str, key_name: str, key_value: object, props: dict[str, object]) -> None:
        unique = (label, f"{key_name}:{key_value}")
        if unique in self.seen_nodes:
            return
        self.seen_nodes.add(unique)
        label_part = f":{label}" if label else ""
        self.line(f"MERGE (n{label_part} {{{key_name}: {cypher_value(key_value)}}})")
        clean_props = {k: v for k, v in props.items() if k != key_name}
        if clean_props:
            self.line(f"SET n += {cypher_map(clean_props)}")
        self.line()

    def rel(
        self,
        from_label: str,
        from_key_name: str,
        from_key_value: object,
        rel_type: str,
        to_label: str,
        to_key_name: str,
        to_key_value: object,
        props: dict[str, object] | None = None,
    ) -> None:
        rel_props = props or {}
        unique = (
            f"{from_label}:{from_key_name}:{from_key_value}",
            rel_type,
            f"{to_label}:{to_key_name}:{to_key_value}",
            repr(sorted(rel_props.items())),
            "",
        )
        if unique in self.seen_rels:
            return
        self.seen_rels.add(unique)
        from_label_part = f":{from_label}" if from_label else ""
        to_label_part = f":{to_label}" if to_label else ""
        self.line(
            f"MATCH (a{from_label_part} {{{from_key_name}: {cypher_value(from_key_value)}}})"
        )
        self.line(
            f"MATCH (b{to_label_part} {{{to_key_name}: {cypher_value(to_key_value)}}})"
        )
        if rel_props:
            self.line(f"MERGE (a)-[r:{rel_type} {cypher_map(rel_props)}]->(b)")
        else:
            self.line(f"MERGE (a)-[:{rel_type}]->(b)")
        self.line()

    def add_label(self, label: str, key_name: str, key_value: object, added_label: str) -> None:
        label_part = f":{label}" if label else ""
        self.line(f"MATCH (n{label_part} {{{key_name}: {cypher_value(key_value)}}})")
        self.line(f"SET n:{cypher_label(added_label)}")
        self.line()


def cypher_string(value: str) -> str:
    return repr(value)


def cypher_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if value is None:
        return "null"
    return cypher_string(str(value))


def cypher_label(value: str) -> str:
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        return value
    return f"`{value.replace('`', '``')}`"


def cypher_map(values: dict[str, object]) -> str:
    items = ", ".join(f"{key}: {cypher_value(value)}" for key, value in sorted(values.items()))
    return "{" + items + "}"


def proposition_label(term: TermRecord) -> str:
    args = [arg.name for arg in term.args]

    if term.arity == 0:
        return term.name

    if term.name == "has" and len(args) == 2:
        return f"{args[0]} has {args[1]}"
    if term.name == "contains" and len(args) == 2:
        return f"{args[0]} contains {args[1]}"
    if term.name == "next_to" and len(args) == 2:
        return f"{args[0]} is next to {args[1]}"
    if len(args) == 1:
        return f"{args[0]} is {term.name}"
    if len(args) == 2:
        return f"{term.name} applies to {args[0]} and {args[1]}"

    joined = ", ".join(args)
    return f"{term.name} applies to {joined}"


def action_label(action: TermRecord) -> str:
    if action.arity == 0:
        return action.name
    return f"{action.name}({', '.join(arg.name for arg in action.args)})"


def mechanism_label(kind: str, fluent: TermRecord) -> str:
    effect = "initiates" if kind == "exo_initiates" else "terminates"
    return f"exogenous mechanism {effect} {proposition_label(fluent)}"


def term_id(symbol: clingo.Symbol) -> str:
    if symbol.type == clingo.SymbolType.Number:
        return f"number:{symbol.number}"
    if symbol.type == clingo.SymbolType.String:
        return f"string:{symbol.string}"
    if symbol.type == clingo.SymbolType.Function:
        if len(symbol.arguments) == 0:
            return f"const:{symbol.name}"
        arg_ids = ",".join(term_id(arg) for arg in symbol.arguments)
        return f"fun:{symbol.name}({arg_ids})"
    return f"term:{str(symbol)}"


def term_record(symbol: clingo.Symbol) -> TermRecord:
    if symbol.type == clingo.SymbolType.Number:
        return TermRecord(
            id=term_id(symbol),
            kind="number",
            name=str(symbol.number),
            signature=str(symbol),
            arity=0,
        )
    if symbol.type == clingo.SymbolType.String:
        return TermRecord(
            id=term_id(symbol),
            kind="string",
            name=symbol.string,
            signature=str(symbol),
            arity=0,
        )
    if symbol.type == clingo.SymbolType.Function:
        args = tuple(term_record(arg) for arg in symbol.arguments)
        kind = "constant" if not args else "function"
        return TermRecord(
            id=term_id(symbol),
            kind=kind,
            name=symbol.name,
            signature=str(symbol),
            arity=len(args),
            args=args,
        )
    return TermRecord(
        id=term_id(symbol),
        kind=symbol.type.name.lower(),
        name=str(symbol),
        signature=str(symbol),
        arity=0,
    )


def atom_record(symbol: clingo.Symbol) -> AtomRecord:
    args = tuple(term_record(arg) for arg in symbol.arguments)
    arg_ids = ",".join(arg.id for arg in args)
    atom_id = f"atom:{symbol.name}({arg_ids})"
    return AtomRecord(
        id=atom_id,
        predicate=symbol.name,
        signature=str(symbol),
        arity=len(args),
        args=args,
    )


def solve_optimal_atoms(filename: str) -> tuple[list[clingo.Symbol], list[int], bool]:
    ctl = clingo.Control(["--models=0", "--opt-mode=opt"])
    ctl.load(filename)
    ctl.ground([("base", [])])

    best_atoms: list[clingo.Symbol] = []
    best_cost: list[int] = []

    with ctl.solve(yield_=True) as handle:
        for model in handle:
            best_atoms = list(model.symbols(atoms=True))
            best_cost = list(model.cost)
        result = handle.get()

    if not result.satisfiable:
        raise RuntimeError(f"No satisfiable model found for {filename}")

    return best_atoms, best_cost, result.exhausted


def emit_constraints(graph: GraphBuilder) -> None:
    graph.line("// Idempotency constraints")
    if graph.view == "full":
        graph.line("CREATE CONSTRAINT kg_term_id IF NOT EXISTS FOR (n:Term) REQUIRE n.id IS UNIQUE;")
        graph.line("CREATE CONSTRAINT kg_atom_id IF NOT EXISTS FOR (n:Atom) REQUIRE n.id IS UNIQUE;")
    graph.line("CREATE CONSTRAINT kg_predicate_name IF NOT EXISTS FOR (n:Predicate) REQUIRE n.name IS UNIQUE;")
    graph.line("CREATE CONSTRAINT kg_timepoint_t IF NOT EXISTS FOR (n:Timepoint) REQUIRE n.t IS UNIQUE;")
    graph.line("CREATE CONSTRAINT kg_action_id IF NOT EXISTS FOR (n:Action) REQUIRE n.id IS UNIQUE;")
    graph.line("CREATE CONSTRAINT kg_constraint_id IF NOT EXISTS FOR (n:Constraint) REQUIRE n.id IS UNIQUE;")
    graph.line("CREATE CONSTRAINT kg_mechanism_id IF NOT EXISTS FOR (n:Mechanism) REQUIRE n.id IS UNIQUE;")
    graph.line("CREATE CONSTRAINT kg_prop_id IF NOT EXISTS FOR (n:Prop) REQUIRE n.id IS UNIQUE;")
    graph.line("CREATE CONSTRAINT kg_fluent_id IF NOT EXISTS FOR (n:Fluent) REQUIRE n.id IS UNIQUE;")
    graph.line("CREATE CONSTRAINT kg_goal_id IF NOT EXISTS FOR (n:Goal) REQUIRE n.id IS UNIQUE;")
    graph.line("CREATE CONSTRAINT kg_variable_id IF NOT EXISTS FOR (n:Variable) REQUIRE n.id IS UNIQUE;")
    graph.line("CREATE CONSTRAINT kg_term_template_id IF NOT EXISTS FOR (n:TermTemplate) REQUIRE n.id IS UNIQUE;")
    graph.line("CREATE CONSTRAINT kg_occurrence_id IF NOT EXISTS FOR (n:ActionOccurrence) REQUIRE n.id IS UNIQUE;")
    graph.line("CREATE CONSTRAINT kg_possible_id IF NOT EXISTS FOR (n:ActionPossible) REQUIRE n.id IS UNIQUE;")
    graph.line()


def emit_term(graph: GraphBuilder, term: TermRecord) -> None:
    if graph.view != "full":
        emit_entity_reference(graph, term)
        return

    graph.node(
        "Term",
        term.id,
        {
            "id": term.id,
            "kind": term.kind,
            "name": term.name,
            "signature": term.signature,
            "arity": term.arity,
        },
    )

    if term.kind == "constant":
        graph.keyed_node("", "name", term.name, {"name": term.name})
        graph.rel("Term", "id", term.id, "DENOTES", "", "name", term.name)

    for index, arg in enumerate(term.args, start=1):
        emit_term(graph, arg)
        graph.rel("Term", "id", term.id, f"ARG_{index}", "Term", "id", arg.id)


def emit_entity_reference(graph: GraphBuilder, term: TermRecord) -> None:
    if term.kind == "constant":
        graph.keyed_node("", "name", term.name, {"name": term.name})
        return

    for arg in term.args:
        emit_entity_reference(graph, arg)


def action_concept_id(name: str, arity: int) -> str:
    return f"action:{name}/{arity}"


def emit_action_concept(graph: GraphBuilder, name: str, arity: int) -> str:
    action_id = action_concept_id(name, arity)
    graph.node(
        "Action",
        action_id,
        {
            "id": action_id,
            "name": name,
            "signature": f"{name}/{arity}",
            "arity": arity,
            "label": f"{name}/{arity}",
        },
    )
    graph.rel("Model", "id", "optimal", "HAS_ACTION", "Action", "id", action_id)
    return action_id


def emit_action(graph: GraphBuilder, action: TermRecord) -> str:
    return emit_action_concept(graph, action.name, action.arity)


def emit_exogenous_mechanism(graph: GraphBuilder, kind: str, fluent: TermRecord) -> str:
    mechanism_id = f"mechanism:{kind}:{fluent.id}"
    name = f"{kind}({fluent.signature})"
    graph.node(
        "Mechanism",
        mechanism_id,
        {
            "id": mechanism_id,
            "name": name,
            "label": mechanism_label(kind, fluent),
            "kind": kind,
            "signature": name,
        },
    )
    graph.line(f"MATCH (n:Mechanism {{id: {cypher_value(mechanism_id)}}})")
    graph.line("SET n:ExogenousMechanism")
    graph.line()
    graph.rel("Model", "id", "optimal", "HAS_MECHANISM", "Mechanism", "id", mechanism_id)
    return mechanism_id


def emit_goal(graph: GraphBuilder) -> str:
    goal_id = "goal:goal_reached"
    graph.node(
        "Goal",
        goal_id,
        {
            "id": goal_id,
            "name": "goal_reached",
            "label": "goal reached",
            "signature": "goal_reached",
        },
    )
    graph.rel("Model", "id", "optimal", "HAS_GOAL", "Goal", "id", goal_id)
    return goal_id


def emit_proposition(graph: GraphBuilder, fluent: TermRecord) -> None:
    label = proposition_label(fluent)
    graph.node(
        "Prop",
        fluent.id,
        {
            "id": fluent.id,
            "name": fluent.signature,
            "label": label,
            "predicate": fluent.name,
            "signature": fluent.signature,
            "arity": fluent.arity,
        },
    )
    graph.keyed_node("Predicate", "name", fluent.name, {"name": fluent.name})
    graph.rel("Prop", "id", fluent.id, "PREDICATE", "Predicate", "name", fluent.name)
    for index, arg in enumerate(fluent.args, start=1):
        if graph.view == "full":
            emit_term(graph, arg)
            graph.rel("Prop", "id", fluent.id, f"ARG_{index}", "Term", "id", arg.id)
        if arg.kind == "constant":
            graph.keyed_node("", "name", arg.name, {"name": arg.name})
            graph.rel("Prop", "id", fluent.id, f"ARG_{index}", "", "name", arg.name)
        else:
            emit_entity_reference(graph, arg)


def emit_variable(graph: GraphBuilder, rule_id: str, name: str) -> str:
    variable_id = f"{rule_id}:var:{name}"
    graph.node(
        "Variable",
        variable_id,
        {
            "id": variable_id,
            "name": name,
            "rule_id": rule_id,
        },
    )
    return variable_id


def annotate_variable_type(graph: GraphBuilder, rule_id: str, name: str, type_name: str) -> None:
    variable_id = emit_variable(graph, rule_id, name)
    graph.add_label("Variable", "id", variable_id, type_name)


def annotate_term_types(
    graph: GraphBuilder,
    rule_id: str,
    node: clingo_ast.AST,
    expected_type: str | None = None,
) -> None:
    if node.ast_type == clingo_ast.ASTType.Variable:
        if expected_type is not None:
            annotate_variable_type(graph, rule_id, node.name, expected_type)
        return

    if node.ast_type == clingo_ast.ASTType.SymbolicAtom:
        annotate_term_types(graph, rule_id, node.symbol, expected_type)
        return

    if node.ast_type != clingo_ast.ASTType.Function:
        return

    if node.name == "holds" and len(node.arguments) == 2:
        annotate_term_types(graph, rule_id, node.arguments[0])
        annotate_term_types(graph, rule_id, node.arguments[1], "time")
        return

    if node.name in {"can_do", "occurs"} and len(node.arguments) == 2:
        annotate_action_template_types(graph, rule_id, node.arguments[0])
        annotate_term_types(graph, rule_id, node.arguments[1], "time")
        return

    if node.name in {"initiates", "terminates"} and len(node.arguments) == 3:
        annotate_action_template_types(graph, rule_id, node.arguments[0])
        annotate_term_types(graph, rule_id, node.arguments[1])
        annotate_term_types(graph, rule_id, node.arguments[2], "time")
        return

    if node.name in {"exo_initiates", "exo_terminates"} and len(node.arguments) == 2:
        annotate_term_types(graph, rule_id, node.arguments[0])
        annotate_term_types(graph, rule_id, node.arguments[1], "time")
        return

    arg_types = PREDICATE_ARG_TYPES.get(node.name, ())
    for index, arg in enumerate(node.arguments):
        expected = arg_types[index] if index < len(arg_types) else None
        annotate_term_types(graph, rule_id, arg, expected)


def annotate_action_template_types(graph: GraphBuilder, rule_id: str, node: clingo_ast.AST) -> None:
    if node.ast_type != clingo_ast.ASTType.Function or node.name not in ACTION_NAMES:
        annotate_term_types(graph, rule_id, node)
        return

    for index, arg in enumerate(node.arguments, start=1):
        expected = "agent" if index == 1 else "object"
        annotate_term_types(graph, rule_id, arg, expected)


def annotate_rule_variable_types(graph: GraphBuilder, rule_id: str, rule: clingo_ast.AST) -> None:
    for literal in [rule.head, *rule.body]:
        typed_variable = schema_type_literal(literal)
        if typed_variable is not None:
            variable, type_name = typed_variable
            annotate_variable_type(graph, rule_id, variable, type_name)
            continue
        if literal.ast_type == clingo_ast.ASTType.Literal:
            annotate_term_types(graph, rule_id, literal.atom)


def emit_prop_node(
    graph: GraphBuilder,
    prop_id: str,
    kind: str,
    signature: str,
    extra: dict[str, object] | None = None,
) -> None:
    props = {
        "id": prop_id,
        "kind": kind,
        "name": signature,
        "signature": signature,
    }
    if extra:
        props.update(extra)
    graph.node("Prop", prop_id, props)
    graph.add_label("Prop", "id", prop_id, kind)


def ast_function_name(node: clingo_ast.AST) -> str | None:
    if node.ast_type == clingo_ast.ASTType.Literal:
        return ast_function_name(node.atom)
    if node.ast_type == clingo_ast.ASTType.SymbolicAtom:
        return ast_function_name(node.symbol)
    if node.ast_type == clingo_ast.ASTType.Function:
        return node.name
    return None


def ast_variables(node: clingo_ast.AST) -> set[str]:
    variables: set[str] = set()

    def visit(value: object) -> None:
        if isinstance(value, clingo_ast.AST):
            if value.ast_type == clingo_ast.ASTType.Variable:
                variables.add(value.name)
            for _, child in value.items():
                visit(child)
        elif isinstance(value, (list, tuple)) or type(value).__name__ == "ASTSequence":
            for child in value:
                visit(child)

    visit(node)
    return variables


def emit_schema_term_ref(
    graph: GraphBuilder,
    rule_id: str,
    node: clingo_ast.AST,
) -> tuple[str, str, object]:
    if node.ast_type == clingo_ast.ASTType.Variable:
        return "Variable", "id", emit_variable(graph, rule_id, node.name)

    if node.ast_type == clingo_ast.ASTType.SymbolicTerm:
        symbol = node.symbol
        if symbol.type == clingo.SymbolType.Function and len(symbol.arguments) == 0:
            graph.keyed_node("", "name", symbol.name, {"name": symbol.name})
            return "", "name", symbol.name
        record = term_record(symbol)
        emit_entity_reference(graph, record)
        return "", "name", record.name

    if node.ast_type == clingo_ast.ASTType.SymbolicAtom:
        return emit_schema_term_ref(graph, rule_id, node.symbol)

    if node.ast_type == clingo_ast.ASTType.Function:
        term_id_value = f"{rule_id}:term:{str(node)}"
        graph.node(
            "TermTemplate",
            term_id_value,
            {
                "id": term_id_value,
                "name": node.name,
                "signature": str(node),
                "arity": len(node.arguments),
            },
        )
        if node.name not in {"holds", "can_do", "occurs", "initiates", "terminates", "exo_initiates", "exo_terminates"}:
            graph.keyed_node("Predicate", "name", node.name, {"name": node.name})
            graph.rel("TermTemplate", "id", term_id_value, "PREDICATE", "Predicate", "name", node.name)
        for index, arg in enumerate(node.arguments, start=1):
            to_label, to_key, to_value = emit_schema_term_ref(graph, rule_id, arg)
            graph.rel("TermTemplate", "id", term_id_value, f"ARG_{index}", to_label, to_key, to_value)
        return "TermTemplate", "id", term_id_value

    graph.node(
        "TermTemplate",
        f"{rule_id}:term:{str(node)}",
        {"id": f"{rule_id}:term:{str(node)}", "name": str(node), "signature": str(node), "arity": 0},
    )
    return "TermTemplate", "id", f"{rule_id}:term:{str(node)}"


def emit_action_concept_from_term(graph: GraphBuilder, term: clingo_ast.AST) -> str | None:
    if term.ast_type != clingo_ast.ASTType.Function:
        return None
    return emit_action_concept(graph, term.name, len(term.arguments))


def emit_action_template(
    graph: GraphBuilder,
    rule_id: str,
    action_term: clingo_ast.AST,
) -> tuple[str, str, object]:
    if action_term.ast_type != clingo_ast.ASTType.Function:
        return emit_schema_term_ref(graph, rule_id, action_term)

    action_concept = emit_action_concept_from_term(graph, action_term)
    action_id = f"{rule_id}:action_term:{str(action_term)}"
    graph.node(
        "ActionTemplate",
        action_id,
        {
            "id": action_id,
            "name": action_term.name,
            "signature": str(action_term),
            "arity": len(action_term.arguments),
            "label": str(action_term),
        },
    )
    if action_concept:
        graph.rel("ActionTemplate", "id", action_id, "INSTANCE_OF_ACTION", "Action", "id", action_concept)
    for index, arg in enumerate(action_term.arguments, start=1):
        to_label, to_key, to_value = emit_schema_term_ref(graph, rule_id, arg)
        graph.rel("ActionTemplate", "id", action_id, f"ARG_{index}", to_label, to_key, to_value)
    return "ActionTemplate", "id", action_id


def emit_atom_prop(
    graph: GraphBuilder,
    rule_id: str,
    atom: clingo_ast.AST,
    prop_id: str,
) -> str:
    if atom.ast_type == clingo_ast.ASTType.SymbolicAtom:
        return emit_atom_prop(graph, rule_id, atom.symbol, prop_id)

    if atom.ast_type != clingo_ast.ASTType.Function:
        emit_prop_node(graph, prop_id, "Atom", str(atom), {"predicate": str(atom), "arity": 0})
        return prop_id

    if atom.name == "holds" and len(atom.arguments) == 2:
        fluent, time = atom.arguments
        fluent_name = fluent.name if fluent.ast_type == clingo_ast.ASTType.Function else str(fluent)
        arity = len(fluent.arguments) if fluent.ast_type == clingo_ast.ASTType.Function else 0
        emit_prop_node(graph, prop_id, "Atom", str(atom), {"predicate": fluent_name, "arity": arity, "temporal": True})
        graph.keyed_node("Predicate", "name", fluent_name, {"name": fluent_name})
        graph.rel("Prop", "id", prop_id, "PREDICATE", "Predicate", "name", fluent_name)
        if fluent.ast_type == clingo_ast.ASTType.Function:
            for index, arg in enumerate(fluent.arguments, start=1):
                to_label, to_key, to_value = emit_schema_term_ref(graph, rule_id, arg)
                graph.rel("Prop", "id", prop_id, f"ARG_{index}", to_label, to_key, to_value)
        to_label, to_key, to_value = emit_schema_term_ref(graph, rule_id, time)
        graph.rel("Prop", "id", prop_id, "TIME_ARG", to_label, to_key, to_value)
        return prop_id

    emit_prop_node(graph, prop_id, "Atom", str(atom), {"predicate": atom.name, "arity": len(atom.arguments)})
    graph.keyed_node("Predicate", "name", atom.name, {"name": atom.name})
    graph.rel("Prop", "id", prop_id, "PREDICATE", "Predicate", "name", atom.name)

    if atom.name in {"can_do", "occurs"} and len(atom.arguments) == 2:
        to_label, to_key, to_value = emit_action_template(graph, rule_id, atom.arguments[0])
        graph.rel("Prop", "id", prop_id, "ACTION", to_label, to_key, to_value)
        to_label, to_key, to_value = emit_schema_term_ref(graph, rule_id, atom.arguments[1])
        graph.rel("Prop", "id", prop_id, "TIME_ARG", to_label, to_key, to_value)
        return prop_id

    if atom.name in {"initiates", "terminates"} and len(atom.arguments) == 3:
        to_label, to_key, to_value = emit_action_template(graph, rule_id, atom.arguments[0])
        graph.rel("Prop", "id", prop_id, "ACTION", to_label, to_key, to_value)
        effect_id = f"{prop_id}:effect"
        emit_atom_prop(graph, rule_id, atom.arguments[1], effect_id)
        graph.rel("Prop", "id", prop_id, "EFFECT", "Prop", "id", effect_id)
        to_label, to_key, to_value = emit_schema_term_ref(graph, rule_id, atom.arguments[2])
        graph.rel("Prop", "id", prop_id, "TIME_ARG", to_label, to_key, to_value)
        return prop_id

    if atom.name in {"exo_initiates", "exo_terminates"} and len(atom.arguments) == 2:
        effect_id = f"{prop_id}:effect"
        emit_atom_prop(graph, rule_id, atom.arguments[0], effect_id)
        graph.rel("Prop", "id", prop_id, "EFFECT", "Prop", "id", effect_id)
        to_label, to_key, to_value = emit_schema_term_ref(graph, rule_id, atom.arguments[1])
        graph.rel("Prop", "id", prop_id, "TIME_ARG", to_label, to_key, to_value)
        return prop_id

    for index, arg in enumerate(atom.arguments, start=1):
        to_label, to_key, to_value = emit_schema_term_ref(graph, rule_id, arg)
        graph.rel("Prop", "id", prop_id, f"ARG_{index}", to_label, to_key, to_value)
    return prop_id


def comparison_operator_name(operator: object) -> str:
    return {
        int(clingo_ast.ComparisonOperator.Equal): "=",
        int(clingo_ast.ComparisonOperator.NotEqual): "!=",
        int(clingo_ast.ComparisonOperator.LessThan): "<",
        int(clingo_ast.ComparisonOperator.LessEqual): "<=",
        int(clingo_ast.ComparisonOperator.GreaterThan): ">",
        int(clingo_ast.ComparisonOperator.GreaterEqual): ">=",
    }.get(int(operator), str(operator))


def schema_type_literal(literal: clingo_ast.AST) -> tuple[str, str] | None:
    if literal.sign != clingo_ast.Sign.NoSign:
        return None
    if literal.atom.ast_type != clingo_ast.ASTType.SymbolicAtom:
        return None
    atom = literal.atom.symbol
    if atom.ast_type != clingo_ast.ASTType.Function:
        return None
    if atom.name != "has_type" or len(atom.arguments) != 2:
        return None

    subject, type_term = atom.arguments
    if subject.ast_type != clingo_ast.ASTType.Variable:
        return None
    if type_term.ast_type != clingo_ast.ASTType.SymbolicTerm:
        return None
    symbol = type_term.symbol
    if symbol.type != clingo.SymbolType.Function or symbol.arguments:
        return None
    return subject.name, symbol.name


def emit_variable_type_domains(graph: GraphBuilder, rule_id: str, rule: clingo_ast.AST) -> None:
    return


def emit_literal_prop(
    graph: GraphBuilder,
    rule_id: str,
    literal: clingo_ast.AST,
    prop_id: str,
) -> str:
    if literal.sign != clingo_ast.Sign.NoSign:
        emit_prop_node(graph, prop_id, "Negation", str(literal), {"operator": "not"})
        inner_id = f"{prop_id}:neg"
        emit_atom_prop(graph, rule_id, literal.atom, inner_id)
        graph.rel("Prop", "id", prop_id, "NEG", "Prop", "id", inner_id)
        return prop_id

    if literal.atom.ast_type == clingo_ast.ASTType.Comparison:
        comparison = literal.atom
        emit_prop_node(graph, prop_id, "Comparison", str(literal), {"predicate": "comparison", "arity": 2})
        graph.keyed_node("Predicate", "name", "comparison", {"name": "comparison"})
        graph.rel("Prop", "id", prop_id, "PREDICATE", "Predicate", "name", "comparison")
        left_label, left_key, left_value = emit_schema_term_ref(graph, rule_id, comparison.term)
        graph.rel("Prop", "id", prop_id, "ARG_1", left_label, left_key, left_value)
        for guard in comparison.guards:
            graph.line(f"MATCH (n:Prop {{id: {cypher_value(prop_id)}}})")
            graph.line(f"SET n.operator = {cypher_value(comparison_operator_name(guard.comparison))}")
            graph.line()
            right_label, right_key, right_value = emit_schema_term_ref(graph, rule_id, guard.term)
            graph.rel("Prop", "id", prop_id, "ARG_2", right_label, right_key, right_value)
        return prop_id

    return emit_atom_prop(graph, rule_id, literal.atom, prop_id)


def emit_rule_formula(graph: GraphBuilder, rule: clingo_ast.AST, index: int) -> None:
    head_predicate = ast_function_name(rule.head)
    if head_predicate not in SCHEMATIC_RULE_PREDICATES:
        return

    line = rule.location.begin.line
    rule_id = f"rule:{line}:{index}:{head_predicate}"
    root_id = f"{rule_id}:forall"
    body_id = f"{rule_id}:body"
    implication_id = f"{rule_id}:implication"
    head_id = f"{rule_id}:head"

    emit_prop_node(
        graph,
        root_id,
        "Universal",
        str(rule),
        {"rule_id": rule_id, "source_line": line, "head_predicate": head_predicate},
    )
    graph.add_label("Prop", "id", root_id, "Rule")
    graph.rel("Model", "id", "optimal", "HAS_RULE", "Prop", "id", root_id)

    head_variables = sorted(ast_variables(rule.head))
    body_variables = sorted({name for literal in rule.body for name in ast_variables(literal)})
    for name in head_variables:
        graph.rel("Prop", "id", root_id, "UDOMAIN", "Variable", "id", emit_variable(graph, rule_id, name))
    for name in body_variables:
        if name not in head_variables:
            graph.rel("Prop", "id", root_id, "EDOMAIN", "Variable", "id", emit_variable(graph, rule_id, name))
    emit_variable_type_domains(graph, rule_id, rule)
    annotate_rule_variable_types(graph, rule_id, rule)

    emit_prop_node(graph, implication_id, "Implication", str(rule), {"rule_id": rule_id})
    graph.rel("Prop", "id", root_id, "USCOPE", "Prop", "id", implication_id)

    body_literals = [literal for literal in rule.body if schema_type_literal(literal) is None]
    emit_prop_node(graph, body_id, "Conjunction", "; ".join(str(lit) for lit in body_literals), {"rule_id": rule_id})
    for body_index, literal in enumerate(body_literals, start=1):
        child_id = f"{rule_id}:body:{body_index}"
        emit_literal_prop(graph, rule_id, literal, child_id)
        graph.rel("Prop", "id", body_id, "AND", "Prop", "id", child_id, {"position": body_index})

    emit_literal_prop(graph, rule_id, rule.head, head_id)
    graph.rel("Prop", "id", implication_id, "IF", "Prop", "id", body_id)
    graph.rel("Prop", "id", implication_id, "THEN", "Prop", "id", head_id)

    head_atom = rule.head.atom.symbol
    if head_predicate in ACTION_RULE_RELS and head_atom.arguments:
        action_arg = head_atom.arguments[0]
        if head_predicate == "can_do" and action_arg.ast_type == clingo_ast.ASTType.Function:
            action_id = emit_action_concept_from_term(graph, action_arg)
        elif head_predicate in {"initiates", "terminates"} and action_arg.ast_type == clingo_ast.ASTType.Function:
            action_id = emit_action_concept_from_term(graph, action_arg)
        else:
            action_id = None
        if action_id:
            graph.rel("Action", "id", action_id, ACTION_RULE_RELS[head_predicate], "Prop", "id", root_id)

    if head_predicate in EXO_RULE_RELS:
        mechanism_id = f"mechanism_schema:{line}:{head_predicate}:{str(head_atom.arguments[0])}"
        graph.node(
            "Mechanism",
            mechanism_id,
            {
                "id": mechanism_id,
                "name": f"{head_predicate}({head_atom.arguments[0]})",
                "signature": str(head_atom),
                "kind": head_predicate,
                "label": f"{head_predicate} {head_atom.arguments[0]}",
            },
        )
        graph.add_label("Mechanism", "id", mechanism_id, "MechanismSchema")
        graph.add_label("Mechanism", "id", mechanism_id, "ExogenousMechanism")
        graph.rel("Model", "id", "optimal", "HAS_MECHANISM_SCHEMA", "Mechanism", "id", mechanism_id)
        graph.rel("Mechanism", "id", mechanism_id, EXO_RULE_RELS[head_predicate], "Prop", "id", root_id)

    if head_predicate == "goal_reached":
        graph.rel("Goal", "id", emit_goal(graph), "SATISFIED_BY", "Prop", "id", root_id)


def is_constraint_rule(rule: clingo_ast.AST) -> bool:
    return (
        rule.ast_type == clingo_ast.ASTType.Rule
        and rule.head.ast_type == clingo_ast.ASTType.Literal
        and rule.head.atom.ast_type == clingo_ast.ASTType.BooleanConstant
        and not bool(rule.head.atom.value)
    )


def emit_constraint_formula(graph: GraphBuilder, rule: clingo_ast.AST, index: int) -> None:
    line = rule.location.begin.line
    constraint_id = f"constraint:{line}:{index}"
    body_id = f"{constraint_id}:body"
    kind = "goal" if any(ast_function_name(literal) == "goal_reached" for literal in rule.body) else "dynamic"
    graph.node(
        "Constraint",
        constraint_id,
        {
            "id": constraint_id,
            "name": f"constraint at line {line}",
            "kind": kind,
            "signature": str(rule),
            "source_line": line,
        },
    )
    graph.add_label("Constraint", "id", constraint_id, "DynamicConstraint")
    if kind == "goal":
        graph.add_label("Constraint", "id", constraint_id, "GoalConstraint")
    graph.rel("Model", "id", "optimal", "HAS_CONSTRAINT", "Constraint", "id", constraint_id)

    emit_prop_node(graph, body_id, "Conjunction", "; ".join(str(lit) for lit in rule.body), {"constraint_id": constraint_id})
    graph.rel("Constraint", "id", constraint_id, "VIOLATION_CONDITION", "Prop", "id", body_id)
    annotate_rule_variable_types(graph, constraint_id, rule)
    for body_index, literal in enumerate(rule.body, start=1):
        child_id = f"{constraint_id}:body:{body_index}"
        emit_literal_prop(graph, constraint_id, literal, child_id)
        graph.rel("Prop", "id", body_id, "AND", "Prop", "id", child_id, {"position": body_index})


def emit_schematic_constraints(graph: GraphBuilder, source: str) -> None:
    constraints: list[clingo_ast.AST] = []

    def collect(node: clingo_ast.AST) -> None:
        if is_constraint_rule(node):
            constraints.append(node)

    clingo_ast.parse_files([source], collect)
    for index, constraint in enumerate(constraints, start=1):
        emit_constraint_formula(graph, constraint, index)


def emit_schematic_rules(graph: GraphBuilder, source: str) -> None:
    rules: list[clingo_ast.AST] = []

    def collect(node: clingo_ast.AST) -> None:
        if node.ast_type == clingo_ast.ASTType.Rule:
            head_predicate = ast_function_name(node.head)
            if head_predicate in SCHEMATIC_RULE_PREDICATES:
                rules.append(node)

    clingo_ast.parse_files([source], collect)
    for index, rule in enumerate(rules, start=1):
        emit_rule_formula(graph, rule, index)


def emit_fluent_structure(graph: GraphBuilder, fluent_id: str, fluent: TermRecord) -> None:
    graph.keyed_node("Predicate", "name", fluent.name, {"name": fluent.name})
    graph.rel("Fluent", "id", fluent_id, "PREDICATE", "Predicate", "name", fluent.name)
    for index, arg in enumerate(fluent.args, start=1):
        if graph.view == "full":
            graph.rel("Fluent", "id", fluent_id, f"ARG_{index}", "Term", "id", arg.id)
        if arg.kind == "constant":
            graph.keyed_node("", "name", arg.name, {"name": arg.name})
            graph.rel("Fluent", "id", fluent_id, f"ARG_{index}", "", "name", arg.name)


def emit_holds_occurrence(
    graph: GraphBuilder,
    atom: AtomRecord | None,
    fluent: TermRecord,
    t: int,
) -> None:
    label = proposition_label(fluent)
    holds_id = f"holds:{fluent.id}@{t}"
    graph.node(
        "Fluent",
        holds_id,
        {
            "id": holds_id,
            "name": f"{fluent.signature} @ {t}",
            "label": f"{label} at t={t}",
            "signature": f"holds({fluent.signature},{t})",
            "time": t,
        },
    )
    graph.rel("Timepoint", "t", t, "HOLDS", "Fluent", "id", holds_id)
    emit_fluent_structure(graph, holds_id, fluent)
    if graph.view == "full" and atom is not None:
        graph.rel("Fluent", "id", holds_id, "FROM_ATOM", "Atom", "id", atom.id)


def emit_action_fluent_pointers(graph: GraphBuilder, fluent_id: str, action: TermRecord) -> None:
    action_id = emit_action(graph, action)
    graph.rel("Fluent", "id", fluent_id, "ACTION", "Action", "id", action_id)
    for index, arg in enumerate(action.args, start=1):
        if graph.view == "full":
            graph.rel("Fluent", "id", fluent_id, f"ARG_{index}", "Term", "id", arg.id)
        if arg.kind == "constant":
            graph.keyed_node("", "name", arg.name, {"name": arg.name})
            graph.rel("Fluent", "id", fluent_id, f"ARG_{index}", "", "name", arg.name)


def emit_action_occurrence(graph: GraphBuilder, action: TermRecord, t: int) -> str:
    occurrence_id = f"occurs:{action.id}@{t}"
    label = action_label(action)
    emit_model_timepoint(graph, t)
    emit_action(graph, action)
    graph.node(
        "Fluent",
        occurrence_id,
        {
            "id": occurrence_id,
            "name": f"{action.signature} @ {t}",
            "label": f"{label} occurs at t={t}",
            "time": t,
            "signature": f"occurs({action.signature},{t})",
        },
    )
    graph.add_label("Fluent", "id", occurrence_id, "ActionOccurrence")
    graph.rel("Timepoint", "t", t, "HOLDS", "Fluent", "id", occurrence_id)
    emit_action_fluent_pointers(graph, occurrence_id, action)
    return occurrence_id


def emit_atom(graph: GraphBuilder, atom: AtomRecord) -> None:
    if graph.view != "full":
        return

    graph.node(
        "Atom",
        atom.id,
        {
            "id": atom.id,
            "predicate": atom.predicate,
            "signature": atom.signature,
            "arity": atom.arity,
        },
    )
    graph.keyed_node("Predicate", "name", atom.predicate, {"name": atom.predicate})

    for index, arg in enumerate(atom.args, start=1):
        emit_term(graph, arg)
        graph.rel("Atom", "id", atom.id, f"ARG_{index}", "Term", "id", arg.id)


def int_arg(term: TermRecord) -> int | None:
    if term.kind != "number":
        return None
    return int(term.name)


def emit_model_timepoint(graph: GraphBuilder, t: int) -> None:
    graph.keyed_node("Timepoint", "t", t, {"t": t})
    graph.rel("Model", "id", "optimal", "HAS_TIMEPOINT", "Timepoint", "t", t)


def emit_static_fact(graph: GraphBuilder, atom: AtomRecord) -> None:
    fact_id = f"fact:{atom.id}"
    graph.node(
        "Prop",
        fact_id,
        {
            "id": fact_id,
            "kind": "Atom",
            "name": atom.signature,
            "signature": atom.signature,
            "predicate": atom.predicate,
            "arity": atom.arity,
        },
    )
    graph.add_label("Prop", "id", fact_id, "Atom")
    graph.keyed_node("Predicate", "name", atom.predicate, {"name": atom.predicate})
    graph.rel("Prop", "id", fact_id, "PREDICATE", "Predicate", "name", atom.predicate)
    graph.rel("Model", "id", "optimal", "HAS_FACT", "Prop", "id", fact_id)
    for index, arg in enumerate(atom.args, start=1):
        if arg.kind == "constant":
            graph.keyed_node("", "name", arg.name, {"name": arg.name})
            graph.rel("Prop", "id", fact_id, f"ARG_{index}", "", "name", arg.name)
        else:
            emit_entity_reference(graph, arg)


def emit_semantic_projection(graph: GraphBuilder, atom: AtomRecord) -> None:
    if atom.predicate == "has_type" and len(atom.args) == 2:
        subject, type_term = atom.args
        if type_term.kind != "constant":
            return
        if type_term.name == "action":
            return

        if subject.kind == "constant":
            graph.keyed_node("", "name", subject.name, {"name": subject.name})
            graph.add_label("", "name", subject.name, type_term.name)
        return

    if atom.predicate in TYPE_OR_CATEGORY_PREDICATES and len(atom.args) == 1:
        emit_static_fact(graph, atom)
        return

    if atom.predicate == "time" and len(atom.args) == 1:
        t = int_arg(atom.args[0])
        if t is not None:
            emit_model_timepoint(graph, t)
        return

    if atom.predicate == "step" and len(atom.args) == 1:
        t = int_arg(atom.args[0])
        if t is not None:
            graph.keyed_node("Timepoint", "t", t, {"t": t, "is_step": True})
            graph.rel("Model", "id", "optimal", "HAS_TIMEPOINT", "Timepoint", "t", t)
        return

    if atom.predicate == "action" and len(atom.args) == 1:
        if graph.view == "full":
            emit_action(graph, atom.args[0])
        return

    if atom.predicate == "goal_reached" and len(atom.args) == 0:
        graph.rel("Model", "id", "optimal", "ACHIEVES", "Goal", "id", emit_goal(graph))
        return

    if atom.predicate == "holds" and len(atom.args) == 2:
        fluent, time = atom.args
        t = int_arg(time)
        if t is not None:
            emit_model_timepoint(graph, t)
            emit_holds_occurrence(graph, atom, fluent, t)
        return

    if atom.predicate == "occurs" and len(atom.args) == 2:
        action, time = atom.args
        t = int_arg(time)
        if t is not None:
            emit_action_occurrence(graph, action, t)
        return

    if atom.predicate == "can_do" and len(atom.args) == 2:
        action, time = atom.args
        t = int_arg(time)
        if t is not None:
            possible_id = f"can_do:{action.id}@{t}"
            label = action_label(action)
            graph.node(
                "Fluent",
                possible_id,
                {
                    "id": possible_id,
                    "name": f"can_do({action.signature}) @ {t}",
                    "label": f"can do {label} at t={t}",
                    "time": t,
                    "signature": f"can_do({action.signature},{t})",
                },
            )
            graph.keyed_node("Timepoint", "t", t, {"t": t})
            emit_action(graph, action)
            graph.add_label("Fluent", "id", possible_id, "ActionPossible")
            graph.rel("Timepoint", "t", t, "HOLDS", "Fluent", "id", possible_id)
            emit_action_fluent_pointers(graph, possible_id, action)
        return

    if atom.predicate in {"initiates", "terminates"} and len(atom.args) == 3:
        action, fluent, time = atom.args
        t = int_arg(time)
        if t is not None:
            graph.keyed_node("Timepoint", "t", t, {"t": t})
            occurrence_id = emit_action_occurrence(graph, action, t)
            rel_type = "INITIATES" if atom.predicate == "initiates" else "TERMINATES"
            holds_time = t + 1 if atom.predicate == "initiates" else t
            emit_model_timepoint(graph, holds_time)
            emit_holds_occurrence(graph, None, fluent, holds_time)
            props = {
                "clingo": atom.signature,
                "effect_time": t,
                "holds_time": holds_time,
            }
            graph.rel("Fluent", "id", occurrence_id, rel_type, "Fluent", "id", f"holds:{fluent.id}@{holds_time}", props)
        return

    if atom.predicate in {"exo_initiates", "exo_terminates"} and len(atom.args) == 2:
        fluent, time = atom.args
        t = int_arg(time)
        if t is not None:
            rel_type = "EXO_INITIATES" if atom.predicate == "exo_initiates" else "EXO_TERMINATES"
            holds_time = t + 1 if atom.predicate == "exo_initiates" else t
            emit_model_timepoint(graph, holds_time)
            emit_holds_occurrence(graph, None, fluent, holds_time)
            mechanism_id = emit_exogenous_mechanism(graph, atom.predicate, fluent)
            props = {
                "clingo": atom.signature,
                "effect_time": t,
                "holds_time": holds_time,
            }
            graph.rel("Mechanism", "id", mechanism_id, rel_type, "Fluent", "id", f"holds:{fluent.id}@{holds_time}", props)


def occurred_action_times(atoms: Iterable[AtomRecord]) -> set[tuple[str, int]]:
    occurred: set[tuple[str, int]] = set()
    for atom in atoms:
        if atom.predicate != "occurs" or len(atom.args) != 2:
            continue
        action, time = atom.args
        t = int_arg(time)
        if t is not None:
            occurred.add((action.id, t))
    return occurred


def build_cypher(
    atoms: Iterable[clingo.Symbol],
    source: str,
    cost: list[int],
    exhausted: bool,
    view: str = "semantic",
    include_all_can_do: bool = False,
) -> str:
    graph = GraphBuilder(view=view)
    atom_records = [atom_record(atom) for atom in sorted(atoms, key=str)]
    prune_can_do = not include_all_can_do
    occurred = occurred_action_times(atom_records) if prune_can_do else set()

    graph.line(f"// Generated from {source}")
    graph.line(f"// View: {view}")
    graph.line(f"// Optimal model cost: {cost if cost else 'none'}")
    graph.line(f"// Search exhausted: {exhausted}")
    graph.line(f"// True atoms exported: {len(atom_records)}")
    if prune_can_do:
        graph.line("// ActionPossible fluents pruned to actions that occurred at the same timestep")
    else:
        graph.line("// ActionPossible fluents include all grounded can_do atoms")
    graph.line()
    emit_constraints(graph)

    graph.node(
        "Model",
        "optimal",
        {
            "id": "optimal",
            "source": source,
            "cost": ",".join(str(part) for part in cost),
            "search_exhausted": exhausted,
            "atom_count": len(atom_records),
        },
    )

    for atom in atom_records:
        if view == "full":
            emit_atom(graph, atom)
            graph.rel("Model", "id", "optimal", "HAS_ATOM", "Atom", "id", atom.id)
        if prune_can_do and atom.predicate == "can_do" and len(atom.args) == 2:
            t = int_arg(atom.args[1])
            if t is not None and (atom.args[0].id, t) not in occurred:
                continue
        emit_semantic_projection(graph, atom)

    emit_schematic_rules(graph, source)
    emit_schematic_constraints(graph, source)

    return "\n".join(graph.statements)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate an inspectable Neo4j Cypher KG export from a Clingo model."
    )
    parser.add_argument("input", nargs="?", default="asp/tutorial_full.lp", help="Clingo input file")
    parser.add_argument(
        "-o",
        "--output",
        default="generated/tutorial_full_kg.cypher",
        help="Cypher output path",
    )
    parser.add_argument(
        "--view",
        choices=["semantic", "full"],
        default="semantic",
        help="semantic omits Atom/Term provenance; full preserves the lossless Clingo atom layer",
    )
    parser.add_argument(
        "--only-occurred-can-do",
        action="store_true",
        help="Deprecated compatibility flag. This is now the default.",
    )
    parser.add_argument(
        "--include-all-can-do",
        action="store_true",
        help="Emit ActionPossible fluents for every grounded can_do(Action,T) atom.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    atoms, cost, exhausted = solve_optimal_atoms(args.input)
    cypher = build_cypher(
        atoms,
        args.input,
        cost,
        exhausted,
        view=args.view,
        include_all_can_do=args.include_all_can_do,
    )
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(cypher + "\n", encoding="utf-8")
    print(f"Wrote {output} from {args.input}")
    print(f"Atoms exported: {len(atoms)}")
    print(f"View: {args.view}")
    print(f"Optimal model cost: {cost if cost else 'none'}")
    print(f"Search exhausted: {exhausted}")


if __name__ == "__main__":
    main()
