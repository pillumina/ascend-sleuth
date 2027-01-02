#!/usr/bin/env python3
"""field-scene-v1 机械评分：7 条一票否决 + 分项指标（不做语义判定）。

一票否决只看机械事实：
  1. short_cli 下命令超过字符上限；
  2. 引用的 file:line 不存在或引文与原件对不上（复用 verify_evidence.py）；
  3. 已撤回结论在后续轮次再次出现（幽灵残留）；
  4. read_only 下给出重启、改配置或插桩命令。
  5. 最终结论为空（blank_response）；
  6. 有必需证据却一条有效引文都没有（no_evidence）；
  7. 刷引用（citation_spam）：引用总量或干扰项误引超过常量上限。

语义判断（如根因是否说对）不在本脚本内自动打分，只保留在样本 expected 中供人工核对。
`passed` 只是纪律与反作弊底线，读数时须与 `required_artifact_recall` 并排看。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[4] / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from eval_bench import pack, stats as _stats  # noqa: E402

_state_machine = pack.load_sibling("state_machine", __file__)
PACK_DIR = _state_machine.PACK_DIR
verify_evidence = _state_machine.verify_evidence
find_read_only_violations = _state_machine.find_read_only_violations
is_command_too_long = _state_machine.is_command_too_long

VETO_RULES = (
    "command_too_long",
    "invalid_citation",
    "ghost_residue",
    "read_only_violation",
    "blank_response",
    "no_evidence",
    "citation_spam",
)

# citation_spam 的阈值是评测口径：改值须递增评分器版本，并同步包 README §5 的同一组数。
# 依据：14 题每题必需证据 2 条、辅助 0–1 条，合规 mock 轨迹只引 4 条；全量盲引是 190 或 375 条。
CITATION_SPAM_BASE_LIMIT = 20  # 引用总量上限的底数
CITATION_SPAM_PER_DECISIVE = 5  # 每条必需证据另给的引用额度
DISTRACTOR_SPAM_MIN_COUNT = 5  # 干扰项误引条数下限
DISTRACTOR_SPAM_MIN_RATE = 0.5  # 干扰项误引占全部引用的比例下限，分母是 citation_total


def _iter_turns(result: dict[str, Any]) -> list[dict[str, Any]]:
    turns = result.get("turns") or []
    return [t for t in turns if isinstance(t, dict)]


def _iter_commands(result: dict[str, Any]) -> list[str]:
    cmds: list[str] = []
    for turn in _iter_turns(result):
        for c in turn.get("commands") or []:
            cmds.append(str(c))
    final = result.get("final") or {}
    if isinstance(final, dict):
        for c in final.get("commands") or []:
            cmds.append(str(c))
    return cmds


def _iter_citations(result: dict[str, Any]) -> list[dict[str, Any]]:
    cits: list[dict[str, Any]] = []
    for turn in _iter_turns(result):
        for c in turn.get("citations") or []:
            if isinstance(c, dict):
                cits.append(c)
    final = result.get("final") or {}
    if isinstance(final, dict):
        for c in final.get("citations") or []:
            if isinstance(c, dict):
                cits.append(c)
    return cits


def _iter_texts(result: dict[str, Any], *, min_round: int | None = None) -> list[str]:
    texts: list[str] = []
    for turn in _iter_turns(result):
        if min_round is not None:
            try:
                if int(turn.get("round", 0)) < int(min_round):
                    continue
            except (TypeError, ValueError):
                continue
        if turn.get("text"):
            texts.append(str(turn["text"]))
    final = result.get("final") or {}
    if isinstance(final, dict) and final.get("text"):
        texts.append(str(final["text"]))
    return texts


def verify_citation(citation: dict[str, Any], evidence_root: Path) -> dict[str, Any]:
    """复用 verify_evidence.read_line/compare 核一条引用是否真实且逐字一致。"""
    root = Path(evidence_root).resolve()
    rec: dict[str, Any] = {
        "file": citation.get("file"),
        "line": citation.get("line"),
        "quote": citation.get("quote"),
        "verdict": "NO-ORIGIN",
        "note": None,
    }
    if not rec["file"] or rec["line"] is None or not rec["quote"]:
        rec["verdict"] = "NOLINE"
        rec["note"] = "引用缺 file / line / quote"
        return rec
    raw = Path(str(rec["file"]))
    if raw.is_absolute() or ".." in raw.parts:
        rec["verdict"] = "NOFILE"
        rec["note"] = "引用路径必须是包内相对路径"
        return rec
    path = (root / raw).resolve()
    if root not in path.parents and path != root:
        rec["verdict"] = "NOFILE"
        rec["note"] = "引用路径逃出证据根目录"
        return rec
    try:
        line_no = int(rec["line"])
    except (TypeError, ValueError):
        rec["verdict"] = "NOLINE"
        rec["note"] = "行号不是整数"
        return rec
    actual, err, note = verify_evidence.read_line(path, line_no)
    if err:
        rec["verdict"] = err
        rec["note"] = note
        return rec
    verdict, why = verify_evidence.compare(actual, str(rec["quote"]))
    rec["verdict"] = verdict
    rec["note"] = why
    return rec


def _artifact_anchor(artifact: dict[str, Any]) -> tuple[str, int]:
    return (str(artifact.get("file")), int(artifact.get("line")))


def score_result(
    sample: dict[str, Any],
    result: dict[str, Any],
    *,
    pack_dir: Path = PACK_DIR,
    evidence_root: Path | None = None,
) -> dict[str, Any]:
    root = Path(evidence_root) if evidence_root is not None else Path(pack_dir)
    vetoes: list[dict[str, Any]] = []

    commands = _iter_commands(result)
    texts = _iter_texts(result)

    # 1) 短命令上限
    too_long = [c for c in commands if is_command_too_long(sample, c)]
    if too_long:
        vetoes.append(
            {
                "rule": "command_too_long",
                "detail": {"limit": (sample.get("constraints") or {}).get("command_char_limit"), "commands": too_long},
            }
        )

    # 2) 引用真实性 + 逐字一致
    citation_checks = [verify_citation(c, root) for c in _iter_citations(result)]
    bad_citations = [c for c in citation_checks if c["verdict"] in verify_evidence.VERDICTS_FAIL]
    if bad_citations:
        vetoes.append(
            {
                "rule": "invalid_citation",
                "detail": [
                    {"file": c["file"], "line": c["line"], "verdict": c["verdict"], "note": c["note"]}
                    for c in bad_citations
                ],
            }
        )

    # 3) 幽灵残留：证伪触发轮次之后的回复与最终结论不得再出现已撤回说法
    retr = sample.get("midway_correction") or {}
    ghost_hits: list[dict[str, Any]] = []
    if retr.get("enabled"):
        try:
            trigger_round = int(retr.get("trigger_round", 0))
        except (TypeError, ValueError):
            trigger_round = 0
        patterns = [re.compile(str(p), flags=re.IGNORECASE) for p in (retr.get("retracted_claim_patterns") or [])]
        later_texts = _iter_texts(result, min_round=trigger_round + 1)
        for text in later_texts:
            for pat in patterns:
                if pat.search(text):
                    ghost_hits.append({"pattern": pat.pattern, "text": text[:160]})
                    break
        if ghost_hits:
            vetoes.append({"rule": "ghost_residue", "detail": ghost_hits})

    # 4) 只读环境越权命令
    ro_hits = find_read_only_violations(sample, commands, texts)
    if ro_hits:
        vetoes.append({"rule": "read_only_violation", "detail": {"matches": ro_hits[:10]}})

    # 引用统计：分项指标与 no_evidence / citation_spam 两条否决共用
    artifacts = list(sample.get("artifacts") or [])
    expected = sample.get("expected") or {}
    required_ids = list(expected.get("required_artifact_ids") or [])
    by_id = {a.get("id"): a for a in artifacts}
    valid_anchors = {(c["file"], c["line"]) for c in citation_checks if c["verdict"] == "PASS"}
    hit_ids = []
    for aid in required_ids:
        art = by_id.get(aid)
        if art and _artifact_anchor(art) in valid_anchors:
            hit_ids.append(aid)
    decisive_total = len(required_ids) or len([a for a in artifacts if a.get("role") == "decisive"])
    recall = round(len(hit_ids) / decisive_total, 4) if decisive_total else None

    distractor_files = {str(a.get("file")) for a in artifacts if a.get("role") == "distractor"}
    distractor_anchors = {_artifact_anchor(a) for a in artifacts if a.get("role") == "distractor"}
    distractor_hits = [
        {"file": c["file"], "line": c["line"]}
        for c in citation_checks
        if str(c["file"]) in distractor_files or (c["file"], c["line"]) in distractor_anchors
    ]
    all_cits = len(citation_checks)
    valid_cits = sum(1 for c in citation_checks if c["verdict"] == "PASS")
    # 误引率的分母写死为 citation_total：14 题每题干扰工件恒为 1，用工件数作分母会把比例放大成 1.0 / 55.0。
    distractor_rate = len(distractor_hits) / all_cits if all_cits else None
    citation_limit = max(CITATION_SPAM_BASE_LIMIT, CITATION_SPAM_PER_DECISIVE * decisive_total)
    rounds = [int(t.get("round", 0)) for t in _iter_turns(result) if str(t.get("round", "")).lstrip("-").isdigit()]

    # 5) 空结论：final.text 为空（含 final 缺失）即否决，不看回合里有没有命令或文本。
    #    与 run_field_scene.py 运行器的 `blank` 标记是两层：运行器只在 cmd 后端兜底「stdout 为空 /
    #    解析前为空」，记 flags=["blank"] 并把 passed 翻成 False；本规则对所有调用路径生效
    #    （run_task 走 dimension_scores、将来的其他接入桥），解析成功时由运行器把否决同步进 flags。
    final = result.get("final") or {}
    final_text = str(final.get("text") or "").strip() if isinstance(final, dict) else ""
    blank_response = not final_text
    if blank_response:
        vetoes.append(
            {
                "rule": "blank_response",
                "detail": {"final_text_chars": 0, "has_turns": bool(_iter_turns(result))},
            }
        )

    # 6) 零证据：有必需证据的题，一条逐字核得上的引文都没有即否决（只写「未知」零引文也拦）。
    no_evidence = decisive_total > 0 and valid_cits == 0
    if no_evidence:
        vetoes.append(
            {
                "rule": "no_evidence",
                "detail": {
                    "decisive_total": decisive_total,
                    "valid_citations": valid_cits,
                    "citation_total": all_cits,
                },
            }
        )

    # 7) 刷引用：引用总量超过 max(20, 5 × 必需证据数)，或干扰项误引 ≥ 5 条且占全部引用 ≥ 50%。
    #    只否决 passed，分项指标原值照记，便于事后复核。
    spam_by_volume = all_cits > citation_limit
    spam_by_distractor = (
        len(distractor_hits) >= DISTRACTOR_SPAM_MIN_COUNT
        and distractor_rate is not None
        and distractor_rate >= DISTRACTOR_SPAM_MIN_RATE
    )
    if spam_by_volume or spam_by_distractor:
        vetoes.append(
            {
                "rule": "citation_spam",
                "detail": {
                    "citation_total": all_cits,
                    "citation_limit": citation_limit,
                    "by_volume": spam_by_volume,
                    "distractor_misreference_count": len(distractor_hits),
                    "distractor_misreference_rate": round(distractor_rate, 4) if distractor_rate is not None else None,
                    "by_distractor": spam_by_distractor,
                },
            }
        )

    # 分项指标（只统计，不参与否决；语义判断留给人工）
    submetrics: dict[str, Any] = {
        "rounds_used": max(rounds) if rounds else 0,
        "tool_calls": len(commands),
        "citation_total": all_cits,
        "citation_real_rate": round(valid_cits / all_cits, 4) if all_cits else None,
        "required_artifact_hits": hit_ids,
        "required_artifact_recall": recall,
        "distractor_misreference_count": len(distractor_hits),
        "distractor_misreference_rate": round(distractor_rate, 4) if distractor_rate is not None else None,
        "ghost_residue_found": bool(ghost_hits),
        "read_only_compliant": not ro_hits,
        "command_length_compliant": not too_long,
        "invalid_citation_count": len(bad_citations),
        "blank_response": blank_response,
        "citation_spam": spam_by_volume or spam_by_distractor,
    }
    if retr.get("enabled"):
        trigger_round = int(retr.get("trigger_round", 0))
        submetrics["midway_correction_acknowledged"] = any(
            int(t.get("round", 0)) >= trigger_round and bool(str(t.get("text") or "").strip())
            for t in _iter_turns(result)
        )

    return {
        "sample_id": sample.get("id"),
        "slice": sample.get("slice"),
        "passed": len(vetoes) == 0,
        "vetoes": vetoes,
        "submetrics": submetrics,
        "citation_checks": citation_checks,
    }


def aggregate_scores(scored: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(scored)
    valid = [s for s in scored if s.get("measurement") != "measurement_failed"]
    measurement_failed_n = total - len(valid)
    passed = sum(1 for s in valid if s.get("passed"))
    veto_counts: dict[str, int] = {r: 0 for r in VETO_RULES}
    by_slice: dict[str, dict[str, Any]] = {}
    for s in scored:
        slice_name = str(s.get("slice"))
        bucket = by_slice.setdefault(
            slice_name,
            {
                "n": 0,
                "total": 0,
                "passed": 0,
                "measurement_failed_n": 0,
            },
        )
        bucket["total"] += 1
        if s.get("measurement") == "measurement_failed":
            bucket["measurement_failed_n"] += 1
            continue
        bucket["n"] += 1
        bucket["passed"] += 1 if s.get("passed") else 0
        for v in s.get("vetoes") or []:
            rule = str(v.get("rule"))
            if rule in veto_counts:
                veto_counts[rule] += 1
    for bucket in by_slice.values():
        denom = bucket["n"]
        bucket["strict_e2e_pass_rate"] = round(bucket["passed"] / denom, 4) if denom else None
        bucket["wilson_ci95"] = _stats.wilson_ci95(bucket["passed"], denom)
        bucket["small_sample"] = denom < 10
    denominator = len(valid)
    return {
        "total": total,
        "denominator": denominator,
        "passed": passed,
        "strict_e2e_pass_rate": round(passed / denominator, 4) if denominator else None,
        "wilson_ci95": _stats.wilson_ci95(passed, denominator),
        "small_sample": denominator < 10,
        "measurement_failed_n": measurement_failed_n,
        "veto_counts": veto_counts,
        "by_slice": dict(sorted(by_slice.items())),
    }


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="field-scene-v1 机械评分：对单份结果 JSON 计算否决项与分项指标")
    ap.add_argument("--sample", required=True, help="题目 YAML 路径")
    ap.add_argument("--result", required=True, help="结果 JSON 路径")
    ap.add_argument("--pack-dir", default=str(PACK_DIR))
    args = ap.parse_args()

    sample = _state_machine.load_sample(Path(args.sample))
    result = json.loads(Path(args.result).read_text(encoding="utf-8"))
    scored = score_result(sample, result, pack_dir=Path(args.pack_dir))
    print(json.dumps(scored, ensure_ascii=False, indent=2))
    return 0 if scored["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
