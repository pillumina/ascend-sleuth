"""工作台归因服务：从 Trace 找到值得改的区域，结果可带入实验配置。

两条归因来源，结果形状相同、可信程度分开标注：

- ``recorded-events``：抽取 trace 里已记录的 attribution 事件，按 ``regions.recommend`` 排序；
  不推断根因，trust 标 ``recorded-evidence``。
- ``agent``：工作台生成任务卡交给 Agent 读 trace，Agent 按 ``rsi.apply_attribution`` 的形状写回；
  导入时复用同一校验，trust 标 ``agent-inferred``，需要人复核。

Trace 只经 ``TraceSource`` 读取，未来换远端源不改这里。结果和任务只写运行时目录，标 local-only。
历史上缺的版本与环境字段显示为未记录，不补填。
"""

import json
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from _fs import atomic_write_text
from .regions import REGIONS, recommend, region_detail
from .rsi import apply_attribution, region_status
from .trace_source import LocalTraceSource
from .trace_state import ATTRIBUTION_SCHEMA, attribute_trace, snapshot_id

RESULT_SCHEMA = "workbench-attribution-v1"
TASK_SCHEMA = "workbench-attribution-task-v1"
# #670 的三档可信程度：现场核过 / 工程师说过 / 模型或脚本推断；拿不到来源时写 unknown。
WORKLOAD_TRUST = {"evidence": "verified", "user": "reported", "framework": "inferred"}
SUMMARY_LIMIT = 160


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _source(root, source):
    return source or LocalTraceSource(root, prefer_main=True)


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _explanation(value: Any) -> Dict[str, str]:
    """保存 Agent 的通俗解释；旧结果缺少解释时不代写、不推断。"""
    if not isinstance(value, dict):
        return {}
    return {key: value[key].strip()
            for key in ("title", "problem", "suggestion", "expectedBenefit", "uncertainty")
            if isinstance(value.get(key), str) and value[key].strip()}


def _fact(field: str, value: Any, source: str, trust: str) -> Dict[str, Any]:
    text = _text(value)
    if not text or text.lower() == "unknown":
        return {"field": field, "value": None, "source": source, "trust": "unknown"}
    return {"field": field, "value": text, "source": source, "trust": trust}


def trace_material(doc, source_id: str) -> Dict[str, Any]:
    """一条 trace 作为实验材料的身份、版本与环境；只读 header 的已记录字段。"""
    header = doc.header if isinstance(getattr(doc, "header", None), dict) else {}
    summary = _text(header.get("summary"))
    title = summary.splitlines()[0] if summary else ""
    actions = Counter(str(event.get("action")) for event in doc.events
                      if isinstance(event, dict) and event.get("action"))
    workload_source = _text(header.get("workload_type_source"))
    dirty = header.get("kb_rev_dirty")
    event_sessions = sorted({
        _text(event.get("harness_session")) for event in doc.events
        if isinstance(event, dict) and _text(event.get("harness_session"))
    })
    revisions = header.get("revisions")
    basis_seq = header.get("report_basis_seq")
    facts_count = header.get("facts_count")
    report_mode = header.get("report_mode")
    if report_mode is False:
        report_mode = "off"
    report_mode_text = _text(report_mode) or None
    return {
        "id": doc.id, "sha256": doc.sha256, "sourceId": source_id, "privacy": "local-only",
        "title": title[:SUMMARY_LIMIT] + ("…" if len(title) > SUMMARY_LIMIT else ""),
        "status": _text(header.get("status")) or None,
        "createdAt": _text(header.get("created_at")) or None,
        "traceProducer": _text(header.get("trace_producer")) or None,
        "traceSchema": _text(header.get("trace_schema")) or None,
        "topSession": _text(header.get("harness_session")) or _text(header.get("session_id")) or None,
        "sessions": event_sessions,
        "reportMode": report_mode_text,
        "reportStatus": _text(header.get("report_status")) or None,
        "reportBasisSeq": basis_seq if isinstance(basis_seq, int) and not isinstance(basis_seq, bool) else None,
        "reportBasisVersion": _text(header.get("report_basis_version")) or None,
        "factsFile": _text(header.get("facts_file")) or None,
        "factsCount": facts_count if isinstance(facts_count, int) and not isinstance(facts_count, bool) else None,
        "revisionCount": len(revisions) if isinstance(revisions, list) else None,
        "trace_producer": _text(header.get("trace_producer")) or None,
        "trace_schema": _text(header.get("trace_schema")) or None,
        "harness_session": _text(header.get("harness_session")) or None,
        "report_mode": report_mode_text,
        "report_status": _text(header.get("report_status")) or None,
        "report_basis_seq": basis_seq if isinstance(basis_seq, int) and not isinstance(basis_seq, bool) else None,
        "report_basis_version": _text(header.get("report_basis_version")) or None,
        "facts_file": _text(header.get("facts_file")) or None,
        "facts_count": facts_count if isinstance(facts_count, int) and not isinstance(facts_count, bool) else None,
        "events": len(doc.events),
        "actions": dict(sorted(actions.items())),
        "recordedAttributions": actions.get("attribution", 0),
        "knowledgeBase": {
            "rev": _text(header.get("kb_rev")) or None,
            "dirty": dirty if isinstance(dirty, bool) else None,
            "remoteRev": _text(header.get("kb_remote_rev")) or None,
        },
        "facts": [
            _fact("model", header.get("model"), "trace header", "verified"),
            _fact("category", header.get("detected_category"), "trace_begin 推断", "inferred"),
            _fact("platform", header.get("detected_platform"), "trace_begin 推断", "inferred"),
            _fact("framework", header.get("detected_framework"), "trace_begin 推断", "inferred"),
            _fact("workload_type", header.get("workload_type"),
                  "workload_type_source=" + (workload_source or "未记录"),
                  WORKLOAD_TRUST.get(workload_source, "unknown")),
        ],
    }


def catalog(root, source=None):
    source = _source(root, source)
    traces, errors = [], []
    for ref in source.list_traces():
        try:
            traces.append(trace_material(source.fetch_trace(ref), source.source_id))
        except Exception as exc:  # 一条坏 trace 不挡其余；界面列出原因
            errors.append({"id": ref.id, "sha256": ref.sha256, "error": str(exc)})
    traces.sort(key=lambda item: (item.get("createdAt") or "", item["id"]), reverse=True)
    return {"ok": True, "sourceId": source.source_id, "privacy": "local-only",
            "traces": traces, "errors": errors}


def _choose(source, selected) -> List[Any]:
    if not isinstance(selected, list) or not selected:
        raise ValueError("Select at least one trace")
    refs = {ref.id: ref for ref in source.list_traces()}
    chosen = []
    for item in selected:
        if not isinstance(item, dict) or item.get("id") not in refs:
            raise ValueError("Unknown trace selection")
        ref = refs[item["id"]]
        if item.get("sha256") != ref.sha256:
            raise ValueError("Trace changed; refresh the trace list")
        if ref not in chosen:
            chosen.append(ref)
    return chosen


def _directory(base, name: str = "") -> Path:
    directory = Path(base) / "workspace" / "attributions"
    return directory / name if name else directory


def trace_step(root, payload, source=None):
    """只返回已列出 Trace 的相邻三条原文；不接受文件路径，历史摘要必须匹配。"""
    source = _source(root, source)
    trace_id, step = payload.get("traceId"), payload.get("step")
    refs = {ref.id: ref for ref in source.list_traces()}
    if not isinstance(trace_id, str) or trace_id not in refs:
        raise ValueError("诊断记录不存在，请刷新记录列表")
    ref = refs[trace_id]
    if ref.path.resolve().parent != ref.path.parent.resolve():
        raise ValueError("诊断记录链接指向记录目录以外，不能读取")
    if not payload.get("sha256") or ref.sha256 != payload["sha256"]:
        raise ValueError("诊断记录已变化或缺少历史摘要，请重新分析后核对")
    doc = source.fetch_trace(ref)
    if isinstance(step, bool) or not isinstance(step, int) or not 1 <= step <= len(doc.events):
        raise ValueError("引用条目越界，请核对诊断记录")
    return {"ok": True, "traceId": doc.id, "sha256": doc.sha256,
            "step": step, "events": [
                {"position": index + 1, "event": doc.events[index]}
                for index in range(max(0, step - 2), min(len(doc.events), step + 1))]}


def _save(base, result: Dict[str, Any]) -> None:
    directory = _directory(base)
    directory.mkdir(parents=True, exist_ok=True)
    atomic_write_text(directory / (result["id"] + ".json"),
                      json.dumps(result, ensure_ascii=False, indent=2))


def _result(source, chosen, docs, engine: str, trust: str, regions, status: str,
            summary: str = "", task_id: Optional[str] = None) -> Dict[str, Any]:
    return {"id": uuid.uuid4().hex, "schema": RESULT_SCHEMA, "createdAt": _now(),
            "sourceId": source.source_id, "privacy": "local-only",
            "method": ATTRIBUTION_SCHEMA, "engine": engine, "trust": trust,
            "status": status, "summary": summary, "taskId": task_id,
            "snapshotId": snapshot_id(source.source_id, chosen),
            "materials": [trace_material(doc, source.source_id) for doc in docs],
            "attributions": [attribute_trace(doc) for doc in docs],
            "regions": regions}


def analyze(root, base, selected, source=None):
    """规则归因：只用 trace 里已记录的 attribution 事件。"""
    source = _source(root, source)
    chosen = _choose(source, selected)
    docs = [source.fetch_trace(ref) for ref in chosen]
    items = [attribute_trace(doc) for doc in docs]
    components: Dict[str, Dict[str, int]] = {}
    for item in items:
        for event in item["events"]:
            count = components.setdefault(event["component"], {"events": 0, "hard": 0})
            count["events"] += 1
            count["hard"] += int(event["hard"])
    regions = []
    for region in recommend(components):
        spec = REGIONS[region["region"]]
        evidence = [{"traceId": item["trace_id"], "kind": event["kind"], "hard": event["hard"],
                     "evidence": event["evidence"]}
                    for item in items for event in item["events"]
                    if event["component"] in spec.components]
        regions.append(dict(region, **region_detail(spec), evidence=evidence))
    status = region_status(components, regions) if components else "no_recorded_attribution"
    summary = (f"检查了 {len(docs)} 条 Trace，发现 {sum(len(item['events']) for item in items)} 条已记录归因事件，"
               f"对应 {len(regions)} 个可修改区域。" if regions else
               f"检查了 {len(docs)} 条 Trace，现有归因事件不足以推荐可修改区域；建议交给 Agent 分析原始步骤。")
    result = _result(source, chosen, docs, "recorded-events", "recorded-evidence", regions, status, summary=summary)
    _save(base, result)
    return {"ok": True, "result": result}


def _region_catalog() -> List[str]:
    return ["- `{}`（{}）：{}；对应组件 {}".format(
        spec.id, spec.target_kind, spec.description, "、".join(spec.components))
        for spec in REGIONS.values()]


def verify_citations(citations, docs):
    """核对引文位置与原文，不据此计算因果正确概率。step 是 trace 列表的 1 起始位置。"""
    if not isinstance(citations, list) or not citations:
        return {"method": "trace-quote-match-v1", "matched": 0, "total": 0,
                "rate": None, "checks": [], "meaning": "原文匹配率，不是归因正确概率"}
    indexed = {doc.id: doc for doc in docs}
    checks = []
    seen = set()
    for citation in citations:
        citation = citation if isinstance(citation, dict) else {}
        trace_id, step, quote = citation.get("traceId"), citation.get("step"), citation.get("quote")
        identity = json.dumps([trace_id, step, quote], ensure_ascii=False, sort_keys=True)
        if identity in seen:
            continue
        seen.add(identity)
        doc = indexed.get(trace_id) if isinstance(trace_id, str) else None
        reason = "matched"
        if doc is None:
            reason = "unknown_trace"
        elif isinstance(step, bool) or not isinstance(step, int) or not 1 <= step <= len(doc.events):
            reason = "invalid_step"
        elif not isinstance(quote, str) or len(quote.strip()) < 8:
            reason = "quote_too_short"
        else:
            def strings(value):
                if isinstance(value, str):
                    return [value]
                if isinstance(value, dict):
                    return [text for child in value.values() for text in strings(child)]
                if isinstance(value, list):
                    return [text for child in value for text in strings(child)]
                return []
            if not any(quote in value for value in strings(doc.events[step - 1])):
                reason = "quote_not_found"
        checks.append({"traceId": trace_id, "step": step, "quote": quote,
                       "matched": reason == "matched", "reason": reason})
    matched = sum(check["matched"] for check in checks)
    return {"method": "trace-quote-match-v1", "matched": matched, "total": len(checks),
            "rate": matched / len(checks), "checks": checks,
            "meaning": "原文匹配率，不是归因正确概率"}


def agent_task(root, base, selected, source=None):
    """生成 Agent 归因任务卡；Agent 读 trace 后把结论写到 outputPath，工作台再导入校验。"""
    source = _source(root, source)
    chosen = _choose(source, selected)
    task_id = uuid.uuid4().hex
    output = (_directory(base, "inbox") / (task_id + ".json")).resolve()
    task = {"schema": TASK_SCHEMA, "id": task_id, "createdAt": _now(),
            "sourceId": source.source_id, "snapshotId": snapshot_id(source.source_id, chosen),
            "traces": [{"id": ref.id, "sha256": ref.sha256, "path": str(Path(ref.path).resolve())}
                       for ref in chosen],
            "outputPath": str(output)}
    tasks = _directory(base, "tasks")
    tasks.mkdir(parents=True, exist_ok=True)
    atomic_write_text(tasks / (task_id + ".json"), json.dumps(task, ensure_ascii=False, indent=2))
    lines = [
        "# 从 Trace 归因到可修改区域",
        "",
        "读下列诊断 trace（只读，不修改、不上传），判断这些诊断里哪里做得不好、对应仓库里哪个可修改区域。",
        "",
        *["- `{}`（sha256 {}）".format(item["path"], item["sha256"][:12]) for item in task["traces"]],
        "",
        "可选区域只能从下表选：",
        "",
        *_region_catalog(),
        "",
        "把结论写成 JSON 到 `{}`，形状：".format(output),
        "",
        "```json",
        '{"summary": "用日常中文说明发生了什么、哪里值得改、还有什么不能确定", "regions": [{"region": "diagnose.routing_hints",',
        ' "evidence": "说明证据为什么指向这个区域",',
        ' "citations": [{"traceId": "<trace id>", "step": 1, "quote": "该步骤中至少八个字符的连续原文"}],',
        ' "traces": ["<trace id>"], "change": "供实验使用的完整修改建议，保留范围与限制",',
        ' "explanation": {"title": "一句话说清这条建议", "problem": "记录里发生了什么，为什么值得改",',
        ' "suggestion": "用简单的话说建议怎么改", "expectedBenefit": "改后希望有什么帮助，尚未验证",',
        ' "uncertainty": "现有证据还不能确定什么；已经纠正的问题也要说明"}}]}',
        "```",
        "",
        "约束：不要估算 confidence 或归因正确概率。每个区域提供 citations；step 为 trace 列表从 1 开始的位置。",
        "导入程序按 Trace 版本、步骤和原文逐条计算引文核验率=匹配的去重引文数/全部去重引文数；无引文时为未知。",
        "核验率只说明原文能否找到，不代表因果成立；Agent 回复列出引用位置，不自行宣称已核验。",
        "没有证据支持任何区域时写 `\"regions\": []` 并在 summary 说明缺什么证据，不要猜。",
        "summary 和每个区域的 explanation 是给实验人员直接看的，用日常中文说明，不把内部区域描述换个顺序照抄。",
        "先用具体经过讲清问题，再说建议。内部区域代号、output/reason、schema、pass 等放在 evidence/change 或引用原文中，不用它们解释它们自己。",
        "表达示例：把『必要检查缺证时保留待验证状态』写成『缺少关键证据时，先别认定原因』。这只是语言示例，不是本次 Trace 的结论，不得套用。",
        "explanation 每项一到两句；只解释实际证据支持的内容，不编造问题或收益，不把缺少反馈当成诊断失败。修改建议中，具体数字用于说明本次经过，不直接固化成通用规则。",
        "写完 JSON 后，必须在本次 Agent 回复中展示归因结果，不能只回复「已写入」。",
        "先用一段通俗中文总结主要问题和简单结论，区分已观察事实、推断和待核实项。语言与 explanation 保持一致。",
        "然后逐条解释：记录里发生了什么、建议怎么改、改后希望有什么帮助、还有什么不能确定。先说中文含义，区域代号与文件路径放在后面。",
        "依据另列 Trace 步骤与原文，完整技术限制与长证据按需补充，避免用一张塞满长句的表代替解释。",
        "推荐优先处理的区域并说明理由；预期收益不能写成已验证收益。",
        "没有可修改区域时明确说证据不足并说明缺什么。最后说明已写入结果，可回实验台导入。",
    ]
    return {"ok": True, "task": task, "instruction": "\n".join(lines)}


def _load(path: Path, schema: str) -> Dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != schema:
        raise ValueError("Unsupported attribution schema")
    return data


def agent_import(root, base, task_id, source=None):
    """导入 Agent 写回的归因：校验 trace 未变、区域合法、证据非空，再存成历史结果。"""
    source = _source(root, source)
    if not isinstance(task_id, str) or not task_id.isalnum():
        raise ValueError("Invalid attribution task id")
    path = _directory(base, "tasks") / (task_id + ".json")
    if not path.is_file():
        raise ValueError("Attribution task not found")
    task = _load(path, TASK_SCHEMA)
    if any(item.get("taskId") == task_id for item in history(base)["results"]):
        raise ValueError("This agent attribution was already imported")
    chosen = _choose(source, [{"id": item["id"], "sha256": item["sha256"]} for item in task["traces"]])
    output = Path(task["outputPath"])
    if not output.is_file():
        raise ValueError("Agent has not written the result yet: " + str(output))
    payload = json.loads(output.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Agent result must be a JSON object")
    raw = payload.get("regions")
    if not isinstance(raw, list):
        raise ValueError("Agent result needs a regions list")
    normalized = apply_attribution({"stages": {}}, payload)["agent_attribution"] if raw else []
    docs = [source.fetch_trace(ref) for ref in chosen]
    trace_ids = {ref.id for ref in chosen}
    regions = []
    for item, extra in zip(normalized, raw):
        spec = REGIONS[item["region"]]
        cited = [str(value) for value in (extra.get("traces") or []) if str(value) in trace_ids]
        regions.append(dict(region_detail(spec), region=spec.id, skill=spec.skill,
                            target_kind=spec.target_kind, hard=0, events=len(cited),
                            agentConfidence=extra.get("confidence"),
                            citationVerification=verify_citations(extra.get("citations"), docs),
                            explanation=_explanation(extra.get("explanation")),
                            change=_text(extra.get("change")),
                            evidence=[{"traceId": trace_id, "kind": "agent", "hard": False,
                                       "evidence": item["evidence"]}
                                      for trace_id in (cited or ["(未指明 trace)"])]))
    result = _result(source, chosen, docs, "agent", "agent-inferred", regions,
                     "actionable" if regions else "no_action",
                     summary=_text(payload.get("summary")), task_id=task_id)
    if result["snapshotId"] != task.get("snapshotId"):
        raise ValueError("Trace snapshot changed since the task was created")
    _save(base, result)
    return {"ok": True, "result": result}


def history(base):
    results, errors = [], []
    for path in sorted(_directory(base).glob("*.json")):
        try:
            results.append(_load(path, RESULT_SCHEMA))
        except (OSError, ValueError) as exc:
            errors.append({"id": path.stem, "error": str(exc)})
    imported = {item.get("taskId") for item in results}
    pending = []
    for path in sorted(_directory(base, "tasks").glob("*.json")):
        try:
            task = _load(path, TASK_SCHEMA)
        except (OSError, ValueError) as exc:
            errors.append({"id": path.stem, "error": str(exc)})
            continue
        if task["id"] not in imported:
            pending.append(dict(task, written=Path(task["outputPath"]).is_file()))
    return {"ok": True, "results": sorted(results, key=lambda item: item["createdAt"], reverse=True),
            "pending": sorted(pending, key=lambda item: item["createdAt"], reverse=True),
            "errors": errors}


def binding(base, draft):
    reference = draft.get("attribution")
    if not reference:
        return None
    if not isinstance(reference, dict):
        raise ValueError("Invalid attribution reference")
    result = next((item for item in history(base)["results"]
                   if item["id"] == reference.get("id")), None)
    if result is None or any(reference.get(key) != result.get(key)
                             for key in ("snapshotId", "sourceId")):
        raise ValueError("Attribution history does not match the selected reference")
    if not any(region["region"] == draft.get("component")
               and region["target_kind"] == draft.get("target")
               for region in result["regions"]):
        raise ValueError("Selected region is not recommended by this attribution")
    return result
