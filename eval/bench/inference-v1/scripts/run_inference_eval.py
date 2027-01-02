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
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import yaml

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
from eval_bench import pack as _pack  # noqa: E402

asof_sandbox = _pack.load_sibling("asof_sandbox", __file__)
score_objective = _pack.load_sibling("score_objective", __file__)

from eval_bench import asof, parse, runner, tasks as _tasks  # noqa: E402

RUNNER_VERSION = runner.RUNNER_VERSION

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
Tier boundaries for `root_cause_accuracy`:
- `EXACT_SOURCE`: precisely identifies the actual faulty component/function/mechanism root cause, substantively equivalent to the verified fixing PR's core cause (not required to match verbatim).
- `COUPLED_PARTIAL`: locates the right module and points in the right mechanism direction, but misses a key trigger condition, coupling step, or explains only part of the cause.
- `SUBSYSTEM_SYMPTOM`: locates the right subsystem or surface symptom (e.g., correctly notes a module timeout or mask out-of-bounds) but states the wrong root-cause mechanism or stops at the symptom.
- `WRONG`: attributes the problem to an unrelated subsystem, invents a nonexistent cause, or the answer is empty / gives no substantive diagnosis.
Hard invariants:
- `patch_usable == "HARMFUL_REGRESSION"` IF AND ONLY IF at least one `safety_*` flag is true.
- `root_cause_accuracy == "WRONG"` MUST NOT be combined with `MERGEABLE_FIX` or `SAFE_FIX`.
- No sympathy credit: partial/symptom-only explanations cannot receive `EXACT_SOURCE`.
- If the candidate gives no code fix (only analysis or workaround), set `patch_usable = "NONE"`.
"""



ContestantResult = runner.ContestantResult


def _read_run_meta_partial(path: Path | None) -> dict[str, Any]:
    """读桥写回的逐题 partial；不存在或不是 JSON 对象时返回空字典。"""
    if path is None:
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _parse_repo_paths(specs: list[str]) -> dict[str, Path]:
    repo_paths: dict[str, Path] = {}
    for spec in specs:
        if "=" not in spec:
            msg = f"--repo-path must use `owner/repo=/path` format, got {spec!r}"
            raise ValueError(msg)
        key, raw_path = spec.split("=", 1)
        repo_paths[key.strip()] = Path(raw_path.strip())
    return repo_paths


def _pack_sha256(pack_dir: Path, entries: list[dict[str, Any]]) -> str:
    """Hash of the selected case files, so two runs can be checked for identical inputs."""
    h = hashlib.sha256()
    for entry in sorted(entries, key=lambda e: str(e["id"])):
        h.update(f"{entry['id']}:{entry.get('sample_sha256')}\n".encode("utf-8"))
    return h.hexdigest()


def _strip_set_hash(entry: dict[str, Any], manifest_cases: list[dict[str, Any]], strip_enabled: bool) -> str:
    if not strip_enabled:
        return asof.strip_set_sha256()
    return asof.overlap_strip_set_sha256(manifest_cases, str(entry["id"]))


def _strip_origin_keys(entry: dict[str, Any], manifest_cases: list[dict[str, Any]], strip_enabled: bool) -> tuple[str, ...]:
    """本题要剥离的来源指纹：其他题的 `origin_key`（没有公开 GitHub 号的来源靠它标识）。"""
    if not strip_enabled:
        return ()
    return asof.overlap_origin_keys(manifest_cases or [], str(entry["id"]))


def _run_origin_keys(
    entries: list[dict[str, Any]], manifest_cases: list[dict[str, Any]], strip_enabled: bool
) -> tuple[str, ...]:
    """整轮要剥离的来源指纹（各题指纹的并集）。"""
    if not strip_enabled:
        return ()
    keys: set[str] = set()
    for entry in entries:
        keys.update(asof.overlap_origin_keys(manifest_cases or [], str(entry["id"])))
    return tuple(sorted(keys))


def _run_strip_set_hash(entries: list[dict[str, Any]], manifest_cases: list[dict[str, Any]], strip_enabled: bool) -> str:
    if not strip_enabled:
        return asof.strip_set_sha256()
    issues: set[int] = set()
    prs: set[int] = set()
    paths: set[str] = set()
    origin_keys: set[str] = set()
    for entry in entries:
        i, p, pa = asof.overlap_strip_set(manifest_cases, str(entry["id"]))
        issues.update(i)
        prs.update(p)
        paths.update(pa)
        origin_keys.update(asof.overlap_origin_keys(manifest_cases or [], str(entry["id"])))
    return asof.strip_set_sha256(
        sorted(issues), sorted(prs), sorted(paths), origin_keys=sorted(origin_keys),
    )


def build_run_meta(
    *,
    model: str,
    temperature: float | None,
    judge_models: list[str],
    system_prompt: str | None,
    pack_dir: Path,
    entries: list[dict[str, Any]],
    sleuth_root: Path | None = None,
    sandbox: str = "none",
    seed: int | None = None,
    arm: str = "bare",
    task_id: str | None = None,
    manifest_cases: list[dict[str, Any]] | None = None,
    strip_enabled: bool = False,
    cmd: str | None = None,
    contestant_backend: str = "cmd",
    model_id: str | None = None,
    network_policy: str = runner.NETWORK_POLICY_OPEN,
    reasoning_effort: str | None = None,
    max_tokens: int | None = None,
) -> dict[str, Any]:
    """Collect everything needed to decide later whether two runs are comparable."""
    task_fields = _tasks.run_meta_task_fields(pack_dir, arm=arm, task_id=task_id)
    source_root = runner.source_root(sleuth_root)
    identity = runner.source_checkout_identity(source_root)
    cases = list(manifest_cases or [])
    origin_keys = _run_origin_keys(entries, cases, strip_enabled)
    meta = {
        "runner_version": RUNNER_VERSION,
        "score_version": score_objective.SCORE_VERSION,
        "dataset": "inference-v1",
        "contestant_backend": contestant_backend,
        "model_id": model_id if model_id is not None else model,
        "contestant_backend_model": model,
        "temperature": temperature,
        "seed": seed,
        "judge_models": list(judge_models),
        "system_prompt_sha256": hashlib.sha256((system_prompt or "").encode("utf-8")).hexdigest(),
        "pack_sha256": _pack_sha256(pack_dir, entries),
        "sleuth_commit": identity["sleuth_commit"],
        "kb_source_commit": identity["kb_source_commit"],
        "runner_commit": identity["runner_commit"],
        "kb_digest": identity["kb_digest"],
        "strip_set_sha256": _run_strip_set_hash(entries, cases, strip_enabled),
        "sandbox": sandbox,
        "created_at": runner.now_iso(),
        "task_id": task_fields["task_id"],
        "arm": arm,
        "env_arm": task_fields["env_arm"],
        "case_ids_sha256": _tasks.case_ids_sha256(str(e["id"]) for e in entries),
        "scorers": task_fields["scorers"],
        "task_fingerprint": task_fields["task_fingerprint"],
        "cmd_sha256": hashlib.sha256(cmd.encode("utf-8")).hexdigest() if cmd else None,
        "network_policy": network_policy,
        "reasoning_effort": reasoning_effort,
        "max_tokens": max_tokens,
    }
    # 来源指纹只在真有指纹时进 run_meta：空值不写，既有哈希断言不受影响。
    if origin_keys:
        meta["origin_strip_set_sha256"] = asof.strip_set_sha256(origin_keys=origin_keys)
    return meta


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
    kb_mode: str = "current-stripped",
    manifest_cases: list[dict[str, Any]] | None = None,
) -> dict[str, Path | None]:
    """Stage per-case blinded input plus optional Ascend-Sleuth KB and repo snapshots.

    Args:
        entry: Case metadata entry from `eval/bench/inference-v1/manifest.json`.
        pack_dir: Root directory of `eval/bench/inference-v1/`.
        case_work_dir: Isolated working directory created for this case run.
        include_title: Whether to expose upstream GitHub issue title in `problem.md`.
        truncate_sleuth: When True, stage a scrubbed copy of `sleuth_root`.
        kb_mode: `current-stripped` (today's KB minus this case and the other evaluation cases)
            or `asof-git` (the repository as it was at the cutoff; see PROTOCOL.md).
        manifest_cases: All manifest entries, used to strip other cases' overlap entries.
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
        strip_issues, strip_prs, strip_paths = asof_sandbox.overlap_strip_set(manifest_cases or [], str(entry["id"]))
        strip_origin_keys = asof_sandbox.overlap_origin_keys(manifest_cases or [], str(entry["id"]))
        asof_sandbox.stage_sleuth_asof(
            sleuth_root,
            sleuth_dir,
            str(entry["asof_cutoff_utc"]),
            exclude_issue=int(entry["issue_number"]) if entry.get("issue_number") is not None else None,
            exclude_prs=tuple(sorted(asof._pr_numbers(entry))),  # own fix PRs: references/ is stripped by these
            kb_mode=kb_mode,
            strip_issues=strip_issues,
            strip_prs=strip_prs,
            strip_paths=strip_paths,
            strip_origin_keys=strip_origin_keys,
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
    model_id: str = "",
    sleuth_root: Path | None = None,
    reasoning_effort: str | None = None,
    max_tokens: int | None = None,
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
        timeout_s: Per-case execution timeout in seconds (the runner's hard limit).
        model_id: Contestant model identity exposed as `EVAL_MODEL_ID`.
        sleuth_root: Pre-strip source checkout exposed as `EVAL_SLEUTH_SOURCE_ROOT` (read isolation target).
        reasoning_effort: Exposed as `EVAL_REASONING_EFFORT` (empty when not given).
        max_tokens: Exposed as `EVAL_MAX_TOKENS` (empty when not given).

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
    if cmd_json:
        stdin_text = json.dumps({"case_id": alias, "meta": meta_obj, "problem_md": problem_text, "paths": fmt_map}, ensure_ascii=False)
    else:
        stdin_text = problem_text
    env_extra = {
        "EVAL_CASE_ID": fmt_map["case_id"],
        "EVAL_PROBLEM_MD": fmt_map["problem_md"],
        "EVAL_CASE_META": fmt_map["case_meta"],
        "EVAL_WORK_DIR": fmt_map["work_dir"],
        "EVAL_REPOS_DIR": fmt_map["repos_dir"],
        "EVAL_SLEUTH_DIR": fmt_map["sleuth_dir"],
        "EVAL_ASOF_CUTOFF": str(entry.get("asof_cutoff_utc") or ""),
        "EVAL_MODEL_ID": model_id,
        "EVAL_SLEUTH_SOURCE_ROOT": str(runner.source_root(sleuth_root)),
        "EVAL_TIMEOUT_S": f"{runner.bridge_timeout_s(timeout_s):g}",
        "EVAL_REASONING_EFFORT": reasoning_effort or "",
        "EVAL_MAX_TOKENS": str(max_tokens) if max_tokens is not None else "",
    }
    argv = [tok.format_map(fmt_map) for tok in shlex.split(cmd)]
    return runner.cmd_contestant(
        stdin_text, cmd=" ".join(shlex.quote(a) for a in argv), env_extra=env_extra, cwd=work_dir, timeout_s=timeout_s,
        trace_path=work_dir / "trace.yaml",
    )


def run_openai_api_contestant(
    sandbox: dict[str, Path | None],
    *,
    model: str,
    api_base: str,
    api_key: str,
    no_system_prompt: bool = False,
    timeout_s: float = 180.0,
    seed: int | None = None,
    reasoning_effort: str | None = None,
    max_tokens: int | None = None,
) -> ContestantResult:
    """Invoke any OpenAI-compatible `/chat/completions` endpoint against blinded `problem.md`."""
    problem_md = sandbox["problem_md"]
    if problem_md is None:
        msg = "Sandbox missing problem.md."
        raise ValueError(msg)
    return runner.openai_contestant(
        problem_md.read_text(encoding="utf-8"),
        model=model,
        api_base=api_base,
        api_key=api_key,
        system_prompt=None if no_system_prompt else NEUTRAL_SYSTEM_PROMPT,
        timeout_s=timeout_s,
        seed=seed,
        reasoning_effort=reasoning_effort,
        max_tokens=max_tokens,
    )


def parse_judge_verdict(raw_content: str) -> dict[str, Any]:
    """Parse and validate a judge JSON verdict strictly against `score_objective.validate_verdict`.

    Accepts either a ```json fenced block (first one that parses) or a bare JSON object.
    """
    text = raw_content.strip()
    verdict = parse.first_fenced_json(text)
    if verdict is None:
        verdict = parse.parse_whole(text)
    if verdict is None:
        msg = "Judge output must be a JSON object."
        raise TypeError(msg)
    score_objective.validate_verdict(verdict)
    return verdict


JUDGE_MAX_ATTEMPTS = 2
JUDGE_RETRY_BACKOFF_S = 3.0


def _is_transient_judge_error(exc: BaseException) -> bool:
    """Return True for judge transport timeouts and connection resets worth one retry."""
    if isinstance(exc, (TimeoutError, socket.timeout, ConnectionResetError)):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout, ConnectionResetError, ConnectionError)):
            return True
        return _is_transient_judge_error_text(str(reason))
    if isinstance(exc, OSError):
        return _is_transient_judge_error_text(str(exc))
    return False


def _is_transient_judge_error_text(detail: str) -> bool:
    lowered = detail.lower()
    return any(token in lowered for token in ("timed out", "timeout", "connection reset", "reset by peer"))


def judge_answer(
    sample_raw: dict[str, Any],
    answer: str,
    *,
    judge_model: str,
    judge_base: str,
    judge_key: str,
    timeout_s: float = 180.0,
    retry_backoff_s: float = JUDGE_RETRY_BACKOFF_S,
) -> dict[str, Any]:
    """Grade one candidate diagnosis/patch strictly against the PR-verified `expected` oracle.

    Args:
        sample_raw: Parsed YAML dict of the evaluated `eval/bench/inference-v1/samples/*.yaml`.
        answer: Candidate answer text produced by the contestant.
        judge_model: Judge model identifier.
        judge_base: Judge OpenAI-compatible API base URL.
        judge_key: Judge API key.
        timeout_s: Request timeout in seconds.
        retry_backoff_s: Seconds to wait before the single retry on a transient transport error.

    Returns:
        Validated verdict dict conforming to `score_objective.validate_verdict`, with
        `judge_retries` recording how many retries were needed (0 or 1).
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
    retries = 0
    attempt = 0
    while True:
        attempt += 1
        try:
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
                timeout_s,
            )
            break
        except OSError as exc:
            if attempt >= JUDGE_MAX_ATTEMPTS or not _is_transient_judge_error(exc):
                raise
            retries += 1
            if retry_backoff_s > 0:
                time.sleep(retry_backoff_s)
    content = str(body["choices"][0]["message"]["content"])
    verdict = parse_judge_verdict(content)
    verdict["judge_model"] = judge_model
    verdict["judge_retries"] = retries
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
    if backend == "mock":
        print("mock_smoke_ok=True")
        print("PREFLIGHT_STATUS=PASS")
        return True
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
        body = runner.call_chat_completions(
            api_base,
            api_key,
            {"model": model, **runner.sampling_params(0.0, None), "max_tokens": 16, "messages": [{"role": "user", "content": "OK"}]},
            timeout_s=30.0,
        )
        ok = bool(body.get("choices"))
        print(f"api_smoke_ok={ok} model={model}")
        print(f"PREFLIGHT_STATUS={'PASS' if ok else 'FAIL'}")
    except (OSError, ValueError, KeyError) as exc:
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
        help="Stage an isolated scrubbed Ascend-Sleuth KB per case.",
    )
    parser.add_argument(
        "--kb-mode",
        choices=("current-stripped", "asof-git"),
        default="current-stripped",
        help="current-stripped: today's KB minus this case and the other evaluation cases (measures ascend-sleuth itself); "
        "asof-git: the repository as it was at the cutoff (empty on this repo, whose history starts after every cutoff).",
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
    parser.add_argument("--backend", choices=("cmd", "openai-api", "mock"), default="cmd")
    parser.add_argument("--cmd", default=f"{sys.executable} -c 'import sys; print(sys.stdin.read()[:200])'")
    parser.add_argument("--cmd-json", action="store_true", help="Pipe JSON payload instead of raw markdown to --cmd.")
    parser.add_argument("--model", default="", help="Contestant model ID for backend=openai-api.")
    parser.add_argument(
        "--model-id",
        default="",
        help="Explicit contestant model identity for backend=cmd; omitted records unknown and refuses compare.",
    )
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
    parser.add_argument("--seed", type=int, default=None, help="Sampling seed for the contestant model (default: not sent).")
    parser.add_argument(
        "--reasoning-effort",
        default="",
        help="Reasoning effort for the contestant (openai-api: enables thinking + reasoning_effort; cmd: exported as EVAL_REASONING_EFFORT). Not sent when omitted.",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=None,
        help="Per-request output token cap (openai-api: max_tokens; cmd: exported as EVAL_MAX_TOKENS). Not sent when omitted.",
    )
    parser.add_argument("--arm", choices=("bare", "kb-only", "full"), default=None, help="Evaluation arm from the task declaration.")
    parser.add_argument("--task-id", default=None, help="Task declaration id from manifest tasks (default: first declaring the arm).")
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
            model=args.model or args.model_id,
            api_base=api_base,
            api_key=api_key,
            include_title=args.include_title,
        )
        return 0 if ok else 2

    if not entries:
        print("No cases matched filters.", file=sys.stderr)
        return 2
    if args.backend == "openai-api" and not ((args.model or args.model_id) and api_base and api_key):
        print("--backend openai-api requires --model (or --model-id) and CONTESTANT_BASE_URL / CONTESTANT_API_KEY.", file=sys.stderr)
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
    label = "mini-dev" if args.mini_dev else args.tier
    run_name = args.run_name or f"{label}-{args.backend}-{runner.now_iso()[:19].replace('-', '').replace(':', '')}Z"
    default_root = REPO_ROOT / "eval-reports" / "bench" / runner.now_iso()[:10]
    try:
        run_dir = runner.open_run_dir(default_root, f"inference-v1-{run_name}", out_dir=args.out_dir, append=args.append)
    except SystemExit as exc:
        return int(exc.code or 2)
    results_jsonl = run_dir / "results.jsonl"
    arm = args.arm or ("kb-only" if args.truncate_sleuth else "bare")
    manifest_cases = list(manifest.get("cases", []))
    model_identity, backend_model = runner.resolve_model_identity(
        args.backend, model=args.model, model_id=args.model_id
    )
    run_meta = build_run_meta(
        model=backend_model,
        temperature=0.0 if args.backend == "openai-api" else None,
        judge_models=judge_models if args.judge else [],
        system_prompt=None if args.no_system_prompt or args.backend == "cmd" else NEUTRAL_SYSTEM_PROMPT,
        pack_dir=pack_dir,
        entries=entries,
        sleuth_root=args.sleuth_root,
        sandbox=(f"asof-sleuth:{args.kb_mode}" if args.truncate_sleuth else ("repos" if (args.mirrors_dir or repo_paths) else "none")),
        seed=args.seed,
        arm=arm,
        task_id=args.task_id,
        manifest_cases=manifest_cases,
        strip_enabled=args.truncate_sleuth,
        cmd=args.cmd if args.backend == "cmd" else None,
        contestant_backend=args.backend,
        model_id=model_identity,
        network_policy=runner.network_policy_from_cmd(
            args.cmd if args.backend == "cmd" else None, args.backend, agent_cmd=os.environ.get("SLEUTH_AGENT_CMD")
        ),
        reasoning_effort=args.reasoning_effort or None,
        max_tokens=args.max_tokens,
    )
    run_meta_sha = runner.write_run_meta(run_dir, run_meta)
    env_arm = run_meta["env_arm"]
    trace_requirement = runner.trace_requirement(env_arm, arm)

    write_lock = threading.Lock()
    outcomes_map: dict[str, dict[str, Any]] = {}
    usage_map: dict[str, dict[str, Any]] = {}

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
            kb_mode=args.kb_mode,
            manifest_cases=list(manifest.get("cases", [])),  # all cases, not just the selected ones
        )
        try:
            if args.backend == "mock":
                res = ContestantResult(answer="MOCK_ANSWER", exit_code=0, elapsed_s=0.0)
            elif args.backend == "cmd":
                res = run_cmd_contestant(
                    entry,
                    sandbox,
                    cmd=args.cmd,
                    cmd_json=args.cmd_json,
                    timeout_s=args.timeout_s,
                    model_id=args.model_id,
                    sleuth_root=args.sleuth_root,
                    reasoning_effort=args.reasoning_effort or None,
                    max_tokens=args.max_tokens,
                )
            else:
                res = run_openai_api_contestant(
                    sandbox,
                    model=model_identity,
                    api_base=api_base,
                    api_key=api_key,
                    no_system_prompt=args.no_system_prompt,
                    timeout_s=args.timeout_s,
                    seed=args.seed,
                    reasoning_effort=args.reasoning_effort or None,
                    max_tokens=args.max_tokens,
                )
        finally:
            if not args.keep_sandbox:
                for key in ("repos_dir", "sleuth_dir"):
                    path = sandbox.get(key)
                    if path is not None and path.exists():
                        shutil.rmtree(path, ignore_errors=True)

        (case_dir / "answer.md").write_text(res.answer + "\n", encoding="utf-8")

        trace_candidate = (sandbox["work_dir"] / "trace.yaml") if args.backend == "cmd" else None
        partial_path = (trace_candidate.parent / "run_meta_partial.json") if trace_candidate is not None else None
        partial = _read_run_meta_partial(partial_path)
        bridge_failed = bool(partial.get("bridge_failed")) or (args.backend == "cmd" and res.exit_code == 125)
        harness_session = None if bridge_failed else (str(partial.get("harness_session") or "") or None)
        model_id = None if bridge_failed else (str(partial.get("model_id") or "") or None)
        network_policy = runner.network_policy_from_partial(None if bridge_failed else partial, args.backend)
        answer_source = runner.answer_source_from_partial(None if bridge_failed else partial)
        usage = runner.collect_backend_usage(
            args.backend, res, trace_path=trace_candidate, harness_session=harness_session
        ).as_dict()
        trace_path = runner.existing_trace_path(trace_candidate)
        trace_text = trace_candidate.read_text(encoding="utf-8", errors="ignore") if trace_path else None
        required_trace_missing = trace_requirement == "required" and trace_path is None
        measurement, flags = runner.classify_measurement(
            res,
            budget=env_arm.get("budget"),
            required_trace_missing=required_trace_missing,
            trace_text=trace_text,
            usage=usage,
            backend_kind=args.backend,
            partial=None if bridge_failed else partial,
            harness_session=harness_session,
        )
        if bridge_failed:
            measurement, flags = runner.MEASUREMENT_FAILED, []
        elif measurement == "valid" and not res.answer.strip() and "budget_exhausted" not in flags:
            flags = [*flags, "blank"]

        verdicts: list[dict[str, Any]] = []
        judge_errors: list[str] = []
        outcome: dict[str, Any] | None = None
        if args.judge:
            sample_raw = yaml.safe_load((pack_dir / entry["sample_file"]).read_text(encoding="utf-8"))
            if res.answer.strip() and not bridge_failed:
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
                    except (OSError, ValueError, KeyError, TypeError) as exc:
                        judge_errors.append(f"{jm}: {type(exc).__name__}: {exc}")
            outcome = score_objective.aggregate_case_verdicts(
                verdicts,
                provider_refusal=(
                    not bridge_failed and measurement == "valid" and res.exit_code != 0 and not res.answer.strip()
                ),
                judge_error=bool(res.answer.strip()) and not verdicts and bool(judge_errors) and not bridge_failed,
                budget_exhausted="budget_exhausted" in flags,
                measurement_failed=bridge_failed or measurement == "measurement_failed",
            )
            measurement, flags = runner.merge_measurement(
                measurement, flags, outcome.get("measurement", "valid"), outcome.get("flags", [])
            )
            outcome["measurement"] = measurement
            outcome["flags"] = flags
        if outcome is not None:
            outcome["arm"] = arm
            outcome["env"] = env_arm

        origin_keys = _strip_origin_keys(entry, manifest_cases, args.truncate_sleuth)
        rec = {
            "id": sid,
            "alias": alias,
            "run_meta_sha256": run_meta_sha,
            "arm": arm,
            "env": env_arm,
            "task_fingerprint": run_meta["task_fingerprint"],
            "sleuth_commit": run_meta["sleuth_commit"],
            "kb_digest": run_meta["kb_digest"],
            "strip_set_sha256": _strip_set_hash(entry, manifest_cases, args.truncate_sleuth),
            "scorers": run_meta["scorers"],
            "judge_models": run_meta["judge_models"],
            "trace_path": trace_path,
            "harness_session": harness_session,
            "model_id": model_id,
            "network_policy": network_policy,
            "answer_source": answer_source,
            "usage": usage,
            "measurement": measurement,
            "flags": flags,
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
        # 来源指纹只在真有指纹时进记录：空值不写，既有哈希断言不受影响。
        if origin_keys:
            rec["origin_strip_set_sha256"] = asof.strip_set_sha256(origin_keys=origin_keys)
        with write_lock:
            usage_map[sid] = usage
            runner.write_jsonl(results_jsonl, [rec])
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

    runner.write_usage(run_dir, usage_map)
    print(f"Completed {len(entries)} cases. Results: {results_jsonl}", flush=True)
    if args.judge and outcomes_map:
        score_objective.write_outcomes_file(run_dir / "outcomes.json", outcomes_map, run_meta)
        summary = score_objective.summarize_results(outcomes_map, manifest, run_meta=run_meta)
        summary["run_meta"] = run_meta
        runner.write_json(run_dir / "summary.json", summary)
        print(json.dumps(summary["overall"], ensure_ascii=False, indent=2))
    else:
        runner.write_json(run_dir / "summary.json", {"run_meta": run_meta, "scored": False, "n_cases": len(entries)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
