#!/usr/bin/env python3
"""field_report.py —— 现场读数的格式、读写与聚合口径（单一事实源）。

为什么单独一个模块：这份数据的写入者（`metrics_field.py`）、生成器（`build_field.py`）、
体检器（`metrics_health.py`）与面板都要读同一套字段形状。口径写在三处就会漂三次，
而漂的那一次不报错——读数看起来照常，含义已经变了（见 `entry_activity.py` 头注的同一条理由）。

数据分三层：

  源        `metrics/field.d/<部署>-<YYYYMMDD-HHMM>.yaml`
            一台部署一次上报一份，进 git、随 PR 交；每份都是**该部署截至此刻的全量累计**。
  生成物    `metrics/field.yaml`
            由 `build_field.py` 从源重建：每台部署取最新一份，再按周把各部署的计数相加。
  本机状态  `.local/field-state.json`（gitignored，锚主检出）
            `metrics_field.py` 用它保存每个 session 的指标。晚到的回报改同一 session 的结论，
            trace 被清理也不会把历史一起抹掉——源文件只带聚合值，不带 session id。

为什么源文件带全量累计而不是增量：现场回报通常在诊断收尾之后才到（trace-status 的
`feedback.outcome` 先写 `pending`，人回报后才改 `resolved` / `not_resolved`）。增量口径下
这些晚到的结论永远不会进聚合，误诊率会恒为 0；全量累计让下一份报告自然覆盖旧结论，
中心侧只需要"每台部署取最新一份"，不需要在脚本里发明减法。
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

from _fs import atomic_write_text
from exec_log_path import log_lock, main_checkout

SOURCE_DIR_REL = Path("metrics") / "field.d"
GENERATED_REL = Path("metrics") / "field.yaml"
ROSTER_REL = Path("metrics") / "deployments.yaml"
STATE_REL = Path(".local") / "field-state.json"

SCHEMA = "ascend-sleuth-field/1"
DEPLOYMENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

#: 跨部署可交的字段（白名单）。带 id 的字段一律不进：`reference_detail`（词条 id）、
#: `triage_miss_sessions`（session id）留在本机；它们只服务本机排查与面板明细。
RATIO_FIELDS = ("routed_accuracy", "misdiagnosis_rate", "trace_completeness")
COUNT_FIELDS = ("sessions_total", "tier2_hit")
MAP_COUNT_FIELDS = ("feedback_capture", "triage_miss_classes")
FIELD_FIELDS = COUNT_FIELDS + RATIO_FIELDS + ("by_category_hit", "stop_reasons") + MAP_COUNT_FIELDS
FEEDBACK_KEYS = ("resolved", "not_resolved", "partial")
MISS_KEYS = ("lexical_gap", "semantic_path", "routed_unrecorded", "no_triage_event")
ROSTER_KEYS = ("id", "owner", "cadence_days", "joined_at", "note")
SOURCE_KEYS = ("deployment", "generated_at", "metrics", "sources", "notes", "skipped_traces",
               "skipped_entry_rows", "entries", "references")
#: 条目段只收有坏结局的条目：case 收 misdiagnosed>0，reference 收 fix_basis>0。
CASE_REVIEW_KEYS = ("selected", "loaded", "resolved", "misdiagnosed", "case_error",
                    "execution_error", "unattributed", "attribution_conflict")
REF_REVIEW_KEYS = ("lookups", "hit", "miss", "skipped", "fix_basis")


# ---------------------------------------------------------------- 形状与求和


def empty_metrics() -> dict:
    """一份"什么分母都没有"的累计值：比率是 None（不写 0 冒充）。"""
    return {
        "sessions_total": 0,
        "tier2_hit": 0,
        "routed_accuracy": None,
        "misdiagnosis_rate": None,
        "by_category_hit": {},
        "feedback_capture": {k: 0 for k in FEEDBACK_KEYS},
        "trace_completeness": None,
        "triage_miss_classes": {k: 0 for k in MISS_KEYS},
        "stop_reasons": {},
    }


def normalize_metrics(m: dict) -> dict:
    """只留白名单字段，形状归一：缺失的计数补 0，比率保留 None / {ok,total}。"""
    out = empty_metrics()
    if not isinstance(m, dict):
        return out
    for key in COUNT_FIELDS:
        val = m.get(key)
        out[key] = int(val) if isinstance(val, int) and not isinstance(val, bool) else 0
    for key in RATIO_FIELDS:
        val = m.get(key)
        if (isinstance(val, dict) and isinstance(val.get("ok"), int)
                and isinstance(val.get("total"), int)
                and 0 <= val["ok"] <= val["total"]):
            out[key] = {"ok": val["ok"], "total": val["total"]}
    cats = m.get("by_category_hit")
    if isinstance(cats, dict):
        out["by_category_hit"] = {
            str(c): {"hit": int(v.get("hit", 0) or 0), "total": int(v.get("total", 0) or 0)}
            for c, v in cats.items() if isinstance(v, dict)
        }
    for key, keys in (("feedback_capture", FEEDBACK_KEYS), ("triage_miss_classes", MISS_KEYS)):
        val = m.get(key)
        if isinstance(val, dict):
            out[key] = {k: int(val.get(k, 0) or 0) for k in keys}
    stops = m.get("stop_reasons")
    if isinstance(stops, dict):
        out["stop_reasons"] = {str(k): int(v or 0) for k, v in stops.items()}
    return out


def _add_ratio(acc, key: str, val) -> None:
    if not isinstance(val, dict):
        return
    total = int(val.get("total", 0) or 0)
    ok = int(val.get("ok", 0) or 0)
    cur = acc.get(key) or {"ok": 0, "total": 0}
    acc[key] = {"ok": cur["ok"] + ok, "total": cur["total"] + total}


def add_metrics(acc: dict, m: dict) -> dict:
    """把一个 session 或一台部署的计数加到 `acc` 上（纯加法；比率按 ok/total 加权）。"""
    for key in COUNT_FIELDS:
        acc[key] = int(acc.get(key, 0) or 0) + int(m.get(key, 0) or 0)
    for key in RATIO_FIELDS:
        _add_ratio(acc, key, m.get(key))
    cats = acc.get("by_category_hit") or {}
    for cat, val in (m.get("by_category_hit") or {}).items():
        cur = cats.get(cat) or {"hit": 0, "total": 0}
        cats[cat] = {"hit": cur["hit"] + int(val.get("hit", 0) or 0),
                     "total": cur["total"] + int(val.get("total", 0) or 0)}
    acc["by_category_hit"] = cats
    for key, keys in (("feedback_capture", FEEDBACK_KEYS), ("triage_miss_classes", MISS_KEYS)):
        cur = acc.get(key) or {k: 0 for k in keys}
        for k in keys:
            cur[k] = int(cur.get(k, 0) or 0) + int(((m.get(key) or {}).get(k)) or 0)
        acc[key] = cur
    stops = acc.get("stop_reasons") or {}
    for reason, n in (m.get("stop_reasons") or {}).items():
        stops[reason] = int(stops.get(reason, 0) or 0) + int(n or 0)
    acc["stop_reasons"] = stops
    return acc


def sum_metrics(items) -> dict:
    """多个 session / 多台部署的计数相加；分母为 0 的比率置 None（与 timeline 同一条约定）。"""
    acc = empty_metrics()
    for m in items:
        add_metrics(acc, m or {})
    for key in RATIO_FIELDS:
        val = acc.get(key)
        if not val or not val.get("total"):
            acc[key] = None
        else:
            acc[key] = {"ok": int(val["ok"]), "total": int(val["total"])}
    return acc


# ---------------------------------------------------------------- 本机状态


def state_path(root: Path) -> Path:
    return Path(main_checkout(Path(root)) or Path(root)) / STATE_REL


def load_state(root: Path):
    """→ (doc, error)。文件不存在返回 (None, None)；损坏返回 (None, 说明)。"""
    path = state_path(root)
    if not path.exists():
        return None, None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, f"{STATE_REL.as_posix()} 解析失败：{e}"
    if not isinstance(doc, dict) or not isinstance(doc.get("sessions"), dict):
        return None, f"{STATE_REL.as_posix()} 形状不对（缺 sessions 映射）"
    return doc, None


def save_state(root: Path, doc: dict) -> Path:
    path = state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    return path


# ---------------------------------------------------------------- 源与登记表


def source_dir(root: Path) -> Path:
    return Path(root) / SOURCE_DIR_REL


def load_roster(root: Path):
    """→ (entries, errors)。登记表必须有；空表是合法状态（通道未启用）。"""
    path = Path(root) / ROSTER_REL
    if not path.exists():
        return [], [f"{ROSTER_REL.as_posix()} 不存在：现场读数的部署登记表缺位"]
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as e:
        return [], [f"{ROSTER_REL.as_posix()} 解析失败：{e}"]
    raw = doc.get("deployments") if isinstance(doc, dict) else None
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        return [], [f"{ROSTER_REL.as_posix()} 的 deployments 应为列表"]
    entries, errors, seen = [], [], set()
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            errors.append(f"{ROSTER_REL.as_posix()} 第 {i + 1} 条不是映射")
            continue
        dep = str(item.get("id") or "").strip()
        if not DEPLOYMENT_ID_RE.match(dep):
            errors.append(f"{ROSTER_REL.as_posix()} 第 {i + 1} 条 id 非法（{dep!r}）")
            continue
        if dep in seen:
            errors.append(f"{ROSTER_REL.as_posix()} 里部署 id 重复：{dep}")
            continue
        seen.add(dep)
        owner = str(item.get("owner") or "").strip()
        if not owner:
            errors.append(f"{ROSTER_REL.as_posix()} 里 {dep} 缺 owner（登记一行就要有能找的人）")
            continue
        cadence = item.get("cadence_days", 14)
        if not isinstance(cadence, int) or isinstance(cadence, bool) or not 1 <= cadence <= 365:
            errors.append(f"{ROSTER_REL.as_posix()} 里 {dep} 的 cadence_days 应为 1..365 的整数")
            cadence = 14
        joined = item.get("joined_at")
        if joined is not None:
            try:
                date.fromisoformat(str(joined))
            except ValueError:
                errors.append(f"{ROSTER_REL.as_posix()} 里 {dep} 的 joined_at 不是 YYYY-MM-DD")
                joined = None      # 坏值不留给读端：体检按它算登记表年龄，会整轮崩掉
        left = item.get("left_at")
        if left is not None:
            try:
                date.fromisoformat(str(left))
            except ValueError:
                errors.append(f"{ROSTER_REL.as_posix()} 里 {dep} 的 left_at 不是 YYYY-MM-DD")
                left = None
        entries.append({"id": dep, "owner": owner, "cadence_days": cadence,
                        "joined_at": str(joined) if joined else None,
                        "left_at": str(left) if left else None,
                        "note": str(item.get("note") or "").strip() or None})
    return entries, errors


ROSTER_HEADER = (
    "# 现场读数的部署登记表：一行一台部署，追加式。\n"
    "# 首次上报时由 scripts/metrics_field.py 自动追加；也可以手工加行。\n"
    "deployments:\n"
)


def register_deployment(root: Path, dep: str, owner: str, cadence_days: int = 14,
                        today=None) -> bool:
    """首次上报时把部署追加进登记表（一行一条，配 merge=union）。

    返回 True 表示这次新增了；已存在返回 False。写前在锁内重读，避免两个进程各加一行。
    已有块状条目与 `deployments: []` 都能接：自动写入统一用一行流映射。
    """
    path = Path(root) / ROSTER_REL
    existing, existing_errors = ((load_roster(root)) if path.exists() else ([], []))
    if existing_errors:
        raise ValueError("登记表有问题，自动登记不重写：" + "；".join(existing_errors[:3])
                         + "——先修好 metrics/deployments.yaml 再重跑（不会覆盖现有条目；已有登记不受影响）")
    if any(entry["id"] == dep for entry in existing):
        return False
    joined = (today or date.today()).isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)

    def _line(entry):
        data = {"id": entry["id"], "owner": entry.get("owner") or "unknown",
                "cadence_days": int(entry.get("cadence_days") or 14)}
        if entry.get("joined_at"):
            data["joined_at"] = entry["joined_at"]
        if entry.get("left_at"):
            data["left_at"] = entry["left_at"]
        if entry.get("note"):
            data["note"] = entry["note"]
        return "- " + yaml.safe_dump(data, allow_unicode=True, sort_keys=False,
                                     default_flow_style=True, width=10 ** 6).strip()

    with log_lock(path):
        existing, existing_errors = ((load_roster(root)) if path.exists() else ([], []))
        if existing_errors:
            raise ValueError("登记表有问题，自动登记不重写：" + "；".join(existing_errors[:3])
                             + "——先修好 metrics/deployments.yaml 再重跑（不会覆盖现有条目）")
        if any(entry["id"] == dep for entry in existing):
            return False
        if path.exists():
            text0 = path.read_text(encoding="utf-8")
            if re.search(r"(?m)^\s*deployments:\s*\[(?!\s*\]).+\]\s*(?:#.*)?$", text0):
                raise ValueError("登记表用的是行内列表（deployments: [{…}]），自动登记不改写；"
                                 "先改成一行一条或块状再重跑（已有登记不受影响）")
        entries = list(existing) + [{"id": dep, "owner": owner or "unknown",
                                     "cadence_days": int(cadence_days or 14),
                                     "joined_at": joined, "left_at": None, "note": None}]
        # 整表重写成一行一条：块状旧条目 + 顶格追加会拼出非法 YAML。`deployments:` 之前的
        # 注释头保留；条目区统一重建，两种旧格式都能读进来。行内注释也兼容。
        if path.exists():
            text = path.read_text(encoding="utf-8")
            lines = text.splitlines()
            idx = next((i for i, line in enumerate(lines)
                        if re.match(r"^\s*deployments:\s*(?:\[\])?\s*(?:#.*)?$", line)), None)
            prefix = ("\n".join(lines[:idx]) + "\n") if idx is not None else (
                text if text.endswith("\n") else text + "\n")
        else:
            prefix = ROSTER_HEADER.split("deployments:")[0]
        body = "deployments:\n" + "\n".join(_line(e) for e in entries) + "\n"
        atomic_write_text(path, prefix + body)
    return True


def load_sources(root: Path):
    """→ (docs, errors)。每个 doc 多一个 `_path`（仓库相对路径，报错用）。"""
    base = source_dir(root)
    docs, errors = [], []
    if not base.is_dir():
        return docs, errors
    for f in sorted(base.glob("*.yaml")):
        rel = f"{SOURCE_DIR_REL.as_posix()}/{f.name}"
        try:
            doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as e:
            errors.append(f"{rel}: 解析失败：{e}")
            continue
        if not isinstance(doc, dict):
            errors.append(f"{rel}: 顶层应为映射")
            continue
        doc["_path"] = rel
        docs.append(doc)
    return docs, errors


def _validate_review_map(doc: dict, key: str, counters: tuple, rel: str) -> list:
    errors = []
    val = doc.get(key)
    if val is None:
        return errors
    if not isinstance(val, dict):
        return [f"{rel}: {key} 应为映射"]
    allowed = set(counters) | {"last_bad_week"}
    for eid, item in val.items():
        if not isinstance(item, dict):
            errors.append(f"{rel}: {key}.{eid} 应为映射")
            continue
        extra = sorted(set(item) - allowed)
        if extra:
            errors.append(f"{rel}: {key}.{eid} 有白名单外的键 {extra}")
        for k in counters:
            v = item.get(k)
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                errors.append(f"{rel}: {key}.{eid}.{k} 应为非负整数")
        lbw = item.get("last_bad_week")
        if lbw is not None and not re.match(r"^\d{4}-W\d{2}$", str(lbw)):
            errors.append(f"{rel}: {key}.{eid}.last_bad_week 应为 YYYY-Www")
        if key == "entries":
            if int(item.get("misdiagnosed", 0) or 0) < 1:
                errors.append(f"{rel}: entries.{eid} 只收 misdiagnosed>0 的条目")
            if (int(item.get("case_error", 0) or 0) + int(item.get("execution_error", 0) or 0)
                    > int(item.get("misdiagnosed", 0) or 0)):
                errors.append(f"{rel}: entries.{eid} 的归因数大于误诊数——"
                              f"先跑 settle_trace_feedback.py --apply 与 trace_entry_activity.py --apply")
        if key == "references" and int(item.get("fix_basis", 0) or 0) < 1:
            errors.append(f"{rel}: references.{eid} 只收 fix_basis>0 的条目")
    return errors


def validate_source(doc: dict) -> list:
    """一份现场报告的形状校验。报错要能让人知道改哪、下一步做什么。"""
    rel = doc.get("_path") or "现场报告"
    errors = []
    unknown = sorted(set(doc) - set(SOURCE_KEYS) - {"_path"})
    if unknown:
        errors.append(f"{rel}: 出现了白名单外的顶层字段 {unknown}")
    dep = str(doc.get("deployment") or "").strip()
    if not DEPLOYMENT_ID_RE.match(dep):
        errors.append(f"{rel}: deployment 非法（{dep!r}）")
    stamp = doc.get("generated_at")
    try:
        datetime.fromisoformat(str(stamp))
    except (TypeError, ValueError):
        errors.append(f"{rel}: generated_at 应为 ISO 8601 时间（{stamp!r}）")
    metrics = doc.get("metrics")
    if not isinstance(metrics, dict):
        errors.append(f"{rel}: metrics 应为映射")
        return errors
    skipped = doc.get("skipped_traces", 0)
    if not isinstance(skipped, int) or isinstance(skipped, bool) or skipped < 0:
        errors.append(f"{rel}: skipped_traces 应为非负整数（解析失败、没进累计的 trace 数）")
    skipped_rows = doc.get("skipped_entry_rows", 0)
    if not isinstance(skipped_rows, int) or isinstance(skipped_rows, bool) or skipped_rows < 0:
        errors.append(f"{rel}: skipped_entry_rows 应为非负整数（解析失败、没进条目段的源行数）")
    for key in FIELD_FIELDS:
        if key not in metrics:
            errors.append(f"{rel}: metrics 缺字段 {key}")
    for key in COUNT_FIELDS:
        val = metrics.get(key)
        if not isinstance(val, int) or isinstance(val, bool) or val < 0:
            errors.append(f"{rel}: metrics.{key} 应为非负整数")
    for key in RATIO_FIELDS:
        val = metrics.get(key)
        if val is None:
            continue
        if (not isinstance(val, dict) or not isinstance(val.get("ok"), int)
                or not isinstance(val.get("total"), int)
                or val["ok"] < 0 or val["total"] < 0 or val["ok"] > val["total"]):
            errors.append(f"{rel}: metrics.{key} 应为 {{ok,total}} 且 0<=ok<=total，或 null")
    cats = metrics.get("by_category_hit")
    if not isinstance(cats, dict):
        errors.append(f"{rel}: metrics.by_category_hit 应为映射")
    else:
        for cat, val in cats.items():
            if (not isinstance(val, dict) or not isinstance(val.get("hit"), int)
                    or not isinstance(val.get("total"), int)
                    or val.get("hit", 0) > val.get("total", 0)):
                errors.append(f"{rel}: by_category_hit.{cat} 应为 {{hit,total}} 且 hit<=total")
    for key, keys in (("feedback_capture", FEEDBACK_KEYS), ("triage_miss_classes", MISS_KEYS)):
        val = metrics.get(key)
        if not isinstance(val, dict):
            errors.append(f"{rel}: metrics.{key} 应为映射")
            continue
        extra = sorted(set(val) - set(keys))
        if extra:
            errors.append(f"{rel}: metrics.{key} 有白名单外的键 {extra}")
        for k in keys:
            if not isinstance(val.get(k), int) or isinstance(val.get(k), bool) or val.get(k, 0) < 0:
                errors.append(f"{rel}: metrics.{key}.{k} 应为非负整数")
    stops = metrics.get("stop_reasons")
    if not isinstance(stops, dict):
        errors.append(f"{rel}: metrics.stop_reasons 应为映射")
    else:
        for k, v in stops.items():
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                errors.append(f"{rel}: stop_reasons.{k} 应为非负整数")
    errors.extend(_validate_review_map(doc, "entries", CASE_REVIEW_KEYS, rel))
    errors.extend(_validate_review_map(doc, "references", REF_REVIEW_KEYS, rel))
    return errors


def parse_stamp(doc: dict):
    """源文件里的 generated_at → datetime；缺/坏返回 None（校验已先报过）。"""
    try:
        return datetime.fromisoformat(str(doc.get("generated_at")))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 生成物


def _week_of(stamp: datetime) -> str:
    iso = stamp.date().isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def week_end(week: str) -> date:
    year, num = week.split("-W")
    monday = date.fromisocalendar(int(year), int(num), 1)
    return monday + timedelta(days=6)


def _flatten(metrics: dict) -> dict:
    """把指标摊平到条目一层：面板的手写解析器只认一层键，嵌套只保留在 by_category_hit。"""
    return {key: metrics.get(key) for key in FIELD_FIELDS}


def case_meta(root: Path) -> dict:
    """读索引，给条目段补标题与类别；读不到返回空表（面板显示 id）。"""
    path = Path(root) / "knowledge" / "_index.yaml"
    if not path.exists():
        return {}
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    out = {}
    for _ns, cells in (doc.get("namespaces") or {}).items():
        for cat, cases in (cells or {}).items():
            for case in cases or []:
                if isinstance(case, dict) and case.get("id"):
                    out[str(case["id"])] = {"title": case.get("title"), "category": cat}
    return out


def entry_sections(root: Path, deployment: str, attribution: dict = None, problems=None):
    """本机条目记录 → 报告里的 `entries` / `references`（只收有坏结局的条目）。

    数据源是**源行**，不是生成物：生成物可能旧，读旧版本不会报错，只会少算条目。
    聚合调用 `entry_activity` 的同一套计数键，本机排行与中心复审因此同源。
    """
    import entry_activity as ea

    rows, read_problems = ea.read_source(root)
    if problems is not None:
        problems.extend(read_problems)
    cases, refs = {}, {}
    for row in rows:
        if str(row.get("deployment") or "") != deployment:
            continue
        week = row.get("_week") or ea.week_of_run(str(row.get("run") or ""))
        kind = row.get("kind")
        if kind == "case":
            cid = str(row.get("id") or "")
            if not cid:
                continue
            slot = cases.setdefault(cid, {"selected": 0, "loaded": 0, "resolved": 0,
                                          "misdiagnosed": 0})
            for k in ("selected", "loaded", "resolved", "misdiagnosed"):
                slot[k] += int(row.get(k, 0) or 0)
            if int(row.get("misdiagnosed", 0) or 0) > 0 and week:
                slot["last_bad_week"] = max(str(slot.get("last_bad_week") or ""), str(week))
        elif kind == "ref":
            rid = str(row.get("id") or "")
            if not rid:
                continue
            slot = refs.setdefault(rid, {"lookups": 0, "hit": 0, "miss": 0, "skipped": 0})
            for k in ("lookups", "hit", "miss", "skipped"):
                slot[k] += int(row.get(k, 0) or 0)

    attr = attribution or {}
    attr_cases = attr.get("cases") or {}
    for cid, slot in cases.items():
        got = attr_cases.get(cid) or {}
        slot["case_error"] = int(got.get("case_error", 0) or 0)
        slot["execution_error"] = int(got.get("execution_error", 0) or 0)
        slot["attribution_conflict"] = int(got.get("attribution_conflict", 0) or 0)
        # 未归因是派生量：误诊总数减去已知归因。晚到的归因会让它自然变小，不需要回写行。
        slot["unattributed"] = max(0, slot["misdiagnosed"] - slot["case_error"]
                                   - slot["execution_error"])
        if got.get("last_week"):
            slot["last_bad_week"] = max(str(slot.get("last_bad_week") or ""),
                                        str(got["last_week"]))

    for rid, got in (attr.get("refs") or {}).items():
        slot = refs.setdefault(rid, {"lookups": 0, "hit": 0, "miss": 0, "skipped": 0})
        slot["fix_basis"] = int(got.get("fix_basis", 0) or 0)
        if got.get("last_week"):
            slot["last_bad_week"] = max(str(slot.get("last_bad_week") or ""),
                                        str(got["last_week"]))

    entries = {cid: v for cid, v in cases.items() if v.get("misdiagnosed", 0) > 0}
    references = {rid: v for rid, v in refs.items() if v.get("fix_basis", 0) > 0}
    return entries, references


def build_view(sources: list, roster: list, case_meta_map: dict = None,
               review_window_days: int = 90):
    """源 + 登记表 → 生成物视图。返回 (view, errors)。纯函数，不读盘。"""
    errors = []
    roster_ids = {r["id"] for r in roster}
    # 每台部署保留**全部**报告（按时间升序）。周视图要取"截至当周结束的最新一份"，
    # 只看全局最新会把更早那一周的报告丢光（实测：dep-a 在 W49 与 W50 各一份，
    # W49 只剩别台部署的数，甚至整周消失）。
    reports = {}
    for doc in sources:
        doc_errors = validate_source(doc)
        if doc_errors:
            errors.extend(doc_errors)
            continue
        dep = str(doc["deployment"])
        if dep not in roster_ids:
            errors.append(f"{doc.get('_path')}: 部署 {dep} 没有在 {ROSTER_REL.as_posix()} 登记——"
                          f"先加一条（id / owner / cadence_days），否则这份报告进不了生成物")
            continue
        stamp = parse_stamp(doc)
        if stamp is None:
            continue
        reports.setdefault(dep, []).append((stamp, doc.get("_path"), doc))
    if errors:
        return None, errors
    for dep in reports:
        reports[dep].sort(key=lambda item: (item[0], item[1]))
    latest = {dep: items[-1] for dep, items in reports.items()}

    deployments = []
    for entry in sorted(roster, key=lambda r: r["id"]):
        got = latest.get(entry["id"])
        row = {"id": entry["id"], "owner": entry["owner"],
               "cadence_days": entry["cadence_days"],
               "last_report": got[0].isoformat() if got else None,
               "skipped_traces": int((got[2].get("skipped_traces") if got else 0) or 0),
               "skipped_entry_rows": int((got[2].get("skipped_entry_rows") if got else 0) or 0)}
        if entry.get("left_at"):
            row["left_at"] = entry["left_at"]
        if got:
            row.update(_flatten(normalize_metrics(got[2].get("metrics") or {})))
        deployments.append(row)

    weeks = []
    for week in sorted({_week_of(stamp) for items in reports.values() for stamp, _p, _d in items}):
        end = week_end(week)
        picked = {}
        for dep, items in reports.items():
            eligible = [item for item in items if item[0].date() <= end]
            if eligible:
                picked[dep] = eligible[-1][2]
        metrics = sum_metrics(normalize_metrics(d.get("metrics") or {}) for d in picked.values())
        row = {"week": week, "deployments": sorted(picked),
               "skipped_traces": sum(int(d.get("skipped_traces") or 0) for d in picked.values())}
        row.update(_flatten(metrics))
        weeks.append(row)

    # 条目级：只出跨部署合计，不出按部署明细；`deployments` 是"几台部署出过坏结局"的广度。
    merged_entries, merged_refs = {}, {}

    def _merge(target, doc_map, keys, dep):
        for eid, item in (doc_map or {}).items():
            slot = target.setdefault(str(eid), {k: 0 for k in keys})
            for k in keys:
                slot[k] += int(item.get(k, 0) or 0)
            slot.setdefault("_deployments", set()).add(dep)
            week = item.get("last_bad_week")
            if week:
                slot["last_bad_week"] = max(str(slot.get("last_bad_week") or ""), str(week))

    # 每台部署只取最新一份报告：报告本身是累计快照，历次报告相加会把计数乘三。
    for dep, (_stamp, _path, doc) in latest.items():
        _merge(merged_entries, doc.get("entries"), CASE_REVIEW_KEYS, dep)
        _merge(merged_refs, doc.get("references"), REF_REVIEW_KEYS, dep)

    entries = []
    meta = case_meta_map or {}
    for cid, slot in merged_entries.items():
        row = {"id": cid,
               **{k: int(slot.get(k, 0) or 0) for k in CASE_REVIEW_KEYS},
               "deployments": len(slot.get("_deployments") or ())}
        if slot.get("last_bad_week"):
            row["last_bad_week"] = slot["last_bad_week"]
        meta_row = meta.get(cid) or {}
        if meta_row.get("title"):
            row["title"] = meta_row["title"]
        if meta_row.get("category"):
            row["category"] = meta_row["category"]
        entries.append(row)
    entries.sort(key=lambda r: (str(r.get("last_bad_week") or ""), r["case_error"],
                                r["misdiagnosed"], r["id"]), reverse=True)
    references = []
    for rid, slot in merged_refs.items():
        row = {"id": rid,
               **{k: int(slot.get(k, 0) or 0) for k in REF_REVIEW_KEYS},
               "deployments": len(slot.get("_deployments") or ())}
        if slot.get("last_bad_week"):
            row["last_bad_week"] = slot["last_bad_week"]
        references.append(row)
    references.sort(key=lambda r: (str(r.get("last_bad_week") or ""), r["fix_basis"], r["id"]),
                    reverse=True)

    all_items = [item for items in reports.values() for item in items]
    as_of = max((item[0] for item in all_items), default=None)
    view = {"schema": SCHEMA,
            "as_of": as_of.isoformat() if as_of else None,
            "review_window_days": int(review_window_days),
            "deployments": deployments,
            "weeks": weeks}
    if entries:
        view["entries"] = entries
    if references:
        view["references"] = references
    return view, []


HEADER = (
    "# GENERATED by scripts/build_field.py —— 不要直接编辑本文件。\n"
    "# 源：metrics/field.d/<部署>-<时间>.yaml（一台部署一次上报一份全量累计快照）。\n"
    "# 口径：每台部署取最新一份；`weeks` 是**累计**口径——把截至当周结束时各部署的最新计数相加，\n"
    "#       不是在算当周增量（晚到的现场回报会改同一 session 的结论，累计口径不需要减法）。\n"
    "# 改法：改源文件（或在各部署跑 metrics_field.py --apply），然后重跑\n"
    "#       python3 scripts/build_field.py；CI 用 `--check` 校验生成物与源一致。\n"
)


def render_view(view: dict) -> str:
    """一条一行：面板的解析器是手写的，嵌套块状 YAML 要再多一层状态机；条目压成行内流映射后，
    读端只需逐行 `parseInlineMap`（与 `metrics/entry-activity.d/` 的「一行一条」同一个理由）。"""
    lines = [HEADER.rstrip("\n")]
    as_of = view.get("as_of")
    lines.append("as_of: " + (json.dumps(as_of, ensure_ascii=False) if as_of else "null"))
    lines.append(f"review_window_days: {int(view.get('review_window_days') or 90)}")
    for key, items in (("deployments", view.get("deployments") or []),
                       ("weeks", view.get("weeks") or []),
                       ("entries", view.get("entries") or []),
                       ("references", view.get("references") or [])):
        if not items:
            if key in ("deployments", "weeks"):
                lines.append(f"{key}: []")
            continue
        lines.append(f"{key}:")
        for item in items:
            flow = yaml.safe_dump(item, allow_unicode=True, sort_keys=False,
                                  default_flow_style=True, width=10 ** 6).strip()
            lines.append(f"  - {flow}")
    return "\n".join(lines) + "\n"


def write_view(root: Path, view: dict) -> Path:
    path = Path(root) / GENERATED_REL
    atomic_write_text(path, render_view(view))
    return path
