#!/usr/bin/env python3
"""回填指令的机械约定（面板生成、填进输入框的文本）。

只钉三条能机械判的约定，判断性规范在 dsh-plugins/README.md 与
dsh-sleuth-copilot/DESIGN.md：

  1. 不许出现 `/skill:`——DSH Web 认 `/name`，旧 TUI 前缀不会加载 skill。
  2. 指令里用 `/name` 点名的 skill、以及 `skills/<name>/SKILL.md` 指针必须存在；
     指针点名的小节（`… 的「只查上游」`）必须在对应文件里有这个标题。
  3. 指令里引用的 `scripts/*.py`、`skills/**` 与 `triage-tree.d/**` 文档路径必须存在。

扫的是插件源码（dsh-plugins 下的 js / py），跳过生成物（`lib/client.js` 与
`dsh-sleuth-panels/lib/`）：生成物与源的一致性由 `build.mjs --check` 与
`build_panel_bundle.js --check` 各管各的。注释行里的举例不判。

用法：python3 scripts/check_instruction_prompts.py [--root <检出>]
退出码：0 = 通过；1 = 有违反项。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from _cli import main_entry

SKILL_CALL_RE = re.compile(r"(?:用|按|跑一次|运行|走)\s*/([a-z][a-z0-9-]+)(?![a-z0-9/:-])")
FILL_DRAFT_RE = re.compile(r"fillDraft\('/\s*([a-z][a-z0-9-]+)")
SKILL_PATH_RE = re.compile(r"skills/([a-z0-9][a-z0-9-]*)/SKILL\.md")
DOC_REF_RE = re.compile(r"(?<![A-Za-z0-9_./-])(?:skills|triage-tree\.d|references)/[A-Za-z0-9_./-]+\.(?:md|yaml)")
SKILL_SECTION_RE = re.compile(r"(?<![A-Za-z0-9_./-])(?:skills/([a-z0-9-]+)/SKILL\.md|/([a-z][a-z0-9-]+))\s*的「([^」]+)」")
LEGACY_PREFIX_RE = re.compile(r"/skill:")
SCRIPT_REF_RE = re.compile(r"scripts/([A-Za-z0-9_./-]+\.py)")
COMMENT_PREFIXES = ("//", "#", "*", "/*")


def line_of(text: str, pos: int) -> str:
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    return text[start:] if end < 0 else text[start:end]


def in_comment(text: str, pos: int) -> bool:
    return line_of(text, pos).lstrip().startswith(COMMENT_PREFIXES)


GENERATED = {
    "dsh-plugins/dsh-sleuth-copilot/lib/client.js",
    "dsh-plugins/dsh-sleuth-canvas/lib/client.js",
    "dsh-plugins/dsh-sleuth-panels/lib/client.js",
    "dsh-plugins/dsh-sleuth-panels/lib/index.js",
}


def source_files(root: Path, plugins: Path):
    for path in sorted(plugins.rglob("*")):
        if path.suffix not in (".js", ".py"):
            continue
        parts = set(path.parts)
        if "node_modules" in parts or "__pycache__" in parts:
            continue
        # 只跳已知生成物；其它 client.js（vllm-kb、rsi-observatory 等）是手写源码。
        if path.relative_to(root).as_posix() in GENERATED:
            continue
        yield path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="回填指令的机械约定")
    parser.add_argument("--root", default=None, help="仓库根（默认脚本上一级）")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[1]
    plugins = root / "dsh-plugins"
    skills = root / "skills"
    if not plugins.is_dir():
        print(f"找不到 {plugins}", file=sys.stderr)
        return 1

    problems: list[str] = []
    files = 0
    checked_skills: set[str] = set()
    checked_sections: set[tuple[str, str]] = set()
    checked_docs: set[str] = set()
    checked_scripts: set[str] = set()

    for path in source_files(root, plugins):
        files += 1
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(root).as_posix()

        def report(pos: int, message: str) -> None:
            line = text.count("\n", 0, pos) + 1
            problems.append(f"{rel}:{line} {message}")

        for match in LEGACY_PREFIX_RE.finditer(text):
            if in_comment(text, match.start()):
                continue
            report(match.start(), "出现旧前缀 /skill:，改用 /name")
        for regex, label in (
            (SKILL_CALL_RE, "点名了不存在的 skill："),
            (FILL_DRAFT_RE, "点名了不存在的 skill："),
            (SKILL_PATH_RE, "引用了不存在的 skill 路径："),
        ):
            for match in regex.finditer(text):
                if in_comment(text, match.start()):
                    continue
                name = match.group(1)
                checked_skills.add(name)
                if not (skills / name / "SKILL.md").is_file():
                    report(match.start(), label + name)
        for match in DOC_REF_RE.finditer(text):
            if in_comment(text, match.start()):
                continue
            target = match.group(0)
            checked_docs.add(target)
            if not (root / target).is_file():
                report(match.start(), f"引用了不存在的文档路径：{target}")
        for match in SKILL_SECTION_RE.finditer(text):
            if in_comment(text, match.start()):
                continue
            name = match.group(1) or match.group(2)
            section = match.group(3)
            checked_sections.add((name, section))
            path = skills / name / "SKILL.md"
            if not path.is_file():
                report(match.start(), f"点名了不存在的 skill：{name}")
            elif not any(line.lstrip().startswith("#") and section in line
                         for line in path.read_text(encoding="utf-8").splitlines()):
                report(match.start(), f"{name} 里找不到「{section}」这一节")
        for match in SCRIPT_REF_RE.finditer(text):
            if in_comment(text, match.start()):
                continue
            target = match.group(1)
            if "<" in target or ">" in target:
                continue
            checked_scripts.add(target)
            if not (root / "scripts" / target).is_file():
                report(match.start(), f"引用了不存在的脚本：scripts/{target}")

    if problems:
        for item in problems:
            print("FAIL " + item)
        print(f"\n{len(problems)} 处违反（扫了 {files} 个源文件）")
        return 1
    print(f"OK：{files} 个源文件，{len(checked_skills)} 个 skill 名，"
          f"{len(checked_sections)} 个 skill 小节，{len(checked_docs)} 个文档路径，"
          f"{len(checked_scripts)} 个脚本引用")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
