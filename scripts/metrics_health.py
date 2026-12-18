"""兼容入口：实现位于 metrics.health；保留本文件名供既有脚本与测试引用。"""
from metrics.health import *  # noqa: F401,F403
from metrics.health import (  # noqa: F401
    _Capacity, _Inputs, _compute_audit, _compute_capacity_hits, _compute_field,
    _compute_prev_cells, _line_tok, _load_inputs, _render_capacity_findings,
    _render_freshness_findings, _render_readability_findings, _render_text,
    _select_latest, main,
)
from _cli import main_entry

if __name__ == "__main__":
    raise SystemExit(main_entry(main))
