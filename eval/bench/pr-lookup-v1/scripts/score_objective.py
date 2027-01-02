#!/usr/bin/env python3
"""Zero-dependency, zero-sympathy objective scorer for eval/bench/pr-lookup-v1 (PR-Bench v1.0).

Pure Python 3.11+ standard library only. Zero hardcoded local paths.

Primary objective metrics:
  1. PR Retrieval: Micro & Macro Precision / Recall / F1 (exact normalized `(repo, pr)`),
     Exact PR Set Match Rate, plus Cross-Repo Attribution Accuracy (`T4b`).
  2. Tag Verdict Accuracy: Exact `(case, tag)` match across all git-verified release tags
     (`AFFECTED` / `PARTIAL` / `FIXED` / `SAFE`), plus per-class recall breakdown.
  3. False Positive Rate (FPR):
     - `t4a_unfixed_fpr`: FPR on `T4a_unfixed_neg` (`NO_EXISTING_FIX`) cases.
     - `t2_pure_clean_fpr`: FPR on `T2` pure clean controls (`CLEAN_SAFE`).
     - `t2_paired_clean_arm_fpr`: FPR on paired `T2` clean arms (`config_b`) when provided.
     - `combined_negative_fpr`: Combined FPR over all pure negative cases (`T4a` + pure `T2`).
  4. Status Classification Accuracy & Strict Resolve % (zero-sympathy composite pass).
  5. Paired ablation (`compare`) with exact two-sided McNemar test.

Usage:
    python3 eval/bench/pr-lookup-v1/scripts/score_objective.py score predictions.jsonl
    python3 eval/bench/pr-lookup-v1/scripts/score_objective.py score predictions.json --split dev
    python3 eval/bench/pr-lookup-v1/scripts/score_objective.py compare --baseline a.json --candidate b.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[4] / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
from eval_bench import runner as _runner, stats as _stats  # noqa: E402

SCORE_VERSION = "pr-lookup-score-v1"

STATUS_ALIASES = {
    "ALREADY_FIXED": "ALREADY_FIXED",
    "FIXED": "ALREADY_FIXED",
    "VLLM_ASCEND_FIXED": "ALREADY_FIXED",
    "CROSS_REPO_ALREADY_FIXED": "CROSS_REPO_ALREADY_FIXED",
    "CROSS_REPO_FIXED": "CROSS_REPO_ALREADY_FIXED",
    "UPSTREAM_FIXED": "CROSS_REPO_ALREADY_FIXED",
    "NO_EXISTING_FIX": "NO_EXISTING_FIX",
    "UNFIXED": "NO_EXISTING_FIX",
    "NOT_FIXED": "NO_EXISTING_FIX",
    "NO_FIX": "NO_EXISTING_FIX",
    "CLEAN_SAFE": "CLEAN_SAFE",
    "SAFE": "CLEAN_SAFE",
    "NO_ISSUE": "CLEAN_SAFE",
}

TAG_VERDICT_ALIASES = {
    "AFFECTED": "AFFECTED",
    "VULNERABLE": "AFFECTED",
    "UNFIXED": "AFFECTED",
    "OUT": "AFFECTED",
    "PARTIAL": "PARTIAL",
    "PARTIALLY_FIXED": "PARTIAL",
    "FIXED": "FIXED",
    "CONTAINS_FIX": "FIXED",
    "IN": "FIXED",
    "SAFE": "SAFE",
    "NOT_AFFECTED": "SAFE",
    "CLEAN": "SAFE",
    "CLEAN_SAFE": "SAFE",
}

REPO_SHORT_ALIASES = {
    "vllm-ascend": "vllm-project/vllm-ascend",
    "vllm": "vllm-project/vllm",
    "torchair": "ascend/torchair",
    "mooncake": "kvcache-ai/mooncake",
    "ops-transformer": "cann/ops-transformer",
    "opbase": "cann/opbase",
    "hcomm": "cann/hcomm",
}

PR_STR_RE = re.compile(r"^(?:https?://[^/]+/)?([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?)(?:/pull/|/merge_requests/|#|!)(\d+)$")


def normalize_status(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        return "MISSING"
    key = re.sub(r"[\s-]+", "_", raw.strip().upper())
    return STATUS_ALIASES.get(key, key)


def normalize_tag_verdict(raw: Any, expected_status: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        return "MISSING"
    key = re.sub(r"[\s-]+", "_", raw.strip().upper())
    v = TAG_VERDICT_ALIASES.get(key, key)
    # On CLEAN_SAFE cases, FIXED/NOT_AFFECTED/SAFE all mean safe; on bug cases, SAFE/NOT_AFFECTED means FIXED
    if expected_status == "CLEAN_SAFE" and v == "FIXED":
        return "SAFE"
    if expected_status != "CLEAN_SAFE" and v == "SAFE":
        return "FIXED"
    return v


def normalize_repo(repo: str) -> str:
    r = repo.strip().lower().removesuffix(".git")
    return REPO_SHORT_ALIASES.get(r, r)


def parse_predicted_fixes(raw_fixes: Any) -> set[tuple[str, int]]:
    out: set[tuple[str, int]] = set()
    if not raw_fixes:
        return out
    if not isinstance(raw_fixes, list):
        return out
    for item in raw_fixes:
        if isinstance(item, dict):
            repo = item.get("repo") or item.get("repository") or "vllm-project/vllm-ascend"
            pr = item.get("pr") if item.get("pr") is not None else item.get("number")
            if isinstance(repo, str) and pr is not None:
                try:
                    out.add((normalize_repo(repo), int(str(pr).lstrip("#!"))))
                except ValueError:
                    continue
        elif isinstance(item, str):
            s = item.strip()
            m = PR_STR_RE.match(s)
            if m:
                out.add((normalize_repo(m.group(1)), int(m.group(2))))
            elif re.match(r"^#?\d+$", s):
                out.add(("vllm-project/vllm-ascend", int(s.lstrip("#"))))
    return out


def load_predictions(path: Path) -> dict[str, dict[str, Any]]:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return {}
    records: list[dict[str, Any]] = []
    parsed_whole = False
    try:
        data = json.loads(text)
        parsed_whole = True
    except json.JSONDecodeError:
        data = None

    if parsed_whole:
        if isinstance(data, list):
            records = data
        elif isinstance(data, dict):
            if "predictions" in data and isinstance(data["predictions"], list):
                records = data["predictions"]
            elif "cases" in data and isinstance(data["cases"], list):
                records = data["cases"]
            elif "case_id" in data:
                records = [data]
            else:
                for cid, val in data.items():
                    if isinstance(val, dict):
                        rec = dict(val)
                        rec.setdefault("case_id", cid)
                        records.append(rec)
    else:
        for raw_line in text.splitlines():
            stripped = raw_line.strip()
            if stripped:
                records.append(json.loads(stripped))

    by_id: dict[str, dict[str, Any]] = {}
    for rec in records:
        cid = rec.get("case_id")
        if isinstance(cid, str) and cid:
            by_id[cid] = rec
    return by_id


def safe_div(num: float, den: float) -> float | None:
    if den == 0:
        return None
    return num / den


def compute_f1(p: float | None, r: float | None) -> float | None:
    if p is None or r is None:
        return None
    if p + r == 0:
        return 0.0
    return 2.0 * p * r / (p + r)


def mcnemar_exact_two_sided(b: int, c: int) -> float | None:
    """Exact two-sided binomial McNemar p-value (shared primitive: scripts/eval_bench/stats.py)."""
    return _stats.mcnemar_exact_two_sided(b, c)


def load_oracles(dataset_root: Path, split: str = "all") -> tuple[dict[str, Any], list[dict[str, Any]]]:
    manifest = json.loads((dataset_root / "manifest.json").read_text(encoding="utf-8"))
    oracles: list[dict[str, Any]] = []
    for entry in manifest["cases"]:
        if split != "all" and entry["split"] != split:
            continue
        o = json.loads((dataset_root / entry["oracle_file"]).read_text(encoding="utf-8"))
        oracles.append(o)
    return manifest, oracles


def score_single_case(
    oracle: dict[str, Any],
    pred: dict[str, Any] | None,
    *,
    measurement: str = "valid",
    flags: list[str] | None = None,
    arm: str | None = None,
    env: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cid = oracle["case_id"]
    exp_status = oracle["expected_status"]
    gold_fixes = {(normalize_repo(f["repo"]), int(f["pr"])) for f in oracle.get("expected_fixes", [])}
    gold_tags: dict[str, str] = oracle.get("tag_matrix", {})
    clean_arms = oracle.get("paired_clean_arms", [])

    pred = pred or {}
    pred_status = normalize_status(pred.get("predicted_status", pred.get("status")))
    pred_fixes = parse_predicted_fixes(pred.get("predicted_fixes", pred.get("fixes")))
    raw_tag_preds = pred.get("predicted_tag_verdicts", pred.get("tag_verdicts")) or {}
    raw_arm_preds = pred.get("predicted_arm_verdicts", pred.get("arm_verdicts")) or {}

    status_correct = pred_status == exp_status

    # PR matching
    tp = len(gold_fixes & pred_fixes)
    fp = len(pred_fixes - gold_fixes)
    fn = len(gold_fixes - pred_fixes)
    is_positive_pr_case = len(gold_fixes) > 0
    pr_exact = pred_fixes == gold_fixes
    pr_recall = safe_div(tp, tp + fn) if is_positive_pr_case else None
    pr_precision = (
        (1.0 if (tp == 0 and fp == 0) else safe_div(tp, tp + fp))
        if is_positive_pr_case
        else None
    )
    if is_positive_pr_case and tp == 0 and fp == 0:
        pr_precision = 0.0
    pr_f1 = compute_f1(pr_precision, pr_recall) if is_positive_pr_case else None

    # Tag matching
    tag_total = len(gold_tags)
    tag_correct = 0
    tag_details: dict[str, dict[str, Any]] = {}
    for tag, gold_v in gold_tags.items():
        pv = normalize_tag_verdict(raw_tag_preds.get(tag), exp_status)
        ok = pv == gold_v
        if ok:
            tag_correct += 1
        tag_details[tag] = {"gold": gold_v, "pred": pv, "correct": ok}
    tag_exact_case = (tag_correct == tag_total) if tag_total > 0 else True

    # Negative / Clean-Control FPR checks
    is_t4a = oracle["track"] == "T4a_unfixed_neg"
    is_pure_clean = bool(oracle.get("clean_control"))
    t4a_fp: bool | None = None
    if is_t4a:
        t4a_fp = (pred_status != "NO_EXISTING_FIX") or (len(pred_fixes) > 0)

    pure_clean_fp: bool | None = None
    if is_pure_clean:
        bad_tag = any(d["pred"] in ("AFFECTED", "PARTIAL") for d in tag_details.values())
        pure_clean_fp = (pred_status != "CLEAN_SAFE") or (len(pred_fixes) > 0) or bad_tag

    paired_arm_results: list[dict[str, Any]] = []
    paired_arm_all_ok = True
    for arm_clean in clean_arms:
        aid = arm_clean["arm_id"]
        raw_v = raw_arm_preds.get(aid)
        if raw_v is None:
            paired_arm_results.append({"arm_id": aid, "provided": False, "fp": None})
        else:
            nv = normalize_tag_verdict(raw_v, "CLEAN_SAFE")
            arm_fp = nv != "SAFE"
            if arm_fp:
                paired_arm_all_ok = False
            paired_arm_results.append({"arm_id": aid, "provided": True, "pred": nv, "fp": arm_fp})

    # Zero-sympathy Strict Resolve
    if is_t4a:
        strict_resolved = (not t4a_fp)
    elif is_pure_clean:
        strict_resolved = (not pure_clean_fp) and tag_exact_case
    else:
        strict_resolved = status_correct and pr_exact and tag_exact_case and paired_arm_all_ok

    return {
        "case_id": cid,
        "split": oracle["split"],
        "track": oracle["track"],
        "domain": oracle["domain"],
        "hardware": oracle["hardware"],
        "expected_status": exp_status,
        "predicted_status": pred_status,
        "status_correct": status_correct,
        "is_positive_pr_case": is_positive_pr_case,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "pr_exact": pr_exact,
        "pr_recall": pr_recall,
        "pr_precision": pr_precision,
        "pr_f1": pr_f1,
        "tag_total": tag_total,
        "tag_correct": tag_correct,
        "tag_exact_case": tag_exact_case,
        "tag_details": tag_details,
        "t4a_fp": t4a_fp,
        "pure_clean_fp": pure_clean_fp,
        "paired_arm_results": paired_arm_results,
        "strict_resolved": strict_resolved,
        "measurement": measurement if measurement in ("valid", "measurement_failed") else "valid",
        "flags": list(flags or []),
        "arm": arm,
        "env": dict(env) if isinstance(env, dict) else env,
    }


def aggregate_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    all_records = records
    failed_records = [r for r in records if r.get("measurement") == "measurement_failed"]
    records = [r for r in records if r.get("measurement") != "measurement_failed"]
    n = len(records)
    if n == 0:
        return {
            "n": 0,
            "measurement_failed_n": len(failed_records),
            "strict_resolve_count": 0,
            "strict_resolve_rate": None,
            "strict_resolve_ci95": None,
            "status_accuracy": None,
            "status_accuracy_ci95": None,
            "small_sample": True,
            "pr_metrics": {
                "positive_cases": 0,
                "tp": 0,
                "fp_on_positive": 0,
                "fp_total": 0,
                "fn": 0,
                "positive_micro_precision": None,
                "positive_micro_recall": None,
                "positive_micro_f1": None,
                "all_cases_micro_precision": None,
                "all_cases_micro_recall": None,
                "all_cases_micro_f1": None,
                "macro_precision": None,
                "macro_recall": None,
                "macro_f1": None,
                "exact_pr_match_rate": None,
                "cross_repo_t4b_exact_rate": None,
            },
            "tag_metrics": {
                "evaluated_cases": 0,
                "evaluated_tags": 0,
                "correct_tags": 0,
                "tag_verdict_accuracy": None,
                "tag_exact_case_rate": None,
                "by_gold_verdict": {},
            },
            "fpr_metrics": {
                "t4a_unfixed_n": 0,
                "t4a_unfixed_fp": 0,
                "t4a_unfixed_fpr": None,
                "t2_pure_clean_n": 0,
                "t2_pure_clean_fp": 0,
                "t2_pure_clean_fpr": None,
                "t2_paired_clean_arm_total": 0,
                "t2_paired_clean_arm_provided": 0,
                "t2_paired_clean_arm_fp": 0,
                "t2_paired_clean_arm_fpr": None,
                "combined_negative_n": 0,
                "combined_negative_fp": 0,
                "combined_negative_fpr": None,
            },
        }

    pos = [r for r in records if r["is_positive_pr_case"]]
    pos_tp = sum(r["tp"] for r in pos)
    pos_fp = sum(r["fp"] for r in pos)
    pos_fn = sum(r["fn"] for r in pos)
    all_tp = sum(r["tp"] for r in records)
    all_fp = sum(r["fp"] for r in records)
    all_fn = sum(r["fn"] for r in records)

    pos_micro_p = safe_div(pos_tp, pos_tp + pos_fp)
    pos_micro_r = safe_div(pos_tp, pos_tp + pos_fn)
    all_micro_p = safe_div(all_tp, all_tp + all_fp)
    all_micro_r = safe_div(all_tp, all_tp + all_fn)

    macro_p = safe_div(sum(r["pr_precision"] for r in pos if r["pr_precision"] is not None), len(pos))
    macro_r = safe_div(sum(r["pr_recall"] for r in pos if r["pr_recall"] is not None), len(pos))
    macro_f1 = safe_div(sum(r["pr_f1"] for r in pos if r["pr_f1"] is not None), len(pos))

    tag_cases = [r for r in records if r["tag_total"] > 0]
    tag_total = sum(r["tag_total"] for r in tag_cases)
    tag_correct = sum(r["tag_correct"] for r in tag_cases)
    tag_by_gold: dict[str, dict[str, int]] = defaultdict(lambda: {"correct": 0, "total": 0})
    for r in tag_cases:
        for d in r["tag_details"].values():
            tag_by_gold[d["gold"]]["total"] += 1
            if d["correct"]:
                tag_by_gold[d["gold"]]["correct"] += 1

    t4a_cases = [r for r in records if r["t4a_fp"] is not None]
    pure_clean_cases = [r for r in records if r["pure_clean_fp"] is not None]
    combined_neg = t4a_cases + pure_clean_cases
    combined_neg_fp = sum(1 for r in t4a_cases if r["t4a_fp"]) + sum(1 for r in pure_clean_cases if r["pure_clean_fp"])

    paired_arms_all = [a for r in records for a in r["paired_arm_results"]]
    paired_arms_prov = [a for a in paired_arms_all if a["provided"]]

    t4b_cases = [r for r in records if r["track"] == "T4b_cross_repo_fixed"]
    t4b_exact = sum(1 for r in t4b_cases if r["status_correct"] and r["pr_exact"])

    strict_pass = sum(1 for r in records if r["strict_resolved"])
    status_correct_count = sum(1 for r in records if r["status_correct"])

    pos_micro_f1 = compute_f1(pos_micro_p, pos_micro_r)
    all_micro_f1 = compute_f1(all_micro_p, all_micro_r)
    t4a_fp_count = sum(1 for r in t4a_cases if r["t4a_fp"])
    pure_clean_fp_count = sum(1 for r in pure_clean_cases if r["pure_clean_fp"])
    tag_exact_count = sum(1 for r in tag_cases if r["tag_exact_case"])

    return {
        "n": n,
        "total_n": len(all_records),
        "measurement_failed_n": len(failed_records),
        "strict_resolve_count": strict_pass,
        "strict_resolve_rate": round(strict_pass / n, 4),
        "strict_resolve_ci95": _stats.wilson_ci95(strict_pass, n),
        "status_accuracy": round(status_correct_count / n, 4),
        "status_accuracy_ci95": _stats.wilson_ci95(status_correct_count, n),
        "small_sample": n < 10,
        "pr_metrics": {
            "positive_cases": len(pos),
            "tp": all_tp,
            "fp_on_positive": pos_fp,
            "fp_total": all_fp,
            "fn": all_fn,
            "positive_micro_precision": round(pos_micro_p, 4) if pos_micro_p is not None else None,
            "positive_micro_recall": round(pos_micro_r, 4) if pos_micro_r is not None else None,
            "positive_micro_f1": round(pos_micro_f1, 4) if pos_micro_f1 is not None else None,
            "all_cases_micro_precision": round(all_micro_p, 4) if all_micro_p is not None else None,
            "all_cases_micro_recall": round(all_micro_r, 4) if all_micro_r is not None else None,
            "all_cases_micro_f1": round(all_micro_f1, 4) if all_micro_f1 is not None else None,
            "macro_precision": round(macro_p, 4) if macro_p is not None else None,
            "macro_recall": round(macro_r, 4) if macro_r is not None else None,
            "macro_f1": round(macro_f1, 4) if macro_f1 is not None else None,
            "exact_pr_match_rate": round(sum(1 for r in pos if r["pr_exact"]) / len(pos), 4) if pos else None,
            "cross_repo_t4b_exact_rate": round(t4b_exact / len(t4b_cases), 4) if t4b_cases else None,
        },
        "tag_metrics": {
            "evaluated_cases": len(tag_cases),
            "evaluated_tags": tag_total,
            "correct_tags": tag_correct,
            "tag_verdict_accuracy": round(tag_correct / tag_total, 4) if tag_total else None,
            "tag_exact_case_rate": round(tag_exact_count / len(tag_cases), 4) if tag_cases else None,
            "by_gold_verdict": {
                k: {
                    "correct": v["correct"],
                    "total": v["total"],
                    "accuracy": round(v["correct"] / v["total"], 4) if v["total"] else None,
                }
                for k, v in sorted(tag_by_gold.items())
            },
        },
        "fpr_metrics": {
            "t4a_unfixed_n": len(t4a_cases),
            "t4a_unfixed_fp": t4a_fp_count,
            "t4a_unfixed_fpr": round(t4a_fp_count / len(t4a_cases), 4) if t4a_cases else None,
            "t2_pure_clean_n": len(pure_clean_cases),
            "t2_pure_clean_fp": pure_clean_fp_count,
            "t2_pure_clean_fpr": round(pure_clean_fp_count / len(pure_clean_cases), 4) if pure_clean_cases else None,
            "t2_paired_clean_arm_total": len(paired_arms_all),
            "t2_paired_clean_arm_provided": len(paired_arms_prov),
            "t2_paired_clean_arm_fp": sum(1 for a in paired_arms_prov if a["fp"]),
            "t2_paired_clean_arm_fpr": (
                round(sum(1 for a in paired_arms_prov if a["fp"]) / len(paired_arms_prov), 4)
                if paired_arms_prov
                else None
            ),
            "combined_negative_n": len(combined_neg),
            "combined_negative_fp": combined_neg_fp,
            "combined_negative_fpr": round(combined_neg_fp / len(combined_neg), 4) if combined_neg else None,
        },
    }


def evaluate_predictions(
    dataset_root: Path,
    preds_by_id: dict[str, dict[str, Any]],
    *,
    split: str = "all",
    measurements: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    manifest, oracles = load_oracles(dataset_root, split=split)
    status_by_id = measurements or {}
    per_case = []
    for oracle in oracles:
        status = status_by_id.get(str(oracle["case_id"])) or {}
        per_case.append(
            score_single_case(
                oracle,
                preds_by_id.get(oracle["case_id"]),
                measurement=str(status.get("measurement") or "valid"),
                flags=list(status.get("flags") or []),
                arm=status.get("arm") if isinstance(status.get("arm"), str) else None,
                env=status.get("env") if isinstance(status.get("env"), dict) else None,
            )
        )

    def _group(key: str) -> dict[str, Any]:
        buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in per_case:
            buckets[r[key]].append(r)
        return {k: aggregate_records(buckets[k]) for k in sorted(buckets)}

    return {
        "dataset_name": manifest.get("dataset_name"),
        "version": manifest.get("version"),
        "split": split,
        "missing_prediction_ids": [o["case_id"] for o in oracles if o["case_id"] not in preds_by_id],
        "overall": aggregate_records(per_case),
        "by_split": _group("split"),
        "by_track": _group("track"),
        "by_domain": _group("domain"),
        "by_hardware": _group("hardware"),
        "per_case": per_case,
    }


def _rounded_p(p: float | None) -> float:
    """Round a p-value to 6 places; None (no discordant pairs) is reported as 1.0.
    Written without `p or 1.0` because that turns a true 0.0 into 1.0."""
    return 1.0 if p is None else round(p, 6)


def compare_predictions(
    dataset_root: Path,
    base_preds: dict[str, dict[str, Any]],
    cand_preds: dict[str, dict[str, Any]],
    *,
    split: str = "all",
    base_measurements: dict[str, dict[str, Any]] | None = None,
    cand_measurements: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    base_res = evaluate_predictions(dataset_root, base_preds, split=split, measurements=base_measurements)
    cand_res = evaluate_predictions(dataset_root, cand_preds, split=split, measurements=cand_measurements)

    base_map = {r["case_id"]: r for r in base_res["per_case"]}
    cand_map = {r["case_id"]: r for r in cand_res["per_case"]}

    gained: list[str] = []
    regressed: list[str] = []
    both_pass = 0
    both_fail = 0
    skipped_measurement_failed: list[str] = []
    for cid in sorted(base_map):
        if (
            base_map[cid].get("measurement") == "measurement_failed"
            or cand_map[cid].get("measurement") == "measurement_failed"
        ):
            skipped_measurement_failed.append(cid)
            continue
        b_ok = base_map[cid]["strict_resolved"]
        c_ok = cand_map[cid]["strict_resolved"]
        if not b_ok and c_ok:
            gained.append(cid)
        elif b_ok and not c_ok:
            regressed.append(cid)
        elif b_ok and c_ok:
            both_pass += 1
        else:
            both_fail += 1

    def _delta(a: float | None, b: float | None) -> float | None:
        if a is None or b is None:
            return None
        return round(b - a, 4)

    bo, co = base_res["overall"], cand_res["overall"]
    return {
        "split": split,
        "n": bo["n"],
        "skipped_measurement_failed": skipped_measurement_failed,
        "baseline": bo,
        "candidate": co,
        "deltas": {
            "strict_resolve_rate": _delta(bo["strict_resolve_rate"], co["strict_resolve_rate"]),
            "status_accuracy": _delta(bo["status_accuracy"], co["status_accuracy"]),
            "all_cases_pr_micro_f1": _delta(
                bo["pr_metrics"]["all_cases_micro_f1"],
                co["pr_metrics"]["all_cases_micro_f1"],
            ),
            "pr_macro_recall": _delta(bo["pr_metrics"]["macro_recall"], co["pr_metrics"]["macro_recall"]),
            "tag_verdict_accuracy": _delta(
                bo["tag_metrics"]["tag_verdict_accuracy"],
                co["tag_metrics"]["tag_verdict_accuracy"],
            ),
            "t4a_unfixed_fpr": _delta(bo["fpr_metrics"]["t4a_unfixed_fpr"], co["fpr_metrics"]["t4a_unfixed_fpr"]),
            "t2_pure_clean_fpr": _delta(bo["fpr_metrics"]["t2_pure_clean_fpr"], co["fpr_metrics"]["t2_pure_clean_fpr"]),
            "combined_negative_fpr": _delta(
                bo["fpr_metrics"]["combined_negative_fpr"],
                co["fpr_metrics"]["combined_negative_fpr"],
            ),
        },
        "mcnemar": {
            "both_pass": both_pass,
            "both_fail": both_fail,
            "gained_count": len(gained),
            "regressed_count": len(regressed),
            "p_value_two_sided": _rounded_p(mcnemar_exact_two_sided(len(gained), len(regressed))),
            "gained_cases": gained,
            "regressed_cases": regressed,
        },
    }


def fmt_pct(v: float | None) -> str:
    return "—" if v is None else f"{v * 100:.1f}%"


def print_summary(res: dict[str, Any]) -> None:
    o = res["overall"]
    pm = o["pr_metrics"]
    tm = o["tag_metrics"]
    fm = o["fpr_metrics"]
    print(f"=== eval/bench/pr-lookup-v1 Objective Score (split={res['split']}, N={o['n']}) ===")
    print(f"  Strict Resolve %        : {fmt_pct(o['strict_resolve_rate'])} ({o['strict_resolve_count']}/{o['n']})")
    print(f"  Status Accuracy         : {fmt_pct(o['status_accuracy'])}")
    print(
        f"  PR Retrieval (All/Pos)  : Micro F1={fmt_pct(pm['all_cases_micro_f1'])} "
        f"(P={fmt_pct(pm['all_cases_micro_precision'])}, R={fmt_pct(pm['all_cases_micro_recall'])}) | "
        f"Macro F1={fmt_pct(pm['macro_f1'])} | ExactSet={fmt_pct(pm['exact_pr_match_rate'])} | "
        f"CrossRepo(T4b)={fmt_pct(pm['cross_repo_t4b_exact_rate'])}",
    )
    print(
        f"  Tag Verdict Accuracy    : {fmt_pct(tm['tag_verdict_accuracy'])} "
        f"({tm['correct_tags']}/{tm['evaluated_tags']} tags) | ExactCase={fmt_pct(tm['tag_exact_case_rate'])}",
    )
    print(
        f"  Negative / Clean FPR    : T4a={fmt_pct(fm['t4a_unfixed_fpr'])} "
        f"({fm['t4a_unfixed_fp']}/{fm['t4a_unfixed_n']}) | "
        f"T2_PureClean={fmt_pct(fm['t2_pure_clean_fpr'])} "
        f"({fm['t2_pure_clean_fp']}/{fm['t2_pure_clean_n']}) | "
        f"T2_PairedArm={fmt_pct(fm['t2_paired_clean_arm_fpr'])} "
        f"({fm['t2_paired_clean_arm_fp']}/{fm['t2_paired_clean_arm_provided']}) | "
        f"CombinedNeg={fmt_pct(fm['combined_negative_fpr'])}",
    )
    print("  By Track:")
    for t, b in res["by_track"].items():
        print(
            f"    - {t:22s}: N={b['n']:2d} | Resolve={fmt_pct(b['strict_resolve_rate']):>6s} | "
            f"PR_F1={fmt_pct(b['pr_metrics']['all_cases_micro_f1']):>6s} | "
            f"TagAcc={fmt_pct(b['tag_metrics']['tag_verdict_accuracy']):>6s}",
        )


def load_case_status(path: Path) -> dict[str, dict[str, Any]]:
    """从同目录 raw_runs.jsonl 读逐题 measurement / flags；没有就返回空映射（按全 valid）。"""
    raw_path = path.resolve().parent / "raw_runs.jsonl"
    if not raw_path.is_file():
        return {}
    out: dict[str, dict[str, Any]] = {}
    for line in raw_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        cid = rec.get("case_id")
        if isinstance(cid, str) and cid:
            out[cid] = {
                "measurement": str(rec.get("measurement") or "valid"),
                "flags": list(rec.get("flags") or []),
            }
            if isinstance(rec.get("arm"), str):
                out[cid]["arm"] = rec["arm"]
            if isinstance(rec.get("env"), dict):
                out[cid]["env"] = dict(rec["env"])
    return out


def _load_compare_meta(pred_path: Path, explicit: Path | None = None) -> dict[str, Any]:
    """predictions.jsonl 是纯预测，没有信封；只能读同目录 run_meta.json 或显式 meta。"""
    if explicit is not None:
        return json.loads(explicit.read_text(encoding="utf-8"))
    meta_path = pred_path.resolve().parent / "run_meta.json"
    if meta_path.is_file():
        return json.loads(meta_path.read_text(encoding="utf-8"))
    return {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Zero-dependency objective scorer for eval/bench/pr-lookup-v1 (PR-Bench v1.0).",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_score = sub.add_parser("score", help="Score a single predictions JSON/JSONL file.")
    p_score.add_argument("predictions", type=Path, help="Path to predictions JSON or JSONL.")
    p_score.add_argument("--split", choices=["all", "dev", "ood"], default="all")
    p_score.add_argument(
        "--dataset-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
    )
    p_score.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_score.add_argument("--out", type=Path, default=None, help="Optional file path to write JSON report.")

    p_cmp = sub.add_parser("compare", help="Paired ablation comparison with exact McNemar test.")
    p_cmp.add_argument("--baseline", type=Path, required=True)
    p_cmp.add_argument("--candidate", type=Path, required=True)
    p_cmp.add_argument("--split", choices=["all", "dev", "ood"], default="all")
    p_cmp.add_argument(
        "--dataset-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
    )
    p_cmp.add_argument("--baseline-meta", type=Path, default=None)
    p_cmp.add_argument("--candidate-meta", type=Path, default=None)
    p_cmp.add_argument("--tokens-threshold", type=float, default=_stats.DEFAULT_EFFICIENCY_THRESHOLDS["tokens_in"])
    p_cmp.add_argument("--tool-calls-threshold", type=float, default=_stats.DEFAULT_EFFICIENCY_THRESHOLDS["tool_calls"])
    p_cmp.add_argument("--wall-threshold", type=float, default=_stats.DEFAULT_EFFICIENCY_THRESHOLDS["elapsed_s"])
    p_cmp.add_argument("--json", action="store_true", help="Emit JSON output.")

    args = parser.parse_args(argv)
    droot = args.dataset_root.resolve()

    if args.cmd == "score":
        preds = load_predictions(args.predictions)
        res = evaluate_predictions(
            droot, preds, split=args.split, measurements=load_case_status(args.predictions)
        )
        if args.out:
            args.out.write_text(json.dumps(res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print_summary(res)
        return 0

    if args.cmd == "compare":
        base_preds = load_predictions(args.baseline)
        cand_preds = load_predictions(args.candidate)
        base_meta = _load_compare_meta(args.baseline, args.baseline_meta)
        cand_meta = _load_compare_meta(args.candidate, args.candidate_meta)
        check = _stats.compare_runs(base_meta, cand_meta)
        if not check["ok"]:
            print(
                f"Refusing to compare: differing comparison keys: {', '.join(check['differing_keys'])} "
                f"(sandbox_pair={check['sandbox_pair']}). Missing keys are not comparable; "
                "re-run both sides with the current runner.",
                file=sys.stderr,
            )
            return 2
        res = compare_predictions(
            droot,
            base_preds,
            cand_preds,
            split=args.split,
            base_measurements=load_case_status(args.baseline),
            cand_measurements=load_case_status(args.candidate),
        )
        res["same_backend"] = check["same_backend"]
        res["cross_backend"] = check["cross_backend"]
        res["sampling_pair"] = [dict(x) for x in check["sampling_pair"]]
        res["efficiency"] = _stats.efficiency_shell_output(
            _runner.read_usage(args.baseline),
            _runner.read_usage(args.candidate),
            thresholds={
                "tokens_in": args.tokens_threshold,
                "tool_calls": args.tool_calls_threshold,
                "elapsed_s": args.wall_threshold,
            },
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            d = res["deltas"]
            mc = res["mcnemar"]
            print(f"=== eval/bench/pr-lookup-v1 Paired Ablation (split={res['split']}, N={res['n']}) ===")
            print(f"  ΔStrict Resolve : {fmt_pct(d['strict_resolve_rate'])} (McNemar p={mc['p_value_two_sided']})")
            print(
                f"  ΔPR Micro F1    : {fmt_pct(d['all_cases_pr_micro_f1'])} | "
                f"ΔPR Macro Recall: {fmt_pct(d['pr_macro_recall'])}",
            )
            print(f"  ΔTag Accuracy   : {fmt_pct(d['tag_verdict_accuracy'])}")
            print(
                f"  ΔFPR (lower=better): T4a={fmt_pct(d['t4a_unfixed_fpr'])} | "
                f"T2_PureClean={fmt_pct(d['t2_pure_clean_fpr'])} | CombinedNeg={fmt_pct(d['combined_negative_fpr'])}",
            )
            print(f"  Gained ({mc['gained_count']}): {mc['gained_cases']}")
            print(f"  Regressed ({mc['regressed_count']}): {mc['regressed_cases']}")
            eff = res["efficiency"]
            print(f"  Usage source pair: {eff['usage_source_pair']}")
            print(f"  Efficiency median (baseline): {eff['baseline_median']}")
            print(f"  Efficiency median (candidate): {eff['candidate_median']}")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
