#!/usr/bin/env python3
"""Validate schema, weights, cross-split zero overlap, SHA-256 seals, and source anchors.

Uses Python standard library only so the dataset can be verified out of the box in any
environment (including Ascend-Sleuth CI). When `--sealed-ood` is enabled (the default),
this script never prints OOD prompts, subtopics, anchors, or rubric answers to stdout.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[4] / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
from eval_bench import asof as _asof, seal, tasks as _tasks  # noqa: E402

PACK_DIR = Path(__file__).resolve().parents[1]

DOMAINS: tuple[tuple[str, str], ...] = (
    ("D1", "D1_tools_ops_profiling"),
    ("D2", "D2_deploy_config_versions"),
    ("D3", "D3_arch_mechanics"),
    ("D4", "D4_errors_hw_os_bmc"),
    ("D5", "D5_kernels_compiler_quant"),
    ("D6", "D6_real_issues_traps_triage"),
)
VALID_DOMAIN_NAMES = {d for _, d in DOMAINS}
VALID_STYLES = {
    "short_direct_howto",
    "colloquial_slang",
    "architecture_deepdive",
    "diagnostic_error_code",
    "real_issue_verbatim",
    "wrong_premise_trap",
    "underspecified_triage",
    "version_migration_check",
}
VALID_ERAS = {"early", "mid", "latest", "cross_era"}
REQUIRED_TASK_FIELDS = {
    "id",
    "split",
    "domain",
    "subtopic",
    "style",
    "hardware",
    "era",
    "asof_cutoff_utc",
    "source_bundle",
    "prompt",
}
REQUIRED_RUBRIC_FIELDS = {
    "id",
    "split",
    "domain",
    "subtopic",
    "primary_repos",
    "source_anchors",
    "must_hit_facts",
    "known_traps",
    "required_clarifications",
    "anti_anachronism_note",
}
EXPECTED_SPLIT_SIZE = 48
EXPECTED_DOMAIN_SIZE = 8
MIN_PROMPT_CHARS = 10
MIN_FACTS_COUNT = 3
SHORT_PROMPT_LIMIT = 90
MEDIUM_PROMPT_LIMIT = 300
NEAR_DUP_JACCARD = 0.45


def parse_utc_epoch(ts: str) -> int:
    """Parse an ISO-8601 UTC timestamp string into integer POSIX seconds."""
    norm = ts.strip()
    if norm.endswith(("Z", "z")):
        norm = norm[:-1] + "+00:00"
    dt = datetime.fromisoformat(norm)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.astimezone(UTC).timestamp())


def _git_run(repo_dir: Path, args: list[str]) -> tuple[int, str]:
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=20,
    )
    return proc.returncode, proc.stdout.strip()


def verify_anchor(anchor: dict[str, Any], mirrors_dir: Path, cutoff_utc: str | None) -> tuple[bool, str, str]:
    """Verify one rubric source anchor against a local mirror directory and optional cutoff.

    Args:
        anchor: Source anchor dict with `repo`, `path`, and optional `commit`.
        mirrors_dir: Root directory containing local `<owner>/<repo>` git mirrors.
        cutoff_utc: Optional ISO-8601 UTC cutoff timestamp for historical `as-of` tasks.

    Returns:
        Tuple `(ok, status_code, detail)` where `status_code` is `"ok"`, `"skipped_missing_repo"`,
        or a specific error code.
    """
    repo = anchor.get("repo")
    path = anchor.get("path")
    commit = anchor.get("commit")
    if not isinstance(repo, str) or not repo.strip() or not isinstance(path, str) or not path.strip():
        return False, "anchor_malformed", f"malformed anchor: {anchor!r}"
    repo_dir = mirrors_dir.joinpath(*repo.split("/"))
    if not repo_dir.is_dir():
        return True, "skipped_missing_repo", f"mirror not present locally: {repo}"
    clean_path = path.lstrip("/")

    if cutoff_utc:
        try:
            cutoff_epoch = parse_utc_epoch(cutoff_utc)
        except ValueError as exc:
            return False, "invalid_cutoff_utc", f"bad cutoff {cutoff_utc!r}: {exc}"
        resolved_commit = commit
        if resolved_commit:
            rc, ct_out = _git_run(repo_dir, ["show", "-s", "--format=%ct", str(resolved_commit)])
            if rc != 0 or not ct_out.isdigit():
                return False, "anchor_commit_not_found", f"{repo}@{resolved_commit} invalid"
            if int(ct_out) > cutoff_epoch:
                return (
                    False,
                    "anchor_commit_after_cutoff",
                    f"{repo}@{resolved_commit} ct={ct_out} > cutoff={cutoff_epoch}",
                )
        else:
            rc, sha = _git_run(repo_dir, ["log", "-1", f"--before={cutoff_utc}", "--format=%H"])
            if rc != 0 or not sha:
                rc, sha = _git_run(repo_dir, ["log", "--all", "-1", f"--before={cutoff_utc}", "--format=%H"])
            if rc != 0 or not sha:
                return False, "anchor_no_pre_cutoff_commit", f"{repo} has no commit <= {cutoff_utc}"
            resolved_commit = sha
        rc, _ = _git_run(repo_dir, ["cat-file", "-e", f"{resolved_commit}:{clean_path}"])
        if rc != 0:
            return False, "anchor_path_missing_at_cutoff", f"{repo}@{resolved_commit}:{clean_path} missing"
        return True, "ok", ""

    if commit:
        rc, _ = _git_run(repo_dir, ["cat-file", "-e", f"{commit}:{clean_path}"])
        if rc != 0:
            return False, "anchor_path_missing_at_commit", f"{repo}@{commit}:{clean_path} missing"
        return True, "ok", ""

    if not (repo_dir / clean_path).exists():
        rc, _ = _git_run(repo_dir, ["cat-file", "-e", f"HEAD:{clean_path}"])
        if rc != 0:
            return False, "anchor_path_missing", f"{repo}/{clean_path} not found"
    return True, "ok", ""


def _validate_rubric_facts(rid: str, facts: Any, errors: list[dict[str, str]]) -> None:
    if not isinstance(facts, list) or len(facts) < MIN_FACTS_COUNT:
        errors.append({
            "id": rid,
            "code": "too_few_facts",
            "detail": f"len={len(facts) if isinstance(facts, list) else 'bad'}",
        })
        return
    wsum = 0.0
    for item in facts:
        if not isinstance(item, dict) or not {"id", "weight", "fact", "evidence"} <= set(item.keys()):
            errors.append({"id": rid, "code": "malformed_fact", "detail": f"fact={item!r}"})
            continue
        try:
            weight = float(item["weight"])
        except (TypeError, ValueError):
            errors.append({"id": rid, "code": "nonnumeric_weight", "detail": f"weight={item.get('weight')!r}"})
            continue
        if weight <= 0:
            errors.append({"id": rid, "code": "nonpositive_weight", "detail": f"weight={weight}"})
        wsum += weight
    if not math.isclose(wsum, 10.0, abs_tol=1e-4):
        errors.append({"id": rid, "code": "weight_sum_not_10", "detail": f"sum={wsum:.4f}"})


def validate_split(
    split: str,
    tasks: list[dict[str, Any]],
    rubrics: list[dict[str, Any]],
    *,
    mirrors_dir: Path | None = None,
    strict_mirrors: bool = False,
) -> dict[str, Any]:
    """Validate one split (`dev` or `ood`) for schema, diversity, weights, and optional git anchors.

    Args:
        split: Split name (`"dev"` or `"ood"`).
        tasks: Parsed list of task dicts from `<split>/tasks.json`.
        rubrics: Parsed list of rubric dicts from `<split>/rubrics.json`.
        mirrors_dir: Optional root dir of local `<owner>/<repo>` git mirrors to verify anchors.
        strict_mirrors: If True, missing local mirrors under `mirrors_dir` count as errors.

    Returns:
        Summary dict containing counts, distributions, anchor stats, `errors`, and `warnings`.
    """
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    def add_err(tid: str, code: str, detail: str) -> None:
        errors.append({"id": tid, "code": code, "detail": detail})

    if len(tasks) != EXPECTED_SPLIT_SIZE:
        add_err(f"{split.upper()}-COUNT", "task_count_not_48", f"got {len(tasks)} tasks")
    if len(rubrics) != EXPECTED_SPLIT_SIZE:
        add_err(f"{split.upper()}-COUNT", "rubric_count_not_48", f"got {len(rubrics)} rubrics")

    task_by_id: dict[str, dict[str, Any]] = {}
    rubric_by_id: dict[str, dict[str, Any]] = {}
    seen_subtopics: set[str] = set()
    seen_bundles: set[str] = set()
    domain_counts: Counter[str] = Counter()
    style_counts: Counter[str] = Counter()
    era_counts: Counter[str] = Counter()
    hw_counts: Counter[str] = Counter()
    len_buckets: Counter[str] = Counter()
    anchors_total = 0
    anchors_verified = 0
    anchors_skipped = 0
    asof_count = 0
    bundle_count = 0

    for idx, task in enumerate(tasks):
        tid = str(task.get("id", f"{split.upper()}-IDX-{idx}"))
        missing_f = REQUIRED_TASK_FIELDS - set(task.keys())
        if missing_f:
            add_err(tid, "task_missing_fields", f"missing {sorted(missing_f)}")
        if tid in task_by_id:
            add_err(tid, "duplicate_task_id", f"duplicate id {tid}")
        task_by_id[tid] = task

        if task.get("split") != split:
            add_err(tid, "wrong_split", f"split={task.get('split')!r} != {split!r}")
        dom = task.get("domain")
        if dom not in VALID_DOMAIN_NAMES:
            add_err(tid, "invalid_domain", f"domain={dom!r}")
        else:
            domain_counts[str(dom)] += 1
        style = task.get("style")
        if style not in VALID_STYLES:
            add_err(tid, "invalid_style", f"style={style!r}")
        else:
            style_counts[str(style)] += 1
        era = task.get("era")
        if era not in VALID_ERAS:
            add_err(tid, "invalid_era", f"era={era!r}")
        else:
            era_counts[str(era)] += 1
        hw = task.get("hardware")
        if not isinstance(hw, list) or not hw:
            add_err(tid, "invalid_hardware", f"hardware={hw!r}")
        else:
            for item in hw:
                hw_counts[str(item)] += 1
        sub = task.get("subtopic")
        if not isinstance(sub, str) or not sub.strip():
            add_err(tid, "invalid_subtopic", "empty subtopic")
        elif sub in seen_subtopics:
            add_err(tid, "duplicate_subtopic_in_split", f"duplicate subtopic {sub!r}")
        else:
            seen_subtopics.add(sub)
        prompt = task.get("prompt")
        if not isinstance(prompt, str) or len(prompt.strip()) < MIN_PROMPT_CHARS:
            add_err(tid, "invalid_prompt", "prompt too short or non-string")
        else:
            plen = len(prompt.strip())
            bucket = (
                "short_<=90"
                if plen <= SHORT_PROMPT_LIMIT
                else ("medium_91_300" if plen <= MEDIUM_PROMPT_LIMIT else "long_>300")
            )
            len_buckets[bucket] += 1
        cutoff = task.get("asof_cutoff_utc")
        if cutoff is not None:
            asof_count += 1
            try:
                parse_utc_epoch(str(cutoff))
            except ValueError as exc:
                add_err(tid, "invalid_asof_cutoff_utc", f"{cutoff!r}: {exc}")
        bundle = task.get("source_bundle")
        if bundle is not None:
            bundle_count += 1
            if not isinstance(bundle, str) or not bundle.strip():
                add_err(tid, "invalid_source_bundle", f"bad bundle {bundle!r}")
            elif bundle in seen_bundles:
                add_err(tid, "duplicate_bundle_in_split", f"bundle {bundle!r} reused")
            else:
                seen_bundles.add(bundle)
        # 来源指纹：可选。没有公开 GitHub 号的题目用它标识来源。
        origin = task.get("origin_key")
        if origin is not None:
            if not isinstance(origin, str) or not _asof.is_valid_origin_key(origin):
                add_err(tid, "invalid_origin_key", f"bad origin_key {origin!r}")

    for idx, rubric in enumerate(rubrics):
        rid = str(rubric.get("id", f"{split.upper()}-RUBRIC-{idx}"))
        missing_f = REQUIRED_RUBRIC_FIELDS - set(rubric.keys())
        if missing_f:
            add_err(rid, "rubric_missing_fields", f"missing {sorted(missing_f)}")
        if rid in rubric_by_id:
            add_err(rid, "duplicate_rubric_id", f"duplicate id {rid}")
        rubric_by_id[rid] = rubric

        task = task_by_id.get(rid)
        if task is None:
            add_err(rid, "rubric_without_task", f"no task for {rid}")
            continue
        for key in ("split", "domain", "subtopic"):
            if rubric.get(key) != task.get(key):
                add_err(rid, f"rubric_{key}_mismatch", f"{rubric.get(key)!r} != {task.get(key)!r}")
        # 来源指纹：题目与 rubric 两处必须一致（都没有也算一致）
        if (rubric.get("origin_key") or None) != (task.get("origin_key") or None):
            add_err(
                rid,
                "rubric_origin_key_mismatch",
                f"{rubric.get('origin_key')!r} != {task.get('origin_key')!r}",
            )
        _validate_rubric_facts(rid, rubric.get("must_hit_facts"), errors)

        anchors = rubric.get("source_anchors")
        if not isinstance(anchors, list) or not anchors:
            add_err(rid, "no_source_anchors", "empty source_anchors")
        else:
            cutoff_utc = task.get("asof_cutoff_utc")
            for anchor in anchors:
                anchors_total += 1
                if not isinstance(anchor, dict) or not anchor.get("repo") or not anchor.get("path"):
                    add_err(rid, "anchor_malformed", f"anchor={anchor!r}")
                    continue
                if mirrors_dir is not None:
                    ok, code, detail = verify_anchor(anchor, mirrors_dir, cutoff_utc)
                    if code == "skipped_missing_repo":
                        if strict_mirrors:
                            add_err(rid, "anchor_repo_missing", detail)
                        else:
                            anchors_skipped += 1
                    elif ok:
                        anchors_verified += 1
                    else:
                        add_err(rid, code, detail)

    for tid in task_by_id:
        if tid not in rubric_by_id:
            add_err(tid, "task_without_rubric", f"no rubric for {tid}")
    for _, dom in DOMAINS:
        if domain_counts[dom] != EXPECTED_DOMAIN_SIZE:
            add_err(f"{split.upper()}-{dom}", "domain_count_not_8", f"count={domain_counts[dom]}")

    return {
        "split": split,
        "task_count": len(tasks),
        "rubric_count": len(rubrics),
        "domain_counts": dict(sorted(domain_counts.items())),
        "style_counts": dict(sorted(style_counts.items())),
        "era_counts": dict(sorted(era_counts.items())),
        "hardware_counts": dict(sorted(hw_counts.items())),
        "prompt_len_buckets": dict(sorted(len_buckets.items())),
        "asof_count": asof_count,
        "bundle_count": bundle_count,
        "anchors_total": anchors_total,
        "anchors_verified": anchors_verified,
        "anchors_skipped": anchors_skipped,
        "errors": errors,
        "warnings": warnings,
    }


def _char_ngrams(text: str, n: int = 4) -> set[str]:
    clean = "".join(text.lower().split())
    if len(clean) < n:
        return {clean} if clean else set()
    return {clean[i : i + n] for i in range(len(clean) - n + 1)}


def check_cross_split_overlap(
    dev_tasks: list[dict[str, Any]],
    ood_tasks: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Detect any subtopic, source_bundle, or prompt near-duplicate overlap between Dev and OOD.

    Args:
        dev_tasks: Task list from `dev/tasks.json`.
        ood_tasks: Task list from `ood/tasks.json`.

    Returns:
        List of overlap violation dicts (empty list means zero overlap).
    """
    overlaps: list[dict[str, str]] = []
    dev_subs = {str(t.get("subtopic")): str(t.get("id")) for t in dev_tasks if t.get("subtopic")}
    dev_bundles = {str(t.get("source_bundle")): str(t.get("id")) for t in dev_tasks if t.get("source_bundle")}
    dev_origins = {str(t.get("origin_key")): str(t.get("id")) for t in dev_tasks if t.get("origin_key")}
    dev_grams = [(str(t.get("id")), _char_ngrams(str(t.get("prompt", "")))) for t in dev_tasks]

    for ot in ood_tasks:
        oid = str(ot.get("id"))
        sub = ot.get("subtopic")
        if sub and str(sub) in dev_subs:
            overlaps.append({
                "code": "dev_ood_subtopic_overlap",
                "dev_id": dev_subs[str(sub)],
                "ood_id": oid,
                "detail": "shared subtopic",
            })
        bundle = ot.get("source_bundle")
        if bundle and str(bundle) in dev_bundles:
            overlaps.append({
                "code": "dev_ood_bundle_overlap",
                "dev_id": dev_bundles[str(bundle)],
                "ood_id": oid,
                "detail": "shared source_bundle",
            })
        origin = ot.get("origin_key")
        if origin and str(origin) in dev_origins:
            overlaps.append({
                "code": "dev_ood_origin_key_overlap",
                "dev_id": dev_origins[str(origin)],
                "ood_id": oid,
                "detail": "shared origin_key",
            })
        og = _char_ngrams(str(ot.get("prompt", "")))
        if not og:
            continue
        for did, dg in dev_grams:
            if not dg:
                continue
            union = len(og | dg)
            jacc = len(og & dg) / union if union else 0.0
            if jacc >= NEAR_DUP_JACCARD:
                overlaps.append({
                    "code": "dev_ood_prompt_near_duplicate",
                    "dev_id": did,
                    "ood_id": oid,
                    "detail": f"4-gram Jaccard={jacc:.3f}",
                })
    return overlaps


def verify_manifest_seals(pack_dir: Path) -> list[str]:
    """Verify SHA-256 seals and aggregate counts recorded in `manifest.json`.

    Args:
        pack_dir: Path to `eval/expert-qa-v1/`.

    Returns:
        List of seal mismatch error strings (empty list means valid seals).
    """
    manifest_path = pack_dir / "manifest.json"
    if not manifest_path.is_file():
        return [f"Missing manifest: {manifest_path}"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    errors: list[str] = []
    for split, meta in (manifest.get("splits") or {}).items():
        for rel_path, expected_sha in (meta.get("files") or {}).items():
            fp = pack_dir / rel_path
            if not fp.is_file():
                errors.append(f"Missing sealed file for {split}: {rel_path}")
                continue
            actual = seal.sha256_file(fp)
            if actual != expected_sha:
                errors.append(f"SHA-256 seal mismatch for {rel_path}: expected {expected_sha}, got {actual}")
    return errors


def audit_dataset(
    pack_dir: Path = PACK_DIR,
    *,
    mirrors_dir: Path | None = None,
    strict_mirrors: bool = False,
) -> dict[str, Any]:
    """Run full schema, weight, seal, overlap, and optional git-anchor audit on `eval/expert-qa-v1`.

    Args:
        pack_dir: Path to `eval/expert-qa-v1/`.
        mirrors_dir: Optional directory containing local `<owner>/<repo>` git mirrors.
        strict_mirrors: If True, fail when any anchor repo is absent under `mirrors_dir`.

    Returns:
        Structured audit dict with `ok`, `seal_errors`, `splits`, and `overlaps`.
    """
    seal_errors = verify_manifest_seals(pack_dir)
    task_errors = _tasks.validate_pack_tasks(pack_dir)
    loaded: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]] = {}
    split_stats: dict[str, dict[str, Any]] = {}

    for split in ("dev", "ood"):
        tasks = json.loads((pack_dir / split / "tasks.json").read_text(encoding="utf-8"))
        rubrics = json.loads((pack_dir / split / "rubrics.json").read_text(encoding="utf-8"))
        loaded[split] = (tasks, rubrics)
        split_stats[split] = validate_split(
            split,
            tasks,
            rubrics,
            mirrors_dir=mirrors_dir,
            strict_mirrors=strict_mirrors,
        )

    overlaps = check_cross_split_overlap(loaded["dev"][0], loaded["ood"][0])
    all_ok = not seal_errors and not task_errors and not overlaps and all(not s["errors"] for s in split_stats.values())
    return {
        "ok": all_ok,
        "seal_errors": seal_errors,
        "task_errors": task_errors,
        "splits": split_stats,
        "overlaps": overlaps,
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for validating Ascend-Expert-QA splits, seals, and optional mirrors."""
    parser = argparse.ArgumentParser(description="Validate Ascend-Expert-QA (48 Dev + 48 OOD).")
    parser.add_argument("--pack-dir", type=Path, default=PACK_DIR)
    parser.add_argument(
        "--mirrors-dir",
        type=Path,
        default=None,
        help="Optional local `<owner>/<repo>` mirror root to verify all 673 primary-source anchors.",
    )
    parser.add_argument(
        "--strict-mirrors",
        action="store_true",
        help="When --mirrors-dir is set, fail if any anchor repo is not present locally.",
    )
    parser.add_argument(
        "--unsealed-ood",
        action="store_true",
        help="Show detailed OOD error messages (default prints only opaque ID/code to keep OOD sealed).",
    )
    args = parser.parse_args(argv)
    sealed_ood = not args.unsealed_ood

    report = audit_dataset(
        args.pack_dir,
        mirrors_dir=args.mirrors_dir,
        strict_mirrors=args.strict_mirrors,
    )
    for err in report["seal_errors"]:
        print(f"SEAL ERROR: {err}", file=sys.stderr)
    for err in report.get("task_errors") or []:
        print(f"TASK ERROR: {err}", file=sys.stderr)

    for split in ("dev", "ood"):
        st = report["splits"][split]
        anchor_note = (
            f"anchors_verified={st['anchors_verified']}/{st['anchors_total']} (skipped={st['anchors_skipped']})"
            if args.mirrors_dir is not None
            else f"anchors_declared={st['anchors_total']}"
        )
        print(
            f"[{split.upper()}] tasks={st['task_count']} rubrics={st['rubric_count']} "
            f"{anchor_note} asof={st['asof_count']} errors={len(st['errors'])}",
        )
        for err in st["errors"]:
            if split == "ood" and sealed_ood:
                print(f"  [OOD_ERR] {err['id']}: {err['code']}", file=sys.stderr)
            else:
                print(f"  [ERR] {err['id']}: {err['code']} - {err['detail']}", file=sys.stderr)

    for ov in report["overlaps"]:
        print(f"  [OVERLAP] {ov['dev_id']} <-> {ov['ood_id']}: {ov['code']}", file=sys.stderr)

    if report["ok"]:
        total_tasks = sum(report["splits"][s]["task_count"] for s in ("dev", "ood"))
        total_anchors = sum(report["splits"][s]["anchors_total"] for s in ("dev", "ood"))
        print(
            f"DATASET PASS: {total_tasks} tasks (48 Dev + 48 OOD), {total_anchors} source anchors, "
            "0 seal errors, 0 cross-split overlaps.",
        )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
