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
  40 管理黑话动词（赋能 / 抓手 / 拉通 / 闭环）——**只报告，不影响 --strict**
  41 文件名含空格或中文（对 git 跟踪的 .md 文件名）
  42 全角弯引号 “ ”
  43 固定错词表（阀值/布署/反回/回朔/做为/embeding/提示工程学）
  44 术语表 §3.1 禁用词（高确定性词表；排除「收题面」子串误报）
  W1 正文段落超 600 字（非表格、非代码块、非列表）——**只报告，不影响 --strict**

跳过：代码块与行内代码（原值）、HTML 注释。
未覆盖：第 38 条（千分位）——「量要加、编号不加」靠语义区分，字面判不了；
禁词的语境判断（terminology §3.2 一译一义、§3.3 多义词）同样判不了。
命中不判真伪——原值例外（writing-norms §2）由预核裁决，本工具只报候选。
准入状态：无 CI（§5：复发 ≥2 次才挂），当前供预核与动笔自查用。
增量模式（--base）按**行**收窄：只报相对基线新增或改动过的行，存量违规不因改到同文件而变红。

两条预警（第 40 条与 W1）为什么只报告：存量文档里「闭环」等词有几十处，
把第 40 条变成阻断项会让改动行含这些词的 PR 被拦，那是用门禁逼人改历史。
存量清完后加 `--strict-warnings` 即可让它们参与退出码，
不用再改脚本。`对齐` 不进这两条：它在「字节对齐」「目录名对齐」这类技术语境里是精确表达（见术语表 §3.3）。

用法：
  python3 scripts/check_writing_norms.py                 # 扫默认范围
  python3 scripts/check_writing_norms.py --strict        # 有命中退出码 1
  python3 scripts/check_writing_norms.py --strict-warnings  # 预警也算命中
  python3 scripts/check_writing_norms.py --base origin/main   # 只扫相对基线新增或改动的行
  python3 scripts/check_writing_norms.py path1 path2     # 只扫指定文件
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from pathlib import Path

from _cli import main_entry

PROSE_ONLY = {"25", "32", "33"}  # 空格与句长类只在散文面（docs + 根文件）扫，skills 代码密集噪声大

# 术语表 §3.1 的禁用词。两处排除写进正则：
#   收题(?!面|目)：「收题面」「接收题目」是复合词，不是「收尾」，属子串误报。
#   多臂(?!bandit|老虎机)：「多臂 bandit / 多臂老虎机」是业界固定搭配，terminology §4 允许原样保留。
TERMINOLOGY_BANNED = (
    "夹具|判词|两臂|多臂(?![ \\t]*(bandit|老虎机))|每臂|臂名|对照臂|主臂|基线臂|"
    "账本|台账|成本轴|收题(?!面|目)|半硬|硬门|软门|证据包|落点|留痕|收口|腐烂|咬人"
)

# 第 40 条的管理黑话动词（writing-norms §1.3 第 40 行）。
# 不含「对齐」：它在「字节对齐」「目录名对齐」「口径对齐」这类技术语境里是精确表达，
# 硬拦会产生大量误报（terminology §3.3 把它列为多义词，按上下文改而不是全局禁）。
JARGON_BANNED = "赋能|抓手|拉通|闭环"

# 只报告、不影响 --strict 退出码的条目（预警桶）。
# 第 40 条与 W1 都在这里：存量文档里「闭环」等词与超长段落各有一批，
# 把它们变成阻断项会逼人在改动里顺手改历史。存量清完后加 --strict-warnings 即可让它们参与退出码。
WARNING_RULES = {"40", "W1"}

RULES: list[tuple[str, str, re.Pattern[str]]] = [
    ("32", "中英/数字间缺空格", re.compile(r"[\u4e00-\u9fff][A-Za-z0-9]|[A-Za-z0-9][\u4e00-\u9fff]")),
    ("33", "数字与半角单位缺空格", re.compile(r"\d(?:GB|MB|KB|TB|ms|us|GB/s|°C(?<!°C))|(?<!°)\d(?:[A-Za-z]{2,4})\b")),
    ("34", "省略号写法", re.compile(r"\.\.\.|……等|\uffdc 等")),
    ("35", "破折号写法", re.compile(r"[\u4e00-\u9fff] ?—(?!—)|(?<!—)— ?[\u4e00-\u9fff]|[\u4e00-\u9fff] - [\u4e00-\u9fff]")),
    ("36", "括号写法", re.compile(r"[\u4e00-\u9fff]\(|（\s|\s）")),
    ("37", "顿号后接连接词", re.compile(r"、\s*[和及]")),
    ("42", "全角弯引号", re.compile(r"[“”]")),
    ("43", "固定错词", re.compile(r"阀值|布署|反回|回朔|做为|embeding|提示工程学")),
    ("44", "术语表禁用词", re.compile(TERMINOLOGY_BANNED)),
    ("40", "管理黑话动词", re.compile(JARGON_BANNED)),
]

# 规则自身所在的文件：里面出现被禁的词是定义或反例，不是违规。
RULE_SELF_FILES = {
    "42": {Path("docs/spec/writing-norms.md")},
    "44": {Path("docs/spec/terminology.md")},
    # 第 40 条的定义与反例在 writing-norms §1.3 与报告模板的行文要点里，
    # 术语表 §3.3 也有它的多义词写法——这三处的命中都是规则原文。
    "40": {Path("docs/spec/writing-norms.md"), Path("docs/spec/terminology.md"),
           Path("skills/diagnose/references/report-template.md")},
}

SENTENCE_MAX = 100  # #25 机检阈值
PARAGRAPH_MAX = 600  # 防腐条款：正文段落超过这个字数要拆（writing-norms §8）
SENT_SPLIT = re.compile(r"[。！？；]")
INLINE_CODE_RE = re.compile(r"`[^`]*`")
MD_LINK_RE = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
TABLE_SEP_CELL_RE = re.compile(r"^:?-+:?$")
HUNK_HEADER_RE = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
SKIP_CTX = ("`", "<!--")

# 扫描面：目录、根文件、可选根文件（存在才算）、PR 模板、评测入口文档。
SCAN_DIRS = ("docs", "skills")
SCAN_ROOT_FILES = ("README.md", "CLAUDE.md", "CONTEXT.md", "AGENTS.md")
OPTIONAL_ROOT_FILES = ("CONTRIBUTING.md", "CODEOWNERS.example")
TEMPLATE_DIR = ".github/PULL_REQUEST_TEMPLATE"
EVAL_FILES = ("eval/bench/README.md", "eval/bench/PROTOCOL.md", "eval/ask/README.md")
EVAL_GLOBS = ("eval/bench/*/README.md",)

# 显式排除：封存数据面与只追加档案，改写它们会作废校验或篡改历史。
EXCLUDE_PATTERNS = (
    "eval/bench/*/cases/**",   # 题面参与 manifest.json / pack_sha256 封存
    "eval/golden/**",          # 封存样例
    "eval/issue-replay/**",    # 回放数据面
    "docs/adr/**",             # 只追加决策记录
    "postmortems/**",          # 客户现场档案
    "research/**",             # 一次性研究稿
)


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


def is_excluded(rel: str) -> bool:
    """rel 是相对仓库根的 POSIX 路径。"""
    return any(fnmatch.fnmatch(rel, pat) for pat in EXCLUDE_PATTERNS)


def iter_targets(extra: list[str]) -> list[Path]:
    """默认扫描面；extra 非空时只取给定文件（存在的才留）。"""
    if extra:
        return [Path(p) for p in extra if Path(p).exists()]
    paths: list[Path] = []
    for root in SCAN_DIRS:
        paths.extend(sorted(Path(root).rglob("*.md")))
    paths.extend(Path(p) for p in SCAN_ROOT_FILES)
    paths.extend(Path(p) for p in OPTIONAL_ROOT_FILES)
    template_dir = Path(TEMPLATE_DIR)
    if template_dir.is_dir():
        paths.extend(sorted(template_dir.glob("*.md")))
    paths.extend(Path(p) for p in EVAL_FILES)
    for pattern in EVAL_GLOBS:
        paths.extend(sorted(Path().glob(pattern)))
    seen: set[str] = set()
    out: list[Path] = []
    for p in paths:
        rel = p.as_posix()
        if rel in seen or not p.exists():
            continue
        seen.add(rel)
        if is_excluded(rel):
            continue
        out.append(p)
    return out


def changed_files(base: str) -> set[str]:
    """相对 base 有改动的文件（工作树 vs base 的两点式，含未提交改动）。

    用两点式而不是三点式：预核与提交前自查都在提交前跑，三点式只比已提交的改动，
    会静默扫出 0 行，看上去「干净」其实没扫。
    """
    verify = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"],
                            capture_output=True, text=True, encoding="utf-8",
                            errors="replace", check=False)
    if verify.returncode != 0:
        raise ValueError(f"基线 ref 不存在：{base}")
    out = subprocess.run(["git", "diff", "--name-only", base, "--"],
                         capture_output=True, text=True, encoding="utf-8",
                         errors="replace", check=False)
    if out.returncode != 0:
        raise ValueError(f"取相对 {base} 的改动失败：{out.stderr.strip()}")
    return {line.strip().replace("\\", "/") for line in out.stdout.splitlines() if line.strip()}


def changed_lines(base: str) -> dict[str, set[int]]:
    """相对 base 新增或改动过的行号（工作树 vs base 的两点式，含未提交改动）。

    纯删除的 hunk（新侧 count == 0）不产生行号；只删不改的文件不出现在返回值里。
    hunk 内容按旧/新侧行数消耗，避免把以 `+++ ` 开头的正文行误当文件头。
    """
    verify = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"],
                            capture_output=True, text=True, encoding="utf-8",
                            errors="replace", check=False)
    if verify.returncode != 0:
        raise ValueError(f"基线 ref 不存在：{base}")
    out = subprocess.run(
        ["git", "-c", "core.quotepath=false", "diff", "--no-ext-diff", "-U0", "--no-color",
         base, "--"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if out.returncode != 0:
        raise ValueError(f"取相对 {base} 的改动失败：{out.stderr.strip()}")
    result: dict[str, set[int]] = {}
    current: str | None = None
    old_left = 0
    new_left = 0
    for line in out.stdout.splitlines():
        if old_left > 0 or new_left > 0:
            if line.startswith(" "):
                old_left -= 1
                new_left -= 1
            elif line.startswith("-"):
                old_left -= 1
            elif line.startswith("+"):
                new_left -= 1
            continue
        if line.startswith("+++ "):
            target = line[4:].strip()
            if target == "/dev/null" or not target.startswith("b/"):
                current = None
            else:
                current = target[2:].replace("\\", "/")
            continue
        m = HUNK_HEADER_RE.match(line)
        if m is None or current is None:
            continue
        new_start = int(m.group(2))
        old_left = 1 if m.group(1) is None else int(m.group(1))
        new_left = 1 if m.group(3) is None else int(m.group(3))
        if new_left > 0:
            result.setdefault(current, set()).update(range(new_start, new_start + new_left))
    return result


def _visible_prose(line: str) -> str:
    """读者可见的散文：去掉行内代码，Markdown 链接与图片只保留链接文字。"""
    prose = INLINE_CODE_RE.sub("", line)
    return MD_LINK_RE.sub(r"\1", prose)


def check_file(path: Path, allowed_lines: set[int] | None = None) -> list[tuple[str, int, str, str]]:
    hits: list[tuple[str, int, str, str]] = []
    text = path.read_text(encoding="utf-8")
    clean, mapping = strip_code(text)
    if str(path).startswith("docs/adr/"):
        return []  # ADR 是只追加档案，常引外部原值，不做行文回溯
    is_prose_face = not str(path).startswith("skills/")
    lines = clean.splitlines()
    for rid, desc, pat in RULES:
        if path in RULE_SELF_FILES.get(rid, ()):
            continue  # 规则自身的定义表与反例：命中即原值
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
    # 25 句长（只量读者可见文字：去掉行内代码与链接路径，表格按列分开算）
    for idx, line in enumerate(lines):
        if re.search(r"<\w+ |href=", line):
            continue  # HTML 行不量中文句长
        if "norms-allow" in line or (idx > 0 and "norms-allow" in lines[idx - 1]):
            continue  # 行内豁免标记（含前一行声明）：原值例外，见 writing-norms §2
        if path == Path("docs/spec/writing-norms.md") and line.lstrip().startswith("|"):
            continue  # 本文件的表格行是规则与反例，不是散文
        prose = _visible_prose(line)
        if sum(c.isascii() and c.isalpha() for c in prose) > len(prose) * 0.5:
            continue  # 英文为主的句子不量中文句长
        if line.lstrip().startswith("|"):
            cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", prose)]
            segments = [cell for cell in cells
                        if cell and not TABLE_SEP_CELL_RE.match(cell)]
        else:
            segments = [prose]
        for segment in segments:
            for sent in SENT_SPLIT.split(segment):
                if len(sent) > SENTENCE_MAX:
                    hits.append(("25", mapping[idx], f"句长 {len(sent)} 字 > {SENTENCE_MAX}",
                                 sent[:40]))
    if allowed_lines is not None:
        hits = [hit for hit in hits if hit[1] in allowed_lines]
    return hits


# 列表项与编号小节（如「3.5. 现场回报结算」）都不算正文段落。
LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)]|\d+(?:\.\d+)+)\.?\s")


def check_paragraphs(path: Path, allowed_lines: set[int] | None = None) -> list[tuple[str, int, str, str]]:
    """正文段落超长（防腐条款：段落超过 600 字要拆）。

    只量正文散文段：表格行、列表项、标题、引用行、围栏代码块各自成块，不并进段落。
    段落的边界按 Markdown 的空行划分——中间夹一张表或一个列表，段落就断开。
    """
    text = path.read_text(encoding="utf-8")
    clean, mapping = strip_code(text)
    if str(path).startswith("docs/adr/"):
        return []  # ADR 是只追加档案，不做段落回溯
    hits: list[tuple[str, int, str, str]] = []
    buf: list[str] = []
    para_lines: list[int] = []
    start = 0

    def flush() -> None:
        nonlocal buf, para_lines, start
        if buf:
            body = "".join(buf)
            size = len(re.sub(r"\s", "", _visible_prose(body)))
            if size > PARAGRAPH_MAX and (
                allowed_lines is None or allowed_lines.intersection(para_lines)
            ):
                hits.append(("W1", mapping[start - 1] if start else 0,
                             f"段落 {size} 字 > {PARAGRAPH_MAX}", body[:40]))
        buf = []
        para_lines = []

    for idx, line in enumerate(clean.splitlines(), 1):
        stripped = line.strip()
        if (not stripped or stripped.startswith(("#", "|", ">", "<!--"))
                or "|" in stripped or LIST_ITEM_RE.match(line)):
            flush()
            continue
        if not buf:
            start = idx
        buf.append(stripped)
        para_lines.append(idx)
    flush()
    return hits


def check_filenames(only: set[str] | None = None) -> list[tuple[str, int, str, str]]:
    out = subprocess.run(["git", "ls-files", "*.md"], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", check=False)
    hits = []
    for f in out.stdout.splitlines():
        f = f.strip()
        if not f:
            continue
        if only is not None and f.replace("\\", "/") not in only:
            continue
        name = f.rsplit("/", 1)[-1]
        if re.search(r"[\u4e00-\u9fff\s]", name):
            hits.append(("41", 0, "文件名含中文或空格", f))
    return hits


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="*", help="只扫这些文件")
    parser.add_argument("--strict", action="store_true", help="有命中时退出码 1")
    parser.add_argument("--strict-warnings", action="store_true",
                        help="预警（第 40 条、超长段落）也算命中，退出码 1")
    parser.add_argument("--base", help="增量模式：只扫相对该 ref 新增或改动的行")
    args = parser.parse_args(argv)
    missing = [p for p in args.paths if not Path(p).exists()]
    if missing:
        for p in missing:
            print(f"文件不存在：{p}", file=sys.stderr)
        return 2
    changed: set[str] | None = None
    changed_map: dict[str, set[int]] | None = None
    if args.base:
        try:
            changed = changed_files(args.base)
            changed_map = changed_lines(args.base)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    targets = iter_targets(args.paths)
    if changed_map is not None:
        targets = [p for p in targets if changed_map.get(p.as_posix())]
    all_hits: list[tuple[str, str, int, str, str]] = []
    for p in targets:
        allowed = changed_map.get(p.as_posix()) if changed_map is not None else None
        for rid, lineno, desc, frag in check_file(p, allowed_lines=allowed):
            all_hits.append((str(p), rid, lineno, desc, frag))
        for rid, lineno, desc, frag in check_paragraphs(p, allowed_lines=allowed):
            all_hits.append((str(p), rid, lineno, desc, frag))
    for rid, _, lineno, desc, frag in check_filenames(changed):
        all_hits.append(("<filenames>", rid, lineno, desc, frag))
    blocking = [h for h in all_hits if h[1] not in WARNING_RULES]
    warned = [h for h in all_hits if h[1] in WARNING_RULES]
    for path, rid, lineno, desc, frag in sorted(blocking):
        print(f"{path}:{lineno} [{rid} {desc}] {frag}")
    print(f"共 {len(blocking)} 条命中（原值例外由预核裁决，见 writing-norms §2）")
    if warned:
        print("预警（只报告，不影响 --strict 退出码；加 --strict-warnings 才参与退出码）：")
        for path, rid, lineno, desc, frag in sorted(warned):
            print(f"{path}:{lineno} [{rid} {desc}] {frag}")
        print(f"另有 {len(warned)} 条预警")
    failed = bool(blocking) if args.strict else False
    if args.strict_warnings and warned:
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main_entry(lambda: main(sys.argv[1:])))
