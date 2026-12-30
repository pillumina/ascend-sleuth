"""任务声明（manifest.json 的 tasks 节）：校验、指纹、运行级比较字段与知识库摘要。"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from eval_bench import scorers

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TESTS_ROOT = REPO_ROOT / "tests" / "bench"

KB_MODES = ("none", "current-stripped", "asof-git")
REPOS_MODES = ("none", "required")
TRACE_MODES = ("not_applicable", "optional", "required")
ARMS = ("bare", "kb-only", "full")
SCORER_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
BUDGET_KEYS = ("turns", "wall_s")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def task_fingerprint(task: Mapping[str, Any]) -> str:
    """解析后的任务声明做规范化 JSON 再取 SHA-256。"""
    return sha256_text(canonical_json(dict(task)))


def case_ids_sha256(case_ids: Iterable[str]) -> str:
    """题目 id 集合的摘要（与顺序无关）。"""
    return sha256_text(canonical_json(sorted(str(cid) for cid in case_ids)))


def strip_set_sha256(values: Iterable[str] = ()) -> str:
    """剥离清单的摘要；空清单也有确定的摘要，避免把结构性空集写成 unknown。"""
    return sha256_text(canonical_json(sorted(str(v) for v in values)))


def kb_digest(root: Path | None = None) -> str:
    """知识库读侧内容摘要：对 knowledge/ 与 references/ 的文件按路径排序取哈希。"""
    base_root = Path(root) if root is not None else REPO_ROOT
    h = hashlib.sha256()
    for dirname in ("knowledge", "references"):
        base = base_root / dirname
        if not base.is_dir():
            continue
        paths = sorted(
            (p for p in base.rglob("*") if p.is_file()),
            key=lambda p: p.relative_to(base_root).as_posix(),
        )
        for path in paths:
            rel = path.relative_to(base_root).as_posix()
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            h.update(f"{rel}:{digest}\n".encode("utf-8"))
    return h.hexdigest()


def load_manifest(pack_dir: Path) -> dict[str, Any]:
    return json.loads((Path(pack_dir) / "manifest.json").read_text(encoding="utf-8"))


def load_tasks(pack_dir: Path) -> list[dict[str, Any]]:
    manifest = load_manifest(pack_dir)
    tasks = manifest.get("tasks")
    return list(tasks) if isinstance(tasks, list) else []


def find_task(pack_dir: Path, task_id: str) -> dict[str, Any]:
    for task in load_tasks(pack_dir):
        if isinstance(task, dict) and task.get("id") == task_id:
            return task
    raise ValueError(f"task {task_id!r} not found in {Path(pack_dir) / 'manifest.json'}")


def task_for_arm(pack_dir: Path, arm: str, *, task_id: str | None = None) -> dict[str, Any]:
    """找任务声明：给了 task_id 就用它，否则取第一个声明了该组别的任务。"""
    tasks = load_tasks(pack_dir)
    if task_id is not None:
        task = find_task(pack_dir, task_id)
        if arm not in (task.get("arms") or []):
            raise ValueError(f"task {task_id!r} does not declare arm {arm!r}")
        return task
    for task in tasks:
        if isinstance(task, dict) and arm in (task.get("arms") or []):
            return task
    raise ValueError(f"no task in {pack_dir} declares arm {arm!r}")


def run_meta_task_fields(pack_dir: Path, *, arm: str, task_id: str | None = None) -> dict[str, Any]:
    """运行级比较字段：从任务声明里取该组环境、评分器、指纹与任务 id。"""
    task = task_for_arm(pack_dir, arm, task_id=task_id)
    env_arm = (task.get("env") or {}).get(arm)
    if not isinstance(env_arm, dict):
        raise ValueError(f"task {task.get('id')!r} missing env for arm {arm!r}")
    return {
        "task_id": task["id"],
        "arm": arm,
        "env_arm": env_arm,
        "scorers": scorer_summaries(task),
        "task_fingerprint": task_fingerprint(task),
    }


def scorer_summaries(task: Mapping[str, Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for item in task.get("scorers") or []:
        if isinstance(item, dict):
            out.append({"name": str(item.get("name")), "version": str(item.get("version"))})
    return out


def _valid_budget(budget: Any) -> bool:
    if budget is None:
        return True
    if not isinstance(budget, dict) or not budget:
        return False
    if set(budget) - set(BUDGET_KEYS):
        return False
    for key, value in budget.items():
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            return False
    return True


def validate_task_decl(
    task: Any,
    *,
    tests_root: Path | None = None,
    check_scorers: bool = True,
) -> list[str]:
    """校验单条任务声明，返回错误列表。"""
    errors: list[str] = []
    if not isinstance(task, dict):
        return [f"task declaration must be an object, got {type(task).__name__}"]
    tid = task.get("id")
    label = f"task {tid!r}" if isinstance(tid, str) and tid else "task <missing id>"
    if not isinstance(tid, str) or not tid.strip():
        errors.append("task declaration missing non-empty id")
    dataset = task.get("dataset")
    if not isinstance(dataset, str) or not dataset.strip():
        errors.append(f"{label}: missing non-empty dataset")
    subset = task.get("subset")
    if not isinstance(subset, str) or not (
        subset in ("all", "mini-dev") or (subset.startswith("tier=") and len(subset) > len("tier="))
    ):
        errors.append(f"{label}: subset must be all | mini-dev | tier=<name>, got {subset!r}")

    arms = task.get("arms")
    if not isinstance(arms, list) or not arms:
        errors.append(f"{label}: arms must be a non-empty list")
        arms = []
    else:
        seen_arms: set[str] = set()
        for arm in arms:
            if arm not in ARMS:
                errors.append(f"{label}: invalid arm {arm!r} (expected one of {ARMS})")
            elif arm in seen_arms:
                errors.append(f"{label}: duplicate arm {arm!r}")
            else:
                seen_arms.add(arm)

    env = task.get("env")
    if not isinstance(env, dict):
        errors.append(f"{label}: env must be an object")
        env = {}
    if arms:
        env_keys = set(env)
        arm_set = set(arms)
        if env_keys != arm_set:
            errors.append(f"{label}: env keys {sorted(env_keys)} must match arms {sorted(arm_set)}")
    for arm in ARMS:
        if arm not in arms or arm not in env:
            continue
        spec = env.get(arm)
        if not isinstance(spec, dict):
            errors.append(f"{label}.env.{arm}: must be an object")
            continue
        kb_mode = spec.get("kb_mode")
        repos = spec.get("repos")
        trace = spec.get("trace")
        budget = spec.get("budget")
        if kb_mode not in KB_MODES:
            errors.append(f"{label}.env.{arm}: kb_mode must be one of {KB_MODES}, got {kb_mode!r}")
        if repos not in REPOS_MODES:
            errors.append(f"{label}.env.{arm}: repos must be one of {REPOS_MODES}, got {repos!r}")
        if trace not in TRACE_MODES:
            errors.append(f"{label}.env.{arm}: trace must be one of {TRACE_MODES}, got {trace!r}")
        if not _valid_budget(budget):
            errors.append(f"{label}.env.{arm}: budget must be null or {{turns, wall_s}} with positive ints or null")
        if arm == "bare" and trace != "not_applicable":
            errors.append(f"{label}.env.bare: trace must be not_applicable, got {trace!r}")
        if arm == "full" and trace != "required":
            errors.append(f"{label}.env.full: trace must be required, got {trace!r}")
        if arm == "kb-only" and trace == "required":
            errors.append(f"{label}.env.kb-only: trace must be optional or not_applicable, got {trace!r}")

    if "kb-only" in env and "full" in env:
        kb_only = env.get("kb-only") if isinstance(env.get("kb-only"), dict) else {}
        full = env.get("full") if isinstance(env.get("full"), dict) else {}
        for field in ("kb_mode", "budget", "repos"):
            if kb_only.get(field) != full.get(field):
                errors.append(
                    f"{label}: kb-only and full {field} must be identical "
                    f"(kb-only={kb_only.get(field)!r}, full={full.get(field)!r})"
                )

    decls = task.get("scorers")
    if not isinstance(decls, list) or not decls:
        errors.append(f"{label}: scorers must be a non-empty list")
    else:
        seen_names: set[str] = set()
        for decl in decls:
            if not isinstance(decl, dict):
                errors.append(f"{label}: scorer entry must be an object")
                continue
            name = decl.get("name")
            dimension = decl.get("dimension")
            version = decl.get("version")
            if not isinstance(name, str) or not SCORER_NAME_RE.match(name):
                errors.append(f"{label}: invalid scorer name {name!r}")
                continue
            if name in seen_names:
                errors.append(f"{label}: duplicate scorer {name!r}")
            seen_names.add(name)
            if not isinstance(dimension, str) or not dimension:
                errors.append(f"{label}: scorer {name}: missing dimension")
            if not isinstance(version, str) or not version:
                errors.append(f"{label}: scorer {name}: missing version")
        if check_scorers:
            for err in scorers.preflight_scorers(decls, tests_root=tests_root):
                errors.append(f"{label}: {err}")
    return errors


def validate_manifest_tasks(
    manifest: Any,
    *,
    tests_root: Path | None = None,
    check_scorers: bool = True,
) -> list[str]:
    if not isinstance(manifest, dict):
        return ["manifest must be an object"]
    tasks = manifest.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        return ["manifest.json: tasks must be a non-empty list"]
    errors: list[str] = []
    seen_ids: set[str] = set()
    for task in tasks:
        if isinstance(task, dict):
            tid = task.get("id")
            if isinstance(tid, str) and tid:
                if tid in seen_ids:
                    errors.append(f"task {tid!r}: duplicate task id")
                seen_ids.add(tid)
        errors.extend(validate_task_decl(task, tests_root=tests_root, check_scorers=check_scorers))
    return errors


def validate_pack_tasks(
    pack_dir: Path,
    *,
    tests_root: Path | None = None,
    check_scorers: bool = True,
) -> list[str]:
    manifest_path = Path(pack_dir) / "manifest.json"
    if not manifest_path.is_file():
        return [f"manifest.json not found: {manifest_path}"]
    try:
        manifest = load_manifest(pack_dir)
    except (OSError, ValueError) as exc:
        return [f"manifest.json parse failed: {exc}"]
    return validate_manifest_tasks(manifest, tests_root=tests_root, check_scorers=check_scorers)
