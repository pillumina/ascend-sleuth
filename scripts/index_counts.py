#!/usr/bin/env python3
# index_counts.py —— 现算知识库的结构数字（case 总数 / 逐格容量）
#
# 为什么数字不写进生成物（2026-09-22）：
#   原先 `knowledge/_index.yaml` 的头注里写着 "case 总数：168" 和逐格的 "容量(...)=93/30"。
#   那几行是**共享热点**——三人各改一个框架并发提交时，相邻格子的两行各改一行，git 判成同一段
#   冲突；就算不撞，两人各加一条 case 也会把同一行写成同一个数（而后来的真实值是 +2）。
#   数字一进 git，非撞即漂。所以数字改成**按需现算**：谁要看，谁跑本脚本。
#   生成物里的"数字"只剩条目本身，于是可以用 merge=union 自动合并（见 .gitattributes）。
#
# 用法：
#   python3 scripts/index_counts.py            # 人读表格
#   python3 scripts/index_counts.py --json     # 机器读（面板 / 体检 / 快照脚本）
#
# 范围：**只报计数**（每格多少条）。容量政策（阶段一实读 token 的软/硬线）在 metrics/gates.yaml，
# 由 scripts/metrics_health.py 判越界并给动作；读入成本现算走 scripts/index_read_cost.py。

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_index as BI  # noqa: E402
from _cli import main_entry


def counts(root: Path) -> dict:
    """→ {"total": n, "cells": [{namespace, category, count}]}

    **只报计数，不报阈值**：容量政策（读入成本的软/硬线）住在 `metrics/gates.yaml`，
    越界判定与动作由 `scripts/metrics_health.py` 统一给。此处曾带 soft_cap/hard_cap 两个常数，
    而它们与实测成本差了 3.6 倍——同一个量出现两处定义，就会有一处先腐烂。
    """
    ns = BI.collect(root)
    cells = []
    for ns_name in sorted(ns):
        for cat in sorted(ns[ns_name]):
            n = len(ns[ns_name][cat])
            cells.append({
                "namespace": ns_name,
                "category": cat,
                "count": n,
            })
    return {"total": sum(c["count"] for c in cells), "cells": cells}


def title_lengths(root: Path) -> dict:
    """读侧视图 title 的长度分布 → {total, over_100, without_period, max, median}。

    **为什么统计 title 长度**：诊断对话输出要给命中 case 配中文标题（见
    `skills/diagnose/references/steps/6-deliver.md`），而标题截断按什么断，取决于
    标题实际有多长、有没有句号可断——这两个数会随库变，所以现算，不写进文档。
    """
    ns = BI.collect(root)
    titles = []
    for ns_name in sorted(ns):
        for cat in sorted(ns[ns_name]):
            for c in ns[ns_name][cat]:
                t = c.get("title") if isinstance(c, dict) else None
                if t:
                    titles.append(t)
    lengths = sorted(len(t) for t in titles)
    if not lengths:
        return {"total": 0, "over_100": 0, "without_period": 0, "max": 0, "median": 0}
    return {
        "total": len(titles),
        "over_100": sum(1 for n in lengths if n > 100),
        "without_period": sum(1 for t in titles if "。" not in t),
        "max": lengths[-1],
        "median": lengths[len(lengths) // 2],
    }


def capacity_by_ns(data: dict) -> dict:
    """面板/体检脚本用的形状：{ns: {cat: {count}}}（一个格子一条）。

    形状保持"每格一个字典"，是为了让消费侧（面板趋势、体检）不必跟着阈值一起改——
    阈值后来搬去了 gates.yaml，这里就只剩计数本身。
    """
    out = {}
    for c in data["cells"]:
        out.setdefault(c["namespace"], {})[c["category"]] = {"count": c["count"]}
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="现算知识库结构数字（条数 / 逐格容量）")
    ap.add_argument("--json", action="store_true", help="机器读（含逐格 soft/hard 越界标志）")
    ap.add_argument("--titles", action="store_true",
                    help="只报 title 长度分布（诊断对话输出配中文标题时用）")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = ap.parse_args()
    data = counts(args.root.resolve())
    if args.titles:
        t = title_lengths(args.root.resolve())
        print(f"title 总数：{t['total']}")
        print(f"  超过 100 字：{t['over_100']}")
        print(f"  整条不含句号：{t['without_period']}")
        print(f"  最长：{t['max']} 字，中位：{t['median']} 字")
        return 0
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False))
        return 0
    print(f"case 总数：{data['total']}")
    for c in data["cells"]:
        print(f"  {c['namespace']:<26} {c['category']:<12} {c['count']}")
    print("（这里只报条数；容量线按**读入成本**判，现算：python3 scripts/index_read_cost.py）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
