#!/usr/bin/env python3
"""dsh-sleuth-trace-offload/py/trace_offload_apply.py

唯一直接对接 ascend-sleuth 写入入口的 helper：
- digest --harness-session <id> : 读取已有 trace 的紧凑摘要（含 maxTs 与可写字段现值）
- apply --patch-file <json>    : 校验补丁并确定性落盘（trace_begin --no-sync / 证据 / trace[] 追加 / trace_transition）

退出码约定：
- 0: 成功
- 2: 补丁校验失败（errors[] 非空，不改动任何文件）或缺建单信息（E_NO_TRACE）
- 3: sleuth 契约漂移（import 失败或预期符号缺失）
- 4: IO 或其它运行期错误
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

EVIDENCE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
SLUG_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-[A-Za-z0-9._-]+$")

WORKLOAD_TYPES = ("training", "inference", "unknown")
WORKLOAD_SOURCES = ("evidence", "user", "framework", "unknown")
REF_PURPOSES = ("collect", "signature", "background", "fix", "procedure", "cross_domain")
REF_OUTCOMES = ("hit", "miss", "skipped")
SOURCE_ANALYSIS_VERIFY = ("hit", "miss", "skipped")
TRANSITION_STATUSES = ("resolved", "escalated", "archived", "in_progress")
TERMINAL_STATUSES = ("resolved", "escalated", "archived")
STOP_REASONS = (
    "resolved_confirmed",
    "halted_ask_user",
    "budget_exhausted",
    "escalated_tier3",
    "abandoned",
    "closed_by_user",
    "unknown",
)
SEVERITIES = ("benign", "service-affecting", "data-loss-risk")
ENDING_KINDS = (
    "root_cause",
    "workaround",
    "handed_off",
    "not_reproducible",
    "duplicate",
    "no_diagnosis",
    "withdrawn",
)
FEEDBACK_OUTCOMES = ("pending", "resolved", "not_resolved", "partial")
SEDIMENTED_STATES = ("none", "submitted", "knowledge", "archived")
DEFAULT_EXTERNAL_CAPABILITIES = ("versioned-code", "upstream-fix", "manual-doc", "image-to-text")
DEFAULT_EXTERNAL_REASONS = ("probe-failed", "not-configured", "not-applicable", "not-needed")


def emit(payload: dict, code: int = 0) -> int:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return code


def now_iso() -> str:
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


class ContractDriftError(Exception):
    pass


def load_sleuth_contract(root: Path) -> dict:
    scripts_dir = root / "scripts"
    if not scripts_dir.is_dir():
        raise ContractDriftError(f"缺少 scripts 目录：{scripts_dir}")
    scripts_str = str(scripts_dir)
    if scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)

    requirements = [
        ("exec_log_path", ("resolve_traces", "log_lock")),
        ("trace_transition", ("top_level_spans", "put_block", "scalar_block", "block_mapping")),
        ("_trace_content", ("WRITABLE_FIELDS", "REVISION_KINDS", "validate_field", "to_jsonable")),
        ("trace_metrics", ("KNOWN_ACTIONS", "KNOWN_CAPABILITIES", "KNOWN_OUTCOMES", "KNOWN_EXTERNAL_REASONS", "KNOWN_STOP_REASONS")),
        ("_yaml", ("load_text",)),
    ]
    loaded: dict = {}
    for mod_name, symbols in requirements:
        try:
            mod = __import__(mod_name, fromlist=list(symbols))
        except Exception as exc:
            raise ContractDriftError(f"无法导入 {mod_name}：{exc}") from exc
        for sym in symbols:
            if not hasattr(mod, sym):
                raise ContractDriftError(f"{mod_name} 缺少预期符号 {sym}")
            loaded[sym] = getattr(mod, sym)
    try:
        ts_mod = __import__("_trace_state", fromlist=["load_vocab"])
        loaded["vocab"] = ts_mod.load_vocab(root)
    except Exception:
        loaded["vocab"] = None
    return loaded


def find_trace_by_session(traces_dir: Path, session_id: str, load_text) -> tuple[Path, str, dict] | None:
    if not traces_dir.is_dir() or not session_id:
        return None
    for yaml_path in sorted(traces_dir.glob("*.yaml")):
        try:
            text = yaml_path.read_text(encoding="utf-8")
            doc = load_text(text)
        except Exception:
            continue
        if not isinstance(doc, dict):
            continue
        if str(doc.get("harness_session") or "").strip() == session_id:
            return yaml_path, text, doc
    return None


def cmd_digest(root: Path, traces_dir: Path, session_id: str, contract: dict) -> int:
    load_text = contract["load_text"]
    writable_fields = contract["WRITABLE_FIELDS"]
    to_jsonable = contract["to_jsonable"]

    found = find_trace_by_session(traces_dir, session_id, load_text)
    if not found:
        return emit({"ok": True, "found": False}, 0)

    yaml_path, _, doc = found
    trace = doc.get("trace") if isinstance(doc.get("trace"), list) else []
    max_ts = None
    for ev in trace:
        if not isinstance(ev, dict):
            continue
        ts_val = ev.get("ts")
        if isinstance(ts_val, int) and not isinstance(ts_val, bool):
            if max_ts is None or ts_val > max_ts:
                max_ts = ts_val

    last_events = []
    for ev in trace[-6:]:
        if not isinstance(ev, dict):
            continue
        raw_text = ev.get("output") if ev.get("role") == "agent" else ev.get("content")
        if raw_text is None:
            raw_text = ev.get("content") or ev.get("output") or ""
        last_events.append({
            "role": str(ev.get("role") or ""),
            "ts": ev.get("ts"),
            "step": ev.get("step"),
            "action": str(ev.get("action") or ""),
            "text": str(raw_text)[:160],
        })

    content = {}
    for field in writable_fields:
        if field == "summary":
            continue
        if field in doc and doc.get(field) is not None:
            content[field] = to_jsonable(doc.get(field))
        else:
            content[field] = None

    hit_cases = []
    has_judgment_event = False
    has_feedback_event = False
    for ev in trace:
        if not isinstance(ev, dict):
            continue
        act = str(ev.get("action") or "").strip()
        if act in ("quickly_check", "hit", "miss"):
            has_judgment_event = True
        if act == "hit":
            cid = str(ev.get("case") or "").strip()
            if cid:
                hit_cases.append(cid)
        if act == "feedback" and str(ev.get("outcome") or "").strip() in ("resolved", "not_resolved", "partial"):
            has_feedback_event = True

    return emit({
        "ok": True,
        "found": True,
        "traceFile": str(yaml_path),
        "slug": yaml_path.stem,
        "status": str(doc.get("status") or ""),
        "current_step": doc.get("current_step"),
        "summary": str(doc.get("summary") or "")[:600],
        "eventCount": len(trace),
        "maxTs": max_ts,
        "lastEvents": last_events,
        "hitCases": hit_cases,
        "hasHitEvent": len(hit_cases) > 0,
        "hasJudgmentEvent": has_judgment_event,
        "hasFeedbackEvent": has_feedback_event,
        "active_case": doc.get("active_case"),
        "feedback": to_jsonable(doc.get("feedback")) if isinstance(doc.get("feedback"), dict) else None,
        "sedimented": to_jsonable(doc.get("sedimented")) if isinstance(doc.get("sedimented"), dict) else None,
        "content": content,
    }, 0)


def is_valid_evidence_name(name: str) -> bool:
    if not isinstance(name, str) or not name or name in (".", ".."):
        return False
    return bool(EVIDENCE_NAME_RE.match(name))


def validate_patch(patch: object, contract: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(patch, dict):
        return ["补丁顶层必须是 JSON 对象"]

    if patch.get("version") != 1:
        errors.append(f"version 必须为 1，当前={patch.get('version')!r}")

    sid = str(patch.get("harness_session") or "").strip()
    if not sid:
        errors.append("缺少 harness_session")

    ext_ev = patch.get("external_evidence")
    if ext_ev is not None and ext_ev != "":
        if ext_ev not in ("on", "off"):
            errors.append(f"external_evidence 必须为 'on' 或 'off'，当前={ext_ev!r}")

    if patch.get("noop") is True:
        return errors

    begin = patch.get("begin")
    if begin is not None:
        if not isinstance(begin, dict):
            errors.append("begin 必须是对象或 null")
        else:
            slug = str(begin.get("slug") or "").strip()
            if not slug or not SLUG_RE.match(slug):
                errors.append(f"begin.slug 不符合 <YYYY-MM-DD>-<短名>：{slug!r}")

    evidence_files = patch.get("evidence_files")
    if evidence_files is not None:
        if not isinstance(evidence_files, list):
            errors.append("evidence_files 必须是数组")
        else:
            for idx, item in enumerate(evidence_files):
                if not isinstance(item, dict):
                    errors.append(f"evidence_files[{idx}] 必须是对象")
                    continue
                name = str(item.get("name") or "")
                if not is_valid_evidence_name(name):
                    errors.append(f"evidence_files[{idx}].name 非法：{name!r}")
                if not isinstance(item.get("text"), str):
                    errors.append(f"evidence_files[{idx}].text 必须是字符串")

    events = patch.get("events")
    if events is None:
        events = []
    elif not isinstance(events, list):
        errors.append("events 必须是数组")
        events = []

    known_actions = set(contract["KNOWN_ACTIONS"])
    for idx, ev in enumerate(events):
        where = f"events[{idx}]"
        if not isinstance(ev, dict):
            errors.append(f"{where} 必须是对象")
            continue
        role = ev.get("role")
        if role not in ("user", "agent"):
            errors.append(f"{where}.role 必须是 user 或 agent，当前={role!r}")
            continue
        step = ev.get("step")
        if not isinstance(step, int) or isinstance(step, bool) or not (1 <= step <= 6):
            errors.append(f"{where}.step 必须是 1..6 的整数，当前={step!r}")
        ts = ev.get("ts")
        if not isinstance(ts, int) or isinstance(ts, bool) or ts <= 1_000_000_000_000:
            errors.append(f"{where}.ts 必须是 > 1e12 的整数毫秒时间戳，当前={ts!r}")

        if role == "user":
            if not str(ev.get("content") or "").strip():
                errors.append(f"{where}.content 不能为空")
            evid = ev.get("evidence")
            if evid is not None:
                if not isinstance(evid, dict):
                    errors.append(f"{where}.evidence 必须是对象")
                else:
                    files = evid.get("files")
                    if files is not None:
                        if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
                            errors.append(f"{where}.evidence.files 必须是字符串数组")
        else:
            action = str(ev.get("action") or "").strip()
            if action not in known_actions:
                errors.append(f"{where}.action={action!r} 不在 KNOWN_ACTIONS 词表内")
            if not str(ev.get("output") or "").strip():
                errors.append(f"{where}.output 不能为空")
            if not str(ev.get("reason") or "").strip():
                errors.append(f"{where}.reason 不能为空")

            if action == "triage":
                if not isinstance(ev.get("routed"), list):
                    errors.append(f"{where} (triage) 必须带数组型 routed")
                if ev.get("workload_type") not in WORKLOAD_TYPES:
                    errors.append(f"{where}.workload_type 必须属于 {WORKLOAD_TYPES}，当前={ev.get('workload_type')!r}")
                if ev.get("workload_type_source") not in WORKLOAD_SOURCES:
                    errors.append(f"{where}.workload_type_source 必须属于 {WORKLOAD_SOURCES}，当前={ev.get('workload_type_source')!r}")
                if not str(ev.get("category") or "").strip():
                    errors.append(f"{where} (triage) 必须带非空 category")
            elif action == "reference_lookup":
                if ev.get("purpose") not in REF_PURPOSES:
                    errors.append(f"{where}.purpose 必须属于 {REF_PURPOSES}，当前={ev.get('purpose')!r}")
                outcome = ev.get("outcome")
                if outcome not in REF_OUTCOMES:
                    errors.append(f"{where}.outcome 必须属于 {REF_OUTCOMES}，当前={outcome!r}")
                if outcome == "skipped" and not str(ev.get("reason") or "").strip():
                    errors.append(f"{where} (reference_lookup outcome=skipped) 必须带非空 reason")
            elif action == "external_lookup":
                caps = set(contract.get("KNOWN_CAPABILITIES") or ()) or set(DEFAULT_EXTERNAL_CAPABILITIES)
                outcomes = set(contract.get("KNOWN_OUTCOMES") or ()) or set(REF_OUTCOMES)
                reasons = set(contract.get("KNOWN_EXTERNAL_REASONS") or ()) or set(DEFAULT_EXTERNAL_REASONS)
                cap = ev.get("capability")
                if cap not in caps:
                    errors.append(f"{where}.capability 必须属于 {sorted(caps)}，当前={cap!r}")
                outcome = ev.get("outcome")
                if outcome not in outcomes:
                    errors.append(f"{where}.outcome 必须属于 {sorted(outcomes)}，当前={outcome!r}")
                if outcome == "skipped" and ev.get("reason") not in reasons:
                    errors.append(f"{where} (external_lookup outcome=skipped).reason 必须属于 {sorted(reasons)}，当前={ev.get('reason')!r}")
            elif action == "source_analysis":
                verify = str(ev.get("verify") or "").strip()
                if verify not in SOURCE_ANALYSIS_VERIFY:
                    errors.append(f"{where} (source_analysis).verify 必须属于 {SOURCE_ANALYSIS_VERIFY}，当前={ev.get('verify')!r}")
                elif verify in ("hit", "miss"):
                    missing = [k for k in ("repo", "ref", "fetch_exit") if ev.get(k) is None or str(ev.get(k)).strip() == ""]
                    if missing:
                        errors.append(f"{where} (source_analysis {verify}) 缺少 {'、'.join(missing)}")
            elif action == "hit":
                if not str(ev.get("case") or "").strip():
                    errors.append(f"{where} (hit) 必须带非空 case")
            elif action in ("miss", "tier3"):
                if not str(ev.get("symptom") or "").strip() and not str(ev.get("keyword") or "").strip():
                    errors.append(f"{where} ({action}) 必须带非空 symptom 或 keyword")

    content = patch.get("content")
    if content is not None:
        if not isinstance(content, dict):
            errors.append("content 必须是对象或 null")
        else:
            writable_fields = set(contract["WRITABLE_FIELDS"])
            revision_kinds = tuple(contract["REVISION_KINDS"])
            validate_field = contract["validate_field"]
            updates = content.get("set")
            if not isinstance(updates, dict) or not updates:
                errors.append("content.set 必须是非空对象")
            else:
                for field, value in updates.items():
                    if field not in writable_fields:
                        errors.append(f"content.set.{field} 不在 WRITABLE_FIELDS 允许范围")
                    else:
                        field_errs = validate_field(field, value)
                        for ferr in field_errs:
                            errors.append(f"content.set.{field}: {ferr}")
            kind = content.get("kind")
            if kind not in revision_kinds:
                errors.append(f"content.kind 必须属于 {revision_kinds}，当前={kind!r}")
            if not str(content.get("reason") or "").strip():
                errors.append("content.reason 不能为空")
            cevid = content.get("evidence")
            if cevid is not None and not isinstance(cevid, dict):
                errors.append("content.evidence 必须是对象")

    active_case = patch.get("active_case")
    if active_case is not None and not isinstance(active_case, str):
        errors.append("active_case 必须是字符串或 null")

    feedback = patch.get("feedback")
    if feedback is not None:
        if not isinstance(feedback, dict):
            errors.append("feedback 必须是对象或 null")
        else:
            if feedback.get("outcome") not in FEEDBACK_OUTCOMES:
                errors.append(f"feedback.outcome 必须属于 {FEEDBACK_OUTCOMES}，当前={feedback.get('outcome')!r}")
            if not str(feedback.get("case") or "").strip():
                errors.append("feedback.case 不能为空（填写命中 case id 或 'pending-investigation'）")
            if feedback.get("confirmed_at") is not None and not isinstance(feedback.get("confirmed_at"), str):
                errors.append("feedback.confirmed_at 必须是字符串")

    sedimented = patch.get("sedimented")
    if sedimented is not None:
        if not isinstance(sedimented, dict):
            errors.append("sedimented 必须是对象或 null")
        else:
            if sedimented.get("state") not in SEDIMENTED_STATES:
                errors.append(f"sedimented.state 必须属于 {SEDIMENTED_STATES}，当前={sedimented.get('state')!r}")
            if sedimented.get("case_id") is not None and not isinstance(sedimented.get("case_id"), str):
                errors.append("sedimented.case_id 必须是字符串")
            if sedimented.get("inbox_path") is not None and not isinstance(sedimented.get("inbox_path"), str):
                errors.append("sedimented.inbox_path 必须是字符串")

    transition = patch.get("transition")
    if transition is not None:
        if not isinstance(transition, dict) or not str(transition.get("to") or "").strip():
            errors.append("transition 必须是包含非空 to 字段的对象")
        else:
            vocab = contract.get("vocab")
            allowed_statuses = (
                {s["value"] for s in vocab.get("statuses") or () if s.get("value") and s.get("value") != "unknown"}
                if isinstance(vocab, dict) and vocab.get("statuses")
                else set(TRANSITION_STATUSES)
            )
            allowed_stop_reasons = set(contract.get("KNOWN_STOP_REASONS") or ()) or set(STOP_REASONS)
            allowed_severities = (
                {s["value"] for s in vocab.get("severity") or () if s.get("value")}
                if isinstance(vocab, dict) and vocab.get("severity")
                else set(SEVERITIES)
            )
            allowed_endings = (
                {e["value"] for e in vocab.get("endings") or () if e.get("value")}
                if isinstance(vocab, dict) and vocab.get("endings")
                else set(ENDING_KINDS)
            )
            to_val = str(transition.get("to") or "").strip()
            if to_val not in allowed_statuses:
                errors.append(f"transition.to={to_val!r} 不在词表 {sorted(allowed_statuses)} 内")
            sr_val = str(transition.get("stop_reason") or "").strip()
            if sr_val and sr_val not in allowed_stop_reasons:
                errors.append(f"transition.stop_reason={sr_val!r} 不在词表 {sorted(allowed_stop_reasons)} 内")
            sev_val = str(transition.get("severity") or "").strip()
            if sev_val and sev_val not in allowed_severities:
                errors.append(f"transition.severity={sev_val!r} 不在词表 {sorted(allowed_severities)} 内")
            kind_val = str(transition.get("kind") or "").strip()
            if kind_val and kind_val not in allowed_endings:
                errors.append(f"transition.kind={kind_val!r} 不在词表 {sorted(allowed_endings)} 内")
            if transition.get("fix_emitted") is not None and not isinstance(transition.get("fix_emitted"), bool):
                errors.append("transition.fix_emitted 必须是布尔值")
            if (to_val == "escalated" or kind_val == "handed_off") and not str(transition.get("handed_to") or "").strip():
                errors.append("transition.to=escalated 或 kind=handed_off 必须提供非空 handed_to")
            if kind_val == "duplicate":
                dup = str(transition.get("duplicate_of") or "").strip()
                if not (dup.startswith("case:") or dup.startswith("session:")):
                    errors.append("transition.kind=duplicate 的 duplicate_of 必须以 case: 或 session: 开头")
            if kind_val == "workaround" and not str(transition.get("note") or "").strip():
                errors.append("transition.kind=workaround 必须提供非空 note")

    return errors


def _short_session_id(session_id: str) -> str:
    raw = str(session_id or "").strip().lower()
    if raw.startswith("session-"):
        raw = raw[len("session-"):]
    cleaned = re.sub(r"[^a-z0-9]", "", raw)
    return cleaned[:8]


def _uniquify_slug(slug: str, session_id: str) -> str:
    short_sid = _short_session_id(session_id)
    if short_sid and not slug.lower().endswith(f"-{short_sid}"):
        return f"{slug}-{short_sid}"
    return slug


def _subprocess_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def run_trace_begin(root: Path, traces_dir: Path, default_traces: Path, session_id: str, model: str, begin: dict) -> Path:
    slug = _uniquify_slug(str(begin.get("slug") or "").strip(), session_id)
    custom_traces = traces_dir.resolve() != default_traces.resolve()
    cmd = [
        sys.executable,
        str(root / "scripts" / "trace_begin.py"),
        "--slug", slug,
        "--harness-session", session_id,
        "--no-sync",
        "--repo", str(root),
    ]
    if custom_traces:
        cmd.append("--print-only")
    if model:
        cmd.extend(["--model", model])
    if str(begin.get("framework") or "").strip():
        cmd.extend(["--framework", str(begin["framework"]).strip()])
    if str(begin.get("platform") or "").strip():
        cmd.extend(["--platform", str(begin["platform"]).strip()])
    if str(begin.get("category") or "").strip():
        cmd.extend(["--category", str(begin["category"]).strip()])
    if str(begin.get("summary") or "").strip():
        cmd.extend(["--summary", str(begin["summary"]).strip()])

    proc = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", env=_subprocess_env(), timeout=45)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"trace_begin.py 失败（exit={proc.returncode}）：{detail}")

    if custom_traces:
        traces_dir.mkdir(parents=True, exist_ok=True)
        target = traces_dir / f"{slug}.yaml"
        if target.exists():
            raise RuntimeError(f"已存在同名 trace，拒绝覆盖：{target}")
        target.write_text(proc.stdout, encoding="utf-8")
        (traces_dir / "evidence" / slug).mkdir(parents=True, exist_ok=True)
        return target

    return traces_dir / f"{slug}.yaml"


def _dedup_key(ev: dict) -> tuple[str, int, str, str]:
    role = str(ev.get("role") or "")
    ts_raw = ev.get("ts")
    ts = int(ts_raw) if isinstance(ts_raw, int) and not isinstance(ts_raw, bool) else 0
    action = str(ev.get("action") or "") if role == "agent" else ""
    text = str(ev.get("output") if role == "agent" else (ev.get("content") or ""))
    return (role, ts, action, text[:80])


def _normalize_event_for_append(ev: dict, slug: str) -> dict:
    item = dict(ev)
    if item.get("role") == "user" and isinstance(item.get("evidence"), dict):
        evid = dict(item["evidence"])
        files = evid.get("files")
        if isinstance(files, list):
            normalized_files = []
            for f in files:
                raw = str(f).replace("\\", "/").strip()
                if not raw:
                    continue
                if "/" not in raw and is_valid_evidence_name(raw):
                    normalized_files.append(f"traces/evidence/{slug}/{raw}")
                else:
                    normalized_files.append(raw)
            evid["files"] = normalized_files
        item["evidence"] = evid
    return item


def _insert_trace_events(
    text: str,
    doc: dict,
    new_events: list[dict],
    contract: dict,
    last_action: str | None,
    external_evidence: str | None = None,
    active_case: str | None = None,
    feedback_obj: dict | None = None,
    closing_resolved: bool = False,
    ended_at: str | None = None,
) -> str:
    top_level_spans = contract["top_level_spans"]
    put_block = contract["put_block"]
    scalar_block = contract["scalar_block"]
    block_mapping = contract["block_mapping"]

    newline = "\r\n" if "\r\n" in text else "\n"
    norm_text = text.replace("\r\n", "\n")

    if new_events:
        spans = top_level_spans(norm_text)
        lines = "".join("  - " + json.dumps(ev, ensure_ascii=False) + "\n" for ev in new_events)
        if "trace" in spans:
            start, end = spans["trace"]
            existing_slice = norm_text[start:end].strip()
            if existing_slice in ("trace: []", "trace:"):
                norm_text = norm_text[:start] + "trace:\n" + lines + norm_text[end:]
            else:
                prefix = norm_text[:end]
                if not prefix.endswith("\n"):
                    prefix += "\n"
                norm_text = prefix + lines + norm_text[end:]
        else:
            sep = "" if norm_text.endswith("\n") else "\n"
            norm_text = norm_text + sep + "trace:\n" + lines

        cur_step_raw = doc.get("current_step")
        max_step = int(cur_step_raw) if isinstance(cur_step_raw, int) and not isinstance(cur_step_raw, bool) else 0
        for ev in new_events:
            st = ev.get("step")
            if isinstance(st, int) and st > max_step:
                max_step = st
        if max_step > 0:
            norm_text = put_block(norm_text, "current_step", f"current_step: {max_step}\n")

    if closing_resolved:
        existing_step = int(doc.get("current_step") or 0) if isinstance(doc.get("current_step"), int) and not isinstance(doc.get("current_step"), bool) else 0
        new_max_step = max([existing_step] + [int(ev.get("step") or 0) for ev in new_events if isinstance(ev.get("step"), int)])
        if new_max_step < 6:
            norm_text = put_block(norm_text, "current_step", "current_step: 6\n")

    if last_action is not None and str(last_action).strip():
        norm_text = put_block(norm_text, "last_action", scalar_block("last_action", str(last_action).strip()))

    if external_evidence in ("on", "off") and not str(doc.get("external_evidence") or "").strip():
        norm_text = put_block(norm_text, "external_evidence", scalar_block("external_evidence", external_evidence))

    if active_case is not None and str(active_case).strip():
        norm_text = put_block(norm_text, "active_case", scalar_block("active_case", str(active_case).strip()))

    if isinstance(feedback_obj, dict):
        cur_fb = doc.get("feedback") if isinstance(doc.get("feedback"), dict) else {}
        merged_fb = {
            "case": str(cur_fb.get("case") or ""),
            "outcome": str(cur_fb.get("outcome") or ""),
            "confirmed_at": str(cur_fb.get("confirmed_at") or ""),
            **cur_fb,
        }
        for k in ("case", "outcome", "confirmed_at"):
            val = feedback_obj.get(k)
            if val is not None and str(val).strip():
                merged_fb[k] = str(val).strip()
        norm_text = put_block(norm_text, "feedback", block_mapping("feedback", merged_fb))
        if merged_fb.get("outcome") == "pending" and not str(doc.get("feedback_pending_since") or "").strip():
            today_str = datetime.now().astimezone().date().isoformat()
            norm_text = put_block(norm_text, "feedback_pending_since", scalar_block("feedback_pending_since", today_str))

    if ended_at and not str(doc.get("ended_at") or "").strip():
        norm_text = put_block(norm_text, "ended_at", scalar_block("ended_at", ended_at))

    norm_text = put_block(norm_text, "updated_at", scalar_block("updated_at", now_iso()))
    return norm_text.replace("\n", newline)


def cmd_apply(root: Path, traces_dir: Path, patch_file: Path, contract: dict) -> int:
    try:
        patch = json.loads(patch_file.read_text(encoding="utf-8"))
    except Exception as exc:
        return emit({"ok": False, "error": f"补丁 JSON 读取失败：{exc}", "errors": [str(exc)]}, 2)

    errors = validate_patch(patch, contract)
    if errors:
        return emit({"ok": False, "errors": errors}, 2)

    load_text = contract["load_text"]
    resolve_traces = contract["resolve_traces"]
    log_lock = contract["log_lock"]

    session_id = str(patch.get("harness_session") or "").strip()
    existing = find_trace_by_session(traces_dir, session_id, load_text)

    if patch.get("noop") is True:
        return emit({
            "ok": True,
            "traceFile": str(existing[0]) if existing else "",
            "slug": existing[0].stem if existing else "",
            "created": False,
            "appended": 0,
            "skippedDuplicates": 0,
            "contentApplied": False,
            "transitionApplied": False,
            "warnings": [],
            "errors": [],
        }, 0)

    created = False
    trace_path: Path
    if existing:
        trace_path = existing[0]
    else:
        begin = patch.get("begin")
        if not begin:
            return emit({
                "ok": False,
                "errors": ["E_NO_TRACE: 当前会话尚无 trace 文件，且补丁缺少 begin 建单参数"],
            }, 2)
        model = str(patch.get("model") or "").strip()
        try:
            default_traces = resolve_traces(root)
            trace_path = run_trace_begin(root, traces_dir, default_traces, session_id, model, begin)
            created = True
        except Exception as exc:
            return emit({"ok": False, "error": str(exc), "errors": [str(exc)]}, 4)

    slug = trace_path.stem
    warnings: list[str] = []

    evidence_files = patch.get("evidence_files") or []
    if evidence_files:
        evid_dir = traces_dir / "evidence" / slug
        evid_dir.mkdir(parents=True, exist_ok=True)
        for item in evidence_files:
            name = str(item["name"])
            text_val = item["text"]
            target_evid = evid_dir / name
            target_evid.write_text(text_val, encoding="utf-8")

    raw_events = patch.get("events") or []
    last_action = patch.get("last_action")
    ext_ev = str(patch.get("external_evidence") or "").strip()
    active_case_val = str(patch.get("active_case") or "").strip() if patch.get("active_case") is not None else ""
    feedback_obj = patch.get("feedback") if isinstance(patch.get("feedback"), dict) else None
    trans_for_step = patch.get("transition")
    target_to_early = str(trans_for_step.get("to") or "").strip() if isinstance(trans_for_step, dict) else ""
    closing_resolved = target_to_early == "resolved"
    closing_terminal = target_to_early in TERMINAL_STATUSES
    appended_count = 0
    skipped_dups = 0
    feedback_applied = False

    if (
        raw_events
        or (last_action is not None and str(last_action).strip())
        or ext_ev in ("on", "off")
        or active_case_val
        or feedback_obj is not None
        or closing_terminal
    ):
        try:
            with log_lock(traces_dir / ".transition-write"):
                cur_text = trace_path.read_text(encoding="utf-8")
                cur_doc = load_text(cur_text)
                if not isinstance(cur_doc, dict):
                    return emit({"ok": False, "error": f"trace 解析结果非映射：{trace_path}"}, 4)

                existing_trace = cur_doc.get("trace") if isinstance(cur_doc.get("trace"), list) else []
                seen_keys = {_dedup_key(ev) for ev in existing_trace if isinstance(ev, dict)}
                to_append: list[dict] = []
                for raw_ev in raw_events:
                    norm_ev = _normalize_event_for_append(raw_ev, slug)
                    key = _dedup_key(norm_ev)
                    if key in seen_keys:
                        skipped_dups += 1
                        continue
                    seen_keys.add(key)
                    to_append.append(norm_ev)

                need_ext = ext_ev in ("on", "off") and not str(cur_doc.get("external_evidence") or "").strip()
                need_active_case = bool(active_case_val) and str(cur_doc.get("active_case") or "").strip() != active_case_val
                need_feedback = False
                if feedback_obj is not None:
                    cur_fb = cur_doc.get("feedback") if isinstance(cur_doc.get("feedback"), dict) else {}
                    for fk in ("case", "outcome", "confirmed_at"):
                        fv = str(feedback_obj.get(fk) or "").strip()
                        if fv and str(cur_fb.get(fk) or "").strip() != fv:
                            need_feedback = True
                            break

                need_closing_step = closing_resolved and (
                    (int(cur_doc.get("current_step") or 0) if isinstance(cur_doc.get("current_step"), int) and not isinstance(cur_doc.get("current_step"), bool) else 0) < 6
                )
                need_ended_at = closing_terminal and not str(cur_doc.get("ended_at") or "").strip()

                if to_append or (last_action is not None and str(last_action).strip()) or need_ext or need_active_case or need_feedback or need_closing_step or need_ended_at:
                    new_text = _insert_trace_events(
                        cur_text,
                        cur_doc,
                        to_append,
                        contract,
                        last_action,
                        ext_ev if need_ext else None,
                        active_case_val if need_active_case else None,
                        feedback_obj if need_feedback else None,
                        closing_resolved=need_closing_step,
                        ended_at=now_iso() if need_ended_at else None,
                    )
                    check_doc = load_text(new_text)
                    check_trace = check_doc.get("trace") if isinstance(check_doc, dict) else None
                    if not isinstance(check_trace, list) or len(check_trace) != len(existing_trace) + len(to_append):
                        return emit({
                            "ok": False,
                            "error": "追加事件后 YAML 校验长度不匹配，已放弃写入",
                        }, 4)

                    fd, tmp_name = tempfile.mkstemp(prefix=f".{slug}.", suffix=".tmp", dir=str(trace_path.parent))
                    try:
                        with os.fdopen(fd, "w", encoding="utf-8") as fh:
                            fh.write(new_text)
                        os.replace(tmp_name, trace_path)
                    except Exception:
                        try:
                            os.unlink(tmp_name)
                        except OSError:
                            pass
                        raise
                    appended_count = len(to_append)
                    feedback_applied = need_feedback
        except Exception as exc:
            return emit({"ok": False, "error": f"追加 trace 事件失败：{exc}"}, 4)

    content_applied = False
    content_obj = patch.get("content")
    if isinstance(content_obj, dict):
        content_payload = dict(content_obj)
        cevid = content_payload.get("evidence")
        if isinstance(cevid, dict) and isinstance(cevid.get("files"), list):
            fixed_files = []
            for f in cevid["files"]:
                raw = str(f).replace("\\", "/").strip()
                if "/" not in raw and is_valid_evidence_name(raw):
                    fixed_files.append(f"traces/evidence/{slug}/{raw}")
                else:
                    fixed_files.append(raw)
            content_payload["evidence"] = {**cevid, "files": fixed_files}

        tmp_content = None
        try:
            fd, tmp_content = tempfile.mkstemp(prefix=f".content.{slug}.", suffix=".json", dir=str(traces_dir))
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(content_payload, fh, ensure_ascii=False, indent=2)
            cmd = [
                sys.executable,
                str(root / "scripts" / "trace_transition.py"),
                slug,
                "--root", str(root),
                "--traces", str(traces_dir),
                "--field", "content",
                "--content-file", tmp_content,
                "--by", "agent",
                "--source", "agent",
                "--json",
            ]
            proc = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", env=_subprocess_env(), timeout=45)
            if proc.returncode == 0 or proc.returncode == 8:
                content_applied = proc.returncode == 0
            else:
                warnings.append(f"content 写入警告（exit={proc.returncode}）：{(proc.stderr or proc.stdout or '').strip()[:300]}")
        except Exception as exc:
            warnings.append(f"content 写入异常：{exc}")
        finally:
            if tmp_content:
                try:
                    os.unlink(tmp_content)
                except OSError:
                    pass

    sedimented_applied = False
    sed_obj = patch.get("sedimented")
    if isinstance(sed_obj, dict):
        sed_state = str(sed_obj.get("state") or "").strip()
        sed_case_id = str(sed_obj.get("case_id") or "").strip()
        sed_inbox = str(sed_obj.get("inbox_path") or "").strip()
        try:
            cur_doc_sed = load_text(trace_path.read_text(encoding="utf-8"))
            cur_sed = cur_doc_sed.get("sedimented") if isinstance(cur_doc_sed, dict) and isinstance(cur_doc_sed.get("sedimented"), dict) else {}
        except Exception:
            cur_sed = {}
        sed_changed = bool(sed_state) and (
            str(cur_sed.get("state") or "") != sed_state
            or (bool(sed_case_id) and str(cur_sed.get("case_id") or "") != sed_case_id)
            or (bool(sed_inbox) and str(cur_sed.get("inbox_path") or "") != sed_inbox)
        )
        if sed_changed:
            cmd = [
                sys.executable,
                str(root / "scripts" / "trace_transition.py"),
                slug,
                "--root", str(root),
                "--traces", str(traces_dir),
                "--field", "sedimented",
                "--state", sed_state,
                "--by", "agent",
                "--source", "agent",
                "--json",
            ]
            if sed_case_id:
                cmd.extend(["--case-id", sed_case_id])
            if sed_inbox:
                cmd.extend(["--inbox-path", sed_inbox])
            try:
                proc = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", env=_subprocess_env(), timeout=45)
                if proc.returncode == 0:
                    sedimented_applied = True
                elif proc.returncode == 8:
                    sedimented_applied = False
                elif proc.returncode == 2:
                    detail = (proc.stderr or proc.stdout or "").strip()[:400]
                    return emit({"ok": False, "errors": [f"sedimented 校验失败：{detail}"]}, 2)
                else:
                    warnings.append(f"sedimented 写入警告（exit={proc.returncode}）：{(proc.stderr or proc.stdout or '').strip()[:300]}")
            except Exception as exc:
                warnings.append(f"sedimented 写入异常：{exc}")

    transition_applied = False
    trans_obj = patch.get("transition")
    if isinstance(trans_obj, dict):
        target_to = str(trans_obj.get("to") or "").strip()
        try:
            cur_doc_after = load_text(trace_path.read_text(encoding="utf-8"))
            cur_status = str(cur_doc_after.get("status") or "") if isinstance(cur_doc_after, dict) else ""
        except Exception:
            cur_status = ""

        if target_to and target_to != cur_status:
            cmd = [
                sys.executable,
                str(root / "scripts" / "trace_transition.py"),
                slug,
                "--root", str(root),
                "--traces", str(traces_dir),
                "--to", target_to,
                "--by", "agent",
                "--source", "agent",
                "--json",
            ]
            if str(trans_obj.get("kind") or "").strip():
                cmd.extend(["--kind", str(trans_obj["kind"]).strip()])
            if str(trans_obj.get("summary") or "").strip():
                cmd.extend(["--summary", str(trans_obj["summary"]).strip()])
            if str(trans_obj.get("severity") or "").strip():
                cmd.extend(["--severity", str(trans_obj["severity"]).strip()])
            if isinstance(trans_obj.get("fix_emitted"), bool):
                cmd.extend(["--fix-emitted", "true" if trans_obj["fix_emitted"] else "false"])
            if str(trans_obj.get("stop_reason") or "").strip():
                cmd.extend(["--stop-reason", str(trans_obj["stop_reason"]).strip()])
            if str(trans_obj.get("handed_to") or "").strip():
                cmd.extend(["--handed-to", str(trans_obj["handed_to"]).strip()])
            if str(trans_obj.get("duplicate_of") or "").strip():
                cmd.extend(["--duplicate-of", str(trans_obj["duplicate_of"]).strip()])
            if str(trans_obj.get("note") or "").strip():
                cmd.extend(["--note", str(trans_obj["note"]).strip()])
            try:
                proc = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", env=_subprocess_env(), timeout=45)
                if proc.returncode == 0:
                    transition_applied = True
                elif proc.returncode == 2:
                    detail = (proc.stderr or proc.stdout or "").strip()[:400]
                    return emit({"ok": False, "errors": [f"状态转移校验失败：{detail}"]}, 2)
                else:
                    warnings.append(f"状态转移警告（exit={proc.returncode}）：{(proc.stderr or proc.stdout or '').strip()[:300]}")
            except Exception as exc:
                warnings.append(f"状态转移异常：{exc}")

    return emit({
        "ok": True,
        "traceFile": str(trace_path),
        "slug": slug,
        "created": created,
        "appended": appended_count,
        "skippedDuplicates": skipped_dups,
        "contentApplied": content_applied,
        "sedimentedApplied": sedimented_applied,
        "feedbackApplied": feedback_applied,
        "transitionApplied": transition_applied,
        "warnings": warnings,
        "errors": [],
    }, 0)


def main() -> int:
    parser = argparse.ArgumentParser(description="dsh-sleuth-trace-offload helper")
    parser.add_argument("--root", required=True, help="ascend-sleuth 仓库根目录")
    parser.add_argument("--traces", default=None, help="可选 traces 目录覆盖")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_digest = sub.add_parser("digest", help="读取已有 trace 摘要")
    p_digest.add_argument("--harness-session", required=True, help="主会话 harness_session")

    p_apply = sub.add_parser("apply", help="校验并应用 JSON 补丁")
    p_apply.add_argument("--patch-file", required=True, help="补丁 JSON 文件路径")

    args = parser.parse_args()
    root = Path(args.root).resolve()

    try:
        contract = load_sleuth_contract(root)
    except ContractDriftError as exc:
        return emit({"ok": False, "error": str(exc)}, 3)
    except Exception as exc:
        return emit({"ok": False, "error": f"加载契约失败：{exc}"}, 3)

    resolve_traces = contract["resolve_traces"]
    traces_dir = Path(args.traces).resolve() if args.traces else resolve_traces(root)

    try:
        if args.cmd == "digest":
            return cmd_digest(root, traces_dir, str(args.harness_session).strip(), contract)
        if args.cmd == "apply":
            return cmd_apply(root, traces_dir, Path(args.patch_file).resolve(), contract)
    except Exception as exc:
        return emit({"ok": False, "error": f"helper 未捕获异常：{exc}"}, 4)
    return emit({"ok": False, "error": f"未知子命令：{args.cmd}"}, 4)


if __name__ == "__main__":
    sys.exit(main())
