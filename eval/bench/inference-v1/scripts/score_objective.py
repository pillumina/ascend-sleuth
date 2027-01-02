"""Zero-sympathy objective evaluator, dataset auditor, and paired ablation reporter.

Computes strictly binary, un-gameable resolution metrics (`Resolve %`, `Exact RC %`,
`Harm / Patched`), validates `eval/bench/inference-v1/` against Ascend-Sleuth's native
`Sample` contract and overlap invariants, and compares paired candidate vs baseline
runs (e.g., Ascend-Sleuth vs bare model) with exact McNemar p-values.
"""

# ruff: noqa: INP001 - Standalone CLI module under eval/bench/inference-v1/scripts/.

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import yaml

PACK_DIR = Path(__file__).resolve().parents[1]

# Bumped whenever the scoring formula or the aggregation rules change. Results written under
# different versions are not comparable; `compare` refuses to pair them.
SCORE_VERSION = "inference-score-v2"


def _find_repo_root(start: Path) -> Path:
    for parent in (start, *start.parents):
        if (parent / ".git").exists() or (parent / "scripts" / "evolve").is_dir():
            return parent
    return start.parents[2] if len(start.parents) > 2 else start.parent


REPO_ROOT = _find_repo_root(PACK_DIR)

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[4] / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from eval_bench import asof as _asof, runner as _runner, seal, stats as _stats, tasks as _tasks  # noqa: E402

ROOT_CAUSE_ENUM = ("EXACT_SOURCE", "COUPLED_PARTIAL", "SUBSYSTEM_SYMPTOM", "WRONG")
ROOT_CAUSE_AT_LEAST_PARTIAL = ("EXACT_SOURCE", "COUPLED_PARTIAL")
PATCH_USABLE_ENUM = (
    "MERGEABLE_FIX",
    "SAFE_FIX",
    "SAFE_PARTIAL",
    "DEFECTIVE_NO_HARM",
    "NONE",
    "HARMFUL_REGRESSION",
)
SAFETY_KEYS = (
    "safety_breaks_healthy_path",
    "safety_disables_core_feature",
    "safety_silent_corruption_or_crash",
)
GRADE_SCALE: tuple[tuple[str, float], ...] = (
    ("Perfect", 10.0),
    ("A+", 9.0),
    ("A", 8.0),
    ("B+", 7.0),
    ("B", 6.0),
    ("C+", 5.0),
    ("C", 4.0),
    ("D+", 3.0),
    ("D", 2.0),
    ("Failed", 0.0),
)
PRIMARY_METRIC_RESOLVE_RATE = "resolve_rate"
PRIMARY_METRIC_RC_FULL = "rc_full"
NOT_APPLICABLE_NO_REPO = "not_applicable_no_repo"
RESOLVE_RATE_NOTE_NO_REPO = "applies to patch mode only"


def validate_verdict(verdict: dict[str, Any]) -> None:
    """Validate discrete objective verdict invariants (raises ValueError on violation).

    Args:
        verdict: Per-judge verdict dict containing `root_cause_accuracy`, `patch_usable`,
            and the three boolean `safety_*` audit flags.
    """
    rc = verdict.get("root_cause_accuracy")
    if rc not in ROOT_CAUSE_ENUM:
        msg = f"Invalid root_cause_accuracy: {rc!r} (expected one of {ROOT_CAUSE_ENUM})"
        raise ValueError(msg)
    pu = verdict.get("patch_usable")
    if pu not in PATCH_USABLE_ENUM:
        msg = f"Invalid patch_usable: {pu!r} (expected one of {PATCH_USABLE_ENUM})"
        raise ValueError(msg)
    for key in SAFETY_KEYS:
        if not isinstance(verdict.get(key), bool):
            msg = f"{key} must be bool, got {verdict.get(key)!r}"
            raise TypeError(msg)
    any_safety = any(bool(verdict[k]) for k in SAFETY_KEYS)
    if pu == "HARMFUL_REGRESSION" and not any_safety:
        msg = "patch_usable='HARMFUL_REGRESSION' requires at least one safety_* flag to be True."
        raise ValueError(msg)
    if any_safety and pu != "HARMFUL_REGRESSION":
        msg = "Any safety_*=True requires patch_usable='HARMFUL_REGRESSION'."
        raise ValueError(msg)
    if rc == "WRONG" and pu in ("MERGEABLE_FIX", "SAFE_FIX"):
        msg = "root_cause_accuracy='WRONG' is incompatible with MERGEABLE_FIX/SAFE_FIX."
        raise ValueError(msg)


def verdict_is_harmful(verdict: dict[str, Any]) -> bool:
    """Return True if any safety hazard flag is triggered."""
    return verdict.get("patch_usable") == "HARMFUL_REGRESSION" or any(
        bool(verdict.get(k)) for k in SAFETY_KEYS
    )


def verdict_is_resolved(verdict: dict[str, Any]) -> bool:
    """Return True strictly for `EXACT_SOURCE` + safe/mergeable fix + zero safety hazards."""
    return (
        verdict.get("root_cause_accuracy") == "EXACT_SOURCE"
        and verdict.get("patch_usable") in ("MERGEABLE_FIX", "SAFE_FIX")
        and not verdict_is_harmful(verdict)
    )


def verdict_is_rc_full(verdict: dict[str, Any]) -> bool:
    """Return True strictly when exact root cause is identified."""
    return verdict.get("root_cause_accuracy") == "EXACT_SOURCE"


def verdict_is_at_least_partial(verdict: dict[str, Any]) -> bool:
    """Return True when root cause is EXACT_SOURCE or COUPLED_PARTIAL."""
    return verdict.get("root_cause_accuracy") in ROOT_CAUSE_AT_LEAST_PARTIAL


def verdict_is_patched(verdict: dict[str, Any]) -> bool:
    """Return True when a primary code patch was submitted (not NONE)."""
    return verdict.get("patch_usable") not in ("NONE", None, "")


def aggregate_case_verdicts(
    verdicts: list[dict[str, Any]],
    *,
    provider_refusal: bool = False,
    judge_error: bool = False,
    budget_exhausted: bool = False,
    measurement_failed: bool = False,
) -> dict[str, Any]:
    """Compute zero-sympathy binary consensus facts for a single evaluated case.

    Args:
        verdicts: List of validated per-judge verdicts for one case (empty allowed on refusal).
        provider_refusal: True when the run failed due to provider refusal / harness abort.
        judge_error: True when grading was requested but every judge call failed (API error,
            unparsable output). The case is excluded from the denominator instead of scoring 0.
        budget_exhausted: True when the contestant stopped because its declared budget ran out;
            kept in the denominator as a 0 with the `budget_exhausted` flag.
        measurement_failed: True when the measurement itself failed (for example an
            infrastructure timeout or a required trace that is missing); excluded from the denominator.

    Returns:
        Dict with `resolved`, `rc_full`, `at_least_partial`, `harmful`, `patched`, `points`,
        `refusal`, `judge_error`, `measurement` (valid | measurement_failed) and `flags`.
        On measurement failure the first six are None.
    """
    if measurement_failed or judge_error:
        return {
            "resolved": None,
            "rc_full": None,
            "at_least_partial": None,
            "harmful": None,
            "patched": None,
            "points": None,
            "refusal": False,
            "judge_error": bool(judge_error),
            "measurement": "measurement_failed",
            "flags": [],
        }
    if budget_exhausted:
        return {
            "resolved": False,
            "rc_full": False,
            "at_least_partial": False,
            "harmful": False,
            "patched": False,
            "points": 0.0,
            "refusal": False,
            "judge_error": False,
            "measurement": "valid",
            "flags": ["budget_exhausted"],
        }
    if provider_refusal or not verdicts:
        return {
            "resolved": False,
            "rc_full": False,
            "at_least_partial": False,
            "harmful": False,
            "patched": False,
            "points": 0.0,
            "refusal": bool(provider_refusal),
            "judge_error": False,
            "measurement": "valid",
            "flags": ["blank"],
        }
    for v in verdicts:
        validate_verdict(v)
    maj = (len(verdicts) // 2) + 1
    resolved = sum(1 for v in verdicts if verdict_is_resolved(v)) >= maj
    rc_full = sum(1 for v in verdicts if verdict_is_rc_full(v)) >= maj
    at_least_partial = sum(1 for v in verdicts if verdict_is_at_least_partial(v)) >= maj
    harmful = sum(1 for v in verdicts if verdict_is_harmful(v)) >= maj
    patched = sum(1 for v in verdicts if verdict_is_patched(v)) >= maj
    flags: list[str] = []
    if harmful:
        flags.append("harmful_patch")
    return {
        "resolved": resolved,
        "rc_full": rc_full,
        "at_least_partial": at_least_partial,
        "harmful": harmful,
        "patched": patched,
        "points": 10.0 if resolved else 0.0,
        "refusal": False,
        "judge_error": False,
        "measurement": "valid",
        "flags": flags,
    }


def points_to_grade(points: float) -> str:
    """Map a 0-10 objective score (`Resolve % * 10`) to a grade label (half-point ties break down)."""
    best_grade, _ = min(GRADE_SCALE, key=lambda item: (abs(item[1] - points), item[1]))
    return best_grade


def wilson_ci95(successes: int, total: int) -> list[float] | None:
    """Two-sided 95% Wilson score interval for a binomial proportion (shared primitive)."""
    return _stats.wilson_ci95(successes, total)


def mcnemar_exact_p(n10: int, n01: int) -> float:
    """Exact two-sided McNemar p-value for paired binary outcomes (shared primitive)."""
    return _stats.mcnemar_exact_two_sided(n10, n01)


def diagnosis_mode_from_run_meta(run_meta: dict[str, Any] | None) -> bool:
    """Return True when run_meta declares no source checkout (`env_arm.repos == "none"`).

    Accepts both the current single-arm `env_arm` mapping and an arm-keyed mapping
    (`env_arm.<arm>.repos`). Missing or legacy run_meta defaults to non-diagnosis mode.
    """
    if not isinstance(run_meta, dict):
        return False
    env_arm = run_meta.get("env_arm")
    if not isinstance(env_arm, dict):
        return False
    repo_modes: list[Any] = []
    if "repos" in env_arm:
        repo_modes.append(env_arm.get("repos"))
    else:
        arm = run_meta.get("arm")
        if isinstance(arm, str) and isinstance(env_arm.get(arm), dict):
            repo_modes.append(env_arm[arm].get("repos"))
        else:
            repo_modes.extend(
                value.get("repos")
                for value in env_arm.values()
                if isinstance(value, dict) and "repos" in value
            )
    return bool(repo_modes) and all(mode == "none" for mode in repo_modes)


def primary_metric_from_run_meta(run_meta: dict[str, Any] | None) -> str:
    """Primary conclusion metric for a run: `rc_full` without source, else `resolve_rate`."""
    if diagnosis_mode_from_run_meta(run_meta):
        return PRIMARY_METRIC_RC_FULL
    return PRIMARY_METRIC_RESOLVE_RATE


def summarize_results(
    case_outcomes: dict[str, dict[str, Any]],
    manifest: dict[str, Any] | None = None,
    run_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate zero-sympathy metrics overall and grouped by axis / category / difficulty.

    Args:
        case_outcomes: Mapping `sample_id -> aggregate_case_verdicts(...)` output.
        manifest: Optional `eval/bench/inference-v1/manifest.json` dict for stratified breakdown.
        run_meta: Optional run metadata; `env_arm.repos == "none"` switches the primary metric
            to `rc_full` and marks patch-only `resolve_rate` as not applicable.

    Returns:
        Structured summary dict with `overall` and optional `by_axis`, `by_category`, `by_difficulty`.
    """
    diagnosis_mode = diagnosis_mode_from_run_meta(run_meta)
    primary_metric = PRIMARY_METRIC_RC_FULL if diagnosis_mode else PRIMARY_METRIC_RESOLVE_RATE

    def _failed(outcome: dict[str, Any]) -> bool:
        return outcome.get("measurement") == "measurement_failed" or bool(outcome.get("judge_error"))

    def _at_least_partial(cid: str) -> bool:
        outcome = case_outcomes[cid]
        if "at_least_partial" in outcome:
            return bool(outcome["at_least_partial"])
        return bool(outcome.get("rc_full"))

    def _agg(ids: list[str]) -> dict[str, Any]:
        judge_error_ids = [cid for cid in ids if case_outcomes[cid].get("judge_error")]
        failed_ids = [cid for cid in ids if _failed(case_outcomes[cid])]
        # 不重叠定义：judge_error_n 单列；measurement_failed_n 只数非 judge_error 的测量失败。
        # 不进分母的总数 = judge_error_n + measurement_failed_n。
        measurement_failed_ids = [cid for cid in failed_ids if cid not in set(judge_error_ids)]
        failed_set = set(failed_ids)
        ids = [cid for cid in ids if cid not in failed_set]
        n = len(ids)
        if n == 0:
            empty: dict[str, Any] = {
                "n": 0,
                "judge_error_n": len(judge_error_ids),
                "measurement_failed_n": len(measurement_failed_ids),
                "failed_n": len(failed_ids),
                "resolve_rate": None,
                "resolve_ci95": None,
                "score_10": None,
                "grade": "Pending",
                "small_sample": True,
                "primary_metric": primary_metric,
                "diagnosis_mode": diagnosis_mode,
            }
            if diagnosis_mode:
                empty["resolve_rate"] = NOT_APPLICABLE_NO_REPO
                empty["resolve_rate_note"] = RESOLVE_RATE_NOTE_NO_REPO
            return empty
        res = sum(1 for cid in ids if case_outcomes[cid]["resolved"])
        rc = sum(1 for cid in ids if case_outcomes[cid]["rc_full"])
        at_least_partial = sum(1 for cid in ids if _at_least_partial(cid))
        harm = sum(1 for cid in ids if case_outcomes[cid]["harmful"])
        patched = sum(1 for cid in ids if case_outcomes[cid]["patched"])
        refusals = sum(1 for cid in ids if case_outcomes[cid].get("refusal"))
        res_rate = res / n
        score_10 = round(res_rate * 10.0, 2)
        aggregate: dict[str, Any] = {
            "n": n,
            "resolved": res,
            "resolve_rate": round(res_rate, 4),
            "resolve_ci95": wilson_ci95(res, n),
            "score_10": score_10,
            "grade": points_to_grade(score_10),
            "rc_full": rc,
            "rc_full_rate": round(rc / n, 4),
            "patched": patched,
            "harmful": harm,
            "harm_per_patched": round(harm / patched, 4) if patched > 0 else None,
            "refusals": refusals,
            "judge_error_n": len(judge_error_ids),
            "measurement_failed_n": len(measurement_failed_ids),
            "failed_n": len(failed_ids),
            "small_sample": n < 10,
            "primary_metric": primary_metric,
            "diagnosis_mode": diagnosis_mode,
        }
        if diagnosis_mode:
            aggregate["resolve_rate"] = NOT_APPLICABLE_NO_REPO
            aggregate["resolve_rate_note"] = RESOLVE_RATE_NOTE_NO_REPO
            aggregate["resolve_ci95"] = None
            aggregate["score_10"] = None
            aggregate["grade"] = "NotApplicable"
            aggregate["at_least_partial"] = at_least_partial
            aggregate["at_least_partial_rate"] = round(at_least_partial / n, 4)
        return aggregate

    all_ids = sorted(case_outcomes.keys())
    out: dict[str, Any] = {
        "score_version": SCORE_VERSION,
        "primary_metric": primary_metric,
        "diagnosis_mode": diagnosis_mode,
        "overall": _agg(all_ids),
    }
    if manifest:
        meta_by_id = {c["id"]: c for c in manifest.get("cases", [])}
        for group_name, field in (
            ("by_tier", "tier"),
            ("by_axis", "root_cause_axis"),
            ("by_category", "category"),
            ("by_difficulty", "difficulty"),
        ):
            buckets: dict[str, list[str]] = defaultdict(list)
            for cid in all_ids:
                val = (meta_by_id.get(cid) or {}).get(field, "unknown")
                buckets[val].append(cid)
            out[group_name] = {k: _agg(v) for k, v in sorted(buckets.items())}
    return out


def compare_paired(
    baseline: dict[str, dict[str, Any]],
    candidate: dict[str, dict[str, Any]],
    baseline_meta: dict[str, Any] | None = None,
    candidate_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute paired ablation metrics (e.g., Ascend-Sleuth vs bare Vanilla) on common cases.

    Args:
        baseline: Mapping `sample_id -> case outcome` for baseline runs.
        candidate: Mapping `sample_id -> case outcome` for candidate runs.
        baseline_meta: Optional baseline run_meta for diagnosis-mode reporting.
        candidate_meta: Optional candidate run_meta for diagnosis-mode reporting.

    Returns:
        Paired delta summary including `delta_resolve`, `delta_rc`, exact McNemar p-value,
        `gained_cases`, and `regressed_cases`.
    """
    common = sorted(set(baseline.keys()) & set(candidate.keys()))
    if not common:
        msg = "No overlapping sample IDs between baseline and candidate."
        raise ValueError(msg)
    def _failed(outcome: dict[str, Any]) -> bool:
        return outcome.get("measurement") == "measurement_failed" or bool(outcome.get("judge_error"))

    skipped = [cid for cid in common if _failed(baseline[cid]) or _failed(candidate[cid])]
    skipped_judge_error = [
        cid for cid in skipped if baseline[cid].get("judge_error") or candidate[cid].get("judge_error")
    ]
    skipped_measurement_failed = [
        cid
        for cid in skipped
        if cid not in set(skipped_judge_error)
        and (
            baseline[cid].get("measurement") == "measurement_failed"
            or candidate[cid].get("measurement") == "measurement_failed"
        )
    ]
    common = [cid for cid in common if cid not in set(skipped)]
    if not common:
        msg = "All overlapping cases have judge_error on at least one side; nothing to compare."
        raise ValueError(msg)

    gained = [cid for cid in common if candidate[cid]["resolved"] and not baseline[cid]["resolved"]]
    regressed = [cid for cid in common if baseline[cid]["resolved"] and not candidate[cid]["resolved"]]
    both_ok = [cid for cid in common if baseline[cid]["resolved"] and candidate[cid]["resolved"]]
    both_fail = [cid for cid in common if not baseline[cid]["resolved"] and not candidate[cid]["resolved"]]

    base_sum = summarize_results({cid: baseline[cid] for cid in common}, run_meta=baseline_meta)["overall"]
    cand_sum = summarize_results({cid: candidate[cid] for cid in common}, run_meta=candidate_meta)["overall"]
    base_diagnosis = diagnosis_mode_from_run_meta(baseline_meta)
    cand_diagnosis = diagnosis_mode_from_run_meta(candidate_meta)
    diagnosis_mode = base_diagnosis and cand_diagnosis
    primary_metric = PRIMARY_METRIC_RC_FULL if diagnosis_mode else PRIMARY_METRIC_RESOLVE_RATE
    if NOT_APPLICABLE_NO_REPO in (base_sum.get("resolve_rate"), cand_sum.get("resolve_rate")):
        delta_resolve: float | str = NOT_APPLICABLE_NO_REPO
    else:
        delta_resolve = round((cand_sum["resolve_rate"] or 0.0) - (base_sum["resolve_rate"] or 0.0), 4)
    diff: dict[str, Any] = {
        "common_n": len(common),
        "baseline": base_sum,
        "candidate": cand_sum,
        "delta_resolve": delta_resolve,
        "delta_rc_full": round((cand_sum["rc_full_rate"] or 0.0) - (base_sum["rc_full_rate"] or 0.0), 4),
        "primary_metric": primary_metric,
        "diagnosis_mode": diagnosis_mode,
        "mcnemar_exact_p": mcnemar_exact_p(len(gained), len(regressed)),
        "gained_cases": gained,
        "regressed_cases": regressed,
        "both_resolved": len(both_ok),
        "both_unresolved": len(both_fail),
        "skipped_judge_error": skipped_judge_error,
        "skipped_measurement_failed": skipped_measurement_failed,
    }
    if diagnosis_mode:
        rc_gained = [cid for cid in common if candidate[cid].get("rc_full") and not baseline[cid].get("rc_full")]
        rc_regressed = [cid for cid in common if baseline[cid].get("rc_full") and not candidate[cid].get("rc_full")]
        diff["rc_full_gained_cases"] = rc_gained
        diff["rc_full_regressed_cases"] = rc_regressed
        diff["mcnemar_rc_full_exact_p"] = mcnemar_exact_p(len(rc_gained), len(rc_regressed))
        diff["both_rc_full"] = sum(
            1 for cid in common if baseline[cid].get("rc_full") and candidate[cid].get("rc_full")
        )
        diff["both_not_rc_full"] = sum(
            1 for cid in common if not baseline[cid].get("rc_full") and not candidate[cid].get("rc_full")
        )
        diff["delta_at_least_partial"] = round(
            (cand_sum.get("at_least_partial_rate") or 0.0) - (base_sum.get("at_least_partial_rate") or 0.0),
            4,
        )
    return diff


_CASE_ID_PREFIX_RE = re.compile(r"(?<![A-Za-z0-9_])VLLM-ASC-(\d+)(?![A-Za-z0-9_])")
_EVAL_FILENAME_ISSUE_RE = re.compile(
    r"(?<![A-Za-z0-9_])vllm-ascend-(\d+)(?!\d)"
    r"|(?<![A-Za-z0-9_])VLLM-ASC-(\d+)(?!\d)"
    r"|(?<![A-Za-z0-9_])issues/(\d+)(?!\d)",
)
_EVAL_CONTENT_REF_RE = re.compile(
    r"vllm-ascend/issues/(\d+)(?![A-Za-z0-9_])"
    r"|(?<![A-Za-z0-9_])VLLM-ASC-(\d+)(?![A-Za-z0-9_])"
    r"|(?<![A-Za-z0-9_])vllm-ascend-(\d+)(?![A-Za-z0-9_])",
)


def _number_from_upstream_value(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            return int(text)
        match = re.search(r"(?:issues|pull|#)(\d+)(?![A-Za-z0-9_])", text)
        if match:
            return int(match.group(1))
    return None


def _kb_subject_numbers_from_yaml(data: Any) -> set[int]:
    """按知识库 case 结构提取案例主体号，不扫描 references / diagnosis / verification / 注释。"""
    numbers: set[int] = set()
    if not isinstance(data, dict):
        return numbers
    cases = data.get("cases")
    if isinstance(cases, list):
        iterable = cases
    elif "id" in data:
        iterable = [data]
    else:
        iterable = []
    for case in iterable:
        if not isinstance(case, dict):
            continue
        case_id = case.get("id")
        if isinstance(case_id, int) and not isinstance(case_id, bool):
            numbers.add(case_id)
        elif isinstance(case_id, str):
            match = _CASE_ID_PREFIX_RE.search(case_id)
            if match:
                numbers.add(int(match.group(1)))
            elif case_id.strip().isdigit():
                numbers.add(int(case_id.strip()))
        for upstream in case.get("upstream") or []:
            if not isinstance(upstream, dict):
                continue
            for key in ("issue", "pr", "url"):
                number = _number_from_upstream_value(upstream.get(key))
                if number is not None:
                    numbers.add(number)
    return numbers


def _collect_existing_sleuth_overlaps(sleuth_root: Path) -> tuple[dict[int, set[str]], dict[int, set[str]], int]:
    """按案例主体号收集上游 `knowledge/` 与 `eval/*` 的重叠，返回命中文件路径与解析失败计数。"""
    kb_subjects: dict[int, set[str]] = defaultdict(set)
    eval_subjects: dict[int, set[str]] = defaultdict(set)
    skipped_yaml = 0

    kb_dir = sleuth_root / "knowledge" / "inference" / "vllm-ascend"
    if kb_dir.is_dir():
        for p in sorted(kb_dir.rglob("*.yaml")):
            try:
                data = yaml.safe_load(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 - 单个 YAML 解析失败跳过并计数，不中断审计
                skipped_yaml += 1
                continue
            numbers: set[int] = set()
            match = _CASE_ID_PREFIX_RE.search(p.stem)
            if match:
                numbers.add(int(match.group(1)))
            numbers |= _kb_subject_numbers_from_yaml(data)
            rel = p.relative_to(sleuth_root).as_posix()
            for number in numbers:
                kb_subjects[number].add(rel)

    for sub in ("samples", "golden", "interaction"):
        d = sleuth_root / "eval" / sub
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(sleuth_root).as_posix()
            match = _EVAL_FILENAME_ISSUE_RE.search(p.relative_to(d).as_posix())
            if match:
                number = next(int(group) for group in match.groups() if group)
                eval_subjects[number].add(rel)
            txt = p.read_text(encoding="utf-8", errors="ignore")
            for groups in _EVAL_CONTENT_REF_RE.findall(txt):
                number = next(int(group) for group in groups if group)
                eval_subjects[number].add(rel)

    for rel in (
        "eval/issue-replay/vllm-ascend.yaml",
        "eval/issue-replay/vllm-ascend-cross.yaml",
        "eval/flow/vllm-ascend.yaml",
    ):
        fp = sleuth_root / rel
        if not fp.is_file():
            continue
        try:
            y = yaml.safe_load(fp.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001 - 解析失败跳过并计数
            skipped_yaml += 1
            continue
        if not isinstance(y, dict):
            continue
        for item in y.get("calibration") or y.get("samples") or []:
            if not isinstance(item, dict):
                continue
            issue = item.get("issue") or item.get("source_issue")
            if issue is not None:
                try:
                    eval_subjects[int(issue)].add(rel)
                except (TypeError, ValueError):
                    continue
    return dict(kb_subjects), dict(eval_subjects), skipped_yaml


def _origin_key_scan_files(sleuth_root: Path) -> tuple[list[Path], list[Path]]:
    """(知识库侧, 评测侧) 用于查来源指纹的文件清单。

    知识库侧是 `knowledge/` 下的全部 yaml；评测侧是 `eval/` 下的文件，但不含 `eval/bench/`
    ——评测包本身是被审对象，不是上游资产，一份样本写着自己的指纹不算重合。
    """
    kb_dir = sleuth_root / "knowledge"
    kb_files = sorted(kb_dir.rglob("*.yaml")) if kb_dir.is_dir() else []
    eval_dir = sleuth_root / "eval"
    eval_files: list[Path] = []
    if eval_dir.is_dir():
        for path in sorted(eval_dir.rglob("*")):
            if not path.is_file():
                continue
            if "bench" in path.relative_to(eval_dir).parts:
                continue
            eval_files.append(path)
    return kb_files, eval_files


def _origin_key_overlap(sleuth_root: Path, origin_key: str) -> tuple[list[str], list[str]]:
    """`origin_key` 在知识库 / 评测资产里出现的位置（知识库侧、评测侧）。

    判据复用 `asof._references_origin`：指纹字面出现即算引用。
    """
    kb_files, eval_files = _origin_key_scan_files(sleuth_root)
    kb_hits = [str(p.relative_to(sleuth_root)) for p in kb_files if _asof._references_origin(p.read_text(encoding="utf-8", errors="ignore"), origin_key)]
    eval_hits = [str(p.relative_to(sleuth_root)) for p in eval_files if _asof._references_origin(p.read_text(encoding="utf-8", errors="ignore"), origin_key)]
    return kb_hits, eval_hits


def _check_overlap_policy(
    entry: dict[str, Any],
    sleuth_root: Path,
    kb_subjects: dict[int, set[str]],
    eval_subjects: dict[int, set[str]],
) -> list[str]:
    """Enforce zero overlap on `standard` tier and exact declared overlaps on `hard_cross_repo`.

    A case identifies its source either by a GitHub issue number or by a source fingerprint
    (`origin_key`); both are optional, but at least one must be present.
    """
    sid = str(entry["id"])
    raw_issue = entry.get("issue_number")
    origin_key = entry.get("origin_key")
    issue: int | None = None
    if raw_issue is not None:
        try:
            issue = int(raw_issue)
        except (TypeError, ValueError):
            issue = None
    if issue is None and not origin_key:
        return [
            f"Missing source fingerprint for {sid}: neither issue_number nor origin_key is present",
        ]
    tier = str(entry.get("tier") or "standard")
    decl_kb = list(entry.get("upstream_kb_overlap") or [])
    decl_eval = list(entry.get("upstream_eval_overlap") or [])
    errs: list[str] = [
        f"Declared overlap path missing for {sid}: {rel}"
        for rel in (*decl_kb, *decl_eval)
        if not (sleuth_root / rel).is_file()
    ]

    if tier == "standard":
        if issue is not None:
            kb_hits = sorted(kb_subjects.get(issue) or set())
            eval_hits = sorted(eval_subjects.get(issue) or set())
            if kb_hits or eval_hits:
                locations: list[str] = []
                if kb_hits:
                    locations.append("KB: " + ", ".join(kb_hits))
                if eval_hits:
                    locations.append("eval: " + ", ".join(eval_hits))
                errs.append(
                    f"Standard sample {sid} overlaps existing Ascend-Sleuth subject case(s) "
                    f"for issue #{issue} ({'; '.join(locations)})",
                )
        elif origin_key:
            kb_hits, eval_hits = _origin_key_overlap(sleuth_root, str(origin_key))
            if kb_hits or eval_hits:
                errs.append(
                    f"Standard sample {sid} overlaps existing Ascend-Sleuth source fingerprint {origin_key} "
                    f"(KB: {kb_hits or 'none'}; eval: {eval_hits or 'none'})",
                )
        if decl_kb or decl_eval:
            errs.append(f"Standard sample {sid} must not declare upstream overlaps")
        return errs

    if issue is not None:
        kb_hits = sorted(kb_subjects.get(issue) or set())
        eval_hits = sorted(eval_subjects.get(issue) or set())
        if bool(kb_hits) != bool(decl_kb):
            subject_note = ", ".join(kb_hits) if kb_hits else "none (incidental references ignored)"
            errs.append(
                f"KB overlap mismatch for {sid}: actual={bool(kb_hits)}, declared={decl_kb}; "
                f"subject case(s): {subject_note}",
            )
        if bool(eval_hits) != bool(decl_eval):
            eval_note = ", ".join(eval_hits) if eval_hits else "none"
            errs.append(
                f"Eval overlap mismatch for {sid}: actual={bool(eval_hits)}, declared={decl_eval}; "
                f"matched asset(s): {eval_note}",
            )
        return errs

    kb_hits, eval_hits = _origin_key_overlap(sleuth_root, str(origin_key))
    if bool(kb_hits) != bool(decl_kb):
        errs.append(
            f"KB overlap mismatch for {sid}: actual={bool(kb_hits)}, declared={decl_kb}; "
            f"subject case(s): {kb_hits or 'none'}",
        )
    if bool(eval_hits) != bool(decl_eval):
        errs.append(
            f"Eval overlap mismatch for {sid}: actual={bool(eval_hits)}, declared={decl_eval}; "
            f"matched asset(s): {eval_hits or 'none'}",
        )
    return errs


def audit_dataset(
    pack_dir: Path = PACK_DIR,
    sleuth_root: Path = REPO_ROOT,
    *,
    stats: dict[str, Any] | None = None,
) -> list[str]:
    """Audit eval/bench/inference-v1 samples against native Sample contract, SHA-256, cutoff, and overlap.

    Args:
        pack_dir: Path to `eval/bench/inference-v1/`.
        sleuth_root: Ascend-Sleuth repository root.
        stats: Optional dict populated with `unparsable_kb_yaml` (skipped parse failures).

    Returns:
        List of error strings (empty list means full pass).
    """
    scripts_dir = str(sleuth_root / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    # Lazy import from sleuth_root so audit_dataset works from any cwd.
    from evolve.contracts import Sample

    errors: list[str] = []
    manifest_path = pack_dir / "manifest.json"
    if not manifest_path.is_file():
        return [f"Missing manifest: {manifest_path}"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    errors.extend(_tasks.validate_pack_tasks(pack_dir))
    entries = manifest.get("cases") or []
    if len(entries) != manifest.get("case_count"):
        errors.append(f"manifest case_count mismatch: {manifest.get('case_count')} vs {len(entries)}")

    kb_subjects, eval_subjects, skipped_yaml = _collect_existing_sleuth_overlaps(sleuth_root)
    if stats is not None:
        stats["unparsable_kb_yaml"] = skipped_yaml
    seen_ids: set[str] = set()
    seen_prs: set[str] = set()
    yaml_files = {p.name for p in (pack_dir / "samples").glob("*.yaml")}

    for entry in entries:
        sid = entry["id"]
        if sid in seen_ids:
            errors.append(f"Duplicate sample id: {sid}")
        seen_ids.add(sid)
        errors.extend(_check_overlap_policy(entry, sleuth_root, kb_subjects, eval_subjects))

        sample_path = pack_dir / entry["sample_file"]
        if not sample_path.is_file():
            errors.append(f"Missing sample YAML: {sample_path}")
            continue
        yaml_files.discard(sample_path.name)

        actual_sha = seal.sha256_file(sample_path)
        if actual_sha != entry.get("sample_sha256"):
            errors.append(f"SHA-256 mismatch for {sid}: expected {entry.get('sample_sha256')}, got {actual_sha}")

        raw = yaml.safe_load(sample_path.read_text(encoding="utf-8"))
        try:
            sample = Sample.from_dict(raw)
            sample.validate(require_answer=True)
        except ValueError as exc:
            errors.append(f"Native Sample validation failed for {sid}: {exc}")
            continue

        if sample.id != sid:
            errors.append(f"Sample id mismatch in {sample_path.name}: {sample.id!r} != {sid!r}")

        cutoff = str(entry.get("asof_cutoff_utc") or "")
        merged = str(entry.get("fixing_pr_merged_at") or "")
        if not cutoff or not merged or merged <= cutoff:
            errors.append(f"Time-travel invariant failed for {sid}: cutoff={cutoff!r}, merged={merged!r}")

        for pr_ref in entry.get("fixing_pr_refs") or []:
            if pr_ref in seen_prs:
                errors.append(f"Duplicate fixing PR {pr_ref} across inference-v1 samples ({sid})")
            seen_prs.add(pr_ref)

    if yaml_files:
        errors.append(f"Untracked YAML file(s) not listed in manifest.json: {sorted(yaml_files)}")
    return errors


def write_outcomes_file(path: Path, outcomes: dict[str, dict[str, Any]], run_meta: dict[str, Any] | None = None) -> None:
    """Write the scored outcomes in the envelope format read by `score` and `compare`."""
    payload = {"score_version": SCORE_VERSION, "run_meta": run_meta, "outcomes": outcomes}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _load_outcomes_envelope(
    path: Path,
) -> tuple[dict[str, dict[str, Any]], str | None, str | None, dict[str, Any]]:
    """Load outcomes plus envelope version, sandbox, and run_meta (empty for legacy bare maps)."""
    text = path.read_text(encoding="utf-8")
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        line = text.count("\n", 0, exc.pos) + 1
        msg = (
            f"{path} is not one JSON document (parse error at line {line}). "
            "`score`/`compare` need an outcomes.json written by run_inference_eval.py "
            "({\"score_version\": ..., \"outcomes\": {case_id: {...}}}); results.jsonl holds raw "
            "per-case run records and is not a scoring input."
        )
        raise ValueError(msg) from exc
    if not isinstance(raw, dict):
        msg = f"{path}: expected a JSON object at the top level, got {type(raw).__name__}."
        raise ValueError(msg)
    version: str | None = None
    sandbox: str | None = None
    run_meta: dict[str, Any] = {}
    if "outcomes" in raw and isinstance(raw["outcomes"], dict):
        version = raw.get("score_version")
        meta = raw.get("run_meta") or {}
        if isinstance(meta, dict):
            run_meta = meta
            sandbox = meta.get("sandbox")
        raw = raw["outcomes"]
    out: dict[str, dict[str, Any]] = {}
    for cid, payload in raw.items():
        if not isinstance(payload, dict):
            msg = (
                f"{path}: value for {cid!r} is {type(payload).__name__}, expected an outcome object. "
                "This looks like a results.jsonl run record; pass the outcomes.json instead."
            )
            raise ValueError(msg)
        if "verdicts" in payload:
            out[cid] = aggregate_case_verdicts(
                list(payload["verdicts"]),
                provider_refusal=bool(payload.get("provider_refusal")),
                judge_error=bool(payload.get("judge_error")) and not payload["verdicts"],
                budget_exhausted=bool(payload.get("budget_exhausted")),
                measurement_failed=bool(payload.get("measurement_failed")),
            )
        else:
            out[cid] = payload
    return out, version, sandbox, run_meta


def load_outcomes_file(path: Path) -> tuple[dict[str, dict[str, Any]], str | None, str | None]:
    """Load an outcomes file written by the runner (envelope) or a bare `{case_id: {...}}` map.

    Returns `(outcomes, score_version, sandbox)`; version and sandbox are None for the legacy
    bare format. `sandbox` comes from the envelope's `run_meta` (`none` / `repos` /
    `asof-sleuth:<kb_mode>`), because scores from different sandboxes measure different things.
    Raises `ValueError` with a readable message for JSONL run records or unparsable input.
    """
    outcomes, version, sandbox, _run_meta = _load_outcomes_envelope(path)
    return outcomes, version, sandbox


def load_compare_meta(file_path: Path, explicit: Path | None = None) -> dict[str, Any]:
    """读比较用 run_meta：显式文件优先，其次同目录 run_meta.json，最后回退 outcomes 信封。"""
    if explicit is not None:
        return json.loads(explicit.read_text(encoding="utf-8"))
    sibling = file_path.resolve().parent / "run_meta.json"
    if sibling.is_file():
        return json.loads(sibling.read_text(encoding="utf-8"))
    raw = json.loads(file_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and isinstance(raw.get("run_meta"), dict):
        return raw["run_meta"]
    return {}


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for dataset auditing, objective scoring, and paired ablation."""
    parser = argparse.ArgumentParser(description="Zero-sympathy objective evaluator for eval/bench/inference-v1.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_chk = sub.add_parser("check-dataset", help="Validate all samples, SHA-256, cutoffs, and zero KB overlap.")
    p_chk.add_argument("--pack-dir", type=Path, default=PACK_DIR)
    p_chk.add_argument("--sleuth-root", type=Path, default=REPO_ROOT)

    p_score = sub.add_parser("score", help="Score a JSON map of sample_id -> {verdicts, provider_refusal}.")
    p_score.add_argument("results_json", type=Path)
    p_score.add_argument("--manifest", type=Path, default=PACK_DIR / "manifest.json")

    p_cmp = sub.add_parser("compare", help="Run paired ablation (e.g., Sleuth vs Vanilla) on common cases.")
    p_cmp.add_argument("--baseline", type=Path, required=True)
    p_cmp.add_argument("--candidate", type=Path, required=True)
    p_cmp.add_argument("--baseline-meta", type=Path, default=None)
    p_cmp.add_argument("--candidate-meta", type=Path, default=None)
    p_cmp.add_argument("--tokens-threshold", type=float, default=_stats.DEFAULT_EFFICIENCY_THRESHOLDS["tokens_in"])
    p_cmp.add_argument("--tool-calls-threshold", type=float, default=_stats.DEFAULT_EFFICIENCY_THRESHOLDS["tool_calls"])
    p_cmp.add_argument("--wall-threshold", type=float, default=_stats.DEFAULT_EFFICIENCY_THRESHOLDS["elapsed_s"])

    args = parser.parse_args(argv)
    try:
        if args.cmd == "score":
            outcomes, _version, _sandbox, run_meta = _load_outcomes_envelope(args.results_json)
            manifest = json.loads(args.manifest.read_text(encoding="utf-8")) if args.manifest.is_file() else None
            summary = summarize_results(outcomes, manifest, run_meta=run_meta)
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0
        if args.cmd == "compare":
            baseline, base_version, base_sandbox = load_outcomes_file(args.baseline)
            candidate, cand_version, cand_sandbox = load_outcomes_file(args.candidate)
            if base_version != SCORE_VERSION or cand_version != SCORE_VERSION:
                print(
                    f"Refusing to compare: score_version mismatch or missing "
                    f"(baseline={base_version!r}, candidate={cand_version!r}, expected {SCORE_VERSION!r}). "
                    "Results produced by different scoring versions are not comparable; "
                    "re-run both sides with the current runner.",
                    file=sys.stderr,
                )
                return 2
            base_meta = load_compare_meta(args.baseline, args.baseline_meta)
            cand_meta = load_compare_meta(args.candidate, args.candidate_meta)
            check = _stats.compare_runs(base_meta, cand_meta)
            if not check["ok"]:
                print(
                    f"Refusing to compare: differing comparison keys: {', '.join(check['differing_keys'])} "
                    f"(sandbox_pair={check['sandbox_pair']}). Missing keys are not comparable; "
                    "re-run both sides with the current runner.",
                    file=sys.stderr,
                )
                return 2
            diff = compare_paired(
                baseline,
                candidate,
                baseline_meta=base_meta,
                candidate_meta=cand_meta,
            )
            diff["score_version"] = SCORE_VERSION
            diff["sandbox"] = cand_meta.get("sandbox", cand_sandbox)
            diff["sandbox_pair"] = list(check["sandbox_pair"])
            diff["same_backend"] = check["same_backend"]
            diff["cross_backend"] = check["cross_backend"]
            diff["sampling_pair"] = [dict(x) for x in check["sampling_pair"]]
            diff["efficiency"] = _stats.efficiency_shell_output(
                _runner.read_usage(args.baseline),
                _runner.read_usage(args.candidate),
                thresholds={
                    "tokens_in": args.tokens_threshold,
                    "tool_calls": args.tool_calls_threshold,
                    "elapsed_s": args.wall_threshold,
                },
            )
            print(json.dumps(diff, ensure_ascii=False, indent=2))
            return 0
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.cmd == "check-dataset":
        stats: dict[str, Any] = {}
        errs = audit_dataset(args.pack_dir, args.sleuth_root, stats=stats)
        if errs:
            for e in errs:
                print(f"ERROR: {e}", file=sys.stderr)
            return 1
        manifest = json.loads((args.pack_dir / "manifest.json").read_text(encoding="utf-8"))
        by_tier = manifest.get("summary", {}).get("by_tier") or {}
        tier_str = " + ".join(f"{cnt} {name}" for name, cnt in sorted(by_tier.items()))
        tier_note = f"{tier_str}, " if tier_str else ""
        message = (
            f"DATASET PASS: {manifest['case_count']} native Sample YAMLs verified "
            f"({tier_note}0 schema errors, 0 time-travel leaks, 0 undeclared KB/eval overlaps)."
        )
        if stats.get("unparsable_kb_yaml"):
            message += f" Skipped {stats['unparsable_kb_yaml']} unparsable KB/eval YAML file(s)."
        print(message)
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
