"""Logging configuration for the agent system."""

import logging
import sys
from typing import Optional


def setup_logging(
    level: int = logging.INFO,
    format_string: Optional[str] = None,
) -> None:
    """Configure logging for the agent system.

    Args:
        level: Logging level (default: INFO).
        format_string: Custom format string for log messages.
    """
    if format_string is None:
        format_string = "[%(asctime)s] %(levelname)s - %(name)s - %(message)s"

    formatter = logging.Formatter(format_string, datefmt="%Y-%m-%d %H:%M:%S")

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)
    console_handler.setFormatter(formatter)

    # Configure root logger directly — basicConfig is a no-op if any handler
    # was already added by an imported library, so we do it explicitly.
    root = logging.getLogger()
    root.setLevel(level)
    for h in root.handlers[:]:
        root.removeHandler(h)
    root.addHandler(console_handler)

    # Set third-party loggers to WARNING to reduce noise
    for name in ("httpx", "httpcore", "google", "LiteLLM", "litellm"):
        logging.getLogger(name).setLevel(logging.WARNING)
