#!/usr/bin/env python3
"""install.py —— 一键安装 / 更新：把本检出接给本机 agent，自动装 DSH 插件，并当场体检。

什么时候用它：
  · 第一次用：clone 完（或由 install.sh / install.ps1 把仓 clone 好之后）跑一次；
  · 之后想更新：再跑一次即可——默认先 `git pull --ff-only`，工作区有改动时只提示、不拉。

它按顺序做五件事，每步的输出都直接打给你看（开工前先校验这里是 ascend-sleuth 检出、
本机有 git，不满足就以 2 退出）：
  1. 更新：`git pull --ff-only`（`--no-update` 跳过；工作区有改动只提示、不拉）；
  2. 使能：跑 `scripts/enable_agent_skills.py` 建项目级 skills 链接，再跑一次 `--check` 复核；
  3. 装 DSH 插件：检测到 DSH Desktop 且能定位当前 profile 时，调 `scripts/plugins_sync.py`
     （知识库页按钮也用它）逐包补缺、换装落后快照、补 bundles 登记；`--no-plugins` 跳过；
     检测不到 DSH、没有 Node 或没有可用安装通道时只提示、不让安装失败；
  4. 体检：跑 `scripts/doctor.py`，按它的退出码给一句话结论；
  5. 收尾：打印下一步——用 agent 打开哪个目录、已接好的 agent 各怎么打开、怎么更新。

它不做这些（各有理由，别顺手加）：
  · 不装任何 Python 包——doctor 只报不修，机器不联网时通常只能装离线 wheel；
  · 不碰其他 agent 的全局配置——enable 只建项目级链接；DSH 插件只写检测到的当前 profile；
  · 不自动重启 DSH——按实际信号提示刷新页面或重启 DSH，由人决定什么时候退出并重开；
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
import re
import shutil
import subprocess
import sys
from pathlib import Path

from _cli import fail, main_entry
from plugins_sync import (
    CHANNEL_CLI,
    CHANNEL_HTTP,
    CHANNEL_NONE,
    PLUGIN_BLOCKED,
    PLUGIN_ENABLE,
    PLUGIN_INSTALL,
    PLUGIN_KEEP,
    PLUGIN_SYNC,
    apply_plugins,
    build_plugin_tasks,
    describe_package_status,
    execute_plugin_task,
    needs_cmd_shell,
    plan_plugins,
    plugin_channel,
    read_plugin_status,
    render_plugin_status,
    same_path,
    status_lines,
    version_from_override,
)

REPO_DIR = Path(__file__).resolve().parent.parent
ENABLE = REPO_DIR / "scripts" / "enable_agent_skills.py"
DOCTOR = REPO_DIR / "scripts" / "doctor.py"

UPDATE_SKIP = "skip"
UPDATE_NOT_GIT = "not-git"
UPDATE_DIRTY = "dirty"
UPDATE_NO_UPSTREAM = "no-upstream"
UPDATE_PULL = "pull"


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


def _print_output(text: str) -> None:
    for line in text.strip().splitlines():
        print("  " + line, flush=True)


def run_plugin_step(no_plugins: bool) -> dict:
    """自动安装 / 更新 DSH 插件。返回 {"findings": [...], "next_steps": [...]}。

    执行与判定在 `scripts/plugins_sync.py`（知识库页的按钮也调它，只有一份规则）。
    """
    outcome: dict = {"findings": [], "next_steps": []}
    print()
    print("== 装 DSH 插件 ==", flush=True)
    if no_plugins:
        print("DSH 插件：按 --no-plugins 跳过", flush=True)
        return outcome

    node_exe = shutil.which("node")
    result = apply_plugins(REPO_DIR, node_exe, write_marker=False)
    state = result.get("state")
    status = result.get("status") or {}

    if state == "no-node":
        print("未找到 Node.js，已跳过 DSH 插件安装。需要面板时，请先安装 Node.js 再重试。", flush=True)
        outcome["next_steps"] += [
            "DSH 插件未装：本机没有 Node（面板安装脚本要用它）；装好后重跑 python3 scripts/install.py",
            "或在 DSH 会话里调用 /preload-panel 按现状装",
        ]
        return outcome
    if state == "no-dsh":
        reason = result.get("reason") or "找不到 DSH_HOME 或定不到当前 profile"
        print(f"DSH 插件：跳过——{result.get('detail') or reason}", flush=True)
        outcome["next_steps"] += [
            f"DSH 插件未装：{reason}；先打开一次 DSH Desktop 建好 profile，再重跑 python3 scripts/install.py",
            "或在 DSH 会话里调用 /preload-panel 按现状装",
        ]
        return outcome
    if state == "status-failed":
        reason = result.get("detail") or result.get("reason") or "快检没给出结果"
        print(f"DSH 插件：跳过——现状快检失败：{reason}", flush=True)
        outcome["next_steps"] += [
            f"DSH 插件状态没查成（{reason}）；看上面快检的报错，处理好后重跑 python3 scripts/install.py",
            "或在 DSH 会话里调用 /preload-panel 按现状装",
        ]
        return outcome
    if state == "noop":
        print(f"DSH 插件：{result.get('message')}（profile: {status.get('profile')}）", flush=True)
        for pkg in status.get("packages") or []:
            print("  " + pkg.get("text", ""), flush=True)
        if any(pkg.get("kind") == "link" for pkg in status.get("packages") or []):
            outcome["next_steps"].append(
                "link 安装的插件随仓库更新：刷新页面加载界面改动；宿主半有改动时完全退出并重开 DSH Desktop"
            )
        return outcome
    if state == "no-channel":
        pending_names = [pkg["name"] for pkg in status.get("packages") or []
                         if pkg.get("state") not in (PLUGIN_KEEP, PLUGIN_BLOCKED)]
        names = "、".join(pending_names)
        reason = result.get("message") or result.get("reason") or "找不到 DSH 命令行，也没有运行中实例的地址与 token"
        print(f"DSH 插件：跳过——{reason}（待处理：{names}）", flush=True)
        for pkg in status.get("packages") or []:
            print("  " + pkg.get("text", ""), flush=True)
        outcome["next_steps"].append(
            f"DSH 插件未装齐（{names}）：{reason}；"
            "在 DSH 侧栏「插件」页粘贴本仓 dsh-plugins/ 下的包目录，或在 DSH 会话里调用 /preload-panel"
        )
        return outcome

    # done / partial
    if result.get("actions"):
        route_label = "DSH 自带命令行（link 安装）" if result.get("channel") == CHANNEL_CLI else "运行中实例的 HTTP 接口"
        print(f"安装通道：{route_label}（profile: {status.get('profile') or result.get('profile')}）", flush=True)
    for action in result.get("actions") or []:
        print(f"  {action['name']}：{action.get('route')} 通道安装 / 更新", flush=True)
        tail = action.get("output_tail") or ""
        if tail.strip():
            _print_output(tail)
        if not action.get("ok"):
            print(f"  {action['name']}：失败（退出码 {action.get('exit_code')}）", flush=True)
        elif action.get("restart") not in (None, "", "none") and action.get("restart_reason"):
            print(f"  {action['name']}：{action['restart_reason']}", flush=True)
    for blocked in result.get("blocked") or []:
        print(f"  跳过 {blocked['name']}：{blocked.get('reason') or '未自动处理'}", flush=True)
    for deferred in result.get("deferred") or []:
        print(f"  {deferred['name']}：{deferred.get('reason') or '版本落后'}，需要运行中的 DSH 才能换装", flush=True)

    after = result.get("status") or {}
    print(f"装完复核（profile: {after.get('profile') or result.get('profile')}）：", flush=True)
    for pkg in after.get("packages") or []:
        print("  " + pkg.get("text", ""), flush=True)
    if result.get("detail"):
        print("DSH 插件：" + str(result["detail"]), flush=True)

    if result.get("failed"):
        outcome["findings"].append(
            "DSH 插件安装失败：" + "、".join(result["failed"]) + "；按上面输出处理后重跑 python3 scripts/install.py"
        )
    if result.get("verify_failed"):
        outcome["findings"].append(
            "DSH 插件复核未通过：" + "、".join(result["verify_failed"]) + " 仍是未就绪状态；看上面快检输出后处理"
        )
    elif result.get("verify_error"):
        outcome["findings"].append(
            "DSH 插件装完复核没跑成（" + str(result["verify_error"]) + "）；按上面输出处理后重跑 python3 scripts/install.py"
        )
    if result.get("deferred"):
        names = "、".join(d["name"] for d in result["deferred"])
        outcome["next_steps"].append(
            f"快照安装的包要更新需要运行中的 DSH：保持 DSH Desktop 开着再重跑 python3 scripts/install.py，"
            f"或在侧栏「插件」页更新（待处理：{names}）"
        )
    if result.get("blocked"):
        details = "；".join(f"{b['name']}：{b.get('reason') or '未自动处理'}" for b in result["blocked"])
        outcome["next_steps"].append(
            f"DSH 插件有 {len(result['blocked'])} 个包没自动处理（{details}）；按上面说明处理后重跑 python3 scripts/install.py"
        )
    restart_message = (result.get("restart") or {}).get("message") or ""
    if restart_message:
        outcome["next_steps"].append("DSH 插件：" + restart_message)
    elif any(pkg.get("kind") == "link" for pkg in after.get("packages") or []):
        outcome["next_steps"].append(
            "link 安装的插件随仓库更新：刷新页面加载界面改动；宿主半有改动时完全退出并重开 DSH Desktop"
        )
    return outcome


def summarize(
    enable_rc: int, check_rc: int, doctor_rc: int | None, update_failed: bool,
    plugin_findings: list[str] | None = None,
) -> tuple[int, list[str]]:
    """把各步的退出码与发现归成 (退出码, 要处理的事)。纯函数。"""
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
        findings.append("有依赖问题导致部分流程无法运行。请按上方「修：」的提示逐项处理，每次修复后重新体检。")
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
    """从 `enable --check` 的输出里读出链接正常的 agent，按出现顺序、不重复。"""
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
    """跑一步并把它的输出打给用户；返回 (退出码, 捕获到的 stdout)。"""
    print()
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
        print("已跳过更新。当前目录不是 Git 工作区，无法同步知识库或提交新案例。")
        return False
    if decision == UPDATE_DIRTY:
        print("已跳过更新，工作区有未提交的改动。提交改动或用 git stash 暂存后，再运行安装命令。")
        return False
    if decision == UPDATE_NO_UPSTREAM:
        print("已跳过更新。当前分支没有设置上游分支，无法确定从哪里拉取。")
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
