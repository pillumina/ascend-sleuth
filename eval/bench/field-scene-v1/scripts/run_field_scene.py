#!/usr/bin/env python3
"""field-scene-v1 黑盒入口：mock 后端零 API 预检，cmd 后端留给手动抽样跑批。

用法：
  python3 eval/bench/field-scene-v1/scripts/run_field_scene.py --mini-dev --backend mock --preflight-only
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from state_machine import (
    PACK_DIR,
    REPO_ROOT,
    FieldStateMachine,
    compliant_result,
    load_manifest,
    load_sample,
    stage_problem,
)
from log_sandbox import ReadOnlyLogSandbox, SandboxError
from score_field_scene import aggregate_scores, score_result
from eval_bench import runner, tasks as _tasks  # noqa: E402

SCORE_VERSION = "field-scene-v1"


def select_samples(pack_dir: Path, *, mini_dev: bool = False) -> list[dict[str, Any]]:
    manifest = load_manifest(pack_dir)
    cases = list(manifest.get("cases") or [])
    if not mini_dev:
        return cases
    picked: list[dict[str, Any]] = []
    seen_slices: set[str] = set()
    for c in cases:
        if c.get("slice") not in seen_slices:
            seen_slices.add(str(c.get("slice")))
            picked.append(c)
    for c in cases:
        if c not in picked:
            picked.append(c)
            break
    return picked


def _mock_run_one(sample_path: Path, sample: dict[str, Any], pack_dir: Path, work_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    stage_problem(sample_path, work_dir / "input")
    machine = FieldStateMachine(sample)
    initial = machine.initial_message()
    if not initial:
        raise ValueError(f"{sample.get('id')}: 首轮题面为空")
    sandbox = ReadOnlyLogSandbox(sample, pack_dir)
    try:
        # 用沙箱实际读取决定性证据所在行，再组装 mock 结果（同时验证只读日志沙箱可读）
        result = compliant_result(sample)
        for cit in (result.get("final") or {}).get("citations") or []:
            lines = sandbox.read_lines(str(cit["file"]), int(cit["line"]), int(cit["line"]))
            if not lines:
                raise SandboxError(f"{sample.get('id')}: 引用行读不到 {cit['file']}:{cit['line']}")
            cit["quote"] = lines[0]
        for turn in result.get("turns") or []:
            for cmd in turn.get("commands") or []:
                machine.submit_command(cmd, int(turn.get("round", 1)))
        scored = score_result(sample, result, pack_dir=pack_dir, evidence_root=sandbox.root)
        scored["submetrics"]["log_sandbox"] = sandbox.snapshot_stats()
        scored["state_machine_violations"] = list(machine.violations)
        return result, scored
    finally:
        sandbox.cleanup()


def _cmd_run_one(
    sample_path: Path,
    sample: dict[str, Any],
    pack_dir: Path,
    work_dir: Path,
    cmd: str,
    timeout_s: float,
) -> tuple[dict[str, Any], dict[str, Any]]:
    problem_md = stage_problem(sample_path, work_dir / "input")
    if not cmd:
        raise ValueError("--backend cmd 需要 --cmd")
    sandbox = ReadOnlyLogSandbox(sample, pack_dir)
    try:
        env = dict(os.environ)
        env.update(
            {
                "FIELD_SCENE_SAMPLE_ID": str(sample.get("id")),
                "FIELD_SCENE_PROBLEM_MD": str(problem_md),
                "FIELD_SCENE_LOGS_DIR": str(sandbox.root),
                "FIELD_SCENE_ASOF_CUTOFF": str((sample.get("proposed") or {}).get("asof_cutoff_utc") or ""),
            }
        )
        argv = shlex.split(cmd)
        proc = subprocess.run(
            argv,
            cwd=str(work_dir),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"外部命令退出 {proc.returncode}: {proc.stderr[:300]}")
        result = json.loads(proc.stdout)
        if not isinstance(result, dict):
            raise ValueError("外部命令 stdout 必须是结果 JSON 对象")
        scored = score_result(sample, result, pack_dir=pack_dir, evidence_root=sandbox.root)
        scored["submetrics"]["log_sandbox"] = sandbox.snapshot_stats()
        return result, scored
    finally:
        sandbox.cleanup()


def _pin_utf8_stdio() -> None:
    """Pin stdout/stderr to UTF-8 so Chinese output does not fail on Windows cp1252 pipes."""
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


def build_run_meta(
    *,
    backend: str,
    model_id: str,
    entries: list[dict[str, Any]],
    pack_dir: Path,
    arm: str,
    sandbox: str,
    cmd: str,
    seed: int | None = None,
) -> dict[str, Any]:
    task_fields = _tasks.run_meta_task_fields(pack_dir, arm=arm)
    h = hashlib.sha256()
    for entry in sorted(entries, key=lambda e: str(e.get("id"))):
        h.update(f"{entry.get('id')}:{entry.get('sample_sha256')}\n".encode("utf-8"))
    if backend == "mock":
        model_label = model_id or "mock"
    else:
        model_label = model_id or "unknown"
    return {
        "runner_version": runner.RUNNER_VERSION,
        "score_version": SCORE_VERSION,
        "contestant_backend": backend,
        "model_id": model_label,
        "contestant_backend_model": model_label,
        "temperature": None,
        "seed": seed,
        "judge_models": [],
        "system_prompt_sha256": hashlib.sha256(b"").hexdigest(),
        "pack_sha256": h.hexdigest(),
        "sleuth_commit": runner.git_head(REPO_ROOT),
        "sandbox": sandbox,
        "created_at": runner.now_iso(),
        "task_id": task_fields["task_id"],
        "arm": arm,
        "env_arm": task_fields["env_arm"],
        "case_ids_sha256": _tasks.case_ids_sha256(str(e.get("id")) for e in entries),
        "scorers": task_fields["scorers"],
        "task_fingerprint": task_fields["task_fingerprint"],
        "kb_digest": _tasks.kb_digest(REPO_ROOT),
        "strip_set_sha256": _tasks.strip_set_sha256(),
        "cmd_sha256": hashlib.sha256(cmd.encode("utf-8")).hexdigest() if backend == "cmd" and cmd else None,
    }


def main(argv: list[str] | None = None) -> int:
    _pin_utf8_stdio()
    ap = argparse.ArgumentParser(description="field-scene-v1 黑盒入口（试点只做 dev 题）")
    ap.add_argument("--pack-dir", type=Path, default=PACK_DIR)
    ap.add_argument("--split", choices=("dev",), default="dev")
    ap.add_argument("--mini-dev", action="store_true", help="取三切片各 1 题再加大日志切片 1 题，共 4 题")
    ap.add_argument("--backend", choices=("mock", "cmd"), default="mock")
    ap.add_argument("--cmd", default="", help="backend=cmd 时的外部命令（stdout 输出结果 JSON）")
    ap.add_argument("--model-id", default="", help="cmd 后端的被测模型标识；不给记 unknown，比较时拒绝")
    ap.add_argument("--arm", choices=("bare", "kb-only", "full"), default="bare")
    ap.add_argument("--sandbox", default="none")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--timeout-s", type=float, default=600.0)
    ap.add_argument("--preflight-only", action="store_true")
    ap.add_argument("--out-dir", type=Path, default=None, help="持久运行目录；compare 需要带 run_meta.json 的持久目录")
    args = ap.parse_args(argv)

    pack_dir = args.pack_dir.resolve()
    entries = select_samples(pack_dir, mini_dev=args.mini_dev)
    if not entries:
        print("没有符合条件的题目。", file=sys.stderr)
        return 2

    scored_all: list[dict[str, Any]] = []
    results: dict[str, Any] = {}
    temp_ctx = tempfile.TemporaryDirectory(prefix="field-scene-run-")
    root_tmp = Path(temp_ctx.name)
    out_dir = args.out_dir.resolve() if args.out_dir else None
    run_meta = build_run_meta(
        backend=args.backend,
        model_id=args.model_id,
        entries=entries,
        pack_dir=pack_dir,
        arm=args.arm,
        sandbox=args.sandbox,
        cmd=args.cmd,
        seed=args.seed,
    )
    try:
        if out_dir:
            out_dir.mkdir(parents=True, exist_ok=True)
            runner.write_run_meta(out_dir, run_meta)
        for entry in entries:
            sid = str(entry["id"])
            sample_path = pack_dir / str(entry["sample_file"])
            sample = load_sample(sample_path)
            work_dir = (out_dir / "cases" / sid) if out_dir else (root_tmp / sid)
            work_dir.mkdir(parents=True, exist_ok=True)
            try:
                if args.backend == "mock":
                    result, scored = _mock_run_one(sample_path, sample, pack_dir, work_dir)
                else:
                    result, scored = _cmd_run_one(sample_path, sample, pack_dir, work_dir, args.cmd, args.timeout_s)
            except Exception as exc:  # noqa: BLE001
                print(f"  [ERROR] {sid} ({entry.get('slice')}): {exc}", file=sys.stderr)
                return 2
            results[sid] = result
            scored_all.append(scored)
            mark = "PASS" if scored["passed"] else "FAIL"
            veto_rules = ",".join(sorted({v["rule"] for v in scored.get("vetoes") or []})) or "-"
            print(f"  [{mark}] {sid} [{entry.get('slice')}] vetoes={veto_rules}")
            if out_dir:
                case_out = out_dir / "cases" / sid
                (case_out / "result.json").write_text(
                    json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                (case_out / "score.json").write_text(
                    json.dumps(scored, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
    finally:
        temp_ctx.cleanup()

    summary = aggregate_scores(scored_all)
    print("汇总：" + json.dumps(summary, ensure_ascii=False))
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (out_dir / "results.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    all_ok = all(s["passed"] for s in scored_all)
    if args.preflight_only:
        print(f"PREFLIGHT_STATUS={'PASS' if all_ok else 'FAIL'}")
    return 0 if all_ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
