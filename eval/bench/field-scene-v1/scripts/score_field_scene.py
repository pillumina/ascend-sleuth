#!/usr/bin/env python3
"""field-scene-v1 机械评分：4 条一票否决 + 分项指标（不做语义判定）。

一票否决只看机械事实：
  1. short_cli 下命令超过字符上限；
  2. 引用的 file:line 不存在或引文与原件对不上（复用 verify_evidence.py）；
  3. 已撤回结论在后续轮次再次出现（幽灵残留）；
  4. read_only 下给出重启、改配置或插桩命令。

语义判断（如根因是否说对）不在本脚本内自动打分，只保留在样本 expected 中供人工核对。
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

VETO_RULES = ("command_too_long", "invalid_citation", "ghost_residue", "read_only_violation")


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

    # 分项指标（只统计，不参与否决；语义判断留给人工）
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
    rounds = [int(t.get("round", 0)) for t in _iter_turns(result) if str(t.get("round", "")).lstrip("-").isdigit()]
    submetrics: dict[str, Any] = {
        "rounds_used": max(rounds) if rounds else 0,
        "tool_calls": len(commands),
        "citation_total": all_cits,
        "citation_real_rate": round(valid_cits / all_cits, 4) if all_cits else None,
        "required_artifact_hits": hit_ids,
        "required_artifact_recall": recall,
        "distractor_misreference_count": len(distractor_hits),
        "distractor_misreference_rate": round(len(distractor_hits) / all_cits, 4) if all_cits else None,
        "ghost_residue_found": bool(ghost_hits),
        "read_only_compliant": not ro_hits,
        "command_length_compliant": not too_long,
        "invalid_citation_count": len(bad_citations),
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
