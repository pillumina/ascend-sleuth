"""单个案例的因果审核。Agent 判断因果关系，脚本核对引文和逐项结论。"""

from pathlib import Path

from groom_common import case_fingerprint, sha256_full


PROMOTING = ("new_pattern", "variant")
LINKS = {
    "symptom_evidence": "现象与观测",
    "evidence_cause": "证据能否支持根因",
    "cause_symptom": "根因能否解释现象",
    "cause_fix": "修复是否针对根因",
    "source_fidelity": "来源中的关键条件和证据是否保留",
}


def source_texts(path: Path) -> dict:
    """只读本草稿的同名复盘或同目录来源。不按 agent 给出的路径打开文件。"""
    if path.name == "case.yaml":
        paths = [path.with_name("postmortem.md"), path.with_name("sources.yaml")]
    elif path.name.endswith(".case.yaml"):
        paths = [path.with_name(path.name[:-len(".case.yaml")] + ".md")]
    else:
        paths = []
    texts = {}
    for p in paths:
        if p.is_symlink():
            raise ValueError(f"来源文件不能是符号链接：{p.name}")
        if p.exists():
            texts[p.name] = p.read_text(encoding="utf-8-sig")
    return texts


def source_hashes(texts):
    return {name: sha256_full(text) for name, text in texts.items()}


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, dict)):
        for part in value.values() if isinstance(value, dict) else value:
            yield from _strings(part)


def review_issues(review, case, texts):
    """只认逐项支持和可定位的原文。结单、相似案例和顶层 pass 均不能补足证据。"""
    if not isinstance(review, dict) or not review:
        return ["缺少单案例因果审核，请重跑 groom"]
    issues = []
    for key, label in LINKS.items():
        link = review.get(key)
        if not isinstance(link, dict) or not _text(link.get("reason")):
            issues.append(f"{label}：缺少判断或依据")
        elif link.get("verdict") != "supported":
            issues.append(f"{label}：{link['reason']}")

    verification = case.get("verification")
    detail = verification.get("detail") if isinstance(verification, dict) else None
    source = _text(review.get("source_quote"))
    evidence = _text(review.get("case_quote"))
    if not source or not any(source in s for s in _strings(texts or detail)):
        issues.append("来源引文缺失或与原文不符，请核对复盘或验证记录")
    checks = [step.get(field) for step in case.get("diagnosis") or [] if isinstance(step, dict)
              for field in ("check", "expected", "evidence")]
    if not evidence or not any(evidence in s for s in _strings([detail, checks])):
        issues.append("案例引文缺失或不在诊断判据、验证记录中，请补全证据")
    return issues


def promotion_issue(doc, path: Path, case: dict):
    """批准、升格和生成 PR 标记时重读材料，旧决定不能沿用到新内容。"""
    a = doc.get("assessment") or {}
    if not doc.get("assessment_id") or not a.get("causal_review"):
        return "缺少有效的单案例因果审核，请重跑 groom"
    if doc.get("draft_sha256") != case_fingerprint(case):
        return "草稿已变化，请重跑 groom"
    try:
        texts = source_texts(path)
    except (ValueError, OSError) as exc:
        return f"来源无法读取，请检查后重跑 groom（{exc}）"
    if a.get("source_hashes") != source_hashes(texts):
        return "复盘或来源材料已变化，请重跑 groom"
    issues = review_issues(a["causal_review"], case, texts)
    return "；".join(issues) or None
