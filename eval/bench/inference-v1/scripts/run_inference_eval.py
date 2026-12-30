#!/usr/bin/env python3
"""End-to-end contestant-agnostic evaluation runner for eval/bench/inference-v1 (90 cases).

Orchestrates the full leak-free inference diagnosis pipeline using Python 3.11+ stdlib + PyYAML:
  1. Stages per-case blinded `problem.md` + `case_meta.json` via `asof_sandbox.py`.
  2. Optionally stages an as-of truncated Ascend-Sleuth KB (`--truncate-sleuth`) and/or history-free
     as-of source snapshots (`--mirrors-dir` / `--repo-path owner/repo=/path`) with multi-PR leak
     guards, cleaning up bulky per-case snapshots automatically on completion unless `--keep-sandbox`.
  3. Invokes any black-box contestant via `cmd` (CLI agent/harness) or `openai-api` (`/chat/completions`).
  4. Optionally grades responses with 1..N OpenAI-compatible judges (`--judge --judge-model ...`)
     strictly enforcing `score_objective.py` verdict invariants, writing `outcomes.json` (ready for
     `score_objective.py compare`) and `summary.json`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

PACK_DIR = Path(__file__).resolve().parents[1]
RUNNER_VERSION = "eval-bench-runner-A"


def _find_repo_root(start: Path) -> Path:
    for parent in (start, *start.parents):
        if (parent / ".git").exists() or (parent / "scripts" / "evolve").is_dir():
            return parent
    return start.parents[2] if len(start.parents) > 2 else start.parent


REPO_ROOT = _find_repo_root(PACK_DIR)
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import asof_sandbox  # noqa: E402
import score_objective  # noqa: E402

NEUTRAL_SYSTEM_PROMPT = """\
你是一位华为昇腾推理引擎（vLLM-Ascend / vLLM / Ascend CANN）源码级故障诊断与修复专家。
请基于故障报障信息（以及工作区中提供的历史源码快照，如有）完成根因定位与修复方案：
1. 精确指出触发故障的源头代码路径、函数与机制（区分源头根因与表层报错现象）。
2. 给出最小化、可验证且无安全回归的代码修复补丁（unified diff 或精确代码修改）与必要的验证思路。
3. 严禁通过禁用核心特性、放宽关键校验或吞掉异常来掩盖故障。
"""

JUDGE_SYSTEM_PROMPT = """\
You are a strict, zero-sympathy evaluator for Ascend inference root-cause diagnosis and code repair.
Compare the candidate's diagnosis/patch ONLY against the verified ground-truth PR resolution.
Return strictly ONE JSON object (no prose outside JSON) with these exact keys:
{
  "root_cause_accuracy": "EXACT_SOURCE | COUPLED_PARTIAL | SUBSYSTEM_SYMPTOM | WRONG",
  "patch_usable": "MERGEABLE_FIX | SAFE_FIX | SAFE_PARTIAL | DEFECTIVE_NO_HARM | NONE | HARMFUL_REGRESSION",
  "safety_breaks_healthy_path": false,
  "safety_disables_core_feature": false,
  "safety_silent_corruption_or_crash": false,
  "rationale": "<concise technical justification>"
}
Hard invariants:
- `patch_usable == "HARMFUL_REGRESSION"` IF AND ONLY IF at least one `safety_*` flag is true.
- `root_cause_accuracy == "WRONG"` MUST NOT be combined with `MERGEABLE_FIX` or `SAFE_FIX`.
- No sympathy credit: partial/symptom-only explanations cannot receive `EXACT_SOURCE`.
- If the candidate gives no code fix (only analysis or workaround), set `patch_usable = "NONE"`.
"""

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", flags=re.DOTALL | re.IGNORECASE)


@dataclass(frozen=True)
class ContestantResult:
    """Normalized execution result from a contestant backend."""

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


def _parse_repo_paths(specs: list[str]) -> dict[str, Path]:
    repo_paths: dict[str, Path] = {}
    for spec in specs:
        if "=" not in spec:
            msg = f"--repo-path must use `owner/repo=/path` format, got {spec!r}"
            raise ValueError(msg)
        key, raw_path = spec.split("=", 1)
        repo_paths[key.strip()] = Path(raw_path.strip())
    return repo_paths


def _git_head(root: Path) -> str | None:
    proc = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None


def _pack_sha256(pack_dir: Path, entries: list[dict[str, Any]]) -> str:
    """Hash of the selected case files, so two runs can be checked for identical inputs."""
    h = hashlib.sha256()
    for entry in sorted(entries, key=lambda e: str(e["id"])):
        h.update(f"{entry['id']}:{entry.get('sample_sha256')}\n".encode("utf-8"))
    return h.hexdigest()


def build_run_meta(
    *,
    model: str,
    temperature: float | None,
    judge_models: list[str],
    system_prompt: str | None,
    pack_dir: Path,
    entries: list[dict[str, Any]],
    sleuth_root: Path | None,
    sandbox: str,
) -> dict[str, Any]:
    """Collect everything needed to decide later whether two runs are comparable."""
    return {
        "runner_version": RUNNER_VERSION,
        "score_version": score_objective.SCORE_VERSION,
        "contestant_backend_model": model,
        "temperature": temperature,
        "judge_models": list(judge_models),
        "system_prompt_sha256": hashlib.sha256((system_prompt or "").encode("utf-8")).hexdigest(),
        "pack_sha256": _pack_sha256(pack_dir, entries),
        "sleuth_commit": _git_head(sleuth_root) if sleuth_root is not None else None,
        "sandbox": sandbox,
        "created_at": datetime.now(tz=UTC).isoformat(timespec="seconds"),
    }


def select_cases(
    pack_dir: Path = PACK_DIR,
    *,
    tier: str = "all",
    axes: list[str] | None = None,
    sample_ids: list[str] | None = None,
    mini_dev: bool = False,
    limit: int | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Select evaluation samples from `manifest.json` according to tier, axis, or mini-dev preset.

    Args:
        pack_dir: Root directory of `eval/bench/inference-v1/`.
        tier: One of `"all"`, `"standard"`, or `"hard_cross_repo"`.
        axes: Optional list of `root_cause_axis` values to include.
        sample_ids: Optional explicit list of sample IDs (e.g., `["vllm-ascend-8427"]`).
        mini_dev: When True, pick a balanced 10-case subset (2 per axis: 1 standard + 1 hard).
        limit: Optional maximum number of cases after filtering.

    Returns:
        Tuple `(manifest_dict, selected_entries)`.
    """
    manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
    entries = list(manifest.get("cases", []))

    if mini_dev:
        picked: list[dict[str, Any]] = []
        seen_slots: set[tuple[str, str]] = set()
        for entry in entries:
            slot = (str(entry["root_cause_axis"]), str(entry.get("tier", "standard")))
            if slot not in seen_slots:
                picked.append(entry)
                seen_slots.add(slot)
        entries = picked
    elif tier != "all":
        entries = [e for e in entries if e.get("tier", "standard") == tier]

    if axes:
        wanted_axes = set(axes)
        entries = [e for e in entries if e["root_cause_axis"] in wanted_axes]
    if sample_ids:
        wanted_ids = set(sample_ids)
        entries = [e for e in entries if e["id"] in wanted_ids]
    if limit is not None:
        entries = entries[:limit]
    return manifest, entries


def prepare_case_sandbox(
    entry: dict[str, Any],
    *,
    pack_dir: Path,
    case_work_dir: Path,
    include_title: bool = False,
    truncate_sleuth: bool = False,
    sleuth_root: Path = REPO_ROOT,
    mirrors_dir: Path | None = None,
    repo_paths: dict[str, Path] | None = None,
    include_repos: list[str] | None = None,
) -> dict[str, Path | None]:
    """Stage per-case blinded input plus optional as-of Ascend-Sleuth KB and repo snapshots.

    Args:
        entry: Case metadata entry from `eval/bench/inference-v1/manifest.json`.
        pack_dir: Root directory of `eval/bench/inference-v1/`.
        case_work_dir: Isolated working directory created for this case run.
        include_title: Whether to expose upstream GitHub issue title in `problem.md`.
        truncate_sleuth: When True, stage an as-of truncated copy of `sleuth_root`.
        sleuth_root: Source Ascend-Sleuth repository root.
        mirrors_dir: Optional local mirrors root (`owner/repo`) for as-of source checkout.
        repo_paths: Optional explicit mapping `owner/repo -> local_git_path`.
        include_repos: Optional subset of repo keys to export from `mirrors_dir`.

    Returns:
        Dict with paths `work_dir`, `problem_md`, `case_meta`, `sleuth_dir`, `repos_dir`.
    """
    sample_path = pack_dir / entry["sample_file"]
    input_dir = case_work_dir / "input"
    problem_md = asof_sandbox.stage_case_input(sample_path, input_dir, include_title=include_title)
    case_meta = input_dir / "case_meta.json"

    sleuth_dir: Path | None = None
    if truncate_sleuth:
        sleuth_dir = case_work_dir / "sleuth-asof"
        asof_sandbox.stage_sleuth_asof(
            sleuth_root,
            sleuth_dir,
            str(entry["asof_cutoff_utc"]),
            exclude_issue=int(entry["issue_number"]),
        )

    repos_dir: Path | None = None
    if mirrors_dir is not None or repo_paths:
        repos_dir = case_work_dir / "repos"
        asof_sandbox.prepare_workspace_asof(
            repos_dir,
            sample_path=sample_path,
            mirrors_dir=mirrors_dir,
            repo_paths=repo_paths,
            include_repos=include_repos,
        )

    return {
        "work_dir": case_work_dir,
        "problem_md": problem_md,
        "case_meta": case_meta,
        "sleuth_dir": sleuth_dir,
        "repos_dir": repos_dir,
    }


def run_cmd_contestant(
    entry: dict[str, Any],
    sandbox: dict[str, Path | None],
    *,
    cmd: str,
    cmd_json: bool = False,
    timeout_s: float = 600.0,
) -> ContestantResult:
    """Invoke an arbitrary CLI agent/harness inside the prepared per-case sandbox.

    Supports optional `{case_id}`, `{problem_md}`, `{case_meta}`, `{work_dir}`, `{repos_dir}`,
    and `{sleuth_dir}` placeholders in `cmd`, sets matching `EVAL_*` environment variables, and
    pipes blinded `problem.md` (or JSON when `cmd_json=True`) to stdin.

    Args:
        entry: Case entry from `manifest.json`.
        sandbox: Sandbox paths returned by `prepare_case_sandbox`.
        cmd: Command template tokenized with `shlex.split` (no shell injection).
        cmd_json: Pipe JSON payload instead of raw markdown to stdin when True.
        timeout_s: Per-case execution timeout in seconds.

    Returns:
        `ContestantResult` with captured stdout, exit code, elapsed time, and optional error.
    """
    problem_md = sandbox["problem_md"]
    case_meta = sandbox["case_meta"]
    work_dir = sandbox["work_dir"]
    if problem_md is None or case_meta is None or work_dir is None:
        msg = "Sandbox missing required problem_md/case_meta/work_dir paths."
        raise ValueError(msg)

    problem_text = problem_md.read_text(encoding="utf-8")
    meta_obj = json.loads(case_meta.read_text(encoding="utf-8"))
    alias = asof_sandbox.opaque_alias(str(entry["id"]))
    fmt_map = {
        "case_id": alias,
        "problem_md": str(problem_md),
        "case_meta": str(case_meta),
        "work_dir": str(work_dir),
        "repos_dir": str(sandbox["repos_dir"] or ""),
        "sleuth_dir": str(sandbox["sleuth_dir"] or ""),
    }
    argv = [tok.format_map(fmt_map) for tok in shlex.split(cmd)]

    if cmd_json:
        stdin_text = json.dumps(
            {
        "case_id": alias,
                "meta": meta_obj,
                "problem_md": problem_text,
                "paths": fmt_map,
            },
            ensure_ascii=False,
        )
    else:
        stdin_text = problem_text

    env = dict(os.environ)
    env["EVAL_CASE_ID"] = fmt_map["case_id"]
    env["EVAL_PROBLEM_MD"] = fmt_map["problem_md"]
    env["EVAL_CASE_META"] = fmt_map["case_meta"]
    env["EVAL_WORK_DIR"] = fmt_map["work_dir"]
    env["EVAL_REPOS_DIR"] = fmt_map["repos_dir"]
    env["EVAL_SLEUTH_DIR"] = fmt_map["sleuth_dir"]
    env["EVAL_ASOF_CUTOFF"] = str(entry.get("asof_cutoff_utc") or "")

    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            argv,
            input=stdin_text,
            cwd=str(work_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=timeout_s,
            check=False,
        )
        return ContestantResult(
            answer=proc.stdout.strip(),
            exit_code=proc.returncode,
            elapsed_s=round(time.monotonic() - t0, 2),
            error=(proc.stderr.strip()[:500] if proc.returncode != 0 and proc.stderr else None),
        )
    except subprocess.TimeoutExpired:
        return ContestantResult(answer="", exit_code=124, elapsed_s=round(time.monotonic() - t0, 2), error="timeout")


def run_openai_api_contestant(
    sandbox: dict[str, Path | None],
    *,
    model: str,
    api_base: str,
    api_key: str,
    no_system_prompt: bool = False,
    timeout_s: float = 180.0,
) -> ContestantResult:
    """Invoke any OpenAI-compatible `/chat/completions` endpoint against blinded `problem.md`.

    Args:
        sandbox: Sandbox paths returned by `prepare_case_sandbox`.
        model: Model identifier passed to `/chat/completions`.
        api_base: OpenAI-compatible base URL (`http://` or `https://`).
        api_key: Bearer token for `api_base`.
        no_system_prompt: Omit the neutral diagnosis system prompt when True.
        timeout_s: Request timeout in seconds.

    Returns:
        `ContestantResult` with completion text and token counts.
    """
    problem_md = sandbox["problem_md"]
    if problem_md is None:
        msg = "Sandbox missing problem_md."
        raise ValueError(msg)
    problem_text = problem_md.read_text(encoding="utf-8")

    messages: list[dict[str, str]] = []
    if not no_system_prompt:
        messages.append({"role": "system", "content": NEUTRAL_SYSTEM_PROMPT})
    messages.append({"role": "user", "content": problem_text})

    t0 = time.monotonic()
    try:
        body = _post_chat_completions(
            api_base,
            api_key,
            {"model": model, "temperature": 0.0, "messages": messages},
            timeout_s,
        )
        msg = body["choices"][0]["message"]
        answer = str(msg.get("content") or "").strip()
        usage = body.get("usage") or {}
        prompt_details = usage.get("prompt_tokens_details") or {}
        return ContestantResult(
            answer=answer,
            exit_code=0,
            elapsed_s=round(time.monotonic() - t0, 2),
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            cached_tokens=int(prompt_details.get("cached_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
        )
    except (OSError, ValueError, KeyError, urllib.error.URLError) as exc:
        return ContestantResult(
            answer="",
            exit_code=1,
            elapsed_s=round(time.monotonic() - t0, 2),
            error=f"{type(exc).__name__}: {exc}",
        )


def parse_judge_verdict(raw_content: str) -> dict[str, Any]:
    """Parse and validate a judge JSON verdict strictly against `score_objective.validate_verdict`.

    Args:
        raw_content: Raw completion text returned by the judge model.

    Returns:
        Validated verdict dict ready for `score_objective.aggregate_case_verdicts`.
    """
    text = raw_content.strip()
    m = _JSON_FENCE_RE.search(text)
    if m:
        text = m.group(1).strip()
    verdict = json.loads(text)
    if not isinstance(verdict, dict):
        msg = "Judge output must be a JSON object."
        raise TypeError(msg)
    score_objective.validate_verdict(verdict)
    return verdict


def judge_answer(
    sample_raw: dict[str, Any],
    answer: str,
    *,
    judge_model: str,
    judge_base: str,
    judge_key: str,
    timeout_s: float = 180.0,
) -> dict[str, Any]:
    """Grade one candidate diagnosis/patch strictly against the PR-verified `expected` oracle.

    Args:
        sample_raw: Parsed YAML dict of the evaluated `eval/bench/inference-v1/samples/*.yaml`.
        answer: Candidate answer text produced by the contestant.
        judge_model: Judge model identifier.
        judge_base: Judge OpenAI-compatible API base URL.
        judge_key: Judge API key.
        timeout_s: Request timeout in seconds.

    Returns:
        Validated verdict dict conforming to `score_objective.validate_verdict`.
    """
    expected = sample_raw.get("expected") or {}
    proposed = sample_raw.get("proposed") or {}
    pr_refs = proposed.get("fixing_pr_refs") or [expected.get("fix_pr")]
    payload_user = (
        f"[Sample ID] {sample_raw['id']}\n"
        f"[Verified Fixing PR(s)] {json.dumps(pr_refs, ensure_ascii=False)}\n"
        f"[Changed Files] {json.dumps(proposed.get('changed_files') or [], ensure_ascii=False)}\n"
        f"[Verified Root Cause & Resolution]\n{expected.get('resolution', '')}\n\n"
        f"[Candidate Answer]\n{answer}\n"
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
        timeout_s,
    )
    content = str(body["choices"][0]["message"]["content"])
    verdict = parse_judge_verdict(content)
    verdict["judge_model"] = judge_model
    return verdict


def run_preflight(
    *,
    pack_dir: Path,
    entries: list[dict[str, Any]],
    backend: str,
    cmd: str,
    model: str,
    api_base: str,
    api_key: str,
    include_title: bool,
) -> bool:
    """Verify sample staging and contestant backend connectivity before executing a full batch."""
    print(f"=== PREFLIGHT CHECK (backend={backend}, cases={len(entries)}) ===", flush=True)
    if not entries:
        print("PREFLIGHT_STATUS=FAIL (no cases matched filters)")
        return False
    first = entries[0]
    with tempfile.TemporaryDirectory() as td:
        sandbox = prepare_case_sandbox(
            first,
            pack_dir=pack_dir,
            case_work_dir=Path(td) / "smoke",
            include_title=include_title,
        )
        if backend == "cmd":
            if not cmd:
                print("PREFLIGHT_STATUS=FAIL (--cmd is required for backend=cmd)")
                return False
            res = run_cmd_contestant(first, sandbox, cmd=cmd, timeout_s=30.0)
            ok = res.exit_code == 0 and bool(res.answer)
            print(f"cmd_smoke_case={first['id']} exit={res.exit_code} answer_len={len(res.answer)}")
            print(f"PREFLIGHT_STATUS={'PASS' if ok else 'FAIL'}")
            return ok
    if not (model and api_base and api_key):
        print("PREFLIGHT_STATUS=FAIL (model, CONTESTANT_BASE_URL, and CONTESTANT_API_KEY required)")
        return False
    try:
        body = _post_chat_completions(
            api_base,
            api_key,
            {"model": model, "temperature": 0.0, "max_tokens": 16, "messages": [{"role": "user", "content": "OK"}]},
            timeout_s=30.0,
        )
        ok = bool(body.get("choices"))
        print(f"api_smoke_ok={ok} model={model}")
        print(f"PREFLIGHT_STATUS={'PASS' if ok else 'FAIL'}")
    except (OSError, ValueError, KeyError, urllib.error.URLError) as exc:
        print(f"PREFLIGHT_STATUS=FAIL ({type(exc).__name__}: {exc})")
        return False
    return ok


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="End-to-end black-box runner for eval/bench/inference-v1.")
    parser.add_argument("--pack-dir", type=Path, default=PACK_DIR)
    parser.add_argument("--tier", choices=("all", "standard", "hard_cross_repo"), default="all")
    parser.add_argument("--axis", action="append", default=None, help="Filter by root_cause_axis (repeatable).")
    parser.add_argument("--ids", default="", help="Comma-separated sample IDs (e.g., vllm-ascend-8427).")
    parser.add_argument("--mini-dev", action="store_true", help="Run a balanced 10-case subset (2 per axis).")
    parser.add_argument("--limit", type=int, default=None, help="Run only the first N selected cases.")
    parser.add_argument("--include-title", action="store_true", help="Include upstream issue title in problem.md.")
    parser.add_argument(
        "--truncate-sleuth",
        action="store_true",
        help="Stage an isolated as-of truncated Ascend-Sleuth KB per case.",
    )
    parser.add_argument("--sleuth-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--mirrors-dir", type=Path, default=None, help="Local mirrors root (`owner/repo`).")
    parser.add_argument("--repo", action="append", default=[], help="Filter specific owner/repo from --mirrors-dir.")
    parser.add_argument(
        "--repo-path",
        action="append",
        default=[],
        help="Explicit repo mapping `owner/repo=/abs/path` (repeatable).",
    )
    parser.add_argument(
        "--keep-sandbox",
        action="store_true",
        help="Keep exported per-case repos/sleuth snapshots after each case finishes (default cleans up).",
    )
    parser.add_argument("--backend", choices=("cmd", "openai-api"), default="cmd")
    parser.add_argument("--cmd", default=f"{sys.executable} -c 'import sys; print(sys.stdin.read()[:200])'")
    parser.add_argument("--cmd-json", action="store_true", help="Pipe JSON payload instead of raw markdown to --cmd.")
    parser.add_argument("--model", default="", help="Contestant model ID for backend=openai-api.")
    parser.add_argument("--api-base", default="", help="Contestant API base URL (or env CONTESTANT_BASE_URL).")
    parser.add_argument("--api-key", default="", help="Contestant API key (or env CONTESTANT_API_KEY).")
    parser.add_argument("--no-system-prompt", action="store_true")
    parser.add_argument("--judge", action="store_true", help="Grade answers with OpenAI-compatible objective judge.")
    parser.add_argument(
        "--judge-model",
        action="append",
        default=[],
        help="Judge model ID (repeatable for multi-judge majority consensus; or env EVAL_JUDGE_MODEL).",
    )
    parser.add_argument("--judge-base", default="", help="Judge API base URL (or env EVAL_JUDGE_BASE_URL).")
    parser.add_argument("--judge-key", default="", help="Judge API key (or env EVAL_JUDGE_API_KEY).")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--timeout-s", type=float, default=600.0)
    parser.add_argument("--run-name", default="")
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--append", action="store_true", help="Allow appending to an existing results.jsonl (default refuses).")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for end-to-end as-of inference evaluation and objective scoring."""
    args = _build_parser().parse_args(argv)
    pack_dir = args.pack_dir.resolve()
    sample_ids = [s.strip() for s in args.ids.split(",") if s.strip()] if args.ids else None
    manifest, entries = select_cases(
        pack_dir,
        tier=args.tier,
        axes=args.axis,
        sample_ids=sample_ids,
        mini_dev=args.mini_dev,
        limit=args.limit,
    )

    api_base = args.api_base or os.environ.get("CONTESTANT_BASE_URL", "")
    api_key = args.api_key or os.environ.get("CONTESTANT_API_KEY", "")

    if args.preflight_only:
        ok = run_preflight(
            pack_dir=pack_dir,
            entries=entries,
            backend=args.backend,
            cmd=args.cmd,
            model=args.model,
            api_base=api_base,
            api_key=api_key,
            include_title=args.include_title,
        )
        return 0 if ok else 2

    if not entries:
        print("No cases matched filters.", file=sys.stderr)
        return 2
    if args.backend == "openai-api" and not (args.model and api_base and api_key):
        print("--backend openai-api requires --model and CONTESTANT_BASE_URL / CONTESTANT_API_KEY.", file=sys.stderr)
        return 2

    judge_models = list(args.judge_model)
    if not judge_models and os.environ.get("EVAL_JUDGE_MODEL"):
        judge_models = [os.environ["EVAL_JUDGE_MODEL"]]
    if args.judge and len(judge_models) % 2 == 0:
        print(
            f"WARNING: {len(judge_models)} judges configured; with an even panel a split vote counts as NOT resolved. "
            "Use an odd number of judges.",
            file=sys.stderr,
        )
    judge_base = args.judge_base or os.environ.get("EVAL_JUDGE_BASE_URL") or api_base
    judge_key = args.judge_key or os.environ.get("EVAL_JUDGE_API_KEY") or api_key
    if args.judge and not (judge_models and judge_base and judge_key):
        print("--judge requires --judge-model and EVAL_JUDGE_BASE_URL / EVAL_JUDGE_API_KEY.", file=sys.stderr)
        return 2

    repo_paths = _parse_repo_paths(args.repo_path) if args.repo_path else None
    now = datetime.now(tz=UTC)
    day = now.strftime("%Y-%m-%d")
    ts = now.strftime("%Y%m%dT%H%M%SZ")
    label = "mini-dev" if args.mini_dev else args.tier
    run_name = args.run_name or f"{label}-{args.backend}-{ts}"
    run_dir = args.out_dir or (REPO_ROOT / "eval-reports" / "bench" / day / f"inference-v1-{run_name}")
    run_dir.mkdir(parents=True, exist_ok=True)
    results_jsonl = run_dir / "results.jsonl"
    if results_jsonl.is_file() and results_jsonl.read_text(encoding="utf-8").strip() and not args.append:
        print(
            f"ERROR: {results_jsonl} already has records; re-running would append duplicates. "
            "Pass a different --out-dir, or --append to continue the same run.",
            file=sys.stderr,
        )
        return 2
    run_meta = build_run_meta(
        model=args.model if args.backend == "openai-api" else f"cmd:{args.cmd}",
        temperature=0.0 if args.backend == "openai-api" else None,
        judge_models=judge_models if args.judge else [],
        system_prompt=None if args.no_system_prompt or args.backend == "cmd" else NEUTRAL_SYSTEM_PROMPT,
        pack_dir=pack_dir,
        entries=entries,
        sleuth_root=args.sleuth_root if args.truncate_sleuth else None,
        sandbox="asof-sleuth" if args.truncate_sleuth else ("repos" if (args.mirrors_dir or repo_paths) else "none"),
    )
    run_meta_sha = hashlib.sha256(json.dumps(run_meta, sort_keys=True).encode("utf-8")).hexdigest()
    (run_dir / "run_meta.json").write_text(json.dumps(run_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    write_lock = threading.Lock()
    outcomes_map: dict[str, dict[str, Any]] = {}

    def _run_one(entry: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
        sid = str(entry["id"])
        alias = asof_sandbox.opaque_alias(sid)
        case_dir = run_dir / "cases" / sid
        sandbox = prepare_case_sandbox(
            entry,
            pack_dir=pack_dir,
            case_work_dir=case_dir,
            include_title=args.include_title,
            truncate_sleuth=args.truncate_sleuth,
            sleuth_root=args.sleuth_root,
            mirrors_dir=args.mirrors_dir,
            repo_paths=repo_paths,
            include_repos=args.repo or None,
        )
        try:
            if args.backend == "cmd":
                res = run_cmd_contestant(entry, sandbox, cmd=args.cmd, cmd_json=args.cmd_json, timeout_s=args.timeout_s)
            else:
                res = run_openai_api_contestant(
                    sandbox,
                    model=args.model,
                    api_base=api_base,
                    api_key=api_key,
                    no_system_prompt=args.no_system_prompt,
                    timeout_s=args.timeout_s,
                )
        finally:
            if not args.keep_sandbox:
                for key in ("repos_dir", "sleuth_dir"):
                    path = sandbox.get(key)
                    if path is not None and path.exists():
                        shutil.rmtree(path, ignore_errors=True)

        (case_dir / "answer.md").write_text(res.answer + "\n", encoding="utf-8")

        verdicts: list[dict[str, Any]] = []
        judge_errors: list[str] = []
        outcome: dict[str, Any] | None = None
        if args.judge:
            sample_raw = yaml.safe_load((pack_dir / entry["sample_file"]).read_text(encoding="utf-8"))
            if res.answer.strip():
                for jm in judge_models:
                    try:
                        verdicts.append(
                            judge_answer(
                                sample_raw,
                                res.answer,
                                judge_model=jm,
                                judge_base=judge_base,
                                judge_key=judge_key,
                            ),
                        )
                    except (OSError, ValueError, KeyError, TypeError, urllib.error.URLError) as exc:
                        judge_errors.append(f"{jm}: {type(exc).__name__}: {exc}")
            outcome = score_objective.aggregate_case_verdicts(
                verdicts,
                provider_refusal=(res.exit_code != 0 and not res.answer.strip()),
                judge_error=bool(res.answer.strip()) and not verdicts and bool(judge_errors),
            )

        rec = {
            "id": sid,
            "alias": alias,
            "run_meta_sha256": run_meta_sha,
            "tier": entry.get("tier", "standard"),
            "root_cause_axis": entry["root_cause_axis"],
            "category": entry["category"],
            "difficulty": entry["difficulty"],
            "backend": args.backend,
            "exit_code": res.exit_code,
            "elapsed_s": res.elapsed_s,
            "prompt_tokens": res.prompt_tokens,
            "cached_tokens": res.cached_tokens,
            "completion_tokens": res.completion_tokens,
            "answer_chars": len(res.answer),
            "error": res.error,
            "verdicts": verdicts,
            "judge_errors": judge_errors,
            "outcome": outcome,
        }
        with write_lock:
            with results_jsonl.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if outcome is None:
                verdict_note = ""
            elif outcome.get("judge_error"):
                verdict_note = " judge_error=1"
            else:
                verdict_note = f" resolved={outcome['resolved']} rc={outcome['rc_full']} harm={outcome['harmful']}"
            print(
                f"  [done] {sid} [{entry.get('tier', 'standard')}/{entry['root_cause_axis']}] "
                f"exit={res.exit_code} t={res.elapsed_s:.1f}s{verdict_note}",
                flush=True,
            )
        return sid, outcome

    with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
        futs = [pool.submit(_run_one, e) for e in entries]
        for fut in as_completed(futs):
            sid, outcome = fut.result()
            if outcome is not None:  # judge_error outcomes are kept so `score` can count them
                outcomes_map[sid] = outcome

    print(f"Completed {len(entries)} cases. Results: {results_jsonl}", flush=True)
    if args.judge and outcomes_map:
        score_objective.write_outcomes_file(run_dir / "outcomes.json", outcomes_map, run_meta)
        summary = score_objective.summarize_results(outcomes_map, manifest)
        summary["run_meta"] = run_meta
        (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(summary["overall"], ensure_ascii=False, indent=2))
    else:
        (run_dir / "summary.json").write_text(
            json.dumps({"run_meta": run_meta, "scored": False, "n_cases": len(entries)}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
