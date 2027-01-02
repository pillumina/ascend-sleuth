"""最小套件运行器：一份 YAML 描述跑哪几组、怎么筛题、谁和谁对照、预算多少，一条命令按顺序跑完并出分维度报表。

用法::

    python3 scripts/eval_bench/run_task.py suite eval/suites/<套件>.yaml [--dry-run | --preflight-only] [--out-root <目录>]

套件 YAML（字段说明见 ``eval/suites/README.md``）::

    suite: <套件名>
    runs:
      - name: <运行名>              # 用作输出目录名与配对引用
        task: <任务 id>             # 必填，eval/bench/*/manifest.json 的 tasks 节
        arm: bare | kb-only | full  # 任务只声明一个组别时可省
        backend: cmd | openai-api | mock
        model_id: <模型标识>         # 其余键与 `run` 子命令的参数同名（model_id → --model-id）
        ids: [<题号>, ...]          # 可选，与 selector 二选一
        selector: {root_cause_axis: [model, dist]}   # 可选，按切片字段筛题
        subset: <任务声明里的 subset>               # 可选，只做核对；subset 本身由任务声明决定
        out_dir: <目录>             # 可选；不给落到 --out-root（默认 eval-reports/bench/suites/<套件>/<时间>/）下的 <运行名>/
    compare_pairs:
      - baseline: <运行名>
        candidate: <运行名>
        allow_different_runner: false
    budget:
      max_cases: 4                        # 每次运行最多跑几题（取筛选结果的前 N 题）
      abort_on_measurement_failed_rate: 0.1   # 某次运行逐题测量失败率超过它，后续运行与对照不再执行
    report:
      slice_by: [<切片字段>, ...]         # 可选，默认按该包登记的全部切片字段分桶

``--dry-run`` 零费用：校验套件结构、任务存在性与声明预检、每次运行的筛选结果数量、配对的对照键
（同任务、不同组别、同模型标识、同评委、同题集），打印将要执行的命令行；任何一项不过以退出码 2 退出，
一行 ``DRY_RUN_STATUS=PASS`` 收尾。正式运行按 ``runs`` 顺序逐个调 ``run``，再逐个调 ``compare``，
最后把各运行目录的 ``dimension_scores.jsonl`` 按切片字段分桶、各维度分列写成 ``suite_report.json``
并打印摘要。每个比例给分子与分母，分母小于 10 标「小样本，仅作定性参考」，不合成单一总分。

本模块不改 ``run`` / ``compare`` 的语义：它们各自的拒绝规则（同组别拒绝对照、对照键不同退 2、
``mock`` 不是被测对象）照常生效，套件只是在跑之前把能静态看出的不合规先报出来。
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from eval_bench import pack, runner, slicing, tasks
# run_task 以脚本方式运行时（__main__）这里会再导入一份 eval_bench.run_task；两份代码相同且无共享状态，无害。
from eval_bench import run_task as rt  # noqa: E402

REPO_ROOT = rt.REPO_ROOT
RUN_TASK_SCRIPT = Path(rt.__file__).resolve()
SMALL_SAMPLE_N = 10  # ADR 0016：分母小于 10 标小样本
SMALL_SAMPLE_NOTE = "小样本，仅作定性参考"
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

# runs[] 里套件专用的键；其余键与 run 子命令的参数同名，见 RUN_FLAGS。
RUN_KEYS_SUITE = ("name", "ids", "selector", "subset")
SUITE_KEYS = ("suite", "runs", "compare_pairs", "budget", "report")
PAIR_KEYS = ("baseline", "candidate", "allow_different_runner")
BUDGET_KEYS = ("max_cases", "abort_on_measurement_failed_rate")
REPORT_KEYS = ("slice_by",)
# 套件键 → `run` 子命令参数。只登记 run 真有的参数；方案里列过的 truncate_sleuth / kb_mode 不在其中。
RUN_FLAGS: dict[str, str] = {
    "task": "--task",
    "arm": "--arm",
    "pack_dir": "--pack-dir",
    "backend": "--backend",
    "cmd": "--cmd",
    "model_id": "--model-id",
    "model": "--model",
    "api_base": "--api-base",
    "api_key": "--api-key",
    "judge": "--judge",
    "judge_model": "--judge-model",
    "judge_base": "--judge-base",
    "judge_key": "--judge-key",
    "out_dir": "--out-dir",
    "timeout_s": "--timeout-s",
    "concurrency": "--concurrency",
    "reasoning_effort": "--reasoning-effort",
    "max_tokens": "--max-tokens",
    "tests_root": "--tests-root",
    "sleuth_root": "--sleuth-root",
    "append": "--append",
}
BOOL_FLAGS = ("judge", "append")
REPEAT_FLAGS = ("judge_model",)
PATH_FLAGS = ("pack_dir", "out_dir", "tests_root", "sleuth_root")
# 方案里列过、但 run 子命令没有的键：给出原因，不静默接受。
REJECTED_RUN_KEYS = {
    "truncate_sleuth": "run 子命令没有这个参数；是否 --truncate-sleuth 由任务声明 env.<arm>.kb_mode 决定，run_task 自动传入",
    "kb_mode": "run 子命令没有这个参数；kb_mode 写在任务声明的 env.<arm> 里，run_task 按 current-stripped / asof-git 自动加 --truncate-sleuth --kb-mode",
    "preflight_only": "套件级预检用子命令参数 --dry-run（别名 --preflight-only）",
}
# run_task._build_dispatch_argv 只给这三套包透传 --ids；field-scene-v1 的 run 会静默丢掉它。
IDS_PACKS = ("inference-v1", "pr-lookup-v1", "expert-qa-v1")


class SuiteError(Exception):
    """套件校验失败；`errors` 是全部原因，一次报全。"""

    def __init__(self, errors: list[str], *, structural: bool = False) -> None:
        super().__init__("; ".join(errors))
        self.errors = list(errors)
        self.structural = structural  # 结构层错误：选题、配对与输出目录的校验要等结构修好后才做


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass
class PlannedRun:
    name: str
    task_id: str
    dataset: str
    arm: str
    backend: str
    argv: list[str]  # 给 run_task.py 的参数，不含解释器与脚本路径
    out_dir: Path
    case_ids: list[str]
    selection_note: str
    slices: dict[str, dict[str, Any]]  # 题号 → {切片字段: 原生值}
    spec: dict[str, Any] = field(default_factory=dict)

    @property
    def command(self) -> str:
        return _command_line(self.argv)


@dataclass
class PlannedPair:
    baseline: str
    candidate: str
    argv: list[str]
    allow_different_runner: bool = False

    @property
    def command(self) -> str:
        return _command_line(self.argv)


@dataclass
class Plan:
    suite_name: str
    path: Path
    runs: list[PlannedRun]
    pairs: list[PlannedPair]
    max_cases: int | None
    abort_rate: float | None
    slice_by: tuple[str, ...]
    out_root: Path
    dry_run: bool = False

    @property
    def budget_text(self) -> str:
        return f"max_cases={self.max_cases if self.max_cases is not None else '不限'} abort_on_measurement_failed_rate={self.abort_rate if self.abort_rate is not None else '不熔断'}"


def _subprocess(argv: list[str]) -> int:
    proc = subprocess.run([sys.executable, str(RUN_TASK_SCRIPT), *argv], check=False)
    return int(proc.returncode)


@dataclass(frozen=True)
class Executor:
    """执行器：`run` / `compare` 各收一份 run_task.py 的参数，返回退出码。默认起子进程跑 run_task.py；
    测试注入假执行器，不调模型。"""

    run: Callable[[list[str]], int] = _subprocess
    compare: Callable[[list[str]], int] = _subprocess


# ---------------------------------------------------------------------------
# 读取与结构校验
# ---------------------------------------------------------------------------


def _load_suite_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise SuiteError([f"套件文件不存在：{path}"])
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise SuiteError([f"套件文件读取或解析失败：{path}：{exc}"]) from exc
    if not isinstance(raw, dict):
        raise SuiteError([f"套件文件顶层必须是对象（YAML mapping），得到 {type(raw).__name__}"])
    return raw


def _validate_structure(raw: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """返回 ``(规范化后的套件, 错误列表)``；结构层错误（类型不对、未知键）在这里收齐。"""
    errors: list[str] = []
    allowed_run_keys = set(RUN_KEYS_SUITE) | set(RUN_FLAGS)
    suite_name = raw.get("suite")
    if suite_name is None:
        suite_name = None  # 调用方用文件名补
    elif not isinstance(suite_name, str) or not _NAME_RE.match(suite_name):
        errors.append(f"suite 必须是非空的字母数字._- 串（用作输出目录名），得到 {suite_name!r}")
    unknown = set(raw) - set(SUITE_KEYS)
    if unknown:
        errors.append(f"顶层未知键 {sorted(unknown)}；可用：{', '.join(SUITE_KEYS)}")

    runs = raw.get("runs")
    if not isinstance(runs, list) or not runs:
        errors.append("runs 必须是非空列表，每项是一次运行")
        runs = []
    seen_names: dict[str, int] = {}
    norm_runs: list[dict[str, Any]] = []
    for idx, run in enumerate(runs):
        label = f"runs[{idx}]"
        if not isinstance(run, dict):
            errors.append(f"{label}: 每次运行必须是对象")
            continue
        name = run.get("name")
        if not isinstance(name, str) or not _NAME_RE.match(name):
            errors.append(f"{label}: name 必须是非空的字母数字._- 串（用作目录名与配对引用），得到 {name!r}")
        elif name in seen_names:
            errors.append(f"{label}: name {name!r} 与 runs[{seen_names[name]}] 重复")
        else:
            seen_names[name] = idx
            label = f"runs[{idx}]({name})"
        for key in sorted(set(run) - allowed_run_keys):
            if key in REJECTED_RUN_KEYS:
                errors.append(f"{label}: 不支持 {key}：{REJECTED_RUN_KEYS[key]}")
            else:
                errors.append(f"{label}: 未知键 {key!r}；可用：{', '.join(sorted(allowed_run_keys))}")
        for key in BOOL_FLAGS:
            if key in run and not isinstance(run[key], bool):
                errors.append(f"{label}: {key} 要写 true / false，得到 {run[key]!r}")
        norm_runs.append(run)

    pairs_raw = raw.get("compare_pairs", [])
    if pairs_raw is None:
        pairs_raw = []
    if not isinstance(pairs_raw, list):
        errors.append("compare_pairs 必须是列表")
        pairs_raw = []
    norm_pairs: list[dict[str, Any]] = []
    for idx, pair in enumerate(pairs_raw):
        label = f"compare_pairs[{idx}]"
        if not isinstance(pair, dict):
            errors.append(f"{label}: 每对对照必须是对象")
            continue
        for key in sorted(set(pair) - set(PAIR_KEYS)):
            errors.append(f"{label}: 未知键 {key!r}；可用：{', '.join(PAIR_KEYS)}")
        for side in ("baseline", "candidate"):
            if not isinstance(pair.get(side), str) or not pair[side]:
                errors.append(f"{label}: {side} 必须是 runs 里的运行名")
        if "allow_different_runner" in pair and not isinstance(pair["allow_different_runner"], bool):
            errors.append(f"{label}: allow_different_runner 要写 true / false")
        norm_pairs.append(pair)

    budget_raw = raw.get("budget", {})
    if budget_raw is None:
        budget_raw = {}
    if not isinstance(budget_raw, dict):
        errors.append("budget 必须是对象")
        budget_raw = {}
    for key in sorted(set(budget_raw) - set(BUDGET_KEYS)):
        errors.append(f"budget: 未知键 {key!r}；可用：{', '.join(BUDGET_KEYS)}")
    max_cases = budget_raw.get("max_cases")
    if max_cases is not None and (isinstance(max_cases, bool) or not isinstance(max_cases, int) or max_cases <= 0):
        errors.append(f"budget.max_cases 要是正整数，得到 {max_cases!r}")
    abort_rate = budget_raw.get("abort_on_measurement_failed_rate")
    if abort_rate is not None and (
        isinstance(abort_rate, bool) or not isinstance(abort_rate, (int, float)) or not 0 <= abort_rate <= 1
    ):
        errors.append(f"budget.abort_on_measurement_failed_rate 要是 0 到 1 之间的数，得到 {abort_rate!r}")

    report_raw = raw.get("report", {})
    if report_raw is None:
        report_raw = {}
    if not isinstance(report_raw, dict):
        errors.append("report 必须是对象")
        report_raw = {}
    for key in sorted(set(report_raw) - set(REPORT_KEYS)):
        errors.append(f"report: 未知键 {key!r}；可用：{', '.join(REPORT_KEYS)}")
    slice_by = report_raw.get("slice_by", [])
    if not isinstance(slice_by, list) or not all(isinstance(x, str) and x for x in slice_by):
        errors.append("report.slice_by 必须是切片字段名的列表")

    norm = {
        "suite": suite_name,
        "runs": norm_runs,
        "compare_pairs": norm_pairs,
        "max_cases": max_cases if isinstance(max_cases, int) and not isinstance(max_cases, bool) else None,
        "abort_rate": float(abort_rate) if isinstance(abort_rate, (int, float)) and not isinstance(abort_rate, bool) else None,
        "slice_by": tuple(slice_by) if isinstance(slice_by, list) else (),
    }
    return norm, errors


# ---------------------------------------------------------------------------
# 选题：复用各包运行器自己的选题函数，dry-run 报的题数就是运行器会跑的题数（只读）
# ---------------------------------------------------------------------------


def _select_case_ids(dataset: str, pack_dir: Path, subset: str, sample_ids: list[str] | None) -> list[str]:
    if dataset == "inference-v1":
        mod = pack.load(pack_dir / "scripts" / "run_inference_eval.py")
        tier = subset[len("tier=") :] if subset.startswith("tier=") else "all"
        _manifest, entries = mod.select_cases(pack_dir, tier=tier, mini_dev=(subset == "mini-dev"), sample_ids=sample_ids)
        return [str(e["id"]) for e in entries]
    if dataset == "pr-lookup-v1":
        mod = pack.load(pack_dir / "scripts" / "run_pr_lookup_eval.py")
        split = subset if subset in ("mini-dev", "all", "dev", "ood") else "dev"  # 与 _build_dispatch_argv 一致
        return [str(c["case_id"]) for c in mod.load_cases(pack_dir, split=split, case_ids=sample_ids)]
    if dataset == "expert-qa-v1":
        mod = pack.load(pack_dir / "scripts" / "run_qa_eval.py")
        split = "mini-dev" if subset == "mini-dev" else ("ood" if subset == "ood" else "dev")
        task_list, _rubrics = mod.load_split(split, pack_dir)
        if sample_ids:
            wanted = set(sample_ids)
            task_list = [t for t in task_list if str(t["id"]) in wanted]
        return [str(t["id"]) for t in task_list]
    if dataset == "field-scene-v1":
        mod = pack.load(pack_dir / "scripts" / "run_field_scene.py")
        return [str(c["id"]) for c in mod.select_samples(pack_dir, mini_dev=(subset == "mini-dev"))]
    raise ValueError(f"dataset {dataset!r} 没有登记选题函数")


def _load_case_entries(dataset: str, pack_dir: Path, subset: str) -> list[dict[str, Any]]:
    """按 slicing.PACK_SLICE_SOURCES 登记的位置读入逐题清单（只读）。"""
    split = "ood" if subset == "ood" else "dev"
    rel, key = slicing.case_list_path(dataset, split)
    path = pack_dir / rel
    payload = json.loads(path.read_text(encoding="utf-8"))
    entries = payload.get(key) if key is not None else payload
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


def _normalize_ids(raw: Any) -> list[str]:
    if raw is None:
        return []
    items = raw if isinstance(raw, list) else str(raw).split(",")
    out: list[str] = []
    for item in items:
        text = str(item).strip()
        if text and text not in out:
            out.append(text)
    return out


def _normalize_selector_values(raw: Any) -> list[Any]:
    return list(raw) if isinstance(raw, list) else [raw]


def _judge_models_of(spec: Mapping[str, Any]) -> tuple[str, ...]:
    raw = spec.get("judge_model")
    items = raw if isinstance(raw, list) else ([] if raw in (None, "") else [raw])
    return tuple(sorted(str(x) for x in items))


# ---------------------------------------------------------------------------
# 规划：把套件解析成可执行的命令行，并把能静态看出的不合规一次报全
# ---------------------------------------------------------------------------


def _plan_run(label: str, run_spec: dict[str, Any], *, max_cases: int | None, out_root: Path, errors: list[str]) -> PlannedRun | None:
    errors_before = len(errors)
    task_id = run_spec.get("task")
    if not isinstance(task_id, str) or not task_id:
        errors.append(f"{label}: task 必填，写 eval/bench/*/manifest.json 的 tasks 节里的任务 id")
        return None
    pack_dir_arg = run_spec.get("pack_dir")
    try:
        if pack_dir_arg is not None:
            pack_dir = Path(str(pack_dir_arg)).expanduser().resolve()
            task = tasks.find_task(pack_dir, task_id)
        else:
            pack_dir, task = rt._find_task_pack(task_id)
    except (ValueError, OSError) as exc:
        errors.append(f"{label}: {exc}")
        return None
    dataset = str(task.get("dataset"))

    arm = run_spec.get("arm")
    declared_arms = [str(a) for a in (task.get("arms") or [])]
    if arm is None:
        if len(declared_arms) == 1:
            arm = declared_arms[0]
        else:
            errors.append(f"{label}: 任务 {task_id!r} 声明了多个组别 {declared_arms}，要给 arm")
            return None
    elif arm not in declared_arms:
        errors.append(f"{label}: arm {arm!r} 不在任务 {task_id!r} 声明的组别里 {declared_arms}")
        return None

    tests_root = run_spec.get("tests_root")
    for err in tasks.validate_task_decl(task, tests_root=Path(str(tests_root)).resolve() if tests_root is not None else None):
        errors.append(f"{label}: {err}")
    if run_spec.get("concurrency") is not None and dataset not in rt.CONCURRENCY_PACKS:
        errors.append(f"{label}: 包 {dataset!r} 不支持 concurrency（run 会以退出码 2 拒绝）")
    if (bool(run_spec.get("reasoning_effort")) or run_spec.get("max_tokens") is not None) and dataset not in rt.BUDGET_PACKS:
        errors.append(f"{label}: 包 {dataset!r} 不接受 reasoning_effort / max_tokens（run 会以退出码 2 拒绝）")
    if run_spec.get("judge_model") and not run_spec.get("judge"):
        errors.append(f"{label}: judge_model 只在 judge: true 时才传给包内运行器；补 judge: true 或去掉 judge_model")

    # 筛题：subset 只核对，ids / selector 二选一，max_cases 截前 N 题。
    ids_given = _normalize_ids(run_spec.get("ids")) if run_spec.get("ids") is not None else []
    selector = run_spec.get("selector")
    subset = run_spec.get("subset")
    task_subset = str(task.get("subset") or "all")
    if selector is not None and not isinstance(selector, dict):
        errors.append(f"{label}: selector 必须是对象，形如 {root_cause_axis: [model, dist]}")
        selector = None
    if ids_given and selector is not None:
        errors.append(f"{label}: ids 与 selector 二选一，不能同时给")
    if (ids_given or selector is not None) and dataset not in IDS_PACKS:
        errors.append(f"{label}: 包 {dataset!r} 的 run 不透传 --ids，不能用 ids / selector 筛题；用 subset 或换任务声明")
    if subset is not None and str(subset) != task_subset:
        errors.append(
            f"{label}: subset 写的是 {subset!r}，任务 {task_id!r} 声明的是 {task_subset!r}；"
            "run 按任务声明选题，套件改不了它，要换 subset 请改任务声明"
        )

    try:
        entries = _load_case_entries(dataset, pack_dir, task_subset)
        slices = slicing.project_pack_slices(dataset, entries)
        if ids_given:
            unknown = [cid for cid in ids_given if cid not in slices]
            if unknown:
                errors.append(f"{label}: ids 里有 {dataset!r} 清单不存在的题号 {unknown[:5]}{'…' if len(unknown) > 5 else ''}")
                return None
        base_ids = _select_case_ids(dataset, pack_dir, task_subset, ids_given or None)
    except (ValueError, OSError, KeyError, ImportError) as exc:
        errors.append(f"{label}: 选题失败：{exc}")
        return None

    notes = [f"subset={task_subset} {len(base_ids)} 题"]
    selected = list(base_ids)
    if selector is not None:
        keep: set[str] | None = None
        for field_name, wanted_raw in selector.items():
            if field_name not in slicing.slice_fields(dataset):
                errors.append(
                    f"{label}: selector 不认识字段 {field_name!r}；{dataset} 只登记了 {list(slicing.slice_fields(dataset))}"
                    "（只投影包内原生已有的字段，不补造）"
                )
                continue
            vocab = slicing.vocabulary_for(dataset, field_name)
            matched: set[str] = set()
            for wanted in _normalize_selector_values(wanted_raw):
                label_value = slicing.normalize(wanted, vocab)
                if slicing.is_unmapped(label_value):
                    errors.append(f"{label}: selector.{field_name} 的值 {wanted!r} 不是标准值 {list(vocab.standard)}")
                    continue
                matched |= {cid for cid in selected if slicing.normalize(slices.get(cid, {}).get(field_name), vocab) == label_value}
            keep = matched if keep is None else (keep & matched)
        if keep is not None and len(errors) == errors_before:
            selected = [cid for cid in selected if cid in keep]
            notes.append(f"selector={json.dumps(selector, ensure_ascii=False, sort_keys=True)} → {len(selected)} 题")
    if max_cases is not None and len(selected) > max_cases:
        selected = selected[:max_cases]
        notes.append(f"max_cases={max_cases} 取前 {max_cases} 题")
    if not selected and len(errors) == errors_before:
        detail = f"ids={ids_given}" if ids_given else (f"selector={selector}" if selector is not None else "")
        errors.append(f"{label}: 筛选结果为空（{detail or f'subset={task_subset}'}）；run 会以退出码 2 拒绝")
        return None
    pass_ids = ids_given or (selected != base_ids)  # 显式 ids、selector 命中或 max_cases 截断都显式传 --ids，让运行器跑的正是计划里的题

    out_dir_spec = run_spec.get("out_dir")
    out_dir = Path(str(out_dir_spec)).expanduser().resolve() if out_dir_spec is not None else (out_root / str(run_spec["name"])).resolve()
    if out_dir.exists() and (not out_dir.is_dir() or any(out_dir.iterdir())) and not run_spec.get("append"):
        errors.append(f"{label}: 输出目录已存在且非空（{_display_path(out_dir)}），run 会拒绝再跑；换目录，或续跑加 append: true")

    argv = ["run", "--task", task_id, "--arm", arm]
    for key, flag in RUN_FLAGS.items():
        if key in ("task", "arm"):
            continue
        value = run_spec.get(key)
        if value is None or value == "":
            continue
        if key in BOOL_FLAGS:
            if value:
                argv.append(flag)
        elif key in REPEAT_FLAGS:
            for item in value if isinstance(value, list) else [value]:
                argv += [flag, str(item)]
        elif key in PATH_FLAGS:
            argv += [flag, str(Path(str(value)).expanduser().resolve())]
        else:
            argv += [flag, str(value)]
    if pass_ids:
        argv += ["--ids", ",".join(selected)]
    argv += ["--out-dir", str(out_dir)]
    backend = str(run_spec.get("backend") or "cmd")
    return PlannedRun(
        name=str(run_spec["name"]),
        task_id=task_id,
        dataset=dataset,
        arm=str(arm),
        backend=backend,
        argv=argv,
        out_dir=out_dir,
        case_ids=selected,
        selection_note=" → ".join(notes),
        slices={cid: slices.get(cid, {}) for cid in selected},
        spec=dict(run_spec),
    )


def _plan_pair(label: str, pair: dict[str, Any], runs_by_name: Mapping[str, PlannedRun], errors: list[str]) -> PlannedPair | None:
    baseline, candidate = pair.get("baseline"), pair.get("candidate")
    base_run, cand_run = runs_by_name.get(str(baseline)), runs_by_name.get(str(candidate))
    if base_run is None or cand_run is None:
        missing = [side for side, run in (("baseline", base_run), ("candidate", cand_run)) if run is None]
        errors.append(f"{label}: {'、'.join(missing)} 引用的运行名不在 runs 里（前面的运行若有错，这里也会报）")
        return None
    if base_run.arm == cand_run.arm:
        errors.append(
            f"{label}: 配对两侧组别相同（{baseline} 与 {candidate} 都是 arm={base_run.arm}），compare 会拒绝；"
            "配对必须是不同组别，同组别的两次运行用单组汇总看"
        )
    if base_run.task_id != cand_run.task_id or base_run.dataset != cand_run.dataset:
        errors.append(f"{label}: 两侧任务不同（{base_run.task_id} 对 {cand_run.task_id}），数据集与题集不同，compare 会拒绝")
    if set(base_run.case_ids) != set(cand_run.case_ids):
        errors.append(
            f"{label}: 两侧题集不同（{baseline} {len(base_run.case_ids)} 题对 {candidate} {len(cand_run.case_ids)} 题），"
            "case_ids_sha256 不同，compare 会拒绝；两侧用同一个 subset / ids / selector"
        )
    for key in ("model_id", "model", "sleuth_root", "reasoning_effort", "max_tokens"):
        if str(base_run.spec.get(key) or "") != str(cand_run.spec.get(key) or ""):
            errors.append(f"{label}: 两侧 {key} 不同（{base_run.spec.get(key)!r} 对 {cand_run.spec.get(key)!r}），compare 会拒绝")
    if _judge_models_of(base_run.spec) != _judge_models_of(cand_run.spec):
        errors.append(f"{label}: 两侧 judge_model 不同，judge_models 对照键不同，compare 会拒绝")
    if base_run.spec.get("backend") == "mock" or cand_run.spec.get("backend") == "mock":
        errors.append(f"{label}: backend=mock 不是被测对象，compare 拒绝任何一侧为 mock 的对照")
    for side, run in (("baseline", base_run), ("candidate", cand_run)):
        if run.backend == "cmd" and not run.spec.get("model_id"):
            errors.append(f"{label}: {side} 是 cmd 后端但没给 model_id，run_meta 记 unknown，compare 会拒绝")
        if run.backend == "openai-api" and not (run.spec.get("model") or run.spec.get("model_id")):
            errors.append(f"{label}: {side} 是 openai-api 后端但没给 model / model_id，run_meta 记 unknown，compare 会拒绝")
    argv = ["compare", "--baseline", str(base_run.out_dir), "--candidate", str(cand_run.out_dir), "--task", base_run.task_id]
    if base_run.spec.get("pack_dir") is not None:
        argv += ["--pack-dir", str(Path(str(base_run.spec["pack_dir"])).expanduser().resolve())]
    allow = bool(pair.get("allow_different_runner"))
    if allow:
        argv.append("--allow-different-runner")
    return PlannedPair(baseline=str(baseline), candidate=str(candidate), argv=argv, allow_different_runner=allow)


def plan_suite(path: Path, *, out_root: Path | None = None, dry_run: bool = False) -> Plan:
    """读套件并规划成命令行；任何不合规以 `SuiteError` 一次报全。"""
    path = Path(path).expanduser().resolve()
    raw = _load_suite_file(path)
    spec, errors = _validate_structure(raw)
    if errors:
        raise SuiteError(errors, structural=True)
    suite_name = str(spec["suite"] or path.stem)
    if not _NAME_RE.match(suite_name):
        raise SuiteError([f"套件名取自文件名 {suite_name!r}，含字母数字._- 之外的字符；请在文件里写 suite: <名字>"], structural=True)
    stamp = runner.now_iso()[:19].replace("-", "").replace(":", "")
    root = (Path(out_root).expanduser().resolve() if out_root is not None else (REPO_ROOT / "eval-reports" / "bench" / "suites" / suite_name / stamp)).resolve()

    planned: list[PlannedRun] = []
    for idx, run_spec in enumerate(spec["runs"]):
        name = run_spec.get("name")
        label = f"runs[{idx}]({name})" if isinstance(name, str) else f"runs[{idx}]"
        run = _plan_run(label, run_spec, max_cases=spec["max_cases"], out_root=root, errors=errors)
        if run is not None:
            planned.append(run)
    runs_by_name = {run.name: run for run in planned}
    pairs: list[PlannedPair] = []
    for idx, pair in enumerate(spec["compare_pairs"]):
        planned_pair = _plan_pair(f"compare_pairs[{idx}]", pair, runs_by_name, errors)
        if planned_pair is not None:
            pairs.append(planned_pair)
    if spec["slice_by"] and not errors:
        known: set[str] = set()
        for run in planned:
            known |= set(slicing.slice_fields(run.dataset))
        for field_name in spec["slice_by"]:
            if field_name not in known:
                errors.append(f"report.slice_by: 字段 {field_name!r} 不在本次运行涉及的包登记的切片字段里 {sorted(known)}")
    if errors:
        raise SuiteError(errors)
    return Plan(
        suite_name=suite_name,
        path=path,
        runs=planned,
        pairs=pairs,
        max_cases=spec["max_cases"],
        abort_rate=spec["abort_rate"],
        slice_by=spec["slice_by"],
        out_root=root,
        dry_run=dry_run,
    )


# ---------------------------------------------------------------------------
# 输出形态
# ---------------------------------------------------------------------------


def _display_path(path: Path | str) -> str:
    """仓库内的路径按相对形态显示，仓库外的按绝对形态显示；一律用正斜杠，Windows 上也不带反斜杠。

    只影响打印（shlex.join 不会因为反斜杠给路径加引号），执行的参数仍是解析后的绝对路径。
    """
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return resolved.as_posix()


def _command_line(argv: list[str]) -> str:
    display: list[str] = []
    for token in argv:
        if token in ("--out-dir", "--baseline", "--candidate", "--sleuth-root", "--pack-dir", "--tests-root"):
            display.append(token)
            continue
        if display and display[-1] in ("--out-dir", "--baseline", "--candidate", "--sleuth-root", "--pack-dir", "--tests-root"):
            display.append(_display_path(token))
        else:
            display.append(token)
    return f"python3 {_display_path(RUN_TASK_SCRIPT)} {shlex.join(display)}"


def _describe_selections(run: PlannedRun) -> str:
    parts = []
    for field_name in slicing.slice_fields(run.dataset):
        buckets = slicing.group_by_slice(run.slices, field_name, slicing.vocabulary_for(run.dataset, field_name))
        counts = ", ".join(f"{label}={len(cids)}" for label, cids in buckets.buckets.items()) or "无"
        if buckets.unmapped_values:
            counts += f"；unmapped={buckets.unmapped_values}"
        parts.append(f"{field_name}: {counts}")
    return "；".join(parts)


def _print_header(plan: Plan, out_stream: Any) -> None:
    print(
        f"SUITE={plan.suite_name} file={_display_path(plan.path)} mode={'dry-run' if plan.dry_run else 'run'} "
        f"runs={len(plan.runs)} pairs={len(plan.pairs)} budget={{{plan.budget_text}}} out_root={_display_path(plan.out_root)}",
        file=out_stream,
    )
    print("命令行按仓库相对路径显示；执行时用绝对路径。", file=out_stream)


def _print_plan(plan: Plan, out_stream: Any) -> None:
    """dry-run 把全部命令行、筛选结果与分桶一次打印；正式运行由执行循环逐条打印，不在这里重复。"""
    for idx, run in enumerate(plan.runs, 1):
        print(f"[{idx}/{len(plan.runs)}] run {run.name}（{run.dataset}，arm={run.arm}，backend={run.backend}）", file=out_stream)
        print(f"    {run.command}", file=out_stream)
        print(f"    cases={len(run.case_ids)}（{run.selection_note}）", file=out_stream)
        if run.case_ids:
            print(f"    分桶：{_describe_selections(run)}", file=out_stream)
    for idx, pair in enumerate(plan.pairs, 1):
        suffix = "，allow_different_runner=true" if pair.allow_different_runner else ""
        print(f"[{idx}/{len(plan.pairs)}] compare {pair.baseline}（基线）对 {pair.candidate}（候选）{suffix}", file=out_stream)
        print(f"    {pair.command}", file=out_stream)


# ---------------------------------------------------------------------------
# 执行、预算熔断与报表
# ---------------------------------------------------------------------------


def measurement_failed_rate(scored_cases: Mapping[str, list[dict[str, Any]]]) -> float | None:
    """逐题测量失败率：按正确性维度的记录（一题一条）数 measurement_failed；任务没有正确性维度时按任一维度失败算。
    没有逐题记录返回 None。"""
    if not scored_cases:
        return None
    use_correctness = any(s.get("dimension") == "correctness" for scores in scored_cases.values() for s in scores)
    failed = 0
    for scores in scored_cases.values():
        records = [s for s in scores if s.get("dimension") == "correctness"] if use_correctness else list(scores)
        if any(r.get("measurement") == "measurement_failed" for r in records):
            failed += 1
    return failed / len(scored_cases)


def _load_scored(run_dir: Path) -> dict[str, list[dict[str, Any]]]:
    path = run_dir / "dimension_scores.jsonl"
    if not path.is_file():
        return {}
    out: dict[str, list[dict[str, Any]]] = {}
    for rec in rt._read_jsonl(path):
        cid = rec.get("case_id")
        if cid is not None:
            out[str(cid)] = [s for s in (rec.get("scores") or []) if isinstance(s, dict)]
    return out


def _bucket_report(run: PlannedRun, scored: Mapping[str, list[dict[str, Any]]], fields: tuple[str, ...]) -> dict[str, Any]:
    by_slice: dict[str, Any] = {}
    for field_name in fields:
        vocab = slicing.vocabulary_for(run.dataset, field_name)
        buckets = slicing.group_by_slice(run.slices, field_name, vocab)
        bucket_payload: dict[str, Any] = {}
        for label, cids in buckets.buckets.items():
            bucket_payload[label] = {
                "n": len(cids),
                "cases": list(cids),
                "dimensions": rt._aggregate_dimensions({cid: scored[cid] for cid in cids if cid in scored}),
            }
        by_slice[field_name] = {
            "vocabulary": buckets.vocabulary,
            "buckets": bucket_payload,
            "unmapped_values": list(buckets.unmapped_values),
        }
    return by_slice


def build_report(plan: Plan, completed: Mapping[str, int], pair_results: list[dict[str, Any]]) -> dict[str, Any]:
    """分维度分桶报表：每次完成的运行按切片字段分桶，各维度分列，每个比例带分子与分母（复用 run_task._aggregate_dimensions）。"""
    runs_payload: dict[str, Any] = {}
    for run in plan.runs:
        if run.name not in completed:
            continue
        scored = _load_scored(run.out_dir)
        fields = plan.slice_by or slicing.slice_fields(run.dataset)
        runs_payload[run.name] = {
            "task_id": run.task_id,
            "dataset": run.dataset,
            "arm": run.arm,
            "backend": run.backend,
            "out_dir": str(run.out_dir),
            "exit_code": completed[run.name],
            "scored_cases": len(scored),
            "measurement_failed_rate": measurement_failed_rate(scored),
            "dimensions": rt._aggregate_dimensions(scored),
            "by_slice": _bucket_report(run, scored, tuple(f for f in fields if f in slicing.slice_fields(run.dataset))),
        }
    return {
        "suite": plan.suite_name,
        "file": str(plan.path),
        "budget": {"max_cases": plan.max_cases, "abort_on_measurement_failed_rate": plan.abort_rate},
        "small_sample_threshold": SMALL_SAMPLE_N,
        "runs": runs_payload,
        "compare_pairs": pair_results,
    }


def _format_dimension(dim: str, agg: Mapping[str, Any]) -> str:
    denominator = int(agg.get("denominator") or 0)
    note = f"，{SMALL_SAMPLE_NOTE}" if agg.get("small_sample") and denominator > 0 else ""
    if agg.get("rate") is not None:
        return f"{dim} {agg.get('successes')}/{denominator}（{agg['rate'] * 100:.1f}%）{note}"
    if denominator == 0:
        detail = [f"n={agg.get('n', 0)}"]
        if agg.get("not_applicable"):
            detail.append(f"不适用 {agg['not_applicable']}")
        if agg.get("not_recorded"):
            detail.append(f"未记录 {agg['not_recorded']}")
        if agg.get("measurement_failed"):
            detail.append(f"测量失败 {agg['measurement_failed']}")
        return f"{dim} 分母为 0，无数据（{'，'.join(detail)}）"
    mean = agg.get("mean")
    if mean is not None:
        return f"{dim} mean={mean} n={denominator}{note}"
    return f"{dim} n={denominator}（该维度不合成比例）"


def _print_report(report: Mapping[str, Any], out_stream: Any) -> None:
    print("== 分维度分桶报表（各维度分列，不合成总分）==", file=out_stream)
    for name, run_payload in report["runs"].items():
        print(
            f"run {name}（{run_payload['dataset']}，arm={run_payload['arm']}，{run_payload['scored_cases']} 题有评分记录，"
            f"measurement_failed_rate={_fmt_rate(run_payload['measurement_failed_rate'])}，out={_display_path(run_payload['out_dir'])}）",
            file=out_stream,
        )
        overall = "；".join(_format_dimension(dim, agg) for dim, agg in run_payload["dimensions"].items()) or "无评分记录"
        print(f"  整体：{overall}", file=out_stream)
        for field_name, field_payload in run_payload["by_slice"].items():
            print(f"  按 {field_name} 分桶：", file=out_stream)
            for label, bucket in field_payload["buckets"].items():
                dims = "；".join(_format_dimension(dim, agg) for dim, agg in bucket["dimensions"].items()) or "无评分记录"
                print(f"    {label}（{bucket['n']} 题）：{dims}", file=out_stream)
            unmapped = field_payload["unmapped_values"]
            print(f"    unmapped_values：{', '.join(unmapped) if unmapped else '无'}", file=out_stream)


def _fmt_rate(rate: float | None) -> str:
    return "无记录" if rate is None else f"{rate:.4f}"


def execute_plan(
    plan: Plan,
    *,
    executor: Executor,
    out_stream: Any = None,
    err_stream: Any = None,
) -> int:
    """按计划执行：先逐个 run，再逐个 compare，最后出报表。退出码：0 全部完成；2 某次运行或对照失败；3 预算熔断。

    流参数不给就用调用时的 `sys.stdout` / `sys.stderr`（不在默认参数里绑定，测试重定向后才拿得到）。
    """
    out_stream = sys.stdout if out_stream is None else out_stream
    err_stream = sys.stderr if err_stream is None else err_stream
    _print_header(plan, out_stream)
    if plan.dry_run:
        _print_plan(plan, out_stream)
        print("DRY_RUN_STATUS=PASS", file=out_stream)
        return 0
    completed: dict[str, int] = {}
    stopped: tuple[str, str] | None = None  # (状态, 原因)
    for idx, run in enumerate(plan.runs, 1):
        print(f"[{idx}/{len(plan.runs)}] run {run.name}：{run.command}", file=out_stream, flush=True)
        code = int(executor.run(run.argv))
        if code != 0:
            completed[run.name] = code
            stopped = ("FAILED", f"run={run.name} exit={code}；后续运行与对照不再执行")
            break
        completed[run.name] = 0
        rate = measurement_failed_rate(_load_scored(run.out_dir))
        print(f"    measurement_failed_rate={_fmt_rate(rate)}", file=out_stream)
        if plan.abort_rate is not None and rate is not None and rate > plan.abort_rate:
            stopped = ("ABORTED", f"run={run.name} measurement_failed_rate={rate:.4f} 超过 {plan.abort_rate}；后续运行与对照不再执行")
            break
    pair_results: list[dict[str, Any]] = []
    if stopped is None:
        for idx, pair in enumerate(plan.pairs, 1):
            print(f"[{idx}/{len(plan.pairs)}] compare {pair.baseline} 对 {pair.candidate}：{pair.command}", file=out_stream, flush=True)
            code = int(executor.compare(pair.argv))
            pair_results.append(
                {
                    "baseline": pair.baseline,
                    "candidate": pair.candidate,
                    "allow_different_runner": pair.allow_different_runner,
                    "exit_code": code,
                    "status": "ok" if code == 0 else "failed",
                }
            )
    report = build_report(plan, completed, pair_results)
    if completed:
        plan.out_root.mkdir(parents=True, exist_ok=True)
        report_path = plan.out_root / "suite_report.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        _print_report(report, out_stream)
        report_note = f" report={_display_path(report_path)}"
    else:
        report_note = ""
    if stopped is not None:
        print(f"SUITE_STATUS={stopped[0]} {stopped[1]}{report_note}", file=err_stream)
        return 3 if stopped[0] == "ABORTED" else 2
    pairs_ok = sum(1 for p in pair_results if p["status"] == "ok")
    if pair_results and pairs_ok < len(pair_results):
        print(f"SUITE_STATUS=COMPARE_FAILED pairs_ok={pairs_ok}/{len(pair_results)}{report_note}", file=err_stream)
        return 2
    print(f"SUITE_STATUS=DONE runs={len(completed)}/{len(plan.runs)} pairs_ok={pairs_ok}/{len(plan.pairs)}{report_note}", file=out_stream)
    return 0


def suite_command(args: argparse.Namespace, *, executor: Executor | None = None) -> int:
    """`run_task.py suite` 子命令入口。"""
    dry_run = bool(getattr(args, "dry_run", False))
    try:
        plan = plan_suite(args.suite_file, out_root=args.out_root, dry_run=dry_run)
    except SuiteError as exc:
        for err in exc.errors:
            print(f"ERROR: {err}", file=sys.stderr)
        if exc.structural:
            print("ERROR: 以上是结构层错误；选题、配对与输出目录的校验在结构修好后进行", file=sys.stderr)
        print("DRY_RUN_STATUS=FAIL" if dry_run else "SUITE_STATUS=FAIL", file=sys.stdout)
        return 2
    return execute_plan(plan, executor=executor or Executor())
