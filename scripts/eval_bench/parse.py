"""文本解析基元：从模型或子进程的自由文本里抽出结构化 JSON。

抽取顺序由调用方决定（第一个围栏块、最后一个围栏块、最后一个括号配对的对象）。
枚举校验只做通用的「键在不在、值在不在允许集合里」，具体枚举留在各包。
"""

from __future__ import annotations

import json
import re
from typing import Any

_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", flags=re.DOTALL | re.IGNORECASE)


def _load(text: str) -> dict[str, Any] | None:
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def parse_whole(text: str) -> dict[str, Any] | None:
    """整段文本就是一个 JSON 对象时返回它。"""
    return _load(text.strip())


def first_fenced_json(text: str) -> dict[str, Any] | None:
    """第一个 ```json 围栏块（评委输出常用这种写法）。"""
    for block in _FENCE_RE.findall(text):
        obj = _load(block)
        if obj is not None:
            return obj
    return None


def last_fenced_json(text: str) -> dict[str, Any] | None:
    """最后一个能解析的 ```json 围栏块（被测对象可能在解释里夹多个块，答案在最后）。"""
    for block in reversed(_FENCE_RE.findall(text)):
        obj = _load(block)
        if obj is not None:
            return obj
    return None


def extract_last_json_object(text: str) -> dict[str, Any] | None:
    """没有围栏时，从末尾往前找最后一个括号配对、能解析成对象的片段。"""
    end = text.rfind("}")
    while end != -1:
        depth = 0
        in_str = False
        esc = False
        for idx in range(end, -1, -1):
            ch = text[idx]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "}":
                depth += 1
            elif ch == "{":
                depth -= 1
                if depth == 0:
                    candidate = text[idx : end + 1]
                    try:
                        parsed = json.loads(candidate)
                    except json.JSONDecodeError:
                        break
                    if isinstance(parsed, dict):
                        return parsed
                    break
        end = text.rfind("}", 0, end)
    return None


def parse_enum(obj: dict[str, Any], key: str, allowed: tuple[str, ...]) -> str:
    """取 `obj[key]` 并要求它在 `allowed` 里，否则抛 ValueError。"""
    value = obj.get(key)
    if value not in allowed:
        msg = f"Invalid {key}: {value!r} (expected one of {allowed})"
        raise ValueError(msg)
    return str(value)
