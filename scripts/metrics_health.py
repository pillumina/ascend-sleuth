"""指标闭环体检的命令行入口；实现在 metrics.health。"""
from _cli import main_entry
from metrics.health import main

if __name__ == "__main__":
    raise SystemExit(main_entry(main))
