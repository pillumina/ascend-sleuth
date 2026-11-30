#!/usr/bin/env python3
"""env_snapshot.py —— 冻结一次推理精度诊断所需的环境信息，输出可存档、可对比的 JSON。

为什么单独一个脚本：精度问题里"环境被谁动过"是复现失效的头号原因，而版本矩阵、卡状态、
容器配置、运行中进程的实际环境分散在七八条命令里。让人手工抄一遍，抄漏的那一项恰好就是
漂移发生的那一项；抄全了也没法比两份。本脚本一次采全、落盘，诊断前后各拍一次，`--baseline`
直接给出漂移清单。

两种跑法（都不接受密码，只用密钥或本机直连）：

    python3 scripts/env_snapshot.py --local --container vllm --out before.json
    python3 scripts/env_snapshot.py --host <目标IP> --user root --container vllm --out after.json
    python3 scripts/env_snapshot.py --baseline before.json --current after.json

`--local` 在目标机上直接跑（推荐：把脚本拷到目标机，由工程师自己执行）；`--host` 从跳板机
SSH 过去跑。`--dry-run` 只打印将要执行的命令、不碰目标环境——不确定会动什么时先看它。

输出协议：stdout 只一行紧凑 JSON（摘要 + 漂移），完整快照写进 `--out` 文件。整份快照有几十
KB，灌进上下文会把可用的推理预算挤掉；要读细节就按需读文件里的那一段。

退出码：0 采集完整，1 采集受阻或采不全（`status: partial`，`missing` 列出缺哪一层）、
或发现漂移且带 --fail-on-drift，2 用法或读取错误。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _cli import EXIT_FINDINGS, EXIT_OK, EXIT_USAGE, main_entry  # noqa: E402
from _fs import atomic_write_text  # noqa: E402

# Windows 上从无控制台进程调 ssh.exe 会闪黑框；POSIX 置 0
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

# 容器内要采集的包（存在才记录）；顺序即输出顺序，便于两份快照逐行对照
PACKAGES = [
    "vllm", "vllm-ascend", "torch", "torch-npu", "torch_npu",
    "npu-accelerate", "transformers", "accelerate", "msprobe",
]

# 容器环境变量里与昇腾运行时相关的项（值里可能含内网路径，快照只在本机作证据）
ENV_KEYS = [
    "ASCEND_TOOLKIT_HOME", "ATB_HOME_PATH", "ASCEND_RT_VISIBLE_DEVICES",
    "ASCEND_VISIBLE_DEVICES", "LD_LIBRARY_PATH", "CANN_HOME",
]

# 两份快照比哪些字段：只比"被改动就会让复现失效"的那些。
# 卡上的温度/功耗/AICore 利用率每拍一次都不一样，整份深比会把它记成漂移，所以按字段白名单比。
COMPARABLE_SCALARS = [
    "host.kernel",
    "host.hostname",
    "host.driver_version",
    "host.npu.npu_count",
    "container.image",
    "container.cmd",
    "container.shm_size",
    "container.ipc_mode",
    "container.privileged",
    "container.network_mode",
    "container.vllm_process.pid",
    "container.vllm_process.ASCEND_TOOLKIT_HOME",
    "container.vllm_process.ATB_HOME_PATH",
    "container.vllm_process.custom_cann_libs_loaded",
]
COMPARABLE_DICTS = [
    "container.packages",
    "container.runtime_env",
]

# npu-smi 解析（24.x 单 chip / 26.x 双 chip + HBM + 进程表）。
# 概要行：| 0     Ascend910  | OK  | 204.0   43   0/0 |
_SUMMARY_RE = re.compile(
    r"^\|\s*(?P<id>\d+)\s+(?P<name>[A-Za-z0-9][A-Za-z0-9_.\-]*)\s*\|\s*(?P<health>\S+)\s*\|"
    r"\s*(?P<power>-|NA|\d+\.?\d*)\s+(?P<temp>-|NA|\d+\.?\d*)\s"
)
# device 行：col2 必须是 bus-id 格式（这是与概要行、进程行的关键区分）。
# 24.x 单 chip 的 device 行第二列是空的（`| 0                         | 0000:C1:00.0 | ...`），
# 26.x 双 chip 才有 chip 号——所以那一列必须可选，写成必选会把整张 24.x 卡表解析成空。
_DEVICE_RE = re.compile(
    r"^\|\s*(?P<chip>\d+)\s*(?:(?P<phy>\d+|NA)\s*)?\|"
    r"\s*(?P<bus>[\da-fA-F]{4}:[\da-fA-F]{2}:[\da-fA-F]{2}\.[\da-fA-F])\s*\|"
    r"\s*(?P<aicore>-|\d+)\s+(?P<rest>[\d\s/]+)\|"
)
# 进程行：| 0     0  | 1774110  | VLLMWorker_PP  | 56684  | NA |
_PROCESS_RE = re.compile(
    r"^\|\s*(?P<npu>\d+)\s+(?P<chip>\d+)\s+\|\s*(?P<pid>\d+)\s+\|\s*(?P<name>\S+)\s+\|"
    r"\s*(?P<mem>\d+)\s"
)
_PAIR_RE = re.compile(r"(\d+)\s*/\s*(\d+)")

ProcessProbe = Callable[[str], tuple[int, str, str]]


def parse_npu_smi_output(text: str) -> dict[str, Any]:
    """把 `npu-smi info` 输出解析成结构化数据（卡级聚合，26.x 附进程表）。

    解析失败不抛：版本格式变了就返回空列表并由调用方把 `npu_raw_output` 留在快照里，
    人还能读原始输出；这里抛异常会让整次采集因为一个格式不认识而全丢。
    """
    npus: dict[int, dict[str, Any]] = {}

    def card(npu_id: int) -> dict[str, Any]:
        if npu_id not in npus:
            npus[npu_id] = {
                "id": npu_id, "name": None, "health": None, "power_w": None,
                "temp_c": None, "bus_id": None, "aicore_util": None,
                "mem_used_mb": None, "mem_total_mb": None, "processes": [],
            }
        return npus[npu_id]

    pending_summary: dict[str, Any] | None = None
    in_process_section = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            continue
        if "Process id" in line:
            in_process_section = True
            pending_summary = None
            continue
        if in_process_section:
            matched = _PROCESS_RE.match(line)
            if matched:
                card(int(matched.group("npu")))["processes"].append(
                    {"pid": int(matched.group("pid")), "name": matched.group("name"),
                     "memory_mb": int(matched.group("mem"))}
                )
            continue
        matched = _DEVICE_RE.match(line)
        if matched and pending_summary is not None:
            pairs = _PAIR_RE.findall(matched.group("rest"))
            hbm_used, hbm_total = (int(pairs[-1][0]), int(pairs[-1][1])) if pairs else (None, None)
            entry = card(pending_summary["id"])
            if entry["name"] is None:
                entry["name"] = pending_summary["name"]
            # 卡级健康取「非 OK 优先」：任一 chip 报异常就记异常，不被同卡另一个 chip 的 OK 覆盖
            if pending_summary["health"] not in (None, "OK"):
                entry["health"] = pending_summary["health"]
            elif entry["health"] is None:
                entry["health"] = pending_summary["health"]
            if entry["power_w"] is None:
                entry["power_w"] = pending_summary["power_w"]
            if entry["temp_c"] is None or (
                pending_summary["temp_c"] is not None and entry["temp_c"] < pending_summary["temp_c"]
            ):
                if pending_summary["temp_c"] is not None:
                    entry["temp_c"] = pending_summary["temp_c"]
            aicore = None if matched.group("aicore") == "-" else int(matched.group("aicore"))
            if aicore is not None and (entry["aicore_util"] is None or entry["aicore_util"] < aicore):
                entry["aicore_util"] = aicore
            if hbm_used is not None:
                entry["mem_used_mb"] = max(entry["mem_used_mb"] or 0, hbm_used)
                entry["mem_total_mb"] = hbm_total
            if entry["bus_id"] is None:
                entry["bus_id"] = matched.group("bus")
            # 不清 pending_summary：一张卡可能有多行 chip 明细，摘要行只出现一次，
            # 清掉会让第二颗 chip 的数据被丢掉（双 chip 卡只记到半张卡）。
            continue
        matched = _SUMMARY_RE.match(line)
        if matched:
            pending_summary = {
                "id": int(matched.group("id")),
                "name": matched.group("name"),
                "health": matched.group("health"),
                "power_w": None if matched.group("power") in ("-", "NA") else float(matched.group("power")),
                "temp_c": None if matched.group("temp") in ("-", "NA") else float(matched.group("temp")),
            }
    return {"npu_count": len(npus), "npus": [npus[k] for k in sorted(npus)]}


class Target:
    """命令执行面：本地 / SSH 两种模式，外加 dry-run 记录。

    dry-run 下不发任何命令，只把将执行的命令按顺序记进 `plan`。这是"先问用户要不要
    在目标环境跑"的落地方式：把计划给出来，人点头再真跑。
    """

    def __init__(self, *, mode: str, host: str | None, user: str, port: int,
                 container: str | None, dry_run: bool = False) -> None:
        self.mode = mode
        self.host = host
        self.user = user
        self.port = port
        self.container = container
        self.dry_run = dry_run
        self.plan: list[str] = []

    def run(self, command: str, *, timeout: float = 60.0,
            stdin_text: str | None = None) -> tuple[int, str, str]:
        self.plan.append(command)
        if self.dry_run:
            return 0, "", ""
        return run_command(self._argv(command), timeout=timeout, stdin_text=stdin_text)

    def _argv(self, command: str) -> list[str]:
        if self.mode == "local":
            return ["sh", "-c", command]
        return [
            "ssh", "-p", str(self.port),
            "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=accept-new",
            "-o", "ConnectTimeout=10",
            f"{self.user}@{self.host}", command,
        ]

    def _run(self, command: str, *, timeout: float = 60.0) -> str:
        code, out, _err = self.run(command, timeout=timeout)
        return out.strip() if code == 0 else ""

    def docker_exec(self, command: str, *, timeout: float = 60.0,
                    stdin_text: str | None = None) -> tuple[int, str, str]:
        return self.run(
            f"docker exec -i {shlex.quote(self.container or '')} {command}",
            timeout=timeout, stdin_text=stdin_text,
        )


def run_command(argv: list[str], *, timeout: float = 60.0,
                stdin_text: str | None = None) -> tuple[int, str, str]:
    """执行一条命令并返回 (rc, stdout, stderr)。单独一层是为了让测试替换它。"""
    try:
        result = subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout, check=False,
            input=stdin_text, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, "", str(exc)
    return result.returncode, result.stdout, result.stderr


# ---------------------------------------------------------------------------
# 采集：宿主机层 + 容器层
# ---------------------------------------------------------------------------

def collect_host(target: Target) -> dict[str, Any]:
    """宿主机层：系统、driver、NPU 卡状态。"""
    info: dict[str, Any] = {
        "hostname": target._run("hostname"),
        "kernel": target._run("uname -r"),
    }
    code, raw, _err = target.run("npu-smi info 2>/dev/null || true", timeout=60)
    info["npu"] = parse_npu_smi_output(raw) if code == 0 and raw.strip() else {"error": "npu-smi unavailable"}
    # 原始输出留档：解析器不认识的版本上，人还能逐行读
    info["npu_raw_output"] = raw[:8000]
    board = target._run(
        "npu-smi info -t board -i 0 2>/dev/null | grep -iE 'software version|firmware version'"
    )
    info["board_versions"] = [line.strip() for line in board.splitlines() if line.strip()]
    for line in info["board_versions"]:
        if "software" in line.lower():
            info["driver_version"] = line.split(":", 1)[-1].strip()
            break
    return info


def _split_inspect(out: str) -> list[str]:
    """拆 `docker inspect --format` 的空格分隔输出。

    Binds 是唯一内部含空格的 JSON 数组，调用方的 format 把它放在最后一位，
    这里用 maxsplit 兜住，后面的整体还给最后一项。
    """
    return out.strip().split(" ", 6)


def collect_container(target: Target) -> dict[str, Any]:
    """容器层：docker 配置、包版本、运行中推理进程的实际环境与库加载。"""
    result: dict[str, Any] = {"name": target.container}
    # 字段顺序固定：Binds 内部含空格，必须放最后
    code, out, _err = target.run(
        f"docker inspect {shlex.quote(target.container or '')} --format "
        "'{{json .Config.Image}} {{json .Config.Cmd}} {{json .HostConfig.ShmSize}} "
        "{{json .HostConfig.IpcMode}} {{json .HostConfig.Privileged}} "
        "{{json .HostConfig.NetworkMode}} {{json .HostConfig.Binds}}'",
        timeout=30,
    )
    # dry-run 下输出恒空，不能按"inspect 失败"提前返回——否则命令清单里只剩 inspect 一条，
    # 而真跑时后面还有四条，清单就起不到"先给人看要动什么"的作用
    if not target.dry_run and (code != 0 or not out.strip()):
        result["error"] = "docker inspect 失败（容器不存在或当前用户无 docker 权限）"
        return result
    parts = _split_inspect(out)
    keys = ["image", "cmd", "shm_size", "ipc_mode", "privileged", "network_mode", "binds"]
    for idx, key in enumerate(keys):
        try:
            result[key] = json.loads(parts[idx]) if idx < len(parts) else None
        except (ValueError, IndexError):
            result[key] = parts[idx] if idx < len(parts) else None

    env_cmd = "env | grep -E '^(" + "|".join(ENV_KEYS) + ")=' | sort"
    _code, env_out, _e = target.docker_exec(f"sh -c {shlex.quote(env_cmd)}", timeout=30)
    result["runtime_env"] = dict(line.split("=", 1) for line in env_out.splitlines() if "=" in line)

    # 容器内常把 python 装在 /usr/local/pythonX.Y/bin，非登录 shell 的 PATH 里没有它
    _code, py_out, _e = target.docker_exec(
        "sh -c " + shlex.quote("ls /usr/local/python*/bin/python3 2>/dev/null | sort -V | tail -1"),
        timeout=30,
    )
    if target.dry_run:
        python_bin = "<容器内python>"   # dry-run 没跑探测命令，标出这里是待解析的路径
    else:
        python_bin = (py_out or "").strip().splitlines()[-1].strip() if (py_out or "").strip() else "python3"
    pkg_code = (
        "import importlib.metadata as m\n"
        "for name in %r:\n"
        "    try:\n"
        "        print(name, m.version(name))\n"
        "    except Exception:\n"
        "        pass\n" % (PACKAGES,)
    )
    _code, pkg_out, _e = target.docker_exec(
        f"{shlex.quote(python_bin)} -", timeout=120, stdin_text=pkg_code
    )
    result["packages"] = dict(line.split(" ", 1) for line in pkg_out.splitlines() if " " in line)

    # 运行中进程的真实环境：CANN 版本切换是否生效，只能看进程启动时加载了哪些库
    probe = (
        "for p in $(ls /proc | grep -E '^[0-9]+$'); do\n"
        "  if grep -qa vllm /proc/$p/cmdline 2>/dev/null && grep -qa serve /proc/$p/cmdline 2>/dev/null; then\n"
        "    echo PID=$p\n"
        "    tr '\\0' '\\n' < /proc/$p/environ | grep -E '^(ASCEND_TOOLKIT_HOME|ATB_HOME_PATH)='\n"
        "    echo custom_cann_libs_loaded=$(grep -ci 'cann' /proc/$p/maps 2>/dev/null)\n"
        "    break\n"
        "  fi\n"
        "done\n"
    )
    _code, proc_out, _e = target.docker_exec("sh -s", timeout=60, stdin_text=probe)
    vllm_proc: dict[str, Any] = {}
    for line in proc_out.splitlines():
        if line.startswith("PID="):
            vllm_proc["pid"] = line[4:]
        elif line.startswith("custom_cann_libs_loaded="):
            vllm_proc["custom_cann_libs_loaded"] = line.split("=", 1)[1]
        elif "=" in line:
            key, value = line.split("=", 1)
            vllm_proc[key] = value
    result["vllm_process"] = vllm_proc if vllm_proc else "not running"
    # 三条 exec 探测各自是否拿到输出：inspect 成功但 exec 全失败（服务停了 / 无 exec 权限）时，
    # 只看 inspect 会把「一条都没采到」报成 ready。
    result["probes"] = {
        "env": bool(env_out.strip()),
        "packages": bool(pkg_out.strip()),
        "process": bool(proc_out.strip()),
    }
    return result


# ---------------------------------------------------------------------------
# 漂移比对
# ---------------------------------------------------------------------------

def validate_snapshot(doc: Any) -> str | None:
    """粗校验一份快照的形状。坏件返回原因，调用方按读取错误处理，不让它半路抛异常。"""
    if not isinstance(doc, dict):
        return "不是 JSON 对象"
    if doc.get("action") != "env-snapshot":
        return "缺少 action: env-snapshot（不是本脚本产出的快照）"
    for key in ("host", "container"):
        if doc.get(key) is not None and not isinstance(doc[key], dict):
            return f"{key} 不是对象"
    container = doc.get("container")
    if isinstance(container, dict):
        for key in ("packages", "runtime_env"):
            if key in container and not isinstance(container[key], dict):
                return f"container.{key} 不是对象"
    return None


def _dig(doc: Any, path: str) -> Any:
    cur = doc
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def diff_snapshots(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """按字段白名单比两份快照 → 漂移清单。

    只比会改变诊断前提的字段（版本、镜像、拓扑相关配置、进程加载的库），不比每次采集
    都在变的温度、功耗、利用率——那些记进去会把真正的漂移淹掉。
    """
    changes: list[dict[str, Any]] = []

    def add(field: str, old: Any, new: Any) -> None:
        if old != new:
            changes.append({"field": field, "before": old, "after": new})

    for field in COMPARABLE_SCALARS:
        add(field, _dig(before, field), _dig(after, field))
    for prefix in COMPARABLE_DICTS:
        # 坏形状按空映射处理：漂移比对不该因为一份手工编辑过的快照整段 traceback
        old_raw, new_raw = _dig(before, prefix), _dig(after, prefix)
        old_map = old_raw if isinstance(old_raw, dict) else {}
        new_map = new_raw if isinstance(new_raw, dict) else {}
        for key in sorted(set(old_map) | set(new_map)):
            add(f"{prefix}.{key}", old_map.get(key), new_map.get(key))
    return {"field_count": len(changes), "changes": changes}


# ---------------------------------------------------------------------------
# 摘要与入口
# ---------------------------------------------------------------------------

def build_summary(snapshot: dict[str, Any]) -> dict[str, Any]:
    """版本矩阵一览：报告与对话里真正要用到的就是这几项。"""
    host = snapshot.get("host") or {}
    npu = host.get("npu") or {}
    container = snapshot.get("container") or {}
    packages = container.get("packages") or {}
    proc = container.get("vllm_process")
    summary: dict[str, Any] = {
        "driver": host.get("driver_version"),
        "npu_count": npu.get("npu_count"),
        "npu_name": next((n.get("name") for n in npu.get("npus", []) if n.get("name")), None),
        "image": container.get("image"),
        "vllm": packages.get("vllm"),
        "vllm_ascend": packages.get("vllm-ascend") or packages.get("vllm_ascend"),
        "torch": packages.get("torch"),
        "torch_npu": packages.get("torch-npu") or packages.get("torch_npu"),
        "runtime_ascend_toolkit_home": (container.get("runtime_env") or {}).get("ASCEND_TOOLKIT_HOME"),
    }
    if isinstance(proc, dict):
        summary["vllm_process_env"] = {
            k: proc.get(k) for k in ("ASCEND_TOOLKIT_HOME", "ATB_HOME_PATH", "custom_cann_libs_loaded")
        }
    return summary


def default_out(mode: str, host: str | None) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    label = host or "local"
    return Path.cwd() / f"env-snapshot-{label}-{stamp}.json"


def take_snapshot(target: Target) -> dict[str, Any]:
    snapshot: dict[str, Any] = {
        "action": "env-snapshot",
        "schema": 1,
        "taken_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "mode": target.mode,
        "target": {"host": target.host, "user": target.user,
                   "port": target.port, "container": target.container},
    }
    snapshot["host"] = collect_host(target)
    if target.container:
        snapshot["container"] = collect_container(target)
    return snapshot


def cmd_diff(args: argparse.Namespace) -> int:
    try:
        before = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        after = json.loads(Path(args.current).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "status": "failed", "error": f"快照读取失败：{exc}"},
                         ensure_ascii=False))
        return EXIT_USAGE
    for label, doc in (("基线", before), ("对比", after)):
        reason = validate_snapshot(doc)
        if reason:
            print(json.dumps({"ok": False, "status": "failed",
                              "error": f"{label}快照不可用：{reason}"}, ensure_ascii=False))
            return EXIT_USAGE
    drift = diff_snapshots(before, after)
    payload = {"ok": True, "action": "env-snapshot-diff", "status": "compared", "drift": drift}
    print(json.dumps(payload, ensure_ascii=False))
    return EXIT_FINDINGS if (drift["field_count"] and args.fail_on_drift) else EXIT_OK


def cmd_collect(args: argparse.Namespace) -> int:
    if args.local and args.host:
        print(json.dumps({"ok": False, "status": "failed",
                          "error": "--local 与 --host 只能选一个"}, ensure_ascii=False))
        return EXIT_USAGE
    if not args.local and not args.host:
        print(json.dumps({"ok": False, "status": "failed",
                          "error": "需要 --local（目标机上直接跑）或 --host（从跳板机 SSH）"},
                         ensure_ascii=False))
        return EXIT_USAGE

    target = Target(
        mode="local" if args.local else "ssh",
        host=None if args.local else args.host,
        user=args.user,
        port=args.port,
        container=args.container,
        dry_run=args.dry_run,
    )
    base = {"action": "env-snapshot", "mode": target.mode,
            "target": {"host": target.host, "user": target.user,
                       "port": target.port, "container": target.container}}

    if target.dry_run:
        # dry-run 也走一遍采集函数：这样给出的命令清单与真跑时同源，不会一处写清单、一处执行
        take_snapshot(target)
        print(json.dumps({**base, "ok": True, "status": "dry-run", "commands": target.plan},
                         ensure_ascii=False))
        return EXIT_OK

    if target.mode == "ssh":
        code, _out, err = target.run("echo ok", timeout=20)
        if code != 0:
            print(json.dumps({**base, "ok": False, "status": "blocked",
                              "error": f"SSH 不可达（只走密钥认证，不弹密码）：{(err or '').strip()[:200]}"},
                             ensure_ascii=False))
            return EXIT_FINDINGS

    snapshot = take_snapshot(target)
    out_path = Path(args.out) if args.out else default_out(target.mode, target.host)
    try:
        atomic_write_text(out_path, json.dumps(snapshot, ensure_ascii=False, indent=2))
    except OSError as exc:
        print(json.dumps({**base, "ok": False, "status": "failed",
                          "error": f"快照写入失败：{exc}"}, ensure_ascii=False))
        return EXIT_FINDINGS

    drift = None
    if args.baseline:
        try:
            before = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(json.dumps({**base, "ok": False, "status": "failed",
                              "error": f"基线快照读取失败：{exc}",
                              "snapshot_path": str(out_path)}, ensure_ascii=False))
            return EXIT_USAGE
        reason = validate_snapshot(before)
        if reason:
            print(json.dumps({**base, "ok": False, "status": "failed",
                              "error": f"基线快照不可用：{reason}",
                              "snapshot_path": str(out_path)}, ensure_ascii=False))
            return EXIT_USAGE
        drift = diff_snapshots(before, snapshot)

    container = snapshot.get("container") or {}
    probes = container.get("probes") or {}
    coverage = {
        "host": bool(snapshot["host"].get("hostname") or snapshot["host"].get("kernel")),
        "npu": bool((snapshot["host"].get("npu") or {}).get("npu_count")),
        # inspect 只证明容器存在；连包版本与环境变量都读不到，等于容器层没采到
        "container": bool(container) and not container.get("error")
                     and (probes.get("env") or probes.get("packages")),
    }
    missing = [name for name, ok in coverage.items()
               if not ok and (name != "container" or target.container)]
    status = "ready" if not missing else "partial"
    payload: dict[str, Any] = {
        **base,
        "ok": not missing,
        "status": status,
        "snapshot_path": str(out_path),
        "version_matrix": build_summary(snapshot),
        "coverage": coverage,
    }
    if missing:
        payload["missing"] = missing
    if drift is not None:
        payload["drift"] = drift
    print(json.dumps(payload, ensure_ascii=False))
    if missing:
        # 采不全就不报成功：读摘要的人要能分清「采到了但为空」与「一条都没采到」
        return EXIT_FINDINGS
    if args.fail_on_drift and drift and drift["field_count"]:
        return EXIT_FINDINGS
    return EXIT_OK


def main() -> int:
    parser = argparse.ArgumentParser(
        description="推理精度诊断的环境快照采集与漂移比对",
        epilog="两种跑法：--local（目标机上直接跑，推荐）或 --host（从跳板机 SSH）。先 --dry-run 看命令。",
    )
    parser.add_argument("--local", action="store_true", help="在目标机上直接采集")
    parser.add_argument("--host", help="从跳板机 SSH 过去采集的目标 IP")
    parser.add_argument("--user", default="root", help="SSH 用户，默认 root")
    parser.add_argument("--port", type=int, default=22, help="SSH 端口，默认 22")
    parser.add_argument("--container", help="目标容器名；省略则只采宿主机层")
    parser.add_argument("--out", help="快照 JSON 输出路径（默认当前目录）")
    parser.add_argument("--baseline", help="基线快照路径：给了就顺带算漂移")
    parser.add_argument("--current", help="与 --baseline 配合的对比快照路径（只比两份文件）")
    parser.add_argument("--dry-run", action="store_true", help="只打印将执行的命令，不碰目标环境")
    parser.add_argument("--fail-on-drift", action="store_true", help="发现漂移时返回 1")
    args = parser.parse_args()

    if args.baseline and args.current:
        return cmd_diff(args)
    if args.current and not args.baseline:
        parser.error("--current 需要与 --baseline 一起用")
    return cmd_collect(args)


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
