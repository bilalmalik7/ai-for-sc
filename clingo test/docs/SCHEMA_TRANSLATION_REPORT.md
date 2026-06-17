# Clingo, Neo4j, and Discovery World Translation Report

Date: 2026-05-07

Status note, 2026-05-13:

This report documents the earlier KG schema and roundtrip workflow. It remains
useful historical and technical reference, but it is not the active roadmap for
the present sandbox. The current public entry points are:

- `../README.md`
- `DISCOVERYWORLD_SYMBOLIC_PIPELINE.md`
- `../tools/dw_json_to_clingo.py`
- `../tools/extract_tutorial_plan.py`
- `../tools/run_tutorial_plan_smoke.py`

The active path is:

```text
DiscoveryWorld observations -> compact Clingo facts
dialogue-aware Tutorial ASP model -> ordered plan -> live DiscoveryWorld run
```

This report summarizes the current Knowledge Graph schema and the current
two-way translation workflow between Clingo and Neo4j/Cypher. It is grounded in
the current Python scripts and generated/manual KG artifacts rather than in the
older Markdown design notes. Those older notes remain useful background, but
the source of truth for this report is the code that currently runs.

The central goal is to make Discovery World knowledge usable in two forms:

- Clingo/ASP, for logic, planning, constraints, dynamics, and optimization.
- Neo4j Knowledge Graphs, for explicit graph storage, browsing, querying,
  editing, and eventually state import from Discovery World JSON.

The current workflow supports both directions in a first-pass form:

```text
Clingo source/model -> semantic KG Cypher -> Neo4j
Neo4j KG -> reconstructed Clingo .lp -> Clingo
```

## Main Files

Core Clingo files:

- `asp/tutorial_full.lp`: older/full tutorial baseline.
- `asp/tutorial_full_better.lp`: current user-owned improved tutorial
  formalization.
- `generated/kg_roundtrip_pruned.lp`: roundtrip output from the tutorial KG.
- `fixtures/opaque_take_roundtrip.lp`: roundtrip output from the opaque manual
  KG fixture.

Core translation scripts:

- `tools/clingo_to_neo4j.py`: parses Clingo source and solved model atoms, then
  emits semantic Cypher.
- `tools/load_neo4j.py`: loads a Cypher file into Neo4j, optionally clearing prior KG
  labels first.
- `tools/validate_kg.py`: validates structural KG invariants.
- `tools/kg_to_clingo.py`: compiles the currently loaded Neo4j KG back into Clingo.

Core generated/manual KG files:

- `generated/tutorial_full_better_kg.cypher`: semantic KG generated from
  `asp/tutorial_full_better.lp`.
- `fixtures/manual_take_kg.cypher`: first hand-authored KG fixture.
- `fixtures/opaque_take_kg.cypher`: stronger hand-authored fixture with opaque
  ids and display names.

Documentation:

- `docs/Clingo, Knowledge Graphs and Discovery World.md`: large conceptual design
  note.
- `docs/KG_TRANSLATION_DESIGN.md`: working schema design notes.
- This file: current consolidated report.

## Executable Sources of Truth

This report is based primarily on these executable artifacts:

- `tools/clingo_to_neo4j.py`
- `tools/kg_to_clingo.py`
- `tools/validate_kg.py`
- `tools/load_neo4j.py`
- `fixtures/opaque_take_kg.cypher`
- `fixtures/opaque_take_roundtrip.lp`
- `fixtures/manual_take_kg.cypher`
- `fixtures/manual_take_roundtrip.lp`
- `generated/tutorial_full_better_kg.cypher`
- `generated/kg_roundtrip_pruned.lp`

When this report says "currently", it means "as implemented in these files".
The older `.md` files may contain design proposals that are no longer accurate.

## Guiding Schema Principles

The current schema is built around a few important choices.

First, observed time-indexed facts are not represented as timeless propositions
shared across all timepoints. They are represented as `Fluent` nodes, each of
which belongs to a concrete timepoint through a `HOLDS` edge.

Second, timeless `Prop` nodes are reserved for formula-level structures: action
conditions, action effects, exogenous mechanism rules, constraints, goals, and
logical connectives.

Third, predicate application is represented structurally by a predicate node and
ordered argument edges. This is crucial for binary and n-ary relations. We do
not overload a shared predicate node with `APPLIES_TO_1` and `APPLIES_TO_2`
edges, because that loses tuple identity for cases like:

```prolog
contains(fridge,pot).
contains(pot,shroom).
contains(shroom,poison).
```

Instead, each fluent or proposition node is the tuple-bearing object:

```cypher
(:Fluent)-[:PREDICATE]->(:Predicate {name: "contains"})
(:Fluent)-[:ARG_1]->(:object {name: "fridge"})
(:Fluent)-[:ARG_2]->(:object {name: "pot"})
```

Fourth, `has_type/2` is not kept as a predicate node in the KG. Grounded type
facts become Neo4j labels, such as `:agent` or `:object`. Schematic type
information for variables is represented by labels such as
`:Variable:agent`, `:Variable:object`, and `:Variable:time`.

Fifth, action nodes are general action concepts. Grounded action tuples live on
`ActionOccurrence` or `ActionPossible` fluent nodes, not on the general
`Action` node itself.

## Core Node Types

### Model

`Model` is the root object for a solved or authored KG instance.

Typical edges:

```cypher
(:Model)-[:HAS_TIMEPOINT]->(:Timepoint)
(:Model)-[:HAS_ACTION]->(:Action)
(:Model)-[:HAS_RULE]->(:Prop:Rule)
(:Model)-[:HAS_CONSTRAINT]->(:Constraint)
(:Model)-[:HAS_GOAL]->(:Goal)
(:Model)-[:ACHIEVES]->(:Goal)
```

Current generated tutorial graphs use `id: "optimal"` for the solved optimal
model. The opaque fixture uses `id: "opaque-model"` to show that this id is not
semantic.

### Entity Nodes

Grounded domain entities are direct nodes with semantic labels:

```cypher
(:agent {name: "self"})
(:object {name: "fridge"})
(:object {name: "pot"})
```

These correspond to Clingo facts reconstructed as:

```prolog
has_type(self,agent).
has_type(fridge,object).
has_type(pot,object).
```

Only a small set of grounded labels is currently treated as Clingo domain type
labels by `tools/kg_to_clingo.py`:

```text
agent
object
```

Other labels such as `Fluent`, `Prop`, `ActionTemplate`, `Goal`, `Predicate`,
and `Variable` are graph-internal infrastructure and are not exported as
`has_type/2` facts.

On the Clingo-to-KG side, `tools/clingo_to_neo4j.py` currently treats the following
unary predicates as type/category predicates:

```text
appliance
character
container
door
item
npc
object
place
```

Note: `agent` was removed from this list because it is only a type in the
current ontology, not a role/category predicate. `agent` and `object` become
Neo4j labels when they occur through `has_type(Entity,Type)`. Role/category
predicates such as `npc`, `door`, `item`, `container`, and `place` are
represented as standalone `Prop:Atom` facts with `ARG_1` edges.

### Predicate

`Predicate` nodes represent relation or property symbols:

```cypher
(:Predicate {name: "contains"})
(:Predicate {name: "open"})
(:Predicate {name: "can_do"})
```

For unary static/category facts, the schema uses the same tuple-bearing pattern
as higher-arity facts:

```cypher
(:Model)-[:HAS_FACT]->(:Prop:Atom)
(:Prop:Atom)-[:PREDICATE]->(:Predicate {name: "container"})
(:Prop:Atom)-[:ARG_1]->(:object {name: "fridge"})
```

This compiles back to:

```prolog
container(fridge).
```

The schema no longer uses `APPLIES_TO`. Even arity-1 predicates use `ARG_1` so
unary and n-ary facts have the same representation style.

### Timepoint

Timepoints are concrete time indices:

```cypher
(:Timepoint {t: 0})
(:Timepoint {t: 1})
```

They connect to time-indexed facts through one edge type:

```cypher
(:Timepoint)-[:HOLDS]->(:Fluent)
```

There should be no reverse `AT_TIME` edge and no alternate edge types such as
`OCCURS` from timepoints. Action occurrences are also fluents and are reached by
`HOLDS`.

### Fluent

`Fluent` represents a concrete time-indexed proposition occurrence. It carries
its own predicate and argument tuple:

```cypher
(:Timepoint {t: 0})-[:HOLDS]->(:Fluent {time: 0})
(:Fluent)-[:PREDICATE]->(:Predicate {name: "contains"})
(:Fluent)-[:ARG_1]->(:object {name: "fridge"})
(:Fluent)-[:ARG_2]->(:object {name: "pot"})
```

This compiles to:

```prolog
holds(contains(fridge,pot),0).
```

In the current KG-to-Clingo compiler, only initial state fluents at `t = 0` are
emitted as explicit `holds/2` facts. Later holds are intended to be derived via
inertia and effect rules.

### Prop

`Prop` represents timeless formula structure. Unlike `Fluent`, it is not held
by a timepoint. A `Prop:Atom` can still mention a time variable through a
`TIME_ARG` edge, but that is a syntactic/formula argument, not a concrete
timepoint relation.

Example of a temporal condition:

```cypher
(:Prop:Atom)-[:PREDICATE]->(:Predicate {name: "contains"})
(:Prop:Atom)-[:ARG_1]->(:Variable {name: "C"})
(:Prop:Atom)-[:ARG_2]->(:Variable {name: "I"})
(:Prop:Atom)-[:TIME_ARG]->(:Variable {name: "T"})
```

This compiles to:

```prolog
holds(contains(C,I),T)
```

Formula nodes include:

- `Prop:Rule:Universal`
- `Prop:Implication`
- `Prop:Conjunction`
- `Prop:Atom`
- `Prop:Negation`
- `Prop:Comparison`

Important formula edges:

- `USCOPE`
- `UDOMAIN`
- `EDOMAIN`
- `IF`
- `THEN`
- `AND`
- `NEG`
- `PREDICATE`
- `ARG_n`
- `TIME_ARG`
- `ACTION`
- `EFFECT`

### Variable

Variables are represented as nodes, usually attached to rule domains:

```cypher
(:Prop:Rule:Universal)-[:UDOMAIN]->(:Variable:agent {name: "A"})
(:Prop:Rule:Universal)-[:UDOMAIN]->(:Variable:object {name: "I"})
(:Prop:Rule:Universal)-[:UDOMAIN]->(:Variable:time {name: "T"})
```

The labels are important guardrails. They are not exported as graph edges like
`DOMAIN_TYPE`, but they let validation and reverse compilation infer type
safety literals where needed.

`tools/kg_to_clingo.py` now infers type literals from variable labels on quantified
rule-domain variables:

```prolog
has_type(A,agent)
has_type(I,object)
has_type(C,object)
```

So the KG structure:

```cypher
(:Prop:Rule)-[:UDOMAIN]->(:Variable:agent {name: "A"})
(:Prop:Rule)-[:UDOMAIN]->(:Variable:object {name: "I"})
(:Prop:Rule)-[:UDOMAIN]->(:Variable:object {name: "C"})
```

is what reconstructs the `has_type/2` guard literals. Time variables such as
`:Variable:time` do not become `has_type/2` facts.

On the Clingo-to-KG side, variable labels are inferred from explicit
`has_type(X,type)` literals, from known predicate argument types, from action
argument positions, and from temporal wrapper predicates such as `holds`,
`occurs`, `can_do`, `initiates`, and `terminates`.

### Action

`Action` is a general action concept, keyed by name and arity:

```cypher
(:Action {name: "take", arity: 3})
```

It represents the action kind `take/3`, not any particular grounded action
tuple. It does not have `ARG_1`, `ARG_2`, or `ARG_3` edges.

In semantic export, plain Clingo `action(A)` atoms do not by themselves create
standalone grounded action nodes. `tools/clingo_to_neo4j.py` ignores `action/1` atoms
in semantic view unless the action is connected through an occurrence,
possibility, effect, or schematic action rule. In full/debug view, action atoms
can still be represented for provenance.

Action nodes point to schematic rules:

```cypher
(:Action)-[:POSSIBILITY_RULE]->(:Prop:Rule)
(:Action)-[:INITIATION_RULE]->(:Prop:Rule)
(:Action)-[:TERMINATION_RULE]->(:Prop:Rule)
```

Except for `nop`, an action is considered underspecified if any of these rule
links is missing. `tools/validate_kg.py` includes this as a guardrail.

### ActionOccurrence

`ActionOccurrence` is a subtype of `Fluent` for selected actions at concrete
times:

```cypher
(:Timepoint {t: 0})-[:HOLDS]->(:Fluent:ActionOccurrence {time: 0})
(:Fluent:ActionOccurrence)-[:ACTION]->(:Action {name: "take", arity: 3})
(:Fluent:ActionOccurrence)-[:ARG_1]->(:agent {name: "self"})
(:Fluent:ActionOccurrence)-[:ARG_2]->(:object {name: "pot"})
(:Fluent:ActionOccurrence)-[:ARG_3]->(:object {name: "fridge"})
```

This compiles to:

```prolog
occurs(take(self,pot,fridge),0).
```

Grounded effects should originate from `ActionOccurrence`, because a concrete
occurrence at a time initiates or terminates a state, not the general action
kind.

`tools/clingo_to_neo4j.py` currently emits grounded `INITIATES` and `TERMINATES`
edges from `Fluent:ActionOccurrence` nodes when the solved model contains
`initiates/3` or `terminates/3` atoms. `tools/kg_to_clingo.py` currently reconstructs
effect behavior from schematic `Prop:Rule` structures rather than from those
grounded effect edges.

### ActionPossible

`ActionPossible` is a subtype of `Fluent` for grounded `can_do(Action,T)` facts.
It has the same shape as `ActionOccurrence`:

```cypher
(:Timepoint)-[:HOLDS]->(:Fluent:ActionPossible)
(:Fluent:ActionPossible)-[:ACTION]->(:Action)
(:Fluent:ActionPossible)-[:ARG_n]->(:agent or :object)
```

The Clingo-to-KG exporter now prunes concrete `ActionPossible` fluents by
default:

```bash
python3 tools/clingo_to_neo4j.py asp/tutorial_full_better.lp \
  --output generated/tutorial_full_better_kg.cypher \
  --view semantic
```

Concrete `ActionPossible` fluents are emitted only for actions that actually
occur at the same time. The general possibility rules remain on the `Action`
node. To export every grounded `can_do(Action,T)` fluent, use:

```bash
python3 tools/clingo_to_neo4j.py asp/tutorial_full_better.lp \
  --output generated/tutorial_full_better_kg.cypher \
  --view semantic \
  --include-all-can-do
```

### ActionTemplate

`ActionTemplate` represents formula-internal action terms with variables:

```cypher
(:ActionTemplate {name: "take", arity: 3})
  -[:INSTANCE_OF_ACTION]->(:Action {name: "take", arity: 3})

(:ActionTemplate)-[:ARG_1]->(:Variable:agent {name: "A"})
(:ActionTemplate)-[:ARG_2]->(:Variable:object {name: "I"})
(:ActionTemplate)-[:ARG_3]->(:Variable:object {name: "C"})
```

It compiles as:

```prolog
take(A,I,C)
```

This is used inside `can_do`, `occurs`, `initiates`, and `terminates` schematic
formula nodes.

### Goal

Goals are represented by dedicated `Goal` nodes linked to their defining rule:

```cypher
(:Model)-[:HAS_GOAL]->(:Goal)
(:Goal)-[:SATISFIED_BY]->(:Prop:Rule)
```

For the tutorial and fixtures, the goal rule compiles like:

```prolog
goal_reached :- holds(open(door_uuid),h).
```

When a solved model contains `goal_reached`, the Clingo-to-KG exporter can also
emit:

```cypher
(:Model)-[:ACHIEVES]->(:Goal)
```

### Constraint

Clingo constraints are represented as constraint nodes with violation
conditions:

```cypher
(:Model)-[:HAS_CONSTRAINT]->(:Constraint:DynamicConstraint)
(:Constraint)-[:VIOLATION_CONDITION]->(:Prop:Conjunction)
```

This compiles to:

```prolog
:- BodyLiteral1, BodyLiteral2.
```

The plan goal constraint gets an additional `GoalConstraint` label.

## Clingo to KG Translation

The current Clingo-to-KG path is implemented in `tools/clingo_to_neo4j.py`.

### Inputs

The translator uses:

- the Clingo source program, so schematic rules and constraints can be parsed
  from the AST;
- the solved Clingo model atoms, so grounded facts, fluents, actions, selected
  actions, costs, and goal achievement can be represented.

The script uses the Clingo Python API for solved model symbols and `clingo.ast`
for source-level schematic rules and constraints.

The schematic rule predicates currently exported are exactly:

```text
can_do
initiates
terminates
exo_initiates
exo_terminates
goal_reached
```

The action names currently recognized for action-template type inference are:

```text
activate
close
deactivate
give
move
open
put
take
```

Known predicate argument-type hints in `tools/clingo_to_neo4j.py` currently include:

```text
appliance(object)
closed(object)
cold(object)
container(object)
contains(object, object)
door(object)
hot(object)
item(object)
locked(object)
next_to(agent, object)
npc(object)
off(object)
on(object)
open(object)
place(object)
warm(object)
```

### Entity and Type Translation

Clingo:

```prolog
has_type(self,agent).
has_type(fridge,object).
```

KG:

```cypher
(:agent {name: "self"})
(:object {name: "fridge"})
```

There is no generated `(:Predicate {name: "has_type"})`.

### Unary Predicate Translation

Clingo:

```prolog
container(fridge).
item(pot).
```

KG:

```cypher
(:Model)-[:HAS_FACT]->(:Prop:Atom)-[:PREDICATE]->(:Predicate {name: "container"})
(:Prop:Atom)-[:ARG_1]->(:object {name: "fridge"})

(:Model)-[:HAS_FACT]->(:Prop:Atom)-[:PREDICATE]->(:Predicate {name: "item"})
(:Prop:Atom)-[:ARG_1]->(:object {name: "pot"})
```

### Holds Translation

Clingo:

```prolog
holds(contains(fridge,pot),0).
```

KG:

```cypher
(:Timepoint {t: 0})-[:HOLDS]->(:Fluent)
(:Fluent)-[:PREDICATE]->(:Predicate {name: "contains"})
(:Fluent)-[:ARG_1]->(:object {name: "fridge"})
(:Fluent)-[:ARG_2]->(:object {name: "pot"})
```

Each time-indexed occurrence gets a distinct `Fluent` node. This keeps the
browser view clear and avoids the earlier hybrid ambiguity in which shared
predicate or prop nodes could not distinguish argument roles across multiple
facts.

### Occurs Translation

Clingo:

```prolog
occurs(take(self,pot,fridge),0).
```

KG:

```cypher
(:Timepoint {t: 0})-[:HOLDS]->(:Fluent:ActionOccurrence)
(:Fluent:ActionOccurrence)-[:ACTION]->(:Action {name: "take", arity: 3})
(:Fluent:ActionOccurrence)-[:ARG_1]->(:agent {name: "self"})
(:Fluent:ActionOccurrence)-[:ARG_2]->(:object {name: "pot"})
(:Fluent:ActionOccurrence)-[:ARG_3]->(:object {name: "fridge"})
```

The general `Action` node is reused across occurrences. It does not represent a
specific grounded tuple.

### Can-Do Translation

Clingo:

```prolog
can_do(take(self,pot,fridge),0).
```

KG:

```cypher
(:Timepoint {t: 0})-[:HOLDS]->(:Fluent:ActionPossible)
(:Fluent:ActionPossible)-[:ACTION]->(:Action {name: "take", arity: 3})
(:Fluent:ActionPossible)-[:ARG_1]->(:agent {name: "self"})
(:Fluent:ActionPossible)-[:ARG_2]->(:object {name: "pot"})
(:Fluent:ActionPossible)-[:ARG_3]->(:object {name: "fridge"})
```

Concrete `can_do` fluents are pruned by default in the semantic export: the
exporter keeps only those `ActionPossible` fluents whose action also occurs at
that same timestep. Use `--include-all-can-do` to export every grounded
`can_do(Action,T)` atom. This affects grounded fluents only. It does not remove
the schematic possibility rules.

### Action Effect Translation

Grounded action effects are connected from the concrete occurrence:

```cypher
(:Fluent:ActionOccurrence)-[:INITIATES]->(:Fluent)
(:Fluent:ActionOccurrence)-[:TERMINATES]->(:Fluent)
```

The reusable `Action` node carries schematic rule links:

```cypher
(:Action)-[:INITIATION_RULE]->(:Prop:Rule)
(:Action)-[:TERMINATION_RULE]->(:Prop:Rule)
```

This distinction matters. A general action type can have general effect rules,
but a specific occurrence at a specific time causes a specific fluent transition.

### Rule Translation

Schematic rules become quantified proposition structures.

Clingo:

```prolog
can_do(take(A,I,C),T) :-
    has_type(A,agent),
    has_type(I,object),
    has_type(C,object),
    step(T),
    item(I),
    container(C),
    holds(next_to(A,C),T),
    holds(contains(C,I),T),
    holds(open(C),T).
```

KG shape:

```cypher
(:Model)-[:HAS_RULE]->(:Prop:Rule:Universal)
(:Prop:Rule:Universal)-[:UDOMAIN]->(:Variable:agent {name: "A"})
(:Prop:Rule:Universal)-[:UDOMAIN]->(:Variable:object {name: "I"})
(:Prop:Rule:Universal)-[:UDOMAIN]->(:Variable:object {name: "C"})
(:Prop:Rule:Universal)-[:UDOMAIN]->(:Variable:time {name: "T"})
(:Prop:Rule:Universal)-[:USCOPE]->(:Prop:Implication)
(:Prop:Implication)-[:IF]->(:Prop:Conjunction)
(:Prop:Implication)-[:THEN]->(:Prop:Atom)
```

The `can_do` head has:

```cypher
(:Prop:Atom)-[:PREDICATE]->(:Predicate {name: "can_do"})
(:Prop:Atom)-[:ACTION]->(:ActionTemplate {name: "take", arity: 3})
(:Prop:Atom)-[:TIME_ARG]->(:Variable:time {name: "T"})
```

The `ActionTemplate` has:

```cypher
(:ActionTemplate)-[:INSTANCE_OF_ACTION]->(:Action {name: "take", arity: 3})
(:ActionTemplate)-[:ARG_1]->(:Variable:agent {name: "A"})
(:ActionTemplate)-[:ARG_2]->(:Variable:object {name: "I"})
(:ActionTemplate)-[:ARG_3]->(:Variable:object {name: "C"})
```

The `holds(...)` body atoms are represented as temporal `Prop:Atom` nodes with
`TIME_ARG`, not as `Fluent` nodes.

### Constraint Translation

Clingo constraints are parsed from the source and represented as:

```cypher
(:Constraint)-[:VIOLATION_CONDITION]->(:Prop:Conjunction)
```

Each body literal becomes a child of the conjunction. Negated literals become
`Prop:Negation` nodes.

## KG to Clingo Translation

The current KG-to-Clingo compiler is `tools/kg_to_clingo.py`. It compiles the graph
loaded in Neo4j to a `.lp` file.

### What Is Reconstructed from Structure

The compiler reconstructs Clingo syntax from graph structure plus a small set
of semantic scalar properties.

It uses structure such as:

- node labels, for example `:agent`, `:object`, `:Fluent`, `:ActionOccurrence`;
- edge types, for example `HOLDS`, `PREDICATE`, `ARG_n`, `TIME_ARG`,
  `ACTION`, `EFFECT`, `AND`, `NEG`, `IF`, `THEN`;
- `Predicate.name`;
- entity `name`;
- `Action.name` and `Action.arity`;
- `Variable.name`;
- `Fluent.time` or `Timepoint.t`;
- `Prop.temporal`;
- `Comparison.operator`;
- `AND.position`;
- `source_line` only for stable output ordering.

It does not parse Clingo-like display strings from `id`, `label`, or
`signature` properties in the normal schema path. The opaque fixture test
demonstrates this: the graph uses opaque ids such as `opaque-action-event-001`
and names like `selected action event`, yet the compiler reconstructs:

```prolog
occurs(take(alice,apple,box),0).
```

from:

```cypher
(:Fluent:ActionOccurrence)-[:ACTION]->(:Action {name: "take", arity: 3})
(:Fluent:ActionOccurrence)-[:ARG_1]->(:agent {name: "alice"})
(:Fluent:ActionOccurrence)-[:ARG_2]->(:object {name: "apple"})
(:Fluent:ActionOccurrence)-[:ARG_3]->(:object {name: "box"})
```

There is one implementation caveat: `tools/kg_to_clingo.py` has fallback behavior in
`node_ref()` that can use a target node's `signature` or `id` if `name` is
missing. In well-formed current KGs, semantic symbols should be carried by
`Predicate.name`, `Action.name`, `Variable.name`, and entity `name`, while ids,
labels, and signatures remain debugging/display metadata.

### Generated Sections

`tools/kg_to_clingo.py` currently emits these sections:

```text
#const h=...
time(0..h).
step(0..h-1).

Node and Type Declarations
Global Predicates
Initial State
Query Mode
Grounded Action Vocabulary
Selected Actions
Planning Choice
Schematic Rules
Unified Inertia
Constraints
Optimization
Show
```

### Type Declarations

Grounded node labels become `has_type/2` facts:

```cypher
(:agent {name: "self"})
(:object {name: "fridge"})
```

compile to:

```prolog
has_type(self,agent).
has_type(fridge,object).
```

Infrastructure nodes are excluded.

### Global Predicates

Static predicate facts compile from standalone `Prop:Atom` fact nodes:

```cypher
(:Model)-[:HAS_FACT]->(:Prop:Atom)
(:Prop:Atom)-[:PREDICATE]->(:Predicate {name: "container"})
(:Prop:Atom)-[:ARG_1]->(:object {name: "fridge"})
```

to:

```prolog
container(fridge).
```

### Initial State

Initial state fluents at `t = 0` compile to `holds/2` facts:

```prolog
holds(contains(fridge,pot),0).
holds(next_to(self,room),0).
holds(closed(fridge),0).
```

### Selected Actions

`Fluent:ActionOccurrence` nodes compile to selected `occurs/2` facts:

```prolog
occurs(take(self,pot,fridge),0).
```

The compiler also emits grounded action vocabulary facts for action terms found
in action occurrence fluents:

```prolog
has_type(take(self,pot,fridge),action).
```

Concrete `ActionPossible` fluents are not emitted by default. They can be
included with:

```bash
python3 tools/kg_to_clingo.py --include-action-possibilities
```

### Schematic Rules

Rules compile by traversing:

```cypher
(:Prop:Rule)-[:USCOPE]->(:Prop:Implication)
(:Prop:Implication)-[:IF]->(:Prop:Conjunction)
(:Prop:Implication)-[:THEN]->(:Prop)
```

Then each proposition is serialized according to its labels and edges:

- `Prop:Atom` plus `PREDICATE` and `ARG_n` becomes a normal atom.
- `Prop:Atom` with `temporal = true` plus `TIME_ARG` becomes `holds(...,T)`.
- `Prop:Atom` with predicate `can_do` or `occurs`, plus `ACTION` and
  `TIME_ARG`, becomes `can_do(Action,T)` or `occurs(Action,T)`.
- `Prop:Atom` with predicate `initiates` or `terminates`, plus `ACTION`,
  `EFFECT`, and `TIME_ARG`, becomes `initiates(Action,Effect,T)` or
  `terminates(Action,Effect,T)`.
- `Prop:Negation` becomes `not ...`.
- `Prop:Comparison` becomes `ARG_1 operator ARG_2`.
- `Prop:Conjunction` becomes a comma-separated body.

### Constraints

Constraint nodes compile by serializing their violation condition:

```cypher
(:Constraint)-[:VIOLATION_CONDITION]->(:Prop:Conjunction)
```

to:

```prolog
:- BodyLiteral1, BodyLiteral2.
```

### Compiler Scaffold

Some Clingo code is still emitted as compiler scaffold rather than represented
fully in the KG:

```prolog
mode(plan).

1 { occurs(A,T) : has_type(A,action) } 1 :-
    mode(plan),
    step(T).

holds(F,T+1) :-
    initiates(_,F,T).

holds(F,T+1) :-
    exo_initiates(F,T).

holds(F,T+1) :-
    holds(F,T),
    step(T),
    not terminates(_,F,T),
    not exo_terminates(F,T).

cost(T) :-
    occurs(X,T),
    X != nop.

bad(T) :-
    occurs(X,T),
    not can_do(X,T).

#minimize { 10@3,T : bad(T) }.
#minimize { 1@2,T : cost(T) }.
#minimize { (h-T)@1,T : occurs(nop,T) }.
```

Constraints are now represented structurally. Planning choice, inertia, query
mode, and optimization remain compiler scaffold in `tools/kg_to_clingo.py` rather
than KG-owned structures.

## Validation

`tools/validate_kg.py` provides an external schema validator. It checks key
invariants such as:

- no `has_type` predicate node;
- no `DOMAIN_TYPE` edges;
- no `AT_TIME` edges;
- no `ActionSchema` nodes;
- no `Action` node with `ARG_n` edges;
- no old schema links such as `INSTANCE_OF_SCHEMA`;
- no `Timepoint -> Prop` `HOLDS` edges;
- rules have exactly one `USCOPE`;
- implications have exactly one `IF` and one `THEN`;
- prop atoms have exactly one predicate;
- state fluents have exactly one predicate;
- action fluents have exactly one action;
- goals have a satisfying rule;
- constraints have exactly one violation condition;
- quantified variables have inferred type labels;
- `ARG_n` edges are contiguous and unique.

This validator is important because the KG is now intended to be authored or
edited independently of Clingo. It catches malformed graphs before they compile
to misleading Clingo output.

## Fixture Tests

Two manual fixtures now exist.

### Manual Fixture

File:

```text
fixtures/manual_take_kg.cypher
```

This was the first hand-authored test KG. It uses the current schema and
describes a simple world:

- `alice` is an agent.
- `box`, `apple`, and `table` are objects.
- `box` is a container.
- `apple` is an item.
- initially, `alice` is next to `box`;
- initially, `box` contains `apple`;
- initially, `box` is open;
- the selected action is taking the apple from the box.

It compiles to:

```text
fixtures/manual_take_roundtrip.lp
```

Clingo found:

```text
goal_reached occurs(take(alice,apple,box),0)
Optimization: 1
OPTIMUM FOUND
```

### Opaque Fixture

File:

```text
fixtures/opaque_take_kg.cypher
```

This is the stronger test. It uses opaque ids and non-Clingo display names:

```cypher
id: "opaque-action-event-001"
ao.name = "selected action event"
```

The compiled output still contains:

```prolog
occurs(take(alice,apple,box),0).
```

This demonstrates that `tools/kg_to_clingo.py` is reconstructing the relevant syntax
from graph structure and atomic symbol names, not from Clingo-shaped display
strings.

It compiles to:

```text
fixtures/opaque_take_roundtrip.lp
```

Clingo found:

```text
goal_reached occurs(take(alice,apple,box),0)
Optimization: 1
OPTIMUM FOUND
```

The current Neo4j instance was last loaded with this opaque fixture.

## Current Commands

Generate a pruned tutorial KG from Clingo:

```bash
/Library/Frameworks/Python.framework/Versions/3.11/bin/python3 \
  tools/clingo_to_neo4j.py asp/tutorial_full_better.lp \
  --output generated/tutorial_full_better_kg.cypher \
  --view semantic
```

Load a KG:

```bash
/Library/Frameworks/Python.framework/Versions/3.11/bin/python3 \
  tools/load_neo4j.py fixtures/opaque_take_kg.cypher \
  --clear-generated \
  --password <password>
```

Validate the loaded KG:

```bash
/Library/Frameworks/Python.framework/Versions/3.11/bin/python3 \
  tools/validate_kg.py \
  --password <password>
```

Compile the loaded KG back to Clingo:

```bash
/Library/Frameworks/Python.framework/Versions/3.11/bin/python3 \
  tools/kg_to_clingo.py \
  --password <password> \
  --output fixtures/opaque_take_roundtrip.lp
```

Run Clingo:

```bash
/Library/Frameworks/Python.framework/Versions/3.11/bin/python3 \
  -m clingo fixtures/opaque_take_roundtrip.lp \
  --models=0 \
  --opt-mode=opt \
  --quiet=1,1,2
```

## What Is Stable Enough to Present

The following parts are already coherent and presentable:

- clean separation between `Fluent` and `Prop`;
- time-indexed facts represented as concrete `Fluent` nodes;
- timeless rules represented as `Prop` formula graphs;
- n-ary tuple identity preserved by `ARG_n` edges;
- `Action` as general action concept;
- `ActionOccurrence` and `ActionPossible` as concrete time-indexed fluents;
- formula-internal `ActionTemplate`;
- goal nodes and goal-satisfying rules;
- constraint nodes and violation conditions;
- no `has_type` predicate node;
- inferred variable type labels;
- graph validation;
- first-pass KG-to-Clingo reconstruction from graph structure;
- opaque fixture proving that roundtrip compilation does not rely on
  Clingo-like display strings.

## Current Limitations

The following areas are still incomplete or intentionally first-pass.

1. Type inference for schematic variables is not fully general in
   `tools/kg_to_clingo.py`. For `can_do` rules, type literals are inferred from action
   argument position. A future version should infer them from `Variable` labels
   directly, and should do so for all rule families where type safety matters.

2. The compiler emits only initial `holds/2` facts from fluents. This matches
   the current planning reconstruction use case, but a future mode may need to
   export a full observed trajectory.

3. Planning choice is still compiler scaffold, not a KG-represented rule.

4. Optimization is still compiler scaffold, not a KG-represented optimization
   object.

5. Global Clingo support rules such as inertia are still compiler scaffold.
   They could become explicit mechanism/rule nodes if the KG is meant to fully
   own the program.

6. Concrete action possibilities are omitted by default in KG-to-Clingo unless
   `--include-action-possibilities` is used.

7. Exogenous mechanisms are implemented in the current scripts for both
   schematic rule nodes and grounded mechanism/effect edges, but the fixture
   tests currently focus on deliberate actions.

8. Quantifier support is currently enough for universal rule domains and some
   existential/body-only variables, but richer quantifier structures are not
   fully exercised.

9. Roundtrip equivalence is behavioral but not yet packaged as automated tests.
   The manual and opaque fixtures are strong evidence, but they should become
   repeatable test targets.

## Recommended Next Steps

Near-term:

1. Add automated fixture tests:

   ```text
   load fixture -> validate KG -> compile LP -> run Clingo -> assert optimum
   ```

2. Generalize type literal reconstruction from variable labels, not just
   action argument positions.

3. Add a graph representation for planning choice rules, or explicitly document
   that planning choice is a compiler policy.

4. Add a graph representation for optimization statements, or explicitly keep
   optimization as a selected compiler profile.

5. Decide whether KG-to-Clingo should have modes:

   - domain/program reconstruction;
   - full observed trajectory export;
   - planning problem generation;
   - validation-only export.

6. Extend the opaque fixture or add a second fixture with:

   - a binary relation chain;
   - a negated condition;
   - a comparison;
   - an exogenous mechanism;
   - a body-only existential variable.

Medium-term:

1. Import Discovery World state JSON directly into the same KG schema.

2. Generate Clingo from that KG without relying on any source Clingo syntax.

3. Run Clingo to derive action possibilities, consequences, goals, or plan
   suggestions.

4. Write results back into the KG as new fluents, derived facts, selected
   actions, failed action attempts, explanations, or costs.

5. Build a clearer schema reference with diagrams once the quantifier and
   optimization representation settles.

## Summary

The schema has reached a strong middle point. It no longer suffers from the
earlier hybrid ambiguity where timeless and time-indexed facts were mixed on
shared predicate/proposition nodes. It now separates:

- grounded entities and their labels;
- predicate symbols;
- time-indexed fluent occurrences;
- timeless proposition/rule structure;
- general action concepts;
- concrete action occurrences and possibilities;
- goals and constraints.

The Clingo-to-KG direction is mature enough to produce a browsable and
presentable semantic graph from the tutorial formalization. The KG-to-Clingo
direction is still younger, but it now reconstructs meaningful Clingo programs
from the graph structure and passes an opaque manual fixture test. That is the
key milestone: the graph is no longer just a visualization of Clingo output. It
is beginning to function as an independent logical representation from which
Clingo code can be regenerated.
