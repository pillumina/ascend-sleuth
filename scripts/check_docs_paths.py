#!/usr/bin/env python3
"""文档路径与数量巡检（只报告工具，不阻断）。

查三件事，三件都只报告、不改文件：

  1. **相对链接死链**：文档里的 `[文字](相对路径)` 目标在磁盘上不存在。
  2. **反引号里的仓库路径不存在**：文中写 `scripts/xxx.py` 而仓里没有这个文件。
     命中分两类——**真不存在**（没有唯一候选可补）与**缺前缀/缺后缀但唯一可补**
     （如 `docs/adr/0008` 实际是 `docs/adr/0008-prior-knowledge-framework.md`）。
  3. **数量与列表条目数对账**：文中写「N 个已知缺口」，紧随其后的编号列表却不是 N 条。

扫描面与 `scripts/check_writing_norms.py` 的 `iter_targets` 一致（直接复用，不另造一套）：
`docs/**`、`skills/**`、仓库根 `*.md`、PR 模板、`CODEOWNERS.example`、`CONTRIBUTING.md`
与评测入口文档；ADR 档案面、封存题面、`postmortems/`、`research/` 由那个函数排除。

为什么要有这道：路径写错、链接指向已删文件、数量与列表对不上，三类都是「后果确定」的错
（读者点开就是 404，照数字去找就扑空），但都不该由门禁逼人改历史——存量欠账靠逐条清理。
所以本脚本的退出码恒为 0（发现问题时也返回 0），只有用法错误才返回 2。

用法：
  python3 scripts/check_docs_paths.py                    # 扫默认面
  python3 scripts/check_docs_paths.py --base origin/main # 只扫相对基线改动的文件
  python3 scripts/check_docs_paths.py path1 path2        # 只扫指定文件

退出码：0 = 跑完了（有没有命中都返回 0）；2 = 用法或读取错误。

路径怎么解析（顺序即优先级）：
  1. 仓根相对：`scripts/x.py` 按仓库根找。
  2. 文档相对：`references/x.md` 在 `skills/<name>/SKILL.md` 里指的是该 skill 自己的子目录。
  3. 都不存在才报，并给「唯一可补」提示——候选来自 git 跟踪的文件与目录（缺后缀、缺前缀、缺中间目录三种）。

覆盖边界（判不了的部分不猜）：
  · 外部链接（http/https/mailto）不查可达性——要联网，本工具只读仓内。
  · 纯锚点链接（`#小节`）不查锚点是否存在。
  · 带通配符、占位符（`…`、`*`、`<>`、大括号、`YYYY`）的路径不查——那是写法示意，不是具体文件。
  · 以 `/` 结尾的目录引用不查——多数是运行时目录（如 `traces/`），仓里本来就没有。
  · 落在 .gitignore 里的路径单列为「运行时件」，不算缺陷——那些是本机运行产物。
  · 候选路径搜索用 git 跟踪的文件清单；未跟踪的运行时件不参与「唯一可补」判定。
  · 显式给出的路径按当前目录解析；默认扫描面按仓库根解析。
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli import main_entry  # noqa: E402
from check_writing_norms import changed_files, iter_targets  # noqa: E402

REPO = Path(__file__).resolve().parents[1]

# 仓库路径的前缀白名单：只有这些顶层名字开头的反引号内容才当仓库路径查。
# 词表比「任何含 / 的词」窄，是为了不把 `a/b` 这类对照写法与外部 URL 当成路径。
REPO_PREFIXES = (
    "config", "docs", "domain-packs", "domains.yaml", "dsh-plugins", "eval",
    "examples", "knowledge", "metrics", "postmortems", "proposals",
    "references", "scripts", "site", "skills", "source-catalog.d",
    "tests", "triage-tree.d", "triage-tree.yaml",
)

LINK_RE = re.compile(r"\[[^\]]*\]\(\s*([^)\s]+)(?:\s+\"[^\"]*\")?\s*\)")
LINK_DEF_RE = re.compile(r"^\s*\[[^\]]+\]:\s*(\S+)")
CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
# 占位符写法：这些字符一出现就说明作者写的是示意，不是具体路径。
SKIP_TOKEN_CHARS = set("*?<>{}…$|()[]!'\"")
PLACEHOLDER_MARKS = ("...", "…", "YYYY", "yyyy", "xxx", "XXX", "<", ">", "*")

# 「N 个/条/项/处/篇 + 缺口类词」的句式；数字可以是阿拉伯数字或汉字数字。
# 量词是必需的：没有量词的「R8 缺口候选」是编号，不是数量声明。
COUNT_CLAIM_RE = re.compile(
    r"(?<![A-Za-z0-9])([0-9]+|[一二三四五六七八九十百两]+)\s*(个|条|项|处|篇|种)\s*[*_`]*\s*"
    r"(?:已知|现存|待办|遗留)?\s*[*_`]*\s*(缺口|待办项|问题清单|改进项)"
)
ORDERED_ITEM_RE = re.compile(r"^\s*([0-9]+)[.、)]\s")

CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9}


@dataclass(frozen=True)
class Finding:
    """一条命中。category 取值见 CATEGORIES。"""

    path: str
    line: int
    category: str
    message: str


CATEGORIES = {
    "dead-link": "相对链接死链",
    "path-missing": "仓库路径不存在",
    "path-fixable": "路径缺前缀/后缀，唯一可补",
    "count-mismatch": "数量与列表条目数不一致",
    "runtime-path": "运行时件路径（gitignore 内）",
}

DEFECT_CATEGORIES = ("dead-link", "path-missing", "path-fixable", "count-mismatch")


# --------------------------------------------------------------------- 基础工具


@contextmanager
def _chdir(path: Path):
    """临时切目录——iter_targets 用相对路径定义扫描面，切过去才能复用。"""
    old = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)


def strip_fences(text: str) -> tuple[str, list[int]]:
    """去掉围栏代码块，保留行号映射。行内代码原样保留（路径就在行内代码里）。"""
    out, mapping, in_fence = [], [], False
    fence_mark = ""
    for i, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        match = FENCE_RE.match(stripped)
        if match:
            mark = match.group(1)
            if not in_fence:
                in_fence, fence_mark = True, mark
            elif mark == fence_mark:
                in_fence = False
            out.append("")
            mapping.append(0)
            continue
        out.append("" if in_fence else line)
        mapping.append(0 if in_fence else i)
    return "\n".join(out), mapping


def tracked_files(root: Path) -> list[str]:
    """git 跟踪的文件清单（POSIX 相对路径）。git 不可用时退回目录遍历。"""
    try:
        out = subprocess.run(["git", "-C", str(root), "ls-files"],
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace", check=False)
        if out.returncode == 0:
            return [line.strip().replace("\\", "/") for line in out.stdout.splitlines() if line.strip()]
    except OSError:
        pass
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in {".git", "node_modules", "__pycache__"}]
        for name in filenames:
            files.append((Path(dirpath) / name).relative_to(root).as_posix())
    return sorted(files)


def tracked_dirs(files: list[str]) -> list[str]:
    """跟踪文件所在的目录（POSIX 相对路径）——目录引用也要能当候选。"""
    dirs: set[str] = set()
    for path in files:
        parts = path.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            dirs.add("/".join(parts[:i]))
    return sorted(dirs)


def cn_number(text: str) -> int | None:
    """汉字数字转整数（支持 一 ~ 九十九、百）。不是数字返回 None。"""
    if not text:
        return None
    if all(ch in CN_DIGITS for ch in text):
        return int("".join(str(CN_DIGITS[ch]) for ch in text))
    total, section = 0, 0
    for ch in text:
        if ch in CN_DIGITS:
            section = CN_DIGITS[ch]
        elif ch == "十":
            section = (section or 1) * 10
        elif ch == "百":
            total += (section or 1) * 100
            section = 0
        else:
            return None
    return total + section


def parse_count(text: str) -> int | None:
    """阿拉伯数字或汉字数字都转成整数。"""
    if text.isdigit():
        return int(text)
    return cn_number(text)


# --------------------------------------------------------------------- 检查一：死链


def _is_external(target: str) -> bool:
    return bool(re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:", target)) or target.startswith("//")


def mask_inline_code(text: str) -> str:
    """把行内代码的内容抹掉——里面的 `[x](y)` 是示意，不是链接。"""
    return CODE_SPAN_RE.sub(lambda m: "`" + " " * len(m.group(1)) + "`", text)


def check_links(path: Path, rel: str, root: Path) -> list[Finding]:
    """相对 Markdown 链接的目标是否在磁盘上存在。"""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    clean, mapping = strip_fences(text)
    clean = "\n".join(mask_inline_code(line) for line in clean.splitlines())
    findings: list[Finding] = []
    for idx, line in enumerate(clean.splitlines()):
        if not line.strip():
            continue
        for pattern in (LINK_RE, LINK_DEF_RE):
            for match in pattern.finditer(line):
                target = match.group(1).strip().strip("<>")
                if not target or target.startswith("#") or target.startswith("/"):
                    continue
                if _is_external(target):
                    continue
                if any(mark in target for mark in PLACEHOLDER_MARKS):
                    continue  # 占位符写法（`...`、`<path>`）不是具体目标
                target_path = target.split("#", 1)[0].split("?", 1)[0]
                if not target_path:
                    continue
                candidate = (path.parent / target_path)
                if candidate.exists():
                    continue
                # 仓根相对写法：作者按仓根写路径但放在子目录文档里，按仓根再试一次。
                root_candidate = root / target_path
                if root_candidate.exists():
                    findings.append(Finding(
                        rel, mapping[idx] or 0, "path-fixable",
                        f"链接 `{target}` 按仓根解析才存在（写在子目录文档里）→ `{target_path}`",
                    ))
                    continue
                findings.append(Finding(
                    rel, mapping[idx] or 0, "dead-link",
                    f"链接目标不存在：`{target}`",
                ))
    return findings


# --------------------------------------------------------------------- 检查二：反引号路径


def _looks_like_repo_path(token: str) -> bool:
    if "/" not in token:
        return False
    if any(ch in SKIP_TOKEN_CHARS for ch in token):
        return False
    if any(mark in token for mark in PLACEHOLDER_MARKS):
        return False
    if token.startswith("./") or token.startswith("../"):
        return False
    if token.endswith("/"):
        return False  # 目录引用：多数是运行时目录，仓里本来就没有
    head = token.split("/", 1)[0]
    return head in REPO_PREFIXES


def _completions(token: str, known: list[str]) -> list[str]:
    """候选：缺后缀（前缀匹配）、缺前缀或缺中间目录（末段同名）。"""
    base = token.rsplit("/", 1)[-1]
    out = []
    for path in known:
        if path.startswith(token) and path != token:
            out.append(path)
        elif path.endswith("/" + token) or path == base or path.rsplit("/", 1)[-1] == base:
            out.append(path)
    return sorted(set(out))


def check_backtick_paths(path: Path, rel: str, root: Path, known: list[str],
                          ignored: set[str] | None = None) -> list[Finding]:
    """反引号里写的仓库路径是否在仓里存在。"""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    clean, mapping = strip_fences(text)
    findings: list[Finding] = []
    for idx, line in enumerate(clean.splitlines()):
        if not line.strip():
            continue
        for match in CODE_SPAN_RE.finditer(line):
            for token in match.group(1).split():
                token = token.strip(",.;:，。；：、")
                if not _looks_like_repo_path(token):
                    continue
                if (root / token).exists():
                    continue
                if (path.parent / token).exists():
                    continue  # 文档所在目录下的相对引用（skill 正文引用自己的 references/）
                if ignored and token in ignored:
                    findings.append(Finding(
                        rel, mapping[idx] or 0, "runtime-path",
                        f"路径 `{token}` 是 gitignore 内的运行时件，仓里本来就没有",
                    ))
                    continue
                candidates = _completions(token, known)
                if len(candidates) == 1:
                    findings.append(Finding(
                        rel, mapping[idx] or 0, "path-fixable",
                        f"路径 `{token}` 不存在，唯一候选是 `{candidates[0]}`",
                    ))
                else:
                    extra = f"（候选 {len(candidates)} 个，不能自动补）" if candidates else ""
                    findings.append(Finding(
                        rel, mapping[idx] or 0, "path-missing",
                        f"路径 `{token}` 在仓里不存在{extra}",
                    ))
    return findings


# --------------------------------------------------------------------- 检查三：数量对账


def check_count_claims(path: Path, rel: str) -> list[Finding]:
    """「N 个已知缺口」与紧随其后的编号列表条目数是否一致。"""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    clean, mapping = strip_fences(text)
    lines = clean.splitlines()
    findings: list[Finding] = []
    for idx, line in enumerate(lines):
        match = COUNT_CLAIM_RE.search(line)
        if not match:
            continue
        claimed = parse_count(match.group(1))
        if claimed is None:
            continue
        # 紧随其后的编号列表：从下一行起，跳过空行，收连续的「1. 2. 3.」条目。
        j = idx + 1
        while j < len(lines) and not lines[j].strip():
            j += 1
        items = 0
        while j < len(lines) and ORDERED_ITEM_RE.match(lines[j]):
            items += 1
            j += 1
        if items == 0:
            continue  # 后面不是编号列表：判不了，不报
        if items != claimed:
            findings.append(Finding(
                rel, mapping[idx] or 0, "count-mismatch",
                f"文中写「{match.group(1)}{match.group(2) or ''}{match.group(3)}」，其后编号列表是 {items} 条",
            ))
    return findings


# --------------------------------------------------------------------- 扫描入口


def iter_doc_paths(root: Path, extra: list[str]) -> list[Path]:
    """默认面复用 check_writing_norms.iter_targets；extra 非空时只取给定文件。"""
    if extra:
        return [Path(p) for p in extra if Path(p).exists()]
    with _chdir(root):
        targets = iter_targets([])
    return [root / p for p in targets]


def _rel_to_root(path: Path, root: Path) -> str:
    """相对仓库根的 POSIX 路径；在仓外就原样返回。"""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def scan_files(paths: list[Path], root: Path, known: list[str], ignored: set[str]) -> list[Finding]:
    findings: list[Finding] = []
    for path in paths:
        try:
            rel = path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            rel = path.as_posix()
        findings.extend(check_links(path, rel, root))
        findings.extend(check_backtick_paths(path, rel, root, known, ignored))
        findings.extend(check_count_claims(path, rel))
    unique = {(f.path, f.line, f.category, f.message): f for f in findings}
    return sorted(unique.values(), key=lambda f: (f.path, f.line, f.category, f.message))


def collect_tokens(paths: list[Path]) -> set[str]:
    """扫出所有像仓库路径的反引号内容（不管存不存在），供 gitignore 判定批量使用。"""
    tokens: set[str] = set()
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        clean, _mapping = strip_fences(text)
        for match in CODE_SPAN_RE.finditer(clean):
            for token in match.group(1).split():
                token = token.strip(",.;:，。；：、")
                if _looks_like_repo_path(token):
                    tokens.add(token)
    return tokens


def check_ignore_payload(candidates: list[str]) -> bytes:
    """喂给 `git check-ignore --stdin` 的字节串：只用 LF。

    为什么用 bytes 而不是 text 模式：text 模式会把 "\n" 翻成 "\r\n"（Windows），
    git 读到的路径带上回车，忽略规则就匹配不上——运行时件会被误判成缺陷。
    """
    return ("\n".join(candidates) + "\n").encode("utf-8")


def ignored_paths(root: Path, candidates: list[str]) -> set[str]:
    """哪些路径落在 .gitignore 里——那些是运行时件，仓里本来就没有，不算缺陷。"""
    if not candidates:
        return set()
    payload = check_ignore_payload(candidates)
    try:
        proc = subprocess.run(["git", "-C", str(root), "check-ignore", "--stdin"],
                              input=payload, capture_output=True, check=False)
    except OSError:
        return set()
    if proc.returncode not in (0, 1):
        return set()
    out = proc.stdout.decode("utf-8", "replace")
    return {line.strip().replace("\\", "/") for line in out.splitlines() if line.strip()}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="巡检文档里的死链、不存在的仓库路径与数量对账（只报告）")
    parser.add_argument("paths", nargs="*", help="只扫这些文件")
    parser.add_argument("--base", help="增量模式：只扫相对该 ref 有改动的文件")
    parser.add_argument("--root", default=str(REPO), help="仓库根（默认脚本所在仓库）")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"仓库根不存在：{args.root}", file=sys.stderr)
        return 2
    missing = [p for p in args.paths if not Path(p).exists()]
    if missing:
        for p in missing:
            print(f"文件不存在：{p}", file=sys.stderr)
        return 2

    changed: set[str] | None = None
    if args.base:
        try:
            with _chdir(root):
                changed = changed_files(args.base)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2

    targets = iter_doc_paths(root, args.paths)
    if changed is not None:
        targets = [p for p in targets if _rel_to_root(p, root) in changed]
    ignored = ignored_paths(root, sorted(collect_tokens(targets)))
    files = tracked_files(root)
    findings = scan_files(targets, root, files + tracked_dirs(files), ignored)

    counts = {name: 0 for name in CATEGORIES}
    defects = 0
    for finding in findings:
        counts[finding.category] = counts.get(finding.category, 0) + 1
        if finding.category in DEFECT_CATEGORIES:
            defects += 1
        print(f"{finding.path}:{finding.line} [{finding.category} {CATEGORIES[finding.category]}] {finding.message}")
    summary = "、".join(f"{CATEGORIES[name]} {counts[name]}" for name in DEFECT_CATEGORIES)
    print(f"共 {defects} 处待核（{summary}）；另有运行时件路径 {counts['runtime-path']} 处。本工具只报告，不阻断。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(lambda: main(sys.argv[1:])))
