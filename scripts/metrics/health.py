#!/usr/bin/env python3
# metrics_health.py —— 指标闭环体检（新鲜度 / 越界 / 可解读性）
#
# 为什么需要（2026-09-10 审计实测）：
#   `docs/guide/metrics.md` 的组期流程是「跑 metrics_snapshot → 人复核 → 写当期源文件 → build_timeline → verify_metrics」。
#   实测按这个流程走一遍，**不会**被告知三类真问题：
#     ① 结构指标（容量/条数）已 10 天没进快照：快照 `case_total 52` vs 现实 **158**；
#        某格 `interrupt=85/30`（soft_cap 的 2.8 倍），而快照里那次还是 `36/30`；
#     ② 本期没有 live 快照（趋势断档，季度回顾读不到连续 live）；
#     ③ `feedback_capture` 全 0 → 命中率/误诊率**没有分母**，"0/3 = 零误诊"是假绿。
#   `verify_metrics.py` 只验结构（period 唯一 / 字段白名单 / 比例字段合法），
#   不判这三件事 —— 即"数据 → 判据 → 动作"这条腿上**没有检测器**，指标坏了只能靠人
#   季度回顾时想起来。本脚本补这条腿：判据一律读 `metrics/gates.yaml`（数据，不写死）。
#
# 退出码：默认 0（报告即真相）；`--check` 时只有越界（容量/反馈下限）或检测器自身未评估 → 非零；
# 新鲜度与记录陈旧只作提醒，不参与退出码（知识整理节律由人按需决定）。
#   **不进 CI**：较长时间没有新快照是正常状态，硬门会假红；它服务于知识整理与季度回顾。
#
# 用法：
#   python3 scripts/metrics_health.py            # 人读体检
#   python3 scripts/metrics_health.py --check    # 有 ✗ 则非零（供 groom/回顾脚本判）
#   python3 scripts/metrics_health.py --json

import argparse
import json
from dataclasses import dataclass, field as dc_field
from datetime import date
from pathlib import Path

from _gates import duplicate_ids
from _yaml import load_file   # 解析后端单一事实源（快路径见 _yaml.py）
import metrics_snapshot as MS

# 本体检器**实现了哪些判据 dimension / readability rule**——写成集合，用来对照 `gates.yaml`
# 实际声明的条目。gates.yaml 里新增一条判据而这里没实现时，`--check` 报 2（不可判定），
# 而不是安静地"没有越界"（EV-2026-055 的教训：检测腿断了自己不会喊）。
IMPLEMENTED_GATE_DIMENSIONS = {"capacity_cell_read_tok", "capacity_fallback_read_tok",
                               "feedback_capture_total", "entry_activity_age_days"}
IMPLEMENTED_READABILITY_RULES = {"total_gt_0", "any_gt_0", "source_nonzero"}
# 容量两线的兜底阈值：只在 `cell_read_*_tok` 闸门缺失时才用到（正常路径读 gates.yaml）。
# **定义只有一处**：`index_read_cost.py` 是成本量的家（本 PR 自己的论点——同一个量两处定义，
# 必有一处先腐烂；预核 2026-09-29 指出这里曾各写一份）。
from index_read_cost import DEFAULT_HARD_TOK as HARD_TOK_FALLBACK, SOFT_TOK as SOFT_TOK_FALLBACK  # noqa: E402
from _cli import main_entry


def load_yaml(path: Path, errors: list = None):
    """读 YAML；解析失败**记进 errors**，不静默当成空文档。

    原先这里 `except Exception: return {}` —— 于是 gates.yaml 一旦语法坏掉，
    判据变成 0 条、体检器报 "clean（判据全部评过）"：**检测器的配置读坏了它自己不会喊**，
    正是本卡要消灭的那类假绿（实测：一份被写坏缩进的 gates.yaml 让整轮体检全绿）。
    """
    try:
        return load_file(path) or {}
    except Exception as e:
        if errors is not None:
            errors.append(f"{path.name} 读取/解析失败（{type(e).__name__}: {e}）——判据不可读，"
                          f"本轮体检的\"无越界\"结论不成立")
        return {}


def age_days(recorded_at):
    if not recorded_at:
        return None
    try:
        return (date.today() - date.fromisoformat(str(recorded_at)[:10])).days
    except ValueError:
        return None


def op_holds(op: str, value, threshold) -> bool:
    if op == ">":
        return value > threshold
    if op == ">=":
        return value >= threshold
    if op == "<":
        return value < threshold
    if op == "<=":
        return value <= threshold
    if op == "==":
        return value == threshold
    return False


def ea_generated_rel() -> str:
    """记录生成物的目录（人话输出里点明读的是哪一份）。"""
    from . import entries as _ea
    return str(_ea.GENERATED_DIR_REL)


def week_monday(week: str):
    """ISO 周标签（`2026-W42`）→ 那一周的周一；解析不出返回 None。"""
    try:
        return date.fromisocalendar(int(week[:4]), int(week[6:]), 1)
    except (ValueError, IndexError, TypeError):
        return None


def record_layer(root: Path):
    """使用记录层的现状 → (anchor_week, age_days, score_meta)。

    读的是记录**生成物**（`metrics/entry-activity/<部署>.yaml`）与 `score_entries.py` 的算分结果：
    分数已不在案例本体里，所以「分数是不是退回先验了」这件事只有这一处能判。
    """
    try:
        import score_entries
        res = score_entries.compute(root)
        _recs, anchor, _deps = score_entries.load_records(root)
        return anchor, (date.today() - week_monday(anchor)).days if week_monday(anchor) else None, res["meta"]
    except Exception as e:
        return None, None, {"error": f"{type(e).__name__}: {e}"}


def latest_by(periods, pred):
    """取"最新"的一期：先比 recorded_at，**同日期时以列表位置为准**（聚合按 recorded_at 升序生成，
    位置靠后的更新）。实测踩过：两期 recorded_at 同为 2026-08-31，只比日期会挑中较早那期。"""
    cands = [(i, p) for i, p in enumerate(periods) if pred(p)]
    if not cands:
        return None
    return max(cands, key=lambda ip: (str(ip[1].get("recorded_at") or ""), ip[0]))[1]


def check_no_data(periods):
    """一层：数据底座本身有没有东西。"""
    out = []
    live = [p for p in periods if p.get("kind") == "live"]
    structural = [p for p in periods if "case_total" in (p.get("metrics") or {})]
    out.append(("ok" if live else "fail", "live 快照", f"{len(live)} 期" if live else "0 期 —— 趋势与季度回顾都无从谈起"))
    out.append(("ok" if structural else "fail", "结构快照（容量/条数）",
                f"{len(structural)} 期" if structural else "0 期 —— 容量治理没有趋势通道"))
    return out


def count_reference_entries(root: Path):
    """无子进程的 reference 词条计数（降级用）。

    口径**复用权威实现**（`verify_references.py` 里那个函数），不再自己写一份 rglob 规则——
    原先写重复规则时实测 127 vs 权威 130：error-code 词条有 `references/<type>/<family>/x.yaml`
    这一层嵌套，自己那份漏了。**降级值必须与权威值同口径**，否则"已标注口径"仍会误导读者；
    而避免漂移的办法不是"对齐两份规则"，是**只留一份**。
    """
    try:
        import verify_references as VR
        return VR.count_entries(root / "references")
    except Exception:
        # 连 import 都不成（脚本被裁剪）→ 如实返回"取不到"，不猜一个数
        return None


def collect_structural_safe(root: Path):
    """`MS.collect_structural` 的防御包装：**任何**异常都变成"这一块拿不到"，而不是崩掉整轮体检。

    为什么（2026-09-11 实测事故）：诊断面板在执行体检时，`collect_structural` 内部抛异常
    （该函数会用 `subprocess.run(capture_output=True)` 跑 verify_references.py——受限执行环境里
    子进程/管道可能被拒），异常直接冒到模块级 → 整个脚本 traceback、面板上只剩一截看不懂的报错，
    **连容量越界这种最要命的信号都一起没了**。体检器的职责是"能判的判、不能判的如实说"，
    不是"一个次要数字拿不到就整体不工作"。
    返回 (out, notes)：out 至少含 case_total / reference_total / capacity_by_ns / 口径标注。
    """
    notes = []
    out = {"case_total": None, "reference_total": None, "capacity_by_ns": {},
           "reference_source": None, "capacity_source": None}
    try:
        got, s_notes = MS.collect_structural(root)
        if isinstance(got, dict):
            out.update(got)
            # s_notes 如实记录结构侧拿不到的部分（索引缺失 / verify_references 跑不了），
            # 它们进 broken → 退出码 2。同一件事只报一次：这里不再另加"结构侧采集失败"。
            notes.extend(s_notes or [])
        else:
            notes.append(f"collect_structural 返回 {type(got).__name__}（预期 dict 元组）")
    except Exception as e:
        # 保持**单行**：这个字符串会进面板的错误行，多行会把版面撑爆
        msg = " ".join(str(e).split())
        # 这条文案会直接进面板的错误行（用户可见）——不写 Markdown 星号（会渲染成字面量）
        notes.append(f"结构侧采集失败（{type(e).__name__}: {msg[:200]}）——容量判据本轮未被评估")
    if out.get("reference_total") is None:
        fallback = count_reference_entries(root)
        if fallback is not None:
            out["reference_total"] = fallback
            out["reference_source"] = "降级计数（复用 verify_references 的计数实现，非权威校验通过）"
            notes.append("reference 词条数取不到权威校验值，已降级为同口径直接计数")
    return out, notes


# 面向用户的中文名：**命名空间与类别是框架侧的机器标识**（inference/vllm-ascend、interrupt），
# 直接端给读者等于让人读目录名。这里只做展示层翻译，不改任何数据与判据。
NS_LABEL = {
    "inference/vllm-ascend": "推理 · vllm-ascend",
    "inference/sglang": "推理 · sglang",
    "training/mindspeed-llm": "训练 · mindspeed-llm",
    "training/verl": "训练 · verl",
    "common": "通用",
}
CATEGORY_LABEL = {
    "interrupt": "中断类报错",
    "precision": "精度问题",
    "performance": "性能问题",
}


def ns_label(ns: str) -> str:
    return NS_LABEL.get(ns, ns)


def cat_label(cat: str) -> str:
    return CATEGORY_LABEL.get(cat, cat)


@dataclass
class _Inputs:
    """读侧结果：判据、新鲜度阈值、可解读性规则、期列表、读取错误。"""
    gates: list
    fresh: dict
    readability: list
    periods: list
    load_errors: list
    field: dict = dc_field(default_factory=dict)


@dataclass
class _Capacity:
    """容量面的计算结果：量出来的行、命中的判据、量不出的格子与现算错误。"""
    cells: list
    fallbacks: list
    hits: dict
    unmeasurable: list
    fb_unmeasurable: list
    structural_unavailable: bool
    live_ok: bool
    prev_cells: dict
    notes: list


@dataclass
class _Audit:
    """判据覆盖面与退出码：哪些判据被评估过、哪些没评过（不可判定）。"""
    broken: list
    gate_audit: list
    readability_audit: list
    exit_code: int


def _load_inputs(root: Path) -> _Inputs:
    """读侧：gates.yaml / timeline.yaml 与配置读取错误。"""
    load_errors = []       # 配置文件读不动的如实记录（进 broken，退出码 2）
    gates_doc = load_yaml(root / "metrics" / "gates.yaml", load_errors)
    gates = gates_doc.get("gates") or []
    for gid in duplicate_ids(gates):
        load_errors.append(f"gates.yaml 里判据 id 重复：{gid}——重复条目只取第一条的阈值，其余静默失效")
    fresh = gates_doc.get("freshness") or {}
    readability = gates_doc.get("readability") or []
    field_gates = gates_doc.get("field") or {}
    timeline = load_yaml(root / "metrics" / "timeline.yaml", load_errors)
    periods = timeline.get("periods") or []
    if not gates and (root / "metrics" / "gates.yaml").exists() and not load_errors:
        load_errors.append("gates.yaml 里没有任何闸门条目（文件存在但 gates 为空）——判据全部缺席")
    return _Inputs(gates, fresh, readability, periods, load_errors, field_gates)


def _select_latest(periods):
    """取最新一期：诊断侧 live 快照与结构侧（容量/条数）快照各一条。"""
    return (latest_by(periods, lambda p: p.get("kind") == "live"),
            latest_by(periods, lambda p: "case_total" in (p.get("metrics") or {})))



def _field_readability_findings(view: dict) -> list:
    """诊断侧指标的可解读性：现场读数最新一周有无反馈回报 / 未回报缺口。"""
    weeks = (view or {}).get("weeks") or []
    if not weeks:
        return []
    latest_metrics = weeks[-1]
    feedback_counts = latest_metrics.get("feedback_capture") if isinstance(latest_metrics, dict) else None
    feedback_total = (sum(int(v or 0) for v in feedback_counts.values()
                          if isinstance(v, int) and not isinstance(v, bool))
                     if isinstance(feedback_counts, dict) else 0)
    hit_total = int(latest_metrics.get("tier2_hit") or 0)
    unreported = int(latest_metrics.get("unreported_hits") or 0)
    pending = int(latest_metrics.get("pending_hit_sessions") or 0)
    if hit_total and feedback_total == 0 and pending == 0:
        return [("warn", "现场读数",
                 "最新现场读数有命中但没有任何反馈回报：误诊率不可解读（不是零误诊）",
                 "回报 fix 结果后在部署上重跑 python3 scripts/metrics_field.py --apply", None)]
    if unreported > 0:
        gap = f"（其中挂账待回报 {pending} 个）" if pending else ""
        return [("warn", "现场读数",
                 f"有 {unreported} 个命中单未回报{gap}：误诊率只覆盖已回报部分",
                 "回报 fix 结果后重跑上报；未回报单不进误诊率分母", None)]
    return []


def _compute_field(root: Path, field_gates: dict):
    """现场读数面：生成物的新鲜度与缺口。只出 warn——中心不能强迫另一台机器跑命令。

    读的是生成物 `metrics/field.yaml`（每台部署取最新一份、按周累计后的那份），与面板、体检的
    反馈闸门同一份读源——此前这里直接读源目录 `metrics/field.d/`，源与生成物不一致时（没重建、
    或某份报告形状坏掉被 `build_field.py` 拒收）体检与面板会给出两个不同的答案。源本身的形状
    由 `build_field.py --check`（CI）把关，这里不再重复判；缺生成物就按"通道未启用"报。
    判据数值在 `metrics/gates.yaml` 的 `field:` 段。
    """
    from . import field as fr

    findings = []
    view = fr.load_view(root)
    if view is None:
        # 不读源文件；只看目录里有没有报告，好把"还没人上报"与"有报告但没重建"分开说。
        has_reports = any(fr.source_dir(root).glob("*.yaml")) if fr.source_dir(root).is_dir() else False
        if has_reports:
            findings.append(("warn", "现场读数",
                             "metrics/field.yaml 不存在：已有部署报告但生成物未重建",
                             "python3 scripts/build_field.py", None))
        else:
            findings.append(("warn", "现场读数",
                             "现场读数通道未启用：还没有任何部署报告",
                             "知识整理收尾跑 python3 scripts/metrics_field.py --apply，报告随 PR 提交",
                             None))
        return findings, {"enabled": False, "deployments": 0, "reports": 0, "last_report": None,
                          "per_deployment": [], "local_deployment": None, "review_window_days":
                          int(field_gates.get("review_window_days", 90)),
                          "stale_days": int(field_gates.get("report_stale_days", 14)),
                          "overdue": 0, "case_review": 0, "execution_leads": 0, "reference_leads": 0}, None

    latest = {}
    for row in view.get("deployments") or []:
        stamp = fr.parse_stamp({"generated_at": row.get("last_report")})
        if row.get("id") and stamp:
            latest[str(row["id"])] = stamp
    skipped = sum(int(d.get("skipped_traces") or 0) for d in (view.get("deployments") or []))
    if skipped:
        findings.append(("warn", "现场读数",
                         f"现场报告里有 {skipped} 条 trace 解析失败，没进分母",
                         "看该部署 metrics_field.py 的 stderr；修好 trace 或删掉坏文件后重跑上报",
                         None))
    stale = int(field_gates.get("report_stale_days", 14))
    today = date.today()
    if not latest:
        findings.append(("warn", "现场读数",
                         "现场读数通道未启用：还没有任何部署报告",
                         "知识整理收尾跑 python3 scripts/metrics_field.py --apply，报告随 PR 提交",
                         None))
    overdue = []
    for dep, stamp in sorted(latest.items()):
        age = (today - stamp.date()).days
        if age > stale:
            overdue.append((dep, age))
    if overdue:
        findings.append(("warn", "现场读数",
                         f"{len(overdue)} 台部署最近一份报告超过 {stale} 天",
                         "在这些部署上跑 python3 scripts/metrics_field.py --apply，把报告随 PR 交上来",
                         None))

    # 本机视角：用户配置或旧 .local 里有标识才出这条；只提示自己，不点名别人。
    from .entries import deployment as deployment_id
    local = deployment_id(root, create=False)
    if local:
        stamp = latest.get(local)
        if stamp is None:
            findings.append(("warn", "现场读数", "本部署还没有上报",
                             "跑 python3 scripts/metrics_field.py --apply，把新生成的报告随 PR 提交", None))
        else:
            age = (today - stamp.date()).days
            if age > stale:
                findings.append(("warn", "现场读数",
                                 f"本部署上次上报是 {age} 天前（上限 {stale} 天）",
                                 "跑 python3 scripts/metrics_field.py --apply，把新生成的报告随 PR 提交",
                                 None))
    # 条目级复审：只算窗口内有坏结局的条目；计数仍报累计，窗口只决定行动面。
    window = int(field_gates.get("review_window_days", 90))
    entries = (view or {}).get("entries") or []
    references = (view or {}).get("references") or []

    def _recent(week) -> bool:
        if not week:
            return False
        try:
            end = fr.week_end(str(week))
        except (ValueError, IndexError):
            return False
        return (today - end).days <= window

    case_review = [e for e in entries
                   if int(e.get("case_error", 0) or 0) > 0 and _recent(e.get("last_bad_week"))]
    exec_leads = [e for e in entries
                  if int(e.get("case_error", 0) or 0) == 0
                  and int(e.get("execution_error", 0) or 0) > 0
                  and _recent(e.get("last_bad_week"))]
    ref_leads = [r for r in references
                 if int(r.get("fix_basis", 0) or 0) > 0 and _recent(r.get("last_bad_week"))]
    if case_review:
        findings.append(("warn", "现场读数",
                         f"{len(case_review)} 条 case 在最近 {window} 天内有 case_error 归因，待复审",
                         "在指标页「现场读数」看明细；复审后改 case 或标 rejected，不自动退休",
                         None))
    if exec_leads:
        findings.append(("warn", "现场读数",
                         f"{len(exec_leads)} 条条目同期只有 execution_error 归因",
                         "改 skill 或流程，不要改 case；明细里标了「执行错为主」", None))
    if ref_leads:
        findings.append(("warn", "现场读数",
                         f"{len(ref_leads)} 条 reference 有 fix_basis 归因",
                         "按词条复审；这是线索不是判决，不自动退役", None))

    findings.extend(_field_readability_findings(view))
    state = {
        "enabled": bool(latest),
        "deployments": len(latest),
        "reports": len(latest),
        "last_report": max(latest.values()).isoformat() if latest else None,
        "per_deployment": [
            {"id": dep,
             "last_report": stamp.isoformat(),
             "age_days": (today - stamp.date()).days}
            for dep, stamp in sorted(latest.items())
        ],
        "local_deployment": local or None,
        "review_window_days": window,
        "stale_days": stale,
        "overdue": len(overdue),
        "case_review": len(case_review),
        "execution_leads": len(exec_leads),
        "reference_leads": len(ref_leads),
    }
    return findings, state, view


def _render_no_data_findings(periods):
    """渲染侧：数据底座（live / 结构快照在不在）。"""
    return [(level, "数据底座", f"{what}：{text}", None, None)
            for level, what, text in check_no_data(periods)]


def _render_freshness_findings(last_live, last_struct, fresh):
    """渲染侧：数据新鲜度（最后一份快照多久以前）。"""
    findings = []
    for label, doc, limit_key, plain_label in (
            ("诊断侧 live 快照", last_live, "live_snapshot_max_age_days", "诊断数据"),
            ("结构侧（容量/条数）", last_struct, "structural_max_age_days", "知识库统计")):
        limit = fresh.get(limit_key)
        if doc is None:
            findings.append(("fail", "数据新鲜度", f"{label}：一期都没有", "跑 metrics_snapshot.py 组装 → 写 metrics/timeline.d/ → build_timeline.py",
                             f"还没有任何{plain_label}快照——趋势无从谈起"))
            continue
        age = age_days(doc.get("recorded_at"))
        if age is None:
            findings.append(("warn", "数据新鲜度", f"{label}：recorded_at 不可解析（{doc.get('recorded_at')!r}）", None, None))
        elif limit is not None and age > limit:
            findings.append(("warn", "数据新鲜度",
                             f"{label}：最后 {doc.get('period')}（{doc.get('recorded_at')}，{age} 天前）超期 {limit} 天",
                             "跑 metrics_snapshot.py 组装本期 → 写源文件 → build_timeline.py",
                             f"{plain_label}已经 {age} 天没更新（惯例是每 {limit} 天一次）——"
                             f"现在看到的还是 {doc.get('period')} 的状态"))
        else:
            findings.append(("ok", "数据新鲜度", f"{label}：最后 {doc.get('period')}（{age} 天前，阈值 {limit} 天）", None, None))
    return findings


def _compute_cells(root: Path, structural: dict):
    """算侧（含现算）：容量格子的阶段一实读成本 → (cells, fallbacks, live_ok, 错误说明)。

    成本一律现算（与条数同源：都从 case 文件算），不读快照里的旧值——判据要判的是
    "现在这格多贵"，快照可能是上期的。现算抛错时返回空行与错误说明，由调用方记成
    "容量线未评估"，不当成没越界。
    """
    try:
        cells = [(ns, cat, c["count"], c.get("tok")) for ns, cs in (structural.get("capacity_by_ns") or {}).items()
                 for cat, c in cs.items()]
        # 兜底视图的成本**没有快照来源**（结构侧只记类视图格子）→ 一律现算。它与类视图共用同一把
        # 尺子（token），但判据是独立的 dimension：哪条读取路径越线要看得出来。
        # 为什么非接上不可：这条路是全系统最贵的一次读（vllm-ascend 兜底 24270 tok），
        # 而它此前被明确写在线外——"最贵的读不在任何判据里"是政策洞，不是可接受的取舍。
        import index_read_cost
        live = index_read_cost.cell_costs(root)
        if all(t is None for _ns, _cat, _n, t in cells):
            live_costs = {(c["namespace"], c["category"]): c["tok"] for c in live["cells"]}
            cells = [(ns, cat, n, live_costs.get((ns, cat))) for ns, cat, n, _t in cells]
        fallbacks = [(f["namespace"], None, f["rows"], f["tok"]) for f in live["fallbacks"]]
        return cells, fallbacks, True, None
    except Exception as e:
        return [], [], False, f"读入成本现算失败（{type(e).__name__}: {str(e)[:120]}）——容量线本轮未被评估"


def _compute_prev_cells(last_struct):
    """算侧：上一份结构快照里的格子条数（用于报告漂移）。"""
    prev_cells = {}
    if last_struct:
        for ns, cs in ((last_struct.get("metrics") or {}).get("capacity_by_ns") or {}).items():
            for cat, c in (cs or {}).items():
                if isinstance(c, dict):
                    prev_cells[(ns, cat)] = c.get("count")
    return prev_cells


def _compute_capacity_hits(gates, cells, fallbacks) -> dict:
    """算侧：两类读入视图各按自己的 dimension 判线 → 命中表。

    判据条目本身在 gates.yaml 一处（原则二），这里只做"哪个视图 × 哪条线"的比较。
    """
    capacity_hits = {}   # (kind, ns, cat) → {n, tok, gates:[{id, meaning, action}], hard:bool}
    for dim, kind, rows in (("capacity_cell_read_tok", "cell", cells),
                            ("capacity_fallback_read_tok", "fallback", fallbacks)):
        for g in gates:
            if g.get("dimension") != dim:
                continue
            op, val = g.get("op"), g.get("value")
            for ns, cat, n, tok in rows:
                if tok is None or not op_holds(op, tok, val):
                    continue
                key = (kind, ns, cat)
                hit = capacity_hits.setdefault(key, {"kind": kind, "ns": ns, "cat": cat, "n": n, "tok": tok,
                                                     "gates": [], "hard": False})
                hit["gates"].append({"id": g.get("id"), "meaning": g.get("meaning"), "action": g.get("action")})
                if "hard" in str(g.get("id")):
                    hit["hard"] = True
    return capacity_hits


def _line_tok(gates, kind: str, which: str):
    """这条线的数值：按视图类别取对应的 gates.yaml 条目（缺省回到 index_read_cost 的常数）。"""
    gid = f"{kind}_read_{which}_tok"
    fallback = SOFT_TOK_FALLBACK if which == "soft" else HARD_TOK_FALLBACK
    return next((g.get("value") for g in gates if g.get("id") == gid), fallback)


def _compute_capacity(root: Path, gates, structural: dict, last_struct, notes: list) -> _Capacity:
    """算侧：结构侧读数 + 现算成本 + 判据比较 → 容量面的全部结果。"""
    # 结构侧整体拿不到（knowledge/ 不在、读侧视图缺失…）→ 容量线**量不出**，不许报"均未触发"。
    # 旧缺陷（预核 2026-09-29 复现）：把 knowledge/ 移走后仍输出「✓ 所有格子均未触发」、
    # coverage 3/3、broken=[] —— 与"确实没越界"同形。
    structural_unavailable = not (structural.get("capacity_by_ns") or {})
    cells, fallbacks, live_ok, cost_note = _compute_cells(root, structural)
    if cost_note:
        notes.append(cost_note)
    prev_cells = _compute_prev_cells(last_struct)
    # 量不出的格子单独记：读侧视图缺失时成本是 None，**不能**当成"没越界"（那正是假绿的样子）
    unmeasurable = ([(ns, cat) for ns, cat, _n, tok in cells if tok is None]
                    if not structural_unavailable else [("（整个结构侧）", "拿不到")])
    fb_unmeasurable = [ns for ns, _cat, _n, tok in fallbacks if tok is None]
    hits = _compute_capacity_hits(gates, cells, fallbacks)
    return _Capacity(cells, fallbacks, hits, unmeasurable, fb_unmeasurable,
                     structural_unavailable, live_ok, prev_cells, notes)


def _render_capacity_findings(gates, capacity: _Capacity):
    """渲染侧：容量越界 / 量不出的读数（一个格子只报一条）。"""
    findings = []
    capacity_hits = capacity.hits
    # 容量：**一个格子只报一条**。
    # 为什么（2026-09 七轮，实测）：格子 85/30 会同时越过 soft_cap(>30) 与 hard_cap(>=60)，
    # 于是面板上出现两行 85/30、人话版也几乎一样——读者以为是两件事。判据确实是两条，
    # 但对人来说"这一格超了两条线"是一件事：合成一条，并在展开的判据行里如实写清越过了哪两条。
    for key in sorted(capacity_hits, key=lambda k: -(capacity_hits[k]["tok"] or 0)):
        hit = capacity_hits[key]
        ns, cat, n, tok = hit["ns"], hit["cat"], hit["n"], hit["tok"]
        soft_tok = _line_tok(gates, hit["kind"], "soft")
        hard_tok = _line_tok(gates, hit["kind"], "hard")
        prev = capacity.prev_cells.get((ns, cat))
        drift = f"（上次快照 {prev} 条）" if prev is not None and prev != n else ""
        where = f"{ns} · {cat}" if hit["kind"] == "cell" else f"{ns} · 兜底视图（category 未判出）"
        # 动作取最强的那条（硬线优先，否则按 gates.yaml 顺序）
        action = next((x["action"] for x in hit["gates"] if x["action"] and "hard" in str(x["id"])),
                      hit["gates"][0].get("action"))
        if hit["kind"] == "cell":
            plain = (f"{ns_label(ns)} 的「{cat_label(cat)}」共 {n} 条，查一次问题要读进来约 {tok} 字"
                     + (f"，是硬线 {hard_tok} 的 {round(tok / hard_tok, 1)} 倍" if tok >= hard_tok else "")
                     + ("。读得太多会挤掉推理余量，先看能不能再省（行宽/字段），再看要不要按平台切开"
                        if hit["hard"] else "。已过评估线，值得看看还能不能再省"))
        else:
            plain = (f"{ns_label(ns)} 的问题性质没判出来时，要整读这 {n} 条 case 的索引（约 {tok} 字）"
                     + (f"，是硬线 {hard_tok} 的 {round(tok / hard_tok, 1)} 倍" if tok >= hard_tok else "")
                     + "。这条读取路径此前不在清单里：先用窄列视图（只留 id/标题/标签）找候选，"
                       "再读判出来的那一类的索引")
        findings.append(("fail", "容量",
                         f"{where} = {tok} tok（{n} 条）{drift} —— 越过 "
                         f"{'、'.join(str(x['id']) for x in hit['gates'])}"
                         f"（{'；'.join(str(x['meaning']) for x in hit['gates'])}）",
                         action, plain))
    if capacity.unmeasurable or capacity.fb_unmeasurable:
        findings.append(("warn", "容量",
                         "容量线未评估：" + ("结构侧整块拿不到（knowledge/ 或读侧视图缺失）"
                                          if capacity.structural_unavailable
                                          else "读侧视图缺失：" + "、".join(f"{ns} · {cat}" for ns, cat in capacity.unmeasurable)
                                          + ("；" if capacity.unmeasurable and capacity.fb_unmeasurable else "")
                                          + "、".join(f"{ns} 兜底视图" for ns in capacity.fb_unmeasurable)),
                         "python3 scripts/build_index.py",
                         "读入成本量不出来（结构侧/读侧视图缺失）——先重建索引再看容量"))
    if not capacity.live_ok:
        # 现算抛错时 cells/fallbacks 都是空的，容量面的每条比较都不成立——若不单独报，
        # 下面那条「均未触发」就会亮出来（独立预核实测的形状：同一屏里既有 ✓ 又有「本轮未被评估」）。
        findings.append(("warn", "容量", "容量线未评估：读入成本现算失败（结构侧拿到了，现算抛错）",
                         "python3 scripts/index_read_cost.py",
                         "读入成本没算出来——先看这条命令报什么错，别把这一面读成没有越界"))
    elif not capacity.hits and not capacity.unmeasurable and not capacity.fb_unmeasurable:
        ids = "、".join(str(g.get("id")) for g in gates
                       if g.get("dimension") in ("capacity_cell_read_tok", "capacity_fallback_read_tok"))
        findings.append(("ok", "容量", f"两类读入视图均未触发 ({ids})", None, None))
    return findings


def _render_gate_findings(gates, last_live, root: Path, field_view=None):
    """渲染侧：逐条闸门的判定结果（记录层 / 反馈捕获 / 未实现的 dimension）。"""
    findings = []
    for g in gates:
        gid, dim, op, val = g.get("id"), g.get("dimension"), g.get("op"), g.get("value")
        if dim in ("capacity_cell_read_tok", "capacity_fallback_read_tok"):
            pass   # 两类读入视图的容量线已在上面合并处理（按 dimension 分别判）
            # 漏一个的后果（独立预核实测）：报告同时写「闸门 5/5 条已评估」和「dimension
            # 'capacity_fallback_read_tok' 没有对应评估实现」——自相矛盾，而 EV 卡正拿这句话当验收证据。
        elif dim == "entry_activity_age_days":
            anchor, age, meta = record_layer(root)
            if meta.get("error"):
                findings.append(("warn", "记录层", f"使用记录读取失败（{meta['error']}）",
                                 "python3 scripts/build_entry_activity.py",
                                 "条目使用记录读不出来——先重建生成物再看这一面"))
            elif not meta.get("records_present"):
                findings.append(("warn", "记录层",
                                 f"仓里没有任何条目使用记录（{ea_generated_rel()}）——"
                                 f"全部分数退回冷启动先验",
                                 "python3 scripts/trace_entry_activity.py --apply && "
                                 "python3 scripts/build_entry_activity.py",
                                 "还没汇总过任何一次诊断的使用记录，所以排序分数用的都是冷启动先验值，"
                                 "不是按现场表现算出来的"))
            elif age is None:
                findings.append(("warn", "记录层",
                                 f"记录里最新一次运行（{anchor}）归不了周——新鲜度判不了", None,
                                 "使用记录的时间戳认不出来，判断不了它是不是过期"))
            elif op_holds(op, age, val):
                findings.append(("warn", "记录层",
                                 f"使用记录最新一次运行在 {anchor}，距今 {age} 天 —— {g.get('meaning')}",
                                 g.get("action"),
                                 f"条目使用记录已经 {age} 天没更新——排序分数正在用越来越旧的现场表现"))
            else:
                findings.append(("ok", "记录层",
                                 f"使用记录最新一次运行在 {anchor}（距今 {age} 天；"
                                 f"按记录算分 {meta.get('with_records')} 条、退回先验 "
                                 f"{meta.get('prior_only')} 条）", None, None))
        elif dim == "feedback_capture_total":
            weeks = (field_view or {}).get("weeks") or []
            latest = weeks[-1] if weeks else None
            if not isinstance(latest, dict):
                findings.append(("warn", "反馈", "现场读数还没有可评估的周数据（没有部署报告）",
                                 g.get("action"),
                                 "还没有部署上报现场读数，无法判断修复反馈是否被捕获"))
                continue
            fc = latest.get("feedback_capture")
            hits_n = int(latest.get("tier2_hit") or 0)
            if not isinstance(fc, dict):
                findings.append(("warn", "反馈", f"现场读数 {latest.get('week')} 没有 feedback_capture 字段",
                                 g.get("action"),
                                 "这份现场读数没记下修复反馈，无法判断命中是否有效"))
                continue
            total = sum(int(v or 0) for v in fc.values()
                        if isinstance(v, int) and not isinstance(v, bool))
            if hits_n > 0 and op_holds(op, total, val):
                findings.append(("fail", "反馈",
                                 f"现场读数 {latest.get('week')} 捕获反馈 {total} 条（命中 {hits_n}）—— {g.get('meaning')}",
                                 g.get("action"),
                                 f"{hits_n} 个命中单，但没有任何一条回报修复结果——"
                                 f"所以「命中是否真的解决问题」「有没有误诊」现在都判断不了"))
            else:
                findings.append(("ok", "反馈",
                                 f"现场读数 {latest.get('week')} 捕获反馈 {total} 条（命中 {hits_n}）",
                                 None, None))
        else:
            findings.append(("warn", "越界", f"gates.yaml 里的 dimension '{dim}' 没有对应评估实现", None, None))
    return findings


def _render_readability_findings(readability, live_m: dict):
    """渲染侧：可解读性（分母为 0 的指标必须标成"不可解读"）→ (findings, 面板契约)。"""
    findings = []
    readability_state = {}
    # —— ④ 可解读性（分母为 0 的指标必须被标成"不可解读"，不能安静地写成 0）——
    for rule in readability:
        metric, kind, why = rule.get("metric"), rule.get("rule"), rule.get("why")
        v = live_m.get(metric)
        if v is None:
            findings.append(("warn", "数字可信度", f"{metric}：最新 live 快照没有该字段（{why}）", None,
                             "这次快照缺一项数据，相关结论无法判断"))
            continue
        if kind == "total_gt_0":
            total = (v or {}).get("total") if isinstance(v, dict) else None
            bad = not isinstance(total, int) or total <= 0
            note = why
        elif kind == "any_gt_0":
            bad = not (isinstance(v, dict) and any(x for x in v.values() if isinstance(x, int)))
            note = why
        elif kind == "source_nonzero":
            # 该指标的可信度取决于另一个"来源"指标是否有数据（例：误诊率取决于反馈捕获）
            src = live_m.get(rule.get("source"))
            src_total = sum(x for x in (src or {}).values() if isinstance(x, int)) if isinstance(src, dict) else 0
            bad = src_total <= 0
            note = f"{why}（来源指标 {rule.get('source')} 计数 {src_total}）"
        else:
            findings.append(("warn", "数字可信度", f"{metric}：rules 里的 rule '{kind}' 没有对应实现", None, None))
            continue
        # 人话版：不写 `misdiagnosis_rate`/`attribution_ratio`/`source_nonzero` 这些实现词，
        # 只说"哪个结论现在不可信 + 为什么"。指标名留给展开后的证据行。
        PLAIN_METRIC = {
            "misdiagnosis_rate": ("误诊率", "命中样本还没被任何人验证过，所以现在算出的是「没人回报」，不是「没有误诊」"),
            "attribution_ratio": ("误诊归因", "至今没有一个「没解决」的回报，所以归因统计没有数据"),
        }
        label, plain_why = PLAIN_METRIC.get(metric, (metric, str(note)))
        findings.append(("fail" if bad else "ok", "数字可信度",
                         f"{metric}：{'不可解读——' + str(note) if bad else '可解读'}", None,
                         f"{label}现在不可解读——{plain_why}" if bad else None))
        # 面板契约：把 metric 名一并带出（面板据此在指标行上打"不可解读"标记）。
        readability_state[metric] = {"readable": not bad, "why": note if bad else None, "label": label}
    return findings, readability_state


def _compute_content_flow(root: Path):
    """算侧：内容流程侧（exec-log 聚合）→ (flow, meta, 失败说明)。

    防御包装：exec-log 是 .gitignore 运行时件，任何路径/权限问题都不该崩掉整轮体检。
    """
    try:
        flow, meta = MS.collect_content_flow(root)
        return flow, meta, None
    except Exception as e:
        msg = " ".join(str(e).split())
        flow = {"content_flow_runs": 0, "evolve_check_runs": 0, "evolve_check_no_signal": 0}
        meta = {"where": "（取不到）"}
        return flow, meta, (
            f"内容流程侧采集失败（{type(e).__name__}: {msg[:160]}）——收尾记录数按 0 显示，不代表真的没跑")


def _render_flow_finding(flow: dict, meta: dict):
    """渲染侧：内容流程侧的收尾记录读数。"""
    return ("ok" if flow["content_flow_runs"] else "warn", "现场记录",
            f"收尾记录 {flow['content_flow_runs']} 条（evolve-check {flow['evolve_check_runs']} 次，"
            f"其中无信号 {flow['evolve_check_no_signal']} 次；来源 {meta['where']}）",
            None if flow["content_flow_runs"] else "内容流程收尾应落记录（各 skill 收尾节）",
            None if flow["content_flow_runs"] else
            "这次没有记录到任何内容流程的收尾动作——可能真的没跑，也可能跑了没留痕（现在两者分不开）")


def _candidate_commands():
    """渲染侧：下一步候选动作（命令是候选不是自动执行）。"""
    return [
        {"label": "补反馈", "command": "回报 fix 结果：逐个确认 traces/ 中已定位 case 的 session（含 feedback.outcome: pending 的）"
                                      "fix 应用后是否解决，按 resolved / not_resolved / partial 写 feedback 事件",
         "why": "反馈捕获为 0 时，误诊率/归因比没有分母"},
        {"label": "追快照", "command": "python3 scripts/metrics_snapshot.py",
         "why": "诊断侧/结构侧快照超期 → 趋势断档"},
        {"label": "看读入成本", "command": "python3 scripts/index_read_cost.py",
         "why": "一次诊断的读入账（类视图 / 兜底视图 / 先验层 / 阶段二全文）：两条视图路径都判线，"
                "先验层与阶段二只量不判"},
        {"label": "重建索引", "command": "python3 scripts/build_index.py",
         "why": "索引头注与磁盘不一致时，检索与面板读到的都是旧数"},
    ]


def _compute_audit(inputs: _Inputs, capacity: _Capacity, live_m: dict, fails: list) -> _Audit:
    """算侧：判据被评估了几条、数据源在不在 → 覆盖面、broken 列表与退出码。

    为什么需要这一层（2026-09-11）：`--check` 原本只用"有没有 ✗"映射退出码 0/1，
    于是**"体检器坏了"与"本期确实没有违规"不可区分**。实测发生过：一处漏解包让容量
    判据恒不触发，`--check` 照样 exit 0 —— 检测腿断了自己不会喊（EV-2026-055）。
    现在分三态：0 = 判据全部评过且无越界；1 = 有判据被违反；2 = 有判据没被评过（结构性）。
    语义与 `ev_measure.py` 的三态刻意同形（0 符合 / 1 被证伪 / 2 无法判定）。
    """
    gate_audit = []
    broken = list(inputs.load_errors)
    if capacity.unmeasurable or capacity.fb_unmeasurable:
        what = ("结构侧拿不到" if capacity.structural_unavailable
                else "读侧视图缺失（" + "、".join(f"{ns}×{cat}" for ns, cat in capacity.unmeasurable)
                     + ("；" if capacity.unmeasurable and capacity.fb_unmeasurable else "")
                     + "、".join(f"{ns} 兜底视图" for ns in capacity.fb_unmeasurable) + "）")
        broken.append(f"容量线未评估：{what}——先跑 `python3 scripts/build_index.py`")
    for g in inputs.gates:
        dim = g.get("dimension")
        missing_data = ((dim == "capacity_cell_read_tok" and capacity.unmeasurable)
                        or (dim == "capacity_fallback_read_tok" and capacity.fb_unmeasurable))
        implemented = dim in IMPLEMENTED_GATE_DIMENSIONS
        ok_impl = implemented and not missing_data
        gate_audit.append({"id": g.get("id"), "dimension": dim, "implemented": ok_impl})
        # "没实现"与"没数据"是两件事：前者是检测腿断了（改代码），后者是输入缺了（重建索引）。
        # 合成一条会让读者按错的方向修（两者的修复动作相反）。
        if not implemented:
            broken.append(f"闸门 {g.get('id')}（dimension={dim}）没有评估实现——这条判据不会被检查")
        elif missing_data:
            broken.append(f"闸门 {g.get('id')}：数据缺失（读侧视图量不出），本轮**未被评估**——不等于通过")
    readability_audit = []
    for rule in inputs.readability:
        metric, kind = rule.get("metric"), rule.get("rule")
        ok_impl = kind in IMPLEMENTED_READABILITY_RULES
        present = metric in live_m
        readability_audit.append({"metric": metric, "rule": kind, "implemented": ok_impl,
                                  "present_in_snapshot": present})
        if not ok_impl:
            broken.append(f"可解读性规则 {metric}（rule={kind}）没有实现——这条判据不会被检查")
        elif not present:
            broken.append(f"可解读性规则 {metric}：最新 live 快照没有该字段，规则**未被评估**（不等于通过）")
    if capacity.notes:
        # s_notes 已包含"索引不存在/头注格式变了"两类结构侧缺陷；容量格子的缺席也由它解释，
        # 不在这里再报一次（同一件事说三遍会把"体检器自身缺陷"淹掉）
        broken.extend(capacity.notes)

    exit_code = 0
    if broken:
        exit_code = 2
    elif fails:
        exit_code = 1
    return _Audit(broken, gate_audit, readability_audit, exit_code)


def _build_payload(inputs: _Inputs, findings, fails, last_live, last_struct,
                   structural: dict, capacity: _Capacity, flow: dict,
                   readability_state: dict, audit: _Audit, field_state: dict) -> dict:
    """渲染侧：机器读 JSON 的完整 payload（面板/脚本共用）。"""
    gates = inputs.gates
    fresh = inputs.fresh
    cells = capacity.cells
    fallbacks = capacity.fallbacks
    return {
        "findings": [{"level": l, "face": f, "text": t, "action": a, "plain": p}
                     for l, f, t, a, p in findings],
        "fail_count": len(fails),
        "last_live": (last_live or {}).get("period"),
        "last_structural": (last_struct or {}).get("period"),
        "freshness": {
            "live_age_days": age_days((last_live or {}).get("recorded_at")),
            "structural_age_days": age_days((last_struct or {}).get("recorded_at")),
            "live_limit_days": fresh.get("live_snapshot_max_age_days"),
            "structural_limit_days": fresh.get("structural_max_age_days"),
            "live_periods": len([p for p in inputs.periods if p.get("kind") == "live"]),
            "structural_periods": len([p for p in inputs.periods
                                       if "case_total" in (p.get("metrics") or {})]),
        },
        # 面板据此跳过重算判据：门槛数值只在 gates.yaml 一处（原则二）
        "gates": [{"id": g.get("id"), "dimension": g.get("dimension"), "op": g.get("op"),
                   "value": g.get("value"), "meaning": g.get("meaning"), "action": g.get("action")}
                  for g in gates],
        "readability": readability_state,
        "capacity_cells": [
            {"namespace": ns, "category": cat, "count": n, "tok": tok,
             "soft_tok": _line_tok(gates, "cell", "soft"), "hard_tok": _line_tok(gates, "cell", "hard"),
             "soft": tok is not None and tok > _line_tok(gates, "cell", "soft"),
             "hard": tok is not None and tok >= _line_tok(gates, "cell", "hard")}
            for ns, cat, n, tok in sorted(cells, key=lambda x: (-(x[3] or 0), x[0], x[1]))
        ],
        "capacity_fallbacks": [
            {"namespace": ns, "count": n, "tok": tok,
             "soft_tok": _line_tok(gates, "fallback", "soft"),
             "hard_tok": _line_tok(gates, "fallback", "hard"),
             "soft": tok is not None and tok > _line_tok(gates, "fallback", "soft"),
             "hard": tok is not None and tok >= _line_tok(gates, "fallback", "hard")}
            for ns, _cat, n, tok in sorted(fallbacks, key=lambda x: (-(x[3] or 0), x[0]))
        ],
        "field": field_state,
        "candidate_commands": _candidate_commands(),
        "current": {"case_total": structural.get("case_total"),
                    "reference_total": structural.get("reference_total"),
                    "content_flow": flow},
        # 三态与覆盖面：面板首屏据此区分"本期没事"与"体检器没在工作"
        "exit_code": audit.exit_code,
        "check_verdict": "broken" if audit.exit_code == 2 else ("violations" if audit.exit_code == 1 else "clean"),
        "broken": audit.broken,
        "coverage": {
            "gates_total": len(gates),
            "gates_evaluated": len([a for a in audit.gate_audit if a["implemented"]]),
            "gates": audit.gate_audit,
            "readability_total": len(inputs.readability),
            "readability_evaluated": len([a for a in audit.readability_audit
                                          if a["implemented"] and a["present_in_snapshot"]]),
            "readability": audit.readability_audit,
            "structural_sources_ok": not capacity.notes,
        },
    }


def _render_json(payload: dict) -> str:
    """渲染侧：一行 JSON（面板/脚本读）。"""
    return json.dumps(payload, ensure_ascii=False, default=str)


def _render_text(payload: dict, findings, broken) -> str:
    """渲染侧：人读体检报告。"""
    lines = ["metrics 闭环体检（判据：metrics/gates.yaml）"]
    icon = {"ok": "✓", "warn": "!", "fail": "✗"}
    face = None
    for level, f, text, action, plain in findings:
        if f != face:
            lines.append(f"\n[{f}]")
            face = f
        # CLI 面向维护者：技术文案在前（带判据名，便于回查 gates.yaml），人话版在后（便于理解）
        lines.append(f"  {icon[level]} {text}")
        if plain and plain != text and level != "ok":
            lines.append(f"      说人话：{plain}")
        if action and level != "ok":
            lines.append(f"      → {action}")
    field = payload.get("field") or {}
    per = field.get("per_deployment") or []
    if per:
        lines.append("\n[现场读数明细]（仅 CLI；面板只显示团队合计与覆盖计数）")
        for d in per:
            age = d.get("age_days")
            lines.append(f"  - {d.get('id')}：上次上报 {d.get('last_report') or '无'}"
                         + (f"（{age} 天前）" if age is not None else ""))
    cov = payload["coverage"]
    lines.append(f"\n[判据覆盖面] 闸门 {cov['gates_evaluated']}/{cov['gates_total']} 条已评估"
                 f" · 数字可信度规则 {cov['readability_evaluated']}/{cov['readability_total']} 条已评估")
    if broken:
        lines.append("\n[体检器自身] 下列判据**未被评估**——这不是'通过'，是检测腿断了：")
        for b in broken:
            lines.append("  ✗ " + b)
    verdict = {"clean": "本期未发现阻塞项（判据全部评过）",
               "violations": "闭环未闭合（%d 项 ✗）" % payload["fail_count"],
               "broken": "体检器不完整：有判据未被评估，结论不可用（%d 项 ✗ 仅供参考）" % payload["fail_count"]}[payload["check_verdict"]]
    lines.append(f"\n结论：{verdict}")
    if payload["fail_count"]:
        lines.append("  ✗ = 有判据被违反但没人处理；行动列即下一步（判据数值在 metrics/gates.yaml）")
    lines.append("  退出码：0 判据全部评过且无越界 · 1 有判据被违反 · 2 有判据未被评估（不可判定）")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="metrics 闭环体检")
    ap.add_argument("--check", action="store_true", help="有 ✗ 时退出码非零")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    args = ap.parse_args()
    root = args.root.resolve()

    inputs = _load_inputs(root)
    # findings 是 5 元组：(level 面 文案 动作 人话版)。
    # **为什么多一列**（2026-09 七轮，用户反馈）：面板原先直接把 `cell_soft_cap`、
    # `feedback_capture_floor`、`misdiagnosis_rate` 这些**代码里的名字**端给读者，
    # 句子也是对着实现说的（"(framework × category) 格子条数超 soft_cap"）。判据的**身份**
    # 住在这一侧，所以"人话版"也必须由这一侧提供——面板只渲染，不做启发式翻译。
    # 技术文案保留：它进 CLI 报告与展开后的证据行，维护者仍拿得到判据名。
    findings = []          # (level, 面, 技术文案, 动作, 人话版)

    # —— ① 数据底座 ——
    findings.extend(_render_no_data_findings(inputs.periods))

    # —— ② 新鲜度 ——
    last_live, last_struct = _select_latest(inputs.periods)
    findings.extend(_render_freshness_findings(last_live, last_struct, inputs.fresh))

    # —— ②b 现场读数（各部署上报的覆盖率与新鲜度）——
    field_findings, field_state, field_view = _compute_field(root, inputs.field)
    findings.extend(field_findings)

    # —— ③ 越界（判据来自 gates.yaml；容量用**当前现实**，不是快照里的旧值）——
    # collect_structural 返回 (out, notes) 元组：原先漏了解包，structural 拿到的是整个
    # 元组 → `structural.get` 抛 AttributeError 被 except 吞掉（s_notes 恒为空），
    # capacity_by_ns 恒为空 dict → **容量越界永远检不出**；`current` 块也跟着恒为 None。
    # 现在走防御包装：结构侧任何异常都降级成"这一块拿不到 + 如实标注"，不崩整轮体检
    # （实测：面板环境下 collect_structural 曾整体抛错，连容量判据一起带走）。
    structural, s_notes = collect_structural_safe(root)
    capacity = _compute_capacity(root, inputs.gates, structural, last_struct, s_notes)
    findings.extend(_render_capacity_findings(inputs.gates, capacity))

    findings.extend(_render_gate_findings(inputs.gates, last_live, root, field_view))

    # —— ④ 可解读性 ——
    live_m = ((last_live or {}).get("metrics") or {})
    readability_findings, readability_state = _render_readability_findings(inputs.readability, live_m)
    findings.extend(readability_findings)

    # —— ⑤ 内容流程侧（exec-log 聚合：本轮刚接进快照的来源）——
    flow, flow_meta, flow_note = _compute_content_flow(root)
    if flow_note:
        s_notes.append(flow_note)
    findings.append(_render_flow_finding(flow, flow_meta))

    # —— 判断：判据被评估了几条、数据源在不在（决定 `--check` 的退出码）——
    fails = [f for f in findings if f[0] == "fail"]
    audit = _compute_audit(inputs, capacity, live_m, fails)
    payload = _build_payload(inputs, findings, fails, last_live, last_struct, structural,
                             capacity, flow, readability_state, audit, field_state)

    if args.json:
        print(_render_json(payload))
        return audit.exit_code if args.check else 0

    print(_render_text(payload, findings, audit.broken))
    return audit.exit_code if args.check else 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
