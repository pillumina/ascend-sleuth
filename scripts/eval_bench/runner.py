"""运行器基元：调一次被测对象（模型接口或子进程）、开运行目录、写运行记录。

不管题目是什么、怎么评分。四套评测包各自的 `run_*.py` 只负责选题、拼提示词和调用评分器。

记录约定：
- 每次运行一个目录，`results.jsonl` 逐题一行，`run_meta.json` 一份运行级配置；
- `run_meta.runner_version` 取自 `eval_bench.__version__`，两次运行的 run_meta 相同才可比；
- 目录里已有结果时默认拒绝再跑（避免追加出重复行），显式 `append=True` 才续跑。
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eval_bench import __version__

RUNNER_VERSION = __version__
DEFAULT_TEMPERATURE = 0.0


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
        return ContestantResult(answer="", exit_code=1, elapsed_s=round(time.monotonic() - t0, 2), error=f"{type(exc).__name__}: {exc}")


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
        return ContestantResult(answer="", exit_code=124, elapsed_s=round(time.monotonic() - t0, 2), error="timeout")
    except OSError as exc:
        return ContestantResult(answer="", exit_code=1, elapsed_s=round(time.monotonic() - t0, 2), error=str(exc))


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
