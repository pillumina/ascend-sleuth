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
import sys
import shutil
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

PACK_DIR = Path(__file__).resolve().parents[1]
_SCRIPTS_DIR = str(Path(__file__).resolve().parents[4] / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

# Keys of `cases/<id>/case_meta.json` that may be shown to a contestant. `track` and
# `symptom_type` are deliberately absent: they name the answer category (for example
# `T4a_unfixed_neg` says "there is no fix"), so exposing them turns the anti-fabrication
# metric into a free score.
CONTESTANT_META_KEYS = ("case_id", "split", "domain", "hardware", "asof_cutoff_utc", "target_tags", "paired_arms")


def sanitize_meta(meta: dict[str, Any]) -> dict[str, Any]:
    """Return the contestant-facing view of a case_meta.json (answer-category labels removed)."""
    return {k: meta[k] for k in CONTESTANT_META_KEYS if k in meta}


def build_run_meta(
    *,
    model: str,
    temperature: float | None,
    system_prompt: str | None,
    cases: list[dict[str, Any]],
    dataset_root: Path,
    seed: int | None = None,
    sandbox: str = "none",
    arm: str = "bare",
    task_id: str | None = None,
    sleuth_root: Path | None = None,
    cmd: str | None = None,
    contestant_backend: str = "cmd",
    model_id: str | None = None,
) -> dict[str, Any]:
    """Collect everything needed to decide later whether two runs are comparable."""
    h = hashlib.sha256()
    for case in sorted(cases, key=lambda c: str(c["case_id"])):
        h.update(hashlib.sha256(case["prompt_text"].encode("utf-8")).hexdigest().encode("ascii"))
    task_fields = _tasks.run_meta_task_fields(dataset_root, arm=arm, task_id=task_id)
    source_root = runner.source_root(sleuth_root)
    identity = runner.source_checkout_identity(source_root)
    return {
        "runner_version": RUNNER_VERSION,
        "score_version": scorer.SCORE_VERSION,
        "dataset": "pr-lookup-v1",
        "contestant_backend": contestant_backend,
        "model_id": model_id if model_id is not None else model,
        "contestant_backend_model": model,
        "temperature": temperature,
        "seed": seed,
        "judge_models": [],
        "system_prompt_sha256": hashlib.sha256((system_prompt or "").encode("utf-8")).hexdigest(),
        "pack_sha256": h.hexdigest(),
        "sleuth_commit": identity["sleuth_commit"],
        "kb_digest": identity["kb_digest"],
        "strip_set_sha256": asof.strip_set_sha256(),
        "sandbox": sandbox,
        "created_at": runner.now_iso(),
        "task_id": task_fields["task_id"],
        "arm": arm,
        "env_arm": task_fields["env_arm"],
        "case_ids_sha256": _tasks.case_ids_sha256(c["case_id"] for c in cases),
        "scorers": task_fields["scorers"],
        "task_fingerprint": task_fields["task_fingerprint"],
        "cmd_sha256": hashlib.sha256(cmd.encode("utf-8")).hexdigest() if cmd else None,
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
from eval_bench import pack as _pack  # noqa: E402

scorer = _pack.load_sibling("score_objective", __file__)

from eval_bench import asof, parse, runner, tasks as _tasks  # noqa: E402

RUNNER_VERSION = runner.RUNNER_VERSION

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



ContestantResult = runner.ContestantResult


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


def extract_prediction(case_id: str, raw_answer: str) -> tuple[dict[str, Any], bool]:
    """Extract a `SCHEMA.md`-compliant prediction dict from a contestant's raw output.

    Tries the whole text as JSON, then the last fenced ```json block, then the last
    balanced `{...}` object (shared primitives: scripts/eval_bench/parse.py).
    """
    text = raw_answer.strip()
    parsed: dict[str, Any] | None = None
    if text:
        parsed = parse.parse_whole(text)
    if parsed is None and text:
        parsed = parse.last_fenced_json(text)
    if parsed is None and text:
        parsed = parse.extract_last_json_object(text)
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
    trace_path: Path | None = None,
    repos_dir: Path | None = None,
    model_id: str = "",
) -> ContestantResult:
    """Invoke an arbitrary CLI agent/harness against one blinded PR-lookup case (shared runner).

    `repos_dir` (optional) is an as-of source snapshot exported for this case; it is exposed
    as EVAL_REPOS_DIR so the contestant can search code instead of recalling PR numbers.

    The contestant sees the sanitized meta view (`sanitize_meta`), never the dataset's
    case_meta.json: `track` and `symptom_type` name the answer category.
    """
    meta = sanitize_meta(case["meta"])
    rendered_prompt = build_user_prompt(meta, case["prompt_text"])
    if cmd_json:
        stdin_text = json.dumps({"case_id": case["case_id"], "meta": meta, "prompt": rendered_prompt}, ensure_ascii=False)
    else:
        stdin_text = rendered_prompt
    cleanup_view = meta_view_path is None
    if meta_view_path is None:
        fd, tmp_name = tempfile.mkstemp(suffix=".json", prefix="eval-meta-")
        os.close(fd)  # Windows refuses to delete a file whose handle is still open
        meta_view_path = Path(tmp_name)
    meta_view_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    env_extra = {
        "EVAL_CASE_ID": str(case["case_id"]),
        "EVAL_PROMPT_MD": str(case["prompt_path"]),
        "EVAL_CASE_META": str(meta_view_path),
        "EVAL_ASOF_CUTOFF": str(meta.get("asof_cutoff_utc") or ""),
        "EVAL_TARGET_TAGS": json.dumps(meta.get("target_tags") or [], ensure_ascii=False),
        "EVAL_REPOS_DIR": str(repos_dir) if repos_dir is not None else "",
        "EVAL_MODEL_ID": model_id,
    }
    try:
        return runner.cmd_contestant(stdin_text, cmd=cmd, env_extra=env_extra, timeout_s=timeout_s, trace_path=trace_path)
    finally:
        if cleanup_view:
            meta_view_path.unlink(missing_ok=True)


def stage_repo_snapshot(case: dict[str, Any], oracle: dict[str, Any], *, dest: Path, repo_paths: dict[str, Path]) -> dict[str, Any]:
    """Export history-free source snapshots for this case at its `asof_cutoff_utc`.

    The fix commits recorded in the oracle are passed as forbidden ancestors, so a snapshot
    that already contains a fix is rejected instead of silently handed to the contestant.
    """
    asof = _asof_mod()
    return asof.prepare_workspace_asof(
        dest,
        cutoff_utc=str(case["meta"].get("asof_cutoff_utc") or ""),
        repo_paths=repo_paths,
        forbid_shas=[str(f["sha"]) for f in oracle.get("expected_fixes", []) if f.get("sha")],
    )


def _asof_mod():
    from eval_bench import asof

    return asof


def _parse_repo_paths(specs: list[str]) -> dict[str, Path]:
    repo_paths: dict[str, Path] = {}
    for spec in specs:
        if "=" not in spec:
            msg = f"--repo-path must use `owner/repo=/path` format, got {spec!r}"
            raise ValueError(msg)
        key, raw_path = spec.split("=", 1)
        repo_paths[key.strip()] = Path(raw_path.strip())
    return repo_paths


def run_openai_api_contestant(
    case: dict[str, Any],
    *,
    model: str,
    api_base: str,
    api_key: str,
    no_system_prompt: bool = False,
    timeout_s: float = 180.0,
    seed: int | None = None,
) -> ContestantResult:
    """Invoke any OpenAI-compatible `/chat/completions` endpoint on one blinded PR-lookup case."""
    rendered_prompt = build_user_prompt(sanitize_meta(case["meta"]), case["prompt_text"])
    return runner.openai_contestant(
        rendered_prompt,
        model=model,
        api_base=api_base,
        api_key=api_key,
        system_prompt=None if no_system_prompt else NEUTRAL_SYSTEM_PROMPT,
        timeout_s=timeout_s,
        seed=seed,
    )


def score_subset(
    dataset_root: Path,
    predictions: dict[str, dict[str, Any]],
    *,
    case_ids: list[str],
    split_label: str,
    measurements: dict[str, dict[str, Any]] | None = None,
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
            return scorer.evaluate_predictions(
                dataset_root, predictions, split=split_label, measurements=measurements
            )

    records: list[dict[str, Any]] = []
    by_track: dict[str, list[dict[str, Any]]] = {}
    by_domain: dict[str, list[dict[str, Any]]] = {}
    status_by_id = measurements or {}
    for cid in case_ids:
        oracle = json.loads((dataset_root / "oracles" / f"{cid}.oracle.json").read_text(encoding="utf-8"))
        status = status_by_id.get(str(cid)) or {}
        rec = scorer.score_single_case(
            oracle,
            predictions.get(cid),
            measurement=str(status.get("measurement") or "valid"),
            flags=list(status.get("flags") or []),
            arm=status.get("arm") if isinstance(status.get("arm"), str) else None,
            env=status.get("env") if isinstance(status.get("env"), dict) else None,
        )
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
    if backend == "mock":
        print("mock_smoke_ok=True")
        print("PREFLIGHT_STATUS=PASS")
        return True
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
    parser = argparse.ArgumentParser(description="Black-box runner for eval/bench/pr-lookup-v1 (PR-Bench v1.0).")
    parser.add_argument("--dataset-root", type=Path, default=PACK_DIR)
    parser.add_argument("--split", choices=("mini-dev", "dev", "ood", "all"), default="dev")
    parser.add_argument("--track", action="append", default=None, help="Filter by track (repeatable).")
    parser.add_argument("--ids", default="", help="Comma-separated case IDs to run.")
    parser.add_argument("--limit", type=int, default=None, help="Run only the first N selected cases.")
    parser.add_argument("--backend", choices=("cmd", "openai-api", "mock"), default="cmd")
    parser.add_argument("--cmd", default=f"{sys.executable} -c 'import sys; print(sys.stdin.read()[:200])'")
    parser.add_argument("--cmd-json", action="store_true", help="Pipe JSON payload instead of raw text to --cmd.")
    parser.add_argument("--model", default="", help="Contestant model ID for backend=openai-api.")
    parser.add_argument(
        "--model-id",
        default="",
        help="Explicit contestant model identity for backend=cmd; omitted records unknown and refuses compare.",
    )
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
    parser.add_argument("--seed", type=int, default=None, help="Sampling seed for the contestant model (default: not sent).")
    parser.add_argument("--repo-path", action="append", default=[], help="Explicit repo mapping `owner/repo=/abs/path` (repeatable); exports an as-of snapshot per case and exposes EVAL_REPOS_DIR.")
    parser.add_argument("--keep-sandbox", action="store_true", help="Keep exported per-case repo snapshots after each case (default cleans up).")
    parser.add_argument("--arm", choices=("bare", "kb-only", "full"), default=None, help="Evaluation arm from the task declaration.")
    parser.add_argument("--task-id", default=None, help="Task declaration id from manifest tasks (default: first declaring the arm).")
    parser.add_argument("--sleuth-root", type=Path, default=None, help="源检出根（剥离前）；默认运行器所在仓库根，不用 EVAL_SLEUTH_DIR。")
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
            model=args.model or args.model_id,
            api_base=api_base,
            api_key=api_key,
            cases=cases,
        )
        return 0 if ok else 2

    if not cases:
        print("No cases matched filters.", file=sys.stderr)
        return 2
    if args.backend == "openai-api" and not ((args.model or args.model_id) and api_base and api_key):
        print("--backend openai-api requires --model (or --model-id) and CONTESTANT_BASE_URL / CONTESTANT_API_KEY.", file=sys.stderr)
        return 2

    run_name = args.run_name or f"{args.split}-{args.backend}-{runner.now_iso()[:19].replace('-', '').replace(':', '')}Z"
    default_root = REPO_ROOT / "eval-reports" / "bench" / runner.now_iso()[:10]
    try:
        run_dir = runner.open_run_dir(
            default_root, f"pr-lookup-v1-{run_name}", out_dir=args.out_dir, append=args.append, results_name="predictions.jsonl"
        )
    except SystemExit as exc:
        return int(exc.code or 2)
    preds_jsonl = run_dir / "predictions.jsonl"
    raw_jsonl = run_dir / "raw_runs.jsonl"
    repo_paths = _parse_repo_paths(args.repo_path) if args.repo_path else {}
    arm = args.arm or "bare"
    model_identity, backend_model = runner.resolve_model_identity(
        args.backend, model=args.model, model_id=args.model_id
    )
    run_meta = build_run_meta(
        model=backend_model,
        temperature=0.0 if args.backend == "openai-api" else None,
        system_prompt=None if args.no_system_prompt or args.backend == "cmd" else NEUTRAL_SYSTEM_PROMPT,
        cases=cases,
        dataset_root=dataset_root,
        seed=args.seed,
        sandbox="asof-repos" if repo_paths else "none",
        arm=arm,
        task_id=args.task_id,
        sleuth_root=args.sleuth_root,
        cmd=args.cmd if args.backend == "cmd" else None,
        contestant_backend=args.backend,
        model_id=model_identity,
    )
    meta_views_dir = run_dir / "meta_views"
    meta_views_dir.mkdir(exist_ok=True)
    run_meta_sha = runner.write_run_meta(run_dir, run_meta)
    env_arm = run_meta["env_arm"]
    trace_requirement = runner.trace_requirement(env_arm, arm)

    write_lock = threading.Lock()
    predictions_map: dict[str, dict[str, Any]] = {}
    measurements_map: dict[str, dict[str, Any]] = {}
    usage_map: dict[str, dict[str, Any]] = {}
    parse_ok_count = 0

    def _contestant(case: dict[str, Any], meta_view: Path, repos_dir: Path | None) -> ContestantResult:
        if args.backend == "mock":
            payload = {
                "case_id": case["case_id"],
                "predicted_status": "NO_EXISTING_FIX",
                "predicted_fixes": [],
                "predicted_tag_verdicts": {},
                "predicted_arm_verdicts": {},
            }
            return ContestantResult(answer=json.dumps(payload, ensure_ascii=False), exit_code=0, elapsed_s=0.0)
        if args.backend == "cmd":
            return run_cmd_contestant(
                case, cmd=args.cmd, cmd_json=args.cmd_json, timeout_s=args.timeout_s, meta_view_path=meta_view,
                trace_path=run_dir / "traces" / f"{case['case_id']}.yaml", repos_dir=repos_dir,
                model_id=args.model_id,
            )
        return run_openai_api_contestant(
            case,
            model=model_identity,
            api_base=api_base,
            api_key=api_key,
            no_system_prompt=args.no_system_prompt,
            timeout_s=args.timeout_s,
            seed=args.seed,
        )

    def _run_one(case: dict[str, Any]) -> tuple[str, dict[str, Any], bool, dict[str, Any]]:
        cid = case["case_id"]
        meta_view = meta_views_dir / f"{cid}.json"
        repos_dir = None
        sandbox_error: str | None = None
        if repo_paths:
            oracle = json.loads((dataset_root / "oracles" / f"{cid}.oracle.json").read_text(encoding="utf-8"))
            repos_dir = run_dir / "repos" / cid
            try:
                stage_repo_snapshot(case, oracle, dest=repos_dir, repo_paths=repo_paths)
            except (ValueError, OSError, RuntimeError, subprocess.CalledProcessError) as exc:
                sandbox_error = f"sandbox setup failed: {exc}"
        trace_candidate = (run_dir / "traces" / f"{cid}.yaml") if args.backend == "cmd" else None
        try:
            if sandbox_error is not None:
                res = ContestantResult(answer="", exit_code=1, elapsed_s=0.0, error=sandbox_error)
            else:
                res = _contestant(case, meta_view, repos_dir)
        finally:
            if repos_dir is not None and not args.keep_sandbox and repos_dir.exists():
                shutil.rmtree(repos_dir, ignore_errors=True)
        pred, parse_ok = extract_prediction(cid, res.answer)
        trace_path = runner.existing_trace_path(trace_candidate)
        usage = runner.collect_backend_usage(args.backend, res, trace_path=trace_candidate).as_dict()
        trace_text = trace_candidate.read_text(encoding="utf-8", errors="ignore") if trace_path and trace_candidate else None
        if sandbox_error is not None:
            measurement, flags = runner.MEASUREMENT_FAILED, []
        else:
            required_trace_missing = trace_requirement == "required" and trace_path is None
            measurement, flags = runner.classify_measurement(
                res,
                budget=env_arm.get("budget"),
                required_trace_missing=required_trace_missing,
                trace_text=trace_text,
                usage=usage,
                backend_kind=args.backend,
            )
            if measurement == "valid" and not parse_ok:
                flags = [*flags, "parse_failed"]
        raw_rec = {
            "case_id": cid,
            "run_meta_sha256": run_meta_sha,
            "arm": arm,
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
            "repos_exported": bool(repos_dir),
            "prediction": pred,
            "raw_answer": res.answer,
        }
        with write_lock:
            usage_map[cid] = usage
            runner.write_jsonl(preds_jsonl, [pred])
            runner.write_jsonl(raw_jsonl, [raw_rec])
            # Sealed-OOD console guard: print only opaque case_id and execution status.
            print(
                f"  [done] {cid} exit={res.exit_code} parse_ok={parse_ok} t={res.elapsed_s:.1f}s",
                flush=True,
            )
        return cid, pred, parse_ok, {"measurement": measurement, "flags": flags, "arm": arm, "env": env_arm}

    with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
        futs = [pool.submit(_run_one, c) for c in cases]
        for fut in as_completed(futs):
            cid, pred, ok, status = fut.result()
            predictions_map[cid] = pred
            measurements_map[cid] = status
            if ok:
                parse_ok_count += 1

    runner.write_usage(run_dir, usage_map)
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
            measurements=measurements_map,
        )
        summary["run_meta"] = run_meta
        runner.write_json(run_dir / "score_summary.json", summary)
        scorer.print_summary(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
