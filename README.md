# AI for Integrated Scientific Discovery

**SAGED** - Scientific Agents for Graph-based Exploration and Discovery with KG centered reasoning, benchmark on discovery world.

- A multi-agent AI system connected to knowledge graphs, designed to run [DiscoveryWorld](https://github.com/allenai/discoveryworld) benchmark.  
  [DiscoveryWorld paper](arXiv:2406.06769)

## Prerequisites

- Python 3.13 (DiscoveryWorld's pygame dependency has issues with Python 3.14)
- [pyenv](https://github.com/pyenv/pyenv) recommended for managing Python versions
- Neo4j

## Setup

### with pyenv and requirements.txt

```bash
# Install Python 3.13 if needed
pyenv install 3.13.11

# Create virtual environment (non-Windows)
~/.pyenv/versions/3.13.11/bin/python -m venv .venv
# Create virtual environment (Windows!)
~/.pyenv/pyenv-win/versions/3.13.11/bin/python -m venv .venv

# Activate virtual environment
source .venv/bin/activate

# Install all dependencies
pip install -r requirements.txt
pip install -e ".[all,test,dev]"
```

### as editable package with pyproject.toml

create virtual or conda environment

```bash
python -m venv .venv
# OR
conda create -n myenv python=3.13
```

```bash
# Activate virtual environment
source .venv/bin/activate
# OR
conda activate myenv
```

```bash
# Install the package in editable mode
python -m pip install -U pip
pip install -e ".[all,test,dev]"
# or choose specific dependecies
```

### For discovery world UI support

from inside you vertual environment:

```bash
# Install dw from the repo directorly for full assets and UI support
pip install -e "git+https://github.com/allenai/discoveryworld.git@fd591323920be0d3786ef350955de1945aa571e5#egg=discoveryworld"
# or choose specific dependecies
```

### for KG - install Neo4j:

follow the guide in the official page:

- https://neo4j.com/docs/operations-manual/current/installation/

## Getting started

For an initial overwie, you could start with a simple UI where you can run benchmarks with pre-configured systems and inspect some of the inner working of the system.

### Running the Dashboard

```bash
python dashboard/app.py
```

Open http://localhost:8050 to launch benchmarks from the browser, browse analytics with filtering/sorting, and generate per-run reports. See **[dashboard/README.md](dashboard/README.md)** for details.
for a more tailored system and benchmark specification you can run:

### Running the Benchmark

```bash
python run_benchmark.py --config benchmark_config.yaml
```

The runner is config-driven — edit `benchmark_config.yaml` to choose the scenario, number of steps, seeds, toolsets, and output options. Results (scores, scorecards, optional video) are written to `outputs/benchmarks/`.

Key features:

- **Multi-agent architectures** - define a multi agent architecture for exanple a smiple planner+executor or researcher+actor teams via YAML

- **flexibale tools and callbacks integration** - define and integrate existing and new tools and callbacks.

- **constume kg-encoder** - define and intergrate existing and new kg-encoders

...

See **[docs/benchmark_runner.md](docs/benchmark_runner.md)** for the full config reference and output format.

### inspect dw wnvironemnt in UI

```bash
 python scripts/dw_userstudy.py
```

you could add the options:
--replay: replay you session as an dw-api-agent

<!-- # TODO adjust it to costume wd-kg-encoder  -->

--kg: construct KG with the an defined Encoder
--video: construct a video of the your session

## Available KISSKI Models

we are mainly using KISSKI hosted models:

To list all model IDs currently available on the KISSKI endpoint:

```bash
source .env && curl -s -H "Authorization: Bearer $KISSKI_API_KEY" \
  https://chat-ai.academiccloud.de/v1/models | python3 -m json.tool | grep '"id"'
```

The model is set per agent in `configs/agents/<agent>.yaml` (`model:` field). See `src/saged/agents/config.py` for the default fallback model.

# DiscoveryWorld Benchmark Dashboard

Web UI for running DiscoveryWorld benchmarks, comparing results across runs, and browsing execution reports.

## Usage

Start the dashboard:

```bash
python dashboard/app.py
```

Open http://localhost:8050 in your browser.

## Features

### Benchmark Runner

Configure and launch benchmark runs directly from the UI:

- **Agent Config** — choose a pre-defined agent (`dw_action_agent`, `dw_kg_agent`, etc.)
- **Architecture** — optionally select a multi-agent architecture (`single_agent`, `planner_executor`, `kg_researcher_actor`, etc.)
- **Scenario, Difficulty, Seed** — standard DiscoveryWorld run parameters
- **Model Override** — force a specific LLM model for this run
- **Options** — compaction thresholds, observation gating, report settings
- **Toolsets** — enable the Knowledge Graph (Neo4j) toolset for automatic KG population

The form is scrollable; the **Run Benchmark** button stays fixed at the bottom so it's always accessible.

Live console output streams the runner's progress. The dashboard generates a temporary benchmark config and invokes `run_benchmark.py` under the hood.

### Analytics

Browse all benchmark runs in a sortable, filterable table. Each row shows:

- Run name, date, scenario, difficulty
- Model used
- Normalized score (color-coded)
- Completion status
- Steps taken and elapsed time
- Token usage and cost (when available)

**Filters** — filter by run name, scenario, model, difficulty, or completion status.
**Sorting** — click any column header to sort ascending/descending.
**Delete** — remove a run with a confirmation modal (paths are validated to stay within `outputs/benchmarks/`).

Export the full dataset as CSV.

### Reports

Generate detailed markdown reports for any benchmark run. Reports include:

- Run metadata (scenario, model, score, steps)
- Scorecard subtasks
- Critical hypotheses
- Screenshots from the run

Reports are saved inside each scenario run directory (`report.md`) alongside `scorecard.json` and `frames/`, so everything for a run is in one place.

## Data Flow

```
Dashboard → run_benchmark.py → outputs/benchmarks/
                                   ↓
Dashboard ← scorecard.json + frames + report.md ←
```

The dashboard reads benchmark output directly — no database or external service required. Optional Supabase sync is available for shared analytics storage.

# DiscoveryWorld Clingo Sandbox

This folder contains a sandbox pipeline for connecting
[DiscoveryWorld](https://github.com/allenai/discoveryworld), Clingo/ASP, a
small knowledge graph export path, and an LLM execution diagnostic.

The main thing that works end to end today:

```text
dialogue-aware Tutorial ASP model
  -> ordered action plan
  -> live DiscoveryWorld Tutorial execution
  -> optional LLM follows the known plan
```

Start here:

- `docs/DISCOVERYWORLD_SYMBOLIC_PIPELINE.md`: current public runbook.
- `asp/tutorial_solution_dialogue.lp`: active dialogue-aware Tutorial model.
- `tools/extract_tutorial_plan.py`: extracts a sorted plan from Clingo output.
- `tools/run_tutorial_plan_smoke.py`: executes that plan in DiscoveryWorld.

## Quick Start

Run from the repository root.

```bash
python3 -m pip install -e ".[all,test,dev]"
```

Solve the dialogue-aware Tutorial model:

```bash
python3 -m clingo "clingo test/asp/tutorial_solution_dialogue.lp" --opt-mode=optN -n 1
```

Extract an ordered plan:

```bash
python3 "clingo test/tools/extract_tutorial_plan.py" \
  --lp "clingo test/asp/tutorial_solution_dialogue.lp" \
  --json-out "clingo test/generated/tutorial_plan_dialogue_ordered.json" \
  --md-out "clingo test/generated/tutorial_plan_dialogue_ordered.md"
```

Run the plan in live DiscoveryWorld:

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

## Folder Map

- `asp/`: Clingo programs and Tutorial symbolic models.
- `tools/`: command-line utilities for Clingo, DiscoveryWorld, and KG export.
- `docs/`: public documentation and historical KG design notes.
- `fixtures/`: small KG round-trip fixtures.
- `generated/`: small checked-in generated examples used by the docs.

Large local outputs, screenshots, videos, caches, private notes, and `.env`
files are intentionally ignored by git.

## Documentation

Recommended reading order:

1. `docs/DISCOVERYWORLD_SYMBOLIC_PIPELINE.md`
2. `docs/KG_TRANSLATION_DESIGN.md`
3. `docs/SCHEMA_TRANSLATION_REPORT.md`
4. `docs/Clingo, Knowledge Graphs and Discovery World.md`

The KG documents are useful background, but the current active path is the
symbolic Tutorial plan pipeline.

## Project Structure

See [docs/PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md) for the repository
layout and guidance on where to add new code.
