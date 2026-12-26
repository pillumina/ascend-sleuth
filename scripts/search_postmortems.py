#!/usr/bin/env python3
"""深度排查时检索季度复盘和本机共享草稿，只返回命中文件和行号。"""

from pathlib import Path

from _cli import base_parser, emit, main_entry
from groom_common import find_drafts, quarterly_postmortem, shared_inbox


def search(root: Path, keyword: str):
    inbox = shared_inbox(root)
    needle = keyword.casefold()
    result = {"quarterly": [], "local_unreviewed": [], "unreadable": []}

    def first_match(path, directory):
        try:
            # 草稿可能来自目录链接，只检索对应目录内的正文。
            resolved = path.resolve()
            if not resolved.is_relative_to(directory) or not path.is_file():
                return None
            if any(part.startswith(".") for part in resolved.relative_to(directory).parts):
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
            hit = first_match(path, directory)
            if hit:
                result["quarterly"].append(hit)

    # 沿用 groom 的草稿配对规则，同一次故障只占一个候选。没有复盘正文也能查 YAML。
    if inbox.is_dir():
        directory = inbox.resolve()
        for draft in find_drafts(inbox):
            for path in (draft.postmortem_path, draft.case_path):
                if path is None or path.name.startswith("."):
                    continue
                hit = first_match(path, directory)
                if hit:
                    result["local_unreviewed"].append(hit)
                    break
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
