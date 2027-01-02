#!/usr/bin/env python3
"""评测任务统一入口：

- `run`：按任务声明的评分器做跑前预检，转给包内运行器产生原生逐题结果，再读回结果调用
  `eval_bench.scorers.call_scorer`，把逐题 `scores` 写入 `dimension_scores.jsonl` 与包内记录，
  把维度聚合写入 summary 的 `dimensions`。
- `compare`：核对对照键与逐题 arm/env，输出联合表骨架并消费 `dimension_scores.jsonl`。
- `rescore`：不调模型，对已有运行目录重算 evidence / compliance / usage 三个维度并写到全新目录
  （逻辑与用法说明在 `eval_bench.rescore` 的模块 docstring）。
- `suite`：按一份套件 YAML 顺序跑若干次 `run`、逐对调 `compare` 并出分维度分桶报表；`--dry-run` 零费用校验
  （逻辑与用法说明在 `eval_bench.suite` 的模块 docstring，字段说明在 `eval/suites/README.md`）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1])
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from eval_bench import pack, runner, scorers, stats, tasks  # noqa: E402

REPO_ROOT = tasks.REPO_ROOT
BENCH_DIR = REPO_ROOT / "eval" / "bench"
RUNNERS = {
    "inference-v1": BENCH_DIR / "inference-v1" / "scripts" / "run_inference_eval.py",
    "pr-lookup-v1": BENCH_DIR / "pr-lookup-v1" / "scripts" / "run_pr_lookup_eval.py",
    "expert-qa-v1": BENCH_DIR / "expert-qa-v1" / "scripts" / "run_qa_eval.py",
    "field-scene-v1": BENCH_DIR / "field-scene-v1" / "scripts" / "run_field_scene.py",
}
# 接受 --concurrency 透传的包；其余包（field-scene-v1）的 runner 没有该参数。
CONCURRENCY_PACKS = ("inference-v1", "pr-lookup-v1", "expert-qa-v1")
# 接受 --reasoning-effort / --max-tokens 透传的包；其余包的 runner 不接预算参数（run_meta 里两个键恒 null）。
BUDGET_PACKS = ("inference-v1",)
# 接受 --sleuth-root 的包：runner 用它取 kb_digest 与 kb_source_commit。expert-qa-v1 只跑 bare 单组、不做 compare，
# runner 没有该参数，不传；它记录的 kb_digest 与 sleuth_commit 取自运行器所在仓库。
SLEUTH_ROOT_PACKS = ("inference-v1", "pr-lookup-v1", "field-scene-v1")
EFFICIENCY_MEDIAN_PLACEHOLDER = None
EXPERT_QA_RESOLVE_THRESHOLD = 8.0  # P1 联合表骨架的二进制解读；完整口径待后续 PR 明确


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


def _find_task_pack(task_id: str) -> tuple[Path, dict[str, Any]]:
    matches: list[tuple[Path, dict[str, Any]]] = []
    for manifest_path in sorted(BENCH_DIR.glob("*/manifest.json")):
        pack_dir = manifest_path.parent
        try:
            manifest = tasks.load_manifest(pack_dir)
        except (OSError, ValueError):
            continue
        for task in manifest.get("tasks") or []:
            if isinstance(task, dict) and task.get("id") == task_id:
                matches.append((pack_dir, task))
    if not matches:
        raise ValueError(f"task {task_id!r} not found in any eval/bench/*/manifest.json")
    if len(matches) > 1:
        raise ValueError(f"task {task_id!r} is declared by multiple packs: {[str(p) for p, _ in matches]}")
    return matches[0]


def _resolve_task(args: argparse.Namespace) -> tuple[Path, dict[str, Any]]:
    if args.pack_dir is not None:
        pack_dir = args.pack_dir.resolve()
        task = tasks.find_task(pack_dir, args.task)
        return pack_dir, task
    return _find_task_pack(args.task)


def _preflight_task(pack_dir: Path, task: dict[str, Any], arm: str | None, tests_root: Path | None) -> tuple[list[str], str | None]:
    errors = tasks.validate_task_decl(task, tests_root=tests_root)
    arm_choices = task.get("arms") if isinstance(task.get("arms"), list) else []
    if arm is None:
        if len(arm_choices) == 1:
            arm = str(arm_choices[0])
        else:
            errors.append(f"task {task.get('id')!r}: --arm is required (arms={arm_choices})")
    elif arm not in arm_choices:
        errors.append(f"task {task.get('id')!r}: arm {arm!r} not declared (arms={arm_choices})")
    return errors, arm


def _model_id_from_args(args: argparse.Namespace) -> str:
    backend = getattr(args, "backend", "cmd")
    if backend == "openai-api":
        return getattr(args, "model", "") or getattr(args, "model_id", "") or "unknown"
    if backend == "cmd":
        return getattr(args, "model_id", "") or "unknown"
    if backend == "mock":
        return getattr(args, "model_id", "") or "mock"
    return "unknown"


def _backend_model_from_args(args: argparse.Namespace) -> str:
    backend = getattr(args, "backend", "cmd")
    if backend == "openai-api":
        return getattr(args, "model", "") or "unknown"
    if backend == "cmd":
        return getattr(args, "model_id", "") or "unknown"
    if backend == "mock":
        return getattr(args, "model_id", "") or "mock"
    return "unknown"


def _default_out_dir(task_id: str) -> Path:
    now = runner.now_iso()
    date = now[:10]
    stamp = now[:19].replace("-", "").replace(":", "")
    return REPO_ROOT / "eval-reports" / "bench" / date / f"{task_id}-{stamp}"


def _sleuth_root_arg(args: argparse.Namespace, dataset: str) -> list[str]:
    """`--sleuth-root` 只给接受它的包；没给或包不接受时返回空列表。"""
    root = getattr(args, "sleuth_root", None)
    if root is None or dataset not in SLEUTH_ROOT_PACKS:
        return []
    return ["--sleuth-root", str(root)]


def _build_dispatch_argv(
    args: argparse.Namespace,
    pack_dir: Path,
    task: dict[str, Any],
    arm: str,
) -> list[str]:
    dataset = str(task.get("dataset"))
    runner_path = RUNNERS.get(dataset)
    if runner_path is None or not runner_path.is_file():
        raise ValueError(f"no runner for dataset {dataset!r}")
    argv = [sys.executable, str(runner_path)]
    subset = str(task.get("subset") or "all")
    env_arm = (task.get("env") or {}).get(arm) or {}

    if dataset == "inference-v1":
        if args.pack_dir is not None:
            argv += ["--pack-dir", str(pack_dir)]
        if subset == "mini-dev":
            argv.append("--mini-dev")
        elif subset.startswith("tier="):
            argv += ["--tier", subset.split("=", 1)[1]]
        argv += ["--backend", args.backend]
        if args.cmd:
            argv += ["--cmd", args.cmd]
        if args.model:
            argv += ["--model", args.model]
        if args.model_id:
            argv += ["--model-id", args.model_id]
        if args.api_base:
            argv += ["--api-base", args.api_base]
        if args.api_key:
            argv += ["--api-key", args.api_key]
        if getattr(args, "judge", False):
            argv.append("--judge")
            for judge_model in getattr(args, "judge_model", []) or []:
                argv += ["--judge-model", str(judge_model)]
            if getattr(args, "judge_base", ""):
                argv += ["--judge-base", args.judge_base]
            if getattr(args, "judge_key", ""):
                argv += ["--judge-key", args.judge_key]
        if args.ids:
            argv += ["--ids", args.ids]
        if args.out_dir is not None:
            argv += ["--out-dir", str(args.out_dir)]
        if args.timeout_s is not None:
            argv += ["--timeout-s", str(args.timeout_s)]
        if getattr(args, "concurrency", None) is not None:
            argv += ["--concurrency", str(args.concurrency)]
        if getattr(args, "reasoning_effort", ""):
            argv += ["--reasoning-effort", str(args.reasoning_effort)]
        if getattr(args, "max_tokens", None) is not None:
            argv += ["--max-tokens", str(args.max_tokens)]
        argv += _sleuth_root_arg(args, dataset)
        kb_mode = env_arm.get("kb_mode")
        if kb_mode in ("current-stripped", "asof-git"):
            argv += ["--truncate-sleuth", "--kb-mode", kb_mode]
        argv += ["--arm", arm, "--task-id", str(task.get("id"))]
    elif dataset == "pr-lookup-v1":
        if args.pack_dir is not None:
            argv += ["--dataset-root", str(pack_dir)]
        if subset == "mini-dev":
            argv += ["--split", "mini-dev"]
        elif subset in ("all", "dev", "ood"):
            argv += ["--split", subset]
        argv += ["--backend", args.backend]
        if args.cmd:
            argv += ["--cmd", args.cmd]
        if args.model:
            argv += ["--model", args.model]
        if args.model_id:
            argv += ["--model-id", args.model_id]
        if args.api_base:
            argv += ["--api-base", args.api_base]
        if args.api_key:
            argv += ["--api-key", args.api_key]
        if args.ids:
            argv += ["--ids", args.ids]
        if args.out_dir is not None:
            argv += ["--out-dir", str(args.out_dir)]
        if args.timeout_s is not None:
            argv += ["--timeout-s", str(args.timeout_s)]
        if getattr(args, "concurrency", None) is not None:
            argv += ["--concurrency", str(args.concurrency)]
        argv += _sleuth_root_arg(args, dataset)
        kb_mode = env_arm.get("kb_mode")
        if kb_mode in ("current-stripped", "asof-git"):
            argv += ["--truncate-sleuth", "--kb-mode", kb_mode]
        argv += ["--arm", arm, "--task-id", str(task.get("id"))]
    elif dataset == "expert-qa-v1":
        argv += ["--pack-dir", str(pack_dir)]
        split = "mini-dev" if subset == "mini-dev" else ("ood" if subset == "ood" else "dev")
        argv += ["--split", split]
        argv += ["--backend", args.backend]
        if args.cmd:
            argv += ["--cmd", args.cmd]
        if args.model:
            argv += ["--model", args.model]
        if args.model_id:
            argv += ["--model-id", args.model_id]
        if args.api_base:
            argv += ["--api-base", args.api_base]
        if args.api_key:
            argv += ["--api-key", args.api_key]
        if getattr(args, "judge", False):
            argv.append("--judge")
            judge_models = getattr(args, "judge_model", []) or []
            if judge_models:
                argv += ["--judge-model", str(judge_models[-1])]
            if getattr(args, "judge_base", ""):
                argv += ["--judge-base", args.judge_base]
            if getattr(args, "judge_key", ""):
                argv += ["--judge-key", args.judge_key]
        if args.ids:
            argv += ["--ids", args.ids]
        if args.out_dir is not None:
            argv += ["--out-dir", str(args.out_dir)]
        if args.timeout_s is not None:
            argv += ["--timeout-s", str(int(args.timeout_s))]
        if getattr(args, "concurrency", None) is not None:
            argv += ["--concurrency", str(args.concurrency)]
        argv += ["--arm", arm]
    elif dataset == "field-scene-v1":
        if args.pack_dir is not None:
            argv += ["--pack-dir", str(pack_dir)]
        if subset == "mini-dev":
            argv.append("--mini-dev")
        argv += ["--backend", args.backend]
        if args.cmd:
            argv += ["--cmd", args.cmd]
        if args.model_id:
            argv += ["--model-id", args.model_id]
        if args.out_dir is not None:
            argv += ["--out-dir", str(args.out_dir)]
        if args.timeout_s is not None:
            argv += ["--timeout-s", str(args.timeout_s)]
        argv += _sleuth_root_arg(args, dataset)
        kb_mode = env_arm.get("kb_mode")
        if kb_mode in ("current-stripped", "asof-git"):
            argv += ["--truncate-sleuth", "--kb-mode", kb_mode]
        argv += ["--arm", arm]
    return argv


def _dispatch_run(args: argparse.Namespace, pack_dir: Path, task: dict[str, Any], arm: str) -> int:
    try:
        argv = _build_dispatch_argv(args, pack_dir, task, arm)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    proc = subprocess.run(argv, check=False)
    return int(proc.returncode)


def _merged_flags(existing: object, scores: list[dict[str, Any]]) -> list[str]:
    flags: list[str] = []
    if isinstance(existing, list):
        flags.extend(str(f) for f in existing)
    for score in scores:
        for flag in score.get("flags") or []:
            flags.append(str(flag))
    out: list[str] = []
    for flag in flags:
        if flag not in out:
            out.append(flag)
    return out


def _call_case_scorers(
    scorer_decls: list[dict[str, Any]],
    *,
    case_id: str,
    answer: str,
    trace_path: Path | None,
    truth: dict[str, Any],
    sandbox_root: Path | None,
    arm: str,
    run_meta: dict[str, Any],
    native: dict[str, Any],
    backend_kind: str,
    initial_measurement: str = "valid",
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for decl in scorer_decls:
        inp = scorers.ScoreInput(
            case_id=case_id,
            answer=answer,
            trace_path=trace_path,
            truth=truth,
            sandbox_root=sandbox_root,
            arm=arm,
            run_meta=run_meta,
            native=native if isinstance(native, dict) else {},
            backend_kind=backend_kind,
        )
        record = scorers.call_scorer(str(decl["name"]), inp)
        if initial_measurement == "measurement_failed" and record.measurement != "measurement_failed":
            record = replace(record, measurement="measurement_failed")
        results.append(scorers.record_to_dict(record))
    return results


def _aggregate_dimensions(scored_cases: Mapping[str, list[dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    buckets: dict[str, list[dict[str, Any]]] = {}
    for scores in scored_cases.values():
        for score in scores:
            dim = str(score.get("dimension") or "unknown")
            buckets.setdefault(dim, []).append(score)
    out: dict[str, dict[str, Any]] = {}
    for dim, items in sorted(buckets.items()):
        n = len(items)
        applicable_n = sum(1 for s in items if s.get("applicable"))
        not_applicable_n = n - applicable_n
        recorded_n = sum(1 for s in items if s.get("applicable") and s.get("recorded"))
        not_recorded_n = sum(1 for s in items if s.get("applicable") and not s.get("recorded"))
        failed_n = sum(1 for s in items if s.get("measurement") == "measurement_failed")
        valid_measurement_n = sum(1 for s in items if s.get("measurement") == "valid")
        denominator = sum(
            1 for s in items if s.get("applicable") and s.get("recorded") and s.get("measurement") == "valid"
        )
        numeric_values: list[float] = []
        for s in items:
            if not (s.get("applicable") and s.get("recorded") and s.get("measurement") == "valid"):
                continue
            value = s.get("value")
            if isinstance(value, bool):
                numeric_values.append(1.0 if value else 0.0)
            elif isinstance(value, (int, float)):
                numeric_values.append(float(value))
        binary = bool(numeric_values) and all(v in (0.0, 1.0) for v in numeric_values)
        successes = int(sum(1 for v in numeric_values if v == 1.0)) if binary else None
        mean = round(sum(numeric_values) / len(numeric_values), 4) if numeric_values else None
        rate = round(successes / denominator, 4) if binary and successes is not None and denominator else None
        ci = stats.wilson_ci95(successes, denominator) if binary and successes is not None and denominator else None
        flags_counts: dict[str, int] = {}
        scorer_list: list[dict[str, str]] = []
        for s in items:
            for flag in s.get("flags") or []:
                key = str(flag)
                flags_counts[key] = flags_counts.get(key, 0) + 1
            entry = {"name": str(s.get("scorer")), "version": str(s.get("scorer_version"))}
            if entry not in scorer_list:
                scorer_list.append(entry)
        out[dim] = {
            "dimension": dim,
            "n": n,
            "applicable": applicable_n,
            "not_applicable": not_applicable_n,
            "recorded": recorded_n,
            "not_recorded": not_recorded_n,
            "measurement": {"valid": valid_measurement_n, "measurement_failed": failed_n},
            "measurement_failed": failed_n,
            "denominator": denominator,
            "successes": successes,
            "rate": rate,
            "mean": mean,
            "wilson_ci95": ci,
            "small_sample": denominator < 10,
            "flags": flags_counts,
            "scorers": scorer_list,
        }
    return out


def _write_dimension_scores(
    run_dir: Path,
    scored_cases: Mapping[str, list[dict[str, Any]]],
    *,
    arm: str,
    env_arm: object,
    backend_kind: str,
) -> None:
    lines = []
    for cid in sorted(scored_cases):
        lines.append(
            json.dumps(
                {
                    "case_id": cid,
                    "arm": arm,
                    "env": env_arm,
                    "backend_kind": backend_kind,
                    "scores": scored_cases[cid],
                },
                ensure_ascii=False,
            )
        )
    text = "\n".join(lines) + ("\n" if lines else "")
    (run_dir / "dimension_scores.jsonl").write_text(text, encoding="utf-8")


def _update_summary_dimensions(summary_path: Path, dimensions: dict[str, dict[str, Any]]) -> None:
    summary: dict[str, Any] = {}
    if summary_path.is_file():
        try:
            loaded = json.loads(summary_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                summary = loaded
        except (OSError, ValueError):
            summary = {}
    summary["dimensions"] = dimensions
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + ("\n" if records else ""),
        encoding="utf-8",
    )


def _case_ids_for_run(dataset: str, run_dir: Path) -> list[str]:
    if dataset == "inference-v1":
        recs = _read_jsonl(run_dir / "results.jsonl")
        if recs:
            return [str(r.get("id")) for r in recs if r.get("id") is not None]
        outcomes_path = run_dir / "outcomes.json"
        if outcomes_path.is_file():
            try:
                payload = json.loads(outcomes_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                payload = None
            if isinstance(payload, dict) and isinstance(payload.get("outcomes"), dict):
                return sorted(str(k) for k in payload["outcomes"])
        return []
    if dataset == "pr-lookup-v1":
        recs = _read_jsonl(run_dir / "raw_runs.jsonl")
        if recs:
            return [str(r.get("case_id")) for r in recs if r.get("case_id") is not None]
        pred_recs = _read_jsonl(run_dir / "predictions.jsonl")
        return [str(r.get("case_id")) for r in pred_recs if r.get("case_id") is not None]
    if dataset == "expert-qa-v1":
        return [str(r.get("id")) for r in _read_jsonl(run_dir / "results.jsonl") if r.get("id") is not None]
    if dataset == "field-scene-v1":
        cases_dir = run_dir / "cases"
        if not cases_dir.is_dir():
            return []
        return sorted(p.parent.name for p in cases_dir.glob("*/score.json"))
    return []


def _native_with_usage(native: dict[str, Any], usage: object) -> dict[str, Any]:
    """把逐题 usage 附进 native，供 efficiency 评分器读取（不改包内原生字段）。"""
    out = dict(native)
    if usage is not None:
        out["usage"] = usage
    return out


def _postprocess_run(
    args: argparse.Namespace,
    pack_dir: Path,
    task: dict[str, Any],
    arm: str,
    run_dir: Path,
) -> int:
    dataset = str(task.get("dataset"))
    meta_path = run_dir / "run_meta.json"
    meta: dict[str, Any] = {}
    if meta_path.is_file():
        try:
            loaded = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                meta = loaded
        except (OSError, ValueError):
            meta = {}
    meta["contestant_backend"] = args.backend
    meta["model_id"] = _model_id_from_args(args)
    meta["contestant_backend_model"] = _backend_model_from_args(args)
    if args.backend == "cmd" and args.cmd and not meta.get("cmd_sha256"):
        meta["cmd_sha256"] = hashlib.sha256(args.cmd.encode("utf-8")).hexdigest()
    task_fields = tasks.run_meta_task_fields(pack_dir, arm=arm, task_id=str(task.get("id")))
    meta.update(task_fields)
    meta["dataset"] = dataset
    case_ids = _case_ids_for_run(dataset, run_dir)
    if case_ids:
        meta["case_ids_sha256"] = tasks.case_ids_sha256(case_ids)
    # 知识库身份跟随 --sleuth-root（不给就是运行器所在仓库）；包内 runner 已写的值优先，这里只补缺。
    source_root = Path(args.sleuth_root) if getattr(args, "sleuth_root", None) is not None else REPO_ROOT
    meta.setdefault("kb_digest", tasks.kb_digest(source_root))
    meta.setdefault("strip_set_sha256", tasks.strip_set_sha256())
    meta.setdefault("judge_models", [])
    meta.setdefault("temperature", None)
    meta.setdefault("seed", None)
    meta.setdefault("sandbox", "none")
    meta.setdefault("score_version", ((task.get("scorers") or [{}])[0].get("version") or "unknown"))
    meta.setdefault("cmd_sha256", None)
    # 包内 runner 没记这三样时（例如不接预算参数的包）按后端与命令推导 / 记 null，保证键存在、compare 能校验。
    meta.setdefault(
        "network_policy",
        runner.network_policy_from_cmd(
            args.cmd if args.backend == "cmd" else None, args.backend, agent_cmd=os.environ.get("SLEUTH_AGENT_CMD")
        ),
    )
    meta.setdefault("reasoning_effort", getattr(args, "reasoning_effort", "") or None)
    meta.setdefault("max_tokens", getattr(args, "max_tokens", None))
    if not meta.get("sleuth_commit"):
        meta["sleuth_commit"] = runner.git_head(source_root)
    # kb_source_commit 是 sleuth_commit 的同值别名（包内 runner 写了就以它为准）；runner_commit 取运行器所在仓库。
    meta.setdefault("kb_source_commit", meta["sleuth_commit"])
    meta.setdefault("runner_commit", runner.git_head(REPO_ROOT))
    meta_sha = runner.write_run_meta(run_dir, meta)

    effective_meta = dict(meta)
    env_arm = (task.get("env") or {}).get(arm)
    backend_kind = str(args.backend)
    scorer_decls = list(task.get("scorers") or [])
    if not scorer_decls:
        return 0

    scored_cases: dict[str, list[dict[str, Any]]] = {}
    if dataset == "inference-v1":
        results_path = run_dir / "results.jsonl"
        recs = _read_jsonl(results_path)
        for rec in recs:
            cid = str(rec.get("id"))
            case_dir = run_dir / "cases" / cid
            answer_path = case_dir / "answer.md"
            answer = answer_path.read_text(encoding="utf-8") if answer_path.is_file() else ""
            trace = case_dir / "trace.yaml"
            native = rec.get("outcome") if isinstance(rec.get("outcome"), dict) else {}
            usage = rec.get("usage") if isinstance(rec.get("usage"), dict) else None
            initial = rec.get("measurement") if isinstance(rec.get("measurement"), str) else "valid"
            scores = _call_case_scorers(
                scorer_decls,
                case_id=cid,
                answer=answer,
                trace_path=trace if trace.is_file() else None,
                truth={},
                sandbox_root=case_dir if case_dir.is_dir() else None,
                arm=arm,
                run_meta=effective_meta,
                native=_native_with_usage(native, usage),
                backend_kind=backend_kind,
                initial_measurement=initial,
            )
            scored_cases[cid] = scores
            rec["scores"] = scores
            rec["arm"] = arm
            rec["env"] = env_arm
            rec["flags"] = _merged_flags(rec.get("flags"), scores)
            rec["run_meta_sha256"] = meta_sha
        if results_path.is_file():
            _write_jsonl(results_path, recs)
        dimensions = _aggregate_dimensions(scored_cases)
        _write_dimension_scores(run_dir, scored_cases, arm=arm, env_arm=env_arm, backend_kind=backend_kind)
        _update_summary_dimensions(run_dir / "summary.json", dimensions)
    elif dataset == "pr-lookup-v1":
        raw_path = run_dir / "raw_runs.jsonl"
        raw_recs = _read_jsonl(raw_path)
        raw_by_id = {str(r.get("case_id")): r for r in raw_recs}
        summary_path = run_dir / "score_summary.json"
        summary_payload: dict[str, Any] = {}
        if summary_path.is_file():
            try:
                loaded = json.loads(summary_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    summary_payload = loaded
            except (OSError, ValueError):
                summary_payload = {}
        per_case = summary_payload.get("per_case")
        score_by_id: dict[str, dict[str, Any]] = {}
        if isinstance(per_case, list):
            for rec in per_case:
                if isinstance(rec, dict) and rec.get("case_id") is not None:
                    score_by_id[str(rec["case_id"])] = rec
        case_ids = sorted(set(raw_by_id) | set(score_by_id))
        for cid in case_ids:
            raw = raw_by_id.get(cid, {})
            native = score_by_id.get(cid, {})
            answer = raw.get("raw_answer") if isinstance(raw.get("raw_answer"), str) else ""
            usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else None
            trace = run_dir / "traces" / f"{cid}.yaml"
            repos = run_dir / "repos" / cid
            initial = raw.get("measurement") if isinstance(raw.get("measurement"), str) else "valid"
            scores = _call_case_scorers(
                scorer_decls,
                case_id=cid,
                answer=answer,
                trace_path=trace if trace.is_file() else None,
                truth={},
                sandbox_root=repos if repos.is_dir() else None,
                arm=arm,
                run_meta=effective_meta,
                native=_native_with_usage(native, usage),
                backend_kind=backend_kind,
                initial_measurement=initial,
            )
            scored_cases[cid] = scores
            if cid in raw_by_id:
                raw["scores"] = scores
                raw["arm"] = arm
                raw["env"] = env_arm
                raw["flags"] = _merged_flags(raw.get("flags"), scores)
                raw["run_meta_sha256"] = meta_sha
            if cid in score_by_id:
                score_by_id[cid]["scores"] = scores
                score_by_id[cid]["arm"] = arm
                score_by_id[cid]["env"] = env_arm
        if raw_path.is_file():
            _write_jsonl(raw_path, [raw_by_id.get(str(r.get("case_id")), r) for r in raw_recs])
        pred_path = run_dir / "predictions.jsonl"
        if pred_path.is_file():
            pred_recs = _read_jsonl(pred_path)
            for rec in pred_recs:
                cid = str(rec.get("case_id"))
                if cid in scored_cases:
                    rec["scores"] = scored_cases[cid]
                    rec["arm"] = arm
                    rec["env"] = env_arm
            _write_jsonl(pred_path, pred_recs)
        dimensions = _aggregate_dimensions(scored_cases)
        if isinstance(per_case, list):
            summary_payload["per_case"] = [score_by_id.get(str(r.get("case_id")), r) for r in per_case]
        summary_payload["dimensions"] = dimensions
        summary_path.write_text(json.dumps(summary_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        _write_dimension_scores(run_dir, scored_cases, arm=arm, env_arm=env_arm, backend_kind=backend_kind)
    elif dataset == "expert-qa-v1":
        results_path = run_dir / "results.jsonl"
        recs = _read_jsonl(results_path)
        for rec in recs:
            cid = str(rec.get("id"))
            answer = rec.get("answer") if isinstance(rec.get("answer"), str) else ""
            usage = rec.get("usage") if isinstance(rec.get("usage"), dict) else None
            trace = run_dir / "traces" / f"{cid}.yaml"
            native = rec.get("grade") if isinstance(rec.get("grade"), dict) else {}
            initial = rec.get("measurement") if isinstance(rec.get("measurement"), str) else "valid"
            scores = _call_case_scorers(
                scorer_decls,
                case_id=cid,
                answer=answer,
                trace_path=trace if trace.is_file() else None,
                truth={},
                sandbox_root=None,
                arm=arm,
                run_meta=effective_meta,
                native=_native_with_usage(native, usage),
                backend_kind=backend_kind,
                initial_measurement=initial,
            )
            scored_cases[cid] = scores
            rec["scores"] = scores
            rec["arm"] = arm
            rec["env"] = env_arm
            rec["flags"] = _merged_flags(rec.get("flags"), scores)
            rec["run_meta_sha256"] = meta_sha
        if results_path.is_file():
            _write_jsonl(results_path, recs)
        dimensions = _aggregate_dimensions(scored_cases)
        _write_dimension_scores(run_dir, scored_cases, arm=arm, env_arm=env_arm, backend_kind=backend_kind)
        _update_summary_dimensions(run_dir / "summary.json", dimensions)
    elif dataset == "field-scene-v1":
        cases_dir = run_dir / "cases"
        for score_path in sorted(cases_dir.glob("*/score.json")) if cases_dir.is_dir() else []:
            cid = score_path.parent.name
            scored = json.loads(score_path.read_text(encoding="utf-8"))
            result_path = score_path.parent / "result.json"
            answer = result_path.read_text(encoding="utf-8") if result_path.is_file() else json.dumps(scored, ensure_ascii=False)
            usage = scored.get("usage") if isinstance(scored.get("usage"), dict) else None
            initial = scored.get("measurement") if isinstance(scored.get("measurement"), str) else "valid"
            scores = _call_case_scorers(
                scorer_decls,
                case_id=cid,
                answer=answer,
                trace_path=None,
                truth={},
                sandbox_root=score_path.parent if score_path.parent.is_dir() else None,
                arm=arm,
                run_meta=effective_meta,
                native=_native_with_usage(scored, usage),
                backend_kind=backend_kind,
                initial_measurement=initial,
            )
            scored_cases[cid] = scores
            scored["scores"] = scores
            scored["arm"] = arm
            scored["env"] = env_arm
            scored["flags"] = _merged_flags(scored.get("flags"), scores)
            score_path.write_text(json.dumps(scored, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        dimensions = _aggregate_dimensions(scored_cases)
        _write_dimension_scores(run_dir, scored_cases, arm=arm, env_arm=env_arm, backend_kind=backend_kind)
        _update_summary_dimensions(run_dir / "summary.json", dimensions)
    return 0


def _run_command(args: argparse.Namespace) -> int:
    try:
        pack_dir, task = _resolve_task(args)
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    errors, arm = _preflight_task(pack_dir, task, args.arm, args.tests_root)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 2
    assert arm is not None
    if args.concurrency is not None and str(task.get("dataset")) not in CONCURRENCY_PACKS:
        print(
            f"ERROR: task {task.get('id')!r}: pack {task.get('dataset')!r} does not support --concurrency",
            file=sys.stderr,
        )
        return 2
    budget_given = bool(getattr(args, "reasoning_effort", "")) or getattr(args, "max_tokens", None) is not None
    if budget_given and str(task.get("dataset")) not in BUDGET_PACKS:
        print(
            f"ERROR: task {task.get('id')!r}: pack {task.get('dataset')!r} does not accept --reasoning-effort / --max-tokens",
            file=sys.stderr,
        )
        return 2
    if args.preflight_only:
        print(f"PREFLIGHT_STATUS=PASS task={task.get('id')} arm={arm}")
        return 0
    if args.out_dir is None:
        args.out_dir = _default_out_dir(str(task.get("id")))
    code = _dispatch_run(args, pack_dir, task, arm)
    if code != 0:
        return code
    try:
        return _postprocess_run(args, pack_dir, task, arm, args.out_dir.resolve())
    except (ValueError, OSError) as exc:
        print(f"ERROR: scoring outputs failed: {exc}", file=sys.stderr)
        return 2


def _load_meta(path: Path, explicit: Path | None) -> tuple[dict[str, Any], bool]:
    resolved = path.resolve()
    if not resolved.exists():
        raise ValueError(
            f"{path} does not exist; field-scene runs and compare need a persistent --out-dir"
        )
    if explicit is not None:
        explicit = explicit.resolve()
        if not explicit.is_file():
            raise ValueError(f"explicit meta file not found: {explicit}")
        return json.loads(explicit.read_text(encoding="utf-8")), True
    run_dir = resolved if resolved.is_dir() else resolved.parent
    meta_path = run_dir / "run_meta.json"
    if meta_path.is_file():
        return json.loads(meta_path.read_text(encoding="utf-8")), True
    outcomes = resolved if resolved.is_file() and resolved.name == "outcomes.json" else (run_dir / "outcomes.json")
    if outcomes.is_file():
        try:
            raw = json.loads(outcomes.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        if isinstance(raw, dict) and isinstance(raw.get("run_meta"), dict):
            return raw["run_meta"], True
    return {}, False


def _detect_kind(path: Path, meta: dict[str, Any]) -> str:
    dataset = meta.get("dataset")
    if isinstance(dataset, str) and dataset in RUNNERS:
        return dataset
    resolved = path.resolve()
    run_dir = resolved if resolved.is_dir() else resolved.parent
    name = resolved.name
    if name == "outcomes.json" or (run_dir / "outcomes.json").is_file():
        return "inference-v1"
    if name == "predictions.jsonl" or (run_dir / "predictions.jsonl").is_file():
        return "pr-lookup-v1"
    if name == "results.jsonl" or (run_dir / "results.jsonl").is_file():
        return "expert-qa-v1"
    if name in ("summary.json", "results.json") or (run_dir / "cases").is_dir():
        return "field-scene-v1"
    raise ValueError(f"cannot determine bench package for {path}")


def _records_inference(path: Path) -> dict[str, dict[str, Any]]:
    resolved = path.resolve()
    if resolved.is_dir():
        run_dir = resolved
        outcomes_path = resolved / "outcomes.json"
        results_path = resolved / "results.jsonl"
    elif resolved.name == "outcomes.json":
        run_dir = resolved.parent
        outcomes_path = resolved
        results_path = run_dir / "results.jsonl"
    elif resolved.name == "results.jsonl":
        run_dir = resolved.parent
        outcomes_path = run_dir / "outcomes.json"
        results_path = resolved
    else:
        run_dir = resolved.parent
        outcomes_path = resolved / "outcomes.json"
        results_path = run_dir / "results.jsonl"
    results_by_id: dict[str, dict[str, Any]] = {}
    if results_path.is_file():
        for rec in _read_jsonl(results_path):
            if rec.get("id") is not None:
                results_by_id[str(rec.get("id"))] = rec

    records: dict[str, dict[str, Any]] = {}
    if outcomes_path.is_file():
        mod = pack.load(BENCH_DIR / "inference-v1" / "scripts" / "score_objective.py")
        outcomes, _version, _sandbox = mod.load_outcomes_file(outcomes_path)
        for cid, outcome in outcomes.items():
            if not isinstance(outcome, dict):
                continue
            if outcome.get("measurement") == "measurement_failed" or outcome.get("judge_error"):
                resolved_val: bool | None = None
            else:
                raw = outcome.get("resolved")
                resolved_val = bool(raw) if isinstance(raw, bool) else (bool(raw) if raw is not None else None)
            value: float | bool | None
            if resolved_val is None:
                value = None
            else:
                value = 1.0 if resolved_val else 0.0
            native_rec = results_by_id.get(str(cid), {})
            if isinstance(native_rec.get("flags"), list):
                flags = list(native_rec.get("flags") or [])
            elif isinstance(outcome.get("flags"), list):
                flags = list(outcome.get("flags") or [])
            else:
                flags = []
            records[str(cid)] = {
                "resolved": resolved_val,
                "value": value,
                "flags": flags,
                "efficiency": None,
                "arm": native_rec.get("arm", outcome.get("arm")),
                "env": native_rec.get("env", outcome.get("env")),
            }
        return records

    # 无评委运行没有 outcomes.json：回退读 results.jsonl（逐题 outcome 可能为 null）
    if not results_by_id:
        raise ValueError(f"missing inference outcomes.json and results.jsonl: {run_dir}")
    for cid, rec in results_by_id.items():
        outcome = rec.get("outcome") if isinstance(rec.get("outcome"), dict) else {}
        if (
            rec.get("measurement") == "measurement_failed"
            or outcome.get("measurement") == "measurement_failed"
            or outcome.get("judge_error")
        ):
            resolved_val = None
        else:
            raw = outcome.get("resolved")
            if isinstance(raw, bool):
                resolved_val = raw
            elif raw is None:
                resolved_val = None
            else:
                resolved_val = bool(raw)
        value = None if resolved_val is None else (1.0 if resolved_val else 0.0)
        records[cid] = {
            "resolved": resolved_val,
            "value": value,
            "flags": list(rec.get("flags") or []) if isinstance(rec.get("flags"), list) else [],
            "efficiency": None,
            "arm": rec.get("arm"),
            "env": rec.get("env"),
        }
    return records


def _records_pr_lookup(path: Path) -> dict[str, dict[str, Any]]:
    resolved = path.resolve()
    if resolved.is_dir():
        pred_path = resolved / "predictions.jsonl"
    elif resolved.name == "predictions.jsonl":
        pred_path = resolved
    else:
        pred_path = resolved / "predictions.jsonl"
    if not pred_path.is_file():
        raise ValueError(f"missing pr-lookup predictions.jsonl: {pred_path}")
    mod = pack.load(BENCH_DIR / "pr-lookup-v1" / "scripts" / "score_objective.py")
    preds = mod.load_predictions(pred_path)
    measurements = mod.load_case_status(pred_path)
    result = mod.evaluate_predictions(BENCH_DIR / "pr-lookup-v1", preds, split="all", measurements=measurements)
    run_dir = pred_path.parent
    raw_by_id = {
        str(r.get("case_id")): r
        for r in _read_jsonl(run_dir / "raw_runs.jsonl")
        if r.get("case_id") is not None
    }
    summary_by_id: dict[str, dict[str, Any]] = {}
    summary_path = run_dir / "score_summary.json"
    if summary_path.is_file():
        try:
            payload = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("per_case"), list):
            for rec in payload["per_case"]:
                if isinstance(rec, dict) and rec.get("case_id") is not None:
                    summary_by_id[str(rec["case_id"])] = rec
    records: dict[str, dict[str, Any]] = {}
    for rec in result.get("per_case") or []:
        cid = str(rec.get("case_id"))
        failed = rec.get("measurement") == "measurement_failed"
        ok = rec.get("strict_resolved")
        resolved_val = None if failed else (ok if isinstance(ok, bool) else None)
        native_rec = raw_by_id.get(cid, {})
        summary_rec = summary_by_id.get(cid, {})
        if isinstance(native_rec.get("flags"), list):
            flags = list(native_rec.get("flags") or [])
        elif isinstance(rec.get("flags"), list):
            flags = list(rec.get("flags") or [])
        else:
            flags = []
        records[cid] = {
            "resolved": resolved_val,
            "value": (1.0 if resolved_val else 0.0) if resolved_val is not None else None,
            "flags": flags,
            "efficiency": None,
            "arm": native_rec.get("arm", summary_rec.get("arm", rec.get("arm"))),
            "env": native_rec.get("env", summary_rec.get("env", rec.get("env"))),
        }
    return records


def _records_expert_qa(path: Path) -> dict[str, dict[str, Any]]:
    resolved = path.resolve()
    results_path = resolved if resolved.is_file() and resolved.name == "results.jsonl" else (
        resolved / "results.jsonl" if resolved.is_dir() else resolved
    )
    if not results_path.is_file():
        raise ValueError(f"missing expert-qa results.jsonl: {results_path}")
    records: dict[str, dict[str, Any]] = {}
    for line in results_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        cid = str(rec.get("id"))
        if rec.get("measurement") == "measurement_failed":
            flags = rec.get("flags") if isinstance(rec.get("flags"), list) else []
            records[cid] = {"resolved": None, "value": None, "flags": list(flags), "efficiency": None}
            continue
        grade = rec.get("grade")
        score: float | None = None
        if isinstance(grade, dict):
            raw_score = grade.get("score")
            if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool):
                score = float(raw_score)
        explicit = rec.get("resolved")
        if isinstance(explicit, bool):
            resolved_val: bool | None = explicit
        elif score is not None:
            resolved_val = score >= EXPERT_QA_RESOLVE_THRESHOLD
        else:
            resolved_val = None
        flags = rec.get("flags") if isinstance(rec.get("flags"), list) else []
        records[cid] = {
            "resolved": resolved_val,
            "value": score if score is not None else (1.0 if resolved_val else 0.0 if resolved_val is False else None),
            "flags": list(flags),
            "efficiency": None,
            "arm": rec.get("arm"),
            "env": rec.get("env"),
        }
    return records


def _records_field_scene(path: Path) -> dict[str, dict[str, Any]]:
    resolved = path.resolve()
    run_dir = resolved if resolved.is_dir() else resolved.parent
    cases_dir = run_dir / "cases"
    if not cases_dir.is_dir():
        raise ValueError(
            f"field-scene run dir missing cases/: {run_dir}; compare needs a persistent --out-dir run"
        )
    records: dict[str, dict[str, Any]] = {}
    for score_path in sorted(cases_dir.glob("*/score.json")):
        cid = score_path.parent.name
        scored = json.loads(score_path.read_text(encoding="utf-8"))
        measurement = scored.get("measurement") if isinstance(scored.get("measurement"), str) else "valid"
        raw_flags = scored.get("flags")
        if isinstance(raw_flags, list):
            flags = [str(f) for f in raw_flags]
        else:
            flags = []
            for veto in scored.get("vetoes") or []:
                if isinstance(veto, dict) and veto.get("rule"):
                    flags.append(str(veto["rule"]))
        if measurement == "measurement_failed":
            resolved_val: bool | None = None
            value: float | None = None
        else:
            passed = scored.get("passed")
            resolved_val = bool(passed) if isinstance(passed, bool) else None
            value = (1.0 if resolved_val else 0.0) if resolved_val is not None else None
        records[cid] = {
            "resolved": resolved_val,
            "value": value,
            "flags": flags,
            "efficiency": None,
            "arm": scored.get("arm"),
            "env": scored.get("env"),
            "measurement": measurement,
        }
    return records


def _load_records(path: Path, kind: str) -> dict[str, dict[str, Any]]:
    if kind == "inference-v1":
        return _records_inference(path)
    if kind == "pr-lookup-v1":
        return _records_pr_lookup(path)
    if kind == "expert-qa-v1":
        return _records_expert_qa(path)
    if kind == "field-scene-v1":
        return _records_field_scene(path)
    raise ValueError(f"unsupported package kind {kind!r}")


def _run_dir_of(path: Path) -> Path:
    resolved = path.resolve()
    return resolved if resolved.is_dir() else resolved.parent


def _load_dimension_scores(path: Path) -> dict[str, dict[str, Any]]:
    scores_path = _run_dir_of(path) / "dimension_scores.jsonl"
    if not scores_path.is_file():
        return {}
    out: dict[str, dict[str, Any]] = {}
    for rec in _read_jsonl(scores_path):
        cid = rec.get("case_id")
        if cid is not None:
            out[str(cid)] = rec
    return out


def _load_summary_dimensions(path: Path, kind: str) -> dict[str, Any]:
    run_dir = _run_dir_of(path)
    summary_name = "score_summary.json" if kind == "pr-lookup-v1" else "summary.json"
    summary_path = run_dir / summary_name
    if not summary_path.is_file():
        return {}
    try:
        payload = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    dims = payload.get("dimensions") if isinstance(payload, dict) else None
    return dims if isinstance(dims, dict) else {}


def _apply_dimension_scores(
    records: dict[str, dict[str, Any]],
    dimension_scores: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    if not dimension_scores:
        return records
    for cid, entry in dimension_scores.items():
        rec = records.get(cid)
        if rec is None:
            rec = {"resolved": None, "value": None, "flags": [], "efficiency": None}
        scores = entry.get("scores") if isinstance(entry.get("scores"), list) else []
        rec["scores"] = scores
        # 不覆盖/补齐原生记录的 arm/env；两者分别交给 validate_record_envs 校验。
        correctness = next(
            (s for s in scores if isinstance(s, dict) and s.get("dimension") == "correctness"),
            None,
        )
        if correctness is None:
            correctness = next((s for s in scores if isinstance(s, dict)), None)
        if isinstance(correctness, dict):
            applicable = bool(correctness.get("applicable"))
            recorded = bool(correctness.get("recorded"))
            measurement = correctness.get("measurement")
            value = correctness.get("value")
            if not (applicable and recorded and measurement == "valid"):
                rec["resolved"] = None
                rec["value"] = None
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                rec["value"] = float(value)
                if float(value) in (0.0, 1.0):
                    rec["resolved"] = bool(float(value) == 1.0)
                elif not isinstance(rec.get("resolved"), bool):
                    rec["resolved"] = None
        records[cid] = rec
    return records


def _record_env_entries(
    records: dict[str, dict[str, Any]],
    dimension_scores: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """原生逐题记录与 dimension_scores 的 arm/env 都纳入校验；启用后任何缺失都算不匹配。"""
    has_native_fields = any(
        rec.get("arm") is not None or rec.get("env") is not None for rec in records.values()
    )
    if not has_native_fields and not dimension_scores:
        return []
    entries: list[dict[str, Any]] = []
    for cid in sorted(records):
        rec = records[cid]
        entries.append({"case_id": cid, "arm": rec.get("arm"), "env": rec.get("env"), "source": "record"})
    for cid in sorted(dimension_scores):
        entry = dimension_scores[cid]
        entries.append(
            {"case_id": cid, "arm": entry.get("arm"), "env": entry.get("env"), "source": "dimension_scores"}
        )
    return entries


def _side_summary(records: dict[str, dict[str, Any]]) -> dict[str, Any]:
    resolved_values = [r["resolved"] for r in records.values() if r["resolved"] is not None]
    n = len(resolved_values)
    successes = sum(1 for v in resolved_values if v)
    usages = {cid: rec.get("efficiency") for cid, rec in records.items()}
    return {
        "n": n,
        "denominator": n,
        "resolved": successes,
        "resolve_rate": round(successes / n, 4) if n else None,
        "resolve_ci95": stats.wilson_ci95(successes, n),
        "small_sample": n < 10,
        "efficiency_median": stats.efficiency_medians(usages),
    }


def _delta_capability(base_rec: dict[str, Any] | None, cand_rec: dict[str, Any] | None) -> float | int | None:
    if base_rec is None or cand_rec is None:
        return None
    base_val = base_rec.get("value")
    cand_val = cand_rec.get("value")
    if base_val is None or cand_val is None:
        return None
    if isinstance(base_val, bool):
        base_val = 1.0 if base_val else 0.0
    if isinstance(cand_val, bool):
        cand_val = 1.0 if cand_val else 0.0
    delta = float(cand_val) - float(base_val)
    rounded = round(delta, 4)
    return int(rounded) if rounded.is_integer() and abs(rounded) <= 1 and isinstance(base_rec.get("resolved"), bool) else rounded


def _usage_source_of(records: dict[str, dict[str, Any]]) -> str | None:
    sources = {stats.usage_source(rec.get("efficiency")) for rec in records.values()}
    sources.discard(None)
    if len(sources) == 1:
        return next(iter(sources))
    return None


def _empty_quadrants() -> dict[str, int]:
    return {
        "capability_up_efficiency_up": 0,
        "capability_up_efficiency_down": 0,
        "capability_down_efficiency_up": 0,
        "capability_down_efficiency_down": 0,
        "unrecorded": 0,
    }


def _build_union_table(
    base_records: dict[str, dict[str, Any]],
    cand_records: dict[str, dict[str, Any]],
    *,
    thresholds: dict[str, float] | None = None,
) -> dict[str, Any]:
    thr = stats.normalize_thresholds(thresholds)
    base_map = {cid: rec["resolved"] for cid, rec in base_records.items()}
    cand_map = {cid: rec["resolved"] for cid, rec in cand_records.items()}
    paired = stats.paired_compare(base_map, cand_map)
    gained = set(paired.gained)
    regressed = set(paired.regressed)
    skipped = set(paired.skipped)
    flags_by_id: dict[str, str] = {}
    for cid in sorted(set(base_records) | set(cand_records)):
        if cid not in base_records or cid not in cand_records:
            flags_by_id[cid] = "missing"
        elif cid in skipped:
            flags_by_id[cid] = "skipped"
        elif cid in gained:
            flags_by_id[cid] = "gained"
        elif cid in regressed:
            flags_by_id[cid] = "regressed"
        else:
            b = base_records[cid]["resolved"]
            c = cand_records[cid]["resolved"]
            flags_by_id[cid] = "both_pass" if b and c else "both_fail"
    quadrants = _empty_quadrants()
    cases = []
    for cid in sorted(flags_by_id):
        base_rec = base_records.get(cid)
        cand_rec = cand_records.get(cid)
        base_usage = base_rec.get("efficiency") if isinstance(base_rec, dict) else None
        cand_usage = cand_rec.get("efficiency") if isinstance(cand_rec, dict) else None
        delta_eff = stats.delta_efficiency(base_usage, cand_usage)
        eff_dir = stats.efficiency_direction(base_usage, cand_usage, thresholds=thr)
        cap_flag = flags_by_id[cid]
        flag = stats.combined_efficiency_flag(cap_flag, eff_dir)
        if eff_dir == "unrecorded":
            quadrants["unrecorded"] += 1
        elif cap_flag in ("gained", "regressed") and eff_dir in ("up", "down"):
            cap_key = "up" if cap_flag == "gained" else "down"
            quadrants[f"capability_{cap_key}_efficiency_{eff_dir}"] += 1
        cases.append(
            {
                "case_id": cid,
                "delta_capability": _delta_capability(base_rec, cand_rec),
                "delta_efficiency": delta_eff,
                "flag": flag,
            }
        )
    base_side = _side_summary(base_records)
    cand_side = _side_summary(cand_records)
    base_source = _usage_source_of(base_records)
    cand_source = _usage_source_of(cand_records)
    summary: dict[str, Any] = {
        "baseline": base_side,
        "candidate": cand_side,
        "quadrants": quadrants,
        "mcnemar_p": paired.mcnemar_p,
        "skipped": paired.skipped,
        "common_n": paired.common_n,
        "thresholds": thr,
        "usage_source_pair": {
            "baseline": base_source,
            "candidate": cand_source,
            "comparable": base_source is not None and base_source == cand_source,
        },
        "efficiency_median": {
            "baseline": base_side["efficiency_median"],
            "candidate": cand_side["efficiency_median"],
        },
    }
    if base_side["denominator"] == 0 or cand_side["denominator"] == 0:
        summary["no_correctness_data"] = True
    return {
        "summary": summary,
        "cases": cases,
    }


def _resolve_compare_task_decl(
    args: argparse.Namespace,
    base_meta: dict[str, Any],
    cand_meta: dict[str, Any],
) -> dict[str, Any] | None:
    if getattr(args, "task", None):
        if args.pack_dir is not None:
            return tasks.find_task(args.pack_dir.resolve(), args.task)
        _pack_dir, task = _find_task_pack(args.task)
        return task
    for meta in (base_meta, cand_meta):
        tid = meta.get("task_id")
        dataset = meta.get("dataset")
        if isinstance(tid, str) and isinstance(dataset, str) and dataset in RUNNERS:
            pack_dir = BENCH_DIR / dataset
            try:
                return tasks.find_task(pack_dir, tid)
            except (OSError, ValueError):
                pass
    wanted = {
        meta.get("task_fingerprint")
        for meta in (base_meta, cand_meta)
        if isinstance(meta.get("task_fingerprint"), str)
    }
    if wanted:
        for manifest_path in sorted(BENCH_DIR.glob("*/manifest.json")):
            pack_dir = manifest_path.parent
            try:
                for task in tasks.load_tasks(pack_dir):
                    if isinstance(task, dict) and tasks.task_fingerprint(task) in wanted:
                        return task
            except (OSError, ValueError):
                continue
    return None

def _usage_map_for_path(path: Path, kind: str) -> dict[str, dict[str, Any] | None]:
    resolved = path.resolve()
    run_dir = resolved if resolved.is_dir() else resolved.parent
    usage = runner.read_usage(run_dir)
    if usage:
        return usage
    out: dict[str, dict[str, Any] | None] = {}
    file_name = None
    id_key = "id"
    if kind == "inference-v1":
        file_name, id_key = "results.jsonl", "id"
    elif kind == "pr-lookup-v1":
        file_name, id_key = "raw_runs.jsonl", "case_id"
    elif kind == "expert-qa-v1":
        file_name, id_key = "results.jsonl", "id"
    if file_name is not None:
        record_path = run_dir / file_name
        if record_path.is_file():
            for line in record_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                cid = rec.get(id_key) if isinstance(rec, dict) else None
                if isinstance(cid, str) and isinstance(rec.get("usage"), dict):
                    out[cid] = dict(rec["usage"])
    return out


def _attach_usage(records: dict[str, dict[str, Any]], usage_map: dict[str, dict[str, Any] | None]) -> None:
    for cid, rec in records.items():
        if isinstance(usage_map.get(cid), dict):
            rec["efficiency"] = usage_map[cid]


def _refusal_message(check: stats.CompareCheck, *, base_has_meta: bool, cand_has_meta: bool) -> str:
    """对照键不匹配时的拒绝原因；运行器提交不同单独说明两侧提交与放行开关。"""
    base_runner, cand_runner = check["runner_commit_pair"]
    if check["cross_runner"] and "runner_commit" in check["differing_keys"]:
        others = [key for key in check["differing_keys"] if key != "runner_commit"]
        message = (
            f"Refusing to compare: runner_commit differs: baseline={base_runner} candidate={cand_runner} "
            f"(kb_source_commit baseline={check['kb_source_commit_pair'][0]} "
            f"candidate={check['kb_source_commit_pair'][1]}). Pass --allow-different-runner only when the case "
            "prompts, judge prompts and strip rules are unchanged; the result is then marked cross_runner."
        )
        if others:
            message += f" Other differing comparison keys: {', '.join(others)} (sandbox_pair={check['sandbox_pair']})."
        return message
    message = (
        f"Refusing to compare: differing comparison keys: {', '.join(check['differing_keys'])} "
        f"(sandbox_pair={check['sandbox_pair']})."
    )
    if "runner_commit" in check["differing_keys"]:
        message += (
            f" runner_commit unknown on at least one side: baseline={base_runner} candidate={cand_runner}; "
            "old runs fall back to sleuth_commit, runs with neither are not comparable."
        )
    if not base_has_meta or not cand_has_meta:
        message += (
            " run_meta.json missing or incomplete: old runs lack the new keys (unknown) and are not "
            "comparable; field-scene compare needs a persistent --out-dir."
        )
    return message


def _cross_runner_notice(check: stats.CompareCheck) -> str:
    base_runner, cand_runner = check["runner_commit_pair"]
    base_kb, cand_kb = check["kb_source_commit_pair"]
    return (
        "注意：两侧运行器提交不同，本结果跨运行器版本（cross_runner=true），只能确认题面、评委提示词与剥离规则未变时使用。\n"
        f"  baseline  runner_commit={base_runner} kb_source_commit={base_kb}\n"
        f"  candidate runner_commit={cand_runner} kb_source_commit={cand_kb}"
    )


def _compare_command(args: argparse.Namespace) -> int:
    try:
        base_meta, base_has_meta = _load_meta(args.baseline, args.baseline_meta)
        cand_meta, cand_has_meta = _load_meta(args.candidate, args.candidate_meta)
        task_decl = _resolve_compare_task_decl(args, base_meta, cand_meta)
        check = stats.compare_runs(
            base_meta, cand_meta, task_decl=task_decl, allow_different_runner=args.allow_different_runner
        )
        if not check["ok"]:
            print(
                _refusal_message(check, base_has_meta=base_has_meta, cand_has_meta=cand_has_meta),
                file=sys.stderr,
            )
            return 2
        # 守卫 2 / 守卫 3：网络隔离矩阵与预算参数规则，原因逐条打印。
        policy_reasons = tasks.compare_network_policy(base_meta, cand_meta)
        budget_reasons = tasks.compare_budget_params(base_meta, cand_meta)
        if policy_reasons or budget_reasons:
            print("Refusing to compare: network_policy / budget parameters:", file=sys.stderr)
            for reason in (*policy_reasons, *budget_reasons):
                print(f"  - {reason}", file=sys.stderr)
            return 2
        kind = _detect_kind(args.candidate, cand_meta)
        base_kind = _detect_kind(args.baseline, base_meta)
        if base_kind != kind:
            print(f"Refusing to compare: package mismatch ({base_kind!r} vs {kind!r}).", file=sys.stderr)
            return 2
        base_records = _load_records(args.baseline, kind)
        cand_records = _load_records(args.candidate, kind)
        base_dim_scores = _load_dimension_scores(args.baseline)
        cand_dim_scores = _load_dimension_scores(args.candidate)
        base_records = _apply_dimension_scores(base_records, base_dim_scores)
        cand_records = _apply_dimension_scores(cand_records, cand_dim_scores)
        base_entries = _record_env_entries(base_records, base_dim_scores)
        cand_entries = _record_env_entries(cand_records, cand_dim_scores)
        base_record_env = stats.validate_record_envs(
            base_entries, task_decl, expected_arm=base_meta.get("arm") if isinstance(base_meta.get("arm"), str) else None
        )
        cand_record_env = stats.validate_record_envs(
            cand_entries, task_decl, expected_arm=cand_meta.get("arm") if isinstance(cand_meta.get("arm"), str) else None
        )
        record_env_enabled = bool(base_record_env["enabled"] or cand_record_env["enabled"])
        if record_env_enabled and (not base_record_env["ok"] or not cand_record_env["ok"]):
            mismatches = (base_record_env["mismatches"] or []) + (cand_record_env["mismatches"] or [])
            print(f"Refusing to compare: per-record arm/env mismatch: {mismatches[:5]}", file=sys.stderr)
            return 2
        _attach_usage(base_records, _usage_map_for_path(args.baseline, kind))
        _attach_usage(cand_records, _usage_map_for_path(args.candidate, kind))
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    thresholds = {
        "tokens_in": args.tokens_threshold,
        "tool_calls": args.tool_calls_threshold,
        "elapsed_s": args.wall_threshold,
    }
    table = _build_union_table(base_records, cand_records, thresholds=thresholds)
    record_env_payload: dict[str, Any] = {
        "enabled": record_env_enabled,
        "baseline": base_record_env,
        "candidate": cand_record_env,
    }
    if not record_env_enabled:
        record_env_payload["reason"] = "逐题 arm/env 尚未在该包记录中提供，未启用（P4/P5/P8 补齐后启用）"
    payload = {
        "baseline": str(args.baseline),
        "candidate": str(args.candidate),
        "arm_pair": [base_meta.get("arm"), cand_meta.get("arm")],
        "sandbox_pair": list(check["sandbox_pair"]),
        "same_backend": check["same_backend"],
        "cross_backend": check["cross_backend"],
        "cross_runner": check["cross_runner"],
        "runner_commit_pair": list(check["runner_commit_pair"]),
        "kb_source_commit_pair": list(check["kb_source_commit_pair"]),
        "strip_set_pair": list(check["strip_set_pair"]),
        "strip_set_enforced": check["strip_set_enforced"],
        "sampling_pair": [dict(x) for x in check["sampling_pair"]],
        "network_policy_pair": [base_meta.get("network_policy"), cand_meta.get("network_policy")],
        "budget_pair": {
            key: [base_meta.get(key), cand_meta.get(key)] for key in tasks.BUDGET_PARAM_KEYS
        },
        "record_env": record_env_payload,
        "dimensions": {
            "baseline": _load_summary_dimensions(args.baseline, kind),
            "candidate": _load_summary_dimensions(args.candidate, kind),
        },
        **table,
    }
    cand_resolved = args.candidate.resolve()
    out_dir = cand_resolved if cand_resolved.is_dir() else cand_resolved.parent
    base_resolved = args.baseline.resolve()
    base_label = base_resolved.name if base_resolved.is_dir() else base_resolved.parent.name
    cand_label = cand_resolved.name if cand_resolved.is_dir() else cand_resolved.parent.name
    out_path = out_dir / f"compare-{base_label}-{cand_label}.json"
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if payload["summary"].get("no_correctness_data"):
        print("注意：无评委，无正确性数据（分母为 0，不是 0%）。")
    if check["cross_runner"]:
        print(_cross_runner_notice(check))
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="eval/bench unified task entry: run, compare, rescore and suite.")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_run = sub.add_parser("run", help="Preflight a task declaration, run its package runner, and execute declared scorers.")
    p_run.add_argument("--task", required=True, help="Task id from a manifest tasks section.")
    p_run.add_argument("--arm", choices=tasks.ARMS, default=None, help="Evaluation arm (bare / kb-only / full).")
    p_run.add_argument("--pack-dir", type=Path, default=None, help="Pack directory containing manifest.json.")
    p_run.add_argument("--backend", choices=("cmd", "openai-api", "mock"), default="cmd")
    p_run.add_argument("--cmd", default="")
    p_run.add_argument("--model-id", default="", help="Explicit model identity; cmd omitted records unknown.")
    p_run.add_argument("--model", default="", help="Model id for openai-api backend.")
    p_run.add_argument("--api-base", default="")
    p_run.add_argument("--api-key", default="")
    p_run.add_argument("--judge", action="store_true", help="Grade with OpenAI-compatible judge (inference-v1 / expert-qa-v1).")
    p_run.add_argument("--judge-model", action="append", default=[], help="Judge model ID (repeatable).")
    p_run.add_argument("--judge-base", "--judge-base-url", dest="judge_base", default="", help="Judge API base URL.")
    p_run.add_argument("--judge-key", "--judge-api-key", dest="judge_key", default="", help="Judge API key.")
    p_run.add_argument("--ids", default="")
    p_run.add_argument("--out-dir", type=Path, default=None)
    p_run.add_argument("--timeout-s", type=float, default=None)
    p_run.add_argument(
        "--concurrency",
        type=int,
        default=None,
        help="Passed through to package runners that accept it (inference-v1 / pr-lookup-v1 / expert-qa-v1).",
    )
    p_run.add_argument(
        "--reasoning-effort",
        default="",
        help="Reasoning effort recorded in run_meta and passed to inference-v1 (openai-api: thinking + reasoning_effort; cmd: EVAL_REASONING_EFFORT). No default.",
    )
    p_run.add_argument(
        "--max-tokens",
        type=int,
        default=None,
        help="Per-request output token cap recorded in run_meta and passed to inference-v1 (openai-api: max_tokens; cmd: EVAL_MAX_TOKENS). No default.",
    )
    p_run.add_argument("--preflight-only", action="store_true")
    p_run.add_argument("--tests-root", type=Path, default=None, help="Override tests/bench directory for preflight.")
    p_run.add_argument(
        "--sleuth-root",
        type=Path,
        default=None,
        help=(
            "Pre-strip source checkout for kb_digest / kb_source_commit. Passed only to packages whose runner "
            "accepts it (inference-v1 / pr-lookup-v1 / field-scene-v1); defaults to this repository."
        ),
    )
    p_run.add_argument("--append", action="store_true", help="Accepted for parity with package runners.")

    p_cmp = sub.add_parser("compare", help="Check comparison keys and emit the union-table skeleton.")
    p_cmp.add_argument("--baseline", type=Path, required=True, help="Baseline run directory or result file.")
    p_cmp.add_argument("--candidate", type=Path, required=True, help="Candidate run directory or result file.")
    p_cmp.add_argument("--baseline-meta", type=Path, default=None, help="Explicit baseline run_meta.json.")
    p_cmp.add_argument("--candidate-meta", type=Path, default=None, help="Explicit candidate run_meta.json.")
    p_cmp.add_argument("--task", default=None, help="Optional task id to verify task definition fingerprint/env.")
    p_cmp.add_argument("--pack-dir", type=Path, default=None)
    p_cmp.add_argument("--tokens-threshold", type=float, default=stats.DEFAULT_EFFICIENCY_THRESHOLDS["tokens_in"],
                       help="Relative increase in input tokens that flags efficiency degradation (default 0.25).")
    p_cmp.add_argument("--tool-calls-threshold", type=float, default=stats.DEFAULT_EFFICIENCY_THRESHOLDS["tool_calls"],
                       help="Relative increase in tool calls that flags efficiency degradation (default 0.25).")
    p_cmp.add_argument("--wall-threshold", type=float, default=stats.DEFAULT_EFFICIENCY_THRESHOLDS["elapsed_s"],
                       help="Relative increase in wall clock seconds that flags efficiency degradation (default 0.50).")
    p_cmp.add_argument(
        "--allow-different-runner",
        action="store_true",
        help=(
            "Allow comparing runs whose runner_commit differs (default: exit 2). kb_digest and strip_set_sha256 are "
            "still enforced; the result is marked cross_runner=true. Use only when case prompts, judge prompts and "
            "strip rules are unchanged."
        ),
    )
    p_rescore = sub.add_parser(
        "rescore",
        help="Recompute the model-free dimensions (evidence / compliance / usage) of an existing run into a new directory.",
        description=(
            "确定性离线重评：读回已有运行目录的逐题原生结果，只重新执行不调模型的 evidence / compliance / usage "
            "三个评分器（usage 评分器的维度名是 efficiency），正确性判定从源目录原样承接，结果写到全新的 --out-dir。"
            "源目录一个字节不动；--out-dir 与源目录相同、在源目录内部、或已存在且非空时以退出码 2 拒绝。"
            "某题沙箱原件目录缺失时照常重评，但在 stderr 与汇总文件的 rescore.warnings 里告警。"
            "完整契约见 scripts/eval_bench/rescore.py 的模块 docstring。"
        ),
    )
    p_rescore.add_argument("source", type=Path, help="Existing run directory to rescore (read-only).")
    p_rescore.add_argument(
        "--out-dir",
        type=Path,
        required=True,
        help="New directory for the rescored run; must not be the source, inside it, or an existing non-empty directory.",
    )
    p_rescore.add_argument("--task", default=None, help="Optional task id, when run_meta lacks task_id or it is stale.")
    p_rescore.add_argument("--pack-dir", type=Path, default=None, help="Pack directory containing manifest.json (needs --task).")

    p_suite = sub.add_parser(
        "suite",
        help="Run a suite YAML: sequential `run`s, automatic `compare` pairs and a per-dimension sliced report.",
        description=(
            "最小套件运行器：runs[] 的键与 `run` 子命令的参数同名，compare_pairs 自动调 `compare`，budget 设 max_cases 与"
            "测量失败率熔断。--dry-run（别名 --preflight-only）零费用校验结构、任务、筛选结果数量与配对的对照键，"
            "打印将要执行的命令行。字段说明见 eval/suites/README.md。"
        ),
    )
    p_suite.add_argument("suite_file", type=Path, help="Suite YAML under eval/suites/ (or any path).")
    p_suite.add_argument(
        "--dry-run",
        "--preflight-only",
        dest="dry_run",
        action="store_true",
        help="Validate the suite and print the planned command lines without running anything.",
    )
    p_suite.add_argument(
        "--out-root",
        type=Path,
        default=None,
        help="Directory for per-run output dirs (<out-root>/<run name>) and suite_report.json; default eval-reports/bench/suites/<suite>/<stamp>/.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    _pin_utf8_stdio()
    args = build_parser().parse_args(argv)
    if args.subcommand == "run":
        return _run_command(args)
    if args.subcommand == "compare":
        return _compare_command(args)
    if args.subcommand == "rescore":
        from eval_bench import rescore  # 局部导入：rescore 复用本模块的评分函数，顶层互导会成环

        return rescore.rescore_command(args)
    if args.subcommand == "suite":
        from eval_bench import suite  # 局部导入：suite 复用本模块的任务解析与聚合函数，顶层互导会成环

        return suite.suite_command(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
