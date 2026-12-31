"""expert-qa-v1 正确性评分器：搬运 runner 原生评分结果（grade）。"""

from __future__ import annotations

from eval_bench.scorers import ScoreInput, ScoreRecord

DIMENSION = "correctness"
SCORER_VERSION = "qa-rubric-v1"
REQUIRES_TRACE = False


def _native_grade(inp: ScoreInput) -> dict:
    native = inp.native if isinstance(inp.native, dict) else {}
    grade = native.get("grade")
    if "score" not in native and isinstance(grade, dict):
        return grade
    return native


def _flags(native: dict) -> list[str]:
    raw = native.get("flags")
    return [str(f) for f in raw] if isinstance(raw, list) else []


def score(inp: ScoreInput) -> ScoreRecord:
    native = _native_grade(inp)
    flags = _flags(native)
    if native.get("error") or native.get("measurement") == "measurement_failed":
        return ScoreRecord(
            dimension=DIMENSION,
            scorer="qa_rubric",
            scorer_version=SCORER_VERSION,
            value=None,
            applicable=True,
            recorded=True,
            measurement="measurement_failed",
            flags=flags,
            detail={"native": native},
        )
    raw_score = native.get("score")
    if isinstance(raw_score, bool) or not isinstance(raw_score, (int, float)):
        return ScoreRecord(
            dimension=DIMENSION,
            scorer="qa_rubric",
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
        scorer="qa_rubric",
        scorer_version=SCORER_VERSION,
        value=float(raw_score),
        applicable=True,
        recorded=True,
        measurement="valid",
        flags=flags,
        detail={"native": native},
    )
