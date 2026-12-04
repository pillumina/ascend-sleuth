#!/usr/bin/env python3
# issue_filter.py —— 从 issue 拉取缓存中做硬过滤（纯本地，不碰网络/认证）
#
# 设计（docs/guide/issue-ingest-pipeline.md）：
#   - 拉取由 scripts/fetch_issues.py（GitHub 专用，精简字段）或 agent 现成工具
#     （GitCode 等）完成；拉取是无状态动作，结果即缓存
#   - 硬过滤脚本化：已处理编号排除、label 池、评论数门槛、标题规则——
#     可复现、可审计、跨框架/平台复用（换源只换缓存输入）
#   - 启发式排序（label 优先级 / state_reason / 评论数）零 token——价值评估
#     （读 body 判断可否沉淀）仍留给 subagent，本脚本不判断语义
#   - --mark-imported：沉淀完成后把编号追加 processed（幂等，防重复导入）
#
# 用法：
#   python3 scripts/issue_filter.py --cached <缓存.json> \
#     --state ingest-state.json --source "github/vllm-project/vllm-ascend" \
#     [--labels triaged] [--min-comments 3] [--limit 50] [--report <候选.json>]
#   python3 scripts/issue_filter.py --cached <缓存> --state ingest-state.json \
#     --source ... --mark-imported 12345,12346
#   python3 scripts/issue_filter.py --cached <按编号取的缓存> --state ingest-state.json \
#     --source ... --no-cursor      # 手挑编号不写池游标

import argparse
import json
from pathlib import Path

from _fs import atomic_write_text
from _cli import main_entry

# 标题硬排除规则（框架无关的低价值形态）
SKIP_TITLE_PATTERNS = [
    "[feature", "[doc", "[question", "[usage", "[install",
    "how to", "howto", "support request", "help needed",
]

# label 优先级（启发式排序用）：triaged=维护者确认过，最高
LABEL_PRIORITY = {"triaged": 3, "bug": 2}


def is_issue(item: dict) -> bool:
    """排除 pull_request（REST 返回里带 pull_request 字段的是 PR）"""
    return "pull_request" not in item


def title_skippable(title: str) -> bool:
    t = (title or "").lower()
    return any(p in t for p in SKIP_TITLE_PATTERNS)


def has_label(item: dict, labels: list) -> bool:
    item_labels = {l.get("name", l) if isinstance(l, dict) else l for l in item.get("labels", [])}
    return any(l in item_labels for l in labels)


def heuristic_key(it: dict, avoid_labels=()):
    """启发式排序键（零 token）：label 优先级 > state_reason=completed > 评论数 > 非 stale 优先

    末维是**降权而非排除**：stale/wait-feedback 多为机器人自动关单（缺信息未复现），
    但其中也有已定论的好案例——只让它们排在后面（先花预算在更新鲜的候选上），不丢弃。
    """
    labels = {l.get("name", l) if isinstance(l, dict) else l for l in it.get("labels", [])}
    label_score = max((LABEL_PRIORITY.get(l, 0) for l in labels), default=0)
    resolved = 1 if it.get("state_reason") == "completed" else 0
    not_deprioritized = 0 if (avoid_labels and labels & set(avoid_labels)) else 1
    return (label_score, resolved, not_deprioritized, it.get("comments") or 0)


def load_state(path: Path) -> dict:
    return json.load(open(path, encoding="utf-8")) if path.exists() else {"sources": {}}


def save_state(path: Path, state: dict) -> None:
    """原子写状态文件：临时文件 + os.replace。

    为什么：这份记录是 issue 去重的唯一依据。直接 json.dump 到目标文件时，进程在写一半
    中断会留下半截 JSON，下一轮 load_state 直接失败，而且没有第二份记录可恢复。
    """
    atomic_write_text(path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cached", help="拉取缓存 JSON（列表或页列表）")
    ap.add_argument("--state", required=True, help="ingest-state.json 路径")
    ap.add_argument("--source", required=True, help="source 键，如 github/vllm-project/vllm-ascend")
    ap.add_argument("--labels", help="逗号分隔，候选必须含任一 label（如 bug,triaged）")
    ap.add_argument("--min-comments", type=int, default=3, help="最少评论数（有排查过程的信号）")
    ap.add_argument("--limit", type=int, default=50, help="候选数量上限")
    ap.add_argument("--report", help="候选列表写 JSON（管道产物，供评估阶段消费）")
    ap.add_argument("--mark-imported", help="逗号分隔的 issue 编号：沉淀完成后追加 processed（幂等）")
    ap.add_argument("--no-cursor", action="store_true",
                    help="不更新 ingest-state 的 last_fetch 游标：手挑编号（fetch_issues --issues）"
                         "的缓存不代表池的最新/最旧时间，更新会把增量/补拉游标写坏")
    ap.add_argument("--deprioritize-labels", default="stale,wait-feedback",
                    help="逗号分隔：含任一 label 的 issue 排序降到最后（**不排除**）。"
                         "stale/wait-feedback = 机器人按无活动自动关单——多数是「缺信息未复现」，"
                         "但**也有已定论的好案例**（2026-09-10 实测：本批唯一通过评估的 #14121 恰带 stale 标签，"
                         "维护者已确认成因、报告人已同拓扑复测）。故只降权不硬排——"
                         "硬排除会漏掉好案例（原则六：漏判代价更高时用软降级）")
    args = ap.parse_args()

    state_path = Path(args.state)
    state = load_state(state_path)
    src = state.setdefault("sources", {}).setdefault(args.source, {})
    processed = set(src.get("processed", []))

    # 纯标记模式：不读缓存，只追加已导入编号
    if args.mark_imported:
        nums = [int(n) for n in args.mark_imported.split(",") if n.strip()]
        before = len(processed)
        processed.update(nums)
        src["processed"] = sorted(processed)
        save_state(state_path, state)
        print(f"标记 {len(nums)} 条已导入（{before} → {len(processed)}）→ {state_path}")
        return

    if not args.cached:
        ap.error("--cached 或 --mark-imported 至少提供一个")

    raw = json.load(open(args.cached, encoding="utf-8"))
    if raw and isinstance(raw[0], list):
        items = [it for page in raw for it in page]
    else:
        items = raw

    issues = [it for it in items if is_issue(it)]
    print(f"缓存共 {len(issues)} 条 issue（已排除 PR）")

    want_labels = [l.strip() for l in (args.labels or "").split(",") if l.strip()]

    # 硬过滤（保持缓存顺序，候选按启发式排序）
    candidates = []
    excluded = {"processed": [], "no_label": [], "low_comments": [], "title": []}
    avoid_labels = [l.strip() for l in (args.deprioritize_labels or "").split(",") if l.strip()]
    for it in issues:
        n = it["number"]
        if n in processed:
            excluded["processed"].append(n)
            continue
        if want_labels and not has_label(it, want_labels):
            excluded["no_label"].append(n)
            continue
        if (it.get("comments") or 0) < args.min_comments:
            excluded["low_comments"].append(n)
            continue
        if title_skippable(it.get("title", "")):
            excluded["title"].append(n)
            continue
        candidates.append(it)

    candidates.sort(key=lambda it: heuristic_key(it, avoid_labels), reverse=True)
    candidates = candidates[: args.limit]

    print(f"候选 {len(candidates)} 条（上限 {args.limit}，按 label 优先级/已解决/评论数排序）")
    print(
        f"已排除：已处理 {len(excluded['processed'])} / label 不匹配 {len(excluded['no_label'])}"
        f" / 评论少 {len(excluded['low_comments'])} / 标题规则 {len(excluded['title'])}"
    )
    for it in candidates:
        labels = ",".join(l.get("name", l) if isinstance(l, dict) else l for l in it.get("labels", []))
        print(f"  #{it['number']} [{it.get('comments', 0)}评论][{labels}] {it['title'][:60]}")

    if args.report:
        json.dump(candidates, open(args.report, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(f"候选已写 → {args.report}")

    # 更新游标（拉取见过的最新/最旧 closed 时间，供增量参考；不自动改 processed）
    # 手挑编号的缓存要加 --no-cursor：一小组指定 issue 的时间不代表池的边界，写进去会把增量往前挪、
    # 或把补拉游标往前挪（后者会让更早的 issue 永远不再被拉到）。
    closes = sorted(it.get("closed_at") for it in issues if it.get("closed_at"))
    if closes and not args.no_cursor:
        src["last_fetch_latest_closed"] = closes[-1]
        src["last_fetch_oldest_closed"] = closes[0]
        save_state(state_path, state)
        print(f"游标已更新 → {state_path}")
    elif closes:
        print("游标未更新（--no-cursor）")


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
