#!/usr/bin/env python3
"""plugins_sync.py —— DSH 插件状态与安装/更新（安装器与知识库页共用）。

两种用法：
  python3 scripts/plugins_sync.py --status --json
  python3 scripts/plugins_sync.py --apply --json [--mark-restart]

判定口径与 skills/preload-panel/SKILL.md 的现状快检一致：按 scripts/panel_status.js
的逐包结论决定补装（install）、换装落后的快照（sync）、只补 bundles 登记（enable）
或跳过（keep）；没条件装（缺 Node、找不到 DSH、没有安装通道）只报原因，不算失败。
--apply 跑完后重新快检一遍，并按现有证据给每个执行过的包归类生效状态：
  need    明确需重启 DSH（restart-required / changed=true / 命令行新装探活回 405）
  refresh 已生效，刷新页面即可（applied 且未换文件 / 命令行补装探活回 401）
  unknown 判不出，提示刷新页面看是否生效、没变再完全退出并重开 DSH
--mark-restart 会把 need 列表写进 .local/dsh-plugins-restart-pending.json；
读侧用 --host-start-ms 与标记时间比较，宿主进程晚于标记启动即视为已重启。

输出是给机器读的 JSON（知识库页宿主解析）；--json 省略时只打人读摘要。
退出码：0 正常产出报告（业务上的跳过或失败写在报告的 state / failed 里）；
        1 脚本自身异常；2 参数错误。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from _cli import main_entry

REPO_DIR = Path(__file__).resolve().parent.parent
PANEL_STATUS = REPO_DIR / "scripts" / "panel_status.js"
PANEL_INSTALL = REPO_DIR / "scripts" / "panel_install.js"

# plan_plugins 的逐包动作
PLUGIN_KEEP = "keep"
PLUGIN_INSTALL = "install"
PLUGIN_SYNC = "sync"
PLUGIN_ENABLE = "enable"
PLUGIN_BLOCKED = "blocked"

# 安装通道
CHANNEL_CLI = "cli"
CHANNEL_HTTP = "http"
CHANNEL_NONE = "none"

# 生效归类
RESTART_NEED = "need"
RESTART_REFRESH = "refresh"
RESTART_UNKNOWN = "unknown"

# 各插件 host 半的 HTTP 前缀（与 skills/preload-panel/SKILL.md 的探活表一致）。
# 没有 HTTP 前缀的包无法用探活判断是否已加载，归到 unknown。
PLUGIN_ROUTES = {
    "dsh-sleuth-panels": "/ascend-sleuth-panels",
    "dsh-sleuth-vllm-kb": "/vllm-kb/api",
    "dsh-sleuth-copilot": "/sleuth-copilot",
    "dsh-sleuth-canvas": "/sleuth-canvas",
    "dsh-rsi-observatory": "/rsi-observatory",
    "dsh-sleuth-trace-offload": "/trace-offload/api",
}

OVERRIDE_VERSION_RE = re.compile(r"\+v?(\d+\.\d+\.\d+[^+/\\]*)\+")
CHANGED_RE = re.compile(r"changed=(true|false)")
APPLICATION_RE = re.compile(r"application=([a-z-]+)")
RESTART_PENDING_REL = Path(".local") / "dsh-plugins-restart-pending.json"
MANUAL_COMMAND = "python3 scripts/install.py --no-update --no-doctor"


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
    """按 panel_status.js --json 的报告决定每个包做什么。纯函数。"""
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
            # link 的目标是「包目录」（<repo>/dsh-plugins/<name>），不是仓库根：
            # 拿仓库根去比会把每个真实安装都误判成指向别的目录。
            package_dir = entry.get("package_dir")
            points_here = bool(package_dir and link_target and same_path(link_target, package_dir))
            if bundle and points_here:
                entry["action"] = PLUGIN_KEEP
            else:
                entry["action"] = PLUGIN_INSTALL
                entry["reason"] = "link 指向别的目录" if link_target and not points_here else "登记不完整"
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
    """把逐包动作翻成要执行的命令；返回 (要跑的任务, 只能等运行中 DSH 的包, 没自动处理的包)。"""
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
                # 命令行默认用 ~/.dsh 当 DSH_HOME；桌面版可能用别的 home，必须显式带上
                # 快检查到的那个，否则会装进另一份 profile（实测踩过）。
                "env": {"DSH_HOME": str(report["dshHome"])} if report.get("dshHome") else {},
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
        package_dir = repo.get("dir")
        where = "本仓" if target and package_dir and same_path(target, package_dir) else "别的目录"
        return f"{name}：link 安装（指向{where}，仓库 {local or '？'}）"
    label = "快照安装" if kind == "快照" else "按版本安装"
    line = f"{name}：{label} {installed or '？'}"
    if local and installed and installed != local:
        line += f"（仓库 {local}，落后）"
    return line


def render_plugin_status(report: dict, repo_dir: Path) -> list[str]:
    """七个包的现状，逐包一行。纯函数。"""
    return [describe_package_status(status, repo_dir) for status in report.get("packages") or []]


def address_reachable(base: str | None, timeout: float = 1.5) -> bool:
    """日志地址是否还有服务在听：收到任何 HTTP 响应都算可达，连不上不算。"""
    if not isinstance(base, str) or base == "":
        return False
    try:
        request = urllib.request.Request(str(base).rstrip("/") + "/", method="GET")
        with urllib.request.urlopen(request, timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


def normalize_web_target(report: dict) -> dict:
    """丢掉已连不上的日志地址：旧日志里的 dsh web 行会让面板去连早已关闭的端口。"""
    web = report.get("webTarget")
    if isinstance(web, dict) and web.get("base") and not address_reachable(web.get("base")):
        out = dict(report)
        out["webTarget"] = None
        out["webTargetStaleBase"] = str(web.get("base"))
        return out
    return report


def read_plugin_status(node_exe: str, repo_dir: Path | None = None) -> tuple[int, dict | None, str]:
    """跑一次只读快检，返回 (退出码, 报告或 None, 失败说明)。"""
    cwd = str(repo_dir or REPO_DIR)
    try:
        proc = subprocess.run(
            [node_exe, str(Path(cwd) / "scripts" / "panel_status.js"), "--json"], cwd=cwd,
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
    return 0, normalize_web_target(report), ""


def execute_plugin_task(task: dict, repo_dir: Path | None = None, timeout: int = 600) -> tuple[int, str]:
    """跑一个插件任务，返回 (退出码, 合并后的输出)；起不来或超时都按失败返回，不抛。"""
    cwd = str(repo_dir or REPO_DIR)
    env = os.environ.copy()
    for key, value in (task.get("env") or {}).items():
        if value is not None:
            env[str(key)] = str(value)
    try:
        if task.get("shell"):
            line = subprocess.list2cmdline([task["command"], *task["args"]])
            proc = subprocess.run(
                line, shell=True, cwd=cwd, env=env,
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
            )
        else:
            proc = subprocess.run(
                [task["command"], *task["args"]], cwd=cwd, env=env,
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
            )
    except subprocess.TimeoutExpired:
        return 1, f"超时（{timeout}s）：{' '.join([task['command'], *task['args']])}"
    except OSError as exc:
        return 1, f"启动失败：{exc}"
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


# ── 状态汇总（给知识库页与 --json）──────────────────────────────────────────


def build_status_from_report(report: dict, repo_dir: Path) -> dict:
    """把 panel_status.js 的报告折成页面用的状态。纯函数。"""
    plan = plan_plugins(report, repo_dir)
    details: list[dict] = []
    counts = {PLUGIN_INSTALL: 0, PLUGIN_SYNC: 0, PLUGIN_ENABLE: 0, PLUGIN_BLOCKED: 0, PLUGIN_KEEP: 0}
    blocked: list[dict] = []
    for status, entry in zip(report.get("packages") or [], plan):
        action = entry["action"]
        counts[action] = counts.get(action, 0) + 1
        if action == PLUGIN_BLOCKED:
            blocked.append({"name": entry["name"], "reason": entry.get("reason") or "无法自动处理"})
        details.append({
            "name": entry["name"],
            "state": action,
            "kind": entry.get("kind") or "",
            "reason": entry.get("reason") or "",
            "text": describe_package_status(status, repo_dir),
            "local_version": entry.get("local_version") or "",
            "installed_version": entry.get("installed_version") or "",
        })
    total = len(plan)
    ready = counts[PLUGIN_KEEP]
    pending = counts[PLUGIN_INSTALL] + counts[PLUGIN_SYNC] + counts[PLUGIN_ENABLE]
    parts: list[str] = []
    if counts[PLUGIN_INSTALL]:
        parts.append(f"{counts[PLUGIN_INSTALL]} 个待装")
    if counts[PLUGIN_SYNC]:
        parts.append(f"{counts[PLUGIN_SYNC]} 个版本落后")
    if counts[PLUGIN_ENABLE]:
        parts.append(f"{counts[PLUGIN_ENABLE]} 个待补登记")
    if pending == 0 and not blocked:
        summary = f"已装 {ready}/{total}，全部最新"
    elif pending == 0:
        summary = f"{ready}/{total} 已就绪；{len(blocked)} 个无法自动处理"
    else:
        prefix = f"{ready}/{total} 已就绪，" if ready else ""
        summary = prefix + "、".join(parts)
        if blocked:
            summary += f"；{len(blocked)} 个无法自动处理"
    channel = plugin_channel(report)
    block_reason = ""
    if pending > 0 and channel == CHANNEL_NONE:
        block_reason = "找不到 DSH 命令行，也没有运行中实例的地址与 token"
    return {
        "state": "ok",
        "reason": "",
        "detail": "",
        "profile": report.get("profile"),
        "channel": channel,
        "total": total,
        "ready": ready,
        "pending_count": pending,
        "summary": summary,
        "can_apply": pending > 0 and channel != CHANNEL_NONE,
        "apply_block_reason": block_reason,
        "packages": details,
        "blocked": blocked,
    }


def _empty_status(state: str, reason: str, detail: str = "", summary: str = "", **extra) -> dict:
    return {
        "state": state,
        "reason": reason,
        "detail": detail,
        "profile": extra.get("profile"),
        "channel": extra.get("channel", "none"),
        "total": 0,
        "ready": 0,
        "pending_count": 0,
        "summary": summary or f"无法检查：{reason}",
        "can_apply": False,
        "apply_block_reason": "",
        "packages": [],
        "blocked": [],
    }


def default_marker_path(repo_dir: Path) -> Path:
    return Path(repo_dir) / RESTART_PENDING_REL


def read_restart_pending(
    repo_dir: Path, host_start_ms: int | None = None, marker_path: Path | str | None = None,
) -> dict:
    """读待重启标记。宿主进程启动时间晚于标记写入时间 → 已重启过，不再算待重启。"""
    path = Path(marker_path) if marker_path else default_marker_path(repo_dir)
    inactive = {"active": False, "packages": [], "written_at_ms": None, "message": ""}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return inactive
    if not isinstance(data, dict):
        return inactive
    written = data.get("written_at_ms")
    packages = data.get("packages")
    if not isinstance(written, (int, float)) or isinstance(written, bool):
        return inactive
    if not isinstance(packages, list) or not packages or not all(isinstance(p, str) and p for p in packages):
        return inactive
    if host_start_ms is not None and written <= host_start_ms:
        return inactive
    names = "、".join(packages)
    return {
        "active": True,
        "packages": list(packages),
        "written_at_ms": int(written),
        "message": f"已安装或更新 {len(packages)} 个插件，需完全退出并重开 DSH Desktop 生效：{names}",
    }


def write_restart_pending(
    repo_dir: Path, packages: list[str], marker_path: Path | str | None = None,
    now_ms: int | None = None, host_start_ms: int | None = None,
) -> dict:
    """写待重启标记（合并本进程内已有的 active 项）；返回新的标记状态。"""
    path = Path(marker_path) if marker_path else default_marker_path(repo_dir)
    existing = read_restart_pending(repo_dir, host_start_ms, path)
    merged: list[str] = []
    for name in list(existing.get("packages") or []) + list(packages):
        if name and name not in merged:
            merged.append(name)
    if not merged:
        return read_restart_pending(repo_dir, None, path)
    ts = int(now_ms if now_ms is not None else time.time() * 1000)
    payload = {"written_at_ms": ts, "packages": merged}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        return read_restart_pending(repo_dir, None, path)
    return read_restart_pending(repo_dir, None, path)


def _attach_marker(
    status: dict, repo_dir: Path, host_start_ms: int | None, marker_path: Path | str | None,
) -> dict:
    status = dict(status)
    status["restart_pending"] = read_restart_pending(repo_dir, host_start_ms, marker_path)
    return status


def collect_status(
    repo_dir: Path | None = None, node_exe: str | None = None,
    host_start_ms: int | None = None, marker_path: Path | str | None = None,
) -> dict:
    """只读检查：返回给页面/安装器用的状态报告，不写任何文件。"""
    repo = Path(repo_dir or REPO_DIR)
    node = node_exe if node_exe is not None else shutil.which("node")
    if node is None:
        status = _empty_status("no-node", "本机没有 Node（插件检查脚本要用它）")
        return _attach_marker(status, repo, host_start_ms, marker_path)
    rc, report, detail = read_plugin_status(node, repo)
    if rc != 0 or report is None:
        if rc == 2:
            reason = (detail or "找不到 DSH_HOME 或定不到当前 profile").split("（", 1)[0]
            status = _empty_status("no-dsh", reason, detail)
        else:
            reason = detail or "快检没给出结果"
            status = _empty_status("status-failed", reason, detail)
        return _attach_marker(status, repo, host_start_ms, marker_path)
    status = build_status_from_report(report, repo)
    return _attach_marker(status, repo, host_start_ms, marker_path)


# ── 执行与生效归类 ──────────────────────────────────────────────────────────


def probing_route(base: str | None, name: str) -> tuple[bool | None, str]:
    """对新装/改写的包做路由探活。返回 (宿主半是否已加载, 说明)；判不出时第一项为 None。"""
    route = PLUGIN_ROUTES.get(name)
    if not base or not route:
        return None, "没有可用的探活地址"
    url = str(base).rstrip("/") + route
    request = urllib.request.Request(url, data=b"{}", method="POST",
                                     headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=2) as response:
            return None, f"探活回 {response.status}，判不出"
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            return True, "探活回 401，宿主半已在加载"
        if exc.code in (404, 405):
            return False, f"探活回 {exc.code}，宿主半还没加载"
        return None, f"探活回 {exc.code}，判不出"
    except Exception:
        return None, "探活失败，判不出"


def classify_restart(task: dict, entry: dict, report: dict, code: int, text: str) -> tuple[str, str]:
    """按现有证据给一个执行过的包归类（不把每个更新都当作必须重启）。"""
    if code != 0:
        return "none", ""
    if task.get("route") == CHANNEL_HTTP:
        changed_match = CHANGED_RE.search(text)
        app_match = APPLICATION_RE.search(text)
        changed = changed_match.group(1) == "true" if changed_match else None
        application = app_match.group(1) if app_match else ""
        if changed is True or application == "restart-required":
            return RESTART_NEED, f"changed={changed} application={application or '?'}"
        if application == "applied" and changed is not True:
            return RESTART_REFRESH, "application=applied，未换文件"
        if "不用重装" in text or "已是最新" in text:
            return RESTART_REFRESH, "已是最新，无需重启"
        if "link 安装" in text:
            return RESTART_REFRESH, "link 安装，代码随仓库更新"
        return RESTART_UNKNOWN, "安装输出没有给出生效状态"
    # 命令行通道：按该包 host 路由的探活结果判
    base = (report.get("webTarget") or {}).get("base") if isinstance(report.get("webTarget"), dict) else None
    loaded, why = probing_route(base, entry.get("name", ""))
    was_missing = entry.get("action") == PLUGIN_INSTALL and entry.get("kind") == "未登记"
    if loaded is True and was_missing:
        return RESTART_REFRESH, why
    if loaded is False:
        return RESTART_NEED, why
    if was_missing:
        return RESTART_UNKNOWN, why + "，无法确认新插件是否已加载"
    return RESTART_UNKNOWN, why + "，无法确认宿主是否已加载新版本"


def build_restart_plan(actions: list[dict]) -> dict:
    """把逐包生效归类汇总成重启计划。纯函数。"""
    need: list[str] = []
    refresh: list[str] = []
    unknown: list[str] = []
    for action in actions:
        if action.get("ok") is not True:
            continue
        kind = action.get("restart")
        name = action.get("name", "")
        if kind == RESTART_NEED and name not in need:
            need.append(name)
        elif kind == RESTART_REFRESH and name not in refresh:
            refresh.append(name)
        elif kind == RESTART_UNKNOWN and name not in unknown:
            unknown.append(name)
    parts: list[str] = []
    if need:
        parts.append("需完全退出并重开 DSH Desktop 生效：" + "、".join(need))
    if refresh:
        parts.append("刷新页面即可：" + "、".join(refresh))
    if unknown:
        parts.append("刷新页面看是否生效，没变再完全退出并重开 DSH Desktop：" + "、".join(unknown))
    return {
        "need_restart": need,
        "refresh_only": refresh,
        "unknown": unknown,
        "message": "；".join(parts),
    }


def _tail(text: str, limit: int = 600) -> str:
    s = (text or "").strip()
    return s if len(s) <= limit else s[-limit:]


def apply_plugins(
    repo_dir: Path | None = None, node_exe: str | None = None,
    host_start_ms: int | None = None, write_marker: bool = False,
    marker_path: Path | str | None = None, runner=None, now_ms: int | None = None,
) -> dict:
    """执行补装/换装/补登记，复核并给出每包生效归类。"""
    repo = Path(repo_dir or REPO_DIR)
    node = node_exe if node_exe is not None else shutil.which("node")
    pending_marker = read_restart_pending(repo, host_start_ms, marker_path)
    empty_restart = {"need_restart": [], "refresh_only": [], "unknown": [], "message": ""}

    def early(state: str, reason: str, detail: str = "", status: dict | None = None) -> dict:
        base = dict(status) if status is not None else _empty_status(state, reason, detail)
        base["restart_pending"] = pending_marker
        return {
            "state": state,
            "message": reason,
            "reason": reason,
            "detail": detail,
            "profile": base.get("profile"),
            "channel": base.get("channel"),
            "before_summary": base.get("summary", ""),
            "actions": [],
            "failed": [],
            "deferred": [],
            "blocked": base.get("blocked") or [],
            "verify_failed": [],
            "restart": empty_restart,
            "status": base,
        }

    if node is None:
        return early("no-node", "本机没有 Node（插件检查脚本要用它）")
    rc, report, detail = read_plugin_status(node, repo)
    if rc != 0 or report is None:
        if rc == 2:
            reason = (detail or "找不到 DSH_HOME 或定不到当前 profile").split("（", 1)[0]
            return early("no-dsh", reason, detail)
        return early("status-failed", detail or "快检没给出结果", detail)

    before = _attach_marker(build_status_from_report(report, repo), repo, host_start_ms, marker_path)
    plan = plan_plugins(report, repo)
    if before["pending_count"] == 0:
        return {
            "state": "noop",
            "message": "DSH 插件已是最新，无需安装或更新",
            "reason": "",
            "detail": "",
            "profile": before.get("profile"),
            "channel": before.get("channel"),
            "before_summary": before.get("summary", ""),
            "actions": [],
            "failed": [],
            "deferred": [],
            "blocked": before.get("blocked") or [],
            "verify_failed": [],
            "restart": empty_restart,
            "status": before,
        }
    channel = plugin_channel(report)
    if channel == CHANNEL_NONE:
        reason = "找不到 DSH 命令行，也没有运行中实例的地址与 token"
        result = early("no-channel", reason, status=before)
        return result

    tasks, deferred, blocked = build_plugin_tasks(plan, report, channel, node)
    entry_by_name = {entry["name"]: entry for entry in plan}
    run_task = runner or execute_plugin_task
    actions: list[dict] = []
    failed: list[str] = []
    for task in tasks:
        entry = entry_by_name.get(task["name"], {})
        code, text = run_task(task, repo)
        ok = code == 0
        restart_kind, restart_reason = classify_restart(task, entry, report, code, text)
        actions.append({
            "name": task["name"],
            "action": entry.get("action") or "",
            "route": task.get("route") or "",
            "ok": ok,
            "exit_code": code,
            "restart": restart_kind,
            "restart_reason": restart_reason,
            "output_tail": _tail(text),
        })
        if not ok:
            failed.append(task["name"])

    verify_failed: list[str] = []
    verify_error = ""
    post = None
    if tasks:
        post_rc, post_report, post_detail = read_plugin_status(node, repo)
        if post_rc != 0 or post_report is None:
            verify_error = post_detail or "快检没给出结果"
        else:
            post = post_report
            post_plan = {entry["name"]: entry for entry in plan_plugins(post_report, repo)}
            for action in actions:
                name = action["name"]
                if not action["ok"] or name not in post_plan:
                    continue
                if post_plan[name]["action"] not in (PLUGIN_KEEP, PLUGIN_BLOCKED):
                    verify_failed.append(name)

    restart = build_restart_plan(actions)
    if write_marker and restart["need_restart"]:
        write_restart_pending(repo, restart["need_restart"], marker_path,
                              now_ms=now_ms, host_start_ms=host_start_ms)
    marker_now = read_restart_pending(repo, host_start_ms, marker_path)
    if post is not None:
        after = _attach_marker(build_status_from_report(post, repo), repo, host_start_ms, marker_path)
    else:
        after = collect_status(repo, node, host_start_ms, marker_path)
    after["restart_pending"] = marker_now

    if failed or verify_failed:
        state = "partial"
        names = "、".join(failed + [n for n in verify_failed if n not in failed])
        message = f"部分插件没装成功：{names}"
    else:
        state = "done"
        if restart["need_restart"]:
            message = f"已安装或更新 {len(restart['need_restart'])} 个插件，需完全退出并重开 DSH Desktop 生效。"
        elif restart["refresh_only"]:
            message = "已完成，刷新页面即可生效。"
        elif restart["unknown"]:
            message = "已完成；刷新页面看是否生效，没变再完全退出并重开 DSH Desktop。"
        elif not tasks and deferred:
            message = f"有 {len(deferred)} 个包需要运行中的 DSH 才能换装，当前没有改动。"
        else:
            message = "已完成。"
    return {
        "state": state,
        "message": message,
        "reason": "",
        "detail": verify_error,
        "profile": before.get("profile"),
        "channel": channel,
        "before_summary": before.get("summary", ""),
        "actions": actions,
        "failed": failed,
        "deferred": [{"name": e["name"], "reason": e.get("reason") or "需要运行中的 DSH"}
                     for e in deferred],
        "blocked": [{"name": e["name"], "reason": e.get("reason") or "无法自动处理"} for e in blocked],
        "verify_failed": verify_failed,
        "verify_error": verify_error,
        "restart": restart,
        "status": after,
    }


# ── 人读输出与命令行入口 ─────────────────────────────────────────────────────


def status_lines(status: dict) -> list[str]:
    lines = [f"DSH 插件：{status.get('summary') or status.get('reason')}"]
    if status.get("state") == "ok":
        if status.get("profile"):
            lines.append(f"profile: {status['profile']}；安装通道: {status.get('channel')}")
        if status.get("apply_block_reason"):
            lines.append("无法安装：" + status["apply_block_reason"])
    elif status.get("detail"):
        lines.append("明细：" + status["detail"])
    for pkg in status.get("packages") or []:
        lines.append("  " + pkg.get("text", pkg.get("name", "")))
    pending = status.get("restart_pending") or {}
    if pending.get("active"):
        lines.append(pending.get("message", ""))
    return lines


def apply_lines(result: dict) -> list[str]:
    lines = [f"DSH 插件：{result.get('message', '')}"]
    if result.get("detail"):
        lines.append("明细：" + result["detail"])
    for action in result.get("actions") or []:
        mark = "完成" if action.get("ok") else f"失败（退出码 {action.get('exit_code')}）"
        extra = ""
        if action.get("ok") and action.get("restart") != "none":
            extra = "；" + action.get("restart_reason", "")
        lines.append(f"  {action.get('name')}：{action.get('action')} {mark}{extra}")
        if not action.get("ok") and action.get("output_tail"):
            for row in action["output_tail"].splitlines()[-5:]:
                lines.append("    " + row)
    if result.get("restart", {}).get("message"):
        lines.append(result["restart"]["message"])
    pending = (result.get("status") or {}).get("restart_pending") or {}
    if pending.get("active"):
        lines.append(pending.get("message", ""))
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DSH 插件状态检查与安装/更新（安装器与知识库页共用）。")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--status", dest="mode", action="store_const", const="status", help="只读检查")
    mode.add_argument("--apply", dest="mode", action="store_const", const="apply", help="执行补装/换装/补登记")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--repo", default=None, help="仓库根（默认脚本所在检出）")
    parser.add_argument("--host-start-ms", type=int, default=None, help="宿主进程启动时间（毫秒）")
    parser.add_argument("--mark-restart", action="store_true", help="--apply 时写待重启标记")
    parser.add_argument("--marker-path", default=None, help="待重启标记路径（默认仓库 .local/ 下）")
    args = parser.parse_args(argv)
    repo = Path(args.repo).resolve() if args.repo else REPO_DIR
    node = shutil.which("node")
    try:
        if args.mode == "status":
            report = collect_status(repo, node, args.host_start_ms, args.marker_path)
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                print("\n".join(status_lines(report)))
            return 0
        result = apply_plugins(
            repo, node, args.host_start_ms, write_marker=args.mark_restart,
            marker_path=args.marker_path,
        )
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print("\n".join(apply_lines(result)))
        return 0
    except Exception as exc:  # noqa: BLE001 — 脚本边界把异常翻成可读失败
        if args.json:
            print(json.dumps({"ok": False, "error": {
                "code": "E_PLUGIN_SCRIPT", "message": str(exc),
            }}, ensure_ascii=False))
        else:
            print(f"DSH 插件脚本异常：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
