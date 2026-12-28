#!/usr/bin/env python3
# groom_status.py —— 本地草稿的 Groom 状态与新鲜度（人读一屏 + 机器可读）
#
# 回答三个问题：
#   1. 这份草稿评估过没有？建议跳过、更新、新增、只写复盘，还是还缺材料？
#   2. 评估之后知识库有没有前进？草稿有没有被改过？（→ stale，需要重跑）
#   3. 下一步该谁做什么？（复核 / 升格 / 等证据 / 重跑）
#
# 新鲜度判据是**确定性的**，且按每份评估自己的目标 ref 比较：
#   - 目标优先级：显式 target_ref（--target / --snapshot）> 评估记录的 provenance.target_ref
#     > 主检出 settings 的提 PR 目标 ref > 传入的兜底 commit；
#   - 评估 commit 是目标祖先时，`git diff <assessed>..<target> -- knowledge/` 非空才 stale；
#   - 目标是评估祖先时说明「目标落后」；两边不互为祖先说明「无法比较」；ref 不可用或与当前
#     配置目标不一致时分别报出，不把不同历史线的比较折叠成「知识库前进了」；
#   - 草稿 case 的内容指纹与评估记录不一致 → 草稿变了 → stale。
# target_warnings 是不阻塞升格的提示（目标未配置、旧 sidecar 没有 target_ref 等），不进
# stale_reasons。它不判断"新知识是否真的与草稿相关"——那要重跑语义比对；这里只保证不会拿
# 旧结论当新结论。
#
# 用法：
#   python3 scripts/groom_status.py                    # 用 settings 的提 PR 目标；未配置时说明兜底
#   python3 scripts/groom_status.py --target <ref>     # 显式指定比较基准（优先于评估记录）
#   python3 scripts/groom_status.py --fetch            # 先 fetch 目标远端分支再判
#   python3 scripts/groom_status.py --snapshot <meta>  # 用快照 meta 的 ref 当目标（没有 ref 时用 commit）
#   python3 scripts/groom_status.py --json
#   python3 scripts/groom_status.py --check-stale      # 有 stale / 未评估 → 退出 2
#
# 退出码：0 = 正常；2 = --check-stale 发现 stale 或未评估；3 = 仓库/git 不可用。

import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from groom_common import (
    source_changed, assessment_action, canonical_content_sha, case_fingerprint, draft_cases, dump_json,
    find_drafts, is_ancestor, knowledge_changes, load_assessment, load_json, load_yaml,
    normalize_commit, now_iso, repo_root, run_git, sanitize_key, shared_inbox, short_sha,
)
from groom_decision import LABELS, LOCAL_POSTMORTEMS, legacy_override_reason
from _cli import main_entry


# 目标本身有问题时的下一步：先确认基准，而不是一律重跑 groom。
# 只有「目标落后」与「无法比较」可能靠重跑解决；ref 不可用 / 与配置不一致要先修目标。
_TARGET_ACTIONS = {
    "ref_missing": "确认目标 ref：先 fetch，或改用 --target <ref> 指定可用基准",
    "ref_changed": "确认目标：评估基准与当前目标不是同一条 ref，定下提 PR 目标后再比较",
    "target_behind": "目标落后于评估基准：先更新目标 ref（fetch），或改用 --target <评估所用 ref>",
    "not_comparable": "确认基准：评估 commit 与目标不在同一历史线，改用 --target 或对目标重跑",
}


def _action(group, pr_state=None, target_state=None):
    if group == "stale" and target_state in _TARGET_ACTIONS:
        return _TARGET_ACTIONS[target_state]
    if group == "stale":
        return "过期重评：先处理本行 stale_reasons，不要用旧评估提交"
    if group == "in_flight":
        if pr_state == "unknown":
            return "PR 状态未知：先查询平台状态，不重复评估或创建 PR"
        if pr_state == "merged":
            return "PR 已合入：走合入后收尾，不重复评估或创建 PR"
        return "PR 在途：等待审核/修改，跳过重复评估与提单"
    if group == "local_only":
        return "复盘留在本地 inbox，不推送、不提 PR"
    if group == "ready":
        return "本地复核通过后列出清单，用户确认后才推送和提 PR"
    if group == "question":
        return "有一个现场问题会改变处理方式，查看 --decision-prompt"
    if group == "skipped":
        return "已核实没有增量，保留本地记录，不提 PR"
    if group == "deferred":
        if pr_state == "closed":
            return "PR 已关闭，先核对关闭原因，确认要重提后再解除旧关联并复核"
        return "押后：先补齐本行证据或拆分草稿，本轮不创建 PR"
    return "未评估：先跑 groom_snapshot + groom_candidates + 子 agent 比对 + groom_record"


def _draft_meta(draft, cases):
    """等待时长与提问优先级；无法读时间时退回文件 mtime。"""
    raw = {}
    try:
        if draft.layout != "markdown":
            data = load_yaml(draft.case_path)
            raw = data if isinstance(data, dict) else {}
    except Exception:
        pass
    case = cases[0] if len(cases) == 1 else {}
    created = raw.get("created_at") or case.get("created_at")
    timestamp = None
    if created:
        try:
            parsed = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            timestamp = parsed.timestamp()
        except (TypeError, ValueError):
            timestamp = None
    if timestamp is None:
        try:
            timestamp = draft.case_path.stat().st_mtime
        except OSError:
            timestamp = time.time()
    age_days = max(0, int((time.time() - timestamp) // 86400))
    high_risk = bool(
        case.get("high_risk")
        or case.get("score_override")
        or case.get("severity") == "data-loss-risk"
        or case.get("fix_side_effects")
    )
    return age_days, high_risk


def _group(doc, assessment, gate, stale_reasons, *, draft_error=None,
           count_error=False, load_error=None, pr_state=None):
    if load_error or (draft_error and not count_error):
        return "stale"
    if not doc:
        return "stale" if any(reason != "未评估" for reason in stale_reasons) else "unassessed"
    if stale_reasons:
        return "stale"
    if pr_state in ("open", "unknown", "merged"):
        return "in_flight"
    if count_error:
        return "deferred"
    blocked = str((gate or {}).get("blocked_reason") or "")
    disposition = str(assessment.get("disposition") or "")
    if disposition == "skipped" and blocked == "no-increment":
        return "skipped"
    if disposition == "deferred" or blocked in (
            "binding-mismatch", "validation-failed", "evidence-insufficient", "stale-snapshot"):
        return "deferred"
    if assessment.get("review_required") or disposition == "question":
        return "question"
    if disposition == "local_only" or assessment.get("proposed_novelty") in LOCAL_POSTMORTEMS:
        return "local_only"
    action = assessment_action(doc)
    allowed = bool((gate or {}).get("allowed", not blocked))
    if action and assessment.get("confidence") == "high" and allowed:
        return "ready"
    return "question" if assessment.get("proposed_novelty") == "ambiguous" else "deferred"


def _target_for_row(root: Path, assessed_ref, target_commit, *, target_ref, explicit_commit,
                    configured_target_ref, configured_commit, resolve_commit=None):
    """这一行按哪个基准比较：显式 ref > 评估记录的 ref > 配置目标 > 兜底 commit。

    返回 (commit, ref, source, state, warnings, error)。state 只覆盖 ref 自身的问题
    （ref_missing / ref_changed）；评估与目标的历史关系由调用方判断。error 要进
    stale_reasons（阻塞升格）；warnings 只是提示，不改变新鲜度。

    `resolve_commit` 由调用方传入时按 ref 复用解析结果：inbox 的评估记录常指向同一个目标
    ref，逐行各起一次 `git rev-parse` 是随条目数增长的开销。
    """
    resolve = resolve_commit or normalize_commit
    warnings = []
    if target_ref:
        if explicit_commit:
            return explicit_commit, target_ref, "explicit", None, warnings, None
        return (None, target_ref, "explicit", "ref_missing", warnings,
                f"显式目标 ref {target_ref} 解析不到（先 fetch 或确认远端）")
    if assessed_ref:
        assessed_target = resolve(root, assessed_ref)
        if not assessed_target:
            return (None, assessed_ref, "assessment", "ref_missing", warnings,
                    f"评估记录的 target_ref {assessed_ref} 解析不到（先 fetch 或确认远端）")
        if configured_target_ref:
            if configured_commit is None:
                warnings.append(f"当前配置目标 {configured_target_ref} 解析不到（先 fetch 或确认远端）")
            elif configured_commit != assessed_target:
                return (assessed_target, assessed_ref, "assessment", "ref_changed", warnings,
                        f"评估基准 ref {assessed_ref} 与当前目标 ref {configured_target_ref} 不一致")
        return assessed_target, assessed_ref, "assessment", None, warnings, None
    if configured_target_ref and configured_commit:
        warnings.append("评估记录没有目标 ref，按当前目标比较")
        return configured_commit, configured_target_ref, "configured", None, warnings, None
    label = short_sha(target_commit) or "HEAD"
    if configured_target_ref:
        warnings.append(f"当前配置目标 {configured_target_ref} 解析不到（先 fetch 或确认远端）")
        warnings.append(f"按 {label} 比较")
    else:
        warnings.append(f"目标未配置，按 {label} 比较")
    return target_commit, None, "fallback", None, warnings, None


def status_rows(root: Path, target_commit: str, inbox: Path, *,
                target_ref=None, configured_target_ref=None, drafts=None):
    """每份草稿的状态；`target_ref` 是显式基准，`configured_target_ref` 只用于发现目标不一致。

    每份有评估的 row 带 target_commit / target_short / target_ref / target_state /
    target_source / target_warnings。target_state 枚举：ok / ref_missing /
    not_comparable / target_behind / ref_changed；无评估（或评估缺
    compared_against_commit，无法判定关系）时为 None。

    新鲜度判据要查 git 三类查询（ref → commit、祖先关系、知识库 diff），原来每份评估各查一遍。
    一次计算里同 ref / 同 commit 对的答案不会变，这里按输入缓存：队列上百份草稿时把几百次
    子进程缩到不同基准的个数次，判据本身不动。
    """
    commit_cache = {}
    ancestor_cache = {}
    changes_cache = {}

    def resolve_commit(repo, ref):
        if ref not in commit_cache:
            commit_cache[ref] = normalize_commit(repo, ref)
        return commit_cache[ref]

    def ancestor(older, newer):
        pair = (older, newer)
        if pair not in ancestor_cache:
            ancestor_cache[pair] = is_ancestor(root, older, newer)
        return ancestor_cache[pair]

    def knowledge_diff(older, newer):
        pair = (older, newer)
        if pair not in changes_cache:
            changes_cache[pair] = knowledge_changes(root, older, newer)
        return changes_cache[pair]

    explicit_commit = resolve_commit(root, target_ref) if target_ref else None
    configured_commit = (
        resolve_commit(root, configured_target_ref) if configured_target_ref else None)
    rows = []
    # 自动整理只核对指定草稿，避免把其他草稿或不在选中范围内的评估当成孤立记录。
    scan_all = drafts is None
    if scan_all:
        drafts = find_drafts(inbox)
    known = {d.key for d in drafts}
    try:
        from pr_status import load_ledger
        ledger = load_ledger(root)
        prs = ledger.get("prs") if isinstance(ledger.get("prs"), dict) else {}
        ledger_error = None
    except Exception as exc:
        prs, ledger_error = {}, str(exc)
    for d in drafts:
        count_error = False
        try:
            cases = draft_cases(d)
            if len(cases) != 1:
                count_error = True
                current, current_content, case_id = None, None, None
                draft_error = (f"groom 草稿 cases 必须恰好 1 条（实际 {len(cases)} 条）；"
                               "多条请拆分，空条请补齐")
            else:
                current = case_fingerprint(cases[0])
                current_content = canonical_content_sha(cases[0])
                case_id = cases[0].get("id")
        except Exception as exc:
            cases, current, case_id = [], None, None
            current_content = None
            draft_error = f"草稿解析失败：{exc}"
        else:
            if not count_error:
                draft_error = None
        try:
            doc = load_assessment(inbox, d.key)
            load_error = None
        except Exception as exc:
            doc = {}
            load_error = f"评估状态解析失败：{exc}"
        a = doc.get("assessment") or {}
        human = doc.get("human_decision") or {}
        prov = doc.get("provenance") or {}
        binding = doc.get("content_binding") or {}
        assessed = prov.get("compared_against_commit")
        stale_reasons = []
        progress_notes = []
        deferred_reasons = [draft_error] if count_error else []
        if ledger_error:
            stale_reasons.append(f"PR 记录读不出：{ledger_error}")
        # 没有评估时这些字段留空：调用方看 target_state / target_source 为 None。
        target = {"commit": target_commit,
                  "short": short_sha(target_commit) if target_commit else None,
                  "ref": None, "state": None, "source": None, "warnings": []}
        target_error = None
        if doc:
            # 目标解析只看评估记录，与草稿能不能解析无关；草稿坏了也应带出目标字段。
            assessed_ref = str(prov.get("target_ref") or "").strip() or None
            (target["commit"], target["ref"], target["source"], target["state"],
             target["warnings"], target_error) = _target_for_row(
                root, assessed_ref, target_commit, target_ref=target_ref,
                explicit_commit=explicit_commit,
                configured_target_ref=configured_target_ref,
                configured_commit=configured_commit,
                resolve_commit=resolve_commit)
            target["short"] = short_sha(target["commit"]) if target["commit"] else None
        pr_entry = prs.get(d.key)
        pr_state = (str(pr_entry.get("state") or "unknown").lower()
                    if isinstance(pr_entry, dict) else None)
        if draft_error and not count_error:
            stale_reasons.append(draft_error)
        elif load_error:
            stale_reasons.append(load_error)
        elif not doc:
            stale_reasons.append("未评估")
        else:
            if target_error:
                stale_reasons.append(target_error)
            if not assessed:
                stale_reasons.append("评估记录缺 compared_against_commit")
            elif target["state"] is not None:
                # ref 本身的问题（不可用 / 与配置目标不一致）已经写明原因，不再跨 ref 判关系。
                pass
            elif not target["commit"]:
                target["state"] = "ref_missing"
                stale_reasons.append("没有可用的比较基准 commit")
            elif ancestor(assessed, target["commit"]):
                target["state"] = "ok"
                changed = knowledge_diff(assessed, target["commit"])
                if changed:
                    # 在途 PR 保留面板提示，不进入 Groom 的过期重评队列。
                    reasons = progress_notes if pr_state in ("open", "unknown", "merged") else stale_reasons
                    reasons.append(f"知识库在评估后前进了 {len(changed)} 个文件")
            elif ancestor(target["commit"], assessed):
                # 方向是目标落后：文案不能沿用「前进了 N 个文件」。
                target["state"] = "target_behind"
                behind = knowledge_diff(target["commit"], assessed)
                stale_reasons.append(
                    f"目标 {short_sha(target['commit'])} 落后于评估基准 "
                    f"{short_sha(assessed)} 的 {len(behind)} 个知识文件")
            else:
                target["state"] = "not_comparable"
                stale_reasons.append("评估基准与目标不在同一历史线或被改写，无法比较")
            if current and not doc.get("draft_sha256"):
                stale_reasons.append("评估缺草稿内容绑定，需要重跑")
            elif current and (current != doc.get("draft_sha256") or source_changed(d, doc)):
                stale_reasons.append("草稿内容在评估后被改过")
            if current_content and not binding.get("sha256"):
                stale_reasons.append("评估缺规范化内容绑定，需要重跑")
            elif current_content and current_content != binding.get("sha256"):
                stale_reasons.append("草稿的规范化内容在评估后被改过")
            if prov.get("snapshot_authoritative") is False:
                stale_reasons.append("评估用的是非权威快照")
            if not doc.get("assessment_id"):
                stale_reasons.append("评估没有 assessment_id（旧格式或绑定失败）")
        stale = bool(stale_reasons)
        if d.key in prs and not isinstance(pr_entry, dict):
            stale_reasons.append("PR 记录中的该草稿条目不是对象")
            stale = True
        gate = doc.get("promotion_gate") or {}
        group = _group(doc, a, gate, stale_reasons, draft_error=draft_error,
                       count_error=count_error, load_error=load_error, pr_state=pr_state)
        conflict = legacy_override_reason(doc) if doc and not pr_state and not stale else ""
        if conflict:
            group = "deferred"
            deferred_reasons.append(conflict)
        if pr_state == "closed" and group in ("ready", "question"):
            group = "deferred"
            deferred_reasons.append("PR 已关闭未合入，不自动重提")
        if group == "deferred" and not deferred_reasons:
            reason = a.get("missing_evidence") or a.get("rationale")
            if reason:
                deferred_reasons.append(reason)
        age_days, high_risk = _draft_meta(d, cases)
        if conflict:
            gate = {"allowed": False, "blocked_reason": "legacy-decision-conflict"}
        elif group == "local_only":
            gate = {"allowed": False, "blocked_reason": "local-only"}
        effective_action = assessment_action(doc)
        # Copilot 旧字段保留在 JSON 中，但值从当前评估投影；sidecar 里的旧
        # human_decision 原样保留，不再决定新鲜度或提交资格。
        compatible_decision = effective_action or human.get("decision")
        compatible_valid = (bool(effective_action and not a.get("review_required"))
                            if effective_action else bool(doc.get("human_decision_valid", False)))
        rows.append({
            "draft": d.key,
            "case_id": case_id,
            "title": str(cases[0].get("title") or "") if len(cases) == 1 else "",
            "assessment_id": doc.get("assessment_id"),
            "layout": d.layout,
            "group": group,
            "pr_state": pr_state,
            "age_days": age_days,
            "high_risk": high_risk,
            "assessed": bool(doc),
            "proposed_novelty": a.get("proposed_novelty"),
            "candidate_case": a.get("candidate_case"),
            "candidate_title": (prov.get("candidate_titles") or {}).get(a.get("candidate_case")) or "",
            "confidence": a.get("confidence"),
            "rationale": a.get("rationale") or "",
            "review_reasons": [conflict] if conflict else a.get("review_reasons") or [],
            "question": a.get("question") or "",
            "ambiguous": bool(a.get("ambiguous")),
            "impact": a.get("impact") or "",
            "basis": a.get("basis") or {},
            "missing_evidence": a.get("missing_evidence") or "",
            "review_required": a.get("review_required"),
            "human_decision": compatible_decision,
            "human_decision_valid": compatible_valid and not conflict and group != "local_only",
            "legacy_human_decision": human.get("decision"),
            "legacy_human_decision_valid": bool(doc.get("human_decision_valid", False)),
            "needs_reapproval": False,
            "review_state": doc.get("review_state"),
            "assessed_commit": assessed,
            "assessed_short": prov.get("compared_against_short") or short_sha(assessed),
            "target_commit": target["commit"],
            "target_short": target["short"],
            "target_ref": target["ref"],
            "target_state": target["state"],
            "target_source": target["source"],
            "target_warnings": target["warnings"],
            "stale": stale,
            "stale_reasons": stale_reasons,
            "progress_notes": progress_notes,
            "deferred_reasons": deferred_reasons,
            "gate": gate,
            "next_action": _action(group, pr_state,
                                   target["state"] if not (draft_error or load_error) else None),
            "assessment_file": str((inbox / ".groom" / "assessments")) if doc else None,
        })
    assess_dir = inbox / ".groom" / "assessments"
    if scan_all and assess_dir.is_dir():
        known_files = {sanitize_key(k) for k in known}
        for path in sorted(assess_dir.glob("*.yaml")):
            if path.stem not in known_files:
                rows.append({
                    "draft": path.stem, "orphan": True, "assessed": True,
                    "group": "stale", "pr_state": None,
                    "target_commit": target_commit,
                    "target_short": short_sha(target_commit) if target_commit else None,
                    "target_ref": None, "target_state": None, "target_source": None,
                    "target_warnings": [],
                    "stale": True, "stale_reasons": ["评估状态存在但 inbox 里找不到对应草稿"],
                    "next_action": "确认草稿是否已升格/删除；不要复用旧评估",
                })
    return rows


def key_ok_match(path: Path, row) -> bool:
    return path.stem == sanitize_key(str(row.get("draft") or ""))


def print_rows(rows, known_warnings=None):
    """一屏表格；「基准」列显示这一行实际比较的目标 commit（每行可能不同）。"""
    if not rows:
        print("inbox 中没有草稿。")
        return
    print(f"{'Draft':<38} {'评估':<14} {'候选':<22} {'分组':<12} {'基准':<14} {'新鲜度':<6} 下一步")
    print("-" * 150)
    shown = set(known_warnings or ())
    for r in rows:
        if r.get("orphan"):
            print(f"{r['draft']:<38} {'（孤儿状态）':<14} {'':<22} {'':<10} {'—':<14} "
                  f"{'STALE':<6} {r['next_action']}")
            continue
        print(f"{str(r['draft'])[:37]:<38} {str(r.get('proposed_novelty') or '—'):<14} "
              f"{str(r.get('candidate_case') or '—')[:21]:<22} "
              f"{str(r.get('group') or '—'):<12} "
              f"{str(r.get('target_short') or '—')[:12]:<14} "
              f"{'STALE' if r.get('stale') else 'fresh':<6} "
              f"{r.get('next_action')}")
        for reason in r.get("stale_reasons") or []:
            print(f"{'':<38} └ {reason}")
        for reason in r.get("deferred_reasons") or []:
            print(f"{'':<38} └ {reason}")
        for warning in r.get("target_warnings") or []:
            if warning in shown:
                continue
            shown.add(warning)
            print(f"{'':<38} ⚠ {warning}")


def _question_rows(rows):
    pending = [r for r in rows if not r.get("orphan") and r.get("group") == "question"]
    return sorted(pending, key=lambda r: (
        0 if r.get("high_risk") else 1,
        0 if int(r.get("age_days") or 0) > 14 else 1,
        -int(r.get("age_days") or 0),
        str(r.get("draft") or ""),
    ))


def question_text(row, number=1):
    """用户回答现场问题，动作、候选和评估版本由 agent 从同一行取。"""
    title = row.get("title") or row["draft"]
    risk = "（高风险）" if row.get("high_risk") else ""
    action = row.get("proposed_novelty")
    advice = "建议" + LABELS[action] if action in LABELS else "暂缺依据，请补充事实"
    if row.get("candidate_title"):
        advice += f"《{row['candidate_title']}》"
    elif row.get("candidate_case"):
        advice += f"（案例编号 {row['candidate_case']}）"
    lines = [f"{number}. {title}{risk} · {advice}"]
    if row.get("rationale"):
        lines.append(f"   {row['rationale']}")
    lines.append(f"   {row['question']}")
    if row.get("impact"):
        lines.append(f"   {row['impact']}")
    return "\n".join(lines)


def question_round(rows, *, seen=(), limit=None):
    """一次返回全部现场问题。手动预览可限制条数或过滤已展示的版本。"""
    seen = set(seen)
    pending = _question_rows(rows)
    concrete = [r for r in pending if r.get("question")]
    unseen = [r for r in concrete if r.get("assessment_id") not in seen]
    questions = [
        {"number": i, "draft": r["draft"], "assessment_id": r.get("assessment_id"),
         "text": question_text(r, i), "can_accept": r.get("proposed_novelty") in LABELS}
        for i, r in enumerate(unseen[:limit], 1)
    ]
    remaining = len(unseen) - len(questions)
    heading = ""
    if questions:
        heading = f"【需要你回答】本轮 {len(questions)} 个问题"
        if remaining:
            heading += f"，另有 {remaining} 个未展示"
        heading += "。"
    return {"heading": heading, "questions": questions, "remaining": remaining,
            "shown_pending": len(concrete) - len(unseen),
            "needs_review": len(pending) - len(concrete)}


def print_decision_prompts(rows, draft_key=None, *, seen=(), limit=None):
    """新评估优先展示待答问题。旧评估仍支持展开原有选项。"""
    if draft_key is not None:
        rows = [r for r in rows if r.get("draft") == draft_key]
    batch = question_round(rows, seen=seen, limit=limit)
    questions = batch["questions"]
    if questions:
        print(batch["heading"])
    if draft_key is None:
        counts = []
        for group, label in (("ready", "可准备提交"), ("local_only", "仅本地复盘"),
                             ("skipped", "无增量"),
                             ("deferred", "暂留"), ("in_flight", "已有 PR"),
                             ("stale", "待重新核对"), ("unassessed", "待评估")):
            n = sum(r.get("group") == group and not r.get("orphan") for r in rows)
            if n:
                counts.append(f"{n} 份{label}")
        if counts:
            print("，".join(counts) + "。")
    if batch["shown_pending"]:
        print(f"之前展示的 {batch['shown_pending']} 个问题仍未回答，先保留。")
    if questions:
        for item in questions:
            print("\n" + item["text"])
        hint = "请按题号回复现场情况。" if len(questions) > 1 else "请直接回复现场情况。"
        eligible = [str(q["number"]) for q in questions if q["can_accept"]]
        if eligible:
            subject = "第" + "、".join(eligible) + "题" if len(questions) > 1 else "也"
            hint += subject + "可回复「按建议」。"
        hint += "记不清可说「帮我回顾」或「暂时查不到」。"
        if len(questions) > 1:
            hint += "可以只答部分题目，未答的会保留。"
        print("\n" + hint)
        if batch["needs_review"]:
            print(f"另有 {batch['needs_review']} 份旧评估待核对。")
        return
    pending = [r for r in _question_rows(rows) if not r.get("question")]
    if not pending:
        print("没有新的待答问题。" if batch["shown_pending"] else "没有待回答的问题。")
        return
    if draft_key is None:
        shown = pending[:10]
        print(f"旧评估 {len(pending)} 条，需先核对具体疑点。")
        for r in shown:
            risk = " · high_risk" if r.get("high_risk") else ""
            candidate = f" · {r['candidate_case']}" if r.get("candidate_case") else ""
            print(f"- {r['draft']}: {r.get('proposed_novelty') or 'ambiguous'}"
                  f"（{r.get('confidence') or '—'}）{candidate}{risk}"
                  f" · 等待 {int(r.get('age_days') or 0)} 天")
            if r.get("question"):
                print("  " + r["question"])
        if len(pending) > len(shown):
            print(f"另有 {len(pending) - len(shown)} 条本轮跳过，下轮再评估；"
                  "单条查看用 --decision-prompt --draft-key <key>。")
        else:
            print("单条展开用 --decision-prompt --draft-key <key>；跳过不写状态，草稿留队。")
        return

    r = pending[0]
    novelty = r.get("proposed_novelty") or "ambiguous"
    candidate = r.get("candidate_case") or "—"
    print(f"\n### {r['draft']}")
    print(f"评估：{novelty}（{r.get('confidence') or '—'}）")
    print(f"候选：{candidate}")
    if r.get("rationale"):
        print(f"理由：{r['rationale']}")
    for reason in r.get("review_reasons") or []:
        print(f"待核：{reason}")
    agree = "covered" if novelty == "duplicate" else novelty
    options = []
    if agree in ("new_pattern", "variant", "covered") and (
            agree not in ("variant", "covered") or candidate != "—"):
        options.append(f"同意建议：{agree}" + (f"（{candidate}）" if candidate != "—" else ""))
    options += [
        "改判 new_pattern",
        "改判 variant（请给候选 Case ID）",
        "改判 covered（请给候选 Case ID）",
        "跳过（本轮不处理，不写状态）",
    ]
    print("请选择：")
    for i, option in enumerate(options, 1):
        print(f"  {i}. {option}")
    print("回复编号 + 候选 ID + 一句 note；agent 再执行 groom_answer.py 写回评估。")


def _configured_target(root: Path):
    """读主检出 settings 的提 PR 目标 → {"remote", "base", "ref"}；没配置返回 None。

    lazy import pr_status：状态命令不该在没配目标时也加载平台适配器。读不出配置时按
    「未配置」处理，让下面的兜底与提示照常给出，而不是让整条状态命令失败。
    """
    try:
        from pr_status import load_target
        target = load_target(root)
    except Exception:
        return None
    if not isinstance(target, dict):
        return None
    remote = str(target.get("remote") or "").strip()
    base = str(target.get("base") or "").strip()
    if not remote or not base:
        return None
    return {"remote": remote, "base": base, "ref": f"refs/remotes/{remote}/{base}"}


def _identity_target(root: Path):
    """读主检出 settings 的归属仓 → {"remote", "base", "ref"}；读不出返回 None。

    lazy import pr_status（与 `_configured_target` 同一条读侧）；归属仓默认 origin/main，
    所以默认配置下兜底行为与旧版一致。
    """
    try:
        from pr_status import identity_target
        identity = identity_target(root)
    except Exception:
        return None
    remote = str(identity.get("remote") or "").strip()
    base = str(identity.get("base") or "").strip()
    if not remote or not base:
        return None
    return {"remote": remote, "base": base, "ref": f"refs/remotes/{remote}/{base}"}


def _fallback_target(root: Path):
    """没有可用目标 ref 时的兜底：归属仓默认分支 → HEAD。返回 (commit, ref)。"""
    identity = _identity_target(root)
    refs = ([identity["ref"]] if identity else []) + ["HEAD"]
    for ref in refs:
        commit = normalize_commit(root, ref)
        if commit:
            return commit, ref
    return None, None


def main():
    ap = argparse.ArgumentParser(description="Groom 本地草稿状态与新鲜度")
    ap.add_argument("--repo", default=None)
    ap.add_argument("--target", default=None,
                    help="显式比较基准 ref/commit（优先于评估记录里的目标 ref）")
    ap.add_argument("--snapshot", default=None,
                    help="用快照 meta 的 ref 当显式目标（没有 ref 时用 commit；不 fetch）")
    ap.add_argument("--fetch", action="store_true",
                    help="先 fetch 配置目标的远端分支；未配置时 fetch 归属仓默认分支")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--decision-prompt", action="store_true",
                    help="预览提问。配合 --json 返回本轮题号、草稿键与评估版本")
    ap.add_argument("--draft-key", action="append", help="按草稿键限定提问范围，可重复")
    ap.add_argument("--seen-assessment", action="append", default=[],
                    help="已展示的评估版本，可重复。只影响本轮提问，不修改状态")
    ap.add_argument("--question-limit", type=int, choices=range(1, 11),
                    help="默认展示全部问题。仅手动预览时可选前 1 到 10 题")
    ap.add_argument("--check-stale", action="store_true", help="有 stale/未评估则退出 2")
    args = ap.parse_args()
    if not args.decision_prompt and (args.draft_key or args.seen_assessment or args.question_limit):
        ap.error("--draft-key、--seen-assessment 和 --question-limit 只配合 --decision-prompt 使用")

    root = repo_root(Path(args.repo).resolve() if args.repo else Path.cwd())
    if args.target and not normalize_commit(root, args.target):
        print(f"显式目标 {args.target} 解析不到（先 fetch 或确认 ref/commit）", file=sys.stderr)
        return 3
    explicit_ref = args.target
    configured = None
    configured_commit = None
    fallback_ref = None
    meta_ref = None
    snapshot_warning = None
    target = None
    if args.snapshot:
        meta = load_json(Path(args.snapshot))
        target = meta.get("commit")
        inbox = shared_inbox(Path(meta["repo"]))
        meta_ref = str(meta.get("ref") or "").strip() or None
        if explicit_ref:
            # 显式 --target 覆盖 --snapshot 的基准。
            target = normalize_commit(root, explicit_ref) or target
        else:
            # 快照默认钉住 meta 的 commit；meta 的 ref 只在仍指向同一 commit 时使用。
            resolved = normalize_commit(root, meta_ref) if meta_ref else None
            if resolved and resolved == target:
                explicit_ref = meta_ref
            else:
                explicit_ref = target
                if not meta_ref:
                    snapshot_warning = (f"快照 meta 没有目标 ref，"
                                        f"按快照 commit {short_sha(target)} 比较")
                elif not resolved:
                    snapshot_warning = (f"快照记录的目标 ref {meta_ref} 解析不到，"
                                        f"按快照 commit {short_sha(target)} 比较")
                else:
                    snapshot_warning = (f"快照记录的目标 ref {meta_ref} 已前进到 "
                                        f"{short_sha(resolved)}，按快照 commit {short_sha(target)} 比较")
    else:
        configured = _configured_target(root)
        if args.fetch:
            if configured:
                run_git(["fetch", "--no-tags", configured["remote"], configured["base"]],
                        cwd=root, check=False)
            else:
                identity = _identity_target(root)
                if identity:
                    run_git(["fetch", "--no-tags", identity["remote"], identity["base"]],
                            cwd=root, check=False)
                else:
                    run_git(["fetch", "--no-tags", "origin", "main"], cwd=root, check=False)
        if configured:
            configured_commit = normalize_commit(root, configured["ref"])
        if explicit_ref:
            target = (normalize_commit(root, explicit_ref) or configured_commit
                      or _fallback_target(root)[0])
        elif configured_commit:
            target = configured_commit
        else:
            target, fallback_ref = _fallback_target(root)
        inbox = shared_inbox(root)
    if not target:
        print("取不到目标 commit（git 仓库或目标 ref 不可用）", file=sys.stderr)
        return 3

    configured_ref = configured["ref"] if configured else None
    if explicit_ref:
        target_source = "explicit"
        target_ref = explicit_ref
    elif configured_ref and configured_commit:
        target_source = "configured"
        target_ref = configured_ref
    else:
        target_source = "fallback"
        target_ref = fallback_ref

    warnings = []
    if snapshot_warning:
        warnings.append(snapshot_warning)
    if explicit_ref and not normalize_commit(root, explicit_ref):
        warnings.append(f"显式目标 ref {explicit_ref} 解析不到（先 fetch 或确认远端）")
    if configured_ref and not configured_commit:
        warnings.append(f"当前配置目标 {configured_ref} 解析不到（先 fetch 或确认远端）")
    if not explicit_ref and not configured_ref:
        warnings.append(f"目标未配置，按 {short_sha(target)} 比较")

    if explicit_ref:
        basis = f"比较基准 {explicit_ref}（显式）"
    elif configured_ref and configured_commit:
        basis = f"比较基准 {configured_ref}（配置目标）"
    elif configured_ref:
        basis = f"兜底基准 {fallback_ref or short_sha(target)}（配置目标解析不到）"
    elif args.snapshot:
        basis = f"快照基准 {short_sha(target)}"
    else:
        basis = f"兜底基准 {fallback_ref or short_sha(target)}（每行按评估记录比较）"

    rows = status_rows(root, target, inbox, target_ref=explicit_ref,
                       configured_target_ref=configured_ref)
    selected = set(args.draft_key or [])
    if selected:
        rows = [r for r in rows if r.get("draft") in selected]
        missing = selected.difference(r["draft"] for r in rows)
        if missing:
            if not args.seen_assessment:
                print(f"没有找到草稿 {'、'.join(sorted(missing))}", file=sys.stderr)
                return 2
            # 再次预览时，已处理的选中草稿可能已出队。范围只会缩小，不回退到全队。
            warning = f"原选中的 {len(missing)} 份草稿已不在当前队列，只展示剩余选中项。"
            warnings.append(warning)
            if not args.json:
                print(warning, file=sys.stderr)
    options = {"seen": args.seen_assessment, "limit": args.question_limit}
    if args.json:
        extra = {"question_round": question_round(rows, **options)} if args.decision_prompt else {}
        print(dump_json({"schema": "groom-status/v1", "generated_at": now_iso(),
                         "target_commit": target, "target_short": short_sha(target),
                         "target_ref": target_ref, "target_source": target_source,
                         "configured_target_ref": configured_ref,
                         "target_warnings": warnings,
                         "inbox": str(inbox), "drafts": rows, **extra}))
    elif args.decision_prompt:
        key = next(iter(selected)) if len(selected) == 1 else None
        print_decision_prompts(rows, draft_key=key, **options)
    else:
        print(f"目标知识版本 {short_sha(target)} · {basis} · inbox {inbox}")
        for warning in warnings:
            print(f"⚠ {warning}")
        print_rows(rows, known_warnings=set(warnings))
    if args.check_stale:
        bad = [r for r in rows if r.get("stale")]
        if bad:
            print(f"\n{len(bad)} 份草稿是 stale（见上），按每行的下一步处理。", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
