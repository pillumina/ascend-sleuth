#!/usr/bin/env python3
"""脱敏扫描：确定性规则扫客户数据面，命中即报类别与位置。

什么时候用它：客户数据面入库前过一遍，把「已脱敏」从人工声明变成机器可判的门。
默认扫六面——``knowledge/`` 的 case、``postmortems/`` 的复盘、``eval/samples/``
的评测样本，加三个历史目录：``eval/issue-replay/`` 的回放日志与拉起命令行、
``eval/golden/`` 的夹具输入、``eval/ask/`` 的提示词样例。这三个目录与前三面
一样整段放「给模型的输入文本」，历史遗留的现场值要归进同一道门，不能因为是
历史目录就留在扫描面外。三种用法：

- **CI 门**：``python3 scripts/sanitize_scan.py``——有命中退出码 1，PR 挡住。
- **本地盘点**：``python3 scripts/sanitize_scan.py --no-fail-on-hit``——照常打印
  命中位置，不改退出码。
- **离线现场包**：``python3 scripts/sanitize_scan.py --paths <现场包目录>``——
  扫别人给的现场材料，不碰本仓。

输出只有「类别 文件:行号」，**不打印命中原值**：报告与工单里贴出去的是位置，
不是客户数据本身。规则在 ``scripts/_sensitive_patterns.py``。

退出码：0 无命中（或 ``--no-fail-on-hit``），1 有命中，2 用法或读取错误。
"""

from __future__ import annotations

import sys
from pathlib import Path

from _cli import base_parser, main_entry
from _sensitive_patterns import SCAN_RULE_VERSION, scan_paths

# 默认扫描面：客户数据面六处。``knowledge/`` 的 case 与索引、``postmortems/``
# 的复盘、``eval/samples/`` 的评测样本，加三个历史目录：``eval/issue-replay/``
# 的回放日志与拉起命令行、``eval/golden/`` 的夹具输入、``eval/ask/`` 的提示词
# 样例——同是给模型的输入文本，里面的现场值归同一道门扫。
DEFAULT_PATHS = ("knowledge", "postmortems", "eval/samples",
                 "eval/issue-replay", "eval/golden", "eval/ask")
DEFAULT_GLOBS = ("**/*.yaml", "**/*.md", "**/*.txt")


def main(argv) -> int:
    parser = base_parser(
        "确定性脱敏扫描：扫客户数据面（knowledge、postmortems、eval/samples、"
        "eval/issue-replay、eval/golden、eval/ask），只报类别与位置",
        json_output=True,
        epilog="退出码：0 无命中，1 有命中，2 用法或读取错误。",
    )
    parser.add_argument(
        "--paths",
        nargs="+",
        default=None,
        metavar="路径",
        help="覆盖默认扫描面：可以是文件或目录（离线现场包目录直接给）",
    )
    parser.add_argument(
        "--fail-on-hit",
        dest="fail_on_hit",
        action="store_true",
        default=True,
        help="有命中就退出码 1（默认开，CI 用这个）",
    )
    parser.add_argument(
        "--no-fail-on-hit",
        dest="fail_on_hit",
        action="store_false",
        help="有命中也退出码 0（本地盘点用这个）",
    )
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    if args.paths:
        paths = [Path(p) if Path(p).is_absolute() else root / p for p in args.paths]
        globs = ("**/*",)
    else:
        paths = [root / p for p in DEFAULT_PATHS]
        globs = DEFAULT_GLOBS

    missing = [p for p in paths if not p.exists()]
    if missing:
        for path in missing:
            print(f"路径不存在：{path}", file=sys.stderr)
        return 2

    result = scan_paths(paths, globs)

    if args.json:
        import json

        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for location in result["locations"]:
            print(f"{location['category']} {location['file']}:{location['line']}")
        count = result["hits"]
        if count:
            print(f"命中 {count} 处（规则版本 {result['rule_version']}）")
        else:
            print(f"无命中（规则版本 {result['rule_version']}）")

    if args.fail_on_hit and result["hits"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(lambda: main(sys.argv[1:])))
