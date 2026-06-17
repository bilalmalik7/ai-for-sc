"""Check KISSKI (Academic Cloud) API keys for availability.

Reads a .env-style file of `NAME=KEY` lines and hits GET /v1/models on the
KISSKI endpoint for each key in parallel. Prints a rich table summarising
which keys are alive, rate-limited, invalid, or unreachable.

Usage:
    python scripts/check_api_keys.py
    python scripts/check_api_keys.py --env path/to/keys.env
    python scripts/check_api_keys.py --base-url https://other.example/v1
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

DEFAULT_ENV = Path(__file__).resolve().parent.parent / ".env.api_keys"
DEFAULT_BASE_URL = "https://chat-ai.academiccloud.de/v1"
TIMEOUT = 10
MAX_WORKERS = 5


@dataclass
class KeyEntry:
    name: str
    key: str


@dataclass
class Result:
    name: str
    tail: str
    status: str
    detail: str
    latency_ms: int


def parse_env(path: Path) -> list[KeyEntry]:
    if not path.exists():
        sys.exit(f"Key file not found: {path}")
    entries: list[KeyEntry] = []
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        name, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        name = name.strip()
        if not name or not value:
            continue
        entries.append(KeyEntry(name=name, key=value))
    return entries


def check_key(entry: KeyEntry, base_url: str) -> Result:
    url = f"{base_url.rstrip('/')}/models"
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {entry.key}"}
    )
    tail = entry.key[-4:] if len(entry.key) >= 4 else "****"
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            body = resp.read()
            elapsed = int((time.monotonic() - started) * 1000)
            try:
                data = json.loads(body)
                n_models = len(data.get("data", []))
                detail = f"{n_models} models"
            except json.JSONDecodeError:
                detail = "200 (non-JSON body)"
            return Result(entry.name, tail, "OK", detail, elapsed)
    except urllib.error.HTTPError as e:
        elapsed = int((time.monotonic() - started) * 1000)
        code = e.code
        if code in (401, 403):
            status = "INVALID"
        elif code == 429:
            status = "RATE LIMIT"
        elif 500 <= code < 600:
            status = "SERVER ERR"
        else:
            status = f"HTTP {code}"
        try:
            err_body = e.read().decode("utf-8", errors="replace")[:120]
        except Exception:
            err_body = ""
        detail = f"{code} {e.reason}" + (f" — {err_body}" if err_body else "")
        return Result(entry.name, tail, status, detail, elapsed)
    except urllib.error.URLError as e:
        elapsed = int((time.monotonic() - started) * 1000)
        return Result(entry.name, tail, "NETWORK", str(e.reason), elapsed)
    except TimeoutError:
        elapsed = int((time.monotonic() - started) * 1000)
        return Result(entry.name, tail, "TIMEOUT", f">{TIMEOUT}s", elapsed)
    except Exception as e:
        elapsed = int((time.monotonic() - started) * 1000)
        return Result(entry.name, tail, "ERROR", repr(e)[:120], elapsed)


STATUS_STYLE = {
    "OK": ("green", "✅"),
    "INVALID": ("red", "❌"),
    "RATE LIMIT": ("yellow", "⏳"),
    "SERVER ERR": ("magenta", "⚠️"),
    "NETWORK": ("magenta", "⚠️"),
    "TIMEOUT": ("magenta", "⚠️"),
    "ERROR": ("red", "❌"),
}


def render(results: list[Result], base_url: str) -> None:
    try:
        from rich.console import Console
        from rich.table import Table
    except ImportError:
        print(f"Endpoint: {base_url}/models")
        print(f"{'NAME':<20} {'TAIL':<6} {'STATUS':<12} {'LATENCY':<10} DETAIL")
        for r in results:
            print(f"{r.name:<20} {r.tail:<6} {r.status:<12} {r.latency_ms:>6}ms  {r.detail}")
        return

    console = Console()
    table = Table(title=f"KISSKI API key check — {base_url}/models")
    table.add_column("Name", style="bold")
    table.add_column("Tail")
    table.add_column("Status")
    table.add_column("Latency", justify="right")
    table.add_column("Detail")
    for r in results:
        color, icon = STATUS_STYLE.get(r.status, ("white", "•"))
        table.add_row(
            r.name,
            r.tail,
            f"[{color}]{icon} {r.status}[/{color}]",
            f"{r.latency_ms} ms",
            r.detail,
        )
    console.print(table)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=DEFAULT_ENV,
                        help=f"Path to .env-style key file (default: {DEFAULT_ENV})")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL,
                        help=f"API base URL (default: {DEFAULT_BASE_URL})")
    args = parser.parse_args()

    entries = parse_env(args.env)
    if not entries:
        sys.exit(f"No keys found in {args.env}")

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        results = list(ex.map(lambda e: check_key(e, args.base_url), entries))

    render(results, args.base_url)


if __name__ == "__main__":
    main()
