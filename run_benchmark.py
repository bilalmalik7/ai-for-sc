#!/usr/bin/env python3
"""Config-driven benchmark runner for DiscoveryWorld.

Usage:
    python run_benchmark.py --config benchmark_config.yaml
"""
import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

import argparse
import asyncio
from collections import deque
import json
import logging
import shutil
import signal
import subprocess
import sys
import time
import warnings
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Optional
from functools import partial

import yaml
from dotenv import load_dotenv
import litellm
from google.adk.apps.app import App, ResumabilityConfig
from google.adk.memory import InMemoryMemoryService
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest

from saged.agents.core import run_agent, setup_logging, AgentRunnerError, compact_conversation
from saged.agents.core.callbacks import (
    update_scoring_feedback,
    write_obs_to_kg,
    log_tool_call,
    throttle_token_rate,
)
from saged.agents.core.loader import load_agent, load_architecture
from saged.agents.core.tools import TOOLSET_REGISTRY_NEED_INIT, TOOLS_REGISTERY
from saged.benchmarks.discovery_world import DWEnvAPI, GateConfig, StepRecorder, TokenTracker
from saged.benchmarks.discovery_world.context_trace import (
    record_context_request,
    record_context_response,
)

PROJECT_ROOT = Path(__file__).parent.resolve()

load_dotenv()
setup_logging()

litellm.suppress_debug_info = True
warnings.filterwarnings("ignore", category=UserWarning, module="pydantic")

# Free-tier RPM limits per Gemini model
GEMINI_RPM_LIMITS: dict[str, int] = {
    "gemini-3-flash":        5,
    "gemini-2.5-flash":      5,
    "gemini-3.1-flash-lite": 15,
}


class ConstrainAgenticLoopPlugin(BasePlugin):
    def __init__(
        self,
        name="constrain_agent_loop_plugin",
        max_llm_calls: Optional[int] = None,
        max_action_steps: Optional[int] = None,
        gemini_rpm: int = 0,
    ):
        super().__init__(name=name)
        self.max_llm_calls = max_llm_calls
        self.max_action_steps = max_action_steps
        self.gemini_rpm = gemini_rpm
        # Sliding window of request timestamps for RPM tracking
        self._rpm_window: deque[float] = deque()
        self._last_request_time: float = 0.0

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> None:
        state = callback_context.state
        callback_context.state.setdefault("llm_calls", 0)
        callback_context.state.setdefault("action_steps", 0)

        if self.max_llm_calls is not None and state["llm_calls"] >= self.max_llm_calls:
            self._terminate_invocation(callback_context, llm_request)
            return None

        if self.max_action_steps is not None and state["action_steps"] >= self.max_action_steps:
            self._terminate_invocation(callback_context, llm_request)
            return None

        # Gemini RPM throttle: sleep until a slot is free in the 60-second window
        if self.gemini_rpm > 0:
            await self._throttle_gemini()

        callback_context.state["llm_calls"] += 1
        return None

    async def _throttle_gemini(self) -> None:
        _logger = logging.getLogger(__name__)
        min_interval = 60.0 / self.gemini_rpm  # guaranteed gap between requests

        while True:
            now = time.monotonic()

            # 1. Minimum interval: enforce even spacing between requests
            if self._last_request_time > 0:
                since_last = now - self._last_request_time
                if since_last < min_interval:
                    wait = min_interval - since_last
                    _logger.info("Gemini spacing: sleeping %.1fs (min interval %.1fs)", wait, min_interval)
                    await asyncio.sleep(wait)
                    continue  # re-check both conditions after sleep

            # 2. Sliding window: don't exceed rpm requests in any 60-second window
            while self._rpm_window and self._rpm_window[0] <= now - 60.0:
                self._rpm_window.popleft()
            if len(self._rpm_window) < self.gemini_rpm:
                break

            wait = self._rpm_window[0] + 60.0 - now
            _logger.info(
                "Gemini RPM limit (%d/min): sleeping %.1fs before next request",
                self.gemini_rpm, wait,
            )
            await asyncio.sleep(max(wait, 0.1))

        ts = time.monotonic()
        self._last_request_time = ts
        self._rpm_window.append(ts)

    def _terminate_invocation(self, callback_context: CallbackContext, llm_request: LlmRequest):  # noqa: ARG002
        # NOTE https://github.com/google/adk-python/discussions/4641
        callback_context._invocation_context.end_invocation = True
        return None


def _get_git_info() -> dict:
    """Collect current git branch, commit hash, and dirty status."""
    info = {"branch": "?", "commit": "?", "dirty": False}
    try:
        info["branch"] = subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=PROJECT_ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        info["commit"] = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=PROJECT_ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        dirty = subprocess.check_output(
            ["git", "status", "--porcelain"],
            cwd=PROJECT_ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        info["dirty"] = bool(dirty)
    except Exception:
        pass
    return info


@contextmanager
def _run_file_logger(log_path: Path):
    """Attach a DEBUG-level file handler for the duration of a context, then remove it."""
    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(
        logging.Formatter(
            "[%(asctime)s] %(levelname)s %(name)s — %(message)s",
            datefmt="%H:%M:%S",
        )
    )
    root = logging.getLogger()
    original_level = root.level
    root.setLevel(logging.DEBUG)
    root.addHandler(handler)
    try:
        yield
    finally:
        root.removeHandler(handler)
        handler.close()
        root.setLevel(original_level)


async def _run_agent_loop(
    agent,
    dw_api: DWEnvAPI,
    num_steps: int,
    inv_timeout: float,
    max_llm_calls_per_run: int,
    max_llm_calls_per_inv: int,
    thought_buffer: list[str],
    compact_after_steps: int | None = None,
    compact_after_tokens: int | None = None,
    token_tracker=None,
    gemini_rpm: int = 0,
    run_dir=None,
    start_user_message: str | None = None,
    resume_meta: dict | None = None,
) -> str | None:
    """Run the agent in a multi-invocation loop until the task is done or limits are hit.

    Each invocation is capped at ``max_llm_calls_per_inv`` LLM calls. If the
    call limit is hit mid-task the invocation is resumed (same invocation ID);
    otherwise a fresh invocation is started with a "keep going" prompt.

    Returns the error string if something went wrong, or None on clean exit.
    """
    llm_constrain_plugin = ConstrainAgenticLoopPlugin(
        max_llm_calls=max_llm_calls_per_run,
        max_action_steps=num_steps,
        gemini_rpm=gemini_rpm,
    )

    runner_app_name = "discovery_world_agents"
    user_id = "benchmark_user"
    session_id = "initial_session"

    runner = Runner(
        app=App(
            name=runner_app_name,
            root_agent=agent,
            resumability_config=ResumabilityConfig(is_resumable=True),
            plugins=[llm_constrain_plugin],
        ),
        session_service=InMemorySessionService(),
        memory_service=InMemoryMemoryService(),
    )
    session = await runner.session_service.create_session(
        app_name=runner.app_name,
        user_id=user_id,
        session_id=session_id,
    )

    initial_user_message = "The task has started. Use your tools to complete it."
    continue_user_message = (
        "Continue working on the task. It has not been completed yet. Keep going!"
    )

    inv_interrupted = False
    last_inv_id = None
    # worst case you get 1 call per invocation.
    # break when termination conditions are met
    max_invocations = max_llm_calls_per_run
    last_compact_step = 0
    # On resume (#159), seed the first invocation with a progress summary instead
    # of the generic "task has started" message.
    user_message = start_user_message or initial_user_message
    for inv_num in range(1, max_invocations + 1):
        logger = logging.getLogger(__name__)
        logger.info(
            "Starting invocation %d/%d | max calls per invocation: %d",
            inv_num,
            max_invocations,
            max_llm_calls_per_inv,
        )

        try:
            response, inv_interrupted, last_inv_id = await run_agent(
                agent=agent,
                runner=runner,
                session=session,
                user_message=user_message,
                resume_invocation_id=last_inv_id if inv_interrupted else None,
                max_llm_calls=max_llm_calls_per_inv,
                timeout=inv_timeout,
                thought_collector=thought_buffer,
            )
        except AgentRunnerError as e:
            return repr(e)
        except asyncio.TimeoutError:
            return f"Invocation {inv_num} timed out after {inv_timeout}s"

        # log run stats and progress
        # get current session
        current_session = await runner.session_service.get_session(
            app_name=runner.app_name, user_id=user_id, session_id=session_id
        )
        llm_calls = current_session.state.get("llm_calls", 0)  # type: ignore
        action_steps = current_session.state.get("action_steps", 0)  # type: ignore

        step_count = dw_api.get_step_count()
        scorecard = dw_api.get_task_scorecard()
        is_completed = scorecard[0].get("completedSuccessfully", False)
        score = scorecard[0].get("scoreNormalized", 0)

        logger.info(
            "Invocation %d done — action_steps=%d/%d, llm calls=%d/%d, task_complete=%s, score=%d, interrupted=%s, env_steps=%d",
            inv_num,
            action_steps,
            num_steps,
            llm_calls,
            max_llm_calls_per_run,
            is_completed,
            score,
            inv_interrupted,
            step_count,
        )

        # Checkpoint for resume (#159): persist the env op-log + progress so an
        # interrupted run (e.g. daily rate limit) can be continued later.
        if run_dir is not None:
            try:
                st = dw_api.get_resume_state()
                st["progress"] = {
                    "action_steps": action_steps,
                    "llm_calls": llm_calls,
                    "env_steps": step_count,
                    "score": score,
                    "completed": is_completed,
                    "invocations_done": inv_num,
                }
                st["working_memory"] = {
                    "running_hypothesis": current_session.state.get("running_hypothesis", ""),
                    "running_plan": current_session.state.get("running_plan", ""),
                    "gained_knowledge": current_session.state.get("gained_knowledge", []),
                }
                if resume_meta:
                    st["meta"] = resume_meta
                (run_dir / "resume_state.json").write_text(json.dumps(st))
            except Exception as _ce:
                logger.warning("Could not write resume checkpoint: %s", _ce)

        # Check compaction thresholds (steps or tokens)
        should_compact = False
        compact_reason = ""
        if compact_after_steps and step_count - last_compact_step >= compact_after_steps:
            should_compact = True
            compact_reason = f"step threshold ({compact_after_steps})"
        if compact_after_tokens and token_tracker is not None:
            tokens_since = token_tracker.tokens_since_checkpoint()
            if tokens_since >= compact_after_tokens:
                should_compact = True
                compact_reason = f"token threshold ({compact_after_tokens})"

        if should_compact:
            logger.info(
                "Compacting conversation at step %d (reason: %s)",
                step_count,
                compact_reason,
            )
            try:
                session, summary_text = await compact_conversation(agent, runner, session)
                last_compact_step = step_count
                session_id = session.id
                if token_tracker is not None:
                    token_tracker.set_checkpoint()
                last_inv_id = None
                inv_interrupted = False
                # set the summary text as the user message for the next invocation
                user_message = summary_text
                logger.info("Compaction done — summary length: %d chars", len(summary_text))
            except Exception as e:
                logger.warning("Conversation compaction failed: %s", e)

        # Fresh invocation — remind the agent the task is still ongoing.
        if not inv_interrupted and not should_compact:
            user_message = continue_user_message

        # exit if task is completed or if total LLM calls or action steps exceed the max allowed
        if is_completed or action_steps >= num_steps or llm_calls >= max_llm_calls_per_run:
            break

    return None


def run_benchmark(config_path: str, resume_run_dir: str | None = None) -> dict:
    with open(config_path) as f:
        cfg = yaml.safe_load(f)

    run_name = cfg["name"]
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = Path(cfg.get("output_dir", "outputs/benchmarks")) / run_name / timestamp
    output_dir.mkdir(parents=True, exist_ok=True)
    git_info = _get_git_info()

    # Archive the agent/architecture configs used for this run
    def _archive_configs() -> None:
        configs_dir = output_dir / "configs"
        configs_dir.mkdir(exist_ok=True)
        # Copy agent config
        if "agent" in cfg:
            agent_name = cfg["agent"]
            for base in [Path("configs/agents"), Path("configs/temp/agents")]:
                src = base / agent_name
                if not src.exists() and not str(src).endswith(".yaml"):
                    src = base / (agent_name + ".yaml")
                if src.exists():
                    shutil.copy2(src, configs_dir / "agent.yaml")
                    break
        # Copy architecture config
        if "architecture" in cfg:
            arch_name = cfg["architecture"]
            for base in [Path("configs/architectures"), Path("configs/temp/architectures")]:
                src = base / arch_name
                if not src.exists() and not str(src).endswith(".yaml"):
                    src = base / (arch_name + ".yaml")
                if src.exists():
                    shutil.copy2(src, configs_dir / "architecture.yaml")
                    break
        # Also copy the top-level benchmark config itself
        shutil.copy2(config_path, configs_dir / "benchmark.yaml")

    _archive_configs()

    gate_config = None
    gate_config_path = cfg.get("gate_config")
    if gate_config_path:
        with open(gate_config_path) as f:
            gate_config = GateConfig.from_dict(json.load(f))

    auto_teleport = cfg.get("auto_teleport", False)
    num_steps = cfg.get("num_steps", 50)
    max_llm_calls_per_run = cfg.get("max_llm_calls_per_run", 500)
    max_llm_calls_per_inv = cfg.get("max_llm_calls_per_invocation", 10)
    llm_timeout = cfg.get("llm_timeout_sec", 61)
    inv_timeout = cfg.get("invocation_timeout_sec", 600)
    max_retries_per_call = cfg.get("max_retries_per_call", 2)
    compact_after_steps = cfg.get("compact_after_steps")
    compact_after_tokens = cfg.get("compact_after_tokens")
    trace_context = bool(cfg.get("trace_context", False))

    scenarios = cfg.get("scenarios", [])
    export_video = cfg.get("export_video", False)

    # include contents:
    # "default" keeps all previous contents from all invocations.
    # "none" resets agent's context window each invocation, only instruction and tools descriptions and calls during one invocation.
    include_contents = "default" if cfg.get("include_convers_history", True) else "none"

    # config for the LiteLLM client wrapper used to modify requests config.
    llm_client_config = {
        "timeout_s": llm_timeout,
        "num_retries": max_retries_per_call,
    }

    extra_agent_kwargs = {
        "llm_client_config": llm_client_config,
        "include_contents": include_contents,
    }

    dw_toolset_filter = [
        "perform_action_and_observe",
        "perform_action_and_observe_compact",
        "wait_tick",
        "wait_until_change",
        "perform_action_explained",
        "list_observation_sections",
        "get_observation_section",
        "get_valid_actions",
        "check_task_completion",
    ]

    all_results = []
    thread_id = 0

    def _save_summary(complete: bool) -> None:
        valid = [r["normalizedScore"] for r in all_results if r.get("normalizedScore") is not None]
        summary = {
            "name": run_name,
            "config": cfg,
            "dateRun": datetime.now().isoformat(),
            "complete": complete,
            "meanNormalizedScore": sum(valid) / len(valid) if valid else None,
            "results": all_results,
            "git": git_info,
        }
        with open(output_dir / "summary.json", "w") as f:
            json.dump(summary, f, indent=2)

    def _on_sigterm(signum, frame):
        print("\nReceived SIGTERM — saving partial results...")
        _save_summary(complete=False)
        sys.exit(0)

    signal.signal(signal.SIGTERM, _on_sigterm)

    try:
        for scenario_cfg in scenarios:
            scenario_name = scenario_cfg["name"]
            difficulty = scenario_cfg.get("difficulty", "Normal")
            seeds = scenario_cfg.get("seeds", [0])
            num_user_agents = scenario_cfg.get("num_user_agents", 1)
            for seed in seeds:
                run_id = f"{scenario_name}_seed{seed}"
                run_dir = output_dir / run_id
                run_dir.mkdir(parents=True, exist_ok=True)

                print(f"\n{'=' * 60}")
                print(f"Scenario: {scenario_name}  difficulty: {difficulty}  seed: {seed}")
                print(f"{'=' * 60}")

                thread_id += 1
                dw_api = DWEnvAPI(gate_config, threadID=thread_id, auto_teleport=auto_teleport)
                dw_api.set_frame_save_directory(str(run_dir / "frames"))
                success = dw_api.load_scenario(
                    scenario_name, difficulty, seed=seed, num_user_agents=num_user_agents
                )
                # Bind the verified symbolic plan (if any) for this exact
                # scenario/difficulty/seed so plan-guided agents can fetch hints.
                try:
                    from saged.agents.tools.tutorial_plan import bind_plan

                    has_plan = bind_plan(scenario_name, difficulty, seed)
                    if has_plan:
                        print(f"Bound verified plan for {scenario_name}/{difficulty}/seed{seed}")
                except Exception as e:
                    print(f"WARNING: could not bind tutorial plan: {e}")

                if not success:
                    print(f"ERROR: Failed to load scenario '{scenario_name}'.")
                    all_results.append(
                        {
                            "scenario": scenario_name,
                            "difficulty": difficulty,
                            "seed": seed,
                            "num_user_agents": num_user_agents,
                            "error": "Failed to load scenario",
                        }
                    )
                    continue

                # Resume (#159): record world-mutating ops so this run is itself
                # resumable; and, if continuing a prior run, replay its op-log to
                # rebuild the exact world state (DiscoveryWorld is deterministic per
                # seed) before the agent takes over.
                dw_api.enable_op_logging()
                start_user_message = None
                if resume_run_dir:
                    try:
                        prev = json.loads((Path(resume_run_dir) / "resume_state.json").read_text())
                        n = dw_api.replay_ops(prev.get("op_log", []))
                        wm = prev.get("working_memory", {})
                        prog = prev.get("progress", {})
                        print(f"RESUMED from {resume_run_dir}: replayed {n} ops, score so far {prog.get('score')}")
                        start_user_message = (
                            "You are RESUMING a run that was interrupted. The world has been restored "
                            f"to where you left off ({prog.get('env_steps')} env steps, "
                            f"score {prog.get('score')}). Your notes so far:\n"
                            f"- hypothesis: {wm.get('running_hypothesis','')}\n"
                            f"- plan: {wm.get('running_plan','')}\n"
                            f"- facts: {wm.get('gained_knowledge', [])}\n"
                            "First read the current observation (dw_get_observation_section 'taskProgress' "
                            "and look around), then continue the task from here."
                        )
                    except Exception as e:
                        print(f"WARNING: could not load resume state from {resume_run_dir}: {e}")

                # Create recorder and token tracker for this scenario run
                recorder = StepRecorder()
                recorder.set_stream_path(run_dir / "step_history.jsonl")
                token_tracker = TokenTracker()
                litellm.callbacks = [token_tracker]
                thought_buffer: list[str] = []

                # Load additional tools from config (defaults to discovery_world only)
                additional_tools_names = cfg.get("additional_tools_lookup", ["discovery_world"])
                additional_tools_lookup = {}
                kg_store = None
                kg_encoder = None
                kg_auto_write = cfg.get("kg_auto_write", True)
                for tool_name in additional_tools_names:
                    factory = TOOLSET_REGISTRY_NEED_INIT.get(tool_name)
                    if factory is not None:
                        # NOTE here deal with the initialization of env/context-dependent tools
                        factory_kwargs = {
                            "env": dw_api,
                            "recorder": recorder,
                            "thought_buffer": thought_buffer,
                            "num_steps": num_steps,
                            "tool_filter": dw_toolset_filter,
                        }
                        if tool_name == "knowledge_graph":
                            factory_kwargs["kg_encoder"] = cfg.get("kg_encoder", "default")
                            factory_kwargs["kg_auto_write"] = kg_auto_write
                            factory_kwargs["kg_keep_existing"] = cfg.get("kg_keep_existing", False)
                        tool = factory(**factory_kwargs)
                        additional_tools_lookup[tool_name] = tool
                        if tool_name == "knowledge_graph":
                            kg_store = tool.graph_store
                            kg_encoder = getattr(tool, "_kg_encoder", None)
                        print(f"Loaded and ini tool: {tool_name}")
                        continue

                    # if the tool does not need special intialization, get it from the registary
                    tool = TOOLS_REGISTERY.get(tool_name)
                    if tool is not None:
                        additional_tools_lookup[tool_name] = tool
                        print(f"Loaded tool: {tool_name}")
                        continue
                    print(f"WARNING: Unknown toolset '{tool:name}', skipping.")

                # NOTE here you could also directly add costume tools alongside their name
                # example
                # my_costum_tool_fun = lambda ...
                # additional_tools_lookup["my_costum_tool"] = my_costum_tool_fun

                # Build runtime callbacks
                # Always pace model calls to respect provider token-per-minute
                # quotas (no-op unless LLM_TOKENS_PER_MIN / LLM_MIN_CALL_INTERVAL_SEC
                # are set in the environment). Prevents 429 RESOURCE_EXHAUSTED.
                extra_callbacks: dict = {"before_model_callback": [throttle_token_rate]}
                if trace_context:
                    trace_dir = run_dir / "context_windows"
                    trace_meta = {
                        "run_name": run_name,
                        "run_id": run_id,
                        "scenario": scenario_name,
                        "difficulty": difficulty,
                        "seed": seed,
                        "agent": cfg.get("agent", ""),
                        "architecture": cfg.get("architecture", ""),
                    }
                    extra_callbacks.setdefault("before_model_callback", []).append(
                        partial(
                            record_context_request,
                            trace_dir=trace_dir,
                            run_meta=trace_meta,
                        )
                    )
                    extra_callbacks["after_model_callback"] = [
                        partial(
                            record_context_response,
                            trace_dir=trace_dir,
                            run_meta=trace_meta,
                        )
                    ]
                    print(f"Context tracing enabled: {trace_dir}")

                after_tool = [
                    partial(update_scoring_feedback, dw_api),
                    log_tool_call,
                ]
                if kg_store is not None and kg_auto_write and kg_encoder is not None:
                    after_tool.append(partial(write_obs_to_kg, kg_store, kg_encoder))
                extra_callbacks["after_tool_callback"] = after_tool

                if "architecture" in cfg:
                    arch = load_architecture(
                        cfg["architecture"],
                        add_tools_lookup=additional_tools_lookup,
                        extra_callbacks=extra_callbacks,
                        extra_create_agent_kwargs=extra_agent_kwargs,
                    )
                    agent = arch["agent"]
                    print(f"Loaded architecture: {arch['name']}")
                else:
                    agent = load_agent(
                        cfg["agent"],
                        add_tools_lookup=additional_tools_lookup,
                        extra_callbacks=extra_callbacks,
                        extra_create_agent_kwargs=extra_agent_kwargs,
                    )
                    print(f"Loaded agent: {cfg['agent']}")

                # Resolve model name for metrics
                model_name = "?"
                # Try YAML configs first (gives a clean string)
                if "architecture" in cfg:
                    arch_path = Path("configs/architectures") / f"{cfg['architecture']}.yaml"
                    if not arch_path.exists():
                        arch_path = (
                            Path("configs/temp/architectures") / f"{cfg['architecture']}.yaml"
                        )
                    if arch_path.exists():
                        with open(arch_path) as f:
                            arch_data = yaml.safe_load(f)
                        root_agent = arch_data.get("root_agent", "")
                        agent_path = Path("configs/agents") / root_agent
                        if not agent_path.exists():
                            agent_path = Path("configs/temp/agents") / root_agent
                        if agent_path.exists():
                            with open(agent_path) as f:
                                agent_data = yaml.safe_load(f)
                            model_name = agent_data.get("model", "?")
                elif "agent" in cfg:
                    agent_path = Path("configs/agents") / f"{cfg['agent']}.yaml"
                    if not agent_path.exists():
                        agent_path = Path("configs/temp/agents") / f"{cfg['agent']}.yaml"
                    if agent_path.exists():
                        with open(agent_path) as f:
                            agent_data = yaml.safe_load(f)
                        model_name = agent_data.get("model", "?")
                # Fallback: extract model string from LiteLlm object
                if model_name == "?" and hasattr(agent, "model") and agent.model:
                    m = agent.model
                    if hasattr(m, "model") and isinstance(m.model, str):
                        model_name = m.model
                    else:
                        model_name = str(m)
                # Strip LiteLLM provider prefix (e.g. "openai/qwen3.6-35b-a3b" → "qwen3.6-35b-a3b")
                if isinstance(model_name, str) and "/" in model_name:
                    model_name = model_name.split("/", 1)[1]

                start_time = time.time()
                agent_error = None
                with _run_file_logger(run_dir / "agent.log"):
                    try:
                        agent_error = asyncio.run(
                            _run_agent_loop(
                                agent=agent,
                                dw_api=dw_api,
                                num_steps=num_steps,
                                inv_timeout=inv_timeout,
                                max_llm_calls_per_run=max_llm_calls_per_run,
                                max_llm_calls_per_inv=max_llm_calls_per_inv,
                                thought_buffer=thought_buffer,
                                compact_after_steps=compact_after_steps,
                                compact_after_tokens=compact_after_tokens,
                                token_tracker=token_tracker,
                                gemini_rpm=GEMINI_RPM_LIMITS.get(model_name, 0),
                                run_dir=run_dir,
                                start_user_message=start_user_message,
                                resume_meta={
                                    "scenario": scenario_name,
                                    "difficulty": difficulty,
                                    "seed": seed,
                                    "config_path": str(config_path),
                                },
                            )
                        )
                    except Exception as e:
                        agent_error = repr(e)
                        print(f"Agent run ended with error: {e}")
                elapsed = time.time() - start_time

                # Save step history and metrics
                recorder.save(run_dir)
                token_tracker.save(run_dir, model=model_name)
                litellm.callbacks = []  # Clear callbacks for next run

                if export_video:
                    vid_path = str(run_dir / "agent0.video.mp4")
                    dw_api.create_video_agentIdx(agentIdx=0, filenameOut=vid_path)
                    print(f"Video saved to: {vid_path}")

                scorecard = dw_api.get_task_scorecard()
                score = scorecard[0].get("scoreNormalized")
                completed = scorecard[0].get("completed", False)
                completed_successfully = scorecard[0].get("completedSuccessfully", False)

                # Load saved metrics for the result summary
                metrics_path = run_dir / "metrics.json"
                metrics_data = {}
                if metrics_path.exists():
                    with open(metrics_path) as f:
                        metrics_data = json.load(f)

                result = {
                    "scenario": scenario_name,
                    "difficulty": difficulty,
                    "seed": seed,
                    "normalizedScore": score,
                    "completed": completed,
                    "completedSuccessfully": completed_successfully,
                    "elapsedTimeSec": round(elapsed, 2),
                    "numEnvSteps": dw_api.get_step_count(),
                    "model": model_name,
                    "metrics": metrics_data,
                }
                if agent_error:
                    result["agentError"] = agent_error
                all_results.append(result)

                with open(run_dir / "scorecard.json", "w") as f:
                    json.dump(scorecard, f, indent=2)

                print(f"Score: {score:.3f}  completed: {completed}")
                _save_summary(complete=False)

    except KeyboardInterrupt:
        print("\nInterrupted — saving partial results...")
        _save_summary(complete=False)
        raise
    except Exception as e:
        print(f"\nBenchmark error: {e}")
        import traceback

        traceback.print_exc()
        _save_summary(complete=False)
        raise

    valid_scores = [
        r["normalizedScore"] for r in all_results if r.get("normalizedScore") is not None
    ]
    mean_score = sum(valid_scores) / len(valid_scores) if valid_scores else None

    _save_summary(complete=True)
    summary_path = output_dir / "summary.json"

    print(f"\n{'=' * 60}")
    print(f"BENCHMARK RESULTS: {run_name}")
    print(f"{'=' * 60}")
    print(f"{'Scenario':<22} {'Difficulty':<12} {'Seed':<6} {'Score':<10} {'Success'}")
    print("-" * 58)
    for r in all_results:
        score_str = (
            f"{r['normalizedScore']:.3f}" if r.get("normalizedScore") is not None else "ERROR"
        )
        success_str = "yes" if r.get("completedSuccessfully") else "no"
        print(
            f"{r['scenario']:<22} {r['difficulty']:<12} {r['seed']:<6} {score_str:<10} {success_str}"
        )
    print("-" * 58)
    if mean_score is not None:
        print(f"{'Mean normalized score:':<40} {mean_score:.3f}")
    print(f"\nFull results saved to: {summary_path}")

    return {
        "name": run_name,
        "config": cfg,
        "dateRun": datetime.now().isoformat(),
        "complete": True,
        "meanNormalizedScore": mean_score,
        "results": all_results,
        "git": git_info,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run DiscoveryWorld benchmark from a config file.")
    parser.add_argument("--config", help="Path to benchmark YAML config file")
    parser.add_argument(
        "--resume",
        help="Resume an interrupted run: path to a previous run dir that contains "
        "resume_state.json (e.g. outputs/benchmarks/<name>/<timestamp>/<scenario>_seed0). "
        "The scenario is reloaded, its op-log replayed to restore world state, and the "
        "agent continues. Uses the archived config unless --config is given.",
    )
    args = parser.parse_args()
    if args.resume:
        resume_dir = Path(args.resume)
        cfg_path = args.config
        if not cfg_path:
            # Prefer the archived benchmark config (run_dir or its parent timestamp dir).
            for cand in [
                resume_dir / "configs" / "benchmark.yaml",
                resume_dir.parent / "configs" / "benchmark.yaml",
            ]:
                if cand.exists():
                    cfg_path = str(cand)
                    break
        if not cfg_path:
            parser.error(f"--resume given but no archived config found under {resume_dir}; pass --config too.")
        # The dashboard builds throwaway agent/architecture configs under
        # configs/temp and wipes them on startup, so a resume after a restart
        # would fail to find them. Restore the archived copies (saved alongside
        # benchmark.yaml by _archive_configs) into configs/temp on demand.
        try:
            _archive = Path(cfg_path).parent
            with open(cfg_path) as _f:
                _rcfg = yaml.safe_load(_f) or {}

            def _ensure(name, committed_dir, temp_dir, archived_file):
                stem = name[:-5] if name.endswith(".yaml") else name
                if (Path(committed_dir) / f"{stem}.yaml").exists() or (
                    Path(temp_dir) / f"{stem}.yaml"
                ).exists():
                    return
                src = _archive / archived_file
                if src.exists():
                    dst = Path(temp_dir) / f"{stem}.yaml"
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    print(f"Restored {archived_file} -> {dst}")

            if "architecture" in _rcfg:
                _ensure(_rcfg["architecture"], "configs/architectures",
                        "configs/temp/architectures", "architecture.yaml")
                arch_f = Path("configs/architectures") / f"{_rcfg['architecture']}.yaml"
                if not arch_f.exists():
                    arch_f = Path("configs/temp/architectures") / f"{_rcfg['architecture']}.yaml"
                if arch_f.exists():
                    with open(arch_f) as _af:
                        _root = (yaml.safe_load(_af) or {}).get("root_agent", "")
                    if _root:
                        _ensure(_root, "configs/agents", "configs/temp/agents", "agent.yaml")
            if "agent" in _rcfg:
                _ensure(_rcfg["agent"], "configs/agents", "configs/temp/agents", "agent.yaml")
        except Exception as _re:
            print(f"WARNING: could not restore archived configs for resume: {_re}")
        run_benchmark(cfg_path, resume_run_dir=str(resume_dir))
    elif args.config:
        run_benchmark(args.config)
    else:
        parser.error("provide --config (new run) or --resume <run_dir> (continue a run).")
