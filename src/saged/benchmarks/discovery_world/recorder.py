"""Benchmark run recording — step history, observations, and token usage."""

import json
import logging
import math
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from litellm.integrations.custom_logger import CustomLogger


@dataclass
class StepRecord:
    """A single step in a benchmark run."""

    step_num: int
    action: str
    arg1: Any = None
    arg2: Any = None
    explanation: Optional[str] = None
    feedback: dict = field(default_factory=dict)
    observation: dict = field(default_factory=dict)
    scorecard: list = field(default_factory=list)
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())


@dataclass
class RunMetrics:
    """Aggregated metrics for a benchmark run."""

    model: str = "?"
    total_steps: int = 0
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    total_tokens: int = 0
    cached_prompt_tokens: int = 0
    total_cost: float = 0.0
    cost_per_step: float = 0.0
    cost_per_million_tokens_sent: float = 0.0
    cost_per_million_tokens_received: float = 0.0


class StepRecorder:
    """Records step-by-step action/observation history for a benchmark run.

    Attach to a ``DiscoveryWorldToolset`` to capture each action and its
    resulting observation / feedback.
    """

    def __init__(self):
        self.steps: list[StepRecord] = []
        self._step_counter = 0
        self._stream_path: Optional[Path] = None

    def set_stream_path(self, path: Path) -> None:
        """Enable per-step JSONL streaming to *path* (parent dir is created).

        Each subsequent ``record_action()`` appends one JSON line. The
        ``observation`` field is omitted from the streamed line to keep it
        small for live consumers; the final ``save()`` still writes the full
        records to ``step_history.json``.
        """
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._stream_path = path

    def record_action(
        self,
        action: str,
        arg1: Any = None,
        arg2: Any = None,
        explanation: Optional[str] = None,
        feedback: Optional[dict] = None,
        observation: Optional[dict] = None,
        scorecard: Optional[list] = None,
    ) -> None:
        """Record a single action and its outcome."""
        self._step_counter += 1
        record = StepRecord(
            step_num=self._step_counter,
            action=action,
            arg1=arg1,
            arg2=arg2,
            explanation=explanation,
            feedback=feedback or {},
            observation=observation or {},
            scorecard=scorecard or [],
        )
        self.steps.append(record)

        if self._stream_path is not None:
            stream_record = asdict(record)
            stream_record.pop("observation", None)
            try:
                with open(self._stream_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(stream_record, ensure_ascii=False) + "\n")
            except Exception as e:
                logging.getLogger(__name__).warning("StepRecorder stream write failed: %s", e)

    def save(self, run_dir: Path) -> None:
        """Write step history to ``step_history.json`` in *run_dir*."""
        run_dir.mkdir(parents=True, exist_ok=True)
        path = run_dir / "step_history.json"
        data = [asdict(s) for s in self.steps]
        with open(path, "w") as f:
            json.dump(data, f, indent=2)


class TokenTracker(CustomLogger):
    """Litellm callback that tracks token usage and cost across LLM calls.

    Add to ``litellm.callbacks`` before running the benchmark:

        tracker = TokenTracker()
        litellm.callbacks = [tracker]
        # ... run benchmark ...
        metrics = tracker.get_metrics(model="model-name")

    Implements both sync and async callbacks because ADK uses async streaming.
    """

    def __init__(self):
        super().__init__()
        self._prompt_tokens = 0
        self._completion_tokens = 0
        self._cached_prompt_tokens = 0
        self._total_cost = 0.0
        self._call_count = 0
        self._logger = logging.getLogger(__name__)
        self._checkpoint_prompt = 0
        self._checkpoint_completion = 0

    # Sync callbacks
    def log_success_event(self, kwargs, response_obj, start_time, end_time):
        self._extract_usage(response_obj)

    def log_failure_event(self, kwargs, response_obj, start_time, end_time):
        self._extract_usage(response_obj)

    def log_stream_event(self, kwargs, response_obj, start_time, end_time):
        self._extract_usage(response_obj)

    # Async callbacks (ADK uses these via acompletion)
    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        self._extract_usage(response_obj)

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
        self._extract_usage(response_obj)

    async def async_log_stream_event(self, kwargs, response_obj, start_time, end_time):
        self._extract_usage(response_obj)

    def _extract_usage(self, response_obj):
        if response_obj is None:
            return

        # response_obj can be a ModelResponse, CustomStreamWrapper, or dict
        usage = getattr(response_obj, "usage", None)

        # Fallback: litellm sometimes nests usage in the response dict
        if usage is None and isinstance(response_obj, dict):
            usage = response_obj.get("usage")

        if usage is None:
            return

        prompt_tokens = getattr(usage, "prompt_tokens", None)
        completion_tokens = getattr(usage, "completion_tokens", None)
        cost = getattr(usage, "cost", None)
        cached_tokens = getattr(usage, "cached_tokens", None)

        # Fallback for dict-style usage
        if isinstance(usage, dict):
            prompt_tokens = usage.get("prompt_tokens")
            completion_tokens = usage.get("completion_tokens")
            cost = usage.get("cost")
            # Try multiple keys for cached tokens (provider-specific)
            cached_tokens = usage.get("cached_tokens") or usage.get("cached_prompt_tokens")
            if not cached_tokens:
                details = usage.get("prompt_tokens_details")
                if isinstance(details, dict):
                    cached_tokens = details.get("cached_tokens")

        if prompt_tokens is None and completion_tokens is None:
            return

        self._prompt_tokens += prompt_tokens or 0
        self._completion_tokens += completion_tokens or 0
        self._cached_prompt_tokens += cached_tokens or 0
        self._total_cost += cost or 0.0
        self._call_count += 1
        self._logger.debug(
            "TokenTracker: +%d prompt / +%d completion / +%d cached tokens",
            prompt_tokens or 0,
            completion_tokens or 0,
            cached_tokens or 0,
        )

    def get_metrics(self, model: str = "?") -> RunMetrics:
        """Return aggregated metrics."""
        total = self._prompt_tokens + self._completion_tokens
        steps = max(self._call_count, 1)
        cost_per_step = self._total_cost / steps if steps > 0 else 0.0
        # Avoid division by zero for cost-per-million
        cpms = (
            (self._total_cost / self._prompt_tokens * 1_000_000) if self._prompt_tokens > 0 else 0.0
        )
        cpmr = (
            (self._total_cost / self._completion_tokens * 1_000_000)
            if self._completion_tokens > 0
            else 0.0
        )
        # Handle inf/nan
        cpms = 0.0 if math.isinf(cpms) or math.isnan(cpms) else cpms
        cpmr = 0.0 if math.isinf(cpmr) or math.isnan(cpmr) else cpmr

        return RunMetrics(
            model=str(model),
            total_steps=self._call_count,
            total_prompt_tokens=self._prompt_tokens,
            total_completion_tokens=self._completion_tokens,
            total_tokens=total,
            cached_prompt_tokens=self._cached_prompt_tokens,
            total_cost=self._total_cost,
            cost_per_step=cost_per_step,
            cost_per_million_tokens_sent=cpms,
            cost_per_million_tokens_received=cpmr,
        )

    def tokens_since_checkpoint(self) -> int:
        """Return total tokens consumed since the last checkpoint."""
        return (self._prompt_tokens - self._checkpoint_prompt) + (
            self._completion_tokens - self._checkpoint_completion
        )

    def set_checkpoint(self) -> None:
        """Record the current token counts as a new checkpoint."""
        self._checkpoint_prompt = self._prompt_tokens
        self._checkpoint_completion = self._completion_tokens

    def save(self, run_dir: Path, model: str = "?") -> None:
        """Write metrics to ``metrics.json`` in *run_dir*."""
        run_dir.mkdir(parents=True, exist_ok=True)
        metrics = self.get_metrics(str(model))
        with open(run_dir / "metrics.json", "w") as f:
            json.dump(asdict(metrics), f, indent=2)
