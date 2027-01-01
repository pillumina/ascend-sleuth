#!/usr/bin/env python3
# groom_candidates.py —— 从**快照**里取候选，生成给子 agent 的工作单
#
# 它只做"缩小阅读面"，不做语义判断：
#   - 输入 = 快照的 `knowledge/_index.yaml` 行（一行一条 case，不含全文）+ 本地草稿；
#   - 打分 = 报错字面量命中 / token 交集 / 标签与标题重叠（确定性、可复现）；
#   - 输出 = 每份草稿一张 work order：草稿本体 + 有界候选（默认 6，硬上限 8）的完整内容。
#
# 为什么不直接把全库给 agent：一次 groom 十几份草稿 × 160 条 case，全量正文是十几万 token，
# 而且大部分与草稿无关。候选检索是**注意力预算**，语义判断才是 agent 的活。
#
# 为什么检索也要看 root_cause/fix（索引行里没有）：索引行只有标题/症状/token，而改写过的
# 重复根因常常症状词不同、根因词相同。本脚本用索引行做**召回**（宽松），再把候选全文的
# root_cause/fix 给 agent 复核；不在这里做"像不像"的结论。
#
# 用法：
#   python3 scripts/groom_candidates.py --snapshot <meta.json> --all --agent-inputs
#   python3 scripts/groom_candidates.py --snapshot <meta.json> --all --agent-views
#   python3 scripts/groom_candidates.py --snapshot <meta.json> --draft <draft.case.yaml> --out work.json
#   python3 scripts/groom_candidates.py --view <单份工作单.json> [--details CASE-A CASE-B]
#
# 退出码：0 = 生成了工作单（可含 0 份草稿）；2 = 快照/索引不可用或参数不满足。

import argparse
import json
import math
import re
import sys
from pathlib import Path

import yaml

from _lexical import tokens_of
from groom_causality import (
    PROMOTING, REQUIRED_FIELDS, REVIEW_SCHEMA, case_refs, promotion_issue, review_sources, source_hashes,
    case_sources, evidence_questions, numbered_sources, preflight, source_texts,
)
from groom_common import (
    SCHEMA_WORK_ORDER, Draft, atomic_write_text, canonical_content_sha, case_fingerprint, draft_cases,
    draft_source_sha, draft_text_of, find_drafts, json_case, load_assessment, load_json, load_yaml, now_iso,
    sanitize_key, sha256_full, shared_inbox, short_sha, stable_sha, work_order_id,
)
import pr_status
from _cli import main_entry
from verify_case_draft import check_case_shape

DEFAULT_TOP = 6
HARD_TOP = 8
DEFAULT_MIN = 3
AGENT_LINE_LIMIT = 1800  # DSH Read 默认每行最多 2,000 个 UTF-16 代码单元。

# 仅限制自动交给模型的正文。长材料仍可走完整工作单，不能截掉结论和反例。
MAX_INPUT_CHARS = 24_000
DRAFT_METADATA = {"draft_key", "case_sha256", "source_hashes", "layout", "case_file", "case_id"}
LINE_REFS = "lines/v1"
DETAIL_REFS = "detail-ref/v3"
DETAIL_FORMATS = ("detail-ref/v1", "detail-ref/v2", DETAIL_REFS)
AGENT_INPUT = "groom-agent-input/v1"
INLINE_INPUT = "groom-inline/v1"
# 550bb783 及以前的单稿消息未在工作单记录提示词指纹。只接受当时的比较提示词。
LEGACY_PROMPT_SHA256 = "56bb4cd5c06efb8d4e9cf43dc6d0d16ad0f8126701af309e72a819ff37b7b3dd"

# 仅改变比较 agent 的阅读顺序。草稿、候选和指纹始终保留在原工作单中。
# 新增字段默认首轮可见，避免把未知的适用条件隐去。
DETAIL_FIELDS = {
    "diagnosis", "quickly_check", "references", "upstream", "evidence_commands",
    "actions", "validation_record", "sample_log", "rollback", "confirm_with",
    "file", "content_sha256", "retrieval",
}


# 只用于排除根因、机制均明显不同的候选。其余字段在同一份单里按需一次补齐。
BRIEF_FIELDS = {
    "id", "namespace", "title", "root_cause", "cause", "mechanism", "failure_mechanism",
    "trigger", "compat", "platforms", "environment", "scope", "fix", "fix_type", "severity",
}


# 首轮只能排除根因和机制均不同的候选。其余要取详情，再判断修复和范围。
FIRST_FIELDS = BRIEF_FIELDS - {"fix", "fix_type", "severity", "compat", "platforms", "environment"}


def candidate_parts(candidates, brief, *, first_fields=BRIEF_FIELDS):
    """首轮字段和补读字段互补，只有 id 重复，保留原有顺序。"""
    summaries, details = [], []
    for case in candidates:
        fields = case.keys() - first_fields if brief else DETAIL_FIELDS
        summaries.append({k: v for k, v in case.items() if k not in fields})
        details.append({k: v for k, v in case.items() if k == "id" or k in fields})
    return summaries, details


def agent_view(order, details=None, *, brief=False):
    """只读一份工作单。--view 与批量派发共用候选拆分规则。"""
    if isinstance(order, dict) and "orders" in order:
        orders = order["orders"]
        if not isinstance(orders, list) or len(orders) != 1:
            raise ValueError("请按 draft_key 提取单份完整工作单")
        order = orders[0]
    if not isinstance(order, dict) or order.get("schema") != SCHEMA_WORK_ORDER:
        raise ValueError("请重新生成单份完整工作单")
    candidates = order.get("candidates")
    if not isinstance(candidates, list) or order.get("work_order_id") != work_order_id(order):
        raise ValueError("工作单内容已变化，请重建工作单")
    summaries, extra = candidate_parts(candidates, brief)
    view = {"work_order_id": order["work_order_id"]}
    if brief:
        view["mode"] = "brief"
    if details is not None:
        want = set(details)
        if not want or not want.issubset({c["id"] for c in candidates}):
            raise ValueError("请指定本单中的候选 id")
        return {**view, "details": [c for c in extra if c["id"] in want]}
    if not brief:
        view["detail_fields"] = {c["id"]: sorted(c.keys() - {"id"}) for c in extra}
    return {**view, "draft": order["draft"], "snapshot": {"commit": order["snapshot"]["commit"]},
            "candidates": summaries}


def result_header(order):
    draft = order["draft"]
    return {
        "draft_key": draft["draft_key"], "work_order_id": order["work_order_id"],
        "snapshot_commit": order["snapshot"]["commit"], "draft_sha256": draft["case_sha256"],
        "candidate_ids": [c["id"] for c in order["candidates"]],
    }


class InvalidSource(ValueError):
    """这份草稿的来源记录不完整，不派发给比较者。"""


def inline_prompt():
    ref = Path(__file__).resolve().parents[1] / "skills/knowledge-groom/references/subagent-prompts.md"
    section = ref.read_text(encoding="utf-8").partition("## 比较 agent 提示词")[2].split("\n## ", 1)[0]
    prompt, end, _ = section.partition("```text\n")[2].partition("\n```")
    if not end or not prompt.strip():
        raise ValueError("找不到比较 agent 提示词")
    return prompt


def inline_message(packet, order, prompt):
    """供宿主直接发送的单稿首条消息。旧单按派发时的提示词与字段复核。"""
    if sha256_full(prompt) != order.get("inline_prompt_sha256", LEGACY_PROMPT_SHA256):
        raise ValueError("单稿输入 message.txt 的比较提示词已变化")
    # 提交、草稿和候选清单由记录脚本按单号还原，避免模型抄写多个指纹和长编号。
    data = {
        "work_order_id": packet["header"]["work_order_id"],
        "draft": packet["draft"], "sources": packet["sources"],
        "candidates": {str(i): c for i, c in enumerate(packet["candidates"], 1)},
    }
    if "inline_prompt_sha256" in order:
        data["case_refs"] = list(case_refs(packet["draft"]))
    if order.get("evidence_questions"):
        data["evidence_questions"] = order["evidence_questions"]
    body = (json.dumps(data, ensure_ascii=False, separators=(",", ":")) if order.get("evidence_format") == LINE_REFS
            else json.dumps(data, ensure_ascii=False, indent=0, separators=(",", ":")))
    return f"{prompt}\n\nBEGIN_INPUT\n{body}\nEND_INPUT\n"


def detail_ref(order, number):
    """详情引用同时绑定本单、候选序号和正文。首轮消息不包含此值。"""
    return stable_sha([order["work_order_id"], number, order["candidates"][number - 1]])[:12]


def candidate_inputs(order):
    """派发和记录共用同一份候选拆分、序列化与补读长度。"""
    if "detail_format" in order and order["detail_format"] not in DETAIL_FORMATS:
        raise ValueError("候选详情格式未知，请重建工作单")
    fields = FIRST_FIELDS if order.get("evidence_format") == LINE_REFS else BRIEF_FIELDS
    summaries, details = candidate_parts(order["candidates"], brief=True, first_fields=fields)
    files = {}
    for i, item in enumerate(details, 1):
        body = {"work_order_id": order["work_order_id"], "candidate": item}
        if order.get("detail_format") in DETAIL_FORMATS:
            body["detail_ref"] = detail_ref(order, i)
        if order.get("detail_format") in ("detail-ref/v2", DETAIL_REFS):
            numbers = ",".join(str(n) for n in range(1, len(details) + 1))
            if order["detail_format"] == DETAIL_REFS:
                body["reply"] = (f'"schema":"{INLINE_INPUT}"。按本轮清单，无清单答 [{numbers}]。'
                                 f'候选 {i} 填 detail_ref。')
            else:
                body["reply"] = (f'顶层 "schema":"{INLINE_INPUT}"、work_order_id、causal_review，'
                                 f'comparisons 全部候选 [{numbers}] 各一次')
        files[f"{i}.json"] = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    return summaries, files


def agent_files(order, texts, *, prompt=None):
    """从完整工作单和本单来源生成输入。记录时用同一逻辑重建，防止派发材料错位。"""
    if order.get("agent_input") not in (AGENT_INPUT, INLINE_INPUT):
        raise ValueError("未知的单稿输入格式，请重建工作单")
    draft = order["draft"]
    if source_hashes(texts) != draft["source_hashes"]:
        raise ValueError("本单来源已变化，请重建工作单")
    issues = []
    numbered = order.get("evidence_format") == LINE_REFS
    sources = (numbered_sources(case_sources(draft, texts, issues))
               if numbered else review_sources(texts, issues))
    if issues:
        raise InvalidSource("；".join(issues))
    summaries, files = candidate_inputs(order)
    packet = {
        "header": result_header(order),
        "draft": {k: v for k, v in draft.items() if k not in DRAFT_METADATA},
        "sources": sources, "candidates": summaries,
        "detail_chars": [len(body) for body in files.values()],
    }
    files["input.json"] = json.dumps(packet, ensure_ascii=False, separators=(",", ":"))
    if order["agent_input"] == INLINE_INPUT:
        files["message.txt"] = inline_message(packet, order, inline_prompt() if prompt is None else prompt)
        if numbered:
            # Read 有行长上限。保留可直接发送的 JSON，分行副本只供逐行读取。
            intro, _, body = files["message.txt"].partition("\n\nBEGIN_INPUT\n")
            view = order_text(json.loads(body.removesuffix("\nEND_INPUT\n")))
            files["read.txt"] = f"{intro}\n\nBEGIN_INPUT\n{view}END_INPUT\n"
    return files


def agent_directory(root, ident):
    # 文件名只用脚本计算的指纹和序号，不拼接来自草稿的路径。
    if root is None or not re.fullmatch(r"[0-9a-f]{64}", ident):
        raise ValueError("缺少单稿输入目录或工作单号无效")
    dest = root / ident
    if root.is_symlink() or dest.is_symlink():
        raise ValueError("单稿输入目录不能是符号链接")
    return dest


def write_agent_input(root, order, texts, *, prompt=None):
    dest = agent_directory(root, order["work_order_id"])
    files = agent_files(order, texts, prompt=prompt)
    for name, data in files.items():
        atomic_write_text(dest / name, data)
    return len(files.get("message.txt", files["input.json"]))


def verify_agent_input(root, order, texts, work_id=None):
    """work_id 已按当前工作单算出。按派发时的提示词和当前来源逐字节复核。"""
    dest = agent_directory(root, work_id or work_order_id(order))

    def read(name):
        path = dest / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"单稿输入 {name} 缺失或为符号链接")
        return path.read_bytes()

    message = read("message.txt") if order["agent_input"] == INLINE_INPUT else None
    prompt = message.partition(b"\n\nBEGIN_INPUT\n")[0].decode() if message is not None else None
    for name, data in agent_files(order, texts, prompt=prompt).items():
        observed = message if name == "message.txt" else read(name)
        if observed != data.encode():
            raise ValueError(f"单稿输入 {name} 已变化，请重建工作单并重新审核")


# 中文按二元字组、英文按词；只用于"标题/症状"的弱重叠，不用于判重。
_CJK = re.compile(r"[\u4e00-\u9fff]")
_WORD = re.compile(r"[a-z0-9][a-z0-9_.+-]{2,}")
_ACRONYM = re.compile(r"\b[A-Z][A-Z0-9]{2,7}\b")

# 高频通用字组：在标题/症状里几乎每篇都有，带不来区分度。IDF 已会降权，这里再明确剔除，
# 避免"训练/启动/失败"三个词把真正稀有的"链路/allreduce"压下去。
GENERIC_UNITS = {
    "训练", "启动", "失败", "问题", "导致", "异常", "报错", "出现", "进行", "无法",
    "没有", "一个", "以及", "可以", "需要", "使用", "通过", "由于", "同时", "仍然",
    "gradle", "error", "failed", "failure", "issue", "with", "from", "this", "that",
}


def text_units(text: str) -> set:
    out = set()
    for chunk in re.findall(r"[\u4e00-\u9fff]+", text or ""):
        out.update(chunk[i:i + 2] for i in range(max(0, len(chunk) - 1)))
    for word in _WORD.findall((text or "").lower()):
        out.add(word)
    return out


def acronyms_of(text: str) -> set:
    return {m.group(0) for m in _ACRONYM.finditer(text or "")}


def overlap(a: set, b: set) -> int:
    return len(a & b)


def row_units(row) -> set:
    text = str(row.get("title") or "") + " " + " ".join(str(s) for s in (row.get("symptoms") or []))
    units = text_units(text)
    units |= {a.lower() for a in acronyms_of(text)}
    return units


def unit_weights(rows) -> dict:
    """罕见的字组/词权重更高：`训练` 这类高频词不该把 `链路`/`allreduce` 压下去。

    IDF 口径是确定性的、只依赖当前快照索引，不引入模型分数。
    """
    df = {}
    for row in rows:
        for unit in row_units(row):
            df[unit] = df.get(unit, 0) + 1
    n = max(1, len(rows))
    return {u: (0.0 if (u in GENERIC_UNITS or c > 0.2 * n) else math.log((1 + n) / (1 + c)) + 1.0)
            for u, c in df.items()}


def weighted_overlap(units: set, weights: dict) -> float:
    return round(sum(weights.get(u, 1.0) for u in units), 3)


def load_rows(snapshot: Path):
    index = snapshot / "knowledge" / "_index.yaml"
    if not index.exists():
        print(f"快照里没有索引：{index}（先跑 groom_snapshot.py）", file=sys.stderr)
        raise SystemExit(2)
    doc = load_yaml(index) or {}
    rows = []
    for ns, cells in (doc.get("namespaces") or {}).items():
        for cat, entries in (cells or {}).items():
            for e in entries or []:
                if isinstance(e, dict) and e.get("id"):
                    rows.append({"ns": ns, "category": cat, **e})
    return rows


def rank(row, draft_units, draft_tokens, draft_tags, draft_sig_text, draft_acronyms, weights):
    title_units = text_units(str(row.get("title") or ""))
    symptom_text = " ".join(str(s) for s in (row.get("symptoms") or []))
    symptom_units = text_units(symptom_text)
    row_text = str(row.get("title") or "") + " " + symptom_text
    row_acronyms = {a.lower() for a in acronyms_of(row_text)}
    row_tags = {str(t).lower() for t in (row.get("tags") or [])}
    sig_hits = sum(1 for s in (row.get("sig") or []) if str(s).lower() in draft_sig_text)
    tok_overlap = len(draft_tokens & {str(t) for t in (row.get("tok") or [])})
    acronym_hits = len(draft_acronyms & row_acronyms)
    tag_overlap = len(draft_tags & row_tags)
    title_overlap = overlap(title_units, draft_units)
    symptom_overlap = overlap(symptom_units, draft_units)
    w_title = weighted_overlap(title_units & draft_units, weights)
    w_symptom = weighted_overlap(symptom_units & draft_units, weights)
    score = (sig_hits * 6.0 + tok_overlap * 2.0 + acronym_hits * 3.0 + tag_overlap * 1.0
             + w_title * 2.0 + w_symptom * 1.0)
    reasons = []
    if sig_hits:
        reasons.append(f"报错字面量命中 {sig_hits}")
    if tok_overlap:
        reasons.append(f"token 交集 {tok_overlap}")
    if acronym_hits:
        reasons.append(f"缩写/术语交集 {acronym_hits}")
    if tag_overlap:
        reasons.append(f"标签交集 {tag_overlap}")
    if title_overlap:
        reasons.append(f"标题字组交集 {title_overlap}")
    if symptom_overlap:
        reasons.append(f"症状字组交集 {symptom_overlap}")
    return {
        "score": round(score, 3),
        "sig_hits": sig_hits,
        "token_overlap": tok_overlap,
        "acronym_hits": acronym_hits,
        "tag_overlap": tag_overlap,
        "title_overlap": title_overlap,
        "symptom_overlap": symptom_overlap,
        "reasons": reasons or ["同分类/同命名空间补位（无词法证据）"],
    }


def case_payload(path: Path, row, rel_file: str):
    """候选条数有上限，选中的案例保留全部步骤、判据和适用条件。"""
    data = load_yaml(path)
    case = next((c for c in data["cases"] if c.get("id") == row["id"]), None)
    if not case:
        raise ValueError(f"{rel_file} 中找不到候选 {row['id']}")
    return {**json_case(case), "namespace": row.get("ns"), "file": rel_file,
            "content_sha256": canonical_content_sha(case)}


def draft_payload(draft: Draft, case: dict, texts):
    return {
        **json_case(case),
        "draft_key": draft.key,
        "layout": draft.layout,
        "case_file": str(draft.case_path.resolve()),
        "case_id": case.get("id"),
        "case_sha256": case_fingerprint(case),
        "source_hashes": source_hashes(texts),
    }


def select_candidates(rows, payload, top, min_candidates):
    draft_text = draft_text_of(payload)
    units = text_units(draft_text)
    toks = tokens_of(draft_text)
    tags = {str(t).lower() for t in (payload.get("tags") or [])}
    acronyms = {a.lower() for a in acronyms_of(draft_text)}
    low_text = draft_text.lower()
    weights = unit_weights(rows)

    scored = [(rank(r, units, toks, tags, low_text, acronyms, weights), r) for r in rows]
    scored.sort(key=lambda t: (-t[0]["score"], -t[0]["sig_hits"], -t[0]["token_overlap"],
                               str(t[1].get("id"))))

    category = payload.get("category")
    same_cat = [(s, r) for s, r in scored if not category or r.get("category") == category]
    # 同一分类里有词法证据的排前面；common/ 是跨框架权威记录，给固定席位；
    # 若不够 min_candidates，再用全库最高分补位（仍然有界）。
    selected, seen = [], set()

    def take(pair):
        s, r = pair
        ident = r.get("id")
        if ident in seen:
            return
        seen.add(ident)
        selected.append((s, r))

    for pair in same_cat:
        if len(selected) >= top:
            break
        if pair[0]["score"] > 0:
            take(pair)
    for pair in same_cat:
        if len(selected) >= top:
            break
        if pair[1].get("ns") == "common":
            take(pair)
    for pair in scored:
        if len(selected) >= max(min_candidates, 1) and len(selected) >= top:
            break
        if len(selected) < min_candidates:
            take(pair)

    selected = selected[:top]
    out = []
    for score, row in selected:
        rel = str(row.get("file") or "")
        candidate = case_payload(snapshot_path_root / rel, row, rel)
        candidate["retrieval"] = score
        out.append(candidate)
    return out, len(scored), len(scored) - len(selected)


# 由 main 注入（避免把 snapshot 根一路传参）
snapshot_path_root = Path(".")


def order_text(order):
    """给 Read 的单份文本。去掉物理换行即可还原紧凑 JSON，字段里的换行仍是转义序列。"""
    encoder = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"))
    lines, line, used = [], [], 0
    for token in encoder.iterencode(order):
        # 优先在 JSON 片段之间换行。只有片段本身过长才按字符拆，避免截断非 BMP 字符。
        pieces = token if len(token.encode("utf-16-le")) > 2 * AGENT_LINE_LIMIT else (token,)
        for piece in pieces:
            size = len(piece.encode("utf-16-le")) // 2
            if used + size > AGENT_LINE_LIMIT:
                lines.append("".join(line))
                line, used = [], 0
            line.append(piece)
            used += size
    lines.append("".join(line))
    return "\n".join(lines) + "\n"


def main():
    global snapshot_path_root
    ap = argparse.ArgumentParser(description="生成 Groom 子 agent 工作单（候选有界）")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--snapshot", help="groom_snapshot.py --json 的 meta 文件")
    mode.add_argument("--view", help="只读单份工作单，输出首轮判重字段")
    ap.add_argument("--brief", action="store_true", help="仅与 --view 合用，先读主因和处置，补读时也带此参数")
    ap.add_argument("--details", nargs="+", metavar="ID", help="与 --view 合用，补读这些候选的其余字段")
    ap.add_argument("--draft", action="append", default=None, help="指定草稿 case 文件（可重复）")
    ap.add_argument("--all", action="store_true", help="处理共享 inbox 里的全部草稿")
    ap.add_argument("--top", type=int, help=f"每份草稿候选上限（默认 {DEFAULT_TOP}，硬上限 {HARD_TOP}）")
    ap.add_argument("--min-candidates", type=int,
                    help="候选不足时用同分类/全库最高分补到至少 N 条（默认 3）")
    ap.add_argument("--out", default=None, help="工作单输出路径（默认共享 inbox 的 .groom/runs/）")
    ap.add_argument("--agent-inputs", action="store_true", help="同时在工作单旁的 agents/ 生成按稿隔离的比较输入")
    ap.add_argument("--inline", action="store_true", help="包含 --agent-inputs，另生成可直接发送的单稿消息")
    ap.add_argument("--agent-views", action="store_true", help="另存逐份分行的阅读文本，打印每份草稿对应的路径")
    ap.add_argument("--run-id", default=None, help="本次运行 id（默认按 commit + 时间生成）")
    ap.add_argument("--skip-open-pr", action="store_true",
                    help="跳过已登记 PR 且评估仍有效的草稿（避免重复比较；PR 关闭或评估失效时照常处理）")
    args = ap.parse_args()
    args.agent_inputs = args.agent_inputs or args.inline

    if args.view is not None:
        if (args.out or args.draft or args.all or args.skip_open_pr or args.run_id or args.agent_inputs or args.agent_views
                or args.top is not None or args.min_candidates is not None):
            ap.error("--view 只读，不能与生成工作单的参数混用")
        try:
            view = agent_view(load_json(Path(args.view)), args.details, brief=args.brief)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            print(f"无法读取工作单：{exc}", file=sys.stderr)
            return 2
        print(json.dumps(view, ensure_ascii=False, separators=(",", ":")))
        return 0
    if args.details is not None or args.brief:
        ap.error("--brief 和 --details 需要 --view")

    meta = load_json(Path(args.snapshot))
    if not meta.get("ok"):
        print(f"快照不可用：{meta.get('fetch_error') or meta}", file=sys.stderr)
        return 2
    if not meta.get("authoritative"):
        print("注意：快照非权威（离线或索引不可用）——记录阶段会把评估标为不可升格。", file=sys.stderr)
    snapshot = Path(meta["worktree"])
    snapshot_path_root = snapshot
    top = max(1, min(DEFAULT_TOP if args.top is None else args.top, HARD_TOP))
    minimum = DEFAULT_MIN if args.min_candidates is None else args.min_candidates
    min_candidates = max(0, min(minimum, top))

    inbox = shared_inbox(Path(meta["repo"]))
    if args.draft:
        drafts = []
        for p in args.draft:
            path = Path(p).resolve()
            # 两种命名都要认：<id>.case.yaml 与 <uuid>/case.yaml
            drafts.append(Draft(key=path.parent.name if path.name == "case.yaml" else path.name.replace(".case.yaml", ""),
                                case_path=path, layout="directory" if path.name == "case.yaml" else "flat"))
    else:
        drafts = find_drafts(inbox)
    if len({d.key for d in drafts}) != len(drafts):
        ap.error("草稿键重复，请核对指定的草稿路径")
    if not drafts:
        print("inbox 中没有草稿——本轮无需语义比对。")
        return 0

    rows = load_rows(snapshot)
    if not rows:
        print("快照索引为空——无法生成候选。", file=sys.stderr)
        return 2

    run_id = args.run_id or f"{short_sha(meta.get('commit'))}-{now_iso().replace(':', '').replace('-', '')[:15]}"
    out_path = Path(args.out) if args.out else (inbox / ".groom" / "runs" / sanitize_key(run_id) / "work-orders.json")

    skipped = []
    skip_keys = {}
    if args.skip_open_pr:
        try:
            ledger = pr_status.load_ledger(Path(meta["repo"]))
            prs = ledger.get("prs") if isinstance(ledger.get("prs"), dict) else {}
        except Exception:
            prs = {}
        inbox_drafts = {d.case_path.resolve(): d for d in find_drafts(inbox)}
        for draft in drafts:
            # --draft 也要核对实际同名复盘，不能只凭草稿键跳过另一份文件。
            draft = inbox_drafts.get(draft.case_path.resolve())
            if not draft:
                continue
            entry = prs.get(draft.key)
            if not isinstance(entry, dict):
                continue
            state = str(entry.get("state") or "").lower()
            if state not in ("open", "unknown"):
                continue
            try:
                doc = load_assessment(inbox, draft.key)
            except Exception:
                continue
            human = doc.get("human_decision") or {}
            if not doc.get("human_decision_valid"):
                continue
            if str(human.get("decision") or "") not in ("new_pattern", "variant", "covered"):
                continue
            binding = doc.get("content_binding") or {}
            try:
                cases = draft_cases(draft)
                if len(cases) != 1 or doc.get("draft_sha256") != case_fingerprint(cases[0]):
                    continue
                if doc.get("source_sha256") and draft_source_sha(draft) != doc["source_sha256"]:
                    continue
                if human["decision"] in PROMOTING:
                    if promotion_issue(doc, draft.case_path, cases[0]):
                        continue
                else:
                    hashes = (doc.get("assessment") or {}).get("source_hashes")
                    if hashes is not None and hashes != source_hashes(source_texts(draft.case_path, cases[0])):
                        continue
                sha = canonical_content_sha(cases[0])
            except Exception:
                sha = ""
            if sha and sha == binding.get("sha256"):
                skip_keys[draft.key] = (f"PR {state}、评估有效（{human.get('decision')}），"
                                        "跳过重复比较")

    orders = []
    input_status = {}
    sizes = []
    try:
        prompt = inline_prompt() if args.inline else None
    except (OSError, ValueError) as exc:
        print(f"无法读取比较提示词：{exc}", file=sys.stderr)
        return 2
    input_config = {"agent_input": AGENT_INPUT} if args.agent_inputs else {}
    if prompt is not None:
        input_config = {"agent_input": INLINE_INPUT, "inline_prompt_sha256": sha256_full(prompt),
                        "evidence_format": LINE_REFS, "detail_format": DETAIL_REFS}
    for draft in drafts:
        if draft.key in skip_keys:
            skipped.append({"draft": draft.key, "reason": skip_keys[draft.key]})
            continue
        try:
            cases = draft_cases(draft)
            if len(cases) != 1:
                raise ValueError("每份草稿必须包含一条案例")
        except (OSError, ValueError, yaml.YAMLError) as exc:
            if not args.inline:
                print(f"{draft.key} 草稿无法读取：{exc}", file=sys.stderr)
                return 2
            skipped.append({"draft": draft.key, "reason": "草稿无法读取，请检查 YAML 和案例数量"})
            continue
        try:
            texts = source_texts(draft.case_path, cases[0])
        except (OSError, ValueError) as exc:
            if not args.agent_inputs:
                print(f"{draft.key} 的来源不完整，不能只凭索引评估：{exc}", file=sys.stderr)
                return 2
            # 原文读不出就无法生成来源指纹，不能把它当作「没有随附材料」。
            skipped.append({"draft": draft.key, "reason": f"来源无法读取，请修复后重新生成：{exc}"})
            continue
        if args.inline:
            problems = []
            try:
                check_case_shape(cases[0], draft.key, problems.append, snapshot)
            except (TypeError, ValueError, OverflowError):
                problems.append("字段类型或正则表达式无效")
            if problems:
                skipped.append({"draft": draft.key, "reason": "待修正，未派发：" + "；".join(problems)})
                continue
            if issues := preflight(cases[0], texts):
                skipped.append({"draft": draft.key, "reason": "待补证，未派发：" + "；".join(issues)})
                continue
        try:
            payload = draft_payload(draft, cases[0], texts)
            candidates, pool_size, omitted = select_candidates(rows, payload, top, min_candidates)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"{draft.key} 的来源或候选不完整，不能只凭索引评估：{exc}", file=sys.stderr)
            return 2
        order = {
            **input_config,
            "schema": SCHEMA_WORK_ORDER,
            "run_id": run_id,
            "draft": payload,
            "snapshot": {
                "commit": meta.get("commit"),
                "short": meta.get("short"),
                "ref": meta.get("ref"),
                "fresh": meta.get("fresh"),
                "authoritative": meta.get("authoritative"),
                "index_state": (meta.get("index") or {}).get("state"),
            },
            "candidates": candidates,
            "pool_size": pool_size,
            "omitted_candidates": omitted,
            "instructions": {
                "causal_review_first": {"schema": REVIEW_SCHEMA, "required_fields": REQUIRED_FIELDS},
                "compare_each_candidate": True,
                "must_cover_all_candidates": True,
                "classifications": ["duplicate", "covered", "variant", "new_pattern", "ambiguous"],
                "conservative_rule": (
                    "只在根因与失效机制都被现有 case 支持时才判 duplicate/covered；"
                    "建议 variant 须有相关证据，不能只看相似措辞或症状；"
                    "单个候选证据不足可判 ambiguous，不要猜。整份草稿仍给具体推荐、所需目标和一句证据。"
                    "只有可能改变分类、目标或适用范围的疑点才列入 uncertainties，写明依据、影响和评审问题。"
                ),
            },
        }
        if args.inline:
            questions = evidence_questions(payload, case_sources(payload, texts, []))
            if questions:
                order["evidence_questions"] = questions
        order["work_order_id"] = work_order_id(order)
        if args.agent_inputs:
            ident = order["work_order_id"]
            try:
                size = write_agent_input(out_path.parent / "agents", order, texts, prompt=prompt)
                name = "message.txt" if args.inline else "input.json"
                status = f"agents/{ident}/{name}（{size} 字符）"
                if args.inline:
                    status += "，分行读取用同目录 read.txt"
                sizes.append(size)
                if size > MAX_INPUT_CHARS:
                    status = f"材料过长，勿自动派发，请人工核对必要段落：{status}"
                input_status[ident] = status
            except InvalidSource as exc:
                input_status[ident] = f"未派发，请修复来源后重建工作单：{exc}"
            except (OSError, ValueError) as exc:
                print(f"{draft.key} 无法生成比较输入：{exc}", file=sys.stderr)
                return 2
        orders.append(order)

    doc = {
        "schema": "groom-work-orders/v3",
        "run_id": run_id,
        "created_at": now_iso(),
        "snapshot": {
            "commit": meta.get("commit"), "short": meta.get("short"),
            "fresh": meta.get("fresh"), "authoritative": meta.get("authoritative"),
            "worktree": str(snapshot), "index": meta.get("index"),
        },
        "orders": orders,
        "skipped": skipped,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"工作单：{out_path}")
    print(f"  草稿 {len(orders)} 份 · 快照 {meta.get('short')} · 候选上限 {top}")
    if args.inline:
        print(f"  首轮材料 {len(sizes)} 份，共 {sum(sizes)} 字符，"
              f"其中 {sum(n > MAX_INPUT_CHARS for n in sizes)} 份过长，跳过 {len(skipped)} 份")
    for item in skipped:
        print(f"  - {item['draft']}: 跳过（{item['reason']}）")
    for order in orders:
        if args.agent_inputs:
            print(f"  - {order['draft']['draft_key']}: {input_status[order['work_order_id']]}")
        else:
            cands = ", ".join(c["id"] for c in order["candidates"]) or "（无）"
            print(f"  - {order['draft']['draft_key']}: {len(order['candidates'])} 候选"
                  f"（池 {order['pool_size']}，省略 {order['omitted_candidates']}）→ {cands}")
        if args.agent_views:
            view = out_path.absolute().with_name(out_path.name + ".views") / f"{order['work_order_id']}.txt"
            atomic_write_text(view, order_text(order))
            print(f"    Agent 工作单：{view}")
    if not meta.get("authoritative"):
        print("  ⚠ 快照非权威：本轮评估不得用于升格，需联网重跑。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
