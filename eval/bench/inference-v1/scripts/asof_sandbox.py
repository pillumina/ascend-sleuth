"""CLI and SampleStore bridge for the as-of sandbox of eval/bench/inference-v1.

The sandbox itself (git-history export, knowledge-base truncation, blinded prompt staging)
is the shared primitive in scripts/eval_bench/asof.py; this module only wires the CLI and
the import into Ascend-Sleuth's native `SampleStore`, and re-exports the primitive's names.
"""

# ruff: noqa: INP001 - Standalone CLI module under eval/bench/inference-v1/scripts/.

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

PACK_DIR = Path(__file__).resolve().parents[1]

_SCRIPTS_DIR = str(PACK_DIR.parents[2] / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

# The implementation lives in scripts/eval_bench/asof.py; this module keeps the original
# names so the CLI, the runner and other packs (e.g. field-scene-v1) can keep importing them.
from eval_bench import asof as _asof  # noqa: E402
from eval_bench.asof import (  # noqa: E402
    _DATE_PATTERNS,
    _SLEUTH_READ_SIDE,
    _discover_mirrors,
    _find_repo_root,
    overlap_origin_keys,
    overlap_strip_set,
    opaque_alias,
    prepare_repo_asof,
    prepare_workspace_asof,
    stage_case_input,
    stage_sleuth_asof,
    truncate_sleuth_kb_asof,
)

REPO_ROOT = _find_repo_root(PACK_DIR)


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
    p_kb.add_argument(
        "--exclude-pr",
        type=int,
        action="append",
        default=[],
        help="Fixing PR number of the evaluated case (repeatable); entries citing it are scrubbed.",
    )
    p_kb.add_argument(
        "--kb-mode", choices=("current-stripped", "asof-git"), default="current-stripped",
        help="current-stripped: today's KB minus the stripped cases; asof-git: the repository as it was at the cutoff.",
    )
    p_kb.add_argument(
        "--strip-origin-key",
        action="append",
        default=[],
        help="Source fingerprint of another evaluation case (repeatable); entries citing it are scrubbed.",
    )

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
        stats = stage_sleuth_asof(
            args.source, args.dest, args.cutoff, exclude_issue=args.exclude_issue, exclude_prs=tuple(args.exclude_pr),
            kb_mode=args.kb_mode, strip_origin_keys=tuple(args.strip_origin_key),
        )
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
