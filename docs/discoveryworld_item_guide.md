# DiscoveryWorld item & action guide

A reference of the **general interaction mechanics** of DiscoveryWorld — what the
common item *types* are and which action operates them. This is the same content
embedded in the `dw_autonomous` agent prompt (the "COMMON ITEM TYPES" section).

Design principle: this describes **mechanics (the controls), not solutions.** It
tells the agent *how a shovel works*, not *where to dig* or *which nutrient is
the answer*. The scientific reasoning (which hypothesis, which measurements, how
to interpret data) is still left entirely to the agent, so it stays a genuine
autonomous solver and generalises across scenarios.

## Why this exists

Weak models (e.g. Gemma-4-31B) often reach a point where they don't know the
*verb* for an item (how do I use the shovel? how do I measure soil?) and then
**deliberate in plain text without ever calling a tool** — the run "spins": many
LLM calls, zero game actions. A run observed 121 invocations but only 15 real
actions. Two mitigations address this:

1. **Mechanics guide (below)** — gives the verb→object mapping so the model knows
   which action to emit.
2. **"Always call exactly one tool per turn, never reply with text only"** rule
   in the prompt — stops the model from burning turns thinking out loud.

A capable model (qwen3.5-122b/397b, glm-4.7, mistral-large) is also strongly
recommended; tiny models are poor at agentic tool-use regardless of the prompt.

## The mechanics

| Item type | Examples | How to interact |
|---|---|---|
| Container | fridge, cupboard, jar, box, chest, seed jar | `OPEN` first, then `PICKUP` contents or `PUT` items in |
| Measuring instrument | soil nutrient meter, thermometer, pH/radiation meter, microscope | `USE` instrument **on** target (arg1=instrument, arg2=target); reading appears in feedback, or `READ` the instrument. Record each reading. |
| Tool | shovel, pickaxe | `USE` tool **on** target — e.g. `USE shovel on soil` to dig a hole |
| Key | key | `OPEN` the locked door while holding it |
| Seed / plantable | seed | dig the spot first (`USE shovel on soil`), then `PUT seed into hole`; cover if needed; then it **grows over time** — watch with `wait_until_change` |
| Device / machine | stove, controller, generator | `ACTIVATE` to turn on, `DEACTIVATE` off, `OPEN` to access; configure via nearby controller/dialog |
| Food / cookware | pot, dish | heat on an **ACTIVATED** stove, `wait_until_change` until cooked, then deliver (`PUT` to NPC) |
| Readable | sign, book, note, paper | `READ` it — often holds the task details / data |
| Person / NPC | elder, colleague | `TALK`, then `CHOOSE_DIALOG_OPTION` |

## What is still up to the agent

- **Which** instrument reading matters, and what it implies.
- **Where** to act (which plot, which field, which sample).
- **Which** hypothesis to form and how to test it (controlled experiments).
- **How** to interpret collected data to reach the final answer.

The game also always exposes the legal actions for the current context via
`dw_get_valid_actions`, and every object carries a `description`; the guide just
saves weak models from getting stuck inferring the basic verbs.

## Extending

If a scenario uses an item type not covered here, add its general mechanic (verb
→ object pattern) to both this file and the "COMMON ITEM TYPES" block in
`configs/agents/dw_autonomous.yaml`. Keep it to mechanics — do not encode the
scenario's answer or step order.
