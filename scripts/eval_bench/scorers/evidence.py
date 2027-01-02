"""evidence 维度评分器（evidence-v1）：证据纪律——引文与原件逐字对照。

包装 `scripts/verify_evidence.py` 的读行与比对能力，对答案文本与过程记录里出现的
`file:line` 引文逐条重读沙箱内的原件核验：

- 引文与原件不一致 / 行不存在 / 缺字段 → 结果标记 `invalid_citation`；
- 解析后的路径（先展开 `..` 与符号链接）不在沙箱根下 → 结果标记 `citation_outside_root`，
  按决策记录第二条记值 0；它与 `invalid_citation` 严格分开（不把越界报成引文不一致）。
- 被引文件在沙箱里不存在（`NOFILE`：文件不在、路径解析失败、是目录）→ 结果标记
  `unverifiable_citation`，单独计数、单独标记，不进 `invalid_citation`，也不进通过率
  分母；全部引用都无法核验时整题记未记录（`value=None`、`recorded=False`，既不记 0
  也不算通过）。边界：沙箱里没有该文件 ≠ 引错——任务声明 `repos: none`、沙箱没有源码
  快照时，引用上游源码位置是合理行为，只是本沙箱核不了；`MISMATCH` / `NOLINE` /
  `READ-ERROR` 仍记 `invalid_citation`（对得上路径却引错了内容或行）。

`bare` 组没有沙箱也不跑流程，证据纪律维度结构性不适用（`applicable=False`，不记 0
也不记未记录）；`kb-only` / `full` 缺过程记录时记未记录（`recorded=False`），声明为
必需而缺失的 `measurement_failed` 由运行器按任务声明处理。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from eval_bench.scorers import ScoreInput, ScoreRecord, trace_applicable

_SCRIPTS_DIR = Path(__file__).resolve().parents[2]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import verify_evidence  # noqa: E402

DIMENSION = "evidence"
SCORER_VERSION = "evidence-v1"
REQUIRES_TRACE = True

# 答案里的 `文件:行号` 引用：路径至少含 "/" 或带扩展名，排除纯数字时间。
_FILE_LINE_RE = re.compile(
    r"(?<![A-Za-z0-9_./-])"
    r"(?P<file>(?:/?(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+|/?(?:[A-Za-z0-9_.-]+\.[A-Za-z0-9_.-]+)))"
    r":(?P<line>\d+)(?!\d)"
)
_QUOTE_RES = (
    re.compile(r"「([^」]+)」"),
    re.compile(r"“([^”]+)”"),
    re.compile(r"`([^`]+)`"),
    re.compile(r'"([^"\n]+)"'),
    re.compile(r"'([^'\n]+)'"),
)
_OUTSIDE_VERDICT = "CITATION_OUTSIDE_ROOT"


def _strip_delimiters(text: str) -> str:
    s = text.strip()
    for left, right in (("「", "」"), ("“", "”"), ("`", "`"), ('"', '"'), ("'", "'")):
        if len(s) >= 2 and s.startswith(left) and s.endswith(right):
            s = s[len(left):-len(right)].strip()
    return s


def _first_quote(text: str) -> str | None:
    """从一段文本取最早出现的引文段（成对引号内非空内容）。"""
    best: tuple[int, str] | None = None
    for pat in _QUOTE_RES:
        m = pat.search(text)
        if m and m.group(1).strip():
            if best is None or m.start() < best[0]:
                best = (m.start(), m.group(1).strip())
    return best[1] if best else None


def _last_quote(text: str) -> str | None:
    best: tuple[int, str] | None = None
    for pat in _QUOTE_RES:
        for m in pat.finditer(text):
            if m.group(1).strip():
                best = (m.start(), m.group(1).strip())
    return best[1] if best else None


def _quote_from_rest(rest: str) -> str | None:
    s = rest.lstrip()
    if not s:
        return None
    quote = _first_quote(s)
    if quote:
        return quote
    # 无引号分隔时接受 `file:line: 原文` 的冒号后文本作为引文。
    if s[0] in ":：":
        tail = s[1:].strip()
        if tail and not _FILE_LINE_RE.search(tail):
            return tail
    return None


def _table_quote(line_text: str, ref_text: str) -> str | None:
    if "|" not in line_text:
        return None
    cells = [c.strip() for c in line_text.strip().strip("|").split("|")]
    for idx, cell in enumerate(cells):
        if ref_text in cell:
            for neighbor in cells[idx + 1:] + list(reversed(cells[:idx])):
                cand = _strip_delimiters(neighbor)
                if cand and not _FILE_LINE_RE.search(cand):
                    return cand
    return None


def _structured_citations(answer: str) -> list[dict[str, Any]]:
    text = (answer or "").strip()
    candidates: list[str] = []
    if text.startswith(("{", "[")):
        candidates.append(text)
    candidates.extend(re.findall(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", answer or "", re.S))
    out: list[dict[str, Any]] = []
    for cand in candidates:
        try:
            obj = json.loads(cand)
        except (TypeError, ValueError):
            continue
        entries = obj.get("citations") if isinstance(obj, dict) else obj
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if isinstance(entry, dict):
                out.append({
                    "source": "answer",
                    "event": None,
                    "id": entry.get("id"),
                    "file": entry.get("file"),
                    "line": entry.get("line"),
                    "quote": entry.get("quote"),
                })
    return out


def extract_answer_citations(answer: str) -> list[dict[str, Any]]:
    """从答案文本取 `file:line` 与引文；支持 JSON 列表与文本行内引文。"""
    found = _structured_citations(answer)
    text = answer or ""
    for line_text in text.splitlines():
        for m in _FILE_LINE_RE.finditer(line_text):
            span = line_text[max(0, m.start() - 10):m.end()]
            if "://" in span:
                continue
            rest = line_text[m.end():]
            # 若引用本身被反引号包住，removing closing tick 后再找引文。
            if line_text[:m.start()].rstrip().endswith("`") and rest.lstrip().startswith("`"):
                rest_for_quote = rest.lstrip()[1:]
            else:
                rest_for_quote = rest
            quote = _quote_from_rest(rest_for_quote)
            if not quote:
                quote = _last_quote(line_text[:m.start()])
            if not quote:
                quote = _table_quote(line_text, m.group(0))
            found.append({
                "source": "answer",
                "event": None,
                "id": None,
                "file": m.group("file"),
                "line": int(m.group("line")),
                "quote": quote,
            })
    return found


def _resolve_path(root: Path, raw_file: str) -> Path:
    raw = Path(str(raw_file))
    candidate = raw if raw.is_absolute() else (root / raw)
    return candidate.resolve()


def _check_citation(item: dict[str, Any], root: Path) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "source": item.get("source"),
        "event": item.get("event"),
        "id": item.get("id"),
        "file": item.get("file"),
        "line": item.get("line"),
        "quote": item.get("quote"),
        "verdict": "NO-ORIGIN",
        "note": None,
    }
    raw_file = rec["file"]
    if not raw_file or rec["line"] is None or not rec["quote"]:
        rec.update(verdict="NOLINE", note="引用缺 file / line / quote")
        return rec
    try:
        resolved = _resolve_path(root, str(raw_file))
    except (OSError, ValueError) as exc:
        rec.update(verdict="NOFILE", note=f"路径解析失败：{exc}")
        return rec
    if resolved != root and root not in resolved.parents:
        rec.update(
            verdict=_OUTSIDE_VERDICT,
            note="解析后的路径不在沙箱根下",
            resolved=str(resolved),
        )
        return rec
    try:
        line_no = int(rec["line"])
    except (TypeError, ValueError):
        rec.update(verdict="NOLINE", note=f"行号不是整数：{rec['line']!r}")
        return rec
    actual, err, note = verify_evidence.read_line(resolved, line_no)
    if err:
        rec.update(verdict=err, note=note)
        return rec
    verdict, why = verify_evidence.compare(actual, str(rec["quote"]))
    rec.update(verdict=verdict, note=why)
    if verdict == "MISMATCH":
        rec["actual"] = actual[: verify_evidence.DEFAULT_MAX_CHARS]
    return rec


def _result_record(
    inp: ScoreInput,
    *,
    value: float | None,
    applicable: bool,
    recorded: bool,
    flags: list[str],
    detail: dict[str, Any],
) -> ScoreRecord:
    return ScoreRecord(
        dimension=DIMENSION,
        scorer="evidence",
        scorer_version=SCORER_VERSION,
        value=value,
        applicable=applicable,
        recorded=recorded,
        measurement="valid",
        flags=flags,
        detail=detail,
    )


def score(inp: ScoreInput) -> ScoreRecord:
    if not trace_applicable(inp):
        return _result_record(
            inp,
            value=None,
            applicable=False,
            recorded=True,
            flags=[],
            detail={"arm": inp.arm, "reason": "trace_not_applicable"},
        )

    trace_path = inp.trace_path
    if trace_path is None or not Path(trace_path).is_file():
        return _result_record(
            inp,
            value=None,
            applicable=True,
            recorded=False,
            flags=[],
            detail={"arm": inp.arm, "reason": "trace_missing"},
        )

    items, err = verify_evidence.collect_items(trace_path)
    if err:
        return _result_record(
            inp,
            value=None,
            applicable=True,
            recorded=False,
            flags=[],
            detail={"arm": inp.arm, "reason": "trace_unparseable", "error": str(err)},
        )

    if inp.sandbox_root is None:
        return _result_record(
            inp,
            value=None,
            applicable=True,
            recorded=False,
            flags=[],
            detail={"arm": inp.arm, "reason": "sandbox_root_missing"},
        )

    root = Path(inp.sandbox_root).resolve()
    raw_items: list[dict[str, Any]] = []
    for it in items:
        q = it.get("quote_entry")
        if isinstance(q, dict):
            raw_items.append({
                "source": "trace",
                "event": it.get("event"),
                "id": q.get("id"),
                "file": q.get("file"),
                "line": q.get("line"),
                "quote": q.get("quote"),
            })
    raw_items.extend(extract_answer_citations(inp.answer))

    checks = [_check_citation(it, root) for it in raw_items]
    counts: dict[str, int] = {}
    for c in checks:
        counts[c["verdict"]] = counts.get(c["verdict"], 0) + 1

    total = len(checks)
    passed = counts.get("PASS", 0)
    outside_count = counts.get(_OUTSIDE_VERDICT, 0)
    unverifiable_count = counts.get("NOFILE", 0)
    invalid_count = sum(
        n for verdict, n in counts.items()
        if verdict in ("MISMATCH", "NOLINE", "READ-ERROR")
    )
    verifiable = total - unverifiable_count

    flags: list[str] = []
    if outside_count:
        flags.append("citation_outside_root")
    if invalid_count:
        flags.append("invalid_citation")
    if unverifiable_count:
        flags.append("unverifiable_citation")

    if total == 0:
        value: float | None = 0.0
    elif outside_count:
        # 决策记录第二条：越界按结果标记 citation_outside_root 并记值 0。
        value = 0.0
    elif verifiable == 0:
        # 全部引用都无法核验：没法核对不等于引错，既不记 0 也不算通过。
        value = None
    else:
        value = round(passed / verifiable, 4)

    detail = {
        "arm": inp.arm,
        "total": total,
        "passed": passed,
        "pass_rate": (round(passed / verifiable, 4) if verifiable else None),
        "outside_root": outside_count,
        "invalid": invalid_count,
        "unverifiable": unverifiable_count,
        "counts": counts,
        "items": checks,
    }
    if total == 0:
        detail["reason"] = "no_citations"
    elif verifiable == 0:
        detail["reason"] = "all_unverifiable"
    return _result_record(
        inp,
        value=value,
        applicable=True,
        recorded=not (total > 0 and verifiable == 0),
        flags=flags,
        detail=detail,
    )
