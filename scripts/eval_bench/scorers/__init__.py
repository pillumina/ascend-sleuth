"""评分器注册表：目录即注册表，一个维度一个模块。

模块必须导出四个顶层名字：
- `DIMENSION`：维度名，与任务声明里的 `dimension` 一致；
- `SCORER_VERSION`：评分器版本，与任务声明里的 `version` 一致；
- `REQUIRES_TRACE`：是否依赖过程记录（bool）；
- `score(inp: ScoreInput) -> ScoreRecord`：评分入口。

目录里的非下划线 `.py` 文件就是已注册的评分器。发现、调用、声明核对与跑前预检都在这里，
运行器只通过本模块访问评分器，不要直接 import 具体维度模块。
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

SCORER_DIR = Path(__file__).resolve().parent
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_TESTS_ROOT = REPO_ROOT / "tests" / "bench"
REQUIRED_CONSTANTS = ("DIMENSION", "SCORER_VERSION", "REQUIRES_TRACE")


class ScorerError(ValueError):
    """评分器缺失、导入失败、接口不完整或声明与模块不一致。"""


@dataclass(frozen=True)
class ScoreInput:
    case_id: str
    answer: str
    trace_path: Path | None
    truth: dict
    sandbox_root: Path | None
    arm: str
    run_meta: dict
    native: dict = field(default_factory=dict)  # 包内原生逐题结果（正确性判定/分数/理由）
    backend_kind: str = "unknown"  # openai-api | cmd | mock | unknown


@dataclass(frozen=True)
class ScoreRecord:
    dimension: str
    scorer: str
    scorer_version: str
    value: float | dict | None
    applicable: bool  # False 表示该组别结构性不适用（如 bare 没有过程记录）
    recorded: bool  # False 表示所需输入缺失，记未记录
    measurement: str  # valid | measurement_failed
    flags: list[str]  # 结果标记
    detail: dict


def trace_requirement(arm: str | None, env_arm: dict[str, Any] | None = None) -> str:
    """按任务声明的该组环境读 trace 要求（bare 为 not_applicable）。"""
    from eval_bench import runner

    return runner.trace_requirement(env_arm, arm)


def trace_applicable(inp: ScoreInput) -> bool:
    """trace 相关维度对该组别是否适用；bare 返回 False（不记 0 也不记未记录）。"""
    env_arm = inp.run_meta.get("env_arm") if isinstance(inp.run_meta, dict) else None
    return trace_requirement(inp.arm, env_arm if isinstance(env_arm, dict) else None) != "not_applicable"


def merge_score_record(
    initial_measurement: str,
    initial_flags: list[str],
    record: ScoreRecord,
) -> tuple[str, list[str]]:
    """把评分器的 ScoreRecord 合并进运行器初值；measurement_failed 不能被改回 valid。"""
    from eval_bench import runner

    return runner.merge_measurement(initial_measurement, initial_flags, record.measurement, record.flags)


def discover_scorers() -> dict[str, ModuleType]:
    """扫描 `scorers/` 目录并导入每个评分器模块，返回 `{name: module}`。"""
    found: dict[str, ModuleType] = {}
    for path in sorted(SCORER_DIR.glob("*.py")):
        if path.name.startswith("_"):
            continue
        name = path.stem
        try:
            found[name] = importlib.import_module(f"{__name__}.{name}")
        except Exception as exc:  # noqa: BLE001 - 预检要把导入失败原样报给人
            raise ScorerError(f"scorer {name}: import failed: {type(exc).__name__}: {exc}") from exc
    return found


# 便于调用方使用的短别名。
discover = discover_scorers


def _validate_module(name: str, module: ModuleType) -> None:
    for attr in REQUIRED_CONSTANTS:
        if not hasattr(module, attr):
            raise ScorerError(f"scorer {name}: missing module constant {attr}")
    if not isinstance(module.DIMENSION, str) or not module.DIMENSION:
        raise ScorerError(f"scorer {name}: DIMENSION must be a non-empty string")
    if not isinstance(module.SCORER_VERSION, str) or not module.SCORER_VERSION:
        raise ScorerError(f"scorer {name}: SCORER_VERSION must be a non-empty string")
    if not isinstance(module.REQUIRES_TRACE, bool):
        raise ScorerError(f"scorer {name}: REQUIRES_TRACE must be bool")
    score_fn = getattr(module, "score", None)
    if not callable(score_fn):
        raise ScorerError(f"scorer {name}: missing callable score(inp)")


def load_scorer(name: str) -> ModuleType:
    """按名字取一个评分器模块并校验最小接口；找不到或接口不完整抛 ScorerError。"""
    if not isinstance(name, str) or not name or name.startswith("_") or "/" in name or "\\" in name:
        raise ScorerError(f"invalid scorer name: {name!r}")
    try:
        module = importlib.import_module(f"{__name__}.{name}")
    except ModuleNotFoundError as exc:
        raise ScorerError(f"scorer {name}: not found in scorers registry") from exc
    except Exception as exc:  # noqa: BLE001
        raise ScorerError(f"scorer {name}: import failed: {type(exc).__name__}: {exc}") from exc
    _validate_module(name, module)
    return module


load = load_scorer


def check_declaration(decl: dict[str, Any]) -> ModuleType:
    """核对任务声明里的一行评分器与模块常量；不一致抛 ScorerError。"""
    if not isinstance(decl, dict):
        raise ScorerError(f"scorer declaration must be an object, got {type(decl).__name__}")
    name = decl.get("name")
    dimension = decl.get("dimension")
    version = decl.get("version")
    if not isinstance(name, str) or not name:
        raise ScorerError("scorer declaration missing non-empty name")
    if not isinstance(dimension, str) or not dimension:
        raise ScorerError(f"scorer {name}: declaration missing non-empty dimension")
    if not isinstance(version, str) or not version:
        raise ScorerError(f"scorer {name}: declaration missing non-empty version")
    module = load_scorer(name)
    if module.DIMENSION != dimension:
        raise ScorerError(
            f"scorer {name}: dimension mismatch (declared={dimension!r}, module DIMENSION={module.DIMENSION!r})"
        )
    if module.SCORER_VERSION != version:
        raise ScorerError(
            f"scorer {name}: version mismatch (declared={version!r}, module SCORER_VERSION={module.SCORER_VERSION!r})"
        )
    return module


def call_scorer(name: str, inp: ScoreInput) -> ScoreRecord:
    """调用一个评分器并检查返回值形状。"""
    module = load_scorer(name)
    record = module.score(inp)
    if not isinstance(record, ScoreRecord):
        raise ScorerError(
            f"scorer {name}: score() must return ScoreRecord, got {type(record).__name__}"
        )
    if record.scorer != name:
        raise ScorerError(f"scorer {name}: ScoreRecord.scorer={record.scorer!r} does not match module name")
    if record.scorer_version != module.SCORER_VERSION:
        raise ScorerError(
            f"scorer {name}: ScoreRecord.scorer_version={record.scorer_version!r} "
            f"does not match module SCORER_VERSION={module.SCORER_VERSION!r}"
        )
    return record


score = call_scorer


def record_to_dict(record: ScoreRecord) -> dict[str, Any]:
    """把 ScoreRecord 转成可落盘 JSON 的普通对象。"""
    return {
        "dimension": record.dimension,
        "scorer": record.scorer,
        "scorer_version": record.scorer_version,
        "value": record.value,
        "applicable": record.applicable,
        "recorded": record.recorded,
        "measurement": record.measurement,
        "flags": list(record.flags),
        "detail": record.detail,
    }


def preflight_scorers(scorers: list[dict[str, Any]], *, tests_root: Path | None = None) -> list[str]:
    """跑前预检：声明与模块一致、模块可导入、对应测试文件存在。返回错误列表。"""
    root = Path(tests_root) if tests_root is not None else DEFAULT_TESTS_ROOT
    errors: list[str] = []
    if not isinstance(scorers, list) or not scorers:
        return ["tasks scorers must be a non-empty list"]
    for decl in scorers:
        name = decl.get("name") if isinstance(decl, dict) else None
        try:
            check_declaration(decl)
        except ScorerError as exc:
            errors.append(str(exc))
        if isinstance(name, str) and name:
            test_path = root / f"test_scorer_{name}.py"
            if not test_path.is_file():
                errors.append(f"scorer {name}: missing test file {test_path}")
    return errors
