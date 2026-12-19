#!/usr/bin/env python3
"""_kb_sync.py —— 知识库读侧同步的库层（fetch / 条件合并 / 只读状态）。

CLI 与行为说明在 `scripts/kb_sync.py`：那是人读入口，用法、结果字段契约与退出码都在
它的模块注释里。这里只放实现与常量。

为什么拆成两个文件：CLI 参数与结果渲染只是薄薄一层，而同步逻辑被诊断建单、续接检查、
导入流程与面板反复 import（见 `trace_begin.py` / `kb_drift.py` / `import_trace.py`）。
放在同一个文件里时，改一条 git 行为要在参数定义与实现之间来回跳。

settings 的实现已单独收到 `_settings.py`：本模块 import 并 re-export 那几个名字，
`kb_sync.py` 再把它们整体暴露回原名空间，`import kb_sync; kb_sync.load_settings(...)`
这类既有调用不变。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

# 写锁只作为兼容补丁点留在这里：`_settings.save_settings` 经 `sys.modules["kb_sync"]`
# 取它，调用方与测试的 `mock.patch.object(kb_sync, "log_lock")` 才会打到写路径上。
from exec_log_path import log_lock  # noqa: F401
from _settings import (  # noqa: F401  （re-export：kb_sync 的既有属性）
    CHECK_MINUTES_MAX, CHECK_MINUTES_MIN, DEFAULT_BRANCH, DEFAULT_CHECK_MINUTES,
    DEFAULT_REMOTE, DEFAULT_TIMEOUT, SCHEMA_SETTINGS, SETTINGS_REL,
    SettingsCasConflict, SettingsError, _as_bool, _write_json, clamp_check_minutes,
    default_branch, default_settings, load_settings, normalize_identity, normalize_sync,
    normalize_target, repo_root, save_settings, settings_path, settings_sha256,
)

SCHEMA_STATE = "ascend-sleuth-kb-sync-state/1"
STATE_REL = Path(".local") / "kb-sync-state.json"
FAILURE_COOLDOWN_S = 600
# fetch 失败时保留的 git 原始输出上限（字符）。状态文件与面板都读这一份。
FETCH_ERROR_LIMIT = 300
SURFACE_KEYS = ("knowledge", "routing", "reference", "methodology", "panel", "other")

# 合并前归档本地未跟踪文件的位置（主检出、gitignored）。与 signals 的 `.swept/` 分开：
# 那边是「周批 PR 被丢弃时可取回」，这边是「上游已经带上同名文件，本地这份只是撞名」。
ARCHIVE_REL = Path(".local") / "kb-sync-archive"
# 允许自动归档的目录：本地运行时件，之后会被上游跟踪。不在这些目录里的同名文件只报不挪。
AUTO_ARCHIVE_DIRS = ("proposals/signals/",)
# 面板与 trace 一次最多显示这么多路径；超过就不自动合并（截断的清单不足以判断）。
COLLISION_LIMIT = 50


def state_path(root: Path) -> Path:
    return repo_root(root) / STATE_REL


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _parse_iso(text: str):
    try:
        value = datetime.fromisoformat(str(text or "").strip())
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value


# ---------------------------------------------------------------- 失败缓存

def load_state(root: Path) -> dict:
    empty = {"schema": SCHEMA_STATE, "last_ok_at": "", "attempted_at": "",
             "reason": "", "source": "", "remote": "", "branch": "", "fetch_error": ""}
    path = state_path(root)
    if not path.is_file():
        return empty
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return empty
    if not isinstance(raw, dict):
        return empty
    out = dict(empty)
    for key in empty:
        if key in raw:
            out[key] = raw[key]
    return out


def save_state(root: Path, state: dict) -> bool:
    try:
        _write_json(state_path(root), state)
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- 面板上次读数缓存

# 知识库同步页「进页先出上次读数」的落盘件：`--show` 成功时写入，`--cached` 读出时间。
# 只存时间戳与最近一次 --show 的结果本体，供人排查；面板目前只消费 `cached_at`。
# 锚主检出（repo_root），worktree 会话与主检出会话共享同一份。
PANEL_CACHE_REL = Path(".local") / "kb-panel-cache.json"
SCHEMA_PANEL_CACHE = "ascend-sleuth-panel-cache/1"


def panel_cache_path(root: Path) -> Path:
    return repo_root(root) / PANEL_CACHE_REL


def save_panel_cache(root: Path, result: dict) -> bool:
    try:
        _write_json(panel_cache_path(root),
                    {"schema": SCHEMA_PANEL_CACHE, "at": now_iso(), "result": result})
        return True
    except OSError:
        return False


def load_panel_cache_at(root: Path) -> str:
    """缓存文件里上次读数的时间（ISO 字符串）；没有缓存或读不出时回空串。"""
    try:
        raw = json.loads(panel_cache_path(root).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return ""
    if not isinstance(raw, dict):
        return ""
    return str(raw.get("at") or "")


def _cooling_down(state: dict) -> bool:
    """上次失败是否还在 10 分钟窗口内。只认有原因且时间可解析的记录。"""
    if not str(state.get("reason") or "").strip():
        return False
    attempted = _parse_iso(state.get("attempted_at"))
    if attempted is None:
        return False
    return (datetime.now(timezone.utc) - attempted).total_seconds() < FAILURE_COOLDOWN_S


# ---------------------------------------------------------------- 部署声明

def deployment_sync_mode(root: Path) -> str:
    """只读 `sleuth.config.yaml` 的 `sync.mode`；其它段写坏不影响离线声明。"""
    path = Path(root) / "sleuth.config.yaml"
    if not path.is_file():
        return "auto"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return "auto"
    try:
        import yaml
        doc = yaml.safe_load(text) or {}
        sync = doc.get("sync") if isinstance(doc, dict) else None
        mode = sync.get("mode") if isinstance(sync, dict) else None
        return "offline" if str(mode or "").strip().lower() == "offline" else "auto"
    except Exception:
        # 最小环境或 YAML 语法坏时只按缩进找 sync.mode，保证 offline 不被吞。
        in_sync = False
        for line in text.splitlines():
            if re.match(r"^sync:\s*(?:#.*)?$", line):
                in_sync = True
                continue
            if in_sync and line.strip() and not line.startswith((" ", "\t", "#")):
                break
            if in_sync:
                match = re.match(r"^\s+mode:\s*[\"']?([^\"'#\s]+)", line)
                if match:
                    return "offline" if match.group(1).lower() == "offline" else "auto"
        return "auto"

def run_git(args, cwd: Path, timeout: float):
    """跑一条 git 命令。stdout/stderr 一律按 UTF-8 解码。"""
    return subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True,
        timeout=timeout, encoding="utf-8", errors="replace",
    )


# fetch 失败要留给读者看的原始输出：git 的 fatal / error 行通常才带得上原因。
# 凭据覆盖：任意 scheme 的 URL userinfo（含密码里带 @）与常见 token 查询参数。
_URL_USERINFO = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)[^/\s]*@")
_URL_QUERY_SECRET = re.compile(
    r"([?&](?:token|access_token|private_token|oauth_token|api_key|apikey|secret_key|"
    r"password|key|secret|signature|sig)=)[^&\s'\"]+",
    re.I)
_FATAL_LINE = re.compile(r"^(?:fatal|error):", re.I)


def redact_secrets(text: str) -> str:
    """抹掉 URL 里的账号密码与查询串里的凭据。git 的报错会带远端地址。"""
    out = _URL_USERINFO.sub(r"\1***@", str(text or ""))
    return _URL_QUERY_SECRET.sub(r"\1***", out)


# ANSI 转义序列与控制字符不上屏也不落状态文件：远端 banner 可能带颜色序列。
_ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _strip_control(text: str) -> str:
    return _CONTROL_CHARS.sub("", _ANSI_ESCAPE.sub("", str(text)))


def _clean_line(line: str) -> str:
    """一行 git 输出 → 可上屏的一行：去掉转义序列、脱敏与截断。"""
    return redact_secrets(_strip_control(line))[:FETCH_ERROR_LIMIT]


def _last_line_matching(text: str, pattern) -> str:
    """多行输出 → 最后一条匹配 pattern 的行（未脱敏）；没有匹配返回空串。"""
    for line in reversed(str(text or "").splitlines()):
        line = line.strip()
        if line and pattern.search(line):
            return line
    return ""


def _last_fatal_line(text: str) -> str:
    """多行输出 → 一行：优先取最后一条 fatal / error 行，再脱敏与截断。"""
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    if not lines:
        return ""
    picked = lines[-1]
    for line in reversed(lines):
        if _FATAL_LINE.match(_strip_control(line)):
            picked = line
            break
    return _clean_line(picked)


def fetch_error_of(proc, reason: str = "") -> str:
    """git fetch 的失败输出 → 一行（脱敏、截断）。

    按归类取对应的那一行：`credential` 取 ssh / git 认不出凭据的行（`Permission denied
    (publickey)`、`Host key verification failed.`），`lock` 取锁冲突行，权限拒绝与网络同理。
    取不到时退回末条 fatal / error 行。凭据行特别要按归类取：ssh 自己那行没有 `fatal:`
    前缀，而 git 收尾那句 `fatal: Could not read from remote repository.` 不带原因，
    只认末条 fatal 行会把真正的原因丢掉。
    """
    text = (proc.stderr or "") + "\n" + (proc.stdout or "")
    pattern = _REASON_LINE.get(reason)
    picked = _last_line_matching(text, pattern) if pattern is not None else ""
    return _clean_line(picked) if picked else _last_fatal_line(text)


def timeout_error_of(exc) -> str:
    """超时被 kill 的 git 也可能已经吐出错误行；有就一起留存。"""
    text = getattr(exc, "stderr", None) or getattr(exc, "output", None) or ""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    return _last_fatal_line(text)


# 认不出凭据：https（401/403 / Authentication failed）与 SSH（publickey、host key、
# 认不出 identity）两种都收。SSH 的这几行是 ssh 自己打的，不带 fatal: 前缀——
# `fetch_error_of` 会专门挑出来当上屏原文。
_CREDENTIAL_ERROR = re.compile(
    r"authentication failed|could not read username|terminal prompts disabled|"
    r"permission denied \(publickey\)|returned error: 40[13]|"
    r"host key verification failed|no such identity",
    re.I)
# 网络/代理/TLS 一类：git 与 libcurl 的常见文案都收进来，别只认前三条。
# 刻意不写裸的 ssl / tls / proxy：主机名或路径里带这些词时，404 也会被误归到网络。
_NETWORK_ERROR = re.compile(
    r"could not resolve|failed to connect|connection (?:refused|reset|timed out)|"
    r"operation timed out|network is unreachable|no route to host|"
    r"ssl_connect|ssl_error|ssl routines|ssl certificate|openssl|gnutls|"
    r"handshake|certificate (?:verification|verify|problem|has expired)|"
    r"self[- ]signed|empty reply from server|tunnel failed|"
    r"proxy (?:connect|connection|error|authentication)|(?:from|to|via) proxy|"
    r"rpc failed|remote end hung up|early eof|"
    r"recv failure|send failure|returned error: 5\d\d",
    re.I)
# ref 锁：只认 git 的锁冲突文案，别把 "blocked" 里的 lock 字样或临时文件创建失败当成锁。
_LOCK_ERROR = re.compile(
    r"cannot lock|unable to lock|lock(?:ed|ing)? (?:ref|file)|\.lock\b|"
    r"reference.*locked|ref lock",
    re.I)
# 权限拒绝：沙箱或文件权限不让 git 写检出。两条失败路径都收：写 FETCH_HEAD（permission
# denied / operation not permitted），以及 --no-write-fetch-head 之后的写对象（insufficient
# permission / failed to write object）。
# 比对顺序见 fetch_failure_reason：SSH 凭据失败里的 "Permission denied (publickey)" 先归凭据。
_PERMISSION_ERROR = re.compile(
    r"permission denied|access is denied|operation not permitted|"
    r"insufficient permission|failed to write object",
    re.I)


# 归类 → 该在 stderr 里找的那一行。取行要跟着归类走：同一段 stderr 里可能同时出现
# ref 锁与凭据字样，只取末条 fatal 行会让横幅的「原因」与「详情」对不上。
_REASON_LINE = {
    "lock": _LOCK_ERROR,
    "credential": _CREDENTIAL_ERROR,
    "permission-denied": _PERMISSION_ERROR,
    "network": _NETWORK_ERROR,
}


def fetch_failure_reason(proc) -> str:
    """失败原因归类：ref 锁 → 凭据 → 权限拒绝 → network → exit-<码>。

    凭据类（401 / 403 / 认不出用户名 / SSH host key 与 publickey）不归到 network：带读者
    往网络与代理上查会查错方向。权限拒绝排在凭据之后：SSH 的 `Permission denied (publickey)`
    是认不出凭据，不是沙箱拒绝。权限拒绝同时覆盖写 `FETCH_HEAD` 与写对象两条文案，见
    `_PERMISSION_ERROR`。其余分不出类的仍回 `exit-<码>`，不编造原因。
    """
    text = (proc.stderr or "") + "\n" + (proc.stdout or "")
    if _LOCK_ERROR.search(text):
        return "lock"
    if _CREDENTIAL_ERROR.search(text):
        return "credential"
    if _PERMISSION_ERROR.search(text):
        return "permission-denied"
    if _NETWORK_ERROR.search(text):
        return "network"
    code = proc.returncode if isinstance(proc.returncode, int) else 1
    return f"exit-{code}"


def _run_fetch(root: Path, argv, timeout: float):
    """跑一次 fetch。→ (proc, reason, error)：超时与起不来时 proc 为 None 并给出归类。"""
    try:
        proc = run_git(argv, root, timeout)
    except subprocess.TimeoutExpired as exc:
        return None, "timeout", timeout_error_of(exc)
    except (OSError, subprocess.SubprocessError):
        return None, "exit-1", ""
    return proc, "", ""


def _lacks_no_write_fetch_head(proc) -> bool:
    """git 2.29 之前不认 `--no-write-fetch-head`：stderr 报 unknown / unrecognized option。

    老 git 上这条参数会让 fetch 直接失败，先去掉重试一次再谈归类。
    """
    text = (proc.stderr or "") + "\n" + (proc.stdout or "")
    if "no-write-fetch-head" not in text:
        return False
    return bool(re.search(r"unknown option|unrecognized option", text, re.I))


def _git_text(root: Path, args, timeout: float):
    try:
        proc = run_git(args, root, timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return (proc.stdout or "").strip()


def _remote_url(root: Path, name: str, timeout: float):
    if not name:
        return None
    return _git_text(root, ["remote", "get-url", name], timeout)


def _url_key(url: str):
    """远端 URL → (host, path)。只比 host 与 path，不比远端别名。"""
    text = str(url or "").strip()
    if not text:
        return None
    scheme, host, path = "", "", ""
    match = re.match(r"^(?P<scheme>[A-Za-z][A-Za-z0-9+.-]*)://(?P<rest>.+)$", text)
    if match:
        scheme = match.group("scheme").lower()
        authority, _, path = match.group("rest").partition("/")
        host = authority.rsplit("@", 1)[-1]
        if host.startswith("["):
            host = host.split("]")[0].lstrip("[")
        elif ":" in host:
            host = host.rsplit(":", 1)[0]
    elif re.match(r"^[^/\\]+@[^:]+:.+$", text):
        scheme = "ssh"
        userhost, _, path = text.partition(":")
        host = userhost.rsplit("@", 1)[-1]
    elif re.match(r"^[^/\\]+:.+$", text) and not re.match(r"^[A-Za-z]:[\\/]", text):
        scheme = "ssh"
        host, _, path = text.partition(":")
    else:
        scheme = "local"
        path = text
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    if not host:
        try:
            path = str(Path(path).resolve())
        except (OSError, ValueError):
            pass
    return host.lower(), path


def same_repo(root: Path, remote: str, timeout: float, identity_remote: str = DEFAULT_REMOTE):
    """配置的同步源与归属仓的 host+path 是否一致；取不到返回 None。"""
    remote_url = _remote_url(root, remote, timeout)
    identity_url = _remote_url(root, identity_remote, timeout)
    left, right = _url_key(remote_url), _url_key(identity_url)
    if left is None or right is None:
        return None
    return left == right


def _merge_in_progress(root: Path, timeout: float) -> bool:
    for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"):
        text = _git_text(root, ["rev-parse", "--git-path", name], timeout)
        if not text:
            continue
        path = Path(text)
        if not path.is_absolute():
            path = root / path
        if path.exists():
            return True
    return False


def classify_surface(path: str) -> str:
    path = str(path or "").replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    if path.startswith("knowledge/"):
        return "knowledge"
    if path.startswith("triage-tree.d/") or path == "triage-tree.yaml":
        return "routing"
    if path.startswith("references/"):
        return "reference"
    if path.startswith("skills/"):
        return "methodology"
    if path.startswith("dsh-plugins/"):
        return "panel"
    return "other"


# ---------------------------------------------------------------- 合并前同名文件
#
# `git merge --ff-only` 遇到「上游本次新增或修改、本机同名且未跟踪」的文件会整次中止：
#   error: The following untracked working tree files would be overwritten by merge
# 这类文件只有本地运行时件会有（现在只有 `proposals/signals/`：写时未跟踪，周批 sweep 后
# 变成上游跟踪文件），下称「同名文件」。同名文件必须在合并前处理：合并失败之后只能从 git
# 原文反推路径，而那段原文没有留在结果里。

def _norm_repo_path(path: str) -> str:
    """git 输出的路径 → 仓库相对路径（统一正斜杠、去掉开头的 ./）。"""
    text = str(path or "").replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text


def _safe_rel(rel: str) -> bool:
    """仓库相对路径、且不含 `..`：git 输出的路径只做词法判断，不解析符号链接。"""
    path = Path(rel)
    return not path.is_absolute() and ".." not in path.parts


def _untracked_set(root: Path, timeout: float):
    """本机未跟踪、且不被 gitignore 覆盖的文件集合；取不到返回 None。

    被 gitignore 覆盖的文件不算同名文件：实测 `git merge --ff-only` 会直接覆盖它们
    （不报错），把它们归档反而改了 .gitignore 的语义。
    """
    text = _git_text(root, ["ls-files", "--others", "--exclude-standard", "-z"], timeout)
    if text is None:
        return None
    return {p for p in text.split("\0") if p}


def collision_paths(root: Path, remote_ref: str, timeout: float):
    """上游本次新增或修改、本机同名且未跟踪的路径（会挡住 ff-only 合并的那些）。

    只读。取不到时返回 None——调用方按未知处理。
    """
    if not remote_ref:
        return None
    text = _git_text(
        root, ["diff", "--name-only", "--no-renames", "-z", "--diff-filter=AM",
               f"HEAD..{remote_ref}"], timeout)
    if text is None:
        return None
    untracked = _untracked_set(root, timeout)
    if untracked is None:
        return None
    out = []
    for rel in text.split("\0"):
        rel = _norm_repo_path(rel)
        if not rel or not _safe_rel(rel):
            continue
        full = Path(root) / rel
        if not full.exists() and not full.is_symlink():
            continue
        # 未跟踪的文件与非空目录都会让 merge 中止；空目录 git 自己能替换成文件，不算。
        # `ls-files --others` 只列目录里的文件，目录本身要按形态单独收。
        # 目录只在里面有「未被忽略的未跟踪文件」时才会挡 merge；空目录或内容全被忽略时
        # git 能直接替换成文件（实测 rc 0）。用未跟踪文件集合判目录内容，省掉读目录。
        if rel in untracked or (full.is_dir()
                               and any(item.startswith(rel + "/") for item in untracked)):
            out.append(rel)
    return out


def auto_archive_path(path: str) -> bool:
    """这个路径是否在自动归档目录内（本地运行时件，之后会被上游跟踪）。"""
    rel = _norm_repo_path(path)
    return any(rel.startswith(prefix) for prefix in AUTO_ARCHIVE_DIRS)


def _archive_dest(root: Path, stamp: str) -> Path:
    """本次归档的目录；同一秒内跑两次时加序号。创建用独占模式，不覆盖已有的。

    `FileExistsError` 只有「时间戳目录已经存在」才能重试。父级不是目录时，Windows 上
    `Path.mkdir(parents=True)` 也会抛 `FileExistsError`（从父级带上来），当成重号会无限重试。
    """
    base = repo_root(Path(root)) / ARCHIVE_REL
    n = 1
    while n <= 1000:
        dest = base / (stamp if n == 1 else f"{stamp}-{n}")
        try:
            dest.mkdir(parents=True, exist_ok=False)
            return dest
        except FileExistsError:
            if dest.is_dir():
                n += 1
                continue
            raise
    raise OSError(f"归档目录建不出来：{base} 下重号超过上限")


def archive_collisions(root: Path, paths) -> tuple:
    """把同名文件按相对路径移进 `.local/kb-sync-archive/<时间戳>/`。

    → (moved, dest_dir, error)。error 非空时 moved 里是已经移走的那些，调用方按返回值处理。
    """
    root = Path(root)
    if not paths:
        return [], Path(""), ""
    try:
        dest_root = _archive_dest(root, datetime.now().astimezone().strftime("%Y%m%d-%H%M%S"))
    except OSError as exc:
        return [], Path(""), str(exc)
    moved = []
    for rel in paths:
        try:
            dst = dest_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(root / rel), str(dst))
        except OSError as exc:
            return moved, dest_root, str(exc)
        moved.append(rel)
    return moved, dest_root, ""


def _fill_collisions(result: dict, root: Path) -> None:
    """把同名文件分成「可自动归档」与「会挡住合并」两档；目录只报不挪。

    文件与符号链接可以整体移走；目录移走等于搬用户的数据，交给读者处理。
    """
    collisions = result.get("collisions")
    if not isinstance(collisions, list):
        result["collisions_archive"] = []
        result["collisions_block"] = []
        result["collisions_truncated"] = False
        return
    archiveable, blocked = [], []
    for rel in collisions:
        full = Path(root) / rel
        if auto_archive_path(rel) and (full.is_file() or full.is_symlink()):
            archiveable.append(rel)
        else:
            blocked.append(rel)
    result["collisions_archive"] = archiveable[:COLLISION_LIMIT]
    result["collisions_block"] = blocked[:COLLISION_LIMIT]
    result["collisions_truncated"] = len(collisions) > COLLISION_LIMIT
    result["collisions"] = collisions[:COLLISION_LIMIT]


def _empty_base(remote: str, branch: str, config: str, config_error: str = "") -> dict:
    return {
        "ok": False,
        "remote": remote,
        "branch": branch,
        "local_rev": "unknown",
        "remote_rev": None,
        "behind": "unknown",
        "ahead": "unknown",
        "equivalent_local_commits": [],
        "surface": {key: 0 for key in SURFACE_KEYS},
        # 合并前同名文件：上游本次新增/修改、本机同名的未跟踪文件（含非空目录）。None = 还没算或算不出。
        "collisions": None,
        "collisions_archive": [],
        "collisions_block": [],
        "collisions_truncated": False,
        # 本次合并前归档掉的文件与目录（只在合并路径上非空）。
        "rescued": [],
        "archive_dir": "",
        "archive_error": "",
        "merge": "none",
        "reason": "",
        "skipped": False,
        "enabled": True,
        "offline": False,
        "config": config,
        "same_repo": None,
        "identity_remote": DEFAULT_REMOTE,
        "identity_url": "",
        "identity_explicit": False,
        "identity_resolved": False,
        # 合并提示要用合并前的坐标；不属于必需字段，但人读输出与 trace 提示都读它。
        "local_rev_before": "unknown",
        "behind_before": "unknown",
        "last_ok_at": "",
        "attempted_at": "",
        "last_reason": "",
        "last_source": "",
        "last_error": "",
        "fetch_error": "",
        "config_error": config_error,
    }


def local_snapshot(root: Path, remote: str, branch: str, *, timeout: float = DEFAULT_TIMEOUT,
                   config: str = "file", config_error: str = "", enabled: bool = True,
                   identity: dict = None, ignore_disabled: bool = False) -> dict:
    """只读本机 git 状态（不联网），填 local_rev / 远端 ref / 落后数 / 改动面。

    `identity` 是 settings 的归属仓（`{"remote", "explicit"}`，缺省按 origin 且未显式）；
    `same_repo` 拿它的 URL 与 `remote` 的 URL 比。`enabled` 由调用方从 settings 的 sync 段
    带进来，`offline` 就地读 sleuth.config.yaml；两者只读本地文件，`--show` 因此能给出真实
    状态而不联网。关闭或离线时 `ok: false` 并写对应 reason，但仍照常算落后数与改动面
    （面板要显示"落后多少、为什么没同步"）。`ignore_disabled=True` 时不因关闭写 reason
    （`--check` 与带 `--force` 的手动路径用），`enabled` 字段仍照实上报。
    """
    root = Path(root)
    identity = identity if isinstance(identity, dict) else {}
    identity_remote = str(identity.get("remote") or DEFAULT_REMOTE)
    result = _empty_base(remote, branch, config, config_error)
    result["enabled"] = bool(enabled)
    result["offline"] = deployment_sync_mode(root) == "offline"
    identity_url = _remote_url(root, identity_remote, timeout) if identity_remote else None
    result.update(identity_remote=identity_remote,
                  identity_url=identity_url or "",
                  identity_explicit=bool(identity.get("explicit")),
                  identity_resolved=bool(identity_url))

    def finish(res: dict) -> dict:
        if res["offline"]:
            res.update(ok=False, reason="offline", merge="none")
        elif not res["enabled"] and not ignore_disabled:
            res.update(ok=False, reason="disabled", merge="none")
        return res

    state = load_state(root)
    result["last_ok_at"] = str(state.get("last_ok_at") or "")
    result["attempted_at"] = str(state.get("attempted_at") or "")
    result["last_reason"] = str(state.get("reason") or "")
    result["last_error"] = str(state.get("fetch_error") or "")
    result["last_source"] = str(state.get("source") or "")
    if _git_text(root, ["rev-parse", "--git-dir"], timeout) is None:
        result["reason"] = "not-a-repo"
        return finish(result)
    result["local_rev"] = _git_text(root, ["rev-parse", "--short", "HEAD"], timeout) or "unknown"
    result["local_rev_before"] = result["local_rev"]
    result["same_repo"] = same_repo(root, remote, timeout, identity_remote) if remote else None
    remote_ref = f"{remote}/{branch}" if remote and branch else ""
    if not remote_ref:
        return finish(result)
    remote_rev = _git_text(root, ["rev-parse", "--short", remote_ref], timeout)
    if not remote_rev:
        return finish(result)
    result["remote_rev"] = remote_rev
    behind = _git_text(root, ["rev-list", "--count", f"HEAD..{remote_ref}"], timeout)
    ahead = _git_text(root, ["rev-list", "--count", f"{remote_ref}..HEAD"], timeout)
    if behind is not None and behind.isdigit():
        result["behind"] = int(behind)
        result["behind_before"] = int(behind)
    if ahead is not None and ahead.isdigit():
        result["ahead"] = int(ahead)
    diff = _git_text(root, ["diff", "--name-only", f"HEAD..{remote_ref}"], timeout)
    counts = {key: 0 for key in SURFACE_KEYS}
    for line in (diff or "").splitlines():
        if line.strip():
            counts[classify_surface(line)] += 1
    result["surface"] = counts
    # 上游这次会带上、而本机同名且未跟踪的文件：它们会挡住 ff-only 合并（见 collision_paths）。
    # `--show` 不联网也算得出来，面板据此在点同步之前预告会发生什么。
    result["collisions"] = collision_paths(root, remote_ref, timeout)
    _fill_collisions(result, root)
    result["ok"] = True
    return finish(result)


# ---------------------------------------------------------------- 同步主流程

def sync(root: Path, *, do_fetch: bool = True, do_merge: bool = False,
         honor_auto_merge: bool = False, timeout: float = DEFAULT_TIMEOUT,
         force: bool = False, ignore_enabled: bool = False,
         probe_on_denied: bool = False, source: str = "auto") -> dict:
    """fetch（可选条件 ff-only 合并）→ 结果映射。任何失败都返回结果，不抛给调用方。

    `force=True` 跳过失败缓存：手动同步要能立刻重试，否则刚失败过的网络在 10 分钟内
    点几次都只会拿回同一份缓存。自动同步（建单、续接漂移检查）不加这个参数。
    `ignore_enabled=True`（`--check` 用）与 `force=True`（手动路径）不看 `sync.enabled`：
    两种情况照常联网，结果里的 `enabled` 仍按设置照实上报。离线声明仍拦下它们。
    `probe_on_denied=True`（`--check` 用）在 fetch 被权限拒绝时改用只读探测，详见
    `_probe_on_denied`；手动路径保持失败返回。
    `source` 记本次尝试是谁发起的（`check` / `manual` / `auto`）：面板据此分辨"后台提醒
    检查失败"与"你的同步失败"，不必猜状态文件是谁写的。
    """
    root = Path(root)
    settings, config, config_error = load_settings(root)
    sync_cfg = settings["sync"]
    identity = settings.get("identity")
    remote, branch = sync_cfg["remote"], sync_cfg["branch"]
    # force 只跳失败缓存，但手动路径也靠它绕过 enabled——面板「立即同步」就是
    # `--merge --force`，两个语义在同一个参数上。
    ignore_disabled = bool(force or ignore_enabled)
    result = local_snapshot(root, remote, branch, timeout=timeout, config=config,
                            config_error=config_error, enabled=sync_cfg["enabled"],
                            identity=identity, ignore_disabled=ignore_disabled)

    if result["offline"]:
        return result
    if not result["enabled"] and not ignore_disabled:
        return result
    if do_fetch and not force and _cooling_down(load_state(root)):
        state = load_state(root)
        result.update(ok=False, skipped=True, reason=str(state.get("reason") or "recent-failure"),
                      attempted_at=str(state.get("attempted_at") or ""),
                      fetch_error=str(state.get("fetch_error") or ""))
        return result

    if not do_fetch:
        return result

    if result["reason"] == "not-a-repo":
        return result
    if _remote_url(root, remote, timeout) is None:
        result.update(ok=False, reason="no-remote")
        return result

    argv = ["fetch", "--no-tags", "--no-write-fetch-head", remote, branch]
    proc, fail_reason, fail_error = _run_fetch(root, argv, timeout)
    if proc is None:
        return _record_fetch_failure(root, result, fail_reason, fail_error, source)
    if proc.returncode != 0 and _lacks_no_write_fetch_head(proc):
        # 老 git（2.29 之前）不认该选项：去掉它重试一次。全仓没有 FETCH_HEAD 消费点，
        # 老 git 上写 FETCH_HEAD 只多一次本地写，不改变合并用的 ref。
        proc, fail_reason, fail_error = _run_fetch(
            root, ["fetch", "--no-tags", remote, branch], timeout)
        if proc is None:
            return _record_fetch_failure(root, result, fail_reason, fail_error, source)
    if proc.returncode != 0:
        reason = fetch_failure_reason(proc)
        error = fetch_error_of(proc, reason)
        if probe_on_denied and reason == "permission-denied":
            return _probe_on_denied(root, result, remote=remote, branch=branch,
                                    timeout=timeout, fetch_error=error, source=source)
        return _record_fetch_failure(root, result, reason, error, source)

    _record_fetch_ok(root, remote, branch, source)
    fresh = local_snapshot(root, remote, branch, timeout=timeout, config=config,
                           config_error=config_error, enabled=sync_cfg["enabled"],
                           identity=identity, ignore_disabled=ignore_disabled)
    result.update(fresh)
    result.update(ok=True, reason="", skipped=False, offline=False,
                  local_rev_before=fresh.get("local_rev_before", "unknown"),
                  behind_before=fresh.get("behind_before", "unknown"))

    if not do_merge:
        return result
    # 归属仓显式配置却解析不到：先拦下，不拿同步源猜合并基准。
    if fresh.get("identity_explicit") and not fresh.get("identity_resolved"):
        result.update(merge="none", reason="identity-unresolved")
        return result
    # 同步源与归属仓不同源时只拉不合并：合并会把另一个仓的提交带进当前检出。
    if fresh.get("same_repo") is False:
        result.update(merge="none", reason="same-repo")
        return result
    if fresh["behind"] in (0, "unknown"):
        return result
    if honor_auto_merge and not sync_cfg["auto_merge"]:
        result["reason"] = "auto-merge-off"
        return result

    reason = _merge_blocker(root, branch, f"{remote}/{branch}", timeout)
    if reason == "not-ancestor":
        # 双方各有提交时，本机的提交可能只是远端已有改动的副本（cherry-pick / rebase）。
        # 有同内容就停止同步，把提交清单交回面板提示复核，不替读者覆盖本地提交。
        equivalent = _equivalent_local_commits(root, f"{remote}/{branch}", timeout)
        if equivalent:
            result.update(merge="none", reason="local-commits-in-remote",
                          equivalent_local_commits=equivalent)
            return result
    if reason:
        result["reason"] = reason
        return result

    # 上游这次带上的文件里，本机有同名未跟踪副本的：先归档 `proposals/signals/` 里的那些，
    # 再合并。其余同名文件或目录一个都不挪——自动搬走用户自己放的文件比这次失败更糟。
    collisions = result.get("collisions")
    if collisions:
        blocked = result.get("collisions_block") or []
        archiveable = result.get("collisions_archive") or []
        if blocked or result.get("collisions_truncated"):
            result["reason"] = "untracked-collision"
            return result
        moved, dest, error = archive_collisions(root, archiveable)
        result["rescued"] = moved
        result["archive_dir"] = str(dest) if moved else ""
        if error:
            result.update(reason="untracked-collision", archive_error=error)
            return result

    result["local_rev_before"] = fresh["local_rev"]
    result["behind_before"] = fresh["behind"]
    # 合并后 HEAD 已前移，after 的改动面是合并后 HEAD..远端（恒为 0）；本次合并带进来的
    # 改动面在合并前的 fresh 里，合并成功后放回去。
    incoming_surface = dict(fresh.get("surface") or {})
    remote_ref = f"{remote}/{branch}"
    try:
        merged = run_git(["merge", "--ff-only", remote_ref], root, timeout)
    except subprocess.TimeoutExpired:
        result["reason"] = "timeout"
        return result
    except (OSError, subprocess.SubprocessError):
        result["reason"] = "not-ff"
        return result
    if merged.returncode != 0:
        result["reason"] = "not-ff"
        return result

    after = local_snapshot(root, remote, branch, timeout=timeout, config=config,
                           config_error=config_error, enabled=sync_cfg["enabled"],
                           identity=identity, ignore_disabled=ignore_disabled)
    before_rev, before_behind = result["local_rev_before"], result["behind_before"]
    # 归档发生在合并之前，after 的快照会把这两项重置成空；本次带进来的值要留到回执里。
    rescued, archive_dir = list(result.get("rescued") or []), str(result.get("archive_dir") or "")
    result.update(after)
    result.update(ok=True, reason="", merge="ff-only",
                  local_rev_before=before_rev, behind_before=before_behind,
                  surface=incoming_surface, rescued=rescued, archive_dir=archive_dir)
    return result


def _linked_worktree(root: Path, timeout: float) -> bool:
    """当前检出是不是 worktree（非主检出）：git-dir ≠ git-common-dir。"""
    git_dir = _git_text(root, ["rev-parse", "--absolute-git-dir"], timeout)
    common = _git_text(root, ["rev-parse", "--git-common-dir"], timeout)
    if not git_dir or not common:
        return False
    common_path = Path(common)
    if not common_path.is_absolute():
        common_path = Path(root) / common_path
    try:
        return common_path.resolve() != Path(git_dir).resolve()
    except OSError:
        return False


def _merge_blocker(root: Path, branch: str, remote_ref: str, timeout: float) -> str:
    if _linked_worktree(root, timeout):
        return "worktree"
    current = _git_text(root, ["symbolic-ref", "--short", "HEAD"], timeout)
    if current != branch:
        return "branch-mismatch"
    if _merge_in_progress(root, timeout):
        return "merge-in-progress"
    status = _git_text(root, ["status", "--porcelain", "-uno"], timeout)
    if status is None:
        return "status-failed"
    if status.strip():
        return "dirty"
    try:
        proc = run_git(["merge-base", "--is-ancestor", "HEAD", remote_ref], root, timeout)
    except (OSError, subprocess.SubprocessError):
        return "not-ancestor"
    return "" if proc.returncode == 0 else "not-ancestor"


def _equivalent_local_commits(root: Path, remote_ref: str, timeout: float):
    """本地领先的提交里，远端已有相同改动内容的那部分（git cherry 的 `-` 行）。

    比的是补丁内容（patch-id），不看提交号：远端 cherry-pick 或 rebase 后的同一改动
    换了 SHA 也能认出来。git 不能跑或输出不是预期形状时返回 []，沿用原来的
    not-ancestor 结论。
    """
    text = _git_text(root, ["cherry", remote_ref, "HEAD"], timeout)
    if not text:
        return []
    found = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] == "-":
            found.append(parts[1])
    return found


def _record_fetch_failure(root: Path, result: dict, reason: str, error: str = "",
                          source: str = "") -> dict:
    state = load_state(root)
    state.update({"schema": SCHEMA_STATE, "attempted_at": now_iso(), "reason": reason,
                  "source": source, "fetch_error": error,
                  "remote": result["remote"], "branch": result["branch"]})
    save_state(root, state)
    result.update(ok=False, reason=reason, skipped=False, last_reason=reason,
                  last_source=source,
                  attempted_at=state["attempted_at"], last_ok_at=str(state.get("last_ok_at") or ""),
                  fetch_error=error, last_error=error)
    return result


def _record_fetch_ok(root: Path, remote: str, branch: str, source: str = "") -> None:
    state = load_state(root)
    stamp = now_iso()
    state.update({"schema": SCHEMA_STATE, "attempted_at": stamp, "last_ok_at": stamp,
                  "reason": "", "source": source, "fetch_error": "",
                  "remote": remote, "branch": branch})
    save_state(root, state)


# 完整 sha：SHA-1 40 位、SHA-256 64 位。ls-remote 输出解析出别的形态不认。
_SHA_FULL = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$", re.I)


def _remote_head_sha(root: Path, remote: str, branch: str, timeout: float) -> str:
    """只读问远端分支的完整 sha；`ls-remote` 不写本地任何文件。取不到返回空串。"""
    ref = f"refs/heads/{branch}"
    text = _git_text(root, ["ls-remote", "--heads", remote, ref], timeout)
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == ref and _SHA_FULL.match(parts[0]):
            return parts[0].lower()
    return ""


def _remote_sha_reachable(root: Path, remote_sha: str, local_sha: str, timeout: float) -> bool:
    """远端 sha 是否可从本地 HEAD 到达（即本地不落后）。

    `merge-base --is-ancestor` 退出码 0 = 远端是本地 HEAD 的祖先；1 = 不是祖先，本地落后或
    分叉。本地没有该对象（远端有新提交、上次 fetch 后再没取回）、git 起不来或其它退出码都
    算拿不准，返回 False：宁可多提示一次更新，也不静默把仍在的落后提示清掉。
    """
    try:
        proc = run_git(["merge-base", "--is-ancestor", remote_sha, local_sha], root, timeout)
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def _probe_on_denied(root: Path, result: dict, *, remote: str, branch: str,
                     timeout: float, fetch_error: str, source: str = "") -> dict:
    """fetch 被权限拒绝时的只读探测：`ls-remote` 拿远端 sha，判它是否从本地 HEAD 可达。

    不用本地远端跟踪 ref 判定：它只记上次 fetch 时的远端位置。远端没动而本地 HEAD 落后时，
    跟踪 ref 等于远端 sha，但本地仍落后（先正常 `--check` 一次、再遇到权限拒绝就是这个
    形态），拿它判会把仍成立的更新提示清掉。可达性看 HEAD：远端是 HEAD 的祖先才不提示。

    `ls-remote` 失败或解析不出 sha 时不猜，按 `permission-denied` 记这次失败。

    成功时把本次核对记为成功（`_record_fetch_ok`），结论只有「远端有没有本地 HEAD 未包含
    的提交」一项：落后数、领先数与改动面都要把提交取回本地才算得出，这里一律未知。
    """
    remote_sha = _remote_head_sha(root, remote, branch, timeout)
    local_sha = _git_text(root, ["rev-parse", "HEAD"], timeout)
    if not remote_sha or not local_sha:
        return _record_fetch_failure(root, result, "permission-denied", fetch_error, source)
    update_available = not _remote_sha_reachable(root, remote_sha, local_sha, timeout)
    _record_fetch_ok(root, remote, branch, source)
    state = load_state(root)
    result.update(
        ok=True, reason="", skipped=False,
        degraded="permission-denied", degraded_error=fetch_error,
        update_available=update_available,
        behind="unknown" if update_available else 0,
        ahead="unknown",
        surface={key: 0 for key in SURFACE_KEYS},
        surface_known=False,
        remote_rev=remote_sha[:7],
        local_rev=local_sha[:7],
        last_ok_at=str(state.get("last_ok_at") or ""),
        attempted_at=str(state.get("attempted_at") or ""),
        last_reason="", last_source=source, last_error="", fetch_error="",
    )
    return result


# ---------------------------------------------------------------- 人读输出

FETCH_REASONS = {
    "timeout": "fetch 超时",
    "network": "网络不通",
    "credential": "拿不到 git 凭据（SSH 密钥 / known_hosts 读不到）",
    "permission-denied": "没有写权限（git 被沙箱或文件权限拒绝）",
    "no-remote": "没有配置的远端",
    "not-a-repo": "不是 git 检出",
    "lock": "git 被锁",
    "offline": "部署声明离线",
    "disabled": "同步已关闭",
    "recent-failure": "10 分钟内的失败还在缓存里",
}

MERGE_REASONS = {
    "worktree": "当前检出是 linked worktree",
    "branch-mismatch": "当前分支与配置分支不一致",
    "not-ancestor": "HEAD 不是远端分支的祖先",
    "local-commits-in-remote": "本地提交的内容已在远端",
    "dirty": "工作区有未提交改动",
    "untracked-collision": "本地有未跟踪的同名文件或目录会挡住合并",
    "merge-in-progress": "有进行中的 merge/rebase/cherry-pick",
    "auto-merge-off": "自动合并已关闭",
    "same-repo": "同步源与归属仓不同源，只拉不合并",
    "identity-unresolved": "归属仓解析不到，只拉不合并",
    "not-ff": "ff-only 合并失败",
    "status-failed": "读不出工作区状态",
    "timeout": "合并超时",
}


FETCH_SOURCES = {
    "check": "后台提醒检查",
    "manual": "手动同步",
    "auto": "自动同步",
}


def fetch_reason_text(reason: str) -> str:
    reason = str(reason or "")
    if reason in FETCH_REASONS:
        return FETCH_REASONS[reason]
    if reason.startswith("exit-"):
        return f"fetch 退出码 {reason[5:]}"
    return reason or "未知原因"


def merge_reason_text(reason: str) -> str:
    return MERGE_REASONS.get(str(reason or ""), str(reason or "未合并"))


def render_show(result: dict) -> str:
    source = "配置：.local/settings.json" if result.get("config") == "file" \
        else "配置：默认值（.local/settings.json 缺失或读不出）"
    if result.get("config_error"):
        source += f"；{result['config_error']}"
    lines = [f"知识库同步（{source}）"]
    if result.get("offline"):
        lines.append("  同步状态  离线（sleuth.config.yaml 声明 sync.mode: offline）")
    elif not result.get("enabled", True):
        lines.append("  同步状态  已关闭（sync.enabled = false）")
    else:
        lines.append("  同步状态  可同步")
    yesno = {True: "是", False: "否", None: "未知"}
    identity_remote = str(result.get("identity_remote") or DEFAULT_REMOTE)
    identity_name = identity_remote if result.get("identity_explicit") \
        else f"{identity_remote}（默认）"
    identity_url = result.get("identity_url") or "URL 取不到"
    resolved = "是" if result.get("identity_resolved") else "否"
    same = yesno.get(result.get("same_repo"), "未知")
    lines.append(f"  远端      {result['remote']}/{result['branch']}")
    lines.append(f"  归属仓    {identity_name}（{identity_url}）"
                 f"· 解析：{resolved} · 同源：{same}")
    lines.append(f"  本机 HEAD {result['local_rev']}")
    remote_ref = f"{result['remote']}/{result['branch']}"
    if result.get("remote_rev"):
        lines.append(f"  {remote_ref} {result['remote_rev']}"
                     f"（落后 {result['behind']}，领先 {result['ahead']}）")
        counts = result.get("surface") or {}
        changed = "、".join(f"{key} {counts[key]}" for key in SURFACE_KEYS if counts.get(key))
        if changed:
            lines.append(f"  改动面    {changed}")
        collisions = result.get("collisions")
        if isinstance(collisions, list) and collisions:
            if result.get("collisions_truncated"):
                lines.append(f"  未跟踪的同名文件或目录  {len(collisions)} 个以上，超过上限，本次不会自动合并")
            else:
                archiveable = result.get("collisions_archive") or []
                blocked = result.get("collisions_block") or []
                parts = []
                if archiveable:
                    parts.append(f"{len(archiveable)} 个在 proposals/signals/，合并前归档")
                if blocked:
                    parts.append(f"{len(blocked)} 个不会自动处置，合并会被挡下")
                lines.append(f"  未跟踪的同名文件或目录  {'；'.join(parts)}")
            for path in collisions[:5]:
                lines.append(f"            {path}")
            if len(collisions) > 5:
                lines.append(f"            …另有 {len(collisions) - 5} 个，见 --json 的 collisions")
    else:
        lines.append(f"  {remote_ref} 本机没有这个 ref（先跑 --sync）")
    last_ok = result.get("last_ok_at") or "从未"
    lines.append(f"  上次核对  {last_ok}")
    attempted = result.get("attempted_at") or ""
    last_reason = result.get("last_reason") or ""
    if attempted and last_reason:
        lines.append(f"  上次失败  {fetch_reason_text(last_reason)}（{attempted}）")
        last_source = str(result.get("last_source") or "")
        if last_source:
            lines.append(f"  上次来源  {FETCH_SOURCES.get(last_source, last_source)}")
        if result.get("last_error"):
            lines.append(f"  git 原始输出  {result['last_error']}")
    return "\n".join(lines)


def render_sync(result: dict) -> str:
    if result.get("offline"):
        return "sleuth.config.yaml 声明 sync.mode: offline，未联网。"
    if result.get("reason") == "disabled":
        return "sync.enabled 为 false，未联网。"
    if result.get("skipped"):
        text = (f"距上次失败不足 10 分钟，跳过本次 fetch"
                f"（上次：{fetch_reason_text(result.get('reason'))}）。")
        if result.get("fetch_error"):
            text += f"\n  git 原始输出：{result['fetch_error']}"
        return text + "\n  要立即重试：在同一条命令上加 --force"
    if result.get("reason") == "not-a-repo":
        return "不是 git 检出，未联网。"
    if not result.get("ok"):
        text = (f"同步未完成（{fetch_reason_text(result.get('reason'))}）："
                f"本机按 {result.get('local_rev')} 诊断。")
        if result.get("fetch_error"):
            text += f"\n  git 原始输出：{result['fetch_error']}"
        return text
    if result.get("degraded"):
        remote_ref = f"{result['remote']}/{result['branch']}"
        head = f"fetch 失败：{fetch_reason_text(result['degraded'])}；改用只读探测："
        if result.get("update_available"):
            lines = [head + f"{remote_ref} 有新提交（{result.get('remote_rev')}），"
                            f"落后数与改动面未知。",
                     "恢复写权限后跑 --sync 取回提交。"]
        else:
            lines = [head + f"{remote_ref} 没有新提交（{result.get('remote_rev')}），"
                            f"领先数与改动面未知。"]
        if result.get("degraded_error"):
            lines.append(f"  git 原始输出：{result['degraded_error']}")
        return "\n".join(lines)
    remote_ref = f"{result['remote']}/{result['branch']}"
    lines = []
    if result.get("merge") == "ff-only":
        lines.append(f"已快进合并到 {result['local_rev']}"
                     f"（原 {result.get('local_rev_before')}，"
                     f"落后 {result.get('behind_before')} 个提交）。")
        rescued = result.get("rescued") or []
        if rescued:
            lines.append(f"已归档 {len(rescued)} 个本地未入库信号到 {result.get('archive_dir')}。")
    elif isinstance(result.get("behind"), int) and result["behind"] > 0:
        lines.append(f"已 fetch {remote_ref} {result.get('remote_rev')}"
                     f"（本机落后 {result['behind']} 个提交）。")
        # fetch-only（--sync / --check）时 reason 为空：不写成「未合并（未合并）」。
        if result.get("reason"):
            if result.get("reason") == "untracked-collision":
                blocked = result.get("collisions_block") or []
                if result.get("collisions_truncated"):
                    lines.append(f"未合并（未跟踪的同名文件或目录超过 {COLLISION_LIMIT} 个）。")
                    lines.append("  本次没有处理这些文件；先跑 --show 看清单。")
                elif result.get("archive_error"):
                    lines.append(f"未合并（归档失败：{result['archive_error']}）。")
                elif blocked:
                    lines.append("未合并（本地有未跟踪的同名文件或目录会挡住合并）。")
                    for path in blocked[:10]:
                        lines.append(f"  会挡住合并：{path}")
                    if len(blocked) > 10:
                        lines.append(f"  …另有 {len(blocked) - 10} 条")
                    lines.append("  移走或提交这些文件后，再跑 --merge --force。")
                else:
                    lines.append(f"未合并（{merge_reason_text(result['reason'])}）。")
            else:
                lines.append(f"未合并（{merge_reason_text(result['reason'])}）。")
        else:
            lines.append("未合并。")
        rescued = result.get("rescued") or []
        if rescued:
            lines.append(f"已归档 {len(rescued)} 个本地未入库信号到 {result.get('archive_dir')}。")
            lines.append("  需要取回：把归档目录里的文件移回原路径。")
    else:
        lines.append(f"知识库已是 {remote_ref} {result.get('remote_rev')}。")
    if result.get("reason") == "local-commits-in-remote":
        equivalent = result.get("equivalent_local_commits") or []
        count = f"本机 {len(equivalent)} 个提交" if equivalent else "本机提交"
        lines.append(f"  {count}的内容在远端已有相同内容；请复核是否直接用远端内容覆盖本地提交（会丢弃本地提交）。")
    if result.get("identity_explicit") and not result.get("identity_resolved"):
        lines.append("归属仓解析不到；把 settings 的 identity.remote 改成本机已有的远端。")
    elif result.get("same_repo") is False:
        lines.append("同步源与归属仓不同源；请核对 sync.remote 或归属仓。")
    return "\n".join(lines)
