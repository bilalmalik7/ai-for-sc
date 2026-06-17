"""Generic ADK context-window tracing for DiscoveryWorld benchmark runs."""

from __future__ import annotations

import html
import json
import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "model_dump"):
        try:
            return value.model_dump(mode="json", exclude_none=False)
        except TypeError:
            return value.model_dump()
        except Exception:
            pass
    if hasattr(value, "__dict__"):
        return _jsonable(value.__dict__)
    return str(value)


def _dump_json(value: Any) -> str:
    return json.dumps(_jsonable(value), indent=2, ensure_ascii=False)


def _dump_model_json(value: Any) -> str:
    if hasattr(value, "model_dump_json"):
        try:
            return value.model_dump_json(indent=2, exclude_none=False)
        except TypeError:
            return value.model_dump_json()
        except Exception:
            pass
    return _dump_json(value)


def _write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def _content_to_text(content: Any) -> str:
    if content is None:
        return ""
    role = getattr(content, "role", None) or "?"
    pieces = [f"[role={role}]"]
    for idx, part in enumerate(getattr(content, "parts", None) or [], start=1):
        text = getattr(part, "text", None)
        if text:
            label = "thought" if getattr(part, "thought", False) else "text"
            pieces.append(f"\n--- part {idx}: {label} ---\n{text}")
            continue
        function_call = getattr(part, "function_call", None)
        if function_call is not None:
            pieces.append(f"\n--- part {idx}: function_call ---\n{_dump_json(function_call)}")
            continue
        function_response = getattr(part, "function_response", None)
        if function_response is not None:
            pieces.append(f"\n--- part {idx}: function_response ---\n{_dump_json(function_response)}")
            continue
        pieces.append(f"\n--- part {idx}: raw ---\n{_dump_json(part)}")
    return "\n".join(pieces)


def _request_readable(llm_request: LlmRequest) -> str:
    sections: list[str] = []
    model = getattr(llm_request, "model", None)
    if model:
        sections.append(f"MODEL\n{model}")

    system_instruction = getattr(llm_request, "system_instruction", None)
    if system_instruction is not None:
        sections.append("SYSTEM / INSTRUCTION\n" + _content_to_text(system_instruction))

    contents = getattr(llm_request, "contents", None) or []
    rendered_contents = []
    for idx, content in enumerate(contents, start=1):
        rendered_contents.append(f"### Content {idx}\n{_content_to_text(content)}")
    sections.append("CONVERSATION CONTENTS\n" + ("\n\n".join(rendered_contents) or "[none]"))

    tools = getattr(llm_request, "tools", None)
    if tools:
        sections.append("TOOLS / DECLARATIONS\n" + _dump_json(tools))

    config = getattr(llm_request, "config", None)
    if config is not None:
        sections.append("MODEL CONFIG\n" + _dump_json(config))

    separator = "\n\n" + ("=" * 80) + "\n\n"
    return "\n\n" + separator.join(sections) + "\n"


def _response_readable(llm_response: LlmResponse) -> str:
    sections: list[str] = []
    content = getattr(llm_response, "content", None)
    if content is not None:
        sections.append("CONTENT\n" + _content_to_text(content))

    for attr in ("partial", "turn_complete", "error_code", "error_message"):
        if hasattr(llm_response, attr):
            value = getattr(llm_response, attr)
            if value not in (None, "", False):
                sections.append(f"{attr.upper()}\n{value}")

    if not sections:
        sections.append("RAW RESPONSE\n" + _dump_json(llm_response))

    separator = "\n\n" + ("=" * 80) + "\n\n"
    return "\n\n" + separator.join(sections) + "\n"


def _ensure_html(root: Path) -> Path:
    html_path = root / "index.html"
    if html_path.exists():
        return html_path
    page = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Generic Context Window Inspector</title>
  <style>
    body { font-family: Segoe UI, Arial, sans-serif; margin: 24px; color: #172033; background: #f7f9fc; }
    h1 { margin-bottom: 4px; }
    .subtle { color: #5f6b7a; margin-top: 0; }
    section { background: white; border: 1px solid #d7deea; border-radius: 8px; margin: 16px 0; padding: 16px; }
    h2 { font-size: 16px; margin: 0 0 10px; }
    dl { display: grid; grid-template-columns: max-content 1fr; gap: 4px 12px; font-size: 13px; }
    dt { color: #556171; font-weight: 600; }
    dd { margin: 0; }
    details { margin-top: 10px; }
    summary { cursor: pointer; font-weight: 600; color: #123b7a; }
    pre { white-space: pre-wrap; overflow-wrap: anywhere; background: #0f172a; color: #e5e7eb; border-radius: 6px; padding: 12px; font-size: 12px; line-height: 1.4; }
    code { font-size: 12px; }
  </style>
</head>
<body>
  <h1>Generic Context Window Inspector</h1>
  <p class="subtle">Exact ADK model requests and responses captured during this benchmark run.</p>
"""
    _write_text(html_path, page)
    return html_path


def _file_block(root: Path, label: str, rel_path: str | None) -> str:
    if not rel_path:
        return ""
    path = root / rel_path
    try:
        content = path.read_text(encoding="utf-8")
    except Exception as exc:
        content = f"[could not read {rel_path}: {exc}]"
    return (
        f"<details><summary>{html.escape(label)}: "
        f"<code>{html.escape(rel_path)}</code></summary>"
        f"<pre>{html.escape(content)}</pre></details>"
    )


def _append_html(root: Path, event: dict[str, Any]) -> None:
    html_path = _ensure_html(root)
    title = (
        f"Call {event.get('call_id', '?')}: {event.get('kind', 'event')} | "
        f"{event.get('timestamp', '')}"
    )
    pieces = [
        "<section>",
        f"<h2>{html.escape(title)}</h2>",
        "<dl>",
    ]
    for key in ("scenario", "difficulty", "seed", "agent", "architecture"):
        value = event.get(key)
        if value not in (None, ""):
            pieces.append(f"<dt>{html.escape(key)}</dt><dd>{html.escape(str(value))}</dd>")
    pieces.append("</dl>")
    pieces.append(_file_block(root, "Readable request/context input", event.get("input_file")))
    pieces.append(_file_block(root, "Raw request JSON", event.get("request_file")))
    pieces.append(_file_block(root, "Readable model output", event.get("output_file")))
    pieces.append(_file_block(root, "Raw response JSON", event.get("response_file")))
    pieces.append("</section>")
    with html_path.open("a", encoding="utf-8") as f:
        f.write("\n".join(piece for piece in pieces if piece))
        f.write("\n")


def _append_index(root: Path, event: dict[str, Any]) -> None:
    with (root / "index.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")


def _event_meta(call_id: int, kind: str, run_meta: dict[str, Any] | None = None) -> dict[str, Any]:
    event = {
        "timestamp": datetime.now().isoformat(),
        "kind": kind,
        "call_id": call_id,
    }
    if run_meta:
        event.update(_jsonable(run_meta))
    return event


def record_context_request(
    callback_context: CallbackContext,
    llm_request: LlmRequest,
    *,
    trace_dir: Path,
    run_meta: dict[str, Any] | None = None,
) -> None:
    """ADK before_model callback that records the exact outgoing LLM request."""
    if trace_dir is None:
        return
    try:
        root = Path(trace_dir)
        root.mkdir(parents=True, exist_ok=True)
        state = callback_context.state
        with _LOCK:
            call_id = int(state.get("context_trace_next_call_id", 0)) + 1
            state["context_trace_next_call_id"] = call_id
            state["context_trace_call_id"] = call_id

        stem = f"call_{call_id:04d}"
        request_file = f"{stem}_request.json"
        input_file = f"{stem}_input.txt"
        _write_text(root / request_file, _dump_model_json(llm_request))
        _write_text(root / input_file, _request_readable(llm_request))
        event = _event_meta(call_id, "request", run_meta)
        event.update({"request_file": request_file, "input_file": input_file})
        _append_index(root, event)
        _append_html(root, event)
    except Exception as exc:
        logger.warning("Context trace request write failed: %s", exc)


def record_context_response(
    callback_context: CallbackContext,
    llm_response: LlmResponse,
    *,
    trace_dir: Path,
    run_meta: dict[str, Any] | None = None,
) -> None:
    """ADK after_model callback that records the incoming LLM response."""
    if trace_dir is None:
        return
    try:
        root = Path(trace_dir)
        root.mkdir(parents=True, exist_ok=True)
        call_id = int(callback_context.state.get("context_trace_call_id", 0))
        if call_id <= 0:
            with _LOCK:
                call_id = int(callback_context.state.get("context_trace_next_call_id", 0)) + 1
                callback_context.state["context_trace_next_call_id"] = call_id

        stem = f"call_{call_id:04d}"
        response_file = f"{stem}_response.json"
        output_file = f"{stem}_output.txt"
        _write_text(root / response_file, _dump_model_json(llm_response))
        _write_text(root / output_file, _response_readable(llm_response))
        event = _event_meta(call_id, "response", run_meta)
        event.update({"response_file": response_file, "output_file": output_file})
        _append_index(root, event)
        _append_html(root, event)
    except Exception as exc:
        logger.warning("Context trace response write failed: %s", exc)
