"""
Tokuma Agent — HypothesizerAgent rebuilt on Google ADK / base_agent framework.

Key additions over dw_tools_agent:
  - Structured scientific knowledge (measurements + IF/THEN hypotheses with status)
  - Periodic auto-consolidation (trim to MAX_KNOWLEDGE_ENTRIES every N action steps)
  - Task-specific cheatsheet injected into the instruction prompt
"""

import json
import logging
import os
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from functools import partial
from typing import Any, Optional

import tiktoken
from dotenv import load_dotenv
from google.adk.agents import LlmAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.tools import FunctionTool, ToolContext
from google.adk.tools.base_tool import BaseTool
from google.genai import types as genai_types

from saged.benchmarks.discovery_world import DWEnvAPI, GateConfig
from saged.agents.core.base_agent import create_agent
from saged.agents.tools.discovery_world import (
    DiscoveryWorldToolset,
    update_world_knowledge,
    get_current_world_knowledge,
)

# ---------------------------------------------------------------------------
# Run parameters
# ---------------------------------------------------------------------------

load_dotenv()

agent_name = "Tokuma_HypothesizerAgent"
provider = "kisski"
model = "openai-gpt-oss-120b"

DW_API_THREAD_ID = 3

_dw_toolset_tool_filter = [
    "perform_action_and_observe",
    "get_valid_actions",
    "check_task_completion",
]

_gate_cfg_path = os.path.join("./", "experiments", "dw_test", "example_gate_config.json")

# Knowledge consolidation: auto-trim when this many action steps have passed
CONSOLIDATION_EVERY_N_STEPS = 10
MAX_KNOWLEDGE_ENTRIES = 40

# ---------------------------------------------------------------------------
# Logging / output paths
# ---------------------------------------------------------------------------

OUT_DIR = os.path.join("./", "outputs", "dw_test", "tokuma")
FRAMES_DIR = os.path.join(OUT_DIR, f"frames_{DW_API_THREAD_ID}")
os.makedirs(OUT_DIR, exist_ok=True)
os.makedirs(FRAMES_DIR, exist_ok=True)

log_file = os.path.join(OUT_DIR, "tokuma_agent.log")
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
file_handler = logging.FileHandler(log_file, mode="w", encoding="utf-8")
file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
logger.addHandler(file_handler)

TOOLS_LOG: list[dict] = []
_TOOLS_LOG_PATH = os.path.join(OUT_DIR, "tools_log.json")
ACTIONS_LOG: list[dict] = []
_ACTIONS_LOG_PATH = os.path.join(OUT_DIR, "actions_log.json")
_FULL_STATE_LOG_PATH = os.path.join(OUT_DIR, "current_full_state.json")

_enc = tiktoken.get_encoding("cl100k_base")

# ---------------------------------------------------------------------------
# Dashboard-compatible output
# ---------------------------------------------------------------------------

_DASHBOARD_OUTPUT_DIR = os.path.join(
    "./", "experiments", "dw_test", "analyze_dashboard", "output", "json"
)
os.makedirs(_DASHBOARD_OUTPUT_DIR, exist_ok=True)

_RUN_TIMESTAMP = datetime.now().strftime("%Y%m%d-%H%M%S")
_RUN_SUFFIX = f"_Tokuma_HypothesizerAgent.thread{DW_API_THREAD_ID}.{_RUN_TIMESTAMP}"

_ALL_HISTORY: list[dict] = []
_OBS_HISTORY: list[dict] = []


def _flush_dashboard_outputs(state: dict) -> None:
    """Write dashboard-compatible JSON files from accumulated history."""
    total_steps = state.get("action_steps", 0)
    total_sent = state.get("total_request_tokens", 0)
    total_recv = state.get("total_response_tokens", 0)

    cost_data = {
        "model": model,
        "total_steps": total_steps,
        "total_tokens_sent": total_sent,
        "total_tokens_received": total_recv,
        "total_cost": 0.0,
        "total_cost_sent": 0.0,
        "total_cost_received": 0.0,
        "cost_per_step": 0.0,
        "cost_per_million_tokens_sent": 0.0,
        "cost_per_million_tokens_received": 0.0,
        "hard_cost_limit": 0.0,
        "cost_limit_exceeded": False,
    }

    with open(os.path.join(_DASHBOARD_OUTPUT_DIR, f"output_costAnalysis{_RUN_SUFFIX}.json"), "w") as f:
        json.dump(cost_data, f, indent=2, default=str)

    with open(os.path.join(_DASHBOARD_OUTPUT_DIR, f"output_allhistory{_RUN_SUFFIX}.json"), "w") as f:
        json.dump(_ALL_HISTORY, f, indent=2, default=str)

    with open(os.path.join(_DASHBOARD_OUTPUT_DIR, f"output_observationHistory{_RUN_SUFFIX}.json"), "w") as f:
        json.dump(_OBS_HISTORY, f, indent=2, default=str)

# ---------------------------------------------------------------------------
# Cheatsheet loader (mirrors HypothesizerAgent2.3 loadCheatsheets)
# ---------------------------------------------------------------------------

_CHEATSHEET_DIR = os.path.join(
    "./", "experiments", "dw_test", "analyze_dashboard", "agents", "cheatsheets"
)


def _load_cheatsheets(directory: str) -> str:
    """Load all .md files from *directory* and concatenate them."""
    if not os.path.isdir(directory):
        return ""
    sheets = []
    for fname in sorted(os.listdir(directory)):
        if fname.endswith(".md"):
            path = os.path.join(directory, fname)
            try:
                with open(path, encoding="utf-8") as f:
                    sheets.append(f.read())
            except OSError:
                pass
    return "\n\n---\n\n".join(sheets)


_cheatsheet_text = _load_cheatsheets(_CHEATSHEET_DIR)

# ---------------------------------------------------------------------------
# Scientific knowledge tools
# (Hypothesizer-style: structured measurements + IF/THEN hypotheses)
# ---------------------------------------------------------------------------


def add_scientific_measurement(
    measurement: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Record an empirical observation as a scientific measurement.

    A measurement is a direct, factual observation from the environment, e.g.
    "the stove turns hot after 5 game ticks when activated".

    Args:
        measurement: A concise factual sentence describing what was observed.
    Returns:
        status and current entry count.
    """
    if "scientific_knowledge" not in tool_context.state:
        tool_context.state["scientific_knowledge"] = []

    step = tool_context.state.get("action_steps", 0)
    entry = {"step": step, "measurement": measurement}
    tool_context.state["scientific_knowledge"].append(entry)
    return {
        "status": "success",
        "entry": entry,
        "total_entries": len(tool_context.state["scientific_knowledge"]),
    }


def add_scientific_hypothesis(
    hypothesis: str,
    supporting_evidence: str,
    status: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Record a scientific hypothesis about the environment.

    A hypothesis is an IF/THEN statement expressing a causal belief, e.g.
    "IF the pot is in the activated stove for ≥5 ticks, THEN it becomes hot".

    Args:
        hypothesis: IF/THEN statement.
        supporting_evidence: Evidence observed so far supporting or refuting this.
        status: One of 'pending', 'confirmed', or 'rejected'.
    Returns:
        status and current entry count.
    """
    if "scientific_knowledge" not in tool_context.state:
        tool_context.state["scientific_knowledge"] = []

    step = tool_context.state.get("action_steps", 0)
    entry = {
        "step": step,
        "hypothesis": hypothesis,
        "supporting_evidence": supporting_evidence,
        "status": status,
    }
    tool_context.state["scientific_knowledge"].append(entry)
    return {
        "status": "success",
        "entry": entry,
        "total_entries": len(tool_context.state["scientific_knowledge"]),
    }


def update_hypothesis_status(
    hypothesis_keyword: str,
    new_status: str,
    supporting_evidence: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Update the status / evidence of an existing hypothesis.

    Searches for the most recent hypothesis whose text contains *hypothesis_keyword*
    and updates its status and evidence.

    Args:
        hypothesis_keyword: A keyword or short phrase that uniquely identifies the hypothesis.
        new_status: 'pending', 'confirmed', or 'rejected'.
        supporting_evidence: Updated evidence string.
    Returns:
        status and updated entry, or error if not found.
    """
    entries: list = tool_context.state.get("scientific_knowledge", [])
    for entry in reversed(entries):
        if "hypothesis" in entry and hypothesis_keyword.lower() in entry["hypothesis"].lower():
            entry["status"] = new_status
            entry["supporting_evidence"] = supporting_evidence
            return {"status": "success", "updated_entry": entry}
    return {
        "status": "error",
        "message": f"No hypothesis found containing keyword '{hypothesis_keyword}'",
    }


def get_scientific_knowledge(tool_context: ToolContext) -> dict[str, Any]:
    """Return all recorded scientific knowledge (measurements + hypotheses).

    Returns:
        Dictionary with 'scientific_knowledge' list and entry count.
    """
    entries = tool_context.state.get("scientific_knowledge", [])
    return {
        "status": "success",
        "scientific_knowledge": entries,
        "total_entries": len(entries),
    }


def _consolidate_knowledge_inplace(entries: list, max_entries: int = MAX_KNOWLEDGE_ENTRIES) -> list:
    """Simple deduplication + truncation (no extra LLM call).

    Removes exact-duplicate hypothesis/measurement strings, then keeps the
    *max_entries* most recent entries.
    """
    seen_texts: set[str] = set()
    deduped: list[dict] = []
    for entry in entries:
        key = entry.get("hypothesis") or entry.get("measurement") or json.dumps(entry)
        if key not in seen_texts:
            seen_texts.add(key)
            deduped.append(entry)
    # keep most recent
    return deduped[-max_entries:]


# ---------------------------------------------------------------------------
# Callbacks
# ---------------------------------------------------------------------------


def init_context_state(callback_context: CallbackContext) -> None:
    """before_agent_callback: initialises all tracked state fields."""
    callback_context.state.setdefault("running_hypothesis", "")
    callback_context.state.setdefault("running_plan", "")
    callback_context.state.setdefault("gained_knowledge", [])
    callback_context.state.setdefault("scientific_knowledge", [])
    callback_context.state.setdefault("dw_task_completed", False)
    callback_context.state.setdefault("dw_task_completed_successfully", False)
    callback_context.state.setdefault("dw_normalized_score", 0.0)
    callback_context.state.setdefault("dw_score_card", [])
    callback_context.state.setdefault("action_steps", 0)
    callback_context.state.setdefault("tool_calls", 0)
    callback_context.state.setdefault("llm_calls", 0)
    callback_context.state.setdefault("total_tokens", 0)
    callback_context.state.setdefault("total_request_tokens", 0)
    callback_context.state.setdefault("total_response_tokens", 0)
    callback_context.state.setdefault("request_tokens", [])
    callback_context.state.setdefault("response_tokens", [])


def _after_tool_cb(
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
    tool_response: dict,
    prefix: str = "dw",
) -> None:
    """after_tool_callback: logs tool calls + actions; auto-consolidates knowledge."""
    tool_context.state["tool_calls"] = tool_context.state.get("tool_calls", 0) + 1
    num_tool_calls = tool_context.state["tool_calls"]

    is_action_tool = tool.name.startswith(f"{prefix}_perform_action")
    if is_action_tool:
        tool_context.state["action_steps"] = tool_context.state.get("action_steps", 0) + 1
    num_action_steps = tool_context.state["action_steps"]

    # --- persist full state snapshot ---
    full_state = tool_context.state.to_dict()
    entry = {
        "step": num_tool_calls,
        "timestamp": datetime.now().isoformat(),
        "tool": tool.name,
        "args": {k: v for k, v in args.items() if k != "tool_context"},
        "response": tool_response,
        "state": full_state,
    }
    TOOLS_LOG.append(entry)
    with open(_TOOLS_LOG_PATH, "w") as f:
        json.dump(TOOLS_LOG, f, indent=2, default=str)

    if is_action_tool:
        action_entry = {
            "step": num_tool_calls,
            "action_step": num_action_steps,
            "timestamp": datetime.now().isoformat(),
            "tool": tool.name,
            "args": {k: v for k, v in args.items() if k != "tool_context"},
            "response": {
                k: v for k, v in tool_response.items() if k not in ["observation", "observations"]
            },
        }
        ACTIONS_LOG.append(action_entry)
        with open(_ACTIONS_LOG_PATH, "w") as f:
            json.dump(ACTIONS_LOG, f, indent=2, default=str)

        # --- build dashboard-compatible history entries ---
        action_args = {k: v for k, v in args.items() if k != "tool_context"}
        observation = tool_response.get("observation", {})
        feedback = tool_response.get("feedback", {})
        scorecard = full_state.get("dw_score_card", {})
        oracle_scorecard = [{
            "taskName": full_state.get("dw_task_completed", False) and "TutorialTask" or "TutorialTask",
            "scoreNormalized": full_state.get("dw_normalized_score", 0.0),
            "score": 0,
            "maxScore": 3,
            "completed": full_state.get("dw_task_completed", False),
            "completedSuccessfully": full_state.get("dw_task_completed_successfully", False),
            "scoreCard": scorecard,
        }]

        history_entry = {
            "nextAction": {
                "action": action_args.get("action", ""),
                "arg1": action_args.get("arg1", ""),
                "arg2": action_args.get("arg2", ""),
                "explanation": action_args.get("explanation", ""),
                "memory": full_state.get("running_plan", ""),
                "running_hypotheses": [full_state.get("running_hypothesis", "")] if full_state.get("running_hypothesis") else [],
            },
            "actionSuccess": {
                "extended_action_message": feedback.get("action_message", "") if isinstance(feedback, dict) else str(feedback),
            },
            "oracle_scorecard": oracle_scorecard,
        }
        _ALL_HISTORY.append(history_entry)

        obs_entry = {
            "step": num_action_steps,
            "observation": observation,
            "action": action_args,
        }
        _OBS_HISTORY.append(obs_entry)

        _flush_dashboard_outputs(full_state)

        # --- auto-consolidate knowledge every N action steps ---
        if num_action_steps > 0 and num_action_steps % CONSOLIDATION_EVERY_N_STEPS == 0:
            entries = tool_context.state.get("scientific_knowledge", [])
            if len(entries) > MAX_KNOWLEDGE_ENTRIES:
                tool_context.state["scientific_knowledge"] = _consolidate_knowledge_inplace(entries)
                logger.info(
                    f"Auto-consolidated scientific_knowledge at action_step={num_action_steps}: "
                    f"{len(entries)} -> {len(tool_context.state['scientific_knowledge'])} entries"
                )

    with open(_FULL_STATE_LOG_PATH, "w") as f:
        json.dump(full_state, f, indent=2, default=str)

    logger.info(
        f"tool_calls={num_tool_calls}, action_steps={num_action_steps}, "
        f"task_complete={tool_context.state.get('dw_task_completed', False)}"
    )
    logger.info(f"tool={tool.name}  args={args}")


def update_scoring_feedback(
    dw_api: DWEnvAPI,
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
    tool_response: dict,
    prefix: str = "dw",
) -> None:
    """after_tool_callback: refreshes task progress from DW API after each action."""
    if tool.name.startswith(f"{prefix}_perform_action"):
        task_info = dw_api.get_task_scorecard()[0]
        if task_info:
            tool_context.state["dw_task_completed"] = task_info.get("completed", False)
            tool_context.state["dw_task_completed_successfully"] = task_info.get(
                "completedSuccessfully", False
            )
            tool_context.state["dw_normalized_score"] = task_info.get("scoreNormalized", 0.0)
            tool_context.state["dw_score_card"] = task_info.get("scoreCard", {})
            logger.info("Updated scoring feedback in tool context")


def fix_mistral_tool_user_order(
    callback_context: CallbackContext,
    llm_request: LlmRequest,
) -> None:
    """before_model_callback: inserts a dummy model message between 'tool' and 'user'
    roles to satisfy Mistral's message ordering constraint.
    """
    contents = llm_request.contents
    if not contents:
        return None
    fixed = []
    for content in contents:
        prev_role = getattr(fixed[-1], "role", None) if fixed else None
        if prev_role == "tool" and getattr(content, "role", None) == "user":
            fixed.append(
                genai_types.Content(
                    role="model",
                    parts=[genai_types.Part.from_text(text=".")],
                )
            )
        fixed.append(content)
    llm_request.contents = fixed
    return None


def increment_llm_call_count(callback_context: CallbackContext, llm_request: LlmRequest) -> None:
    """before_model_callback: increments LLM call counter."""
    callback_context.state["llm_calls"] = callback_context.state.get("llm_calls", 0) + 1


def estimate_model_request_tokens(
    callback_context: CallbackContext, llm_request: LlmRequest
) -> None:
    """before_model_callback: estimates and accumulates request token count."""
    n = len(_enc.encode(llm_request.model_dump_json()))
    callback_context.state["request_tokens"].append(n)
    callback_context.state["total_request_tokens"] = (
        callback_context.state.get("total_request_tokens", 0) + n
    )
    callback_context.state["total_tokens"] = callback_context.state.get("total_tokens", 0) + n


def estimate_model_response_tokens(
    callback_context: CallbackContext, llm_response: LlmResponse
) -> None:
    """after_model_callback: estimates and accumulates response token count."""
    n = len(_enc.encode(llm_response.model_dump_json()))
    callback_context.state["response_tokens"].append(n)
    callback_context.state["total_response_tokens"] = (
        callback_context.state.get("total_response_tokens", 0) + n
    )
    callback_context.state["total_tokens"] = callback_context.state.get("total_tokens", 0) + n


# ---------------------------------------------------------------------------
# Environment setup
# ---------------------------------------------------------------------------

logger.info("Loading Discovery World environment …")

_dw_api = DWEnvAPI(threadID=DW_API_THREAD_ID)
with open(os.devnull, "w") as _devnull:
    with redirect_stdout(_devnull), redirect_stderr(_devnull):
        _loaded = _dw_api.load_tutorial()

if not _loaded:
    raise RuntimeError("Failed to load Discovery World tutorial.")

with open(_gate_cfg_path) as _f:
    _dw_api.set_gate_config(GateConfig.from_dict(json.load(_f)))

with open(os.path.join(OUT_DIR, "used_gate_config.json"), "w") as _f_out:
    if _dw_api.gate_config:
        json.dump(_dw_api.gate_config.to_dict(), _f_out, indent=2)

_dw_api.set_frame_sade_directory(FRAMES_DIR)

# ---------------------------------------------------------------------------
# Instruction prompt
# ---------------------------------------------------------------------------

_all_available_actions = _dw_api.get_known_actions_desc()
_all_teleport_locations = _dw_api.get_teleport_locations()
_task_scorecard = _dw_api.get_task_scorecard()
_task_name = _task_scorecard[0].get("taskName", "")
_task_desc = _task_scorecard[0].get("taskDescription", "")

logger.info("Environment ready. Task: %s", _task_name)

_INSTRUCTION = f"""You are an autonomous agent playing a scientific discovery video game called Discovery World.
Your goal is to explore the environment, form and test hypotheses, and ultimately complete the assigned task.

## Task
Task name: {_task_name}
Task description: {_task_desc}

## Available actions
{json.dumps(_all_available_actions, indent=2)}

## Teleport locations
{json.dumps(_all_teleport_locations, indent=2)}

## CRITICAL: How to use tools — read this first

**ALL actions, including dialog choices, must be executed via the `dw_perform_action_and_observe` tool.**
There is no other way to act. Never output raw JSON text as a response — always call the tool.

### Dialog handling
- When `observation["ui"]["dialog_box"]["is_in_dialog"]` is `true`:
  - Use `dw_perform_action_and_observe(action="CHOOSE_DIALOG_OPTION", arg1=<integer>, agent_idx=0)`
  - `arg1` is the integer key of the option you want to choose (e.g. `1`)
  - Do NOT output `{"chosen_dialog_option_int": 1}` as text — that format does not work here
- When `is_in_dialog` is `false`: use normal actions (TELEPORT, TALK, PICKUP, etc.)

### Invalid actions
- There is no `NOOP` action. If you need to wait, use `ROTATE_DIRECTION` or `TELEPORT_TO_OBJECT` to something nearby.
- Never invent action names. Only use actions listed in the Available actions section above.

## Hints
- Use TELEPORT_TO_LOCATION / TELEPORT_TO_OBJECT to move efficiently.
- You can only interact with objects you are directly FACING.
- VERY IMPORTANT: Pay close attention to dialog content — it contains critical hints.
- Cooked food must stay in the oven for at least two steps to become cooked.

## Current task progress
task completed: {{{{dw_task_completed}}}}
task completed successfully: {{{{dw_task_completed_successfully}}}}
normalized score (0-1): {{{{dw_normalized_score}}}}

## Running knowledge (coarse)
hypothesis: {{{{running_hypothesis}}}}
plan: {{{{running_plan}}}}
important knowledge: {{{{gained_knowledge}}}}

## Workflow — repeat until task is done

**IMPORTANT:** Track both a coarse *running hypothesis / plan* (via `update_world_knowledge`)
AND structured *scientific knowledge* (via `add_scientific_measurement` / `add_scientific_hypothesis`).

### 0. Orient
- Maintain a running *hypothesis* (how the world/task works) and a *plan* (next 2–5 actions).
- Call `dw_get_valid_actions` if you are unsure what actions are currently possible.

### 1. Think → Hypothesize → Plan
- Decide your current hypothesis (what you believe matters for the task).
- Decide your next concrete steps (2–5 actions).
- Update coarse knowledge with `update_world_knowledge` when hypothesis or plan changes.
- Record precise empirical findings with `add_scientific_measurement`.
- Record causal beliefs with `add_scientific_hypothesis` (IF/THEN format, status=pending/confirmed/rejected).

### 2. Act + Observe
- Call `dw_perform_action_and_observe(action=..., arg1=..., arg2=..., explanation=..., agent_idx=0)`.
- `explanation`: one short sentence — intent and expected outcome.
- After important observations, immediately call `add_scientific_measurement` or update a hypothesis status.

### 3. Learn from feedback
- If an action fails or contradicts your hypothesis:
  - Revise with `update_world_knowledge` (hypothesis/plan).
  - Mark contradicted hypotheses rejected via `update_hypothesis_status`.
  - Optionally call `dw_get_valid_actions` and try a different approach.

### 4. Check completion (periodically)
- Call `dw_check_task_completion` every 5–10 actions and immediately after key interactions.
- If complete: stop acting and write a brief final summary.

### End condition
Task complete OR repeated failure / no progress after many revisions → write final summary.

---
"""

# Append cheatsheet if available
if _cheatsheet_text:
    _INSTRUCTION += (
        "\n## Task Cheat Guide\n\n"
        "> **NOTE**: This guide was written for a different agent framework. "
        "Any reference to `chosen_dialog_option_int` in this guide means you should call "
        "`dw_perform_action_and_observe(action=\"CHOOSE_DIALOG_OPTION\", arg1=<int>, agent_idx=0)` instead.\n\n"
        + _cheatsheet_text
        + "\n"
    )

# ---------------------------------------------------------------------------
# Toolset + agent
# ---------------------------------------------------------------------------

_toolset = DiscoveryWorldToolset(env=_dw_api, tool_filter=_dw_toolset_tool_filter)

if _toolset.tool_name_prefix != "dw":
    raise ValueError(
        f"Toolset prefix must be 'dw', got '{_toolset.tool_name_prefix}'. Check agent setup."
    )

# scientific knowledge tools (FunctionTool wrappers)
_sci_tools = [
    FunctionTool(func=add_scientific_measurement),
    FunctionTool(func=add_scientific_hypothesis),
    FunctionTool(func=update_hypothesis_status),
    FunctionTool(func=get_scientific_knowledge),
]


def get_agent(
    name: str,
    provider: str,
    model: str,
    instruction: str,
    dw_toolset: DiscoveryWorldToolset,
) -> LlmAgent:
    return create_agent(
        name=name,
        provider=provider,
        model=model,
        instruction=instruction,
        tools=[
            dw_toolset,
            update_world_knowledge,
            get_current_world_knowledge,
            *_sci_tools,
        ],
        after_tool_callback=[
            partial(update_scoring_feedback, dw_toolset.env),
            _after_tool_cb,
        ],
        before_agent_callback=init_context_state,
        before_model_callback=[fix_mistral_tool_user_order, estimate_model_request_tokens, increment_llm_call_count],
        after_model_callback=estimate_model_response_tokens,
    )


root_agent = get_agent(agent_name, provider, model, _INSTRUCTION, _toolset)

logger.info("INSTRUCTION:\n%s", root_agent.instruction)
with open(os.path.join(OUT_DIR, "agent_instruction.txt"), "w") as _f:
    _f.write(str(root_agent.instruction))

logger.info(
    "root_agent ready.\n"
    "outputs dir : %s\n"
    "tool log    : %s\n"
    "action log  : %s\n"
    "log file    : %s\n"
    "full state  : %s",
    OUT_DIR, _TOOLS_LOG_PATH, _ACTIONS_LOG_PATH, log_file, _FULL_STATE_LOG_PATH,
)
