#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rsi_workspace.py —— RSI 实验工作区的命令行与本地服务。

用法：
  python3 scripts/rsi_workspace.py serve [--host 127.0.0.1] [--port 8765]
  python3 scripts/rsi_workspace.py bootstrap --json
  python3 scripts/rsi_workspace.py effective --algorithm gepa --target skill --json
  python3 scripts/rsi_workspace.py materials --draft-file draft.json --json
  python3 scripts/rsi_workspace.py inspect --samples '{"eval":["..."]}' --json
  python3 scripts/rsi_workspace.py package --draft-file draft.json --json
  python3 scripts/rsi_workspace.py record --file results.json --json
  python3 scripts/rsi_workspace.py experiments --json
  python3 scripts/rsi_workspace.py compare --ids E-…,E-… --goal param --json
  python3 scripts/rsi_workspace.py draft --from E-… --out draft.json

``--root`` 指代码与配置所在的检出；``--base`` 指运行时目录（默认锚到同一克隆的
主检出，与 traces/ 的语义一致）。工作区不执行命令，只读数据、写受控文件。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli import main_entry  # noqa: E402

from evolve.workspace import Workspace, WorkspaceError  # noqa: E402
from evolve.workspace import api  # noqa: E402
from evolve.workspace import config as config_mod  # noqa: E402
from evolve.workspace import compare as compare_mod  # noqa: E402
from evolve.workspace import dataset as dataset_mod  # noqa: E402
from evolve.workspace import materials as materials_mod  # noqa: E402
from evolve.workspace import package as package_mod  # noqa: E402
from evolve.workspace import package_lifecycle as lifecycle_mod  # noqa: E402
from evolve.workspace import package_migrate as migrate_mod  # noqa: E402
from evolve.workspace import protocol as protocol_mod  # noqa: E402
from evolve.workspace import seeds as seeds_mod  # noqa: E402
from evolve.workspace import changes as changes_mod  # noqa: E402
from evolve.workspace import delivery as delivery_mod  # noqa: E402
from rsi_workspace_server import serve  # noqa: E402


def _load_object(value: str, name: str) -> dict:
    if not value:
        return {}
    path = Path(value)
    try:
        text = path.read_text(encoding="utf-8") if path.is_file() else value
        data = json.loads(text)
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkspaceError("E_ARGS", f"{name} 必须是 JSON 对象或 JSON 文件路径：{exc}")
    if not isinstance(data, dict):
        raise WorkspaceError("E_ARGS", f"{name} 必须是 JSON 对象")
    return data


def _print(data, as_json: bool) -> int:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(data, ensure_ascii=False))
    return 0


def cmd_serve(args) -> int:
    ws = Workspace(args.root, args.base)
    serve(ws, host=args.host, port=args.port)
    return 0


def cmd_bootstrap(args) -> int:
    return _print(api.api_bootstrap(Workspace(args.root, args.base)), True)


def cmd_global_config(args) -> int:
    ws = Workspace(args.root, args.base)
    if args.validate_file:
        text = Path(args.validate_file).read_text(encoding="utf-8")
        return _print(config_mod.validate_global_text(ws, text), True)
    return _print(config_mod.global_config(ws), True)


def cmd_algorithm_config(args) -> int:
    ws = Workspace(args.root, args.base)
    return _print(config_mod.algorithm_config(ws, args.algorithm, args.recipe or ""), True)


def cmd_effective(args) -> int:
    ws = Workspace(args.root, args.base)
    result = config_mod.effective_config(
        ws, args.algorithm, override=_load_object(args.override, "--override"),
        recipe=args.recipe or "", target=args.target or "", component=args.component or "")
    return _print(result, True)


def cmd_materials(args) -> int:
    ws = Workspace(args.root, args.base)
    draft = _load_object(args.draft_file, "--draft-file") if args.draft_file else {}
    if args.algorithm:
        draft["algorithm"] = args.algorithm
    if args.target:
        draft["target"] = args.target
    result = api.api_materials(ws, draft)
    return _print(result, True)


def cmd_inspect(args) -> int:
    ws = Workspace(args.root, args.base)
    selection = _load_object(args.samples, "--samples")
    return _print(dataset_mod.inspect_dataset(ws, selection, target=args.target or "",
                                              algorithm=args.algorithm or ""), True)


def cmd_protocol(args) -> int:
    ws = Workspace(args.root, args.base)
    draft = _load_object(args.draft_file, "--draft-file") if args.draft_file else {}
    payload = {
        "algorithm": args.algorithm or draft.get("algorithm"),
        "target": args.target or draft.get("target"),
        "component": args.component or draft.get("component"),
        "recipe": args.recipe or draft.get("recipe"),
        "goal": draft.get("goal"),
        "samples": draft.get("samples"),
        "override": draft.get("override"),
    }
    return _print(api.api_protocol(ws, payload), True)


def cmd_package(args) -> int:
    ws = Workspace(args.root, args.base)
    draft = _load_object(args.draft_file, "--draft-file")
    return _print(package_mod.build_package(ws, draft), True)


def cmd_packages(args) -> int:
    ws = Workspace(args.root, args.base)
    action = args.action
    if action == "list":
        return _print(lifecycle_mod.scan_packages(ws), True)
    if not args.id and action != "import":
        raise WorkspaceError("E_ARGS", "该动作需要 --id")
    if action == "detail":
        return _print(lifecycle_mod.package_detail(ws, args.id), True)
    if action == "restore":
        return _print(lifecycle_mod.restore_draft(ws, args.id), True)
    if action == "rerun":
        return _print(lifecycle_mod.rerun_plan(ws, args.id), True)
    if action == "derive":
        changes = _load_object(args.changes, "--changes") if args.changes else {}
        return _print(lifecycle_mod.build_derived(ws, args.id, changes), True)
    if action == "export":
        return _print(lifecycle_mod.export_package(ws, args.id, args.path), True)
    if action == "import":
        return _print(lifecycle_mod.import_package(ws, args.path), True)
    if action == "import-dir":
        return _print(lifecycle_mod.import_directory(ws, args.path), True)
    if action == "migrate":
        return _print(migrate_mod.migrate(ws, args.id, apply=args.apply), True)
    raise WorkspaceError("E_ARGS", f"未知 packages 动作：{action}")


def cmd_record(args) -> int:
    ws = Workspace(args.root, args.base)
    payload = _load_object(args.file, "--file")
    return _print(package_mod.record_result(
        ws, payload, origin=args.origin, package_id=args.package or "",
        evidence=args.evidence or "",
        candidate_source=(_load_object(args.candidate_source, "--candidate-source")
                          if getattr(args, "candidate_source", None) else None)), True)


def cmd_experiments(args) -> int:
    ws = Workspace(args.root, args.base)
    if args.id:
        return _print(compare_mod.experiment_detail(ws, args.id), True)
    return _print(compare_mod.list_experiments(ws), True)


def cmd_compare(args) -> int:
    ws = Workspace(args.root, args.base)
    keys = [item.strip() for item in args.ids.split(",") if item.strip()]
    return _print(compare_mod.compare(ws, keys, goal_variable=args.goal or ""), True)


def cmd_changes(args) -> int:
    ws = Workspace(args.root, args.base)
    if args.node:
        if args.diff:
            return _print(changes_mod.diff_view(
                ws, args.node, against=args.against, mode=args.mode,
                experiment_id=args.experiment or ""), True)
        return _print(changes_mod.node_detail(ws, args.node,
                                              args.experiment or ""), True)
    return _print(changes_mod.build_view(ws, args.experiment or ""), True)


def cmd_delivery(args) -> int:
    ws = Workspace(args.root, args.base)
    if args.action == "link":
        return _print(delivery_mod.link_delivery(
            ws, args.node, args.repo, int(args.number),
            experiment_id=args.experiment or ""), True)
    if args.action == "refresh":
        return _print(delivery_mod.refresh_delivery(
            ws, args.node, fetch_contents=not args.no_contents), True)
    return _print(delivery_mod.delivery_for(ws, args.node), True)


def cmd_draft(args) -> int:
    ws = Workspace(args.root, args.base)
    draft = compare_mod.draft_from_experiment(ws, args.from_id)
    if args.out:
        Path(args.out).write_text(json.dumps(draft, ensure_ascii=False, indent=2) + "\n",
                                  encoding="utf-8")
        print(args.out)
        return 0
    return _print(draft, True)


def cmd_seeds(args) -> int:
    ws = Workspace(args.root, args.base)
    if args.kind == "files":
        return _print({"files": seeds_mod.list_target_files(ws, args.target or "")}, True)
    if args.kind == "candidates":
        return _print({"candidates": seeds_mod.list_candidates(ws)}, True)
    spec = _load_object(args.seed, "--seed")
    return _print(seeds_mod.inspect_seed(ws, spec), True)


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--root", default=".", help="检出根（默认当前目录）")
    parser.add_argument("--base", default=None,
                        help="运行时目录（默认锚到同一克隆的主检出 .s2-replay/evolve）")


def cmd_run(args):
    from evolve.workspace.execution import execute
    return _print(execute(Workspace(args.root, args.base), args.package or "", args.run or "", args.driver), args.json)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="RSI 实验工作区")
    common = argparse.ArgumentParser(add_help=False)
    _common(common)
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="执行冻结包的显式功能驱动", parents=[common])
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("--package")
    source.add_argument("--run")
    run.add_argument("--driver", choices=["functional"], required=True)
    run.add_argument("--json", action="store_true", help="输出完整 JSON 运行证据")
    run.set_defaults(func=cmd_run)

    serve_p = sub.add_parser("serve", help="启动本地工作台", parents=[common])
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--port", type=int, default=8765)
    serve_p.set_defaults(func=cmd_serve)

    boot = sub.add_parser("bootstrap", help="算法、目标、样本与配置总览", parents=[common])
    boot.set_defaults(func=cmd_bootstrap)

    gcfg = sub.add_parser("config", help="全局配置", parents=[common])
    gcfg.add_argument("--validate-file", default=None, help="校验一份 YAML 文件")
    gcfg.set_defaults(func=cmd_global_config)

    acfg = sub.add_parser("algorithm-config", help="算法 recipe 原文", parents=[common])
    acfg.add_argument("--algorithm", required=True)
    acfg.add_argument("--recipe", default=None)
    acfg.set_defaults(func=cmd_algorithm_config)

    eff = sub.add_parser("effective", help="生效配置与来源", parents=[common])
    eff.add_argument("--algorithm", required=True)
    eff.add_argument("--recipe", default=None)
    eff.add_argument("--target", default=None)
    eff.add_argument("--component", default=None)
    eff.add_argument("--override", default=None, help="JSON 对象或文件")
    eff.set_defaults(func=cmd_effective)

    mats = sub.add_parser("materials", help="材料状态", parents=[common])
    mats.add_argument("--algorithm", default=None)
    mats.add_argument("--target", default=None)
    mats.add_argument("--draft-file", default=None)
    mats.set_defaults(func=cmd_materials)

    insp = sub.add_parser("inspect", help="样本检查", parents=[common])
    insp.add_argument("--samples", required=True, help='JSON，如 {"eval":["a"]}')
    insp.add_argument("--target", default=None)
    insp.add_argument("--algorithm", default=None)
    insp.set_defaults(func=cmd_inspect)

    proto = sub.add_parser("protocol", help="实验约束", parents=[common])
    proto.add_argument("--draft-file", default=None)
    proto.add_argument("--algorithm", default=None)
    proto.add_argument("--target", default=None)
    proto.add_argument("--component", default=None)
    proto.add_argument("--recipe", default=None)
    proto.set_defaults(func=cmd_protocol)

    pkg = sub.add_parser("package", help="生成执行包", parents=[common])
    pkg.add_argument("--draft-file", required=True)
    pkg.set_defaults(func=cmd_package)

    pkgs = sub.add_parser("packages", help="执行包生命周期：扫描/恢复/派生/重跑/导入导出",
                          parents=[common])
    pkgs.add_argument("action", choices=["list", "detail", "restore", "rerun",
                                         "derive", "export", "import", "import-dir", "migrate"])
    pkgs.add_argument("--id", default=None)
    pkgs.add_argument("--apply", action="store_true", help="迁移默认 dry-run；显式确认才写新包")
    pkgs.add_argument("--changes", default=None, help="派生变量 JSON 文件")
    pkgs.add_argument("--path", default=None, help="导出 zip / 导入 zip")
    pkgs.set_defaults(func=cmd_packages)

    rec = sub.add_parser("record", help="把结果写回 RSIStore", parents=[common])
    rec.add_argument("--file", required=True)
    rec.add_argument("--origin", required=True,
                     choices=["execution", "manual", "import", "probe"],
                     help="记录来源：执行包运行 / 人工补录 / 历史导入 / 离线探针")
    rec.add_argument("--package", default=None,
                     help="origin=execution 时的执行包 id（运行时目录里必须存在）")
    rec.add_argument("--evidence", default="",
                     help="manual/import/probe 的证据说明；execution 可留空")
    rec.add_argument("--candidate-source", default=None,
                     help="候选来源绑定 JSON：run/arm/nativeKind/nativeId/diffDigest")
    rec.set_defaults(func=cmd_record)

    exps = sub.add_parser("experiments", help="实验列表或明细", parents=[common])
    exps.add_argument("--id", default=None)
    exps.set_defaults(func=cmd_experiments)

    cmp_p = sub.add_parser("compare", help="比较多个实验", parents=[common])
    cmp_p.add_argument("--ids", required=True, help="逗号分隔的事件或实验 id")
    cmp_p.add_argument("--goal", default="", choices=["", "algorithm", "param", "ablation"])
    cmp_p.set_defaults(func=cmd_compare)

    drf = sub.add_parser("draft", help="从历史实验生成草稿", parents=[common])
    drf.add_argument("--from", dest="from_id", required=True)
    drf.add_argument("--out", default=None)
    drf.set_defaults(func=cmd_draft)

    seed_p = sub.add_parser("seed", help="种子候选：文件、历史候选、内容检查", parents=[common])
    seed_p.add_argument("--kind", required=True, choices=["files", "candidates", "inspect"])
    seed_p.add_argument("--target", default=None)
    seed_p.add_argument("--seed", default="{}", help="inspect 的 JSON")
    seed_p.set_defaults(func=cmd_seeds)

    ch = sub.add_parser("changes", help="候选节点、详情与 Diff", parents=[common])
    ch.add_argument("--experiment", default=None)
    ch.add_argument("--node", default=None)
    ch.add_argument("--diff", action="store_true")
    ch.add_argument("--against", default="parent", choices=["parent", "seed", "recorded"])
    ch.add_argument("--mode", default="unified", choices=["unified", "side"])
    ch.set_defaults(func=cmd_changes)

    dl = sub.add_parser("delivery", help="显式 PR 关联与只读状态", parents=[common])
    dl.add_argument("action", choices=["show", "link", "refresh"])
    dl.add_argument("--node", required=True)
    dl.add_argument("--repo", default=None)
    dl.add_argument("--number", default=None)
    dl.add_argument("--experiment", default=None)
    dl.add_argument("--no-contents", action="store_true")
    dl.set_defaults(func=cmd_delivery)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except WorkspaceError as exc:
        print(f"error: [{exc.code}] {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
