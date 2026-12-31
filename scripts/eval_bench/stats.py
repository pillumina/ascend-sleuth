"""配对统计基元：精确 McNemar p 值、Wilson 区间、两份逐题布尔结果的配对比较。

只认「题 id → 布尔或 None」。None 表示这题没法判（例如评委全部失败），比较时跳过并计数。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TypedDict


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

# 对照键：缺失一律记 unknown；结构性不适用（judge_models: []、seed: null 等）不是 unknown。
# 环境声明只比结构与值域（bare 的 budget:null 合法），不要求各臂的值相同；逐条记录的 arm/env
# 由 validate_record_envs 对照任务声明核对。arm 相同拒绝，沙箱不同不拒绝但原样写入 sandbox_pair。
# 采样参数只在两侧后端类型相同且非 mock 时要求相等；跨后端不拒，并排写进 sampling_pair。
UNKNOWN = "unknown"
RunMeta = Mapping[str, object]
ENV_FIELD_KEYS = ("kb_mode", "repos", "trace", "budget")
ENV_KB_MODES = ("none", "current-stripped", "asof-git")
ENV_REPOS_MODES = ("none", "required")
ENV_TRACE_MODES = ("not_applicable", "optional", "required")
BACKEND_KINDS = ("openai-api", "cmd", "mock")
ARMS = ("bare", "kb-only", "full")


class CompareCheck(TypedDict):
    ok: bool
    differing_keys: list[str]
    sandbox_pair: tuple[str | None, str | None]
    same_backend: bool
    cross_backend: bool
    sampling_pair: tuple[dict[str, object], dict[str, object]]


class RecordEnvCheck(TypedDict):
    enabled: bool
    ok: bool
    checked: int
    total: int
    mismatches: list[dict[str, str]]


def _meta_raw(meta: RunMeta, key: str) -> object:
    if not isinstance(meta, Mapping) or key not in meta:
        return UNKNOWN
    value = meta[key]
    if isinstance(value, str) and value == UNKNOWN:
        return UNKNOWN
    return value


def _is_unknown(value: object) -> bool:
    return isinstance(value, str) and value == UNKNOWN


def _norm_dataset(value: object) -> object:
    if not isinstance(value, str) or not value.strip() or value == UNKNOWN:
        return UNKNOWN
    return value


def _norm_case_ids(value: object) -> object:
    if not isinstance(value, str) or not value.strip() or value == UNKNOWN:
        return UNKNOWN
    return value


def _valid_budget(value: object) -> bool:
    if value is None:  # budget: null 是合法取值，bare 常用
        return True
    if not isinstance(value, Mapping) or not value:
        return False
    if set(value) - {"turns", "wall_s"}:
        return False
    for raw in value.values():
        if raw is None:
            continue
        if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
            return False
    return True


def _env_structure_valid(value: object) -> bool:
    """环境声明的结构：字段名都在 schema 内且各值在枚举/取值域内（null budget 合法）。"""
    if not isinstance(value, Mapping) or not value:
        return False
    if set(value) - set(ENV_FIELD_KEYS):
        return False
    if "kb_mode" in value and value.get("kb_mode") not in ENV_KB_MODES:
        return False
    if "repos" in value and value.get("repos") not in ENV_REPOS_MODES:
        return False
    if "trace" in value and value.get("trace") not in ENV_TRACE_MODES:
        return False
    return not ("budget" in value and not _valid_budget(value.get("budget")))


def _env_structure_match(base_env: object, cand_env: object) -> bool:
    if not _env_structure_valid(base_env) or not _env_structure_valid(cand_env):
        return False
    assert isinstance(base_env, Mapping) and isinstance(cand_env, Mapping)
    return set(base_env) == set(cand_env)


env_structure_valid = _env_structure_valid


def _env_matches_task_decl(arm: object, env_raw: object, task_decl: Mapping[str, object] | None) -> bool:
    if task_decl is None:
        return True
    if not isinstance(arm, str) or not isinstance(env_raw, Mapping):
        return False
    env_map = task_decl.get("env")
    if not isinstance(env_map, Mapping):
        return False
    expected = env_map.get(arm)
    if not isinstance(expected, Mapping):
        return False
    return dict(env_raw) == dict(expected)


def _norm_scorers(value: object) -> object:
    if not isinstance(value, list) or not value:
        return UNKNOWN
    normalized: list[tuple[str, str]] = []
    for item in value:
        if not isinstance(item, Mapping):
            return UNKNOWN
        name = item.get("name")
        version = item.get("version")
        if not isinstance(name, str) or not name or not isinstance(version, str) or not version:
            return UNKNOWN
        normalized.append((name, version))
    return tuple(sorted(normalized))


def _norm_model(value: object) -> object:
    if not isinstance(value, str) or not value.strip() or value == UNKNOWN:
        return UNKNOWN
    return value


def _norm_backend(value: object) -> object:
    if not isinstance(value, str) or value not in BACKEND_KINDS:
        return UNKNOWN
    return value


def _norm_temperature(value: object) -> object:
    if value is None:  # 显式 null = 未发送，结构性不适用
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return UNKNOWN
    return value


def _norm_seed(value: object) -> object:
    if value is None:  # 显式 null = 未发送，结构性不适用
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        return UNKNOWN
    return value


def _norm_judge_models(value: object) -> object:
    if not isinstance(value, list):
        return UNKNOWN
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            return UNKNOWN
        out.append(item)
    return tuple(sorted(out))  # 空列表 = 没有评委，结构性不适用


def _norm_digest(value: object) -> object:
    if not isinstance(value, str) or not value.strip() or value == UNKNOWN:
        return UNKNOWN
    return value


def _norm_arm(value: object) -> object:
    if not isinstance(value, str) or value not in ARMS:
        return UNKNOWN
    return value


def _norm_task_fingerprint(value: object) -> object:
    if not isinstance(value, str) or not value.strip() or value == UNKNOWN:
        return UNKNOWN
    return value


_TASK_FP_ALIASES = (
    "task_fingerprint",
    "task_definition_fingerprint",
    "task_decl_sha256",
    "task_definition_sha256",
)


def _task_fp_from_meta(meta: RunMeta) -> object:
    if not isinstance(meta, Mapping):
        return UNKNOWN
    for key in _TASK_FP_ALIASES:
        if key in meta:
            return _norm_task_fingerprint(_meta_raw(meta, key))
    return UNKNOWN


def _add_differing(differing: list[str], key: str) -> None:
    if key not in differing:
        differing.append(key)


def _sampling_entry(backend: object, temperature: object, seed: object) -> dict[str, object]:
    return {
        "contestant_backend": UNKNOWN if _is_unknown(backend) else backend,
        "temperature": UNKNOWN if _is_unknown(temperature) else temperature,
        "seed": UNKNOWN if _is_unknown(seed) else seed,
    }


def compare_runs(baseline: RunMeta, candidate: RunMeta, *, task_decl: dict | None = None) -> CompareCheck:
    """核对两份运行记录的对照键；任一键不同或为 unknown 则 ok=False。"""
    differing: list[str] = []
    fields = (
        ("dataset", _norm_dataset),
        ("case_ids_sha256", _norm_case_ids),
        ("scorers", _norm_scorers),
        ("model_id", _norm_model),
        ("judge_models", _norm_judge_models),
        ("sleuth_commit", _norm_digest),
        ("kb_digest", _norm_digest),
    )
    for key, normalizer in fields:
        base_value = normalizer(_meta_raw(baseline, key))
        cand_value = normalizer(_meta_raw(candidate, key))
        if _is_unknown(base_value) or _is_unknown(cand_value) or base_value != cand_value:
            _add_differing(differing, key)

    base_arm = _norm_arm(_meta_raw(baseline, "arm"))
    cand_arm = _norm_arm(_meta_raw(candidate, "arm"))
    if _is_unknown(base_arm) or _is_unknown(cand_arm) or base_arm == cand_arm:
        _add_differing(differing, "arm")

    base_env = _meta_raw(baseline, "env_arm")
    cand_env = _meta_raw(candidate, "env_arm")
    env_ok = _env_structure_match(base_env, cand_env)
    if env_ok and task_decl is not None:
        env_ok = _env_matches_task_decl(base_arm, base_env, task_decl) and _env_matches_task_decl(
            cand_arm, cand_env, task_decl
        )
    if not env_ok:
        _add_differing(differing, "env_arm")

    base_fp = _task_fp_from_meta(baseline)
    cand_fp = _task_fp_from_meta(candidate)
    fp_ok = not _is_unknown(base_fp) and not _is_unknown(cand_fp) and base_fp == cand_fp
    if fp_ok and task_decl is not None:
        from eval_bench.tasks import task_fingerprint  # 局部导入避免与 scorers 形成循环

        expected = task_fingerprint(task_decl)
        if base_fp != expected or cand_fp != expected:
            fp_ok = False
    if not fp_ok:
        _add_differing(differing, "task_fingerprint")

    base_backend = _norm_backend(_meta_raw(baseline, "contestant_backend"))
    cand_backend = _norm_backend(_meta_raw(candidate, "contestant_backend"))
    base_temp = _norm_temperature(_meta_raw(baseline, "temperature"))
    cand_temp = _norm_temperature(_meta_raw(candidate, "temperature"))
    base_seed = _norm_seed(_meta_raw(baseline, "seed"))
    cand_seed = _norm_seed(_meta_raw(candidate, "seed"))

    if _is_unknown(base_temp):
        _add_differing(differing, "temperature")
    if _is_unknown(cand_temp):
        _add_differing(differing, "temperature")
    if _is_unknown(base_seed):
        _add_differing(differing, "seed")
    if _is_unknown(cand_seed):
        _add_differing(differing, "seed")

    backend_known = not _is_unknown(base_backend) and not _is_unknown(cand_backend)
    same_backend = bool(backend_known and base_backend == cand_backend and base_backend != "mock")
    cross_backend = bool(
        backend_known and base_backend != cand_backend and base_backend != "mock" and cand_backend != "mock"
    )
    if not backend_known or base_backend == "mock" or cand_backend == "mock":
        _add_differing(differing, "contestant_backend")
    elif same_backend:
        if base_temp != cand_temp:
            _add_differing(differing, "temperature")
        if base_seed != cand_seed:
            _add_differing(differing, "seed")

    base_sandbox = baseline.get("sandbox") if isinstance(baseline, Mapping) else None
    cand_sandbox = candidate.get("sandbox") if isinstance(candidate, Mapping) else None
    return {
        "ok": not differing,
        "differing_keys": differing,
        "sandbox_pair": (base_sandbox, cand_sandbox),
        "same_backend": same_backend,
        "cross_backend": cross_backend,
        "sampling_pair": (
            _sampling_entry(base_backend, base_temp, base_seed),
            _sampling_entry(cand_backend, cand_temp, cand_seed),
        ),
    }


def validate_record_envs(
    records: list[Mapping[str, object]] | tuple[Mapping[str, object], ...],
    task_decl: Mapping[str, object] | None,
    *,
    expected_arm: str | None = None,
) -> RecordEnvCheck:
    """逐条记录核对 arm/env 与任务声明；记录里的 env 若存在必须与 arm 的声明逐值相等。"""
    mismatches: list[dict[str, str]] = []
    checked = 0
    saw_any = len(records or []) > 0
    for idx, rec in enumerate(records or []):
        if not isinstance(rec, Mapping):
            continue
        cid = str(rec.get("case_id") or rec.get("id") or idx)
        raw_arm = rec.get("arm")
        has_env = "env" in rec and isinstance(rec.get("env"), Mapping)
        if not isinstance(raw_arm, str) or not raw_arm:
            mismatches.append({"case_id": cid, "arm": "unknown", "reason": "missing_arm"})
            continue
        rec_arm = raw_arm
        if expected_arm is not None and rec_arm != expected_arm:
            mismatches.append({"case_id": cid, "arm": rec_arm, "reason": "arm_mismatch"})
            continue
        env_map = task_decl.get("env") if isinstance(task_decl, Mapping) else None
        expected_env = env_map.get(rec_arm) if isinstance(env_map, Mapping) else None
        if task_decl is not None and (not isinstance(env_map, Mapping) or rec_arm not in env_map):
            mismatches.append({"case_id": cid, "arm": rec_arm, "reason": "arm_not_in_task_decl"})
            continue
        if not has_env:
            mismatches.append({"case_id": cid, "arm": rec_arm, "reason": "missing_env"})
            continue
        checked += 1
        if task_decl is None:
            mismatches.append({"case_id": cid, "arm": rec_arm, "reason": "task_decl_missing"})
        elif dict(rec["env"]) != dict(expected_env):
            mismatches.append({"case_id": cid, "arm": rec_arm, "reason": "env_mismatch"})
    return {
        "enabled": saw_any,
        "ok": not mismatches,
        "checked": checked,
        "total": len(records or []),
        "mismatches": mismatches,
    }


check_record_envs = validate_record_envs
