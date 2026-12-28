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
from datetime import datetime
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
    return {"schema": SCHEMA, "updated_at": "", "target": None, "prs": {}}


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
            if expect_sha == "" and actual is not None:
                raise CasConflict(expect_sha, actual)
            if expect_sha not in (None, "") and actual != expect_sha:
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
    digest = save_ledger(
        root, data, expect_sha=(before or "") if expect_sha is None else expect_sha)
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
    """错误信息里的 URL：query 值全部打码（token 常在 query 里）。"""
    try:
        parts = urllib.parse.urlsplit(url)
        if parts.query:
            pairs = [(urllib.parse.quote(k), "***")
                     for k, _ in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)]
            query = "&".join(f"{key}={value}" for key, value in pairs)
            return urllib.parse.urlunsplit(
                (parts.scheme, parts.netloc, parts.path, query, parts.fragment))
    except Exception:
        pass
    return url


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
    base = {
        "id": adapter.get("id", ""),
        "name": adapter.get("name", ""),
        "hosts": list(adapter.get("hosts") or []),
        "kind": adapter.get("kind", ""),
        "auth_env": adapter.get("auth_env") or "",
        "requires": list(adapter.get("requires") or []),
        "install_hint": adapter.get("install_hint") or "",
        "broken": bool(adapter.get("broken")),
        "reason": adapter.get("reason") or "",
        "token_ready": False,
        "requires_ok": False,
        "available": False,
    }
    if adapter.get("broken"):
        base["reason"] = "清单损坏：" + (adapter.get("reason") or "未知原因")
        return base
    missing = [cmd for cmd in base["requires"] if shutil.which(cmd) is None]
    base["requires_ok"] = not missing
    base["token_ready"] = not base["auth_env"] or bool(os.environ.get(base["auth_env"]))
    if not base["requires_ok"]:
        base["reason"] = "缺少命令：" + "、".join(missing)
    elif not base["token_ready"]:
        base["reason"] = f"未配置 token 环境变量：{base['auth_env']}"
    base["available"] = base["requires_ok"] and base["token_ready"]
    return base


def _base_adapter(path: Path) -> dict:
    return {"id": path.stem, "name": path.stem, "hosts": [], "kind": "",
            "auth_env": None, "requires": [], "install_hint": "",
            "path": str(path)}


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


def load_adapters() -> list:
    """读 `platforms/*.yaml` 与 `*.py`。清单坏了不抛：标 broken + reason，列表照出。"""
    base = Path(PLATFORMS_DIR)
    if not base.is_dir():
        return []
    adapters = []
    seen = set()
    for path in sorted(base.iterdir()):
        if path.name.startswith((".", "_")) or not path.is_file():
            continue
        if path.suffix not in (".yaml", ".yml", ".py"):
            continue
        adapter = _load_yaml_adapter(path) if path.suffix in (".yaml", ".yml") \
            else _load_py_adapter(path)
        key = str(adapter.get("id") or path.stem)
        if key in seen:
            continue
        seen.add(key)
        adapters.append(adapter)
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
    for adapter in adapters:
        if host in (adapter.get("hosts") or []):
            return adapter
    return None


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
        remotes.append({
            "name": name,
            "url": url,
            "host": parsed["host"],
            "platform": adapter.get("id", "") if adapter else "",
            "platform_name": adapter.get("name", "") if adapter else "",
            "base": _remote_base(root, name),
            "has_adapter": bool(adapter),
            "token_ready": bool(profile.get("token_ready")),
            "requires_ok": bool(profile.get("requires_ok")),
            "note": target.get("note", "") if target and target.get("remote") == name else "",
            "last_used": _last_used(ledger, name, parsed["repo"],
                                    adapter.get("id", "") if adapter else ""),
        })
    identity_out = {key: identity.get(key) for key in ("remote", "url", "explicit")}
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
    headers = {}
    for key, value in (spec.get("headers") or {}).items():
        headers[str(key)] = _subst(str(value), adapter, repo, number)
    method = str(spec.get("method") or "GET").upper()
    try:
        timeout = float(spec.get("timeout_s") or HTTP_TIMEOUT_S)
    except (TypeError, ValueError):
        timeout = HTTP_TIMEOUT_S
    request = urllib.request.Request(url, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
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


def exec_check(adapter: dict, pr: dict, *, attention=None):
    """执行 Python 适配器的一次查询 → (state, detail)。异常归一成 unknown，不抛给调用方。"""
    module = adapter.get("module")
    try:
        result = module.check({"repo": pr.get("repo"), "number": pr.get("number"),
                               "url": pr.get("url")})
    except Exception as exc:
        return "unknown", f"{type(exc).__name__}: {exc}"
    if not isinstance(result, dict):
        return "unknown", "适配器 check() 返回的不是对象"
    if attention is not None and isinstance(result.get("attention"), dict):
        attention.update(result["attention"])
    return _norm_state(result.get("state")), str(result.get("detail") or "")


def _update_attention(entry: dict, update: dict) -> None:
    """只保留仍需处理的问题。查不到的项目保留上次结果，标明本轮未确认。"""
    previous = entry.pop("attention", None)
    if entry.get("state") not in CHECKABLE:
        return
    values = {**previous, **update} if isinstance(previous, dict) else update
    keys = ("changes_requested", "conflicts", "failed_checks")
    current = {key: values[key] for key in keys if values.get(key)}
    if current:
        if current.keys() - update.keys():
            current["stale"] = True
        entry["attention"] = current


def _checked_at() -> str:
    # 同一秒内先查整批再手动查一份时，能区分同一 PR 的两次结果。
    return datetime.now().astimezone().isoformat(timespec="microseconds")


def _run_check(ledger: dict, key: str, adapters: list):
    """查一份草稿的 PR。返回 (新条目, error, detail)。error 非空时新条目是 unknown 态。"""
    pr = (ledger.get("prs") or {}).get(key)
    if not isinstance(pr, dict):
        return None, {"code": "E_NOT_FOUND", "message": f"PR 记录里没有这份草稿的条目：{key}"}, ""
    url = str(pr.get("url") or "")
    adapter = adapter_for_url(adapters, url)
    if adapter is None:
        host = parse_remote_url(url)["host"]
        return _unknown_entry(pr), {"code": "E_NO_ADAPTER",
                                    "message": f"本机没有 host 为 {host or '（空）'} 的 PR 适配器"}, ""
    profile = _profile(adapter)
    if not profile["requires_ok"]:
        return _unknown_entry(pr), {"code": "E_NO_ADAPTER",
                                    "message": profile["reason"] or "适配器依赖缺失"}, ""
    if not profile["token_ready"]:
        return _unknown_entry(pr), {"code": "E_NO_AUTH",
                                    "message": profile["reason"] or "未配置 token"}, ""
    attention = {}
    if adapter.get("kind") == "http":
        state, detail, error = http_check(adapter, pr)
    else:
        state, detail = exec_check(adapter, pr, attention=attention)
        error = None
    if state == "unknown" and not error:
        error = {"code": "E_FETCH", "message": detail or "平台未返回可识别的 PR 状态"}
    entry = dict(pr)
    entry["platform"] = adapter.get("id") or str(pr.get("platform") or "")
    entry["state"] = state
    entry["source"] = "platform"
    entry["checked_at"] = _checked_at()
    _update_attention(entry, attention if state == "open" else {})
    # 在审记录里的旧 SHA 不能冒充本次合入证据。收尾仍独立查平台的合入提交和实际 head。
    if state == "merged" and pr.get("state") != "merged":
        entry.pop("merge_commit", None)
    return entry, error, detail


def _unknown_entry(pr: dict) -> dict:
    """查不了也要留痕：写 unknown + source=platform + checked_at，不删旧 PR（契约 §1）。"""
    entry = dict(pr)
    entry["state"] = "unknown"
    entry["source"] = "platform"
    entry["checked_at"] = _checked_at()
    _update_attention(entry, {})
    return entry


def _check_group_key(pr: dict, adapters: list) -> tuple:
    """`--check-all` 的去重键：键相同的草稿共用一次平台查询。

    有 url 时按（适配器 id、repo、number、url）判定，适配器 id 由 URL 的 host 得到，
    记录里的 platform 字段不参与；没有 url 时退回（platform、repo、number），
    首项与有 url 的形式不同，两者不会分到一组。repo 去首尾空白并转小写、number 统一
    转字符串、url 去掉查询串、锚点与尾部斜杠，避免同一 PR 因记录写法不同被拆成两组。界面按同一套归一
    规则计「同 PR N 份」（`lib/client.js` 的 sedPrKey）；界面计全部草稿，脚本只查待合入的
    草稿，终态与待查混合时两边份数可能不同。
    """
    url = _pr_link(pr)
    repo = str(pr.get("repo") or "").strip().lower()
    number = "" if pr.get("number") is None else str(pr.get("number")).strip()
    if url:
        adapter = adapter_for_url(adapters, url)
        return ("url", (adapter or {}).get("id") or "", repo, number, url)
    return ("no-url", str(pr.get("platform") or "").strip(), repo, number)


def _pr_link(pr: dict) -> str:
    return re.split(r"[?#]", str(pr.get("url") or "").strip(), 1)[0].rstrip("/")


def _notice_key(pr: dict):
    """提醒只链接到与登记仓库、编号相符的 PR 或 MR 页面。"""
    match = re.fullmatch(r"https?://([\w.-]+(?::\d+)?)/([\w./-]+?)/"
                         r"(?:pulls?|(?:-/)?merge_requests)/(\d+)", _pr_link(pr))
    if not match:
        return None
    host, repo, number = match.groups()
    if (repo.lower() != str(pr.get("repo") or "").strip().lower()
            or number != str(pr.get("number") or "").strip()
            or any(part in ("", ".", "..") for part in repo.split("/"))):
        return None
    return host.lower(), repo.lower(), number


def _latest_prs(ledger: dict) -> dict:
    """同一个 PR 优先认合入或关闭，其余按查证时间取最新一份。"""
    latest = {}
    for pr in ledger.get("prs", {}).values():
        if not isinstance(pr, dict):
            continue
        key = _notice_key(pr)
        if not key:
            continue
        old = latest.get(key)
        if old and old.get("state") in ("merged", "closed"):
            continue
        if (old and pr.get("state") in CHECKABLE
                and str(old.get("checked_at") or "") >= str(pr.get("checked_at") or "")):
            continue
        latest[key] = pr
    return latest


def _check_snapshot(ledger: dict) -> dict:
    """只在查询快照中共享最新提醒。单查遇到离线时也不能恢复另一份草稿已经清掉的提醒。"""
    latest = _latest_prs(ledger)
    prs = {}
    for draft, pr in ledger["prs"].items():
        if not isinstance(pr, dict):
            continue
        entry = dict(pr)
        current = latest.get(_notice_key(pr))
        if current is not None and current is not pr:
            entry.pop("attention", None)
            if current.get("attention"):
                entry["attention"] = current["attention"]
        prs[draft] = entry
    return {"prs": prs}


def pr_notices(ledger: dict) -> list:
    """从 PR 记录生成只读提醒。"""
    notices = []
    for pr in _latest_prs(ledger).values():
        attention = pr.get("attention")
        if pr.get("state") not in CHECKABLE or not isinstance(attention, dict):
            continue
        checks = attention.get("failed_checks")
        checks = [name for name in checks if isinstance(name, str)] if isinstance(checks, list) else []
        review = attention.get("changes_requested") is True
        conflicts = attention.get("conflicts") is True
        if review or conflicts or checks:
            notices.append({"url": _pr_link(pr), "repo": pr["repo"], "number": pr["number"],
                            "changesRequested": review, "conflicts": conflicts,
                            "failedChecks": checks, "stale": bool(attention.get("stale"))
                            or pr["state"] == "unknown"})
    return notices


def _spread_group_result(pr: dict, result) -> tuple:
    """把组内共用的一次查询结果写到某份草稿上：覆盖 state/checked_at/source/platform。

    repo/number/url 等身份字段保留这份草稿自己的值；同组共用同一个 checked_at 与 error，
    查询失败时每份草稿都落成 unknown。platform 随组结果刷新，与单条 `_run_check` 的语义
    一致：同组走 URL 分组时组内适配器必然相同。
    """
    entry, error, detail = result
    if entry is None:
        return None, error, detail
    merged = dict(pr)
    merged.pop("attention", None)
    if entry.get("state") == "merged" and pr.get("state") != "merged":
        merged.pop("merge_commit", None)
    for field in ("state", "checked_at", "source", "platform", "attention"):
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
        "url": url, "note": str(args.note or ""), "labels": labels,
        "source": "user", "chosen_at": now_iso(),
    }
    before = ledger_sha256(root)
    data = load_ledger(root)
    data["target"] = target
    # 先取文件指纹、再读 settings 内容：记录写完后才写 settings，这一段窗口里别的写者
    # （面板 --set-sync）改过配置就必须放弃覆盖，而不是拿旧 sync 段盖回去。
    # 这里不传 --expect-sha256：那个令牌是记录的（面板从 --list-targets 的 sha256 取）。
    settings_sha = _settings_sha_or_none(root)
    settings, _source, _problem = kb_sync.load_settings(Path(root))
    try:
        digest = save_ledger(root, data,
                             expect_sha=(args.expect_sha256 if args.expect_sha256 is not None
                                         else before or ""))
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


def _validate_pr_args(args):
    draft = str(args.draft or "").strip()
    platform = str(args.platform or "").strip()
    repo = str(args.repo or "").strip()
    url = str(args.url or "").strip()
    if not draft:
        return None, "--set 需要 --draft"
    if not url:
        return None, "--set 需要 --url"
    if urllib.parse.urlsplit(url).scheme.lower() not in ("http", "https"):
        return None, "--set 的 --url 需要 http/https 地址"
    parsed = parse_remote_url(url)
    if not platform:
        adapter = adapter_for_host(load_adapters(), parsed.get("host"))
        platform = str(adapter.get("id") or "") if adapter else ""
        if not platform:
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
    before = ledger_sha256(root)
    data = load_ledger(root)
    previous = data["prs"].get(values["draft"])
    previous = dict(previous) if isinstance(previous, dict) else {}
    same_pr = previous.get("url") == values["url"]
    if (previous and not same_pr
            and str(previous.get("state") or "unknown") in ("open", "unknown")
            and not args.replace_open):
        return _fail("E_PR_OPEN", "这份草稿仍关联开放或状态未知的 PR；"
                       "先查清或关闭原 PR，或显式加 --replace-open")
    now = now_iso()
    # 同一 PR 的补录只补本地绑定，不能把平台已确认的 merged/closed、merge_commit、
    # checked_at 或正文证据重建掉。换 PR 时才从新的平台身份开始。
    entry = dict(previous) if same_pr else {}
    entry.update({"platform": values["platform"], "repo": values["repo"],
                  "number": values["number"], "url": values["url"], "updated_at": now})
    if args.state is not None or not same_pr:
        entry["state"] = values["state"]
        entry["source"] = "ledger"
    entry["created_at"] = (previous.get("created_at") or now) if same_pr else now
    if values["remote"]:
        entry["remote"] = values["remote"]

    head_given = bool(str(args.head or "").strip())
    submission_given = bool(str(args.submission_id or "").strip())
    if previous and not same_pr and not (head_given and submission_given):
        return _arg_fail("重新关联另一份 PR 时，必须成对提供新 --head 与 --submission-id")
    if head_given != submission_given:
        if not same_pr:
            return _arg_fail("--head 与 --submission-id 必须成对提供")
        if head_given:
            if not previous.get("submission_id"):
                return _arg_fail("只给 --head 时，原记录必须已有可配对的 submission_id")
            if previous.get("head") and previous.get("head") != str(args.head).strip():
                return _arg_fail("新 head 必须同时给新的 --submission-id，不能与旧绑定拼合")
        else:
            if not previous.get("head"):
                return _arg_fail("只给 --submission-id 时，原记录必须已有可配对的 head")
            if (previous.get("submission_id")
                    and previous.get("submission_id") != str(args.submission_id).strip()):
                return _arg_fail("新 submission_id 必须同时给新的 --head，不能与旧绑定拼合")
    for name in ("head", "submission_id"):
        value = str(getattr(args, name, None) or "").strip()
        if value:
            entry[name] = value
        elif not same_pr:
            entry.pop(name, None)
    if args.base:
        entry["base"] = str(args.base).strip()
    elif not same_pr:
        entry.pop("base", None)

    # 重新关联或向原 PR 推送新版本时，保留上一轮的 PR + 提交身份。查询与收尾只认
    # 当前 entry；attempts 用于解释旧结果，绝不让旧合入状态覆盖新提交。
    changed_attempt = bool(previous) and (not same_pr or (
        (previous.get("head") and previous.get("head") != entry.get("head"))
        or (previous.get("submission_id")
            and previous.get("submission_id") != entry.get("submission_id"))
    ))
    attempts = list(previous.get("attempts") or []) if isinstance(previous.get("attempts"), list) else []
    if changed_attempt:
        attempts.append({k: v for k, v in previous.items() if k != "attempts"})
    if changed_attempt or entry.get("state") not in CHECKABLE:
        entry.pop("attention", None)
    if attempts:
        entry["attempts"] = attempts[-20:]
    data["prs"][values["draft"]] = entry
    try:
        digest = save_ledger(root, data,
                             expect_sha=(args.expect_sha256 if args.expect_sha256 is not None
                                         else before or ""))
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
    before = ledger_sha256(root)
    data = load_ledger(root)
    entry = _check_snapshot(data)["prs"].get(draft)
    if not isinstance(entry, dict):
        return _fail("E_NOT_FOUND", f"PR 记录里没有这份草稿的条目：{draft}")
    entry.update({"state": state, "source": "manual", "checked_at": _checked_at()})
    _update_attention(entry, {})
    data["prs"][draft] = entry
    try:
        digest = save_ledger(root, data,
                             expect_sha=(args.expect_sha256 if args.expect_sha256 is not None
                                         else before or ""))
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
    before = ledger_sha256(root)
    data = load_ledger(root)
    expected = getattr(args, "expect_sha256", None)
    if expected is not None and expected != before:
        # 面板拿的是旧队列时，查询与写回都建立在过期快照上。查询前按 CAS 拒绝；
        # 写回仍用函数内 read-before CAS 兜底。
        return _fail("E_CAS", str(CasConflict(expected, before or "")))
    entry, error, detail = _run_check(_check_snapshot(data), draft, adapters)
    if entry is None:
        return _fail(error["code"], error["message"])
    data["prs"][draft] = entry
    try:
        digest = save_ledger(root, data, expect_sha=before or "")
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


def _done_line(*, ok: bool, checked: list, ledger: dict = None, sha256: str = None,
               error_code: str = None, message: str = None, write_failed: bool = False) -> dict:
    """done 行：与 --json 的最终载荷同形，只多一个 type（见文件头的契约）。"""
    payload = {"type": "done", "ok": ok, "checked": checked}
    if error_code:
        payload["error"] = {"code": error_code, "message": message or ""}
    if write_failed:
        payload["write_failed"] = True
    if ledger is not None:
        payload["ledger"] = ledger
    if sha256 is not None:
        payload["sha256"] = sha256
    return payload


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


def cmd_check_all(root, args) -> int:
    json_lines = bool(getattr(args, "json_lines", False))
    adapters = load_adapters()
    before = ledger_sha256(root)
    data = load_ledger(root)
    # 查询走只读快照：worker 只返回结果，不改记录；写回统一在主线程按草稿键顺序做。
    snapshot = _check_snapshot(data)
    drafts = [draft for draft in sorted(snapshot["prs"].keys())
              if isinstance(snapshot["prs"].get(draft), dict)
              and str(snapshot["prs"][draft].get("state") or "") in CHECKABLE]
    # 面板多选后按所选查询：只查这些草稿键，其余行不动。未知键直接忽略——
    # 界面上的 key 来自同一份记录快照，对不上说明记录在两次读之间变了，不是参数错。
    only = set(str(key) for key in (getattr(args, "only_draft", None) or []) if key)
    if only:
        drafts = [draft for draft in drafts if draft in only]
    # 同一 PR 的多份草稿只查一次：按 PR 身份分组，组内草稿键最小的一条代表提交查询。
    groups = {}
    for draft in drafts:
        groups.setdefault(_check_group_key(snapshot["prs"][draft], adapters), []).append(draft)
    results = {}
    if groups:
        # 提交数等于唯一 PR 数，CHECK_ALL_WORKERS 仍是同时在查的 PR 上限。
        with ThreadPoolExecutor(max_workers=CHECK_ALL_WORKERS) as pool:
            futures = {pool.submit(_run_check, snapshot, members[0], adapters): members
                       for members in groups.values()}
            for future in as_completed(futures):
                # _run_check 已把适配器异常归一成 unknown；这里仍不吞异常，交给 main 折 JSON。
                members = futures[future]
                group_result = future.result()
                for draft in members:
                    results[draft] = _spread_group_result(snapshot["prs"][draft], group_result)
                # 组内按草稿键序打 row；行序仍是查询完成序（面板按 draft 覆盖，不看顺序）。
                if json_lines:
                    for draft in members:
                        _print_json_line(_row_line(draft, results[draft]))
    checked = []
    all_ok = True
    for draft in drafts:  # 按草稿键排序输出，与并发完成顺序无关
        entry, error, detail = results[draft]
        if entry is None:
            checked.append({"draft": draft, "ok": False, "state": "unknown",
                            "error": error["code"]})
            all_ok = False
            continue
        data["prs"][draft] = entry
        item = {"draft": draft, "ok": error is None, "state": entry["state"]}
        if error:
            item["error"] = error["code"]
            all_ok = False
        checked.append(item)
    try:
        digest = save_ledger(root, data, expect_sha=before or "")
    except CasConflict as exc:
        if json_lines:
            _print_json_line(_done_line(ok=False, checked=checked,
                                        error_code="E_CAS", message=str(exc)))
            return EXIT_OK
        return _fail("E_CAS", str(exc), extra={"checked": checked})
    except LedgerError as exc:
        if json_lines:
            _print_json_line(_done_line(ok=False, checked=checked,
                                        error_code="E_LEDGER", message=str(exc),
                                        write_failed=True))
            return EXIT_OK
        return _fail("E_LEDGER", str(exc), extra={"checked": checked, "write_failed": True})
    if json_lines:
        if all_ok:
            _print_json_line(_done_line(ok=True, checked=checked,
                                        ledger=data, sha256=digest))
            return EXIT_OK
        _print_json_line(_done_line(ok=False, checked=checked, ledger=data, sha256=digest,
                                    error_code="E_CHECK_PARTIAL",
                                    message="有 PR 状态没查到（见 checked）"))
        return EXIT_OK
    return _ok({"checked": checked, "ledger": data, "sha256": digest}, code=EXIT_OK) \
        if all_ok else _fail("E_CHECK_PARTIAL", "有 PR 状态没查到（见 checked）",
                             extra={"checked": checked, "ledger": data, "sha256": digest})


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
