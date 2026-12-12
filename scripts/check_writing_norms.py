#!/usr/bin/env python3
"""writing-norms §1 机械条目的本地检查（报告工具，不阻断）。

覆盖 docs/spec/writing-norms.md §5 自述「具备可查性」的条目：
  25 句长机检阈值 100 字
  32 中文与英文/数字之间缺半角空格
  33 数字与半角单位符号之间缺空格（10GB / 26条；% 与 ° 紧贴是合规）
  34 省略号用三个点，或「……」与「等」连用
  35 破折号用单个「—」或半角连字符代
  36 中文后接半角括号；全角括号内侧有空格
  37 顿号后接「和 / 及」（末项前的并列连接词）
  41 文件名含空格或中文（对 git 跟踪的 .md 文件名）
  42 全角弯引号 “ ”
  43 固定错词表（阀值/布署/反回/回朔/做为/embeding/提示工程学）

跳过：代码块与行内代码（原值）、HTML 注释。
未覆盖：第 38 条（千分位）——「量要加、编号不加」靠语义区分，字面判不了；基线机制（只报新增行）未实现，
当前为全量报告，存量命中由预核逐条裁决。命中不判真伪——原值例外
（writing-norms §2）由预核裁决，本工具只报候选。准入状态：无 CI（§5：
复发 ≥2 次才挂），当前供预核与动笔自查用。

用法：
  python3 scripts/check_writing_norms.py                 # 扫默认范围
  python3 scripts/check_writing_norms.py --strict        # 有命中退出码 1
  python3 scripts/check_writing_norms.py path1 path2     # 只扫指定文件
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

from _cli import main_entry

PROSE_ONLY = {"25", "32", "33"}  # 空格与句长类只在散文面（docs + 根文件）扫，skills 代码密集噪声大
RULES: list[tuple[str, str, re.Pattern[str]]] = [
    ("32", "中英/数字间缺空格", re.compile(r"[\u4e00-\u9fff][A-Za-z0-9]|[A-Za-z0-9][\u4e00-\u9fff]")),
    ("33", "数字与半角单位缺空格", re.compile(r"\d(?:GB|MB|KB|TB|ms|us|GB/s|°C(?<!°C))|(?<!°)\d(?:[A-Za-z]{2,4})\b")),
    ("34", "省略号写法", re.compile(r"\.\.\.|……等|\uffdc 等")),
    ("35", "破折号写法", re.compile(r"[\u4e00-\u9fff] ?—(?!—)|(?<!—)— ?[\u4e00-\u9fff]|[\u4e00-\u9fff] - [\u4e00-\u9fff]")),
    ("36", "括号写法", re.compile(r"[\u4e00-\u9fff]\(|（\s|\s）")),
    ("37", "顿号后接连接词", re.compile(r"、\s*[和及]")),
    ("42", "全角弯引号", re.compile(r"[“”]")),
    ("43", "固定错词", re.compile(r"阀值|布署|反回|回朔|做为|embeding|提示工程学")),
]

SENTENCE_MAX = 100  # #25 机检阈值
SENT_SPLIT = re.compile(r"[。！？；]")
SKIP_CTX = ("`", "<!--")


def strip_code(text: str) -> str:
    """去掉围栏代码块与行内代码，返回 (处理后的全文, 原行号映射)。"""
    lines = text.splitlines()
    out, mapping, in_fence, in_gen = [], [], False, False
    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if "BEGIN generated:" in line:
            in_gen = True
        if in_gen and "END generated" in line:
            in_gen = False
            out.append(""); mapping.append(0)
            continue
        if in_gen:
            out.append(""); mapping.append(0)
            continue
        if stripped.startswith("```"):
            in_fence = not in_fence
            out.append("")
            mapping.append(0)
            continue
        if in_fence:
            out.append("")
            mapping.append(0)
            continue
        # 行内代码占位：保留长度，避免行号错位
        def _sub(m: re.Match) -> str:
            return "`" + " " * (len(m.group(0)) - 2) + "`"
        out.append(re.sub(r"`[^`]*`", _sub, line))
        mapping.append(i)
    return "\n".join(out), mapping


def iter_targets(extra: list[str]) -> list[Path]:
    if extra:
        return [Path(p) for p in extra]
    paths = [*Path("docs").rglob("*.md"), *Path("skills").rglob("*.md"),
             Path("README.md"), Path("CLAUDE.md"), Path("CONTEXT.md"), Path("AGENTS.md")]
    return [p for p in paths if p.exists()]


def check_file(path: Path) -> list[tuple[str, int, str, str]]:
    hits: list[tuple[str, int, str, str]] = []
    text = path.read_text(encoding="utf-8")
    clean, mapping = strip_code(text)
    if str(path).startswith("docs/adr/"):
        return []  # ADR 是只追加档案，常引外部原值，不做行文回溯
    is_prose_face = not str(path).startswith("skills/")
    lines = clean.splitlines()
    for rid, desc, pat in RULES:
        if rid == "42" and (path == Path("docs/spec/writing-norms.md")
                            or str(path).startswith("docs/adr/")):
            continue  # #42：本文件自身是反例；ADR 只追加、常引外部原值
        if rid in PROSE_ONLY and not is_prose_face:
            continue
        for idx, line in enumerate(lines):
            if not line.strip() or line.strip().startswith(SKIP_CTX):
                continue
            if rid in ("25", "32", "33", "37", "43") and path == Path("docs/spec/writing-norms.md") and line.lstrip().startswith("|"):
                continue  # 反例列表格行：命中即反例原值（43 的对照表也在表格里）
            if "norms-allow" in line or (idx > 0 and "norms-allow" in lines[idx - 1]):
                continue  # 行内豁免标记（含前一行声明）：原值例外，见 writing-norms §2
            if rid in ("32", "33", "34") and re.search(r"<img |<a |href=", line):
                continue  # HTML 徽标/链接是原值
            for m in pat.finditer(line):
                if rid == "34" and ('"' in line or "「" in line):
                    continue  # 引号内的 ... 是占位符原值
                if rid == "33" and (m.group(0).endswith("°C") or "%" in m.group(0)):
                    continue  # % 与 ° 紧贴数字是合规写法
                hits.append((rid, mapping[idx], desc, m.group(0)[:40]))
    # 25 句长（剔除行内代码内容后计数，量的是散文）
    for idx, line in enumerate(lines):
        if re.search(r"<\w+ |href=", line) or sum(c.isascii() and c.isalpha() for c in line) > len(line) * 0.5:
            continue  # HTML 行与英文为主的句子不量中文句长
        if path == Path("docs/spec/writing-norms.md") and line.lstrip().startswith("|"):
            continue  # 本文件的表格行是规则与反例，不是散文
        prose = re.sub(r"`[^`]*`", "", line)
        for sent in SENT_SPLIT.split(prose):
            if len(sent) > SENTENCE_MAX:
                hits.append(("25", mapping[idx], f"句长 {len(sent)} 字 > {SENTENCE_MAX}", sent[:40]))
    return hits


def check_filenames() -> list[tuple[str, int, str, str]]:
    out = subprocess.run(["git", "ls-files", "*.md"], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", check=False)
    hits = []
    for f in out.stdout.splitlines():
        name = f.rsplit("/", 1)[-1]
        if re.search(r"[\u4e00-\u9fff\s]", name):
            hits.append(("41", 0, "文件名含中文或空格", f))
    return hits


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="*", help="只扫这些文件")
    parser.add_argument("--strict", action="store_true", help="有命中时退出码 1")
    args = parser.parse_args(argv)
    all_hits: list[tuple[str, str, int, str, str]] = []
    for p in iter_targets(args.paths):
        for rid, lineno, desc, frag in check_file(p):
            all_hits.append((str(p), rid, lineno, desc, frag))
    for rid, _, lineno, desc, frag in check_filenames():
        all_hits.append(("<filenames>", rid, lineno, desc, frag))
    for path, rid, lineno, desc, frag in sorted(all_hits):
        print(f"{path}:{lineno} [{rid} {desc}] {frag}")
    print(f"共 {len(all_hits)} 条命中（原值例外由预核裁决，见 writing-norms §2）")
    return 1 if args.strict and all_hits else 0


if __name__ == "__main__":
    raise SystemExit(main_entry(lambda: main(sys.argv[1:])))
