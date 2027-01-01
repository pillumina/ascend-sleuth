#!/usr/bin/env python3
# verify_pr_body.py —— 校验 PR body：模板结构完整性 + 低耗神护栏（pr-template CI）
#
# 设计约束（2026-08-30 讨论确立，2027-01 增加低耗神护栏）：
#   - 只校验"用了正确的模板 + 关键结构字段存在"——这是流程完整性的保证
#   - **不校验 Agent 预核意见是否填写**——agent 提交链路未打通的人
#     （内网平台 / 手动提交）不应被硬卡；意见是可选增值，不是流程门槛
#   - 模板结构锚点 = 模板文件里的 "## " 区块标题（五类首节都必须是"背景与动机"、
#     knowledge 类必须有三分类、高风险类必须有触发条件/双签、methodology 必须有回归测试…）
#   - "背景与动机" 只进 REQUIRED_SECTIONS，不进 TEMPLATE_HINTS：它对五类模板都成立，
#     放进特征词只会抬高所有模板的匹配分，让只写了这一节的 body 被误判成某个模板
#   - 必含区块按"行首 `## ` 标题"匹配，不按整段 body 的子串包含：后者会被注释里的同一串
#     字面量绕过（2026-10-08 独立预核给出的反例），门就形同不存在
#
# 低耗神护栏（两档强度，见贡献治理设计稿）：
#   - **硬拦截（exit 1）**：正文任何位置出现仓库外本机路径形态——/Users/<名>/、/home/<名>/、
#     C:\Users\<名>\、/.orca/、proposals/tasks/。只拦"带具体路径段"的形态：讨论规则时写
#     「不要把本机路径贴进正文」不会命中，写出真实目录就会命中——评审环境没有作者的本机
#     目录，路径贴出来既核对不了又泄露机器布局。
#   - **禁用词 [WARN]（默认不拦截）**：对散文部分（跳过代码围栏与行内代码——命令、字段名、
#     词表原文是原值）扫描 docs/spec/terminology.md §3.1 的 21 个高确定性禁用词
#     （去掉子串易误伤的「收题」），打印 [WARN] 与替换建议。默认不拦：外部贡献者未必读过
#     内部词表，硬拦只产生挫败感；本地预检与 bot 自检用 --strict-style 收紧。
#
# 用法：
#   CI / 管道：PR body 经 stdin 传入
#     gh pr view <N> --json body --jq .body | python3 scripts/verify_pr_body.py
#   本地预检：python3 scripts/verify_pr_body.py --strict-style < 拟提交正文.md
#   自检：不带管道直接运行（stdin 是终端）或加 --self-check——对 5 份模板与
#     正反例（路径拦截、禁词 WARN、--strict-style 退出码）跑一遍内置样例
# 非零退出 = 模板结构缺失 / 本机路径泄漏 / strict 模式下禁用词命中。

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

# body 里出现这些特征词 → 判定为对应模板（宽松匹配，防误判）
TEMPLATE_HINTS = {
    "knowledge_intake": ["初筛结论", "预分诊结论", "new_pattern", "covered_by", "variant_of"],
    "knowledge_modification": ["触发条件", "触发条款", "变更依据", "双签"],
    "reference": ["词条清单", "查重与归类", "聚类检查", "来源与验证状态"],
    "methodology": ["设计原则", "原则追溯", "回归测试", "回归检查", "影响与风险", "影响面"],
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

# 禁用词 → 替换建议（terminology.md §3.1 去掉「收题」：它会在「收题面」等复合词上子串误报）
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
}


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
            if word in line:
                hits.append((lineno, word, suggestion))
    return hits


def verify_body(body: str, strict_style: bool = False) -> tuple[list[str], int]:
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
    missing = [
        s for s in REQUIRED_SECTIONS[tpl]
        if not any(h.startswith(f"## {name}") for h in headings
                   for name in (s, SECTION_ALIASES.get(s)) if name)
    ]
    if missing:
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
    warns = find_banned_words(body)
    if warns:
        out.append(f"[WARN] 散文部分出现 {len(warns)} 处禁用词"
                   f"（docs/spec/terminology.md §3.1；已跳过代码块与行内代码）:")
        for lineno, word, suggestion in warns:
            out.append(f"  第 {lineno} 行: 「{word}」→ 建议改为「{suggestion}」")
        if strict_style:
            out.append("[WARN] --strict-style 已开启：禁用词按未通过处理")
        else:
            out.append("[WARN] 默认不拦截（外部贡献者未必读过词表）；本地预检可用 --strict-style 收紧")

    has_agent = "Agent 预核意见" in body
    hint = "✓" if has_agent else "—（可选：非 agent 链路可留空，不拦截）"
    summary = f"识别模板: {tpl}，关键区块齐全 ✓"
    if warns:
        summary += f"；禁用词 [WARN] {len(warns)} 处" + ("（未通过）" if strict_style else "（不拦截）")
    summary += f"；Agent 预核意见 {hint}"
    out.append(summary)
    return (out, 1 if (strict_style and warns) else 0)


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


def run_self_check() -> int:
    """内置样例逐条跑：5 份模板、路径拦截、禁词 WARN 与 --strict-style 退出码。"""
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

    if failures:
        print(f"自检未通过：{len(failures)} 项——{failures}")
        return 1
    print("自检全部通过")
    return 0


def main():
    parser = argparse.ArgumentParser(description="校验 PR body：模板结构完整性 + 低耗神护栏")
    parser.add_argument("--strict-style", action="store_true",
                        help="禁用词 [WARN] 也按未通过处理（退出码非零）")
    parser.add_argument("--self-check", action="store_true",
                        help="对 5 份模板与正反例跑内置自检样例（stdin 是终端时默认走这条）")
    args = parser.parse_args()
    if args.self_check or sys.stdin.isatty():
        return run_self_check()
    lines, code = verify_body(sys.stdin.read(), strict_style=args.strict_style)
    for line in lines:
        print(line, flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
