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
import sys
import threading
import urllib.error
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

PACK_DIR = Path(__file__).resolve().parents[1]


def _find_repo_root(start: Path) -> Path:
    for parent in (start, *start.parents):
        if (parent / ".git").exists() or (parent / "scripts" / "evolve").is_dir():
            return parent
    return start.parents[2] if len(start.parents) > 2 else start.parent


REPO_ROOT = _find_repo_root(PACK_DIR)
_SCRIPTS_DIR = str(Path(__file__).resolve().parents[4] / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
from eval_bench import runner, stats as _stats, tasks as _tasks  # noqa: E402

RUNNER_VERSION = runner.RUNNER_VERSION
SCORE_VERSION = "qa-rubric-v1"
DEFAULT_TEMPERATURE = runner.DEFAULT_TEMPERATURE  # fixed so the same model produces comparable answers across runs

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


ContestantResult = runner.ContestantResult


def run_openai_api_contestant(
    task: dict[str, Any],
    *,
    model: str,
    api_base: str,
    api_key: str,
    no_system_prompt: bool = False,
    timeout_s: int = 300,
    temperature: float | None = DEFAULT_TEMPERATURE,
    seed: int | None = None,
) -> ContestantResult:
    """Query any OpenAI-compatible model/API contestant with the pure question text (shared runner)."""
    return runner.openai_contestant(
        str(task["prompt"]),
        model=model,
        api_base=api_base,
        api_key=api_key,
        system_prompt=None if no_system_prompt else NEUTRAL_SYSTEM_PROMPT,
        temperature=temperature,
        seed=seed,
        timeout_s=float(timeout_s),
    )


def run_cmd_contestant(
    task: dict[str, Any],
    *,
    cmd: str,
    cmd_json: bool = False,
    timeout_s: int = 900,
    trace_path: Path | None = None,
    model_id: str = "",
) -> ContestantResult:
    """Run any external CLI contestant by piping question text (or JSON) to stdin (shared runner)."""
    payload = (
        json.dumps(
            {"id": task["id"], "question": task["prompt"], "asof_cutoff_utc": task.get("asof_cutoff_utc")},
            ensure_ascii=False,
        )
        if cmd_json
        else str(task["prompt"])
    )
    return runner.cmd_contestant(
        payload,
        cmd=cmd,
        timeout_s=float(timeout_s),
        trace_path=trace_path,
        env_extra={"EVAL_MODEL_ID": model_id},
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
    body = runner.call_chat_completions(
        judge_base,
        judge_key,
        {
            "model": judge_model,
            **runner.sampling_params(0.0, None),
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


QA_RESOLVE_THRESHOLD = 8.0  # 与 run_task 联合表的二进制解读一致


def _record_resolved(rec: dict[str, Any]) -> bool | None:
    explicit = rec.get("resolved")
    if isinstance(explicit, bool):
        return explicit
    grade = rec.get("grade")
    if isinstance(grade, dict):
        raw = grade.get("score")
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return float(raw) >= QA_RESOLVE_THRESHOLD
    return None


def summarize_records(
    records: list[dict[str, Any]],
    *,
    run_name: str,
    split: str,
    backend: str,
) -> dict[str, Any]:
    """Aggregate execution and optional rubric-score statistics overall, by domain, and by style.

    `n` 与分数统计排除 `measurement_failed` 的记录；另记 `measurement_failed_n` 与
    `judge_error_n`（评委失败，`grade` 为 `{"error": ...}`），并给出 resolve 比例的
    Wilson 95% 区间与 `small_sample`（分母小于 10）。
    """

    def _agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
        measurement_failed_n = sum(1 for r in rows if r.get("measurement") == "measurement_failed")
        judge_error_n = sum(
            1
            for r in rows
            if isinstance(r.get("grade"), dict) and r["grade"].get("error")
        )
        rows = [r for r in rows if r.get("measurement") != "measurement_failed"]
        n = len(rows)
        scores = [
            float(r["grade"]["score"])
            for r in rows
            if isinstance(r.get("grade"), dict) and "score" in r["grade"]
        ]
        resolved_flags = [_record_resolved(r) for r in rows]
        judged = [v for v in resolved_flags if v is not None]
        resolved_n = sum(1 for v in judged if v)
        resolve_denominator = len(judged)
        resolve_rate = round(resolved_n / resolve_denominator, 4) if resolve_denominator else None
        return {
            "n": n,
            "measurement_failed_n": measurement_failed_n,
            "judge_error_n": judge_error_n,
            "ok": sum(1 for r in rows if r["exit_code"] == 0 and r["answer_chars"] > 0),
            "avg_elapsed_s": round(sum(float(r["elapsed_s"]) for r in rows) / n, 2) if n else 0.0,
            "avg_score": round(sum(scores) / len(scores), 3) if scores else None,
            "resolved_n": resolved_n,
            "resolve_denominator": resolve_denominator,
            "resolve_rate": resolve_rate,
            "resolve_ci95": (
                _stats.wilson_ci95(resolved_n, resolve_denominator) if resolve_denominator else None
            ),
            "small_sample": n < 10,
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
    if args.backend == "mock":
        ok = True
        print("mock_smoke_ok=True")
    elif args.backend == "cmd":
        smoke_cmd = args.cmd or f"{shlex.quote(sys.executable)} -c 'import sys; sys.stdout.write(sys.stdin.read())'"
        dummy = {"id": "PREFLIGHT-SMOKE", "prompt": "PREFLIGHT_OK", "asof_cutoff_utc": None}
        res = run_cmd_contestant(dummy, cmd=smoke_cmd, cmd_json=args.cmd_json, timeout_s=15)
        ok = res.exit_code == 0 and bool(res.answer)
        print(f"cmd_smoke_exit={res.exit_code} answer_len={len(res.answer)}")
    else:
        api_base = args.api_base or os.environ.get("CONTESTANT_BASE_URL") or ""
        api_key = args.api_key or os.environ.get("CONTESTANT_API_KEY") or ""
        model_identity = args.model or args.model_id
        ok = bool(api_base and api_key and model_identity)
        print(f"openai_api_base_configured={bool(api_base)} api_key_configured={bool(api_key)} model={model_identity!r}")
    print(f"PREFLIGHT_STATUS={'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


def build_run_meta(
    *,
    model: str,
    temperature: float | None,
    judge_model: str,
    system_prompt: str | None,
    tasks: list[dict[str, Any]],
    pack_dir: Path,
    seed: int | None = None,
    arm: str = "bare",
    sandbox: str = "none",
    task_id: str | None = None,
    cmd: str | None = None,
    contestant_backend: str = "cmd",
    model_id: str | None = None,
) -> dict[str, Any]:
    """Collect everything needed to decide later whether two runs are comparable."""
    h = hashlib.sha256()
    for task in sorted(tasks, key=lambda t: str(t["id"])):
        h.update(f"{task['id']}:{hashlib.sha256(str(task['prompt']).encode('utf-8')).hexdigest()}\n".encode("utf-8"))
    task_fields = _tasks.run_meta_task_fields(pack_dir, arm=arm, task_id=task_id)
    return {
        "runner_version": RUNNER_VERSION,
        "score_version": SCORE_VERSION,
        "contestant_backend": contestant_backend,
        "model_id": model_id if model_id is not None else model,
        "dataset": "expert-qa-v1",
        "contestant_backend_model": model,
        "temperature": temperature,
        "seed": seed,
        "judge_models": [judge_model] if judge_model else [],
        "system_prompt_sha256": hashlib.sha256((system_prompt or "").encode("utf-8")).hexdigest(),
        "pack_sha256": h.hexdigest(),
        "sleuth_commit": runner.git_head(REPO_ROOT),
        "sandbox": sandbox,
        "created_at": runner.now_iso(),
        "task_id": task_fields["task_id"],
        "arm": arm,
        "env_arm": task_fields["env_arm"],
        "case_ids_sha256": _tasks.case_ids_sha256(str(t["id"]) for t in tasks),
        "scorers": task_fields["scorers"],
        "task_fingerprint": task_fields["task_fingerprint"],
        "kb_digest": _tasks.kb_digest(REPO_ROOT),
        "strip_set_sha256": _tasks.strip_set_sha256(),
        "cmd_sha256": hashlib.sha256(cmd.encode("utf-8")).hexdigest() if cmd else None,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Contestant-agnostic evaluation runner for Ascend-Expert-QA.")
    parser.add_argument("--pack-dir", type=Path, default=PACK_DIR)
    parser.add_argument("--split", choices=["dev", "ood", "mini-dev"], default="mini-dev")
    parser.add_argument("--mini-dev", action="store_true", help="Alias for --split mini-dev.")
    parser.add_argument("--backend", choices=["cmd", "openai-api", "mock"], default="cmd")
    parser.add_argument("--ids", default=None, help="Comma-separated subset of task IDs.")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--timeout-s", type=int, default=900)
    parser.add_argument("--cmd", default=None, help="CLI command string for --backend=cmd.")
    parser.add_argument("--cmd-json", action="store_true", help="Pipe JSON payload on stdin instead of plain text.")
    parser.add_argument("--model", default=os.environ.get("CONTESTANT_MODEL", ""), help="Model name for openai-api.")
    parser.add_argument(
        "--model-id",
        default="",
        help="Explicit contestant model identity for --backend=cmd; omitted records unknown and refuses compare.",
    )
    parser.add_argument("--sandbox", default="none", help="Sandbox label recorded in run_meta (default none).")
    parser.add_argument("--arm", choices=("bare",), default="bare", help="Evaluation arm; expert-qa only supports bare.")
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
    parser.add_argument("--seed", type=int, default=None, help="Sampling seed for the contestant model (default: not sent).")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for running and optionally grading Ascend-Expert-QA splits."""
    args = _build_parser().parse_args(argv)
    if args.mini_dev:
        args.split = "mini-dev"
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
    if args.backend == "openai-api" and not (api_base and api_key and (args.model or args.model_id)):
        print("--api-base, --api-key, and --model (or --model-id / CONTESTANT_* env vars) are required.", file=sys.stderr)
        return 2

    judge_base = args.judge_base or os.environ.get("QA_JUDGE_BASE_URL") or api_base
    judge_key = args.judge_key or os.environ.get("QA_JUDGE_API_KEY") or api_key
    if args.judge and not (judge_base and judge_key and args.judge_model):
        print("--judge requires --judge-model and judge API credentials (QA_JUDGE_*).", file=sys.stderr)
        return 2

    run_name = args.run_name or f"{args.split}-{args.backend}-{runner.now_iso()[:19].replace('-', '').replace(':', '')}Z"
    default_root = REPO_ROOT / "eval-reports" / "bench" / runner.now_iso()[:10]
    try:
        run_dir = runner.open_run_dir(default_root, f"expert-qa-v1-{run_name}", out_dir=args.out_dir, append=args.append)
    except SystemExit as exc:
        return int(exc.code or 2)
    results_jsonl = run_dir / "results.jsonl"
    temperature: float | None = None if args.temperature < 0 else args.temperature
    system_prompt = None if args.no_system_prompt or args.backend == "cmd" else NEUTRAL_SYSTEM_PROMPT
    cmd_sha_source = args.cmd if args.backend == "cmd" and args.cmd else None
    if args.backend == "openai-api":
        model_identity = args.model or args.model_id or "unknown"
        backend_model = args.model or "unknown"
    elif args.backend == "cmd":
        model_identity = args.model_id or "unknown"
        backend_model = args.model_id or "unknown"
    else:
        model_identity = args.model_id or "mock"
        backend_model = args.model_id or "mock"
    run_meta = build_run_meta(
        model=backend_model,
        temperature=temperature if args.backend == "openai-api" else None,
        judge_model=args.judge_model if args.judge else "",
        seed=args.seed,
        system_prompt=system_prompt,
        tasks=tasks,
        pack_dir=args.pack_dir,
        arm=args.arm,
        sandbox=args.sandbox,
        cmd=cmd_sha_source,
        contestant_backend=args.backend,
        model_id=model_identity,
    )
    run_meta_sha = runner.write_run_meta(run_dir, run_meta)
    sealed = args.split == "ood"
    env_arm = run_meta["env_arm"]
    trace_requirement = runner.trace_requirement(env_arm, args.arm)

    records: list[dict[str, Any]] = []
    usage_map: dict[str, dict[str, Any]] = {}
    write_lock = threading.Lock()

    def _run_one(task: dict[str, Any]) -> dict[str, Any]:
        tid = str(task["id"])
        trace_candidate = (run_dir / "traces" / f"{tid}.yaml") if args.backend == "cmd" else None
        if args.backend == "mock":
            res = ContestantResult(answer="MOCK_ANSWER", exit_code=0, elapsed_s=0.0)
        elif args.backend == "cmd":
            res = run_cmd_contestant(
                task,
                cmd=args.cmd,
                cmd_json=args.cmd_json,
                timeout_s=args.timeout_s,
                trace_path=trace_candidate,
                model_id=args.model_id,
            )
        else:
            res = run_openai_api_contestant(
                task,
                model=model_identity,
                api_base=api_base,
                api_key=api_key,
                no_system_prompt=args.no_system_prompt,
                timeout_s=args.timeout_s,
                temperature=temperature,
                seed=args.seed,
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

        trace_path = runner.existing_trace_path(trace_candidate)
        trace_text = trace_candidate.read_text(encoding="utf-8", errors="ignore") if trace_path and trace_candidate else None
        usage = runner.collect_backend_usage(args.backend, res, trace_path=trace_candidate).as_dict()
        required_trace_missing = trace_requirement == "required" and trace_path is None
        measurement, flags = runner.classify_measurement(
            res,
            budget=env_arm.get("budget"),
            required_trace_missing=required_trace_missing,
            trace_text=trace_text,
            usage=usage,
            backend_kind=args.backend,
        )
        if measurement == "valid" and not res.answer.strip() and "budget_exhausted" not in flags:
            flags = [*flags, "blank"]
        if isinstance(grade, dict) and grade.get("error"):
            measurement, flags = runner.merge_measurement(measurement, flags, "measurement_failed", [])

        rec: dict[str, Any] = {
            "id": tid,
            "run_meta_sha256": run_meta_sha,
            "arm": args.arm,
            "env": env_arm,
            "task_fingerprint": run_meta["task_fingerprint"],
            "sleuth_commit": run_meta["sleuth_commit"],
            "kb_digest": run_meta["kb_digest"],
            "strip_set_sha256": run_meta["strip_set_sha256"],
            "scorers": run_meta["scorers"],
            "judge_models": run_meta["judge_models"],
            "trace_path": trace_path,
            "usage": usage,
            "measurement": measurement,
            "flags": flags,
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
            usage_map[tid] = usage
            runner.write_jsonl(results_jsonl, [rec])
            score_str = f" score={grade['score']:.2f}" if isinstance(grade, dict) and "score" in grade else ""
            extra = "" if sealed else f" subtopic={task['subtopic']}"
            print(f"  [done] {tid}{extra} exit={res.exit_code} t={res.elapsed_s:.1f}s{score_str}", flush=True)
        return rec

    with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
        futs = [pool.submit(_run_one, task) for task in tasks]
        records.extend(fut.result() for fut in as_completed(futs))

    runner.write_usage(run_dir, usage_map)
    summary = summarize_records(records, run_name=run_name, split=args.split, backend=args.backend)
    summary["run_meta"] = run_meta
    runner.write_json(run_dir / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
