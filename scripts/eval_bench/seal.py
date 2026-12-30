"""封存基元：文件哈希、总包哈希、防篡改校验、重封。

封存只回答「文件有没有被改过」，不回答「有没有被人看过」；防泄题靠权限，不靠哈希。
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from pathlib import Path


def sha256_file(path: Path) -> str:
    """文件原始字节的 SHA-256。"""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def bundle_sha256(files: Mapping[str, str]) -> str:
    """按相对路径字典序拼接 `rel_path:sha256\\n` 后再取一次 SHA-256。"""
    h = hashlib.sha256()
    for rel_path in sorted(files):
        h.update(f"{rel_path}:{files[rel_path]}\n".encode("utf-8"))
    return h.hexdigest()


def seal_files(root: Path, rel_paths: Iterable[str]) -> dict[str, str]:
    """对 `root` 下的这些文件逐个算哈希，返回 `{rel_path: sha256}`。"""
    return {rel: sha256_file(Path(root) / rel) for rel in sorted(rel_paths)}


def verify_seal(root: Path, sealed: Mapping[str, str]) -> list[str]:
    """逐个核对：文件缺失或哈希不符都算错误，返回错误列表（空表示全部一致）。"""
    errors: list[str] = []
    for rel, expected in sealed.items():
        path = Path(root) / rel
        if not path.is_file():
            errors.append(f"[SEAL] missing sealed file: {rel}")
            continue
        actual = sha256_file(path)
        if actual != expected:
            errors.append(f"[SEAL] sha256 mismatch: {rel} expected={expected[:16]}... actual={actual[:16]}...")
    return errors
