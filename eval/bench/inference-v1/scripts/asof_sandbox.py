"""Time-truncated (as-of) evaluation sandbox and SampleStore bridge for eval/bench/inference-v1.

Provides leak-free historical source checkout, as-of Ascend-Sleuth knowledge base
truncation, spoiler-free prompt staging, and one-command import into Ascend-Sleuth's
native `SampleStore` without mutating tracked repository state by default.
"""

# ruff: noqa: INP001 - Standalone CLI module under eval/bench/inference-v1/scripts/.

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

PACK_DIR = Path(__file__).resolve().parents[1]


def _find_repo_root(start: Path) -> Path:
    for parent in (start, *start.parents):
        if (parent / ".git").exists() or (parent / "scripts" / "evolve").is_dir():
            return parent
    return start.parents[2] if len(start.parents) > 2 else start.parent


REPO_ROOT = _find_repo_root(PACK_DIR)

_DATE_PATTERNS = (
    re.compile(r"(?:created_at|updated_at|date|discovered_at|verified_at)\s*:\s*['\"]?(\d{4}-\d{2}-\d{2})"),
    re.compile(r"转正[：:]\s*knowledge-groom\s+(\d{4}-\d{2}-\d{2})"),
    re.compile(r"\b(\d{4}-\d{2}-\d{2})\b"),
)
_QUARTER_RE = re.compile(r"^(\d{4})-Q([1-4])$")
_SLEUTH_READ_SIDE = (
    "skills",
    "knowledge",
    "references",
    "domain-packs",
    "triage-tree.d",
    "domains.yaml",
    "triage-tree.yaml",
    "AGENTS.md",
    "CLAUDE.md",
)
_STATE_FILES = (
    "ingest-state.json",
    "reference-ingest-state.json",
    "trace-status.yaml",
)
_STATE_DIRS = ("metrics", ".s2-replay", "traces")


def _cutoff_date(cutoff_utc: str) -> str:
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", str(cutoff_utc).strip())
    if not m:
        msg = f"Invalid cutoff_utc timestamp (expected ISO YYYY-MM-DD...): {cutoff_utc!r}"
        raise ValueError(msg)
    return m.group(1)


def _extract_entry_date(text: str) -> str | None:
    for pat in _DATE_PATTERNS[:2]:
        m = pat.search(text)
        if m:
            return m.group(1)
    return None


def _references_issue(text: str, issue_number: int) -> bool:
    num = str(issue_number)
    return bool(
        re.search(rf"(?:issues|pull)/{num}\b", text)
        or re.search(rf"\bVLLM-ASC-{num}\b", text)
        or re.search(rf"vllm-ascend#{num}\b", text),
    )


def opaque_alias(sample_id: str) -> str:
    """Return the opaque case alias shown to contestants instead of the issue-based sample id."""
    return "case-" + hashlib.sha256(str(sample_id).encode("utf-8")).hexdigest()[:12]


def _prune_index_entries(index_path: Path, removed_ids: set[str]) -> int:
    """Drop `- id: <removed_id>` list items from a generated index YAML; return items removed."""
    if not index_path.is_file() or not removed_ids:
        return 0
    lines = index_path.read_text(encoding="utf-8").splitlines(keepends=True)
    out: list[str] = []
    skipping_indent: int | None = None
    removed = 0
    item_re = re.compile(r"^(\s*)- id: (.+?)\s*$")
    for ln in lines:
        if skipping_indent is not None:
            stripped = ln.strip()
            indent = len(ln) - len(ln.lstrip())
            if stripped == "" or (indent > skipping_indent) or (indent == skipping_indent and not ln.lstrip().startswith("- ")):
                continue
            skipping_indent = None
        m = item_re.match(ln)
        if m and m.group(2) in removed_ids:
            skipping_indent = len(m.group(1))
            removed += 1
            continue
        out.append(ln)
    if removed:
        index_path.write_text("".join(out), encoding="utf-8")
    return removed


def _quarter_after_cutoff(name: str, cutoff_day: str) -> bool:
    m = _QUARTER_RE.match(name)
    if not m:
        return False
    year, quarter = int(m.group(1)), int(m.group(2))
    q_start = f"{year:04d}-{(quarter - 1) * 3 + 1:02d}-01"
    return q_start > cutoff_day


def truncate_sleuth_kb_asof(
    workspace: Path,
    cutoff_utc: str,
    *,
    exclude_issue: int | None = None,
) -> dict[str, int]:
    """Truncate a working copy of Ascend-Sleuth to prevent post-cutoff knowledge leakage.

    Preserves static `references/` unless a file explicitly cites `exclude_issue`, removes
    post-cutoff `knowledge/` cases and `postmortems/`, prunes removed IDs from
    `triage-tree.yaml`, and deletes mutable ingestion/metrics state files.

    Args:
        workspace: Mutable working copy of an Ascend-Sleuth checkout (never run on main checkout).
        cutoff_utc: ISO-8601 UTC cutoff timestamp (typically the evaluated issue's `created_at`).
        exclude_issue: Optional GitHub issue number to scrub unconditionally regardless of date.

    Returns:
        Summary counts of kept references, removed post-cutoff files, and removed state artifacts.
    """
    cutoff_day = _cutoff_date(cutoff_utc)
    removed_ids: set[str] = set()
    removed_post_cutoff = 0
    kept_refs = 0
    removed_state = 0

    refs_dir = workspace / "references"
    if refs_dir.is_dir():
        for path in sorted(refs_dir.rglob("*")):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            if exclude_issue is not None and _references_issue(text, exclude_issue):
                path.unlink()
                removed_post_cutoff += 1
            else:
                kept_refs += 1

    kb_dir = workspace / "knowledge"
    if kb_dir.is_dir():
        for path in sorted(kb_dir.rglob("*.yaml")):
            if path.name.startswith("_"):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            entry_day = _extract_entry_date(text)
            is_excluded = exclude_issue is not None and (
                _references_issue(text, exclude_issue) or str(exclude_issue) in path.stem
            )
            if is_excluded or (entry_day is not None and entry_day > cutoff_day):
                removed_ids.add(path.stem)
                path.unlink()
                removed_post_cutoff += 1

    pm_dir = workspace / "postmortems"
    if pm_dir.is_dir():
        for child in sorted(pm_dir.iterdir()):
            if child.is_dir() and _quarter_after_cutoff(child.name, cutoff_day):
                shutil.rmtree(child)
                removed_post_cutoff += 1
            elif child.is_file():
                text = child.read_text(encoding="utf-8", errors="ignore")
                entry_day = _extract_entry_date(text)
                is_excluded = exclude_issue is not None and _references_issue(text, exclude_issue)
                if is_excluded or (entry_day is not None and entry_day > cutoff_day):
                    child.unlink()
                    removed_post_cutoff += 1

    if removed_ids:
        for tree_path in (workspace / "triage-tree.yaml", *sorted((workspace / "knowledge" / "_index").glob("*.list"))):
            if not tree_path.is_file():
                continue
            lines = tree_path.read_text(encoding="utf-8").splitlines(keepends=True)
            kept = [ln for ln in lines if not any(rid in ln for rid in removed_ids)]
            tree_path.write_text("".join(kept), encoding="utf-8")
        # The generated index `knowledge/_index.yaml` carries each case's title and symptoms,
        # so a removed case must disappear from it too, not only from the `.list` shards.
        removed_index_entries = _prune_index_entries(workspace / "knowledge" / "_index.yaml", removed_ids)
    else:
        removed_index_entries = 0

    for fname in _STATE_FILES:
        fpath = workspace / fname
        if fpath.is_file():
            fpath.unlink()
            removed_state += 1
    for dname in _STATE_DIRS:
        dpath = workspace / dname
        if dpath.is_dir():
            shutil.rmtree(dpath)
            removed_state += 1

    return {
        "kept_references": kept_refs,
        "removed_post_cutoff_files": removed_post_cutoff,
        "removed_state_files": removed_state,
        "removed_case_ids": len(removed_ids),
        "removed_index_entries": removed_index_entries,
    }


def stage_sleuth_asof(
    source_root: Path,
    dest_dir: Path,
    cutoff_utc: str,
    *,
    exclude_issue: int | None = None,
) -> dict[str, int]:
    """Export read-side Ascend-Sleuth assets as of `cutoff_utc` into `dest_dir`, then scrub.

    Preferred path (`truncation_method: asof-git`): `git archive` the commit that was HEAD
    at `cutoff_utc` in `source_root`'s own history, so the sandbox is exactly what the
    repository contained at that moment (skills, references and indexes included).
    When `source_root` has git history but no commit precedes the cutoff, the sandbox is left
    empty (`asof-git-empty`): at that moment the repository contained nothing, so there is
    nothing the contestant may see. Fallback (`asof-copy`, only when `source_root` has no git
    history at all): copy the current working tree and rely on `truncate_sleuth_kb_asof`, which
    can only remove knowledge cases that carry a recognised date field. The method used is
    returned in the stats so runners can record it.

    Args:
        source_root: Source Ascend-Sleuth repository root.
        dest_dir: Destination directory created cleanly for the sandboxed run.
        cutoff_utc: ISO-8601 UTC cutoff timestamp.
        exclude_issue: Optional GitHub issue number to scrub unconditionally.

    Returns:
        Truncation statistics from `truncate_sleuth_kb_asof`.
    """
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    method = "asof-copy"
    resolved_sha = None
    if _is_git_repo(source_root):
        rev = subprocess.run(
            ["git", "-C", str(source_root), "rev-list", "-1", f"--before={cutoff_utc}", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if rev.returncode != 0:
            msg = f"git could not resolve a commit before {cutoff_utc!r} in {source_root}: {rev.stderr.strip()}"
            raise ValueError(msg)
        resolved_sha = rev.stdout.strip()
        if resolved_sha:
            ls = subprocess.run(
                ["git", "-C", str(source_root), "ls-tree", "--name-only", resolved_sha],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            present = set(ls.stdout.splitlines())
            paths = [p for p in _SLEUTH_READ_SIDE if p in present]
            if paths:
                archive = subprocess.Popen(
                    ["git", "-C", str(source_root), "archive", "--format=tar", resolved_sha, *paths],
                    stdout=subprocess.PIPE,
                )
                try:
                    subprocess.run(["tar", "-xf", "-", "-C", str(dest_dir)], stdin=archive.stdout, check=True)
                    if archive.wait() != 0:
                        msg = f"git archive failed for {resolved_sha} in {source_root}"
                        raise RuntimeError(msg)
                finally:
                    if archive.stdout is not None:
                        archive.stdout.close()
                method = "asof-git"
    if method == "asof-copy" and _is_git_repo(source_root):
        method = "asof-git-empty"  # git history exists but starts after the cutoff
    if method == "asof-copy":
        for rel in ("skills", "knowledge", "references", "domain-packs", "triage-tree.d"):
            src = source_root / rel
            if src.is_dir():
                shutil.copytree(src, dest_dir / rel, symlinks=False)
        for rel in ("domains.yaml", "triage-tree.yaml", "AGENTS.md", "CLAUDE.md"):
            src = source_root / rel
            if src.is_file():
                shutil.copy2(src, dest_dir / rel)
    stats = truncate_sleuth_kb_asof(dest_dir, cutoff_utc, exclude_issue=exclude_issue)
    stats["truncation_method"] = method
    stats["sleuth_commit"] = resolved_sha if method == "asof-git" else None
    return stats


def _is_git_repo(path: Path) -> bool:
    return (path / ".git").exists() or ((path / "HEAD").is_file() and (path / "objects").is_dir())


def _discover_mirrors(mirrors_dir: Path) -> dict[str, Path]:
    """Discover local git mirrors under `mirrors_dir` (`owner/repo` or flat `<repo>`)."""
    if not mirrors_dir.is_dir():
        msg = f"Mirrors directory does not exist: {mirrors_dir}"
        raise FileNotFoundError(msg)
    found: dict[str, Path] = {}
    for first in sorted(mirrors_dir.iterdir()):
        if not first.is_dir() or first.name.startswith("."):
            continue
        if _is_git_repo(first):
            found[first.name] = first
            continue
        for second in sorted(first.iterdir()):
            if second.is_dir() and not second.name.startswith(".") and _is_git_repo(second):
                found[f"{first.name}/{second.name}"] = second
    return found


def _assert_not_ancestor(mirror_repo: Path, resolved_sha: str, forbid_shas: list[str]) -> None:
    """Reject snapshots whose history already contains any forbidden fixing commit."""
    for sha in forbid_shas:
        if not sha:
            continue
        exists = subprocess.run(
            ["git", "-C", str(mirror_repo), "cat-file", "-e", f"{sha}^{{commit}}"],
            capture_output=True,
            check=False,
        )
        if exists.returncode != 0:
            continue
        anc = subprocess.run(
            ["git", "-C", str(mirror_repo), "merge-base", "--is-ancestor", sha, resolved_sha],
            capture_output=True,
            check=False,
        )
        if anc.returncode == 0:
            msg = f"Time-travel leak: forbidden commit {sha} is an ancestor of {resolved_sha} in {mirror_repo}"
            raise ValueError(msg)


def prepare_repo_asof(
    mirror_repo: Path,
    dest_dir: Path,
    *,
    cutoff_utc: str | None = None,
    pinned_sha: str | None = None,
    forbid_shas: list[str] | None = None,
) -> str:
    """Export a clean history-free source snapshot at `pinned_sha` or `cutoff_utc`.

    Uses `git archive` instead of `git clone` so evaluated agents cannot inspect post-cutoff
    commits via `git log`.

    Args:
        mirror_repo: Local git repository or bare mirror for the target codebase.
        dest_dir: Empty destination directory where source files are extracted.
        cutoff_utc: ISO-8601 UTC cutoff used when `pinned_sha` is omitted.
        pinned_sha: Explicit commit SHA to export; takes precedence over `cutoff_utc`.
        forbid_shas: Optional commit SHAs forbidden from appearing in the exported ancestry.

    Returns:
        Resolved full 40-character commit SHA exported to `dest_dir`.
    """
    if pinned_sha:
        rev_cmd = ["git", "-C", str(mirror_repo), "rev-parse", "--verify", f"{pinned_sha}^{{commit}}"]
    elif cutoff_utc:
        rev_cmd = ["git", "-C", str(mirror_repo), "rev-list", "-1", f"--before={cutoff_utc}", "HEAD"]
    else:
        msg = "Either pinned_sha or cutoff_utc is required."
        raise ValueError(msg)

    rev_proc = subprocess.run(rev_cmd, capture_output=True, text=True, encoding="utf-8", check=True)
    resolved_sha = rev_proc.stdout.strip()
    if not resolved_sha:
        msg = f"No commit found in {mirror_repo} before {cutoff_utc!r}"
        raise ValueError(msg)
    if forbid_shas:
        _assert_not_ancestor(mirror_repo, resolved_sha, forbid_shas)

    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    archive = subprocess.Popen(
        ["git", "-C", str(mirror_repo), "archive", "--format=tar", resolved_sha],
        stdout=subprocess.PIPE,
    )
    try:
        subprocess.run(
            ["tar", "-xf", "-", "-C", str(dest_dir)],
            stdin=archive.stdout,
            check=True,
        )
        if archive.wait() != 0:
            msg = f"git archive failed for {resolved_sha} in {mirror_repo}"
            raise RuntimeError(msg)
    finally:
        if archive.stdout is not None:
            archive.stdout.close()
    return resolved_sha


def prepare_workspace_asof(
    dest_dir: Path,
    *,
    cutoff_utc: str | None = None,
    sample_path: Path | None = None,
    mirrors_dir: Path | None = None,
    repo_paths: dict[str, Path] | None = None,
    include_repos: list[str] | None = None,
    pinned_commits: dict[str, str] | None = None,
    forbid_shas: list[str] | None = None,
) -> dict[str, Any]:
    """Export one or more arbitrary local repositories as history-free as-of snapshots.

    Supports single-repo evaluation as well as arbitrary user-specified multi-repo mirrors
    (e.g., `vllm-ascend` alone, `vllm-ascend + vllm`, or a full local ecosystem mirror root).
    When `sample_path` is provided, automatically reads `asof_cutoff_utc`, `pinned_commits`,
    and `expected.fix_commit` (for leak verification) without copying answer fields into `dest_dir`.

    Args:
        dest_dir: Destination workspace root receiving exported repos and `workspace_manifest.json`.
        cutoff_utc: ISO-8601 UTC cutoff timestamp; optional if `sample_path` is supplied.
        sample_path: Optional `eval/bench/inference-v1/samples/*.yaml` supplying cutoff, pins, and fix SHA.
        mirrors_dir: Optional directory containing git mirrors (`owner/repo` or `<repo>`).
        repo_paths: Optional explicit mapping `repo_key -> local_git_path` for arbitrary repos.
        include_repos: Optional filter restricting which repo keys from `mirrors_dir` are exported.
        pinned_commits: Optional mapping `repo_key -> commit_sha` overriding `--cutoff` per repo.
        forbid_shas: Optional commit SHAs forbidden from appearing in any exported repo ancestry.

    Returns:
        Workspace summary dict with `cutoff_utc`, `exported` (`repo_key -> sha`), and
        `skipped_post_cutoff` (repos with no commit prior to `cutoff_utc`).
    """
    pins: dict[str, str] = dict(pinned_commits or {})
    forbidden: list[str] = list(forbid_shas or [])
    effective_cutoff = cutoff_utc
    if sample_path is not None:
        raw = yaml.safe_load(sample_path.read_text(encoding="utf-8"))
        proposed = raw.get("proposed") or {}
        expected = raw.get("expected") or {}
        if not effective_cutoff:
            effective_cutoff = str(proposed.get("asof_cutoff_utc") or "")
        for key, sha in (proposed.get("pinned_commits") or {}).items():
            pins.setdefault(str(key), str(sha))
        fix_sha = expected.get("fix_commit")
        if fix_sha:
            forbidden.append(str(fix_sha))
        for extra_sha in proposed.get("fixing_pr_merge_shas") or []:
            if extra_sha and str(extra_sha) not in forbidden:
                forbidden.append(str(extra_sha))
    if not effective_cutoff:
        msg = "Either cutoff_utc or sample_path with asof_cutoff_utc is required."
        raise ValueError(msg)

    targets: dict[str, Path] = {}
    if mirrors_dir is not None:
        discovered = _discover_mirrors(mirrors_dir)
        if include_repos:
            missing = [r for r in include_repos if r not in discovered]
            if missing:
                msg = f"Requested repo(s) not found under {mirrors_dir}: {missing}"
                raise FileNotFoundError(msg)
            for key in include_repos:
                targets[key] = discovered[key]
        else:
            targets.update(discovered)
    if repo_paths:
        for key, path in repo_paths.items():
            if not _is_git_repo(path):
                msg = f"Not a git repository: {path}"
                raise ValueError(msg)
            targets[key] = path
    if not targets:
        msg = "No repositories selected; provide --mirrors-dir and/or --repo-path."
        raise ValueError(msg)

    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    exported: dict[str, str] = {}
    skipped: list[str] = []
    for key in sorted(targets.keys()):
        mirror = targets[key]
        pin = pins.get(key)
        repo_dest = dest_dir.joinpath(*key.split("/"))
        if not pin:
            chk = subprocess.run(
                ["git", "-C", str(mirror), "rev-list", "-1", f"--before={effective_cutoff}", "HEAD"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            if not chk.stdout.strip():
                skipped.append(key)
                continue
        sha = prepare_repo_asof(
            mirror,
            repo_dest,
            cutoff_utc=effective_cutoff,
            pinned_sha=pin,
            forbid_shas=forbidden,
        )
        exported[key] = sha

    summary = {
        "cutoff_utc": effective_cutoff,
        "exported": exported,
        "skipped_post_cutoff": skipped,
    }
    (dest_dir / "workspace_manifest.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return summary


def stage_case_input(
    sample_path: Path,
    out_dir: Path,
    *,
    include_title: bool = False,
    opaque_id: bool = True,
) -> Path:
    """Write a blinded, answer-free problem statement for agent execution.

    Strips `expected`, `fixing_pr_refs`, and (by default) the issue `title` so root-cause
    clues embedded in upstream issue titles do not leak into evaluation. With `opaque_id`
    (the default) the sample id, which is the upstream GitHub issue number, is replaced by a
    hash alias in both the header and `case_meta.json`, so a contestant with network access
    cannot look the issue up. `case_meta.json` deliberately omits stratification labels
    (`tier`, `root_cause_axis`, `difficulty`): they narrow the search space for the contestant.

    Args:
        sample_path: Path to an `eval/bench/inference-v1/samples/*.yaml` sample file.
        out_dir: Output directory receiving `problem.md` and `case_meta.json`.
        include_title: Whether to include the upstream issue title in `problem.md`.
        opaque_id: Replace the issue-based sample id with a hash alias (default True).

    Returns:
        Path to the written `problem.md`.
    """
    raw = yaml.safe_load(sample_path.read_text(encoding="utf-8"))
    inp = raw.get("input") or {}
    proposed = raw.get("proposed") or {}
    out_dir.mkdir(parents=True, exist_ok=True)

    shown_id = opaque_alias(str(raw["id"])) if opaque_id else str(raw["id"])
    header = f"# Problem: {shown_id}\n\n"
    if include_title and inp.get("title"):
        header += f"## Title\n\n{inp['title']}\n\n"
    body = str(inp.get("body") or inp.get("phenomenon") or "").strip()
    problem_path = out_dir / "problem.md"
    problem_path.write_text(f"{header}## Report\n\n{body}\n", encoding="utf-8")

    meta = {
        "id": shown_id,
        "repo": proposed.get("repo", "vllm-project/vllm-ascend"),
        "required_repos": proposed.get("required_repos") or [proposed.get("repo", "vllm-project/vllm-ascend")],
        "asof_cutoff_utc": proposed.get("asof_cutoff_utc"),
        "pinned_commits": proposed.get("pinned_commits") or {},
    }
    (out_dir / "case_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return problem_path


def import_to_sleuth_store(
    samples_dir: Path,
    sleuth_root: Path,
    *,
    target: str = "field",
    purpose: str = "evaluation",
    sample_ids: list[str] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Import inference-v1 samples into Ascend-Sleuth's native SampleStore.

    Args:
    samples_dir: Directory containing `eval/bench/inference-v1/samples/*.yaml`.
        sleuth_root: Target Ascend-Sleuth repository root.
        target: Destination pool (`"field"` writes `.s2-replay/evolve/samples/`; `"core"`
            writes `eval/samples/` and requires `purpose` in `{"test", "regression"}`).
        purpose: Sample purpose (`"evaluation"`, `"regression"`, or `"test"`).
        sample_ids: Optional subset of sample IDs to import; imports all when omitted.
        dry_run: When True, validate and report actions without writing files.

    Returns:
        Summary dict with `imported`, `skipped_existing`, and `target_dir`.
    """
    if target not in ("field", "core"):
        msg = f"target must be 'field' or 'core', got {target!r}"
        raise ValueError(msg)
    if target == "core" and purpose not in ("test", "regression"):
        msg = "target='core' requires purpose in ('test', 'regression') per SampleStore.export_core."
        raise ValueError(msg)

    scripts_dir = str(sleuth_root / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    # Lazy import from target sleuth_root so the script stays portable outside the repo cwd.
    from evolve.contracts import Sample
    from evolve.samples import SampleStore

    store = SampleStore(root=sleuth_root)
    # Scan stems directly because some upstream eval/samples/*.yaml files have unquoted numeric YAML IDs
    # that trip SampleStore.read_all()'s mixed str/int sort.
    existing_ids: set[str] = set()
    for scan_dir in (store.samples_dir, store.core_dir):
        if scan_dir.is_dir():
            existing_ids.update(p.stem for p in scan_dir.glob("*.yaml"))
    dest_dir = store.core_dir if target == "core" else store.samples_dir
    wanted = set(sample_ids) if sample_ids else None

    imported: list[str] = []
    skipped: list[str] = []
    for path in sorted(samples_dir.glob("*.yaml")):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        sample = Sample.from_dict(raw)
        if wanted is not None and sample.id not in wanted:
            continue
        if sample.id in existing_ids:
            skipped.append(sample.id)
            continue
        sample.origin = target
        sample.purpose = purpose
        sample.validate(require_answer=True)
        if not dry_run:
            dest_dir.mkdir(parents=True, exist_ok=True)
            out = yaml.safe_dump(sample.to_dict(), sort_keys=False, allow_unicode=True, default_flow_style=False)
            (dest_dir / f"{sample.id}.yaml").write_text(out if out.endswith("\n") else out + "\n", encoding="utf-8")
        imported.append(sample.id)
    return {
        "imported": imported,
        "skipped_existing": skipped,
        "target_dir": str(dest_dir),
        "dry_run": dry_run,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="As-of sandbox and SampleStore bridge for eval/bench/inference-v1.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_stage = sub.add_parser("stage-input", help="Write spoiler-free problem.md and case_meta.json.")
    p_stage.add_argument("sample", type=Path, help="Path to a sample YAML file.")
    p_stage.add_argument("--out", type=Path, required=True, help="Output directory.")
    p_stage.add_argument("--include-title", action="store_true", help="Include upstream issue title.")
    p_stage.add_argument("--raw-id", action="store_true", help="Keep the issue-based sample id instead of the hash alias.")

    p_kb = sub.add_parser("truncate-kb", help="Stage an as-of truncated working copy of Ascend-Sleuth.")
    p_kb.add_argument("--source", type=Path, default=REPO_ROOT, help="Source Ascend-Sleuth repo root.")
    p_kb.add_argument("--dest", type=Path, required=True, help="Destination sandbox directory.")
    p_kb.add_argument("--cutoff", required=True, help="ISO-8601 UTC cutoff timestamp.")
    p_kb.add_argument("--exclude-issue", type=int, default=None, help="Issue number to scrub unconditionally.")

    p_repo = sub.add_parser("prepare-repo", help="Export a single history-free source snapshot at cutoff/SHA.")
    p_repo.add_argument("--mirror", type=Path, required=True, help="Local git repo/mirror path.")
    p_repo.add_argument("--dest", type=Path, required=True, help="Destination snapshot directory.")
    p_repo.add_argument("--cutoff", default=None, help="ISO-8601 UTC cutoff timestamp.")
    p_repo.add_argument("--pinned-sha", default=None, help="Exact commit SHA to export.")
    p_repo.add_argument("--forbid-sha", action="append", default=[], help="Fixing commit SHA forbidden in ancestry.")

    p_ws = sub.add_parser(
        "prepare-workspace",
        help="Export 1..N arbitrary local repos at cutoff/sample pins with zero-leak verification.",
    )
    p_ws.add_argument("--dest", type=Path, required=True, help="Destination workspace directory.")
    p_ws.add_argument("--sample", type=Path, default=None, help="Optional sample YAML supplying cutoff/pins/fix SHA.")
    p_ws.add_argument("--cutoff", default=None, help="ISO-8601 UTC cutoff timestamp (overrides sample when set).")
    p_ws.add_argument("--mirrors-dir", type=Path, default=None, help="Root dir of local mirrors (owner/repo).")
    p_ws.add_argument("--repo", action="append", default=[], help="Filter specific owner/repo key(s) from mirrors-dir.")
    p_ws.add_argument(
        "--repo-path",
        action="append",
        default=[],
        help="Explicit repo mapping `owner/repo=/abs/path` (repeatable for arbitrary local repos).",
    )
    p_ws.add_argument(
        "--forbid-sha",
        action="append",
        default=[],
        help="Extra fixing commit SHA forbidden in ancestry.",
    )

    p_imp = sub.add_parser("import-to-sleuth", help="Import inference-v1 samples into native SampleStore.")
    p_imp.add_argument("--samples-dir", type=Path, default=PACK_DIR / "samples")
    p_imp.add_argument("--sleuth-root", type=Path, default=REPO_ROOT)
    p_imp.add_argument("--target", choices=("field", "core"), default="field")
    p_imp.add_argument("--purpose", choices=("evaluation", "regression", "test"), default="evaluation")
    p_imp.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for as-of sandbox utilities."""
    args = _build_parser().parse_args(argv)
    if args.cmd == "stage-input":
        out = stage_case_input(args.sample, args.out, include_title=args.include_title, opaque_id=not args.raw_id)
        print(json.dumps({"problem_md": str(out)}, ensure_ascii=False))
    elif args.cmd == "truncate-kb":
        stats = stage_sleuth_asof(args.source, args.dest, args.cutoff, exclude_issue=args.exclude_issue)
        print(json.dumps(stats, ensure_ascii=False))
    elif args.cmd == "prepare-repo":
        sha = prepare_repo_asof(
            args.mirror,
            args.dest,
            cutoff_utc=args.cutoff,
            pinned_sha=args.pinned_sha,
            forbid_shas=args.forbid_sha,
        )
        print(json.dumps({"resolved_sha": sha, "dest": str(args.dest)}, ensure_ascii=False))
    elif args.cmd == "prepare-workspace":
        repo_paths: dict[str, Path] = {}
        for spec in args.repo_path:
            if "=" not in spec:
                msg = f"--repo-path must use `owner/repo=/path` format, got {spec!r}"
                raise ValueError(msg)
            key, raw_path = spec.split("=", 1)
            repo_paths[key.strip()] = Path(raw_path.strip())
        summary = prepare_workspace_asof(
            args.dest,
            cutoff_utc=args.cutoff,
            sample_path=args.sample,
            mirrors_dir=args.mirrors_dir,
            repo_paths=repo_paths or None,
            include_repos=args.repo or None,
            forbid_shas=args.forbid_sha,
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    elif args.cmd == "import-to-sleuth":
        res = import_to_sleuth_store(
            args.samples_dir,
            args.sleuth_root,
            target=args.target,
            purpose=args.purpose,
            dry_run=args.dry_run,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
