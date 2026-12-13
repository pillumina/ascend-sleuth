#!/usr/bin/env python3
"""install.py —— 一键安装 / 更新：把本检出接给本机 agent，并当场体检。

什么时候用它：
  · 第一次用：clone 完（或由 install.sh / install.ps1 把仓 clone 好之后）跑一次；
  · 之后想更新：再跑一次即可——默认先 `git pull --ff-only`，工作区有改动时只提示、不拉。

它按顺序做四件事，每步的输出都直接打给你看（开工前先校验这里是 ascend-sleuth 检出、
本机有 git，不满足就以 2 退出）：
  1. 更新：`git pull --ff-only`（`--no-update` 跳过；工作区有改动只提示、不拉）；
  2. 使能：跑 `scripts/enable_agent_skills.py` 建项目级 skills 链接，再跑一次 `--check` 复核；
  3. 体检：跑 `scripts/doctor.py`，按它的退出码给一句话结论；
  4. 收尾：打印下一步——用 agent 打开哪个目录、已接好的 agent 各怎么打开、怎么更新。

它不做这些（各有理由，别顺手加）：
  · 不装任何 Python 包——doctor 只报不修，机器不联网时通常只能装离线 wheel；
  · 不碰 agent 的全局配置——enable 只建项目级链接；
  · 不装面板——面板是可选增强，在 DSH 会话里走 `/preload-panel`；
  · 不 clone——clone 由 install.sh / install.ps1 负责，本脚本永远在检出内运行，路径按脚本位置算。

退出码：
  0  链接正常、doctor 无阻断项
  1  有发现：skills 链接要处理、doctor 有阻断项，或更新没成功
  2  用法或环境错误：不在 ascend-sleuth 检出里，或本机没有 git

用法：
  python3 scripts/install.py               # 安装或更新
  python3 scripts/install.py --no-update   # 只使能与体检，不拉
  python3 scripts/install.py --no-doctor   # 跳过体检
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

from _cli import fail, main_entry

REPO_DIR = Path(__file__).resolve().parent.parent
ENABLE = REPO_DIR / "scripts" / "enable_agent_skills.py"
DOCTOR = REPO_DIR / "scripts" / "doctor.py"

# decide_update 的判定结果。判据是「本机 git 状态」，不是「目录里有没有东西」。
UPDATE_SKIP = "skip"                  # --no-update
UPDATE_NOT_GIT = "not-git"            # 没有 .git：同步与沉淀都没有出口
UPDATE_DIRTY = "dirty"                # 工作区有改动：只提示，不拉
UPDATE_NO_UPSTREAM = "no-upstream"    # 当前分支没有上游分支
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


def summarize(
    enable_rc: int, check_rc: int, doctor_rc: int | None, update_failed: bool,
) -> tuple[int, list[str]]:
    """把三步的退出码归一成 (退出码, 要处理的事)。纯函数。

    doctor 的退出码按它自己的约定读：0 无阻断、2 有阻断项、3 不在检出里、4 参数错。
    """
    findings: list[str] = []
    if update_failed:
        findings.append("更新没成功：知识库停在上一次拉到的版本，原因见上面 git 的报错")
    if enable_rc != 0:
        findings.append("有 agent 的 skills 目录需要处理：按上面 enable 的每行提示处理后重跑")
    if check_rc != 0:
        findings.append("复核（enable --check）未通过：skills 链接不是全部正常")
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


def next_steps(repo: Path, agents: list[str]) -> list[str]:
    """装完该做什么。skills 链接是项目级的，会话必须在这个目录里开。"""
    steps = [
        "skills 是项目级的，不是全局安装：agent 只有在这个目录里开的会话才看得到",
        f"用 agent 打开这个目录：{repo}",
    ]
    steps += [f"{label}：{AGENT_HINTS[label]}" for label in agents if label in AGENT_HINTS]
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
        description="把本检出接给本机 agent（建项目级 skills 链接）并当场体检；重复执行即更新。",
    )
    parser.add_argument("--no-update", action="store_true", help="不 git pull，只做使能与体检")
    parser.add_argument("--no-doctor", action="store_true", help="跳过 doctor 体检")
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
    doctor_rc = None
    if not args.no_doctor:
        doctor_rc, _ = run_step("本机体检", [sys.executable, str(DOCTOR)])

    code, findings = summarize(enable_rc, check_rc, doctor_rc, update_failed)
    print()
    print(headline(doctor_rc, findings))
    for item in findings:
        print(f"- {item}")
    print("下一步：")
    for line in next_steps(REPO_DIR, parse_linked_agents(check_out)):
        print(f"- {line}")
    return code


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
