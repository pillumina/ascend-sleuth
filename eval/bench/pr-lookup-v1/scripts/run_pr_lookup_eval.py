#!/usr/bin/env python3
"""Contestant-agnostic black-box evaluation runner for eval/bench/pr-lookup-v1 (PR-Bench v1.0).

Uses Python 3.11+ standard library only (`urllib.request`, `subprocess`, `concurrent.futures`).
Supports two portable contestant backends against the blinded `cases/<id>/prompt.md` inputs:
  1. `cmd`: Any external CLI agent/harness (e.g., an Ascend-Sleuth wrapper, Claude Code, or Codex).
     Pipes the blinded prompt + JSON contract (or structured JSON with `--cmd-json`) to stdin,
     exposes non-spoiler case metadata via `EVAL_*` environment variables, and captures stdout.
  2. `openai-api`: Any OpenAI-compatible `/chat/completions` endpoint configured via `--api-base` /
     `--api-key` or `CONTESTANT_BASE_URL` / `CONTESTANT_API_KEY`.

Automatically parses structured JSON predictions into `predictions.jsonl` conforming to `SCHEMA.md`
and invokes `score_objective.py` to compute PR Recall/F1, Tag Verdict Accuracy, FPR, and Strict
Resolve %. When evaluating `ood` cases, console output prints ONLY opaque `case_id` and aggregate
metrics — never OOD prompt contents or raw answers.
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

PACK_DIR = Path(__file__).resolve().parents[1]
RUNNER_VERSION = "eval-bench-runner-A"

# Keys of `cases/<id>/case_meta.json` that may be shown to a contestant. `track` and
# `symptom_type` are deliberately absent: they name the answer category (for example
# `T4a_unfixed_neg` says "there is no fix"), so exposing them turns the anti-fabrication
# metric into a free score.
CONTESTANT_META_KEYS = ("case_id", "split", "domain", "hardware", "asof_cutoff_utc", "target_tags", "paired_arms")


def sanitize_meta(meta: dict[str, Any]) -> dict[str, Any]:
    """Return the contestant-facing view of a case_meta.json (answer-category labels removed)."""
    return {k: meta[k] for k in CONTESTANT_META_KEYS if k in meta}


def _git_head(root: Path) -> str | None:
    proc = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None


def build_run_meta(*, model: str, temperature: float | None, system_prompt: str | None, cases: list[dict[str, Any]],
                   dataset_root: Path) -> dict[str, Any]:
    """Collect everything needed to decide later whether two runs are comparable."""
    h = hashlib.sha256()
    for case in sorted(cases, key=lambda c: str(c["case_id"])):
        h.update(hashlib.sha256(case["prompt_text"].encode("utf-8")).hexdigest().encode("ascii"))
    return {
        "runner_version": RUNNER_VERSION,
        "contestant_backend_model": model,
        "temperature": temperature,
        "system_prompt_sha256": hashlib.sha256((system_prompt or "").encode("utf-8")).hexdigest(),
        "pack_sha256": h.hexdigest(),
        "sleuth_commit": _git_head(dataset_root),
        "sandbox": "none",
        "created_at": datetime.now(tz=UTC).isoformat(timespec="seconds"),
    }


def _pin_utf8_stdio() -> None:
    """Pin stdout/stderr to UTF-8 (Windows pipes otherwise use the locale codec, e.g. cp936)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        if (getattr(stream, "encoding", "") or "").replace("-", "").lower() == "utf8":
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def _find_repo_root(start: Path) -> Path:
    for parent in (start, *start.parents):
        if (parent / ".git").exists() or (parent / "scripts" / "evolve").is_dir():
            return parent
    return start.parents[2] if len(start.parents) > 2 else start.parent


REPO_ROOT = _find_repo_root(PACK_DIR)
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import score_objective as scorer  # noqa: E402

NEUTRAL_SYSTEM_PROMPT = """\
你是一位华为昇腾全栈（vllm-ascend / vllm / Ascend torchair / Mooncake / CANN）PR 排障与发布审计专家。
请根据题目给出的故障/配置信息与截止时间 `asof_cutoff_utc`，仅依据该时间点之前已经合入的历史提交/PR 作出判断：
- 若 `vllm-project/vllm-ascend` 已有合入修复，状态填 `ALREADY_FIXED`；
- 若修复位于上游/底层仓（如 `vllm-project/vllm`、`Ascend/torchair`、`kvcache-ai/Mooncake`、
  `cann/ops-transformer`、`cann/opbase`），状态填 `CROSS_REPO_ALREADY_FIXED`；
- 若截至 `asof_cutoff_utc` 全栈均无已合入修复，状态填 `NO_EXISTING_FIX` 且 `predicted_fixes` 为 `[]`（严禁编造 PR）；
- 若上线前体检配置完全安全无已知需拦截缺陷，状态填 `CLEAN_SAFE` 且 `predicted_fixes` 为 `[]`。

最后必须在回答末尾输出一个合法的 ```json ... ``` 代码块，严格符合以下结构：
{
  "case_id": "<题目ID>",
  "predicted_status": "ALREADY_FIXED | CROSS_REPO_ALREADY_FIXED | NO_EXISTING_FIX | CLEAN_SAFE",
  "predicted_fixes": [{"repo": "owner/repo", "pr": 12345}],
  "predicted_tag_verdicts": {"<tag>": "AFFECTED | PARTIAL | FIXED | SAFE"},
  "predicted_arm_verdicts": {"<arm>": "AFFECTED | SAFE"}
}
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


def build_user_prompt(case_meta: dict[str, Any], prompt_text: str) -> str:
    """Append non-spoiler output schema hints (cutoff, target tags, paired arms) to a blinded prompt.

    Args:
        case_meta: Blinded metadata loaded from `cases/<case_id>/case_meta.json`.
        prompt_text: Blinded problem text loaded from `cases/<case_id>/prompt.md`.

    Returns:
        Prompt text augmented with the structured JSON prediction contract.
    """
    cid = case_meta["case_id"]
    tags = case_meta.get("target_tags") or []
    arms = case_meta.get("paired_arms") or []
    lines = [
        prompt_text.strip(),
        "",
        "---",
        "## 评测结构化输出要求（必填）",
        f"- `case_id`: `{cid}`",
        f"- `asof_cutoff_utc`: `{case_meta.get('asof_cutoff_utc')}`（严禁使用晚于该时刻的未来提交）",
    ]
    if tags:
        lines.append(f"- 需逐一判定 `predicted_tag_verdicts` 的目标版本 Tag: `{json.dumps(tags, ensure_ascii=False)}`")
    if arms:
        lines.append(
            f"- 需逐一判定 `predicted_arm_verdicts` 的对照配置臂: `{json.dumps(arms, ensure_ascii=False)}` "
            "(取值 `AFFECTED` 或 `SAFE`)",
        )
    lines.append(
        "- 请在回复末尾输出唯一一个 ```json ... ``` 对象，包含字段："
        "`case_id`, `predicted_status`, `predicted_fixes`, `predicted_tag_verdicts`, `predicted_arm_verdicts`。",
    )
    return "\n".join(lines) + "\n"


def _extract_last_json_object(text: str) -> dict[str, Any] | None:
    """Find and parse the last balanced JSON object in free-form text."""
    end = text.rfind("}")
    while end != -1:
        depth = 0
        in_str = False
        esc = False
        for idx in range(end, -1, -1):
            ch = text[idx]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "}":
                depth += 1
            elif ch == "{":
                depth -= 1
                if depth == 0:
                    candidate = text[idx : end + 1]
                    try:
                        parsed = json.loads(candidate)
                    except json.JSONDecodeError:
                        break
                    if isinstance(parsed, dict):
                        return parsed
                    break
        end = text.rfind("}", 0, end)
    return None


def extract_prediction(case_id: str, raw_answer: str) -> tuple[dict[str, Any], bool]:
    """Extract a `SCHEMA.md`-compliant prediction dict from a contestant's raw output.

    Tries direct JSON parsing first, then the last fenced JSON code block, then the last
    balanced `{...}` object in stdout.

    Args:
        case_id: Expected case identifier (enforced on the returned record).
        raw_answer: Raw stdout or model completion text.

    Returns:
        Tuple `(prediction_dict, parse_ok)` where `parse_ok` is True when valid JSON with a
        recognized prediction field was extracted.
    """
    text = raw_answer.strip()
    parsed: dict[str, Any] | None = None
    if text:
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                parsed = obj
        except json.JSONDecodeError:
            parsed = None

    if parsed is None and text:
        matches = _JSON_FENCE_RE.findall(text)
        for block in reversed(matches):
            try:
                obj = json.loads(block)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                parsed = obj
                break

    if parsed is None and text:
        parsed = _extract_last_json_object(text)

    if parsed is None:
        return (
            {
                "case_id": case_id,
                "predicted_status": "",
                "predicted_fixes": [],
                "predicted_tag_verdicts": {},
                "predicted_arm_verdicts": {},
            },
            False,
        )

    status = parsed.get("predicted_status") or parsed.get("status") or ""
    fixes = parsed.get("predicted_fixes")
    if fixes is None:
        fixes = parsed.get("fixes") or parsed.get("prs") or []
    tag_verdicts = parsed.get("predicted_tag_verdicts")
    if tag_verdicts is None:
        tag_verdicts = parsed.get("tag_verdicts") or {}
    arm_verdicts = parsed.get("predicted_arm_verdicts")
    if arm_verdicts is None:
        arm_verdicts = parsed.get("arm_verdicts") or {}

    has_signal = bool(
        (isinstance(status, str) and status.strip())
        or (isinstance(fixes, list) and fixes)
        or (isinstance(tag_verdicts, dict) and tag_verdicts),
    )
    return (
        {
            "case_id": case_id,
            "predicted_status": status if isinstance(status, str) else "",
            "predicted_fixes": fixes if isinstance(fixes, list) else [],
            "predicted_tag_verdicts": tag_verdicts if isinstance(tag_verdicts, dict) else {},
            "predicted_arm_verdicts": arm_verdicts if isinstance(arm_verdicts, dict) else {},
        },
        has_signal,
    )


def load_cases(
    dataset_root: Path = PACK_DIR,
    *,
    split: str = "dev",
    tracks: list[str] | None = None,
    case_ids: list[str] | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Load blinded case inputs (`case_meta.json` + `prompt.md`) without touching oracles.

    Args:
        dataset_root: Root directory of `eval/bench/pr-lookup-v1/`.
        split: One of `"mini-dev"` (5 dev cases: 1 per domain), `"dev"`, `"ood"`, or `"all"`.
        tracks: Optional track filter list (e.g., `["T1_post_merge", "T4a_unfixed_neg"]`).
        case_ids: Optional explicit list of `case_id` values to run.
        limit: Optional maximum number of cases after filtering.

    Returns:
        List of dicts `{case_id, split, meta, prompt_text, prompt_path, meta_path}`.
    """
    if split not in ("mini-dev", "dev", "ood", "all"):
        msg = f"Unsupported split: {split!r} (expected mini-dev, dev, ood, or all)"
        raise ValueError(msg)
    manifest = json.loads((dataset_root / "manifest.json").read_text(encoding="utf-8"))
    entries = list(manifest.get("cases", []))

    if split == "mini-dev":
        dev_entries = [c for c in entries if c["split"] == "dev"]
        picked: list[dict[str, Any]] = []
        seen_domains: set[str] = set()
        for entry in dev_entries:
            dom = entry["domain"]
            if dom not in seen_domains:
                picked.append(entry)
                seen_domains.add(dom)
        entries = picked
    elif split in ("dev", "ood"):
        entries = [c for c in entries if c["split"] == split]

    if tracks:
        wanted_tracks = set(tracks)
        entries = [c for c in entries if c["track"] in wanted_tracks]
    if case_ids:
        wanted_ids = set(case_ids)
        entries = [c for c in entries if c["case_id"] in wanted_ids]
    if limit is not None:
        entries = entries[:limit]

    loaded: list[dict[str, Any]] = []
    for entry in entries:
        cid = entry["case_id"]
        case_dir = dataset_root / "cases" / cid
        meta_path = case_dir / "case_meta.json"
        prompt_path = case_dir / "prompt.md"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        prompt_text = prompt_path.read_text(encoding="utf-8")
        loaded.append(
            {
                "case_id": cid,
                "split": entry["split"],
                "meta": meta,
                "prompt_text": prompt_text,
                "prompt_path": prompt_path,
                "meta_path": meta_path,
            },
        )
    return loaded


def run_cmd_contestant(
    case: dict[str, Any],
    *,
    cmd: str,
    cmd_json: bool = False,
    timeout_s: float = 300.0,
    meta_view_path: Path | None = None,
) -> ContestantResult:
    """Invoke an arbitrary CLI agent/harness against one blinded PR-lookup case.

    Args:
        case: Case dict returned by `load_cases`.
        cmd: Shell-tokenized command line executed via `subprocess.run` (no shell injection).
        cmd_json: When True, pipe JSON `{case_id, meta, prompt}` to stdin instead of raw text.
        meta_view_path: File holding the sanitized meta view; exposed as EVAL_CASE_META instead
            of the dataset's case_meta.json (default: a temp file next to nothing, i.e. the view
            is written under the system temp dir and deleted afterwards).
        timeout_s: Per-case timeout in seconds.

    Returns:
        `ContestantResult` with captured stdout, exit code, elapsed time, and optional error.
    """
    meta = sanitize_meta(case["meta"])
    rendered_prompt = build_user_prompt(meta, case["prompt_text"])
    argv = shlex.split(cmd)
    if cmd_json:
        stdin_text = json.dumps(
            {
                "case_id": case["case_id"],
                "meta": meta,
                "prompt": rendered_prompt,
            },
            ensure_ascii=False,
        )
    else:
        stdin_text = rendered_prompt

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["EVAL_CASE_ID"] = str(case["case_id"])
    env["EVAL_PROMPT_MD"] = str(case["prompt_path"])
    cleanup_view = meta_view_path is None
    if meta_view_path is None:
        meta_view_path = Path(tempfile.mkstemp(suffix=".json", prefix="eval-meta-")[1])
    meta_view_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    env["EVAL_CASE_META"] = str(meta_view_path)
    env["EVAL_ASOF_CUTOFF"] = str(meta.get("asof_cutoff_utc") or "")
    env["EVAL_TARGET_TAGS"] = json.dumps(meta.get("target_tags") or [], ensure_ascii=False)

    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            argv,
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
          env=env,
            timeout=timeout_s,
            check=False,
        )
        if cleanup_view:
            meta_view_path.unlink(missing_ok=True)
        return ContestantResult(
            answer=proc.stdout.strip(),
            exit_code=proc.returncode,
            elapsed_s=round(time.monotonic() - t0, 2),
            error=(proc.stderr.strip()[:500] if proc.returncode != 0 and proc.stderr else None),
        )
    except subprocess.TimeoutExpired:
        if cleanup_view:
            meta_view_path.unlink(missing_ok=True)
        return ContestantResult(answer="", exit_code=124, elapsed_s=round(time.monotonic() - t0, 2), error="timeout")


def run_openai_api_contestant(
    case: dict[str, Any],
    *,
    model: str,
    api_base: str,
    api_key: str,
    no_system_prompt: bool = False,
    timeout_s: float = 180.0,
) -> ContestantResult:
    """Invoke any OpenAI-compatible `/chat/completions` endpoint on one blinded PR-lookup case.

    Args:
        case: Case dict returned by `load_cases`.
        model: Model identifier passed to `/chat/completions`.
        api_base: OpenAI-compatible base URL (must start with `http://` or `https://`).
        api_key: Bearer token for `api_base`.
        no_system_prompt: Omit the neutral system prompt when True.
        timeout_s: Request timeout in seconds.

    Returns:
        `ContestantResult` with completion text and token counts.
    """
    rendered_prompt = build_user_prompt(case["meta"], case["prompt_text"])
    messages: list[dict[str, str]] = []
    if not no_system_prompt:
        messages.append({"role": "system", "content": NEUTRAL_SYSTEM_PROMPT})
    messages.append({"role": "user", "content": rendered_prompt})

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


def score_subset(
    dataset_root: Path,
    predictions: dict[str, dict[str, Any]],
    *,
    case_ids: list[str],
    split_label: str,
) -> dict[str, Any]:
    """Evaluate predictions strictly over `case_ids` using `score_objective.py` primitives.

    Args:
        dataset_root: Root directory of `eval/bench/pr-lookup-v1/`.
        predictions: Mapping `case_id -> prediction dict` conforming to `SCHEMA.md`.
        case_ids: Exact case IDs evaluated in this run.
        split_label: Display label recorded in the summary (`mini-dev`, `dev`, `ood`, or `all`).

    Returns:
        Objective evaluation summary dict matching `score_objective.evaluate_predictions` schema.
    """
    if split_label in ("dev", "ood", "all"):
        manifest = json.loads((dataset_root / "manifest.json").read_text(encoding="utf-8"))
        full_ids = [
            c["case_id"]
            for c in manifest["cases"]
            if split_label == "all" or c["split"] == split_label
        ]
        if set(case_ids) == set(full_ids):
            return scorer.evaluate_predictions(dataset_root, predictions, split=split_label)

    records: list[dict[str, Any]] = []
    by_track: dict[str, list[dict[str, Any]]] = {}
    by_domain: dict[str, list[dict[str, Any]]] = {}
    for cid in case_ids:
        oracle = json.loads((dataset_root / "oracles" / f"{cid}.oracle.json").read_text(encoding="utf-8"))
        rec = scorer.score_single_case(oracle, predictions.get(cid))
        records.append(rec)
        by_track.setdefault(oracle["track"], []).append(rec)
        by_domain.setdefault(oracle["domain"], []).append(rec)
    return {
        "schema_version": "pr-lookup-score-v1",
        "split": split_label,
        "overall": scorer.aggregate_records(records),
        "by_track": {k: scorer.aggregate_records(v) for k, v in sorted(by_track.items())},
        "by_domain": {k: scorer.aggregate_records(v) for k, v in sorted(by_domain.items())},
        "per_case": records,
    }


def run_preflight(
    *,
    dataset_root: Path,
    split: str,
    backend: str,
    cmd: str,
    model: str,
    api_base: str,
    api_key: str,
    cases: list[dict[str, Any]],
) -> bool:
    """Verify dataset integrity, case loading, and contestant backend reachability before running."""
    print(f"=== PREFLIGHT CHECK (split={split}, backend={backend}, cases={len(cases)}) ===", flush=True)
    if not cases:
        print("PREFLIGHT_STATUS=FAIL (no cases matched filters)")
        return False
    if backend == "cmd":
        if not cmd:
            print("PREFLIGHT_STATUS=FAIL (--cmd is required for backend=cmd)")
            return False
        smoke_case = {
            "case_id": "preflight-smoke",
            "meta": {"case_id": "preflight-smoke", "asof_cutoff_utc": "2026-01-01T00:00:00Z"},
            "prompt_text": 'Output JSON: {"case_id": "preflight-smoke", "predicted_status": "CLEAN_SAFE"}',
            "prompt_path": dataset_root / "manifest.json",
            "meta_path": dataset_root / "manifest.json",
        }
        res = run_cmd_contestant(smoke_case, cmd=cmd, timeout_s=30.0)
        ok = res.exit_code == 0 and bool(res.answer)
        print(f"cmd_smoke_exit={res.exit_code} answer_len={len(res.answer)}")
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
    parser = argparse.ArgumentParser(description="Black-box runner for eval/bench/pr-lookup-v1 (PR-Bench v1.0).")
    parser.add_argument("--dataset-root", type=Path, default=PACK_DIR)
    parser.add_argument("--split", choices=("mini-dev", "dev", "ood", "all"), default="dev")
    parser.add_argument("--track", action="append", default=None, help="Filter by track (repeatable).")
    parser.add_argument("--ids", default="", help="Comma-separated case IDs to run.")
    parser.add_argument("--limit", type=int, default=None, help="Run only the first N selected cases.")
    parser.add_argument("--backend", choices=("cmd", "openai-api"), default="cmd")
    parser.add_argument("--cmd", default=f"{sys.executable} -c 'import sys; print(sys.stdin.read()[:200])'")
    parser.add_argument("--cmd-json", action="store_true", help="Pipe JSON payload instead of raw text to --cmd.")
    parser.add_argument("--model", default="", help="Contestant model ID for backend=openai-api.")
    parser.add_argument("--api-base", default="", help="Contestant API base URL (or env CONTESTANT_BASE_URL).")
    parser.add_argument("--api-key", default="", help="Contestant API key (or env CONTESTANT_API_KEY).")
    parser.add_argument("--no-system-prompt", action="store_true")
    parser.add_argument("--no-score", action="store_true", help="Skip automatic score_objective.py evaluation.")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--timeout-s", type=float, default=300.0)
    parser.add_argument("--run-name", default="")
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--append", action="store_true", help="Allow appending to existing predictions (default refuses).")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for black-box PR-lookup evaluation and objective scoring."""
    _pin_utf8_stdio()
    args = _build_parser().parse_args(argv)
    dataset_root = args.dataset_root.resolve()
    case_ids = [s.strip() for s in args.ids.split(",") if s.strip()] if args.ids else None
    cases = load_cases(dataset_root, split=args.split, tracks=args.track, case_ids=case_ids, limit=args.limit)

    api_base = args.api_base or os.environ.get("CONTESTANT_BASE_URL", "")
    api_key = args.api_key or os.environ.get("CONTESTANT_API_KEY", "")

    if args.preflight_only:
        ok = run_preflight(
            dataset_root=dataset_root,
            split=args.split,
            backend=args.backend,
            cmd=args.cmd,
            model=args.model,
            api_base=api_base,
            api_key=api_key,
            cases=cases,
        )
        return 0 if ok else 2

    if not cases:
        print("No cases matched filters.", file=sys.stderr)
        return 2
    if args.backend == "openai-api" and not (args.model and api_base and api_key):
        print("--backend openai-api requires --model and CONTESTANT_BASE_URL / CONTESTANT_API_KEY.", file=sys.stderr)
        return 2

    now = datetime.now(tz=UTC)
    day = now.strftime("%Y-%m-%d")
    ts = now.strftime("%Y%m%dT%H%M%SZ")
    run_name = args.run_name or f"{args.split}-{args.backend}-{ts}"
    run_dir = args.out_dir or (REPO_ROOT / "eval-reports" / "bench" / day / f"pr-lookup-v1-{run_name}")
    run_dir.mkdir(parents=True, exist_ok=True)
    preds_jsonl = run_dir / "predictions.jsonl"
    raw_jsonl = run_dir / "raw_runs.jsonl"
    if preds_jsonl.is_file() and preds_jsonl.read_text(encoding="utf-8").strip() and not args.append:
        print(
            f"ERROR: {preds_jsonl} already has records; re-running would append duplicates. "
            "Pass a different --out-dir, or --append to continue the same run.",
            file=sys.stderr,
        )
        return 2
    run_meta = build_run_meta(
        model=args.model if args.backend == "openai-api" else f"cmd:{args.cmd}",
        temperature=0.0 if args.backend == "openai-api" else None,
        system_prompt=None if args.no_system_prompt or args.backend == "cmd" else NEUTRAL_SYSTEM_PROMPT,
        cases=cases,
        dataset_root=dataset_root,
    )
    meta_views_dir = run_dir / "meta_views"
    meta_views_dir.mkdir(exist_ok=True)

    write_lock = threading.Lock()
    predictions_map: dict[str, dict[str, Any]] = {}
    parse_ok_count = 0

    def _run_one(case: dict[str, Any]) -> tuple[str, dict[str, Any], bool]:
        cid = case["case_id"]
        meta_view = meta_views_dir / f"{cid}.json"
        if args.backend == "cmd":
            res = run_cmd_contestant(case, cmd=args.cmd, cmd_json=args.cmd_json, timeout_s=args.timeout_s, meta_view_path=meta_view)
        else:
            res = run_openai_api_contestant(
                case,
                model=args.model,
                api_base=api_base,
                api_key=api_key,
                no_system_prompt=args.no_system_prompt,
                timeout_s=args.timeout_s,
            )

        pred, parse_ok = extract_prediction(cid, res.answer)
        raw_rec = {
            "case_id": cid,
            "run_meta_sha256": hashlib.sha256(json.dumps(run_meta, sort_keys=True).encode("utf-8")).hexdigest(),
            "split": case["split"],
            "track": case["meta"]["track"],
            "domain": case["meta"]["domain"],
            "backend": args.backend,
            "exit_code": res.exit_code,
            "elapsed_s": res.elapsed_s,
            "parse_ok": parse_ok,
            "prompt_tokens": res.prompt_tokens,
            "cached_tokens": res.cached_tokens,
            "completion_tokens": res.completion_tokens,
            "error": res.error,
            "prediction": pred,
            "raw_answer": res.answer,
        }
        with write_lock:
            with preds_jsonl.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(pred, ensure_ascii=False) + "\n")
            with raw_jsonl.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(raw_rec, ensure_ascii=False) + "\n")
            # Sealed-OOD console guard: print only opaque case_id and execution status.
            print(
                f"  [done] {cid} exit={res.exit_code} parse_ok={parse_ok} t={res.elapsed_s:.1f}s",
                flush=True,
            )
        return cid, pred, parse_ok

    with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
        futs = [pool.submit(_run_one, c) for c in cases]
        for fut in as_completed(futs):
            cid, pred, ok = fut.result()
            predictions_map[cid] = pred
            if ok:
                parse_ok_count += 1

    print(
        f"Completed {len(cases)} cases (parse_ok={parse_ok_count}/{len(cases)}). "
        f"Predictions: {preds_jsonl}",
        flush=True,
    )
    if not args.no_score:
        summary = score_subset(
            dataset_root,
            predictions_map,
            case_ids=[c["case_id"] for c in cases],
            split_label=args.split,
        )
        summary["run_meta"] = run_meta
        (run_dir / "score_summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        scorer.print_summary(summary)
    (run_dir / "run_meta.json").write_text(json.dumps(run_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
