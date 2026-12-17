#!/usr/bin/env python3
"""trace_offload_store.py —— Trace 外置模式（issue #794）的确定性写入器。

职责：
  * 按 plan 把会话派生的 trace[]、facts、gaps 与元数据写入 traces/<slug>.yaml；
  * 原样保留状态、摘要、反馈、沉淀等工作流字段，以及面板 / 报告字段；
  * 同会话一把写锁、临时文件整体替换、标记本写入器生产的 trace；
  * 把主代理判断触发的状态变化只应用一次（offload_applied_notes）；
  * 报告任务的结构化结果写回（apply-report）与失败状态（report-fail）。

不调用模型，不判断语义。用法：
  python3 trace_offload_store.py apply --root <repo> --plan <plan.json>
  python3 trace_offload_store.py apply-report --root <repo> --plan <plan.json>
  python3 trace_offload_store.py report-fail --root <repo> --plan <plan.json>
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

SCHEMA = "ascend-sleuth-trace/2"
PRODUCER = "dsh-sleuth-trace-offload"
LOCK_WAIT_SEC = 20.0
LOCK_STALE_SEC = 120.0
PANEL_FIELDS = ("incident_env", "incident_timeline", "failure_process", "upstream_timeline")
HEADER_KEYS = (
    "session_id", "harness_session", "model", "created_at", "updated_at", "ended_at",
    "trace_schema", "trace_producer", "current_step", "facts", "gaps", "trace",
    "offload_session_seq", "offload_substantive_seq", "offload_scope",
    "offload_report_requested", "offload_report_requested_seq",
    "report_mode", "report_status", "report_basis_seq", "report_basis_version", "report_new_records",
    "offload_applied_notes", "offload_applied_reports",
)
DEFAULT_DOC = {
    "status": "in_progress",
    "current_step": 0,
    "summary": "",
    "created_at": "",
    "updated_at": "",
    "ended_at": "",
    "report_file": "",
    "report_mode": "",
    "report_status": "",
    "report_started_at": "",
    "report_basis_seq": None,
    "report_basis_version": "",
    "report_error": "",
    "severity": "",
    "fix_emitted": None,
    "stop_reason": "",
    "resolved_at": "",
    "detected_framework": "",
    "detected_platform": "",
    "detected_category": "",
    "domain": "",
    "layer": "",
    "workload_type": "",
    "workload_type_source": "",
    "external_evidence": "",
    "feedback": {"case": "", "outcome": "", "confirmed_at": ""},
    "feedback_pending_since": "",
    "last_action": "",
    "excluded_cases": [],
    "cases_used": [],
    "active_case": None,
    "sedimented": {"state": "none", "case_id": "", "inbox_path": ""},
    "sediment_candidates": [],
    "reports": [],
    "reviews": [],
    "revisions": [],
    "transitions": [],
    "ending": None,
    "gaps": [],
    "trace": [],
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _date_from_ts(ts) -> str:
    try:
        v = float(ts)
        if v > 1e12:
            v /= 1000.0
        return datetime.fromtimestamp(v).strftime("%Y-%m-%d")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d")


def _load_yaml(path: Path) -> dict:
    if not path.is_file():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    return doc if isinstance(doc, dict) else {}


def _dump_yaml(doc: dict) -> str:
    return yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, default_flow_style=False)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}.{time.time_ns()}")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _lock_path(root: Path, stem: str) -> Path:
    d = root / "traces" / ".offload-locks"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{stem}.lock"


def _acquire_lock(lock: Path) -> None:
    deadline = time.time() + LOCK_WAIT_SEC
    while True:
        try:
            os.mkdir(lock)
            (lock / "pid").write_text(str(os.getpid()), encoding="utf-8")
            return
        except FileExistsError:
            try:
                age = time.time() - lock.stat().st_mtime
                if age > LOCK_STALE_SEC:
                    os.rmdir(lock) if not any(lock.iterdir()) else _rmtree_small(lock)
                    continue
            except FileNotFoundError:
                continue
            if time.time() > deadline:
                raise TimeoutError(f"trace write lock timeout: {lock}")
            time.sleep(0.02)


def _rmtree_small(d: Path) -> None:
    for p in d.iterdir():
        if p.is_file():
            p.unlink(missing_ok=True)
    try:
        d.rmdir()
    except OSError:
        pass


def _release_lock(lock: Path) -> None:
    _rmtree_small(lock)


def _filename_from_plan(plan: dict) -> str:
    name = str(plan.get("filename") or "").strip()
    if not name or "/" in name or "\\" in name or name.startswith(".") or not name.endswith(".yaml"):
        raise ValueError("plan.filename 必须是不含路径的 .yaml 文件名")
    return name


def _find_existing(root: Path, harness_session: str, filename: str):
    """返回 (path, conflict)。同会话已有 trace 时优先沿用它的文件名。"""
    traces = root / "traces"
    preferred = traces / filename
    if preferred.is_file():
        doc = _load_yaml(preferred)
        marker = doc.get("trace_producer")
        if not marker or str(doc.get("harness_session") or "") != harness_session:
            return preferred, "目标 Trace 已存在且不是由本插件生成，未覆盖"
        return preferred, ""
    if harness_session:
        try:
            for p in sorted(traces.glob("*.yaml")):
                if p.name.startswith("."):
                    continue
                try:
                    doc = _load_yaml(p)
                except Exception:
                    continue
                if str(doc.get("harness_session") or "") == harness_session:
                    if not doc.get("trace_producer"):
                        return p, "该会话已有 Trace 且不是由本插件生成，未覆盖"
                    return p, ""
        except FileNotFoundError:
            pass
    return preferred, ""


def _find_resume_target(root: Path, resume_from: str):
    """把一个续接会话指向已有的诊断 trace（按 session_id 或文件名）。"""
    name = str(resume_from or "").strip()
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return None
    traces = root / "traces"
    for candidate in (traces / name, traces / (name if name.endswith(".yaml") else name + ".yaml")):
        if candidate.is_file():
            return candidate
    try:
        paths = sorted(traces.glob("*.yaml"))
    except FileNotFoundError:
        return None
    for p in paths:
        if p.name.startswith("."):
            continue
        try:
            doc = _load_yaml(p)
        except Exception:
            continue
        if str(doc.get("session_id") or "") == name:
            return p
    return None


def _set_transition(doc: dict, tr: dict, note: dict) -> None:
    if not isinstance(tr, dict):
        return
    prev = str(doc.get("status") or "in_progress")
    to = str(tr.get("to") or "").strip()
    if not to:
        return
    at = _now_iso()
    doc["status"] = to
    if to in ("resolved", "escalated", "archived"):
        if to == "resolved":
            doc["resolved_at"] = _date_from_ts(note.get("ts"))
        if not doc.get("ended_at"):
            doc["ended_at"] = at
    if "kind" in tr and tr["kind"] is not None:
        ending = doc.get("ending") if isinstance(doc.get("ending"), dict) else {}
        ending["kind"] = str(tr["kind"])
        for k in ("handed_to", "duplicate_of", "note"):
            if k in tr:
                ending[k] = tr[k] or ""
        doc["ending"] = ending
    for k in ("severity", "fix_emitted", "stop_reason", "note"):
        if k in tr:
            doc[k] = tr[k]
    if tr.get("note"):
        doc["last_note"] = tr["note"]
    transitions = doc.get("transitions")
    if not isinstance(transitions, list):
        transitions = []
    transitions.append({
        "action": "note-transition",
        "at": at,
        "by": "trace_note",
        "from": prev,
        "to": to,
        "note": tr.get("note") or "",
        "ending": doc.get("ending"),
        "source": "trace_note",
    })
    doc["transitions"] = transitions[-30:]


def _apply_note_effect(doc: dict, note: dict) -> None:
    args = note.get("args") if isinstance(note.get("args"), dict) else {}
    action = str(args.get("action") or note.get("action") or "")
    ts = note.get("ts")
    note_summary = str(args.get("summary") or "").strip()
    if note_summary:
        doc["summary"] = str(args["summary"])
    if args.get("last_action") is not None:
        doc["last_action"] = str(args.get("last_action") or "")
    if isinstance(args.get("excluded_cases"), list):
        seen = [str(x) for x in (doc.get("excluded_cases") or []) if x is not None]
        for x in args["excluded_cases"]:
            v = str(x).strip() if not isinstance(x, dict) else str(x.get("id") or x.get("case") or "").strip()
            if v and v not in seen:
                seen.append(v)
        doc["excluded_cases"] = seen
    if isinstance(args.get("cases_used"), list):
        merged = [dict(x) for x in (doc.get("cases_used") or [])
                  if isinstance(x, dict) and str(x.get("id") or "").strip()]
        for x in args["cases_used"]:
            if not isinstance(x, dict):
                continue
            cid = str(x.get("id") or "").strip()
            state = str(x.get("compat_state") or "").strip()
            if not cid or state not in ("match", "mismatch", "unknown"):
                continue
            prev = next((m for m in merged if str(m.get("id") or "").strip() == cid), None)
            fields = x.get("used_fields")
            cleaned = [str(f).strip() for f in fields if isinstance(f, str) and f.strip()] \
                if isinstance(fields, list) else []
            if not cleaned and isinstance(prev, dict):
                cleaned = [str(f).strip() for f in (prev.get("used_fields") or [])
                           if isinstance(f, str) and f.strip()]
            entry = {"id": cid, "compat_state": state, "used_fields": cleaned}
            merged = [m for m in merged if str(m.get("id") or "").strip() != cid]
            merged.append(entry)
        doc["cases_used"] = merged
    if isinstance(args.get("sediment_candidates"), list):
        doc["sediment_candidates"] = [c for c in args["sediment_candidates"] if isinstance(c, dict)]
    if action == "feedback":
        fb = doc.get("feedback") if isinstance(doc.get("feedback"), dict) else {}
        out = str(args.get("outcome") or "").strip()
        if out:
            fb["outcome"] = out
            if out == "pending":
                doc["feedback_pending_since"] = str(fb.get("confirmed_at") or "") or _now_iso()
            else:
                fb["confirmed_at"] = _date_from_ts(ts)
                doc["feedback_pending_since"] = ""
        if str(args.get("case") or "").strip():
            fb["case"] = str(args["case"]).strip()
        doc["feedback"] = fb
    if action == "hit" and str(args.get("case") or "").strip():
        doc["active_case"] = str(args["case"]).strip()
    for k in ("detected_framework", "detected_platform", "detected_category", "domain",
              "layer", "workload_type", "workload_type_source"):
        if args.get(k) is not None and str(args.get(k)).strip():
            doc[k] = args[k]
    if str(args.get("scope") or "").strip():
        doc["offload_scope"] = str(args["scope"]).strip()
    if args.get("report_requested") is True or args.get("report") is True:
        doc["offload_report_requested"] = True
        if note.get("seq") is not None:
            doc["offload_report_requested_seq"] = note.get("seq")
    if isinstance(args.get("transition"), dict):
        tr = args["transition"]
        if not note_summary and str(tr.get("summary") or "").strip():
            # 旧入口的兜底：只有本条 note 没写 summary 时才让 transition.summary 写顶层。
            doc["summary"] = tr["summary"]
        _set_transition(doc, tr, note)
    if args.get("missing") is not None:
        doc["evidence_missing"] = str(args.get("missing") or "")
        # 面板的「还缺什么」读 user 事件的 evidence.missing；把主代理声明的缺口挂到最近一条 user 事件上。
        for ev in reversed(doc.get("trace") or []):
            if isinstance(ev, dict) and ev.get("role") == "user":
                evd = ev.get("evidence") if isinstance(ev.get("evidence"), dict) else {}
                evd["missing"] = str(args.get("missing") or "")
                ev["evidence"] = evd
                break


def _base_doc() -> dict:
    doc = json.loads(json.dumps(DEFAULT_DOC))
    doc["trace_schema"] = SCHEMA
    doc["trace_producer"] = PRODUCER
    return doc


def _summary(doc: dict, path: Path, created: bool, conflict: str = "") -> dict:
    return {
        "ok": not conflict,
        "code": "E_MANUAL_TRACE" if conflict else "",
        "message": conflict,
        "path": str(path),
        "filename": path.name,
        "created": created,
        "report_mode": str(doc.get("report_mode") or ""),
        "report_status": str(doc.get("report_status") or ""),
        "report_started_at": str(doc.get("report_started_at") or ""),
        "report_basis_seq": doc.get("report_basis_seq"),
        "report_file": str(doc.get("report_file") or ""),
        "scope": str(doc.get("offload_scope") or ""),
        "report_requested": bool(doc.get("offload_report_requested")),
        "substantive_seq": doc.get("offload_substantive_seq") or 0,
        "session_seq": doc.get("offload_session_seq") or 0,
        "resume_offset": int(doc.get("offload_seq_offset") or 0),
        "report_new_records": doc.get("report_new_records") or 0,
        "summary": str(doc.get("summary") or ""),
        "current_step": doc.get("current_step"),
        "facts_count": doc.get("facts_count") or 0,
        "facts_file": str(doc.get("facts_file") or ""),
        "panel_fields": {k: doc.get(k) for k in PANEL_FIELDS if doc.get(k) not in (None, "", [], {})},
    }


def do_apply(root: Path, plan: dict) -> dict:
    filename = _filename_from_plan(plan)
    if plan.get("deferred_resume"):
        return {"ok": False, "code": "E_DEFERRED_RESUME",
                "message": "resume 目标尚未确认，等待 trace_note 回执后再写入"}
    header_in = plan.get("header") if isinstance(plan.get("header"), dict) else {}
    harness = str(header_in.get("harness_session") or "")
    resume_from = str(plan.get("resume_from") or "").strip()
    if resume_from:
        path = _find_resume_target(root, resume_from)
        if path is None or not path.is_file():
            return {"ok": False, "code": "E_RESUME_TARGET_NOT_FOUND",
                    "message": f"未找到要续接的 trace：{resume_from}"}
        conflict = ""
    else:
        path, conflict = _find_existing(root, harness, filename)
    if conflict:
        return _summary({}, path, False, conflict)
    stem = path.name[:-5]
    lock = _lock_path(root, stem)
    _acquire_lock(lock)
    try:
        existing = _load_yaml(path)
        created = not path.is_file()
        doc = existing if existing else _base_doc()
        if existing and not doc.get("trace_producer") and not resume_from:
            return _summary(doc, path, False, "目标 Trace 已存在且不是由本插件生成，未覆盖")
        if created:
            doc["trace_producer"] = PRODUCER
            doc["trace_schema"] = SCHEMA

        # Values that must survive a resume write. Top-level session identity and
        # created_at belong to the original diagnosis, not to the resuming session.
        resume_meta = None
        if resume_from:
            original_trace = list(existing.get("trace") or []) if isinstance(existing, dict) else []
            resume_meta = {
                "trace": original_trace,
                "session_id": existing.get("session_id") if isinstance(existing, dict) else None,
                "harness_session": existing.get("harness_session") if isinstance(existing, dict) else None,
                "created_at": existing.get("created_at") if isinstance(existing, dict) else None,
                "model": existing.get("model") if isinstance(existing, dict) else None,
                "scope": existing.get("offload_scope") if isinstance(existing, dict) else None,
            }
            prior_resume_session = str(doc.get("offload_resume_session") or "")
            if prior_resume_session == harness:
                offset = int(doc.get("offload_seq_offset") or 0)
            else:
                offset = int(doc.get("offload_session_seq") or 0)
            raw_session_seq = int(header_in.get("offload_session_seq") or 0)
            raw_substantive = int(header_in.get("offload_substantive_seq") or 0)
        else:
            offset = 0

        # Preserve report events previously appended by the writer while rebuilding trace[].
        old_report_events = []
        for ev in (existing.get("trace") if isinstance(existing.get("trace"), list) else []):
            if isinstance(ev, dict) and ev.get("action") == "report" and ev.get("source") == "background_report":
                old_report_events.append(ev)
        # Session-derived header keys come from the plan. Raw fact excerpts live in a
        # hidden sidecar so the main trace YAML stays near manual-trace size for panels.
        facts_for_file = header_in.get("facts") if isinstance(header_in.get("facts"), list) else []
        for k, v in header_in.items():
            if k == "facts":
                continue
            if k in HEADER_KEYS or k.startswith("detected_") or k.startswith("offload_"):
                doc[k] = v
        doc.pop("facts", None)
        doc["trace_schema"] = SCHEMA
        doc["trace_producer"] = PRODUCER

        added_count = 0
        if resume_meta is not None:
            # Keep the original diagnosis identity; new events are appended and
            # event-level harness_session on the resume event points at this session.
            if resume_meta["session_id"] not in (None, ""):
                doc["session_id"] = resume_meta["session_id"]
            if resume_meta["harness_session"] not in (None, ""):
                doc["harness_session"] = resume_meta["harness_session"]
            if resume_meta["created_at"] not in (None, ""):
                doc["created_at"] = resume_meta["created_at"]
            if resume_meta["model"] not in (None, ""):
                doc["model"] = resume_meta["model"]
            if not str(header_in.get("offload_scope") or "").strip() and resume_meta["scope"]:
                doc["offload_scope"] = resume_meta["scope"]
            doc["offload_seq_offset"] = offset
            doc["offload_resume_session"] = harness
            doc["offload_session_seq"] = offset + raw_session_seq
            doc["offload_substantive_seq"] = offset + raw_substantive
            merged = list(resume_meta["trace"])
            seen_note_ids = {str(e.get("note_id")) for e in merged if isinstance(e, dict) and e.get("note_id")}
            seen_users = {json.dumps(e, ensure_ascii=False, sort_keys=True)
                          for e in merged if isinstance(e, dict) and e.get("role") == "user"}
            for ev in (header_in.get("trace") or []):
                if not isinstance(ev, dict):
                    continue
                if ev.get("note_id"):
                    nid = str(ev.get("note_id"))
                    if nid in seen_note_ids:
                        continue
                    seen_note_ids.add(nid)
                elif ev.get("role") == "user":
                    sig = json.dumps(ev, ensure_ascii=False, sort_keys=True)
                    if sig in seen_users:
                        continue
                    seen_users.add(sig)
                merged.append(ev)
                added_count += 1
            doc["trace"] = merged
        else:
            doc["trace"] = list(header_in.get("trace") or []) + old_report_events

        facts_rel = f".offload/{stem}.facts.jsonl"
        facts_path = root / "traces" / facts_rel
        facts_path.parent.mkdir(parents=True, exist_ok=True)
        facts_tmp = facts_path.with_name(f".{facts_path.name}.tmp.{os.getpid()}.{time.time_ns()}")
        with facts_tmp.open("w", encoding="utf-8", newline="\n") as fh:
            for fact in facts_for_file:
                fh.write(json.dumps(fact, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(facts_tmp, facts_path)
        doc["facts_file"] = facts_rel
        doc["facts_count"] = len(facts_for_file)
        # Defaults for new docs (never overwrite existing workflow fields).
        for k, v in DEFAULT_DOC.items():
            if k not in doc:
                doc[k] = json.loads(json.dumps(v))
        applied = doc.get("offload_applied_notes")
        if not isinstance(applied, list):
            applied = []
        applied_set = {str(x) for x in applied}
        notes = plan.get("notes") if isinstance(plan.get("notes"), list) else []
        notes.sort(key=lambda n: (n.get("seq") if isinstance(n.get("seq"), (int, float)) else 0, str(n.get("id") or "")))
        for note in notes:
            if not isinstance(note, dict):
                continue
            nid = str(note.get("id") or "").strip()
            if not nid or nid in applied_set:
                continue
            _apply_note_effect(doc, note)
            applied_set.add(nid)
            applied.append(nid)
        doc["offload_applied_notes"] = applied
        # Report staleness: report's own event does not count; compare substantive seq.
        sub = int(doc.get("offload_substantive_seq") or 0)
        basis_raw = doc.get("report_basis_seq")
        basis = None
        if basis_raw is not None and str(basis_raw).strip() != "":
            try:
                basis = int(basis_raw)
            except (TypeError, ValueError):
                basis = None
        if doc.get("report_file") and (basis is None or sub > basis):
            # 报告任务运行中仍显示 running；任务结束后按依据版本是否落后落 ok / stale。
            if str(doc.get("report_status") or "") not in ("failed", "running"):
                doc["report_status"] = "stale"
            # 依据版本号就是会话事件序号，差值即依据版本之后新增的会话记录数；basis 缺失时不知道依据版本，记 0。
            doc["report_new_records"] = max(sub - basis, 0) if basis is not None else 0
        _atomic_write(path, _dump_yaml(doc))
        return _summary(doc, path, created)
    finally:
        _release_lock(lock)

def _find_by_plan(root: Path, plan: dict) -> Path:
    filename = _filename_from_plan(plan)
    path = root / "traces" / filename
    if path.is_file():
        return path
    harness = str(plan.get("harness_session") or "")
    if harness:
        for p in sorted((root / "traces").glob("*.yaml")):
            if p.name.startswith("."):
                continue
            try:
                doc = _load_yaml(p)
            except Exception:
                continue
            if str(doc.get("harness_session") or "") == harness:
                return p
    return path


def _find_for_harness(root: Path, harness: str, filename: str = "") -> Path:
    if filename:
        p = root / "traces" / filename
        if p.is_file():
            return p
    for p in sorted((root / "traces").glob("*.yaml")):
        if p.name.startswith("."):
            continue
        try:
            doc = _load_yaml(p)
        except Exception:
            continue
        if str(doc.get("harness_session") or "") == harness:
            return p
    return root / "traces" / filename if filename else Path()


def do_apply_report(root: Path, plan: dict) -> dict:
    update = plan.get("report_update") if isinstance(plan.get("report_update"), dict) else {}
    filename = _filename_from_plan(plan) if plan.get("filename") else ""
    path = _find_for_harness(root, str(plan.get("harness_session") or ""), filename)
    if not path or not path.is_file():
        return {"ok": False, "code": "E_NOT_FOUND", "message": "未找到目标 Trace"}
    lock = _lock_path(root, path.name[:-5])
    _acquire_lock(lock)
    try:
        doc = _load_yaml(path)
        if not doc.get("trace_producer"):
            return _summary(doc, path, False, "目标 Trace 已存在且不是由本插件生成，未覆盖")
        fields = update.get("panel_fields") if isinstance(update.get("panel_fields"), dict) else {}
        changes = []
        for key in PANEL_FIELDS:
            if key not in fields:
                continue
            before = doc.get(key)
            after = fields.get(key)
            if before != after:
                doc[key] = after
                changes.append({"target": key, "before": before, "after": after})
        if changes:
            revisions = doc.get("revisions") if isinstance(doc.get("revisions"), list) else []
            revisions.append({
                "at": _now_iso(),
                "by": "background_report",
                "kind": "report_revision",
                "changes": changes,
                "reason": f"后台报告修订，依据会话事件到 #{update.get('basis_seq')}",
            })
            doc["revisions"] = revisions[-30:]
        report_file = str(update.get("report_file") or doc.get("report_file") or "")
        basis_seq = update.get("basis_seq")
        basis_version = str(update.get("basis_version") or "")
        if report_file:
            doc["report_file"] = report_file
        sub = int(doc.get("offload_substantive_seq") or 0)
        behind = basis_seq is not None and sub > int(basis_seq or 0)
        doc["report_status"] = "stale" if behind else "ok"
        doc["report_basis_seq"] = basis_seq
        doc["report_basis_version"] = basis_version
        doc["report_error"] = ""
        doc["report_new_records"] = max(sub - int(basis_seq or 0), 0) if behind else 0
        applied_reports = doc.get("offload_applied_reports")
        if not isinstance(applied_reports, list):
            applied_reports = []
        rid = str(update.get("report_event_id") or f"report@{basis_seq}")
        if rid not in applied_reports:
            trace = doc.get("trace") if isinstance(doc.get("trace"), list) else []
            trace.append({
                "role": "agent",
                "step": int(doc.get("current_step") or 0),
                "ts": int(time.time() * 1000),
                "action": "report",
                "report_file": report_file,
                "output": str(update.get("event_output") or f"后台生成报告，依据事件到 #{basis_seq}"),
                "reason": "全路收尾后由后台报告任务生成",
                "source": "background_report",
                "basis_seq": basis_seq,
                "basis_version": basis_version,
            })
            doc["trace"] = trace
            applied_reports.append(rid)
        doc["offload_applied_reports"] = applied_reports
        _atomic_write(path, _dump_yaml(doc))
        return _summary(doc, path, False)
    finally:
        _release_lock(lock)


def do_report_fail(root: Path, plan: dict) -> dict:
    filename = _filename_from_plan(plan) if plan.get("filename") else ""
    path = _find_for_harness(root, str(plan.get("harness_session") or ""), filename)
    if not path or not path.is_file():
        return {"ok": False, "code": "E_NOT_FOUND", "message": "未找到目标 Trace"}
    lock = _lock_path(root, path.name[:-5])
    _acquire_lock(lock)
    try:
        doc = _load_yaml(path)
        if not doc.get("trace_producer"):
            return _summary(doc, path, False, "目标 Trace 已存在且不是由本插件生成，未覆盖")
        doc["report_status"] = "failed"
        doc["report_error"] = str(plan.get("error") or "")[:800]
        doc["report_failed_basis_seq"] = plan.get("basis_seq")
        _atomic_write(path, _dump_yaml(doc))
        return _summary(doc, path, False)
    finally:
        _release_lock(lock)


def do_report_start(root: Path, plan: dict) -> dict:
    """报告任务开始时把状态置为 running，并记下开始时间。"""
    filename = _filename_from_plan(plan) if plan.get("filename") else ""
    path = _find_for_harness(root, str(plan.get("harness_session") or ""), filename)
    if not path or not path.is_file():
        return {"ok": False, "code": "E_NOT_FOUND", "message": "未找到目标 Trace"}
    lock = _lock_path(root, path.name[:-5])
    _acquire_lock(lock)
    try:
        doc = _load_yaml(path)
        if not doc.get("trace_producer"):
            return _summary(doc, path, False, "目标 Trace 已存在且不是由本插件生成，未覆盖")
        doc["report_status"] = "running"
        doc["report_started_at"] = _now_iso()
        doc["report_error"] = ""
        _atomic_write(path, _dump_yaml(doc))
        return _summary(doc, path, False)
    finally:
        _release_lock(lock)


def _emit_json(out: dict) -> None:
    """输出 UTF-8 JSON，不依赖宿主是否传入 PYTHONIOENCODING。

    Windows 中文控制台/管道的默认编码是 GBK，``ensure_ascii=False`` 的输出
    里一旦有 ↔、emoji 等字符，``print`` 就会抛 UnicodeEncodeError，报告
    写回已经落盘，插件却只能拿到子进程失败。
    """
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError, ValueError):
        pass
    text = json.dumps(out, ensure_ascii=False)
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        text.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        # 流不能改编码时退回 ASCII 转义，JSON 语义不变
        text = json.dumps(out, ensure_ascii=True)
    print(text)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["apply", "apply-report", "report-fail", "report-start"])
    ap.add_argument("--root", required=True)
    ap.add_argument("--plan", required=True, help="plan JSON 文件路径（- 为 stdin）")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    if args.plan == "-":
        plan = json.load(sys.stdin)
    else:
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    try:
        if args.cmd == "apply":
            out = do_apply(root, plan)
        elif args.cmd == "apply-report":
            out = do_apply_report(root, plan)
        elif args.cmd == "report-start":
            out = do_report_start(root, plan)
        else:
            out = do_report_fail(root, plan)
    except Exception as exc:  # noqa: BLE001
        out = {"ok": False, "code": "E_IO", "message": str(exc)}
    _emit_json(out)
    return 0 if out.get("ok") else 0


if __name__ == "__main__":
    raise SystemExit(main())
