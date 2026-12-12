"""Publish completed offline comparisons to the RSI observatory's store."""
from difflib import unified_diff
from pathlib import Path
from uuid import uuid4

from exec_log_path import resolve_checkout_dir
from evolve.contracts import now_iso
from evolve.experiments import validate_experiment
from evolve.store import open_store


def add_record_option(parser):
    parser.add_argument(
        "--record", nargs="?", const=True, type=Path, metavar="EVOLVE_DIR",
        help="Record results in RSIStore. Optionally override the evolve directory.",
    )


def experiment_store(record, root):
    if record is None:
        return None
    if record is True:
        record, _, _ = resolve_checkout_dir("evolve", root)
    store = open_store(record.expanduser() if record else root / ".s2-replay" / "evolve")
    if store.config.backend == "memory":
        raise ValueError("--record requires a persistent RSIStore backend")
    return store


def record_comparison(store, proposal, *, title, algorithm, version, before, after,
                      scores_before, scores_after, reason, costs,
                      origin="probe", package_id="", package_digest="", run_id="", inputs=None):
    """Record a comparison for inspection with its measured evidence and scope."""
    ids = list(scores_before)
    if not ids or scores_before.keys() != scores_after.keys():
        raise ValueError("both sides must score the same non-empty sample set")
    if origin not in ("execution", "manual", "import", "probe"):
        raise ValueError("origin must be execution/manual/import/probe")
    run_id = run_id or f"{package_id or origin}-{uuid4().hex[:8]}"
    files = proposal["artifact"]["files"]
    path, = files
    diff = "\n".join(unified_diff(
        before.splitlines(), after.splitlines(), fromfile="a/" + path,
        tofile="b/" + path, lineterm="",
    ))
    display_proposal = {
        key: proposal[key] for key in
        ("target", "component", "artifact_kind", "expected", "risk", "rollback", "evidence")
        if key in proposal
    }
    display_proposal.update(
        id=f"P-OFFLINE-{uuid4().hex[:12]}", summary=title, status="evaluated",
        artifact={"files": files, "diff": diff},
        record_origin=origin, run_id=run_id,
    )
    if package_id:
        display_proposal["package_id"] = package_id
        display_proposal["package_digest"] = package_digest
    decision = "insufficient"
    binding = {"origin": origin, "runId": run_id, "packageId": package_id,
               "packageDigest": package_digest,
               "evidence": reason, "recordedAt": now_iso()}
    conclusion = {
        "decision": decision, "reason": reason,
        "b": sum(scores_before[s] < scores_after[s] for s in ids),
        "c": sum(scores_before[s] > scores_after[s] for s in ids),
        "n": len(ids),
        "metrics": {"cost_dimensions": {
            name: {"baseline": values[0], "candidate": values[1]}
            for name, values in costs.items()
        }, "record_origin": origin, "run_id": run_id},
    }
    experiment = validate_experiment({
        "target_kind": proposal["target"], "target_component": proposal["component"],
        "algorithm": algorithm, "algorithm_version": version,
        "execution": "manual", "eval_ready": False, "exploratory": True,
        "decision": decision, "summary": title, "samples": ids,
        "baseline": {"score": sum(scores_before.values()) / len(ids),
                     "samples": ids, "per_sample": scores_before},
        "candidate": {"score": sum(scores_after.values()) / len(scores_after),
                      "samples": list(scores_after), "per_sample": scores_after},
        "proposal": display_proposal["id"],
        "proposal_snapshot": {"binding": binding, "inputs": inputs or {}},
    })
    experiment["at"] = now_iso()
    samples = [{"id": sample} for sample in ids]
    return store.record_experiment(
        display_proposal, experiment, conclusion, {"samples": samples},
        {"arms": {"baseline": list(scores_before), "candidate": list(scores_after)}}, decision,
    )["experiment_id"]
