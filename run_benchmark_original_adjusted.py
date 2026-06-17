#!/usr/bin/env python3
"""Config-driven benchmark runner for DiscoveryWorld.

Usage:
    python run_benchmark.py --config benchmark_config.yaml
"""

import argparse
import asyncio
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

import litellm
import yaml
from dotenv import load_dotenv
from google.adk.apps.app import App, ResumabilityConfig
from google.adk.memory import InMemoryMemoryService
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService

from functools import partial

from saged.agents.core import run_agent, setup_logging, AgentRunnerError, compact_conversation
from saged.agents.core.callbacks import update_scoring_feedback, write_obs_to_kg, log_tool_call
from saged.agents.core.loader import load_agent, load_architecture
from saged.agents.core.tools import TOOLSET_REGISTRY_NEED_INIT, TOOLS_REGISTERY
from saged.benchmarks.discovery_world import DWEnvAPI, GateConfig, StepRecorder, TokenTracker

PROJECT_ROOT = Path(__file__).parent.resolve()

load_dotenv()
setup_logging()

litellm.suppress_debug_info = True
warnings.filterwarnings("ignore", category=UserWarning, module="pydantic")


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
    max_llm_calls_per_inv: int,
    thought_buffer: list[str],
    compact_after_steps: int | None = None,
    compact_after_tokens: int | None = None,
    token_tracker=None,
) -> str | None:
    """Run the agent in a multi-invocation loop until the task is done or limits are hit.

    Each invocation is capped at ``max_llm_calls_per_inv`` LLM calls. If the
    call limit is hit mid-task the invocation is resumed (same invocation ID);
    otherwise a fresh invocation is started with a "keep going" prompt.

    Args:
        compact_after_steps: If set, compact after this many env steps.
        compact_after_tokens: If set, compact after this many tokens
            (prompt + completion) since the last compaction.
        token_tracker: TokenTracker instance to check token thresholds.

    Returns the error string if something went wrong, or None on clean exit.
    """
    runner = Runner(
        app=App(
            name="discovery_world_agents",
            root_agent=agent,
            resumability_config=ResumabilityConfig(is_resumable=True),
        ),
        session_service=InMemorySessionService(),
        memory_service=InMemoryMemoryService(),
    )
    session = await runner.session_service.create_session(
        app_name="discovery_world_agents",
        user_id="benchmark_user",
    )

    user_message = "The task has started. Use your tools to complete it."
    inv_interrupted = False
    last_inv_id = None
    max_invocations = max(1, (num_steps * 6) // max_llm_calls_per_inv)
    last_compact_step = 0

    for inv_num in range(1, max_invocations + 1):
        logger = logging.getLogger(__name__)
        logger.info(
            "Starting invocation %d/%d (max_llm_calls=%d)",
            inv_num,
            max_invocations,
            max_llm_calls_per_inv,
        )
        try:
            _, inv_interrupted, last_inv_id = await run_agent(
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

        step_count = dw_api.get_step_count()
        scorecard = dw_api.get_task_scorecard()
        is_completed = scorecard[0].get("completedSuccessfully", False)

        logger.info(
            "Invocation %d done — env_steps=%d/%d task_complete=%s interrupted=%s",
            inv_num,
            step_count,
            num_steps,
            is_completed,
            inv_interrupted,
        )

        if is_completed or step_count >= num_steps:
            break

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
                if compact_reason == "":
                    compact_reason = f"token threshold ({compact_after_tokens})"
                else:
                    compact_reason += f" and token threshold ({compact_after_tokens})"

        if should_compact:
            logger.info(
                "Compacting conversation at step %d (reason: %s)",
                step_count,
                compact_reason,
            )
            try:
                session, summary_text = await compact_conversation(agent, runner, session)
                last_compact_step = step_count
                if token_tracker is not None:
                    token_tracker.set_checkpoint()
                last_inv_id = None
                inv_interrupted = False
                # set the summary text as the user message for the next invocation
                user_message = summary_text
                logger.info("Compaction done — summary length: %d chars", len(summary_text))
            except Exception as e:
                logger.warning("Conversation compaction failed: %s", e)

        # Fresh invocation without a compact summary - remind the agent the task is still ongoing.
        if not inv_interrupted and not should_compact:
            user_message = (
                "Continue working on the task. It has not been completed yet. Keep going!"
            )

    return None


def run_benchmark(config_path: str) -> dict:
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

    num_steps = cfg.get("num_steps", 50)
    export_video = cfg.get("export_video", False)
    llm_timeout = cfg.get("llm_timeout_sec", 600)
    inv_timeout = cfg.get("invocation_timeout_sec", 600)
    max_llm_calls_per_inv = cfg.get("max_llm_calls_per_invocation", 10)
    compact_after_steps = cfg.get("compact_after_steps")
    compact_after_tokens = cfg.get("compact_after_tokens")
    scenarios = cfg.get("scenarios", [])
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

            for seed in seeds:
                run_id = f"{scenario_name}_seed{seed}"
                run_dir = output_dir / run_id
                run_dir.mkdir(parents=True, exist_ok=True)

                print(f"\n{'=' * 60}")
                print(f"Scenario: {scenario_name}  difficulty: {difficulty}  seed: {seed}")
                print(f"{'=' * 60}")

                thread_id += 1
                dw_api = DWEnvAPI(gate_config, threadID=thread_id)
                dw_api._api.FRAME_DIR = str(run_dir / "frames")
                success = dw_api.load_scenario(
                    scenario_name, difficulty, seed=seed, num_user_agents=1
                )
                if not success:
                    print(f"ERROR: Failed to load scenario '{scenario_name}'.")
                    all_results.append(
                        {
                            "scenario": scenario_name,
                            "difficulty": difficulty,
                            "seed": seed,
                            "error": "Failed to load scenario",
                        }
                    )
                    continue

                # Create recorder and token tracker for this scenario run
                recorder = StepRecorder()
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
                        }
                        if tool_name == "knowledge_graph":
                            factory_kwargs["kg_encoder"] = cfg.get("kg_encoder", "default")
                            factory_kwargs["kg_auto_write"] = kg_auto_write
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
                extra_callbacks: dict = {}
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
                    )
                    agent = arch["agent"]
                    print(f"Loaded architecture: {arch['name']}")
                else:
                    agent = load_agent(
                        cfg["agent"],
                        add_tools_lookup=additional_tools_lookup,
                        extra_callbacks=extra_callbacks,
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
                                max_llm_calls_per_inv=max_llm_calls_per_inv,
                                thought_buffer=thought_buffer,
                                compact_after_steps=compact_after_steps,
                                compact_after_tokens=compact_after_tokens,
                                token_tracker=token_tracker,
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
    parser.add_argument("--config", required=True, help="Path to benchmark YAML config file")
    args = parser.parse_args()
    run_benchmark(args.config)
