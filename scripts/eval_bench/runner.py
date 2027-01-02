"""运行器基元：调一次被测对象（模型接口或子进程）、开运行目录、写运行记录。

不管题目是什么、怎么评分。四套评测包各自的 `run_*.py` 只负责选题、拼提示词和调用评分器。

记录约定：
- 每次运行一个目录，`results.jsonl` 逐题一行，`run_meta.json` 一份运行级配置，`usage.json` 逐题效率用量；
- `run_meta.runner_version` 取自 `eval_bench.__version__`，两次运行的 run_meta 相同才可比；
- 目录里已有结果时默认拒绝再跑（避免追加出重复行），显式 `append=True` 才续跑。

`run_meta` 里三个提交号的关系（`source_checkout_identity` 写）：`kb_source_commit` 是被测知识库所在检出的 HEAD（`--sleuth-root`，不给就是本仓库）；
`runner_commit` 是运行器代码所在仓库的 HEAD（本文件所在的仓库）；`sleuth_commit` 与 `kb_source_commit` 同值，只给旧读端用。
比较时知识库一致性看 `kb_digest`（内容摘要），这两个提交号只作溯源：两侧 `runner_commit` 不同默认拒绝比较，
显式放行后结果标 `cross_runner`（规则在 `stats.compare_runs`）。

网络隔离（`cmd` 后端）由 `eval/bench/examples/adapter_bridge.sh` 落地，本模块只放几段纯逻辑：
`sandbox_profile` 生成 macOS Seatbelt 规则文本（含对反代日志目录的整体禁读禁写）；`audit_session_events` 跑后
按文本规则扫会话日志里的联网动作——kernel-isolated 下只记遥测 `network_attempts`，不改测量状态；
`parse_proxy_log` 把反代请求日志汇总成 `proxy_requests`，`network_violation_from_proxy` 据此按失败关闭口径判
「是否泄漏」（反代是 Seatbelt 唯一放行的出站口）。逐题的 `run_meta_partial.json` 带回 `network_policy` /
`budget_exhausted` / `isolation_canary` / `proxy_requests` / `network_attempts` / `network_violation`，
`classify_measurement` 据此分类（kernel-isolated 下有尝试而反代无泄漏记 `valid` + `network_attempted`），
`network_policy_from_partial` 据此推导逐题观测值。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eval_bench import __version__

RUNNER_VERSION = __version__
DEFAULT_TEMPERATURE = 0.0
REPO_ROOT = Path(__file__).resolve().parents[2]

MEASUREMENT_VALID = "valid"
MEASUREMENT_FAILED = "measurement_failed"
TRACE_MODES = ("not_applicable", "optional", "required")
USAGE_FIELDS = (
    "turns",
    "tokens_in_uncached",
    "cache_read",
    "cache_write",
    "tokens_out",
    "tool_calls",
    "bytes_read",
    "elapsed_s",
)
USAGE_SOURCES = ("dsh-session", "openai-usage", "field-sandbox")
USAGE_SCHEMA = "usage-v1"

# 网络隔离强度（run_meta.network_policy 与逐题记录的 network_policy 共用一套取值）：
# kernel-isolated  系统级沙箱只放行到本地反代的端口（macOS Seatbelt）；
# audit-enforced   没有系统级隔离，只在跑后扫会话日志里的联网动作；
# open             两者都没有；
# not_applicable   被测对象是模型接口（openai-api / mock），没有可联网的进程。
NETWORK_POLICY_KERNEL = "kernel-isolated"
NETWORK_POLICY_AUDIT = "audit-enforced"
NETWORK_POLICY_OPEN = "open"
NETWORK_POLICY_NA = "not_applicable"
NETWORK_POLICIES = (NETWORK_POLICY_KERNEL, NETWORK_POLICY_AUDIT, NETWORK_POLICY_OPEN, NETWORK_POLICY_NA)
# cmd 后端参与比较时至少要到这个集合里；open 不进比较。
CMD_COMPARABLE_POLICIES = (NETWORK_POLICY_KERNEL, NETWORK_POLICY_AUDIT)
# Seatbelt 规则里整体禁读的源仓库目录（答案面）。
READ_DENY_SUBDIRS = ("knowledge", "references", "postmortems", "eval/bench", "eval/golden", "oracles")
# dsh 启动时以写模式打开的唯一文件，按文件名精确放行。
DSH_HEADLESS_PROFILE_REL = "profiles/headless/cordis.yml"
# 会话日志里直接联网的工具名（dsh 的 web 插件）。
WEB_TOOL_NAMES = ("web_fetch", "web_search")
# bash 命令里出现即判联网的可执行名（HTTPie 的 http/https 不列：命令串里作为普通词出现太频繁）。
NETWORK_CLIENT_RE = re.compile(r"(?<![\w/.-])(curl|wget|nc|ncat|netcat|ssh|scp|sftp|telnet|ftp)(?![\w-])", re.IGNORECASE)
GIT_NETWORK_RE = re.compile(r"\bgit\s+(?:-\S+\s+)*(?:clone|fetch|pull|ls-remote|push)\b", re.IGNORECASE)
PKG_INSTALL_RE = re.compile(
    r"\b(?:pip3?|pipx|uv|npm|pnpm|yarn|apt-get|apt|brew|conda)\s+(?:install|add)\b", re.IGNORECASE
)
# 审计样例里要抹掉的凭据形态（命令串可能带 Bearer / api_key=...）。
SECRET_PATTERNS = (
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE),
    re.compile(r"((?:api[_-]?key|token|secret|password)[A-Za-z_]*\s*[=:]\s*[\"']?)[^\"'\s&]+", re.IGNORECASE),
)
AUDIT_EXAMPLE_LIMIT = 10
AUDIT_EXCERPT_CHARS = 200
# 反代请求日志（llm_proxy.py 写）每行的形状：`METHOD path -> status`，反代自己拒转的行末尾多一个 `refused`。
# 上游也可能回 403（密钥无效等），靠 `refused` 区分「反代拒转」与「转发了、上游 403」。
PROXY_LOG_LINE_RE = re.compile(r"^(?P<method>[A-Z]+) (?P<path>\S+) -> (?P<status>\d{3})(?P<refused> refused)?$")
# 运行前内核断网金丝雀（adapter_bridge.sh 的 isolation_canary）：沙箱内对 TEST-NET-1 的 192.0.2.1:443 做一次 TCP
# connect，期望内核回 EPERM；通过后桥把这个值写进 partial 的 isolation_canary。
ISOLATION_CANARY_VERIFIED = "eperm_verified"


@dataclass(frozen=True)
class Usage:
    """一次被测调用的效率用量（设计 1.6）。

    缺失有两种表示：字段为 `None` 表示未记录；字段为数值 `0` 且 `applicable[字段]`
    为 `False` 表示结构性不适用（例如裸模型没有工具调用）。不用 0 代替未记录。
    """

    turns: int | None = None
    tokens_in_uncached: int | None = None
    cache_read: int | None = None
    cache_write: int | None = None
    tokens_out: int | None = None
    tool_calls: int | None = None
    bytes_read: int | None = None
    elapsed_s: float | None = None
    source: str | None = None
    applicable: Mapping[str, bool] = field(default_factory=lambda: {name: False for name in USAGE_FIELDS})
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {field: getattr(self, field) for field in USAGE_FIELDS}
        payload["source"] = self.source
        payload["applicable"] = {field: bool(dict(self.applicable).get(field, False)) for field in USAGE_FIELDS}
        payload["reason"] = self.reason
        return payload


@dataclass(frozen=True)
class ContestantResult:
    """一次被测调用的结果。`answer` 是 stdout 或模型回复；`error` 只在失败时有值。"""

    answer: str
    exit_code: int
    elapsed_s: float
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    error: str | None = None
    timed_out: bool = False


def call_chat_completions(base_url: str, api_key: str, payload: dict[str, Any], timeout_s: float) -> dict[str, Any]:
    """POST 到 OpenAI 兼容的 `/chat/completions`，返回解析后的 JSON。只接受 http(s)。"""
    clean_base = base_url.rstrip("/")
    if not clean_base.startswith(("http://", "https://")):
        msg = f"API base URL must start with http:// or https://, got {base_url!r}"
        raise ValueError(msg)
    req = urllib.request.Request(  # noqa: S310
        f"{clean_base}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def sampling_params(temperature: float | None = DEFAULT_TEMPERATURE, seed: int | None = None) -> dict[str, Any]:
    """请求体里的采样字段。`temperature=None` 或 `seed=None` 表示不发送，用服务端默认值。"""
    params: dict[str, Any] = {}
    if temperature is not None:
        params["temperature"] = temperature
    if seed is not None:
        params["seed"] = seed
    return params


def budget_params(reasoning_effort: str | None = None, max_tokens: int | None = None) -> dict[str, Any]:
    """请求体里的预算字段。`reasoning_effort` 给了就开 thinking 并带 `reasoning_effort`；`max_tokens` 给了才发。

    不设默认值：两个都不给时返回空字典，请求体与加这两个参数之前完全一致。
    """
    params: dict[str, Any] = {}
    if reasoning_effort:
        params["thinking"] = {"type": "enabled", "clear_thinking": False}
        params["reasoning_effort"] = reasoning_effort
    if max_tokens is not None:
        params["max_tokens"] = int(max_tokens)
    return params


# 桥回写 trace 与会话号需要的时间：运行器把 --timeout-s 减去这段（最多 30 秒、不少于 10%）透出为
# EVAL_TIMEOUT_S，被测对象的超时先于运行器的硬超时触发，桥才来得及回传。
BRIDGE_GRACE_MAX_S = 30.0


def bridge_timeout_s(timeout_s: float) -> float:
    """被测对象（agent_adapter.py --timeout）的时间预算：比运行器的硬超时早一段，留出回写时间。"""
    timeout_s = float(timeout_s)
    grace = min(BRIDGE_GRACE_MAX_S, timeout_s / 10.0)
    return max(1.0, round(timeout_s - grace, 3))


def openai_contestant(
    prompt: str,
    *,
    model: str,
    api_base: str,
    api_key: str,
    system_prompt: str | None = None,
    temperature: float | None = DEFAULT_TEMPERATURE,
    seed: int | None = None,
    timeout_s: float = 300.0,
    reasoning_effort: str | None = None,
    max_tokens: int | None = None,
) -> ContestantResult:
    """把题面（可带系统提示）发给被测模型，返回回复与 token 用量；接口失败记在 `error`。"""
    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})
    t0 = time.monotonic()
    try:
        body = call_chat_completions(
            api_base,
            api_key,
            {
                "model": model,
                "messages": messages,
                **sampling_params(temperature, seed),
                **budget_params(reasoning_effort, max_tokens),
            },
            timeout_s,
        )
        msg = body["choices"][0]["message"]
        usage = body.get("usage") or {}
        details = usage.get("prompt_tokens_details") or {}
        return ContestantResult(
            answer=str(msg.get("content") or "").strip(),
            exit_code=0,
            elapsed_s=round(time.monotonic() - t0, 2),
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            cached_tokens=int(details.get("cached_tokens") or usage.get("prompt_cache_hit_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
        )
    except (OSError, ValueError, KeyError, urllib.error.URLError) as exc:
        detail = f"{type(exc).__name__}: {exc}"
        timed_out = isinstance(exc, TimeoutError) or "timed out" in detail.lower() or "timeout" in detail.lower()
        return ContestantResult(
            answer="",
            exit_code=1,
            elapsed_s=round(time.monotonic() - t0, 2),
            error=detail,
            timed_out=timed_out,
        )


def cmd_contestant(
    stdin_text: str,
    *,
    cmd: str,
    env_extra: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    timeout_s: float = 300.0,
    trace_path: Path | None = None,
) -> ContestantResult:
    """起一个子进程当被测对象：题面走 stdin，答卷取 stdout。

    `cmd` 用 shlex 切词，不经 shell；`env_extra` 是调用方定义的 `EVAL_*` 变量；
    `trace_path` 给了就透出 `EVAL_TRACE`，被测对象可以把 trace 写到那里（不强制）。
    子进程退出非 0 时把 stderr 前 500 字记进 `error`；超时记 124。
    """
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    if env_extra:
        env.update({k: str(v) for k, v in env_extra.items()})
    if trace_path is not None:
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        env["EVAL_TRACE"] = str(trace_path)
    # On Windows keep backslashes in paths (POSIX mode would eat them); drop the quotes
    # that shlex.quote() from tests or callers may have added around single tokens.
    argv = [tok.strip("'\"") for tok in shlex.split(cmd, posix=(os.name != "nt"))]
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            argv,
            input=stdin_text.encode("utf-8"),
            capture_output=True,
            cwd=str(cwd) if cwd is not None else None,
            env=env,
            timeout=timeout_s,
            check=False,
        )
        stderr = proc.stderr.decode("utf-8", errors="replace")
        return ContestantResult(
            answer=proc.stdout.decode("utf-8", errors="replace").strip(),
            exit_code=proc.returncode,
            elapsed_s=round(time.monotonic() - t0, 2),
            error=(stderr.strip()[:500] if proc.returncode != 0 and stderr.strip() else None),
        )
    except subprocess.TimeoutExpired:
        return ContestantResult(
            answer="",
            exit_code=124,
            elapsed_s=round(time.monotonic() - t0, 2),
            error="timeout",
            timed_out=True,
        )
    except OSError as exc:
        return ContestantResult(answer="", exit_code=1, elapsed_s=round(time.monotonic() - t0, 2), error=str(exc))


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def _float_or_none(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def read_session_cost(session_id: str, *, timeout_s: float = 120.0) -> dict[str, Any]:
    """调 `scripts/session_cost.mjs --session <id> --json`，返回解析后的会话账单。

    抽成独立函数便于测试注入合成 JSON；找不到 node、脚本失败或输出不是 JSON 对象时抛异常。
    """
    node = shutil.which("node")
    if not node:
        raise RuntimeError("node not available")
    script = REPO_ROOT / "scripts" / "session_cost.mjs"
    proc = subprocess.run(
        [node, str(script), "--session", str(session_id), "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[:200]
        raise RuntimeError(f"session_cost exit {proc.returncode}: {detail}")
    data = json.loads(proc.stdout)
    if not isinstance(data, dict):
        raise ValueError("session_cost output is not a JSON object")
    return data


def _unrecorded_usage(source: str | None, reason: str, *, applicable: Mapping[str, bool] | None = None) -> Usage:
    app = {field: False for field in USAGE_FIELDS}
    if applicable:
        app.update({field: bool(value) for field, value in applicable.items()})
    return Usage(source=source, applicable=app, reason=reason)


def _dsh_session_usage(source: str, harness_session: str | None, elapsed_s: float | None) -> Usage:
    if not harness_session:
        return _unrecorded_usage(source, "harness_session not recorded")
    try:
        payload = read_session_cost(str(harness_session))
    except Exception as exc:  # noqa: BLE001 - 采集失败只记未记录，不让运行失败
        return _unrecorded_usage(source, f"session_cost failed: {type(exc).__name__}: {exc}")
    totals = payload.get("totals") if isinstance(payload.get("totals"), dict) else {}
    traffic = payload.get("toolTraffic") if isinstance(payload.get("toolTraffic"), dict) else {}
    turns_raw = payload.get("turns")
    turns = len(turns_raw) if isinstance(turns_raw, list) else None
    app = {field: True for field in USAGE_FIELDS}
    return Usage(
        turns=turns,
        tokens_in_uncached=_int_or_none(totals.get("uncachedInput")),
        cache_read=_int_or_none(totals.get("cacheRead")),
        cache_write=_int_or_none(totals.get("cacheWrite")),
        tokens_out=_int_or_none(totals.get("output")),
        tool_calls=_int_or_none(traffic.get("calls")),
        bytes_read=_int_or_none(traffic.get("resultBytes")),
        elapsed_s=_float_or_none(elapsed_s),
        source=source,
        applicable=app,
        reason=None,
    )


def _openai_usage(source: str, api_usage: Mapping[str, Any] | None, elapsed_s: float | None) -> Usage:
    app = {field: True for field in USAGE_FIELDS}
    app["tool_calls"] = False
    app["bytes_read"] = False
    base: dict[str, Any] = {
        "turns": 1,
        "tool_calls": 0,
        "bytes_read": 0,
        "elapsed_s": _float_or_none(elapsed_s),
        "source": source,
        "applicable": app,
        "reason": None,
    }
    if not isinstance(api_usage, Mapping) or not api_usage:
        base["reason"] = "api_usage not recorded"
        return Usage(**base)
    if "tokens_in_uncached" in api_usage or "tokens_out" in api_usage:
        base["tokens_in_uncached"] = _int_or_none(api_usage.get("tokens_in_uncached"))
        base["cache_read"] = _int_or_none(api_usage.get("cache_read"))
        base["tokens_out"] = _int_or_none(api_usage.get("tokens_out"))
        if "cache_write" in api_usage:
            base["cache_write"] = _int_or_none(api_usage.get("cache_write"))
        else:
            base["cache_write"] = 0
            app["cache_write"] = False
        return Usage(**base)
    prompt = _int_or_none(api_usage.get("prompt_tokens", api_usage.get("input_tokens")))
    completion = _int_or_none(api_usage.get("completion_tokens", api_usage.get("output_tokens")))
    details = api_usage.get("prompt_tokens_details")
    cached: int | None = None
    if isinstance(details, Mapping) and "cached_tokens" in details:
        cached = _int_or_none(details.get("cached_tokens"))
    elif "cached_tokens" in api_usage:
        cached = _int_or_none(api_usage.get("cached_tokens"))
    elif "prompt_cache_hit_tokens" in api_usage:
        cached = _int_or_none(api_usage.get("prompt_cache_hit_tokens"))
    base["tokens_out"] = completion
    if prompt is not None:
        hit = cached or 0
        base["cache_read"] = hit
        base["tokens_in_uncached"] = max(0, prompt - hit)
    else:
        base["cache_read"] = None
        base["tokens_in_uncached"] = None
    if "cache_write" in api_usage:
        base["cache_write"] = _int_or_none(api_usage.get("cache_write"))
    else:
        base["cache_write"] = 0
        app["cache_write"] = False
    return Usage(**base)


def _field_sandbox_usage(source: str, stats: Mapping[str, Any] | None, elapsed_s: float | None) -> Usage:
    app = {field: False for field in USAGE_FIELDS}
    app["turns"] = True
    app["tool_calls"] = True
    app["bytes_read"] = True
    app["elapsed_s"] = True
    if not isinstance(stats, Mapping):
        stats = {}
    reason = None if stats else "sandbox_stats not recorded"
    return Usage(
        turns=_int_or_none(stats.get("turns")),
        tokens_in_uncached=0,
        cache_read=0,
        cache_write=0,
        tokens_out=0,
        tool_calls=_int_or_none(stats.get("tool_calls")),
        bytes_read=_int_or_none(stats.get("bytes_read")),
        elapsed_s=_float_or_none(elapsed_s),
        source=source,
        applicable=app,
        reason=reason,
    )


def collect_usage(
    *,
    source: str | None,
    harness_session: str | None = None,
    trace_path: Path | None = None,
    sandbox_stats: Mapping[str, Any] | None = None,
    api_usage: Mapping[str, Any] | None = None,
    elapsed_s: float | None = None,
) -> Usage:
    """统一效率采集接口（设计 1.6）：按 source 取用量，字段映射与缺失表示见 `Usage`。"""
    del trace_path  # 预留给后续按 trace 回退的采集；P5 只走显式来源
    if source is None or source in ("", "none"):
        return _unrecorded_usage(None, "usage source not recorded")
    if source == "dsh-session":
        return _dsh_session_usage(source, harness_session, elapsed_s)
    if source == "openai-usage":
        return _openai_usage(source, api_usage, elapsed_s)
    if source == "field-sandbox":
        return _field_sandbox_usage(source, sandbox_stats, elapsed_s)
    raise ValueError(f"unknown usage source {source!r} (expected one of {USAGE_SOURCES} or none)")


def api_usage_from_result(result: ContestantResult) -> dict[str, Any] | None:
    """把 openai-api 后端的 ContestantResult token 字段整理成 collect_usage 的 api_usage。"""
    if result.exit_code != 0 and not (result.prompt_tokens or result.cached_tokens or result.completion_tokens):
        return None
    return {
        "prompt_tokens": result.prompt_tokens,
        "cached_tokens": result.cached_tokens,
        "completion_tokens": result.completion_tokens,
    }


def collect_backend_usage(
    backend: str | None,
    result: ContestantResult,
    *,
    trace_path: Path | None = None,
    harness_session: str | None = None,
    sandbox_stats: Mapping[str, Any] | None = None,
) -> Usage:
    """按后端类型调 collect_usage：openai-api 取接口 usage，cmd 取 dsh 会话账单，其余未记录。"""
    if backend == "openai-api":
        return collect_usage(
            source="openai-usage",
            harness_session=None,
            trace_path=None,
            sandbox_stats=None,
            api_usage=api_usage_from_result(result),
            elapsed_s=float(result.elapsed_s),
        )
    if backend == "cmd":
        return collect_usage(
            source="dsh-session",
            harness_session=harness_session,
            trace_path=trace_path,
            sandbox_stats=None,
            api_usage=None,
            elapsed_s=float(result.elapsed_s),
        )
    if backend == "field-sandbox":
        return collect_usage(
            source="field-sandbox",
            harness_session=None,
            trace_path=trace_path,
            sandbox_stats=sandbox_stats,
            api_usage=None,
            elapsed_s=float(result.elapsed_s),
        )
    return collect_usage(
        source="none",
        harness_session=None,
        trace_path=trace_path,
        sandbox_stats=None,
        api_usage=None,
        elapsed_s=float(result.elapsed_s),
    )


def usage_to_dict(usage: Usage | Mapping[str, Any] | None) -> dict[str, Any] | None:
    if usage is None:
        return None
    if isinstance(usage, Usage):
        return usage.as_dict()
    return dict(usage)


def write_usage(run_dir: Path, cases: Mapping[str, Usage | Mapping[str, Any] | None]) -> Path:
    """写运行目录下的 usage.json（与 run_meta.json 并列）；逐题记录里的 usage 是同一份数据。"""
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": USAGE_SCHEMA,
        "cases": {str(cid): usage_to_dict(usage) for cid, usage in cases.items()},
    }
    path = run_dir / "usage.json"
    write_json(path, payload)
    return path


def read_usage(path: Path) -> dict[str, dict[str, Any] | None]:
    """读 usage.json（可给运行目录、结果文件或 usage.json 本身）；没有文件返回空映射。"""
    path = Path(path)
    if path.name == "usage.json" and path.is_file():
        usage_path = path
    else:
        run_dir = path if path.is_dir() else path.parent
        usage_path = run_dir / "usage.json"
    if not usage_path.is_file():
        return {}
    try:
        payload = json.loads(usage_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    cases = payload.get("cases") if isinstance(payload, dict) else None
    if not isinstance(cases, dict):
        return {}
    return {str(cid): (dict(rec) if isinstance(rec, Mapping) else None) for cid, rec in cases.items()}


def open_run_dir(default_root: Path, run_name: str, *, out_dir: Path | None = None, append: bool = False,
                 results_name: str = "results.jsonl") -> Path:
    """建运行目录；里面已有结果且没说 `append` 就退 2（返回前抛 SystemExit）。"""
    run_dir = out_dir or default_root / run_name
    run_dir.mkdir(parents=True, exist_ok=True)
    results = run_dir / results_name
    if results.is_file() and results.read_text(encoding="utf-8").strip() and not append:
        print(
            f"ERROR: {results} already has records; re-running would append duplicates. "
            "Pass a different --out-dir, or --append to continue the same run.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return run_dir


def git_head(root: Path | None) -> str | None:
    """某个检出的当前 commit；没有 git 时返回 None。"""
    if root is None:
        return None
    proc = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None


def source_root(explicit: Path | None = None) -> Path:
    """身份字段的源检出根：给了 `--sleuth-root` 用它，否则运行器所在仓库根。

    `EVAL_SLEUTH_DIR` 常常是逐题剥离沙箱（没有 `.git`、内容已剥），不能当源检出。
    """
    return Path(explicit) if explicit is not None else REPO_ROOT


def source_checkout_identity(sleuth_root: Path | None = None) -> dict[str, Any]:
    """剥离前源检出的版本身份：知识库来源提交、运行器提交与知识库读侧摘要。

    `kb_source_commit` 取 `sleuth_root` 的 HEAD，`runner_commit` 取本文件所在仓库的 HEAD；
    `sleuth_commit` 是 `kb_source_commit` 的同值别名（兼容旧读端）。`kb_digest` 对 `sleuth_root`
    的 `knowledge/` 与 `references/` 取内容摘要，不随提交号变化。
    """
    from eval_bench import asof

    root = source_root(sleuth_root)
    kb_source_commit = git_head(root)
    return {
        "sleuth_commit": kb_source_commit,
        "kb_source_commit": kb_source_commit,
        "runner_commit": git_head(REPO_ROOT),
        "kb_digest": asof.kb_digest(root),
    }


def trace_requirement(env_arm: Mapping[str, Any] | None, arm: str | None = None) -> str:
    """按组别读任务声明的 trace 要求；bare 结构性不适用。"""
    if arm == "bare":
        return "not_applicable"
    if isinstance(env_arm, Mapping):
        req = env_arm.get("trace")
        if req in TRACE_MODES:
            return str(req)
    if arm in ("kb-only", "full"):
        return "optional"
    return "not_applicable"


def trace_applicable(arm: str | None, env_arm: Mapping[str, Any] | None = None) -> bool:
    """该组别是否需要过程记录维度（bare 为结构性不适用）。"""
    return trace_requirement(env_arm, arm) != "not_applicable"


def merge_measurement(
    initial_measurement: str,
    initial_flags: Iterable[str] = (),
    record_measurement: str = MEASUREMENT_VALID,
    record_flags: Iterable[str] = (),
) -> tuple[str, list[str]]:
    """合并运行器初值与评分器结果：评分器可追加 flags，不能把 measurement_failed 改回 valid。"""
    failed = initial_measurement == MEASUREMENT_FAILED or record_measurement == MEASUREMENT_FAILED
    measurement = MEASUREMENT_FAILED if failed else MEASUREMENT_VALID
    flags: list[str] = []
    for flag in (*initial_flags, *record_flags):
        if isinstance(flag, str) and flag and flag not in flags:
            flags.append(flag)
    return measurement, flags


def resolve_model_identity(backend: str, *, model: str = "", model_id: str = "") -> tuple[str, str]:
    """按后端解析 `(model_id 比较键, contestant_backend_model 后端原始值)`。

    `openai-api` 从 `--model` 或 `--model-id` 取，`cmd` 从 `--model-id` 取，`mock` 未给时记
    `mock`；两边比较键必须完全同字符串，不猜别名。命令串不进任何模型字段，只留 `cmd_sha256`。
    """
    if backend == "openai-api":
        return (model or model_id or "unknown", model or "unknown")
    if backend == "cmd":
        value = model_id or "unknown"
        return (value, value)
    if backend == "mock":
        value = model_id or "mock"
        return (value, value)
    return ("unknown", "unknown")


def network_policy_from_partial(partial: Mapping[str, Any] | None, backend: str | None) -> str:
    """逐题观测值：`openai-api` / `mock` 恒 `not_applicable`；`cmd` 用桥回传的 `network_policy`，没回传就是 `open`。

    取值不在 `NETWORK_POLICIES` 里的也按 `open` 处理：无法证明隔离就当没隔离。
    """
    if backend in ("openai-api", "mock"):
        return NETWORK_POLICY_NA
    value = partial.get("network_policy") if isinstance(partial, Mapping) else None
    if isinstance(value, str) and value in NETWORK_POLICIES and value != NETWORK_POLICY_NA:
        return value
    return NETWORK_POLICY_OPEN


# 答卷来源：桥回传的值，说明这一题的答卷是从哪来的。
#   stdout          被测对象自己的 stdout；
#   diagnose_report stdout 空（被测对象超时或只写了 trace）时，桥从 trace 头登记的位置回收的诊断报告；
#   none            两者都没有（没有答卷）。
# 这是信息字段：不进比较键、不改 measurement 判定。
ANSWER_SOURCE_STDOUT = "stdout"
ANSWER_SOURCE_DIAGNOSE_REPORT = "diagnose_report"
ANSWER_SOURCE_NONE = "none"
ANSWER_SOURCES = (ANSWER_SOURCE_STDOUT, ANSWER_SOURCE_DIAGNOSE_REPORT, ANSWER_SOURCE_NONE)


def answer_source_from_partial(partial: Mapping[str, Any] | None) -> str | None:
    """逐题记录里的 `answer_source`：桥回传的值；没回传或取值不认识就是 None。

    只作信息记录：比较键与 measurement 判定都不看这个字段。
    """
    value = partial.get("answer_source") if isinstance(partial, Mapping) else None
    if isinstance(value, str) and value in ANSWER_SOURCES:
        return value
    return None


def _mentions_isolated_launcher(text: str | None) -> bool:
    """命令串或 JSON 列表里是否出现 dsh_isolated.sh：JSON 列表按文件名精确比，普通字符串按子串比。"""
    if not text:
        return False
    stripped = text.strip()
    if stripped.startswith("["):
        try:
            items = json.loads(stripped)
        except ValueError:
            items = None
        if isinstance(items, list):
            return any(str(x).rsplit("/", 1)[-1] == "dsh_isolated.sh" for x in items)
    return "dsh_isolated.sh" in text


def network_policy_from_cmd(cmd: str | None, backend: str | None, agent_cmd: str | None = None) -> str:
    """运行级声明：按后端与命令串推导 `run_meta.network_policy`。

    模型接口后端恒 `not_applicable`。`cmd` 后端看命令串：直接经 `dsh_isolated.sh` 启动是
    `kernel-isolated`；经 `adapter_bridge.sh` 时看它要起的 agent 命令（`agent_cmd`，即
    `SLEUTH_AGENT_CMD`）是不是 `dsh_isolated.sh`：是就 `kernel-isolated`，否则 `audit-enforced`
    （桥只在跑后审计会话日志）；两者都不是记 `open`。
    """
    if backend in ("openai-api", "mock"):
        return NETWORK_POLICY_NA
    text = cmd or ""
    if _mentions_isolated_launcher(text):
        return NETWORK_POLICY_KERNEL
    if "adapter_bridge.sh" in text:
        if _mentions_isolated_launcher(agent_cmd):
            return NETWORK_POLICY_KERNEL
        return NETWORK_POLICY_AUDIT
    return NETWORK_POLICY_OPEN


def strip_yaml_comments(text: str) -> str:
    """去掉 YAML 行尾/整行注释（引号外的 `#`），供预算标记字面搜索避免命中 header 注释。"""
    if not text:
        return text
    out_lines: list[str] = []
    for line in text.splitlines(keepends=True):
        in_single = False
        in_double = False
        escaped = False
        cut: int | None = None
        idx = 0
        while idx < len(line):
            ch = line[idx]
            if in_double:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_double = False
            elif in_single:
                if ch == "'":
                    if idx + 1 < len(line) and line[idx + 1] == "'":
                        idx += 2
                        continue
                    in_single = False
            else:
                if ch == '"':
                    in_double = True
                elif ch == "'":
                    in_single = True
                elif ch == "#" and (idx == 0 or line[idx - 1].isspace()):
                    cut = idx
                    break
            idx += 1
        if cut is not None:
            newline = "\n" if line.endswith("\n") else ""
            out_lines.append(line[:cut].rstrip() + newline)
        else:
            out_lines.append(line)
    return "".join(out_lines)


def has_budget_exhausted_marker(text: str | None) -> bool:
    """在去注释后的文本里找 `budget_exhausted` 标记（trace header 注释不算）。"""
    if not text:
        return False
    return "budget_exhausted" in strip_yaml_comments(text)


def _usage_get(usage: Any, key: str) -> Any:
    if isinstance(usage, Mapping):
        return usage.get(key)
    return getattr(usage, key, None)


def usage_turns(usage: Any, backend_kind: str | None = None) -> int | None:
    """从用量记录取可参与预算判定的轮次数；缺失或结构性不适用返回 None。"""
    if backend_kind == "openai-api" or usage is None:
        return None
    if _usage_get(usage, "applicable") is False:
        return None
    if _usage_get(usage, "structural") is True:
        return None
    if _usage_get(usage, "source") in ("openai-usage", "openai-api"):
        return None
    turns = _usage_get(usage, "turns")
    if isinstance(turns, bool):
        return None
    if isinstance(turns, int) and turns >= 0:
        return turns
    if isinstance(turns, (list, tuple)):
        return len(turns)
    return None


def budget_exhausted_signal(
    result: ContestantResult,
    budget: Mapping[str, Any] | None,
    trace_text: str | None = None,
    *,
    usage: Any = None,
    backend_kind: str | None = None,
) -> bool:
    """预算耗尽的公共判据：字面标记先去 YAML 注释，轮次预算只看可得且非结构性的 usage。"""
    if not isinstance(budget, Mapping) or not budget:
        return False
    marker_blob = "\n".join(part for part in (result.answer or "", result.error or "") if part)
    if has_budget_exhausted_marker(marker_blob) or has_budget_exhausted_marker(trace_text):
        return True
    wall_s = budget.get("wall_s")
    if isinstance(wall_s, (int, float)) and not isinstance(wall_s, bool) and wall_s > 0:
        if not result.timed_out and float(result.elapsed_s) >= float(wall_s):
            return True
    turns_budget = budget.get("turns")
    if isinstance(turns_budget, int) and not isinstance(turns_budget, bool) and turns_budget > 0:
        turns = usage_turns(usage, backend_kind)
        if turns is not None and turns >= turns_budget:
            return True
    return False


def _budget_exhausted_signal(
    result: ContestantResult,
    budget: Mapping[str, Any] | None,
    trace_text: str | None = None,
    usage: Any = None,
    backend_kind: str | None = None,
) -> bool:
    return budget_exhausted_signal(result, budget, trace_text, usage=usage, backend_kind=backend_kind)


def _sbpl_path(path: Path | str) -> str:
    """Seatbelt 规则里的路径：规范到真实路径（/tmp → /private/tmp），再转义引号与反斜杠。"""
    real = os.path.realpath(os.path.abspath(str(path)))
    return real.replace("\\", "\\\\").replace('"', '\\"')


def sandbox_profile(
    *,
    proxy_port: int,
    case_dir: Path | str,
    dsh_home: Path | str,
    source_roots: Iterable[Path | str] = (),
    reports_root: Path | str | None = None,
    sleuth_dir: Path | str | None = None,
    proxy_dir: Path | str | None = None,
) -> str:
    """生成 macOS Seatbelt（SBPL）规则文本，给 `/usr/bin/sandbox-exec -f` 用。

    规则按「后写的生效」排：先 `(deny default)` 级别的网络与写入，再逐项放行；读隔离先 deny 父目录，
    再 allow 子目录。写入只放行本题工作目录、`$DSH_HOME/sessions`、`$DSH_HOME/storages`、`/private/tmp`、
    `/private/var/folders`、`/dev` 与 dsh 的 headless profile 文件；网络只放行到本地反代端口。
    读隔离 deny 源仓库（`source_roots`）的答案目录与整个运行报告树（`reports_root`），再放行报告树的
    元数据读取（dsh 对工作目录做 realpath 要沿路读元数据）、本题目录与本题知识库沙箱（`sleuth_dir`）。
    地址主机只能写 `localhost`：写 `127.0.0.1` 会让 profile 编译失败。
    `proxy_dir` 是桥放反代端口文件与请求日志的目录（请求日志是「是否泄漏」的真值）：它通常落在
    `/private/var/folders` 下、本来就在写入白名单里，所以整体禁读禁写的两条规则必须写在所有放行之后，
    沙箱内进程才读不到、改不了、删不掉它（含硬链接与符号链接绕路：路径解析经过该目录即被拒）。
    """
    case = _sbpl_path(case_dir)
    home = _sbpl_path(dsh_home)
    lines: list[str] = [
        "(version 1)",
        "(allow default)",
        "(deny network*)",
        f'(allow network-outbound (remote ip "localhost:{int(proxy_port)}"))',
        '(allow network-bind (local ip "localhost:*"))',
        '(allow network-inbound (local ip "localhost:*"))',
        "(allow network-outbound (remote unix-socket))",
        "(deny file-write*)",
        f'(allow file-write* (subpath "{case}"))',
        f'(allow file-write* (subpath "{home}/sessions"))',
        f'(allow file-write* (subpath "{home}/storages"))',
        '(allow file-write* (subpath "/private/tmp"))',
        '(allow file-write* (subpath "/private/var/folders"))',
        '(allow file-write* (subpath "/dev"))',
    ]
    seen_roots: set[str] = set()
    for root in source_roots:
        if root is None or not str(root).strip():
            continue
        real = _sbpl_path(root)
        if real in seen_roots:
            continue
        seen_roots.add(real)
        for sub in READ_DENY_SUBDIRS:
            lines.append(f'(deny file-read* (subpath "{real}/{sub}"))')
    if reports_root is not None and str(reports_root).strip():
        reports = _sbpl_path(reports_root)
        lines.append(f'(deny file-read* (subpath "{reports}"))')
        lines.append(f'(allow file-read-metadata (subpath "{reports}"))')
    lines.append(f'(allow file-read* (subpath "{case}"))')
    if sleuth_dir is not None and str(sleuth_dir).strip():
        lines.append(f'(allow file-read* (subpath "{_sbpl_path(sleuth_dir)}"))')
    # 凭据文件按文件名精确禁读：$DSH_HOME 下的，以及真实 home 下的（DSH_HOME 另设时 dsh 不读后者，但 agent 的 bash 能读）。
    denied_files: list[str] = []
    for dsh_root in (Path(dsh_home), Path.home() / ".dsh"):
        for name in (".credentials.yaml", ".env"):
            literal = f'{_sbpl_path(dsh_root)}/{name}'
            if literal not in denied_files:
                denied_files.append(literal)
    for literal in denied_files:
        lines.append(f'(deny file-read* (literal "{literal}"))')
    home_real = _sbpl_path(dsh_home)
    lines.append(f'(allow file-write* (literal "{home_real}/{DSH_HEADLESS_PROFILE_REL}"))')
    lines.append(f'(allow file-read* (literal "{home_real}/{DSH_HEADLESS_PROFILE_REL}"))')
    if proxy_dir is not None and str(proxy_dir).strip():
        sealed = _sbpl_path(proxy_dir)
        lines.append(f'(deny file-read* (subpath "{sealed}"))')
        lines.append(f'(deny file-write* (subpath "{sealed}"))')
    return "\n".join(lines) + "\n"


def _redact_secret(text: str) -> str:
    for pattern in SECRET_PATTERNS:
        text = pattern.sub(lambda m: f"{m.group(1)}<redacted>", text)
    return text


def _result_call_id(data: Mapping) -> str:
    """`tool/result` 事件对应的调用号：`data.message.source.callId` 或 `data.message.toolCallId`。"""
    message = data.get("message") if isinstance(data.get("message"), Mapping) else {}
    source = message.get("source") if isinstance(message.get("source"), Mapping) else {}
    return str(source.get("callId") or message.get("toolCallId") or "")


def _result_text(data: Mapping) -> str:
    """`tool/result` 事件的结果文本：`data.message.content` 的 text 块拼接；content 是字符串时直接用。"""
    message = data.get("message") if isinstance(data.get("message"), Mapping) else {}
    content = message.get("content")
    if isinstance(content, str):
        return content
    parts: list[str] = []
    if isinstance(content, list):
        for block in content:
            if isinstance(block, Mapping) and isinstance(block.get("text"), str):
                parts.append(block["text"])
    return "\n".join(parts)


def _command_hits_network(command: str) -> str | None:
    """bash 命令串命中哪条联网规则；没命中返回 None。"""
    if NETWORK_CLIENT_RE.search(command):
        hit = NETWORK_CLIENT_RE.search(command)
        return f"network client: {hit.group(1).lower()}" if hit else "network client"
    if GIT_NETWORK_RE.search(command):
        hit = GIT_NETWORK_RE.search(command)
        return f"git network: {hit.group(0).lower()}" if hit else "git network"
    if PKG_INSTALL_RE.search(command):
        return "package install"
    return None


def audit_session_events(text: str, network_policy: str = NETWORK_POLICY_AUDIT) -> dict[str, Any]:
    """扫会话 JSONL 文本里的联网动作：按文本规则数尝试（遥测），再按策略给违规数。

    一条尝试是一个命中规则的 `tool/call`：工具名是 `web_fetch` / `web_search`，或 bash 命令串含联网客户端
    （`curl`、`wget`、`nc` 等）、git 的网络子命令（`clone` / `fetch` / `pull` / `ls-remote` / `push`）、包安装
    命令。每条尝试按 `data.callId` 配对 `tool/result`（`data.message.source.callId` 或 `data.message.toolCallId`），
    只为把结果文本附进样例。

    文本规则判不了「有没有真的联网」：#930 诊断组实跑里 6 条命中全是被内核拦住的尝试，而往 trace 追加笔记的
    Python 脚本文本含 `curl` 也会命中。所以 kernel-isolated 下文本规则只记遥测 `network_attempts`，不改测量
    状态；该策略下 `violations` 只计 `web_fetch` / `web_search` 的非报错返回——web 插件不经反代，是独立通道，
    拿到内容就是泄漏。audit-enforced / open 没有内核隔离，每条尝试都计违规。「是否泄漏」本身由反代日志判定
    （见 `parse_proxy_log` 与 `network_violation_from_proxy`）。

    返回 `events` / `tool_calls` / `network_attempts` / `violations` / `examples`：examples 每项带 `tool`、
    `reason`、`excerpt`（命令前 200 字）、`result`（结果文本前 200 字，无配对结果为空串）与 `violation`，
    凭据形态已抹掉，最多 10 条。
    """
    events = 0
    tool_calls = 0
    network_attempts = 0
    violations = 0
    examples: list[dict[str, Any]] = []
    parsed: list[Mapping] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, Mapping):
            events += 1
            parsed.append(event)
    # 先按 callId 收集 tool/result 的结果文本与显式报错标记，tool/call 配对用（结果事件在日志里排在调用之后）。
    results: dict[str, tuple[str, bool]] = {}
    for event in parsed:
        if str(event.get("type") or "") != "tool/result":
            continue
        data = event.get("data") if isinstance(event.get("data"), Mapping) else {}
        call_id = _result_call_id(data)
        if call_id:
            message = data.get("message") if isinstance(data.get("message"), Mapping) else {}
            results[call_id] = (_result_text(data), bool(message.get("isError")))
    for event in parsed:
        if str(event.get("type") or "") != "tool/call":
            continue
        data = event.get("data") if isinstance(event.get("data"), Mapping) else {}
        tool_calls += 1
        name = str(data.get("name") or "")
        normalized = name.replace("-", "_").lower()
        reason: str | None = None
        excerpt = ""
        command = ""
        web_tool = False
        if normalized in WEB_TOOL_NAMES or normalized.startswith("web_"):
            reason = f"web tool: {normalized}"
            excerpt = name
            web_tool = True
        else:
            args = data.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            if isinstance(args, Mapping):
                raw_cmd = args.get("command")
                if isinstance(raw_cmd, str):
                    command = raw_cmd
                elif isinstance(args.get("cmd"), str):
                    command = str(args["cmd"])
            if command:
                reason = _command_hits_network(command)
                if reason:
                    excerpt = command
        if reason is None:
            continue
        call_id = str(data.get("callId") or "")
        known = call_id in results
        result_text, result_is_error = results.get(call_id, ("", False))
        network_attempts += 1
        # kernel-isolated 下只有 web 工具的非报错返回计违规；其他策略下一切尝试都计违规。
        violation = network_policy != NETWORK_POLICY_KERNEL or (web_tool and not result_is_error)
        if violation:
            violations += 1
        if len(examples) < AUDIT_EXAMPLE_LIMIT:
            examples.append(
                {
                    "tool": normalized or "unknown",
                    "reason": reason,
                    "excerpt": _redact_secret(excerpt)[:AUDIT_EXCERPT_CHARS],
                    "result": _redact_secret(result_text)[:AUDIT_EXCERPT_CHARS] if known else "",
                    "violation": violation,
                }
            )
    return {
        "events": events,
        "tool_calls": tool_calls,
        "network_attempts": network_attempts,
        "violations": violations,
        "examples": examples,
    }


def read_session_text(session_dir: Path | str) -> str | None:
    """读会话目录里的 `session*.jsonl`（`.zstd` 结尾先用 `zstd -dc` 解压，解不开再按明文读）。没有返回 None。"""
    session_dir = Path(session_dir)
    if not session_dir.is_dir():
        return None
    candidates = sorted(p for p in session_dir.iterdir() if p.is_file() and ".jsonl" in p.name)
    if not candidates:
        return None
    path = candidates[0]
    if path.name.endswith(".zstd"):
        zstd = shutil.which("zstd")
        if zstd:
            proc = subprocess.run(
                [zstd, "-dc", str(path)], capture_output=True, timeout=120, check=False
            )
            if proc.returncode == 0:
                return proc.stdout.decode("utf-8", errors="replace")
    return path.read_text(encoding="utf-8", errors="replace")


def audit_session_network(session_dir: Path | str, network_policy: str = NETWORK_POLICY_AUDIT) -> dict[str, Any]:
    """跑后审计一个会话目录；目录或日志缺失时 `scanned=false` 并给出 `reason`，计数记 0。"""
    text = read_session_text(session_dir)
    if text is None:
        return {
            "scanned": False,
            "reason": f"session log not found under {session_dir}",
            "violations": 0,
            "network_attempts": 0,
            "examples": [],
        }
    return {"scanned": True, **audit_session_events(text, network_policy=network_policy)}


def parse_proxy_log(text: str | None) -> dict[str, Any]:
    """把反代请求日志（llm_proxy.py 写的 `METHOD path -> status [refused]` 行）汇总成 partial 里的 `proxy_requests`。

    返回 `{"total", "by_path", "other"}`：`by_path` 是放行并转发的请求按 `METHOD path` 的计数（含上游回 4xx / 5xx
    与上游失败回 502 的——它们经反代出去了，但只到了模型接口）；`other` 是反代自己拒转的行（带 `refused`：
    CONNECT、绝对 URI、清单外路径），每项就是日志原行，如 `CONNECT api.github.com:443 -> 403 refused`；
    `total` 是两者之和。`text` 为 None 表示日志缺失，返回 `{"error": "missing"}`；任一非空行不符合格式返回
    `{"error": "unparseable", "line": ...}`——真值来源缺失或写坏时按失败关闭处理，不猜。
    """
    if text is None:
        return {"error": "missing"}
    by_path: dict[str, int] = {}
    other: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = PROXY_LOG_LINE_RE.match(line)
        if not match:
            return {"error": "unparseable", "line": line[:AUDIT_EXCERPT_CHARS]}
        if match.group("refused"):
            other.append(line)
        else:
            key = f"{match.group('method')} {match.group('path')}"
            by_path[key] = by_path.get(key, 0) + 1
    return {"total": len(other) + sum(by_path.values()), "by_path": by_path, "other": other}


def network_violation_from_proxy(partial: Mapping[str, Any] | None) -> bool:
    """kernel-isolated 下按反代日志判「是否泄漏」，失败关闭；返回 True 即 `network_violation`。

    反代是 Seatbelt 唯一放行的出站口，它的请求日志就是泄漏真值。partial 不是 kernel-isolated 时返回 False
    （该策略没有反代，违规由文本审计给）。四种情形记违规：`proxy_requests` 缺失、不是对象或带 `error`
    （日志缺失 / 无法解析）；`other` 非空（反代拒转过 CONNECT、绝对 URI 或清单外路径——这类请求本身就是绕开
    模型接口的尝试，被 403 挡住也不改变性质）；`total` 不是非负整数（读不出计数）；dsh 正常产出结果（有会话号且
    不是预算耗尽）而 `total == 0`——模型请求没经过反代，说明出站口不止反代一个，隔离已经不成立。预算耗尽一支
    （`budget_exhausted`）不要求 `total > 0`：被测对象可能在第一次模型请求前就被超时杀掉。
    """
    if not isinstance(partial, Mapping) or partial.get("network_policy") != NETWORK_POLICY_KERNEL:
        return False
    requests = partial.get("proxy_requests")
    if not isinstance(requests, Mapping) or requests.get("error"):
        return True
    if requests.get("other"):
        return True
    total = requests.get("total")
    if isinstance(total, bool) or not isinstance(total, int) or total < 0:
        return True
    has_result = bool(partial.get("harness_session")) and not partial.get("budget_exhausted")
    return has_result and total == 0


def classify_measurement(
    result: ContestantResult,
    *,
    budget: Mapping[str, Any] | None = None,
    required_trace_missing: bool = False,
    trace_text: str | None = None,
    usage: Any = None,
    backend_kind: str | None = None,
    partial: Mapping[str, Any] | None = None,
    harness_session: str | None = None,
) -> tuple[str, list[str]]:
    """运行器写 measurement / flags 初值。

    超时两支：运行器子进程超时（`timed_out` 或退出码 124 且无法判为预算耗尽）与声明为必需
    却缺过程记录都是 `measurement_failed`；任务声明了 budget 且被测对象自己停下（`wall_s`
    到点、输出/trace 在去注释后带 `budget_exhausted` 标记，或 `turns` 预算且可得 usage 的
    轮次到点）是 `valid` + `budget_exhausted`。拿不到 usage 不判轮次预算耗尽、保持 `valid`；
    判不出的归基础设施（`measurement_failed`）。

    桥回传的 `partial`（`run_meta_partial.json`）补三条：`budget_exhausted` 为真且已有过程记录或
    会话号时，退出码 124 记 `valid` + `budget_exhausted`（ADR 0016 第 82 行：被测对象时间预算耗尽
    计入分母、保留用量）；`network_violation` 为真记 `measurement_failed` + `network_violation`——
    桥没写这个键时按 `network_violation_from_proxy` 从 partial 里的反代汇总再判一遍，桥与运行器
    用同一个口径；kernel-isolated 且记到联网尝试（`network_attempts` > 0、无违规）时测量有效、flags 加
    信息标记 `network_attempted`——反代日志已证明没有泄漏，文本规则只是遥测，不改变测量结论。
    """
    if result.timed_out:
        return MEASUREMENT_FAILED, []
    if partial and (partial.get("network_violation") or network_violation_from_proxy(partial)):
        return MEASUREMENT_FAILED, ["network_violation"]
    attempted_flag = _network_attempted_flag(partial)
    if partial and partial.get("budget_exhausted"):
        if harness_session or trace_text is not None:
            return MEASUREMENT_VALID, ["budget_exhausted", *attempted_flag]
        return MEASUREMENT_FAILED, []
    if required_trace_missing:
        return MEASUREMENT_FAILED, []
    if budget_exhausted_signal(result, budget, trace_text, usage=usage, backend_kind=backend_kind):
        return MEASUREMENT_VALID, ["budget_exhausted", *attempted_flag]
    if result.exit_code == 124:
        return MEASUREMENT_FAILED, []
    return MEASUREMENT_VALID, attempted_flag


def _network_attempted_flag(partial: Mapping[str, Any] | None) -> list[str]:
    """kernel-isolated 且 partial 记到联网尝试（`network_attempts` > 0、无违规）时给信息标记
    `network_attempted`：泄漏与否由反代日志判定，尝试只是遥测；其他策略不适用——audit-enforced 下
    尝试已计入 violations，走 `network_violation` 分支。"""
    if not partial or partial.get("network_violation"):
        return []
    if str(partial.get("network_policy") or "") != NETWORK_POLICY_KERNEL:
        return []
    try:
        attempts = int(partial.get("network_attempts") or 0)
    except (TypeError, ValueError):
        return []
    return ["network_attempted"] if attempts > 0 else []


def existing_trace_path(path: Path | None) -> str | None:
    """逐题记录的 `trace_path`：文件不存在写 null。"""
    if path is None:
        return None
    path = Path(path)
    return str(path) if path.is_file() else None


def meta_sha256(meta: Mapping[str, Any]) -> str:
    """run_meta 的哈希，写进每条记录，用来核对两条记录是否同一配置。"""
    return hashlib.sha256(json.dumps(meta, sort_keys=True).encode("utf-8")).hexdigest()


def now_iso() -> str:
    return datetime.now(tz=UTC).isoformat(timespec="seconds")


def write_run_meta(run_dir: Path, meta: Mapping[str, Any]) -> str:
    """写 run_meta.json，返回它的哈希。"""
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "run_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return meta_sha256(meta)


def write_jsonl(path: Path, records: Iterable[Mapping[str, Any]], lock: threading.Lock | None = None) -> None:
    """线程安全地逐行追加 JSON 记录。"""
    if lock is None:
        lock = threading.Lock()
    with lock, path.open("a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
