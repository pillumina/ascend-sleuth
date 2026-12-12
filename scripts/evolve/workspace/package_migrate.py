# -*- coding: utf-8 -*-
"""历史包的只读迁移：只处理换行符差异，默认 dry-run。

原包从不修改；迁移生成新包，保留原 Package ID、原摘要、迁移原因与前后摘要。
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

from .context import Workspace, WorkspaceError, sha256_text
from . import package_lifecycle as lifecycle
from . import package as packages

SCHEMA = "rsi-package-migration-v1"


def detect(ws: Workspace, package_id: str) -> Dict[str, Any]:
    info = lifecycle.inspect_package(ws, package_id)
    raw = lifecycle._load(ws, package_id)
    pkg = ws.runtime_path("packages", package_id)
    meta_path = pkg / "seed" / "seed.json"
    if not meta_path.is_file():
        return {"schema": SCHEMA, "packageId": package_id, "migratable": False,
                "reason": "没有 seed/seed.json"}
    meta = yaml.safe_load(meta_path.read_text(encoding="utf-8")) or {}
    candidate = meta.get("file")
    if not candidate or not (pkg / candidate).is_file():
        return {"schema": SCHEMA, "packageId": package_id, "migratable": False,
                "reason": "包内没有 Seed 候选文件"}
    path = pkg / candidate
    data = path.read_bytes()
    expected = str((raw.get("seed") or {}).get("digest") or "")
    raw_digest = hashlib.sha256(data).hexdigest()
    lf = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    lf_digest = hashlib.sha256(lf).hexdigest()
    reason = None
    if raw_digest == expected:
        return {"schema": SCHEMA, "packageId": package_id, "migratable": False,
                "reason": "摘要已经一致", "status": info["integrity"]["status"]}
    if lf_digest == expected:
        reason = "seed_crlf_only"
    else:
        reason = "content_changed"
    return {
        "schema": SCHEMA, "packageId": package_id,
        "migratable": reason == "seed_crlf_only",
        "reason": reason, "path": str(path),
        "originalDigest": expected, "currentDigest": raw_digest,
        "normalizedDigest": lf_digest, "originalStatus": info["integrity"]["status"],
    }


def migrate(ws: Workspace, package_id: str, apply: bool = False) -> Dict[str, Any]:
    found = detect(ws, package_id)
    if not found.get("migratable"):
        return {**found, "applied": False,
                "detail": "只有仅由 CRLF/LF 差异造成的不一致才可迁移"}
    if not apply:
        return {**found, "applied": False, "dryRun": True,
                "action": "会复制原包、只规范化 Seed 换行并重算清单摘要"}
    source = ws.runtime_path("packages", package_id)
    raw = lifecycle._load(ws, package_id)
    original_digest = raw.get("digest")
    new_id = f"{package_id}-migrated-{found['normalizedDigest'][:8]}"
    if not packages.PACKAGE_ID_RE.fullmatch(new_id):
        new_id = "migrated-" + sha256_text(package_id + ":" + found["normalizedDigest"])[:24]
    target = ws.runtime_path("packages", new_id)
    if target.exists():
        raise WorkspaceError("E_PACKAGE_EXISTS", f"迁移目标已存在：{new_id}")
    shutil.copytree(source, target,
                    ignore=shutil.ignore_patterns("state.json", "state.json.lock"))
    meta = yaml.safe_load((target / "seed" / "seed.json").read_text(encoding="utf-8")) or {}
    seed_path = target / str(meta.get("file") or "")
    if not seed_path.is_file():
        raise WorkspaceError("E_PACKAGE", "迁移时找不到 Seed 文件")
    data = seed_path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    seed_path.write_bytes(data)
    manifest = yaml.safe_load((target / "package.yaml").read_text(encoding="utf-8"))
    parent = dict(manifest.get("provenance") or {})
    parent.update({
        "parentPackageId": package_id,
        "parentPackageDigest": original_digest,
        "migration": {
            "reason": "seed_crlf_only",
            "originalDigest": found["originalDigest"],
            "currentDigest": found["currentDigest"],
            "normalizedDigest": found["normalizedDigest"],
            "migratedAt": lifecycle._now(),
        },
    })
    manifest["provenance"] = parent
    manifest["id"] = new_id
    manifest.pop("digest", None)
    manifest["digest"] = sha256_text(json.dumps(manifest, sort_keys=True,
                                                ensure_ascii=False))
    (target / "package.yaml").write_text(yaml.safe_dump(manifest, allow_unicode=True,
                                                        sort_keys=False), encoding="utf-8")
    return {"schema": SCHEMA, "applied": True, "packageId": new_id,
            "parentPackageId": package_id, "path": str(target),
            "originalDigest": original_digest,
            "newDigest": manifest["digest"],
            "reason": "seed_crlf_only",
            "integrity": lifecycle.inspect_package(ws, new_id)["integrity"]}
