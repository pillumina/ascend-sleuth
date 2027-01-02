#!/usr/bin/env python3
"""按提交差异生成知识 PR 的审核简报。只读本地评估，不生成授权或登记 PR。"""

import argparse
import html
import re
from pathlib import Path

from _cli import main_entry
from groom_common import load_assessment, normalize_commit, repo_root, shared_inbox
from groom_recheck import GitReadError, _changed_cases
from groom_status import status_rows


def _inline(value):
    text = html.escape(" ".join(value.split()), quote=False)
    return re.sub(r"([\\`*_[\]|])", r"\\\1", text)


def _choice(kind, target):
    if kind in ("defer", "reject"):
        return "暂缓" if kind == "defer" else "拒绝"
    if kind == "new_pattern":
        return "新增独立案例"
    labels = {"duplicate": "判为重复，沿用", "covered": "沿用已有案例", "variant": "作为变体并入"}
    if kind not in labels or not target:
        raise ValueError("评估缺少具体建议或目标，请重新比对")
    return f"{labels[kind]} {_inline(target)}"


def render_brief(cases, docs):
    """以最终案例编号关联已批准的草稿。未提交的决定不进入任一列表。"""
    items, questions = [], []
    seen = set()
    for case in cases:
        cid = case["id"]
        if cid in seen or cid not in docs:
            raise ValueError(f"{cid} 重复或缺少对应的草稿")
        seen.add(cid)
        doc = docs[cid]
        a = doc["assessment"]
        human = doc["human_decision"]
        kind = human["decision"]
        target = human.get("candidate_case")
        if (not doc.get("human_decision_valid") or not doc.get("assessment_id")
                or human.get("assessment_id") != doc["assessment_id"]
                or not doc["promotion_gate"]["allowed"]
                or human.get("content_sha256") != case["content_sha256"]
                or doc["content_binding"]["sha256"] != case["content_sha256"]
                or kind != ("new_pattern" if case["is_new"] else "variant")
                or (kind == "variant" and target != cid)):
            raise ValueError(f"{cid} 的提交与批准不符，请核对目标、内容和决定")
        final = _choice(kind, target)
        label = _inline(cid)
        shown = human.get("recommendation")
        if shown:
            choice = _choice(shown["decision"], shown.get("candidate_case"))
            reason = _inline(shown["reason"]).rstrip("。")
            result = f"最终选择{final}"
            if choice != final:
                result = f"用户改判，{result}"
                if human.get("override_reason"):
                    result += "。改判理由为" + _inline(human["override_reason"]).rstrip("。")
            items.append(f"- {label} · 原推荐{choice}。{reason}。{result}。")
        else:
            # 旧记录只有技术分类，不能由此推断用户看到了什么或是否采纳。
            choice = _choice(a["proposed_novelty"], a.get("candidate_case"))
            reason = _inline(a["rationale"]).rstrip("。")
            items.append(f"- {label} · 比对建议{choice}。{reason}。最终选择{final}。")
        # 本地疑点可能含原文、路径或型号，不把模型的原句写进公开简报。
        if a.get("causal_questions"):
            questions.append(f"- {label} · 已经人工确认。请评审复查证据是否支持当前的归因和处置范围。")
        for gap in a.get("uncertainties", []):
            reason = _inline(gap["reason"]).rstrip("。")
            impact = _inline(gap["impact"]).rstrip("。")
            questions.append(f"- {label} · {reason}。{impact}。请评审判断，{_inline(gap['question'])}")
    return "\n".join(["## 审核简报", "", "### 逐项推荐", "", *(items or ["无"]),
                      "", "### 待评审的疑点", "", *(questions or ["无"])])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--draft-key", action="append", default=[], help="草稿键或草稿键=最终案例编号，可重复")
    args = parser.parse_args()
    root = repo_root(Path.cwd())
    inbox = shared_inbox(root)
    base, head = (normalize_commit(root, ref) for ref in (args.base, args.head))
    if not base or not head:
        parser.error("无法解析提交，请检查 --base 和 --head")
    try:
        cases = _changed_cases(root, base, head)
        ids = {c["id"] for c in cases}
        docs = {}
        keys = set()
        for spec in args.draft_key:
            key, _, final_id = spec.partition("=")
            doc = load_assessment(inbox, key)
            human = doc.get("human_decision") or {}
            if human.get("decision") not in ("new_pattern", "variant"):
                continue
            cid = final_id or (human.get("candidate_case") if human["decision"] == "variant"
                               else doc.get("draft_case_id"))
            if cid not in ids:
                continue
            if cid in docs or key in keys or doc.get("draft") != key:
                raise ValueError(f"{cid} 的草稿重复或不匹配")
            docs[cid] = doc
            keys.add(key)
        rows = status_rows(root, base, inbox, draft_keys=keys)
        if {r["draft"] for r in rows if not r["stale"] and r["target_commit"] == base} != keys:
            raise ValueError("草稿缺失、评估已过期或目标与提交基准不符，请核对后重评")
        print(render_brief(cases, docs))
    except (GitReadError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
