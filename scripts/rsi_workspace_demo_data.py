#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""为工作台演示创建 4 条运行时验证样本（不写仓库、不属于知识库）。

ReAPO 的样本角色固定为 train，且实验层拒绝 test/regression 样本进入优化，所以
干净检出里没有可直接用于 ReAPO 演示的样本。本脚本在 ``.s2-replay/evolve/samples/``
下创建 4 条合成样本：两条训练、两条独立评估。它们只用于跑通材料检查与执行包，
不是生产案例，也不参与知识库判定。

用法：
  python scripts/rsi_workspace_demo_data.py
  python scripts/rsi_workspace_demo_data.py --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli import main_entry  # noqa: E402
from exec_log_path import resolve_checkout_dir  # noqa: E402
from evolve.samples import SampleStore  # noqa: E402

ROWS = [
    ("VAL-RSI-01", "验证样本 1：KV cache 命中率下降",
     "推理服务 KV cache 命中率从 90% 降到 40%，TPOT 上升，无算子报错。",
     "前缀缓存被关闭；重新启用并固定 block size 后命中率恢复。",
     "local/validation/rsi-01", "train"),
    ("VAL-RSI-02", "验证样本 2：多机训练 allreduce 超时",
     "8 机训练在第 120 步 allreduce 超时，单机挂起，其他 rank 等待。",
     "其中一台机器的 HCCL 网卡链路降速；更换链路后训练恢复。",
     "local/validation/rsi-02", "train"),
    ("VAL-RSI-03", "验证样本 3：量化后精度掉点",
     "W8A8 量化后评测集准确率下降 4 个百分点，loss 正常收敛。",
     "部分层对量化敏感；对这些层保留 FP16 后精度恢复。",
     "local/validation/rsi-03", "eval"),
    ("VAL-RSI-04", "验证样本 4：PD 分离下首 token 延迟抖动",
     "PD 分离部署，P 节点首 token 延迟 P99 从 300ms 抖到 2s。",
     "P 节点与 D 节点共享网卡队列；隔离队列后延迟稳定。",
     "local/validation/rsi-04", "eval"),
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="检出根（默认当前目录）")
    parser.add_argument("--base", default=None, help="运行时目录（默认锚主检出）")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if args.base:
        base = Path(args.base).resolve()
    else:
        path, _where, _rel = resolve_checkout_dir("evolve", root)
        base = path or root / ".s2-replay" / "evolve"
    store = SampleStore(base=base)

    created, existing = [], []
    for sample_id, title, phenomenon, resolution, source, role in ROWS:
        if store.load(sample_id) is not None:
            existing.append(sample_id)
            continue
        store.new(
            id=sample_id, object_type="diagnosis", source=source, origin="field",
            purpose="evaluation",
            input={"title": title, "phenomenon": phenomenon},
            expected={"resolution": resolution, "confidence": "agent-reviewed"},
            expected_kind="resolution",
            notes=("接入验证用样本：合成数据，不是生产案例，不参与知识库判定。"
                   f"建议角色：{role}。"),
        )
        created.append(sample_id)

    payload = {"store": str(base), "created": created, "existing": existing,
               "train": ["VAL-RSI-01", "VAL-RSI-02"],
               "eval": ["VAL-RSI-03", "VAL-RSI-04"],
               "notes": ["只写运行时目录，不进 git。",
                         "ReAPO 演示：train 取前两条，eval 取后两条。",
                         "AlphaEvolve 演示不需要样本库样本，样本由场景提供。"]}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"store: {base}")
        for sample_id in created:
            print(f"created {sample_id}")
        for sample_id in existing:
            print(f"exists  {sample_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
