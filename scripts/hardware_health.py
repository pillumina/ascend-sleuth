#!/usr/bin/env python3
"""硬件条目健康检查：命中、回报与过期，列出待修、待合并、待退休的条目。

读三样：
  - `knowledge/hardware/` 下的条目（`last_verified`、`verified`、`category`）；
  - `metrics/entry-activity/*.yaml` 的使用计数（由结算写入，`kind: case`）；
  - 当前日期（过期判断）。

输出一张人读表 + `--json`。**只报不判**：合并、改动作还是退休由 groom 的人决定；
「动作无效」是语义判断，机械门会把「命中三次但没人回报」误判成退化。

用法：
  python3 scripts/hardware_health.py
  python3 scripts/hardware_health.py --json
  python3 scripts/hardware_health.py --stale-days 90
"""

import argparse
import json
from datetime import date, datetime
from pathlib import Path

import yaml

from _cli import main_entry
import _domains
from _entry import iter_case_files

STALE_DAYS = 90
DEGRADE_HITS = 3


def _parse_date(value):
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def load_activity(root: Path) -> dict:
    """→ {entry_id: {loaded, resolved, misdiagnosed, last_hit}}；多个部署文件按 id 相加。"""
    totals = {}
    act_dir = root / "metrics" / "entry-activity"
    if not act_dir.is_dir():
        return totals
    for path in sorted(act_dir.glob("*.yaml")):
        if path.name.startswith("_"):
            continue
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError:
            continue
        for cid, row in (doc.get("cases") or {}).items():
            if not isinstance(row, dict):
                continue
            t = row.get("totals") or {}
            slot = totals.setdefault(cid, {"loaded": 0, "resolved": 0,
                                           "misdiagnosed": 0, "last_hit": ""})
            for key in ("loaded", "resolved", "misdiagnosed"):
                try:
                    slot[key] += int(t.get(key) or 0)
                except (TypeError, ValueError):
                    pass
            last = str(row.get("last_hit") or "")
            if last and last > slot["last_hit"]:
                slot["last_hit"] = last
    return totals


def collect(root: Path, stale_days: int) -> list:
    domains = _domains.load_registry(root)
    default = _domains.default_domain(domains)
    prefixes = _domains.root_prefixes(domains)
    activity = load_activity(root)
    today = date.today()
    rows = []
    for path, rel in iter_case_files(root):
        if any(part.startswith("_") for part in Path(rel).parts):
            continue
        name = _domains.domain_of(rel, prefixes)
        if not name or name == default:
            continue
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError:
            continue
        for case in doc.get("cases") or []:
            if not isinstance(case, dict) or not case.get("id"):
                continue
            cid = str(case["id"])
            stats = activity.get(cid) or {}
            verified = case.get("verified") is True
            verified_on = _parse_date(case.get("last_verified"))
            age = (today - verified_on).days if verified_on else None
            flags = []
            if not verified:
                flags.append("待核实")
            if age is None or age > stale_days:
                flags.append("过期待复核")
            if (stats.get("loaded") or 0) >= DEGRADE_HITS and not (stats.get("resolved") or 0):
                flags.append("退化候选")
            rows.append({
                "id": cid,
                "domain": name,
                "layer": case.get("category"),
                "verified": verified,
                "last_verified": str(case.get("last_verified") or ""),
                "age_days": age,
                "loaded": stats.get("loaded") or 0,
                "resolved": stats.get("resolved") or 0,
                "misdiagnosed": stats.get("misdiagnosed") or 0,
                "last_hit": stats.get("last_hit") or "",
                "flags": flags,
            })
    rows.sort(key=lambda r: (not r["flags"], r["domain"], r["layer"] or "", r["id"]))
    return rows


def main():
    ap = argparse.ArgumentParser(description="硬件条目健康检查（只报不判）")
    ap.add_argument("--root", default=None, help="仓库根（默认本脚本上一级）")
    ap.add_argument("--stale-days", type=int, default=STALE_DAYS, help="last_verified 超过多少天算过期待复核")
    ap.add_argument("--json", action="store_true", help="机器可读")
    args = ap.parse_args()
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent.parent
    rows = collect(root, args.stale_days)
    if args.json:
        print(json.dumps({"entries": rows}, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("hardware_health: 没有硬件条目")
        return 0
    print(f"{'条目':34} {'层级':7} {'命中':>4} {'已解决':>5} {'误诊':>4} {'最近命中':9} {'核实于':10} 标志")
    for r in rows:
        print(f"{r['id']:34} {str(r['layer']):7} {r['loaded']:4} {r['resolved']:5} "
              f"{r['misdiagnosed']:4} {r['last_hit'] or '-':9} {r['last_verified'] or '-':10} "
              f"{'、'.join(r['flags']) or '-'}")
    flagged = sum(1 for r in rows if r["flags"])
    print(f"\n{len(rows)} 条；{flagged} 条有待办。处置由 groom 决定：合并、改动作、退休。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
