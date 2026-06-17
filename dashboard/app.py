"""DiscoveryWorld Benchmark Dashboard.

Web UI for running benchmarks, comparing results, and browsing execution reports.
Reads benchmark output from the config-driven runner (run_benchmark.py).

Usage:
    python dashboard/app.py

Open http://localhost:8050 in your browser.
"""

import csv
import json
import math
import os
import shlex
import shutil

from dotenv import load_dotenv

load_dotenv()
import signal
import subprocess
import sys
import threading
import urllib.request
from datetime import datetime
from pathlib import Path

from flask import Flask, render_template, request, jsonify, send_from_directory
import markdown2
import yaml

# ── Paths ──────────────────────────────────────────────────────────

DASHBOARD_DIR = Path(__file__).parent.resolve()
PROJECT_ROOT = DASHBOARD_DIR.parent

OUTPUT_DIR = PROJECT_ROOT / "outputs" / "benchmarks"
REPORTS_DIR = PROJECT_ROOT / "outputs" / "reports"
CONFIGS_DIR = PROJECT_ROOT / "configs"
BENCHMARK_SCRIPT = PROJECT_ROOT / "run_benchmark.py"
SCRIPT_ROOTS = [
    PROJECT_ROOT / "experiments" / "dw_test" / "dw_tools_agent",
]
EXCLUDED_SCRIPT_NAMES = {
    "ReportEvaluatorAgent.py",
}
SCRIPT_DISPLAY_NAMES = {
    "HypothesizerAgent_current.py": "Hypothesizer Agent (extended)",
    "HypothesizerAgent_with_cheatsheet.py": "Hypothesizer Agent (with cheatsheet)",
    "HypothesizerAgent_no_cheatsheet.py": "Hypothesizer Agent (no cheatsheet)",
}
DEFAULT_SIMPLE_SCRIPT_MAX_COST_DOLLARS = 5.0

REPORTS_DIR.mkdir(parents=True, exist_ok=True)

# ── Flask app ──────────────────────────────────────────────────────

app = Flask(__name__, template_folder=str(DASHBOARD_DIR / "templates"))

_bg_process = None
_bg_output = []
_bg_total_lines = 0
_bg_run_info = {}
_bg_paused = False  # whether the running benchmark is currently SIGSTOP-paused

# Cached model list (populated on first request)
_cached_models = None

# Static Gemini model list
_GEMINI_MODELS = [
    {"id": "gemini-3-flash",        "provider": "gemini", "label": "Gemini 3 Flash"},
    {"id": "gemini-2.5-flash",      "provider": "gemini", "label": "Gemini 2.5 Flash"},
    {"id": "gemini-3.1-flash-lite", "provider": "gemini", "label": "Gemini 3.1 Flash Lite"},
    {"id": "gemma-4-26b-a4b-it", "provider": "gemini", "label": "Gemma 4 26B"},
    {"id": "gemma-4-31b-it", "provider": "gemini", "label": "Gemma 4 31B"}
]

# Fallback KISSKI model list (used when API is unreachable)
_KISSKI_FALLBACK_MODELS = [
    "apertus-70b-instruct-2509",
    "deepseek-r1-distill-llama-70b",
    "devstral-2-123b-instruct-2512",
    "gemma-3-27b-instruct",
    "gemma-4-31b-instruct",
    "glm-4.7",
    "internvl-3.5-30b-a3b",
    "medgemma-27b-instruct",
    "llama-3.1-8b-instruct",
    "llama-3.3-70b-instruct",
    "mistral-large-3-675b-instruct-2512",
    "openai-gpt-oss-120b",
    "qwen3-30b-a3b-instruct-2507",
    "qwen3-coder-30b-a3b-instruct",
    "qwen3-omni-30b-a3b-instruct",
    "qwen3.5-122b-a10b",
    "qwen3.5-27b",
    "qwen3.5-35b-a3b",
    "qwen3.5-397b-a17b",
    "qwen3.6-35b-a3b",
    "teuken-7b-instruct-research",
]

# ── Supabase (optional: falls back to CSV / local files) ───────────

_supabase_client = None


def _init_supabase():
    """Initialize Supabase client if SUPABASE_URL and SUPABASE_KEY are set."""
    global _supabase_client
    if _supabase_client is not None:
        return
    url = os.environ.get("SUPABASE_URL", "")
    key = os.environ.get("SUPABASE_KEY", "")
    if not url or not key:
        return
    try:
        from supabase import create_client

        _supabase_client = create_client(url, key)
        print(f"[Supabase] Connected to {url}")
        try:
            _supabase_client.storage.create_bucket("frames", options={"public": True})
            print("[Supabase] Storage bucket 'frames' ready")
        except Exception:
            pass  # Already exists
    except Exception as e:
        print(f"[Supabase] Failed to connect: {e}")


_init_supabase()


def _cleanup_stale_temp_files():
    """Remove leftover temp config files from previous crashed runs."""
    patterns = [
        PROJECT_ROOT / "_temp_benchmark_*.yaml",
        CONFIGS_DIR / "temp" / "agents" / "*.yaml",
        CONFIGS_DIR / "temp" / "architectures" / "*.yaml",
        # Legacy cleanup: old _temp files in main dirs
        CONFIGS_DIR / "agents" / "_temp_*.yaml",
        CONFIGS_DIR / "architectures" / "_temp_*.yaml",
    ]
    for pattern in patterns:
        for path in pattern.parent.glob(pattern.name):
            try:
                path.unlink()
            except Exception:
                pass


_cleanup_stale_temp_files()


def _fetch_available_models():
    """Fetch available models: static Gemini list + KISSKI API (with fallback)."""
    global _cached_models
    if _cached_models is not None:
        return _cached_models

    models = list(_GEMINI_MODELS)

    # Try KISSKI API
    kisski_key = os.environ.get("KISSKI_API_KEY", "")
    if not kisski_key:
        env_path = PROJECT_ROOT / ".env"
        if env_path.exists():
            with open(env_path) as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("KISSKI_API_KEY="):
                        kisski_key = line.split("=", 1)[1].strip().strip('"').strip("'")
                        break

    kisski_models = []
    if kisski_key:
        try:
            req = urllib.request.Request(
                "https://chat-ai.academiccloud.de/v1/models",
                headers={"Authorization": f"Bearer {kisski_key}"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                for m in data.get("data", []):
                    model_id = m.get("id", "")
                    if model_id:
                        kisski_models.append({"id": model_id, "provider": "kisski"})
        except Exception as e:
            print(f"[Dashboard] Failed to fetch KISSKI models: {e}")

    if not kisski_models:
        kisski_models = [{"id": m, "provider": "kisski"} for m in _KISSKI_FALLBACK_MODELS]

    models.extend(kisski_models)
    # Only cache if we got a non-empty result
    if models:
        _cached_models = models
    return models


# ── Helpers ────────────────────────────────────────────────────────


def safe_num(v, default=0):
    try:
        if isinstance(v, float) and (math.isinf(v) or math.isnan(v)):
            return default
        return v
    except Exception:
        return default


def _find_summary_json_files():
    """Find all summary.json files under outputs/benchmarks/."""
    if not OUTPUT_DIR.exists():
        return []
    return sorted(OUTPUT_DIR.rglob("summary.json"), key=lambda p: p.stat().st_mtime)


def _load_run(summary_path: Path):
    """Load a single benchmark run from its summary.json."""
    try:
        with open(summary_path) as f:
            data = json.load(f)
    except Exception:
        return None

    run_dir = summary_path.parent
    timestamp = run_dir.name
    run_name = run_dir.parent.name

    config = data.get("config", {})
    model = "?"
    if "architecture" in config:
        arch_path = CONFIGS_DIR / "architectures" / f"{config['architecture']}.yaml"
        if arch_path.exists():
            try:
                import yaml

                with open(arch_path) as f:
                    arch = yaml.safe_load(f)
                root_agent = arch.get("root_agent", "")
                agent_path = CONFIGS_DIR / "agents" / root_agent
                if agent_path.exists():
                    with open(agent_path) as f:
                        agent_cfg = yaml.safe_load(f)
                    model = agent_cfg.get("model", "?")
            except Exception:
                pass
    elif "agent" in config:
        agent_path = CONFIGS_DIR / "agents" / f"{config['agent']}.yaml"
        if agent_path.exists():
            try:
                import yaml

                with open(agent_path) as f:
                    agent_cfg = yaml.safe_load(f)
                model = agent_cfg.get("model", "?")
            except Exception:
                pass

    return {
        "run_name": run_name,
        "timestamp": timestamp,
        "date_run": data.get("dateRun", ""),
        "model": model,
        "config": config,
        "mean_score": data.get("meanNormalizedScore"),
        "results": data.get("results", []),
        "run_dir": str(run_dir),
        "git": data.get("git", {}),
    }


def discover_runs():
    """Discover all benchmark runs."""
    runs = []
    for path in _find_summary_json_files():
        run = _load_run(path)
        if run:
            runs.append(run)
    runs.sort(key=lambda r: r.get("date_run", ""), reverse=True)
    return runs


def _analytics_csv_path():
    return REPORTS_DIR / "analytics.csv"


def _scenario_run_dir(run_dir: str, result: dict) -> Path:
    """Get the per-scenario run directory."""
    rdir = Path(run_dir)
    scenario = result.get("scenario", "unknown")
    seed = result.get("seed", 0)
    candidate = rdir / f"{scenario}_seed{seed}"
    if candidate.exists():
        return candidate
    candidate2 = rdir / scenario
    if candidate2.exists():
        return candidate2
    for subdir in rdir.iterdir():
        if subdir.is_dir() and subdir.name.startswith(scenario):
            return subdir
    return candidate


def _read_metrics(scenario_dir: Path) -> dict:
    """Read metrics.json from a scenario run directory."""
    path = scenario_dir / "metrics.json"
    if not path.exists():
        return {}
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return {}


def _read_step_history(scenario_dir: Path) -> list:
    """Read step_history.json from a scenario run directory."""
    path = scenario_dir / "step_history.json"
    if not path.exists():
        return []
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return []


def _get_scorecard(scenario_dir: Path):
    """Read scorecard.json from a scenario run directory."""
    scorecard_path = scenario_dir / "scorecard.json"
    if not scorecard_path.exists():
        return None
    try:
        with open(scorecard_path) as f:
            return json.load(f)
    except Exception:
        return None


def _get_frames(scenario_dir: Path):
    """Get list of frame files in the scenario directory."""
    frames_dir = scenario_dir / "frames"
    if not frames_dir.exists():
        return []
    return sorted(frames_dir.glob("ui_agent_0_frame_*.png"))


def _sync_to_supabase(rows: list[dict]) -> None:
    """Sync analytics rows to Supabase."""
    if not _supabase_client or not rows:
        return
    try:
        db_rows = []
        for row in rows:
            git = row.get("git", {})
            db_rows.append(
                {
                    "run_name": row["run_name"],
                    "timestamp": row["timestamp"],
                    "scenario": row["scenario"],
                    "difficulty": row["difficulty"],
                    "seed": row["seed"],
                    "model": row["model"],
                    "score": row["score"],
                    "completed": row["completed"],
                    "steps": row["steps"],
                    "time_sec": row["time_sec"],
                    "prompt_tokens": row.get("prompt_tokens", 0),
                    "completion_tokens": row.get("completion_tokens", 0),
                    "total_tokens": row["total_tokens"],
                    "cached_tokens": row.get("cached_tokens", 0),
                    "total_cost": row["total_cost"],
                    "note": row.get("note", ""),
                    "gating": row.get("gating", False),
                    "compact_steps": row.get("compact_steps", ""),
                    "compact_tokens": row.get("compact_tokens", ""),
                    "git_branch": git.get("branch", ""),
                    "git_commit": git.get("commit", ""),
                    "git_dirty": git.get("dirty", False),
                    "date": row["date"],
                    "report_path": row.get("report_path", ""),
                    "steps_data": json.dumps(row.get("steps_data", {}))
                    if row.get("steps_data")
                    else None,
                    "agent": row.get("agent", ""),
                    "architecture": row.get("architecture", ""),
                }
            )
        _supabase_client.table("analytics").upsert(
            db_rows, on_conflict="run_name,timestamp,scenario,seed"
        ).execute()
        print(f"[Supabase] Upserted {len(db_rows)} rows")
    except Exception as e:
        print(f"[Supabase] Write error: {e}")


def _build_analytics_row(run: dict, result: dict) -> dict:
    """Build a single analytics row (UI/CSV shape) from a run + scenario result."""
    run_config = run.get("config", {})
    scenario_dir = _scenario_run_dir(run["run_dir"], result)
    metrics = _read_metrics(scenario_dir)

    # Report path
    report_path = None
    report_md_path = scenario_dir / "report.md"
    if report_md_path.exists():
        try:
            report_path = str(report_md_path.relative_to(OUTPUT_DIR))
        except ValueError:
            report_path = f"{scenario_dir.name}/report.md"

    return {
        "run_name": run["run_name"],
        "date": run["date_run"],
        "timestamp": run["timestamp"],
        "scenario": result.get("scenario", ""),
        "difficulty": result.get("difficulty", ""),
        "seed": result.get("seed", 0),
        "model": result.get("model") or run["model"],
        "score": result.get("normalizedScore"),
        "completed": result.get("completedSuccessfully", False),
        "steps": result.get("numEnvSteps", 0),
        "time_sec": result.get("elapsedTimeSec", 0),
        "error": result.get("agentError", ""),
        "prompt_tokens": metrics.get("total_prompt_tokens", 0),
        "completion_tokens": metrics.get("total_completion_tokens", 0),
        "total_tokens": metrics.get("total_tokens", 0),
        "cached_tokens": metrics.get("cached_prompt_tokens", 0),
        "total_cost": metrics.get("total_cost", 0),
        "note": run_config.get("note", ""),
        "gating": bool(run_config.get("gate_config")),
        "compact_steps": run_config.get("compact_after_steps") or "",
        "compact_tokens": run_config.get("compact_after_tokens") or "",
        "git": run.get("git", {}),
        "run_dir": run["run_dir"],
        "agent": run_config.get("agent", ""),
        "architecture": run_config.get("architecture", ""),
        "report_path": report_path,
        "steps_data": None,
    }


def read_analytics_data():
    """Read analytics data: always local runs, merged with explicitly-shared runs
    from Supabase (if configured).

    Local runs are no longer auto-synced to Supabase — sharing happens only on
    demand via the "Upload report" button. Rows from Supabase (uploaded by this
    or other machines) are merged in so shared reports stay visible everywhere.
    """
    csv_path = _analytics_csv_path()

    # Discover all local runs.
    runs = discover_runs()
    rows = []
    for run in runs:
        for result in run.get("results", []):
            rows.append(_build_analytics_row(run, result))

    rows.sort(key=lambda r: r.get("date", ""), reverse=True)

    if rows:
        fieldnames = [
            "run_name",
            "date",
            "timestamp",
            "scenario",
            "difficulty",
            "seed",
            "model",
            "score",
            "completed",
            "steps",
            "time_sec",
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "cached_tokens",
            "total_cost",
            "note",
            "gating",
            "compact_steps",
            "compact_tokens",
            "error",
            "report_path",
            "agent",
            "architecture",
        ]
        with open(csv_path, "w", newline="", encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                writer.writerow({k: row.get(k, "") for k in fieldnames})

    # Merge in explicitly-shared runs from Supabase (uploaded via the
    # "Upload report" button, possibly from other machines). Local rows win on
    # conflict; shared-only rows are appended so they stay visible everywhere.
    if _supabase_client:
        try:
            result = (
                _supabase_client.table("analytics").select("*").order("date", desc=True).execute()
            )
            local_keys = {
                (r.get("run_name"), r.get("timestamp"), r.get("scenario"), r.get("seed"))
                for r in rows
            }
            for r in result.data:
                key = (
                    r.get("run_name", ""),
                    r.get("timestamp", ""),
                    r.get("scenario", ""),
                    r.get("seed", 0),
                )
                if key in local_keys:
                    continue
                rows.append(
                    {
                        "run_name": r.get("run_name", ""),
                        "date": r.get("date", ""),
                        "timestamp": r.get("timestamp", ""),
                        "scenario": r.get("scenario", ""),
                        "difficulty": r.get("difficulty", ""),
                        "seed": r.get("seed", 0),
                        "model": r.get("model", ""),
                        "score": r.get("score"),
                        "completed": r.get("completed", False),
                        "steps": r.get("steps", 0),
                        "time_sec": r.get("time_sec", 0),
                        "total_tokens": r.get("total_tokens", 0),
                        "total_cost": r.get("total_cost", 0),
                        "git": {
                            "branch": r.get("git_branch", ""),
                            "commit": r.get("git_commit", ""),
                            "dirty": r.get("git_dirty", False),
                        },
                        "report_path": r.get("report_path", ""),
                        "steps_data": r.get("steps_data", {}),
                        "agent": r.get("agent", ""),
                        "architecture": r.get("architecture", ""),
                        "shared": True,
                    }
                )
            rows.sort(key=lambda r: r.get("date", ""), reverse=True)
        except Exception as e:
            print(f"[Supabase] Read error: {e}")

    return rows


# ── Tutorial step analysis ─────────────────────────────────────────

# STEP_FIELDS = [
#     "Read Welcome", "Open the door", "Go to NPC", "Talk to NPC",
#     "Remember his task", "Go to kitchen", "Open Fridge", "Take stuff",
#     "go to oven", "cook", "go to NPC", "give cooked stuff to NPC",
#     "Read the code", "Take a key", "Go to the door",
# ]


# def analyze_tutorial_steps(step_history: list) -> dict:
#     """Analyze step history to determine completion of the 15 tutorial steps."""
#     steps = {k: False for k in STEP_FIELDS}
#     fridge_opened = False
#     stuff_taken = False
#     cooked = False

#     for item in step_history:
#         action = item.get("action", "")
#         arg1 = str(item.get("arg1", "")).lower()
#         arg2 = str(item.get("arg2", "")).lower()
#         explanation = str(item.get("explanation", "")).lower()
#         feedback = item.get("feedback", {})
#         fb_msg = str(feedback.get("message", "")).lower() if isinstance(feedback, dict) else ""
#         obs = str(item.get("observation", {})).lower()

#         # 1. Read Welcome
#         if action == "READ" and "welcome" in arg1:
#             steps["Read Welcome"] = True

#         # 2. Open the door
#         if action in ["OPEN", "OPEN_CONTAINER", "OPEN_OBJECT"] and "door" in arg1:
#             steps["Open the door"] = True

#         # 3. Go to NPC
#         if action == "TELEPORT_TO_LOCATION" and "near elder" in arg1:
#             steps["Go to NPC"] = True
#         elif action == "TELEPORT_TO_OBJECT" and "elder" in explanation:
#             steps["Go to NPC"] = True

#         # 4. Talk to NPC
#         if action == "TALK" and "elder" in explanation:
#             steps["Talk to NPC"] = True

#         # 5. Remember his task
#         if "elder" in explanation and any(w in explanation for w in ["request", "meal", "hungry", "feed"]):
#             steps["Remember his task"] = True

#         # 6. Go to kitchen
#         if action == "TELEPORT_TO_OBJECT" and any(w in arg1 for w in ["fridge", "kitchen", "oven", "stove"]):
#             steps["Go to kitchen"] = True

#         # 7. Open Fridge
#         if action == "OPEN" and "fridge" in arg1:
#             steps["Open Fridge"] = True
#             fridge_opened = True

#         # 8. Take stuff
#         if fridge_opened and action == "PICKUP" and any(w in arg1 for w in ["pot", "mushroom", "meal"]):
#             steps["Take stuff"] = True
#             stuff_taken = True

#         # 9. go to oven
#         if action == "TELEPORT_TO_OBJECT" and any(w in arg1 for w in ["oven", "stove"]):
#             steps["go to oven"] = True

#         # 10. cook
#         if action in ["PUT", "ACTIVATE"] and any(w in arg1 for w in ["stove", "oven"]) and stuff_taken:
#             steps["cook"] = True
#             cooked = True
#         if "cooked" in fb_msg or "hot" in fb_msg:
#             steps["cook"] = True
#             cooked = True

#         # 11. go to NPC (again)
#         if cooked and action == "TELEPORT_TO_OBJECT" and "elder" in arg1:
#             steps["go to NPC"] = True

#         # 12. give cooked stuff to NPC
#         if cooked and action == "PUT" and "elder" in arg1:
#             steps["give cooked stuff to NPC"] = True

#         # 13. Read the code
#         if "3941" in obs or "3941" in fb_msg:
#             steps["Read the code"] = True

#         # 14. Take a key
#         if action == "PICKUP" and "key" in arg1:
#             steps["Take a key"] = True

#         # 15. Go to the door
#         if steps["Take a key"] and action in ["OPEN", "OPEN_CONTAINER"] and "door" in arg1:
#             steps["Go to the door"] = True
#         if "unlocked" in fb_msg and "door" in fb_msg:
#             steps["Go to the door"] = True

#     return steps


# ── Report generation ──────────────────────────────────────────────


def generate_report(run_dir: str, result: dict) -> str | None:
    """Generate a markdown report for a single scenario result.

    Returns the relative report path from OUTPUT_DIR, or None if generation failed.
    """
    scenario_dir = _scenario_run_dir(run_dir, result)
    scorecard_data = _get_scorecard(scenario_dir)
    step_history = _read_step_history(scenario_dir)
    metrics = _read_metrics(scenario_dir)
    frames = _get_frames(scenario_dir)

    if not scorecard_data and not step_history:
        return None

    scorecard = scorecard_data[0] if isinstance(scorecard_data, list) else scorecard_data
    task_name = (
        scorecard.get("taskName", result.get("scenario", "Unknown"))
        if scorecard
        else result.get("scenario", "Unknown")
    )
    score_norm = scorecard.get("scoreNormalized", 0) if scorecard else 0
    score = scorecard.get("score", 0) if scorecard else 0
    max_score = scorecard.get("maxScore", 0) if scorecard else 0
    model = result.get("model", "?")
    date_str = result.get("date", datetime.now().isoformat())
    steps = result.get("numEnvSteps", len(step_history))
    completed = result.get("completedSuccessfully", False)
    elapsed = result.get("elapsedTimeSec", 0)

    run_name = result.get("run_name", "unknown")
    timestamp = result.get("timestamp", "")
    scenario = result.get("scenario", "unknown")
    seed = result.get("seed", 0)

    report_path = scenario_dir / "report.md"
    try:
        report_api_path = str(report_path.relative_to(OUTPUT_DIR))
    except ValueError:
        report_api_path = f"{scenario_dir.name}/report.md"

    if report_path.exists():
        return report_api_path

    frames_dir = scenario_dir / "frames"

    # Build markdown
    md = f"# DiscoveryWorld Benchmark Report\n\n"
    md += f"## Run Information\n\n"
    md += f"| Field | Value |\n"
    md += f"|-------|-------|\n"
    md += f"| Run | {run_name} |\n"
    md += f"| Scenario | {task_name} |\n"
    md += f"| Difficulty | {result.get('difficulty', '?')} |\n"
    md += f"| Seed | {seed} |\n"
    md += f"| Model | {model} |\n"
    cfg = result.get("config", {})
    if cfg.get("architecture"):
        md += f"| Architecture | {cfg['architecture']} |\n"
    if cfg.get("agent"):
        md += f"| Agent | {cfg['agent']} |\n"
    md += f"| Score | {score}/{max_score} ({score_norm * 100:.1f}%) |\n"
    md += f"| Completed | {'Yes' if completed else 'No'} |\n"
    md += f"| Steps | {steps} |\n"
    md += f"| Time | {elapsed:.1f}s |\n"
    md += f"| Date | {date_str} |\n"

    git = result.get("git", {})
    if git:
        branch = git.get("branch", "?")
        commit = git.get("commit", "?")
        dirty = "*" if git.get("dirty") else ""
        md += f"| Git | `{branch}` @ `{commit}{dirty}` |\n"

    md += "\n"

    # Cost metrics
    if metrics:
        md += f"## Cost Metrics\n\n"
        md += f"| Metric | Value |\n"
        md += f"|--------|-------|\n"
        md += f"| Model | {metrics.get('model', '?')} |\n"
        md += f"| Total Tokens Sent | {metrics.get('total_prompt_tokens', 0):,} |\n"
        md += f"| Total Tokens Received | {metrics.get('total_completion_tokens', 0):,} |\n"
        cached = metrics.get("cached_prompt_tokens", 0)
        if cached:
            md += f"| Cached Tokens | {cached:,} |\n"
        md += f"| Total Tokens | {metrics.get('total_tokens', 0):,} |\n"
        md += f"| Total Cost | ${safe_num(metrics.get('total_cost', 0)):.4f} |\n"
        md += f"| Cost per Step | ${safe_num(metrics.get('cost_per_step', 0)):.4f} |\n"
        md += f"| LLM Calls | {metrics.get('total_steps', 0)} |\n\n"

    # # Tutorial steps (only for Tutorial scenario)
    # if step_history and task_name == "Tutorial":
    #     tutorial_steps = analyze_tutorial_steps(step_history)
    #     if any(tutorial_steps.values()):
    #         md += f"## Tutorial Steps (15-Step Logic)\n\n"
    #         md += f"| Step | Completed | Description |\n"
    #         md += f"|------|-----------|-------------|\n"
    #         for i, (k, v) in enumerate(tutorial_steps.items(), 1):
    #             check = "Yes" if v else "No"
    #             md += f"| {i} | {check} | {k} |\n"
    #         md += "\n"

    # Scorecard subtasks
    if scorecard and scorecard.get("scoreCard"):
        md += f"## Scorecard\n\n"
        md += f"| Subtask | Completed | Description |\n"
        md += f"|---------|-----------|-------------|\n"
        for s in scorecard["scoreCard"]:
            check = "Yes" if s.get("completed") else "No"
            name = s.get("name", "?")
            desc = s.get("description", "")
            md += f"| {name} | {check} | {desc} |\n"
        md += "\n"

    # Critical hypotheses
    crit = scorecard.get("criticalHypotheses", []) if scorecard else []
    if crit:
        md += f"## Critical Hypotheses\n\n"
        for h in crit:
            md += f"- {h}\n"
        md += "\n"

    # Agent error
    error = result.get("agentError", "")
    if error:
        md += f"## Agent Error\n\n```\n{error}\n```\n\n"

    # Step-by-step action history
    if step_history:
        md += f"## Action History\n\n"
        for item in step_history:
            step_num = item.get("step_num", 0)
            action = item.get("action", "")
            arg1 = item.get("arg1")
            arg2 = item.get("arg2")
            explanation = item.get("explanation", "")
            feedback = item.get("feedback", {})
            if isinstance(feedback, dict):
                fb_parts = [feedback.get("feedbackMessage") or feedback.get("message")]
                fb_parts.extend(feedback.get("errors", []))
                fb_msg = " | ".join(p for p in fb_parts if p)
            else:
                fb_msg = str(feedback)
            obs = item.get("observation", {})

            md += f"### Step {step_num}: {action}\n\n"

            # Screenshot
            frame_file = f"ui_agent_0_frame_{step_num}.png"
            best_frame = None
            for fn in range(step_num, -1, -1):
                temp_file = f"ui_agent_0_frame_{fn}.png"
                if (frames_dir / temp_file).exists():
                    best_frame = temp_file
                    break
            if best_frame:
                md += f"**Screenshot**:\n\n![Step {step_num}](frames/{best_frame})\n\n"

            # Action JSON
            action_display = {"action": action}
            if arg1 is not None:
                action_display["arg1"] = arg1
            if arg2 is not None:
                action_display["arg2"] = arg2
            md += f"**Action**:\n```json\n{json.dumps(action_display, indent=2)}\n```\n\n"

            # Model-provided explanation/rationale. This is not hidden chain-of-thought.
            if explanation:
                md += (
                    "**LLM Action Explanation**:\n"
                    f"> {explanation[:2000].replace(chr(10), ' ')}\n\n"
                )

            raw_call = {"action": action}
            if arg1 is not None:
                raw_call["arg1"] = arg1
            if arg2 is not None:
                raw_call["arg2"] = arg2
            if explanation:
                raw_call["explanation"] = explanation
            raw_payload = {
                "function_call": {
                    "name": "dw_perform_action_and_observe",
                    "args": raw_call,
                },
                "feedback": feedback,
            }
            md += (
                "**Raw Model Call + Feedback**:\n"
                f"```json\n{json.dumps(raw_payload, indent=2)[:5000]}\n```\n\n"
            )

            # Feedback/Result
            if fb_msg:
                md += f"**Result**: {fb_msg}\n\n"

            # Observation snippet
            include_obs = result.get("config", {}).get("include_observation_json", False)
            obs_ui = obs.get("ui", {}) if isinstance(obs, dict) else {}
            if obs_ui and include_obs:
                world_steps = obs_ui.get("world_steps", step_num)
                md += f"**Observation** (world step {world_steps}):\n```json\n{json.dumps(obs_ui, indent=2)[:10000]}\n```\n\n"

            md += "---\n\n"

    # Screenshots summary (if no step history)
    if not step_history and frames:
        md += f"## Screenshots\n\n"
        for frame in sorted(frames):
            md += f"### Frame: {frame.name}\n\n"
            md += f"![{frame.name}](frames/{frame.name})\n\n"

    with open(report_path, "w") as f:
        f.write(md)

    # NOTE: reports are no longer auto-uploaded to Supabase. Sharing happens only
    # on demand via the "Upload report" button (see api_upload_report).
    return report_api_path


def _upload_report_md(scenario_dir: Path, report_api_path: str, run_name: str,
                      timestamp: str, scenario: str, seed: int) -> None:
    """Upload a report's frames to Storage and its markdown to the analytics table.

    Reads the already-generated report.md from disk, uploads each frame to the
    'frames' bucket, rewrites local frame paths to public URLs, and upserts the
    result into the analytics row keyed by (run_name, timestamp, scenario, seed).
    Raises on failure so callers can surface the error to the user.
    """
    if not _supabase_client:
        raise RuntimeError("Supabase is not configured")

    report_path = scenario_dir / "report.md"
    with open(report_path) as f:
        md = f.read()

    storage_base = report_api_path.replace("/report.md", "")
    frames = _get_frames(scenario_dir)
    frame_urls = {}
    for frame in sorted(frames):
        storage_path = f"{storage_base}/frames/{frame.name}"
        try:
            with open(frame, "rb") as f_img:
                _supabase_client.storage.from_("frames").upload(
                    storage_path,
                    f_img.read(),
                    file_options={"content-type": "image/png", "upsert": "true"},
                )
            frame_urls[frame.name] = _supabase_client.storage.from_(
                "frames"
            ).get_public_url(storage_path)
        except Exception as e:
            print(f"[Storage] Upload error {frame.name}: {e}")

    # Replace local paths with public URLs for DB storage
    md_for_db = md
    for fname, url in frame_urls.items():
        md_for_db = md_for_db.replace(f"frames/{fname}", url)

    _supabase_client.table("analytics").upsert(
        {
            "run_name": run_name,
            "timestamp": timestamp,
            "scenario": scenario,
            "seed": seed,
            "report_path": report_api_path,
            "report_md": md_for_db,
        },
        on_conflict="run_name,timestamp,scenario,seed",
    ).execute()
    print(f"[Supabase] Stored report for {report_api_path}")


def _list_available_configs(configs_dir: Path, suffix: str = ".yaml") -> list[str]:
    """List config files in a directory, returning just the filenames."""
    if not configs_dir.exists():
        return []
    return sorted([f.name for f in configs_dir.iterdir() if f.suffix == suffix])


def _list_available_python_scripts() -> list[dict]:
    """List runnable Python scripts that are useful from the dashboard."""
    scripts = []
    seen = set()
    for root in SCRIPT_ROOTS:
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            if path.name in EXCLUDED_SCRIPT_NAMES:
                continue
            rel = str(path.relative_to(PROJECT_ROOT))
            if rel in seen:
                continue
            seen.add(rel)
            scripts.append({
                "path": rel,
                "name": SCRIPT_DISPLAY_NAMES.get(path.name, path.name),
                "filename": path.name,
            })
    return scripts


def _script_accepts_option(script_path: Path, option: str) -> bool:
    """Best-effort check for argparse-style CLI options in runner scripts."""
    try:
        return option in script_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False


def _model_provider(model: str) -> str:
    """Return the dashboard-known provider for a model id, if available."""
    if not model:
        return ""
    for item in _fetch_available_models():
        if item.get("id") == model:
            return item.get("provider", "")
    model_lower = model.lower()
    if (
        model_lower.startswith(("openai-", "deepseek", "qwen", "meta-llama", "mistral", "llama"))
        or "gpt-oss" in model_lower
    ):
        return "kisski"
    return ""


def _build_simple_script_command(
    script_path: Path,
    *,
    scenario: str,
    difficulty: str,
    model: str,
    steps: int,
    seed: int,
    thread_id: int | None = None,
) -> list[str]:
    """Build a command using the native DiscoveryWorld agent CLI when present."""
    cmd = [sys.executable, "-u", str(script_path)]
    option_values = {
        "--scenario": scenario,
        "--difficulty": difficulty,
        "--seed": seed,
        "--numSteps": steps,
        "--model": model,
        "--maxCostDollars": DEFAULT_SIMPLE_SCRIPT_MAX_COST_DOLLARS,
    }
    if thread_id is not None:
        option_values["--threadId"] = thread_id

    for option, value in option_values.items():
        if option == "--model" and not value:
            continue
        if _script_accepts_option(script_path, option):
            cmd.extend([option, str(value)])

    provider = _model_provider(model)
    # Older DW scripts still call the KISSKI/OpenAI-compatible endpoint
    # "academiccloud"; keep this as an internal compatibility bridge.
    if provider == "kisski" and _script_accepts_option(script_path, "--academiccloud"):
        cmd.append("--academiccloud")

    return cmd


def _build_simple_script_env() -> dict:
    """Prepare env vars expected by native DW scripts without changing their code."""
    env = os.environ.copy()
    pythonpath_entries = [str(PROJECT_ROOT)]
    if (PROJECT_ROOT.parent / "discoveryworld" / "DiscoveryWorldAPI.py").exists():
        pythonpath_entries.append(str(PROJECT_ROOT.parent))
    if env.get("PYTHONPATH"):
        pythonpath_entries.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(pythonpath_entries)
    # Older scripts read ACADEMIC_CLOUD_API_KEY for the KISSKI endpoint.
    if env.get("KISSKI_API_KEY") and not env.get("ACADEMIC_CLOUD_API_KEY"):
        env["ACADEMIC_CLOUD_API_KEY"] = env["KISSKI_API_KEY"]
    return env


def _current_run_frame_dirs() -> list[Path]:
    """Return frame directories for the run currently owned by the dashboard."""
    info = _bg_run_info or {}
    frame_dirs = info.get("frame_dirs")
    if frame_dirs:
        return [Path(p) for p in frame_dirs]

    run_name = info.get("run_name")
    scenario = info.get("scenario")
    seed = info.get("seed")
    if not run_name or not scenario:
        return []

    run_root = OUTPUT_DIR / run_name
    if not run_root.is_dir():
        return []
    ts_dirs = [p for p in run_root.iterdir() if p.is_dir()]
    if not ts_dirs:
        return []
    ts_dir = max(ts_dirs, key=lambda p: p.stat().st_mtime)
    return [ts_dir / f"{scenario}_seed{seed}" / "frames"]


def _resolve_python_script(script_rel: str) -> Path:
    """Resolve and validate a dashboard-selected Python script."""
    if not script_rel:
        raise ValueError("Missing script")
    script_path = (PROJECT_ROOT / script_rel).resolve()
    try:
        script_path.relative_to(PROJECT_ROOT)
    except ValueError as exc:
        raise ValueError("Invalid script path") from exc
    if script_path.suffix != ".py" or not script_path.exists():
        raise ValueError("Script not found")
    allowed = False
    for root in SCRIPT_ROOTS:
        try:
            script_path.relative_to(root.resolve())
            allowed = True
            break
        except ValueError:
            pass
    if not allowed:
        raise ValueError("Script is outside allowed runner directories")
    return script_path


# ── Routes ─────────────────────────────────────────────────────────


@app.route("/")
def index():
    from flask import make_response
    resp = make_response(render_template("index.html"))
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    return resp


@app.route("/api/agents")
def api_agents():
    """List available agent configs."""
    agents = _list_available_configs(CONFIGS_DIR / "agents")
    architectures = _list_available_configs(CONFIGS_DIR / "architectures")
    return jsonify({"agents": agents, "architectures": architectures})


@app.route("/api/python_scripts")
def api_python_scripts():
    """List Python scripts available to the simple dashboard runner."""
    return jsonify({"scripts": _list_available_python_scripts()})


@app.route("/api/agent/<name>")
def api_agent_detail(name):
    """Return agent config details including default model."""
    agent_path = CONFIGS_DIR / "agents" / name
    if not agent_path.exists():
        # Try with .yaml extension
        agent_path = CONFIGS_DIR / "agents" / (name + ".yaml")
    if not agent_path.exists():
        return jsonify({"error": "Agent not found"}), 404
    try:
        with open(agent_path) as f:
            data = yaml.safe_load(f)
        return jsonify(
            {
                "name": data.get("name", name),
                "model": data.get("model", ""),
                "description": data.get("description", ""),
            }
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/architecture/<name>")
def api_architecture_detail(name):
    """Return architecture config with resolved root agent model."""
    arch_path = CONFIGS_DIR / "architectures" / name
    if not arch_path.exists():
        arch_path = CONFIGS_DIR / "architectures" / (name + ".yaml")
    if not arch_path.exists():
        return jsonify({"error": "Architecture not found"}), 404
    try:
        with open(arch_path) as f:
            data = yaml.safe_load(f)
        root_agent = data.get("root_agent", "")
        # Resolve root agent model
        agent_model = ""
        if root_agent:
            agent_path = CONFIGS_DIR / "agents" / root_agent
            if not agent_path.exists():
                agent_path = CONFIGS_DIR / "agents" / (root_agent + ".yaml")
            if agent_path.exists():
                with open(agent_path) as af:
                    agent_data = yaml.safe_load(af)
                agent_model = agent_data.get("model", "")
        return jsonify(
            {
                "name": data.get("name", name),
                "root_agent": root_agent,
                "model": agent_model,
                "description": data.get("description", ""),
            }
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/kg_encoders")
def api_kg_encoders():
    """Return registered KG encoder short names."""
    from saged.knowledge_graph.encoders import ENCODER_REGISTRY

    return jsonify(list(ENCODER_REGISTRY.keys()))


@app.route("/api/models")
def api_models():
    """Return available LLM models from KISSKI and Gemini."""
    global _cached_models
    if request.args.get("refresh"):
        _cached_models = None
    return jsonify(_fetch_available_models())


@app.route("/api/results")
def api_results():
    """Return all benchmark results."""
    return jsonify(read_analytics_data())


@app.route("/api/export_csv")
def export_csv():
    from flask import send_file

    csv_path = _analytics_csv_path()
    if not csv_path.exists():
        return jsonify({"error": "No data yet"}), 404
    return send_file(
        csv_path,
        as_attachment=True,
        download_name="benchmark_analytics.csv",
        mimetype="text/csv",
    )


@app.route("/api/delete_run", methods=["POST"])
def delete_run():
    """Delete a benchmark run directory from disk."""
    data = request.json or {}
    run_dir = data.get("run_dir", "")
    if not run_dir:
        return jsonify({"error": "Missing run_dir"}), 400

    target = Path(run_dir).resolve()
    output_dir = OUTPUT_DIR.resolve()
    try:
        target.relative_to(output_dir)
    except ValueError:
        return jsonify({"error": "Invalid run_dir"}), 403

    if not target.exists():
        return jsonify({"error": "Run not found"}), 404

    try:
        shutil.rmtree(target)
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def _parse_report_path(rp: str) -> tuple[str, str]:
    """Derive (scenario, timestamp) from a report path.

    A benchmark report path looks like
    "<run>/<YYYYMMDD_HHMMSS>/<Scenario>_seed<N>/report.md"; the scenario is the
    parent dir name with the trailing "_seed<N>" stripped, and the timestamp is
    the "YYYYMMDD_HHMMSS" segment (empty for legacy reports).
    """
    import re

    parts = rp.replace("\\", "/").split("/")
    seg = parts[-2] if len(parts) >= 2 else parts[0]
    scenario = re.sub(r"_seed\d+$", "", seg)
    timestamp = ""
    for part in parts:
        if re.fullmatch(r"\d{8}_\d{6}", part):
            timestamp = part
            break
    return scenario, timestamp


def _resolve_report_dir(rp: str) -> Path | None:
    """Return the local directory holding a report.md for a report path, or None."""
    parent = str(Path(rp).parent)
    for base in (OUTPUT_DIR, REPORTS_DIR):
        candidate = base / parent
        if (candidate / "report.md").exists():
            return candidate
    return None


def _report_is_empty(scenario_dir: Path | None) -> bool:
    """A report is "empty" when the agent recorded no steps (step_history is []).

    These are typically runs that crashed or did nothing — they clutter the list.
    Shared-only reports (no local dir) are never treated as empty.
    """
    if scenario_dir is None:
        return False
    return len(_read_step_history(scenario_dir)) == 0


@app.route("/api/reports")
def api_reports():
    """List generated reports (local + explicitly-shared), enriched with metadata.

    Returns objects: {path, scenario, timestamp, source: 'local'|'shared', empty}.
    """
    import re

    shared_paths: set[str] = set()
    shared_nonempty: set[str] = set()
    ordered: list[str] = []

    # 1. Collect from Supabase (these are the explicitly-shared reports).
    if _supabase_client:
        try:
            result = (
                _supabase_client.table("analytics")
                .select("report_path")
                .not_.is_("report_path", "null")
                .execute()
            )
            for r in result.data:
                rp = r.get("report_path")
                if rp:
                    shared_paths.add(rp)
                    if rp not in ordered:
                        ordered.append(rp)
            # Reports that actually contain an "Action History" section are
            # non-empty. Filter server-side so only paths come back (cheap).
            nonempty = (
                _supabase_client.table("analytics")
                .select("report_path")
                .ilike("report_md", "%Action History%")
                .execute()
            )
            for r in nonempty.data:
                rp = r.get("report_path")
                if rp:
                    shared_nonempty.add(rp)
        except Exception as e:
            print(f"[Supabase] api_reports error: {e}")

    # 2. Collect from local benchmark output directories.
    if OUTPUT_DIR.exists():
        for report_path in sorted(
            OUTPUT_DIR.rglob("report.md"), key=lambda p: p.stat().st_mtime, reverse=True
        ):
            try:
                rel = str(report_path.relative_to(OUTPUT_DIR))
                if rel not in ordered:
                    ordered.append(rel)
            except ValueError:
                pass

    # Skip legacy duplicates that share a benchmark timestamp.
    benchmark_ts = set()
    for rp in ordered:
        for part in rp.split("/"):
            if re.fullmatch(r"\d{8}_\d{6}", part):
                benchmark_ts.add(part)

    # 3. Legacy fallback: old flat reports directory.
    if REPORTS_DIR.exists():
        for report_dir in sorted(
            REPORTS_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True
        ):
            if not report_dir.is_dir() or not (report_dir / "report.md").exists():
                continue
            if any(ts in report_dir.name for ts in benchmark_ts):
                continue
            legacy_rp = f"{report_dir.name}/report.md"
            if legacy_rp not in ordered:
                ordered.append(legacy_rp)

    # Build enriched objects and sort newest-first by timestamp.
    reports = []
    for rp in ordered:
        scenario, timestamp = _parse_report_path(rp)
        local_dir = _resolve_report_dir(rp)
        if local_dir is not None:
            # Local file present: trust the recorded step history.
            empty = _report_is_empty(local_dir)
        elif rp in shared_paths:
            # Shared-only: empty unless its stored markdown has an action history.
            empty = rp not in shared_nonempty
        else:
            empty = False
        reports.append(
            {
                "path": rp,
                "scenario": scenario or rp,
                "timestamp": timestamp,
                "source": "shared" if rp in shared_paths else "local",
                "empty": empty,
            }
        )
    reports.sort(key=lambda r: r.get("timestamp", ""), reverse=True)

    return jsonify(reports)


@app.route("/api/delete_report", methods=["POST"])
def delete_report():
    """Delete a single report's local directory from disk.

    Body: {"report_path": "<run>/<scenario_seedN>/report.md"}. Only removes local
    files (validated to live under OUTPUT_DIR / REPORTS_DIR). Shared copies already
    uploaded to Supabase are left untouched.
    """
    data = request.json or {}
    report_path = (data.get("report_path") or "").strip()
    if not report_path:
        return jsonify({"error": "report_path is required"}), 400

    scenario_dir = _resolve_report_dir(report_path)
    if scenario_dir is None:
        return jsonify({"error": "No local report found"}), 404

    # Safety: must resolve to inside one of the report roots.
    target = scenario_dir.resolve()
    if not any(
        str(target).startswith(str(base.resolve())) for base in (OUTPUT_DIR, REPORTS_DIR)
    ):
        return jsonify({"error": "Invalid report path"}), 403

    try:
        shutil.rmtree(target)
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/reports/<path:filename>")
def serve_report(filename):
    # Try Supabase report_md first (has Storage URLs for images)
    if _supabase_client:
        try:
            result = (
                _supabase_client.table("analytics")
                .select("report_md")
                .eq("report_path", filename)
                .execute()
            )
            if result.data and result.data[0].get("report_md"):
                content = result.data[0]["report_md"]
                html = markdown2.markdown(content, extras=["tables", "fenced-code-blocks"])
                return jsonify({"html": html, "raw": content})
        except Exception as e:
            print(f"[Supabase] serve_report error: {e}")
    # Fallback to local file (benchmark output dir first, then legacy reports dir)
    full_path = OUTPUT_DIR / filename
    if not full_path.exists():
        full_path = REPORTS_DIR / filename
    if not full_path.exists():
        return jsonify({"error": "File not found"}), 404
    with open(full_path) as f:
        content = f.read()
    html = markdown2.markdown(content, extras=["tables", "fenced-code-blocks"])
    dir_path = Path(filename).parent
    html = html.replace('src="frames/', f'src="/api/report_images/{dir_path}/frames/')
    return jsonify({"html": html, "raw": content})


@app.route("/api/report_images/<path:filepath>")
def serve_report_image(filepath):
    full_path = OUTPUT_DIR / filepath
    if full_path.exists():
        return send_from_directory(OUTPUT_DIR, filepath)
    return send_from_directory(REPORTS_DIR, filepath)


def _find_latest_frame():
    """Find the most recently modified frame PNG for the current dashboard run."""
    latest = None
    latest_mtime = 0
    for frame_dir in _current_run_frame_dirs():
        if not frame_dir.exists():
            continue
        for frame_path in frame_dir.glob("ui_agent_0_frame_*.png"):
            mtime = frame_path.stat().st_mtime
            if mtime > latest_mtime:
                latest_mtime = mtime
                latest = frame_path
    return latest


@app.route("/api/latest_frame")
def latest_frame():
    """Serve the most recent frame from the current dashboard-owned run."""
    frame_path = _find_latest_frame()
    if not frame_path or not frame_path.exists():
        return jsonify({"error": "No frame found"}), 404

    # Extract step number from filename (ui_agent_0_frame_<step>.png)
    step = "?"
    try:
        step = frame_path.stem.rsplit("_", 1)[-1]
    except Exception:
        pass

    response = send_from_directory(frame_path.parent, frame_path.name)
    response.headers["X-Frame-Step"] = step
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response


@app.route("/api/generate_reports", methods=["POST"])
def api_generate_reports():
    """Generate reports for all runs that don't have one yet."""
    generated = []
    runs = discover_runs()
    for run in runs:
        for result in run.get("results", []):
            rname = result.get("run_name", "unknown")
            ts = result.get("timestamp", "")
            scen = result.get("scenario", "unknown")
            sd = result.get("seed", 0)
            dir_name = f"{rname}_{ts}_{scen}_seed{sd}"
            scenario_dir = _scenario_run_dir(run["run_dir"], result)
            report_path = scenario_dir / "report.md"
            if report_path.exists():
                continue
            result_copy = dict(result)
            result_copy["run_name"] = run["run_name"]
            result_copy["timestamp"] = run["timestamp"]
            result_copy["date"] = run["date_run"]
            result_copy["model"] = result.get("model") or run["model"]
            result_copy["config"] = run.get("config", {})
            name = generate_report(run["run_dir"], result_copy)
            if name:
                generated.append(name)
    return jsonify({"generated": generated, "count": len(generated)})


@app.route("/api/upload_report", methods=["POST"])
def api_upload_report():
    """Explicitly share a single report to Supabase (storage + analytics row).

    Body: {"report_path": "<run_dir>/<scenario_seedN>/report.md"} relative to
    OUTPUT_DIR. Uploads only this report's frames + markdown and upserts its
    analytics row so the run shows up in the shared dashboard for everyone.
    """
    if not _supabase_client:
        return jsonify({"error": "Supabase is not configured (set SUPABASE_URL/SUPABASE_KEY)"}), 400

    data = request.json or {}
    report_path = (data.get("report_path") or "").strip()
    if not report_path:
        return jsonify({"error": "report_path is required"}), 400

    # Find the run/result whose generated report matches report_path.
    match = None
    for run in discover_runs():
        for result in run.get("results", []):
            row = _build_analytics_row(run, result)
            if row.get("report_path") == report_path:
                match = (run, result, row)
                break
        if match:
            break

    if not match:
        return jsonify({"error": f"No local run found for report '{report_path}'"}), 404

    run, result, row = match
    scenario_dir = _scenario_run_dir(run["run_dir"], result)

    # Ensure the report.md exists (generate on the fly if missing).
    if not (scenario_dir / "report.md").exists():
        result_copy = dict(result)
        result_copy["run_name"] = run["run_name"]
        result_copy["timestamp"] = run["timestamp"]
        result_copy["date"] = run["date_run"]
        result_copy["model"] = result.get("model") or run["model"]
        result_copy["config"] = run.get("config", {})
        if not generate_report(run["run_dir"], result_copy):
            return jsonify({"error": "Failed to generate report before upload"}), 500

    try:
        # 1. Upsert the analytics row (model/agent/scenario/seed/... for repeat).
        _sync_to_supabase([row])
        # 2. Upload frames + markdown so the report opens for everyone.
        _upload_report_md(
            scenario_dir,
            report_path,
            run["run_name"],
            run["timestamp"],
            result.get("scenario", ""),
            result.get("seed", 0),
        )
    except Exception as e:
        return jsonify({"error": f"Upload failed: {e}"}), 500

    return jsonify({"ok": True, "report_path": report_path})


@app.route("/api/run_benchmark", methods=["POST"])
def run_benchmark():
    """Start a benchmark run from the dashboard."""
    global _bg_process, _bg_output, _bg_total_lines, _bg_run_info, _bg_paused

    if _bg_process is not None and _bg_process.poll() is None:
        return jsonify({"error": "Benchmark already running"}), 400
    _bg_paused = False

    data = request.json or {}

    import yaml

    agent_config = data.get("agent", "dw_action_agent.yaml")
    architecture = data.get("architecture", "")
    scenario = data.get("scenario", "Tutorial")
    difficulty = data.get("difficulty", "Normal")
    model = data.get("model", "")
    provider = data.get("provider", "")  # "gemini" or "kisski"
    steps = data.get("steps", 50)
    seed = data.get("seed", 0)
    export_video = data.get("export_video", False)

    config = {
        "name": f"dashboard_{scenario.lower().replace(' ', '_')}",
        "num_steps": steps,
        "max_llm_calls_per_invocation": 10,
        "llm_timeout_sec": 600,
        # Generous per-invocation budget so the token-rate limiter's pauses
        # (which can sleep up to ~60s before a call to respect the per-minute
        # quota) never trip the invocation timeout on long runs.
        "invocation_timeout_sec": 1800,
        "export_video": export_video,
        "scenarios": [{"name": scenario, "difficulty": difficulty, "seeds": [seed]}],
        "output_dir": "outputs/benchmarks/",
    }

    if architecture:
        config["architecture"] = architecture.replace(".yaml", "")
    else:
        config["agent"] = agent_config.replace(".yaml", "")

    if data.get("use_gate"):
        # General gate: allows ALL world actions (USE/READ/PUT/... not just the
        # Tutorial subset) so one unchanged agent can solve any scenario, while
        # keeping observation gating for token efficiency. Falls back to the
        # legacy Tutorial gate if the general one is missing.
        gate_path = PROJECT_ROOT / "configs" / "gates" / "general_gate_config.json"
        if not gate_path.exists():
            gate_path = PROJECT_ROOT / "experiments" / "dw_test" / "example_gate_config.json"
        if gate_path.exists():
            config["gate_config"] = str(gate_path.relative_to(PROJECT_ROOT))

    def _as_int(v):
        """Parse a UI number field that may arrive as '12,000' / '12000' / None."""
        if v is None or v == "":
            return None
        try:
            return int(str(v).replace(",", "").strip())
        except (TypeError, ValueError):
            return None

    # Context compaction. Without it, the full conversation history is re-sent on
    # every call and grows unbounded — on long runs (e.g. Plant Nutrients) this
    # reached ~123k tokens/request, which (a) burns the per-minute token quota so
    # the rate limiter sleeps and (b) eventually times out the invocation. Default
    # to compacting at ~12k tokens so context stays bounded; the agent's durable
    # working-memory notes survive compaction so no findings are lost.
    compact_after_steps = _as_int(data.get("compact_after_steps"))
    if compact_after_steps is None:
        # Provider-agnostic trigger (token tracking only sees KISSKI/LiteLLM calls,
        # not native Gemini), so a step-based default also bounds Gemini runs.
        compact_after_steps = 25
    config["compact_after_steps"] = compact_after_steps
    compact_after_tokens = _as_int(data.get("compact_after_tokens"))
    if compact_after_tokens is None:
        compact_after_tokens = 12000
    config["compact_after_tokens"] = compact_after_tokens
    note = data.get("note")
    if note:
        config["note"] = note

    config["include_observation_json"] = data.get("include_observation_json", False)
    config["trace_context"] = data.get("trace_context", False)

    additional_tools_lookup = data.get("additional_tools_lookup")
    if additional_tools_lookup:
        config["additional_tools_lookup"] = additional_tools_lookup

    kg_encoder = data.get("kg_encoder")
    if kg_encoder and "knowledge_graph" in (additional_tools_lookup or []):
        config["kg_encoder"] = kg_encoder
    kg_auto_write = data.get("kg_auto_write")
    if kg_auto_write is not None and "knowledge_graph" in (additional_tools_lookup or []):
        config["kg_auto_write"] = kg_auto_write
    kg_keep_existing = data.get("kg_keep_existing")
    if kg_keep_existing is not None and "knowledge_graph" in (additional_tools_lookup or []):
        config["kg_keep_existing"] = kg_keep_existing

    # Timestamp for temp file naming
    ts = datetime.now().strftime("%H%M%S")
    temp_agent_path = None
    temp_arch_path = None

    if model:
        def _snapshot_agent_with_model(agent_file: str):
            """Copy an agent config, inject the model override, save under temp/.
            Returns the temp file name (with .yaml) or None if the source is missing."""
            name = agent_file if str(agent_file).endswith(".yaml") else f"{agent_file}.yaml"
            src = CONFIGS_DIR / "agents" / name
            if not src.exists():
                src = CONFIGS_DIR / "temp" / "agents" / name
            if not src.exists():
                return None
            with open(src) as f:
                acfg = yaml.safe_load(f)
            acfg["model"] = model
            snap_name = f"dashboard_{name.replace('.yaml', '')}_{ts}"
            snap_path = CONFIGS_DIR / "temp" / "agents" / f"{snap_name}.yaml"
            snap_path.parent.mkdir(parents=True, exist_ok=True)
            with open(snap_path, "w") as f:
                yaml.dump(acfg, f, default_flow_style=False, sort_keys=False)
            return f"{snap_name}.yaml"

        if architecture:
            # Use the architecture's OWN agents (root + sub-agents) and apply the
            # model override to each. The AGENT CONFIG selector is ignored when an
            # architecture is chosen, so picking e.g. "autonomous" actually runs the
            # autonomous agent instead of being overridden by the agent dropdown.
            arch_path = CONFIGS_DIR / "architectures" / architecture
            with open(arch_path) as f:
                arch_cfg = yaml.safe_load(f)
            root_src = arch_cfg.get("root_agent", agent_config)
            snap_root = _snapshot_agent_with_model(root_src)
            if snap_root:
                arch_cfg["root_agent"] = snap_root
                temp_agent_path = CONFIGS_DIR / "temp" / "agents" / snap_root
            if isinstance(arch_cfg.get("sub_agents"), list):
                arch_cfg["sub_agents"] = [
                    (_snapshot_agent_with_model(sub) or sub) for sub in arch_cfg["sub_agents"]
                ]
            temp_arch_name = f"dashboard_{architecture.replace('.yaml', '')}_{ts}"
            temp_arch_path = CONFIGS_DIR / "temp" / "architectures" / f"{temp_arch_name}.yaml"
            temp_arch_path.parent.mkdir(parents=True, exist_ok=True)
            with open(temp_arch_path, "w") as f:
                yaml.dump(arch_cfg, f, default_flow_style=False, sort_keys=False)
            config["architecture"] = temp_arch_name
        else:
            snap = _snapshot_agent_with_model(agent_config)
            if snap:
                temp_agent_path = CONFIGS_DIR / "temp" / "agents" / snap
                config["agent"] = snap

    temp_config_path = CONFIGS_DIR / "temp" / f"benchmark_{config['name']}_{ts}.yaml"
    temp_config_path.parent.mkdir(parents=True, exist_ok=True)
    with open(temp_config_path, "w") as f:
        yaml.dump(config, f, default_flow_style=False, sort_keys=False)

    cmd = [sys.executable, "-u", str(BENCHMARK_SCRIPT), "--config", str(temp_config_path)]

    # Build subprocess env: inherit current env, override LLM_PROVIDER if provider is specified
    proc_env = os.environ.copy()
    if provider in ("gemini", "kisski"):
        proc_env["LLM_PROVIDER"] = provider

    _bg_output = []
    _bg_total_lines = 0
    _bg_run_info = {
        "scenario": scenario,
        "difficulty": difficulty,
        "model": model,
        "provider": provider,
        "agent": agent_config,
        "run_name": config["name"],
        "seed": seed,
        "trace_context": config["trace_context"],
    }

    def run_cmd():
        global _bg_process, _bg_total_lines
        try:
            _bg_process = subprocess.Popen(
                cmd,
                cwd=PROJECT_ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                env=proc_env,
            )
            for line in _bg_process.stdout:
                _bg_output.append(line)
                _bg_total_lines += 1
                if len(_bg_output) > 1000:
                    _bg_output.pop(0)
            _bg_process.wait()
        finally:
            # Always clean up temp files, even if the process crashes
            for path in [temp_config_path, temp_agent_path, temp_arch_path]:
                if path is not None:
                    try:
                        path.unlink(missing_ok=True)
                    except Exception:
                        pass
            _bg_output.append("\n[System] Benchmark finished.\n")

    thread = threading.Thread(target=run_cmd, daemon=True)
    thread.start()
    return jsonify({"message": "Benchmark started"})


@app.route("/api/resumable_runs")
def resumable_runs():
    """List runs that have a resume checkpoint (#159), newest first.

    A run is resumable if its directory contains resume_state.json. Completed
    runs are still listed (flagged) so the user can tell them apart."""
    import json as _json

    runs = []
    if OUTPUT_DIR.exists():
        for state_file in OUTPUT_DIR.glob("**/resume_state.json"):
            try:
                st = _json.loads(state_file.read_text())
            except Exception:
                continue
            prog = st.get("progress", {})
            run_dir = state_file.parent
            runs.append({
                "run_dir": str(run_dir.relative_to(PROJECT_ROOT)),
                "scenario": st.get("scenario", "?"),
                "difficulty": st.get("difficulty", ""),
                "seed": st.get("seed", 0),
                "score": prog.get("score"),
                "completed": bool(prog.get("completed")),
                "action_steps": prog.get("action_steps"),
                "env_steps": prog.get("env_steps"),
                "ops": len(st.get("op_log", [])),
                "mtime": state_file.stat().st_mtime,
            })
    runs.sort(key=lambda r: r["mtime"], reverse=True)
    return jsonify(runs)


@app.route("/api/resume_run", methods=["POST"])
def resume_run():
    """Continue an interrupted run from its checkpoint (#159).

    Replays the saved op-log into a fresh scenario to restore exact world state,
    then the agent keeps going. Survives a full dashboard restart because the
    runner restores the archived agent/architecture configs on demand."""
    global _bg_process, _bg_output, _bg_total_lines, _bg_run_info, _bg_paused

    if _bg_process is not None and _bg_process.poll() is None:
        return jsonify({"error": "Benchmark already running"}), 400

    import json as _json

    data = request.json or {}
    rel = (data.get("run_dir") or "").strip()
    if not rel:
        return jsonify({"error": "run_dir is required"}), 400

    run_dir = (PROJECT_ROOT / rel).resolve()
    # Path-traversal guard: must live under the outputs dir.
    try:
        run_dir.relative_to(OUTPUT_DIR.resolve())
    except ValueError:
        return jsonify({"error": "run_dir must be under outputs/benchmarks/"}), 400
    state_file = run_dir / "resume_state.json"
    if not state_file.exists():
        return jsonify({"error": "no resume_state.json in that run dir"}), 404

    try:
        st = _json.loads(state_file.read_text())
    except Exception as e:
        return jsonify({"error": f"unreadable checkpoint: {e}"}), 400
    prog = st.get("progress", {})
    if prog.get("completed"):
        return jsonify({"error": "that run already completed"}), 400

    _bg_paused = False
    cmd = [sys.executable, "-u", str(BENCHMARK_SCRIPT), "--resume", str(run_dir)]

    # Provider isn't stored in the checkpoint (it's an env override); take it from
    # the request, falling back to whatever the dashboard process inherited.
    provider = (data.get("provider") or "").strip()
    proc_env = os.environ.copy()
    if provider in ("gemini", "kisski"):
        proc_env["LLM_PROVIDER"] = provider

    _bg_output = []
    _bg_total_lines = 0
    _bg_run_info = {
        "scenario": st.get("scenario", "?"),
        "difficulty": st.get("difficulty", ""),
        "model": "",
        "provider": provider,
        "agent": "(resumed)",
        "run_name": f"resume:{run_dir.name}",
        "seed": st.get("seed", 0),
        "trace_context": False,
        "resumed_from": rel,
        "resumed_score": prog.get("score"),
    }

    def run_cmd():
        global _bg_process, _bg_total_lines
        try:
            _bg_process = subprocess.Popen(
                cmd,
                cwd=PROJECT_ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                env=proc_env,
            )
            for line in _bg_process.stdout:
                _bg_output.append(line)
                _bg_total_lines += 1
                if len(_bg_output) > 1000:
                    _bg_output.pop(0)
            _bg_process.wait()
        finally:
            _bg_output.append("\n[System] Benchmark finished.\n")

    threading.Thread(target=run_cmd, daemon=True).start()
    return jsonify({
        "message": "Resume started",
        "scenario": st.get("scenario"),
        "from_score": prog.get("score"),
        "ops_replayed": len(st.get("op_log", [])),
    })


@app.route("/api/delete_resumable_run", methods=["POST"])
def delete_resumable_run():
    """Delete an interrupted run's checkpoint directory (#159).

    Takes the same PROJECT_ROOT-relative run_dir that /api/resumable_runs
    returns, so the resume dropdown can clear out runs the user no longer
    wants to keep."""
    data = request.json or {}
    rel = (data.get("run_dir") or "").strip()
    if not rel:
        return jsonify({"error": "run_dir is required"}), 400

    run_dir = (PROJECT_ROOT / rel).resolve()
    # Path-traversal guard: must live under the outputs dir.
    try:
        run_dir.relative_to(OUTPUT_DIR.resolve())
    except ValueError:
        return jsonify({"error": "run_dir must be under outputs/benchmarks/"}), 400

    if not run_dir.exists():
        return jsonify({"error": "run not found"}), 404

    try:
        shutil.rmtree(run_dir)
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/run_script", methods=["POST"])
def run_script():
    """Start a simple Python script run from the dashboard."""
    global _bg_process, _bg_output, _bg_total_lines, _bg_run_info

    if _bg_process is not None and _bg_process.poll() is None:
        return jsonify({"error": "Benchmark already running"}), 400

    data = request.json or {}
    try:
        script_path = _resolve_python_script(data.get("script", ""))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    scenario = data.get("scenario", "Tutorial")
    difficulty = data.get("difficulty", "Normal")
    model = data.get("model", "")
    steps = data.get("steps", 50)
    seed = data.get("seed", 0)
    script_rel = str(script_path.relative_to(PROJECT_ROOT))
    if not model:
        return jsonify({"error": "Select a model before running a simple script"}), 400
    thread_id = int(datetime.now().timestamp() * 1000) % 900000 + 100000

    cmd = _build_simple_script_command(
        script_path,
        scenario=scenario,
        difficulty=difficulty,
        model=model,
        steps=steps,
        seed=seed,
        thread_id=thread_id,
    )
    env = _build_simple_script_env()
    frame_dirs = []
    if _script_accepts_option(script_path, "--threadId"):
        frame_dirs.append(str(PROJECT_ROOT / "video" / f"frames-thread{thread_id}"))

    _bg_output = [
        f"[System] Simple script runner\n",
        f"[System] Script: {script_rel}\n",
        f"[System] Scenario: {scenario} | Difficulty: {difficulty} | Seed: {seed} | Steps: {steps}\n",
        f"[System] Model: {model}\n",
        f"[System] Thread ID: {thread_id}\n",
        f"[System] Command: {shlex.join(cmd)}\n",
    ]
    _bg_total_lines = len(_bg_output)
    _bg_run_info = {
        "scenario": scenario,
        "difficulty": difficulty,
        "model": model,
        "agent": script_rel,
        "run_name": f"script_{script_path.stem}",
        "seed": seed,
        "trace_context": False,
        "frame_dirs": frame_dirs,
    }

    def run_cmd():
        global _bg_process, _bg_total_lines
        try:
            _bg_process = subprocess.Popen(
                cmd,
                cwd=PROJECT_ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            for line in _bg_process.stdout:
                _bg_output.append(line)
                _bg_total_lines += 1
                if len(_bg_output) > 1000:
                    _bg_output.pop(0)
            return_code = _bg_process.wait()
            if return_code != 0:
                _bg_output.append(f"\n[System] ERROR: Script exited with code {return_code}.\n")
                _bg_total_lines += 1
        finally:
            _bg_output.append("\n[System] Simple script finished.\n")

    thread = threading.Thread(target=run_cmd, daemon=True)
    thread.start()
    return jsonify({"message": "Script started"})


@app.route("/api/kg_counts")
def kg_counts():
    """Return current Neo4j knowledge graph node and relationship counts."""
    try:
        from neo4j import GraphDatabase

        kg_uri = os.environ.get("NEO4J_URI", "neo4j://127.0.0.1:7687")
        kg_user = os.environ.get("NEO4J_USER", "neo4j")
        kg_pwd = os.environ.get("NEO4J_PASSWORD", "neo4j_password")
        kg_db = os.environ.get("NEO4J_DATABASE", "neo4j")

        driver = GraphDatabase.driver(kg_uri, auth=(kg_user, kg_pwd))
        with driver.session(database=kg_db) as session:
            nodes = session.run("MATCH (n) RETURN count(n) AS count").single().get("count", 0)
            relationships = session.run("MATCH ()-[r]->() RETURN count(r) AS count").single().get("count", 0)
        driver.close()

        return jsonify({"success": True, "counts": {"nodes": nodes, "relationships": relationships}})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/context_trace")
def api_context_trace():
    """Return per-LLM-call token data from a context trace for chart visualization.

    Query params: run_dir, scenario, seed
    Reads context_windows/index.jsonl produced when trace_context=True.
    """
    run_dir = request.args.get("run_dir", "").strip()
    scenario = request.args.get("scenario", "").strip()
    seed_str = request.args.get("seed", "0").strip()

    if not run_dir or not scenario:
        return jsonify({"error": "Missing run_dir or scenario"}), 400

    try:
        seed = int(seed_str)
    except ValueError:
        seed = 0

    scenario_dir = _scenario_run_dir(run_dir, {"scenario": scenario, "seed": seed})
    trace_dir = scenario_dir / "context_windows"

    if not trace_dir.exists():
        return jsonify({"error": "no_trace"}), 404

    jsonl_path = trace_dir / "index.jsonl"
    if not jsonl_path.exists():
        return jsonify({"error": "no_trace"}), 404

    # Parse index.jsonl — one JSON object per line, kind = "request" | "response"
    call_events: dict[int, dict] = {}
    with open(jsonl_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
                cid = int(ev.get("call_id", 0))
                kind = ev.get("kind", "")
                if cid not in call_events:
                    call_events[cid] = {}
                call_events[cid][kind] = ev
            except Exception:
                pass

    calls = []
    for call_id in sorted(call_events.keys()):
        data = call_events[call_id]
        req_ev = data.get("request", {})
        resp_ev = data.get("response", {})

        prompt_tokens = None
        completion_tokens = None
        cached_tokens = None

        # Extract real token counts from the serialised LlmResponse JSON
        resp_file = resp_ev.get("response_file")
        if resp_file:
            rp = trace_dir / resp_file
            if rp.exists():
                try:
                    rj = json.loads(rp.read_text(encoding="utf-8"))
                    # Gemini / ADK format
                    usage = rj.get("usage_metadata") or {}
                    if isinstance(usage, dict) and usage:
                        prompt_tokens = usage.get("prompt_token_count")
                        completion_tokens = usage.get("candidates_token_count")
                        cached_tokens = usage.get("cached_content_token_count") or 0
                    # LiteLLM / OpenAI format fallback
                    if prompt_tokens is None:
                        usage2 = rj.get("usage") or {}
                        if isinstance(usage2, dict):
                            prompt_tokens = usage2.get("prompt_tokens")
                            completion_tokens = usage2.get("completion_tokens")
                            det = usage2.get("prompt_tokens_details") or {}
                            cached_tokens = det.get("cached_tokens", 0)
                except Exception:
                    pass

        # Measure text file sizes as fallback proxy (1 token ≈ 4 chars)
        input_chars = 0
        if req_ev.get("input_file"):
            p = trace_dir / req_ev["input_file"]
            if p.exists():
                input_chars = p.stat().st_size

        output_chars = 0
        if resp_ev.get("output_file"):
            p = trace_dir / resp_ev["output_file"]
            if p.exists():
                output_chars = p.stat().st_size

        calls.append({
            "call_id": call_id,
            "timestamp": req_ev.get("timestamp") or resp_ev.get("timestamp", ""),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "cached_tokens": cached_tokens,
            "est_prompt_tokens": round(input_chars / 4) if input_chars and prompt_tokens is None else None,
            "est_completion_tokens": round(output_chars / 4) if output_chars and completion_tokens is None else None,
        })

    has_token_data = any(c["prompt_tokens"] is not None for c in calls)
    return jsonify({"calls": calls, "has_token_data": has_token_data})


@app.route("/api/benchmark_status")
def benchmark_status():
    global _bg_process, _bg_output, _bg_total_lines, _bg_paused
    running = _bg_process is not None and _bg_process.poll() is None
    return jsonify(
        {
            "running": running,
            "paused": bool(running and _bg_paused),
            "output": "".join(_bg_output[-100:]),
            "lines": _bg_total_lines,
        }
    )


@app.route("/api/live_steps")
def live_steps():
    """Tail the per-step JSONL written by StepRecorder during a live benchmark.

    Returns steps from the current run with index >= `since`. The current run
    is the latest timestamped subdir under outputs/benchmarks/<run_name>/,
    where run_name was captured when the benchmark started.
    """
    try:
        since = int(request.args.get("since", 0))
    except (TypeError, ValueError):
        since = 0
    run_name = (_bg_run_info or {}).get("run_name")
    if not run_name:
        return jsonify({"steps": [], "total": 0, "run_name": None})
    run_root = OUTPUT_DIR / run_name
    if not run_root.is_dir():
        return jsonify({"steps": [], "total": 0, "run_name": run_name})
    ts_dirs = [p for p in run_root.iterdir() if p.is_dir()]
    if not ts_dirs:
        return jsonify({"steps": [], "total": 0, "run_name": run_name})
    ts_dir = max(ts_dirs, key=lambda p: p.stat().st_mtime)
    all_lines: list[dict] = []
    for sub in sorted(ts_dir.iterdir()):
        if not sub.is_dir():
            continue
        jsonl = sub / "step_history.jsonl"
        if not jsonl.is_file():
            continue
        try:
            with jsonl.open(encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        all_lines.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        except OSError:
            continue
    total = len(all_lines)
    return jsonify({
        "steps": all_lines[since:],
        "total": total,
        "run_name": run_name,
        "timestamp": ts_dir.name,
    })


@app.route("/api/stop_benchmark", methods=["POST"])
def stop_benchmark():
    global _bg_process, _bg_output, _bg_paused
    if _bg_process is not None and _bg_process.poll() is None:
        # If paused (SIGSTOP), resume first so the process can act on SIGTERM.
        if _bg_paused:
            try:
                _bg_process.send_signal(signal.SIGCONT)
            except Exception:
                pass
            _bg_paused = False
        _bg_process.terminate()
        try:
            _bg_process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _bg_process.kill()
        _bg_output.append("\n[System] Benchmark stopped by user.\n")
        return jsonify({"message": "Stopped"})
    return jsonify({"message": "Not running"}), 400


@app.route("/api/pause_benchmark", methods=["POST"])
def pause_benchmark():
    """Pause the running benchmark by freezing its process (SIGSTOP)."""
    global _bg_process, _bg_output, _bg_paused
    if _bg_process is None or _bg_process.poll() is not None:
        return jsonify({"message": "Not running"}), 400
    if _bg_paused:
        return jsonify({"message": "Already paused"})
    try:
        _bg_process.send_signal(signal.SIGSTOP)
        _bg_paused = True
        _bg_output.append("\n[System] Benchmark paused.\n")
        return jsonify({"message": "Paused"})
    except Exception as e:
        return jsonify({"error": f"Could not pause: {e}"}), 500


@app.route("/api/resume_benchmark", methods=["POST"])
def resume_benchmark():
    """Resume a paused benchmark (SIGCONT)."""
    global _bg_process, _bg_output, _bg_paused
    if _bg_process is None or _bg_process.poll() is not None:
        return jsonify({"message": "Not running"}), 400
    if not _bg_paused:
        return jsonify({"message": "Not paused"})
    try:
        _bg_process.send_signal(signal.SIGCONT)
        _bg_paused = False
        _bg_output.append("\n[System] Benchmark resumed.\n")
        return jsonify({"message": "Resumed"})
    except Exception as e:
        return jsonify({"error": f"Could not resume: {e}"}), 500


if __name__ == "__main__":
    app.run(debug=True, use_reloader=False, port=8050, host="0.0.0.0")
