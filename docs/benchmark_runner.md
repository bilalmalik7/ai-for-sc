# Benchmark Runner

`run_benchmark.py` is the main entry point for running DiscoveryWorld evaluations. It is driven entirely by a YAML config file, runs one or more scenarios across multiple seeds, and writes results to a timestamped output directory.

## Quick start

```bash
python run_benchmark.py --config benchmark_config.yaml
```

`benchmark_config.yaml` in the project root is the default config — it runs the Tutorial scenario with seed 0 using the `single_agent` architecture.

## Config file reference

```yaml
# ── Identity ─────────────────────────────────────────────────────────────
name: tutorial_baseline        # Run name — used as the output subdirectory

# ── Agent / Architecture ─────────────────────────────────────────────────
# Use one of these two options (not both):
architecture: single_agent     # Load an architecture config from configs/architectures/
# agent: dw_action_agent       # Or load a single agent config from configs/agents/

# ── Toolsets ─────────────────────────────────────────────────────────────
toolsets:                      # Runtime toolsets injected into the agent
  - discovery_world            # Required — environment interaction tools
  - knowledge_graph            # Optional — Neo4j read/write tools + auto-write

# ── Environment ──────────────────────────────────────────────────────────
gate_config: experiments/dw_test/example_gate_config.json   # Optional GateConfig JSON

# ── Run settings ─────────────────────────────────────────────────────────
num_steps: 60                  # Max environment action steps per run
llm_timeout_sec: 3600          # Max seconds for the entire agent run (not per LLM call)
export_video: true             # Save a replay video (agent0.video.mp4) for each run

# ── Output ───────────────────────────────────────────────────────────────
output_dir: outputs/benchmarks/   # Base directory for results

# ── Scenarios ────────────────────────────────────────────────────────────
scenarios:
  - name: Tutorial             # DiscoveryWorld scenario name (case-sensitive)
    difficulty: Normal         # Normal | Easy | Hard | etc.
    seeds: [0, 1, 2]           # List of random seeds; each seed = one run
```

### Top-level fields

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `name` | string | — | Run label; becomes the output subdirectory name |
| `architecture` | string | — | Architecture config name (without `.yaml`) from `configs/architectures/` |
| `agent` | string | — | Single-agent config name (without `.yaml`) from `configs/agents/`. Use instead of `architecture`. |
| `toolsets` | list | `["discovery_world"]` | Runtime toolsets to inject (see [Toolsets](#toolsets)) |
| `gate_config` | path | `null` | Path to a `GateConfig` JSON file that controls which actions/observations are available |
| `num_steps` | int | `50` | Maximum number of environment actions the agent may take per run |
| `llm_timeout_sec` | int | `120` | Timeout in seconds for the entire agent run. Set high enough for your model — large models (e.g. 397B) can take 40+ seconds per LLM call. |
| `export_video` | bool | `false` | Render and save an MP4 replay after each run |
| `output_dir` | path | `outputs/benchmarks/` | Root directory for all output files |
| `scenarios` | list | `[]` | List of scenario blocks (see below) |

### Scenario block fields

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `name` | string | — | DiscoveryWorld scenario name (must match exactly, e.g. `Tutorial`) |
| `difficulty` | string | `Normal` | Difficulty level passed to DiscoveryWorld |
| `seeds` | list[int] | `[0]` | Each seed produces an independent run |

## Output structure

For a run named `tutorial_baseline` the output looks like:

```text
outputs/benchmarks/
└── tutorial_baseline/
    └── 20240101_120000/          # Timestamp of the run
        ├── summary.json          # Aggregated results for all scenarios/seeds
        └── Tutorial_seed0/       # One directory per scenario+seed
            ├── scorecard.json    # Raw DiscoveryWorld scorecard
            ├── report.md         # Generated markdown report (optional)
            ├── frames/           # Rendered frames
            └── agent0.video.mp4  # Replay video (if export_video is true)
```

### `summary.json` schema

```json
{
  "name": "tutorial_baseline",
  "config": { ... },
  "dateRun": "2024-01-01T12:00:00",
  "meanNormalizedScore": 0.75,
  "results": [
    {
      "scenario": "Tutorial",
      "difficulty": "Normal",
      "seed": 0,
      "normalizedScore": 0.75,
      "completed": true,
      "completedSuccessfully": true,
      "elapsedTimeSec": 142.3,
      "numEnvSteps": 38
    }
  ]
}
```

## Toolsets

Toolsets are runtime-injected collections of tools. The runner loads them from the `toolsets:` list in the benchmark config.

| Toolset | Description |
| --- | --- |
| `discovery_world` | **Required.** Environment interaction: observe, act, check completion. Always included by default. |
| `knowledge_graph` | Neo4j integration. When enabled, the runner auto-connects to Neo4j, initializes the schema, seeds teleport locations, and writes every observation/action to the graph automatically. |

### Adding a custom toolset

Create a factory function in `src/saged/agents/core/toolsets.py` and register it in `TOOLSET_REGISTRY`:

```python
def _make_my_toolset(env, recorder, thought_buffer, num_steps, **kwargs):
    from my_module import MyToolset
    return MyToolset(...)

TOOLSET_REGISTRY["my_toolset"] = _make_my_toolset
```

Then reference it in the benchmark config:

```yaml
toolsets:
  - discovery_world
  - my_toolset
```

## Agent configs

Agent configs live in `configs/agents/`. They define a single agent's model, instruction, static tools, and ADK callbacks.

### Example agent config

```yaml
name: dw_action_agent
model: qwen3.5-122b-a10b
description: Single action-selection agent for DiscoveryWorld

instruction: |
  You are an agent in DiscoveryWorld. Use your tools to complete the task...

callbacks:
  before_agent_callback: saged.agents.core.callbacks.init_context_state
  before_model_callback:
    - saged.agents.core.callbacks.increment_llm_call_count
```

### Callbacks

The `callbacks:` block accepts standard ADK callback keys. Values are dotted import paths (or lists of paths) to callables in `saged.agents.core.callbacks` or your own modules.

| Key | When it fires |
| --- | --- |
| `before_agent_callback` | Once when the agent starts |
| `before_model_callback` | Before each LLM call |
| `after_tool_callback` | After each tool call |
| `after_model_callback` | After each LLM response |

Runtime callbacks (e.g., `update_scoring_feedback` bound to the live environment) are injected automatically by the runner and merged with YAML callbacks.

## Architecture configs

Architecture configs live in `configs/architectures/` and define multi-agent setups via ADK sub-agents.

### Single agent

```yaml
name: single_discovery
root_agent: dw_action_agent.yaml
```

### Multi-agent (planner + executor)

```yaml
name: planner_executor
description: Planner decides strategy, executor performs actions
root_agent: planner_agent.yaml
sub_agents:
  - executor_agent.yaml
```

The root agent's instruction should tell it when to delegate to sub-agents. Sub-agents receive the same runtime toolsets and callbacks as the root agent.

## Gate config

The gate config JSON controls which actions the agent can perform and what it observes. An annotated example lives at `experiments/dw_test/example_gate_config.json`.

Key sections:

- **`action_gate`** — which action types are allowed (`filter_tags`), and whether teleportation and free movement are enabled
- **`observation_gate`** — which observation sections are included, whether vision is on, max nearby-object distance, and how many past actions to show

Omit `gate_config` from the benchmark config to use the full unrestricted environment.

## Running multiple scenarios

```yaml
name: full_eval
architecture: single_agent
num_steps: 80
export_video: false
scenarios:
  - name: Tutorial
    difficulty: Normal
    seeds: [0, 1, 2]
  - name: SomeOtherScenario
    difficulty: Easy
    seeds: [0]
```

Each scenario+seed combination runs sequentially and gets its own output directory and scorecard.
