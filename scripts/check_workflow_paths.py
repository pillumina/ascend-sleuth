#!/usr/bin/env python3
# 工作流粗网与细网的一致性检查。
#
# 为什么要有这道门：GitHub 只支持 workflow 级 paths:，不支持 job 级——粗网不命中，
# 整个 workflow 就不起，job 里的 if: 根本没有机会求值。新增一条扫描面时如果只改
# 细网的 emit、忘了改粗网，那道门对它关心的文件**完全静默失效**：没人报错，
# 没人看到 check，扫过与没扫无法区分。
#
# 本仓已经在这个坑上栽过两轮（细网加了 docs/ 与面板，粗网没跟上）。所以把它变成
# 机械检查：细网每条 emit 正则能匹配到的真实文件，都必须被**每个事件**的
# workflow 级 paths: 覆盖。
#
# 三条判据：
#   ① 按事件分别判定——push 与 pull_request 的 paths: 是两处独立文本，
#      "改一处忘了另一处"正是最常见的手滑。任一事件盖不住即红。
#   ② 样例从真实树派生（git ls-files）——写死样例的话，新增的扫描面永远
#      不被检查：那条 emit 匹配不到任何样例，空集满足约束，判定为一致。
#   ③ emit 规则匹配不到任何跟踪文件即红——规则写错了（路径拼错）也会静默。
#
# 用法：
#   python3 scripts/check_workflow_paths.py

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from _cli import base_parser, main_entry
from _yaml import load_file

WF_REL = ".github/workflows/kb-checks.yml"
EVENTS = ("push", "pull_request")


def glob_to_re(pat):
    # 把 GitHub 的 paths glob 转成正则（只支持 ** 与 * 两种，够用）
    out = ""
    i = 0
    while i < len(pat):
        if pat.startswith("**", i):
            out += ".*"
            i += 2
            continue
        if pat[i] == "*":
            out += "[^/]*"
            i += 1
            continue
        out += re.escape(pat[i])
        i += 1
    return re.compile("^" + out + "$")


def event_paths(doc):
    # 每个事件的 paths: 列表。PyYAML 按 YAML 1.1 解析，键 on 会变成 True。
    on = doc.get("on", doc.get(True)) or {}
    out = {}
    for ev in EVENTS:
        cfg = on.get(ev) or {}
        out[ev] = list(cfg.get("paths") or [])
    return out


def emit_rules(doc):
    # 细网：changes job 里 emit <名字> '<正则>' 的规则
    changes = (doc.get("jobs") or {}).get("changes") or {}
    rules = []
    for st in changes.get("steps") or []:
        for m in re.finditer(r"emit\s+(\S+)\s+'([^']+)'", st.get("run") or ""):
            rules.append((m.group(1), re.compile(m.group(2))))
    return rules


def tracked_files(root):
    # core.quotePath=false：默认 git 会把非 ASCII 路径输出成 "docs/\\344..." 形式，
    # 匹配不上 ^docs/，中文文件名对门隐形（漏挡）。
    r = subprocess.run(["git", "-C", str(root), "-c", "core.quotePath=false", "ls-files"],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", check=False)
    if r.returncode != 0:
        return None
    return [f for f in r.stdout.splitlines() if f]


def check(root):
    """返回 (gaps, empty_rules, n_rules, n_files)：缺口与空规则清单。"""
    wf_path = root / WF_REL
    if not wf_path.exists():
        print("找不到 " + WF_REL, file=sys.stderr)
        return None
    doc = load_file(wf_path)
    paths = event_paths(doc)
    rules = emit_rules(doc)
    if not rules:
        print("没解析到 emit 规则——工作流结构变了？本检查需要同步更新。", file=sys.stderr)
        return None

    files = tracked_files(root)
    if files is None:
        print("取不到跟踪文件清单（不是 git 检出？）——本检查需要 git。", file=sys.stderr)
        return None

    # 每条 emit 规则在真实树里匹配到的文件
    matched = {}
    empty_rules = []
    for name, pat in rules:
        hits = [f for f in files if pat.search(f)]
        matched[name] = hits
        if not hits:
            empty_rules.append(name)

    # 每个事件单独判覆盖
    # 两处 paths: 必须相等——"改一处忘了另一处"正是最常见的手滑，
    # 合并成并集判定反而会放过它（并集里任一处有就当覆盖）。
    if set(paths["push"]) != set(paths["pull_request"]):
        only_push = sorted(set(paths["push"]) - set(paths["pull_request"]))
        only_pr = sorted(set(paths["pull_request"]) - set(paths["push"]))
        print("push 与 pull_request 的 paths: 不一致：", file=sys.stderr)
        if only_push:
            print("  只在 push 里：" + ", ".join(only_push), file=sys.stderr)
        if only_pr:
            print("  只在 pull_request 里：" + ", ".join(only_pr), file=sys.stderr)
        print("修法：两处改成同一份清单。", file=sys.stderr)
        return ([(None, "paths 不一致", [])], [], len(rules), len(files))

    gaps = []
    for ev in EVENTS:
        res = [glob_to_re(p) for p in paths[ev]]
        for name, pat in rules:
            uncovered = [f for f in matched[name] if not any(r.search(f) for r in res)]
            if uncovered:
                gaps.append((ev, name, uncovered))
    return gaps, empty_rules, len(rules), len(files)


def main(argv):
    parser = base_parser("检查 workflow 粗网（paths:）与细网（emit）是否一致")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()

    result = check(root)
    if result is None:
        return 1
    gaps, empty_rules, n_rules, n_files = result

    # 两处 paths 不一致是独立一类——上面已给出差异清单，不再重复走通用 gap 打印
    if gaps and gaps[0][0] is None:
        return 1

    if gaps:
        print("粗网与细网不一致：下列文件细网会算出来，但该事件的 workflow 级 paths: 盖不住——",
              file=sys.stderr)
        print("这些文件改了就不会起这个 workflow，对应的 job 静默不跑：", file=sys.stderr)
        for ev, name, files in gaps:
            if ev is None:
                # 两处 paths: 不一致——诊断信息已在上方打出，这里不再拼事件名
                print("  " + name, file=sys.stderr)
                continue
            shown = files[:5]
            more = "" if len(files) <= 5 else "（共 " + str(len(files)) + " 个）"
            print("  [" + ev + "] " + name + ": " + ", ".join(shown) + more,
                  file=sys.stderr)
        print("修法：把对应路径补进 kb-checks.yml 的 workflow 级 paths:——"
              "push 与 pull_request 两处都要。", file=sys.stderr)
        return 1

    if empty_rules:
        print("下列 emit 规则匹配不到任何跟踪文件——规则写错了（路径拼错）也会静默失效：",
              file=sys.stderr)
        for name in empty_rules:
            print("  " + name, file=sys.stderr)
        return 1

    print("粗网与细网一致：" + str(n_rules) + " 条 emit 规则在 " + str(n_files) +
          " 个跟踪文件上的匹配结果，均被 push 与 pull_request 两处的 paths: 覆盖")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(lambda: main(sys.argv[1:])))
