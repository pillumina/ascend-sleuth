"""inference-v1 正确性评分器：只搬运 runner 已算出的原生判定，不改分母与判定（P1 包装）。"""

from __future__ import annotations

from eval_bench.scorers import ScoreInput, ScoreRecord

DIMENSION = "correctness"
SCORER_VERSION = "inference-score-v2"
REQUIRES_TRACE = False


def _native_outcome(inp: ScoreInput) -> dict:
    native = inp.native if isinstance(inp.native, dict) else {}
    outcome = native.get("outcome")
    if "resolved" not in native and isinstance(outcome, dict):
        return outcome
    return native


def _flags(native: dict) -> list[str]:
    raw = native.get("flags")
    return [str(f) for f in raw] if isinstance(raw, list) else []


def score(inp: ScoreInput) -> ScoreRecord:
    native = _native_outcome(inp)
    flags = _flags(native)
    failed = bool(native.get("judge_error") or native.get("measurement") == "measurement_failed")
    if failed:
        return ScoreRecord(
            dimension=DIMENSION,
            scorer="inference_resolve",
            scorer_version=SCORER_VERSION,
            value=None,
            applicable=True,
            recorded=True,
            measurement="measurement_failed",
            flags=flags,
            detail={"native": native},
        )
    if "resolved" not in native or native.get("resolved") is None:
        return ScoreRecord(
            dimension=DIMENSION,
            scorer="inference_resolve",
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
        scorer="inference_resolve",
        scorer_version=SCORER_VERSION,
        value=1.0 if bool(native.get("resolved")) else 0.0,
        applicable=True,
        recorded=True,
        measurement="valid",
        flags=flags,
        detail={"native": native},
    )
