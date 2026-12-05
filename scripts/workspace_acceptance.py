# -*- coding: utf-8 -*-
"""准备显式功能材料；实际实验由工作台生成包，再通过 run CLI 执行。"""
import argparse
import json
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from evolve.workspace import Workspace
from evolve.samples import SampleStore


def prepare(base):
    ws = Workspace(ROOT, base)
    store = ws.sample_store()
    rows = []
    for group in ("SEARCH", "REVIEW"):
        for threshold in (3, 7):
            sid = f"FUNCTIONAL-{group}-{threshold}"
            if not store.path_for(sid).exists():
                store.new(id=sid, object_type="diagnosis", purpose="evaluation",
                          source="functional-count-v1/" + sid,
                          input={"title": "功能夹具 " + sid,
                                 "phenomenon": "检查候选中明确的功能标记数量；不评估诊断质量",
                                 "functional": {"schema": "rsi-functional-count-v1", "requiredGeneration": threshold}},
                          expected={"resolution": f"候选至少含 {threshold} 个功能标记", "confidence": "deterministic-fixture"},
                          notes="只用于功能验收；不是人工确认的业务 Ground Truth，不得并入正式评估集")
            rows.append({"id": sid, "path": str(store.path_for(sid)), "role": "搜索" if group == "SEARCH" else "独立复评"})
    return {"functional": True, "base": str(ws.base), "samples": rows,
            "next": "浏览器新建GEPA草稿，选真实Seed和材料，设A/B population4/8，再按包页CLI命令执行。"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.base), ensure_ascii=False, indent=2))
