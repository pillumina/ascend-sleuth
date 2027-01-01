#!/usr/bin/env python3
"""Zero-dependency dataset integrity, anti-leakage, and OOD SHA-256 seal validator.

Error messages never print prompt text: they only name the case id and the leaked reference.

Pure Python 3.11+ standard library only. Designed for standalone execution inside
ascend-sleuth's external evaluation branch (`eval/bench/pr-lookup-v1/`).

Usage:
    python3 eval/bench/pr-lookup-v1/scripts/validate_dataset.py
    python3 eval/bench/pr-lookup-v1/scripts/validate_dataset.py --mirrors-dir /path/to/mirrors
    python3 eval/bench/pr-lookup-v1/scripts/validate_dataset.py --json
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[4] / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
from eval_bench import pack as _pack, seal, tasks as _tasks  # noqa: E402

runner = _pack.load_sibling("run_pr_lookup_eval", __file__)

VALID_SPLITS = {"dev", "ood"}
VALID_TRACKS = {
    "T1_post_merge",
    "T2_preflight_audit",
    "T3_hotfix_release",
    "T4a_unfixed_neg",
    "T4b_cross_repo_fixed",
}
VALID_DOMAINS = {"pd", "dist", "ops", "runtime", "model"}
VALID_STATUSES = {
    "ALREADY_FIXED",
    "CROSS_REPO_ALREADY_FIXED",
    "NO_EXISTING_FIX",
    "CLEAN_SAFE",
}
VALID_TAG_VERDICTS = {"AFFECTED", "PARTIAL", "FIXED", "SAFE"}

PRIVATE_IP_RE = re.compile(
    r"\b(?:(?:10|9|7|100)\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}\b",
)
USER_HOME_RE = re.compile(r"/(?:home|Users)/(?!<USER>)[A-Za-z0-9_.-]+")
INTERNAL_URL_RE = re.compile(r"https?://[^\s)\"'>]*(?:obs\.cn-|huawei\.com)", re.IGNORECASE)
FORBIDDEN_PATH_RE = re.compile(
    r"(?:/(?:home|Users)/(?!<USER>)[A-Za-z0-9_.-]+|file:///)",
)


def sha256_file(path: Path) -> str:
    """SHA-256 of a file's bytes (shared primitive: scripts/eval_bench/seal.py)."""
    return seal.sha256_file(path)


def norm_pr_ref(repo: str, pr: int | str) -> str:
    return f"{repo.strip().lower()}#{int(pr)}"


def parse_pr_ref_str(ref: str) -> str | None:
    tok = ref.strip().split()[0]
    m = re.match(r"^([^#!]+)[#!]([0-9]+)$", tok)
    if not m:
        return None
    return f"{m.group(1).strip().lower()}#{int(m.group(2))}"


def resolve_repo_mirror(mirrors_dirs: list[Path], repo_slug: str) -> Path | None:
    rel = Path(repo_slug)
    for root in mirrors_dirs:
        cand = root / rel
        if cand.is_dir():
            return cand
        # Case-insensitive fallback for owner/repo casing differences
        parts = repo_slug.split("/")
        if len(parts) == 2 and root.is_dir():
            owner_l, name_l = parts[0].lower(), parts[1].lower()
            for o_dir in root.iterdir():
                if o_dir.is_dir() and o_dir.name.lower() == owner_l:
                    for r_dir in o_dir.iterdir():
                        if r_dir.is_dir() and r_dir.name.lower() == name_l:
                            return r_dir
    return None


def check_git_mirrors(
    mirrors_dirs: list[Path],
    oracles: list[dict[str, Any]],
    errors: list[str],
) -> dict[str, int]:
    """Optional live git verification against one or more `<mirrors-dir>/<owner>/<repo>` roots."""
    stats = {"commits_verified": 0, "tags_verified": 0, "ancestry_checks": 0}
    va_repo = resolve_repo_mirror(mirrors_dirs, "vllm-project/vllm-ascend")
    va_tags: set[str] | None = None
    if va_repo is not None:
        out = subprocess.check_output(
            ["git", "-C", str(va_repo), "tag", "-l"],
            text=True,
            encoding="utf-8",
        )
        va_tags = set(out.splitlines())
    else:
        errors.append(f"[MIRROR] missing vllm-project/vllm-ascend under {mirrors_dirs}")
        return stats

    def _in_tag(sha: str, tag: str) -> bool:
        return (
            subprocess.run(
                ["git", "-C", str(va_repo), "merge-base", "--is-ancestor", sha, tag],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            ).returncode
            == 0
        )

    for o in oracles:
        cid = o["case_id"]
        for t in o.get("target_tags", []):
            if va_tags is not None and t not in va_tags:
                errors.append(f"[MIRROR] {cid}: target_tag {t!r} not found in git tags")
            else:
                stats["tags_verified"] += 1

        for f in o.get("expected_fixes", []):
            repo_dir = resolve_repo_mirror(mirrors_dirs, f["repo"])
            if repo_dir is None:
                errors.append(f"[MIRROR] {cid}: missing repo mirror {f['repo']}")
                continue
            r = subprocess.run(
                ["git", "-C", str(repo_dir), "cat-file", "-e", f"{f['sha']}^{{commit}}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if r.returncode != 0:
                errors.append(f"[MIRROR] {cid}: commit {f['sha']} missing in {f['repo']}")
            else:
                stats["commits_verified"] += 1

        per_pr = o.get("per_pr_tag_matrix", {})
        sha_by_ref = {
            f"{f['repo']}#{f['pr']}": f["sha"]
            for f in o.get("expected_fixes", [])
            if f["repo"] == "vllm-project/vllm-ascend"
        }
        for ref, tag_map in per_pr.items():
            sha = sha_by_ref.get(ref)
            if not sha:
                errors.append(f"[MIRROR] {cid}: per_pr_tag_matrix ref {ref} missing SHA")
                continue
            for t, expected_v in tag_map.items():
                actual_v = "FIXED" if _in_tag(sha, t) else "AFFECTED"
                stats["ancestry_checks"] += 1
                if actual_v != expected_v:
                    errors.append(
                        f"[MIRROR] {cid}: ancestry mismatch for {ref} @ {t}: "
                        f"oracle={expected_v} actual={actual_v}",
                    )
    return stats


def validate_dataset(
    dataset_root: Path,
    *,
    mirrors_dirs: list[Path] | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    manifest_path = dataset_root / "manifest.json"
    if not manifest_path.is_file():
        return {"ok": False, "errors": [f"Missing manifest.json at {manifest_path}"]}

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    cases = manifest.get("cases", [])
    if not isinstance(cases, list) or not cases:
        errors.append("manifest.json: 'cases' must be a non-empty list")
        return {"ok": False, "errors": errors}
    errors.extend(_tasks.validate_pack_tasks(dataset_root))

    # 1. Load blacklist (portable JSON bundled inside dataset_root)
    bl_rel = manifest.get("blacklist_file", "blacklist_inference_v1.json")
    bl_path = dataset_root / bl_rel
    bl_issues: set[str] = set()
    bl_prs: set[str] = set()
    if not bl_path.is_file():
        errors.append(f"Missing blacklist file: {bl_rel}")
    else:
        bl = json.loads(bl_path.read_text(encoding="utf-8"))
        bl_issues = {s.strip().lower() for s in bl.get("excluded_issues", [])}
        for s in bl.get("excluded_fixing_pr_refs", []):
            norm = parse_pr_ref_str(s)
            if norm:
                bl_prs.add(norm)

    # 2. Per-case structural, SHA-256, leakage, and semantic audit
    seen_ids: set[str] = set()
    dev_issues: set[str] = set()
    ood_issues: set[str] = set()
    dev_origins: set[str] = set()
    ood_origins: set[str] = set()
    dev_prs: set[str] = set()
    ood_prs: set[str] = set()
    seen_ood_pr_owner: dict[str, str] = {}
    computed_ood_files: dict[str, str] = {}
    oracles: list[dict[str, Any]] = []

    split_counts: Counter[str] = Counter()
    dev_domains: Counter[str] = Counter()
    ood_domains: Counter[str] = Counter()
    dev_tracks: Counter[str] = Counter()
    ood_tracks: Counter[str] = Counter()
    leak_errors = 0
    seal_errors = 0
    blacklist_hits = 0

    for entry in cases:
        cid = entry.get("case_id", "<missing>")
        split = entry.get("split")
        if cid in seen_ids:
            errors.append(f"Duplicate case_id: {cid}")
        seen_ids.add(cid)

        if split not in VALID_SPLITS:
            errors.append(f"{cid}: invalid split {split!r}")
            continue
        split_counts[split] += 1

        prompt_rel = entry.get("prompt_file", "")
        meta_rel = entry.get("case_meta_file", "")
        oracle_rel = entry.get("oracle_file", "")
        prompt_path = dataset_root / prompt_rel
        meta_path = dataset_root / meta_rel
        oracle_path = dataset_root / oracle_rel

        for label, p in [("prompt", prompt_path), ("case_meta", meta_path), ("oracle", oracle_path)]:
            if not p.is_file():
                errors.append(f"{cid}: missing {label} file {p.relative_to(dataset_root)}")

        if not (prompt_path.is_file() and meta_path.is_file() and oracle_path.is_file()):
            continue

        # SHA-256 integrity checks
        p_sha = sha256_file(prompt_path)
        m_sha = sha256_file(meta_path)
        o_sha = sha256_file(oracle_path)
        if p_sha != entry.get("prompt_sha256"):
            errors.append(f"[SEAL] {cid}: prompt_sha256 mismatch")
            seal_errors += 1
        if m_sha != entry.get("case_meta_sha256"):
            errors.append(f"[SEAL] {cid}: case_meta_sha256 mismatch")
            seal_errors += 1
        if o_sha != entry.get("oracle_sha256"):
            errors.append(f"[SEAL] {cid}: oracle_sha256 mismatch")
            seal_errors += 1

        if split == "ood":
            computed_ood_files[prompt_rel] = p_sha
            computed_ood_files[meta_rel] = m_sha
            computed_ood_files[oracle_rel] = o_sha

        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        oracle = json.loads(oracle_path.read_text(encoding="utf-8"))
        prompt_text = prompt_path.read_text(encoding="utf-8")
        meta_text = meta_path.read_text(encoding="utf-8")
        oracles.append(oracle)

        # Consistency between manifest, case_meta, oracle
        errors.extend(
            f"{cid}: field {field!r} mismatch across manifest/meta/oracle"
            for field in ("case_id", "split", "track", "domain", "hardware", "asof_cutoff_utc", "target_tags", "origin_key")
            if meta.get(field) != entry.get(field) or oracle.get(field) != entry.get(field)
        )

        track = oracle["track"]
        domain = oracle["domain"]
        status = oracle["expected_status"]
        if track not in VALID_TRACKS:
            errors.append(f"{cid}: invalid track {track!r}")
        if domain not in VALID_DOMAINS:
            errors.append(f"{cid}: invalid domain {domain!r}")
        if status not in VALID_STATUSES:
            errors.append(f"{cid}: invalid expected_status {status!r}")

        if split == "dev":
            dev_domains[domain] += 1
            dev_tracks[track] += 1
        else:
            ood_domains[domain] += 1
            ood_tracks[track] += 1

        # Ensure blind case_meta contains NO oracle fields
        forbidden_keys = (
            "expected_fixes",
            "expected_status",
            "tag_matrix",
            "per_pr_tag_matrix",
            "unfixed_future_prs",
        )
        for forbidden_key in forbidden_keys:
            if forbidden_key in meta:
                errors.append(f"[LEAK] {cid}: case_meta.json contains oracle key {forbidden_key!r}")
                leak_errors += 1

        # What the runner actually hands to contestants must not carry answer-category labels.
        # (`track` such as `T4a_unfixed_neg` and `symptom_type` such as `clean_control` say
        # what the right answer is.) The on-disk case_meta.json keeps them for stratification;
        # the runner's sanitized view must drop them.
        view = runner.sanitize_meta(meta)
        for label_key in ("track", "symptom_type", *forbidden_keys):
            if label_key in view:
                errors.append(f"[LEAK] {cid}: contestant-facing meta view contains {label_key!r}")
                leak_errors += 1
        if view.get("case_id") != cid:
            errors.append(f"{cid}: contestant-facing meta view lost or changed case_id")

        # Prompt non-empty & zero sanitization/local-path leaks
        if len(prompt_text.strip()) < 200:
            errors.append(f"{cid}: prompt.md unexpectedly short ({len(prompt_text.strip())} chars)")
        if FORBIDDEN_PATH_RE.search(prompt_text) or FORBIDDEN_PATH_RE.search(meta_text):
            errors.append(f"[LEAK] {cid}: unredacted host-specific path found in blind input")
            leak_errors += 1
        if PRIVATE_IP_RE.search(prompt_text):
            errors.append(f"[SANITIZE] {cid}: unredacted internal IP found in prompt.md")
            leak_errors += 1
        if USER_HOME_RE.search(prompt_text):
            errors.append(f"[SANITIZE] {cid}: unredacted user home path found in prompt.md")
            leak_errors += 1
        if INTERNAL_URL_RE.search(prompt_text):
            errors.append(f"[SANITIZE] {cid}: unredacted internal URL found in prompt.md")
            leak_errors += 1

        # Blacklist & split isolation checks
        src_issue = oracle.get("provenance", {}).get("source_issue")
        if src_issue:
            src_norm = src_issue.strip().lower()
            if src_norm in bl_issues:
                errors.append(f"[BLACKLIST] {cid}: source_issue {src_issue} overlaps eval/bench/inference-v1")
                blacklist_hits += 1
            (dev_issues if split == "dev" else ood_issues).add(src_norm)

        # 来源指纹：没有公开 GitHub 号的样本用它标识来源，跨集重复即查重
        src_origin = entry.get("origin_key")
        if src_origin:
            origin_norm = str(src_origin).strip().lower()
            (dev_origins if split == "dev" else ood_origins).add(origin_norm)

        expected_fixes = oracle.get("expected_fixes", [])
        if status in ("ALREADY_FIXED", "CROSS_REPO_ALREADY_FIXED") and not expected_fixes:
            errors.append(f"{cid}: positive status {status} must have non-empty expected_fixes")
        if status in ("NO_EXISTING_FIX", "CLEAN_SAFE") and expected_fixes:
            errors.append(f"{cid}: negative status {status} must have empty expected_fixes")

        asof = oracle["asof_cutoff_utc"]
        issue_created = oracle.get("provenance", {}).get("issue_created_at_utc")

        for f in expected_fixes:
            ref_norm = norm_pr_ref(f["repo"], f["pr"])
            if ref_norm in bl_prs:
                errors.append(f"[BLACKLIST] {cid}: expected_fix {ref_norm} overlaps eval/bench/inference-v1")
                blacklist_hits += 1
            if split == "dev":
                dev_prs.add(ref_norm)
            else:
                ood_prs.add(ref_norm)
                if ref_norm in seen_ood_pr_owner:
                    errors.append(
                        f"[OVERLAP] intra-OOD duplicate PR {ref_norm} in {seen_ood_pr_owner[ref_norm]} and {cid}",
                    )
                seen_ood_pr_owner[ref_norm] = cid

            # Temporal check: merged_at_utc <= asof_cutoff_utc
            if f["merged_at_utc"] > asof:
                errors.append(f"[TIME] {cid}: fix {ref_norm} merged ({f['merged_at_utc']}) > asof ({asof})")
            if track in ("T1_post_merge", "T4b_cross_repo_fixed") and (
                not issue_created or f["merged_at_utc"] >= issue_created
            ):
                errors.append(f"[TIME] {cid}: post-merge violation for {ref_norm}")

            # Zero PR# / SHA leakage in blind input.
            pr_s = str(f["pr"])
            sha7 = f["sha"][:7]
            if f"#{pr_s}" in prompt_text or f"pull/{pr_s}" in prompt_text or sha7 in prompt_text:
                errors.append(f"[LEAK] {cid}: expected fix {ref_norm} ({sha7}) leaked in prompt.md")
                leak_errors += 1

        # Unfixed future PRs check against blacklist & prompt leak
        for uf in oracle.get("unfixed_future_prs", []):
            uf_norm = parse_pr_ref_str(uf)
            if uf_norm:
                if uf_norm in bl_prs:
                    errors.append(f"[BLACKLIST] {cid}: unfixed_future_pr {uf_norm} overlaps eval/bench/inference-v1")
                    blacklist_hits += 1
                pr_num = uf_norm.split("#")[1]
                if f"#{pr_num}" in prompt_text or f"pull/{pr_num}" in prompt_text:
                    errors.append(f"[LEAK] {cid}: future PR #{pr_num} leaked in prompt.md")
                    leak_errors += 1

        # Verify tag_matrix internal consistency with per_pr_tag_matrix
        tm = oracle.get("tag_matrix", {})
        ppm = oracle.get("per_pr_tag_matrix", {})
        for t, v in tm.items():
            if v not in VALID_TAG_VERDICTS:
                errors.append(f"{cid}: invalid tag verdict {v!r} for {t}")
        if status == "ALREADY_FIXED" and ppm:
            for t in oracle["target_tags"]:
                vals = [m_t[t] for m_t in ppm.values() if t in m_t]
                if not vals:
                    errors.append(f"{cid}: missing per_pr_tag_matrix entries for {t}")
                    continue
                expected_agg = (
                    "FIXED" if all(x == "FIXED" for x in vals)
                    else ("AFFECTED" if all(x == "AFFECTED" for x in vals) else "PARTIAL")
                )
                if tm.get(t) != expected_agg:
                    errors.append(f"{cid}: tag_matrix[{t}]={tm.get(t)} != derived {expected_agg}")

    # 3. Cross-split overlap checks
    shared_issues = dev_issues & ood_issues
    shared_prs = dev_prs & ood_prs
    shared_origins = dev_origins & ood_origins
    if shared_issues:
        errors.append(f"[OVERLAP] dev & ood share issues: {sorted(shared_issues)}")
    if shared_prs:
        errors.append(f"[OVERLAP] dev & ood share PRs: {sorted(shared_prs)}")
    if shared_origins:
        errors.append(f"[OVERLAP] dev & ood share source fingerprints: {sorted(shared_origins)}")

    # 4. OOD bundle SHA-256 seal check
    ood_seal = manifest.get("ood_seal", {})
    sealed_files = ood_seal.get("files", {})
    if sealed_files != computed_ood_files:
        errors.append(
            f"[SEAL] ood_seal.files mismatch (expected {len(sealed_files)} files, got {len(computed_ood_files)})",
        )
        seal_errors += 1
    computed_bundle = seal.bundle_sha256(computed_ood_files)
    if computed_bundle != ood_seal.get("ood_bundle_sha256"):
        expected_bundle = ood_seal.get("ood_bundle_sha256")
        errors.append(
            f"[SEAL] ood_bundle_sha256 mismatch: expected={expected_bundle} computed={computed_bundle}",
        )
        seal_errors += 1

    # 5. Balance assertions
    expected_dev_domains = dict.fromkeys(VALID_DOMAINS, 4)
    expected_ood_domains = dict.fromkeys(VALID_DOMAINS, 8)
    if dict(dev_domains) != expected_dev_domains:
        errors.append(f"[BALANCE] dev domains {dict(dev_domains)} != {expected_dev_domains}")
    if dict(ood_domains) != expected_ood_domains:
        errors.append(f"[BALANCE] ood domains {dict(ood_domains)} != {expected_ood_domains}")

    # 6. Check zero forbidden local tokens anywhere in top-level metadata/scripts
    for extra in ("manifest.json", "blacklist_inference_v1.json", "README.md", "SCHEMA.md", "CATALOG.md"):
        ep = dataset_root / extra
        if ep.is_file():
            txt = ep.read_text(encoding="utf-8")
            if FORBIDDEN_PATH_RE.search(txt):
                errors.append(f"[PORTABILITY] {extra} contains host-specific absolute path")

    # 7. Optional live git mirror audit
    mirror_stats: dict[str, int] | None = None
    if mirrors_dirs:
        mirror_stats = check_git_mirrors(mirrors_dirs, oracles, errors)

    return {
        "ok": len(errors) == 0,
        "dataset_root": str(dataset_root),
        "counts": {
            "total": len(cases),
            "dev": split_counts["dev"],
            "ood": split_counts["ood"],
            "dev_tracks": dict(dev_tracks),
            "ood_tracks": dict(ood_tracks),
            "dev_domains": dict(dev_domains),
            "ood_domains": dict(ood_domains),
            "blacklist_issues": len(bl_issues),
            "blacklist_prs": len(bl_prs),
            "ood_sealed_files": len(computed_ood_files),
        },
        "ood_bundle_sha256": computed_bundle,
        "seal_errors": seal_errors,
        "leak_errors": leak_errors,
        "blacklist_hits": blacklist_hits,
        "cross_split_overlaps": len(shared_issues) + len(shared_prs) + len(shared_origins),
        "mirror_stats": mirror_stats,
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate eval/bench/pr-lookup-v1 (PR-Bench v1.0) dataset integrity & OOD SHA-256 seal.",
    )
    parser.add_argument(
        "--dataset-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Path to pr-lookup-v1 dataset root (default: script's parent directory).",
    )
    parser.add_argument(
        "--mirrors-dir",
        type=Path,
        action="append",
        default=None,
        help=(
            "Optional local mirrors root (<mirrors-dir>/<owner>/<repo>, repeatable) "
            "for live git SHA/tag/ancestry verification."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit full validation report as JSON.",
    )
    args = parser.parse_args(argv)

    res = validate_dataset(
        args.dataset_root.resolve(),
        mirrors_dirs=[p.resolve() for p in args.mirrors_dir] if args.mirrors_dir else None,
    )

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        c = res["counts"]
        print(
            f"[DEV] cases={c['dev']} domains={c['dev_domains']} tracks={c['dev_tracks']}",
        )
        print(
            f"[OOD] cases={c['ood']} sealed_files={c['ood_sealed_files']} "
            f"bundle_sha256={res['ood_bundle_sha256'][:16]}...",
        )
        print(
            f"[BLACKLIST] inference-v1 excluded_issues={c['blacklist_issues']} "
            f"excluded_prs={c['blacklist_prs']} hits={res['blacklist_hits']}",
        )
        if res["mirror_stats"] is not None:
            ms = res["mirror_stats"]
            print(
                f"[MIRROR] commits={ms['commits_verified']} tags={ms['tags_verified']} "
                f"ancestry_checks={ms['ancestry_checks']}",
            )
        if res["ok"]:
            print(
                f"DATASET PASS: {c['total']} cases ({c['dev']} Dev + {c['ood']} OOD), "
                f"0 seal errors, 0 leakage errors, 0 blacklist hits, 0 cross-split overlaps.",
            )
        else:
            print(f"DATASET FAIL: {len(res['errors'])} error(s):")
            for err in res["errors"][:30]:
                print(f"  - {err}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
