#!/usr/bin/env python3
"""硬件检查库的校验与执行：对贴回的证据跑判据，产出 facts。

**不做的事**：不执行命令。诊断不接触客户环境，命令是请工程师贴回来的；本脚本只对文本跑
`facts` 里的正则，输出 `{fact: bool}`。命令执行留给部署机上的工具层。

用法：
  python3 scripts/check_evidence.py --check                 # 校验检查库 + 样本回放（CI 门）
  python3 scripts/check_evidence.py --run hw-chip-sibling-health --input evidence.txt
  python3 scripts/check_evidence.py --run <id>              # 从 stdin 读证据
"""

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

from _cli import main_entry
import _domains

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def checks_file(root: Path, domain: dict) -> Path:
    roots = domain.get("knowledge_roots") or []
    base = Path(str(roots[0])) if roots else Path(f"knowledge/{domain.get('name')}/")
    return root / base / "_meta" / "checks.yaml"


def load_checks(root: Path, domain: dict):
    path = checks_file(root, domain)
    if not path.is_file():
        return [], path
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return (doc.get("checks") or []), path


def evaluate(check: dict, text: str) -> dict:
    facts = {}
    for fact in check.get("facts") or []:
        facts[fact["name"]] = bool(re.search(fact["pattern"], text))
    return facts


def validate(root: Path):
    """→ (problems, {check_id: (domain, check)})。"""
    problems = []
    index = {}
    domains = _domains.load_registry(root)
    default = _domains.default_domain(domains)
    for domain in domains:
        name = str(domain.get("name") or "")
        if not name or name == default:
            continue
        schema = _domains.load_entry_schema(root, domain)
        layers = set((schema.get("category") or {}).get("values") or [])
        checks, path = load_checks(root, domain)
        for i, check in enumerate(checks, 1):
            where = f"{path}: 第 {i} 条检查"
            if not isinstance(check, dict):
                problems.append(f"{where}: 不是映射")
                continue
            cid = str(check.get("id") or "")
            if not cid:
                problems.append(f"{where}: 缺 id")
            elif cid in index:
                problems.append(f"{where}: id {cid!r} 与 {index[cid][0]} 的检查重复")
            else:
                index[cid] = (name, check)
            when = check.get("when") or {}
            if layers and when.get("layer") not in layers:
                problems.append(f"{where}: when.layer {when.get('layer')!r} 不在域声明的层级里 {sorted(layers)}")
            commands = check.get("commands")
            if not isinstance(commands, list) or not commands:
                problems.append(f"{where}: commands 应为非空列表")
            else:
                for j, cmd in enumerate(commands, 1):
                    if not isinstance(cmd, dict) or not cmd.get("cmd"):
                        problems.append(f"{where}: commands 第 {j} 条缺 cmd")
                    elif cmd.get("side_effect") != "none":
                        problems.append(f"{where}: commands 第 {j} 条不是只读（side_effect 必须是 none）")
            facts = check.get("facts")
            names = set()
            if not isinstance(facts, list) or not facts:
                problems.append(f"{where}: facts 应为非空列表")
            else:
                for j, fact in enumerate(facts, 1):
                    if not isinstance(fact, dict) or not fact.get("name") or not fact.get("pattern"):
                        problems.append(f"{where}: facts 第 {j} 条缺 name / pattern")
                        continue
                    if fact["name"] in names:
                        problems.append(f"{where}: facts 名字重复 {fact['name']!r}")
                    names.add(fact["name"])
                    try:
                        re.compile(fact["pattern"])
                    except re.error as exc:
                        problems.append(f"{where}: facts {fact['name']} 的正则编译失败（{exc}）")
            samples = check.get("samples")
            if not isinstance(samples, list) or not samples:
                problems.append(f"{where}: samples 应为非空列表")
            else:
                for j, sample in enumerate(samples, 1):
                    if not isinstance(sample, dict) or not sample.get("input"):
                        problems.append(f"{where}: samples 第 {j} 条缺 input")
                        continue
                    expected = sample.get("expected")
                    if not isinstance(expected, dict):
                        problems.append(f"{where}: samples 第 {j} 条缺 expected")
                        continue
                    if set(expected) != names:
                        problems.append(
                            f"{where}: samples 第 {j} 条的 expected 键 {sorted(expected)} 与 facts {sorted(names)} 不一致"
                        )
                        continue
                    got = evaluate(check, sample["input"])
                    if got != {k: bool(v) for k, v in expected.items()}:
                        problems.append(
                            f"{where}: samples 第 {j} 条回放不一致（got {got}，expected {expected}）"
                        )
            if not check.get("source"):
                problems.append(f"{where}: source 必填")
            if not DATE_RE.match(str(check.get("last_verified") or "")):
                problems.append(f"{where}: last_verified 应为 YYYY-MM-DD")
    return problems, index


def main():
    ap = argparse.ArgumentParser(description="硬件检查库：校验与判据执行")
    ap.add_argument("--root", default=None, help="仓库根（默认本脚本上一级）")
    ap.add_argument("--check", action="store_true", help="校验检查库并回放样本（CI）")
    ap.add_argument("--run", default="", help="执行一条检查")
    ap.add_argument("--input", default="", help="证据文件；省略从 stdin 读")
    args = ap.parse_args()
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent.parent

    if args.run:
        problems, index = validate(root)
        if problems:
            for p in problems:
                print(f"  ✗ {p}", file=sys.stderr)
            return 1
        if args.run not in index:
            print(f"没有这条检查：{args.run}", file=sys.stderr)
            return 2
        text = Path(args.input).read_text(encoding="utf-8") if args.input else sys.stdin.read()
        facts = evaluate(index[args.run][1], text)
        print(json.dumps({"check_id": args.run, "facts": facts}, ensure_ascii=False))
        return 0

    problems, index = validate(root)
    for p in problems:
        print(f"  ✗ {p}")
    if problems:
        print(f"check_evidence: {len(problems)} 个问题")
        return 1
    print(f"check_evidence: 通过（{len(index)} 条检查，样本回放一致）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
