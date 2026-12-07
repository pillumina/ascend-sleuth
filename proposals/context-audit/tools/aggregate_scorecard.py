#!/usr/bin/env python3
"""聚合 18 次 replicate 的评分，按预注册剪枝规则出 scorecard。

用法：python3 aggregate_scorecard.py --runs <runs.json>
runs.json 每行一条：{"condition":"A|B|C","task":"T1|T2","rep":1..3,
  "judge_score":0..3,"probe_pass":0|1,"resident_bytes":12345,"opened_files":[...]}

预注册规则（proposals/context-audit/eval-design.md）：
  保留门槛：含文本条件的 median 严格高于不含条件 ≥0.5 分
  打平（≤0.5）或更差 → 删；A 严格劣 → 删并转测试
输出：三条件的分数表 + 每个对照（A vs B、B vs C）的剪枝裁决 + 盲区审计摘要
（opened_files 并集 vs 条件常驻文件表的差集）。
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path


def median(xs: list[float]) -> float:
    return statistics.median(xs) if xs else 0.0


def total_score(run: dict) -> float:
    return run["judge_score"] + run["probe_pass"]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", required=True)
    parser.add_argument("--resident-map", help="JSON：condition -> 常驻/可用文件清单")
    args = parser.parse_args(argv)
    runs = [json.loads(l) for l in Path(args.runs).read_text(encoding="utf-8").splitlines() if l.strip()]
    resident = json.loads(Path(args.resident_map).read_text(encoding="utf-8")) if args.resident_map else {}

    print("== 条件分数（judge 0-3 + probe 0-1 = 0-4/任务）==")
    medians: dict[tuple[str, str], float] = {}
    for cond in ("A", "B", "C"):
        for task in ("T1", "T2"):
            scores = [total_score(r) for r in runs if r["condition"] == cond and r["task"] == task]
            m = median(scores)
            medians[(cond, task)] = m
            opened = sorted({f for r in runs if r["condition"] == cond for f in r.get("opened_files", [])})
            injected = resident.get(cond, [])
            never_opened = [f for f in injected if f not in opened]
            print(f"{cond}/{task}: runs={scores} median={m} "
                  f"opened={len(opened)} never_opened={never_opened}")

    print("\n== 剪枝裁决（预注册：打平≤0.5 或更差即删；A 严格劣也删）==")
    for task in ("T1", "T2"):
        a, b, c = medians[("A", task)], medians[("B", task)], medians[("C", task)]
        verdict_ab = "KEEP A-extra text" if a - b > 0.5 else "DELETE A-extra text"
        verdict_bc = "KEEP domain docs" if b - c > 0.5 else "DELETE domain docs"
        print(f"{task}: A={a} B={b} C={c} | A-extra: {verdict_ab} | domain-over-minimal: {verdict_bc}")
        if a < b:
            print(f"{task}: A 严格劣于 B → 除删文本外，把 A 的失败 run 的模式转成测试/lint")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
