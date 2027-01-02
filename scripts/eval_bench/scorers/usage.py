"""efficiency 维度评分器占位（usage-v1）：只记录用量是否可得，不合成单一效率分。

效率用量由运行器按 `runner.collect_usage` 采集并写入运行目录的 usage.json 与逐题记录的
`usage` 字段；`run_task` 把逐题 usage 附进 ScoreInput.native["usage"]。联合表由 `stats` /
`run_task compare` 计算差值与标记。效率不设准入门槛，`value` 始终为 None；拿不到用量时
`recorded=False`，可得时 `recorded=True`。
"""

from __future__ import annotations

from eval_bench.scorers import ScoreInput, ScoreRecord

DIMENSION = "efficiency"
SCORER_VERSION = "usage-v1"
REQUIRES_TRACE = False
_USAGE_FIELDS = (
    "turns",
    "tokens_in_uncached",
    "cache_read",
    "cache_write",
    "tokens_out",
    "tool_calls",
    "bytes_read",
    "elapsed_s",
)


def _recorded_usage(usage: object) -> bool:
    if not isinstance(usage, dict):
        return False
    if usage.get("reason"):
        return False
    applicable = usage.get("applicable")
    for field in _USAGE_FIELDS:
        if isinstance(applicable, dict) and applicable.get(field) is False:
            continue
        if usage.get(field) is not None:
            return True
    return False


def score(inp: ScoreInput) -> ScoreRecord:
    usage = inp.native.get("usage") if isinstance(inp.native, dict) else None
    recorded = _recorded_usage(usage)
    return ScoreRecord(
        dimension=DIMENSION,
        scorer="usage",
        scorer_version=SCORER_VERSION,
        value=None,
        applicable=True,
        recorded=recorded,
        measurement="valid",
        flags=[],
        detail={
            "collected_in": "usage.json",
            "arm": inp.arm,
            "usage_source": usage.get("source") if isinstance(usage, dict) else None,
            "reason": usage.get("reason") if isinstance(usage, dict) else None,
            "note": "efficiency has no composite score; see usage.json and the union table",
        },
    )
