import asyncio
import json
import logging
import os
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from typing import Any, Optional, Union, Literal
from functools import partial
import atexit
import threading

from dotenv import load_dotenv
import tiktoken
from google.adk.tools import FunctionTool, ToolContext
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.base_toolset import BaseToolset
from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.agents import LlmAgent, BaseAgent

# env
from saged.benchmarks.discovery_world import DWEnvAPI, GateConfig

# KG
from saged.knowledge_graph.graph_store import Neo4jGraphStore
from saged.knowledge_graph.schemas import schema_demo
from saged.knowledge_graph.kg_dw_interface import (
    ensure_schema,
    encode_observation_to_kg,
    encode_tp_locations_to_kg,
    encode_action_to_kg,
)

# agents
from saged.agents.core.base_agent import create_agent
from saged.agents.tools.discovery_world import (
    DiscoveryWorldToolset,
    update_hypothesis_plan_knowledge_gained,
    get_current_hypothesis_plan_knowledge_gained,
)
from saged.agents.tools.knowledge_graph import KnowledgeGraphToolset

# region run-params
load_dotenv()

agent_name = "DW_ToolAgent"
provider = "kisski"
# model = "meta-llama-3.1-8b-instruct"
# model = "qwen3-vl-30b-a3b-instruct"
# model = "llama-3.3-70b-instruct"
# model = "openai-gpt-oss-120b"
# model = "qwen3-235b-a22b"
model = "mistral-large-3-675b-instruct-2512"

DW_API_THREAD_ID = 2

_dw_toolset_tool_filter = [
    "perform_action_and_observe",
    "get_valid_actions",
    "check_task_completion",
]

lite_llm_client_config = {
    "timeout_s": 61,
    "num_retries": 3,
}

# _dw_toolset_tool_filter = ["perform_action_explained", "get_observation", "get_valid_actions", "check_task_completion"]
# _dw_toolset_tool_filter = lambda tool, readonly_context: tool.name in ["perform_action_and_observe"]

_gate_cfg_path = os.path.join("./", "experiments", "dw_test", "example_gate_config.json")


# region logging

OUT_DIR = os.path.join(
    "./",
    "outputs",
    "dw_test",
    "dw_tools_agent_runs",
    f"model_{model}_name_{agent_name}_{datetime.now().strftime('%y-%m-%d_%H-%M-%S')}",
)

FRAMES_DIR = os.path.join(OUT_DIR, f"frames_{DW_API_THREAD_ID}")
os.makedirs(OUT_DIR, exist_ok=True)
os.makedirs(FRAMES_DIR, exist_ok=True)

log_file = os.path.join(OUT_DIR, "adk_tool_agent.log")
logging.basicConfig(
    level=logging.INFO,
)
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


# region cb: before agent


def init_context_state(callback_context: CallbackContext) -> None:
    """before_agent_callback: initializes tool context state"""
    callback_context.state.setdefault("running_hypothesis", "")
    callback_context.state.setdefault("running_plan", "")
    callback_context.state.setdefault("gained_knowledge", [])

    callback_context.state.setdefault("dw_task_completed", False)
    callback_context.state.setdefault("dw_task_completed_successfully", False)
    callback_context.state.setdefault("dw_normalized_score", 0.0)
    callback_context.state.setdefault("dw_score_card", [])

    callback_context.state.setdefault("action_steps", 0)
    callback_context.state.setdefault("tool_calls", 0)
    callback_context.state.setdefault("llm_calls", 0)
    # only for debug, state._invocation_context.end_invocation is used to end the running agent invocation loop
    callback_context.state.setdefault("_invocation_context.end_invocation", False)

    # track token usgae
    callback_context.state.setdefault("total_tokens", 0)
    callback_context.state.setdefault("total_request_tokens", 0)
    callback_context.state.setdefault("total_response_tokens", 0)
    callback_context.state.setdefault("request_tokens", [])
    callback_context.state.setdefault("response_tokens", [])

    # add action history
    callback_context.state.setdefault("action_history", [])


# region cb: after tool


def _write_obs_to_kg(
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
    tool_response: dict,
    kg: Neo4jGraphStore,
    prefix: str = "dw",
) -> None:
    if tool.name in [f"{prefix}_perform_action_and_observe", f"{prefix}_get_observation"]:
        observation = tool_response.get("observation") or tool_response.get("observations")
        if observation:
            encode_observation_to_kg(kg, observation)

    # write action and feedback to kg
    if tool.name in [f"{prefix}_perform_action_and_observe"]:
        agent_idx = args.get("agent_idx")
        action = args.get("action")
        arg1 = args.get("arg1")
        arg2 = args.get("arg2")
        explanation = args.get("explanation")
        action_dict = {
            "agent_idx": agent_idx,
            "action": action,
            "arg1": arg1,
            "arg2": arg2,
            "explanation": explanation,
        }

        feedback = tool_response.get("feedback", "") or tool_response.get("feedbacks", "")
        if action and feedback is not None:
            action_step = tool_context.state.get("action_steps", 0)
            encode_action_to_kg(kg, action_dict, feedback, action_step)

    return


# logging tool calls and actions, and checking for end condition after each tool call
def _after_tool_cb_log(
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
    tool_response: dict,
    prefix: str = "dw",
) -> None:
    if "tool_calls" not in tool_context.state:
        tool_context.state["tool_calls"] = 0
    tool_context.state["tool_calls"] += 1
    num_tool_calls = tool_context.state["tool_calls"]

    if "action_steps" not in tool_context.state:
        tool_context.state["action_steps"] = 0

    if tool.name.startswith(f"{prefix}_perform_action"):
        tool_context.state["action_steps"] += 1
    num_action_steps = tool_context.state["action_steps"]

    full_state = tool_context.state.to_dict()
    entry = {
        "tool_step": num_tool_calls,
        "timestamp": datetime.now().isoformat(),
        "tool": tool.name,
        "args": {k: v for k, v in args.items() if k != "tool_context"},
        "response": tool_response,
        "state": full_state,
    }

    TOOLS_LOG.append(entry)
    with open(_TOOLS_LOG_PATH, "w") as f:
        json.dump(TOOLS_LOG, f, indent=2, default=str)

    if tool.name.startswith(f"{prefix}_perform_action"):
        action_entry = {
            "tool_step": num_tool_calls,
            "action_step": num_action_steps,
            "timestamp": datetime.now().isoformat(),
            "tool": tool.name,
            "args": {k: v for k, v in args.items() if k != "tool_context"},
            "response:": {
                k: v for k, v in tool_response.items() if k not in ["observation", "observations"]
            },
        }
        ACTIONS_LOG.append(action_entry)
        with open(_ACTIONS_LOG_PATH, "w") as f:
            json.dump(ACTIONS_LOG, f, indent=2, default=str)
    # for easier debug
    with open(_FULL_STATE_LOG_PATH, "w") as f:
        json.dump(full_state, f, indent=2, default=str)

    is_task_completed = tool_context.state.get("dw_task_completed", False)

    logger.info(
        f"tool_calls={num_tool_calls}, action_steps={num_action_steps}, task_complete={is_task_completed}"
    )
    logger.info(f"tool={tool.name}  args={args}")  # response={tool_response}
    if tool.name.startswith(f"{prefix}_perform_action"):
        feedback = tool_response.get("feedback", "") or tool_response.get("feedbacks", "")
        logger.info(f"action feedback: {feedback}")


def update_scoring_feedback(
    dw_api: DWEnvAPI,
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
    tool_response: dict,
    prefix: str = "dw",
) -> None:
    """after_tool_callback: updates the current task progress in the tool context after each perform action tool call."""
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


# region cb: before model


def increment_llm_call_count(
    callback_context: CallbackContext,
    llm_request: LlmRequest,
) -> None:
    """before_model_callback: increments the LLM call count in the callback context state."""
    if "llm_calls" not in callback_context.state:
        callback_context.state["llm_calls"] = 0
    callback_context.state["llm_calls"] += 1


def estimate_model_request_tokens(
    callback_context: CallbackContext,
    llm_request: LlmRequest,
) -> None:
    """before_model_callback: logs token usage for each LLM call."""
    # simplest, consider the whole llm_request as the prompt
    prompt_tokens = _enc.encode(llm_request.model_dump_json())
    num_prompt_tokens = len(prompt_tokens)

    callback_context.state["request_tokens"].append(num_prompt_tokens)
    callback_context.state["total_request_tokens"] += num_prompt_tokens
    callback_context.state["total_tokens"] += num_prompt_tokens


def _has_function_parts(content) -> bool:
    parts = getattr(content, "parts", None) or []
    for p in parts:
        if getattr(p, "function_call", None) is not None:
            return True
        if getattr(p, "function_response", None) is not None:
            return True
    return False


def _has_user_text(content) -> bool:
    if getattr(content, "role", None) != "user":
        return False
    parts = getattr(content, "parts", None) or []
    return any(getattr(p, "text", None) for p in parts)


def strict_context_filter(
    callback_context: CallbackContext,
    llm_request: LlmRequest,
) -> Optional[LlmResponse]:
    # Keep:
    # - the latest plain user message only
    # - all function_call / function_response contents from the current step chain
    # Instructions/system_instruction are not touched here.
    latest_user_text = None
    kept = []

    for content in llm_request.contents or []:
        if _has_function_parts(content):
            kept.append(content)
        elif _has_user_text(content):
            latest_user_text = content

    llm_request.contents = ([latest_user_text] if latest_user_text else []) + kept
    return None


# region cb: after model


def estimate_model_response_tokens(
    callback_context: CallbackContext,
    llm_response: LlmResponse,
) -> None:
    """after_model_callback: logs token usage for each LLM call."""
    # simplest, consider the whole llm_response as the response
    response_tokens = _enc.encode(llm_response.model_dump_json())
    num_response_tokens = len(response_tokens)

    callback_context.state["response_tokens"].append(num_response_tokens)
    callback_context.state["total_response_tokens"] += num_response_tokens
    callback_context.state["total_tokens"] += num_response_tokens


# region experiment

logger.info("Loading Discovery World environment …")

_dw_api = DWEnvAPI(threadID=DW_API_THREAD_ID)
with open(os.devnull, "w") as _devnull:
    with redirect_stdout(_devnull), redirect_stderr(_devnull):
        _loaded = _dw_api.load_tutorial()

if not _loaded:
    raise RuntimeError("Failed to load Discovery World tutorial.")

sample_obs = _dw_api.get_observation_currAgent()

# set config for the environment
with open(_gate_cfg_path) as _f:
    _dw_api.set_gate_config(GateConfig.from_dict(json.load(_f)))
# save a copy of the gate config used for reference
with open(os.path.join(OUT_DIR, "used_gate_config.json"), "w") as _f_out:
    if _dw_api.gate_config:
        json.dump(_dw_api.gate_config.to_dict(), _f_out, indent=2)
# set frames save directory
_dw_api.set_frame_save_directory(FRAMES_DIR)

_all_available_actions = _dw_api.get_known_actions_desc()
_all_teleport_locations = _dw_api.get_teleport_locations()
_task_scorecard = _dw_api.get_task_scorecard()

# region KG
kg_uri = os.getenv("NEO4J_URI", "neo4j://127.0.0.1:7687")
kg_user = os.getenv("NEO4J_USER", "neo4j")
kg_pwd = os.getenv("NEO4J_PASSWORD", "neo4j_password")
kg_neo4j_db = os.getenv("NEO4J_DATABASE", "neo4j")

kg_store = Neo4jGraphStore(kg_uri, auth=(kg_user, kg_pwd), database=kg_neo4j_db)
# encode initial KG state
# teleport locations

_kg_lock = threading.Lock()
_kg_closed = False
kg_store.clear()
ensure_schema(kg_store)
encode_tp_locations_to_kg(kg_store, _all_teleport_locations)


def close_kg() -> None:
    global _kg_closed, kg_store
    with _kg_lock:
        # save final state of the KG for reference
        final_kg_state_path = os.path.join(OUT_DIR, "final_kg_state.json")
        with open(final_kg_state_path, "w") as f:
            json.dump(kg_store.to_json, f, indent=2)
        if _kg_closed:
            return
        try:
            kg_store.close()
        finally:
            _kg_closed = True


atexit.register(close_kg)

# region instructions

_task_name = _task_scorecard[0].get("taskName", "")
_task_desc = _task_scorecard[0].get("taskDescription", "")
_task_scorecard = _task_scorecard[0].get("scoreCard", {})

logger.info("Environment ready. Task: %s", _task_name)

_INSTRUCTION = """
You are an autonomous agent playing a scientific discovery video game called Discovery World.
Your goal is to explore and gather knowledge about the environment for ultimately completing the assigned task.
"""
_task_info = [
    "Your task is:",
    f"Task name: {_task_name}",
    f"Task description: {_task_desc}",
    f"all available actions, their arguments and their descriptions:\n{json.dumps(_all_available_actions, indent=2)}",
    f"available teleport locations:\n{json.dumps(_all_teleport_locations, indent=2)}",
]
_task_str = "\n".join(_task_info)

_hints_info = [
    "Hints:",
    "- Use teleport to location and teleport to object actions to move efficiently (if available).",
    "- You can only interact with objects you are FACING.",
    "- VERY IMPORTANT: Pay attention to information gained through dialogs (example with elder) and other environment cues — they often contain critical hints for solving the task.",
    "- Cooked food must stay in the oven for at least tow steps to get cooked.",
    # "- Give the elder cooked food to receive the key for the exit door.",
    "- To fully complete the task, you need to get the key from the elder and exit the room through the exit door.",
]
_hints_str = "\n".join(_hints_info)

_current_progress_info = [
    "Your current progress on the task:",
    "task completed: {{dw_task_completed}}",
    "task completed successfully: {{dw_task_completed_successfully}}",
    "current normalized score (0-1): {{dw_normalized_score}}",
    "scorecard: {{dw_score_card}}",
]
_current_progress_str = "\n".join(_current_progress_info)

_current_knowledge_info = [
    "Your current hypothesis, plan and important knowledge gained so far:",
    "hypothesis: {{running_hypothesis}}",
    "plan: {{running_plan}}",
    "important knowledge gained: {{gained_knowledge}}",
]

_current_knowledge_str = "\n".join(_current_knowledge_info)

_action_history_info = [
    "Your action history (all performed actions and their feedbacks):",
    "{{action_history}}",
]
_action_history_str = "\n".join(_action_history_info)

_kg_schema_info = [
    "you have access to a knowledge graph where you can read informations about the world and store important information and insights you gain",
    "adhere to the following schema when writting new information to the knowledge graph, and use it as a reference when reading from the knowledge graph",
    "the knowledge graph has a schema with the following node and relationship types:",
    schema_demo.DemoKGSchema.get_cypher_prompt_context(),
]

# print(schema_demo.DemoKGSchema.get_cypher_prompt_context())
# exit()

_kg_schema_str = "\n".join(_kg_schema_info)
# print(schema_demo.DemoKGSchema.get_cypher_prompt_context())

# _workflow_info = [
#     "Workflow (repeat until done):",
#     "IMPORTANT: Throughout, keep track of important knowledge gained, such as the overall goal and any key information or cues you observe, add those to your gained knowledge. This makes them accessible for reflection later on",
#     "0) Orient:",
#     "   - Keep a running *hypothesis* (how the world/task works) and a *plan* (next 2 to 5 actions).",
#     "   - If you are unsure what is possible right now, call `dw_get_valid_actions` to see syntactically valid actions and their args.",
#     "1) Think -> Hypothesize -> Plan:",
#     "   - Before acting, briefly decide:",
#     "       - Hypothesis: what you currently believe matters for solving the task.",
#     "       - Plan: your next concrete steps (2 to 5).",
#     "   - When your hypothesis/plan changes OR you learned something important, call `update_hypothesis_plan_knowledge_gained`.",
#     "     You can update *one at a time* or all at once - you do NOT need to fill all fields every time:",
#     "       - Only hypothesis changed -> pass hypothesis, leave rest empty or ''.",
#     "       - Only plan changed -> pass plan, leave rest empty or ''",
#     "       - Only new key fact -> pass important_knowledge_gained only, leave rest empty or ''.",
#     "       - Multiple changed -> pass all changed fields.",
#     "2) Act + Observe:",
#     "   - Call `dw_perform_action_and_observe(action=..., arg1=..., arg2=..., explanation=..., agent_idx=0)`.",
#     "   - `explanation` should be 1 short sentence: intent + expected outcome.",
#     "   - If you observe important cues or gain important knowledge, ADD it to your gained knowledge and adjust hypothesis/plan if needed.",
#     "3) Learn from feedback (IMPORTANT):",
#     "   - If the action fails or feedback contradicts your hypothesis:",
#     "       - revise hypothesis/plan and call `update_hypothesis_plan_knowledge_gained`",
#     "       - optionally call `dw_get_valid_actions` and choose a different action/args",
#     "4) Check completion (periodically):",
#     "   - Call `dw_check_task_completion` every 5 to 10 actions, and immediately after key interactions.",
#     "   - If complete: stop acting and write a short final summary (what you did + what you discovered).",
#     "End condition:",
#     "- Task complete OR repeated failure/no progress after many revisions -> final summary.",
# ]

_workflow_info = [
    "Workflow (repeat until done):",
    "IMPORTANT: The knowledge graph is your main additional context frame across steps. Use it to recall what is already known before acting, and store important new information after acting.",
    "IMPORTANT: Throughout, keep track of important knowledge gained, such as the overall goal and any key information or cues you observe, add those to your gained knowledge. This makes them accessible for reflection later on",
    "0) Orient:",
    "   - Keep a running *hypothesis* (how the world/task works) and a *plan* (next 2 to 5 actions).",
    "   - FIRST, use the knowledge graph as your main memory/context source: read from it to check what is already known about relevant objects, locations, agents, steps, and prior discoveries before deciding what to do next.",
    "   - If you are unsure what is possible right now, call `dw_get_valid_actions` to see syntactically valid actions and their args.",
    "1) Think -> Read KG -> Hypothesize -> Plan:",
    "   - Before acting, briefly decide:",
    "       - What is already known from the knowledge graph that is relevant now?",
    "       - Hypothesis: what you currently believe matters for solving the task.",
    "       - Plan: your next concrete steps (2 to 5).",
    "   - Use the knowledge graph to reduce repeated exploration and to ground your next step in previously observed facts.",
    "   - When your hypothesis/plan changes OR you learned something important, call `update_hypothesis_plan_knowledge_gained`.",
    "     You can update *one at a time* or all at once - you do NOT need to fill all fields every time:",
    "       - Only hypothesis changed -> pass hypothesis, leave rest empty or ''.",
    "       - Only plan changed -> pass plan, leave rest empty or ''",
    "       - Only new key fact -> pass important_knowledge_gained only, leave rest empty or ''.",
    "       - Multiple changed -> pass all changed fields.",
    "2)VERY IMPORTANT: ALWAYS ADD CONCEPTS AND MECHANISIMS TO THE KNOWLEDGE GRAPH, IN EVERY STEP. THEY ARE CRITICAL TO STRUCTURE THE KNOWLEDGE AND YOUR REASONING.",
    "   - identify Concepts for available objects or concept needed to for the task",
    "   - (example, usefull adverbs (hot ,cold, open ....) .. etc)",
    "   - identify Mechanisms or processes (especially those involving multiple steps, objects, locations, or agents, or that are critical for the task)",
    "   - when possible connect theses concept and mechanisims to existing nodes (as example a concept of a fridge or wall to all object nodes that are fridges or walls, or a mechanism of cooking to all steps and objects involved in cooking) to create a more connected KG",
    "   - add them to the knowledge graph with `write_to_kg` tool, using the provided KG schema as reference."
    "3) Act + Observe:",
    "   - Call `dw_perform_action_and_observe(action=..., arg1=..., arg2=..., explanation=..., agent_idx=0)`.",
    "   - `explanation` should be 1 short sentence: intent + expected outcome.",
    "   - Treat the new observation together with the knowledge graph as your joint context.",
    "   - If you observe important cues or gain important knowledge, ADD it to your gained knowledge and store high-value information or insights in the knowledge graph.",
    "4) Learn from interactions and feedback (IMPORTANT):",
    "   - when encountering important cues or gaining important knowledge, add it to your gained knowledge with `update_hypothesis_plan_knowledge_gained`.",
    "   - store high-value information or insights into mechanisims in the knowledge graph with `write_to_kg` tool, using the provided KG schema as reference.",
    "   - If the action fails or feedback contradicts your hypothesis:",
    "       - read relevant information from the knowledge graph again",
    "       - revise hypothesis/plan and call `update_hypothesis_plan_knowledge_gained`",
    "       - optionally call `dw_get_valid_actions` and choose a different action/args",
    "5) Check completion (periodically):",
    "   - Call `dw_check_task_completion` every 5 to 10 actions, and immediately after key interactions.",
    "   - If complete: stop acting and write a short final summary (what you did + what you discovered).",
    "End condition:",
    "- Task complete OR repeated failure/no progress after many revisions -> final summary.",
]
_workflow_str = "\n".join(_workflow_info)


_INSTRUCTION = "\n\n".join(
    [
        _INSTRUCTION,
        _task_str,
        _hints_str,
        _current_progress_str,
        _current_knowledge_str,
        _action_history_str,
        _kg_schema_str,
        _workflow_str,
    ]
)
# region agent setup
include_contents = "none"  # "default" or "none"

_dw_toolset = DiscoveryWorldToolset(
    env=_dw_api, tool_filter=_dw_toolset_tool_filter, tool_name_prefix="dw"
)

_kg_toolset = KnowledgeGraphToolset(graph_store=kg_store)


def get_agent(
    agent_name,
    provider,
    model,
    instruction,
    dw_toolset: DiscoveryWorldToolset,
    kg_toolset: KnowledgeGraphToolset,
    llm_client_config: Optional[dict] = None,
    include_contents: Literal["default", "none"] = "default",
) -> LlmAgent:
    return create_agent(
        name=agent_name,
        provider=provider,
        model=model,
        instruction=instruction,
        tools=[
            dw_toolset,
            kg_toolset,
            update_hypothesis_plan_knowledge_gained,
            get_current_hypothesis_plan_knowledge_gained,
        ],
        after_tool_callback=[
            partial(update_scoring_feedback, dw_toolset.env),
            _after_tool_cb_log,
            partial(_write_obs_to_kg, kg=kg_toolset.graph_store),
        ],
        before_agent_callback=init_context_state,
        before_model_callback=[
            strict_context_filter,
            estimate_model_request_tokens,
            increment_llm_call_count,
        ],
        after_model_callback=estimate_model_response_tokens,
        llm_client_config=llm_client_config,
        include_contents=include_contents,
    )


root_agent = get_agent(
    agent_name,
    provider,
    model,
    _INSTRUCTION,
    _dw_toolset,
    _kg_toolset,
    llm_client_config=lite_llm_client_config,
    include_contents=include_contents,
)


def _safe_attr(obj: Any, name: str, default: str = "") -> str:
    value = getattr(obj, name, default)
    return value if isinstance(value, str) else str(value)


def _describe_tool(tool: Any, indent: str = "") -> None:
    # toolsets
    if isinstance(tool, BaseToolset):
        name = _safe_attr(tool, "name", tool.__class__.__name__)
        desc = _safe_attr(tool, "description", "")
        logger.info(f"{indent}- {name} (toolset):")

        try:
            subtools = asyncio.run(tool.get_tools())
        except Exception as e:
            logger.info(f"{indent}  [could not expand toolset: {e}]")
            return

        for subtool in subtools:
            _describe_tool(subtool, indent + "  ")
        return
    # regular tools
    if isinstance(tool, BaseTool) or isinstance(tool, FunctionTool):
        name = _safe_attr(tool, "name", tool.__class__.__name__)
        desc = _safe_attr(tool, "description", "")
        extra = []

        if getattr(tool, "is_long_running", False):
            extra.append("long-running")

        logger.info(f"{indent}- {name}:" + (f" [{' | '.join(extra)}]" if extra else ""))
        return

    # agent as tool
    if isinstance(tool, BaseAgent):
        name = _safe_attr(tool, "name", tool.__class__.__name__)
        desc = _safe_attr(tool, "description", "")
        logger.info(f"{indent}- {name} (agent tool):")
        return

    # other
    else:
        logger.info(f"{indent}- {type(tool)}) {str(tool)}")
        return


def _describe_tools(tools: list[Any]) -> None:
    for tool in tools:
        _describe_tool(tool)


# print all tools for reference
logger.info("tools available to the agent:")
_describe_tools(root_agent.tools)

logger.info(f"COMPLETED INSTRUCTION EXAMPLE: {root_agent.instruction}")
# instruction example
with open(os.path.join(OUT_DIR, "agent_instruction_example.txt"), "w") as f:
    f.write(str(root_agent.instruction))
logger.info(
    f"root_agent ready.\noutputs dir: {OUT_DIR}\ntool log: {_TOOLS_LOG_PATH}\naction log: {_ACTIONS_LOG_PATH}\nlogs file: {log_file}\ncurrent_full_state: {_FULL_STATE_LOG_PATH}"
)

# configs and tools available for reference
with open(os.path.join(OUT_DIR, "run_config.txt"), "w") as f:
    f.write(f"KG schema:\n{schema_demo.DemoKGSchema.get_cypher_prompt_context()}\n\n")
    f.write(f"tools available:\n{_describe_tools(root_agent.tools)}\n\n")
    f.write(f"lite_llm_client_config:\n{json.dumps(lite_llm_client_config, indent=2)}\n\n")
