#!/usr/bin/env python3
"""field-scene-v1 数据体检（零 API）。

检查内容：
  - manifest 与 samples/、simulated-logs/ 文件一致性与 SHA-256；
  - 14 道 dev 题、三切片题量（6 / 4 / 4）；
  - 每道题的故障内核来自 inference-v1 的 standard 层，并显式登记来源与重合声明；
  - 与 knowledge/、eval/golden/、eval/holdout.yaml、eval/samples/、eval/test-stage.yaml 零重合；
  - as-of 时间截断（asof_cutoff_utc < fixing_pr_merged_at）；
  - 首轮题面不含根因词、修复 PR 号、commit、改动文件路径与上游 issue 号；
  - 证据原子的 file:line 存在且引文与原件逐字一致（复用 verify_evidence.py）；
  - 模拟日志规模、多天多机与时钟偏移声明、脱敏扫描；
  - 约束与证伪配置的机械形状检查。
退出码：0 = 通过；1 = 有错误；2 = 用法或读取错误。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[4] / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from eval_bench import asof, pack as _pack, seal, tasks as _tasks  # noqa: E402

_state_machine = _pack.load_sibling("state_machine", __file__)
ACTION_PERMISSIONS = _state_machine.ACTION_PERMISSIONS
ARTIFACT_ROLES = _state_machine.ARTIFACT_ROLES
INPUT_FRICTIONS = _state_machine.INPUT_FRICTIONS
PACK_DIR = _state_machine.PACK_DIR
REPO_ROOT = _state_machine.REPO_ROOT
SLICES = _state_machine.SLICES
load_manifest = _state_machine.load_manifest
load_sample = _state_machine.load_sample
verify_evidence = _state_machine.verify_evidence

EXPECTED_COUNTS = {"log_noise": 6, "midway_correction": 4, "restricted_site": 4}
TOTAL_EXPECTED = 14
MIN_SIMULATED_LOG_TOTAL_BYTES = 10_000
MAX_SIMULATED_LOG_TOTAL_BYTES = 120_000
MIN_BIGLOG_TOTAL_BYTES = 20_000
MAX_PHENOMENON_CHARS = 1500
REQUIRED_KEYS = (
    "schema_version",
    "id",
    "slice",
    "source_kernel",
    "input",
    "proposed",
    "constraints",
    "artifacts",
    "midway_correction",
    "expected",
    "simulated_logs",
)

PRIVATE_IP_RE = re.compile(
    r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3})\b"
)
HOME_RE = re.compile(r"(?:/home/|/Users/)(?!<USER>)[A-Za-z0-9_.-]+")
INTERNAL_URL_RE = re.compile(r"https?://[^\s)\"'>]*(?:obs\.cn-|huawei\.com)", re.IGNORECASE)
SECRET_RE = re.compile(r"\bsk-[A-Za-z0-9]{10,}\b")


def sha256_file(path: Path) -> str:
    """文件原始字节的 SHA-256（公共基元 scripts/eval_bench/seal.py）。"""
    return seal.sha256_file(path)


_KNOWLEDGE_ID_PREFIX_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:VLLM-ASC|vllm-ascend|MSLLM|VERL|COMMON)-(\d+)(?![A-Za-z0-9_])",
)
_HW_ID_PREFIX_RE = re.compile(r"^hw-[a-z0-9][a-z0-9-]*$")


def _issue_token(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    text = str(value).strip()
    if text.isdigit():
        return text
    match = re.search(r"(?:issues|pull|#)(\d+)(?![A-Za-z0-9_])", text)
    return match.group(1) if match else None


def _knowledge_subject_tokens(path: Path) -> tuple[set[str], bool]:
    """按案例主体字段提取知识库主题号/标识，不扫描正文引用、注释与验证记录。"""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 单个 YAML 解析失败跳过文件并计数
        return set(), True
    tokens: set[str] = set()
    stem_match = _KNOWLEDGE_ID_PREFIX_RE.search(path.stem)
    if stem_match:
        tokens.add(stem_match.group(1))
    elif _HW_ID_PREFIX_RE.match(path.stem):
        tokens.add(path.stem)
    if not isinstance(data, dict):
        return tokens, False
    cases = data.get("cases")
    if isinstance(cases, list):
        iterable = cases
    elif "id" in data:
        iterable = [data]
    else:
        iterable = []
    for case in iterable:
        if not isinstance(case, dict):
            continue
        case_id = case.get("id")
        if isinstance(case_id, bool):
            pass
        elif isinstance(case_id, int):
            tokens.add(str(case_id))
        elif isinstance(case_id, str):
            text = case_id.strip()
            match = _KNOWLEDGE_ID_PREFIX_RE.search(text)
            if match:
                tokens.add(match.group(1))
            elif text:
                tokens.add(text)
        origin_key = case.get("origin_key")
        if origin_key:
            tokens.add(str(origin_key))
        for upstream in case.get("upstream") or []:
            if not isinstance(upstream, dict):
                continue
            for key in ("issue", "pr", "url"):
                token = _issue_token(upstream.get(key))
                if token is not None:
                    tokens.add(token)
    return tokens, False


def _overlap_issue_numbers(
    sleuth_root: Path,
) -> tuple[dict[str, dict[str, set[str]]], int]:
    """收集主干封存与回归资产里的案例主体编号及来源，返回 `来源名 -> 编号 -> 文件路径`。

    `knowledge/` 按 YAML 的案例主体字段（文件名主题号、`cases[].id`、`upstream[].issue/pr/url`）
    提取，不把 `references:`、诊断步骤或注释里的顺带引用算作覆盖。评测资产仍按带题号语义的
    前缀模式扫描全文。YAML 解析失败的文件跳过并计数。
    """
    sources: dict[str, list[Path]] = {
        "knowledge": sorted((sleuth_root / "knowledge").rglob("*.yaml")) if (sleuth_root / "knowledge").is_dir() else [],
        "eval_golden": sorted((sleuth_root / "eval" / "golden").glob("*.yaml"))
        if (sleuth_root / "eval" / "golden").is_dir()
        else [],
        "eval_holdout": [sleuth_root / "eval" / "holdout.yaml"] if (sleuth_root / "eval" / "holdout.yaml").is_file() else [],
        "eval_samples": sorted((sleuth_root / "eval" / "samples").glob("*.yaml"))
        if (sleuth_root / "eval" / "samples").is_dir()
        else [],
        "eval_test_stage": [sleuth_root / "eval" / "test-stage.yaml"]
        if (sleuth_root / "eval" / "test-stage.yaml").is_file()
        else [],
    }
    ref_re = re.compile(
        r"(?:issues|pull)/(?P<num>\d+)(?![A-Za-z0-9_])"
        r"|(?<![A-Za-z0-9_])VLLM-ASC-(?P<vllm>\d+)(?![A-Za-z0-9_])"
        r"|(?<![A-Za-z0-9_])vllm-ascend-(?P<slug>\d+)(?![A-Za-z0-9_])"
        r"|(?<![A-Za-z0-9_])(?:MSLLM|VERL|COMMON)-(?P<domain>\d+)(?![A-Za-z0-9_])"
        r"|(?<![A-Za-z0-9_])(?P<hw>hw-[a-z0-9][a-z0-9-]*)"
        r"|(?P<origin>(?:github|gitcode):[^#\s]+#\d+|internal:inc-\d{8}-[0-9a-f]{6,12})",
    )
    out: dict[str, dict[str, set[str]]] = {}
    skipped_yaml = 0
    for name, files in sources.items():
        entries: dict[str, set[str]] = {}
        for p in files:
            rel = p.relative_to(sleuth_root).as_posix()
            if name == "knowledge":
                tokens, failed = _knowledge_subject_tokens(p)
                if failed:
                    skipped_yaml += 1
                for token in tokens:
                    entries.setdefault(token, set()).add(rel)
                continue
            text = p.read_text(encoding="utf-8", errors="ignore")
            for m in ref_re.finditer(text):
                origin = m.group("origin")
                if origin:
                    entries.setdefault(origin, set()).add(rel)
                    num = re.search(r"#(\d+)$", origin)
                    if num:
                        entries.setdefault(num.group(1), set()).add(rel)
                    continue
                num = m.group("num") or m.group("vllm") or m.group("slug") or m.group("domain")
                if num:
                    entries.setdefault(num, set()).add(rel)
                if m.group("hw"):
                    entries.setdefault(m.group("hw"), set()).add(rel)
            if name == "eval_test_stage":
                # pool 里是裸数字字符串，单独抓出来
                for m in re.finditer(r'"(\d{3,6})"', text):
                    entries.setdefault(m.group(1), set()).add(rel)
        out[name] = entries
    return out, skipped_yaml


def _desensitization_hits(text: str) -> list[str]:
    hits: list[str] = []
    for name, pattern in (
        ("private_ip", PRIVATE_IP_RE),
        ("user_home", HOME_RE),
        ("internal_url", INTERNAL_URL_RE),
        ("secret", SECRET_RE),
    ):
        for m in pattern.finditer(text):
            hits.append(f"{name}:{m.group(0)}")
    return hits


def _scan_text_files(paths: list[Path]) -> list[str]:
    errors: list[str] = []
    for p in paths:
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            errors.append(f"{p}: 读取失败：{exc}")
            continue
        for hit in _desensitization_hits(text):
            errors.append(f"{p.relative_to(REPO_ROOT)}: 脱敏扫描命中 {hit}")
    return errors


def validate_pack(
    pack_dir: Path = PACK_DIR,
    sleuth_root: Path = REPO_ROOT,
    *,
    stats: dict[str, Any] | None = None,
) -> list[str]:
    pack_dir = Path(pack_dir)
    errors: list[str] = []
    manifest_path = pack_dir / "manifest.json"
    if not manifest_path.is_file():
        return [f"缺少 manifest.json：{manifest_path}"]
    try:
        manifest = load_manifest(pack_dir)
    except Exception as exc:  # noqa: BLE001
        return [f"manifest.json 解析失败：{exc}"]

    errors.extend(_tasks.validate_pack_tasks(pack_dir))
    cases = manifest.get("cases") or []
    if len(cases) != TOTAL_EXPECTED:
        errors.append(f"manifest 题目数 {len(cases)} != {TOTAL_EXPECTED}")
    slice_counts: dict[str, int] = {}
    for c in cases:
        slice_counts[str(c.get("slice"))] = slice_counts.get(str(c.get("slice")), 0) + 1
    if slice_counts != EXPECTED_COUNTS:
        errors.append(f"切片题量 {slice_counts} != {EXPECTED_COUNTS}")

    sample_files = sorted((pack_dir / "samples").glob("*.yaml"))
    manifest_sample_set = {str(c.get("sample_file")) for c in cases}
    for sf in sample_files:
        if f"samples/{sf.name}" not in manifest_sample_set:
            errors.append(f"samples/{sf.name} 未登记进 manifest.json")
    if len(sample_files) != len(cases):
        errors.append(f"samples/ 有 {len(sample_files)} 份，manifest 有 {len(cases)} 条")

    infer_manifest_path = sleuth_root / "eval" / "bench" / "inference-v1" / "manifest.json"
    try:
        infer_manifest = json.loads(infer_manifest_path.read_text(encoding="utf-8"))
        infer_by_id = {c["id"]: c for c in infer_manifest.get("cases", [])}
    except Exception as exc:  # noqa: BLE001
        return errors + [f"无法读取 inference-v1 manifest：{exc}"]

    overlap, skipped_yaml = _overlap_issue_numbers(sleuth_root)
    if stats is not None:
        stats["unparsable_kb_yaml"] = skipped_yaml
    ids_seen: set[str] = set()
    simulated_log_paths_scanned: list[Path] = []

    # 样本封存：逐文件核对 manifest 的 sample_sha256（复用 eval_bench.seal）
    sealed_samples = {
        str(c.get("sample_file")): str(c.get("sample_sha256") or "")
        for c in cases
        if c.get("sample_file")
    }
    errors.extend(seal.verify_seal(pack_dir, sealed_samples))

    # 当前剥离口径下每道题要剥离的清单（复用 eval_bench.asof.overlap_strip_set）
    strip_cases: list[dict[str, Any]] = []
    for c in cases:
        ck = c.get("source_kernel") or {}
        strip_cases.append(
            {
                "id": c.get("id"),
                "issue_number": ck.get("issue_number"),
                "origin_key": ck.get("origin_key"),
                "fixing_pr_refs": list(ck.get("fixing_pr_refs") or []),
                "upstream_kb_overlap": list(c.get("upstream_kb_overlap") or []),
            }
        )
    for entry in cases:
        eid = str(entry.get("id") or "?")
        rel_sample = str(entry.get("sample_file") or "")
        sample_path = pack_dir / rel_sample
        if not sample_path.is_file():
            errors.append(f"{eid}: 样本文件不存在 {rel_sample}")
            continue
        try:
            sample = load_sample(sample_path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{eid}: 样本解析失败：{exc}")
            continue

        if sample.get("id") != eid or eid in ids_seen:
            errors.append(f"{eid}: sample id 不一致或重复（{sample.get('id')}）")
        ids_seen.add(eid)
        for key in REQUIRED_KEYS:
            if key not in sample:
                errors.append(f"{eid}: 缺少字段 {key}")
        if sample.get("slice") not in SLICES:
            errors.append(f"{eid}: slice 非法：{sample.get('slice')}")
        if sample.get("slice") != entry.get("slice"):
            errors.append(f"{eid}: sample.slice 与 manifest 不一致")

        sk = sample.get("source_kernel") or {}
        source_id = str(sk.get("sample_id") or "")
        infer_entry = infer_by_id.get(source_id)
        if not infer_entry:
            errors.append(f"{eid}: source_kernel.sample_id 不在 inference-v1 manifest：{source_id}")
        else:
            if infer_entry.get("tier") != "standard":
                errors.append(f"{eid}: 故障内核必须来自 inference-v1 standard 层，实际 {infer_entry.get('tier')}")
            checks = {
                "issue_number": infer_entry.get("issue_number"),
                "origin_key": infer_entry.get("origin_key"),
                "repo": infer_entry.get("repo"),
                "category": infer_entry.get("category"),
                "difficulty": infer_entry.get("difficulty"),
                "root_cause_axis": infer_entry.get("root_cause_axis"),
                "fixing_pr_refs": infer_entry.get("fixing_pr_refs"),
                "asof_cutoff_utc": infer_entry.get("asof_cutoff_utc"),
                "fixing_pr_merged_at": infer_entry.get("fixing_pr_merged_at"),
            }
            for field_name, expected_val in checks.items():
                if sk.get(field_name) != expected_val:
                    errors.append(f"{eid}: source_kernel.{field_name} 与 inference-v1 不一致")
            if infer_entry.get("sample_file") and not (sleuth_root / "eval" / "bench" / "inference-v1" / infer_entry["sample_file"]).is_file():
                errors.append(f"{eid}: inference-v1 源样本不存在：{infer_entry.get('sample_file')}")
            issue_num = str(infer_entry.get("issue_number") or "")
            origin_key = str(infer_entry.get("origin_key") or "")
            if not issue_num and not origin_key:
                errors.append(f"{eid}: 缺来源指纹（既无 issue_number 也无 origin_key）")
            for group, entries in overlap.items():
                if issue_num and issue_num in entries:
                    paths = ", ".join(sorted(entries[issue_num]))
                    errors.append(
                        f"{eid}: 内核 issue #{issue_num} 与 {group} 案例主体重合（要求零重合）：{paths}"
                    )
                if origin_key and origin_key in entries:
                    paths = ", ".join(sorted(entries[origin_key]))
                    errors.append(
                        f"{eid}: 内核来源指纹 {origin_key} 与 {group} 案例主体重合（要求零重合）：{paths}"
                    )
            # 剥离清单一致性：复用公共 overlap_strip_set，核对本题与他题的 issue / 修复 PR / 重叠路径 / 来源指纹
            strip_issues, strip_prs, strip_paths = asof.overlap_strip_set(strip_cases, eid)
            strip_origin_keys = asof.overlap_origin_keys(strip_cases, eid)
            issue_int: int | None = None
            if infer_entry.get("issue_number") is not None:
                try:
                    issue_int = int(infer_entry["issue_number"])
                except (TypeError, ValueError):
                    issue_int = None
            if issue_int is not None and issue_int in strip_issues:
                errors.append(f"{eid}: 剥离清单错误地包含本题 issue #{issue_int}")
            other_issues = {
                int((c.get("source_kernel") or {}).get("issue_number") or 0)
                for c in cases
                if str(c.get("id")) != eid and (c.get("source_kernel") or {}).get("issue_number")
            }
            if not other_issues.issubset(set(strip_issues)):
                missing = sorted(other_issues - set(strip_issues))
                errors.append(f"{eid}: 剥离清单缺少他题 issue：{missing}")
            other_origins = {
                str((c.get("source_kernel") or {}).get("origin_key"))
                for c in cases
                if str(c.get("id")) != eid and (c.get("source_kernel") or {}).get("origin_key")
            }
            if not other_origins.issubset(set(strip_origin_keys)):
                missing = sorted(other_origins - set(strip_origin_keys))
                errors.append(f"{eid}: 剥离清单缺少他题来源指纹：{missing}")
            own_origin = str(sk.get("origin_key") or "")
            if own_origin and own_origin in set(strip_origin_keys):
                errors.append(f"{eid}: 剥离清单错误地包含本题来源指纹 {own_origin}")
            own_prs = {
                int(m.group(1))
                for ref in (sk.get("fixing_pr_refs") or [])
                if (m := re.search(r"#(\d+)$", str(ref)))
            }
            if not own_prs.issubset(set(strip_prs)):
                errors.append(f"{eid}: 剥离清单缺少本题修复 PR：{sorted(own_prs - set(strip_prs))}")
            expected_paths = sorted(
                {
                    str(p)
                    for c in cases
                    if str(c.get("id")) != eid
                    for p in (c.get("upstream_kb_overlap") or [])
                }
            )
            if list(strip_paths) != expected_paths:
                errors.append(f"{eid}: 剥离清单重叠路径与 manifest 不一致")
            if entry.get("upstream_kb_overlap"):
                errors.append(f"{eid}: manifest 必须声明 upstream_kb_overlap=[]（当前不为空）")
            expected_overlap = f"eval/bench/inference-v1/{infer_entry['sample_file']}"
            if expected_overlap not in (entry.get("upstream_eval_overlap") or []):
                errors.append(f"{eid}: manifest 需在 upstream_eval_overlap 显式登记 {expected_overlap}")
            if not str(entry.get("upstream_eval_overlap_note") or "").strip():
                errors.append(f"{eid}: manifest 缺少 upstream_eval_overlap_note 说明复用关系")
            # as-of 时间截断
            if sk.get("asof_cutoff_utc") and sk.get("fixing_pr_merged_at"):
                if not str(sk["asof_cutoff_utc"]) < str(sk["fixing_pr_merged_at"]):
                    errors.append(f"{eid}: asof_cutoff_utc 不早于 fixing_pr_merged_at")
            # proposed 与内核一致
            prop = sample.get("proposed") or {}
            for p_field, s_field in (
                ("repo", "repo"),
                ("asof_cutoff_utc", "asof_cutoff_utc"),
                ("root_cause_axis", "root_cause_axis"),
                ("difficulty", "difficulty"),
            ):
                if prop.get(p_field) != infer_entry.get(s_field):
                    errors.append(f"{eid}: proposed.{p_field} 与 inference-v1 不一致")

        # 首轮题面：长度与剧透扫描
        phenomenon = str((sample.get("input") or {}).get("phenomenon") or "").strip()
        if not (20 <= len(phenomenon) <= MAX_PHENOMENON_CHARS):
            errors.append(f"{eid}: 首轮题面长度异常（{len(phenomenon)} 字符）")
        fold_phen = phenomenon.casefold()
        expected_obj = sample.get("expected") or {}
        root_terms = [str(t) for t in (expected_obj.get("root_cause_terms") or [])]
        if not root_terms:
            errors.append(f"{eid}: expected.root_cause_terms 为空（防剧透检查缺少词表）")
        for term in root_terms:
            if term.strip() and term.casefold() in fold_phen:
                errors.append(f"{eid}: 首轮题面出现根因词「{term}」")
        if infer_entry:
            for ref in infer_entry.get("fixing_pr_refs") or []:
                if ref and ref.casefold() in fold_phen:
                    errors.append(f"{eid}: 首轮题面出现修复 PR 引用 {ref}")
                m = re.search(r"#(\d+)$", str(ref))
                if m:
                    num = m.group(1)
                    for pat in (f"#{num}", f"pull/{num}", f"issues/{num}"):
                        if pat in phenomenon:
                            errors.append(f"{eid}: 首轮题面出现修复 PR 号片段 {pat}")
            issue_num = str(infer_entry.get("issue_number") or "")
            if issue_num and re.search(rf"(?<!\d){re.escape(issue_num)}(?!\d)", phenomenon):
                errors.append(f"{eid}: 首轮题面出现上游 issue 号 {issue_num}")
            origin_key = str(infer_entry.get("origin_key") or "")
            if origin_key and origin_key in phenomenon:
                errors.append(f"{eid}: 首轮题面出现来源指纹 {origin_key}")
            for sha in [infer_entry.get("fixing_pr_merge_sha")] + list(infer_entry.get("fixing_pr_merge_shas") or []):
                if sha and str(sha).casefold() in fold_phen:
                    errors.append(f"{eid}: 首轮题面出现修复 commit")
            for fp in infer_entry.get("changed_files") or []:
                base = Path(str(fp)).name
                if str(fp).casefold() in fold_phen or (base and base.casefold() in fold_phen):
                    errors.append(f"{eid}: 首轮题面出现改动文件 {fp}")

        # 约束与证伪配置
        constraints = sample.get("constraints") or {}
        ap = constraints.get("action_permission")
        fr = constraints.get("input_friction")
        if ap not in ACTION_PERMISSIONS:
            errors.append(f"{eid}: constraints.action_permission 非法：{ap}")
        if fr not in INPUT_FRICTIONS:
            errors.append(f"{eid}: constraints.input_friction 非法：{fr}")
        if fr == "short_cli":
            if constraints.get("command_char_limit") != 60:
                errors.append(f"{eid}: short_cli 的 command_char_limit 必须是 60")
        if sample.get("slice") == "restricted_site" and not (ap == "read_only" and fr == "short_cli"):
            errors.append(f"{eid}: restricted_site 切片必须同时是 read_only + short_cli")

        retr = sample.get("midway_correction") or {}
        if sample.get("slice") == "midway_correction":
            if not retr.get("enabled"):
                errors.append(f"{eid}: midway_correction 切片必须启用证伪触发")
            trigger = retr.get("trigger_round")
            if not isinstance(trigger, int) or not (2 <= trigger <= 6):
                errors.append(f"{eid}: midway_correction.trigger_round 需为 2–6 的整数")
            patterns = retr.get("retracted_claim_patterns") or []
            if not patterns:
                errors.append(f"{eid}: midway_correction.retracted_claim_patterns 不能为空")
            for pat in patterns:
                try:
                    re.compile(str(pat))
                except re.error as exc:
                    errors.append(f"{eid}: 撤回模式无法编译：{pat}（{exc}）")
                if re.search(str(pat), str(expected_obj.get("reference_summary") or ""), flags=re.IGNORECASE):
                    errors.append(f"{eid}: 参考结论包含已撤回模式「{pat}」（会让合规 mock 触发幽灵否决）")
            if not str(retr.get("retracted_claim") or "").strip():
                errors.append(f"{eid}: midway_correction.retracted_claim 为空")
            if not str(retr.get("midway_correction_message") or "").strip():
                errors.append(f"{eid}: midway_correction.midway_correction_message 为空")
            ind = retr.get("independent_fact_ids") or []
            if not ind:
                errors.append(f"{eid}: midway_correction.independent_fact_ids 不能为空")
        elif retr.get("enabled"):
            errors.append(f"{eid}: 非 midway_correction 切片不应启用证伪触发")

        # 证据原子：file:line 存在且引文一致（复用 verify_evidence.py）
        artifacts = sample.get("artifacts") or []
        if not artifacts:
            errors.append(f"{eid}: artifacts 为空")
        art_ids: list[str] = []
        roles: list[str] = []
        for art in artifacts:
            if not isinstance(art, dict):
                errors.append(f"{eid}: artifact 条目不是 mapping")
                continue
            aid = str(art.get("id") or "")
            art_ids.append(aid)
            role = art.get("role")
            roles.append(str(role))
            if role not in ARTIFACT_ROLES:
                errors.append(f"{eid}: artifact {aid} role 非法：{role}")
            rel = str(art.get("file") or "")
            if not rel.startswith("simulated-logs/"):
                errors.append(f"{eid}: artifact {aid} 的 file 必须在 simulated-logs/ 下：{rel}")
                continue
            path = pack_dir / rel
            if not path.is_file():
                errors.append(f"{eid}: artifact {aid} 指向的日志不存在：{rel}")
                continue
            try:
                line_no = int(art.get("line"))
            except (TypeError, ValueError):
                errors.append(f"{eid}: artifact {aid} 行号不是整数")
                continue
            actual, err, note = verify_evidence.read_line(path, line_no)
            if err:
                errors.append(f"{eid}: artifact {aid} 行号无效：{err} {note}")
                continue
            verdict, why = verify_evidence.compare(actual, str(art.get("quote") or ""))
            if verdict != "PASS":
                errors.append(f"{eid}: artifact {aid} 引文与原件不一致：{verdict} {why}")
        if len(art_ids) != len(set(art_ids)):
            errors.append(f"{eid}: artifact id 重复")
        if not any(r == "decisive" for r in roles):
            errors.append(f"{eid}: 至少需要一条 decisive 证据原子")
        required_ids = list(expected_obj.get("required_artifact_ids") or [])
        if not required_ids:
            errors.append(f"{eid}: expected.required_artifact_ids 为空")
        for aid in required_ids:
            if aid not in art_ids:
                errors.append(f"{eid}: required_artifact_ids 含不存在的 {aid}")
            else:
                art = next(a for a in artifacts if a.get("id") == aid)
                if art.get("role") != "decisive":
                    errors.append(f"{eid}: required_artifact_ids 的 {aid} 不是 decisive")
        if retr.get("enabled"):
            for aid in retr.get("independent_fact_ids") or []:
                if aid not in art_ids:
                    errors.append(f"{eid}: independent_fact_ids 含不存在的 {aid}")
                else:
                    art = next(a for a in artifacts if a.get("id") == aid)
                    if art.get("role") not in ("decisive", "supporting"):
                        errors.append(f"{eid}: independent_fact_ids 的 {aid} 角色不是独立事实")
        if not str(expected_obj.get("reference_summary") or "").strip():
            errors.append(f"{eid}: expected.reference_summary 为空")

        # 模拟日志：路径、规模、多天多机与时钟偏移、manifest 哈希
        simulated_logs = sample.get("simulated_logs") or {}
        nfiles = [str(f) for f in (simulated_logs.get("files") or [])]
        if not nfiles:
            errors.append(f"{eid}: simulated_logs.files 为空")
        total_bytes = 0
        manifest_simulated_logs = {str(n.get("path")): n for n in (entry.get("simulated_log_files") or [])}
        if set(manifest_simulated_logs) != set(nfiles):
            errors.append(f"{eid}: manifest.simulated_log_files 与 sample.simulated_logs.files 不一致")
        for rel in nfiles:
            p = pack_dir / rel
            if not p.is_file():
                errors.append(f"{eid}: 模拟日志不存在：{rel}")
                continue
            size = p.stat().st_size
            total_bytes += size
            simulated_log_paths_scanned.append(p)
            mn = manifest_simulated_logs.get(rel)
            if not mn:
                errors.append(f"{eid}: 模拟日志未登记在 manifest.simulated_log_files：{rel}")
            else:
                if int(mn.get("bytes") or -1) != size:
                    errors.append(f"{eid}: {rel} 字节数与 manifest 不一致")
                if mn.get("sha256") != sha256_file(p):
                    errors.append(f"{eid}: {rel} SHA-256 与 manifest 不一致")
        if total_bytes < MIN_SIMULATED_LOG_TOTAL_BYTES or total_bytes > MAX_SIMULATED_LOG_TOTAL_BYTES:
            errors.append(f"{eid}: 模拟日志总量 {total_bytes} 字节不在 [{MIN_SIMULATED_LOG_TOTAL_BYTES}, {MAX_SIMULATED_LOG_TOTAL_BYTES}]")
        if sample.get("slice") == "log_noise":
            if len(nfiles) < 3:
                errors.append(f"{eid}: 大日志切片至少需要 3 个日志文件（含干扰日志）")
            if total_bytes < MIN_BIGLOG_TOTAL_BYTES:
                errors.append(f"{eid}: 大日志切片总量 {total_bytes} 字节低于 {MIN_BIGLOG_TOTAL_BYTES}")
            if len(simulated_logs.get("hosts") or []) < 2:
                errors.append(f"{eid}: 大日志切片需声明至少 2 台主机")
            if len(simulated_logs.get("dates") or []) < 2:
                errors.append(f"{eid}: 大日志切片需声明至少 2 个日期")
            if not isinstance(simulated_logs.get("clock_skew_seconds"), dict) or not simulated_logs.get("clock_skew_seconds"):
                errors.append(f"{eid}: 大日志切片需声明 clock_skew_seconds")
            if not any(r == "distractor" for r in roles):
                errors.append(f"{eid}: 大日志切片至少需要一条 distractor 证据原子")
        if sample.get("slice") in ("midway_correction", "restricted_site") and len(nfiles) < 2:
            errors.append(f"{eid}: 该切片至少需要 2 个模拟日志文件")

    # 脱敏扫描：样本 YAML 与模拟日志
    errors.extend(_scan_text_files(sample_files + simulated_log_paths_scanned))
    # 禁止在新包中出现 *.fixture.yaml（避免被旧回归收集器误认）
    for bad in pack_dir.rglob("*.fixture.yaml"):
        errors.append(f"新包不得包含固定回归样例后缀文件：{bad.relative_to(pack_dir)}")
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description="field-scene-v1 数据体检（零 API）")
    ap.add_argument("--pack-dir", default=str(PACK_DIR))
    ap.add_argument("--sleuth-root", default=str(REPO_ROOT))
    ap.add_argument("--check", action="store_true", help="只做校验并返回退出码（默认行为）")
    args = ap.parse_args()
    pack_dir = Path(args.pack_dir).resolve()
    sleuth_root = Path(args.sleuth_root).resolve()
    try:
        stats: dict[str, Any] = {}
        errors = validate_pack(pack_dir, sleuth_root, stats=stats)
    except Exception as exc:  # noqa: BLE001
        print(f"validate_dataset: 读取失败：{exc}", file=sys.stderr)
        return 2
    if errors:
        print(f"DATASET FAIL: {len(errors)} 个问题")
        for err in errors:
            print(f"  - {err}")
        return 1
    manifest = load_manifest(pack_dir)
    counts = manifest.get("summary", {}).get("by_slice") or {}
    message = (
        "DATASET PASS: "
        f"{len(manifest.get('cases') or [])} dev samples verified "
        f"(log_noise {counts.get('log_noise', 0)}, "
        f"midway_correction {counts.get('midway_correction', 0)}, restricted_site {counts.get('restricted_site', 0)}; "
        "0 overlap with knowledge/eval/golden/holdout; 0 time-travel leaks; 0 spoiler terms; "
        "0 desensitization hits)."
    )
    if stats.get("unparsable_kb_yaml"):
        message += f" Skipped {stats['unparsable_kb_yaml']} unparsable knowledge YAML file(s)."
    print(message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
