#!/usr/bin/env python3
# evolution_health.py —— 演进闭环的体检器（判据在 proposals/gates.yaml）
#
# 为什么需要它：指标侧早有 metrics_health.py（判据落成数据、三态退出码、只报要动作的），
# 演进侧一直缺同构的一层——于是面板只能把 EV 卡平铺出来，实测退化成一堵"只增不减的墙"
# （56/57 validated、0 rejected、采纳率 100%，任何聚合读数都是常数）。人的注意力是硬预算
# （原则九），一批几十张卡按面板自己实测的决策链长度约 4.8 万字，远超人审带宽——所以正确
# 的做法不是把卡显示得更好看，而是**先判决、只在需要动作时上屏**（本脚本 + gates.yaml），
# 卡降为按需展开的 diff 日志。
#
# 三态退出码（与 metrics_health.py / ev_measure.py 同形）：
#   0 = 判据全部被评估过且无越界（本期确实没有阻塞项）
#   1 = 有判据被违反（按报告的 action 处置）
#   2 = 结构坏了，或只有数据缺口（判据没被评估）→ **结论不可用**
# 2 与 0 分开的理由照抄 metrics_health 的两个实测教训：判据没触发 ≠ 判据被检查过。
# 数据缺口与违反分开：有违反时退 1，不因同时缺数据退 2 把违反盖掉；`--usable` 只问结论可不可用。
# 本脚本**不进 CI**：安静的一周（无新卡、无新收尾）是正常状态，硬门会假红；服务周批与季度自评。
#
# 用法：
#   python3 scripts/evolution_health.py            # 人读报告
#   python3 scripts/evolution_health.py --check    # 三态退出码
#   python3 scripts/evolution_health.py --json     # 面板的数据契约（dsh-plugins/ev-panel）

import argparse
import json
import operator
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _gates import duplicate_ids                 # noqa: E402
from _measure_evidence import card_passes         # noqa: E402
from _yaml import load_file                      # noqa: E402  （解析后端单一事实源）
import ev_board_data as EBD                      # noqa: E402
from ev_measure import (classify as classify_measure, load_cards,  # noqa: E402
                        stale_deps)
from verify_proposals import measure_enforced    # noqa: E402
from _cli import main_entry

GATES_REL = Path("proposals") / "gates.yaml"

OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le,
       "==": operator.eq, "!=": operator.ne}

# 判据实现面（实现事实在代码，阈值在 gates.yaml——与 metrics_health 的 IMPLEMENTED_* 同一分工）。
# gates.yaml 里声明了但这里没有的 dimension → 覆盖面对比时点名 → exit 2，防"声明了没实现"假绿。
IMPLEMENTED_GATE_DIMENSIONS = {
    "negative_terminal", "backlog_count", "runnable_never_measured",
    "external_verification_stall", "top_component_share", "dead_ref_count",
    "unfalsifiable_enforced", "arena_pool_reuse", "stale_measure_deps",
}
IMPLEMENTED_READABILITY_RULES = {"source_nonzero", "any_gt_0"}

# 判据的**标题**在 proposals/gates.yaml（文案属数据，人可改不必动代码）；这里只留
# **带数值的读数模板**（格式化贴着维度定义，且要能引上下文值如信号名/失效路径）。
# 找不到 title 时退回 id，不静默。
GATE_READINGS = {
    "no_negative_feedback": "终态 {terminal_cards} 张全部采纳，否决 0 张",
    "backlog_over": "{backlog_count} 张已验证卡无合入指针（批上限 {value}）",
    "measure_never_run": "{runnable_never_measured} 张已声明可复现判据，从未执行",
    "evidence_stale": "最近一次外部验证（{external_newest}）之后又产出 {external_verification_stall} 张终态卡（上限 {value} 张）",
    "component_repeat_dominant": "改动最多的组件「{top_component_name}」占 {top_component_share_pct}（{top_component_cards} 张卡；阈值 {value_pct}）",
    "pointer_rot": "卡片引用的 {dead_ref_count} 个文件已不存在：{dead_ref_sample}",
    "unfalsifiable": "强制范围内缺可复现判据 {unfalsifiable_enforced} 张",
    "pool_reuse_uncontrolled": "同一份对照池（{arena_pool_name}）上已做 {arena_pool_reuse} 次判定未换池（阈值 {value}）",
    "stale_measure_deps": "{stale_measure_deps} 张卡的判据点到已不存在的仓库文件：{stale_measure_ids}",
}
# 比例型维度：读数与阈值都按百分比渲染（"0.246（下限 0.333）"不如"24.6%（下限 33.3%）"可读）。
# 值是占位符名 → 模板里用短名，避免 `{external_ground_truth_ratio_pct}` 这种长占位符。
RATIO_DIMS = {
    "external_ground_truth_ratio": "external_ratio_pct",
    "top_component_share": "top_component_share_pct",
}


def load_yaml(path: Path):
    return load_file(path)


ARENA_IMPACT_REL = ".s2-replay/arena/impact.yaml"


def collect_arena_reuse(root: Path):
    """对照池复用：同一份池（同名 + 同内容哈希）上已做过的判定次数。

    为什么单列一维：门控判定的阈值由工具按复用序号折减（同一个池被反复用来做接受
    决定＝反复对同一批样本做检验），复用次数就是这个折减的输入。读数只在本地账本
    存在时有意义——账本是 gitignore 运行件，缺席时如实报"数据源缺失"，不报 0
    （0 会被读成"没有复用"，而真相是"没数据"）。
    """
    path = root / ARENA_IMPACT_REL
    if not path.exists():
        return None, None
    try:
        doc = load_yaml(path) or {}
    except Exception:
        return None, None
    counts = {}
    for r in doc.get("records") or []:
        if not isinstance(r, dict):
            continue
        key = (str(r.get("pool") or ""), r.get("pool_hash") or None)
        counts[key] = counts.get(key, 0) + 1
    if not counts:
        return 0, None
    (name, _h), n = max(counts.items(), key=lambda kv: kv[1])
    return n, (name or "—")


def collect_capture(root: Path):
    """现场反馈捕获（现场读数最新一周，旧仓退回 live 快照）——能力轴唯一的标签来源。"""
    from metrics import field as fr
    view = fr.load_view(root)
    weeks = (view or {}).get("weeks") if isinstance(view, dict) else None
    if isinstance(weeks, list) and weeks:
        latest = weeks[-1] if isinstance(weeks[-1], dict) else {}
        fc = latest.get("feedback_capture")
        if not isinstance(fc, dict):
            return {"present": False, "total": None, "period": latest.get("week"),
                    "why": f"现场读数最新一周（{latest.get('week')}）没有 feedback_capture 字段"}
        total = sum(v for v in fc.values() if isinstance(v, (int, float)))
        return {"present": True, "total": total, "period": latest.get("week"), "raw": fc}
    path = root / "metrics" / "timeline.yaml"
    if not path.exists():
        return {"present": False, "total": None, "why": "没有 metrics/timeline.yaml"}
    try:
        d = load_yaml(path)
    except Exception as e:
        return {"present": False, "total": None, "why": f"timeline 解析失败: {e}"}
    if not isinstance(d, dict):
        return {"present": False, "total": None, "why": "timeline 结构不是 mapping"}
    lives = [p for p in (d.get("periods") or [])
             if isinstance(p, dict) and p.get("kind") == "live"]
    if not lives:
        return {"present": False, "total": None, "why": "timeline 里没有 live 期快照"}
    last = lives[-1]
    fc = (last.get("metrics") or {}).get("feedback_capture")
    if not isinstance(fc, dict):
        return {"present": False, "total": None, "period": last.get("period"),
                "why": f"最新 live 期（{last.get('period')}）没有 feedback_capture 字段"}
    total = sum(v for v in fc.values() if isinstance(v, (int, float)))
    return {"present": True, "total": total, "period": last.get("period"), "raw": fc}


def _top_component_share(ideas):
    """改动最多的组件占比（判据「同一组件重复做功」的分子）。

    组件键：优先卡里填的 target_component，缺省回退到卡文本指到的改动落点（与面板同源归因）。
    原先数的是「单一信号占比」，实测那个读数不成立——最高信号 process_friction 的 35 张卡
    散在 27 个组件上（脚本 12 / skill 正文 10 / 文档 7 / CI 2 / 面板 2），是语义剩桶，
    不是同一假设空间被主导；信号分布仍作读数保留。
    """
    from collections import Counter
    c = Counter(str(x.get("target_component") or (x.get("surface_basis") or {}).get("path") or "（未归因）")
                for x in ideas if x.get("id"))
    if not c:
        return {"name": "—", "cards": 0, "share": 0.0}
    name, cards = c.most_common(1)[0]
    return {"name": name, "cards": cards, "share": cards / max(len(ideas), 1)}


def _reproducible_ratio(ideas, runnable, measured):
    """可复现证据占比（读数，非判据）：终态卡里"别人能重跑一遍拿到同一结论"的比例。

    两类算数：① 外部回放（golden_replay / issue_replay）；② 有可跑判据命令**且实际跑过**
    （命令与期望由卡在改动前声明，记录在 metrics/ev-measure-log.yaml，任何人可复跑）。
    「有命令但没跑过」不算——那时它的期望值还只是自述，`measure_never_run` 判据单独盯它。
    """
    term = [c for c in ideas if c.get("id") and c.get("status") in EBD.TERMINAL_STATUS]
    if not term:
        return None
    ok = [c for c in term
          if ((c.get("validation") or {}).get("method") in EBD.EXTERNAL_METHODS)
          or (c.get("id") in runnable and c.get("id") in measured)]
    return round(len(ok) / len(term), 3)


def _external_stall(ideas):
    """外部验证停滞：最近一次「验证来自系统之外」的终态卡之后，又产出了多少张终态卡。

    为什么用「停滞」而不是「占比」，替换记录：原判据数的是 external_ratio（外部验证卡 /
    全部终态卡，下限 1/3）。实测该下限在本仓库的卡构成下**不可达**，而且它的 action 文案
    自己就写明了这一点——"只能自证的卡片…不计入外部验证"，即那些卡被排除出分子却仍留在
    分母里，于是无论怎么处置都到不了 1/3。实测依据（123 张终态卡）：只有 14 张的方法能走
    外部（golden_replay / issue_replay）；其余 109 张里，66 张是 metrics_compare（可复现
    命令，客观但非外部），43 张是 scan_review（人/agent 自审），而这两类里被改的组件能由
    回放"碰到"的只有个位数（triage-tree / knowledge / rank_candidates 等），因此可达上限
    ≈ 18%，远低于 33.3%。占比因此降为读数（reproducible_evidence_ratio 一并列出），判据
    改问**通道是否还在用**：一张外部验证之后又攒了多少张卡没再做过一次外部验证。
    口径：终态卡按 created_at 排序，与最新一张外部验证卡的 created_at 严格比较（同日期不
    重复计）；从未有过外部验证时，全部有 created_at 的终态卡都计入（如实报"从未"）。
    """
    term = [c for c in ideas if c.get("id") and c.get("status") in EBD.TERMINAL_STATUS]
    ext = [str(c.get("created_at") or "") for c in term
           if ((c.get("validation") or {}).get("method") in EBD.EXTERNAL_METHODS)]
    newest = max(ext) if ext else ""
    stall = len([c for c in term if str(c.get("created_at") or "") > newest])
    return {"stall": stall, "newest": newest[:10] if newest else ""}


def collect_dimensions(root: Path):
    """一次算齐全部判据维度。缺失的维度**不进** dims（覆盖面对比据此点名 → exit 2）。"""
    ideas = EBD.collect_ideas(root)
    stats = EBD.collect_stats(ideas)
    runs = EBD.collect_measure_runs(root)

    # 预测口径：可复现 / 自称不可度量 / 强制卡缺 measure / 存量豁免
    cards = load_cards(root)
    # 「已测过」有两个来源：本机运行日志（同一克隆共享、gitignored）与卡内证据
    # （tracked、随 PR 走）。两者取并集——只读日志会把 fresh clone 里带 PASS 证据的卡
    # 报成「从未执行」（实测：临时仓一张 PASS 卡 + 无日志 → runnable_never_measured=1）。
    measured = set(runs.get("cards") or [])
    evidence_ids = {cid for cid, doc, _p in cards if card_passes(doc)}
    measured |= evidence_ids
    runnable, declared, missing_enforced, legacy, stale = [], [], [], [], []
    for cid, doc, _p in cards:
        kind, _m = classify_measure(doc)
        if kind == "runnable":
            # 判据点到已蒸发的仓库文件（traces 里的报告、/tmp 状态件…）→ 单独一档：
            # 它们"跑一次"只会把噪声当信号，混进"从未执行"里会把动作指向错的方向。
            if stale_deps(root, doc):
                stale.append(cid)
            else:
                runnable.append(cid)
        elif kind == "declared":
            declared.append(cid)
        elif measure_enforced(doc):
            missing_enforced.append(cid)
        else:
            legacy.append(cid)

    dims = {
        "negative_terminal": stats["negative_terminal"],
        "terminal_cards": stats["terminal_count"],
        "backlog_count": stats["backlog_count"],
        "runnable_never_measured": len([c for c in runnable if c not in measured]),
        "measure_evidence_cards": len(evidence_ids),
        "external_verification_stall": _external_stall(ideas)["stall"],
        "external_newest": _external_stall(ideas)["newest"] or "从未",
        "external_ground_truth_ratio": stats["external_ratio"],
        "reproducible_evidence_ratio": _reproducible_ratio(ideas, runnable, measured),
        "top_signal_share": stats["top_signal_share"],
        "dead_ref_count": stats["dead_ref_count"],
        "dead_ref_paths": stats["dead_ref_paths"],
        "unfalsifiable_enforced": len(missing_enforced),
        # 判据「同一组件重复做功」的分子（信号集中降为读数，见 gates.yaml 的替换说明）
        "top_component_share": _top_component_share(ideas)["share"],
        "top_component_name": _top_component_share(ideas)["name"],
        "top_component_cards": _top_component_share(ideas)["cards"],
        "stale_measure_deps": len(stale),
        "stale_measure_ids": "、".join(stale[:3]) + ("…" if len(stale) > 3 else "") if stale else "—",
    }

    reuse_n, reuse_pool = collect_arena_reuse(root)
    dims["arena_pool_reuse"] = reuse_n
    dims["arena_pool_name"] = reuse_pool

    ages = [d for d in (EBD.days_since(c.get("created_at")) for c in ideas) if isinstance(d, int)]
    dims["newest_card_age_days"] = min(ages) if ages else None
    dims["cards_total"] = stats["total"]

    skill_exec = EBD.collect_skill_exec(root)
    last_check = skill_exec.get("last_evolve_check")
    if last_check and last_check.get("at"):
        try:
            stamp = str(last_check["at"])[:10]
            dims["evolve_check_age_days"] = (date.today() - date.fromisoformat(stamp)).days
        except ValueError:
            dims["evolve_check_age_days"] = None
    else:
        dims["evolve_check_age_days"] = None

    capture = collect_capture(root)
    if capture["present"]:
        dims["s1_feedback_capture"] = capture["total"]

    readouts = {
        "cards_total": stats["total"],
        "terminal_cards": stats["terminal_count"],
        "runnable_cards": len(runnable),
        "declared_unmeasurable": len(declared),
        "legacy_no_measure": len(legacy),
        "measured_cards": len(measured),
        "measure_runs": runs.get("runs", 0),
        "measure_by_verdict": runs.get("by_verdict") or {},
        "measure_ledger": {"state": runs.get("state"), "note": runs.get("note")},
        "by_surface": stats["by_surface"],
        "by_surface_recent": stats["by_surface_recent"],
        "surface_window_days": stats["surface_window_days"],
        "surface_basis_strength": stats["surface_basis_strength"],
        "signal_spread": stats["signal_spread"][:5],
        "top_signal_share": stats["top_signal_share"],
        "cost_median": stats["cost_median"],
        "cost_total": stats["cost_total"],
        "gap_cards": stats["gap_cards"],
        "stale_cards": stats["stale_cards"],
        "evolve_check_runs": skill_exec.get("evolve_check_runs", 0),
        "evolve_check_no_signal": skill_exec.get("evolve_check_no_signal", 0),
        "last_evolve_check": last_check,
        "capture": capture,
        "unattributed_cards": [c.get("id") for c in ideas if c.get("surface") == EBD.UNATTRIBUTED],
    }
    return dims, readouts


def _reading(text: str, dims) -> str:
    """把实测值塞进一行标题里——判决必须带读数，否则又是一句无法核对的散文。"""
    return text.format(**{k: ("—" if v is None else v) for k, v in dims.items()})


def _rule_any_gt_0(value) -> bool:
    """`any_gt_0`：来源是 mapping 时任一值 > 0；是数值时自身 > 0；其他形态判否。"""
    if isinstance(value, dict):
        return any(v > 0 for v in value.values() if isinstance(v, (int, float)))
    if isinstance(value, (int, float)):
        return value > 0
    if isinstance(value, (list, tuple)):
        return any(v > 0 for v in value if isinstance(v, (int, float)))
    return False


def evaluate(root: Path):
    findings = []
    broken = []
    unknown = []
    errors = []

    gates_path = root / GATES_REL
    if not gates_path.exists():
        errors.append(f"判据文件不存在：{GATES_REL}")
        cfg = {}
    else:
        try:
            cfg = load_yaml(gates_path) or {}
            if not isinstance(cfg, dict):
                raise ValueError("顶层不是 mapping")
        except Exception as e:
            errors.append(f"判据文件解析失败：{GATES_REL}: {e}")
            cfg = {}

    try:
        dims, readouts = collect_dimensions(root)
    except Exception as e:
        errors.append(f"维度采集失败：{e}")
        dims, readouts = {}, {}

    # 读数模板可引用的上下文值（阈值本身 + 需要点名的主体：哪个信号、哪些失效路径）。
    # 判据的读数应当**点名主体**：只报数字的判决仍然要人自己去查是哪一处。
    top = (readouts.get("signal_spread") or [{}])[0] if readouts else {}
    dead = dims.get("dead_ref_paths") or []
    fmt_ctx = dict(dims)
    fmt_ctx.update({
        "top_signal_name": top.get("signal") or "—",
        "top_signal_cards": top.get("cards"),
        "dead_ref_sample": "、".join(dead[:3]) + ("…" if len(dead) > 3 else "") if dead else "—",
    })
    for _d, _alias in RATIO_DIMS.items():
        _v = dims.get(_d)
        fmt_ctx[_alias] = f"{_v:.1%}" if isinstance(_v, (int, float)) else "—"

    # ---- 新鲜度：演进还在跑吗 ----
    fresh = cfg.get("freshness") or {}
    lim_ev = fresh.get("evolve_check_max_age_days")
    lim_card = fresh.get("card_max_age_days")
    age_ev = dims.get("evolve_check_age_days")
    age_card = dims.get("newest_card_age_days")
    if readouts.get("evolve_check_runs", 0) == 0:
        findings.append({"level": "fail", "face": "新鲜度", "id": "evolve_check_never",
                         "title": "无收尾记录：尚未运行过 evolve-check",
                         "reading": "共 0 次",
                         "action": "内容流程收尾时执行 log_skill_exec.py --skill evolve-check 写入记录"})
    elif isinstance(age_ev, int) and isinstance(lim_ev, (int, float)) and age_ev > lim_ev:
        findings.append({"level": "fail", "face": "新鲜度", "id": "evolve_check_stale",
                         "title": "收尾断档：最近一次 evolve-check 距今过久",
                         "reading": f"{age_ev} 天前（上限 {lim_ev} 天）",
                         "action": "运行一轮内容流程，或做一次全库观测轮（/self-evolve）"})
    if isinstance(age_card, int) and isinstance(lim_card, (int, float)) and age_card > lim_card:
        findings.append({"level": "fail", "face": "新鲜度", "id": "no_new_cards",
                         "title": "产卡停滞",
                         "reading": f"最新一张卡 {age_card} 天前（上限 {lim_card} 天）",
                         "action": "确认是暂无待改进项，还是产卡信号被关闭"})

    # ---- 越界 ----
    for gid in duplicate_ids(cfg.get("gates") or []):
        errors.append(f"gates 里判据 id 重复：{gid}——重复条目会被判两遍，阈值只取第一条")
    gate_rows = []
    for g in (cfg.get("gates") or []):
        if not isinstance(g, dict) or not g.get("id"):
            errors.append("gates 里有缺 id 的条目")
            continue
        gid = g["id"]
        dim_name = g.get("dimension")
        implemented = dim_name in IMPLEMENTED_GATE_DIMENSIONS
        row = {"id": gid, "dimension": dim_name, "op": g.get("op"), "value": g.get("value"),
               "implemented": implemented, "evaluated": False}
        gate_rows.append(row)
        if not implemented:
            broken.append(f"判据 {gid} 声明了 dimension={dim_name}，但实现面里没有它")
            continue
        val = dims.get(dim_name)
        if val is None:
            unknown.append(f"判据 {gid}（{dim_name}）的数据源缺失，本期无法评估")
            continue
        row["evaluated"] = True
        sample = g.get("min_sample")
        sample_dim = dims.get("terminal_cards") if dim_name in (
            "negative_terminal", "external_verification_stall") else dims.get("cards_total")
        if isinstance(sample, (int, float)) and isinstance(sample_dim, (int, float)) \
                and sample_dim < sample:
            findings.append({"level": "note", "face": "越界", "id": gid,
                             "title": (g.get("title") or gid) + "（样本不足，本期不判）",
                             "reading": f"样本 {sample_dim} < 门槛 {sample}",
                             "action": "样本积累到门槛后本判据自动生效"})
            continue
        try:
            hit = OPS[g.get("op")](val, g.get("value"))
        except KeyError:
            broken.append(f"判据 {gid} 的 op={g.get('op')!r} 不支持")
            continue
        if hit:
            ctx = dict(fmt_ctx)
            ctx["value"] = g.get("value")
            if dim_name in RATIO_DIMS and isinstance(g.get("value"), (int, float)):
                ctx["value_pct"] = f"{g['value']:.1%}"
            tpl = GATE_READINGS.get(gid)
            if tpl:
                reading = tpl.format(**{k: ("—" if v is None else v) for k, v in ctx.items()})
            else:
                reading = f"{dim_name} = {val}（阈值 {g.get('op')} {g.get('value')}）"
            findings.append({"level": "fail", "face": "越界", "id": gid,
                             "title": g.get("title") or gid,
                             "reading": reading,
                             "meaning": " ".join(str(g.get("meaning") or "").split()),
                             "action": " ".join(str(g.get("action") or "").split())})

    # ---- 可解读性 ----
    read_rows = []
    readability = {}
    for r in (cfg.get("readability") or []):
        if not isinstance(r, dict) or not r.get("metric"):
            errors.append("readability 里有缺 metric 的条目")
            continue
        metric, rule, src = r["metric"], r.get("rule"), r.get("source")
        implemented = rule in IMPLEMENTED_READABILITY_RULES
        row = {"metric": metric, "rule": rule, "source": src, "implemented": implemented,
               "present_in_snapshot": src in dims}
        read_rows.append(row)
        if not implemented:
            broken.append(f"可解读性规则 {metric} 的 rule={rule!r} 没有实现")
            continue
        if src not in dims:
            unknown.append(f"可解读性规则 {metric} 的来源 {src} 缺席（无法判断读数能不能信）")
            readability[metric] = {"readable": None, "why": f"来源 {src} 缺席",
                                   "label": r.get("label") or metric, "label_readable": "不可判定"}
            continue
        v = dims[src]
        if rule == "source_nonzero":
            ok = bool(v)
        elif rule == "any_gt_0":
            ok = _rule_any_gt_0(v)
        else:
            ok = False
        readability[metric] = {
            "readable": ok,
            "why": " ".join(str(r.get("why") or "").split()),
            "label": r.get("label") or metric,     # 面板显示用人读名，不把内部 metric id 端给人看
            "label_readable": "可读" if ok else "不可解读",
            "source_value": v,
        }

    fails = [f for f in findings if f["level"] == "fail"]
    # 三类结论分开：结构坏了（2）、有可动作的违反（1）、只有数据缺口（2，结论不可用）。
    # 数据缺口不再盖住违反：之前 broken 与 fails 同时存在时只退 2，读者看不到那几条真违反。
    if errors:
        exit_code = 2
        verdict = "broken"
    elif fails:
        exit_code = 1
        verdict = "violations"
    elif unknown:
        exit_code = 2
        verdict = "incomplete"
    else:
        exit_code = 0
        verdict = "clean"

    coverage = {
        "gates_total": len(gate_rows),
        "gates_evaluated": sum(1 for r in gate_rows if r["evaluated"]),
        "gates": gate_rows,
        "readability_total": len(read_rows),
        "readability_evaluated": len([r for r in read_rows
                                      if r["implemented"] and r["present_in_snapshot"]]),
        "readability": read_rows,
    }

    commands = []
    for f in fails:
        if f["id"] == "measure_never_run":
            commands.append({"label": "复核一张卡的预测", "why": f["title"],
                             "command": "python3 scripts/ev_measure.py <卡号> --run --record"})
        elif f["id"] == "backlog_over":
            commands.append({"label": "盘点预测可复现性", "why": f["title"],
                             "command": "python3 scripts/ev_measure.py --audit"})
        elif f["id"] == "pointer_rot":
            commands.append({"label": "跑一遍闭环演练（含 CI parity）", "why": f["title"],
                             "command": "python3 scripts/rehearse_evolve_loop.py"})

    return {
        "findings": findings,
        "fail_count": len(fails),
        "dimensions": dims,
        "readouts": readouts,
        "gates": (cfg.get("gates") or []),
        "readability": readability,
        "coverage": coverage,
        "candidate_commands": commands,
        "broken": broken,
        "unknown": unknown,
        "errors": errors,
        "exit_code": exit_code,
        "check_verdict": verdict,
        "gates_path": str(GATES_REL),
    }


def render(p: dict) -> str:
    out = ["演进闭环体检（判据：proposals/gates.yaml）", ""]
    by_face = {}
    for f in p["findings"]:
        by_face.setdefault(f["face"], []).append(f)
    icon = {"fail": "✗", "warn": "!", "note": "·"}
    for face in ("新鲜度", "越界"):
        rows = by_face.get(face) or []
        out.append(f"[{face}]")
        if not rows:
            out.append("  ✓ 无待处理项")
        for f in rows:
            out.append(f"  {icon.get(f['level'], '·')} {f['title']} —— {f['reading']}")
            if f.get("meaning"):
                out.append(f"      判据：{f['meaning'][:160]}")
            if f.get("action"):
                out.append(f"      → {f['action'][:200]}")
        out.append("")
    out.append("[数字可信度]")
    if not p["readability"]:
        out.append("  ✓ 无规则声明")
    for metric, r in p["readability"].items():
        mark = "✓" if r.get("readable") else "!"
        out.append(f"  {mark} {r.get('label') or metric}: {r.get('label_readable')}"
                   f"（来源={r.get('source_value')}）")
        if not r.get("readable"):
            out.append(f"      → {r.get('why', '')[:200]}")
    out.append("")
    ro = p["readouts"]
    if ro:
        out.append("[读数]（判据之外，供人判读）")
        surf = " · ".join(f"{k} {v}" for k, v in (ro.get("by_surface") or {}).items())
        rec = " · ".join(f"{k} {v}" for k, v in (ro.get("by_surface_recent") or {}).items())
        out.append(f"  触及面（累计 {ro.get('cards_total')} 张）：{surf or '—'}")
        out.append(f"  触及面（近 {ro.get('surface_window_days')} 天）：{rec or '—'}")
        out.append(f"  证据强度：{' · '.join(f'{k} {v}' for k, v in (ro.get('surface_basis_strength') or {}).items()) or '—'}")
        _ext = p["dimensions"].get("external_ground_truth_ratio")
        _rep = p["dimensions"].get("reproducible_evidence_ratio")
        _ext_s = f"{_ext:.1%}" if isinstance(_ext, (int, float)) else "—"
        _rep_s = f"{_rep:.1%}" if isinstance(_rep, (int, float)) else "—"
        out.append(f"  验证来源：外部回放 {_ext_s} · 可复现证据 {_rep_s}"
                   "（两者都是读数，不当判据——外部回放下限 1/3 在本仓库的卡构成下不可达，"
                   "见判据「外部验证停滞」的替换说明）")
        out.append(f"  预测口径：可复现 {ro.get('runnable_cards')} · 自称不可度量 "
                   f"{ro.get('declared_unmeasurable')} · 存量无口径 {ro.get('legacy_no_measure')} · "
                   f"实测过 {ro.get('measured_cards')}（记录 {ro.get('measure_runs')} 笔）")
        out.append("")
    cov = p["coverage"]
    out.append(f"[判据覆盖面] 判据 {cov['gates_evaluated']}/{cov['gates_total']} 条已评估 · "
               f"可解读性规则 {cov['readability_evaluated']}/{cov['readability_total']} 条已评估")
    for b in p["broken"]:
        out.append(f"  ✗ {b}")
    for u in p.get("unknown") or []:
        out.append(f"  ? {u}")
    for e in p["errors"]:
        out.append(f"  ✗ {e}")
    out.append("")
    for c in p["candidate_commands"]:
        out.append(f"  可跑：{c['command']}   （{c['why']}）")
    out.append(f"结论：{p['check_verdict']}（{p['fail_count']} 项要处理）")
    out.append("  退出码：0 判据全部评过且无越界 · 1 有判据被违反 · 2 结构坏了或只有数据缺口（结论不可用）")
    if p.get("unknown"):
        out.append("  数据缺口不等于违反：记 unknown，补数据源后再判；下游可用 --usable 只问结论是否可用。")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description="演进闭环体检器（判据：proposals/gates.yaml）")
    ap.add_argument("--check", action="store_true", help="用三态退出码表示结论")
    ap.add_argument("--usable", action="store_true",
                    help="只问「结论可用吗」：判据全部被评估即退 0（有违反也退 0），未被评估才退 2")
    ap.add_argument("--json", action="store_true", help="输出 JSON（面板的数据契约）")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = ap.parse_args()

    payload = evaluate(args.root.resolve())
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    else:
        print(render(payload))
    # 两种问法分开（这是本次落地时踩出来的）：`--check` 的三态是给**人**读的——"有违反"与
    # "判不了"必须分开，否则"体检器坏了"会被读成"本期没事"。但**下游消费者**（reviewer 的
    # measure、周批的前置检查）常只需要"这份结论能不能用"：有违反是数据的事实，不是判据层
    # 失效。把两种问法都做成显式开关，比让调用方去 parse 退出码更不容易出错。
    if args.usable:
        # 只有数据缺口的 incomplete 也是“结论不可用”，不能按可用放行。
        return 2 if payload["check_verdict"] in ("broken", "incomplete") else 0
    return payload["exit_code"] if args.check else 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
