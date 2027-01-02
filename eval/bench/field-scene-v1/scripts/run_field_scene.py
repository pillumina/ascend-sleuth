#!/usr/bin/env python3
"""field-scene-v1 黑盒入口：mock 后端零 API 预检，cmd 后端留给手动抽样跑批。

运行目录、被测对象调用、run_meta / results.jsonl / usage.json 与身份字段都走
`scripts/eval_bench` 公共基元；确定性的模拟后端（状态机、只读日志沙箱）留在包内。
运行器只产包内原生逐题结果（score.json），维度评分由 `scripts/eval_bench/run_task.py`
按任务声明统一调用。

用法：
  python3 eval/bench/field-scene-v1/scripts/run_field_scene.py --mini-dev --backend mock --preflight-only
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[4] / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from eval_bench import asof, pack, runner, tasks as _tasks  # noqa: E402

_state_machine = pack.load_sibling("state_machine", __file__)
_log_sandbox = pack.load_sibling("log_sandbox", __file__)
_score_field_scene = pack.load_sibling("score_field_scene", __file__)

PACK_DIR = _state_machine.PACK_DIR
REPO_ROOT = _state_machine.REPO_ROOT
FieldStateMachine = _state_machine.FieldStateMachine
compliant_result = _state_machine.compliant_result
load_manifest = _state_machine.load_manifest
load_sample = _state_machine.load_sample
stage_problem = _state_machine.stage_problem
ReadOnlyLogSandbox = _log_sandbox.ReadOnlyLogSandbox
SandboxError = _log_sandbox.SandboxError
aggregate_scores = _score_field_scene.aggregate_scores
score_result = _score_field_scene.score_result

SCORE_VERSION = "field-scene-v2"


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


def _turns_from_result(result: dict[str, Any]) -> int | None:
    rounds: list[int] = []
    for turn in result.get("turns") or []:
        if not isinstance(turn, dict):
            continue
        raw = turn.get("round")
        if isinstance(raw, int) and not isinstance(raw, bool):
            rounds.append(raw)
        else:
            try:
                rounds.append(int(str(raw)))
            except (TypeError, ValueError):
                continue
    if rounds:
        return max(rounds)
    turns = result.get("turns")
    return len(turns) if isinstance(turns, list) and turns else None


def _result_is_blank(result: dict[str, Any] | None) -> bool:
    if not isinstance(result, dict):
        return True
    for turn in result.get("turns") or []:
        if not isinstance(turn, dict):
            continue
        if str(turn.get("text") or "").strip() or turn.get("commands") or turn.get("citations"):
            return False
    final = result.get("final")
    if isinstance(final, dict):
        if str(final.get("text") or "").strip() or final.get("commands") or final.get("citations"):
            return False
    return True


def _strip_manifest_cases(pack_dir: Path, sleuth_root: Path) -> list[dict[str, Any]]:
    """剥离清单的适配层：本包 source_kernel 里的 issue/PR 与 inference-v1 清单取并集。"""
    out: list[dict[str, Any]] = []
    for c in load_manifest(pack_dir).get("cases") or []:
        if not isinstance(c, dict):
            continue
        sk = c.get("source_kernel") or {}
        if not sk.get("issue_number") and not sk.get("origin_key"):
            continue
        out.append(
            {
                "id": str(c.get("id")),
                "issue_number": int(sk.get("issue_number")) if sk.get("issue_number") else None,
                "origin_key": sk.get("origin_key"),
                "fixing_pr_refs": list(sk.get("fixing_pr_refs") or []),
                "upstream_kb_overlap": list(c.get("upstream_kb_overlap") or []),
            }
        )
    infer_manifest = Path(sleuth_root) / "eval" / "bench" / "inference-v1" / "manifest.json"
    if infer_manifest.is_file():
        try:
            loaded = json.loads(infer_manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            loaded = {}
        for c in loaded.get("cases") or []:
            if not isinstance(c, dict) or (not c.get("issue_number") and not c.get("origin_key")):
                continue
            out.append(
                {
                    "id": str(c.get("id")),
                    "issue_number": int(c.get("issue_number")) if c.get("issue_number") else None,
                    "origin_key": c.get("origin_key"),
                    "fixing_pr_refs": list(c.get("fixing_pr_refs") or []),
                    "upstream_kb_overlap": list(c.get("upstream_kb_overlap") or []),
                }
            )
    return out


def _strip_set_hash(entry: dict[str, Any], strip_cases: list[dict[str, Any]], strip_enabled: bool) -> str:
    if not strip_enabled:
        return asof.strip_set_sha256()
    return asof.overlap_strip_set_sha256(strip_cases, str(entry["id"]))


def _strip_origin_keys(entry: dict[str, Any], strip_cases: list[dict[str, Any]], strip_enabled: bool) -> tuple[str, ...]:
    """本题要剥离的来源指纹：其他题的 `origin_key`（没有公开 GitHub 号的来源靠它标识）。"""
    if not strip_enabled:
        return ()
    return asof.overlap_origin_keys(strip_cases or [], str(entry["id"]))


def _run_origin_keys(
    entries: list[dict[str, Any]], strip_cases: list[dict[str, Any]], strip_enabled: bool
) -> tuple[str, ...]:
    """整轮要剥离的来源指纹（各题指纹的并集）。"""
    if not strip_enabled:
        return ()
    keys: set[str] = set()
    for entry in entries:
        keys.update(asof.overlap_origin_keys(strip_cases or [], str(entry["id"])))
    return tuple(sorted(keys))


def _run_strip_set_hash(
    entries: list[dict[str, Any]], strip_cases: list[dict[str, Any]], strip_enabled: bool
) -> str:
    if not strip_enabled:
        return asof.strip_set_sha256()
    issues: set[int] = set()
    prs: set[int] = set()
    paths: set[str] = set()
    origin_keys: set[str] = set()
    for entry in entries:
        i, p, pa = asof.overlap_strip_set(strip_cases, str(entry["id"]))
        issues.update(i)
        prs.update(p)
        paths.update(pa)
        origin_keys.update(asof.overlap_origin_keys(strip_cases or [], str(entry["id"])))
    return asof.strip_set_sha256(
        sorted(issues), sorted(prs), sorted(paths), origin_keys=sorted(origin_keys),
    )


def _mock_run_one(
    sample_path: Path, sample: dict[str, Any], pack_dir: Path, work_dir: Path
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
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
        stats = sandbox.snapshot_stats()
        scored["submetrics"]["log_sandbox"] = stats
        scored["state_machine_violations"] = list(machine.violations)
        sandbox_stats = {
            "turns": _turns_from_result(result),
            "tool_calls": stats["tool_calls"],
            "bytes_read": stats["bytes_read"],
        }
        return result, scored, sandbox_stats
    finally:
        sandbox.cleanup()


def _cmd_run_one(
    sample_path: Path,
    sample: dict[str, Any],
    pack_dir: Path,
    work_dir: Path,
    *,
    cmd: str,
    timeout_s: float,
    model_id: str,
    trace_candidate: Path,
    sleuth_dir: Path | None,
) -> tuple[runner.ContestantResult, dict[str, Any] | None, dict[str, Any], dict[str, Any], bool, str | None]:
    problem_md = stage_problem(sample_path, work_dir / "input")
    if not cmd:
        raise ValueError("--backend cmd 需要 --cmd")
    sandbox = ReadOnlyLogSandbox(sample, pack_dir)
    try:
        env_extra = {
            "EVAL_MODEL_ID": model_id,
            "EVAL_SLEUTH_DIR": str(sleuth_dir) if sleuth_dir is not None else "",
            "FIELD_SCENE_SAMPLE_ID": str(sample.get("id")),
            "FIELD_SCENE_PROBLEM_MD": str(problem_md),
            "FIELD_SCENE_LOGS_DIR": str(sandbox.root),
            "FIELD_SCENE_ASOF_CUTOFF": str((sample.get("proposed") or {}).get("asof_cutoff_utc") or ""),
        }
        res = runner.cmd_contestant(
            problem_md.read_text(encoding="utf-8"),
            cmd=cmd,
            env_extra=env_extra,
            cwd=work_dir,
            timeout_s=timeout_s,
            trace_path=trace_candidate,
        )
        stats = sandbox.snapshot_stats()
        parsed: dict[str, Any] | None = None
        parse_ok = False
        parse_error: str | None = None
        scored: dict[str, Any] = {
            "sample_id": sample.get("id"),
            "slice": sample.get("slice"),
            "passed": False,
            "vetoes": [],
            "submetrics": {},
            "citation_checks": [],
        }
        if res.exit_code == 0 and not res.timed_out and res.answer.strip():
            try:
                obj = json.loads(res.answer)
                if not isinstance(obj, dict):
                    raise ValueError("外部命令 stdout 必须是结果 JSON 对象")
                parsed = obj
                parse_ok = True
            except (TypeError, ValueError) as exc:
                parse_error = f"parse_failed: {exc}"
        if parsed is not None:
            scored = score_result(sample, parsed, pack_dir=pack_dir, evidence_root=sandbox.root)
            scored["submetrics"]["log_sandbox"] = stats
        sandbox_stats: dict[str, Any] = {
            "turns": _turns_from_result(parsed) if parsed is not None else None,
            "tool_calls": stats["tool_calls"],
            "bytes_read": stats["bytes_read"],
        }
        return res, parsed, scored, sandbox_stats, parse_ok, parse_error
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
    strip_cases: list[dict[str, Any]] | None = None,
    truncate_sleuth: bool = False,
    sleuth_root: Path | None = None,
) -> dict[str, Any]:
    task_fields = _tasks.run_meta_task_fields(pack_dir, arm=arm)
    h = hashlib.sha256()
    for entry in sorted(entries, key=lambda e: str(e.get("id"))):
        h.update(f"{entry.get('id')}:{entry.get('sample_sha256')}\n".encode("utf-8"))
    if backend == "mock":
        model_label = model_id or "mock"
    else:
        model_label = model_id or "unknown"
    origin_keys = _run_origin_keys(entries, strip_cases or [], truncate_sleuth)
    # 知识库身份跟随 --sleuth-root（不给就是运行器所在仓库），与 inference-v1 / pr-lookup-v1 同一来源。
    identity = runner.source_checkout_identity(sleuth_root)
    meta = {
        "runner_version": runner.RUNNER_VERSION,
        "score_version": SCORE_VERSION,
        "dataset": "field-scene-v1",
        "contestant_backend": backend,
        "model_id": model_label,
        "contestant_backend_model": model_label,
        "temperature": None,
        "seed": seed,
        "judge_models": [],
        "system_prompt_sha256": hashlib.sha256(b"").hexdigest(),
        "pack_sha256": h.hexdigest(),
        "sleuth_commit": identity["sleuth_commit"],
        "kb_source_commit": identity["kb_source_commit"],
        "runner_commit": identity["runner_commit"],
        "sandbox": sandbox,
        "created_at": runner.now_iso(),
        "task_id": task_fields["task_id"],
        "arm": arm,
        "env_arm": task_fields["env_arm"],
        "case_ids_sha256": _tasks.case_ids_sha256(str(e.get("id")) for e in entries),
        "scorers": task_fields["scorers"],
        "task_fingerprint": task_fields["task_fingerprint"],
        "kb_digest": identity["kb_digest"],
        "strip_set_sha256": _run_strip_set_hash(entries, strip_cases or [], truncate_sleuth),
        "cmd_sha256": hashlib.sha256(cmd.encode("utf-8")).hexdigest() if backend == "cmd" and cmd else None,
    }
    # 来源指纹只在真有指纹时进 run_meta：空值不写，既有哈希断言不受影响。
    if origin_keys:
        meta["origin_strip_set_sha256"] = asof.strip_set_sha256(origin_keys=origin_keys)
    return meta


def main(argv: list[str] | None = None) -> int:
    _pin_utf8_stdio()
    ap = argparse.ArgumentParser(description="field-scene-v1 黑盒入口（试点只做 dev 题）")
    ap.add_argument("--pack-dir", type=Path, default=PACK_DIR)
    ap.add_argument("--split", choices=("dev",), default="dev")
    ap.add_argument("--mini-dev", action="store_true", help="取三切片各 1 题再加大日志切片 1 题，共 4 题")
    ap.add_argument("--backend", choices=("cmd", "mock"), default="mock")
    ap.add_argument("--cmd", default="", help="backend=cmd 时的外部命令（stdin 为题面，stdout 输出结果 JSON）")
    ap.add_argument("--model-id", default="", help="cmd 后端的被测模型标识；不给记 unknown，比较时拒绝")
    ap.add_argument("--arm", choices=("bare", "kb-only", "full"), default="bare")
    ap.add_argument("--truncate-sleuth", action="store_true", help="逐题 stage 剥离后的 ascend-sleuth 知识库沙箱")
    ap.add_argument("--kb-mode", choices=("current-stripped", "asof-git"), default="current-stripped")
    ap.add_argument("--sleuth-root", type=Path, default=None, help="剥离前的源检出根；默认运行器所在仓库根")
    ap.add_argument("--sandbox", default=None, help="run_meta.sandbox；不给时按实际 staging 写 asof-sleuth:<kb_mode> 或 none")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--timeout-s", type=float, default=600.0)
    ap.add_argument("--preflight-only", action="store_true")
    ap.add_argument("--append", action="store_true", help="允许向已有 results.jsonl 的运行目录续跑")
    ap.add_argument("--out-dir", type=Path, default=None, help="持久运行目录；缺省用临时目录跑完即删，compare 需要持久目录")
    args = ap.parse_args(argv)

    pack_dir = args.pack_dir.resolve()
    sleuth_root = args.sleuth_root.resolve() if args.sleuth_root else REPO_ROOT
    entries = select_samples(pack_dir, mini_dev=args.mini_dev)
    if not entries:
        print("没有符合条件的题目。", file=sys.stderr)
        return 2

    if args.truncate_sleuth:
        sandbox_label = f"asof-sleuth:{args.kb_mode}"
    elif args.sandbox:
        sandbox_label = str(args.sandbox)
    else:
        sandbox_label = "none"
    strip_cases = _strip_manifest_cases(pack_dir, sleuth_root) if args.truncate_sleuth else []
    run_meta = build_run_meta(
        backend=args.backend,
        model_id=args.model_id,
        entries=entries,
        pack_dir=pack_dir,
        arm=args.arm,
        sandbox=sandbox_label,
        cmd=args.cmd,
        seed=args.seed,
        strip_cases=strip_cases,
        truncate_sleuth=args.truncate_sleuth,
        sleuth_root=sleuth_root,
    )
    env_arm = run_meta["env_arm"]
    trace_requirement = runner.trace_requirement(env_arm, args.arm)

    temp_ctx = tempfile.TemporaryDirectory(prefix="field-scene-run-")
    root_tmp = Path(temp_ctx.name)
    try:
        target_dir = args.out_dir.resolve() if args.out_dir else (root_tmp / "run")
        try:
            run_dir = runner.open_run_dir(root_tmp, "run", out_dir=target_dir, append=args.append)
        except SystemExit as exc:
            return int(exc.code or 2)
        run_meta_sha = runner.write_run_meta(run_dir, run_meta)
        results_jsonl = run_dir / "results.jsonl"

        scored_all: list[dict[str, Any]] = []
        results: dict[str, Any] = {}
        usage_map: dict[str, dict[str, Any]] = {}

        for entry in entries:
            sid = str(entry["id"])
            sample_path = pack_dir / str(entry["sample_file"])
            sample = load_sample(sample_path)
            work_dir = run_dir / "cases" / sid
            work_dir.mkdir(parents=True, exist_ok=True)
            trace_candidate = (work_dir / "trace.yaml") if args.backend == "cmd" else None
            parse_ok = True
            parse_error: str | None = None
            result: dict[str, Any] | None
            sandbox_stats: dict[str, Any]
            sleuth_dir: Path | None = None

            if args.truncate_sleuth:
                sk = sample.get("source_kernel") or entry.get("source_kernel") or {}
                cutoff = sk.get("asof_cutoff_utc") or (sample.get("proposed") or {}).get("asof_cutoff_utc")
                issue_number = sk.get("issue_number")
                strip_issues, strip_prs, strip_paths = asof.overlap_strip_set(strip_cases, sid)
                strip_origin_keys = asof.overlap_origin_keys(strip_cases, sid)
                sleuth_dir = work_dir / "sleuth-asof"
                try:
                    asof.stage_sleuth_asof(
                        sleuth_root,
                        sleuth_dir,
                        str(cutoff or ""),
                        exclude_issue=int(issue_number) if issue_number else None,
                        exclude_prs=tuple(sorted(asof._pr_numbers(sk))),  # own fix PRs: references/ is stripped by these
                        kb_mode=args.kb_mode,
                        strip_issues=strip_issues,
                        strip_prs=strip_prs,
                        strip_paths=strip_paths,
                        strip_origin_keys=strip_origin_keys,
                    )
                except Exception as exc:  # noqa: BLE001
                    print(f"  [ERROR] {sid} ({entry.get('slice')}): stage sleuth failed: {exc}", file=sys.stderr)
                    return 2

            try:
                if args.backend == "mock":
                    t0 = time.monotonic()
                    try:
                        result, scored, sandbox_stats = _mock_run_one(sample_path, sample, pack_dir, work_dir)
                    except Exception as exc:  # noqa: BLE001
                        print(f"  [ERROR] {sid} ({entry.get('slice')}): {exc}", file=sys.stderr)
                        return 2
                    res = runner.ContestantResult(
                        answer=json.dumps(result, ensure_ascii=False),
                        exit_code=0,
                        elapsed_s=round(time.monotonic() - t0, 2),
                    )
                else:
                    try:
                        res, result, scored, sandbox_stats, parse_ok, parse_error = _cmd_run_one(
                            sample_path,
                            sample,
                            pack_dir,
                            work_dir,
                            cmd=args.cmd,
                            timeout_s=args.timeout_s,
                            model_id=args.model_id,
                            trace_candidate=trace_candidate,
                            sleuth_dir=sleuth_dir,
                        )
                    except Exception as exc:  # noqa: BLE001
                        print(f"  [ERROR] {sid} ({entry.get('slice')}): {exc}", file=sys.stderr)
                        return 2
            finally:
                if sleuth_dir is not None and sleuth_dir.exists():
                    shutil.rmtree(sleuth_dir, ignore_errors=True)

            partial: dict[str, Any] | None = None
            if trace_candidate is not None:
                partial_path = trace_candidate.parent / "run_meta_partial.json"
                if partial_path.is_file():
                    try:
                        loaded_partial = json.loads(partial_path.read_text(encoding="utf-8"))
                        if isinstance(loaded_partial, dict):
                            partial = loaded_partial
                    except (OSError, ValueError):
                        partial = None

            bridge_failed = bool(partial and partial.get("bridge_failed") is True)
            if args.backend == "cmd" and res.exit_code == 125:
                bridge_failed = True
            harness_session: str | None = None
            if not bridge_failed and partial is not None:
                raw_session = partial.get("harness_session")
                if isinstance(raw_session, str) and raw_session.strip():
                    harness_session = raw_session.strip()

            trace_path = runner.existing_trace_path(trace_candidate)
            answer_source = runner.answer_source_from_partial(None if bridge_failed else partial)
            trace_text = (
                trace_candidate.read_text(encoding="utf-8", errors="ignore")
                if trace_path and trace_candidate
                else None
            )
            usage = runner.collect_usage(
                source="field-sandbox",
                harness_session=None,
                trace_path=trace_candidate,
                sandbox_stats=sandbox_stats,
                api_usage=None,
                elapsed_s=float(res.elapsed_s),
            ).as_dict()

            required_trace_missing = trace_requirement == "required" and trace_path is None
            measurement, flags = runner.classify_measurement(
                res,
                budget=env_arm.get("budget"),
                required_trace_missing=required_trace_missing,
                trace_text=trace_text,
                usage=usage,
                backend_kind=args.backend,
            )
            if bridge_failed:
                measurement, flags = runner.MEASUREMENT_FAILED, []
            elif measurement == runner.MEASUREMENT_VALID and args.backend == "cmd" and res.exit_code != 0:
                measurement, flags = runner.MEASUREMENT_FAILED, []

            if measurement == runner.MEASUREMENT_FAILED:
                flags = []
                scored["passed"] = False
            else:
                if args.backend == "cmd":
                    # 运行器层空答兜底：只在 cmd 后端生效，管「stdout 为空 / 解析前为空」，记 flags=["blank"]。
                    # 评分器 score_field_scene.score_result 的 blank_response / no_evidence 对所有调用路径生效，
                    # 两层口径不同：这里的 blank 不进 veto_counts；下面 else 分支把解析成功后的评分器否决
                    # （含 v2 新增三条）同步进 flags。
                    if not parse_ok and "parse_failed" not in flags:
                        flags = [*flags, "parse_failed"]
                    blank = not res.answer.strip() or (result is not None and _result_is_blank(result))
                    if blank and "blank" not in flags:
                        flags = [*flags, "blank"]
                    if not parse_ok or blank:
                        scored["passed"] = False
                    else:
                        for veto in scored.get("vetoes") or []:
                            rule = str(veto.get("rule")) if isinstance(veto, dict) else ""
                            if rule and rule not in flags:
                                flags.append(rule)
                if "budget_exhausted" in flags:
                    scored["passed"] = False

            scored["measurement"] = measurement
            scored["flags"] = flags
            scored["usage"] = usage
            scored["harness_session"] = harness_session
            results[sid] = result if result is not None else {"error": parse_error or res.error}
            scored_all.append(scored)
            usage_map[sid] = usage

            rec = {
                "id": sid,
                "run_meta_sha256": run_meta_sha,
                "arm": args.arm,
                "env": env_arm,
                "task_fingerprint": run_meta["task_fingerprint"],
                "sleuth_commit": run_meta["sleuth_commit"],
                "kb_digest": run_meta["kb_digest"],
                "strip_set_sha256": _strip_set_hash(entry, strip_cases, args.truncate_sleuth),
                "scorers": run_meta["scorers"],
                "judge_models": run_meta["judge_models"],
                "trace_path": trace_path,
                "harness_session": harness_session,
                "answer_source": answer_source,
                "usage": usage,
                "measurement": measurement,
                "flags": flags,
                "slice": entry.get("slice"),
                "backend": args.backend,
                "exit_code": res.exit_code,
                "elapsed_s": res.elapsed_s,
                "passed": bool(scored.get("passed")),
                "vetoes": scored.get("vetoes") or [],
                "error": res.error if args.backend == "cmd" else parse_error,
            }
            # 来源指纹只在真有指纹时进记录：空值不写，既有哈希断言不受影响。
            case_origin_keys = _strip_origin_keys(entry, strip_cases, args.truncate_sleuth)
            if case_origin_keys:
                rec["origin_strip_set_sha256"] = asof.strip_set_sha256(origin_keys=case_origin_keys)
            runner.write_jsonl(results_jsonl, [rec])

            mark = "PASS" if scored["passed"] else "FAIL"
            veto_rules = ",".join(sorted({v["rule"] for v in scored.get("vetoes") or []})) or "-"
            flag_text = ",".join(flags) or "-"
            print(f"  [{mark}] {sid} [{entry.get('slice')}] vetoes={veto_rules} measurement={measurement} flags={flag_text}")

            case_out = run_dir / "cases" / sid
            (case_out / "result.json").write_text(
                json.dumps(results[sid], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            (case_out / "score.json").write_text(
                json.dumps(scored, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )

        summary = aggregate_scores(scored_all)
        print("汇总：" + json.dumps(summary, ensure_ascii=False))
        runner.write_json(run_dir / "summary.json", summary)
        runner.write_json(run_dir / "results.json", results)
        runner.write_usage(run_dir, usage_map)
        all_ok = all(s["passed"] for s in scored_all)
        if args.preflight_only:
            print(f"PREFLIGHT_STATUS={'PASS' if all_ok else 'FAIL'}")
            return 0 if all_ok else 2
        return 0
    finally:
        temp_ctx.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
