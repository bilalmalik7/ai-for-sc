# DiscoveryWorld Symbolic Pipeline

This is the public runbook for the current Clingo/ASP sandbox in
`clingo test/`. It focuses on the DiscoveryWorld Tutorial task and on the parts
that currently run end to end.

The pipeline has four pieces:

1. Translate DiscoveryWorld observations into Clingo facts.
2. Solve a hand-authored Tutorial model in Clingo.
3. Extract an ordered plan from Clingo output.
4. Optionally ask an LLM to execute the known plan in live DiscoveryWorld.

## Setup

From the repository root, install the project with all optional dependencies:

```bash
python3 -m pip install -U pip
python3 -m pip install -e ".[all,test,dev]"
```

For live LLM runs, copy `.env.example` to `.env` and add an API key:

```bash
cp .env.example .env
```

Dry-runs and Clingo-only tests do not require an LLM API key.

## Key Files

- `clingo test/README.md`: short folder overview and quick start.
- `clingo test/asp/tutorial_solution.lp`: pre-dialogue Tutorial model used for
  the current KG export path.
- `clingo test/asp/tutorial_solution_dialogue.lp`: dialogue-aware Tutorial
  model that matches the live DiscoveryWorld scorecard.
- `clingo test/tools/extract_tutorial_plan.py`: solves an LP and emits an
  ordered plan.
- `clingo test/tools/run_tutorial_plan_smoke.py`: executes an extracted plan in
  live DiscoveryWorld.
- `experiments/dw_test/solution_plan_llm_experiment.py`: asks an LLM to execute
  the extracted solution plan step by step.

## Observation Facts

DiscoveryWorld observations can be converted to Clingo facts:

```bash
python3 "clingo test/tools/dw_json_to_clingo.py" \
  "clingo test/generated/dw/tutorial_agent_observation_step2.json" \
  --kind observation \
  -o "clingo test/generated/dw/tutorial_agent_observation_step2.lp"
```

The current schema uses stable metadata predicates and dynamic `holds/2` facts:

```prolog
has_type(door_uuid,object).
name(door_uuid,"door").
holds(observed(door_uuid),2).
holds(closed(door_uuid),2).
```

Observation facts represent what the agent sees, not hidden simulator state.
They are kept separate from full world-history/oracle state.

Validate the generated observation facts:

```bash
python3 -m clingo "clingo test/generated/dw/tutorial_agent_observation_step2.lp"
python3 -m clingo "clingo test/generated/dw/tutorial_agent_observation_step2_spatial.lp"
```

## Solve The Dialogue-Aware Tutorial Model

```bash
python3 -m clingo "clingo test/asp/tutorial_solution_dialogue.lp" --opt-mode=optN -n 1
```

Expected high-level result:

```text
OPTIMUM FOUND
goal_reached
```

## Extract An Ordered Plan

Clingo answer sets are unordered, so the extractor sorts `occurs(Action,T)` by
time and maps symbolic actions to DiscoveryWorld API actions.

```bash
python3 "clingo test/tools/extract_tutorial_plan.py" \
  --lp "clingo test/asp/tutorial_solution_dialogue.lp" \
  --json-out "clingo test/generated/tutorial_plan_dialogue_ordered.json" \
  --md-out "clingo test/generated/tutorial_plan_dialogue_ordered.md"
```

Important mappings:

```text
choose_dialog(...) -> CHOOSE_DIALOG_OPTION arg1=1
exit_room(self)    -> MOVE_DIRECTION south
door_uuid          -> southern locked exit door
```

## Execute The Plan In DiscoveryWorld

```bash
python3 "clingo test/tools/run_tutorial_plan_smoke.py" \
  --plan "clingo test/generated/tutorial_plan_dialogue_ordered.json" \
  --out "clingo test/generated/tutorial_plan_dialogue_smoke_result.json"
```

Expected result:

```text
All actions successful: True
Task complete: True
Task completed successfully: True
```

## LLM Executes The Known Plan

The LLM experiment tests whether a model can faithfully operationalize a known
symbolic solution.

Dry-run, no API key required:

```bash
python3 experiments/dw_test/solution_plan_llm_experiment.py \
  --dry-run \
  --mode symbolic \
  --out-dir outputs/dw_test/solution_plan_llm_dry_symbolic
```

Live symbolic run with compact observations:

```bash
python3 experiments/dw_test/solution_plan_llm_experiment.py \
  --mode symbolic \
  --observations compact \
  --out-dir outputs/dw_test/solution_plan_llm_live_symbolic_compact_full \
  --stop-on-mismatch \
  --stop-on-failure
```

The compact-observation version is useful because dialogue actions require
careful grounding: `CHOOSE_DIALOG_OPTION arg1` is the visible dialog option
number, not the NPC UUID.

## KG Export

The current KG demo path uses the pre-dialogue solution:

```bash
python3 "clingo test/tools/clingo_to_neo4j.py" \
  "clingo test/asp/tutorial_solution.lp" \
  -o "clingo test/generated/tutorial_solution_kg.cypher" \
  --view semantic
```

Neo4j loading requires local database credentials and is optional.

For schema details, see:

- `clingo test/docs/KG_TRANSLATION_DESIGN.md`
- `clingo test/docs/SCHEMA_TRANSLATION_REPORT.md`

## Current Caveats

- This is a sandbox pipeline, not yet a polished package API.
- The observation translator, symbolic solver, LLM executor, and KG exporter are
  compatible but not fully integrated into one automated benchmark workflow.
- Teleportation is currently used as a simplifying assumption for navigation.
- Runtime outputs under `outputs/` and rendered frames under `video/` are local
  artifacts and are intentionally ignored by git.
- The old presentation runbook is not part of the public staging set; this file
  is the current reader-facing entry point.
