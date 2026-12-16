#!/usr/bin/env python3
"""_pr_status.py —— 提 PR 目标与 PR 记录（`.groom/pr-state.json`）的库层。

CLI 契约（每条命令的输出形状、`--json-lines` 的逐行协议、退出码）写在
`scripts/pr_status.py` 的头部注释里；这里放实现、常量与平台适配器加载。

为什么拆成两个文件：记录读写（原子写 + 文件字节 CAS）、目标推荐与平台查询被 `groom_*`、
`sediment_undo` 与面板直接 import；参数定义只服务命令行。放在一个文件里时，读一侧的人
要先穿过 500 行 argparse 才能看到记录怎么落盘。

settings 一律走 `_settings`（唯一实现），本模块不另解析。别名仍叫 `kb_sync`：既有的
`pr.kb_sync.load_settings(...)` 调用与测试里对它的替换都落在这个名字上。
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import yaml

import _settings as kb_sync  # noqa: N813 - 兼容名：既有调用与测试都按 kb_sync.* 读 settings
from exec_log_path import log_lock, write_refused_message
from groom_common import (
    atomic_write_text, dump_json, load_json, now_iso, run_git, shared_inbox,
)


SCHEMA = "groom-pr-state/v1"
LEDGER_REL = Path(".groom") / "pr-state.json"
PLATFORMS_DIR = Path(__file__).resolve().parent / "platforms"
PLATFORM_DIR_ENV = "ASCEND_SLEUTH_PLATFORM_DIR"
STATES = ("open", "merged", "closed", "unknown")
#: 只有这两个状态需要去平台查；merged/closed 是终态，不重复查。
CHECKABLE = ("open", "unknown")

#: --check-all 查询阶段的并发度。取 4 而不是更大：一个批次是 N 次独立的平台请求，
#: 并发太高会撞平台速率限制，也把本机连接与请求日志放大到难排查；4 路已能把 N 次
#: 请求压到 N/4 波。落盘仍是全部查完后的一次 CAS 写，不并发写记录。
CHECK_ALL_WORKERS = 4

DEFAULT_BASE = "main"
HTTP_TIMEOUT_S = 10

# 未预期异常统一折成 JSON，调用方不必解析 traceback。
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_ARGS = 2


class LedgerError(RuntimeError):
    """记录读不出来（坏 JSON / 不是对象）。调用方折成 E_LEDGER。"""


class CasConflict(LedgerError):
    """写前发现文件字节已变（别的进程写过）。调用方折成 E_CAS，不覆盖。"""

    def __init__(self, expected: str, actual: str):
        super().__init__(f"记录已被改动：expect {expected or '（文件不存在）'}，实际 {actual or '（文件不存在）'}")
        self.expected = expected
        self.actual = actual


class PrRecordError(RuntimeError):
    """按请求改动一份 PR 记录被拒（记录不存在 / 状态不是 closed）。带协议码。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------- 记录：路径 / 读 / 原子写 + CAS

def ledger_path(root) -> Path:
    return Path(shared_inbox(Path(root))) / LEDGER_REL


def empty_ledger() -> dict:
    return {"schema": SCHEMA, "updated_at": "", "target": None, "prs": {}, "tracked_prs": {}}


def file_sha256(path: Path):
    """文件字节的 sha256（不归一换行：CAS 比的是磁盘上的那一份）。文件不存在返回 None。"""
    import hashlib
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise LedgerError(f"读记录失败：{exc}") from exc


def ledger_sha256(root) -> str:
    return file_sha256(ledger_path(root))


def load_ledger(root) -> dict:
    """读记录文件。不存在时返回空 dict（首次使用不是错误）；坏文件抛 LedgerError。"""
    path = ledger_path(root)
    if not path.exists():
        return empty_ledger()
    try:
        data = load_json(path)
    except Exception as exc:
        raise LedgerError(f"记录不是合法 JSON（{path}）：{exc}") from exc
    if not isinstance(data, dict):
        raise LedgerError(f"记录顶层不是对象（{path}）")
    data.setdefault("schema", SCHEMA)
    data.setdefault("updated_at", "")
    data.setdefault("target", None)
    prs = data.get("prs")
    if prs is None:
        data["prs"] = {}
    elif not isinstance(prs, dict):
        raise LedgerError("记录 `prs` 不是对象")
    tracked = data.setdefault("tracked_prs", {})
    if not isinstance(tracked, dict):
        raise LedgerError("记录 tracked_prs 不是对象")
    return data


def _load_ledger_soft(root) -> dict:
    """只读场景（列目标）用：记录损坏不阻断远端列表，退化成空 dict。"""
    try:
        return load_ledger(root)
    except LedgerError:
        return empty_ledger()


def save_ledger(root, data: dict, expect_sha=None) -> str:
    """原子写记录，并做文件字节 sha256 CAS。

    CAS 语义：`expect_sha` 给了就必须等于写前读到的那一版字节哈希，否则抛 CasConflict
    （两个 agent 同时写记录时，后写者不能静默覆盖先写者）。写后重新读一遍字节校验，
    确认落盘的就是本次序列化的内容。返回新文件哈希，供下一次 CAS 用。

    文件层失败（开锁文件、建目录、替换记录被系统拒绝）一律折成 LedgerError：
    调用方按 E_LEDGER 显示路径与原因，不落成 E_INTERNAL 的裸异常。
    """
    import hashlib
    path = ledger_path(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data["schema"] = SCHEMA
        data["updated_at"] = now_iso()
        text = dump_json(data)
        with log_lock(path) as locked:
            if not locked:
                raise LedgerError(f"记录写锁不可用：{path}")
            actual = file_sha256(path)
            if expect_sha is not None and (actual or "") != expect_sha:
                raise CasConflict(expect_sha, actual or "")
            atomic_write_text(path, text)
            written = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        raise LedgerError(write_refused_message("记录", path, exc)) from exc
    expected = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if written != expected:
        raise LedgerError("记录写后校验失败（磁盘内容与本次序列化不一致）")
    return written


def forget_pr(root, key: str, expect_sha=None) -> dict:
    """删掉一份草稿的 PR 记录；返回被删掉的记录与新文件哈希。

    只有 `state: closed` 的记录可以删：PR 关闭后这次提交流程已经结束，本地再留着它只会让
    队列把一条结束了的 PR 当现行状态显示。`open` / `unknown` 还可能变成合入，`merged` 已有
    knowledge/ 里的落点——删掉记录会让队列与审计失去依据，都拒绝。

    写前按文件字节 sha256 做 CAS（`expect_sha` 显式给的时候用调用方的令牌，否则用本次读到
    的那一版），两个写者并发时后写者不会静默覆盖先写者。记录不存在抛 `PrRecordError`
    （E_NOT_FOUND），记录不是对象抛 `PrRecordError`（E_BAD_RECORD），状态不是 closed 抛
    `PrRecordError`（E_PR_ACTIVE），读写失败照旧抛 `LedgerError` / `CasConflict`。
    """
    key = str(key or "").strip()
    if not key:
        raise PrRecordError("E_ARGS", "--forget 需要 --draft")
    before = ledger_sha256(root)
    data = load_ledger(root)
    if key not in data["prs"]:
        raise PrRecordError("E_NOT_FOUND", f"PR 记录里没有这份草稿的条目：{key}")
    pr = data["prs"].get(key)
    if not isinstance(pr, dict):
        raise PrRecordError(
            "E_BAD_RECORD",
            f"记录里这份草稿的条目不是对象（记录可能被手改坏了）：{key}。先修好记录文件，再清这个条目。")
    state = str(pr.get("state") or "unknown").strip().lower()
    if state not in STATES:
        state = "unknown"
    if state != "closed":
        raise PrRecordError(
            "E_PR_ACTIVE",
            f"这份草稿的 PR 是 {state}，不能删记录：只有已关闭（closed）的 PR 才不再拦撤销。"
            "PR 仍是外部事实，先在平台上处理它；状态还没确认就先跑 --check 确认。")
    del data["prs"][key]
    digest = save_ledger(root, data, expect_sha=before if expect_sha is None else expect_sha)
    return {"draft": key, "pr": pr, "sha256": digest}


# ---------------------------------------------------------------- 远端 URL / 平台适配器

def parse_remote_url(url) -> dict:
    """远端 URL → {scheme, host, repo}。支持 https/ssh:// 与 scp 风格 `git@host:o/r.git`。

    远端用 SSH 还是 HTTPS 都要能识别 host（设计 5.7 的边界）；本地路径/纯镜像返回空 host，
    由调用方按「没有适配器」处理。
    """
    text = str(url or "").strip()
    if not text:
        return {"scheme": "", "host": "", "repo": "", "path": ""}
    scheme, host, path = "", "", ""
    match = re.match(r"^(?P<scheme>[A-Za-z][A-Za-z0-9+.-]*)://(?P<rest>.+)$", text)
    if match:
        scheme = match.group("scheme").lower()
        rest = match.group("rest")
        hostpart, _, raw_path = rest.partition("/")
        host = hostpart.rsplit("@", 1)[-1]
        if host.startswith("["):            # IPv6
            host = host.split("]")[0].lstrip("[")
        elif ":" in host:                    # host:port
            host = host.rsplit(":", 1)[0]
        path = raw_path
    elif "@" in text and ":" in text.split("@", 1)[1]:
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
    parts = [p for p in path.split("/") if p]
    return {"scheme": scheme, "host": host.strip().lower(), "repo": "/".join(parts),
            "path": path}


def _split_repo(repo: str):
    """`owner/repo` → (owner, repo)；子组路径归到第一段后，避免占位符留下空串。"""
    parts = [p for p in str(repo or "").split("/") if p]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], parts[0]
    return parts[0], "/".join(parts[1:])


def _subst(text, adapter: dict, repo: str, number) -> str:
    """替换适配器清单里的占位符：{owner} {repo} {number} {env:NAME}，以及 {TOKEN_ENV}。

    为什么同时支持两种 token 写法：契约规定 `{env:NAME}`，而设计稿与示例清单写的是
    `{GITCODE_TOKEN}`。两者读起来一样，只支持一种就会让照设计稿写的新适配器拿不到值。
    未知占位符原样保留（能看见「哪里没替换」，而不是变成空串）。
    """
    owner, name = _split_repo(repo)

    def repl(match):
        key = match.group(1)
        if key == "owner":
            return owner
        if key == "repo":
            return name
        if key == "number":
            return "" if number is None else str(number)
        if key.startswith("env:"):
            return os.environ.get(key[4:], "")
        if key == (adapter.get("auth_env") or ""):
            return os.environ.get(key, "")
        if key in os.environ:
            return os.environ[key]
        return match.group(0)

    return re.sub(r"\{([A-Za-z0-9_:]+)\}", repl, str(text))


def _redact_url(url: str) -> str:
    """错误信息里的 URL：userinfo 与 query 值全部打码（token 常在两处）。"""
    try:
        parts = urllib.parse.urlsplit(url)
        netloc = parts.netloc
        if "@" in netloc:
            netloc = "***@" + netloc.rsplit("@", 1)[1]
        if parts.query or netloc != parts.netloc:
            pairs = [(urllib.parse.quote(k), "***")
                     for k, _ in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)]
            query = "&".join(f"{key}={value}" for key, value in pairs)
            return urllib.parse.urlunsplit(
                (parts.scheme, netloc, parts.path, query, parts.fragment))
    except Exception:
        pass
    return url


def has_plaintext_credentials(url) -> bool:
    """HTTP(S) 的 userinfo 视为凭据；SSH 只有带密码部分才拒绝（`git@host` 不是凭据）。"""
    text = str(url or "").strip()
    if "://" not in text:
        return False
    try:
        parts = urllib.parse.urlsplit(text)
    except ValueError:
        return True
    if "@" not in parts.netloc:
        return False
    userinfo = parts.netloc.rsplit("@", 1)[0]
    if userinfo in ("***", "***:***"):
        return False
    if parts.scheme.lower() in ("http", "https"):
        return True
    if parts.scheme.lower() == "ssh":
        return ":" in userinfo
    return False


def _norm_state(value) -> str:
    state = str(value or "").strip().lower()
    return state if state in STATES else "unknown"


def _json_path(data, expr):
    """`$.a.b` / `a.b` 取值；路径断开返回 None（不抛）。"""
    if not isinstance(expr, str):
        return None
    path = expr[2:] if expr.startswith("$.") else ("$" if expr == "$" else expr.lstrip("$."))
    if path == "$" or path == "":
        return data
    current = data
    for part in path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _json_set(data, expr, value) -> None:
    """按同一种点路径写值；只给 selftest 造响应，运行时不使用。"""
    path = expr[2:] if expr.startswith("$.") else expr.lstrip("$.")
    current = data
    parts = [p for p in path.split(".") if p]
    for part in parts[:-1]:
        if not isinstance(current.get(part), dict):
            current[part] = {}
        current = current[part]
    if parts:
        current[parts[-1]] = value


def _when_matches(actual, expected) -> bool:
    """normalize 的 when 比较：只支持 true / false / 字符串 / null，不实现表达式语言。"""
    if expected is True:
        return actual is True
    if expected is False:
        return actual is False
    if expected is None:
        return actual is None
    return actual == expected


def _normalize(rules, mapped: dict) -> str:
    fallback = None
    for rule in rules or []:
        if not isinstance(rule, dict):
            continue
        state = _norm_state(rule.get("state"))
        when = rule.get("when")
        if not when:
            if fallback is None:
                fallback = state
            continue
        if isinstance(when, dict) and all(_when_matches(mapped.get(k), v) for k, v in when.items()):
            return state
    return fallback if fallback is not None else "unknown"


def _manifest_problem(doc: dict) -> str:
    if not isinstance(doc, dict):
        return "清单顶层不是对象"
    if not str(doc.get("id") or "").strip():
        return "缺 id"
    if not str(doc.get("name") or "").strip():
        return "缺 name"
    hosts = doc.get("hosts")
    if not isinstance(hosts, list) or not [h for h in hosts if str(h or "").strip()]:
        return "hosts 不是非空列表"
    check = doc.get("check")
    if not isinstance(check, dict):
        return "缺 check 段"
    if not str(check.get("url") or "").strip():
        return "check 缺 url"
    method = str(check.get("method") or "GET").upper()
    if method not in ("GET", "POST"):
        return f"check.method 不支持：{method}"
    if not isinstance(check.get("map"), dict) or not check.get("map"):
        return "check 缺 map"
    normalize = check.get("normalize")
    if not isinstance(normalize, list) or not normalize:
        return "check 缺 normalize"
    for rule in normalize:
        if not isinstance(rule, dict) or _norm_state(rule.get("state")) == "unknown":
            return "normalize 的 state 不在 open/merged/closed/unknown 里"
    scheme = urllib.parse.urlsplit(str(check.get("url"))).scheme.lower()
    if scheme not in ("http", "https"):
        return f"check.url 只允许 http/https：{scheme or '（无 scheme）'}"
    return ""


def _profile(adapter: dict) -> dict:
    """适配器的人读状态：清单是否完整、依赖与 token 在不在（不做网络探测）。"""
    platform_id = adapter.get("id", "")
    broken = bool(adapter.get("broken"))
    base = {
        "id": platform_id,
        "name": adapter.get("name", ""),
        "hosts": list(adapter.get("hosts") or []),
        "kind": adapter.get("kind", ""),
        "source": adapter.get("source", ""),
        "auth_env": adapter.get("auth_env") or "",
        "requires": list(adapter.get("requires") or []),
        "install_hint": adapter.get("install_hint") or "",
        "broken": broken,
        "conflict": bool(adapter.get("conflict")),
        "reason": adapter.get("reason") or "",
        "token_ready": False,
        "requires_ok": False,
        "available": False,
        "platform": platform_id,
        "status_supported": not broken,
        "status_ready": False,
        "native_delivery_supported": bool(
            not broken and platform_id == "github"
            and adapter.get("source", "builtin") != "external"),
        "agent_delivery_supported": True,
    }
    if broken:
        reason = adapter.get("reason") or "未知原因"
        base["reason"] = reason if adapter.get("blocked") else "清单损坏：" + reason
        return base
    missing = [cmd for cmd in base["requires"] if shutil.which(cmd) is None]
    base["requires_ok"] = not missing
    base["token_ready"] = not base["auth_env"] or bool(os.environ.get(base["auth_env"]))
    if not base["requires_ok"]:
        base["reason"] = "缺少命令：" + "、".join(missing)
    elif not base["token_ready"]:
        base["reason"] = f"未配置 token 环境变量：{base['auth_env']}"
    base["available"] = base["requires_ok"] and base["token_ready"]
    base["status_ready"] = base["available"]
    return base


def platform_capability(adapter) -> dict:
    """把「有没有适配器 / 本机条件是否就绪 / 是否支持原生交付」分开暴露。"""
    if not adapter:
        return {
            "platform": "",
            "platform_name": "",
            "status_supported": False,
            "status_ready": False,
            "native_delivery_supported": False,
            "agent_delivery_supported": True,
            "reason": "本机没有对应平台的 PR 适配器",
            "install_hint": "",
        }
    profile = _profile(adapter)
    return {
        "platform": profile["id"],
        "platform_name": profile["name"],
        "status_supported": profile["status_supported"],
        "status_ready": profile["status_ready"],
        "native_delivery_supported": profile["native_delivery_supported"],
        "agent_delivery_supported": profile["agent_delivery_supported"],
        "reason": profile["reason"],
        "install_hint": profile["install_hint"],
    }


def _base_adapter(path: Path) -> dict:
    return {"id": path.stem, "name": path.stem, "hosts": [], "kind": "",
            "auth_env": None, "requires": [], "install_hint": "",
            "path": str(path), "source": "builtin"}


def _load_yaml_adapter(path: Path) -> dict:
    adapter = _base_adapter(path)
    adapter["kind"] = "http"
    try:
        with open(path, encoding="utf-8-sig") as fh:
            doc = yaml.safe_load(fh)
    except Exception as exc:
        adapter.update(broken=True, reason=f"YAML 解析失败：{exc}")
        return adapter
    problem = _manifest_problem(doc)
    if problem:
        adapter.update(broken=True, reason=problem)
        if isinstance(doc, dict):
            adapter["id"] = str(doc.get("id") or path.stem)
            adapter["name"] = str(doc.get("name") or path.stem)
        return adapter
    adapter.update({
        "id": str(doc["id"]),
        "name": str(doc["name"]),
        "hosts": [str(h).strip().lower() for h in doc["hosts"] if str(h).strip()],
        "auth_env": str(doc.get("auth_env") or "") or None,
        "requires": [str(c) for c in (doc.get("requires") or [])],
        "install_hint": str(doc.get("install_hint") or ""),
        "spec": doc,
        "create_hint": str(doc.get("create_hint") or ""),
    })
    return adapter


def _load_py_adapter(path: Path) -> dict:
    adapter = _base_adapter(path)
    adapter["kind"] = "exec"
    module_name = f"_pr_platform_{re.sub(r'[^A-Za-z0-9_]', '_', path.stem)}"
    try:
        spec = importlib.util.spec_from_file_location(module_name, str(path))
        if spec is None or spec.loader is None:
            adapter.update(broken=True, reason="无法构造 importlib spec")
            return adapter
        module = importlib.util.module_from_spec(spec)
        # 只加载模块：适配器契约要求 import 时不跑子进程（命令只在 check() 里跑）。
        spec.loader.exec_module(module)
    except Exception as exc:
        adapter.update(broken=True, reason=f"import 失败：{type(exc).__name__}: {exc}")
        return adapter
    hosts = getattr(module, "HOSTS", None)
    problems = []
    if not str(getattr(module, "ID", "") or "").strip():
        problems.append("缺 ID")
    if not str(getattr(module, "NAME", "") or "").strip():
        problems.append("缺 NAME")
    if not isinstance(hosts, list) or not hosts:
        problems.append("HOSTS 不是非空列表")
    if not callable(getattr(module, "check", None)):
        problems.append("缺 check()")
    if problems:
        adapter.update(broken=True, reason="、".join(problems))
        return adapter
    adapter.update({
        "id": str(module.ID),
        "name": str(module.NAME),
        "hosts": [str(h).strip().lower() for h in hosts if str(h).strip()],
        "auth_env": str(getattr(module, "AUTH_ENV", "") or "") or None,
        "requires": [str(c) for c in (getattr(module, "REQUIRES", None) or [])],
        "install_hint": str(getattr(module, "INSTALL_HINT", "") or ""),
        "module": module,
    })
    return adapter


def _platform_files(base: Path) -> list:
    """只列目录第一层的适配器文件；不递归、不跟随目录名。"""
    try:
        paths = sorted(base.iterdir())
    except OSError:
        return []
    return [path for path in paths
            if path.is_file() and not path.name.startswith((".", "_"))
            and path.suffix in (".yaml", ".yml", ".py")]


def load_adapters() -> list:
    """读内置与可选外部目录的适配器清单；坏清单与冲突项隔离，不抛。"""
    adapters = []
    seen_ids = {}
    seen_hosts = {}

    def add_dir(base: Path, source: str) -> None:
        for path in _platform_files(base):
            adapter = _load_yaml_adapter(path) if path.suffix in (".yaml", ".yml") \
                else _load_py_adapter(path)
            adapter["source"] = source
            adapter_id = str(adapter.get("id") or path.stem)
            hosts = [str(h).strip().lower() for h in (adapter.get("hosts") or [])
                     if str(h).strip()]
            if source == "builtin":
                if adapter_id in seen_ids:
                    continue
                adapters.append(adapter)
                seen_ids[adapter_id] = source
                for host in hosts:
                    seen_hosts.setdefault(host, adapter_id)
                continue
            problems = []
            if adapter_id in seen_ids:
                where = "内置适配器" if seen_ids[adapter_id] == "builtin" else "先加载的外部适配器"
                problems.append(f"ID {adapter_id} 与{where}冲突")
            overlaps = [host for host in hosts if host in seen_hosts]
            if overlaps:
                problems.append("域名与已有适配器冲突：" + "、".join(
                    f"{host}（已由 {seen_hosts[host]} 提供）" for host in overlaps))
            if not adapter.get("broken") and adapter.get("kind") == "http":
                spec = (adapter.get("spec") or {}).get("check") or {}
                scheme = urllib.parse.urlsplit(str(spec.get("url") or "")).scheme.lower()
                if scheme != "https":
                    problems.append("外部 HTTP 适配器只允许 HTTPS check.url")
            if problems:
                adapter["broken"] = True
                adapter["blocked"] = True
                adapter["conflict"] = bool(adapter_id in seen_ids or overlaps)
                adapter["reason"] = "；".join(
                    [*problems, *([adapter["reason"]] if adapter.get("reason") else [])])
                if adapter_id in seen_ids:
                    # 冲突项仍可列出，但不占用内置项或先加载项的 ID，避免查询按 ID 命中错项。
                    adapter["conflict_id"] = adapter_id
                    adapter["id"] = f"{adapter_id}@{path.name}"
                adapters.append(adapter)
                continue
            adapters.append(adapter)
            seen_ids[adapter_id] = source
            for host in hosts:
                seen_hosts[host] = adapter_id

    add_dir(Path(PLATFORMS_DIR), "builtin")
    external = str(os.environ.get(PLATFORM_DIR_ENV) or "").strip()
    if external:
        path = Path(external).expanduser()
        # 只接受显式绝对目录：相对路径会随进程 cwd 漂移，可能扫到项目目录。
        if path.is_absolute() and path.is_dir():
            add_dir(path, "external")
    return adapters


def find_adapter(adapters, platform_id):
    for adapter in adapters:
        if adapter.get("id") == platform_id:
            return adapter
    return None


def adapter_for_host(adapters, host):
    host = str(host or "").strip().lower()
    if not host:
        return None
    broken_match = None
    for adapter in adapters:
        if host in (adapter.get("hosts") or []):
            if not adapter.get("broken"):
                return adapter
            if broken_match is None:
                broken_match = adapter
    return broken_match


def adapter_for_url(adapters, url):
    return adapter_for_host(adapters, parse_remote_url(url)["host"])


# ---------------------------------------------------------------- 远端清单与目标推荐

def _git_remotes(root) -> list:
    proc = run_git(["remote", "-v"], cwd=root, check=False)
    if proc.returncode != 0:
        return []
    pairs = []
    seen = set()
    for line in (proc.stdout or "").splitlines():
        parts = line.split()
        if len(parts) < 3 or parts[2] != "(fetch)":
            continue
        name, url = parts[0], parts[1]
        if name in seen:
            continue
        seen.add(name)
        pairs.append((name, url))
    return pairs


def _remote_base(root, name: str) -> str:
    """远端 HEAD 指向的分支名；取不到用 main（设计 5.7：base 不写死 main，但没有信息时兜底）。"""
    proc = run_git(["symbolic-ref", f"refs/remotes/{name}/HEAD"], cwd=root, check=False)
    ref = (proc.stdout or "").strip()
    if proc.returncode == 0 and ref:
        tail = ref.rsplit("/", 1)[-1]
        if tail and tail != "HEAD":
            return tail
    return DEFAULT_BASE


def _upstream_remote(root) -> str:
    proc = run_git(["rev-parse", "--abbrev-ref", "@{u}"], cwd=root, check=False)
    ref = (proc.stdout or "").strip()
    if proc.returncode != 0 or "/" not in ref:
        return ""
    return ref.split("/", 1)[0]


def identity_target(root) -> dict:
    """settings 的归属仓 → `{"remote", "base", "url", "explicit"}`。

    名字缺省为 origin；`base` 是该远端的默认分支（取不到用 main），`url` 在本机没有这个
    远端时为空串。`explicit` 来自 `_settings.load_settings` 的内存字段：文件里写没写
    `identity.remote`。
    """
    settings, _source, _problem = kb_sync.load_settings(Path(root))
    identity = settings.get("identity") or {}
    remote = str(identity.get("remote") or kb_sync.DEFAULT_REMOTE).strip()
    url = dict(_git_remotes(root)).get(remote, "") if remote else ""
    return {"remote": remote,
            "base": _remote_base(root, remote) if remote else DEFAULT_BASE,
            "url": url,
            "explicit": bool(identity.get("explicit"))}


def effective_base(root) -> str:
    """写侧的比较基准 ref：提 PR 目标优先，其次归属仓默认分支，最后 origin/main。

    目标未配置时不再一律回到 origin/main：归属仓配成团队中央仓时，写侧（复核、收尾、
    生成物同步）都以它为准。归属仓在本机解析不到才退回 origin/main。
    """
    root = Path(root)
    try:
        target = load_target(root)
    except Exception:
        target = None
    if isinstance(target, dict) and target.get("remote") and target.get("base"):
        return f"{target['remote']}/{target['base']}"
    identity = identity_target(root)
    if identity["remote"] and identity["url"]:
        return f"{identity['remote']}/{identity['base']}"
    return f"{kb_sync.DEFAULT_REMOTE}/{DEFAULT_BASE}"


def _normalize_target(target):
    """与 `_settings.normalize_target` 同一份结构（target 已迁到 settings，这里保留旧入口）。"""
    return kb_sync.normalize_target(target)


def _settings_expect_sha(settings_sha, explicit=None):
    """settings 写点的 CAS 令牌：显式令牌优先，否则用读配置那一刻取的文件指纹。

    令牌与配置内容来自同一段窗口（先取 sha 再读配置），写时由 `save_settings` 在
    `log_lock` 内重新读一遍比对：这段窗口里别的写者（例如面板的 `--set-sync`）改过的
    字节会被拦下，不会用这份旧快照覆盖掉对方刚写的 `sync` 段。先取 sha 的代价是变化
    落在「取 sha 之后、读配置之前」时会多报一次冲突——方向安全，重试即可。

    `--set-target` 的 `--expect-sha256` 是**记录**令牌（面板从 `--list-targets` 的
    `sha256` 取），不能拿来当 settings 令牌；那个写点不传 explicit。
    """
    return explicit if explicit is not None else settings_sha


def _settings_sha_or_none(root):
    """读 settings 的文件指纹；文件读不出时返回 None，让调用方走原来的错误路径。

    `load_settings` 对读不出的文件会退回默认值（并给 problem），迁移写回是只读入口的
    顺手动作，不能因为指纹读不出就把列表也弄失败。
    """
    try:
        return kb_sync.settings_sha256(root)
    except kb_sync.SettingsError:
        return None


def load_target(root):
    """读 target：主检出 `.local/settings.json` 优先；没有则从旧记录迁一次。

    迁移写回 settings，旧 `.groom/pr-state.json` 不删——两个界面版本可能同时在用。
    写回带读配置时取的文件指纹：迁移期间配置被别的写者改过就不覆盖（下次再迁）。
    """
    settings_sha = _settings_sha_or_none(root)
    data, _source, _problem = kb_sync.load_settings(Path(root))
    target = kb_sync.normalize_target(data.get("target"))
    if target is not None:
        return target
    legacy = _normalize_target(_load_ledger_soft(root).get("target"))
    if legacy is None:
        return None
    data["target"] = legacy
    try:
        kb_sync.save_settings(Path(root), data, expect_sha=settings_sha)
    except kb_sync.SettingsError:
        pass
    return legacy


def _last_used(ledger: dict, remote_name: str, repo: str, platform: str) -> str:
    """该远端「上次使用」= 记录里最近一条相关 PR 的 created_at。

    PR 记录没有远端字段时按 repo（owner/repo）、再按 platform 兜底；有 `remote` 字段的条目
    只按 remote 匹配——否则同一个 platform 的两个远端会互相冒充「上次使用」。
    """
    prs = [p for p in (ledger.get("prs") or {}).values() if isinstance(p, dict)]
    direct = [str(p.get("created_at") or "") for p in prs
              if str(p.get("remote") or "") == remote_name and p.get("created_at")]
    if direct:
        return max(direct)
    fallback = []
    for pr in prs:
        if pr.get("remote") or not pr.get("created_at"):
            continue
        pr_repo = str(pr.get("repo") or "")
        if repo and pr_repo.lower() == repo.lower():
            fallback.append(str(pr["created_at"]))
        elif not repo and platform and str(pr.get("platform") or "") == platform:
            fallback.append(str(pr["created_at"]))
    return max(fallback) if fallback else ""


def _recommend(root, target, remotes, identity=None) -> dict:
    """推荐顺序：已保存目标（有适配器）→ 归属仓（已解析）→ 分支上游 → 唯一远端。"""
    by_name = {r["name"]: r for r in remotes}
    if target and target.get("remote") in by_name:
        saved = by_name[target["remote"]]
        # 已保存的目标只在平台仍可识别时推荐（远端还在但适配器没了，等于换了平台）。
        if saved["has_adapter"]:
            return {"remote": saved["name"], "base": target.get("base") or saved["base"],
                    "reason": "上次选择的目标"}
    identity = identity or {}
    identity_remote = str(identity.get("remote") or "")
    if identity_remote and identity_remote in by_name:
        return {"remote": identity_remote, "base": by_name[identity_remote]["base"],
                "reason": "归属仓"}
    upstream = _upstream_remote(root)
    if upstream and upstream in by_name:
        return {"remote": upstream, "base": by_name[upstream]["base"],
                "reason": "当前分支的上游"}
    if len(remotes) == 1:
        return {"remote": remotes[0]["name"], "base": remotes[0]["base"],
                "reason": "只有一个远端"}
    return None


def list_targets(root) -> dict:
    """远端清单 + 已保存目标 + 归属仓 + 推荐。只读、不探测网络（设计 5.7）。"""
    root = Path(root)
    ledger = _load_ledger_soft(root)
    target = load_target(root)
    identity = identity_target(root)
    adapters = load_adapters()
    remotes = []
    for name, url in _git_remotes(root):
        parsed = parse_remote_url(url)
        adapter = adapter_for_host(adapters, parsed["host"])
        profile = _profile(adapter) if adapter else {}
        capability = platform_capability(adapter)
        remotes.append({
            "name": name,
            "url": _redact_url(url),
            "host": parsed["host"],
            "platform": adapter.get("id", "") if adapter else "",
            "platform_name": adapter.get("name", "") if adapter else "",
            "base": _remote_base(root, name),
            "has_adapter": bool(adapter),
            "token_ready": bool(profile.get("token_ready")),
            "requires_ok": bool(profile.get("requires_ok")),
            "status_supported": capability["status_supported"],
            "status_ready": capability["status_ready"],
            "native_delivery_supported": capability["native_delivery_supported"],
            "agent_delivery_supported": capability["agent_delivery_supported"],
            "reason": capability["reason"],
            "capability": capability,
            "note": target.get("note", "") if target and target.get("remote") == name else "",
            "last_used": _last_used(ledger, name, parsed["repo"],
                                    adapter.get("id", "") if adapter else ""),
        })
    identity_out = {key: identity.get(key) for key in ("remote", "url", "explicit")}
    identity_out["url"] = _redact_url(identity_out.get("url") or "")
    return {"target": target, "remotes": remotes, "identity": identity_out,
            "recommendation": _recommend(root, target, remotes, identity),
            # 面板写回时的 CAS 令牌：与 `--status` 的 `sha256` 同一算法。记录不存在时为 null。
            "sha256": ledger_sha256(root)}


# ---------------------------------------------------------------- 平台查询（http / exec）

def _yaml_selftest(adapter: dict) -> list:
    """用适配器自己的 map/normalize 反推样例，不联网、不新增每个平台专属 fixture。

    对每条带 `when` 的规则造一份「能让它命中」的响应，再造一份「谁都不命中」的响应测兜底。
    这样新加一个 YAML 平台时，核心脚本不需要认识它（设计 5.8 的「加平台不改核心」）。
    """
    spec = (adapter.get("spec") or {}).get("check") or {}
    mapping = spec.get("map") or {}
    rules = spec.get("normalize") or []
    cases = []

    def evaluate(response):
        mapped = {key: _json_path(response, path) for key, path in mapping.items()}
        return _normalize(rules, mapped)

    for rule in rules:
        when = rule.get("when") if isinstance(rule, dict) else None
        if not isinstance(when, dict) or not when:
            continue
        response = {}
        for field, value in when.items():
            path = mapping.get(field)
            if path:
                _json_set(response, path, value)
        expected = _norm_state(rule.get("state"))
        actual = evaluate(response)
        cases.append({"name": "when-" + "-".join(f"{k}={v}" for k, v in when.items()),
                      "ok": actual == expected, "expected": expected, "actual": actual})

    fallback = None
    for rule in rules:
        when = rule.get("when") if isinstance(rule, dict) else None
        if not when:
            fallback = _norm_state(rule.get("state"))
            break
    if fallback is not None:
        response = {}
        for rule in rules:
            when = rule.get("when") if isinstance(rule, dict) else None
            for field, value in (when or {}).items():
                path = mapping.get(field)
                if not path:
                    continue
                if isinstance(value, bool):
                    _json_set(response, path, not value)
                elif value is None:
                    _json_set(response, path, "not-null")
                else:
                    _json_set(response, path, "not-" + str(value))
        actual = evaluate(response)
        cases.append({"name": "fallback", "ok": actual == fallback,
                      "expected": fallback, "actual": actual})
    return cases


def _exec_selftest(adapter: dict) -> list:
    module = adapter.get("module")
    fn = getattr(module, "selftest", None)
    if not callable(fn):
        return [{"name": "import", "ok": True, "expected": "import", "actual": "import"}]
    try:
        passed, cases = fn()
    except Exception as exc:
        return [{"name": "selftest", "ok": False, "expected": "passed",
                 "actual": f"{type(exc).__name__}: {exc}"}]
    out = []
    for case in cases or []:
        if isinstance(case, dict):
            item = dict(case)
            item["ok"] = bool(item.get("ok"))
        else:
            item = {"name": str(case), "ok": True}
        out.append(item)
    return out


_REAL_URLOPEN = urllib.request.urlopen


class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """只跟随同源重定向：跨协议、跨主机或跨端口都拒绝，避免把认证头带到别处。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old = urllib.parse.urlsplit(req.full_url)
        new = urllib.parse.urlsplit(newurl)
        if (new.scheme.lower(), new.hostname, new.port) != (
                old.scheme.lower(), old.hostname, old.port):
            raise urllib.error.URLError("拒绝跨源重定向")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_http(request, timeout, restricted=False):
    """外部适配器走带重定向限制的 opener；内置行为不变，测试替换 urlopen 时沿用替换函数。"""
    if restricted and urllib.request.urlopen is _REAL_URLOPEN:
        opener = urllib.request.build_opener(_SameOriginRedirectHandler())
        return opener.open(request, timeout=timeout)
    return urllib.request.urlopen(request, timeout=timeout)


def _same_origin(left: str, right: str) -> bool:
    try:
        a, b = urllib.parse.urlsplit(str(left or "")), urllib.parse.urlsplit(str(right or ""))
        return (a.scheme.lower(), a.hostname, a.port) == (
            b.scheme.lower(), b.hostname, b.port)
    except (AttributeError, TypeError, ValueError):
        return False


def http_check(adapter: dict, pr: dict):
    """执行 YAML 适配器的一次查询 → (state, detail, error)。error 是 {code, message} 或 None。"""
    spec = (adapter.get("spec") or {}).get("check") or {}
    auth_env = adapter.get("auth_env") or ""
    if auth_env and not os.environ.get(auth_env):
        return "unknown", "", {"code": "E_NO_AUTH",
                               "message": f"未配置 token 环境变量 {auth_env}"}
    repo = str(pr.get("repo") or "")
    number = pr.get("number")
    url = _subst(str(spec.get("url") or ""), adapter, repo, number)
    query = spec.get("query") or {}
    if isinstance(query, dict) and query:
        params = urllib.parse.urlencode(
            {str(k): _subst(str(v), adapter, repo, number) for k, v in query.items()})
        url += ("&" if "?" in url else "?") + params
    scheme = urllib.parse.urlsplit(url).scheme.lower()
    if scheme not in ("http", "https"):
        return "unknown", "", {"code": "E_PLATFORM",
                               "message": f"适配器 URL 只允许 http/https：{scheme or '（无 scheme）'}"}
    if adapter.get("source") == "external" and scheme != "https":
        return "unknown", "", {"code": "E_PLATFORM",
                               "message": "外部 HTTP 适配器只允许 HTTPS check.url"}
    headers = {}
    for key, value in (spec.get("headers") or {}).items():
        headers[str(key)] = _subst(str(value), adapter, repo, number)
    method = str(spec.get("method") or "GET").upper()
    try:
        timeout = float(spec.get("timeout_s") or HTTP_TIMEOUT_S)
    except (TypeError, ValueError):
        timeout = HTTP_TIMEOUT_S
    request = urllib.request.Request(url, headers=headers, method=method)
    restricted = adapter.get("source") == "external"
    try:
        with _open_http(request, timeout, restricted=restricted) as response:
            final_url = getattr(response, "geturl", lambda: url)() or url
            if restricted and not _same_origin(url, final_url):
                return "unknown", "", {"code": "E_FETCH",
                                       "message": "平台请求被重定向到了其他来源，已拒绝"}
            raw = response.read()
    except urllib.error.HTTPError as exc:
        return "unknown", "", {"code": "E_FETCH",
                               "message": f"HTTP {exc.code}：{_redact_url(url)}"}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return "unknown", "", {"code": "E_FETCH",
                               "message": f"请求失败：{exc}（{_redact_url(url)}）"}
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as exc:
        return "unknown", "", {"code": "E_FETCH", "message": f"返回不是 JSON：{exc}"}
    mapping = spec.get("map") or {}
    mapped = {key: _json_path(payload, path) for key, path in mapping.items()}
    state = _normalize(spec.get("normalize") or [], mapped)
    return state, _redact_url(url), None


def exec_check(adapter: dict, pr: dict):
    """Use the same executable adapter for basic and extended platform fields."""
    try:
        result = adapter["module"].check({key: pr.get(key) for key in ("repo", "number", "url")})
    except Exception as exc:
        return {"state": "unknown", "error": {"code": "E_FETCH", "message": str(exc)}}
    if not isinstance(result, dict):
        return {"state": "unknown", "error": {"code": "E_PLATFORM", "message": "适配器返回的不是对象"}}
    return result


PR_FIELDS = ("title", "draft", "review", "ci", "conflict", "head_sha", "base_sha", "target_branch")


def _run_check(ledger: dict, key: str, adapters: list):
    pr = (ledger.get("prs") or {}).get(key)
    if not isinstance(pr, dict):
        return None, {"code": "E_NOT_FOUND", "message": f"PR 记录不存在：{key}"}, ""
    adapter = adapter_for_url(adapters, pr.get("url") or "")
    result, error, detail = {}, None, ""
    if adapter is None:
        error = {"code": "E_NO_ADAPTER", "message": "本机没有对应平台的 PR 适配器"}
    else:
        profile = _profile(adapter)
        if not profile["requires_ok"] or not profile["token_ready"]:
            error = {"code": "E_NO_AUTH" if profile["requires_ok"] else "E_NO_ADAPTER",
                     "message": profile["reason"] or "适配器不可用"}
        elif adapter.get("kind") == "http":
            state, detail, error = http_check(adapter, pr)
            result = {"state": state}
        else:
            result = exec_check(adapter, pr)
            detail = str(result.get("detail") or "")
            error = result.get("error")
            if error and detail:
                error = dict(error, message=detail)
    entry = dict(pr)
    entry["attempted_at"] = now_iso()
    if error:
        # A failed lookup is not a new platform observation. Keep the last confirmed state.
        if not pr.get("checked_at"):
            entry["state"] = "unknown"
            entry["source"] = "platform"
            entry["checked_at"] = entry["attempted_at"]  # legacy first-attempt timestamp
        entry["last_error"] = error
    else:
        entry.update({"state": _norm_state(result.get("state")), "source": "platform",
                      "platform": adapter.get("id"), "checked_at": entry["attempted_at"],
                      "last_success_at": entry["attempted_at"], "last_error": None})
        entry.update({field: result.get(field) for field in PR_FIELDS})
    return entry, error, detail


def _unknown_entry(pr: dict) -> dict:
    entry = dict(pr)
    if not pr.get("checked_at"):
        entry.update(state="unknown", source="platform", checked_at=now_iso())
    return entry


def track_pr(root, url: str, reference: dict, initial=None) -> str:
    """Register a non-draft reference in the existing ledger; no groom queue entry."""
    from types import SimpleNamespace
    import hashlib
    values, problem = _validate_pr_args(SimpleNamespace(draft="reference", url=url,
        platform=None, repo=None, number=None, state=None, remote=None), allow_unknown_platform=True)
    if problem:
        raise LedgerError(problem)
    canonical = url.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    adapters = load_adapters()
    identity = _check_group_key(values, adapters)
    key = "PR-" + hashlib.sha256(repr(identity).encode()).hexdigest()[:20]
    before = ledger_sha256(root)
    data = load_ledger(root)
    tracked = data.setdefault("tracked_prs", {})
    key = next((saved_key for saved_key, saved in tracked.items()
                if _check_group_key(saved, adapters) == identity), key)
    entry = tracked.setdefault(key, {k: values[k] for k in ("platform", "repo", "number", "url", "state")})
    entry["url"] = canonical
    refs = entry.setdefault("references", [])
    if initial is None and reference in refs:
        return key
    if reference not in refs:
        refs.append(dict(reference))
    if initial is not None and not entry.get("last_success_at"):
        adapter = find_adapter(load_adapters(), values["platform"])
        normalize = getattr((adapter or {}).get("module"), "details", None)
        if normalize:
            fields = normalize(initial)
            entry.update(fields, source="platform", checked_at=now_iso(), last_success_at=now_iso(), last_error=None)
    if initial is not None:
        from evolve.proposal_delivery import verify_tracking
        tracked[key] = verify_tracking(root, entry)
    save_ledger(root, data, expect_sha=before if before is not None else "")
    return key


def _check_group_key(pr: dict, adapters: list) -> tuple:
    """同一托管平台、host、仓库、编号共享一次查询；忽略 URL scheme/大小写别名。"""
    url = str(pr.get("url") or "").strip().split("?", 1)[0].split("#", 1)[0].rstrip("/")
    repo = str(pr.get("repo") or "").strip().lower()
    number = "" if pr.get("number") is None else str(pr.get("number")).strip()
    if url:
        adapter = adapter_for_url(adapters, url)
        return ("url", (adapter or {}).get("id") or "", parse_remote_url(url)["host"], repo, number)
    return ("no-url", str(pr.get("platform") or "").strip(), repo, number)


def _spread_group_result(pr: dict, result) -> tuple:
    """把组内共用的一次查询结果写到某份草稿上：覆盖 state/checked_at/source/platform。

    repo/number/url 等身份字段保留这份草稿自己的值；同组共用同一个 checked_at 与 error，
    查询失败时每份引用保留各自已确认的状态。platform 随组结果刷新，与单条 `_run_check` 的语义
    一致：同组走 URL 分组时组内适配器必然相同。
    """
    entry, error, detail = result
    if entry is None:
        return None, error, detail
    merged = dict(pr)
    if error:
        if not pr.get("checked_at"):
            merged = _unknown_entry(pr)
        merged.update(attempted_at=entry.get("attempted_at") or now_iso(), last_error=error)
        return merged, error, detail
    for field in ("state", "checked_at", "source", "platform", "attempted_at", "last_success_at", "last_error", *PR_FIELDS):
        if field in entry:
            merged[field] = entry[field]
    return merged, error, detail


# ---------------------------------------------------------------- 命令实现

def _ok(payload: dict, code: int = EXIT_OK) -> int:
    payload["ok"] = True
    print(dump_json(payload), end="")
    return code


def _fail(code_name: str, message: str, extra: dict = None,
          exit_code: int = EXIT_OK) -> int:
    payload = {"ok": False, "error": {"code": code_name, "message": message}}
    if extra:
        payload.update(extra)
    print(dump_json(payload), end="")
    return exit_code


def _arg_fail(message: str) -> int:
    return _fail("E_ARGS", message, exit_code=EXIT_ARGS)


def _resolve_root(value) -> Path:
    path = Path(value or ".").expanduser().resolve()
    if not path.is_dir():
        raise NotADirectoryError(f"目录不存在：{path}")
    try:
        top = run_git(["rev-parse", "--show-toplevel"], cwd=path, check=False)
        if top.returncode == 0 and top.stdout.strip():
            return Path(top.stdout.strip()).resolve()
    except Exception:
        pass
    return path


def cmd_status(root) -> int:
    data = load_ledger(root)
    settings, source, problem = kb_sync.load_settings(Path(root))
    return _ok({
        "ledger": data,
        "sha256": ledger_sha256(root),
        "settings": {
            "path": str(kb_sync.settings_path(root)),
            "config": source,
            "problem": problem,
            "sync": settings.get("sync"),
            "target": settings.get("target"),
        },
        "settings_sha256": kb_sync.settings_sha256(root),
    })


def cmd_migrate(root, args) -> int:
    """把旧记录的 target 搬进 settings 一次；旧文件保留。

    令牌：显式 `--expect-sha256` 优先，否则取读配置时的文件指纹。写动作在
    `save_settings` 的 `log_lock` 内重新读 sha 比对，读配置后被人改过就拒绝覆盖。
    """
    settings_sha = _settings_sha_or_none(root)
    settings, source, problem = kb_sync.load_settings(Path(root))
    current = kb_sync.normalize_target(settings.get("target"))
    legacy = _normalize_target(_load_ledger_soft(root).get("target"))
    base = {
        "settings": str(kb_sync.settings_path(root)),
        "legacy": str(ledger_path(root)),
        "config": source,
        "config_problem": problem,
        "sha256": settings_sha,
    }
    if current is not None:
        return _ok({"migrated": False, "reason": "settings 已有 target",
                    "target": current, **base})
    if legacy is None:
        return _ok({"migrated": False, "reason": "旧记录没有 target",
                    "target": None, **base})
    settings["target"] = legacy
    try:
        digest = kb_sync.save_settings(
            Path(root), settings,
            expect_sha=_settings_expect_sha(settings_sha, args.expect_sha256))
    except kb_sync.SettingsCasConflict as exc:
        return _fail("E_CAS", str(exc), extra=base)
    except kb_sync.SettingsError as exc:
        return _fail("E_SETTINGS", str(exc), extra=base)
    return _ok({"migrated": True, "target": legacy, **base, "sha256": digest})


def cmd_set_sync(root, args) -> int:
    """写 settings 的 sync 段；CAS 令牌是 settings 文件字节 sha256。

    没给 `--expect-sha256` 时用读配置那一刻的指纹：面板一直显式给令牌，命令行手写
    也走同一条「读 sha → 比对 → 写」路径，读后被别人改过就拒绝覆盖。
    `--check-reminders` / `--check-minutes` / `--check-full-access` 只动提醒检查的键，
    不碰 remote / branch / enabled / auto_merge。
    """
    if not any((args.remote is not None, args.branch is not None, args.enable,
                args.disable, args.auto_merge is not None,
                args.check_reminders is not None, args.check_minutes is not None,
                args.check_full_access is not None)):
        return _arg_fail("--set-sync 至少给一个 --remote / --branch / --enable / --disable / "
                         "--auto-merge / --check-reminders / --check-minutes / "
                         "--check-full-access")
    settings_sha = _settings_sha_or_none(root)
    settings, source, problem = kb_sync.load_settings(Path(root))
    sync = dict(settings.get("sync") or {})
    remotes = dict(_git_remotes(root))
    if args.remote is not None:
        remote = str(args.remote).strip()
        if not remote:
            return _arg_fail("--set-sync 的 --remote 不能为空")
        if remote not in remotes:
            return _arg_fail(f"远端不存在：{remote}（本机远端：{'、'.join(remotes) or '无'}）")
        sync["remote"] = remote
    if args.branch is not None:
        branch = str(args.branch).strip()
        if not branch:
            return _arg_fail("--set-sync 的 --branch 不能为空")
        sync["branch"] = branch
    if args.enable:
        sync["enabled"] = True
    if args.disable:
        sync["enabled"] = False
    if args.auto_merge is not None:
        sync["auto_merge"] = args.auto_merge == "on"
    if args.check_reminders is not None:
        sync["check_enabled"] = args.check_reminders == "on"
    if args.check_minutes is not None:
        minutes = args.check_minutes
        if not (kb_sync.CHECK_MINUTES_MIN <= minutes <= kb_sync.CHECK_MINUTES_MAX):
            return _arg_fail(f"--check-minutes 需要在 {kb_sync.CHECK_MINUTES_MIN}.."
                             f"{kb_sync.CHECK_MINUTES_MAX} 之间：{minutes}")
        sync["check_minutes"] = minutes
    if args.check_full_access is not None:
        sync["check_full_access"] = args.check_full_access == "on"
    settings["sync"] = sync
    try:
        digest = kb_sync.save_settings(
            Path(root), settings,
            expect_sha=_settings_expect_sha(settings_sha, args.expect_sha256))
    except kb_sync.SettingsCasConflict as exc:
        return _fail("E_CAS", str(exc))
    except kb_sync.SettingsError as exc:
        return _fail("E_SETTINGS", str(exc), extra={"write_failed": True})
    return _ok({"sync": kb_sync.normalize_sync(sync), "config": source,
                "config_problem": problem,
                "settings": str(kb_sync.settings_path(root)),
                "sha256": digest})


def cmd_set_identity(root, args) -> int:
    """写 settings 的归属仓（`identity.remote`）；CAS 令牌与 `--set-sync` 同一个写点。

    远端必须在本机存在：写一个解析不到的名字会让读侧只拉不合并，写成配置事故。
    """
    remote = str(args.remote or "").strip()
    if not remote:
        return _arg_fail("--set-identity 需要 --remote")
    remotes = dict(_git_remotes(root))
    if remote not in remotes:
        return _arg_fail(f"远端不存在：{remote}（本机远端：{'、'.join(remotes) or '无'}）")
    settings_sha = _settings_sha_or_none(root)
    settings, source, problem = kb_sync.load_settings(Path(root))
    # explicit 让默认值是 origin 时也落盘：显式声明 origin 后，未来 origin 被删会走
    # identity-unresolved 而不是退回默认放行。
    settings["identity"] = {"remote": remote, "explicit": True}
    try:
        digest = kb_sync.save_settings(
            Path(root), settings,
            expect_sha=_settings_expect_sha(settings_sha, args.expect_sha256))
    except kb_sync.SettingsCasConflict as exc:
        return _fail("E_CAS", str(exc))
    except kb_sync.SettingsError as exc:
        return _fail("E_SETTINGS", str(exc), extra={"write_failed": True})
    return _ok({"identity": {"remote": remote}, "config": source,
                "config_problem": problem,
                "settings": str(kb_sync.settings_path(root)),
                "sha256": digest})


def cmd_list_targets(root) -> int:
    return _ok(list_targets(root))


def cmd_set_target(root, args) -> int:
    remote = str(args.remote or "").strip()
    base = str(args.base or DEFAULT_BASE).strip()
    if not remote:
        return _arg_fail("--set-target 需要 --remote")
    if not base:
        return _arg_fail("--set-target 的 --base 不能为空")
    remotes = dict(_git_remotes(root))
    if remote not in remotes:
        return _arg_fail(f"远端不存在：{remote}（本机远端：{'、'.join(remotes) or '无'}）")
    labels = {}
    if args.labels:
        try:
            labels = json.loads(args.labels)
        except ValueError as exc:
            return _arg_fail(f"--labels 不是合法 JSON：{exc}")
        if not isinstance(labels, dict):
            return _arg_fail("--labels 必须是 JSON 对象（映射）")
    url = remotes[remote]
    adapter = adapter_for_url(load_adapters(), url)
    target = {
        "remote": remote, "base": base,
        # 无适配器的远端也能选：平台留空，界面显示「无适配器」（设计 5.7）。
        "platform": adapter.get("id", "") if adapter else "",
        "url": _redact_url(url), "note": str(args.note or ""), "labels": labels,
        "source": "user", "chosen_at": now_iso(),
    }
    data = load_ledger(root)
    data["target"] = target
    # 先取文件指纹、再读 settings 内容：记录写完后才写 settings，这一段窗口里别的写者
    # （面板 --set-sync）改过配置就必须放弃覆盖，而不是拿旧 sync 段盖回去。
    # 这里不传 --expect-sha256：那个令牌是记录的（面板从 --list-targets 的 sha256 取）。
    settings_sha = _settings_sha_or_none(root)
    settings, _source, _problem = kb_sync.load_settings(Path(root))
    try:
        digest = save_ledger(root, data, expect_sha=args.expect_sha256)
    except CasConflict as exc:
        return _fail("E_CAS", str(exc))
    except LedgerError as exc:
        return _fail("E_LEDGER", str(exc), extra={"write_failed": True})
    # target 的读侧已迁到 settings；记录里仍写一份，旧版本面板与 --migrate 都能读到。
    settings["target"] = target
    try:
        settings_digest = kb_sync.save_settings(Path(root), settings, expect_sha=settings_sha)
    except kb_sync.SettingsCasConflict as exc:
        return _fail("E_CAS", str(exc), extra={"target": target, "sha256": digest})
    except kb_sync.SettingsError as exc:
        return _fail("E_SETTINGS", str(exc),
                     extra={"target": target, "sha256": digest, "write_failed": True})
    return _ok({"target": target,
                "platformName": adapter.get("name", "") if adapter else "",
                "sha256": digest,
                "settings_sha256": settings_digest})


def _repo_from_url(url: str) -> str:
    """从 PR/MR 链接取 owner/repo；路径里去掉只属于网页地址的后缀。"""
    parsed = parse_remote_url(url)
    repo = str(parsed.get("repo") or "")
    for marker in ("/-/merge_requests/", "/merge_requests/", "/pulls/", "/pull/"):
        if marker in repo:
            repo = repo.split(marker, 1)[0]
            break
    return repo.strip("/")


def _number_from_url(url: str):
    """从 PR/MR 链接路径取编号；查询参数不算。"""
    text = str(url or "").split("?", 1)[0].split("#", 1)[0]
    for marker in ("/-/merge_requests/", "/merge_requests/", "/pulls/", "/pull/"):
        if marker in text:
            digits = re.match(r"(\d+)", text.split(marker, 1)[1])
            if digits:
                return int(digits.group(1))
    return None


def _validate_pr_args(args, *, allow_unknown_platform=False):
    draft = str(args.draft or "").strip()
    platform = str(args.platform or "").strip()
    repo = str(args.repo or "").strip()
    url = str(args.url or "").strip()
    if not draft:
        return None, "--set 需要 --draft"
    if not url:
        return None, "--set 需要 --url"
    try:
        web_url = urllib.parse.urlsplit(url)
        valid_web_url = web_url.scheme.lower() in ("http", "https") and bool(web_url.hostname)
    except ValueError:
        valid_web_url = False
    if not valid_web_url:
        return None, "--set 的 --url 需要 http/https 地址"
    parsed = parse_remote_url(url)
    if not platform:
        adapter = adapter_for_host(load_adapters(), parsed.get("host"))
        platform = str(adapter.get("id") or "") if adapter else ""
        if not platform and not allow_unknown_platform:
            return None, f"--set 无法从链接识别平台（host {parsed.get('host') or '空'}）"
    if not repo:
        repo = _repo_from_url(url)
    if "/" not in repo:
        return None, "--set 的 --repo 需要 owner/repo 形式"
    url_repo = _repo_from_url(url)
    if url_repo and repo.lower() != url_repo.lower():
        return None, (f"--set 的 --repo（{repo}）与链接里的仓库（{url_repo}）不一致；"
                      "只给其中一处，或改成一致")
    raw_number = getattr(args, "number", None)
    url_number = _number_from_url(url)
    if raw_number in (None, ""):
        raw_number = url_number
    elif url_number is not None:
        try:
            given = int(raw_number)
        except (TypeError, ValueError):
            return None, "--set 的 --number 必须是正整数（或给带编号的链接）"
        if given != url_number:
            return None, (f"--set 的 --number（{given}）与链接里的编号（{url_number}）不一致；"
                          "只给其中一处，或改成一致")
    try:
        number = int(raw_number)
    except (TypeError, ValueError):
        return None, "--set 的 --number 必须是正整数（或给带编号的链接）"
    if number <= 0:
        return None, "--set 的 --number 必须是正整数（或给带编号的链接）"
    state = str(args.state or "unknown").strip().lower()
    if state not in STATES:
        return None, f"--state 只能是 {'/'.join(STATES)}"
    return {"draft": draft, "platform": platform, "repo": repo, "number": number,
            "url": url, "state": state,
            "remote": str(getattr(args, "remote", None) or "").strip()}, None


def cmd_set(root, args) -> int:
    values, problem = _validate_pr_args(args)
    if problem:
        return _arg_fail(problem)
    entry = {
        "platform": values["platform"], "repo": values["repo"], "number": values["number"],
        "url": values["url"], "state": values["state"], "source": "ledger",
        "created_at": now_iso(),
    }
    if values["remote"]:
        entry["remote"] = values["remote"]
    data = load_ledger(root)
    data["prs"][values["draft"]] = entry
    try:
        digest = save_ledger(root, data, expect_sha=args.expect_sha256)
    except CasConflict as exc:
        return _fail("E_CAS", str(exc))
    except LedgerError as exc:
        return _fail("E_LEDGER", str(exc), extra={"write_failed": True})
    return _ok({"draft": values["draft"], "pr": entry, "sha256": digest})


def cmd_mark(root, args) -> int:
    draft = str(args.draft or "").strip()
    state = str(args.state or "").strip().lower()
    if not draft:
        return _arg_fail("--mark 需要 --draft")
    if state not in STATES:
        return _arg_fail(f"--mark 的 --state 只能是 {'/'.join(STATES)}")
    data = load_ledger(root)
    pr = data["prs"].get(draft)
    if not isinstance(pr, dict):
        return _fail("E_NOT_FOUND", f"PR 记录里没有这份草稿的条目：{draft}")
    entry = dict(pr)
    entry.update({"state": state, "source": "manual", "checked_at": now_iso()})
    data["prs"][draft] = entry
    try:
        digest = save_ledger(root, data, expect_sha=args.expect_sha256)
    except CasConflict as exc:
        return _fail("E_CAS", str(exc))
    except LedgerError as exc:
        return _fail("E_LEDGER", str(exc), extra={"write_failed": True})
    return _ok({"draft": draft, "pr": entry, "sha256": digest})


def cmd_forget(root, args) -> int:
    draft = str(args.draft or "").strip()
    if not draft:
        return _arg_fail("--forget 需要 --draft")
    try:
        result = forget_pr(root, draft, expect_sha=args.expect_sha256)
    except PrRecordError as exc:
        return _fail(exc.code, str(exc))
    except CasConflict as exc:
        return _fail("E_CAS", str(exc))
    except LedgerError as exc:
        return _fail("E_LEDGER", str(exc), extra={"write_failed": True})
    return _ok(result)


def cmd_check(root, args) -> int:
    draft = str(args.draft or "").strip()
    if not draft:
        return _arg_fail("--check 需要 --draft")
    adapters = load_adapters()
    data = load_ledger(root)
    before = ledger_sha256(root)
    expected = getattr(args, "expect_sha256", None)
    if expected is not None and expected != before:
        # 面板拿的是旧队列时，查询与写回都建立在过期快照上。查询前按 CAS 拒绝；
        # 写回仍用函数内 read-before CAS 兜底。
        return _fail("E_CAS", str(CasConflict(expected, before or "")))
    entry, error, detail = _run_check(data, draft, adapters)
    if entry is None:
        return _fail(error["code"], error["message"])
    data["prs"][draft] = entry
    try:
        digest = save_ledger(root, data, expect_sha=before if before is not None else "")
    except CasConflict as exc:
        return _fail("E_CAS", str(exc))
    except LedgerError as exc:
        # 平台结果已经拿到，只是没写进记录：把 state / checked_at 一起带出去，
        # 面板能说「查到 X，但没写进记录」，读者不必白查一遍。
        return _fail("E_LEDGER", str(exc), extra={"draft": draft,
                                                  "state": entry["state"],
                                                  "checked_at": entry["checked_at"],
                                                  "write_failed": True})
    if error:
        return _fail(error["code"], error["message"],
                     extra={"draft": draft, "state": entry["state"],
                            "checked_at": entry["checked_at"], "sha256": digest})
    return _ok({"draft": draft, "platform": entry.get("platform", ""),
                "state": entry["state"], "source": "platform",
                "checked_at": entry["checked_at"], "detail": detail, "sha256": digest})


def _print_json_line(payload: dict) -> None:
    """--json-lines 的一行：单行 JSON + 立即 flush，面板要边收边显示。"""
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _row_line(draft: str, result) -> dict:
    """row 行：一条查完就发。失败原文放 message，面板直接显示原因，不等整批。"""
    entry, error, detail = result
    row = {"type": "row", "draft": draft, "ok": error is None,
           "state": "unknown", "checked_at": now_iso()}
    if entry is not None:
        row["state"] = entry.get("state") or "unknown"
        row["checked_at"] = entry.get("checked_at") or row["checked_at"]
    if error:
        row["ok"] = False
        row["error"] = error["code"]
        message = error.get("message") or detail
        if message:
            row["message"] = message
    return row


def refresh_records(root, *, drafts=None, keys=None, force=False, on_row=None) -> dict:
    """One query batch for draft PRs and other references, with the existing dedup/CAS."""
    adapters = load_adapters()
    before = ledger_sha256(root)
    data = load_ledger(root)
    snapshot = {"prs": dict(data["prs"])}
    snapshot["prs"].update({"@" + key: value for key, value in data.get("tracked_prs", {}).items()})
    selected = set(drafts or []) | {"@" + key for key in (keys or [])}
    targets = [key for key, value in sorted(snapshot["prs"].items())
               if isinstance(value, dict) and (not selected or key in selected)
               and (force or value.get("state") in CHECKABLE)]
    groups = {}
    for key in targets:
        groups.setdefault(_check_group_key(snapshot["prs"][key], adapters), []).append(key)
    results = {}
    with ThreadPoolExecutor(max_workers=CHECK_ALL_WORKERS) as pool:
        futures = {pool.submit(_run_check, snapshot, members[0], adapters): members for members in groups.values()}
        for future in as_completed(futures):
            members, result = futures[future], future.result()
            for key in members:
                results[key] = _spread_group_result(snapshot["prs"][key], result)
                if on_row:
                    on_row(_row_line(key, results[key]))
    checked = []
    for key in targets:
        entry, error, detail = results[key]
        item = {"draft": key, "ok": error is None, "state": (entry or {}).get("state", "unknown")}
        if error:
            item["error"] = error["code"]
            item["message"] = error.get("message") or detail
        if entry is not None:
            if key.startswith("@"):
                if not error:
                    from evolve.proposal_delivery import verify_tracking
                    entry = verify_tracking(root, entry)
                data["tracked_prs"][key[1:]] = entry
            else:
                data["prs"][key] = entry
        checked.append(item)
    try:
        digest = save_ledger(root, data, expect_sha=before if before is not None else "")
    except CasConflict as exc:
        return {"ok": False, "checked": checked, "error": {"code": "E_CAS", "message": str(exc)}}
    except LedgerError as exc:
        return {"ok": False, "checked": checked, "write_failed": True,
                "error": {"code": "E_LEDGER", "message": str(exc)}}
    payload = {"ok": all(item["ok"] for item in checked), "checked": checked, "ledger": data, "sha256": digest}
    if not payload["ok"]:
        payload["error"] = {"code": "E_CHECK_PARTIAL", "message": "有 PR 状态没查到（见 checked）"}
    return payload


def cmd_check_all(root, args) -> int:
    lines = bool(getattr(args, "json_lines", False))
    payload = refresh_records(root, drafts=getattr(args, "only_draft", None),
        keys=getattr(args, "only_pr", None), force=bool(getattr(args, "only_pr", None)),
        on_row=_print_json_line if lines else None)
    if lines:
        _print_json_line(dict(payload, type="done"))
    else:
        print(dump_json(payload), end="")
    return EXIT_OK


def cmd_list_platforms(root) -> int:
    platforms = [_profile(adapter) for adapter in load_adapters()]
    platforms.sort(key=lambda p: p.get("id", ""))
    return _ok({"platforms": platforms})


def cmd_selftest(root, platform_id: str) -> int:
    adapters = load_adapters()
    adapter = find_adapter(adapters, platform_id)
    if adapter is None:
        return _fail("E_NOT_FOUND", f"没有这个平台适配器：{platform_id}")
    if adapter.get("broken"):
        return _fail("E_PLATFORM", "清单损坏：" + (adapter.get("reason") or "未知原因"),
                     extra={"platform": platform_id, "passed": 0, "cases": []})
    cases = _yaml_selftest(adapter) if adapter.get("kind") == "http" else _exec_selftest(adapter)
    cases = [case for case in cases if isinstance(case, dict)]
    passed = sum(1 for case in cases if case.get("ok"))
    payload = {"platform": platform_id, "passed": passed, "total": len(cases),
               "cases": cases}
    if not cases:
        return _fail("E_PLATFORM", "适配器没有可执行的自检样例", extra=payload)
    if passed != len(cases):
        payload["ok"] = False
        payload["error"] = {"code": "E_SELFTEST",
                            "message": f"{len(cases) - passed} 条自检未通过"}
        print(dump_json(payload), end="")
        return EXIT_OK
    return _ok(payload)
