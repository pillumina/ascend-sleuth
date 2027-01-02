#!/usr/bin/env python3
# verify_pr_body.py —— 校验 PR body：模板结构完整性 + 低耗神护栏（pr-template CI）
#
# 设计约束（2026-08-30 讨论确立，2027-01 增加低耗神护栏，2027-02 增加标题与
# 去公文味检查）：
#   - 只校验"用了正确的模板 + 关键结构字段存在"——这是流程完整性的保证
#   - **不校验 Agent 预核意见是否填写**——agent 提交链路未打通的人
#     （内网平台 / 手动提交）不应被硬卡；意见是可选增值，不是流程门槛
#   - 模板结构锚点 = 模板文件里的 "## " 区块标题（五类首节都必须是"背景与动机"、
#     knowledge 类必须有三分类、高风险类必须有触发条件/双签、methodology 必须有回归测试…）
#   - "背景与动机" 只进 REQUIRED_SECTIONS，不进 TEMPLATE_HINTS：它对五类模板都成立，
#     放进特征词只会抬高所有模板的匹配分，让只写了这一节的 body 被误判成某个模板
#   - 必含区块按"行首 `## ` 标题"匹配，不按整段 body 的子串包含：后者会被注释里的同一串
#     字面量绕过（2026-10-08 独立预核给出的反例），门就形同不存在
#   - methodology 模板已瘦身为 3 节：旧 5 节锚点保留在 REQUIRED_SECTIONS（在途 PR 仍按
#     旧模板创建），新 3 节放在 ALTERNATE_REQUIRED_SECTIONS，两套任一齐全即通过
#
# 低耗神护栏（两档强度，见贡献治理设计稿）：
#   - **硬拦截（exit 1）**：正文任何位置出现仓库外本机路径形态——/Users/<名>/、/home/<名>/、
#     C:\Users\<名>\、/.orca/、proposals/tasks/。只拦"带具体路径段"的形态：讨论规则时写
#     「不要把本机路径贴进正文」不会命中，写出真实目录就会命中——评审环境没有作者的本机
#     目录，路径贴出来既核对不了又泄露机器布局。
#   - **风格警告 [WARN]（默认不拦截）**：对散文部分（跳过代码围栏与行内代码——命令、字段名、
#     词表原文是原值）扫描禁用词、内部代号，以及标题风格、正文散文长度与全篇破折号数。
#     默认只打 [WARN]：外部贡献者未必读过内部词表，硬拦只产生挫败感；本地预检与 bot 自检
#     用 --strict-style 收紧（全部 [WARN] 按未通过处理，exit 1）。
#   - 禁用词来自 terminology.md §3.1/§3.4/§3.5 与本仓高频公文/AI 味词；继续排除「收题面」
#     一类复合词误报。内部代号检测独立编号（B1–B3、P0–P12、档 A/B/C、批次 1/2/3、Top 1
#     等），同样跳过代码围栏与行内代码。
#   - 标题轻校验：--title <str> 去掉 type(scope): 前缀后，超过 35 字、含 + 号拼接、含内部
#     代号、含 2 个及以上顿号时警告。阈值目标 30 字，留出英文标识符的余量。
#   - 正文防膨胀：剔除代码围栏、<details>…</details>、表格行（以及不渲染的 HTML 注释）后
#     散文非空白字符超过 2,000 字、单个普通散文段超过 220 字、或全篇 —— 超过 3 处时警告。
#     段长检查先剔除代码围栏、HTML 注释、<details>…</details>、标题行、表格行、引用行与
#     列表项，只对连续普通散文段按剔除行内代码后的非空白字符数检查。
#
# 用法：
#   CI / 管道：PR body 经 stdin 传入
#     gh pr view <N> --json body --jq .body | python3 scripts/verify_pr_body.py
#   本地预检：python3 scripts/verify_pr_body.py --strict-style --title '<标题>' < 拟提交正文.md
#   自检：不带管道直接运行（stdin 是终端）或加 --self-check——对 5 份模板与
#     正反例（路径拦截、禁词 WARN、--strict-style 退出码）跑一遍内置样例
# 非零退出 = 模板结构缺失 / 本机路径泄漏 / strict 模式下风格警告命中。

import argparse
import re
import sys
from pathlib import Path
from typing import Optional

from _cli import main_entry

# 模板 → 必含的"## "区块锚点（流程完整性的最小集；Agent 意见区块不在此列）
REQUIRED_SECTIONS = {
    "knowledge_intake": ["背景与动机", "初筛结论", "脱敏自查", "完整性"],
    "knowledge_modification": ["背景与动机", "触发条件", "变更依据", "双签", "影响与回退"],
    "reference": ["背景与动机", "变更类型", "词条清单", "来源与验证状态", "查重与归类"],
    "methodology": ["背景与动机", "变更内容", "设计原则", "回归测试", "影响与风险"],
    "structure": ["背景与动机", "变更类型", "依据", "迁移检查单", "双签"],
}

# 改名前提交的 PR 还用旧节名：校验与识别都认（新 PR 用上面的新名）
SECTION_ALIASES = {
    "初筛结论": "预分诊结论",
    "触发条件": "触发条款",
    "设计原则": "原则追溯",
    "回归测试": "回归检查",
    "影响与风险": "影响面与合入风险",
    "查重与归类": "聚类检查",
    "迁移检查单": "迁移完整性检查单",
}

# 新模板结构：methodology 从 7 节 18 个冒号填空瘦身为 3 节自然结构。旧 5 节仍留在
# REQUIRED_SECTIONS，两套任一齐全即通过，兼容在途按旧模板创建的 PR。
ALTERNATE_REQUIRED_SECTIONS = {
    "methodology": ["背景与改动", "审阅提示", "验证"],
}

# body 里出现这些特征词 → 判定为对应模板（宽松匹配，防误判）
TEMPLATE_HINTS = {
    "knowledge_intake": ["初筛结论", "预分诊结论", "new_pattern", "covered_by", "variant_of"],
    "knowledge_modification": ["触发条件", "触发条款", "变更依据", "双签"],
    "reference": ["词条清单", "查重与归类", "聚类检查", "来源与验证状态"],
    "methodology": ["设计原则", "原则追溯", "回归测试", "回归检查", "影响与风险", "影响面",
                    "背景与改动", "审阅提示"],
    "structure": ["迁移检查单", "迁移完整性检查单", "路由与结构", "triage-tree"],
}

# 仓库外本机路径形态：正文任何位置命中即拦截（label 用于报错展示）
LOCAL_PATH_PATTERNS = [
    (re.compile(r"/Users/[A-Za-z0-9._-]+/"), "/Users/<用户名>/…"),
    (re.compile(r"/home/[A-Za-z0-9._-]+/"), "/home/<用户名>/…"),
    (re.compile(r"C:\\Users\\[A-Za-z0-9._-]+\\"), "C:\\Users\\<用户名>\\…"),
    (re.compile(r"/\.orca/"), "/.orca/…"),
    (re.compile(r"proposals/tasks/"), "proposals/tasks/…"),
]

# 禁用词 → 替换建议（terminology.md §3.1 去掉「收题」：它会在「收题面」等复合词上子串误报；
# 2027-02 补充本仓高频公文/AI 味词，含 §3.4/§3.5 的流程词与晦涩简称）
BANNED_WORDS = {
    "夹具": "固定回归样例 / 固定样例 / 保留测试集",
    "判词": "结论 / 判定结论",
    "两臂": "基线与候选",
    "多臂": "多组对照",
    "每臂": "各组",
    "臂名": "组名",
    "对照臂": "对照组",
    "主臂": "主组",
    "基线臂": "基线组",
    "账本": "记录 / 评估记录",
    "台账": "记录",
    "成本轴": "成本指标",
    "半硬": "需人工确认的检查",
    "硬门": "强制检查",
    "软门": "警告检查",
    "证据包": "评估报告",
    "落点": "位置 / 实现位置",
    "留痕": "记录 / 可追溯",
    "收口": "收尾 / 定稿",
    "腐烂": "过期 / 退化",
    "咬人": "能报错 / 会报错",
    "钉住": "固定 / 明确断言",
    "翻转": "改变 / 反转",
    "闭环": "完整流程 / 收尾",
    "落盘": "写入文件 / 保存",
    "透传": "原样传递 / 转发",
    "基元": "公共基础函数 / 基础能力",
    "入队": "加入队列 / 排队",
    "心智负担": "阅读负担 / 认知负担",
    "机械配套": "配套调整 / 附属修改",
    "原样搬出": "照抄 / 直接搬过来",
    "失去区分力": "不再能区分",
}

# 禁用词的复合词豁免：命中词后若紧跟这些字，属正常复合词，不算禁用词。
# 「进入队列」里的「入队」是普通动词，不是本仓的内部说法。
BANNED_WORD_EXCLUSIONS = {
    "入队": r"(?!列)",
}

BANNED_WORD_PATTERNS = {
    word: re.compile(re.escape(word) + BANNED_WORD_EXCLUSIONS.get(word, ""))
    for word in BANNED_WORDS
}

# 散文里的独立内部编号：用自定义边界区分中英文（Python 的 \b 把中文也算 \w）。
INTERNAL_CODENAME_PATTERNS = (
    ("B1–B3", re.compile(r"(?<![A-Za-z0-9_])B[1-3](?![A-Za-z0-9_])")),
    ("P0–P12", re.compile(r"(?<![A-Za-z0-9_])P(?:1[0-2]|[0-9])(?![A-Za-z0-9_])")),
    ("档 A/B/C", re.compile(
        r"(?:(?<![文归存建改清分])档\s*[A-C](?![A-Za-z0-9_])|"
        r"(?<![A-Za-z0-9_])[A-C]\s*档(?!案))"
    )),
    ("批次 1/2/3", re.compile(r"批次\s*[123](?![0-9])")),
    ("Top N", re.compile(r"(?<![A-Za-z])Top\s*\d+(?![0-9])")),
)

TITLE_PREFIX_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*(?:\([^)]*\))?:\s*")
TITLE_MAX_CHARS = 35
PROSE_MAX_CHARS = 2000
PARAGRAPH_MAX_CHARS = 220
EM_DASH_MAX = 3
LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s")

DETAILS_RE = re.compile(r"<details\b[^>]*>.*?</details>", re.IGNORECASE | re.DOTALL)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def detect_template(body: str) -> Optional[str]:
    best, best_score = None, 0
    for tpl, hints in TEMPLATE_HINTS.items():
        score = sum(1 for h in hints if h in body)
        if score > best_score:
            best, best_score = tpl, score
    return best if best_score > 0 else None


def strip_code_spans(text: str) -> str:
    """去围栏代码块与行内代码，保留行号：禁用词只扫散文，命令与字段名里的字面是原值。"""
    out, in_fence = [], False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            out.append("")
            continue
        if in_fence:
            out.append("")
            continue
        out.append(re.sub(r"`[^`]*`", lambda m: "`" + " " * (len(m.group(0)) - 2) + "`", line))
    return "\n".join(out)


def extract_prose(body: str) -> str:
    """正文散文：剔除 HTML 注释、<details> 折叠块、代码围栏与表格行。"""
    text = HTML_COMMENT_RE.sub("", body)
    text = strip_code_spans(text)
    text = DETAILS_RE.sub("", text)
    lines = [
        line for line in text.splitlines()
        if not (line.lstrip().startswith("|") or line.count("|") >= 2)
    ]
    return "\n".join(lines)


def count_prose_chars(body: str) -> int:
    """散文非空白字符数（字数口径：剔除注释、折叠块、代码与表格行后逐字符计）。"""
    return len(re.sub(r"\s", "", extract_prose(body)))


def count_em_dashes(body: str) -> int:
    """全篇长破折号 —— 的出现次数。"""
    return body.count("——")


def _mask_block_lines(body: str) -> list[str]:
    """按行屏蔽非散文块（围栏、HTML 注释、<details>），保留行号。"""
    lines: list[str] = []
    in_fence = False
    in_comment = False
    in_details = False
    for raw in body.splitlines():
        line = raw
        if in_comment:
            if "-->" in line:
                line = line.split("-->", 1)[1]
                in_comment = False
            else:
                lines.append("")
                continue
        if in_details:
            if "</details>" in line.lower():
                in_details = False
            lines.append("")
            continue
        if line.strip().startswith("```"):
            in_fence = not in_fence
            lines.append("")
            continue
        if in_fence:
            lines.append("")
            continue
        line = re.sub(r"`[^`]*`", lambda m: " " * len(m.group(0)), line)
        while "<!--" in line:
            before, rest = line.split("<!--", 1)
            if "-->" in rest:
                line = before + rest.split("-->", 1)[1]
            else:
                line = before
                in_comment = True
                break
        if re.search(r"<details\b", line, flags=re.IGNORECASE):
            line = DETAILS_RE.sub("", line)
            if re.search(r"<details\b", line, flags=re.IGNORECASE):
                line = re.split(r"<details\b", line, maxsplit=1, flags=re.IGNORECASE)[0]
                in_details = True
        lines.append(line)
    return lines


def find_long_paragraphs(body: str) -> list[tuple[int, int]]:
    """普通散文段超过 PARAGRAPH_MAX_CHARS 的段（起始行号、字数）。"""
    hits: list[tuple[int, int]] = []
    buf: list[str] = []
    start = 0

    def flush() -> None:
        nonlocal buf, start
        if buf:
            text = re.sub(r"`[^`]*`", "", "".join(buf))
            size = len(re.sub(r"\s", "", text))
            if size > PARAGRAPH_MAX_CHARS:
                hits.append((start, size))
        buf = []
        start = 0

    for lineno, line in enumerate(_mask_block_lines(body), 1):
        stripped = line.strip()
        special = (
            not stripped
            or stripped.startswith("#")
            or stripped.startswith("|")
            or line.count("|") >= 2
            or stripped.startswith(">")
            or LIST_ITEM_RE.match(line) is not None
        )
        if special:
            flush()
            continue
        if not buf:
            start = lineno
        buf.append(line)
    flush()
    return hits


def strip_title_prefix(title: str) -> str:
    """去掉 type(scope): 前缀后的标题正文。"""
    return TITLE_PREFIX_RE.sub("", title.strip(), count=1).strip()


def find_local_paths(body: str) -> list[tuple[int, str, str]]:
    """正文里命中的仓库外本机路径（任何位置都算，含代码块——真实路径没有原值豁免）。"""
    hits = []
    for lineno, line in enumerate(body.splitlines(), 1):
        for pattern, label in LOCAL_PATH_PATTERNS:
            if pattern.search(line):
                hits.append((lineno, label, line.strip()))
                break
    return hits


def find_banned_words(body: str) -> list[tuple[int, str, str]]:
    """散文部分命中的禁用词（代码围栏与行内代码跳过）。"""
    prose = strip_code_spans(body)
    hits = []
    for lineno, line in enumerate(prose.splitlines(), 1):
        for word, suggestion in BANNED_WORDS.items():
            if BANNED_WORD_PATTERNS[word].search(line):
                hits.append((lineno, word, suggestion))
    return hits


def find_internal_codenames(text: str) -> list[tuple[int, str, str]]:
    """散文里独立的内部代号（代码围栏与行内代码跳过），返回 (行号, 原文, 类别)。"""
    prose = strip_code_spans(text)
    hits = []
    for lineno, line in enumerate(prose.splitlines(), 1):
        found = []
        for label, pattern in INTERNAL_CODENAME_PATTERNS:
            for match in pattern.finditer(line):
                found.append((match.start(), match.group(0), label))
        for _, token, label in sorted(found):
            hits.append((lineno, token, label))
    return hits


def find_title_issues(title: str) -> list[str]:
    """--title 轻校验：前缀后长度、+、内部代号与顿号串。返回问题描述列表。"""
    stripped = strip_title_prefix(title)
    issues = []
    if len(stripped) > TITLE_MAX_CHARS:
        issues.append(
            f"去掉 type(scope): 前缀后 {len(stripped)} 字，超过 {TITLE_MAX_CHARS} 字"
            "（目标 30 字内）"
        )
    if "+" in stripped or "＋" in stripped:
        issues.append("含 + 号拼接，像是把多件事写进一个标题")
    codenames = find_internal_codenames(stripped)
    if codenames:
        tokens = "、".join(dict.fromkeys(token for _, token, _ in codenames))
        issues.append(f"含内部代号：{tokens}")
    if stripped.count("、") >= 2:
        issues.append(f"含 {stripped.count('、')} 个顿号，像是用顿号串了多件事")
    return issues


def _missing_sections(headings: list[str], required: list[str]) -> list[str]:
    return [
        s for s in required
        if not any(h.startswith(f"## {name}") for h in headings
                   for name in (s, SECTION_ALIASES.get(s)) if name)
    ]


def verify_body(body: str, strict_style: bool = False,
                title: Optional[str] = None) -> tuple[list[str], int]:
    """校验 PR body，返回 (输出行, 退出码)。打印交给调用方，便于自检与单测复用。"""
    if not body.strip():
        return (["PR body 为空——未使用任何模板"], 1)

    tpl = detect_template(body)
    if tpl is None:
        return ([
            "未识别出 PR 模板——body 不含任何模板特征（初筛结论/触发条件/词条清单/回归测试/迁移检查单）",
            "请使用 .github/PULL_REQUEST_TEMPLATE/ 下的对应模板创建 PR",
        ], 1)

    headings = [l.strip() for l in body.splitlines() if l.strip().startswith("## ")]
    required_options = [REQUIRED_SECTIONS[tpl]]
    if tpl in ALTERNATE_REQUIRED_SECTIONS:
        required_options.append(ALTERNATE_REQUIRED_SECTIONS[tpl])
    missing_options = [_missing_sections(headings, req) for req in required_options]
    if all(missing_options):
        missing = min(missing_options, key=len)
        return ([
            f"识别模板: {tpl}，但缺少关键区块: {missing}",
            "模板流程未走完整（关键结构字段缺失）——按对应模板补全",
        ], 1)

    leaks = find_local_paths(body)
    if leaks:
        out = [f"识别模板: {tpl}，但正文出现仓库外本机路径（硬拦截）:"]
        for lineno, label, frag in leaks:
            out.append(f"  第 {lineno} 行: 命中 {label}——「{frag[:60]}」")
        out.append("评审环境没有你的本机目录，路径贴出来核对不了；删掉或改成仓库内相对路径。")
        return (out, 1)

    out = []
    warning_lines = 0
    warns = find_banned_words(body)
    if warns:
        warning_lines += len(warns)
        out.append(f"[WARN] 散文部分出现 {len(warns)} 处禁用词"
                   f"（docs/spec/terminology.md §3.1/§3.4/§3.5 等；已跳过代码块与行内代码）:")
        for lineno, word, suggestion in warns:
            out.append(f"  第 {lineno} 行: 「{word}」→ 建议改为「{suggestion}」")

    codenames = find_internal_codenames(body)
    if codenames:
        warning_lines += len(codenames)
        out.append(f"[WARN] 散文里出现 {len(codenames)} 处内部代号"
                   "（已跳过代码块与行内代码）:")
        for lineno, token, label in codenames:
            out.append(f"  第 {lineno} 行: 「{token}」（{label}）")

    title_issues = find_title_issues(title) if title is not None else []
    if title_issues:
        warning_lines += len(title_issues)
        out.append(f"[WARN] PR 标题风格有 {len(title_issues)} 项问题:")
        for issue in title_issues:
            out.append(f"  - {issue}")

    prose_chars = count_prose_chars(body)
    if prose_chars > PROSE_MAX_CHARS:
        warning_lines += 1
        out.append(f"[WARN] 正文散文 {prose_chars} 字，超过 {PROSE_MAX_CHARS:,} 字"
                   "（已剔除代码围栏、<details> 折叠块、表格行与 HTML 注释）")

    long_paragraphs = find_long_paragraphs(body)
    if long_paragraphs:
        warning_lines += len(long_paragraphs)
        out.append(f"[WARN] 普通散文段超过 {PARAGRAPH_MAX_CHARS} 字"
                   f"（共 {len(long_paragraphs)} 段）:")
        for lineno, size in long_paragraphs:
            out.append(f"  第 {lineno} 行起: {size} 字")

    dash_count = count_em_dashes(body)
    if dash_count > EM_DASH_MAX:
        warning_lines += 1
        out.append(f"[WARN] 全篇长破折号「——」出现 {dash_count} 处，超过 {EM_DASH_MAX} 处")

    if warning_lines:
        if strict_style:
            out.append("[WARN] --strict-style 已开启：以上警告按未通过处理")
        else:
            out.append("[WARN] 默认不拦截（外部贡献者未必读过词表）；本地预检可用 --strict-style 收紧")

    has_agent = "Agent 预核意见" in body
    hint = "✓" if has_agent else "—（可选：非 agent 链路可留空，不拦截）"
    summary = f"识别模板: {tpl}，关键区块齐全 ✓"
    if warns:
        summary += f"；禁用词 [WARN] {len(warns)} 处" + ("（未通过）" if strict_style else "（不拦截）")
    if codenames:
        summary += f"；内部代号 [WARN] {len(codenames)} 处" + ("（未通过）" if strict_style else "（不拦截）")
    if title_issues:
        summary += f"；标题 [WARN] {len(title_issues)} 项" + ("（未通过）" if strict_style else "（不拦截）")
    if prose_chars > PROSE_MAX_CHARS:
        summary += f"；散文超长 [WARN]（{prose_chars} 字）" + ("（未通过）" if strict_style else "（不拦截）")
    if long_paragraphs:
        summary += f"；段落超长 [WARN] {len(long_paragraphs)} 段" + ("（未通过）" if strict_style else "（不拦截）")
    if dash_count > EM_DASH_MAX:
        summary += f"；破折号 [WARN]（{dash_count} 处）" + ("（未通过）" if strict_style else "（不拦截）")
    summary += f"；Agent 预核意见 {hint}"
    out.append(summary)
    return (out, 1 if (strict_style and warning_lines) else 0)


# ---- 自检：5 份模板 + 正反例（不带管道直接运行，或显式 --self-check 时跑）----

TEMPLATE_NAMES = ("knowledge_intake", "knowledge_modification", "reference", "methodology", "structure")
TEMPLATE_DIR = Path(__file__).resolve().parents[1] / ".github" / "PULL_REQUEST_TEMPLATE"

# 最小合法 methodology 正文：作正反例的共同底座（识别 + 必含区块都能过）
SELF_CHECK_BODY = """## 背景与动机

- 触发：评审反馈第一屏读不出动机
- 不做的代价：评审要打开全文才能判断
- 做完的变化：第一屏可判定

## 变更内容

- 对象：脚本

## 设计原则

- 本变更服务哪条设计原则：不新增

## 回归测试

- 无对照：纯文档改动

## 影响与风险

- 回退：revert 本 PR 即可
"""

# 新版 methodology 正文：3 节自然结构（同时验证与旧 5 节并存）
NEW_SELF_CHECK_BODY = """## 背景与改动

评审第一屏读不出改动目的，这次把模板压成三节并补上标题校验。

## 审阅提示

先看 scripts/verify_pr_body.py；这次没改知识类模板的业务区块。

## 验证

python3 scripts/verify_pr_body.py --self-check 通过。
"""


def run_self_check() -> int:
    """内置样例逐条跑：5 份模板、路径拦截、风格警告与 --strict-style 退出码。"""
    failures: list[str] = []

    def record(label: str, ok: bool, detail: str = "") -> None:
        print(("  ✓ " if ok else "  ✗ ") + label + ("" if ok or not detail else f"——{detail}"))
        if not ok:
            failures.append(label)

    print("verify_pr_body 自检：5 份模板 + 正反例")
    for name in TEMPLATE_NAMES:
        path = TEMPLATE_DIR / f"{name}.md"
        if not path.exists():
            record(f"模板 {name}.md 过校验", False, f"文件不存在: {path}")
            continue
        text = path.read_text(encoding="utf-8")
        _, code = verify_body(text, strict_style=True)
        record(f"模板 {name}.md 过校验（识别 + 必含区块 + 护栏）",
               code == 0 and detect_template(text) == name)

    record("常规正文放行（无路径、无禁用词，exit 0）",
           verify_body(SELF_CHECK_BODY)[1] == 0)
    record("新版 methodology 3 节正文放行（exit 0）",
           verify_body(NEW_SELF_CHECK_BODY, strict_style=True)[1] == 0)

    for label, fragment in (
        ("/Users/<名>/", "日志在 /Users/alice/work/logs/app.log，已裁剪后贴进对话"),
        ("/home/<名>/", "输出落在 /home/deploy/logs/run.out"),
        ("C:\\Users\\<名>\\", "缓冲写在 C:\\Users\\alice\\AppData\\Local\\tmp"),
        ("/.orca/", "会话记录在 /.orca/bots/x 下"),
        ("proposals/tasks/", "任务记录在 proposals/tasks/2027-01-01.md"),
    ):
        _, code = verify_body(SELF_CHECK_BODY + "\n" + fragment + "\n")
        record(f"本机路径 {label} 硬拦截（exit 1）", code == 1)

    warn_body = SELF_CHECK_BODY + "\n- 改前用夹具 11 个，改后统一叫固定回归样例\n"
    lines_default, code_default = verify_body(warn_body, strict_style=False)
    text_default = "\n".join(lines_default)
    _, code_strict = verify_body(warn_body, strict_style=True)
    record("禁用词默认 [WARN] 不拦截（exit 0）",
           code_default == 0 and "[WARN]" in text_default and "夹具" in text_default)
    record("--strict-style 时禁用词按未通过（exit 1）", code_strict == 1)

    fenced = SELF_CHECK_BODY + "\n```\n固定样例目录 eval/golden/*.fixture.yaml（夹具清单）\n```\n"
    lines_f, code_f = verify_body(fenced, strict_style=True)
    record("代码围栏里的字面不触发禁用词",
           code_f == 0 and "[WARN]" not in "\n".join(lines_f))
    inline = SELF_CHECK_BODY + "\n- 词表原文：`夹具 → 固定回归样例`\n"
    lines_i, code_i = verify_body(inline, strict_style=True)
    record("行内代码里的字面不触发禁用词",
           code_i == 0 and "[WARN]" not in "\n".join(lines_i))

    code_body = SELF_CHECK_BODY + "\n- 先做 B1 的实现，再处理 P0 问题，按批次 1 推进。\n"
    lines_c, code_c = verify_body(code_body, strict_style=False)
    _, code_c_strict = verify_body(code_body, strict_style=True)
    record("内部代号默认 [WARN] 不拦截（exit 0）",
           code_c == 0 and "内部代号" in "\n".join(lines_c))
    record("--strict-style 时内部代号按未通过（exit 1）", code_c_strict == 1)

    good_title = "docs(guide): 更新 CODEOWNERS 实际状态并拆分长段"
    bad_title = "feat(eval): 新增甲、乙、丙三项检查"
    lines_t, code_t = verify_body(NEW_SELF_CHECK_BODY, strict_style=False, title=bad_title)
    _, code_t_strict = verify_body(NEW_SELF_CHECK_BODY, strict_style=True, title=bad_title)
    record("标题风格默认 [WARN] 不拦截（exit 0）",
           code_t == 0 and "PR 标题风格" in "\n".join(lines_t))
    record("--strict-style 时标题风格按未通过（exit 1）", code_t_strict == 1)
    record("短直白标题放行（strict 模式 exit 0）",
           verify_body(NEW_SELF_CHECK_BODY, strict_style=True, title=good_title)[1] == 0)

    long_prose = SELF_CHECK_BODY + "\n" + "甲" * 2100 + "\n"
    _, code_l = verify_body(long_prose, strict_style=True)
    record("散文超 2,000 字在 strict 模式下失败（exit 1）", code_l == 1)
    folded = (SELF_CHECK_BODY + "\n<details>\n<summary>长输出</summary>\n\n"
              + "乙" * 2500 + "\n</details>\n\n"
              + "| 项 | 值 |\n|---|---|\n| 表格 | " + "丙" * 2500 + " |\n")
    _, code_folded = verify_body(folded, strict_style=True)
    record("details 与表格行不计入散文字数（strict 模式 exit 0）", code_folded == 0)

    para_220 = SELF_CHECK_BODY + "\n" + "甲" * 220 + "\n"
    record("普通散文段 220 字放行（strict 模式 exit 0）",
           verify_body(para_220, strict_style=True)[1] == 0)
    para_221 = SELF_CHECK_BODY + "\n" + "甲" * 221 + "\n"
    lines_p, code_p = verify_body(para_221, strict_style=False)
    _, code_p_strict = verify_body(para_221, strict_style=True)
    record("普通散文段超 220 字默认 [WARN] 不拦截（exit 0）",
           code_p == 0 and "普通散文段" in "\n".join(lines_p))
    record("--strict-style 时普通散文段超 220 字按未通过（exit 1）", code_p_strict == 1)
    list_para = SELF_CHECK_BODY + "\n- " + "甲" * 260 + "\n"
    record("长列表项不计入普通散文段（strict 模式 exit 0）",
           verify_body(list_para, strict_style=True)[1] == 0)
    details_para = (SELF_CHECK_BODY + "\n<details>\n<summary>长段</summary>\n\n"
                    + "乙" * 300 + "\n</details>\n")
    record("details 里的长段不计入普通散文段（strict 模式 exit 0）",
           verify_body(details_para, strict_style=True)[1] == 0)

    dash_body = SELF_CHECK_BODY + "\n- 甲——乙——丙——丁——戊\n"
    _, code_d = verify_body(dash_body, strict_style=True)
    record("破折号超 3 处在 strict 模式下失败（exit 1）", code_d == 1)

    if failures:
        print(f"自检未通过：{len(failures)} 项——{failures}")
        return 1
    print("自检全部通过")
    return 0


def main():
    parser = argparse.ArgumentParser(description="校验 PR body：模板结构完整性 + 低耗神护栏")
    parser.add_argument("--strict-style", action="store_true",
                        help="风格警告（禁用词、内部代号、标题、字数、段长、破折号）也按未通过处理（退出码非零）")
    parser.add_argument("--title", help="PR 标题：去掉 type(scope): 前缀后检查长度、+、顿号与内部代号")
    parser.add_argument("--self-check", action="store_true",
                        help="对 5 份模板与正反例跑内置自检样例（stdin 是终端时默认走这条）")
    args = parser.parse_args()
    if args.self_check or sys.stdin.isatty():
        return run_self_check()
    lines, code = verify_body(sys.stdin.read(), strict_style=args.strict_style, title=args.title)
    for line in lines:
        print(line, flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
