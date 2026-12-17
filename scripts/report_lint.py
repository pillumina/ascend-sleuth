#!/usr/bin/env python3
"""report_lint.py —— 人读定位报告的结构自检（diagnose 产出面）

用法：
  python3 scripts/report_lint.py traces/<session_id>.report.md
  python3 scripts/report_lint.py <报告> --trace traces/<session_id>.yaml
  python3 scripts/report_lint.py <报告> --quiet

**刻意不进 CI**（判据强度：原则六——闸门硬度与错误代价匹配）。报告是判断性产出：好不好读、
机制讲没讲透，由人审；能把机器钉住的只有"结构"这一层。硬门会逼出填空式套话，反而伤掉报告
存在的理由（读者要据此自行判断对错）。所以本脚本的定位是 **agent 交付前自检 + 单测式回归**，
不是合入门禁。

检查项（都是结构性的，不评价内容质量）：
  ① 必需小节齐全且非空（基本信息 / TL;DR / 背景与现场材料 / 证据链 / 修复方案 /
     当前状态与下一步 / 修订记录）；源码分析、机制图、后续整理建议、附录有内容才写，
     不写不报错，写了就不能是空壳
  ② TL;DR 是摘要不是正文（非空、行数有界）
  ③ mermaid 代码块成对闭合，图型为 flowchart 或 sequenceDiagram，图后紧跟「图注：……」；
     flowchart 带 classDef 与 class 语义配色
  ④ 证据链有日志材料时至少有一块可复制命令的代码围栏；本轮无日志材料时写明
  ⑤ 报告点名的 traces/ 证据路径真实存在（证据落盘纪律的机器面）
  ⑥ 报告写了后续整理建议节时，trace 必须有 sediment_candidates（两侧同源，不许写两套）

退出码：0 通过；1 有失败项；2 用法/文件问题。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from _cli import main_entry

# 必需小节（按标题关键词匹配，允许编号与措辞小幅差异）
REQUIRED_SECTIONS = [
    ("基本信息", 30),
    ("TL;DR", 30),
    ("背景", 60),
    ("证据链", 120),
    ("修复方案", 80),
    ("当前状态", 40),
    ("修订记录", 10),    # 报告是活件且 traces/ 无 VCS 历史，变更记录得自带
]
# 有内容才写的小节：整节可以省掉；写了就不能只放一个空标题
OPTIONAL_SECTIONS = [
    ("源码分析", 60),
    ("机制图", 30),
    ("后续整理建议", 60),
    ("附录", 40),        # 时间线 / 命令清单 / 环境备注——跨轮排查靠它
]
# 基本信息必须自证"这份是初判还是已闭环"
META_NEEDS = ["最后更新"]

# 改名前写出的报告用旧节名：自检仍认，新报告用上面的新名。
SECTION_ALIASES = {
    "基本信息": ("元信息",),
    "证据链": ("依据链",),
    "后续整理建议": ("沉淀建议",),
}

HEADING_RE = re.compile(r"^##\s+(.*)$", re.M)
TRACES_PATH_RE = re.compile(r"traces/[A-Za-z0-9._/\-]+")


def split_sections(text: str) -> dict[str, str]:
    """按 `## ` 标题切分：{标题原文: 正文}。"""
    out: dict[str, str] = {}
    marks = list(HEADING_RE.finditer(text))
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        out[m.group(1).strip()] = text[m.end():end]
    return out


def find_section(sections: dict[str, str], keyword: str) -> tuple[str, str] | None:
    for name in (keyword, *SECTION_ALIASES.get(keyword, ())):
        for title, body in sections.items():
            if name.lower() in title.lower():
                return title, body
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("report", help="报告路径（traces/<session_id>.report.md）")
    ap.add_argument("--trace", default="", help="配套 trace（默认取同目录同名的 .yaml）")
    ap.add_argument("--root", default=None, help="仓库根（默认脚本上两级）")
    ap.add_argument("--quiet", action="store_true", help="只打印失败项")
    args = ap.parse_args()

    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent.parent
    report = Path(args.report)
    if not report.is_absolute():
        report = Path.cwd() / report
    if not report.is_file():
        print(f"report_lint: 报告不存在: {report}", file=sys.stderr)
        return 2
    text = report.read_text(encoding="utf-8")
    sections = split_sections(text)

    failures: list[str] = []
    checks: list[str] = []

    def ok(label: str) -> None:
        checks.append(label)

    # ① 必需小节齐全且非空
    for keyword, min_chars in REQUIRED_SECTIONS:
        hit = find_section(sections, keyword)
        if hit is None:
            failures.append(f"缺小节「{keyword}」")
            continue
        body = hit[1].strip()
        if len(body) < min_chars:
            failures.append(f"小节「{hit[0]}」内容过短（{len(body)} 字 < {min_chars}）——空节等于没有")
    if not failures:
        ok(f"必需小节齐全且非空（{len(REQUIRED_SECTIONS)} 节）")

    # ①a 可选节：没写不报错；写了就不能是空壳
    for keyword, min_chars in OPTIONAL_SECTIONS:
        hit = find_section(sections, keyword)
        if hit is None:
            continue
        body = hit[1].strip()
        if len(body) < min_chars:
            failures.append(f"可选小节「{hit[0]}」内容过短（{len(body)} 字 < {min_chars}）——没有内容就删掉这一节")

    # ①b 基本信息自证首次/已修订
    meta = find_section(sections, "基本信息")
    if meta is not None:
        absent = [k for k in META_NEEDS if k not in meta[1]]
        if absent:
            failures.append("基本信息缺「" + "」「".join(absent) + "」——读者无法判断这份是初判还是已闭环")
        else:
            ok("基本信息含最后更新")

    # ② TL;DR 是摘要不是正文：只限非空行数，不设字符上限。
    # 600 字符只是后台报告提示词的写作建议；规则与理由见 report-template.md「交付前自检」。
    tldr = find_section(sections, "TL;DR")
    if tldr is not None:
        lines = [ln for ln in tldr[1].splitlines() if ln.strip()]
        if not lines:
            failures.append("TL;DR 为空")
        elif len(lines) > 6:
            failures.append(f"TL;DR 有 {len(lines)} 行非空内容——它是摘要，机制与细节放到第 4、5 节")
        else:
            ok(f"TL;DR 是摘要（{len(lines)} 行）")

    # ③ mermaid 成对 + 图型、语义配色与图注
    fences = re.findall(r"```mermaid\b", text)
    total_fences = len(re.findall(r"^```", text, re.M))
    if fences:
        before = len(failures)
        if total_fences % 2 != 0:
            failures.append(f"代码块围栏不配对（共 {total_fences} 个 ```）——mermaid 块可能没闭合")
        blocks = list(re.finditer(r"```mermaid\b([\s\S]*?)```", text))
        if len(blocks) != len(fences):
            failures.append("mermaid 代码块围栏不配对，无法完整检查")
        for i, m in enumerate(blocks, 1):
            body = m.group(1)
            kind = re.search(r"(?m)^\s*(flowchart|sequenceDiagram)\b", body)
            if kind is None:
                failures.append(f"Mermaid 图 {i} 缺少 flowchart 或 sequenceDiagram 图型")
            elif kind.group(1) == "flowchart":
                missing = []
                if not re.search(r"\bclassDef\s+", body):
                    missing.append("classDef")
                if not re.search(r"\bclass\s+", body):
                    missing.append("class")
                if missing:
                    failures.append(f"Mermaid 图 {i}（flowchart）缺少 {' 与 '.join(missing)} 语义配色")
            if not re.match(r"\s*图注[：:]", text[m.end():]):
                failures.append(f"Mermaid 图 {i} 后缺少紧跟的「图注：」说明")
        if len(failures) == before:
            ok(f"mermaid 图 {len(blocks)} 张，图型、配色与图注均合规")
    else:
        ok("无 mermaid 图（配置层问题可无图）")

    # ④ 证据链：有日志材料时要有一块可复制命令，无日志材料时写明
    evidence = find_section(sections, "证据链")
    if evidence is not None:
        body = evidence[1]
        if not re.search(r"```(?:bash|sh|shell|console)\b", body) and not re.search(
            r"无日志材料|没有日志材料", body
        ):
            failures.append("证据链缺少可复制的 ```bash 命令块，也没有说明本轮无日志材料")
        else:
            ok("证据链有可复制命令块或已说明本轮无日志材料")

    # ⑤ 报告点名的 traces/ 证据路径必须真实存在
    #
    # `traces/` 是**锚主检出**的运行时件（同一克隆的所有 worktree 共读共写，见
    # `scripts/exec_log_path.py` 的 `main_checkout`）：在 worktree 里跑本脚本时，
    # `root` 是 worktree、那里根本没有 traces/，于是每条都报「不存在」——假红。
    # 所以按 main_checkout 解析 traces 那一侧，其余路径仍按 root。
    traces_root = root
    try:
        import sys as _sys
        from pathlib import Path as _P
        _sys.path.insert(0, str(_P(__file__).resolve().parent))
        from exec_log_path import main_checkout
        main_root = main_checkout(root)
        if main_root is not None:
            traces_root = main_root
    except Exception:
        pass
    named = sorted(set(TRACES_PATH_RE.findall(text)))
    missing = [p for p in named if not ((traces_root / p).exists() or (root / p).exists())]
    if missing:
        failures.append("报告点名的路径不存在: " + "、".join(missing[:5]))
    else:
        ok(f"点名的 traces/ 路径都存在（{len(named)} 条）")

    # ⑥ 后续整理建议与 trace 的 sediment_candidates 同源
    if find_section(sections, "后续整理建议") is not None:
        if args.trace:
            trace_path = Path(args.trace)
        else:
            # 约定 `<session_id>.report.md` ↔ `<session_id>.yaml`（同名不同后缀，with_suffix 会把
            # `.report.md` 只换掉 `.md` → 得到 `.report.yaml`，所以按后缀前缀手工截）
            name = report.name
            base = name[: -len(".report.md")] if name.endswith(".report.md") else report.stem
            trace_path = report.with_name(base + ".yaml")
        if not trace_path.is_absolute():
            trace_path = Path.cwd() / trace_path
        if not trace_path.is_file():
            failures.append(f"报告有后续整理建议节，但配套 trace 找不到: {trace_path.name}")
        else:
            try:
                import yaml  # 报告自检依赖 PyYAML（与面板 host 的度量脚本同源依赖）
            except ModuleNotFoundError:
                print("report_lint: 需要 PyYAML（pip install pyyaml）", file=sys.stderr)
                return 2
            doc = yaml.safe_load(trace_path.read_text(encoding="utf-8")) or {}
            cands = doc.get("sediment_candidates") or []
            if not cands:
                failures.append("报告有后续整理建议节，但 trace 缺 sediment_candidates（两侧必须同源）")
            else:
                body = find_section(sections, "后续整理建议")[1].lower()
                absent = [str(c.get("kind")) for c in cands if c and str(c.get("kind", "")).lower() not in body]
                if absent:
                    failures.append("trace 里有报告未提到的候选类型: " + "、".join(absent))
                else:
                    ok(f"后续整理建议与 trace 同源（{len(cands)} 条候选）")

    for label in checks:
        if not args.quiet:
            print(f"  ✓ {label}")
    if failures:
        print(f"\n失败 {len(failures)} 项：")
        for f in failures:
            print(f"  ✗ {f}")
        return 1
    if not args.quiet:
        print("\n报告结构通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
