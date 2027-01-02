#!/usr/bin/env python3
"""DeepSeek Harness（DSH）会话产物的路径解析——两层产物共用这一个模块。

**两层产物要分清**（目录不同、内容不同、消费者不同，实测如此，不要合并）：

  正文层      `$DSH_HOME/sessions/<工作区>/<会话 id>/` 下的会话日志。文件名**不固定**：通配
              `session*.jsonl.zstd`、`session.jsonl`；会话目录名裸 uuid 与 `session-<uuid>`
              两种写法并存。内容是对话与工具调用正文。
              消费者：`scripts/trace_entry_activity.py`（面板的成本与工具分布）、
              `scripts/session_cost.mjs`。
  用量缓存层  `$DSH_HOME/storages/session_projcache/sessions/<uuid>.json`。文件名
              `<uuid>.json` 与 `session-<uuid>.json` 并存。内容是模型与用量汇总。
              消费者：`scripts/evolve/harness_usage.py`（trace 的模型名与 token 自动填充）。

路径只在这里拼接，两边各取所需：正文层根 `sessions_root(home)`、候选根 `harness_homes()`、
文件名通配 `HARNESS_LOG_PATTERNS`、按会话 id 找日志 `find_session_log(sid)`；用量缓存层根
`projcache_sessions_root()`、按会话 id 得缓存文件路径 `usage_cache_path(sid)`。

**JS / bash 侧的现状**：`scripts/session_cost.mjs` 与 `eval/bench/examples/adapter_bridge.sh`
目前按同一语义手写（各自拼 `DSH_HOME` → `~/.dsh`、各自通配文件名）。本文件是这份语义的
权威说明：两边口径对不上时以这里为准去修手写的那份，改口径先改这里。adapter_bridge.sh
由评测沙箱网络硬隔离一线维护，本模块不引用它。

「为什么候选根不止一个」「为什么两种目录名都试」的实测原因写在 `harness_homes()` 与
`_session_aliases()` 的 docstring 里，是踩过坑的记录，别删。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# 会话日志的文件名**不是固定值**：实测本机 DSH 写的是 `session.v4.jsonl.zstd`，而
# `session_cost.mjs` 与 `trace_entry_activity.py` 原先都写死 `session.jsonl.zstd` —— 于是
# 关联一直失败，成本与工具分布永远是空的，而失败只表现为「本次没记」。按通配找 + 取最新那个。
HARNESS_LOG_PATTERNS = ("session*.jsonl.zstd", "session.jsonl")


def sessions_root(home: Path) -> Path:
    """正文层的会话目录根：`<home>/sessions`。"""
    return Path(home) / "sessions"


def app_harness_roots(base: Path) -> list[Path]:
    """平台数据根下的 `<应用>/harness`（只收 `sessions/` 确实存在的）。读不了就当没有。"""
    out = []
    try:
        entries = sorted(Path(base).iterdir())
    except OSError:
        return out
    for app in entries:
        try:
            if app.is_dir() and (app / "harness" / "sessions").is_dir():
                out.append(app / "harness")
        except OSError:
            continue
    return out


def harness_homes() -> list[Path]:
    """候选的 harness 数据根（按优先级），只返回有可能装会话日志的那些。

    **为什么不止一个**：面板调子进程时环境里不一定带着 `DSH_HOME`。实测过：面板自动重建跑出来
    的明细把 `session_log` 记成 `~/.dsh/sessions 下没有 …`——成本与工具调用整段变空，还覆盖了
    原明细。所以按「环境变量 → 历史默认 → 桌面版放数据的目录」逐个试，不靠一个变量定生死。

    桌面版的目录名按平台是固定位置、但**应用目录名可能变**（`dsh-desktop`、改名后的发行版）：
    这里扫一层 `<平台数据根>/*/harness`，只收 `sessions/` 确实存在的。
    """
    cands: list[Path] = []
    env = os.environ.get("DSH_HOME")
    if env:
        cands.append(Path(env))
    cands.append(Path.home() / ".dsh")
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform.startswith("win"):
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else None
    else:
        xdg = os.environ.get("XDG_DATA_HOME")
        base = Path(xdg) if xdg else (Path.home() / ".local" / "share")
    if base is not None:
        cands.extend(app_harness_roots(base))
    out, seen = [], set()
    for c in cands:
        try:
            key = str(c.resolve())
        except OSError:
            key = str(c)
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def _session_aliases(sid: str) -> list[str]:
    """会话目录的两种写法：裸 uuid 与 `session-<uuid>`。

    实测同一台机器的 `~/.dsh/sessions/<工作区>/` 下两种目录名并存（旧会话裸名、
    新会话带前缀）；只按 trace 里那一种找，另一半会话的成本与工具分布会整段缺席。
    """
    prefixed = sid.startswith("session-")
    base = sid[len("session-"):] if prefixed else sid
    if not base or "/" in base or "\\" in base or ".." in base:
        return []
    # 先试原样，再试另一种写法：同号两种目录并存时按调用方给的形式优先。
    return (["session-" + base, base] if prefixed else [base, "session-" + base])


def find_session_log(sid: str, sessions_root: Path | list[Path] | None = None):
    """会话 id → 会话日志路径；找不到返回 (None, 原因)。

    `sessions_root` 可以是单个根（测试用）或一组根；不传就按 `harness_homes()` 逐个找，
    取第一个真有这一单的——面板调子进程时环境里常常没有 `DSH_HOME`。
    会话目录的两种写法（裸 uuid / `session-<uuid>`）都试。
    """
    # 不写成 sessions_root(h)：参数名与上面的层函数同名，会被遮住。
    if sessions_root is None:
        roots = [h / "sessions" for h in harness_homes()]
    elif isinstance(sessions_root, (list, tuple)):
        roots = [Path(r) for r in sessions_root]
    else:
        roots = [Path(sessions_root)]
    tried = []
    for root in roots:
        if not root.is_dir():
            tried.append(f"{root}（不存在）")
            continue
        try:
            workspaces = sorted(root.iterdir())
        except OSError:
            tried.append(f"{root}（读不了）")
            continue
        for ws in workspaces:
            for name in _session_aliases(sid):
                d = ws / name
                if not d.is_dir():
                    continue
                found = []
                for pat in HARNESS_LOG_PATTERNS:
                    found += [p for p in d.glob(pat) if p.is_file()]
                if found:
                    return max(found, key=lambda p: p.stat().st_mtime), None
        tried.append(str(root))
    return None, "试过这些会话日志根都没有 " + sid + "：" + "；".join(tried)


def projcache_sessions_root(root: Path | None = None) -> Path:
    """用量缓存层的会话记录根：`<root>/storages/session_projcache/sessions`。

    `root` 显式给出时**直接当 sessions 目录用**（`evolve/harness_usage.read_session(root=…)`
    的注入口，测试注入就是传这个），不再往下拼。否则 `DSH_HOME` → `~/.dsh`。
    无 home 的 CI/容器：没有会话库可读，返回一个不存在的占位路径 `.dsh-sessions-unavailable`
    ——调用方拿它查文件必然落空，行为与「没有数据」一致。
    """
    if root is not None:
        return Path(root)
    home = os.environ.get("DSH_HOME")
    if home:
        base = Path(home)
    else:
        try:
            base = Path.home() / ".dsh"
        except (RuntimeError, OSError):
            # 无 home 的 CI/容器：没有会话库可读，返回一个不存在的路径。
            return Path(".dsh-sessions-unavailable")
    return base / "storages" / "session_projcache" / "sessions"


def usage_cache_path(sid: str) -> Path | None:
    """会话 id → 用量缓存文件路径（用量缓存层的规范形态）；形状不合法返回 None。

    基名用**裸 uuid**：`<root>/storages/session_projcache/sessions/<uuid>.json`；
    `session-<uuid>` 写法剥前缀后给同一路径。校验规则复用 `_session_aliases`
    （含 `/`、`\\`、`..` 或剥完为空的 id 都不合法）。
    目录里实际存的文件名两种都有（`<uuid>.json` 与 `session-<uuid>.json`），要
    「哪个真存在读哪个」走 `evolve/harness_usage._session_file`；本函数只给规范路径，
    不做存在性检查。
    """
    aliases = _session_aliases(sid)
    if not aliases:
        return None
    base = aliases[0]
    if base.startswith("session-"):
        base = base[len("session-"):]
    return projcache_sessions_root() / (base + ".json")
