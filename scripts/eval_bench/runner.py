"""运行器基元：调一次被测对象（模型接口或子进程）、开运行目录、写运行记录。

不管题目是什么、怎么评分。四套评测包各自的 `run_*.py` 只负责选题、拼提示词和调用评分器。

记录约定：
- 每次运行一个目录，`results.jsonl` 逐题一行，`run_meta.json` 一份运行级配置，`usage.json` 逐题效率用量；
- `run_meta.runner_version` 取自 `eval_bench.__version__`，两次运行的 run_meta 相同才可比；
- 目录里已有结果时默认拒绝再跑（避免追加出重复行），显式 `append=True` 才续跑。
"""

from __future__ import annotations

import hashlib
import json
import os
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
) -> ContestantResult:
    """把题面（可带系统提示）发给被测模型，返回回复与 token 用量；接口失败记在 `error`。"""
    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})
    t0 = time.monotonic()
    try:
        body = call_chat_completions(
            api_base, api_key, {"model": model, "messages": messages, **sampling_params(temperature, seed)}, timeout_s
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
    """剥离前源检出的版本身份：HEAD 与知识库读侧摘要。"""
    from eval_bench import asof

    root = source_root(sleuth_root)
    return {"sleuth_commit": git_head(root), "kb_digest": asof.kb_digest(root)}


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


def classify_measurement(
    result: ContestantResult,
    *,
    budget: Mapping[str, Any] | None = None,
    required_trace_missing: bool = False,
    trace_text: str | None = None,
    usage: Any = None,
    backend_kind: str | None = None,
) -> tuple[str, list[str]]:
    """运行器写 measurement / flags 初值。

    超时两支：运行器子进程超时（`timed_out` 或退出码 124 且无法判为预算耗尽）与声明为必需
    却缺过程记录都是 `measurement_failed`；任务声明了 budget 且被测对象自己停下（`wall_s`
    到点、输出/trace 在去注释后带 `budget_exhausted` 标记，或 `turns` 预算且可得 usage 的
    轮次到点）是 `valid` + `budget_exhausted`。拿不到 usage 不判轮次预算耗尽、保持 `valid`；
    判不出的归基础设施（`measurement_failed`）。
    """
    if result.timed_out:
        return MEASUREMENT_FAILED, []
    if required_trace_missing:
        return MEASUREMENT_FAILED, []
    if budget_exhausted_signal(result, budget, trace_text, usage=usage, backend_kind=backend_kind):
        return MEASUREMENT_VALID, ["budget_exhausted"]
    if result.exit_code == 124:
        return MEASUREMENT_FAILED, []
    return MEASUREMENT_VALID, []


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
