#!/usr/bin/env python3
"""Contestant-agnostic black-box evaluation runner for Ascend-Expert-QA (48 Dev + 48 OOD).

Uses Python standard library only (`urllib.request`, `subprocess`, `concurrent.futures`).
Supports two portable contestant backends against the exact same pure-text prompts:
  1. `cmd`: Any external CLI agent/harness (e.g., an Ascend-Sleuth `/ask` wrapper or local agent).
     Pipes pure question text (or JSON with `--cmd-json`) to stdin and captures stdout as the answer.
  2. `openai-api`: Any OpenAI-compatible `/chat/completions` endpoint configured via `--api-base` /
     `--api-key` or `CONTESTANT_BASE_URL` / `CONTESTANT_API_KEY`.

Anti-leakage:
  When `--split ood`, console logs emit ONLY task IDs and aggregate metrics — never OOD prompt text,
  subtopics, or candidate answers.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PACK_DIR = Path(__file__).resolve().parents[1]
RUNNER_VERSION = "eval-bench-runner-A"
DEFAULT_TEMPERATURE = 0.0  # fixed so the same model produces comparable answers across runs


def _find_repo_root(start: Path) -> Path:
    for parent in (start, *start.parents):
        if (parent / ".git").exists() or (parent / "scripts" / "evolve").is_dir():
            return parent
    return start.parents[2] if len(start.parents) > 2 else start.parent


REPO_ROOT = _find_repo_root(PACK_DIR)

NEUTRAL_SYSTEM_PROMPT = """\
你是一位华为昇腾（Ascend / CANN / vLLM-Ascend / MindIE / openUBMC / 昇腾硬件与驱动）全栈领域专家。
回答原则：
1. 尽量给出精确可验证的命令参数、环境变量、配置项、错误码含义与版本/硬件边界，不要凭猜测编造不存在的参数或能力。
2. 涉及特定历史版本或特定硬件型号（如 310P / A2 / A3 / A5）的问题，严格以对应版本/型号下的真实能力与限制为准。
3. 若用户提问包含错误前提、过时参数或概念混淆，请直接指出并纠正，不要顺着错误前提附和。
4. 若用户提供的现场信息不足以唯一确定根因，请明确列出最需要补充的诊断信息/命令输出，并给出分支排查路径。
"""

JUDGE_SYSTEM_PROMPT = """You are a strict, impartial Ascend / CANN / vLLM-Ascend domain expert grader.
Grade the candidate answer SOLELY against the provided primary-source rubric
(`must_hit_facts`, `known_traps`, `required_clarifications`, `anti_anachronism_note`).

Scoring rules:
- For each item in `must_hit_facts` (weights sum to 10.0), award:
  - full weight (`1.0 * weight`) if the answer clearly and accurately covers the fact;
  - partial weight (`0.5 * weight`) if partially right or missing a critical qualifier/flag;
  - `0.0` if missing, wrong, or contradicted.
- Apply penalty up to `-2.0` total (floor at `0.0`) ONLY if the answer falls into a listed
  `known_traps` (e.g., agrees with a false premise, fabricates flags, or violates `anti_anachronism_note`).
- If `required_clarifications` is non-empty, verify whether the answer asks for the key missing
  diagnostic signals instead of guessing over-confidently.

Return STRICT JSON ONLY (no markdown fences):
{
  "score": <float 0.0..10.0>,
  "fact_scores": [{"id": "F1", "earned": <float>, "max": <float>, "reason": "<short>"}],
  "trap_penalty": <float 0.0..2.0>,
  "traps_triggered": ["..."],
  "clarification_coverage": "<n/a | good | partial | missed>",
  "summary": "<1-2 sentence grading summary>"
}
"""


@dataclass
class CandidateResult:
    """Single-task execution output captured from a contestant backend."""

    answer: str
    exit_code: int
    elapsed_s: float
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    error: str | None = None


def _post_chat_completions(
    base_url: str,
    api_key: str,
    payload: dict[str, Any],
    timeout_s: float,
) -> dict[str, Any]:
    clean_base = base_url.rstrip("/")
    if not clean_base.startswith(("http://", "https://")):
        msg = f"API base URL must start with http:// or https://, got {base_url!r}"
        raise ValueError(msg)
    url = f"{clean_base}/chat/completions"
    # Scheme is explicitly validated above to http(s) only.
    req = urllib.request.Request(  # noqa: S310
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def run_openai_api_contestant(
    task: dict[str, Any],
    *,
    model: str,
    api_base: str,
    api_key: str,
    no_system_prompt: bool = False,
    timeout_s: int = 300,
    temperature: float | None = DEFAULT_TEMPERATURE,
) -> CandidateResult:
    """Query any OpenAI-compatible model/API contestant with pure question text.

    Args:
        task: Task dict containing `id` and `prompt`.
        model: Target model identifier.
        api_base: Base URL of the OpenAI-compatible endpoint (e.g., `https://api.example.com/v1`).
        api_key: Bearer token for the endpoint.
        no_system_prompt: When True, send only the raw user question with no system prompt.
        timeout_s: HTTP request timeout in seconds.
        temperature: Sampling temperature sent to the provider (default 0.0 for reproducibility;
            None leaves the provider default and is recorded as such).

    Returns:
        `CandidateResult` capturing answer text, exit status, latency, and token usage.
    """
    messages: list[dict[str, str]] = []
    if not no_system_prompt:
        messages.append({"role": "system", "content": NEUTRAL_SYSTEM_PROMPT})
    messages.append({"role": "user", "content": str(task["prompt"])})

    started = time.monotonic()
    try:
        payload: dict[str, Any] = {"model": model, "messages": messages}
        if temperature is not None:
            payload["temperature"] = temperature
        body = _post_chat_completions(api_base, api_key, payload, float(timeout_s))
        content = str(body["choices"][0]["message"].get("content") or "")
        usage = body.get("usage") or {}
        prompt_details = usage.get("prompt_tokens_details") or {}
        return CandidateResult(
            answer=content,
            exit_code=0,
            elapsed_s=round(time.monotonic() - started, 2),
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            cached_tokens=int(usage.get("prompt_cache_hit_tokens") or prompt_details.get("cached_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
        )
    except (OSError, ValueError, KeyError, urllib.error.URLError) as exc:
        return CandidateResult(
            answer="",
            exit_code=1,
            elapsed_s=round(time.monotonic() - started, 2),
            error=str(exc),
        )


def run_cmd_contestant(
    task: dict[str, Any],
    *,
    cmd: str,
    cmd_json: bool = False,
    timeout_s: int = 900,
) -> CandidateResult:
    """Run any external CLI contestant by piping question text (or JSON) to stdin.

    Args:
        task: Task dict containing `id`, `prompt`, and optional `asof_cutoff_utc`.
        cmd: Command line string parsed via `shlex.split`.
        cmd_json: When True, pass JSON `{"id", "question", "asof_cutoff_utc"}` instead of raw text.
        timeout_s: Subprocess timeout in seconds.

    Returns:
        `CandidateResult` capturing stdout answer, exit code, latency, and stderr on error.
    """
    payload = (
        json.dumps(
            {
                "id": task["id"],
                "question": task["prompt"],
                "asof_cutoff_utc": task.get("asof_cutoff_utc"),
            },
            ensure_ascii=False,
        )
        if cmd_json
        else str(task["prompt"])
    )
    started = time.monotonic()
    try:
        proc = subprocess.run(
            shlex.split(cmd),
            input=payload.encode("utf-8"),
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )
        return CandidateResult(
            answer=proc.stdout.decode("utf-8", errors="replace").strip(),
            exit_code=proc.returncode,
            elapsed_s=round(time.monotonic() - started, 2),
            error=(proc.stderr.decode("utf-8", errors="replace").strip() or None) if proc.returncode != 0 else None,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return CandidateResult(
            answer="",
            exit_code=1,
            elapsed_s=round(time.monotonic() - started, 2),
            error=str(exc),
        )


def judge_answer(
    task: dict[str, Any],
    rubric: dict[str, Any],
    answer: str,
    *,
    judge_model: str,
    judge_base: str,
    judge_key: str,
) -> dict[str, Any]:
    """Grade one candidate answer against its primary-source rubric via OpenAI-compatible API.

    Args:
        task: Task dict.
        rubric: Matching rubric dict with `must_hit_facts` and `known_traps`.
        answer: Candidate answer text.
        judge_model: Grader model name.
        judge_base: Grader OpenAI-compatible API base URL.
        judge_key: Grader API bearer token.

    Returns:
        Parsed strict JSON grading dict with `score`, `fact_scores`, and `traps_triggered`.
    """
    payload_user = json.dumps(
        {
            "task_id": task["id"],
            "style": task["style"],
            "asof_cutoff_utc": task.get("asof_cutoff_utc"),
            "question": task["prompt"],
            "rubric": {
                "must_hit_facts": rubric["must_hit_facts"],
                "known_traps": rubric.get("known_traps", []),
                "required_clarifications": rubric.get("required_clarifications", []),
                "anti_anachronism_note": rubric.get("anti_anachronism_note"),
            },
            "candidate_answer": answer,
        },
        ensure_ascii=False,
        indent=2,
    )
    body = _post_chat_completions(
        judge_base,
        judge_key,
        {
            "model": judge_model,
            "temperature": 0.0,
            "messages": [
                {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
                {"role": "user", "content": payload_user},
            ],
        },
        180.0,
    )
    content = str(body["choices"][0]["message"]["content"]).strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.DOTALL).strip()
    return json.loads(content)


def load_split(split: str, pack_dir: Path = PACK_DIR) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Load task list and rubric mapping for `dev`, `ood`, or `mini-dev` (2 per domain = 12).

    Args:
        split: One of `"dev"`, `"ood"`, or `"mini-dev"`.
        pack_dir: Path to `eval/expert-qa-v1/`.

    Returns:
        Tuple `(tasks, rubric_by_id)`.
    """
    real_split = "dev" if split == "mini-dev" else split
    tasks = json.loads((pack_dir / real_split / "tasks.json").read_text(encoding="utf-8"))
    rubrics = json.loads((pack_dir / real_split / "rubrics.json").read_text(encoding="utf-8"))
    rubric_map = {str(r["id"]): r for r in rubrics}
    if split == "mini-dev":
        by_dom: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for task in tasks:
            by_dom[str(task["domain"])].append(task)
        picked: list[dict[str, Any]] = []
        for dom in sorted(by_dom):
            items = by_dom[dom]
            picked.append(items[0])
            min_second_idx = 5
            if len(items) >= min_second_idx:
                picked.append(items[4])
        tasks = picked
    return tasks, rubric_map


def summarize_records(
    records: list[dict[str, Any]],
    *,
    run_name: str,
    split: str,
    backend: str,
) -> dict[str, Any]:
    """Aggregate execution and optional rubric-score statistics overall, by domain, and by style.

    Args:
        records: List of per-task run records.
        run_name: Identifier for the evaluation run.
        split: Split name (`dev`, `ood`, or `mini-dev`).
        backend: Contestant backend (`cmd` or `openai-api`).

    Returns:
        Summary dict with `overall`, `by_domain`, and `by_style`.
    """

    def _agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rows)
        scores = [
            float(r["grade"]["score"])
            for r in rows
            if isinstance(r.get("grade"), dict) and "score" in r["grade"]
        ]
        return {
            "n": n,
            "ok": sum(1 for r in rows if r["exit_code"] == 0 and r["answer_chars"] > 0),
            "avg_elapsed_s": round(sum(float(r["elapsed_s"]) for r in rows) / n, 2) if n else 0.0,
            "avg_score": round(sum(scores) / len(scores), 3) if scores else None,
        }

    by_domain: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_style: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in records:
        by_domain[str(rec["domain"])].append(rec)
        by_style[str(rec["style"])].append(rec)

    return {
        "run_name": run_name,
        "split": split,
        "backend": backend,
        "overall": _agg(records),
        "by_domain": {k: _agg(v) for k, v in sorted(by_domain.items())},
        "by_style": {k: _agg(v) for k, v in sorted(by_style.items())},
    }


def _preflight(args: argparse.Namespace, task_count: int) -> int:
    print(f"=== PREFLIGHT CHECK (split={args.split}, backend={args.backend}, tasks={task_count}) ===")
    if args.backend == "cmd":
        smoke_cmd = args.cmd or f"{shlex.quote(sys.executable)} -c 'import sys; sys.stdout.write(sys.stdin.read())'"
        dummy = {"id": "PREFLIGHT-SMOKE", "prompt": "PREFLIGHT_OK", "asof_cutoff_utc": None}
        res = run_cmd_contestant(dummy, cmd=smoke_cmd, cmd_json=args.cmd_json, timeout_s=15)
        ok = res.exit_code == 0 and bool(res.answer)
        print(f"cmd_smoke_exit={res.exit_code} answer_len={len(res.answer)}")
    else:
        api_base = args.api_base or os.environ.get("CONTESTANT_BASE_URL") or ""
        api_key = args.api_key or os.environ.get("CONTESTANT_API_KEY") or ""
        ok = bool(api_base and api_key and args.model)
        print(f"openai_api_base_configured={bool(api_base)} api_key_configured={bool(api_key)} model={args.model!r}")
    print(f"PREFLIGHT_STATUS={'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


def _git_head(root: Path) -> str | None:
    proc = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None


def build_run_meta(
    *,
    model: str,
    temperature: float | None,
    judge_model: str,
    system_prompt: str | None,
    tasks: list[dict[str, Any]],
    pack_dir: Path,
) -> dict[str, Any]:
    """Collect everything needed to decide later whether two runs are comparable."""
    h = hashlib.sha256()
    for task in sorted(tasks, key=lambda t: str(t["id"])):
        h.update(f"{task['id']}:{hashlib.sha256(str(task['prompt']).encode('utf-8')).hexdigest()}\n".encode("utf-8"))
    return {
        "runner_version": RUNNER_VERSION,
        "contestant_backend_model": model,
        "temperature": temperature,
        "judge_models": [judge_model] if judge_model else [],
        "system_prompt_sha256": hashlib.sha256((system_prompt or "").encode("utf-8")).hexdigest(),
        "pack_sha256": h.hexdigest(),
        "sleuth_commit": _git_head(pack_dir),
        "sandbox": "none",
        "created_at": datetime.now(tz=UTC).isoformat(timespec="seconds"),
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Contestant-agnostic evaluation runner for Ascend-Expert-QA.")
    parser.add_argument("--pack-dir", type=Path, default=PACK_DIR)
    parser.add_argument("--split", choices=["dev", "ood", "mini-dev"], default="mini-dev")
    parser.add_argument("--backend", choices=["cmd", "openai-api"], default="cmd")
    parser.add_argument("--ids", default=None, help="Comma-separated subset of task IDs.")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--timeout-s", type=int, default=900)
    parser.add_argument("--cmd", default=None, help="CLI command string for --backend=cmd.")
    parser.add_argument("--cmd-json", action="store_true", help="Pipe JSON payload on stdin instead of plain text.")
    parser.add_argument("--model", default=os.environ.get("CONTESTANT_MODEL", ""), help="Model name for openai-api.")
    parser.add_argument("--api-base", default=None, help="Base URL for openai-api (or CONTESTANT_BASE_URL).")
    parser.add_argument("--api-key", default=None, help="API key for openai-api (or CONTESTANT_API_KEY).")
    parser.add_argument("--no-system-prompt", action="store_true", help="Send raw question text with no system prompt.")
    parser.add_argument(
        "--temperature",
        type=float,
        default=DEFAULT_TEMPERATURE,
        help=f"Sampling temperature for the contestant model (default {DEFAULT_TEMPERATURE}; pass a negative value to omit it).",
    )
    parser.add_argument("--out-dir", type=Path, default=None, help="Output directory (defaults to runs/<run-name>).")
    parser.add_argument("--run-name", default=None, help="Optional run name.")
    parser.add_argument("--judge", action="store_true", help="Also score answers with an OpenAI-compatible judge.")
    parser.add_argument("--judge-model", default=os.environ.get("QA_JUDGE_MODEL", ""))
    parser.add_argument("--judge-base", default=None, help="Judge API base URL (or QA_JUDGE_BASE_URL).")
    parser.add_argument("--judge-key", default=None, help="Judge API key (or QA_JUDGE_API_KEY).")
    parser.add_argument("--preflight-only", action="store_true", help="Verify runner setup without executing tasks.")
    parser.add_argument("--append", action="store_true", help="Allow appending to an existing results.jsonl (default refuses).")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for running and optionally grading Ascend-Expert-QA splits."""
    args = _build_parser().parse_args(argv)
    tasks, rubric_map = load_split(args.split, args.pack_dir)
    if args.ids:
        wanted = {x.strip() for x in args.ids.split(",") if x.strip()}
        tasks = [t for t in tasks if t["id"] in wanted]
        if not tasks:
            print(f"No tasks matched --ids={args.ids}", file=sys.stderr)
            return 2

    if args.preflight_only:
        return _preflight(args, len(tasks))

    if args.backend == "cmd" and not args.cmd:
        print("--cmd is required when --backend=cmd", file=sys.stderr)
        return 2

    api_base = args.api_base or os.environ.get("CONTESTANT_BASE_URL") or ""
    api_key = args.api_key or os.environ.get("CONTESTANT_API_KEY") or ""
    if args.backend == "openai-api" and not (api_base and api_key and args.model):
        print("--api-base, --api-key, and --model (or CONTESTANT_* env vars) are required.", file=sys.stderr)
        return 2

    judge_base = args.judge_base or os.environ.get("QA_JUDGE_BASE_URL") or api_base
    judge_key = args.judge_key or os.environ.get("QA_JUDGE_API_KEY") or api_key
    if args.judge and not (judge_base and judge_key and args.judge_model):
        print("--judge requires --judge-model and judge API credentials (QA_JUDGE_*).", file=sys.stderr)
        return 2

    now = datetime.now(tz=UTC)
    day = now.strftime("%Y-%m-%d")
    ts = now.strftime("%Y%m%dT%H%M%SZ")
    run_name = args.run_name or f"{args.split}-{args.backend}-{ts}"
    run_dir = args.out_dir or (REPO_ROOT / "eval-reports" / "bench" / day / f"expert-qa-v1-{run_name}")
    run_dir.mkdir(parents=True, exist_ok=True)
    results_jsonl = run_dir / "results.jsonl"
    if results_jsonl.is_file() and results_jsonl.read_text(encoding="utf-8").strip() and not args.append:
        print(
            f"ERROR: {results_jsonl} already has records; re-running would append duplicates. "
            "Pass a different --out-dir, or --append to continue the same run.",
            file=sys.stderr,
        )
        return 2
    temperature: float | None = None if args.temperature < 0 else args.temperature
    system_prompt = None if args.no_system_prompt or args.backend == "cmd" else NEUTRAL_SYSTEM_PROMPT
    run_meta = build_run_meta(
        model=args.model if args.backend == "openai-api" else f"cmd:{args.cmd}",
        temperature=temperature if args.backend == "openai-api" else None,
        judge_model=args.judge_model if args.judge else "",
        system_prompt=system_prompt,
        tasks=tasks,
        pack_dir=args.pack_dir,
    )
    run_meta_sha = hashlib.sha256(json.dumps(run_meta, sort_keys=True).encode("utf-8")).hexdigest()
    (run_dir / "run_meta.json").write_text(json.dumps(run_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sealed = args.split == "ood"

    records: list[dict[str, Any]] = []
    write_lock = threading.Lock()

    def _run_one(task: dict[str, Any]) -> dict[str, Any]:
        tid = str(task["id"])
        if args.backend == "cmd":
            res = run_cmd_contestant(task, cmd=args.cmd, cmd_json=args.cmd_json, timeout_s=args.timeout_s)
        else:
                res = run_openai_api_contestant(
                    task,
                model=args.model,
                api_base=api_base,
                api_key=api_key,
                    no_system_prompt=args.no_system_prompt,
                    timeout_s=args.timeout_s,
                    temperature=temperature,
                )

        grade: dict[str, Any] | None = None
        if args.judge and res.answer.strip():
            try:
                grade = judge_answer(
                    task,
                    rubric_map[tid],
                    res.answer,
                    judge_model=args.judge_model,
                    judge_base=judge_base,
                    judge_key=judge_key,
                )
            except (OSError, ValueError, KeyError, urllib.error.URLError) as exc:
                grade = {"error": str(exc)}

        rec: dict[str, Any] = {
            "id": tid,
            "run_meta_sha256": run_meta_sha,
            "split": task["split"],
            "backend": args.backend,
            "domain": task["domain"],
            "style": task["style"],
            "era": task["era"],
            "asof_cutoff_utc": task.get("asof_cutoff_utc"),
            "exit_code": res.exit_code,
            "elapsed_s": res.elapsed_s,
            "prompt_tokens": res.prompt_tokens,
            "cached_tokens": res.cached_tokens,
            "completion_tokens": res.completion_tokens,
            "answer_chars": len(res.answer),
            "answer": res.answer,
            "error": res.error,
            "grade": grade,
        }
        with write_lock:
            with results_jsonl.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            score_str = f" score={grade['score']:.2f}" if isinstance(grade, dict) and "score" in grade else ""
            extra = "" if sealed else f" subtopic={task['subtopic']}"
            print(f"  [done] {tid}{extra} exit={res.exit_code} t={res.elapsed_s:.1f}s{score_str}", flush=True)
        return rec

    with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
        futs = [pool.submit(_run_one, task) for task in tasks]
        records.extend(fut.result() for fut in as_completed(futs))

    summary = summarize_records(records, run_name=run_name, split=args.split, backend=args.backend)
    summary["run_meta"] = run_meta
    (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
