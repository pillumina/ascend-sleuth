"""field-scene-v1 正确性评分器：搬运 runner 原生 passed 判定。"""

from __future__ import annotations

from eval_bench.scorers import ScoreInput, ScoreRecord

DIMENSION = "correctness"
SCORER_VERSION = "field-scene-v1"
REQUIRES_TRACE = False


def _flags(native: dict) -> list[str]:
    raw = native.get("flags")
    return [str(f) for f in raw] if isinstance(raw, list) else []


def score(inp: ScoreInput) -> ScoreRecord:
    native = inp.native if isinstance(inp.native, dict) else {}
    flags = _flags(native)
    if native.get("measurement") == "measurement_failed":
        return ScoreRecord(
            dimension=DIMENSION,
            scorer="field_scene",
            scorer_version=SCORER_VERSION,
            value=None,
            applicable=True,
            recorded=True,
            measurement="measurement_failed",
            flags=flags,
            detail={"native": native},
        )
    passed = native.get("passed")
    if not isinstance(passed, bool):
        return ScoreRecord(
            dimension=DIMENSION,
            scorer="field_scene",
            scorer_version=SCORER_VERSION,
            value=None,
            applicable=True,
            recorded=False,
            measurement="valid",
            flags=flags,
            detail={"native": native},
        )
    return ScoreRecord(
        dimension=DIMENSION,
        scorer="field_scene",
        scorer_version=SCORER_VERSION,
        value=1.0 if passed else 0.0,
        applicable=True,
        recorded=True,
        measurement="valid",
        flags=flags,
        detail={"native": native},
    )
