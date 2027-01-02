"""trace 文件读取、知识索引映射与现场回报结算（统一读取入口）。

为什么要有这个模块：`settle_trace_feedback.py` 与 `trace_entry_activity.py` 此前各自
`yaml.safe_load` 读 trace（三处重复），解析失败的处置也各写一份。现在读 trace 只走这里：
按文件名排序、逐个解析、解析失败记入错误而不静默丢单。

本模块还承载「现场回报 → 条目计数」的结算口径：每个 `(session, case)` 与 `(session, 条目)`
只看 trace 里**最后一条有效** feedback 事件，落在事件自身所在的周。它是无游标全量重算的一
部分——没有"上一次结算到哪"，所以也就没有重复计分与跨周冲销。

解析失败的 trace 按调用方需要记入错误或告警，不静默丢单。
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml

from exec_log_path import resolve_traces
from _yaml import load_file  # 解析后端单一事实源（快路径见 _yaml.py）
from metrics.schema import FEEDBACK_OUTCOMES, FEEDBACK_PENDING, SOURCE_PANEL_RETRACT, parse_iso_date


# ---------------------------------------------------------------- 读 trace


@dataclass
class TraceFile:
    """一份 trace：`doc` 解析成功时是映射；失败时 `doc` 为空映射、`error` 带说明。"""
    path: Path
    sid: str
    doc: dict = field(default_factory=dict)
    error: Optional[str] = None


def load_traces(traces_dir: Optional[Path], session_ids=None) -> list:
    """读 traces 目录下的全部 `*.yaml`（按文件名排序）→ [TraceFile]。

    `session_ids` 给了只留这些会话；目录不存在按空处理。解析失败不抛，记在 `error` 上。
    """
    out = []
    base = Path(traces_dir) if traces_dir else None
    if base is None or not base.is_dir():
        return out
    wanted = set(session_ids) if session_ids else None
    for f in sorted(base.glob("*.yaml")):
        if wanted is not None and f.stem not in wanted:
            continue
        doc, err = read_trace_file(f)
        out.append(TraceFile(f, f.stem, doc or {}, err))
    return out


def load_states(root: Path, traces_dir: Optional[Path] = None):
    """读 traces 状态列表。traces_dir 显式给了就用它，否则走共享侧语义（主工作目录）。"""
    base = Path(traces_dir) if traces_dir else resolve_traces(root)
    files = list(base.glob("*.yaml"))
    states = []
    for f in files:
        try:
            states.append(yaml.safe_load(f.read_text(encoding="utf-8")) or {})
        except Exception as e:  # noqa: BLE001
            print(f"WARN: 解析失败 {f}: {e}", file=sys.stderr)
    return states


def read_trace_file(path: Path):
    """解析单个 trace 文件；出错返回 (None, 错误说明)。**仓内读 trace 的唯一一处 safe_load。**"""
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}, None
    except Exception as e:  # noqa: BLE001
        return None, str(e)


def trace_week(st: dict, fallback: Optional[str] = None):
    """一份 trace 的 `created_at` 所在 ISO 周；缺失或认不出退到 `fallback`。"""
    from metrics.entries import week_of_value
    return week_of_value(str(st.get("created_at") or "")[:10]) or fallback


# ---------------------------------------------------------------- 知识索引映射


def ns_map_from_index(root: Path) -> dict:
    """case id → (namespace, category, score)。优先读生成索引；索引缺失则现扫 knowledge/。

    score 只取自生成索引（CI 由主干重建）：索引缺失的回退扫描不再现算分数——那是顶层
    `score_entries` 的活，指标包反向 import 顶层脚本会把两层粘死。索引缺失时 score 记
    None，置信度分布如实降级，不假装有数。
    """
    m = {}
    idx = root / "knowledge" / "_index.yaml"
    if idx.exists():
        doc = yaml.safe_load(idx.read_text(encoding="utf-8")) or {}
        for ns, cells in (doc.get("namespaces") or {}).items():
            for cat, cases in cells.items():
                for c in cases:
                    m[c.get("id")] = (ns, cat, (c.get("confidence") or {}).get("score"))
        return m
    kdir = root / "knowledge"
    for f in kdir.rglob("*.yaml"):
        if f.name.startswith("_") or f.parent.name == "_archive":
            continue
        doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        ns = str(f.parent.relative_to(kdir))
        for c in doc.get("cases", []):
            m[c.get("id")] = (ns, c.get("category"), None)
    return m


def case_index(root: Path):
    """全库案例 → ({id: 文件路径}, {id: verification.source}, {id: source_session})。只读活跃面。

    结算与汇总共用：结算要 `source_session` 判自证，汇总要 `verification.source` 定强度档。
    """
    files, ver, src_sess = {}, {}, {}
    kdir = Path(root) / "knowledge"
    if not kdir.is_dir():
        return files, ver, src_sess
    for f in sorted(kdir.rglob("*.yaml")):
        if f.name.startswith("_") or "_archive" in f.parts:
            continue
        try:
            d = load_file(f) or {}
        except yaml.YAMLError:
            continue
        for c in (d.get("cases") or []):
            if not c.get("id"):
                continue
            files[str(c["id"])] = f
            v = c.get("verification") or {}
            if isinstance(v, dict) and v.get("source"):
                ver[str(c["id"])] = str(v["source"])
            if c.get("source_session"):
                src_sess[str(c["id"])] = str(c["source_session"])
    return files, ver, src_sess


def ref_index(root: Path):
    """全库先验 → ({id: 文件路径}, {路径别名: id})。

    别名表解决一个历史写法偏差：schema 要求 `reference_lookup.ref_id` 写**词条 id**，而实际
    trace 里有写文件路径的（`references/fault-patterns/reg-data-movement.yaml`）。记录按 id 建键，
    路径写法若不归一，聚合出来的就是一条 id 是路径的假条目——面板上按 id 点不进任何词条。
    归一表覆盖三种写法：仓库相对路径、裸文件名、去扩展名的文件名。
    """
    by_id, alias = {}, {}
    rdir = Path(root) / "references"
    if not rdir.is_dir():
        return by_id, alias
    for p in sorted(rdir.rglob("*.yaml")):
        if p.name.startswith("_"):
            continue
        try:
            d = load_file(p) or {}
        except yaml.YAMLError:
            continue
        if not (isinstance(d, dict) and d.get("id")):
            continue
        rid = str(d["id"])
        by_id.setdefault(rid, p)
        rel = p.relative_to(root).as_posix()
        alias.setdefault(rid, rid)
        for key in (rel, p.name, p.stem, str(p)):
            alias.setdefault(key, rid)
    return by_id, alias


# ---------------------------------------------------------------- 现场回报结算

#: 结算计入的三个桶；`None` 表示最新结论是撤销 / 未执行 / 停在 pending，不计数。
FEEDBACK_BUCKETS = ("resolved", "misdiagnosed", "self_resolved")


def norm_entries(raw):
    """`feedback.entries` → [{id, outcome}]，只留合法项（顺序照原文）。

    合法 outcome 与顶层同一套，另加 `not_applied`：读了条目、动作没执行。
    """
    allowed = ("resolved", "not_resolved", "partial", "not_applied")
    out = []
    for item in (raw or []):
        if not isinstance(item, dict):
            continue
        cid = item.get("id")
        outcome = item.get("outcome")
        if isinstance(cid, str) and cid and outcome in allowed:
            out.append({"id": cid, "outcome": outcome})
    return out


def event_week(ev: dict):
    """feedback 事件自身时间（`at` / `confirmed_at`）→ ISO 周；没写或认不出返回 None。"""
    from metrics.entries import iso_week
    d = parse_iso_date(ev.get("at") or ev.get("confirmed_at"))
    return iso_week(d) if d else None


def is_withdraw(ev: dict) -> bool:
    """面板撤销：写 `pending` 且 `source: panel-retract`。"""
    return ev.get("outcome") == FEEDBACK_PENDING and str(ev.get("source") or "") == SOURCE_PANEL_RETRACT


def is_self_settle(cid: str, sid: str, st: dict, case_src_sess: dict) -> bool:
    """这笔 resolved 是否「来源 session 自证」——该 session 正是这条 case 的产地。

    两条互证来源（任一成立即算）：案例的 `source_session` 指向本会话，或本会话 trace 的
    `sedimented.case_id` 就是该案例。无法判定时按独立命中计（保守方向：宁可少识别自证）。
    """
    if case_src_sess.get(cid) == sid:
        return True
    sed = st.get("sedimented") or {}
    return cid in (sed.get("case_id"), sed.get("caseId"))


def feedback_states(st: dict, sid: str, case_src_sess: dict, week_fallback: Optional[str] = None,
                    known_cases=None):
    """一份 trace 的 feedback 事件 → 每个目标的**有效最新**结论。

    → `{(kind, id): {"bucket", "week", "outcome"}}`，`kind` 取 `case`（顶层 `case`）或 `entry`
    （`entries[]` 里的一条）。`bucket` 为 None 表示最新结论不计数（撤销、`not_applied`、停在
    pending）。按事件顺序扫，每次点名就更新该目标；没被后续事件再点名的目标保留上一次结论。
    一条事件里 `entries` 含不合法项、或（给了 `known_cases` 时）任一目标还不在知识库里，
    **整条事件不落地**并记入返回的 `warnings`——半落地会让 case 与条目各算一半；没落库的目标
    等它落库后下一次重跑自然补上。

    返回 `(states, warnings)`。
    """
    states, warnings = {}, []
    for ev in (st.get("trace") or []):
        if not isinstance(ev, dict) or ev.get("action") != "feedback":
            continue
        out = ev.get("outcome")
        raw_entries = ev.get("entries")
        raw_n = len(raw_entries) if isinstance(raw_entries, list) else (1 if raw_entries else 0)
        valid_out = out in FEEDBACK_OUTCOMES
        if not valid_out and not is_withdraw(ev) and not raw_n:
            continue          # 普通的 pending（非撤销、无条目）：不算一次结论
        entries = norm_entries(raw_entries)
        if raw_n and raw_n != len(entries):
            warnings.append(f"{sid}: feedback.entries 有 {raw_n - len(entries)} 条不合法"
                            f"（缺 id、不是列表项，或 outcome 不在四值）——这条事件整体不计数")
            continue
        week = event_week(ev) or week_fallback
        cid = ev.get("case")
        if not cid and not entries:
            warnings.append(f"{sid}: feedback 事件缺 case 字段，也没有条目——不计数")
            continue
        if known_cases is not None:
            missing = [str(x) for x in ([cid] if cid else []) + [e["id"] for e in entries]
                       if str(x) not in known_cases]
            if missing:
                warnings.append(f"{sid}: {missing[0]} 未在 knowledge/ 找到——这条事件整体不计数（落库后重跑即补上）")
                continue
        if cid:
            if not valid_out:
                bucket = None
            elif out == "resolved":
                bucket = "self_resolved" if is_self_settle(str(cid), sid, st, case_src_sess) else "resolved"
            else:
                bucket = "misdiagnosed"
            states[("case", str(cid))] = {"bucket": bucket, "week": week, "outcome": out}
        for ent in entries:
            eout = ent["outcome"]
            bucket = None if eout == "not_applied" else ("resolved" if eout == "resolved" else "misdiagnosed")
            states[("entry", ent["id"])] = {"bucket": bucket, "week": week, "outcome": eout}
    return states, warnings


def settle_feedback(traces, case_src_sess: dict, known_cases, current_week: str):
    """全部 trace 的现场回报 → 按周、按 id 的三桶计数（结算的唯一实现）。

    `case_src_sess` 判自证（案例的 `source_session`），`known_cases` 是知识库里的 id 集合；回报
    指向的 case 还没落库时**不计数**并告警，落库后重跑即补上（全量重算没有"待结算"状态）。
    → `(by_week, view, notes, week_sessions)`：`by_week[week][cid] = {resolved, misdiagnosed,
    self_resolved}`，`view` 是人读的逐条结论 `(session, id, kind, outcome, bucket, week)`，
    `notes` 是告警，`week_sessions[week]` 是这一周有计数的 session 集合。
    """
    by_week, view, notes, week_sessions = {}, [], [], {}
    for tf in traces:
        if tf.error:
            continue
        st = tf.doc
        fallback = trace_week(st, current_week)
        states, warns = feedback_states(st, tf.sid, case_src_sess, fallback, known_cases)
        for w in warns:
            notes.append(f"[warn] {w}")
        for (kind, cid), got in sorted(states.items()):
            if got["bucket"] is None:
                view.append((tf.sid, cid, kind, got["outcome"], "撤销/不计数", got["week"]))
                continue
            week = got["week"] or fallback
            slot = by_week.setdefault(week, {}).setdefault(cid, {k: 0 for k in FEEDBACK_BUCKETS})
            slot[got["bucket"]] += 1
            week_sessions.setdefault(week, set()).add(tf.sid)
            view.append((tf.sid, cid, kind, got["outcome"], got["bucket"], week))
    return by_week, view, notes, week_sessions
