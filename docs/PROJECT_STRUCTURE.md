# Project Structure

The project is organized as a Python package with source code under `src/`,
configuration files under `configs/`, tests under `tests/`, and runnable
entrypoint scripts in the repository root and `scripts/`.

```text
.
├── src/
│   └── saged/
│       ├── agents/
│       │   ├── core/
│       │   ├── prompts/
│       │   │   ├── roles/
│       │   │   └── shared/
│       │   └── tools/
│       ├── benchmarks/
│       │   └── discovery_world/
│       └── knowledge_graph/
│           ├── encoders/
│           └── schemas/
├── configs/
│   ├── agents/
│   └── architectures/
├── tests/
│   ├── agents/
│   ├── benchmark/
│   └── knowledge_graph/
├── docs/
│   └── docs_pics/
├── dashboard/
│   └── templates/
├── scripts/
├── experiments/
│   ├── configs/
│   ├── dw_test/
│   ├── kg_test/
│   └── results/
├── clingo test/
│   ├── asp/
│   ├── docs/
│   ├── generated/
│   └── tools/
├── .github/
│   └── workflows/
├── run_benchmark.py
├── benchmark_config.yaml
├── pyproject.toml
├── requirements.txt
├── README.md
└── .env.example
```

## Main Areas

### `src/saged/`

The main Python package.

- `agents/` - the agent system: config loading, base classes, callbacks,
  LLM integration, tools, and prompt files.
- `benchmarks/discovery_world/` - DiscoveryWorld benchmark adapters, API
  wrappers, replay support, and benchmark configuration.
- `knowledge_graph/` - knowledge graph storage, interfaces, encoders, and
  schemas.

### `configs/`

YAML configuration files that describe agent behavior and multi-agent
architectures.

- `configs/agents/` - configuration files for individual agents.
- `configs/architectures/` - configuration files for multi-agent architectures.

### `tests/`

Automated tests for the package.

- `tests/agents/` - tests for agent loading and API behavior.
- `tests/benchmark/` - tests for benchmark integration.
- `tests/knowledge_graph/` - tests for KG components and encoders.

### `dashboard/`

Flask dashboard for launching benchmark runs, browsing results, and generating
reports.

### `scripts/`

Utility scripts for manual runs, replay workflows, and DiscoveryWorld user
study scenarios.

### `experiments/`

Experimental scenarios, temporary configuration files, and research outputs.
Code here can be used as examples, while stable library logic should live in
`src/saged/`.

### `clingo test/`

Sandbox for connecting DiscoveryWorld, Clingo/ASP, KG export/import, and
diagnostic pipelines.

### `docs/`

Project documentation, runbooks, and supporting images.

## Root Entrypoints And Configuration

- `run_benchmark.py` - the main benchmark runner driven by a YAML config.
- `benchmark_config.yaml` - the default benchmark run configuration.
- `pyproject.toml` - package metadata, extras, pytest settings, and ruff
  settings.
- `requirements.txt` - environment dependency requirements.
- `.env.example` - environment variable template.
- `.github/workflows/` - CI workflows.

## Runtime Artifacts

These directories are not part of the source structure and generally should not
be committed:

- `.venv/`
- `__pycache__/`
- `outputs/`
- `logs/`
- `video/`
- `*.egg-info/`
- `.pytest_cache/`
- `.ruff_cache/`

## Where To Add New Code

- New library logic: `src/saged/<domain>/`.
- New agent or tool: `src/saged/agents/`.
- New benchmark adapter: `src/saged/benchmarks/`.
- New KG encoder or schema: `src/saged/knowledge_graph/`.
- New YAML config: `configs/agents/` or `configs/architectures/`.
- New test: mirror the target module under `tests/`.
- New one-off experiment: `experiments/`.
- New manual utility script: `scripts/`.
