# DiscoveryWorld Tutorial agents: autonomous + guided

Two new single-agent architectures, both completing the Tutorial to
`scoreNormalized == 1.0`, plus token-light tools shared by all agents.

| architecture | what it does | when to use |
|---|---|---|
| `autonomous` | The agent discovers the task and world by itself — **no hard-coded plan or UUIDs**. Recommended. | Real benchmarking: "can the model do it?" |
| `tutorial_guided` | Executes a verified Clingo-derived plan step by step. A reliability/oracle baseline. | Smoke tests, debugging, a guaranteed-pass reference. |

## The autonomous agent (`autonomous` / `dw_autonomous`)

The agent works out *what* to do and *how* purely from observation. The two
mechanics that make this reliable:

1. **Navigation is two-step.** Named areas are reachable with
   `TELEPORT_TO_LOCATION` (e.g. "Kitchen", "Near Elder", "Front Door"), but that
   only drops you in the area. To interact you must read the target object's
   `uuid` from the observation and `TELEPORT_TO_OBJECT(uuid)` to stand next to
   it. Items inside a container only become visible after you approach and
   `OPEN` it. The prompt teaches this explicitly.

2. **Waits are timed by observation, not by guessing.** The Tutorial's meal
   needs to heat on the stove for an unknown number of ticks. The agent does NOT
   guess a number — it calls `wait_until_change(uuid=<the meal>)`, which advances
   time until that object's *description* changes (e.g.
   `"red mushroom (in stove)"` → `"cooked red mushroom (in stove)"`) and reports
   the before/after so the agent can see it is done. This is the general answer
   to "how long do I wait?": **read the world's state.**

UUIDs are all discovered by name from the observation; none are hard-coded, so
the same agent generalises beyond seed 0.

```bash
python run_benchmark.py --config benchmark_config_autonomous.yaml
```

### Honest scope note
Full autonomy still depends on the model's ability to explore, track progress,
and choose dialog options. A strong model should complete the Tutorial; a very
weak one may stall on navigation or dialog. What the new code *guarantees* is
that the environment **affords** an autonomous solution and that the hard timing
sub-problem is solved by tooling rather than luck — both proven by an LLM-free
regression test (`test_autonomous_tutorial.py`). If you need a guaranteed pass
on any model regardless of capability, use `tutorial_guided`.

## The guided agent (`tutorial_guided` / `dw_tutorial_guide`)

`get_tutorial_plan()` / `get_next_tutorial_action(step_index)` expose a verified
plan derived from `clingo test/asp/tutorial_solution_dialogue.lp` (bound per
`(scenario, difficulty, seed)` by the runner). The agent just reads the next
step and executes it. Use it as an oracle/baseline, not as a measure of model
capability.

```bash
python run_benchmark.py --config benchmark_config_tutorial_guided.yaml
```

## Token-light tools (shared)

In `src/saged/agents/tools/discovery_world.py`:

- `perform_action_and_observe_compact` + `_compact_observation` — returns only
  task / inventory / accessible-objects / dialog instead of the full
  observation. **~81% fewer tokens per step (1353 → 253)**, which is what keeps a
  long autonomous run from overflowing the 200k context window.
- `wait_until_change(uuid, max_ticks)` — advance time until a watched object's
  state changes; does not consume the action-step budget.
- `wait_tick(ticks)` — a plain timed pause.

## Verification (LLM-free, deterministic)

- `tests/benchmark/discovery_world/test_autonomous_tutorial.py` — sense-act
  policy, no plan, no hard-coded UUIDs → asserts score 1.0 and that
  `wait_until_change` detected the meal becoming *cooked*.
- `tests/benchmark/discovery_world/test_tutorial_guided_plan.py` — plan replay →
  asserts score 1.0 and compact obs < 50% of full.

Both pass against the live environment without any model/API access.

## Extending

- New scenario/seed for the guided path: add a step list to `_VERIFIED_PLANS`
  in `tutorial_plan.py` keyed by `(scenario, difficulty, seed)`.
- The autonomous agent needs no per-scenario data; it relies only on observation
  and the shared tools.
