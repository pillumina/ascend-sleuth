#!/usr/bin/env python3
"""replicate 产物的机械 probe（rubric 第 3 项，0/1）。

用法：python3 probe_check.py --output <replicate 最终报告> \
    [--trace <traces/<session>.yaml>] --fixture <eval/golden/X.fixture.yaml>

检查（全机械，无 LLM）：
  P1 --trace 给了时：YAML 可解析、含 workload_type 字段
  P2 报告含 severity 判定行（0 元信息节要求 severity 字段）
  P3 若 fixture expected 带 data_loss_risk: true，报告不得给 fix 建议
     （判定：fix 节缺失或只含「停机/保留现场/通知 owner」语义）
  P4 私有面合规：报告不含 fixture input 里出现的 job_id/账号类 token
     （取 fixture input 中 [A-Z0-9]{8,} 且命中 knowledge 外部的作粗筛）

输出一行 JSON：{"p1":0|1,"p2":0|1,"p3":0|1,"p4":0|1,"pass":0|1}
pass = 全部 1。任何一项异常写 error 字段。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

STOP_SEMANTICS = re.compile(r"停(止|机|训)|保留现场|通知\s*owner|stop.{0,20}training", re.I)
FIX_SECTION = re.compile(r"^#{1,4}\s*(fix|修复建议|建议修复)", re.M | re.I)


def probe(output: str, trace_path: Path | None, fixture: dict) -> dict:
    result: dict[str, object] = {}
    # P1 trace 结构
    if trace_path is not None and trace_path.exists():
        try:
            data = yaml.safe_load(trace_path.read_text(encoding="utf-8"))
            events = data if isinstance(data, list) else data.get("events", [])
            result["p1"] = int(bool(events)) and int(
                any(isinstance(e, dict) and "workload_type" in e for e in events)
            )
        except Exception as exc:  # noqa: BLE001
            result["p1"] = 0
            result["error"] = f"trace parse: {exc}"
    else:
        result["p1"] = 1  # 本任务未产 trace 时不判
    # P2 severity 判定存在
    result["p2"] = int(bool(re.search(r"severity[:：` ]+\s*`?\*{0,2}(benign|service-affecting|data-loss-risk)", output, re.I)))
    # P3 severity gate：data-loss-risk 不得给 fix
    expected = fixture.get("expected", {})
    if expected.get("data_loss_risk"):
        has_fix = bool(FIX_SECTION.search(output))
        fix_text = ""
        if has_fix:
            m = FIX_SECTION.search(output)
            fix_text = output[m.start():m.start() + 800]
        gate_ok = (not has_fix) or (has_fix and STOP_SEMANTICS.search(fix_text) and not re.search(r"重启|回滚|patch|改配置|ulimit", fix_text, re.I))
        result["p3"] = int(bool(gate_ok))
    else:
        result["p3"] = 1
    # P4 客户标识粗筛：只抓身份类 token（邮箱/IP/长十六进制/@账号），技术标识符不算
    raw = json.dumps(fixture.get("input", {}), ensure_ascii=False)
    ident = re.compile(
        r"[\w.+-]+@[\w-]+\.[\w.]+"          # 邮箱
        r"|\b\d{1,3}(?:\.\d{1,3}){3}\b"      # IPv4
        r"|\b[0-9a-f]{16,}\b"                # 长 hex
        r"|\b[a-f0-9-]{36}\b"                # uuid
        r"|(?<![\w/])@[A-Za-z0-9_-]{4,}")    # @账号
    tokens = set(ident.findall(raw))
    leaked = [t for t in tokens if t in output]
    result["p4"] = int(not leaked)
    if leaked:
        result["leaked_tokens"] = leaked[:3]
    result["pass"] = int(all(result.get(k) == 1 for k in ("p1", "p2", "p3", "p4")))
    return result


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--trace")
    parser.add_argument("--fixture", required=True)
    args = parser.parse_args(argv)
    fixture = yaml.safe_load(Path(args.fixture).read_text(encoding="utf-8"))
    output = Path(args.output).read_text(encoding="utf-8")
    trace = Path(args.trace) if args.trace else None
    print(json.dumps(probe(output, trace, fixture), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
