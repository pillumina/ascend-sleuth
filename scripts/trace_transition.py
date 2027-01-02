#!/usr/bin/env python3
"""trace_transition.py —— 诊断状态转移的唯一写入口

**为什么需要**：`status` / `ending` / `sedimented` 目前由三处各写各的（agent 照一句中文
指令改 YAML、面板的行拼接、沉淀批量的行拼接），没有校验、没有事件、没有并发保护。
本脚本是唯一写入口：按 `trace-status.yaml` 的转移表校验必填、原子写入、追加一条
transition 事件；面板、skill、终端都调它。

**它不做什么**：不判断「该不该收尾」（那是人的动作）；不改 `trace[]` 事件流；不改
`feedback` 之外的任何轴（`--field outcome` 排 PR2）。`--field candidate` 只改
`sediment_candidates` 里一条 reference 候选的 status/ref_id，不改 case 候选。

用法：

  python3 scripts/trace_transition.py <sid> --to resolved [--summary …] [--severity …] [--fix-emitted true]
  python3 scripts/trace_transition.py <sid> --to escalated --handed-to "张工 · CANN 组"
  python3 scripts/trace_transition.py <sid> --to archived --kind duplicate --duplicate-of case:VLLM-ASC-11312
  python3 scripts/trace_transition.py <sid> --reopen
  python3 scripts/trace_transition.py <sid> --field sedimented --state submitted --inbox-path …
  python3 scripts/trace_transition.py <sid> --field content --content-file /tmp/content.json --by agent --json
  python3 scripts/trace_transition.py <sid> --field candidate --candidate-summary "<摘要>" --ref-id <ref-id> --by agent --source agent
  python3 scripts/trace_transition.py <sid> --field candidate --candidate-summary "<摘要>" --revert-candidate --by agent --source agent
  python3 scripts/trace_transition.py <sid> --to archived --kind withdrawn --expect-sha256 <hex> --json
  python3 scripts/trace_transition.py <sid> --json --payload-base64 <b64>
  （`--payload-base64` 是给「复制到任意终端」用的：base64 是纯 ASCII 单行，bash / zsh /
    PowerShell / cmd.exe 都不用管引号与 here-doc，也就不存在选错 shell 写法的问题）

写入是**默认行为**；`--dry-run` 才只校验不写盘。三个子命令语义一致，不沿用
`sediment_batch.py` 那套「默认打印、`--apply` 才写」。

退出码：0 成功；2 参数/必填/转移不合法（E_SCHEMA）；3 状态已变（E_STATE_CHANGED）；
4 写入后校验失败，已回滚（E_IO）；5 文件操作被系统拒绝（E_PERM，带路径与系统原因）；
6 trace 不存在（E_NOT_FOUND）；7 脚本版本与词表不匹配（E_SCHEMA_VERSION）。

状态进入终态时会对当前这一单跑一遍字段自检（事件 output/reason、顶层未登记字段）：
不合格打到 stderr 并写进 `--json` 的 `warnings`，不改变退出码，也不阻止收尾。
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import time
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml  # noqa: E402

import _trace_content as tc  # noqa: E402
from _cli import main_entry
from _trace_state import (  # noqa: E402
    SCHEME, actions_for, case_kind, derive, is_terminal, load_vocab,
)
from metrics.schema import (  # noqa: E402
    MAX_DIAGNOSIS_STEP, ORIGIN_RETROSPECTIVE, SOURCE_PANEL, SOURCE_PANEL_RETRACT,
    normalize_origin, parse_iso_date,
)
from verify_references import is_entry_file  # noqa: E402
from _yaml import load_text  # noqa: E402
from exec_log_path import log_lock, log_lock_error, resolve_traces  # noqa: E402

TOUCHED = {"status", "ending", "resolved_at", "updated_at", "stop_reason", "transitions",
           "sedimented", "sediment_history", "sediment_candidates", "summary", "severity", "fix_emitted",
           # 三段时间线 + 修订记录（--field content）：写入口允许改，verify_untouched
           # 不能把它们判成越权改动。
           "incident_env", "incident_timeline", "failure_process", "upstream_timeline",
           "revisions",
           # 写入口会改这些顶层键（回报 / 复核 / 撤销）；缺一个就会被写入后校验判成越权改动并回滚。
           "reports", "reviews", "feedback", "trace"}
CODE_EXIT = {"E_SCHEMA": 2, "E_STATE_CHANGED": 3, "E_IO": 4, "E_PERM": 5,
             "E_NOT_FOUND": 6, "E_SCHEMA_VERSION": 7, "E_NO_CHANGE": 8}

# 主文件里最多留几条转移记录。超出后把最早的一段折叠成一条汇总，完整记录另存本机
# （`traces/.transition-history/<session>.jsonl`）。理由：状态文件是给人看与给脚本读的，
# 反复来回改状态会让它变成一本流水账；审计需要的那份不该压在同一个文件里。
MAX_INLINE_TRANSITIONS = 8
HISTORY_DIR = ".transition-history"


class Fail(Exception):
    def __init__(self, code: str, message: str, **extra):
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra


def now_iso() -> str:
    # 毫秒精度与后台报告事件的 epoch 毫秒对齐，避免同一秒内的更正/事件先后被截断。
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def today_iso() -> str:
    return datetime.now().astimezone().date().isoformat()


# ── 文本定点替换：用 YAML 的 compose() 拿 mark，不靠正则找 `^status:` ──────────────
# 为什么不用正则：trace 里有块标量（`summary: >-`、`reason: |`），正文里完全可能有一行
# 以 `status: ` 开头。正则会把正文改掉，把一单记录写坏且不报错。
def top_level_spans(text: str) -> dict[str, tuple[int, int]]:
    node = yaml.compose(text)
    if not isinstance(node, yaml.MappingNode):
        raise Fail("E_SCHEMA", "这份 trace 不是 YAML 映射，拒绝写入")
    spans = {}
    for key_node, value_node in node.value:
        if not isinstance(key_node, yaml.ScalarNode):
            continue
        key = str(key_node.value)
        start = text.rfind("\n", 0, key_node.start_mark.index) + 1
        # 别名（*id）在 compose 里会指向锚点节点，位置是定义处而不是别名行；按别名所在
        # 整行收尾，否则删除/替换该键会把锚点定义留在别的块里或删掉。
        if value_node.start_mark.index < key_node.end_mark.index:
            nl = text.find("\n", start)
            spans[key] = (start, len(text) if nl == -1 else nl + 1)
            continue
        end = value_node.end_mark.index
        # 块结构的 end_mark 落在**下一行行首**（下一行的键或文件尾），此时不能顺着
        # find("\n") 往后走——那会把下一行的键一起吞掉（实测把 `ending:` 整行吃进
        # transitions 块里，文件从此解析不了）。落点在本行行首就退到上一行行尾。
        line_start = text.rfind("\n", 0, end) + 1
        if text[line_start:end].strip() == "":
            end = line_start
        else:
            nl = text.find("\n", end)
            end = len(text) if nl == -1 else nl + 1
        spans[key] = (start, end)
    return spans


class _NoAliasDumper(yaml.SafeDumper):
    """把共享引用展开成独立副本，避免写入口做文本替换时留成悬空锚点。"""

    def ignore_aliases(self, data):
        return True


def _has_yaml_anchor_or_alias(text: str) -> bool:
    try:
        for event in yaml.parse(text):
            if isinstance(event, yaml.AliasEvent) or getattr(event, "anchor", None):
                return True
    except yaml.YAMLError:
        return False
    return False


def _dump_without_aliases(doc: dict) -> str:
    text = yaml.dump(tc.to_jsonable(doc), Dumper=_NoAliasDumper, allow_unicode=True,
                     sort_keys=False, default_flow_style=False, width=10 ** 9)
    return text if text.endswith("\n") else text + "\n"


def put_block(text: str, key: str, block: str) -> str:
    spans = top_level_spans(text)
    if key in spans:
        start, end = spans[key]
        return text[:start] + block + text[end:]
    sep = "" if text.endswith("\n") else "\n"
    return text + sep + block


def drop_key(text: str, key: str) -> str:
    spans = top_level_spans(text)
    if key not in spans:
        return text
    start, end = spans[key]
    return text[:start] + text[end:]


def ending_block(ending: dict) -> str:
    return ("ending:\n"
            f"  kind: {json.dumps(ending.get('kind') or '', ensure_ascii=False)}\n"
            f"  handed_to: {json.dumps(ending.get('handed_to') or '', ensure_ascii=False)}\n"
            f"  duplicate_of: {json.dumps(ending.get('duplicate_of') or '', ensure_ascii=False)}\n"
            f"  note: {json.dumps(ending.get('note') or '', ensure_ascii=False)}\n")


def scalar_block(key: str, value) -> str:
    if isinstance(value, bool):
        return f"{key}: {'true' if value else 'false'}\n"
    if value is None:
        return f"{key}: \"\"\n"
    return f"{key}: {json.dumps(str(value), ensure_ascii=False)}\n"


def events_block(events: list[dict]) -> str:
    # 每个事件用 flow mapping（JSON 是 YAML 子集），省的自己处理引号与换行。
    body = "".join("  - " + json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n" for e in events)
    return "transitions:\n" + body


def block_mapping(key: str, mapping: dict) -> str:
    # 值先过 to_jsonable：手写 trace 里没加引号的时间会被 PyYAML 解析成 datetime，
    # json.dumps 直接抛 TypeError（CLI 兜成 E_IO），与 list_block 同一个坑。
    return key + ":\n" + "".join(
        f"  {k}: {json.dumps(tc.to_jsonable(v), ensure_ascii=False)}\n" for k, v in mapping.items())


def list_block(key: str, rows: list[dict]) -> str:
    # 每个条目一行 flow mapping（JSON 是 YAML 子集）。值先过 to_jsonable：手写 trace 里
    # `at:` 没加引号会被 PyYAML 解析成 datetime，json.dumps 直接抛 TypeError（CLI 兜成
    # E_IO），`--field report` / `--field review` 就写不进去。
    return key + ":\n" + "".join(
        "  - " + json.dumps(tc.to_jsonable(r), ensure_ascii=False, sort_keys=True) + "\n"
        for r in rows)


class _BlockDumper(yaml.SafeDumper):
    """块风格的 dumper：让序列条目在映射键下缩进两格。

    PyYAML 默认把序列写成 indentless（`key:\n- item`）；内容字段是给人看的，统一缩进
    两格读起来才是一棵清晰的树。其它行为（安全构造、排版选项）仍是 SafeDumper。
    """

    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)


def content_block(key: str, value) -> str:
    """三段时间线 / 修订记录的 YAML 块：缩进块风格，不再压成一行 flow。

    `to_jsonable` 先把 datetime 归成字符串（手写 trace 里没加引号的时间会被 PyYAML 解析成
    datetime），再交给 SafeDumper 出块结构。`width` 关掉折行：长句在 plain scalar 里折行再
    解析可能改变空格，写入口自己算的 hash 会对不上。
    """
    body = yaml.dump({key: tc.to_jsonable(value)}, Dumper=_BlockDumper,
                     allow_unicode=True, default_flow_style=False, sort_keys=False,
                     indent=2, width=10 ** 9)
    return body if body.endswith("\n") else body + "\n"


def apply_content(doc: dict, text: str, args) -> tuple[str, dict]:
    """三段时间线 + 修订记录的唯一写入口（`--field content`）。

    set 里只更新给出的字段；与当前值深比较后没变化就 E_NO_CHANGE（不刷新 updated_at）。
    有变化时必须给 kind 与 reason：写入口自动算 changes（列表按 id、failure_process 按节点
    与结构字段、字符串整体）与每个被改字段的 canonical hash，追加一条 revisions。
    """
    content_file = getattr(args, "content_file", None)
    if not content_file:
        raise Fail("E_SCHEMA", "需要 --content-file（JSON：set / kind / reason / evidence）",
                   requirements=["content_file"])
    try:
        payload = json.loads(Path(content_file).read_text(encoding="utf-8"))
    except OSError as exc:
        raise Fail("E_SCHEMA", "内容文件读不了：" + str(exc), requirements=["content_file"])
    except ValueError as exc:
        raise Fail("E_SCHEMA", "内容文件不是合法 JSON：" + str(exc),
                   requirements=["content_file"])
    if not isinstance(payload, dict):
        raise Fail("E_SCHEMA", "内容文件的顶层必须是对象")
    updates = payload.get("set")
    if not isinstance(updates, dict) or not updates:
        raise Fail("E_SCHEMA", "set 至少给一个字段", requirements=list(tc.WRITABLE_FIELDS))
    unknown = [str(k) for k in updates if k not in tc.WRITABLE_FIELDS]
    if unknown:
        raise Fail("E_SCHEMA", "set 里有不认识的字段：" + "、".join(unknown),
                   requirements=list(tc.WRITABLE_FIELDS))
    errors = []
    for field, value in updates.items():
        errors.extend(tc.validate_field(field, value))
    if errors:
        raise Fail("E_SCHEMA", "内容不合 schema：" + "；".join(errors), errors=errors)

    changed = [field for field in tc.WRITABLE_FIELDS
               if field in updates and not tc.field_equal(doc.get(field), updates[field])]
    if not changed:
        raise Fail("E_NO_CHANGE", "这次的内容和当前记录一样，没有写入")
    kind = str(payload.get("kind") or "")
    if kind not in tc.REVISION_KINDS:
        raise Fail("E_SCHEMA", "有改动时必须给 kind", requirements=list(tc.REVISION_KINDS))
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise Fail("E_SCHEMA", "有改动时必须给 reason", requirements=["reason"])
    evidence = payload.get("evidence")
    if evidence is not None and not isinstance(evidence, dict):
        raise Fail("E_SCHEMA", "evidence 应是映射（如 {\"files\": [\"traces/evidence/...\"]}）")

    changes = []
    for field in changed:
        changes.extend(tc.diff_content(field, doc.get(field), updates[field]))
    if not changes:
        raise Fail("E_SCHEMA", "检测到改动但生成不出改动条目（内容类型不受支持）")
    revision = {"at": now_iso(), "by": args.by or "cli", "kind": kind,
                "changes": changes, "reason": reason,
                "hashes": {field: tc.canonical_hash(updates[field]) for field in changed}}
    if evidence:
        revision["evidence"] = evidence
    rev_errors = tc.validate_revision(revision, "生成的 revision")
    if rev_errors:
        raise Fail("E_SCHEMA", "生成的修订记录不合 schema：" + "；".join(rev_errors))

    revisions = [r for r in (doc.get("revisions") or []) if isinstance(r, dict)] + [revision]
    new_text = text
    for field in changed:
        new_text = put_block(new_text, field, content_block(field, updates[field]))
    new_text = put_block(new_text, "revisions", content_block("revisions", revisions))
    new_text = put_block(new_text, "updated_at", scalar_block("updated_at", now_iso()))
    return new_text, {"revision": revision, "changed": changed}


def _trace_event_step(doc: dict) -> int:
    try:
        n = int(doc.get("current_step") or 6)
    except (TypeError, ValueError):
        n = 6
    return n if 1 <= n <= MAX_DIAGNOSIS_STEP else MAX_DIAGNOSIS_STEP


def _append_trace_event(text: str, doc: dict, event: dict) -> str:
    """在顶层 trace 列表末尾追加一条 flow mapping 事件，保留其余事件原格式。"""
    event = dict(event)
    event.setdefault("role", "agent")
    event.setdefault("step", _trace_event_step(doc))
    body = json.dumps(tc.to_jsonable(event), ensure_ascii=False, sort_keys=True) + "\n"
    def item(indent: str) -> str:
        return indent + "- " + body
    spans = top_level_spans(text)
    if "trace" in spans:
        start, end = spans["trace"]
        block = text[start:end]
        first_nl = block.find("\n")
        head = block if first_nl == -1 else block[:first_nl]
        rest = "" if first_nl == -1 else block[first_nl + 1:]
        tail_val = head.split(":", 1)[1].strip() if ":" in head else ""
        indent = "  "
        if tail_val == "[]" or (tail_val == "" and not rest.strip()):
            block = "trace:\n"
        else:
            # 已有序列可能是 PyYAML 默认的无缩进 `- item`，也可能是两空格缩进；
            # 追加项沿用已有条目的缩进，否则混排会让整份 trace 解析失败。
            for row in rest.splitlines():
                stripped = row.lstrip(" \t")
                if not stripped or stripped.startswith("#"):
                    continue
                if stripped.startswith("-"):
                    indent = row[:len(row) - len(stripped)]
                break
            if not block.endswith("\n"):
                block += "\n"
        return text[:start] + block + item(indent) + text[end:]
    sep = "" if text.endswith("\n") else "\n"
    return text + sep + "trace:\n" + item("  ")


def _hit_case_of(events) -> str:
    hit = ""
    for ev in events:
        if isinstance(ev, dict) and ev.get("action") == "hit" and str(ev.get("case") or "").strip():
            hit = str(ev["case"]).strip()
    return hit


def _real_case_id(value) -> str:
    raw = str(value or "").strip()
    return raw if case_kind(raw) == "case" else ""


def _report_case_id(doc: dict, merged: dict, events: list, *, include_history: bool = False) -> str:
    """面板回报 / 撤销要落到事件的真实 case id；占位串与空值不当 case。"""
    cid = _real_case_id(merged.get("case")) or _real_case_id(doc.get("active_case"))
    if cid:
        return cid
    if include_history:
        for ev in reversed(events):
            if isinstance(ev, dict) and ev.get("action") == "feedback":
                cid = _real_case_id(ev.get("case"))
                if cid:
                    return cid
    return _real_case_id(_hit_case_of(events))


def _has_feedback_event(events, case_id: str = "") -> bool:
    for ev in events:
        if isinstance(ev, dict) and ev.get("action") == "feedback":
            if not case_id or str(ev.get("case") or "").strip() in ("", case_id):
                return True
    return False


_GATE_HINTS = {
    "triage.routed": "缺带 routed 的 triage 事件",
    "conclusion_event": "缺结论事件（hit / miss / tier3）",
    "stop_reason": "缺 stop_reason（用 --stop-reason 显式给出）",
    "feedback.outcome": "命中单已给 fix 但未挂 feedback.outcome",
}

# 收尾门禁对实时诊断单生效的起点：门禁由 f252dd0c（2026-12-19，PR #846）引入。
# created_at 缺失、解析不出或早于这一天的存量单沿用旧行为放行，不追溯阻断。
GATE_EFFECTIVE_SINCE = date(2026, 12, 19)

# 声称已定位根因的收尾方式：只有这两种要完整结论证据链（见 _closing_gate_missing）。
CONCLUSION_ENDING_KINDS = ("root_cause", "workaround")


def _effective_ending_kind(doc: dict, args, ending: dict | None = None) -> str:
    """本次收尾实际会写的 ending.kind：显式传入的 ending 优先，其次 --kind，再按目标/现有记录兜底。"""
    if isinstance(ending, dict) and str(ending.get("kind") or "").strip():
        return str(ending["kind"]).strip()
    kind = str(getattr(args, "kind", None) or "").strip()
    if kind:
        return kind
    if str(getattr(args, "to", "") or "").strip() == "resolved":
        return "root_cause"  # 与 build_ending 的缺省一致
    current = doc.get("ending")
    if isinstance(current, dict):
        return str(current.get("kind") or "").strip()
    return ""


def _closing_gate_missing(doc: dict, updates: dict, args, ending: dict | None = None) -> list:
    """收尾门禁：返回缺项键列表（空 = 放行）。

    三档（issue #874）：
    - 存量老单（origin 非 retrospective，且 created_at 缺失 / 解析不出 / 早于门禁生效日）直接放行；
    - 事后整理单（origin: retrospective）：只查 stop_reason，不要求实时诊断的过程事件；
    - 实时诊断新单：只查 stop_reason；只有声称已定位（resolved → root_cause / workaround）的收尾
      才要求 triage.routed + 结论事件（命中单带 fix 再要 feedback.outcome）。
    """
    origin = normalize_origin(doc.get("origin"))
    if origin != ORIGIN_RETROSPECTIVE:
        created = parse_iso_date(doc.get("created_at"))
        if created is None or created < GATE_EFFECTIVE_SINCE:
            return []
    missing = []
    if not (str(doc.get("stop_reason") or "").strip()
            or str(getattr(args, "stop_reason", None) or "").strip()):
        missing.append("stop_reason")
    if origin == ORIGIN_RETROSPECTIVE:
        return missing
    kind = _effective_ending_kind(doc, args, ending)
    if kind not in CONCLUSION_ENDING_KINDS:
        return missing
    events = [e for e in (doc.get("trace") or []) if isinstance(e, dict)]
    routed = any(
        (e.get("action") == "triage" and isinstance(e.get("routed"), list) and e.get("routed"))
        or (e.get("action") == "triage_semantic" and str(e.get("namespace") or "").strip())
        for e in events
    )
    if not routed:
        missing.append("triage.routed")
    if not any(e.get("action") in ("hit", "miss", "tier3") for e in events):
        missing.append("conclusion_event")
    hit_case = _hit_case_of(events)
    fix_emitted = updates.get("fix_emitted", doc.get("fix_emitted"))
    fb = doc.get("feedback") if isinstance(doc.get("feedback"), dict) else {}
    has_fb = str(fb.get("outcome") or "").strip() or _has_feedback_event(events, hit_case)
    if hit_case and fix_emitted and not has_fb:
        missing.append("feedback.outcome")
    return missing


def apply_report(doc: dict, text: str, args, vocab: dict) -> tuple[str, dict]:
    """现场回报：只记事实。source=field 才写 feedback.outcome；厂商答复单独存，不进解决率。

    相邻幂等去重：与末条回报同来源、同结论、同备注，且将要追加的 feedback 事件与当前末条
    feedback 事件完全相同（同结论、同 case、同 entries）时，判为重复提交——不追加 reports
    记录与事件，原样返回。结论变化、case 变化或撤销后重新回报，末条已不同，照常追加。
    """
    src = str(args.report_source or "")
    res = str(args.report_result or "")
    sources = {x["value"] for x in vocab.get("reportSources") or []}
    results = {x["value"]: x for x in vocab.get("reportResults") or []}
    if src not in sources:
        raise Fail("E_SCHEMA", "回报来源只能是现场验证或厂商答复", requirements=sorted(sources))
    if res not in results:
        raise Fail("E_SCHEMA", "回报结果不在词表里", requirements=sorted(results))
    note = str(args.report_note or "")
    reports = [r for r in (doc.get("reports") or []) if isinstance(r, dict)]
    events = [e for e in (doc.get("trace") or []) if isinstance(e, dict)]
    fb = doc.get("feedback") if isinstance(doc.get("feedback"), dict) else {}
    outcome = results[res].get("outcome") or ""
    merged = dict(fb)
    case_id = ""
    entries = None
    will_append_event = False
    if src == "field":
        merged["outcome"] = outcome
        # 现场确认的时刻跟着这次回报走：diagnosis-trace.md 要求确认后三个字段齐全。
        merged["confirmed_at"] = now_iso()
        # 命中了 case 但 feedback.case 还是空时补上：结算与条目活动按它归属，
        # 只写 outcome 会把这次回报挂不到任何条目上。没有 active_case 的单保持空。
        if not str(merged.get("case") or "").strip():
            active = doc.get("active_case")
            if isinstance(active, str) and active.strip():
                merged["case"] = active.strip()
        case_id = _report_case_id(doc, merged, events)
        if case_id and case_kind(str(merged.get("case") or "")) != "case":
            merged["case"] = case_id
        entries = merged.get("entries") if isinstance(merged.get("entries"), list) else None
        will_append_event = bool(case_id or entries)
    if reports:
        last = reports[-1]
        same_entry = (str(last.get("source") or "") == src
                      and str(last.get("result") or "") == res
                      and str(last.get("note") or "") == note)
        if same_entry and not will_append_event:
            # 没有事件可追加的回报（厂商答复，或没挂到任何 case 的现场回报）：末条已记
            # 同一内容就不再追加；现场回报还要求顶层 outcome 已是同一结论才判重复。
            if src != "field" or str(fb.get("outcome") or "") == outcome:
                return text, doc
        elif same_entry and will_append_event:
            # 事件侧判重看末条 feedback 事件（撤销事件 panel-retract 也算）：撤销后重新
            # 提交同内容回报时，末条是撤销的 pending，结论不同，照常追加，不吞回报。
            last_ev = next((e for e in reversed(events)
                            if isinstance(e, dict) and e.get("action") == "feedback"), None)
            if (last_ev is not None
                    and str(last_ev.get("outcome") or "") == outcome
                    and str(last_ev.get("case") or "") == str(case_id or "")
                    and last_ev.get("entries") == entries):
                return text, doc
    entry = {"at": now_iso(), "by": args.by or "cli", "source": src, "result": res, "note": note}
    new_text = put_block(text, "reports", list_block("reports", reports + [entry]))
    if src == "field":
        new_text = put_block(new_text, "feedback", block_mapping("feedback", merged))
        if will_append_event:
            ev = {"action": "feedback", "at": now_iso(), "outcome": outcome,
                  "source": SOURCE_PANEL, "output": note, "reason": "面板现场回报"}
            if case_id:
                ev["case"] = case_id
            if entries:
                ev["entries"] = entries
            new_text = _append_trace_event(new_text, doc, ev)
    new_text = put_block(new_text, "updated_at", scalar_block("updated_at", now_iso()))
    return new_text, doc


def apply_retract_report(doc: dict, text: str, args, traces: Path, vocab: dict) -> tuple[str, dict, dict | None]:
    """撤销最近一条回报：删掉它、把 feedback 恢复到写之前；审计条目交给调用方在写盘成功后落日志。

    只处理「刚提交后发现点错」：必须带 CAS 与末条来源/结果/备注指纹，防删掉别人写的新回报。
    日志不在本函数里写——trace 写失败时不能留下一条「已撤销」的审计。
    """
    reports = [r for r in (doc.get("reports") or []) if isinstance(r, dict)]
    if not reports:
        raise Fail("E_SCHEMA", "没有可撤销的回报记录", requirements=["reports"])
    if not str(args.expect_sha256 or ""):
        raise Fail("E_SCHEMA", "撤销需要 CAS 指纹（--expect-sha256）", requirements=["expect_sha256"])
    fingerprint = [getattr(args, attr, None) for attr in
                   ("retract_source", "retract_result", "retract_note")]
    if all(value is None for value in fingerprint):
        raise Fail("E_SCHEMA", "撤销需要末条回报指纹（来源 / 结果 / 备注）",
                   requirements=["retract.source", "retract.result", "retract.note"])
    last = reports[-1]
    for key, attr, label in (("source", "retract_source", "来源"),
                             ("result", "retract_result", "结果"),
                             ("note", "retract_note", "备注")):
        expected = getattr(args, attr, None)
        if expected is not None and str(last.get(key) or "") != str(expected):
            raise Fail("E_STATE_CHANGED", "最新一条回报与面板记录不一致，先刷新再撤销",
                       current={"source": last.get("source"), "result": last.get("result")})
    remaining = reports[:-1]
    results = {x["value"]: x for x in vocab.get("reportResults") or []}
    field_reports = [r for r in remaining if r.get("source") == "field" and r.get("result") in results]
    fb = doc.get("feedback") if isinstance(doc.get("feedback"), dict) else {}
    merged = dict(fb)
    if field_reports:
        latest = field_reports[-1]
        merged["outcome"] = results[latest["result"]].get("outcome") or "pending"
        merged["confirmed_at"] = str(latest.get("at") or "")
    else:
        merged["outcome"] = "pending"
        merged["confirmed_at"] = ""

    if remaining:
        new_text = put_block(text, "reports", list_block("reports", remaining))
    else:
        new_text = put_block(text, "reports", "reports: []\n")
    new_text = put_block(new_text, "feedback", block_mapping("feedback", merged))
    events = [e for e in (doc.get("trace") or []) if isinstance(e, dict)]
    case_id = _report_case_id(doc, merged, events, include_history=True)
    if case_id:
        ev = {"action": "feedback", "at": now_iso(), "outcome": merged.get("outcome") or "pending",
              "source": SOURCE_PANEL_RETRACT, "output": "", "reason": "撤销回报"}
        ev["case"] = case_id
        new_text = _append_trace_event(new_text, doc, ev)
    new_text = put_block(new_text, "updated_at", scalar_block("updated_at", now_iso()))

    log_path = Path(args.undo_log) if getattr(args, "undo_log", None) else (
        traces / ".report-undo-log.jsonl")
    audit = {
        "path": str(log_path),
        "entry": {
            "at": now_iso(), "by": args.by, "session": str(doc.get("session_id") or ""),
            "removed": tc.to_jsonable(last),
            "restored_outcome": merged.get("outcome"),
        },
    }
    return new_text, doc, audit


def apply_review(doc: dict, text: str, args, vocab: dict) -> tuple[str, dict]:
    """复核结论：只落一条记录。它不改状态、不改知识库；修订报告本身由 agent 做。"""
    reports = [r for r in (doc.get("reports") or []) if isinstance(r, dict)]
    if not reports:
        raise Fail("E_SCHEMA", "这单还没有回报记录，不能复核", requirements=["reports"])
    verdict = str(args.verdict or "")
    allowed = {x["value"] for x in vocab.get("reviewVerdicts") or []}
    if verdict not in allowed:
        raise Fail("E_SCHEMA", "复核结论不在词表里", requirements=sorted(allowed))
    reviews = [r for r in (doc.get("reviews") or []) if isinstance(r, dict)] + [{
        "at": now_iso(), "by": args.by or "cli", "verdict": verdict,
        "note": str(args.review_note or "")}]
    new_text = put_block(text, "reviews", list_block("reviews", reviews))
    if verdict in ("case_error", "execution_error"):
        events = [e for e in (doc.get("trace") or []) if isinstance(e, dict)]
        misdiag = [str(e.get("case")).strip() for e in events
                   if e.get("action") == "feedback" and e.get("outcome") in ("not_resolved", "partial")
                   and str(e.get("case") or "").strip()]
        fb = doc.get("feedback") if isinstance(doc.get("feedback"), dict) else {}
        case_id = _real_case_id(misdiag[-1] if misdiag else fb.get("case"))
        if not case_id:
            case_id = _real_case_id(doc.get("active_case")) or _real_case_id(_hit_case_of(events))
        ev = {"action": "attribution", "at": now_iso(), "verdict": verdict,
              "component": "report_review", "output": str(args.review_note or ""),
              "reason": "现场回报复核结论"}
        if case_id:
            ev["case"] = case_id
        new_text = _append_trace_event(new_text, doc, ev)
    new_text = put_block(new_text, "updated_at", scalar_block("updated_at", now_iso()))
    return new_text, doc


REF_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def _norm_text(value) -> str:
    return " ".join(str(value or "").split())


def _reference_ids(root: Path) -> tuple[set[str], bool]:
    """references/ 里的词条 id；目录不存在（只装 skill 的部署）时返回空集。

    第二个返回值表示「有文件解析不了」：此时不拦写入——坏文件该由 verify_references 报，
    不能把「解析失败」误报成「id 不存在」。
    """
    refs = root / "references"
    if not refs.is_dir():
        return set(), False
    ids, broken = set(), False
    for path in refs.rglob("*.yaml"):
        if not is_entry_file(path, refs):
            continue
        try:
            d = load_text(path.read_text(encoding="utf-8")) or {}
        except Exception:
            broken = True
            continue
        if isinstance(d, dict) and d.get("id"):
            ids.add(str(d["id"]))
    return ids, broken


def apply_candidate(doc: dict, text: str, args, root: Path) -> tuple[str, dict, dict]:
    """把一条 reference 候选标成「已产出」并记下词条 id；`--revert-candidate` 时还原为 proposed。

    为什么由写入口做：这是 trace 里唯一一处「诊断产出了先验词条」的落点。没有它，
    只产出词条、没命中 case 的单在 trace 里只能写 `sedimented: none`，面板会一直把它
    算成「待复核」。只接受 `kind: reference`，只从 proposed/drafted 改成 produced，
    不改 case 候选的沉淀状态（那条轴由 to-postmortem/groom 回写）。

    `--revert-candidate` 是撤销路径：PR 没提交、被关闭/拒绝或本地产出被撤回时，把
    produced 还原成 proposed 并清掉 ref_id（不要求词条还在 references/ 里，因为 PR 未合入时
    它本来就不在主干）。只接受当前为 produced 的 reference 候选。
    """
    candidates = doc.get("sediment_candidates")
    if not isinstance(candidates, list) or not candidates:
        raise Fail("E_SCHEMA", "这单没有 sediment_candidates，没有可回写的候选")
    revert = bool(getattr(args, "revert_candidate", False))
    ref_id = str(getattr(args, "ref_id", None) or "").strip()
    if not revert:
        if not ref_id:
            raise Fail("E_SCHEMA", "需要一个 --ref-id（产出词条的 id）", requirements=["ref_id"])
        if not REF_ID_RE.match(ref_id):
            raise Fail("E_SCHEMA", f"--ref-id '{ref_id}' 不是词条 id 形态（小写字母/数字/连字符）",
                       requirements=["ref_id"])
        known, broken = _reference_ids(root)
        if known and not broken and ref_id not in known:
            raise Fail("E_SCHEMA", f"references/ 里没有 id 为 {ref_id} 的词条；先产出词条再回写，或确认 id 没写错",
                       requirements=["ref_id"])
    elif ref_id and not REF_ID_RE.match(ref_id):
        raise Fail("E_SCHEMA", f"--ref-id '{ref_id}' 不是词条 id 形态（小写字母/数字/连字符）",
                   requirements=["ref_id"])

    idx = getattr(args, "candidate_index", None)
    summary = _norm_text(getattr(args, "candidate_summary", None))
    if idx is None and not summary:
        raise Fail("E_SCHEMA", "需要一个 --candidate-index 或 --candidate-summary",
                   requirements=["candidate_index", "candidate_summary"])
    if idx is not None:
        try:
            idx = int(idx)
        except (TypeError, ValueError):
            raise Fail("E_SCHEMA", "--candidate-index 必须是整数", requirements=["candidate_index"])
        if idx < 0 or idx >= len(candidates):
            raise Fail("E_SCHEMA", f"--candidate-index {idx} 越界（共 {len(candidates)} 条）",
                       requirements=["candidate_index"])
        matches = [idx]
    else:
        matches = [i for i, c in enumerate(candidates)
                   if isinstance(c, dict) and _norm_text(c.get("summary")) == summary]
        if not matches:
            # 摘要被命令行截断/改写时给一次包含匹配；仍要求唯一，避免标错候选。
            matches = [i for i, c in enumerate(candidates)
                       if isinstance(c, dict) and summary and summary in _norm_text(c.get("summary"))]
        if not matches:
            raise Fail("E_SCHEMA", "找不到摘要匹配的候选；用 --candidate-index 指定",
                       candidates=[{"index": i, "kind": (c or {}).get("kind"),
                                    "summary": (c or {}).get("summary")}
                                   for i, c in enumerate(candidates) if isinstance(c, dict)])
        if len(matches) > 1:
            raise Fail("E_SCHEMA", "摘要匹配到多条候选；用 --candidate-index 消歧",
                       candidates=[{"index": i, "summary": candidates[i].get("summary")} for i in matches])

    i = matches[0]
    cand = candidates[i]
    if not isinstance(cand, dict):
        raise Fail("E_SCHEMA", f"sediment_candidates[{i}] 不是映射")
    kind = str(cand.get("kind") or "")
    if kind != "reference":
        raise Fail("E_SCHEMA", f"sediment_candidates[{i}] 是 {kind or '未标 kind'} 候选，只能标记 reference 候选")
    status = str(cand.get("status") or "proposed")
    summary_text = str(cand.get("summary") or "")

    if revert:
        if status != "produced":
            raise Fail("E_NO_CHANGE", f"这条候选当前是 {status}，不是 produced，无需撤销",
                       current=status)
        current_ref = str(cand.get("ref_id") or "")
        if ref_id and current_ref != ref_id:
            raise Fail("E_SCHEMA", f"这条候选标的是 {current_ref}，与 --ref-id {ref_id} 不一致",
                       current=current_ref)
        updated = dict(cand)
        updated["status"] = "proposed"
        updated.pop("ref_id", None)
        rows = list(candidates)
        rows[i] = updated
        new_text = put_block(text, "sediment_candidates", list_block("sediment_candidates", rows))
        new_text = put_block(new_text, "updated_at", scalar_block("updated_at", now_iso()))
        return new_text, doc, {"candidateIndex": i, "reverted": True,
                               "previousRefId": current_ref, "summary": summary_text}

    if status == "produced":
        if str(cand.get("ref_id") or "") == ref_id:
            raise Fail("E_NO_CHANGE", "这条候选已经标记为产出", ref_id=ref_id)
        raise Fail("E_SCHEMA", "这条候选已标记为产出，但 ref_id 不同",
                   current=str(cand.get("ref_id") or ""))
    if status not in ("proposed", "drafted"):
        raise Fail("E_SCHEMA", f"候选状态 '{status}' 不能改成 produced（只接受 proposed / drafted）")

    updated = dict(cand)
    updated["status"] = "produced"
    updated["ref_id"] = ref_id
    rows = list(candidates)
    rows[i] = updated
    new_text = put_block(text, "sediment_candidates", list_block("sediment_candidates", rows))
    new_text = put_block(new_text, "updated_at", scalar_block("updated_at", now_iso()))
    return new_text, doc, {"candidateIndex": i, "refId": ref_id, "summary": summary_text}

def sedimented_block(doc: dict, state: str, case_id: str, inbox_path: str) -> str:
    current = doc.get("sedimented") if isinstance(doc.get("sedimented"), dict) else {}
    merged = dict(current)
    merged["state"] = state
    if state == "none":
        # 「未沉淀 / 已撤回」不能留着上一次的落点：trace_entry_activity 会按 case_id
        # 把这份 trace 算成沉淀过那条 case；inbox_path 也一样指向一份不存在的草稿。
        merged["case_id"] = ""
        merged["inbox_path"] = ""
    else:
        if case_id:
            merged["case_id"] = case_id
        else:
            merged.setdefault("case_id", "")
        if inbox_path:
            merged["inbox_path"] = inbox_path
        else:
            merged.setdefault("inbox_path", "")
    order = ["state", "case_id", "inbox_path"]
    keys = order + [k for k in merged if k not in order]
    body = "".join(f"  {k}: {json.dumps('' if merged.get(k) is None else str(merged.get(k)), ensure_ascii=False)}\n"
                   for k in keys)
    return "sedimented:\n" + body


def find_entry(doc: dict, key: str) -> bool:
    return key in top_level_spans(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False))


# ── 校验 ────────────────────────────────────────────────────────────────────
def pick_action(doc: dict, vocab: dict, derived: dict, args, allowed: list | None = None) -> dict:
    allowed = allowed if allowed is not None else actions_for(doc, vocab, derived)
    if args.to == "in_progress" and not args.reopen:
        args.reopen = True
    if args.reopen:
        for a in allowed:
            if a["id"] == "reopen":
                return a
        raise Fail("E_SCHEMA", "这单还没收尾，不能重新打开", requirements=["reopen"])
    if args.correct_ending:
        for a in allowed:
            if a["id"] == "correct-ending":
                return a
        raise Fail("E_SCHEMA", "只有已收尾的单能改收尾方式", requirements=["correct-ending"])
    if args.backfill_ending:
        for a in allowed:
            if a["id"] == "backfill-ending":
                return a
        raise Fail("E_SCHEMA", "只有缺收尾方式的已收尾单能补记", requirements=["backfill-ending"])
    target = args.to
    candidates = [a for a in allowed if target in a["to"]]
    if not candidates:
        raise Fail("E_SCHEMA", "当前状态不允许转到该状态", requirements=[a["id"] for a in allowed])
    if len(candidates) > 1 and not args.kind:
        raise Fail("E_SCHEMA", "这个目标有多个动作，请指定 --kind",
                   requirements=[a["id"] for a in candidates])
    return candidates[0]


def build_ending(choices: list[str], args, default: str | None = None) -> dict:
    """收尾方式：显式 --kind 优先，其次动作声明的缺省值，最后单候选自动取。

    缺省值的作用是保持「已定位」单条收尾命令的旧用法：`--to resolved` 不写 --kind 仍记
    root_cause；要记「规避已验证」时显式 `--kind workaround`。多候选而没有缺省值的动作
    （如补记收尾方式）仍然必须指定。
    """
    kind = args.kind or default
    if not kind and len(choices) == 1:
        kind = choices[0]
    if not kind:
        raise Fail("E_SCHEMA", "需要指定收尾方式（--kind）", requirements=["ending.kind"])
    if choices and kind not in choices:
        raise Fail("E_SCHEMA", f"收尾方式 {kind} 不适用于这个动作", requirements=choices)
    ending = {
        "kind": kind,
        "handed_to": args.handed_to or "",
        "duplicate_of": args.duplicate_of or "",
        "note": args.note or "",
    }
    if kind == "handed_off" and not ending["handed_to"].strip():
        raise Fail("E_SCHEMA", "转交他人跟进需要填「转交给谁」", requirements=["ending.handed_to"])
    if kind == "duplicate" and not ending["duplicate_of"].strip():
        raise Fail("E_SCHEMA", "与已有单重复需要填被重复的那一单", requirements=["ending.duplicate_of"])
    if kind == "duplicate" and not (ending["duplicate_of"].startswith("case:")
                                    or ending["duplicate_of"].startswith("session:")):
        raise Fail("E_SCHEMA", "重复对象要写成 case:<id> 或 session:<id>", requirements=["ending.duplicate_of"])
    if kind == "workaround" and not ending["note"].strip():
        raise Fail("E_SCHEMA", "规避已验证需要填写收尾说明：规避措施与仍缺的证据",
                   requirements=["ending.note"])
    return ending


def kind_requires(vocab: dict, kind: str | None) -> list[str]:
    """所选收尾方式自带的必填（`handed_off → ending.handed_to`、`duplicate → ending.duplicate_of`）。
    补记老 `escalated` 单时同样要这些字段，否则会写出缺接手方的记录。"""
    for e in vocab["endings"]:
        if e["value"] == kind:
            return list(e["requires"])
    return []


def check_enums(doc: dict, vocab: dict, args) -> None:
    """写入口也要查枚举：不在词表里的值一旦落盘，`--all` 只能事后发现，而它当时还是「合法」的。"""
    summary = getattr(args, "summary", None)
    if summary is not None:
        if not str(summary).strip():
            raise Fail("E_SCHEMA", "summary 不能为空", requirements=["summary"])
        if "summary" not in action_ids(doc, vocab):
            pass
    severity = getattr(args, "severity", None)
    if severity is not None:
        allowed = {s["value"] for s in vocab["severities"]}
        if severity not in allowed:
            raise Fail("E_SCHEMA", f"severity={severity!r} 不在词表里", requirements=sorted(allowed))
    when = getattr(args, "stop_reason", None)
    if when is not None:
        # 词表即全部：不再并上硬编码兜底。`closed_by_user` 已在 trace-status.yaml 的
        # stop_reasons 里；词表外新增值必须先改词表，写入口不私下放行。
        allowed = set(vocab.get("stopReasons") or [])
        if when not in allowed:
            raise Fail("E_SCHEMA", f"stop_reason={when!r} 不在词表里", requirements=sorted(allowed))
    if args.field == "sedimented":
        allowed = set(vocab.get("sedStates") or []) or {"none", "submitted", "knowledge", "archived"}
        if args.state not in allowed:
            raise Fail("E_SCHEMA", f"sedimented.state={args.state!r} 不在词表里", requirements=sorted(allowed))


def action_ids(doc: dict, vocab: dict) -> set:
    return {t["action"] for t in vocab["transitions"]}


def check_fields(doc: dict, action: dict, args) -> dict:
    """`fillable` 缺失就要本次提供；`mustExist` 缺失直接拒（面板据此给「先去回报」）。"""
    updates = {}
    missing = []
    for field in action["fillable"]:
        value = getattr(args, field.replace(".", "_"), None)
        if field == "fix_emitted" and isinstance(value, str):
            if value not in ("true", "false"):
                raise Fail("E_SCHEMA", "fix_emitted 只接受 true / false", requirements=["fix_emitted"])
            value = value == "true"
        if value is not None:
            updates[field] = value
        elif not _present(doc, field):
            missing.append(field)
    for field in action["mustExist"]:
        if not _present(doc, field):
            missing.append(field)
    if missing:
        raise Fail("E_SCHEMA", "缺少必填项：" + "、".join(missing), requirements=missing)
    return updates


def _present(doc: dict, field: str) -> bool:
    cur = doc
    for part in field.split("."):
        if not isinstance(cur, dict):
            return False
        cur = cur.get(part)
    if isinstance(cur, str):
        return bool(cur.strip())
    return cur is not None


# ── 主流程 ──────────────────────────────────────────────────────────────────
# 外置模式的写入器（dsh-plugins/dsh-sleuth-trace-offload/py/trace_offload_store.py）
# 按会话持有 traces/.offload-locks/<stem>.lock。这里必须拿同一把锁：只拿
# .transition-write 时两边各写各的，后台重算会覆盖刚写好的 sedimented。
# 目录锁的取法、等待与过期清理和写入器的 _lock_path/_acquire_lock 保持一致。
OFFLOAD_LOCK_DIR = ".offload-locks"
OFFLOAD_LOCK_WAIT_SEC = 20.0
OFFLOAD_LOCK_STALE_SEC = 120.0


def _rmtree_small(directory: Path) -> None:
    for entry in directory.iterdir():
        if entry.is_file():
            entry.unlink(missing_ok=True)
    try:
        directory.rmdir()
    except OSError:
        pass


def offload_lock_path(traces: Path, sid: str) -> Path:
    directory = traces / OFFLOAD_LOCK_DIR
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{sid}.lock"


@contextmanager
def offload_session_lock(traces: Path, sid: str):
    """与后台写入器互斥的按会话写锁；等不到或清理失败时都如实报错。"""
    lock = offload_lock_path(traces, sid)
    deadline = time.time() + OFFLOAD_LOCK_WAIT_SEC
    while True:
        try:
            os.mkdir(lock)
            (lock / "pid").write_text(str(os.getpid()), encoding="utf-8")
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > OFFLOAD_LOCK_STALE_SEC:
                    _rmtree_small(lock)
                    continue
            except FileNotFoundError:
                continue
            if time.time() > deadline:
                raise Fail("E_IO", f"等不到 trace 写锁：{lock}（后台写入器可能仍在写，稍后重试）")
            time.sleep(0.02)
    try:
        yield
    finally:
        _rmtree_small(lock)


def apply_transition(root: Path, traces: Path, sid: str, args) -> dict:
    """锁必须包住「读 → CAS → 生成 → 写 → 校验」整段。

    只锁写那一步时，两个窗口拿同一份 sha 都能通过 CAS，后写者用自己的旧快照覆盖前者的
    事件（评审复现：两次调用都 ok，文件里只剩 1 条事件）。所以这里先取锁再读文件。
    """
    if args.dry_run:
        return _apply_locked(root, traces, sid, args)
    with log_lock(traces / ".transition-write") as held:
        if not held:
            raise Fail("E_IO", "写锁不可用，已停止写入。" + log_lock_error())
        with offload_session_lock(traces, sid):
            return _apply_locked(root, traces, sid, args)


def _apply_locked(root: Path, traces: Path, sid: str, args) -> dict:
    vocab = load_vocab(root)
    if args.scheme_version and args.scheme_version != SCHEME:
        raise Fail("E_SCHEMA_VERSION", f"面板期望 {args.scheme_version}，脚本是 {SCHEME}")
    path = traces / (sid + ".yaml")
    if not path.exists():
        raise Fail("E_NOT_FOUND", "这一单不在这台机器上")
    raw = path.read_bytes()
    import hashlib
    sha = hashlib.sha256(raw).hexdigest()
    bom = raw.startswith(b"\xef\xbb\xbf")
    body = raw[3:] if bom else raw
    newline = "\r\n" if b"\r\n" in body else "\n"
    text = body.decode("utf-8").replace("\r\n", "\n")
    doc = load_text(text) or {}
    if args.expect_sha256 and args.expect_sha256 != sha:
        last = (doc.get("transitions") or [{}])[-1] if doc.get("transitions") else {}
        raise Fail("E_STATE_CHANGED", "这单在别处被改过",
                   current={"status": doc.get("status"), "sha256": sha,
                            "at": last.get("at"), "by": last.get("by"), "source": last.get("source")})
    if _has_yaml_anchor_or_alias(text):
        # safe_dump 会为共享对象写 &锚点 / *别名；文本定点替换若删/改锚点定义所在块，
        # 后续 compose 会因悬空别名失败或把文件写坏。先按解析值展开成无别名文本再编辑。
        text = _dump_without_aliases(doc)
        doc = load_text(text) or {}

    if args.to and args.to not in {x["value"] for x in vocab["statuses"]}:
        raise Fail("E_SCHEMA", "目标状态不在词表里", requirements=[x["value"] for x in vocab["statuses"]])
    content_info = None
    candidate_info = None
    retract_audit = None
    if getattr(args, "retract_report", False):
        new_text, before, retract_audit = apply_retract_report(doc, text, args, traces, vocab)
    elif args.field == "review":
        new_text, before = apply_review(doc, text, args, vocab)
    elif args.field == "report":
        new_text, before = apply_report(doc, text, args, vocab)
    elif args.field == "content":
        new_text, content_info = apply_content(doc, text, args)
        before = doc
    elif args.field == "candidate":
        new_text, before, candidate_info = apply_candidate(doc, text, args, root)
    elif args.field == "sedimented":
        if not args.state:
            raise Fail("E_SCHEMA", "需要一个 --state", requirements=["sedimented.state"])
        allowed = set(vocab.get("sedStates") or []) or {"none", "submitted", "knowledge", "archived"}
        if args.state not in allowed:
            raise Fail("E_SCHEMA", f"sedimented.state={args.state!r} 不在词表里", requirements=sorted(allowed))
        previous = doc.get("sedimented") if isinstance(doc.get("sedimented"), dict) else {}
        before_state = str(previous.get("state") or "none")
        before_case = str(previous.get("case_id") or "")
        before_inbox = str(previous.get("inbox_path") or "")
        after_case = "" if args.state == "none" else str(args.case_id or before_case)
        after_inbox = "" if args.state == "none" else str(args.inbox_path or before_inbox)
        stamp = now_iso()
        block = sedimented_block(doc, args.state, args.case_id or "", args.inbox_path or "")
        new_text = put_block(text, "sedimented", block)
        new_text = put_block(new_text, "updated_at", scalar_block("updated_at", stamp))
        if (before_state, before_case, before_inbox) != (args.state, after_case, after_inbox):
            history = [row for row in (doc.get("sediment_history") or []) if isinstance(row, dict)]
            entry = {"at": stamp, "from": before_state, "to": str(args.state),
                     "by": str(getattr(args, "by", "cli") or "cli"),
                     "source": str(getattr(args, "source", "cli") or "cli")}
            if after_case:
                entry["case_id"] = after_case
            if after_inbox:
                entry["inbox_path"] = after_inbox
            history.append(entry)
            new_text = put_block(new_text, "sediment_history", list_block("sediment_history", history))
        before = doc
    else:
        derived = derive(doc, set())
        allowed = actions_for(doc, vocab, derived)
        check_enums(doc, vocab, args)
        action = pick_action(doc, vocab, derived, args, allowed)
        cur_status = str(doc.get("status") or "unknown")
        # 「改收尾方式」与「补记收尾方式」在转移表里没有写死 kind：前者取目标收尾动作的
        # 候选，后者取当前状态允许的 ending_kinds。两处都在这里归一，面板拿到的仍是候选列表。
        if action["id"] == "correct-ending":
            # 目标收尾动作在 vocab 里（不在 allowed 里：allowed 只含当前状态合法的动作，
            # 终态时 close-* 都不在其中）。
            base = next((t for t in vocab["transitions"] if t["action"] == "close-" + str(args.to)), None)
            if base is None:
                raise Fail("E_SCHEMA", "改收尾方式需要一个具体的目标收尾动作", requirements=[])
            kinds = [base["ending"]] if base["ending"] else list(base["endingChoices"])
            action = {**action, "requires": base["requires"], "fillable": base["fillable"],
                      "mustExist": list(base["mustExist"]) + (
                          list(base["mustExistIfCase"]) if derived["caseKind"] == "case" else [])}
            choices = list(kinds)
            default = base.get("endingDefault")
        elif action["id"] == "backfill-ending":
            choices = [e["value"] for e in vocab["endings"] if cur_status in e["statuses"]]
            default = None
        else:
            choices = [c["value"] for c in action["endingChoices"]]
            default = action.get("endingDefault")
        ending = build_ending(choices, args, default) if choices else None
        if ending:
            action = {**action,
                      "requires": list(action["requires"]) + kind_requires(vocab, ending["kind"])}
        updates = check_fields(doc, action, args)
        if ending is not None and not args.backfill_ending and not args.correct_ending:
            current_ending = doc.get("ending") if isinstance(doc.get("ending"), dict) else {}
            same = {k: str(current_ending.get(k) or "") for k in ("kind", "handed_to", "duplicate_of", "note")}
            new = {k: str(ending.get(k) or "") for k in ("kind", "handed_to", "duplicate_of", "note")}
            if action["id"] != "reopen" and target_status_of(action, args) == cur_status and same == new and not updates:
                raise Fail("E_NO_CHANGE", "这次的收尾内容和当前记录一样，没有写入")
        events = [e for e in (doc.get("transitions") or []) if isinstance(e, dict)]
        at = now_iso()
        by = args.by or "cli"
        source = args.source or "cli"
        prev_ending = doc.get("ending") if isinstance(doc.get("ending"), dict) else None

        if args.reopen:
            events.append({"action": "reopen", "at": at, "from": cur_status, "to": "in_progress",
                           "ending": None, "prev_ending": prev_ending,
                           "by": by, "source": source, "note": args.note or ""})
            new_status = "in_progress"
            new_text = drop_key(text, "ending")
            new_text = put_block(new_text, "status", scalar_block("status", new_status))
        elif args.backfill_ending:
            events.append({"action": "backfill-ending", "at": at, "from": cur_status, "to": cur_status,
                           "ending": ending, "prev_ending": prev_ending,
                           "by": by, "source": source, "note": args.note or "补记收尾方式"})
            new_status = cur_status
            new_text = put_block(text, "ending", ending_block(ending))
            if cur_status == "resolved" and not str(doc.get("resolved_at") or "").strip():
                # 老 resolved 单常见缺 resolved_at；补记时一并补上（取补记时刻的日期），
                # 否则补出来的记录会被自己的 --all 判成「有事件但缺 resolved_at」。
                new_text = put_block(new_text, "resolved_at", scalar_block("resolved_at", today_iso()))
        else:
            if action["id"] == "correct-ending":
                target_status = str(args.to)
            else:
                target = [s for s in action["to"] if s != cur_status]
                if not target:
                    raise Fail("E_SCHEMA", "目标状态与当前状态相同")
                target_status = target[0]
            if target_status == cur_status and action["id"] != "correct-ending":
                raise Fail("E_SCHEMA", "目标状态与当前状态相同")
            if action["id"].startswith("close-") or action["id"] == "correct-ending":
                missing = _closing_gate_missing(doc, updates, args, ending)
                if missing:
                    raise Fail("E_GATE",
                               "收尾校验未通过：" + "；".join(_GATE_HINTS.get(m, m) for m in missing),
                               requirements=missing)
            if action["id"] == "correct-ending" and target_status != cur_status:
                # 跨状态：重开 + 收尾两条事件（历史可回放，不是原地改一个字）
                events.append({"action": "reopen", "at": at, "from": cur_status, "to": "in_progress",
                               "ending": None, "prev_ending": prev_ending,
                               "by": by, "source": source, "note": "改收尾方式：重新打开"})
                events.append({"action": action["id"], "at": at, "from": "in_progress", "to": target_status,
                               "ending": ending, "prev_ending": None,
                               "by": by, "source": source, "note": args.note or "改收尾方式：重新收尾"})
            else:
                events.append({"action": action["id"], "at": at, "from": cur_status, "to": target_status,
                               "ending": ending, "prev_ending": prev_ending,
                               "by": by, "source": source, "note": args.note or ""})
            new_status = target_status
            new_text = put_block(text, "status", scalar_block("status", new_status))
            new_text = put_block(new_text, "ending", ending_block(ending))
            if new_status == "resolved" and (cur_status != "resolved" or not str(doc.get("resolved_at") or "").strip()):
                new_text = put_block(new_text, "resolved_at", scalar_block("resolved_at", today_iso()))
            if (action["id"].startswith("close-") or action["id"] == "correct-ending") and args.stop_reason:
                new_text = put_block(new_text, "stop_reason",
                                     scalar_block("stop_reason", args.stop_reason))

        for field, value in updates.items():
            if field == "fix_emitted":
                value = bool(value) if not isinstance(value, bool) else value
            new_text = put_block(new_text, field, scalar_block(field, value))
        # 状态转移顺带改 summary 时也落一条修订：摘要写的是结论，静默覆盖会让「结论变过没」
        # 在面板上不可见。内容层（--field content）走自己的修订分支，这里只补转移这一路。
        if "summary" in updates and not tc.field_equal(doc.get("summary"), updates["summary"]):
            summary_revision = {
                "at": at,
                "by": by,
                "kind": "fact_corrected",
                "changes": [{
                    "target": "summary",
                    "before": tc._text(doc.get("summary")),
                    "after": tc._text(updates["summary"]),
                }],
                "reason": args.note or f"状态转移写入摘要（{cur_status} → {new_status}）",
                "hashes": {"summary": tc.canonical_hash(updates["summary"])},
            }
            revisions = [r for r in (doc.get("revisions") or []) if isinstance(r, dict)]
            revisions.append(summary_revision)
            new_text = put_block(new_text, "revisions", content_block("revisions", revisions))
        new_text = put_block(new_text, "updated_at", scalar_block("updated_at", now_iso()))
        history_path = append_history(traces, sid, events[-2:] if action["id"] == "correct-ending" and target_status != cur_status else events[-1:])
        folded_events, folded = fold_events(events)
        if folded:
            result_note = "折叠了 %d 条较早记录（完整历史：%s）" % (folded, history_path or "写入失败")
        else:
            result_note = ""
        new_text = put_block(new_text, "transitions", events_block(folded_events))
        before = doc

    if args.dry_run:
        if retract_audit is not None:
            return {"ok": True, "dryRun": True, "changed": ["feedback", "reports", "updated_at"],
                    "wouldLog": retract_audit["path"]}
        if content_info is not None:
            # content 的改动由深比较得出（不是「命令行给了哪些参数」），dry-run 也照实报。
            return {"ok": True, "dryRun": True, "changed": content_info["changed"],
                    "revision": content_info["revision"]}
        if candidate_info is not None:
            return {"ok": True, "dryRun": True, "changed": ["sediment_candidates", "updated_at"],
                    "candidate": candidate_info}
        changed = [k for k in ("status", "ending", "sedimented", "resolved_at", "stop_reason",
                               "summary", "severity", "fix_emitted") if getattr(args, k, None) is not None]
        return {"ok": True, "dryRun": True, "changed": changed}

    if True:
        tmp = path.with_suffix(".yaml.tmp")
        out_text = new_text
        if not text.endswith("\n") and out_text.endswith("\n"):
            out_text = out_text[:-1]
        try:
            preview = load_text(out_text)
        except Exception as exc:
            raise Fail("E_IO", "写入后校验失败，已回滚") from exc
        if not isinstance(preview, dict) or not verify_untouched(before, preview):
            raise Fail("E_IO", "写入后校验失败，已回滚")
        payload = out_text.replace("\n", newline).encode("utf-8")
        if bom:
            payload = b"\xef\xbb\xbf" + payload
        tmp.write_bytes(payload)
        if tmp.read_bytes() != payload:
            tmp.unlink(missing_ok=True)
            raise Fail("E_IO", "写盘后的内容与内存不一致，已放弃")
        os.replace(tmp, path)
    try:
        after_raw = path.read_bytes()
        after_body = after_raw[3:] if after_raw.startswith(b"\xef\xbb\xbf") else after_raw
        after = load_text(after_body.decode("utf-8")) or {}
    except Exception as exc:
        path.write_bytes(raw)
        raise Fail("E_IO", "写入后校验失败，已回滚") from exc
    if not isinstance(after, dict) or not verify_untouched(before, after):
        path.write_bytes(raw)
        raise Fail("E_IO", "写入后校验失败，已回滚")
    undo_logged = None
    if retract_audit is not None:
        try:
            log_path = Path(retract_audit["path"])
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(retract_audit["entry"], ensure_ascii=False, sort_keys=True) + "\n")
            undo_logged = True
        except OSError:
            undo_logged = False
    last = (after.get("transitions") or [{}])[-1]
    result = {"ok": True,
              "from": before.get("status"),
              "to": after.get("status"),
              "changed": sorted([k for k in TOUCHED if before.get(k) != after.get(k)]),
              "event": last,
              "current": {"status": after.get("status"), "ending": after.get("ending"),
                          "sha256": __import__("hashlib").sha256(
                              path.read_bytes()).hexdigest()}}
    if content_info is not None:
        # content 的 changed 按「深比较后真变了的字段」报（updated_at / revisions 是副作用，
        # 不混进语义改动里）；revision 是本条自动生成的修订记录。
        result["changed"] = content_info["changed"]
        result["revision"] = content_info["revision"]
    if candidate_info is not None:
        result["changed"] = ["sediment_candidates", "updated_at"]
        result["candidate"] = candidate_info
    if retract_audit is not None:
        result["undo_logged"] = undo_logged
    # 收尾自检：状态刚进入终态时，对当前这一单跑一遍字段检查，把问题当场报出来。
    # 不阻止收尾（写盘已经完成），也不改退出码；导入失败、清单读不到都只降级为警告。
    # 只查「从非终态进入终态」：补记/改收尾在已终态老单上重跑时不重复警告历史缺口。
    if (args.field is None
            and not is_terminal(vocab, str(before.get("status") or ""))
            and is_terminal(vocab, str(after.get("status") or ""))):
        try:
            from verify_trace_status import trace_field_warnings  # 收尾才用，避免常态加载校验链
            warnings = trace_field_warnings(root, after, sid)
        except Exception as exc:  # 自检坏了不能把一次已经写盘的成功收尾报成失败
            warnings = [f"字段自检没跑成：{exc}"]
        if warnings:
            result["warnings"] = warnings
    return result


def target_status_of(action: dict, args) -> str:
    if action["id"] == "correct-ending":
        return str(args.to or "")
    return action["to"][0] if action["to"] else ""


def append_history(traces: Path, sid: str, events: list[dict]) -> str:
    """把新事件追加到本机完整历史（JSON 行）。失败不阻断状态写入，但要在结果里说出来。"""
    try:
        folder = traces / HISTORY_DIR
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (sid + ".jsonl")
        with path.open("a", encoding="utf-8") as fh:
            for ev in events:
                fh.write(json.dumps(ev, ensure_ascii=False, sort_keys=True) + "\n")
        return str(path)
    except OSError:
        return ""


def fold_events(events: list[dict], keep: int = MAX_INLINE_TRANSITIONS) -> tuple[list[dict], int]:
    """主文件只留最近 `keep` 条；更早的折叠成一条汇总（保留起点状态与折叠条数）。"""
    if len(events) <= keep:
        return events, 0
    head = events[: len(events) - keep + 1]
    tail = events[len(events) - keep + 1:]
    summary = {
        "at": head[0].get("at"), "from": head[0].get("from"), "to": head[-1].get("to"),
        "folded": len(head), "note": "更早的 %d 次转移已折叠（完整记录见 .transition-history/）" % len(head),
    }
    return [summary] + tail, len(head)


def _payload_from_base64(token: str):
    """base64 → JSON 对象。返回 (payload, err)；err 是给人看的一句，三种手误分开说。"""
    raw = str(token or "")
    if not raw:
        return None, "base64 参数是空的"
    try:
        body = base64.b64decode(raw, validate=True).decode("utf-8")
    except Exception as exc:
        return None, "base64 参数解不开：" + str(exc)
    try:
        payload = json.loads(body)
    except Exception as exc:
        return None, "base64 解出来不是 JSON：" + str(exc)
    if not isinstance(payload, dict):
        return None, "payload 必须是对象，解出来是 " + type(payload).__name__
    return payload, None


def verify_untouched(before: dict, after: dict) -> bool:
    for key, value in before.items():
        if key in TOUCHED:
            continue
        if after.get(key) != value:
            return False
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="诊断状态转移的唯一写入口")
    ap.add_argument("session_id")
    ap.add_argument("--root", default=None, help="仓库根（默认脚本上一级；读 trace-status.yaml）")
    ap.add_argument("--traces", default=None, help="traces 目录（默认由主检出解析；测试与多检出不带 git 时用）")
    # 不加 choices：状态集合的唯一来源是 trace-status.yaml。这里只做语法层接收，
    # 合法性由 actions_for/转移表判定（加一个状态不必改这个文件）。
    ap.add_argument("--to", default=None)
    ap.add_argument("--kind", default=None, help="收尾方式（见 trace-status.yaml 的 ending_kinds）")
    ap.add_argument("--handed-to", default=None)
    ap.add_argument("--duplicate-of", default=None)
    ap.add_argument("--note", default=None)
    ap.add_argument("--summary", default=None)
    ap.add_argument("--severity", default=None)
    ap.add_argument("--fix-emitted", default=None, choices=["true", "false"])
    ap.add_argument("--stop-reason", default=None)
    ap.add_argument("--reopen", action="store_true")
    ap.add_argument("--correct-ending", action="store_true")
    ap.add_argument("--backfill-ending", action="store_true")
    ap.add_argument("--field", default=None,
                    choices=["sedimented", "outcome", "report", "review", "content", "candidate"])
    ap.add_argument("--content-file", default=None,
                    help="--field content 的输入文件：JSON，含 set / kind / reason / evidence；"
                         "内容不落命令行，省得中文与引号过 shell")
    ap.add_argument("--verdict", default=None)
    ap.add_argument("--review-note", default=None)
    ap.add_argument("--report-source", default=None)
    ap.add_argument("--report-result", default=None)
    ap.add_argument("--report-note", default=None)
    ap.add_argument("--retract-report", action="store_true",
                    help="撤销最近一条 reports 记录并恢复 feedback（只给刚提交后的撤销用）")
    ap.add_argument("--retract-source", default=None)
    ap.add_argument("--retract-result", default=None)
    ap.add_argument("--retract-note", default=None)
    ap.add_argument("--undo-log", default=None, help="撤销日志路径（默认 <traces>/.report-undo-log.jsonl）")
    ap.add_argument("--state", default=None)
    ap.add_argument("--case-id", default=None)
    ap.add_argument("--inbox-path", default=None)
    ap.add_argument("--candidate-index", type=int, default=None,
                    help="--field candidate：候选在 sediment_candidates 里的下标（0 起）")
    ap.add_argument("--candidate-summary", default=None,
                    help="--field candidate：候选摘要（与 trace 里逐字一致；唯一匹配才写）")
    ap.add_argument("--ref-id", default=None,
                    help="--field candidate：产出词条的 id（写进候选的 ref_id）")
    ap.add_argument("--revert-candidate", action="store_true",
                    help="--field candidate：把已标 produced 的 reference 候选还原为 proposed 并清掉 ref_id（PR 关闭/拒绝时用）")
    ap.add_argument("--by", default="cli", choices=["user", "agent", "cli"])
    ap.add_argument("--source", default="cli", choices=["panel", "cli", "agent", "import"])
    ap.add_argument("--expect-sha256", default=None)
    ap.add_argument("--scheme-version", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--payload-file", default=None,
                    help="从 JSON 文件读参数（面板写入用：避免把所有值拼进命令行）")
    ap.add_argument("--payload-base64", default=None,
                    help="从命令行读 base64 编码的 JSON 参数（复制命令用：单行 ASCII，与 shell 无关）")
    ap.add_argument("--payload-stdin", action="store_true",
                    help="从标准输入读 JSON 参数（复制命令用：here-doc）")
    args = ap.parse_args(argv)

    payload = None
    if args.payload_file:
        try:
            payload = json.loads(Path(args.payload_file).read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("payload 必须是对象")
        except Exception as exc:
            print(json.dumps({"ok": False, "code": "E_SCHEMA", "message": "参数文件读不了：" + str(exc)},
                             ensure_ascii=False) if args.json else "参数文件读不了：" + str(exc), file=sys.stdout if args.json else sys.stderr)
            return CODE_EXIT["E_SCHEMA"]
        finally:
            try:
                Path(args.payload_file).unlink()
            except OSError:
                pass
    elif args.payload_base64 is not None:
        # base64 先解成 UTF-8 字节再交给 json：不经过终端编码，中文不会被打成问号。
        # 三段分开报错——「解不开」「解出来不是 JSON」「不是对象」是三种不同的手误，
        # 合成一句读者只能猜。空串也走这里（`is not None`，不用真值判断：空串会被跳过，
        # 最后报成「不允许转到该状态」，看不出是参数没带）。
        payload, err = _payload_from_base64(args.payload_base64)
        if err:
            print(json.dumps({"ok": False, "code": "E_SCHEMA", "message": err}, ensure_ascii=False)
                  if args.json else err, file=sys.stdout if args.json else sys.stderr)
            return CODE_EXIT["E_SCHEMA"]
    elif args.payload_stdin:
        try:
            payload = json.loads(sys.stdin.read() or "{}")
        except Exception as exc:
            print(json.dumps({"ok": False, "code": "E_SCHEMA", "message": "标准输入的 JSON 读不了：" + str(exc)},
                             ensure_ascii=False) if args.json else "标准输入的 JSON 读不了：" + str(exc), file=sys.stdout if args.json else sys.stderr)
            return CODE_EXIT["E_SCHEMA"]
    if isinstance(payload, dict):
        # 命令行显式给的优先；payload 只补空位
        for key, value in payload.items():
            attr = {"to": "to", "kind": "kind", "handed_to": "handed_to", "duplicate_of": "duplicate_of",
                    "summary": "summary", "severity": "severity", "fix_emitted": "fix_emitted",
                    "note": "note", "stop_reason": "stop_reason", "by": "by", "source": "source",
                    "expect_sha256": "expect_sha256",
                    "report_source": "report_source", "report_result": "report_result",
                    "report_note": "report_note", "retract_source": "retract_source",
                    "retract_result": "retract_result", "retract_note": "retract_note",
                    "verdict": "verdict",
                    "review_note": "review_note", "content_file": "content_file",
                    "candidate_index": "candidate_index", "candidate_summary": "candidate_summary",
                    "ref_id": "ref_id", "revert_candidate": "revert_candidate"}.get(key)
            if attr and getattr(args, attr, None) in (None, ""):
                setattr(args, attr, value)
        if payload.get("reopen"):
            args.reopen = True
        if payload.get("revert_candidate"):
            args.revert_candidate = True

    root = Path(args.root) if args.root else Path(__file__).resolve().parents[1]
    if args.field == "outcome":
        print("PR2 才实现回报轴写入口；本 PR 只开放 --field sedimented", file=sys.stderr)
        return CODE_EXIT["E_SCHEMA"]
    try:
        traces = Path(args.traces) if args.traces else resolve_traces(root)
        result = apply_transition(root, traces, args.session_id, args)
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        elif args.field == "candidate":
            c = result.get("candidate") or {}
            excerpt = str(c.get("summary") or "")
            excerpt = excerpt[:36] + ("…" if len(excerpt) > 36 else "")
            who = f"第 {int(c.get('candidateIndex', 0)) + 1} 条 reference 候选"
            if c.get("reverted"):
                print(f"已撤销回写：{who} → proposed（原 ref_id：{c.get('previousRefId') or '无'}）｜摘要：{excerpt}")
            else:
                print(f"已回写：{who} → produced（{c.get('refId')}）｜摘要：{excerpt}")
        else:
            print(f"已记录：{result.get('from')} → {result.get('to')}（{args.session_id}）")
        if result.get("warnings"):
            print("收尾自检：以下字段不合格（不阻止收尾）", file=sys.stderr)
            for message in result["warnings"]:
                print("  - " + message, file=sys.stderr)
        return 0
    except Fail as exc:
        payload = {"ok": False, "code": exc.code, "message": exc.message, **exc.extra}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(exc.message, file=sys.stderr)
        return CODE_EXIT.get(exc.code, 2)
    except PermissionError as exc:
        # 文件级 PermissionError 不只来自「写不进去」：读 trace、开锁文件失败也走这里。
        # 消息说清是文件操作被拒，并带出路径与系统原因，读者才知道该修哪一处；
        # 面板再按 E_PERM 给「生成指令」兜底（会话里的 shell 可能仍能写）。
        where = str(exc.filename) if exc.filename else ""
        reason = exc.strerror or str(exc)
        message = ("文件操作被系统拒绝：" + where + "（" + reason + "）") if where \
            else ("文件操作被系统拒绝（" + reason + "）")
        payload = {"ok": False, "code": "E_PERM", "message": message}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(message, file=sys.stderr)
        return CODE_EXIT["E_PERM"]
    except Exception as exc:  # 未预期错误也要给稳定 code，面板才有一句人话
        payload = {"ok": False, "code": "E_IO", "message": str(exc)}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(str(exc), file=sys.stderr)
        return CODE_EXIT["E_IO"]


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
