# Customization Guide

How to experiment with agents, architectures, tools, and knowledge graphs without changing core code.

---

## Agents

Agent configs live in `configs/agents/`. Each is a YAML file describing one LLM agent:

```yaml
name: my_agent
model: qwen3.6-35b-a3b
instruction: |
  You are a DiscoveryWorld agent. Your goal is...
tools:
  - name: saged.agents.tools.discovery_world.update_hypothesis_plan_knowledge_gained
callbacks:
  before_agent_callback: saged.agents.core.callbacks.init_context_state
```

- `model` — LLM model ID (KISSKI or Gemini)
- `instruction` — system prompt
- `tools` — static tool functions (optional; toolsets are injected at runtime)
- `callbacks` — ADK lifecycle hooks (`before_agent`, `before_model`, `after_tool`, etc.)

Create a new file, then select it in the dashboard or reference it in a benchmark config:

```yaml
agent: my_agent
```

---

## Architectures

Architectures combine multiple agents into a team. Configs live in `configs/architectures/`:

```yaml
name: planner_executor
root_agent: planner_agent.yaml
sub_agents:
  - executor_agent.yaml
```

- `root_agent` — the coordinator
- `sub_agents` — agents the root can delegate to

Toolsets and callbacks are injected into all agents at runtime.

---

## Custom Tools / Toolsets

A toolset is a collection of tools that share state (e.g. a DB connection). To add one:

**1. Write the toolset factory**

```python
from google.adk.tools.base_toolset import BaseToolset
from google.adk.tools import FunctionTool

class MyToolset(BaseToolset):
    def __init__(self, **kwargs):
        super().__init__(tool_name_prefix="my", **kwargs)
        self._do_thing = FunctionTool(func=self.do_thing)

    async def get_tools(self, readonly_context=None):
        return [self._do_thing]

    def do_thing(self, query: str) -> dict:
        return {"status": "success", "result": query.upper()}
```

**2. Register the factory** in `src/saged/agents/core/toolsets.py`:

```python
def _make_my_toolset(env, **kwargs):
    return MyToolset()

TOOLSET_REGISTRY["my_toolset"] = _make_my_toolset
```

**3. Use it** in the dashboard or benchmark config:

```yaml
toolsets:
  - discovery_world
  - my_toolset
```

---

## Custom Knowledge Graph Encoders

Encoders define how observations and actions are stored in Neo4j. The default encoder creates `Agent`, `Object`, `Step`, `Action`, and `Location` nodes.

**1. Subclass `BaseKGEncoder`**

```python
from saged.knowledge_graph.encoders.base import BaseKGEncoder

class InventoryOnlyEncoder(BaseKGEncoder):
    def ensure_schema(self, store):
        store._run("CREATE CONSTRAINT inv_uuid IF NOT EXISTS FOR (n:Inventory) REQUIRE n.uuid IS UNIQUE")

    def encode_observation(self, store, observation, step_idx=None):
        ui = observation.get("ui", {})
        for obj in ui.get("inventoryObjects", []):
            store.merge_node("Inventory", str(obj["uuid"]), {"name": obj["name"]})

    def encode_action(self, store, action, feedback=None, step_idx=None):
        pass

    def encode_teleport_locations(self, store, locations):
        pass
```

**2. Register it** (optional, for a short name):

```python
from saged.knowledge_graph.encoders import ENCODER_REGISTRY
ENCODER_REGISTRY["inventory_only"] = "my_module:InventoryOnlyEncoder"
```

**3. Select it** in the dashboard (Knowledge Graph -> KG Encoder) or in benchmark YAML:

```yaml
toolsets:
  - discovery_world
  - knowledge_graph
kg_encoder: "inventory_only"        # short name
# or
kg_encoder: "my_module:InventoryOnlyEncoder"  # dotted path
```

---

## Benchmark Config Tips

```yaml
name: my_run
agent: my_agent
# architecture: my_architecture   # use instead of agent for multi-agent
toolsets:
  - discovery_world
  - knowledge_graph
kg_encoder: default
kg_auto_write: true
num_steps: 60
max_llm_calls_per_invocation: 10
compact_after_tokens: 180000
scenarios:
  - name: Tutorial
    difficulty: Normal
    seeds: [0, 1, 2]
```

Key fields:
- `toolsets` — which toolsets to load
- `kg_encoder` — encoder reference (short name or dotted path)
- `kg_auto_write` — whether to write observations/actions to KG automatically
- `compact_after_tokens` — conversation compaction threshold (lower = more frequent summaries)
- `max_llm_calls_per_invocation` — LLM calls per ADK invocation
