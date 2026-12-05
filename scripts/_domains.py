#!/usr/bin/env python3
"""域注册表的唯一读取入口：`domains.yaml` → 域声明与知识根。

为什么单独一个模块：注册表被三处读——索引生成（按域分支出条目行）、草稿校验（跳过非默认域）、
域校验脚本（注册表形状与条目字段）。读法写三份就会漂移，而漂移的表现是某个域静默不生效。

本模块只管读，不校验。注册表形状的判据在 `scripts/check_signature_entry.py`。
"""

from __future__ import annotations

from pathlib import Path

import yaml

REGISTRY_NAME = "domains.yaml"


def load_registry(root: Path) -> list:
    """→ 域声明列表；没有注册表时返回空列表（软件域行为不变）。"""
    path = Path(root) / REGISTRY_NAME
    if not path.is_file():
        return []
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    domains = doc.get("domains") or []
    return [d for d in domains if isinstance(d, dict)]


def default_domain(domains) -> str:
    """→ 默认域名；注册表缺失时按软件域处理。"""
    for d in domains:
        if d.get("default") is True:
            return str(d.get("name") or "")
    return "software"


def root_prefixes(domains) -> dict:
    """→ `knowledge/` 下的顶层目录 → 域名。同一个目录被两个域声明时取先出现的（校验脚本另有交集检查）。"""
    out = {}
    for d in domains:
        name = str(d.get("name") or "")
        if not name:
            continue
        for rel in d.get("knowledge_roots") or []:
            rel = str(rel).strip()
            if rel.startswith("knowledge/"):
                rel = rel[len("knowledge/"):]
            head = rel.rstrip("/").split("/")[0]
            if head and head not in out:
                out[head] = name
    return out


def domain_of(rel: Path, prefixes) -> str:
    """相对 `knowledge/` 的路径 → 域名；不在任何域的根下时返回空串。"""
    parts = Path(rel).parts
    if not parts:
        return ""
    return prefixes.get(parts[0], "")


def lookup(domains, name) -> dict:
    for d in domains:
        if d.get("name") == name:
            return d
    return {}


def pack_dir(root: Path, domain: dict):
    """非默认域的域包目录；没有声明 pack 时返回 None。"""
    rel = domain.get("pack")
    return Path(root) / str(rel) if rel else None


def load_entry_schema(root: Path, domain: dict) -> dict:
    """域声明的条目 schema；非默认域从 pack 的 entry-schema.yaml 读，缺文件返回空字典。"""
    rel = domain.get("entry_schema")
    if not rel and domain.get("pack"):
        rel = Path(str(domain["pack"])) / "entry-schema.yaml"
    if not rel:
        return {}
    path = Path(root) / str(rel)
    if not path.is_file():
        return {}
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return doc if isinstance(doc, dict) else {}


def resolve_path(case, doc, dotted):
    """点号路径 → 值；先查条目本体，再查文件顶层（`family` 这类写在文件顶层的字段）。

    索引投影用：域声明里写 `signature.primary` / `family` 这类来源，生成端不写死字段名。
    """
    parts = str(dotted).split(".")
    for base in (case, doc):
        cur = base
        for part in parts:
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                cur = None
                break
        if cur is not None:
            return cur
    return None
