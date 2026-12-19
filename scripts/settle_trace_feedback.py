#!/usr/bin/env python3
# settle_trace_feedback.py —— 把 traces/*.yaml 的 feedback 事件确定性结算成**条目使用记录的计数行**
#
# 目的：闭合 case 层学习环（与 reference 层 R6 对称）——trace 里记了
#   {action: feedback, case: <case-id>, outcome: resolved|not_resolved|partial}，
#   但此前没有任何机制把它累积进一个可上仓、可聚合的地方。
#
# **它不再改知识条目**（这是与旧版最大的区别）：计数过去写回 case 的 `confidence` 块，
#   于是「观测」与「知识本体」混在一起——结算一次就改一次知识文件，而 `hits` 与记录里的
#   `resolved` 是同一个事实的两处表达，迟早对不上，且对不上时没有判据说该信哪一处。
#   现在结算只往 `metrics/entry-activity.d/<周>.yaml` 追加计数行；案例文件不因观测而改。
#   分数由记录派生、只落在索引生成物里。
#
# 结算规则（2026-08-31 设计确认——用户/owner 决策，口径不变）：
#   - **只有 feedback.resolved 才 resolved += 1**——命中（hit 事件）是系统检索行为，
#     不代表 case 有效；可信反馈（用户确认「这个诊断解决了我问题」）才是置信度信号。
#   - feedback.not_resolved / partial → misdiagnosed += 1（负信号，计入误诊）
#   - 来源 session 自己的 resolve（自证）→ self_resolved += 1，**不计入 resolved**
#     （自证是「来源会话自己回报的那个判断」，与外部独立确认不是同一种证据）
#   - `last_hit` 不在这里写：它由记录里最近一次 resolved / misdiagnosed 的运行所处的周推出
#
# 幂等：结算状态记录在 `.settle-state.json` 的 `_trace_feedback` 下
#   （本机运行时件，锚主检出、gitignored——进 git 会让每次结算都变成一次 PR）。
#   已结算的 session_id + feedback 事件列表 hash 不再重复累积。
#
# 跨面条目回报（`feedback.entries`）：同一事件里的条目 id 一并结算成 `kind: case` 行；
#   `not_applied` 不计 resolved / misdiagnosed，只由轨迹侧的 `cross_domain` 读取记使用次数。
#   升级窗口：旧版本会忽略 entries 直接结算三态事件，升级后 hash 里多了 entries，
#   这些 session 会被判「序列被改写」——**跑结算前先更新检出**。
#
# 用法（知识整理例行维护，串行）：
#   python3 scripts/settle_trace_feedback.py [--dry-run] [--apply]
#   --dry-run（默认）：只输出将要写的行，不写任何文件
#   --apply：追加进记录源文件 + 更新游标
#
# 退出码：0 = 成功；1 = --audit 发现「已结算但无效果」；2 = 参数或环境不可用。

import argparse
import hashlib
import json
from pathlib import Path
from typing import Optional

import yaml

from _stdio import write_text_lf
from exec_log_path import resolve_rel, resolve_traces
from metrics import entries as ea
from metrics.schema import FEEDBACK_OUTCOMES, FEEDBACK_PENDING, SOURCE_PANEL_RETRACT, parse_iso_date
from _cli import main_entry

TRACES_DIR = Path("traces")   # 相对名；实际取哪一份由 resolve_traces() 决定（主检出共享侧）


def iso_week_now():
    """当前 ISO 周（如 2026-W36）——与条目使用记录的周分组一致。"""
    from datetime import date
    return ea.iso_week(date.today())


def load_case(path: Path):
    """读 case YAML，返回 (doc, case, rel_path)。"""
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    return doc, doc["cases"][0], str(path)

# 结算游标：登记的共享运行时件（锚主检出、跨 worktree 共读共写、gitignored）。
# 为什么不写 ingest-state.json：那份是摄取记录（要跨机同步故 tracked、走 PR）；
# 游标只是本地幂等状态，进 git 会让每次结算都变成一次 PR（见 EV-2026-096）。
SETTLE_STATE_REL = Path(".settle-state.json")
LEGACY_CURSOR_KEYS = ("_trace_feedback", "_s2_feedback")


def resolve_default_state(root: Path):
    """默认游标路径 → (path, where)。显式 --state 由调用方覆盖。"""
    return resolve_rel(root, SETTLE_STATE_REL)


def load_cursors(state_path: Path, migrate_from=None):
    """读游标。新文件不存在时，从 legacy tracked 文件（ingest-state.json）迁移既有游标。"""
    if state_path.exists():
        try:
            return json.loads(state_path.read_text(encoding="utf-8")), None
        except Exception as exc:
            print(f"[warn] 游标文件解析失败（{exc}）——按空游标处理（幂等靠 events hash，不重复计数）")
            return {}, None
    migrated = {}
    if migrate_from and Path(migrate_from).exists():
        try:
            old = json.loads(Path(migrate_from).read_text(encoding="utf-8"))
            for key in LEGACY_CURSOR_KEYS:
                for k, v in (old.get("sources", {}).get(key) or {}).items():
                    migrated.setdefault(key, {})[k] = v
        except Exception:
            pass
    return migrated, (Path(migrate_from) if migrated else None)


def case_source_session(doc):
    """case 的「来源 session」——由 to-postmortem / diagnose 回写；缺则 None。

    无法判定时退回原行为（计入 resolved），这是刻意的保守取舍：宁可少识别自证，不误判独立命中。
    """
    try:
        return doc["cases"][0].get("source_session")
    except Exception:
        return None


def is_self_settle(doc, case_id, sid, traces_dir: Path):
    """这笔 feedback 是否「来源 session 自证」——该 session 正是这条 case 的产地。

    两条互证来源（任一成立即算）：case 的 `source_session` 字段；或该 session trace 的
    `sedimented.case_id` 与该 case 相同。
    """
    if case_source_session(doc) == sid:
        return True
    try:
        st = yaml.safe_load((traces_dir / f"{sid}.yaml").read_text(encoding="utf-8"))
        sed = st.get("sedimented") or {}
        # 两种写法都认：schema 文档写 case_id，历史 trace 里有写 caseId 的
        return case_id in (sed.get("case_id"), sed.get("caseId"))
    except Exception:
        return False


CURSOR_SCHEMA = 3   # v3：逐事件落地记录 + 落地去向；v2 = 整段索引，v1 = 整段 hash


def _norm_entries(raw):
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


def _ev_hash(ev) -> str:
    return hashlib.sha256(json.dumps(ev, sort_keys=True).encode()).hexdigest()[:16]


def _plan_cursor(prev: dict, cur_hashes: list):
    """→ (seen, applied:set, todo:list, problem:str|None)

    - `seen`：上一轮见到的事件 hash 序列；`applied`：其中已落地的下标。
    - `todo`：本轮要处理的下标 = 新追加的事件 + 上次未落地的重试项。
    - 序列被**改写**（非追加）时返回 problem——不重放、不猜测（重放会虚增，视为已落地会丢证据）。
    - 旧格式（整段 hash 字符串）保守迁移：hash 一致 → 视为全部已落地（不重放）；不一致 → problem。
    """
    old = prev.get("events")
    if isinstance(old, str):                                     # v1 游标（整段 hash）
        return None, None, None, ("legacy", old)
    seen = list(old or [])
    applied = set(int(i) for i in (prev.get("applied") or []))
    if cur_hashes[: len(seen)] != seen:
        return None, None, None, ("rewritten", seen)
    todo = [i for i in range(len(seen)) if i not in applied] + list(range(len(seen), len(cur_hashes)))
    return cur_hashes, applied, todo, None


def _v1_hash(events: list) -> str:
    return hashlib.sha256(json.dumps(events, sort_keys=True).encode()).hexdigest()[:16]


def _case_rows_from_cursor(cursor: dict):
    """游标里当前有效的计数状态 → {case_id: {resolved, misdiagnosed, self_resolved}}。

    这在跨机时是唯一凭据：记录行写在**执行结算的那台机器**的源文件里，本机复核对不上。
    新游标带 latest（每个目标的最后结论）；旧游标没有时按 landed 历史汇总。
    """
    out = {}
    for rec in (cursor or {}).values():
        latest = rec.get("latest")
        if isinstance(latest, dict):
            for key, bucket in latest.items():
                cid = key.split(":", 1)[1] if ":" in str(key) else str(key)
                slot = out.setdefault(cid, {"resolved": 0, "misdiagnosed": 0, "self_resolved": 0})
                if bucket in slot:
                    slot[bucket] += 1
            continue
        for d in (rec.get("landed") or []):
            if not isinstance(d, dict) or not d.get("case"):
                continue
            r = out.setdefault(d["case"], {"resolved": 0, "misdiagnosed": 0, "self_resolved": 0})
            if d.get("self"):
                r["self_resolved"] += 1
            elif d.get("outcome") == "not_applied":
                continue
            elif d.get("outcome") == "resolved":
                r["resolved"] += 1
            else:
                r["misdiagnosed"] += 1
    return out


def _find_case(kb_root: Path, case_id: str):
    for case_f in kb_root.rglob("*.yaml"):
        if "_archive" in str(case_f) or case_f.name == "_index.yaml":
            continue
        try:
            doc, c, rel = load_case(case_f)
        except Exception:
            continue
        if c.get("id") == case_id:
            return case_f, doc, c, rel
    return None


def _state_key(kind: str, cid: str) -> str:
    return f"{kind}:{cid}"


def _event_week(at_text) -> Optional[str]:
    d = parse_iso_date(at_text)
    return ea.iso_week(d) if d else None


def settle(traces_dir: Path, state_path: Path, apply: bool, root: Path,
           kb_root: Path = Path("knowledge"), migrate_from=None, run: Optional[str] = None) -> int:
    state, migrated = load_cursors(state_path, migrate_from)
    # 结算游标 v3：{session_id: {"events": [hash...], "applied": [下标...],
    #                            "landed": [{case, outcome, self}...], "settled_at": iso}}
    settled = state.setdefault("_trace_feedback", {})
    if migrated:
        print(f"[migrate] 从 {migrated} 迁入 {len(settled)} 条既有游标（防迁移后重复计数）\n")

    pending = []   # (sid, events, cur_hashes, applied, todo)
    for f in sorted(traces_dir.glob("*.yaml")):
        sid = f.stem
        try:
            st = yaml.safe_load(f.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"[skip] {f.name}: 解析失败（{e}）——不结算，保持原状")
            continue
        events = []
        event_times = []
        for ev in st.get("trace", []):
            if ev.get("action") == "feedback":
                out = ev.get("outcome")
                raw_entries = ev.get("entries")
                raw_n = len(raw_entries) if isinstance(raw_entries, list) else (1 if raw_entries else 0)
                entries = _norm_entries(raw_entries)
                is_withdraw = (out == FEEDBACK_PENDING
                               and str(ev.get("source") or "") == SOURCE_PANEL_RETRACT)
                if out in FEEDBACK_OUTCOMES or is_withdraw or raw_n:
                    e = {"case": ev.get("case"), "outcome": out}
                    if entries:
                        e["entries"] = entries
                    if raw_n:
                        e["_raw_entries"] = raw_n
                    events.append(e)
                    event_times.append(str(ev.get("at") or ev.get("confirmed_at") or ""))
        if not events:
            continue
        cur_hashes = [_ev_hash(e) for e in events]
        prev = settled.get(sid) or {}
        seen, applied, todo, problem = _plan_cursor(prev, cur_hashes)
        if problem is not None:
            kind, detail = problem
            if kind == "legacy":
                if _v1_hash(events) == detail:
                    # 旧格式无法区分「已落地」与「当初被跳过」——保守视为已落地（不重放），
                    # 并明确提示：确有个案是这样丢的（VLLM-ASC-12430），可用 --audit 复核。
                    settled[sid] = {"schema": CURSOR_SCHEMA, "events": cur_hashes,
                                    "applied": list(range(len(cur_hashes))), "landed": [],
                                    "settled_at": prev.get("settled_at") or iso_week_now(),
                                    "note": "由 v1 游标迁移：旧格式不区分「已落地」与「跳过」"}
                    print(f"[migrate] {f.name}: v1 游标 → v{CURSOR_SCHEMA}（视为已落地，不重放）；"
                          f"如需复核是否真有未落地项，跑 --audit")
                else:
                    print(f"[warn] {f.name}: v1 游标 hash 与当前事件不一致——无法判断哪些已落地，"
                          f"本轮跳过（不重放、不猜）。核对记录后可删该 session 的游标条目再结算")
                continue
            print(f"[warn] {f.name}: feedback 事件序列被改写（非追加）——本轮跳过（不重放、不猜）。"
                  f"若是重写历史，请核对记录里的计数后手工处理游标")
            continue
        if not todo:
            print(f"[skip] {f.name}: 已结算（{len(cur_hashes)} 条事件全部落地）")
            continue
        pending.append((sid, events, seen, applied, todo, event_times))

    if not pending:
        print("无未结算的 feedback 事件。")
        return 0

    print(f"发现 {len(pending)} 个 session 含待结算 feedback 事件。\n")
    run_id = run or ea.now_run()
    run_week = ea.week_of_run(run_id)
    landed_notes = []
    rows_by_week = {}        # week -> {case_id: {resolved, misdiagnosed, self_resolved}}
    week_sessions = {}       # week -> set(sid)

    def add_delta(week, cid, bucket, delta):
        slot = rows_by_week.setdefault(week, {}).setdefault(
            cid, {"resolved": 0, "misdiagnosed": 0, "self_resolved": 0})
        slot[bucket] = slot.get(bucket, 0) + delta

    for sid, events, cur_hashes, applied, todo, event_times in pending:
        landed = set(applied)
        rec = settled.setdefault(sid, {})
        rec.setdefault("landed", [])
        latest = dict(rec.get("latest") or {})
        if not rec.get("latest"):
            for d in (rec.get("landed") or []):
                if not isinstance(d, dict) or not d.get("case"):
                    continue
                key = _state_key("entry" if d.get("kind") == "entry" else "case", str(d["case"]))
                if d.get("outcome") == "not_applied":
                    latest.pop(key, None)
                elif d.get("self"):
                    latest[key] = "self_resolved"
                elif d.get("outcome") == "resolved":
                    latest[key] = "resolved"
                elif d.get("outcome") in ("not_resolved", "partial"):
                    latest[key] = "misdiagnosed"
        current = dict(latest)
        current_weeks = {k: str(v) for k, v in (rec.get("latest_weeks") or {}).items() if v}
        history_weeks = {}
        for idx, old_ev in enumerate(events):
            wk = _event_week(event_times[idx] if idx < len(event_times) else "") or run_week
            if not wk:
                continue
            if old_ev.get("case") and old_ev.get("outcome") in FEEDBACK_OUTCOMES:
                history_weeks[_state_key("case", str(old_ev["case"]))] = wk
            for ent in (old_ev.get("entries") or []):
                if ent.get("outcome") in FEEDBACK_OUTCOMES:
                    history_weeks[_state_key("entry", ent["id"])] = wk
        for key, bucket in current.items():
            if bucket and key not in current_weeks and key in history_weeks:
                current_weeks[key] = history_weeks[key]
        for i in todo:
            ev = events[i]
            case_id = ev["case"]
            outcome = ev["outcome"]
            entries = ev.get("entries") or []
            raw_n = ev.get("_raw_entries")
            if raw_n and raw_n != len(entries):
                print(f"[warn] {sid}: feedback.entries 有 {raw_n - len(entries)} 条不合法"
                      f"（缺 id、不是列表项，或 outcome 不在四值）——本次不落地、保持待结算")
                continue
            case_target = None
            if case_id:
                case_target = _find_case(kb_root, case_id)
                if not case_target:
                    print(f"[warn] {sid}: case {case_id} 未在 knowledge/ 找到——本次不落地、保持待结算")
                    continue
            entry_targets = []
            missing = None
            for ent in entries:
                tgt = _find_case(kb_root, ent["id"])
                if not tgt:
                    missing = ent["id"]
                    break
                entry_targets.append((ent, tgt))
            if missing:
                print(f"[warn] {sid}: 条目 {missing} 未在 knowledge/ 找到——本次不落地、保持待结算")
                continue
            if not case_id and not entry_targets:
                print(f"[warn] {sid}: feedback 事件缺 case 字段——本次不落地，保持待结算")
                continue
            week = _event_week(event_times[i] if i < len(event_times) else "") or run_week
            if week is None:
                print(f"run {run_id!r} 归不了周——拒绝写入")
                return 2
            changes = []
            if case_target is not None:
                _case_f, doc, _c, rel = case_target
                if outcome in FEEDBACK_OUTCOMES:
                    is_self = outcome == "resolved" and is_self_settle(doc, case_id, sid, traces_dir)
                    bucket = ("self_resolved" if is_self else
                              ("resolved" if outcome == "resolved" else "misdiagnosed"))
                    changes.append((_state_key("case", case_id), case_id, bucket, is_self, outcome, rel))
                else:
                    changes.append((_state_key("case", case_id), case_id, None, False, outcome, rel))
            for ent, tgt in entry_targets:
                eid, eout = ent["id"], ent["outcome"]
                _ef, _edoc, _ec, erel = tgt
                if eout == "not_applied":
                    changes.append((_state_key("entry", eid), eid, None, False, eout, erel))
                else:
                    bucket = "resolved" if eout == "resolved" else "misdiagnosed"
                    changes.append((_state_key("entry", eid), eid, bucket, False, eout, erel))
            for key, cid, new_bucket, is_self, eout, rel in changes:
                old_bucket = current.get(key)
                if old_bucket == new_bucket:
                    if new_bucket is None:
                        current.setdefault(key, None)
                        if eout == "not_applied":
                            rec["landed"].append({"case": cid, "outcome": eout, "self": False,
                                                  "run": run_id, "kind": "entry", "week": week})
                    continue
                old_week = current_weeks.get(key) or week
                if old_bucket:
                    add_delta(old_week, cid, old_bucket, -1)
                    week_sessions.setdefault(old_week, set()).add(sid)
                if new_bucket:
                    add_delta(week, cid, new_bucket, 1)
                    current[key] = new_bucket
                    current_weeks[key] = week
                    week_sessions.setdefault(week, set()).add(sid)
                else:
                    current[key] = None
                    current_weeks.pop(key, None)
                landed_notes.append((sid, cid, eout, is_self))
                rec["landed"].append({"case": cid, "outcome": eout, "self": is_self, "run": run_id,
                                      "week": week,
                                      **({"kind": "entry"} if key.startswith(_state_key("entry", "")) else {})})
                tag = "撤销" if new_bucket is None else new_bucket
                print(f"  [diff] {sid} -> {rel}: {tag} (outcome={eout}, week={old_week if old_bucket else week})")
            landed.add(i)
        if apply:
            latest_weeks = {k: w for k, w in current_weeks.items() if w and current.get(k)}
            settled[sid] = {"schema": CURSOR_SCHEMA, "events": cur_hashes,
                            "applied": sorted(landed), "landed": rec.get("landed") or [],
                            "latest": current, "latest_weeks": latest_weeks,
                            "settled_at": iso_week_now()}

    dep = ea.deployment(root)
    all_rows = []
    for week in sorted(rows_by_week):
        for cid in sorted(rows_by_week[week]):
            d = rows_by_week[week][cid]
            all_rows.append((week, {
                "run": run_id, "deployment": dep, "checkout": ea.checkout_rev(root),
                "kb_rev": ea.kb_rev(root), "sessions": len(week_sessions.get(week) or ()),
                "kind": "case", "id": cid,
                "selected": 0, "loaded": 0, "excluded": 0,
                "resolved": d.get("resolved", 0), "misdiagnosed": d.get("misdiagnosed", 0),
                "self_resolved": d.get("self_resolved", 0),
            }))
    if all_rows:
        print(f"\n共 {len(landed_notes)} 条反馈事件、{len(all_rows)} 条计数变更。")
        for _week, r in all_rows:
            print("  " + ea.format_row(r))
    else:
        print("\n没有可落地的计数（事件都缺 case，或状态与上次已落地的结论一致）。")
    if not apply:
        print("\n--dry-run（默认）：未写任何文件。确认后加 --apply 追加进记录源文件。")
        return 0

    written = []
    if all_rows:
        by_week = {}
        for week, r in all_rows:
            by_week.setdefault(week, []).append(r)
        for week in sorted(by_week):
            written.append(ea.append_rows(root, week, by_week[week]))
    state_path.parent.mkdir(parents=True, exist_ok=True)
    write_text_lf(state_path, json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for f in written:
        print(f"\n[settled] 已追加 → {f.relative_to(root) if str(f).startswith(str(root)) else f}")
    print(f"[settled] 结算游标已更新 → {state_path}")
    print("接着跑 python3 scripts/trace_entry_activity.py --apply 汇总本轮诊断，"
          "再跑 python3 scripts/build_entry_activity.py 重建生成物。")
    return 0


def audit(traces_dir: Path, state_path: Path, root: Path) -> int:
    """只读复核：游标说「已结算」的事件，记录里看得见效果吗？

    为什么需要：游标推进与落地是两件事，此前只记前者——一旦落地没发生，这笔证据永久不再重试，
    而任何读数都看不出来（VLLM-ASC-12430 的自证就是这样丢的）。本命令把两者对上：对每个已结算
    session 的每条 feedback 事件，检查记录源文件里有没有对应的计数，或搬运行有没有带上它。

    强度如实标注：这是**弱信号**（检查「有没有」而非「几条」）——同一 case 的计数可能来自
    另一台机器的结算，故 `resolved ≥ 1` 不能证明本 session 的这笔一定落过；但「完全没有痕迹」
    足以说明这笔大概没落。v1 游标迁入的 session 同样适用（它们的落地情况本就未知）。
    """
    state, _ = load_cursors(state_path)
    settled = state.get("_trace_feedback") or {}
    if not settled:
        print("settle --audit：游标为空（尚未结算过任何 session）——无可复核项")
        return 0

    rows, _problems = ea.read_source(root)
    baseline = {str(r.get("id")) for r in rows if r.get("kind") == "baseline"}
    landed = {}
    for r in rows:
        if r.get("kind") != "case":
            continue
        cur = landed.setdefault(str(r.get("id")), {"resolved": 0, "misdiagnosed": 0, "self_resolved": 0})
        for k in cur:
            cur[k] += int(r.get(k, 0) or 0)
    # 游标里记的落地去向也算一处痕迹：记录行写在**执行结算的那台机器**的源文件里，
    # 跨机复核时它看不到那份文件，游标里的 landed 是唯一的凭据。
    from_cursor = _case_rows_from_cursor(settled)

    bad, checked, no_trace = [], 0, []
    kb_root = Path(root) / "knowledge"
    for sid in sorted(settled):
        tf = traces_dir / f"{sid}.yaml"
        if not tf.exists():
            no_trace.append(sid)
            continue
        try:
            st = yaml.safe_load(tf.read_text(encoding="utf-8")) or {}
        except Exception as e:
            bad.append(f"{sid}: trace 解析失败（{e}）——无法复核")
            continue
        latest_by_case = {}
        for ev in (st.get("trace") or []):
            if ev.get("action") != "feedback":
                continue
            out = ev.get("outcome")
            is_withdraw = out == FEEDBACK_PENDING and str(ev.get("source") or "") == SOURCE_PANEL_RETRACT
            if out not in FEEDBACK_OUTCOMES and not is_withdraw:
                continue
            cid = ev.get("case")
            if not cid:
                bad.append(f"{sid} → (缺 case 字段): 游标已结算，但事件没写 case（无法复核）")
                continue
            latest_by_case[str(cid)] = out   # 最后结论为准（含撤回为 pending）
        for cid, outcome in latest_by_case.items():
            checked += 1
            if cid in baseline or outcome not in FEEDBACK_OUTCOMES:
                continue       # 最后结论是 pending（已撤回）：记录应为零计数，无需核对
            seen = landed.get(cid) or from_cursor.get(cid)
            want_self = False
            tgt = _find_case(kb_root, cid)
            if tgt and outcome == "resolved":
                want_self = is_self_settle(tgt[1], cid, sid, traces_dir)
            if want_self:
                if not (seen and seen.get("self_resolved")):
                    bad.append(f"{sid} → {cid}: 自证未落地——记录里没有 self_resolved 计数")
            elif outcome == "resolved":
                if not (seen and seen.get("resolved")):
                    bad.append(f"{sid} → {cid}: resolved 未落地——记录里没有 resolved 计数")
            elif not (seen and seen.get("misdiagnosed")):
                bad.append(f"{sid} → {cid}: {outcome} 未落地——记录里没有 misdiagnosed 计数")

    print(f"settle --audit：复核 {len(settled)} 个已结算 session、{checked} 条 feedback 事件"
          f"（弱信号口径：查「有没有痕迹」，不查条数——同一 case 的痕迹可能来自另一台机器）")
    if no_trace:
        print(f"  · {len(no_trace)} 个 session 的本机无 trace 文件（跨机结算或 trace 已清理）——无法复核："
              + "、".join(no_trace[:5]) + ("…" if len(no_trace) > 5 else ""))
    if bad:
        print(f"settle --audit：{len(bad)} 处「游标已结算但记录无对应计数」——这些证据需要重跑结算：")
        for b in bad:
            print(f"  - {b}")
        print("  处置：删掉该 session 在游标里的条目（或把 applied 清空）后重跑本脚本（--apply）")
        return 1
    print("settle --audit：无「已结算但无效果」的条目")
    return 0


def main():
    ap = argparse.ArgumentParser(
        description="把 traces 的 feedback 事件结算成条目使用记录的计数行")
    default_state, where = resolve_default_state(Path.cwd())
    ap.add_argument("--state", default=str(default_state),
                    help=f"结算游标文件（默认落登记的共享运行时件：{default_state}；{where}）")
    ap.add_argument("--migrate-from", default="ingest-state.json",
                    help="游标文件不存在时，从这里迁移既有游标（默认 ingest-state.json）")
    ap.add_argument("--apply", action="store_true", help="追加进记录源文件（默认 dry-run）")
    ap.add_argument("--audit", action="store_true",
                    help="只读复核：游标已结算的事件在记录里有没有痕迹（不改任何文件）")
    ap.add_argument("--root", default=None, help="检出根（默认：脚本上两级）")
    ap.add_argument("--traces-dir", default=None, help="显式指定 traces/（默认解析到主检出）")
    ap.add_argument("--run", default=None, help="本次运行的标识（默认取当前时间）")
    args = ap.parse_args()

    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[1]
    traces = Path(args.traces_dir).resolve() if args.traces_dir else resolve_traces(root)
    if args.audit:
        raise SystemExit(audit(traces, Path(args.state), root))
    raise SystemExit(settle(traces, Path(args.state), args.apply, root,
                            kb_root=root / "knowledge",
                            migrate_from=Path(args.migrate_from), run=args.run))


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
