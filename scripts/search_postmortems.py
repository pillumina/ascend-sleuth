#!/usr/bin/env python3
"""深度排查时检索季度复盘和本机共享草稿，只返回命中文件和行号。"""

from pathlib import Path

import yaml

import _yaml
from _cli import base_parser, emit, main_entry
from groom_common import (
    SCHEMA_ASSESSMENT, assessment_matches_draft, assessment_path, draft_cases,
    find_drafts, quarterly_postmortem, shared_inbox,
)


def _fields(node):
    """保留 YAML 字段位置，避免把历史答复里重名的字段当作本次依据。"""
    if not isinstance(node, yaml.MappingNode):
        return {}
    return {k.value: v for k, v in node.value if isinstance(k, yaml.ScalarNode)}


def _with_assessment(hit, path, draft, needle):
    """命中旧说法时也给出本次答复和限制的行号，便于先核对更正。"""
    # 一次解析同时取得字段值和行号，避免重读时碰到评估更新。
    text = path.read_text(encoding="utf-8-sig")
    loader = _yaml.Loader(text)
    try:
        root = loader.get_single_node()
        doc = loader.construct_document(root) if root else None
    finally:
        loader.dispose()
    if (not isinstance(doc, dict) or doc.get("schema") != SCHEMA_ASSESSMENT
            or doc.get("draft") != draft.key or not doc.get("source_sha256")):
        return hit
    assessment = doc.get("assessment")
    provenance = doc.get("provenance")
    gate = doc.get("promotion_gate", {})
    if (not all(isinstance(part, dict) for part in (assessment, provenance, gate))
            or not isinstance(provenance.get("binding_ok"), bool)
            or not isinstance(provenance.get("snapshot_authoritative"), bool)):
        raise ValueError("评估缺少有效的来源或绑定状态")
    if (gate.get("blocked_reason") not in (None, "local-only", "no-increment")
            or assessment.get("review_required") is not False
            or assessment.get("disposition") not in ("local_only", "ready", "skipped")):
        return hit
    cases = draft_cases(draft)
    if len(cases) != 1 or not assessment_matches_draft(draft, cases[0], doc):
        return hit

    # 只查当前结论和现场事实，不搜旧建议、候选、提交记录或来源路径。
    current = _fields(_fields(root).get("assessment"))
    basis = _fields(current.get("basis"))
    fields = {key: current.get(key) for key in ("answer_note", "rationale", "impact", "review_response")}
    for key in ("increment", "same_cause", "independent_cause", "distinguish"):
        fields[f"basis.{key}"] = basis.get(key)
    lines = {}
    for name, node in fields.items():
        if (not isinstance(node, yaml.ScalarNode) or node.tag != "tag:yaml.org,2002:str"
                or not node.value.strip()):
            continue
        lines[name] = node.start_mark.line + 1
        if not hit and needle in node.value.casefold():
            # 多行答复指到实际命中行。仅解码或折行还原后匹配时，指到字段起点。
            raw = text[node.start_mark.index:node.end_mark.index]
            line = next((i for i, s in enumerate(raw.splitlines(), lines[name])
                         if needle in s.casefold()), lines[name])
            hit = {"path": str(path), "line": line}
    if hit and lines:
        hit["assessment"] = {"path": str(path), "lines": lines}
    return hit


def _visible_file(path, directory):
    resolved = path.resolve()
    return (not path.name.startswith(".") and resolved.is_relative_to(directory) and path.is_file()
            and not any(p.startswith(".") for p in resolved.relative_to(directory).parts))


def search(root: Path, keyword: str):
    inbox = shared_inbox(root)
    needle = keyword.casefold()
    result = {"quarterly": [], "local_unreviewed": [], "unreadable": []}

    local = inbox.resolve()

    def first_match(path, directory, *, quarterly=False):
        try:
            if not _visible_file(path, directory):
                return None
            if quarterly:
                # 季度目录或文件链接不能把 inbox 的未审稿标成季度复盘。
                resolved = path.resolve()
                if resolved.is_relative_to(local) or resolved != directory / path.relative_to(published):
                    return None
            with path.open(encoding="utf-8") as source:
                for number, line in enumerate(source, 1):
                    if needle in line.casefold():
                        return {"path": str(path), "line": number}
        except (OSError, UnicodeError, RuntimeError) as exc:
            result["unreadable"].append({"path": str(path), "reason": str(exc)})
        return None

    published = root / "postmortems"
    directory = published.resolve()
    for path in sorted(published.glob("*-Q[1-4]/*.md")):
        if quarterly_postmortem(path.relative_to(root).as_posix()):
            hit = first_match(path, directory, quarterly=True)
            if hit:
                result["quarterly"].append(hit)

    # 沿用 groom 的草稿配对规则，同一次故障只占一个候选。没有复盘正文也能查 YAML。
    if inbox.is_dir():
        for draft in find_drafts(inbox, include_hardware_postmortems=True):
            sources = [p for p in (draft.postmortem_path, draft.case_path) if p is not None]
            hit = None
            for path in sources:
                hit = first_match(path, local)
                if hit:
                    break
            path = assessment_path(inbox, draft.key)
            try:
                if (path.is_file() and path.resolve() == local / path.relative_to(inbox)
                        and all(_visible_file(p, local) for p in sources)):
                    hit = _with_assessment(hit, path, draft, needle)
            except (OSError, RuntimeError, ValueError, TypeError, yaml.YAMLError) as exc:
                # YAML 异常可能带原文。保留已有命中，只报告错误类型。
                result["unreadable"].append({"path": str(path), "reason": type(exc).__name__})
            if hit:
                result["local_unreviewed"].append(hit)
    return result


def main():
    parser = base_parser("按症状或报错原文检索复盘，不区分大小写")
    parser.add_argument("keyword", help="要查的文字，按字面匹配")
    args = parser.parse_args()
    if not args.keyword.strip():
        parser.error("关键词不能为空")
    root = Path(args.root).resolve()
    if not (root / "postmortems").is_dir() and not shared_inbox(root).is_dir():
        parser.error("找不到复盘或本地草稿目录，请核对仓库根目录")
    result = search(root, args.keyword)
    emit(result)
    return 2 if result["unreadable"] else 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
