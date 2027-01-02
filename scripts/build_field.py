#!/usr/bin/env python3
# build_field.py —— 重建 metrics/field.yaml（生成物）← metrics/field.d/*.yaml（源）
#
# 读侧只有一个入口：`metrics/field.yaml`。本脚本负责三件事：
#   ① 校验源（字段白名单、比率形状、时间戳、部署标识）；
#   ② 每台部署取最新一份报告（全量累计，后到的覆盖先到的）；
#   ③ 按周把各部署的计数相加，产出一条**累计**口径的趋势。
#
# 用法：
#   python3 scripts/build_field.py            # 重建（写 metrics/field.yaml）
#   python3 scripts/build_field.py --check    # CI：生成物与源是否一致（不一致即红并说明怎么修）
#   python3 scripts/build_field.py --print    # 只打印，不写文件

import argparse
import sys
from pathlib import Path

import yaml

from metrics import field as fr  # noqa: E402
from _cli import main_entry  # noqa: E402
from _stdio import write_text_lf  # noqa: E402
from _yaml import load_file  # noqa: E402  （解析后端单一事实源，快路径见 _yaml.py）


def main():
    ap = argparse.ArgumentParser(description="重建现场读数生成物 metrics/field.yaml")
    ap.add_argument("--check", action="store_true", help="校验生成物与源一致（CI 用）")
    ap.add_argument("--print", dest="print_only", action="store_true", help="只打印，不写文件")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = ap.parse_args()
    root = args.root.resolve()

    sources, source_errors = fr.load_sources(root)
    errors = list(source_errors)
    if errors:
        for err in errors:
            print(f"✗ {err}", file=sys.stderr)
        print("  → 修好上列问题后重跑；生成物没有重建。", file=sys.stderr)
        return 1

    try:
        gates = load_file(Path(root) / "metrics" / "gates.yaml") or {}
    except (OSError, yaml.YAMLError):
        gates = {}
    field_gates = gates.get("field") or {}
    window = int(field_gates.get("review_window_days", 90))
    stale = int(field_gates.get("report_stale_days", 14))
    view, build_errors = fr.build_view(sources, case_meta_map=fr.case_meta(root),
                                       review_window_days=window, stale_days=stale)
    if build_errors:
        for err in build_errors:
            print(f"✗ {err}", file=sys.stderr)
        print("  → 修好源文件后重跑；生成物没有重建。", file=sys.stderr)
        return 1

    text = fr.render_view(view)
    path = Path(root) / fr.GENERATED_REL

    if args.print_only:
        print(text, end="")
        return 0

    if args.check:
        if not path.exists():
            print(f"✗ {fr.GENERATED_REL.as_posix()} 不存在——跑 python3 scripts/build_field.py 重建",
                  file=sys.stderr)
            return 1
        current = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        if current != text:
            print(f"✗ {fr.GENERATED_REL.as_posix()} 与源不一致——"
                  f"跑 python3 scripts/build_field.py 重建（生成物不手改）", file=sys.stderr)
            return 1
        print(f"✓ {fr.GENERATED_REL.as_posix()} 与源一致"
              f"（{len(view['deployments'])} 台部署，{len(view['weeks'])} 周，"
              f"case {len(view.get('entries') or [])} 条 / reference {len(view.get('references') or [])} 条）")
        return 0

    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_lf(path, text, encoding="utf-8")
    print(f"已重建 {fr.GENERATED_REL.as_posix()}：{len(view['deployments'])} 台部署，"
          f"{len(view['weeks'])} 周，case {len(view.get('entries') or [])} 条 / "
          f"reference {len(view.get('references') or [])} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
