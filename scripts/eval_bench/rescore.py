"""确定性离线重评：不调模型，对已有运行目录重算 evidence / compliance / usage 三个维度。

`run_task.py run` 跑完一次评测后，评分器代码还会继续修（例如证据纪律评分器把「无法核验」与「引错」分开）。
修完评分器想看新旧差别，不必重新调用被测模型与评委模型重跑整套评测：本模块读回源运行目录里已保存的
逐题原生结果，只重新执行不调模型的三个评分器，结果写到一个全新目录，源目录一个字节不动。

用法::

    python3 scripts/eval_bench/run_task.py rescore <源运行目录> --out-dir <全新目录> [--task <任务 id>] [--pack-dir <包目录>]

做什么：

- 把源运行目录整份复制到 ``--out-dir``（顶层旧的 ``compare-*.json`` 不复制），然后只重写评分产物。
- 只重新执行任务声明里 ``evidence``、``compliance``、``usage`` 三个评分器；``usage`` 评分器产出的维度名是
  ``efficiency``。逐题评分、维度聚合与 ``dimension_scores.jsonl`` 的写出复用 ``run`` 子命令用的同一套函数
  （``run_task._call_case_scorers`` / ``_aggregate_dimensions`` / ``_write_dimension_scores``）；逐题输入
  （答卷、过程记录、原生结果、沙箱根）按 ``run_task._postprocess_run`` 的四套包目录布局读取。
- 正确性判定从源目录的 ``dimension_scores.jsonl`` 逐题原样承接（记录内容不变），不调用任何被测模型或评委
  模型；任务声明里其他不重算的评分器同样原样承接。源目录没有可承接的记录时退出码 2，不自行补造。
- 新目录 ``run_meta.json`` 保留源运行的 ``kb_digest``、``strip_set_sha256``、``case_ids_sha256`` 与其余身份字段；
  ``scorers`` 与 ``task_fingerprint`` 按当前任务声明重写，``runner_commit`` 取当前检出 HEAD。另写入
  ``rescored_from``、``original_run_meta_sha256``（源 run_meta 的哈希，与源目录逐题记录的 ``run_meta_sha256``
  同一口径）、``rescored_at``、``recomputed_dimensions``、``preserved_dimensions``、``sandbox_present``。
- ``sandbox_present`` 逐题检查 ``run`` 子命令传给证据纪律评分器的沙箱根目录是否仍在：
  ``inference-v1`` 与 ``field-scene-v1`` 是 ``cases/<题号>/``，``pr-lookup-v1`` 是 ``repos/<题号>/``
  （该包运行器默认跑完即清理，不保留时逐题都记缺失），``expert-qa-v1`` 结构性没有沙箱、逐题记 ``null``。
  汇总（``all_present`` 与 ``summary`` 计数）与逐题结果（``per_case``）都在这个字段里。
- 某题沙箱原件目录缺失时照常重评，但在 stderr 与 ``summary.json``（pr-lookup-v1 是 ``score_summary.json``）
  的 ``rescore.warnings`` 里逐题告警：该题出现的「无法核验的引用」可能只是原件缺失，不代表证据纪律变化。

拒绝规则（退出码 2）：``--out-dir`` 与源目录相同、位于源目录内部、或已存在且非空；源目录缺 ``run_meta.json``、
缺 ``arm``、缺 ``dimension_scores.jsonl``；找不到任务声明或评分器预检不过。

与 ``compare`` 的衔接：

- 重评目录与源目录是同一组别（``arm`` 相同），``compare`` 按既有规则拒绝同组别对照（设计记录第四条）。
  要看新旧评分差别，把对照组两侧都重评后 ``compare <bare 重评目录> <full 重评目录>``；或只重评一侧，
  ``compare <另一组别的源目录> <重评目录> --allow-different-runner``（重评目录的 ``runner_commit`` 已是当前检出）。
- 评分器版本常量若已升级（任务声明里的 ``version`` 变了），``compare`` 会按既有规则以 ``scorers`` 与
  ``task_fingerprint`` 不同拒绝；这是对照键的本意，不是重评的缺陷。
"""

from __future__ import annotations

import argparse
import copy
import json
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from eval_bench import runner, scorers, tasks
# run_task 以脚本方式运行时（__main__）这里会再导入一份 eval_bench.run_task；两份代码相同且无共享状态，无害。
from eval_bench import run_task as rt  # noqa: E402

# 只重算这三个不调模型的评分器（按任务声明里的 name）；usage 评分器的维度名是 efficiency。
RECOMPUTED_SCORERS = ("evidence", "compliance", "usage")
# 四套包的汇总文件名：pr-lookup-v1 的运行器写 score_summary.json，其余三套写 summary.json。
SUMMARY_NAMES = {
    "inference-v1": "summary.json",
    "pr-lookup-v1": "score_summary.json",
    "expert-qa-v1": "summary.json",
    "field-scene-v1": "summary.json",
}


@dataclass
class _CaseResult:
    scores: list[dict[str, Any]]
    flags: list[str]
    sandbox_present: bool | None
    sandbox_path: Path | None
    recomputed_dims: set[str] = field(default_factory=set)
    preserved_dims: set[str] = field(default_factory=set)


@dataclass
class _Collected:
    """逐题重算结果与回写函数：``flush(meta_sha, dimensions)`` 把逐题记录与汇总里的维度写回新目录。"""

    scored_cases: dict[str, list[dict[str, Any]]]
    cases: dict[str, _CaseResult]
    flush: Callable[[str, dict[str, dict[str, Any]]], None]


def sandbox_warning(cid: str, sandbox_path: Path | None) -> str:
    return (
        f"题目 {cid} 的沙箱原件目录（{sandbox_path if sandbox_path is not None else '无'}）已不在。"
        "该题重评后出现的「无法核验的引用」可能只是原件缺失，不代表证据纪律变化。"
    )


def sandbox_dir_for(dataset: str, run_dir: Path, cid: str) -> Path | None:
    """``run`` 子命令传给证据纪律评分器的沙箱根目录；expert-qa-v1 结构性没有沙箱，返回 None。"""
    if dataset in ("inference-v1", "field-scene-v1"):
        return run_dir / "cases" / cid
    if dataset == "pr-lookup-v1":
        return run_dir / "repos" / cid
    return None


def check_out_dir(source: Path, out: Path) -> str | None:
    """返回拒绝原因；None 表示可以写。``out`` 与源目录相同、在源目录内部、或已存在且非空都拒绝。"""
    src = source.resolve()
    dst = out.resolve()
    if src == dst:
        return f"--out-dir 与源运行目录相同（{dst}）；重评会覆盖源目录的评分产物，请换一个全新目录。"
    if src in dst.parents:
        return (
            f"--out-dir 位于源运行目录内部（{dst} 在 {src} 之下）；重评会把源目录复制进自身，也会改动源目录，"
            "请换到源目录之外的全新目录。"
        )
    if dst.exists() and (not dst.is_dir() or any(dst.iterdir())):
        return f"--out-dir 已存在且不是空目录（{dst}）；重评只写全新目录，不覆盖已有内容，请换一个目录或先清空。"
    return None


def _copy_source(source: Path, out: Path) -> bool:
    """整份复制源运行目录，返回目录在复制前是否已存在；顶层旧的 compare-*.json 是对源目录的比较结果，不带到新目录。"""
    existed_before = out.exists()

    def _ignore(directory: str, names: list[str]) -> list[str]:
        if Path(directory).resolve() == source.resolve():
            return [n for n in names if n.startswith("compare-") and n.endswith(".json")]
        return []

    shutil.copytree(source, out, symlinks=True, ignore=_ignore, dirs_exist_ok=True)
    return existed_before


def _discard_partial_output(out: Path, existed_before: bool) -> None:
    """重评中途失败时清掉已复制的内容；目录在重评前就存在（且为空）时只清内容，不删目录本身。"""
    if not out.exists():
        return
    if existed_before:
        for child in out.iterdir():
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
    else:
        shutil.rmtree(out, ignore_errors=True)


def _resolve_task_decl(meta: dict[str, Any], *, task_id: str | None, pack_dir: Path | None) -> dict[str, Any] | None:
    """与 compare 同一套解析：先按 --task / --pack-dir，再按 run_meta 的 task_id + dataset，最后按任务指纹兜底。"""
    if pack_dir is not None and not task_id:
        raise ValueError("给了 --pack-dir 就要同时给 --task。")
    namespace = argparse.Namespace(task=task_id, pack_dir=pack_dir)
    return rt._resolve_compare_task_decl(namespace, meta, meta)


def _assemble_scores(
    decls: list[dict[str, Any]],
    fresh_by_name: dict[str, dict[str, Any]],
    old_scores: list[dict[str, Any]],
    *,
    cid: str,
) -> tuple[list[dict[str, Any]], set[str], set[str]]:
    """按任务声明顺序拼逐题 scores：重算的用新记录，其余从源记录原样承接。

    源目录里还有、当前任务声明已不再列出的维度也原样保留（没有东西重算它），排在声明之后。
    """
    preserved_by_scorer: dict[str, dict[str, Any]] = {}
    preserved_by_dim: dict[str, dict[str, Any]] = {}
    for rec in old_scores:
        if not isinstance(rec, dict) or rec.get("scorer") in fresh_by_name:
            continue
        preserved_by_scorer.setdefault(str(rec.get("scorer")), rec)
        preserved_by_dim.setdefault(str(rec.get("dimension")), rec)
    out: list[dict[str, Any]] = []
    used: set[int] = set()
    preserved_dims: set[str] = set()
    for decl in decls:
        name = str(decl.get("name"))
        dim = str(decl.get("dimension"))
        if name in fresh_by_name:
            out.append(fresh_by_name[name])
            continue
        rec = preserved_by_scorer.get(name) or preserved_by_dim.get(dim)
        if rec is None:
            raise ValueError(
                f"题目 {cid}：源目录 dimension_scores.jsonl 里没有评分器 {name}（维度 {dim}）的记录，"
                "无法承接原生判定；不自行补造。"
            )
        if id(rec) not in used:
            used.add(id(rec))
            out.append(rec)
        preserved_dims.add(str(rec.get("dimension")))
    for rec in old_scores:
        if isinstance(rec, dict) and rec.get("scorer") not in fresh_by_name and id(rec) not in used:
            used.add(id(rec))
            out.append(rec)
            preserved_dims.add(str(rec.get("dimension")))
    return out, set(str(s.get("dimension")) for s in fresh_by_name.values()), preserved_dims


def _make_scorer(
    *,
    decls: list[dict[str, Any]],
    recomputed_decls: list[dict[str, Any]],
    source_dims: dict[str, dict[str, Any]],
    arm: str,
    meta: dict[str, Any],
    backend_kind: str,
) -> Callable[..., _CaseResult]:
    recomputed_names = {str(d.get("name")) for d in recomputed_decls}

    def score_one(
        *,
        cid: str,
        answer: str,
        trace_path: Path | None,
        sandbox_path: Path | None,
        native: dict[str, Any],
        initial: str,
        native_flags: object,
    ) -> _CaseResult:
        sandbox_present = None if sandbox_path is None else sandbox_path.is_dir()
        fresh = rt._call_case_scorers(
            recomputed_decls,
            case_id=cid,
            answer=answer,
            trace_path=trace_path,
            truth={},
            sandbox_root=sandbox_path if sandbox_present else None,
            arm=arm,
            run_meta=meta,
            native=native,
            backend_kind=backend_kind,
            initial_measurement=initial,
        )
        fresh_by_name = {str(s["scorer"]): s for s in fresh}
        old_scores = list((source_dims.get(cid) or {}).get("scores") or [])
        scores, recomputed_dims, preserved_dims = _assemble_scores(decls, fresh_by_name, old_scores, cid=cid)
        # 逐题记录的 flags 由运行器原生标记与各评分器标记合并而来；先去掉上一轮三个重算维度贡献的标记，
        # 再与新 scores 合并，避免旧评分器已不再报的标记留在记录上。
        old_recomputed_flags = {
            str(f)
            for s in old_scores
            if isinstance(s, dict) and s.get("scorer") in recomputed_names
            for f in s.get("flags") or []
        }
        kept = [str(f) for f in (native_flags if isinstance(native_flags, list) else []) if str(f) not in old_recomputed_flags]
        flags = rt._merged_flags(kept, scores)
        return _CaseResult(
            scores=scores,
            flags=flags,
            sandbox_present=sandbox_present,
            sandbox_path=sandbox_path,
            recomputed_dims=recomputed_dims,
            preserved_dims=preserved_dims,
        )

    return score_one


def _collect_inference(
    run_dir: Path,
    *,
    arm: str,
    env_arm: object,
    score_one: Callable[..., _CaseResult],
) -> _Collected:
    """inference-v1：results.jsonl 逐题一行，答卷与过程记录在 cases/<题号>/，沙箱根也是该目录。"""
    results_path = run_dir / "results.jsonl"
    recs = rt._read_jsonl(results_path)
    scored_cases: dict[str, list[dict[str, Any]]] = {}
    cases: dict[str, _CaseResult] = {}
    for rec in recs:
        cid = str(rec.get("id"))
        case_dir = run_dir / "cases" / cid
        answer_path = case_dir / "answer.md"
        answer = answer_path.read_text(encoding="utf-8") if answer_path.is_file() else ""
        trace = case_dir / "trace.yaml"
        native = rec.get("outcome") if isinstance(rec.get("outcome"), dict) else {}
        usage = rec.get("usage") if isinstance(rec.get("usage"), dict) else None
        initial = rec.get("measurement") if isinstance(rec.get("measurement"), str) else "valid"
        result = score_one(
            cid=cid,
            answer=answer,
            trace_path=trace if trace.is_file() else None,
            sandbox_path=case_dir,
            native=rt._native_with_usage(native, usage),
            initial=initial,
            native_flags=rec.get("flags"),
        )
        scored_cases[cid] = result.scores
        cases[cid] = result
        rec["scores"] = result.scores
        rec["arm"] = arm
        rec["env"] = env_arm
        rec["flags"] = result.flags

    def flush(meta_sha: str, dimensions: dict[str, dict[str, Any]]) -> None:
        for rec in recs:
            rec["run_meta_sha256"] = meta_sha
        if results_path.is_file():
            rt._write_jsonl(results_path, recs)
        rt._update_summary_dimensions(run_dir / SUMMARY_NAMES["inference-v1"], dimensions)

    return _Collected(scored_cases=scored_cases, cases=cases, flush=flush)


def _collect_pr_lookup(
    run_dir: Path,
    *,
    arm: str,
    env_arm: object,
    score_one: Callable[..., _CaseResult],
) -> _Collected:
    """pr-lookup-v1：raw_runs.jsonl 存答卷与用量，score_summary.json 的 per_case 存原生判定，沙箱根是 repos/<题号>/。"""
    raw_path = run_dir / "raw_runs.jsonl"
    raw_recs = rt._read_jsonl(raw_path)
    raw_by_id = {str(r.get("case_id")): r for r in raw_recs}
    summary_path = run_dir / SUMMARY_NAMES["pr-lookup-v1"]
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
    scored_cases: dict[str, list[dict[str, Any]]] = {}
    cases: dict[str, _CaseResult] = {}
    for cid in sorted(set(raw_by_id) | set(score_by_id)):
        raw = raw_by_id.get(cid, {})
        native = score_by_id.get(cid, {})
        answer = raw.get("raw_answer") if isinstance(raw.get("raw_answer"), str) else ""
        usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else None
        trace = run_dir / "traces" / f"{cid}.yaml"
        initial = raw.get("measurement") if isinstance(raw.get("measurement"), str) else "valid"
        result = score_one(
            cid=cid,
            answer=answer,
            trace_path=trace if trace.is_file() else None,
            sandbox_path=sandbox_dir_for("pr-lookup-v1", run_dir, cid),
            native=rt._native_with_usage(native, usage),
            initial=initial,
            native_flags=raw.get("flags"),
        )
        scored_cases[cid] = result.scores
        cases[cid] = result
        if cid in raw_by_id:
            raw["scores"] = result.scores
            raw["arm"] = arm
            raw["env"] = env_arm
            raw["flags"] = result.flags
        if cid in score_by_id:
            score_by_id[cid]["scores"] = result.scores
            score_by_id[cid]["arm"] = arm
            score_by_id[cid]["env"] = env_arm
    pred_path = run_dir / "predictions.jsonl"
    pred_recs = rt._read_jsonl(pred_path) if pred_path.is_file() else []

    def flush(meta_sha: str, dimensions: dict[str, dict[str, Any]]) -> None:
        for rec in raw_recs:
            rec["run_meta_sha256"] = meta_sha
        if raw_path.is_file():
            rt._write_jsonl(raw_path, raw_recs)
        for rec in pred_recs:
            scores = scored_cases.get(str(rec.get("case_id")))
            if scores is not None:
                rec["scores"] = scores
                rec["arm"] = arm
                rec["env"] = env_arm
        if pred_path.is_file():
            rt._write_jsonl(pred_path, pred_recs)
        if isinstance(per_case, list):
            summary_payload["per_case"] = per_case
        summary_payload["dimensions"] = dimensions
        summary_path.write_text(json.dumps(summary_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return _Collected(scored_cases=scored_cases, cases=cases, flush=flush)


def _collect_expert_qa(
    run_dir: Path,
    *,
    arm: str,
    env_arm: object,
    score_one: Callable[..., _CaseResult],
) -> _Collected:
    """expert-qa-v1：results.jsonl 逐题一行（answer、grade、usage），过程记录在 traces/<题号>.yaml，结构性没有沙箱。"""
    results_path = run_dir / "results.jsonl"
    recs = rt._read_jsonl(results_path)
    scored_cases: dict[str, list[dict[str, Any]]] = {}
    cases: dict[str, _CaseResult] = {}
    for rec in recs:
        cid = str(rec.get("id"))
        answer = rec.get("answer") if isinstance(rec.get("answer"), str) else ""
        usage = rec.get("usage") if isinstance(rec.get("usage"), dict) else None
        trace = run_dir / "traces" / f"{cid}.yaml"
        native = rec.get("grade") if isinstance(rec.get("grade"), dict) else {}
        initial = rec.get("measurement") if isinstance(rec.get("measurement"), str) else "valid"
        result = score_one(
            cid=cid,
            answer=answer,
            trace_path=trace if trace.is_file() else None,
            sandbox_path=None,
            native=rt._native_with_usage(native, usage),
            initial=initial,
            native_flags=rec.get("flags"),
        )
        scored_cases[cid] = result.scores
        cases[cid] = result
        rec["scores"] = result.scores
        rec["arm"] = arm
        rec["env"] = env_arm
        rec["flags"] = result.flags

    def flush(meta_sha: str, dimensions: dict[str, dict[str, Any]]) -> None:
        for rec in recs:
            rec["run_meta_sha256"] = meta_sha
        if results_path.is_file():
            rt._write_jsonl(results_path, recs)
        rt._update_summary_dimensions(run_dir / SUMMARY_NAMES["expert-qa-v1"], dimensions)

    return _Collected(scored_cases=scored_cases, cases=cases, flush=flush)


def _collect_field_scene(
    run_dir: Path,
    *,
    arm: str,
    env_arm: object,
    score_one: Callable[..., _CaseResult],
) -> _Collected:
    """field-scene-v1：cases/<题号>/score.json 存原生判定与用量，result.json 是答卷，沙箱根是该目录。

    过程记录传 None，与 ``run_task._postprocess_run`` 一致（该包的证据纪律与流程合规维度因此记未记录）。
    """
    cases_dir = run_dir / "cases"
    scored_cases: dict[str, list[dict[str, Any]]] = {}
    cases: dict[str, _CaseResult] = {}
    pending: list[tuple[Path, dict[str, Any]]] = []
    for score_path in sorted(cases_dir.glob("*/score.json")) if cases_dir.is_dir() else []:
        cid = score_path.parent.name
        scored = json.loads(score_path.read_text(encoding="utf-8"))
        result_path = score_path.parent / "result.json"
        answer = result_path.read_text(encoding="utf-8") if result_path.is_file() else json.dumps(scored, ensure_ascii=False)
        usage = scored.get("usage") if isinstance(scored.get("usage"), dict) else None
        initial = scored.get("measurement") if isinstance(scored.get("measurement"), str) else "valid"
        result = score_one(
            cid=cid,
            answer=answer,
            trace_path=None,
            sandbox_path=score_path.parent,
            native=rt._native_with_usage(scored, usage),
            initial=initial,
            native_flags=scored.get("flags"),
        )
        scored_cases[cid] = result.scores
        cases[cid] = result
        scored["scores"] = result.scores
        scored["arm"] = arm
        scored["env"] = env_arm
        scored["flags"] = result.flags
        pending.append((score_path, scored))

    def flush(meta_sha: str, dimensions: dict[str, dict[str, Any]]) -> None:
        for score_path, scored in pending:
            scored["run_meta_sha256"] = meta_sha
            score_path.write_text(json.dumps(scored, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        rt._update_summary_dimensions(run_dir / SUMMARY_NAMES["field-scene-v1"], dimensions)

    return _Collected(scored_cases=scored_cases, cases=cases, flush=flush)


COLLECTORS = {
    "inference-v1": _collect_inference,
    "pr-lookup-v1": _collect_pr_lookup,
    "expert-qa-v1": _collect_expert_qa,
    "field-scene-v1": _collect_field_scene,
}


def _update_summary_rescore(
    run_dir: Path,
    dataset: str,
    *,
    rescored_from: str,
    rescored_at: str,
    missing_cases: list[str],
    warnings: list[str],
) -> None:
    path = run_dir / SUMMARY_NAMES[dataset]
    summary: dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                summary = loaded
        except (OSError, ValueError):
            summary = {}
    summary["rescore"] = {
        "rescored_from": rescored_from,
        "rescored_at": rescored_at,
        "sandbox_missing_cases": list(missing_cases),
        "warnings": list(warnings),
    }
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def rescore_run(
    source: Path,
    out: Path,
    *,
    task_id: str | None = None,
    pack_dir: Path | None = None,
) -> tuple[int, dict[str, Any] | None]:
    """执行一次重评；返回 ``(退出码, 新目录 run_meta)``。拒绝与错误原因已打印到 stderr。"""
    source = Path(source)
    out = Path(out)
    if not source.is_dir():
        print(f"ERROR: 源运行目录不存在或不是目录：{source}", file=sys.stderr)
        return 2, None
    reason = check_out_dir(source, out)
    if reason is not None:
        print(f"ERROR: {reason}", file=sys.stderr)
        return 2, None
    meta_path = source / "run_meta.json"
    if not meta_path.is_file():
        print(
            f"ERROR: 源运行目录缺 run_meta.json（{meta_path}）；无法承接 kb_digest / strip_set_sha256 / case_ids_sha256 "
            "与原生判定，不能重评。",
            file=sys.stderr,
        )
        return 2, None
    copied = False
    existed_before = False
    missing_cases: list[str] = []
    warnings: list[str] = []
    try:
        source_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if not isinstance(source_meta, dict):
            raise ValueError("run_meta.json 不是 JSON 对象")
        dataset = rt._detect_kind(source, source_meta)
        task = _resolve_task_decl(source_meta, task_id=task_id, pack_dir=pack_dir)
        if task is None:
            raise ValueError(
                f"找不到任务声明（task_id={source_meta.get('task_id')!r} dataset={dataset!r}）；"
                "可用 --task <任务 id> [--pack-dir <包目录>] 指定。"
            )
        decls = [d for d in (task.get("scorers") or []) if isinstance(d, dict)]
        preflight_errors = scorers.preflight_scorers(decls)
        if preflight_errors:
            for err in preflight_errors:
                print(f"ERROR: {err}", file=sys.stderr)
            return 2, None
        recomputed_decls = [d for d in decls if str(d.get("name")) in RECOMPUTED_SCORERS]
        if not recomputed_decls:
            raise ValueError(f"任务 {task.get('id')!r} 没有声明 evidence / compliance / usage 任一评分器，无可重算维度。")
        arm = source_meta.get("arm")
        if not isinstance(arm, str) or not arm:
            raise ValueError("源 run_meta.json 缺 arm，无法确定组别。")
        env_arm = source_meta.get("env_arm")
        if not isinstance(env_arm, dict):
            env_arm = (task.get("env") or {}).get(arm)
        dims_path = source / "dimension_scores.jsonl"
        if not dims_path.is_file():
            raise ValueError(f"源目录缺 dimension_scores.jsonl（{dims_path}）；原生正确性判定无法承接，不能重评。")
        source_dims = rt._load_dimension_scores(source)
        backend_kind = str(source_meta.get("contestant_backend") or "unknown")

        meta: dict[str, Any] = copy.deepcopy(source_meta)
        meta["scorers"] = tasks.scorer_summaries(task)
        meta["task_fingerprint"] = tasks.task_fingerprint(task)
        meta["runner_commit"] = runner.git_head(rt.REPO_ROOT)
        for key in ("kb_digest", "strip_set_sha256", "case_ids_sha256"):
            if key not in source_meta:
                print(f"注意：源 run_meta.json 没有 {key}，新目录同样不写；compare 会按 unknown 拒绝对照。", file=sys.stderr)

        existed_before = _copy_source(source, out)
        copied = True
        run_dir = out.resolve()
        score_one = _make_scorer(
            decls=decls,
            recomputed_decls=recomputed_decls,
            source_dims=source_dims,
            arm=arm,
            meta=meta,
            backend_kind=backend_kind,
        )
        collected = COLLECTORS[dataset](run_dir, arm=arm, env_arm=env_arm, score_one=score_one)
        if not collected.scored_cases:
            raise ValueError(f"源目录里没有 {dataset} 的逐题记录，无可重评的题目。")

        missing_cases = sorted(
            cid for cid, c in collected.cases.items() if c.sandbox_present is False
        )
        warnings = [
            sandbox_warning(cid, collected.cases[cid].sandbox_path) for cid in missing_cases
        ]
        per_case = {cid: c.sandbox_present for cid, c in sorted(collected.cases.items())}
        not_applicable_n = sum(1 for v in per_case.values() if v is None)
        meta["rescored_from"] = str(source.resolve())
        meta["original_run_meta_sha256"] = runner.meta_sha256(source_meta)
        meta["rescored_at"] = runner.now_iso()
        meta["recomputed_dimensions"] = sorted({d for c in collected.cases.values() for d in c.recomputed_dims})
        meta["preserved_dimensions"] = sorted({d for c in collected.cases.values() for d in c.preserved_dims})
        meta["sandbox_present"] = {
            "all_present": not missing_cases,
            "summary": {
                "present": sum(1 for v in per_case.values() if v is True),
                "missing": len(missing_cases),
                "not_applicable": not_applicable_n,
            },
            "per_case": per_case,
        }
        meta_sha = runner.write_run_meta(run_dir, meta)
        dimensions = rt._aggregate_dimensions(collected.scored_cases)
        rt._write_dimension_scores(run_dir, collected.scored_cases, arm=arm, env_arm=env_arm, backend_kind=backend_kind)
        collected.flush(meta_sha, dimensions)
        _update_summary_rescore(
            run_dir,
            dataset,
            rescored_from=meta["rescored_from"],
            rescored_at=meta["rescored_at"],
            missing_cases=missing_cases,
            warnings=warnings,
        )
    except (ValueError, OSError) as exc:
        if copied:
            _discard_partial_output(out, existed_before)
            print(f"ERROR: 重评未完成，已清掉写到 --out-dir 的内容：{exc}", file=sys.stderr)
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 2, None
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2, None

    for warning in warnings:
        print(f"警告：{warning}", file=sys.stderr)
    if missing_cases:
        print(
            f"警告：共 {len(missing_cases)} 题沙箱原件缺失（{', '.join(missing_cases)}），"
            "已写入 run_meta.json 的 sandbox_present 与汇总文件的 rescore.warnings。",
            file=sys.stderr,
        )
    print(
        f"RESCORE_STATUS=DONE out={out} recomputed={meta['recomputed_dimensions']} "
        f"preserved={meta['preserved_dimensions']} sandbox_missing={len(missing_cases)}"
    )
    return 0, meta


def rescore_command(args: argparse.Namespace) -> int:
    """`run_task.py rescore` 子命令入口。"""
    code, _meta = rescore_run(args.source, args.out_dir, task_id=args.task, pack_dir=args.pack_dir)
    return code
