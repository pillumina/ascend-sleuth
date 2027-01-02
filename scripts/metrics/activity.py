"""metrics/activity.py —— 一次诊断的事实、会话日志与成本窗口，以及**无游标的条目使用快照**。

为什么单独一个模块：`trace_entry_activity.py` 原本一千行，既算事实又写增量又管游标。现在它只剩
CLI 壳；这里放的是从它**原样搬出**的纯函数（轨迹事实、会话日志、每步成本、窗口成本、读入账、
本机明细）与一个新的总装 `compute_snapshot`。读 trace 不在这里——统一走 `metrics/trace.py`。

**快照怎么算**（与 `metrics/field.py` 同构的全量重算，见 `docs/adr/0013` 的 2027-01 修订）：

  对本地全部 trace 各算一遍：触达（被选中 / 被加载 / 被排除）与先验三态按 trace 的 `created_at`
  落周；现场回报按 `(session, case)` 与 `(session, 条目)` 取**最后一条有效** feedback 事件，落在
  事件自身所在的周；工具分布来自会话日志，按周汇总全部调用。再按 `(week, kind, id)` 聚成行，
  同一个 case 在同一周只有一行、六个计数都写全（含 0）。

没有"上一次算到哪"：同一份 trace 跑两次得到逐字节相同的文件；删掉任何本地临时状态再跑，计数
零翻倍；结论跨周改判或撤销时旧周归零、新周生效，不写 `-1` 冲销行。
"""
from __future__ import annotations

import json
import shutil
import sys
import subprocess
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

from _dsh_paths import find_session_log
from metrics import entries as ea
from metrics.trace import FEEDBACK_BUCKETS, case_index, load_traces, ref_index, settle_feedback, trace_week

# ---------------------------------------------------------------- 会话日志


def read_log_text(path: Path):
    """会话日志 → JSONL 文本。

    zstd 解压走 node（Python 标准库没有 zstd，而本仓 scripts/ 一贯零依赖）——**只借它解压**，
    解析仍在 Python 这一处，避免同一套口径两份实现。明文文件（测试夹具）直接读。
    """
    raw = path.read_bytes()
    if raw[:4] != b"\x28\xb5\x2f\xfd":
        return raw.decode("utf-8", "replace")
    node = shutil.which("node")
    if not node:
        return None
    helper = Path(__file__).resolve().parent.parent / "session_cost.mjs"
    r = subprocess.run([node, str(helper), "--decompress", str(path)],
                       capture_output=True, timeout=300)
    if r.returncode != 0:
        return None
    return r.stdout.decode("utf-8", "replace")


def _json_events(text: str):
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict):
            yield ev


def read_session_log(path: Path):
    """会话日志 → {tokens, tools, tool_calls}；解不开返回 (None, 原因)。

    tokens 四类按 `(turn, step)` 去重、定稿优先——与 `session_cost.mjs` 同一口径
    （同一 (turn, step) 会同时出现流式与定稿两份，重复计数会让账单虚高）。
    """
    text = read_log_text(path)
    if text is None:
        return None, "会话日志解不开（node 不可用或文件损坏）"
    attempts, calls, results = {}, {}, {}
    for ev in _json_events(text):
        t, d = ev.get("type"), ev.get("data") or {}
        if t == "assistant/message" and d.get("usage"):
            attempts[(d.get("turn"), d.get("step"))] = (d["usage"], "final", ev.get("time") or 0)
        elif t == "assistant/chunk" and (d.get("chunk") or {}).get("type") == "usage":
            key = (d.get("turn"), d.get("step"))
            if attempts.get(key, (None, None, None))[1] != "final":
                attempts[key] = (d["chunk"]["usage"], "stream", ev.get("time") or 0)
        elif t == "tool/call":
            calls[d.get("callId")] = {"name": d.get("name") or "?", "t": ev.get("time") or 0,
                                      "step": d.get("step"), "args": d.get("arguments") or ""}
        elif t == "tool/result":
            src = ((d.get("message") or {}).get("source") or {})
            cid = src.get("callId")
            if cid:
                content = (d.get("message") or {}).get("content") or []
                err = any(isinstance(c, dict) and c.get("isError") for c in content)
                results[cid] = {"t": ev.get("time") or 0, "error": err,
                                "code": ((d.get("error") or {}).get("name")
                                         or (d.get("error") or {}).get("code") or "")}

    tokens = {"uncached": 0, "cache_read": 0, "cache_write": 0, "out": 0}
    usage_points = []          # [{t, uncached, cache_read, cache_write, out}]，按时间可切窗口
    for usage, _kind, t_at in attempts.values():
        u = {"t": int(t_at or 0),
             "uncached": int(usage.get("inputTokens") or 0),
             "cache_read": int(usage.get("cacheReadTokens") or 0),
             "cache_write": int(usage.get("cacheWriteTokens") or 0),
             "out": int(usage.get("outputTokens") or 0)}
        usage_points.append(u)
        for k in tokens:
            tokens[k] += u[k]

    tool_calls, stats = [], {}
    for cid, c in calls.items():
        r = results.get(cid)
        ms = max(0, int(r["t"]) - int(c["t"])) if (r and c["t"] and r["t"]) else None
        err = bool(r and r["error"])
        code = (r or {}).get("code") or ""
        timeout = err and "timeout" in code.lower()
        tool_calls.append({"tool": c["name"], "step": c["step"], "ms": ms,
                           "t": int(c["t"] or 0), "end": int(r["t"]) if (r and r.get("t")) else None,
                           "ok": not err, "args": _brief_args(c["name"], c["args"]),
                           **({"error": code or "error"} if err else {})})
        s = stats.setdefault(c["name"], {"durs": [], "errors": 0, "timeouts": 0, "calls": 0})
        s["calls"] += 1
        if ms is not None:
            s["durs"].append(ms)
        if err:
            s["errors"] += 1
        if timeout:
            s["timeouts"] += 1
    tool_calls.sort(key=lambda x: x["t"] or 0)
    return {"tokens": tokens, "tools": stats, "tool_calls": tool_calls,
            "usage_points": usage_points}, None


def _brief_args(name: str, args: str) -> str:
    """命令摘要：只留能认出「读了什么/查了什么」的那一小段，不留全文（明细含现场信息）。"""
    try:
        d = json.loads(args) if args else {}
    except ValueError:
        d = {}
    if not isinstance(d, dict):
        d = {}
    for k in ("pattern", "query", "command", "cmd", "file_path", "path", "filePath", "url"):
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()[:160]
    return " ".join(str(args or "").split())[:120]


def percentile(values, q):
    if not values:
        return 0
    xs = sorted(values)
    if len(xs) == 1:
        return int(xs[0])
    pos = (len(xs) - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, len(xs) - 1)
    return int(round(xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)))


# ---------------------------------------------------------------- 轨迹事实


def _ref_ids(ev: dict):
    out = []
    for key in ("ref_ids", "ref_id", "ref"):
        v = ev.get(key)
        if isinstance(v, str) and v.strip() and v.strip() not in out:
            out.append(v.strip())
        elif isinstance(v, list):
            for x in v:
                if isinstance(x, str) and x.strip() and x.strip() not in out:
                    out.append(x.strip())
    return out


def trace_facts(st) -> dict:
    """轨迹 → 用于记录的事实（纯函数：同样的轨迹得到同样的事实，不读时钟、不读网络）。"""
    trace = st.get("trace") or []
    actions, cases, refs = {}, {}, {}
    routed, hit_case, candidates_seen = "", None, set()
    excluded_from_events = set()
    route_seen = False

    def case(cid):
        return cases.setdefault(cid, {"selected": 0, "loaded": 0, "excluded": 0})

    for ev in trace:
        a = ev.get("action")
        if a:
            actions[a] = actions.get(a, 0) + 1
        if a == "triage" and not route_seen:
            r = ev.get("routed")
            if isinstance(r, list):
                route_seen = True
                for ns in r:
                    if isinstance(ns, str) and ns.strip() and ns.strip().rstrip("/") != "common":
                        routed = ns.strip().rstrip("/")
                        break
        if a == "triage_semantic" and not routed and ev.get("namespace"):
            routed = str(ev["namespace"]).rstrip("/")
        # 一个事件里点名的 case **按集合算**：同一个事件常常同时写 `candidates` 与
        # `considered_candidates`（后者是前者的超集），逐字段加会把同一次触达记两遍
        # ——实测一单 3 条候选被记成 selected 5 / loaded 2。
        sel = set()
        loaded = set()
        excluded = set()
        if a == "hit" and ev.get("case"):
            hit_case = hit_case or str(ev["case"])
            sel.add(str(ev["case"]))
        if a == "load_full":
            loaded |= {c for c in (ev.get("candidates") or []) if isinstance(c, str)}
        if a == "quickly_check" and ev.get("case"):
            # quickly_check 在阶段二的全文之上做验证：点到它即进过候选集、也读过正文。
            sel.add(str(ev["case"]))
            loaded.add(str(ev["case"]))
        for key in ("candidates", "considered_candidates"):
            v = ev.get(key)
            if isinstance(v, list):
                for cid in v:
                    if isinstance(cid, str):
                        candidates_seen.add(cid)
                        sel.add(cid)
        # 被排除 = 检索到但被筛掉。`excluded_cases` 可能挂在任何事件上，也可能只写在顶层
        # （顶层是这一单的汇总）——**同一个 id 只计一次**：事件里出现过就不再记顶层的。
        excluded |= {c for c in (ev.get("excluded_cases") or []) if isinstance(c, str)}
        for cid in sel:
            case(cid)["selected"] += 1
        for cid in loaded:
            case(cid)["loaded"] += 1
        for cid in excluded:
            case(cid)["excluded"] += 1
            excluded_from_events.add(cid)
        if a == "reference_lookup":
            # 跨面读取（purpose: cross_domain）读的是知识层硬件条目，不是先验词条：
            # 不进 reference 使用记录（避免条目 id 被当成归不到词条的 ref 报出来），
            # 但要记一次**条目的使用**——条目读没读、读了几次由这一行给，硬件健康检查读它。
            if ev.get("purpose") == "cross_domain":
                rid = ev.get("ref_id")
                if isinstance(rid, str) and rid:
                    case(rid)["selected"] += 1
                    case(rid)["loaded"] += 1
                continue
            # `lookups` 记「查了一条先验」——事件在就算查过，与三态是否记录无关。三态缺记录的
            # 事件因此表现为 `lookups > hit+miss+skipped`，这个差本身就是记账缺口的读数。
            purpose = ev.get("purpose")
            outcome = ev.get("outcome")
            for rid in _ref_ids(ev):
                r = refs.setdefault(rid, {"lookups": 0, "hit": 0, "miss": 0, "skipped": 0,
                                          "purpose": {}})
                r["lookups"] += 1
                if outcome in ("hit", "miss", "skipped"):
                    r[outcome] += 1
                if purpose:
                    r["purpose"][purpose] = r["purpose"].get(purpose, 0) + 1

    # 顶层 `excluded_cases` 与事件里的同名列表是同一个事实的两种写法：事件里已经记过的
    # 不再从顶层补，否则一单的「被排除」会被算成 2。
    for cid in (st.get("excluded_cases") or []):
        if isinstance(cid, str) and cid not in excluded_from_events:
            case(cid)["excluded"] += 1

    ref_ids_all = []
    for ev in trace:
        if ev.get("action") == "reference_lookup" and ev.get("purpose") != "cross_domain":
            for rid in _ref_ids(ev):
                if rid not in ref_ids_all:
                    ref_ids_all.append(rid)

    fb = st.get("feedback") or {}
    sed = st.get("sedimented") or {}
    out = st.get("outcome") or {}
    return {
        "actions": actions,
        "cases": cases,
        "refs": refs,
        "routed": routed,
        "hit_case": hit_case,
        "candidates_seen": sorted(candidates_seen),
        "ref_ids": ref_ids_all,
        "feedback": fb if isinstance(fb, dict) else {},
        "sedimented": sed if isinstance(sed, dict) else {},
        "outcome": out if isinstance(out, dict) else {},
        "load_index_events": [ev for ev in trace if ev.get("action") == "load_index"],
        "load_full_events": [ev for ev in trace if ev.get("action") == "load_full"],
    }


def normalize_refs(facts: dict, alias: dict):
    """把 reference_lookup 的值归一到词条 id → (facts 就地改, 未归属清单)。"""
    unattributed, remap = [], {}
    out_refs, out_ids = {}, []
    for rid, v in facts["refs"].items():
        target = alias.get(rid)
        if target is None:
            unattributed.append(rid)
            continue
        remap[rid] = target
        dst = out_refs.setdefault(target, {"lookups": 0, "hit": 0, "miss": 0, "skipped": 0,
                                           "purpose": {}})
        for k in ea.COUNT_KEYS["ref"]:
            dst[k] += int(v.get(k, 0) or 0)
        for p, n in (v.get("purpose") or {}).items():
            dst["purpose"][p] = dst["purpose"].get(p, 0) + int(n or 0)
    for rid in facts["ref_ids"]:
        target = remap.get(rid)
        if target and target not in out_ids:
            out_ids.append(target)
    facts["refs"] = out_refs
    facts["ref_ids"] = out_ids
    return facts, unattributed


def _epoch_ms(v):
    """把 `ts` 归一成 epoch 毫秒。认三种写法：整数毫秒、秒级浮点、ISO 8601 字符串。

    轨迹里的 `ts` 是 agent 自己打的（`python3 -c 'import time;print(round(time.time()*1000))'`），
    不同人会写成不同形态；这里收几种常见写法，认不出来就返回 None（那一格按没记处理，
    不猜——猜错会把耗时挂到别的步上）。
    """
    if v is None or v == "":
        return None
    # 毫秒还是秒，按量级判：2026 年的毫秒是 1.7e12 量级、秒是 1.7e9 量级。
    # 落在两者之间的按秒；比 1e8 还小的当毫秒原样用（不是真实时间戳，别乘 1000 把窗口放大一千倍）。
    def norm(x):
        if x >= 1e11:
            return int(x)
        if x >= 1e8:
            return int(x * 1000)
        return int(x)
    if isinstance(v, (int, float)):
        return norm(v)
    s = str(v).strip()
    try:
        return norm(float(s))
    except ValueError:
        pass
    try:
        from datetime import datetime
        return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def step_cost(trace, log, trace_doc=None):
    """按诊断步切窗口，把会话日志的调用与 token 折进窗口 → 每步的成本。

    **为什么要这一步**：「每步花了多少」是诊断过程唯一能指导动作的读数（哪一步最贵、该裁哪
    一步），但它跨两个数据源：步属于轨迹，耗时与 token 属于会话日志。两边的键不同源——
    轨迹的 `step` 是诊断自己的 1..6，会话日志的 `step` 是 harness 轮次。所以靠**时间**关联：
    每个诊断事件带 `ts`，相邻两个步边界之间就是一个窗口，落在窗口里的调用与用量归那一步。

    轨迹没有 `ts` 时返回 None（那一格显示「本次没记」）——不按顺序猜，猜错会把耗时挂到
    相邻步上，比没有更坏。
    """
    if not log:
        return None
    starts = {}
    for ev in trace:
        ms_t = _epoch_ms(ev.get("ts"))
        step = ev.get("step")
        if ms_t is None or step is None:
            continue
        starts.setdefault(step, ms_t)
        starts[step] = min(starts[step], ms_t)
    if len(starts) < 2:
        return None                 # 只有一步有时间戳，切不出窗口
    order = sorted(starts, key=lambda k: starts[k])
    # 末步的右边界是「直到日志末尾」。**不能拿最后一次调用的开始时间当上界**：
    # 那次调用的耗时全在它开始之后，用开始时间收尾等于把末步算成 0（实测步 6 就是这样）。
    # 这里取「最晚的结束时间（t + ms）」；没有结束时间的调用按 t 算，并把它们单独计数。
    # 收尾边界：优先 `ended_at`（诊断自己写的结束时刻），退到 `updated_at`。
    # 没有它就只能开区间——那样会话后半段（复核、改面板、跑别的活）全会算进最后一步。
    end_marked = bool(_epoch_ms(trace_doc.get("ended_at"))) if isinstance(trace_doc, dict) else False
    end_limit = (_epoch_ms(trace_doc.get("ended_at")) if isinstance(trace_doc, dict) else None) \
        or (_epoch_ms(trace_doc.get("updated_at")) if isinstance(trace_doc, dict) else None)
    bounds = []
    for i, st in enumerate(order):
        lo = starts[st]
        # 末步开区间：拿任何一个时间点当上界都会漏掉"正好落在边界上"的最后一次调用/用量
        # （实测末步因此被算成 0 毫秒）。开区间是唯一不漏的口径，展示时另算实际跨度。
        hi = starts[order[i + 1]] if i + 1 < len(order) else end_limit
        bounds.append((st, lo, hi))
    out = []
    for st, lo, hi in bounds:
        def inside(t):
            t = t or 0
            return lo <= t and (hi is None or t < hi)
        calls = [c for c in (log.get("tool_calls") or []) if inside(c.get("t"))]
        ups = [u for u in (log.get("usage_points") or []) if inside(u.get("t"))]
        tok = {"uncached": sum(u["uncached"] for u in ups),
               "cache_read": sum(u["cache_read"] for u in ups),
               "cache_write": sum(u["cache_write"] for u in ups),
               "out": sum(u["out"] for u in ups)}
        # 按工具拆开：读者要知道"这几秒是 bash 占的还是 read 占的"。只有一个总数时
        # 没法判断该裁哪个动作。
        by_tool = {}
        for c in calls:
            e = by_tool.setdefault(c["tool"], {"tool": c["tool"], "calls": 0, "ms": 0, "pending": 0})
            e["calls"] += 1
            if c.get("ms") is None:
                # 调用没返回（或日志没有结果事件）→ 记 pending，**不当成 0 毫秒**：
                # "测到用了 0" 与 "没测到" 混在一起，就会被读成"这步不花钱"。
                e["pending"] += 1
            else:
                e["ms"] += c["ms"]
        out.append({
            "step": st,
            "from": lo,
            "to": (hi if hi is not None else max([(c.get("t") or 0) + (c.get("ms") or 0) for c in calls]
                                                + [u.get("t") or 0 for u in ups] + [lo])),
            "calls": len(calls),
            "ms": sum((c.get("ms") or 0) for c in calls),
            "ms_complete": all(c.get("ms") is not None for c in calls),
            # 收尾段没有结束标记、窗口又长到不合理（>30 分钟）时，这一段混进了诊断之外的活。
            # 标出来让面板写「收尾段未记」——给一个 260 秒的数比不给更坏。
            # 轨迹没写 `ended_at` 时，收尾段的边界来自 `updated_at`——那之后可能还有复核、
            # 改面板等诊断之外的活。没有结束标记就不给这一段一个数（面板写「收尾段未记」）。
            "window_truncated": bool(st == order[-1] and not end_marked),
            "tokens": tok,
            "tools": sorted({c["tool"] for c in calls}),
            "by_tool": sorted(by_tool.values(), key=lambda x: -(x["ms"] or 0)),
        })
    return out


#: 一次工具调用的墙钟时长超过它，多半不是工具真跑了这么久，而是中途机器休眠或应用关着。
#: 只用来在读数旁标出「合计里含长间隔」，不从合计里扣——扣掉就成了猜。
LONG_CALL_MS = 10 * 60 * 1000


def window_cost(trace_doc, log):
    """诊断窗口内的成本：调用次数、耗时、四类 token，以及窗口外的调用数。

    窗口 = `created_at` → `ended_at`（没写 `ended_at` 就退到 `updated_at`，并标 `truncated`）。

    **为什么单算这一份**：会话日志记的是整个 harness 会话的账。同一段对话里先后做两单诊断时，
    会话累计会被两单各抄一遍——两行读数因此一模一样，读者会读成「两次诊断一样贵」。
    窗口内的调用与用量才属于这一单；窗口外的单独计数（多半是同会话里的其它工作）。
    边界取法与 `step_cost` 同一套：右边界优先 `ended_at`，退到 `updated_at` 时后段可能混进
    诊断之外的活，标 `truncated` 让读端自己决定用不用。

    拿不到日志、或轨迹缺起止时间时返回 None——不拿整份日志顶替，那正是要修的错。
    """
    if not log:
        return None
    lo = _epoch_ms(trace_doc.get("created_at"))
    hi_marked = _epoch_ms(trace_doc.get("ended_at"))
    hi = hi_marked or _epoch_ms(trace_doc.get("updated_at"))
    if lo is None or hi is None or hi <= lo:
        return None

    def inside(t):
        return lo <= int(t or 0) < hi

    all_calls = log.get("tool_calls") or []
    calls = [c for c in all_calls if inside(c.get("t"))]
    ups = [u for u in (log.get("usage_points") or []) if inside(u.get("t"))]
    tokens = {k: sum(u[k] for u in ups) for k in ("uncached", "cache_read", "cache_write", "out")}
    long_calls = [c for c in calls if (c.get("ms") or 0) > LONG_CALL_MS]
    outside = [c for c in all_calls if not inside(c.get("t"))]
    return {
        "from": lo,
        "to": hi,
        # 右边界从哪里来：读端要能分辨「诊断自己写了结束时刻」与「退到 updated_at 估的」
        "bound_to": "ended_at" if hi_marked else "updated_at",
        "truncated": not bool(hi_marked),
        "calls": len(calls),
        "ms": sum((c.get("ms") or 0) for c in calls),
        "ms_complete": all(c.get("ms") is not None for c in calls),
        "pending": sum(1 for c in calls if c.get("ms") is None),
        "tokens": tokens,
        "long_calls": len(long_calls),
        "long_ms": sum((c.get("ms") or 0) for c in long_calls),
        "long_threshold_ms": LONG_CALL_MS,
        "outside_calls": len(outside),
        "outside_ms": sum((c.get("ms") or 0) for c in outside),
    }


SELF_REPORT = "self-report"
INVESTIGATION = "investigation"
#: 案例 `verification.source` 里可用的档；不在其中的（历史写法）退回 `investigation`。
STRENGTHS = ("upstream-fix-merged", "upstream-official-doc", "upstream-maintainer-confirmed",
             "engineer-report", "investigation", SELF_REPORT)


def strength_of(facts, self_resolved: bool) -> str:
    """结论强度档：自证 → `self-report`；命中案例 → 该案例的 `verification.source`；否则 `investigation`。

    `self-report` 是本文新加的一档，**不进案例的 `verification.source` 枚举**：它描述的是
    「这条结论靠来源会话自己回报站住」，不是「内容被外部验证过」，两者不能同权（文档 3.1）。
    """
    if self_resolved:
        return SELF_REPORT
    src = facts.get("case_verification_source")
    if src in STRENGTHS and src != SELF_REPORT:
        return src
    return INVESTIGATION


def is_self_resolve(sid: str, facts) -> bool:
    """本次的 resolve 是不是「来源会话自证」——该会话正是**这次回报的那条 case** 的产地。

    与 `metrics/trace.py` 的 `is_self_settle()` 同源（两处判同一件事，必须同口径）：
    案例的 `source_session` 指向本会话，或本会话 trace 的 `sedimented.case_id` 就是该案例。
    判的是回报的那条 case，不是命中的那条——两者可以不同（本次命中 9005、最终沉淀成 12430）。
    """
    fb = facts["feedback"]
    if fb.get("outcome") != "resolved":
        return False
    cid = fb.get("case")
    if not cid:
        return False
    sed = facts["sedimented"]
    sed_id = sed.get("case_id") or sed.get("caseId")
    if sed_id and str(cid) == str(sed_id):
        return True
    return facts.get("case_source_session") == sid


# ---------------------------------------------------------------- 索引读入账


def index_read_account(root: Path, facts: dict, case_files: dict, category=None):
    """一次诊断的读入账，四个分项（`index_read_cost.py` 的同一把尺子现算）。

    按会话归属此前没有产出方（见文档 3.1 的「待接」）。这里的口径是**这次会话实际读了哪些面**：
      类视图 / 兜底视图 —— 从 `load_index` 事件与路由结果推出读了哪一份视图，按视图文件现算；
      先验层          —— 这次查过的先验词条文件成本之和；
      阶段二候选全文  —— 这次 `load_full` 取过全文的案例文件成本之和。
    量不出的分项记 None（"量不出"与"免费"必须不同形）。
    """
    import index_read_cost as irc

    account = {"class_view": None, "fallback_view": None, "reference_layer": None,
               "candidates_full": None}
    ns = facts["routed"]
    shard_dir = Path(root) / "knowledge" / "_index"
    views_class, views_fallback = set(), set()
    for ev in facts["load_index_events"]:
        namespaces = ev.get("namespaces") or ([ev["namespace"]] if ev.get("namespace") else [])
        for n in namespaces:
            if not isinstance(n, str) or not n.strip():
                continue
            slug = n.strip().rstrip("/").replace("/", "__")
            c = ev.get("category") or category
            if c:
                views_class.add(shard_dir / f"{slug}__{c}.list")
            else:
                views_fallback.add(shard_dir / f"{slug}.list")
    if not facts["load_index_events"] and ns:
        slug = ns.replace("/", "__")
        (views_class if category else views_fallback).add(
            shard_dir / (f"{slug}__{category}.list" if category else f"{slug}.list"))

    def sum_views(paths):
        if not paths:
            return None
        tot, missing = 0, 0
        for p in sorted(paths):
            if p.exists():
                tot += irc.tok(p.read_text(encoding="utf-8"))
            else:
                missing += 1
        return tot if not missing else None

    account["class_view"] = sum_views(views_class)
    account["fallback_view"] = sum_views(views_fallback)

    ref_files = []
    for rid in facts["ref_ids"]:
        p = facts.get("_ref_paths", {}).get(rid)
        if p:
            ref_files.append(p)
    if ref_files:
        account["reference_layer"] = sum(irc.tok(p.read_text(encoding="utf-8")) for p in ref_files)

    full_files = []
    for ev in facts["load_full_events"]:
        for cid in (ev.get("candidates") or []):
            p = case_files.get(cid)
            if p:
                full_files.append(p)
    if full_files:
        account["candidates_full"] = sum(irc.tok(p.read_text(encoding="utf-8")) for p in full_files)
    return account


# ---------------------------------------------------------------- 本机明细


def session_doc(st, sid, facts, log, log_note, case_files, root) -> dict:
    """一次诊断的本机记录（3.1 的字段表）。明细留本机，上仓的只有聚合值。"""
    self_res = is_self_resolve(sid, facts)
    steps = {"count": len(st.get("trace") or [])}
    steps.update({k: v for k, v in sorted(facts["actions"].items())})
    return {
        "session_id": sid,
        "window": {"start": st.get("created_at"), "end": st.get("updated_at")},
        "detected": {"framework": st.get("detected_framework"),
                     "platform": st.get("detected_platform"),
                     "category": st.get("detected_category"),
                     "workload_type": _workload_type(st)},
        "route": {"routed": facts["routed"], "hit_case": facts["hit_case"],
                  "candidates_considered": facts["candidates_seen"]},
        "steps": steps,
        "tool_calls": (log or {}).get("tool_calls") or [],
        "touched": {"cases": sorted(facts["cases"]), "references": sorted(facts["refs"])},
        "outcome": {"status": st.get("status"), "fix_emitted": facts["outcome"].get("fix_emitted"),
                    "stop_reason": st.get("stop_reason")},
        "feedback": facts["feedback"],
        "sedimented": facts["sedimented"],
        "cost": {"tokens": (log or {}).get("tokens") or None,
                 # 诊断窗口内的成本：面板的「耗时 / token」两列读这一份。`tokens` 是**整条会话**
                 # 的累计，同一段对话里做过两单时两单会拿到同一份——要分清单次成本就读 `window`。
                 "window": window_cost(st, log),
                 # 每步成本：按 `ts` 切窗口把会话日志的调用与 token 折进诊断步。
                 # 轨迹没有 `ts` 时为 None（面板显示「本次没记」，不按顺序硬猜）。
                 "step_cost": step_cost(st.get("trace") or [], log, st),
                 "index_read_tok": index_read_account(root, facts, case_files,
                                                      category=st.get("detected_category"))},
        "strength": strength_of(facts, self_res),
        "harness_session": st.get("harness_session") or None,
        "session_log": log_note or "已关联",
        "kb_rev": st.get("kb_rev"),
    }


def _workload_type(st):
    return st.get("workload_type") or st.get("side")


# ---------------------------------------------------------------- 快照


@dataclass
class Snapshot:
    """一次全量重算的结果：排好序的快照行、人读视图与提示、本机明细与降级清单。"""
    deployment: str
    rows: list = field(default_factory=list)
    feedback_view: list = field(default_factory=list)   # (sid, id, kind, outcome, bucket, week)
    notes: list = field(default_factory=list)           # 人读提示（跳过 / 缺席 / 未归一 …）
    detail_docs: dict = field(default_factory=dict)     # sid → 本机明细文档
    degraded: list = field(default_factory=list)        # 没读到会话日志、但旧明细里本来有数据的会话
    log_missing: list = field(default_factory=list)     # 这次没读到会话日志的会话
    unattributed: dict = field(default_factory=dict)    # 归不到词条 id 的 reference_lookup 值
    sessions_by_week: dict = field(default_factory=dict)
    traces_read: int = 0
    traces_failed: int = 0

    @property
    def text(self) -> str:
        return ea.render_snapshot(self.rows)


def compute_snapshot(root: Path, traces_dir, sessions_root=None, use_log: bool = True,
                     session_ids=None, local_dir=None) -> Snapshot:
    """本地全部 trace → 本部署的快照（纯计算，不写盘；`local_dir` 只用来判降级）。

    触达与先验按 trace 的 `created_at` 落周（缺失退当前周）；现场回报按最后一条有效 feedback
    事件落周；工具分布按周汇总会话日志里的全部调用。
    """
    root = Path(root)
    if local_dir is None:
        local_dir = ea.local_dir(root)
    current_week = ea.iso_week(date.today())
    traces = load_traces(traces_dir, session_ids)
    case_files, case_ver, case_src_sess = case_index(root)
    ref_files, ref_alias = ref_index(root)
    snap = Snapshot(deployment=ea.deployment(root), traces_read=len(traces),
                    traces_failed=sum(1 for t in traces if t.error))

    # ---- 现场回报（结算）
    fb_by_week, view, notes, fb_sessions = settle_feedback(traces, case_src_sess, set(case_files), current_week)
    snap.feedback_view = view
    snap.notes.extend(notes)
    for week, sids in fb_sessions.items():
        snap.sessions_by_week.setdefault(week, set()).update(sids)

    case_touch: dict = {}     # week -> cid -> {selected, loaded, excluded}
    ref_rows: dict = {}       # week -> rid -> {lookups, hit, miss, skipped, purpose}
    tool_rows: dict = {}      # week -> name -> {calls, errors, timeouts, _d: [ms]}

    for tf in traces:
        if tf.error:
            snap.notes.append(f"[skip] {tf.path.name}: 解析失败（{tf.error}）——不汇总，保持原状")
            continue
        st, sid = tf.doc, tf.sid
        facts = trace_facts(st)
        facts, unatt = normalize_refs(facts, ref_alias)
        for u in unatt:
            snap.unattributed[u] = snap.unattributed.get(u, 0) + 1
        week = trace_week(st, current_week)
        if facts["cases"] or facts["refs"]:
            snap.sessions_by_week.setdefault(week, set()).add(sid)
        for cid, v in facts["cases"].items():
            slot = case_touch.setdefault(week, {}).setdefault(cid, {"selected": 0, "loaded": 0, "excluded": 0})
            for k in slot:
                slot[k] += int(v.get(k, 0) or 0)
        for rid, v in facts["refs"].items():
            slot = ref_rows.setdefault(week, {}).setdefault(
                rid, {**{k: 0 for k in ea.COUNT_KEYS["ref"]}, "purpose": {}})
            for k in ea.COUNT_KEYS["ref"]:
                slot[k] += int(v.get(k, 0) or 0)
            for p, n in (v.get("purpose") or {}).items():
                slot["purpose"][p] = slot["purpose"].get(p, 0) + int(n or 0)

        log, log_note = None, None
        if use_log:
            harness_sid = str(st.get("harness_session") or "").strip() or sid
            path, why = find_session_log(harness_sid, sessions_root)
            if path is None:
                log_note = f"{why}（会话成本与工具分布缺席，不补估值）"
            else:
                log, why = read_session_log(path)
                if log is None:
                    log_note = why
        if log_note:
            snap.notes.append(f"  · {sid}: {log_note}")
            snap.log_missing.append(sid)
        else:
            for name, stats in ((log or {}).get("tools") or {}).items():
                t = tool_rows.setdefault(week, {}).setdefault(
                    name, {"calls": 0, "errors": 0, "timeouts": 0, "_d": []})
                t["calls"] += int(stats["calls"])
                t["errors"] += int(stats["errors"])
                t["timeouts"] += int(stats["timeouts"])
                t["_d"] += stats["durs"]

        doc = session_doc(st, sid, facts, log, log_note, case_files, root)
        snap.detail_docs[sid] = doc
        # **不拿缺席覆盖已有的数据**：会话日志没找到时新记录的成本与工具调用是空的，而旧明细
        # 可能有完整的一份（实测：面板调子进程时环境里没有 DSH_HOME，一次自动重建就把两单的
        # tool_calls 与 token 整段写空，旧文件被覆盖）。旧的有、新的没有 → 降级，由写侧决定拦不拦。
        try:
            prev_doc = ea.read_local_record(local_dir, sid)
        except Exception:
            prev_doc = None      # 旧明细读不出来就没得比，照常重写
        prev_tokens = ((prev_doc or {}).get("cost") or {}).get("tokens") if prev_doc else None
        if use_log and log is None and prev_tokens and not doc["cost"]["tokens"]:
            snap.degraded.append(sid)

    dep = snap.deployment
    weeks = sorted(set(case_touch) | set(ref_rows) | set(tool_rows) | set(fb_by_week))
    rows = []
    for week in weeks:
        n_sessions = len(snap.sessions_by_week.get(week) or ())
        for cid in sorted(set(case_touch.get(week, {})) | set(fb_by_week.get(week, {}))):
            t = case_touch.get(week, {}).get(cid) or {}
            fb = fb_by_week.get(week, {}).get(cid) or {}
            rows.append({"run": ea.SNAPSHOT_RUN, "deployment": dep, "sessions": n_sessions,
                         "kind": "case", "id": cid, "week": week,
                         "selected": int(t.get("selected", 0) or 0),
                         "loaded": int(t.get("loaded", 0) or 0),
                         "resolved": int(fb.get("resolved", 0) or 0),
                         "misdiagnosed": int(fb.get("misdiagnosed", 0) or 0),
                         "self_resolved": int(fb.get("self_resolved", 0) or 0),
                         "excluded": int(t.get("excluded", 0) or 0)})
        for rid in sorted(ref_rows.get(week, {})):
            r = ref_rows[week][rid]
            rows.append({"run": ea.SNAPSHOT_RUN, "deployment": dep, "sessions": n_sessions,
                         "kind": "ref", "id": rid, "week": week,
                         **{k: int(r[k]) for k in ea.COUNT_KEYS["ref"]},
                         "purpose": {p: int(n) for p, n in r["purpose"].items() if int(n or 0)}})
        for name in sorted(tool_rows.get(week, {})):
            t = tool_rows[week][name]
            rows.append({"run": ea.SNAPSHOT_RUN, "deployment": dep, "kind": "tool", "id": name,
                         "week": week, "calls": t["calls"],
                         "p50_ms": percentile(t["_d"], 0.5), "p90_ms": percentile(t["_d"], 0.9),
                         "errors": t["errors"], "timeouts": t["timeouts"]})
    snap.rows = ea.sort_snapshot_rows(rows)
    return snap


def _write_details(local_dir: Path, snap: Snapshot, keep: list) -> int:
    written = 0
    for sid, doc in snap.detail_docs.items():
        if sid in keep:
            continue
        ea.write_local_record(local_dir, sid, doc)
        written += 1
    return written


def build_snapshot(root: Path, traces_dir, sessions_root=None, session_ids=None, apply: bool = False,
                   use_log: bool = True, local_dir=None, local_only: bool = False, view: str = "activity") -> int:
    """CLI 共用的主流程（`trace_entry_activity.py` 与 `settle_trace_feedback.py` 都调它）。

    - `local_only`：只写本机明细（面板自动走这一档），不碰快照；有降级会话时保留旧明细、非零退出。
    - `--apply`：写本机明细 + **整体覆盖**本部署快照。快照为空不写（明确报错）；有降级会话
      （旧明细里有账单、这次读不到日志）也不写——否则一次没有 DSH_HOME 的运行会把快照里的
      工具分布整段抹掉。`--no-session-log` 是显式的离线模式，不按降级处理。
    - dry-run：只打印将要写的行。
    `view` 选打印哪种人读视图：`activity`（汇总）或 `feedback`（结算）。
    """
    root = Path(root)
    if local_dir is None:
        local_dir = ea.local_dir(root)
    if session_ids and apply and not local_only:
        # 快照是"本地全部 trace"的全量；只写一部分会话等于写一份残缺快照覆盖好的那份。
        print("--session 只能配合 --local-only 或 dry-run 使用：快照必须覆盖本地全部 trace，不写部分会话。",
              file=sys.stderr)
        return 2
    snap = compute_snapshot(root, traces_dir, sessions_root, use_log=use_log,
                            session_ids=session_ids, local_dir=local_dir)
    if session_ids and not snap.traces_read:
        # 显式指定了会话却一个都对不上：这是参数错，不是"本轮没有新诊断"。
        # 面板按退出码判成功——这里必须非零，否则"没找到这一单"会被显示成"重建成功"。
        print(f"指定的会话在 {traces_dir} 下没有对应 trace：{', '.join(session_ids)}", file=sys.stderr)
        return 2
    if apply and not local_only and not ea.DEPLOYMENT_ID_RE.match(snap.deployment or ""):
        print(f"部署名非法（{snap.deployment!r}）：只允许字母、数字、点、下划线与连字符，且以字母或数字开头。"
              "用 ASCEND_SLEUTH_DEPLOYMENT 显式指定一个。", file=sys.stderr)
        return 2

    out = []
    if view == "feedback":
        counted = [v for v in snap.feedback_view if v[4] in FEEDBACK_BUCKETS]
        out.append(f"现场回报：{len(counted)} 条有效结论，落在 "
                   f"{'、'.join(sorted({v[5] for v in counted})) or '（无周）'}。")
        for sid, cid, kind, outcome, bucket, week in snap.feedback_view:
            tag = "" if bucket in FEEDBACK_BUCKETS else f"（{bucket}）"
            out.append(f"  [feedback] {sid} → {kind} {cid}: {bucket} (outcome={outcome}, week={week}){tag}")
    else:
        by_kind = {}
        for r in snap.rows:
            by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
        dist = "、".join(f"{k} {by_kind[k]} 行" for k in sorted(by_kind))
        touched = sum(len(s) for s in snap.sessions_by_week.values())
        out.append(f"读了 {snap.traces_read} 份 trace（{snap.traces_failed} 份解析失败）；覆盖 {touched} 个会话；"
                   f"快照 {len(snap.rows)} 行"
                   + (f"（{dist}；周 {'、'.join(sorted(snap.sessions_by_week))}）。" if snap.rows else "。"))
    out.extend(snap.notes)
    if snap.unattributed:
        out.append("以下 reference_lookup 值归不到任何词条 id（未计入记录，仍留在轨迹里）：")
        for u, n in sorted(snap.unattributed.items()):
            out.append(f"  · {u}（{n} 次）")
    for line in out:
        print(line)

    if local_only:
        if not apply:
            print("\n--dry-run（默认）：未写任何文件。")
            return 0
        if snap.degraded:
            # 保留旧明细：降级会话一份都不覆盖，其余照常写。
            _write_details(local_dir, snap, keep=snap.degraded)
            print("以下会话没找到会话日志，已保留原明细（不覆盖）：" + "、".join(snap.degraded),
                  file=sys.stderr)
            return 2
        written = _write_details(local_dir, snap, keep=[])
        print(f"\n只写本机明细 {written} 份 → {local_dir}（不写快照）")
        return 0

    if not snap.rows:
        tail = "已有快照保持原样" if ea.snapshot_file(root, snap.deployment).exists() else "仓里也没有快照"
        print(f"\n快照为空（本地没有可记录的条目活动）——不写空快照；{tail}。")
        return 2 if apply else 0
    if not apply:
        print("\n--dry-run（默认）：未写任何文件。确认后加 --apply 整体覆盖本部署快照。")
        return 0
    if snap.degraded:
        _write_details(local_dir, snap, keep=snap.degraded)
        print("以下会话这次没读到会话日志、但旧明细里有账单——快照未写入（否则工具分布会整段消失）；"
              "修好会话日志路径或显式 --no-session-log 后重跑：" + "、".join(snap.degraded), file=sys.stderr)
        return 2
    written = _write_details(local_dir, snap, keep=[])
    f = ea.write_snapshot(root, snap.deployment, snap.rows)
    print(f"\n快照已整体覆盖 → {f}")
    print(f"本机明细 {written} 份 → {local_dir}")
    print("接着跑 python3 scripts/build_entry_activity.py 重建生成物，再跑 python3 scripts/verify_entry_activity.py。")
    return 0
