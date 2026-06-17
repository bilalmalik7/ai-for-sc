#!/usr/bin/env python3
"""
ReportEvaluatorAgent.py
-----------------------
実行後レポート評価 & チートシート自動更新エージェント。

ゲームプレイエージェント（HypothesizerAgent等）とは完全に独立した
分析専用スクリプト。実行後に最新レポートを読み込み、LLMで失敗を診断し、
チートシートへの追記・修正案を提示して自動適用する。

使用例:
    python agents/ReportEvaluatorAgent.py --lmstudio --dry-run
    python agents/ReportEvaluatorAgent.py --academiccloud --model gpt-oss-120b
    python agents/ReportEvaluatorAgent.py --report-dir result/TutorialTask_xxx --auto
"""

import os
import sys
import re
import json
import time
import difflib
import argparse
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

import openai
try:
    import google.generativeai as genai
    GEMINI_AVAILABLE = True
except ImportError:
    GEMINI_AVAILABLE = False

try:
    import tiktoken
    _encoding = tiktoken.get_encoding("cl100k_base")
    def count_tokens(text: str) -> int:
        return len(_encoding.encode(text))
except ImportError:
    def count_tokens(text: str) -> int:
        return len(text) // 4  # rough fallback

# ─── Global config ────────────────────────────────────────────────────────────

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS_DIR = os.path.join(BASE_DIR, "result")
CHEATSHEETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cheatsheets")
DEFAULT_CHEATSHEET = os.path.join(CHEATSHEETS_DIR, "tutorial_cheat_guide.md")
CHANGELOG_PATH = os.path.join(CHEATSHEETS_DIR, "CHANGELOG.md")

COOLDOWN_MINUTES = 30   # 連続更新防止: 最終更新から何分以内なら書き込みをスキップ
MAX_HISTORY_TOKENS = 8000
HISTORY_HEAD_STEPS = 25
HISTORY_TAIL_STEPS = 25

# LLM globals
USE_GEMINI = False
USE_LM_STUDIO = False
USE_ACADEMIC_CLOUD = False
OPENAI_MODEL_TO_USE = "gpt-oss-120b"
TOTAL_TOKENS_SENT = 0
TOTAL_TOKENS_RECEIVED = 0
TOTAL_COST_SENT = 0.0
TOTAL_COST_RECEIVED = 0.0

modelCostsPerToken = {
    "gpt-4o": {"send": 5.0/1e6, "receive": 15.0/1e6},
    "gpt-4o-mini": {"send": 0.15/1e6, "receive": 0.60/1e6},
    "gpt-4o-2024-05-13": {"send": 5.0/1e6, "receive": 15.0/1e6},
    "gpt-3.5-turbo-0125": {"send": 0.5/1e6, "receive": 1.5/1e6},
    "gpt-oss-120b": {"send": 5.0/1e6, "receive": 15.0/1e6},
    "gemini-1.5-pro": {"send": 1.25/1e6, "receive": 5.0/1e6},
    "gemini-1.5-flash": {"send": 0.075/1e6, "receive": 0.30/1e6},
    "gemini-2.0-flash-exp": {"send": 0.075/1e6, "receive": 0.30/1e6},
    "gemini-2.5-pro": {"send": 1.25/1e6, "receive": 5.0/1e6},
    "gemini-2.5-flash": {"send": 0.075/1e6, "receive": 0.30/1e6},
}


# ─── Data classes ─────────────────────────────────────────────────────────────

@dataclass
class ActionStep:
    step_num: int
    action_name: str
    action_json: dict
    reasoning: str
    result_message: str
    memory: str
    is_error: bool = False

@dataclass
class ReportData:
    task_name: str
    model: str
    score: int
    max_score: int
    normalized_score: float
    total_steps: int
    date: str
    tutorial_steps: dict        # {step_num: {"desc": str, "completed": bool}}
    scorecard: list             # [{"name": str, "completed": bool, "description": str}]
    action_history: list        # list[ActionStep]
    report_path: str
    raw_text: str = ""


# ─── LLM Client ───────────────────────────────────────────────────────────────

def _repair_json_strings(s):
    """Fix unescaped control chars inside JSON string values."""
    result = []
    in_string = False
    escape_next = False
    for ch in s:
        if escape_next:
            result.append(ch)
            escape_next = False
        elif ch == '\\' and in_string:
            result.append(ch)
            escape_next = True
        elif ch == '"':
            in_string = not in_string
            result.append(ch)
        elif in_string and ch == '\n':
            result.append('\\n')
        elif in_string and ch == '\r':
            result.append('\\r')
        elif in_string and ch == '\t':
            result.append('\\t')
        else:
            result.append(ch)
    return ''.join(result)


def extractJSONfromResponse(strIn):
    """HypothesizerAgent2.2.py の extractJSONfromGPT4Response と同じロジック。"""
    if strIn is None:
        return None
    cleaned = re.sub(r'<think>.*?</think>', '', strIn, flags=re.DOTALL).strip()
    if not cleaned:
        cleaned = strIn

    code_block_matches = list(re.finditer(r'```(?:json)?\s*\n(.*?)```', cleaned, re.DOTALL))
    if code_block_matches:
        jsonStr = code_block_matches[-1].group(1).strip()
        try:
            return json.loads(jsonStr)
        except:
            pass
        try:
            return json.loads(_repair_json_strings(jsonStr))
        except:
            pass

    try:
        return json.loads(cleaned)
    except:
        pass

    match = re.search(r'\{.*\}', cleaned, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except:
            pass

    print("[Evaluator] ERROR: Could not parse JSON from LLM response.")
    print("  First 300 chars: " + repr(strIn[:300]))
    return None


def llm_call(client, prompt: str, max_tokens: int = 4000, temperature: float = 0.2) -> str:
    """LLM を呼び出してテキストを返す。コスト計算あり。"""
    global USE_GEMINI, USE_LM_STUDIO, USE_ACADEMIC_CLOUD
    global TOTAL_TOKENS_SENT, TOTAL_TOKENS_RECEIVED, TOTAL_COST_SENT, TOTAL_COST_RECEIVED
    global OPENAI_MODEL_TO_USE

    model = OPENAI_MODEL_TO_USE

    errors = 0
    while errors < 5:
        try:
            if USE_GEMINI and GEMINI_AVAILABLE:
                generation_config = {
                    "temperature": temperature,
                    "max_output_tokens": max_tokens,
                }
                response = client.generate_content(
                    contents=[{"text": prompt}],
                    generation_config=generation_config
                )
                text = response.text
                tok_sent = count_tokens(prompt)
                tok_recv = count_tokens(text)
            else:
                messages = [{"role": "user", "content": prompt}]
                api_response = client.chat.completions.create(
                    model=model,
                    messages=messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                )
                text = api_response.choices[0].message.content
                try:
                    tok_sent = api_response.usage.prompt_tokens
                    tok_recv = api_response.usage.completion_tokens
                except:
                    tok_sent = count_tokens(prompt)
                    tok_recv = count_tokens(text)

            TOTAL_TOKENS_SENT += tok_sent
            TOTAL_TOKENS_RECEIVED += tok_recv

            cost_sent = modelCostsPerToken.get(model, {"send": 5e-6})["send"]
            cost_recv = modelCostsPerToken.get(model, {"receive": 15e-6})["receive"]
            TOTAL_COST_SENT = round(TOTAL_TOKENS_SENT * cost_sent, 4)
            TOTAL_COST_RECEIVED = round(TOTAL_TOKENS_RECEIVED * cost_recv, 4)
            print(f"[LLM] tokens sent={tok_sent} recv={tok_recv}  cumulative cost=${TOTAL_COST_SENT + TOTAL_COST_RECEIVED:.4f}")
            return text

        except KeyboardInterrupt:
            sys.exit(1)
        except SystemExit:
            sys.exit(1)
        except Exception as e:
            print(f"[LLM] ERROR: {e}")
            errors += 1
            if errors < 5:
                print("[LLM] Retrying in 5s...")
                time.sleep(5)

    print("[LLM] FATAL: Too many errors. Exiting.")
    sys.exit(1)


def build_client(args):
    """argparse の結果から LLM クライアントを構築する。"""
    global USE_GEMINI, USE_LM_STUDIO, USE_ACADEMIC_CLOUD, OPENAI_MODEL_TO_USE
    OPENAI_MODEL_TO_USE = args.model

    if args.gemini:
        USE_GEMINI = True
        if not GEMINI_AVAILABLE:
            print("[Evaluator] ERROR: google-generativeai not installed.")
            sys.exit(1)
        api_key = os.environ.get("GEMINI_API_KEY", "")
        genai.configure(api_key=api_key)
        return genai.GenerativeModel(args.model)

    if args.lmstudio:
        USE_LM_STUDIO = True
        base_url = getattr(args, 'lmstudio_url', 'http://localhost:1234/v1')
        return openai.OpenAI(base_url=base_url, api_key="lm-studio")

    if args.academiccloud:
        USE_ACADEMIC_CLOUD = True
        api_key = os.environ.get("OPENAI_API_KEY", "")
        base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
        return openai.OpenAI(api_key=api_key, base_url=base_url)

    # デフォルト: OpenAI
    api_key = os.environ.get("OPENAI_API_KEY", "")
    return openai.OpenAI(api_key=api_key)


# ─── Report Discoverer ────────────────────────────────────────────────────────

class ReportDiscoverer:
    def __init__(self, results_dir: str = RESULTS_DIR):
        self.results_dir = results_dir

    def find_latest_reports(self, n: int = 1) -> list:
        """result/ 直下のサブディレクトリを mtime で降順ソートし、report.md を含む上位 n 件を返す。"""
        entries = []
        try:
            with os.scandir(self.results_dir) as it:
                for entry in it:
                    if entry.is_dir():
                        report_path = os.path.join(entry.path, "report.md")
                        if os.path.isfile(report_path):
                            entries.append((entry.stat().st_mtime, report_path))
        except FileNotFoundError:
            print(f"[Evaluator] ERROR: results dir not found: {self.results_dir}")
            return []

        entries.sort(reverse=True)
        return [path for _, path in entries[:n]]


# ─── Report Parser ────────────────────────────────────────────────────────────

class ReportParser:
    def parse(self, report_path: str) -> ReportData:
        with open(report_path, "r", encoding="utf-8") as f:
            raw = f.read()

        task_name = self._extract(r'\*\*Task\*\*:\s*(.+)', raw) or "Unknown"
        model = self._extract(r'\*\*Model\*\*:\s*(.+)', raw) or "Unknown"
        date = self._extract(r'\*\*Date\*\*:\s*(.+)', raw) or ""
        total_steps = int(self._extract(r'\*\*Total Steps\*\*:\s*(\d+)', raw) or 0)

        # Score: "1/3"
        score_match = re.search(r'\*\*Score\*\*:\s*(\d+)/(\d+)', raw)
        score = int(score_match.group(1)) if score_match else 0
        max_score = int(score_match.group(2)) if score_match else 3
        norm_match = re.search(r'\*\*Normalized Score\*\*:\s*([\d.]+)', raw)
        normalized_score = float(norm_match.group(1)) if norm_match else 0.0

        tutorial_steps = self._parse_tutorial_steps(raw)
        scorecard = self._parse_scorecard(raw)
        action_history = self._parse_action_history(raw)

        return ReportData(
            task_name=task_name,
            model=model,
            score=score,
            max_score=max_score,
            normalized_score=normalized_score,
            total_steps=total_steps,
            date=date,
            tutorial_steps=tutorial_steps,
            scorecard=scorecard,
            action_history=action_history,
            report_path=report_path,
            raw_text=raw,
        )

    def _extract(self, pattern, text):
        m = re.search(pattern, text)
        return m.group(1).strip() if m else None

    def _parse_tutorial_steps(self, raw: str) -> dict:
        """## Tutorial Steps セクションのテーブルをパース。"""
        steps = {}
        section = re.search(r'## Tutorial Steps.*?\n(.*?)(?=\n##|\Z)', raw, re.DOTALL)
        if not section:
            return steps
        for line in section.group(1).splitlines():
            m = re.match(r'\|\s*(\d+)\s*\|\s*([✅❌])\s*\|\s*(.+?)\s*\|', line)
            if m:
                steps[int(m.group(1))] = {
                    "completed": m.group(2) == "✅",
                    "desc": m.group(3).strip()
                }
        return steps

    def _parse_scorecard(self, raw: str) -> list:
        """## Standard Final Scorecard セクションのテーブルをパース。"""
        scorecard = []
        section = re.search(r'## Standard Final Scorecard.*?\n(.*?)(?=\n##|\Z)', raw, re.DOTALL)
        if not section:
            return scorecard
        for line in section.group(1).splitlines():
            m = re.match(r'\|\s*(.+?)\s*\|\s*([✅❌])\s*\|\s*(.+?)\s*\|', line)
            if m and m.group(1) not in ("Subtask", "---"):
                scorecard.append({
                    "name": m.group(1).strip(),
                    "completed": m.group(2) == "✅",
                    "description": m.group(3).strip()
                })
        return scorecard

    def _parse_action_history(self, raw: str) -> list:
        """## Action History セクションを個別ステップにパース。"""
        steps = []
        section_match = re.search(r'## Action History\n(.*)', raw, re.DOTALL)
        if not section_match:
            return steps

        section = section_match.group(1)
        # ステップブロックを分割
        step_blocks = re.split(r'\n### Step (\d+):', section)
        # step_blocks: ['', '1', ' OPEN\n...', '2', ' TELEPORT\n...', ...]

        i = 1
        while i + 1 < len(step_blocks):
            step_num = int(step_blocks[i])
            block_header = step_blocks[i + 1]  # " OPEN\n...\n---\n"
            i += 2

            # アクション名（ヘッダー行から）
            action_name_match = re.match(r'\s*(\S+)', block_header)
            action_name = action_name_match.group(1) if action_name_match else "UNKNOWN"

            # アクション JSON
            json_match = re.search(r'```json\s*\n(.*?)```', block_header, re.DOTALL)
            action_json = {}
            if json_match:
                try:
                    action_json = json.loads(json_match.group(1).strip())
                except:
                    pass

            # LLM の visible rationale. Older reports used slightly different labels.
            reasoning_match = re.search(
                r'\*\*LLM(?:\'s)? (?:Reasoning|Action Explanation)\*\*:\s*\n>\s*(.*?)(?=\n\n|\*\*)',
                block_header,
                re.DOTALL,
            )
            reasoning = reasoning_match.group(1).strip() if reasoning_match else ""

            # Memory
            memory_match = re.search(r'\*\*Memory\*\*:\s*(.*?)(?=\n\n|\*\*|---)', block_header, re.DOTALL)
            memory = memory_match.group(1).strip() if memory_match else ""

            # エラー判定
            is_error = action_name.startswith("ERROR") or "ERROR" in action_name.upper()[:10]

            steps.append(ActionStep(
                step_num=step_num,
                action_name=action_name,
                action_json=action_json,
                reasoning=reasoning,
                result_message="",
                memory=memory,
                is_error=is_error,
            ))

        return steps


# ─── Prompt Pipeline ──────────────────────────────────────────────────────────

class PromptPipeline:
    def __init__(self, client, full_history: bool = False):
        self.client = client
        self.full_history = full_history

    def run(self, report: ReportData, cheat_sheet_content: str) -> dict:
        """3段階分析を実行し、最終パッチ dict を返す。"""
        score_summary = self._build_score_summary(report)
        history_text = self._build_history_text(report)

        print("[Evaluator] Stage 1: Failure Forensics...")
        stage1_prompt = self._stage1_prompt(score_summary, cheat_sheet_content, history_text)
        stage1_raw = llm_call(self.client, stage1_prompt, max_tokens=3000)
        stage1 = extractJSONfromResponse(stage1_raw)
        if stage1 is None:
            print("[Evaluator] Stage 1 failed to produce valid JSON. Aborting.")
            return {}
        print(f"[Evaluator] Stage 1 done. Failure modes found: {len(stage1.get('failure_modes', []))}")

        print("[Evaluator] Stage 2: Rule Audit...")
        stage2_prompt = self._stage2_prompt(stage1, cheat_sheet_content)
        stage2_raw = llm_call(self.client, stage2_prompt, max_tokens=3000)
        stage2 = extractJSONfromResponse(stage2_raw)
        if stage2 is None:
            print("[Evaluator] Stage 2 failed to produce valid JSON. Aborting.")
            return {}
        changes_needed = [r for r in stage2.get("audit_results", []) if r.get("decision") in ("ADD", "MODIFY")]
        print(f"[Evaluator] Stage 2 done. Changes needed: {len(changes_needed)}")

        print("[Evaluator] Stage 3: Patch Generator...")
        stage3_prompt = self._stage3_prompt(stage2, cheat_sheet_content, report.report_path)
        stage3_raw = llm_call(self.client, stage3_prompt, max_tokens=3000)
        stage3 = extractJSONfromResponse(stage3_raw)
        if stage3 is None:
            print("[Evaluator] Stage 3 failed to produce valid JSON. Aborting.")
            return {}
        print(f"[Evaluator] Stage 3 done. Patch version: {stage3.get('patch_version', '?')}")

        return stage3

    def _build_score_summary(self, report: ReportData) -> str:
        lines = [
            f"Task: {report.task_name}",
            f"Model: {report.model}",
            f"Date: {report.date}",
            f"Score: {report.score}/{report.max_score} ({report.normalized_score*100:.1f}%)",
            f"Total Steps: {report.total_steps}",
            "",
            "Scorecard:",
        ]
        for item in report.scorecard:
            status = "✅" if item["completed"] else "❌"
            lines.append(f"  {status} {item['name']}: {item['description']}")
        lines.append("")
        lines.append("Tutorial Steps (15-step):")
        for num, info in report.tutorial_steps.items():
            status = "✅" if info["completed"] else "❌"
            lines.append(f"  Step {num}: {status} {info['desc']}")
        return "\n".join(lines)

    def _build_history_text(self, report: ReportData) -> str:
        steps = report.action_history
        if not steps:
            return "(no action history parsed)"

        if self.full_history:
            selected = steps
        else:
            # 先頭 N + 末尾 N、重複なし
            n = HISTORY_HEAD_STEPS
            head = steps[:n]
            tail = steps[max(n, len(steps) - n):]
            omitted = len(steps) - len(head) - (len(tail) if tail[0].step_num > head[-1].step_num else 0)
            selected = head
            if omitted > 0 and tail and tail[0].step_num > head[-1].step_num:
                selected = head + [None] + tail  # None = sentinel for "..."
            else:
                selected = steps  # short enough

            # Token budget check
            raw = self._steps_to_text(selected)
            if count_tokens(raw) > MAX_HISTORY_TOKENS:
                # さらに削る
                selected = head[:15] + [None] + tail[-10:]

        return self._steps_to_text(selected)

    def _steps_to_text(self, steps) -> str:
        lines = []
        for step in steps:
            if step is None:
                lines.append("\n[... steps omitted for brevity ...]\n")
                continue
            lines.append(f"--- Step {step.step_num}: {step.action_name} ---")
            if step.action_json:
                lines.append(f"Action JSON: {json.dumps(step.action_json)}")
            if step.reasoning:
                lines.append(f"Reasoning: {step.reasoning[:300]}")
            if step.memory:
                lines.append(f"Memory: {step.memory[:200]}")
            lines.append("")
        return "\n".join(lines)

    def _stage1_prompt(self, score_summary: str, cheat_sheet: str, history: str) -> str:
        return f"""You are an expert analyst for the DiscoveryWorld AI benchmark.
A game-playing agent just finished a run. Your job is to identify WHY it failed to complete remaining subtasks.

=== RUN SUMMARY ===
{score_summary}

=== CURRENT CHEAT SHEET (for context) ===
{cheat_sheet}

=== ACTION HISTORY ===
{history}

Analyze the action history and produce a JSON object with these keys:
- "completed_subtasks": list of subtask names that were completed
- "failed_subtasks": list of subtask names that were NOT completed
- "failure_modes": list of objects, each with:
  - "subtask": name of the failed subtask
  - "first_failure_step": step number where the failure pattern started
  - "pattern": what the agent kept doing wrong (concrete, specific)
  - "root_cause": why it failed — was it NOT covered by existing rules, or a rule that was not followed?
  - "relevant_steps": list of step numbers
  - "rule_violated_or_missing": "RULE N — <title>" if existing, or "NEW RULE NEEDED"
- "successful_patterns": list of things the agent did well
- "wasted_steps_estimate": rough number of steps wasted on the failure

Output ONLY the JSON object inside a ```json block.
"""

    def _stage2_prompt(self, stage1: dict, cheat_sheet: str) -> str:
        stage1_json = json.dumps(stage1, ensure_ascii=False, indent=2)
        return f"""You are auditing the tutorial cheat sheet for the DiscoveryWorld agent.
Below is the failure analysis from the latest run, and the current cheat sheet.

=== FAILURE ANALYSIS ===
{stage1_json}

=== CURRENT CHEAT SHEET ===
{cheat_sheet}

For each failure mode, determine:
1. Which existing RULE (0-7) should have prevented it (if any)
2. Decision: "ADD" new rule, "MODIFY" existing rule, or "NO_CHANGE" (agent just didn't follow existing rule)
3. If MODIFY or ADD: draft the exact new rule text in markdown

Output JSON with these keys:
- "audit_results": list of objects, each with:
  - "failure_mode_index": index into failure_modes list (0-based)
  - "existing_rule": "RULE N" or null
  - "decision": "ADD" | "MODIFY" | "NO_CHANGE"
  - "rationale": why you chose this decision
  - "proposed_rule_id": "RULE 8" or existing "RULE N" (only if ADD or MODIFY)
  - "proposed_rule_title": short title (only if ADD or MODIFY)
  - "proposed_rule_body": full markdown text for the rule section (only if ADD or MODIFY)
- "mindset_additions": list of new mindset rule strings to add (empty list if none)
- "quick_reference_additions": list of objects with "situation" and "correct_action" keys (empty if none)

Only propose NEW rules if an existing rule genuinely does not cover the failure.
Prefer MODIFY over ADD when possible to avoid rule bloat.
Output ONLY the JSON object inside a ```json block.
"""

    def _stage3_prompt(self, stage2: dict, cheat_sheet: str, report_path: str) -> str:
        stage2_json = json.dumps(stage2, ensure_ascii=False, indent=2)
        # バージョン番号を現在のチートシートから検出
        version_match = re.search(r'<!-- version:\s*v(\d+)', cheat_sheet)
        current_version = int(version_match.group(1)) if version_match else 1
        next_version = current_version + 1
        rel_report = os.path.relpath(report_path, BASE_DIR)

        return f"""You are generating a precise patch for a cheat sheet markdown file.
Based on the audit below, produce the exact changes needed.

=== AUDIT RESULTS ===
{stage2_json}

=== CURRENT CHEAT SHEET (verbatim) ===
{cheat_sheet}

Produce a JSON patch object with these keys:
- "patch_version": "v{next_version}"
- "timestamp": "{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
- "source_report": "{rel_report}"
- "summary": 1-sentence description of changes made
- "changes": list of change objects, each with:
  - "type": "ADD_RULE" | "MODIFY_RULE" | "ADD_MINDSET" | "ADD_QUICK_REF"
  - "rule_id": e.g. "RULE 8" (for ADD_RULE or MODIFY_RULE)
  - "old_text": null for ADD_RULE, or the EXACT text being replaced for MODIFY_RULE (must match verbatim)
  - "new_text": full new markdown text for the change

Rules for ADD_RULE format:
```
## RULE N — TITLE
> **Error pattern**: ...

- Rule body in bullet points
- Concrete, specific, actionable

---
```

Rules for ADD_MINDSET format: just the bullet text string (without the number prefix).
Rules for ADD_QUICK_REF format: "situation" and "correct_action" as separate fields.

If audit_results has no ADD or MODIFY decisions, output an empty "changes" list.
Output ONLY the JSON object inside a ```json block.
"""


# ─── Cheat Sheet Patcher ──────────────────────────────────────────────────────

class CheatSheetPatcher:
    def apply_patch(self, cheat_sheet_content: str, patch: dict) -> tuple:
        """パッチを適用し、(new_content, unified_diff_str) を返す。"""
        new_content = cheat_sheet_content

        # バージョンヘッダーを更新または追加
        version_line = f"<!-- version: {patch.get('patch_version', 'v?')} | last_updated: {patch.get('timestamp', '')} | source: {patch.get('source_report', '')} -->"
        if re.search(r'<!-- version:', new_content):
            new_content = re.sub(r'<!-- version:.*?-->', version_line, new_content)
        else:
            new_content = version_line + "\n" + new_content

        for change in patch.get("changes", []):
            change_type = change.get("type", "")
            try:
                if change_type == "ADD_RULE":
                    new_content = self._add_rule(new_content, change)
                elif change_type == "MODIFY_RULE":
                    new_content = self._modify_rule(new_content, change)
                elif change_type == "ADD_MINDSET":
                    new_content = self._add_mindset(new_content, change)
                elif change_type == "ADD_QUICK_REF":
                    new_content = self._add_quick_ref(new_content, change)
                else:
                    print(f"[Patcher] Unknown change type: {change_type}")
            except Exception as e:
                print(f"[Patcher] WARNING: Failed to apply {change_type}: {e}")

        diff_lines = list(difflib.unified_diff(
            cheat_sheet_content.splitlines(keepends=True),
            new_content.splitlines(keepends=True),
            fromfile="tutorial_cheat_guide.md (before)",
            tofile="tutorial_cheat_guide.md (after)",
        ))
        diff_str = "".join(diff_lines)
        return new_content, diff_str

    def _add_rule(self, content: str, change: dict) -> str:
        new_text = change.get("new_text", "")
        rule_id = change.get("rule_id", "RULE ?")

        # 重複チェック: 同じ rule_id が既に存在するなら MODIFY に格下げ
        if re.search(rf'## {re.escape(rule_id)}', content):
            print(f"[Patcher] Rule {rule_id} already exists — treating as MODIFY.")
            return self._modify_rule(content, change)

        # ## QUICK REFERENCE の直前に挿入
        if "## QUICK REFERENCE" in content:
            content = content.replace("## QUICK REFERENCE", new_text.rstrip() + "\n\n---\n\n## QUICK REFERENCE")
        else:
            content = content.rstrip() + "\n\n---\n\n" + new_text.rstrip() + "\n"
        return content

    def _modify_rule(self, content: str, change: dict) -> str:
        old_text = change.get("old_text")
        new_text = change.get("new_text", "")
        if old_text and old_text in content:
            return content.replace(old_text, new_text, 1)
        # フォールバック: rule_id でブロックを探して置換
        rule_id = change.get("rule_id", "")
        if rule_id:
            pattern = rf'(## {re.escape(rule_id)}[^\n]*\n)(.*?)(?=\n## |\Z)'
            m = re.search(pattern, content, re.DOTALL)
            if m:
                return content[:m.start()] + new_text + content[m.end():]
        print(f"[Patcher] WARNING: Could not find text to replace for {rule_id}. Skipping.")
        return content

    def _add_mindset(self, content: str, change: dict) -> str:
        new_text = change.get("new_text", "").strip()
        if not new_text:
            return content
        # ## MINDSET RULES セクションの最後の番号付きリスト項目の後に追加
        mindset_section = re.search(r'(## MINDSET RULES.*?\n)((\d+\..+\n?)+)', content, re.DOTALL)
        if mindset_section:
            existing_items = mindset_section.group(2)
            last_num = len(re.findall(r'^\d+\.', existing_items, re.MULTILINE))
            new_item = f"{last_num + 1}. {new_text}\n"
            insert_pos = mindset_section.end(2)
            content = content[:insert_pos] + new_item + content[insert_pos:]
        else:
            content = content.rstrip() + f"\n\n## MINDSET RULES (apply every step)\n1. {new_text}\n"
        return content

    def _add_quick_ref(self, content: str, change: dict) -> str:
        situation = change.get("situation", change.get("new_text", "").split("|")[0].strip())
        correct_action = change.get("correct_action", change.get("new_text", "").split("|")[-1].strip())
        new_row = f"| {situation} | `{correct_action}` |"

        # テーブルの末尾（最後の | ... | 行の後）に追加
        table_match = list(re.finditer(r'^\|.+\|$', content, re.MULTILINE))
        if table_match:
            last_row = table_match[-1]
            insert_pos = last_row.end()
            content = content[:insert_pos] + "\n" + new_row + content[insert_pos:]
        else:
            content = content.rstrip() + f"\n\n{new_row}\n"
        return content

    def show_diff(self, diff_str: str):
        """差分をカラー表示する（ANSI エスケープ）。"""
        if not diff_str:
            print("[Patcher] No changes to show.")
            return
        for line in diff_str.splitlines():
            if line.startswith("+") and not line.startswith("+++"):
                print(f"\033[92m{line}\033[0m")  # green
            elif line.startswith("-") and not line.startswith("---"):
                print(f"\033[91m{line}\033[0m")  # red
            elif line.startswith("@@"):
                print(f"\033[96m{line}\033[0m")  # cyan
            else:
                print(line)

    def confirm_and_write(self, cheat_sheet_path: str, new_content: str, auto: bool) -> bool:
        """確認後（または --auto の場合は即時）書き込む。"""
        if not auto:
            answer = input("\n[Evaluator] Apply these changes? [y/N]: ").strip().lower()
            if answer not in ("y", "yes"):
                print("[Evaluator] Changes discarded.")
                return False

        # バックアップ
        bak_path = cheat_sheet_path + ".bak"
        shutil.copy2(cheat_sheet_path, bak_path)
        print(f"[Evaluator] Backup saved: {bak_path}")

        with open(cheat_sheet_path, "w", encoding="utf-8") as f:
            f.write(new_content)
        print(f"[Evaluator] Cheat sheet updated: {cheat_sheet_path}")
        return True


# ─── Changelog Writer ─────────────────────────────────────────────────────────

class ChangelogWriter:
    def append_entry(self, changelog_path: str, patch: dict, report_paths: list):
        version = patch.get("patch_version", "v?")
        timestamp = patch.get("timestamp", datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
        summary = patch.get("summary", "")
        changes = patch.get("changes", [])
        reports_str = ", ".join(os.path.basename(os.path.dirname(p)) for p in report_paths)

        lines = [
            f"\n## {version} — {timestamp}",
            f"- **Source reports**: {reports_str}",
            f"- **Summary**: {summary}",
            f"- **Changes**: {len(changes)} change(s)",
        ]
        for c in changes:
            lines.append(f"  - {c.get('type', '?')}: {c.get('rule_id', '')} {c.get('proposed_rule_title', '')}")
        entry = "\n".join(lines) + "\n"

        if not os.path.isfile(changelog_path):
            with open(changelog_path, "w", encoding="utf-8") as f:
                f.write("# Cheat Sheet Changelog\n\nAuto-generated by ReportEvaluatorAgent.\n")

        with open(changelog_path, "a", encoding="utf-8") as f:
            f.write(entry)
        print(f"[Evaluator] Changelog updated: {changelog_path}")

    def is_cooldown_active(self, changelog_path: str, minutes: int) -> bool:
        """最終更新から minutes 分以内なら True（連続更新防止）。"""
        if not os.path.isfile(changelog_path):
            return False
        mtime = os.path.getmtime(changelog_path)
        elapsed = (time.time() - mtime) / 60
        return elapsed < minutes


# ─── Git Integration ──────────────────────────────────────────────────────────

def git_stage(paths: list, commit: bool = False, patch: dict = None):
    """ファイルを git add し、必要なら commit する。"""
    try:
        subprocess.run(["git", "add"] + paths, cwd=BASE_DIR, check=True)
        print(f"[Evaluator] git add: {', '.join(os.path.relpath(p, BASE_DIR) for p in paths)}")
        if commit and patch:
            version = patch.get("patch_version", "v?")
            summary = patch.get("summary", "auto-update")
            msg = f"cheatsheet: {version} — {summary}"
            subprocess.run(["git", "commit", "-m", msg], cwd=BASE_DIR, check=True)
            print(f"[Evaluator] git commit: {msg}")
    except subprocess.CalledProcessError as e:
        print(f"[Evaluator] WARNING: git operation failed: {e}")
    except FileNotFoundError:
        print("[Evaluator] WARNING: git not found. Skipping git integration.")


# ─── Main ─────────────────────────────────────────────────────────────────────

def parse_args():
    parser = argparse.ArgumentParser(
        description="ReportEvaluatorAgent — 実行後レポート評価 & チートシート自動更新"
    )
    parser.add_argument("--report-dir", type=str, default=None,
                        help="解析対象ディレクトリ（デフォルト: result/ の最新）")
    parser.add_argument("--n", type=int, default=1,
                        help="直近 N 件のレポートを解析（デフォルト: 1）")
    parser.add_argument("--model", type=str, default="gpt-oss-120b",
                        help="使用 LLM モデル（デフォルト: gpt-oss-120b）")
    parser.add_argument("--academiccloud", action="store_true",
                        help="Academic Cloud エンドポイントを使用")
    parser.add_argument("--lmstudio", action="store_true",
                        help="LM Studio ローカルモデルを使用")
    parser.add_argument("--lmstudio-url", type=str, default="http://localhost:1234/v1",
                        help="LM Studio URL（デフォルト: http://localhost:1234/v1）")
    parser.add_argument("--gemini", action="store_true",
                        help="Gemini API を使用")
    parser.add_argument("--auto", action="store_true",
                        help="確認プロンプトをスキップして自動書き込み")
    parser.add_argument("--dry-run", action="store_true",
                        help="変更内容を表示するだけ（書き込みなし）")
    parser.add_argument("--full-history", action="store_true",
                        help="アクション履歴を切り捨てない（大コンテキストモデル用）")
    parser.add_argument("--cheatsheet", type=str, default=DEFAULT_CHEATSHEET,
                        help="更新対象チートシートのパス")
    parser.add_argument("--no-git", action="store_true",
                        help="git ステージングをスキップ")
    parser.add_argument("--git-commit", action="store_true",
                        help="書き込み後に git commit も実行")
    parser.add_argument("--output-json", type=str, default=None,
                        help="評価 JSON の保存先（デフォルト: <report_dir>/evaluation.json）")
    return parser.parse_args()


def main():
    args = parse_args()

    print("[Evaluator] DiscoveryWorld ReportEvaluatorAgent")
    print(f"[Evaluator] Model: {args.model}")

    # LLM クライアント構築
    client = build_client(args)

    # レポート探索
    if args.report_dir:
        report_path = os.path.join(args.report_dir, "report.md")
        if not os.path.isfile(report_path):
            print(f"[Evaluator] ERROR: report.md not found at {report_path}")
            sys.exit(1)
        report_paths = [report_path]
    else:
        discoverer = ReportDiscoverer()
        report_paths = discoverer.find_latest_reports(n=args.n)
        if not report_paths:
            print(f"[Evaluator] ERROR: No reports found in {RESULTS_DIR}")
            sys.exit(1)

    print(f"[Evaluator] Found {len(report_paths)} report(s):")
    for p in report_paths:
        print(f"  {p}")

    # レポートをパース（複数の場合は最初の1件を主レポートとして使用）
    parser = ReportParser()
    report = parser.parse(report_paths[0])
    print(f"[Evaluator] Score: {report.score}/{report.max_score} ({report.normalized_score*100:.1f}%). Total steps: {report.total_steps}.")

    # チートシート読み込み
    cheat_sheet_path = args.cheatsheet
    if not os.path.isfile(cheat_sheet_path):
        print(f"[Evaluator] ERROR: Cheat sheet not found: {cheat_sheet_path}")
        sys.exit(1)
    with open(cheat_sheet_path, "r", encoding="utf-8") as f:
        cheat_sheet_content = f.read()

    # スコアが満点の場合はスキップ
    if report.score >= report.max_score:
        print("[Evaluator] Score is perfect. No cheat sheet update needed.")
        sys.exit(0)

    # 3段階分析
    pipeline = PromptPipeline(client, full_history=args.full_history)
    patch = pipeline.run(report, cheat_sheet_content)

    if not patch:
        print("[Evaluator] No valid patch produced. Exiting.")
        sys.exit(1)

    # evaluation.json を保存
    output_json_path = args.output_json or os.path.join(os.path.dirname(report_paths[0]), "evaluation.json")
    with open(output_json_path, "w", encoding="utf-8") as f:
        json.dump(patch, f, ensure_ascii=False, indent=2)
    print(f"[Evaluator] Evaluation saved: {output_json_path}")

    # 変更がない場合
    if not patch.get("changes"):
        print("[Evaluator] No changes proposed (agent failure was due to not following existing rules).")
        sys.exit(0)

    # パッチ適用と差分表示
    patcher = CheatSheetPatcher()
    print(f"\n[Evaluator] Proposed changes ({len(patch['changes'])} change(s)):")
    for c in patch["changes"]:
        print(f"  - {c.get('type')}: {c.get('rule_id', '')} {c.get('proposed_rule_title', c.get('new_text', '')[:60])}")

    new_content, diff_str = patcher.apply_patch(cheat_sheet_content, patch)

    print("\n[Evaluator] Diff preview:")
    patcher.show_diff(diff_str)

    if args.dry_run:
        print("\n[Evaluator] --dry-run: no changes written.")
        sys.exit(0)

    # 連続更新防止チェック
    changelog_writer = ChangelogWriter()
    if changelog_writer.is_cooldown_active(CHANGELOG_PATH, COOLDOWN_MINUTES):
        print(f"[Evaluator] Cooldown active ({COOLDOWN_MINUTES}min). Skipping write, evaluation.json already saved.")
        sys.exit(0)

    # 書き込み
    written = patcher.confirm_and_write(cheat_sheet_path, new_content, auto=args.auto)
    if written:
        changelog_writer.append_entry(CHANGELOG_PATH, patch, report_paths)
        if not args.no_git:
            git_stage([cheat_sheet_path, CHANGELOG_PATH], commit=args.git_commit, patch=patch)

    total_cost = TOTAL_COST_SENT + TOTAL_COST_RECEIVED
    print(f"\n[Evaluator] Total cost: ${total_cost:.4f}")
    print("[Evaluator] Done.")


if __name__ == "__main__":
    main()
