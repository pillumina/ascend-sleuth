"""配对统计基元：精确 McNemar p 值、Wilson 区间、两份逐题布尔结果的配对比较。

只认「题 id → 布尔或 None」。None 表示这题没法判（例如评委全部失败），比较时跳过并计数。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field


def mcnemar_exact_two_sided(b: int, c: int) -> float:
    """精确双侧 McNemar 检验的 p 值：b 是基线失败、候选通过的题数，c 反之。"""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2**n)
    return min(1.0, round(2.0 * tail, 6))


def wilson_ci95(successes: int, total: int) -> list[float] | None:
    """二项比例的 95% Wilson 区间；总数为 0 时返回 None。"""
    if total <= 0:
        return None
    z = 1.959963984540054
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


@dataclass(frozen=True)
class PairedResult:
    """配对比较结果。`skipped` 是任一侧为 None 而跳过的题。"""

    common_n: int
    gained: list[str]
    regressed: list[str]
    both_pass: int
    both_fail: int
    mcnemar_p: float
    skipped: list[str] = field(default_factory=list)


def paired_compare(baseline: Mapping[str, bool | None], candidate: Mapping[str, bool | None]) -> PairedResult:
    """同题比较基线与候选的逐题布尔结果。"""
    common = sorted(set(baseline.keys()) & set(candidate.keys()))
    skipped = [cid for cid in common if baseline[cid] is None or candidate[cid] is None]
    skip_set = set(skipped)
    common = [cid for cid in common if cid not in skip_set]
    gained = [cid for cid in common if candidate[cid] and not baseline[cid]]
    regressed = [cid for cid in common if baseline[cid] and not candidate[cid]]
    return PairedResult(
        common_n=len(common),
        gained=gained,
        regressed=regressed,
        both_pass=sum(1 for cid in common if baseline[cid] and candidate[cid]),
        both_fail=sum(1 for cid in common if not baseline[cid] and not candidate[cid]),
        mcnemar_p=mcnemar_exact_two_sided(len(gained), len(regressed)),
        skipped=skipped,
    )
