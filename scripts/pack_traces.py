#!/usr/bin/env python3
"""把有沉淀材料的诊断、报告和已引用的证据打包到本机。只写导出目录。"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
import zipfile
from contextlib import nullcontext
from datetime import date, datetime
from pathlib import Path

import _trace_state as state
from _cli import emit, main_entry
from _fs import atomic_write_text
from _pack_evidence import (evidence_files, evidence_groups, hash_stream, manifest_bytes,
                            open_evidence, safe_relative, stream_evidence)
from _yaml import load_text
from exec_log_path import log_lock, main_checkout
from sediment_batch import DONE_SEDIMENT, _produced_only, sed_state
from trace_transition import drop_key, put_block, sedimented_block

ARCHIVE = "traces.zip"
LOG_ARCHIVE = "traces-with-logs.zip"
LEGACY = b"ascend-sleuth/traces/v1"
V2 = b"ascend-sleuth/traces/v2"
V3 = b"ascend-sleuth/traces/v3"
SIGNATURE = b"ascend-sleuth/traces/v4"
SESSION = re.compile(r"[\w][\w.-]*")


def _time(event):
    return state._event_ms(event.get("at") or event.get("confirmed_at") or event.get("ts"))


def closed(doc):
    """按本轮核对现场反馈。命中单要能把成功回报归到本次命中，不能沿用重开前的成功。"""
    if doc.get("status") != "resolved" or _produced_only(doc.get("sediment_candidates")):
        return False
    derived = state.derive(doc, set())
    if not derived["closed"] or derived["needReportReview"]:
        return False
    fb = state.feedback_of(doc)
    if derived["skeleton"] and not (doc.get("reports") or doc.get("evidence") or doc.get("root_cause")
                                    or doc.get("ending") or fb["outcome"]):
        return False
    ending = doc.get("ending") or {}
    if ending.get("kind") not in (None, "", "root_cause", "workaround"):
        return False

    events = doc.get("trace") or []
    reports = doc.get("reports") or []
    field = next((r for r in reversed(reports) if r.get("source") == "field"), {})
    if field and field.get("result") != "from_report":
        return False
    if reports and reports[-1].get("result") in ("other_way", "none", "partial"):
        return False
    if not fb["outcome"] and not field and (fb["pendingSince"] or doc.get("stop_reason") == "halted_ask_user"):
        return False
    # 无命中单可以只回报现场结果。厂商答复不替代现场回报。
    hit = next((i for i in reversed(range(len(events))) if events[i].get("action") == "hit"), -1)
    last = next((i for i in reversed(range(len(events))) if events[i].get("action") == "feedback"), -1)
    event = events[last] if last >= 0 else {}
    if event and (last < hit or event.get("outcome") != "resolved"):
        return False
    active = str(doc.get("active_case") or "").strip()
    if derived["caseKind"] == "case":
        if (fb["outcome"] != "resolved" or (fb["case"] or event.get("case")) != active
                or (event.get("case") and event["case"] != active)
                or (hit >= 0 and events[hit].get("case") != active)):
            return False
    elif (hit >= 0 or state.case_kind(fb["case"]) == "case"
          or state.case_kind(event.get("case")) == "case"):
        return False

    transitions = doc.get("transitions") or []
    reopen = next((t for t in reversed(transitions) if t.get("action") == "reopen"), None)
    if fb["outcome"] or event or field:
        feedback = doc.get("feedback")
        confirmed = _time(feedback) if isinstance(feedback, dict) else None
        answered = confirmed or _time(event) or _time(field)
        reopened = _time(reopen) if reopen else None
        if reopen and (not reopened or not answered or answered < reopened):
            return False
        # 重复命中同一案例时也不能沿用上次成功。没有可比时间的旧记录按事件先后核对。
        since = max(state._event_ms(fb["pendingSince"]) or 0, (_time(events[hit]) or 0) if hit >= 0 else 0)
        if hit >= 0 and not _time(events[hit]) and last < hit and any(
                e.get("action") == "hit" for e in events[:hit]):
            return False
        if since and ((not answered and not event) or (answered and answered < since)):
            return False
    return True


def _has_content(value):
    """兼容旧版文本候选和结构化记录，忽略只有空字段的模板。"""
    if isinstance(value, dict):
        return any(_has_content(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_content(v) for v in value)
    return bool(value.strip() if isinstance(value, str) else value)


def packable(doc, report):
    """打包只收集材料，不核对修复是否生效，也不排除已沉淀的诊断。"""
    if report.removeprefix(b"\xef\xbb\xbf").strip() or _has_content(doc.get("report_file")):
        return True
    if _has_content(doc.get("sediment_candidates")) or sed_state(doc) in DONE_SEDIMENT:
        return True
    if state.feedback_of(doc)["outcome"] == "resolved" or any(
            isinstance(r, dict) and r.get("result") in ("from_report", "other_way")
            for r in doc.get("reports") or []):
        return True
    # 旧诊断可能只有定位结论，没有单独的报告。仅标了状态的空记录不打包。
    return doc.get("status") == "resolved" and any(
        _has_content(doc.get(key)) for key in ("summary", "trace", "root_cause", "evidence", "ending", "reports"))


def _read_file(path):
    # 同名报告也可能是未引用日志的硬链接。交给模型和导出时都要核对文件身份。
    with open_evidence(path.parent.resolve(), path.name) as stream:
        return stream.read()


def _as_int(value):
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _time_window(value):
    """把时间转成毫秒区间 [起点, 终点]；秒精度旧值覆盖整秒，无法判序时不当作更早。"""
    ms = state._event_ms(value)
    if ms is None:
        return None
    width = 1
    if isinstance(value, datetime):
        width = 1000 if value.microsecond == 0 else 1
    elif isinstance(value, date):
        width = 24 * 60 * 60 * 1000
    elif isinstance(value, str):
        text = value.strip()
        try:
            number = float(text)
        except ValueError:
            number = None
        if number is not None:
            if number >= 1e12:
                width = 1
            elif number >= 1e9:
                width = 1000 if number.is_integer() else 1
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            width = 24 * 60 * 60 * 1000
        else:
            match = re.search(r"T\d{2}:\d{2}:\d{2}(?:\.(\d+))?", text)
            if match:
                digits = len(match.group(1) or "")
                width = 1000 if digits == 0 else max(1, 10 ** (3 - min(digits, 3)))
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        width = 1 if number >= 1e12 or not number.is_integer() else 1000
    return ms, ms + width - 1


def _could_follow(item, report):
    """item 是否可能落在 report 之后或同一无法判序的区间内。"""
    if item is None:
        return False
    return bool(report is None or item[1] >= report[0])


def _untimed_history(event, index, report_event, report_index, report_basis):
    """无 ts 的 trace 事件只有在能证明位于报告之前时才按历史放行。"""
    if report_index is None or index >= report_index:
        return False
    source_seq = _as_int(event.get("source_seq"))
    if source_seq is not None:
        if report_basis is None:
            return False
        return source_seq <= report_basis
    report_step = _as_int(report_event.get("step")) if report_event else None
    step = _as_int(event.get("step"))
    if step is not None and report_step is not None and report_step > 0:
        return step <= report_step
    # 没有可核对的序号/步骤依据时不猜先后，按不使用失效报告优先。
    return step is not None


def _draft_report_usable(doc):
    """同名报告在场时，自动沉淀只在报告之后只有正向确认时放行。

    报告状态仍是 ok，但确认解决会让共享状态判据把 reportStale 置真；这里区分
    「仅确认解决」与「报告之后又有事实更正、实质事件、重开或反向回报」，后者暂缓。
    后台生成报告自己写的 report_revision 不算新事实；时间缺失的旧记录保守拦下。
    """
    derived = state.derive(dict(doc, report_file=doc.get("report_file") or "report.md"), set())
    if (derived["reportStatus"] in ("stale", "failed", "running")
            or derived["reportMode"] == "off" or doc.get("report_mode") is False
            or derived["reportNewRecords"]):
        return False
    basis = _as_int(doc.get("report_basis_seq"))
    substantive = _as_int(doc.get("offload_substantive_seq"))
    if basis is not None and substantive is not None and substantive > basis:
        return False

    trace = [e for e in (doc.get("trace") or []) if isinstance(e, dict)]
    report_events = []
    for index, event in enumerate(trace):
        if event.get("action") == "report":
            report_events.append((index, event, _time_window(event.get("ts"))))
    timed_reports = [item for item in report_events if item[2] is not None]
    if timed_reports:
        index, report_event, report = max(timed_reports, key=lambda item: (item[2][1], item[2][0]))
    else:
        report = None
        report_event = report_events[-1][1] if report_events else None
        index = report_events[-1][0] if report_events else None
    report_index = index
    basis_values = []
    if report_event:
        event_basis = _as_int(report_event.get("basis_seq"))
        if event_basis is not None:
            basis_values.append(event_basis)
    doc_basis = _as_int(doc.get("report_basis_seq"))
    if doc_basis is not None:
        basis_values.append(doc_basis)
    report_basis = max(basis_values) if basis_values else None

    fb = doc.get("feedback") if isinstance(doc.get("feedback"), dict) else {}
    confirmed = _time_window(fb.get("confirmed_at"))
    report_entries = [r for r in (doc.get("reports") or []) if isinstance(r, dict)]
    report_entry_windows = [_time_window(r.get("at")) for r in report_entries]
    feedback_windows = [w for w in [confirmed] + report_entry_windows if w is not None]
    if report is None and feedback_windows:
        # 旧单的 report 事件没有可解析时间时，有回报时间仍按原保守判据暂缓；
        # 但不在这里提前返回，后面的明确更正/新增事实仍要继续检查。
        return False

    # 报告之后的事实更正（revisions）。后台报告自身写的修订不算新事实。
    for revision in doc.get("revisions") or []:
        if not isinstance(revision, dict):
            continue
        if (str(revision.get("by") or "") == "background_report"
                or str(revision.get("kind") or "") == "report_revision"):
            continue
        at = _time_window(revision.get("at"))
        if report is None or at is None or _could_follow(at, report):
            return False

    # 报告之后的 trace 事件：只允许正向确认的 feedback，其余按实质变化处理。
    for index, event in enumerate(trace):
        action = str(event.get("action") or "")
        if action == "report":
            continue
        if action == "feedback" and str(event.get("outcome") or "") == "resolved":
            continue
        at = _time_window(event.get("ts") if event.get("ts") is not None else event.get("at"))
        if report is None:
            if _untimed_history(event, index, report_event, report_index, report_basis):
                continue
            return False
        if at is None:
            if _untimed_history(event, index, report_event, report_index, report_basis):
                continue
            return False
        if not _could_follow(at, report):
            continue
        return False

    # 报告之后的回报：正向现场确认不挡，其余回报或非现场回报暂缓。
    if report is not None:
        if confirmed is not None and _could_follow(confirmed, report):
            if str(fb.get("outcome") or "") != "resolved":
                return False
        for entry, at in zip(report_entries, report_entry_windows):
            if not _could_follow(at, report):
                continue
            if str(entry.get("source") or "") != "field" or str(entry.get("result") or "") != "from_report":
                return False

    # 报告之后的转移：允许正向收尾到 resolved，重开或反向等变化暂缓。
    for transition in doc.get("transitions") or []:
        if not isinstance(transition, dict):
            continue
        action = str(transition.get("action") or "")
        to = str(transition.get("to") or "")
        if report is None:
            if action == "reopen" or to not in ("", "resolved"):
                return False
            continue
        at = _time_window(transition.get("at"))
        if not _could_follow(at, report):
            continue
        if action != "reopen" and to == "resolved":
            continue
        return False
    return True


def read_trace(path, *, exporting=False, logs=(), moved=None):
    """沉淀只读诊断和同名报告。仅导出时附证据。"""
    sid = path.stem
    if path.is_symlink() or not path.is_file() or not SESSION.fullmatch(sid) or (exporting and not safe_relative(sid)):
        raise ValueError
    raw = _read_file(path)
    doc = load_text(raw.decode("utf-8-sig"))
    if not isinstance(doc, dict) or (doc.get("session_id") or sid) != sid:
        raise ValueError
    if not exporting and not closed(doc):
        return None
    report = path.with_suffix(".report.md")
    if report.is_symlink() or (report.exists() and not report.is_file()):
        raise ValueError
    body = _read_file(report) if report.is_file() else None
    if not exporting and body is not None:
        # 旧单未必声明 report_file，以实际同名报告参与现有的过期判断。
        # 暂缓整单，扫描与保存共用此入口，不能把旧结论交给模型或写成草稿。
        if not _draft_report_usable(dict(doc, report_file=report.name)):
            return None
    if exporting and not packable(doc, body or b""):
        return None
    # 只转交诊断和报告。接收端没有发送端 inbox 的待审草稿，不能沿用 submitted。
    if exporting and sed_state(doc) == "submitted":
        if isinstance(doc["sedimented"], dict):
            doc["sedimented"].pop("caseId", None)
            doc["sedimented"].pop("inboxPath", None)
        raw = put_block(raw.decode("utf-8-sig"), "sedimented",
                        sedimented_block(doc, "none", "", "")).encode("utf-8")
        if sed_state(load_text(raw.decode("utf-8"))) != "none":
            raise ValueError("无法移除本机的待审状态")
    # 沉淀历史也带着本机草稿路径和案例编号。接收端只按 sedimented 当前状态判断，
    # 导出副本不保留这段历史，避免待审信息随包转交。
    if exporting and "sediment_history" in doc:
        text = drop_key(raw.decode("utf-8-sig"), "sediment_history")
        if "sediment_history" in (load_text(text) or {}):
            raise ValueError("无法移除本机的沉淀历史")
        raw = text.encode("utf-8")
    files = {path.name: raw}
    if body is not None:
        files[report.name] = body

    # 本机待审状态不随包转交。已入库或归档会影响接收端是否起草，须随诊断更新。
    if sed_state(doc) not in ("knowledge", "archived"):
        doc.pop("sedimented", None)
    for key in ("updated_at", "sediment_history", "report_progress"):
        doc.pop(key, None)
    facts = json.dumps(doc, sort_keys=True, default=str, ensure_ascii=False).encode()
    digest = hashlib.sha256(facts)
    if report.name in files:
        digest.update(b"\0" + files[report.name])
    if exporting:
        extra = evidence_files(path.parent, sid, doc, logs)
        # v1 已移走的单据只有旧指纹。没有新附件时不因格式升级重新发出。
        if moved == digest.hexdigest() and len(extra) == 1:
            return None
        files.update(extra)
        digest.update(b"\0" + files[sid + ".evidence.json"])
    return digest.hexdigest(), files


def archive_manifests(path):
    """校验旧包，返回实际清单、包格式与同名报告摘要。v1 没有清单。"""
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        ids = {n[:-5] for n in names if "/" not in n and n.endswith(".yaml")}
        comment = archive.comment
        if (comment not in (LEGACY, V2, V3, SIGNATURE) or len(names) != len(archive.infolist())
                or any(not SESSION.fullmatch(k) or not safe_relative(k) for k in ids)):
            raise ValueError(f"{path.name} 格式不符，请移走原文件后重试")
        allowed = {sid + ext for sid in ids for ext in (".yaml", ".report.md")}
        manifests, digests = dict.fromkeys(ids), {}
        if comment != LEGACY:
            for sid in ids:
                manifest = sid + ".evidence.json"
                if manifest not in names:
                    raise ValueError("ZIP 缺少证据清单，请移走原文件后重试")
                allowed.add(manifest)
                doc = json.loads(archive.read(manifest))
                if not isinstance(doc, dict) or doc.get("session_id") != sid or not isinstance(doc.get("files"), list):
                    raise ValueError("ZIP 证据清单格式不符，请移走原文件后重试")
                manifests[sid] = doc
            for member, copies in evidence_groups(manifests, v2=comment == V2):
                if member not in names or any(entry["member"] != member for _, entry in copies):
                    raise ValueError("ZIP 与证据清单不符，请移走原文件后重试")
                allowed.add(member)
                digests[member] = copies[0][1].get("sha256")
        if not names <= allowed:
            raise ValueError(f"{path.name} 格式不符，请移走原文件后重试")
        # 读完每个成员会校验 ZIP 的 CRC，同时核对证据摘要，不再额外解压一遍大文件。
        reports = {}
        for name in names:
            with archive.open(name) as stream:
                actual = hash_stream(stream)
            if digests.get(name) and digests[name] != actual:
                raise ValueError("ZIP 证据内容与清单不符，请移走原文件后重试")
            if "/" not in name and name.endswith(".report.md"):
                reports[name] = actual
        return manifests, comment, reports


def plan_evidence(manifests):
    """只改本次入包的清单。每份诊断的增量指纹仍按它自己的引用计算。"""
    targets = {}
    attached = originals = 0
    for member, copies in evidence_groups(manifests):
        attached += 1
        originals += any(entry["status"] == "original" for _, entry in copies)
        for i, (source, entry) in enumerate(copies):
            targets[source] = member if i == 0 else None
            entry["member"] = member
    omitted = sum("member" not in entry for doc in manifests.values() for entry in doc["files"])
    return targets, attached, originals, omitted


def publish(path, before, files, targets, check):
    # 同目录临时文件，避免 Windows 受限环境下创建私有子目录。发布失败不改旧包。
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".traces-", suffix=".tmp")
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as output, zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as z:
            z.comment = SIGNATURE
            for filename, body in files.items():
                if isinstance(body, bytes):
                    z.writestr(filename, body)
                else:
                    traces, expected = body
                    # 重复文件不写入 ZIP，仍逐份核对，避免收集后其中一份变更。
                    member = targets[filename]
                    with z.open(member, "w", force_zip64=True) if member else nullcontext() as target:
                        actual = stream_evidence(traces, filename, target)
                    if actual != expected:
                        raise ValueError("打包时证据文件已变化，请重试")
        check()
        if before:
            now = path.lstat()
            if (not os.path.samestat(before, now) or before.st_mtime_ns != now.st_mtime_ns
                    or before.st_size != now.st_size):
                raise ValueError("打包期间 ZIP 已变动，请重试")
            os.replace(temp, path)
        elif os.name == "nt":
            os.rename(temp, path)
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _fingerprints(value):
    return isinstance(value, dict) and all(
        isinstance(v, str) and re.fullmatch("[a-f0-9]{64}", v) for v in value.values())


def _load_index(path):
    """返回 (当前包成员, 历史已转交指纹, 是否旧版扁平记录)。"""
    if not path.exists():
        return {}, {}, False
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and raw.get("version") == 2 and set(raw) == {"version", "members", "seen"}:
        if not _fingerprints(raw["members"]) or not _fingerprints(raw["seen"]):
            raise ValueError("打包记录损坏，请先移走 .packed.json 再重新打包")
        return raw["members"], raw["seen"], False
    if not _fingerprints(raw):
        raise ValueError("打包记录损坏，请先移走 .packed.json 再重新打包")
    return None, raw, True


def _index_text(members, seen):
    return json.dumps({"version": 2, "members": members, "seen": seen},
                      ensure_ascii=False, sort_keys=True)


def collect(traces, path, full, check, logs):
    index = path.with_name(".packed.json")
    before = path.stat() if path.exists() else None
    previous, previous_version, previous_reports = archive_manifests(path) if before else ({}, None, {})
    current = set(previous)
    index_members, seen, legacy_index = ({}, {}, False) if logs else _load_index(index)
    # 包已移走时，索引里记录的「当前成员」先失效；历史指纹继续用于只打包新增或变化项。
    # 先落盘再发布，避免新包发布后索引写失败时，把旧包的成员误认成新包成员而重新入包。
    if not logs and before is None and index.exists() and (legacy_index or index_members):
        index_members, legacy_index = {}, False
        atomic_write_text(index, _index_text(index_members, seen))
    # 旧版扁平索引在第一次替换旧 ZIP 前先固化为 v2，记下替换前的实际成员。
    # 这样发布成功而索引写入失败时，恢复的诊断仍能凭旧成员身份重新入包。
    if not logs and before is not None and legacy_index:
        old_members = {}
        for sid in current:
            manifest = previous.get(sid)
            fp = manifest.get("fingerprint") if isinstance(manifest, dict) else None
            if not isinstance(fp, str) or not re.fullmatch("[a-f0-9]{64}", fp):
                fp = seen.get(sid)
            if not isinstance(fp, str) or not re.fullmatch("[a-f0-9]{64}", fp):
                fp = "0" * 64
            old_members[sid] = fp
        index_members, legacy_index = old_members, False
        atomic_write_text(index, _index_text(index_members, seen))
    # 旧版扁平索引没有成员记录，以当前 ZIP 的成员为准；旧记录只当已转交历史。
    member_keys = (set(index_members) if not legacy_index else current) if before is not None else set()
    stale_members = member_keys - current
    files, selected, errors = {}, {}, []
    sources = [traces / (sid + ".yaml") for sid in logs] if logs else sorted(traces.glob("*.yaml"))
    for source in sources:
        sid = source.stem
        try:
            item = read_trace(source, exporting=True, logs=logs.get(sid, ()),
                              moved=seen.get(sid) if not full and sid not in current else None)
        except Exception:
            # YAML 错误可能带出材料原文。已入包的记录读不出时不覆盖原包。
            if logs:
                raise ValueError("无法读取指定诊断或日志，请检查文件和路径，原包未变") from None
            if sid in current:
                raise ValueError(f"{source.name} 无法读取，已保留原包，请检查诊断、同名报告和证据文件") from None
            errors.append(source.name)
            continue
        if not item:
            if logs:
                raise ValueError("指定日志的诊断缺少可打包的材料，原包未变")
            continue
        fp, pair = item
        # 当前包成员总是核对；索引说在包内、ZIP 里却没有的成员是上次发布后索引没写成的
        # 残留，恢复成可打包时要重新入包。只有在包外的历史指纹才按「已转交」跳过。
        if full or sid in current or seen.get(sid) != fp or sid in stale_members:
            selected[sid] = fp
            files.update(pair)
    removed = current - selected.keys()
    # 同一诊断只保留最新版本。移走诊断或不再有材料时，从当前包移除。
    if len({name.casefold() for name in files}) != len(files):
        raise ValueError("包内文件名仅大小写不同，请核对诊断和证据文件名")
    # 记录每份诊断的指纹，覆盖附件未变、只有诊断或报告变动的情况。
    manifests = {sid: dict(json.loads(files[sid + ".evidence.json"]), fingerprint=fp)
                 for sid, fp in selected.items()}
    targets, attached, originals, omitted = plan_evidence(manifests)
    # 旧包可能没有去重，或上次已替换 ZIP 却未写成索引。跳过前还要核对包里的实际清单。
    # 旧格式的导出清理规则变化时，按格式版本触发一次重建，不依赖指纹变化。
    archive_upgrade = before is not None and previous_version != SIGNATURE
    # 指纹保存在清单中，不能证明 ZIP 里的报告仍完整；直接比对本轮实际应附的报告。
    reports = {name: hashlib.sha256(body).hexdigest() for name, body in files.items()
               if "/" not in name and name.endswith(".report.md")}
    repaired = {name.removesuffix(".report.md") for name in previous_reports.keys() | reports.keys()
                if previous_reports.get(name) != reports.get(name)}
    changed = sum(seen.get(sid) != fp or sid in repaired for sid, fp in selected.items())
    published = False
    if changed or previous != manifests or previous_reports != reports or (full and files) or (archive_upgrade and files):
        for sid, doc in manifests.items():
            files[sid + ".evidence.json"] = manifest_bytes(doc)
        publish(path, before, files, targets, check)
        published = True
    # 索引分成当前包成员和已转交历史两部分。发布后索引写失败时，两者可能落后于 ZIP，
    # 下一次打包即使不重写 ZIP 也要把成员与历史校正回来。
    if not logs:
        archive_exists = before is not None or published
        removed_keys = (current | member_keys) - set(selected) if before is not None else set()
        new_seen = {sid: fp for sid, fp in seen.items() if sid not in removed_keys}
        new_seen.update(selected)
        new_members = selected if archive_exists else {}
        should_write = index.exists() or archive_exists or bool(new_seen)
        if should_write and (legacy_index or not index.exists()
                             or index_members != new_members or seen != new_seen):
            atomic_write_text(index, _index_text(new_members, new_seen))
    return dict(ok=True, path=str(path), total=len(selected), changed=changed, removed=len(removed),
                attached=attached, originals=originals, omitted=omitted, errors=errors)


def probe_directory(dest):
    """在同一子进程中试写，宿主能写不代表受限子进程也能写。"""
    dest.mkdir(parents=True, exist_ok=True)
    # Windows 的 tempfile 会把部分权限拒绝当成重名反复重试。这里仅独占创建一次。
    path = dest / f".pack-probe-{uuid.uuid4().hex}.tmp"
    probe = open(path, "xb")
    try:
        with probe:
            probe.write(b"1")
    finally:
        path.unlink(missing_ok=True)


def probe_exports(dest, workspace_write):
    try:
        probe_directory(dest)
    except PermissionError as exc:
        if workspace_write and sys.platform == "win32" and getattr(exc, "winerror", None) not in (32, 33):
            raise ValueError(
                "Windows 沙箱未授权该导出目录。请更新 DSH 或检查目录的低完整性标签与用户写权限。"
                "修复目录权限后重试；临时打包可先关闭每日打包，再点「立即打包」。"
                f"目录为 {dest}"
            ) from exc
        raise


def pack(repo, out="traces/exports", full=False, request=None, include_logs=()):
    logs = {}
    for spec in include_logs:
        sid, _, name = spec.replace("\\", "/").partition("/")
        if not SESSION.fullmatch(sid) or not safe_relative(spec.replace("\\", "/")) or not name:
            raise ValueError("日志须指定为 诊断编号/文件名，不能使用绝对路径或上级目录")
        logs.setdefault(sid, set()).add(name)
    if logs and (request is not None or full):
        raise ValueError("--include-log 单独生成日志包，不能与 --all 或面板请求一起使用")
    archive = LOG_ARCHIVE if logs else ARCHIVE
    root = main_checkout(repo)
    if not root:
        raise ValueError("请在本地 Git 仓库中运行")
    root = root.resolve()
    traces = root / "traces"
    dest = root / out
    if (traces.resolve() != traces or dest.resolve() != dest or not dest.is_relative_to(root)
            or dest == root or any((dest / n).is_symlink() for n in (archive, ".packed.json", archive + ".lock"))):
        raise ValueError("打包目录必须在主检出内，不能经过链接")
    for name in (archive, ".packed.json", archive + ".lock"):
        rel = (dest / name).relative_to(root).as_posix()
        if subprocess.run(["git", "check-ignore", "-q", "--", rel], cwd=root).returncode:
            raise ValueError("请选择已被 Git 忽略的导出目录")

    def check():
        if request is not None:
            config = json.loads((traces / "packing.json").read_text(encoding="utf-8"))
            if (config.get("id") != request or Path(config.get("repo") or "").resolve() != repo.resolve()
                    or config.get("action") == "disable"):
                raise ValueError("打包设置已变更，请刷新面板")
            return config.get("sandboxMode") == "workspace-write"

    workspace_write = check()
    probe_exports(dest, workspace_write)
    with log_lock(dest / archive) as locked:
        if not locked:
            raise ValueError(f"无法锁定导出目录，请检查其他打包任务是否占用 {archive}.lock 及该文件的写权限")
        return collect(traces, dest / archive, full, check, logs)


def prepare_git_env():
    # 有些 DSH 工作区只传入配置数量，Git 连只读查询也会失败。只处理本进程的残缺环境。
    if os.environ.get("GIT_CONFIG_COUNT") and "GIT_CONFIG_KEY_0" not in os.environ:
        del os.environ["GIT_CONFIG_COUNT"]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", type=Path, default=Path.cwd())
    ap.add_argument("--out", default="traces/exports", help="主检出内的 Git 忽略目录")
    ap.add_argument("--all", action="store_true", help="重新打包本机所有有沉淀材料的诊断")
    ap.add_argument("--include-log", action="append", default=[], metavar="SID/FILE",
                    help="从 traces/evidence/ 手动指定原始日志，可重复。仅指定诊断写入 traces-with-logs.zip")
    ap.add_argument("--request", help=argparse.SUPPRESS)
    args = ap.parse_args()
    prepare_git_env()
    try:
        result = pack(args.repo, args.out, args.all, args.request, args.include_log)
    except (zipfile.BadZipFile, json.JSONDecodeError):
        emit(dict(ok=False, message="ZIP 或打包记录损坏，请先备份并移走损坏的文件"))
        return 2
    except OSError:
        emit(dict(ok=False, message="读写失败，请关闭占用 ZIP 的程序并检查导出目录权限"))
        return 2
    except ValueError as exc:
        emit(dict(ok=False, message=str(exc)))
        return 2
    emit(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
