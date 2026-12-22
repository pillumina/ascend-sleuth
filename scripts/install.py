#!/usr/bin/env python3
"""install.py —— 一键安装 / 更新：把本检出接给本机 agent，自动装 DSH 插件，并当场体检。

什么时候用它：
  · 第一次用：clone 完（或由 install.sh / install.ps1 把仓 clone 好之后）跑一次；
  · 之后想更新：再跑一次即可——默认先 `git pull --ff-only`，工作区有改动时只提示、不拉。

它按顺序做五件事，每步的输出都直接打给你看（开工前先校验这里是 ascend-sleuth 检出、
本机有 git，不满足就以 2 退出）：
  1. 更新：`git pull --ff-only`（`--no-update` 跳过；工作区有改动只提示、不拉）；
  2. 使能：跑 `scripts/enable_agent_skills.py` 建项目级 skills 链接，再跑一次 `--check` 复核；
  3. 装 DSH 插件：检测到 DSH Desktop 且能定位当前 profile 时，按 `scripts/panel_status.js`
     的快检结果逐包补缺或换装落后的快照包（七个默认包，清单只有一份）；`--no-plugins` 跳过；
     检测不到 DSH、没有 Node 或没有可用安装通道时只提示、不让安装失败；
  4. 体检：跑 `scripts/doctor.py`，按它的退出码给一句话结论；
  5. 收尾：打印下一步——用 agent 打开哪个目录、已接好的 agent 各怎么打开、怎么更新。

它不做这些（各有理由，别顺手加）：
  · 不装任何 Python 包——doctor 只报不修，机器不联网时通常只能装离线 wheel；
  · 不碰其他 agent 的全局配置——enable 只建项目级链接；DSH 插件只写检测到的当前 profile；
  · 不自动重启 DSH——装完或更新后给一句重启提示，由人决定什么时候退出并重开；
  · 不 clone——clone 由 install.sh / install.ps1 负责，本脚本永远在检出内运行，路径按脚本位置算。

退出码：
  0  链接正常、DSH 插件无失败项、doctor 无阻断项
  1  有发现：skills 链接要处理、DSH 插件尝试安装却失败、doctor 有阻断项，或更新没成功
  2  用法或环境错误：不在 ascend-sleuth 检出里，或本机没有 git

用法：
  python3 scripts/install.py               # 安装或更新
  python3 scripts/install.py --no-update   # 只使能、装 DSH 插件与体检，不拉
  python3 scripts/install.py --no-doctor   # 跳过体检
  python3 scripts/install.py --no-plugins  # 跳过 DSH 插件这一步
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from _cli import fail, main_entry

REPO_DIR = Path(__file__).resolve().parent.parent
ENABLE = REPO_DIR / "scripts" / "enable_agent_skills.py"
DOCTOR = REPO_DIR / "scripts" / "doctor.py"
PANEL_STATUS = REPO_DIR / "scripts" / "panel_status.js"
PANEL_INSTALL = REPO_DIR / "scripts" / "panel_install.js"

# decide_update 的判定结果。判据是「本机 git 状态」，不是「目录里有没有东西」。
UPDATE_SKIP = "skip"                  # --no-update
UPDATE_NOT_GIT = "not-git"            # 没有 .git：同步与沉淀都没有出口
UPDATE_DIRTY = "dirty"                # 工作区有改动：只提示，不拉
UPDATE_NO_UPSTREAM = "no-upstream"    # 当前分支没有上游分支
UPDATE_PULL = "pull"

# plan_plugins 的逐包动作。口径与 skills/preload-panel/SKILL.md 的快检判路一致。
PLUGIN_KEEP = "keep"                  # 已装齐且与仓库一致，不动
PLUGIN_INSTALL = "install"            # 未装、登记不完整，或 link 指向别的检出目录
PLUGIN_SYNC = "sync"                  # 快照 / 按版本安装的包版本落后，需换装
PLUGIN_ENABLE = "enable"              # 快照 / 按版本已装且版本一致，只缺 bundles 登记
PLUGIN_BLOCKED = "blocked"            # 包状态读不出或仓库产物缺失，不自动动

# 安装通道
CHANNEL_CLI = "cli"                   # DSH Desktop 自带的 dsh 命令行（link 安装）
CHANNEL_HTTP = "http"                 # 运行中实例的 /api 接口（panel_install.js）
CHANNEL_NONE = "none"

# 面板快照包的 override 目录名形如 ".../dsh-sleuth-panels+0.8.18+aeec3209ba85/..."，
# 没有 generation 字段时从里面取实际加载版本（与 panel_status.js 的 versionFromOverride 同式）。
OVERRIDE_VERSION_RE = re.compile(r"\+v?(\d+\.\d+\.\d+[^+/\\]*)\+")


def git(*args: str) -> subprocess.CompletedProcess[str]:
    """在检出里跑一条只读或拉取的 git 命令，输出按 UTF-8 解。"""
    return subprocess.run(
        ["git", "-C", str(REPO_DIR), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )


def git_state() -> tuple[bool, bool, bool]:
    """(是否 git 检出, 工作区是否有改动, 当前分支是否有上游)。"""
    inside = git("rev-parse", "--is-inside-work-tree")
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        return False, False, False
    dirty = bool(git("status", "--porcelain").stdout.strip())
    upstream = git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}").returncode == 0
    return True, dirty, upstream


def decide_update(no_update: bool, is_git: bool, dirty: bool, has_upstream: bool) -> str:
    """该拿这检出怎么办。纯函数：git 状态由调用方给，判定只在这里。"""
    if no_update:
        return UPDATE_SKIP
    if not is_git:
        return UPDATE_NOT_GIT
    if dirty:
        return UPDATE_DIRTY
    if not has_upstream:
        return UPDATE_NO_UPSTREAM
    return UPDATE_PULL


def version_from_override(spec: str | None) -> str | None:
    """从快照 override 路径里取版本；取不到返回 None。"""
    if not isinstance(spec, str):
        return None
    match = OVERRIDE_VERSION_RE.search(spec)
    return match.group(1) if match else None


def same_path(one: str, other: Path | str) -> bool:
    """两个路径是否指向同一处（解开符号链接，Windows 忽略大小写）。"""
    try:
        return os.path.normcase(os.path.realpath(one)) == os.path.normcase(os.path.realpath(str(other)))
    except OSError:
        return False


def plan_plugins(report: dict, repo_dir: Path) -> list[dict]:
    """按 panel_status.js --json 的报告决定每个包做什么。纯函数。

    返回逐包条目：name、action、kind、package_dir、local_version、installed_version、reason。
    """
    plan: list[dict] = []
    for status in report.get("packages") or []:
        name = str(status.get("name", ""))
        repo = status.get("repo") or {}
        entry = {
            "name": name,
            "action": PLUGIN_KEEP,
            "kind": status.get("kind"),
            "package_dir": repo.get("dir"),
            "local_version": repo.get("version"),
            "installed_version": status.get("installedVersion") or version_from_override(status.get("override")),
            "reason": None,
        }
        if status.get("error"):
            entry["action"] = PLUGIN_BLOCKED
            entry["reason"] = f"读不到 profile 的 package.json（{status['error']}）"
            plan.append(entry)
            continue
        if not repo.get("dir"):
            entry["action"] = PLUGIN_BLOCKED
            entry["reason"] = "仓库里找不到这个包目录"
            plan.append(entry)
            continue
        if repo.get("missing"):
            entry["action"] = PLUGIN_BLOCKED
            entry["reason"] = "仓库产物缺：" + "、".join(repo["missing"])
            plan.append(entry)
            continue

        kind = status.get("kind")
        bundle = bool(status.get("bundle"))
        dependency = status.get("dependency")

        if kind == "link":
            link_target = dependency[len("link:"):] if isinstance(dependency, str) and dependency.startswith("link:") else None
            if bundle and link_target and same_path(link_target, repo_dir):
                entry["action"] = PLUGIN_KEEP
            else:
                entry["action"] = PLUGIN_INSTALL
                entry["reason"] = "link 指向别的目录" if link_target and not same_path(link_target, repo_dir) else "登记不完整"
        elif kind in ("快照", "版本"):
            if not entry["local_version"]:
                entry["action"] = PLUGIN_BLOCKED
                entry["reason"] = "读不到仓库包版本"
            elif not bundle:
                entry["action"] = PLUGIN_ENABLE
                entry["reason"] = "登记不完整（缺 dsh.profile.bundles）"
            elif entry["installed_version"] and entry["installed_version"] == entry["local_version"]:
                entry["action"] = PLUGIN_KEEP
            else:
                entry["action"] = PLUGIN_SYNC
                entry["reason"] = "版本落后"
        else:
            # 未登记（或快检没认出的形态）：按补装处理；登记不完整也走这里补。
            entry["action"] = PLUGIN_INSTALL
            if bundle:
                entry["reason"] = "登记不完整"
        plan.append(entry)
    return plan


def plugin_channel(report: dict) -> str:
    """本机可用的安装通道：自带命令行优先，其次运行中实例的 HTTP 接口。"""
    cli = report.get("cli") or {}
    if isinstance(cli.get("command"), str) and cli["command"] != "":
        return CHANNEL_CLI
    if report.get("webTarget"):
        return CHANNEL_HTTP
    return CHANNEL_NONE


def needs_cmd_shell(command: str, os_name: str | None = None) -> bool:
    """Windows 的 .cmd / .bat 要经 shell 启动；其它平台与可执行文件直接起。"""
    name = os.name if os_name is None else os_name
    return name == "nt" and str(command).lower().endswith((".cmd", ".bat"))


def build_plugin_tasks(
    plan: list[dict], report: dict, channel: str, node_exe: str,
) -> tuple[list[dict], list[dict], list[dict]]:
    """把逐包动作翻成要执行的命令；返回 (要跑的任务, 只能等运行中 DSH 的包, 没自动处理的包)。纯函数。

    - 补装（install）走 DSH 自带命令行（有的话）；没有命令行或只缺使能 / 要换装快照时走
      panel_install.js --spec <包目录>，它自己判已装、补使能或换装。
    - 快照的换装与使能只能经运行中实例的接口；只有命令行时这些包列为「等运行中 DSH」。
    """
    tasks: list[dict] = []
    deferred: list[dict] = []
    blocked: list[dict] = []
    cli = report.get("cli") or {}
    for entry in plan:
        action = entry.get("action")
        if action == PLUGIN_KEEP:
            continue
        if action == PLUGIN_BLOCKED:
            blocked.append(entry)
            continue
        package_dir = entry.get("package_dir")
        if not package_dir:
            blocked.append({**entry, "reason": entry.get("reason") or "找不到包目录"})
            continue
        if action == PLUGIN_INSTALL and channel == CHANNEL_CLI:
            tasks.append({
                "name": entry["name"],
                "route": CHANNEL_CLI,
                "command": cli["command"],
                "args": [
                    *(cli.get("prefixArgs") or []),
                    "plugin", "--profile", str(report.get("profile")), "add", str(package_dir),
                ],
                "shell": needs_cmd_shell(cli["command"]),
            })
        elif action == PLUGIN_INSTALL or report.get("webTarget"):
            if action not in (PLUGIN_INSTALL, PLUGIN_SYNC, PLUGIN_ENABLE):
                blocked.append(entry)
                continue
            tasks.append({
                "name": entry["name"],
                "route": CHANNEL_HTTP,
                "command": node_exe,
                "args": [str(PANEL_INSTALL), "--spec", str(package_dir)],
                "shell": False,
            })
        elif action in (PLUGIN_SYNC, PLUGIN_ENABLE):
            deferred.append(entry)
        else:
            blocked.append({**entry, "reason": entry.get("reason") or "不认识的动作"})
    return tasks, deferred, blocked


def describe_package_status(status: dict, repo_dir: Path) -> str:
    """把一个包的状态写成一行（安装摘要与复核用）。纯函数。"""
    name = str(status.get("name", ""))
    if status.get("error"):
        return f"{name}：读不到 profile 的 package.json（{status['error']}）"
    repo = status.get("repo") or {}
    local = repo.get("version")
    if not repo.get("dir"):
        return f"{name}：仓库里找不到这个包"
    if repo.get("missing"):
        return f"{name}：仓库产物缺 " + "、".join(repo["missing"])
    kind = status.get("kind")
    bundle = bool(status.get("bundle"))
    dependency = status.get("dependency")
    installed = status.get("installedVersion") or version_from_override(status.get("override"))
    if kind == "未登记":
        return f"{name}：登记不完整（bundles 里有，dependencies 里没有）" if bundle else f"{name}：未装"
    if not bundle:
        return f"{name}：登记不完整（缺 dsh.profile.bundles；已装 {installed or '？'}）"
    if kind == "link":
        target = dependency[len("link:"):] if isinstance(dependency, str) and dependency.startswith("link:") else None
        where = "本仓" if target and same_path(target, repo_dir) else "别的目录"
        return f"{name}：link 安装（指向{where}，仓库 {local or '？'}）"
    label = "快照安装" if kind == "快照" else "按版本安装"
    line = f"{name}：{label} {installed or '？'}"
    if local and installed and installed != local:
        line += f"（仓库 {local}，落后）"
    return line


def render_plugin_status(report: dict, repo_dir: Path) -> list[str]:
    """七个包的现状，逐包一行。纯函数。"""
    return [describe_package_status(status, repo_dir) for status in report.get("packages") or []]


def read_plugin_status(node_exe: str) -> tuple[int, dict | None, str]:
    """跑一次只读快检，返回 (退出码, 报告或 None, 失败说明)。"""
    try:
        proc = subprocess.run(
            [node_exe, str(PANEL_STATUS), "--json"], cwd=str(REPO_DIR),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
    except OSError as exc:
        return -1, None, f"启动快检失败：{exc}"
    detail = ""
    for line in (proc.stderr or "").splitlines():
        if line.strip():
            detail = line.strip()
            break
    if proc.returncode != 0:
        return proc.returncode, None, detail
    try:
        report = json.loads(proc.stdout or "")
    except json.JSONDecodeError:
        return -1, None, "快检输出不是 JSON"
    if not isinstance(report, dict):
        return -1, None, "快检输出不是对象"
    return 0, report, ""


def execute_plugin_task(task: dict, timeout: int = 600) -> tuple[int, str]:
    """跑一个插件任务，返回 (退出码, 合并后的输出)；起不来或超时都按失败返回，不抛。"""
    try:
        if task.get("shell"):
            # Windows 的 .cmd 要经 cmd.exe；list2cmdline 负责给带空格的路径加引号，
            # shell=True 时 Python 会把它交给 COMSPEC /c 解析。
            line = subprocess.list2cmdline([task["command"], *task["args"]])
            proc = subprocess.run(
                line, shell=True, cwd=str(REPO_DIR),
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
            )
        else:
            proc = subprocess.run(
                [task["command"], *task["args"]], cwd=str(REPO_DIR),
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
            )
    except subprocess.TimeoutExpired:
        return 1, f"超时（{timeout}s）：{' '.join([task['command'], *task['args']])}"
    except OSError as exc:
        return 1, f"启动失败：{exc}"
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def _print_output(text: str) -> None:
    for line in text.strip().splitlines():
        print("  " + line, flush=True)


def run_plugin_step(no_plugins: bool) -> dict:
    """自动安装并更新 DSH 插件。返回 {"findings": [...], "next_steps": [...]}。

    装不了（没 DSH、没 Node、没通道）只跳过并在下一步给补救，不算失败；
    实际尝试安装却失败、或装完复核仍有包没就绪，才记进 findings。
    """
    outcome: dict = {"findings": [], "next_steps": []}
    print()
    print("== 装 DSH 插件 ==", flush=True)
    if no_plugins:
        print("DSH 插件：按 --no-plugins 跳过", flush=True)
        return outcome

    node_exe = shutil.which("node")
    if node_exe is None:
        print("DSH 插件：本机没有 Node，跳过（面板安装脚本要用它）", flush=True)
        outcome["next_steps"] += [
            "DSH 插件未装：本机没有 Node（面板安装脚本要用它）；装好后重跑 python3 scripts/install.py",
            "或在 DSH 会话里调用 /preload-panel 按现状装",
        ]
        return outcome

    rc, report, detail = read_plugin_status(node_exe)
    if rc != 0 or report is None:
        if rc == 2:
            reason = detail or "找不到 DSH_HOME 或定不到当前 profile"
            short = reason.split("（", 1)[0]
            print(f"DSH 插件：跳过——{reason}", flush=True)
            outcome["next_steps"] += [
                f"DSH 插件未装：{short}；先打开一次 DSH Desktop 建好 profile，再重跑 python3 scripts/install.py",
                "或在 DSH 会话里调用 /preload-panel 按现状装",
            ]
        else:
            reason = detail or "快检没给出结果"
            print(f"DSH 插件：跳过——现状快检失败（退出码 {rc}）：{reason}", flush=True)
            outcome["next_steps"] += [
                f"DSH 插件状态没查成（{reason}）；看上面快检的报错，处理好后重跑 python3 scripts/install.py",
                "或在 DSH 会话里调用 /preload-panel 按现状装",
            ]
        return outcome

    profile = report.get("profile")
    plan = plan_plugins(report, REPO_DIR)
    actionable = [entry for entry in plan if entry["action"] != PLUGIN_KEEP]
    if not actionable:
        print(f"DSH 插件：七个包已装齐且与仓库一致（profile: {profile}）", flush=True)
        for line in render_plugin_status(report, REPO_DIR):
            print("  " + line, flush=True)
        if any(entry.get("kind") == "link" for entry in plan):
            outcome["next_steps"].append("重启 DSH 加载最新插件代码：完全退出并重开 DSH Desktop（link 安装随仓库更新，不用重装）")
        return outcome

    channel = plugin_channel(report)
    if channel == CHANNEL_NONE:
        names = "、".join(entry["name"] for entry in actionable)
        print(f"DSH 插件：跳过——找不到 DSH 命令行，也没有运行中实例的地址与 token（待处理：{names}）", flush=True)
        for line in render_plugin_status(report, REPO_DIR):
            print("  " + line, flush=True)
        outcome["next_steps"].append(
            f"DSH 插件未装齐（{names}）：找不到 DSH 命令行，也没有运行中实例的地址与 token；"
            "在 DSH 侧栏「插件」页粘贴本仓 dsh-plugins/ 下的包目录，或在 DSH 会话里调用 /preload-panel"
        )
        return outcome

    tasks, deferred, blocked = build_plugin_tasks(plan, report, channel, node_exe)
    route_label = "DSH 自带命令行（link 安装）" if channel == CHANNEL_CLI else "运行中实例的 HTTP 接口"
    if tasks:
        print(f"安装通道：{route_label}（profile: {profile}）", flush=True)
    for entry in blocked:
        print(f"  跳过 {entry['name']}：{entry.get('reason') or '未自动处理'}", flush=True)
    for entry in deferred:
        print(f"  {entry['name']}：{entry.get('reason') or '版本落后'}，需要运行中的 DSH 才能换装", flush=True)

    attempted: list[str] = []
    succeeded: list[str] = []
    failed: list[str] = []
    for task in tasks:
        attempted.append(task["name"])
        print(f"  {task['name']}：{task['route']} 通道安装 / 更新", flush=True)
        code, text = execute_plugin_task(task)
        if text.strip():
            _print_output(text)
        if code == 0:
            succeeded.append(task["name"])
        else:
            failed.append(task["name"])
            print(f"  {task['name']}：失败（退出码 {code}）", flush=True)

    final_report = report
    if tasks:
        post_rc, post_report, post_detail = read_plugin_status(node_exe)
        if post_rc != 0 or post_report is None:
            reason = post_detail or "快检没给出结果"
            print(f"DSH 插件：装完复核失败——{reason}", flush=True)
            outcome["findings"].append(f"DSH 插件装完复核没跑成（{reason}）；按上面输出处理后重跑 python3 scripts/install.py")
        else:
            final_report = post_report
            print(f"装完复核（profile: {post_report.get('profile')}）：", flush=True)
            for line in render_plugin_status(post_report, REPO_DIR):
                print("  " + line, flush=True)
            post_plan = {entry["name"]: entry for entry in plan_plugins(post_report, REPO_DIR)}
            still = [
                name for name in attempted
                if name not in failed and name in post_plan
                and post_plan[name]["action"] not in (PLUGIN_KEEP, PLUGIN_BLOCKED)
            ]
            if still:
                outcome["findings"].append(
                    "DSH 插件复核未通过：" + "、".join(still) + " 仍是未就绪状态；看上面快检输出后处理"
                )

    if failed:
        outcome["findings"].append(
            "DSH 插件安装失败：" + "、".join(failed) + "；按上面输出处理后重跑 python3 scripts/install.py"
        )
    if deferred:
        names = "、".join(entry["name"] for entry in deferred)
        outcome["next_steps"].append(
            f"快照安装的包要更新需要运行中的 DSH：保持 DSH Desktop 开着再重跑 python3 scripts/install.py，"
            f"或在侧栏「插件」页更新（待处理：{names}）"
        )
    if blocked:
        details = "；".join(f"{entry['name']}：{entry.get('reason') or '未自动处理'}" for entry in blocked)
        outcome["next_steps"].append(
            f"DSH 插件有 {len(blocked)} 个包没自动处理（{details}）；按上面说明处理后重跑 python3 scripts/install.py"
        )

    final_plan = plan_plugins(final_report, REPO_DIR)
    has_link = any(entry.get("kind") == "link" for entry in final_plan)
    if succeeded or has_link:
        outcome["next_steps"].append("重启 DSH 后加载新插件：完全退出并重开 DSH Desktop（只关窗口不算）")
    return outcome


def summarize(
    enable_rc: int, check_rc: int, doctor_rc: int | None, update_failed: bool,
    plugin_findings: list[str] | None = None,
) -> tuple[int, list[str]]:
    """把各步的退出码与发现归成 (退出码, 要处理的事)。纯函数。

    doctor 的退出码按它自己的约定读：0 无阻断、2 有阻断项、3 不在检出里、4 参数错。
    DSH 插件没条件装是跳过提示、不算发现；尝试了却失败或复核不过才由调用方传进来。
    """
    findings: list[str] = []
    if update_failed:
        findings.append("更新没成功：知识库停在上一次拉到的版本，原因见上面 git 的报错")
    if enable_rc != 0:
        findings.append("有 agent 的 skills 目录需要处理：按上面 enable 的每行提示处理后重跑")
    if check_rc != 0:
        findings.append("复核（enable --check）未通过：skills 链接不是全部正常")
    if plugin_findings:
        findings.extend(plugin_findings)
    if doctor_rc == 2:
        findings.append("体检有阻断项：按上面每项的「修：」处理后重跑")
    elif doctor_rc == 3:
        findings.append("体检判定这里不是 ascend-sleuth 检出（退出码 3）")
    elif doctor_rc not in (None, 0):
        findings.append(f"体检以 {doctor_rc} 退出：按它的输出处理")
    return (1 if findings else 0), findings


def headline(doctor_rc: int | None, findings: list[str]) -> str:
    """收尾那一行。体检被跳过时不能说「体检无阻断项」——那句是结论，不是客套。"""
    if findings:
        return f"有 {len(findings)} 项要处理："
    if doctor_rc is None:
        return "安装完成：skills 链接正常（体检按 --no-doctor 跳过）。"
    return "安装完成：skills 链接正常，体检无阻断项。"


# agent 名与 `scripts/enable_agent_skills.py` 的 AGENTS 表一致；打开方式只说「在这个目录里启动」
# 或「用应用打开这个目录」，不写各家 CLI 的具体参数——那部分没有在本仓验证过。
AGENT_HINTS = {
    "DeepSeek Harness": "用 DSH 打开这个目录（Desktop 版在界面里打开该文件夹）",
    "Claude Code": "在这个目录里启动 claude",
    "Cursor": "用 cursor 打开这个目录",
    "Trae": "用 trae 打开这个目录",
    "CodeBuddy": "用 codebuddy 打开这个目录",
    "Codex": "在这个目录里启动 codex",
    "MiniMax Code": "在这个目录里启动 mcode",
}
LINKED_RE = re.compile(r"^\[(?P<label>[^\]]+)\]\s*✅")


def parse_linked_agents(text: str) -> list[str]:
    """从 `enable --check` 的输出里读出链接正常的 agent，按出现顺序、不重复。

    判据只认行首的 `[名字] ✅`；`[跳过] …` 那些行没有 ✅，自然落选。
    """
    found: list[str] = []
    for line in text.splitlines():
        match = LINKED_RE.match(line.strip())
        if match and match.group("label") not in found:
            found.append(match.group("label"))
    return found


def next_steps(repo: Path, agents: list[str], plugin_steps: list[str] | None = None) -> list[str]:
    """装完该做什么。skills 链接是项目级的，会话必须在这个目录里开。"""
    steps = [
        "skills 是项目级的，不是全局安装：agent 只有在这个目录里开的会话才看得到",
        f"用 agent 打开这个目录：{repo}",
    ]
    steps += [f"{label}：{AGENT_HINTS[label]}" for label in agents if label in AGENT_HINTS]
    if plugin_steps:
        steps += plugin_steps
    steps.append("在会话里调用 /diagnose，把症状、框架版本与日志片段贴给它")
    steps.append("更新：再跑一次 python3 scripts/install.py")
    return steps


def run_step(title: str, cmd: list[str], capture: bool = False) -> tuple[int, str]:
    """跑一步并把它的输出打给用户；返回 (退出码, 捕获到的 stdout)。

    默认让子进程继承 stdio（不捕获、不解码）；`capture=True` 时自己钉 UTF-8 解码，
    给需要读输出的那一步用。
    """
    print()
    # flush：子进程直接写终端，这里不刷的话步骤标题会排到子进程输出后面。
    print(f"== {title} ==", flush=True)
    if not capture:
        return subprocess.run(cmd, cwd=str(REPO_DIR)).returncode, ""
    proc = subprocess.run(
        cmd, cwd=str(REPO_DIR),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.stdout:
        print(proc.stdout.rstrip(), flush=True)
    if proc.stderr:
        print(proc.stderr.rstrip(), file=sys.stderr, flush=True)
    return proc.returncode, proc.stdout


def run_update(no_update: bool) -> bool:
    """按判定结果更新；返回「该更新却没成功」。更新失败不阻断安装，但算一项发现。"""
    if no_update:
        decision = UPDATE_SKIP
    else:
        is_git, dirty, upstream = git_state()
        decision = decide_update(no_update, is_git, dirty, upstream)

    if decision == UPDATE_SKIP:
        print("更新：按 --no-update 跳过")
        return False
    if decision == UPDATE_NOT_GIT:
        print("更新：这里不是 git 检出，跳过（没有 .git 就没有知识库同步与沉淀的出口）")
        return False
    if decision == UPDATE_DIRTY:
        print("更新：工作区有未提交的改动，只提示不拉；提交或 stash 后重跑即可更新")
        return False
    if decision == UPDATE_NO_UPSTREAM:
        print("更新：当前分支没有上游分支，跳过")
        return False

    print("更新：git pull --ff-only")
    proc = git("pull", "--ff-only")
    if proc.stdout.strip():
        print(proc.stdout.rstrip())
    if proc.returncode != 0:
        print(proc.stderr.strip() or "git pull 失败", file=sys.stderr)
        return True
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="把本检出接给本机 agent（建项目级 skills 链接）、自动装 DSH 插件并当场体检；重复执行即更新。",
    )
    parser.add_argument("--no-update", action="store_true", help="不 git pull，只做使能、装 DSH 插件与体检")
    parser.add_argument("--no-doctor", action="store_true", help="跳过 doctor 体检")
    parser.add_argument("--no-plugins", action="store_true", help="跳过 DSH 插件这一步")
    args = parser.parse_args(argv)

    if not (ENABLE.is_file() and DOCTOR.is_file() and (REPO_DIR / "skills").is_dir()):
        return fail(
            f"这里不是 ascend-sleuth 检出：{REPO_DIR} 下缺 skills/ 或 scripts/enable_agent_skills.py",
            2,
        )
    if shutil.which("git") is None:
        return fail("本机没有 git：知识库同步与沉淀都要它，先装 git 再重跑", 2)

    print(f"检出：{REPO_DIR}")
    update_failed = run_update(args.no_update)
    enable_rc, _ = run_step("使能 skills 链接", [sys.executable, str(ENABLE)])
    check_rc, check_out = run_step(
        "复核 skills 链接", [sys.executable, str(ENABLE), "--check"], capture=True,
    )
    plugin = run_plugin_step(args.no_plugins)
    doctor_rc = None
    if not args.no_doctor:
        doctor_rc, _ = run_step("本机体检", [sys.executable, str(DOCTOR)])

    code, findings = summarize(enable_rc, check_rc, doctor_rc, update_failed, plugin["findings"])
    print()
    print(headline(doctor_rc, findings))
    for item in findings:
        print(f"- {item}")
    print("下一步：")
    for line in next_steps(REPO_DIR, parse_linked_agents(check_out), plugin["next_steps"]):
        print(f"- {line}")
    return code


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
