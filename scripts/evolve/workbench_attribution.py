"""Local workbench attribution service; trace access stays behind TraceSource."""

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from _fs import atomic_write_text
from .regions import recommend
from .trace_source import LocalTraceSource
from .trace_state import ATTRIBUTION_SCHEMA, attribute_trace, snapshot_id


def catalog(root, source=None):
    source = source or LocalTraceSource(root, prefer_main=True)
    return {"ok": True, "sourceId": source.source_id, "privacy": "local-only",
            "traces": [{"id": ref.id, "sha256": ref.sha256}
                       for ref in source.list_traces()]}


def analyze(root, base, selected, source=None):
    source = source or LocalTraceSource(root, prefer_main=True)
    if not isinstance(selected, list) or not selected:
        raise ValueError("Select at least one trace")
    refs = {ref.id: ref for ref in source.list_traces()}
    chosen = []
    for item in selected:
        if not isinstance(item, dict) or item.get("id") not in refs:
            raise ValueError("Unknown trace selection")
        ref = refs[item["id"]]
        if item.get("sha256") != ref.sha256:
            raise ValueError("Trace changed; refresh the trace list")
        if ref not in chosen:
            chosen.append(ref)
    items = [attribute_trace(source.fetch_trace(ref)) for ref in chosen]
    components = {}
    for item in items:
        for event in item["events"]:
            count = components.setdefault(event["component"], {"events": 0, "hard": 0})
            count["events"] += 1
            count["hard"] += int(event["hard"])
    result = {"id": uuid.uuid4().hex, "schema": "workbench-attribution-v1",
              "createdAt": datetime.now(timezone.utc).isoformat(),
              "sourceId": source.source_id, "privacy": "local-only",
              "method": ATTRIBUTION_SCHEMA, "trust": "recorded-evidence",
              "snapshotId": snapshot_id(source.source_id, chosen),
              "attributions": items, "regions": recommend(components)}
    directory = Path(base) / "workspace" / "attributions"
    directory.mkdir(parents=True, exist_ok=True)
    atomic_write_text(directory / (result["id"] + ".json"),
                      json.dumps(result, ensure_ascii=False, indent=2))
    return {"ok": True, "result": result}


def history(base):
    directory = Path(base) / "workspace" / "attributions"
    results, errors = [], []
    for path in sorted(directory.glob("*.json")):
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(result, dict) or result.get("schema") != "workbench-attribution-v1":
                raise ValueError("Unsupported attribution schema")
            results.append(result)
        except (OSError, ValueError) as exc:
            errors.append({"id": path.stem, "error": str(exc)})
    return {"ok": True, "results": sorted(results, key=lambda item: item["createdAt"], reverse=True),
            "errors": errors}


def binding(base, draft):
    reference = draft.get("attribution")
    if not reference:
        return None
    if not isinstance(reference, dict):
        raise ValueError("Invalid attribution reference")
    result = next((item for item in history(base)["results"]
                   if item["id"] == reference.get("id")), None)
    if result is None or any(reference.get(key) != result.get(key)
                             for key in ("snapshotId", "sourceId")):
        raise ValueError("Attribution history does not match the selected reference")
    if not any(region["region"] == draft.get("component")
               and region["target_kind"] == draft.get("target")
               for region in result["regions"]):
        raise ValueError("Selected region is not recommended by this attribution")
    return result
