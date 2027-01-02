#!/usr/bin/env python3
# ref_query.py —— references 的本地确定性查询命令（读 references/_lookup-index.yaml）
#
# 为什么存在：步骤 2 的键触发过去靠「先读前缀映射表猜族文件、再 grep 文件」——要先知道
# 错误码族 / 故障模式域 / 环境变量表叫什么。本命令读统一查找索引（scripts/build_ref_lookup_index.py
# 生成），把一次诊断要查的多个键合并成一次调用，结果可复现、不依赖 agent 记忆文件名：
#   lookup  精确键（--code/--env/--cmd/--component）+ 纯标准库 BM25（--q）+ 平台/类型过滤
#   show    按 id 读单条全文，或只读指定段（flow/pitfalls/errors/variables/patterns）
#   list    按 type 列词条（不传 --type 列全部并在开头说明可用类型清单）
#
# 退出码：0 命中；1 未命中（含 show 找不到 id）；2 用法错误或索引缺失/不可读。
# 索引缺失绝不静默报 0 命中——直接退出 2 并提示先跑 python3 scripts/rebuild_generated.py。
#
# 输出口径：
#   - 精确键命中全量返回，不受 --top 截断；同一键多条（一对多）不互相覆盖。
#   - 错误码按 build_ref_lookup_index.py 的同一规则规范化；未命中时查 references/errors/_code-gaps.yaml，
#     给出跳板提示（seen_in 文件映射到 catalog 的词条 id）。
#   - --q 走纯标准库 BM25：英文按非字母数字切、中文按 2-gram（单字回退逐字）；标题、精确标识符、
#     平台字段给更高权重，文档长度归一化 k1=1.5/b=0.75。默认输出前 --top 条摘要卡 + 接下来
#     --preview-tail 条速览（id + 短标题）+ 命中总数与类型分布 + --offset 翻页提示。
#   - --platform 过滤：applies_to.platforms 含该平台、cross 或未填的保留。

import argparse
import math
import re
import sys
from collections import Counter
from pathlib import Path

import yaml

from _cli import emit, fail, main_entry
from _yaml import load_file
from build_ref_lookup_index import (
    OUT_NAME,
    _jsonable,
    normalize_command,
    normalize_compat,
    normalize_error_code,
)

DEFAULT_ROOT = Path(__file__).resolve().parents[1]
INDEX_REL = Path("references") / OUT_NAME
SUMMARY_CAP = 120
TITLE_CAP = 40
BUCKETS = ("error_codes", "env_vars", "commands", "fault_patterns", "compat")
MISS_KEY = {
    "error_codes": "code",
    "env_vars": "env",
    "commands": "cmd",
    "fault_patterns": "pattern",
    "compat": "component",
}
SECTION_FIELDS = {
    "flow": "flow",
    "pitfalls": "pitfalls",
    "errors": "errors",
    "variables": "variables",
    "patterns": "patterns",
}


def _clip(text, cap: int) -> str:
    s = " ".join(str(text or "").split())
    if len(s) > cap:
        return s[:cap] + "…"
    return s


def load_index(root: Path):
    """读取查找索引；缺失或不可读时返回 (None, 错误提示)，调用方按退出码 2 处理。"""
    path = root / INDEX_REL
    if not path.exists():
        return None, (f"找不到查找索引 {INDEX_REL.as_posix()}（{path}）—— "
                      "先运行 python3 scripts/rebuild_generated.py")
    try:
        doc = load_file(path)
    except Exception as exc:
        reason = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        return None, (f"查找索引不可读 {INDEX_REL.as_posix()}（{reason}）—— "
                      "先运行 python3 scripts/rebuild_generated.py")
    if not isinstance(doc, dict) or not isinstance(doc.get("catalog"), list):
        return None, (f"查找索引结构不合法 {INDEX_REL.as_posix()} —— "
                      "先运行 python3 scripts/rebuild_generated.py")
    return doc, ""


def catalog_maps(index: dict):
    by_id, by_file = {}, {}
    for rec in index.get("catalog") or []:
        if not isinstance(rec, dict) or not rec.get("id"):
            continue
        by_id[rec["id"]] = rec
        if rec.get("file"):
            by_file[rec["file"]] = rec["id"]
    return by_id, by_file


def platform_ok(rec: dict, platform: str) -> bool:
    """platform 为空 = 不过滤；applies_to.platforms 含该平台、cross 或未填的保留。"""
    if not platform:
        return True
    ap = rec.get("applies_to") if isinstance(rec.get("applies_to"), dict) else {}
    pls = ap.get("platforms")
    if not isinstance(pls, list) or not pls:
        return True
    target = str(platform).strip().casefold()
    return any(str(p).strip().casefold() in (target, "cross") for p in pls)


def platform_explicit(rec: dict, platform: str) -> bool:
    """该词条是否显式声明了这个平台（相对于 cross / 未填）。"""
    if not platform:
        return False
    ap = rec.get("applies_to") if isinstance(rec.get("applies_to"), dict) else {}
    pls = ap.get("platforms")
    if not isinstance(pls, list):
        return False
    target = str(platform).strip().casefold()
    return any(str(p).strip().casefold() == target for p in pls)


def parse_types(raw, index: dict):
    if not raw:
        return None, ""
    parts = [p.strip() for p in str(raw).split(",") if p.strip()]
    if not parts:
        return None, ""
    known = [str(t) for t in (index.get("types") or [])]
    if known:
        unknown = [p for p in parts if p not in known]
        if unknown:
            return None, (f"未知 type：{'、'.join(unknown)}；可用类型：{'、'.join(known)}")
    return set(parts), ""


def _vals(raw):
    out = []
    for item in raw or []:
        if isinstance(item, list):
            out.extend(item)
        else:
            out.append(item)
    return [str(x).strip() for x in out if str(x).strip()]


def _bucket_records(index: dict, bucket: str, key: str, by_id: dict,
                    type_set, platform: str):
    records = (index.get(bucket) or {}).get(key) or []
    out = []
    for r in records:
        if not isinstance(r, dict):
            continue
        rec = by_id.get(r.get("id"))
        if rec is None:
            continue
        if type_set and rec.get("type") not in type_set:
            continue
        if not platform_ok(rec, platform):
            continue
        out.append(r)
    return out


def load_gaps(root: Path, by_file: dict):
    """读取 references/errors/_code-gaps.yaml；seen_in 的文件路径映射到 catalog 词条 id。"""
    path = root / "references" / "errors" / "_code-gaps.yaml"
    gaps, no_home = {}, {}
    if not path.exists():
        return gaps, no_home
    try:
        doc = load_file(path) or {}
    except Exception:
        return gaps, no_home
    for g in doc.get("code_gaps") or []:
        if isinstance(g, dict) and g.get("code") is not None:
            seen = []
            for f in g.get("seen_in") or []:
                fs = str(f)
                seen.append({"file": fs, "id": by_file.get(fs)})
            gaps[normalize_error_code(g["code"])] = {
                "code": str(g["code"]),
                "seen_in": seen,
                "note": str(g.get("note") or ""),
            }
    for g in doc.get("no_home") or []:
        if isinstance(g, dict) and g.get("code") is not None:
            no_home[normalize_error_code(g["code"])] = {
                "code": str(g["code"]),
                "seen_scene": str(g.get("seen_scene") or ""),
                "next": str(g.get("next") or ""),
            }
    return gaps, no_home


# ── BM25（纯标准库）────────────────────────────────────────────────────────────
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]+")


def tokenize(text) -> list:
    """英文按非字母数字切；中文按 2-gram（单字回退逐字）。"""
    toks = []
    for m in _TOKEN_RE.finditer(str(text or "").lower()):
        s = m.group(0)
        if _CJK_RE.match(s):
            if len(s) == 1:
                toks.append(s)
            else:
                toks.extend(s[i:i + 2] for i in range(len(s) - 1))
        else:
            toks.append(s)
    return toks


def _identifiers_by_id(index: dict) -> dict:
    ids = {}
    def add(entry_id, value):
        if value is None:
            return
        s = str(value).strip()
        if entry_id and s:
            ids.setdefault(entry_id, set()).add(s)

    for rec in index.get("catalog") or []:
        if isinstance(rec, dict) and rec.get("id"):
            add(rec["id"], rec["id"])
    for bucket in BUCKETS:
        for key, records in (index.get(bucket) or {}).items():
            for r in records:
                if not isinstance(r, dict):
                    continue
                entry_id = r.get("id")
                add(entry_id, key)
                for field in ("code", "name", "command", "pattern", "component", "version"):
                    if field in r:
                        add(entry_id, r[field])
    return ids


def _flatten_text(value) -> str:
    if isinstance(value, dict):
        return " ".join(_flatten_text(v) for v in value.values())
    if isinstance(value, list):
        return " ".join(_flatten_text(v) for v in value)
    if value is None:
        return ""
    return str(value)


class BM25:
    """字段加权 BM25：标题 3 / 精确标识符 3 / 平台 2 / 摘要 1 / 其余元数据 1。"""

    K1 = 1.5
    B = 0.75
    FIELD_WEIGHTS = (("title", 3.0), ("identifiers", 3.0), ("platforms", 2.0),
                     ("summary", 1.0), ("meta", 1.0))

    def __init__(self, entries: list, identifiers: dict, platform_filter: str = ""):
        self.entries = []
        self.platform_filter = platform_filter or ""
        for rec in entries:
            entry_id = rec.get("id") or ""
            ap = rec.get("applies_to") if isinstance(rec.get("applies_to"), dict) else {}
            platforms = ap.get("platforms")
            platforms_text = " ".join(str(p) for p in platforms) if isinstance(platforms, list) else ""
            meta_parts = [str(rec.get("type") or "")]
            for key, value in rec.items():
                if key in ("id", "type", "title", "summary", "applies_to", "status",
                           "last_verified", "file", "platforms"):
                    continue
                meta_parts.append(_flatten_text(value))
            fields = {
                "title": str(rec.get("title") or ""),
                "identifiers": " ".join(sorted(identifiers.get(entry_id, set()))),
                "platforms": platforms_text,
                "summary": str(rec.get("summary") or ""),
                "meta": " ".join(meta_parts),
            }
            tf = {}
            for field, weight in self.FIELD_WEIGHTS:
                for tok in tokenize(fields[field]):
                    tf[tok] = tf.get(tok, 0.0) + weight
            dl = sum(tf.values()) or 1.0
            self.entries.append({
                "rec": rec,
                "tf": tf,
                "dl": dl,
                "title_norm": str(rec.get("title") or "").lower(),
                "ident_norm": {s.lower() for s in identifiers.get(entry_id, set())},
                "id_norm": entry_id.lower(),
            })
        self.avgdl = (sum(d["dl"] for d in self.entries) / len(self.entries)) if self.entries else 1.0
        self.N = len(self.entries)

    def search(self, query: str) -> list:
        terms = tokenize(query)
        if not terms or not self.entries:
            return []
        df = Counter()
        for doc in self.entries:
            for t in set(terms):
                if t in doc["tf"]:
                    df[t] += 1
        idf = {t: math.log(1.0 + (self.N - df[t] + 0.5) / (df[t] + 0.5))
               for t in set(terms)}
        query_norm = " ".join(str(query).strip().lower().split())
        scored = []
        for doc in self.entries:
            score = 0.0
            for t in terms:
                tf = doc["tf"].get(t)
                if not tf:
                    continue
                denom = tf + self.K1 * (1.0 - self.B + self.B * doc["dl"] / self.avgdl)
                score += idf[t] * (tf * (self.K1 + 1.0)) / denom
            if score <= 0:
                continue
            # 精确标识符命中（id 或某个精确键原文等于查询）与标题整串命中加权重。
            if query_norm and (query_norm == doc["id_norm"] or query_norm in doc["ident_norm"]):
                score += 5.0
            elif query_norm and query_norm in doc["title_norm"]:
                score += 2.0
            if platform_explicit(doc["rec"], self.platform_filter):
                score += 1.0
            scored.append((score, doc["rec"]))
        scored.sort(key=lambda t: (-t[0], str(t[1].get("id") or "")))
        return scored


def _search_entries(index: dict, type_set, platform: str) -> list:
    entries = []
    for rec in index.get("catalog") or []:
        if not isinstance(rec, dict) or not rec.get("id"):
            continue
        if type_set and rec.get("type") not in type_set:
            continue
        if not platform_ok(rec, platform):
            continue
        entries.append(rec)
    return entries


def _print_exact(exact: dict, by_id: dict):
    for bucket in BUCKETS:
        for key, records in (exact.get(bucket) or {}).items():
            print(f"== {bucket}：{key}（{len(records)} 条）==")
            for r in records:
                rec = by_id.get(r.get("id"), {})
                title = rec.get("title") or r.get("id")
                typ = rec.get("type") or ""
                file = r.get("file") or rec.get("file") or ""
                print(f"- {r.get('id')} | {typ} | {title} | {file}")


def _print_misses(misses: dict):
    for bucket in BUCKETS:
        for miss in (misses.get(bucket) or []):
            raw = miss.get(MISS_KEY[bucket], "")
            key = miss.get("key", "")
            suffix = f"（归一键 {key}）" if key and key != raw else ""
            print(f"未命中：{bucket} {raw}{suffix}")
            if bucket == "error_codes":
                gaps = miss.get("gaps") or []
                no_home = miss.get("no_home")
                if gaps:
                    for g in gaps:
                        targets = "；".join(
                            (f"{s.get('id')}（{s.get('file')}）" if s.get("id") else s.get("file"))
                            for s in g.get("seen_in") or []
                        ) or "（_code-gaps.yaml 未给 seen_in）"
                        note = f"—— {g.get('note')}" if g.get("note") else ""
                        print(f"  跳板（references/errors/_code-gaps.yaml）：{targets}{note}")
                if no_home:
                    print(f"  _code-gaps.yaml no_home：{no_home.get('seen_scene')}"
                          f"；下一步：{no_home.get('next')}")
                if not gaps and not no_home:
                    print("  （references/errors/_code-gaps.yaml 也无记录）")


def _print_search(search: dict):
    q = search.get("q") or ""
    total = search.get("total", 0)
    dist = search.get("type_distribution") or {}
    dist_text = "、".join(f"{k} {v}" for k, v in dist.items()) or "无"
    print(f'搜索 "{q}"：命中 {total} 条；类型分布：{dist_text}')
    if total == 0:
        return
    cards = search.get("cards") or []
    preview = search.get("preview") or []
    offset = search.get("offset", 0)
    if cards:
        start = offset + 1
        end = offset + len(cards)
        print(f"摘要卡（第 {start}–{end} 条）：")
        for card in cards:
            print(f"#{card['rank']} [{card['id']}] {card['type']} | {card['title']}")
            print(f"   {card['summary']}")
            print(f"   file: {card['file']}")
    if preview:
        start = cards[-1]["rank"] + 1 if cards else offset + 1
        end = preview[-1]["rank"]
        print(f"速览（第 {start}–{end} 条）：")
        for item in preview:
            print(f"#{item['rank']} {item['id']} {item['short_title']}")
    next_offset = search.get("next_offset")
    if next_offset is not None:
        print(f"下一页：--offset {next_offset}（还有 {total - next_offset} 条）")
    elif total > 0 and not cards and not preview:
        print(f"--offset {offset} 超出命中数 {total}；可用 --offset 0 从头看")


def cmd_lookup(args, root: Path, index: dict) -> int:
    by_id, by_file = catalog_maps(index)
    type_set, err = parse_types(args.type_filter, index)
    if err:
        return fail(err, 2)
    platform = (args.platform or "").strip()
    if args.top < 1 or args.offset < 0 or args.preview_tail < 0:
        return fail("--top 必须 ≥1，--offset / --preview-tail 必须 ≥0", 2)

    codes = _vals(args.code)
    envs = _vals(args.env)
    cmds = _vals(args.cmd)
    comps = _vals(args.component)
    q = args.q.strip() if isinstance(args.q, str) and args.q.strip() else None
    if not (codes or envs or cmds or comps or q):
        return fail("至少给出一个查询键：--code / --env / --cmd / --component / --q", 2)

    exact = {b: {} for b in BUCKETS}
    misses = {b: [] for b in BUCKETS}
    gaps, no_home = load_gaps(root, by_file)

    for raw in codes:
        key = normalize_error_code(raw)
        recs = _bucket_records(index, "error_codes", key, by_id, type_set, platform)
        if recs:
            exact["error_codes"][key] = recs
        else:
            miss = {"code": raw, "key": key, "gaps": [], "no_home": None}
            if key in gaps:
                miss["gaps"].append(gaps[key])
            if key in no_home:
                miss["no_home"] = no_home[key]
            misses["error_codes"].append(miss)
    for raw in envs:
        key = raw.strip()
        recs = _bucket_records(index, "env_vars", key, by_id, type_set, platform)
        if recs:
            exact["env_vars"][key] = recs
        else:
            misses["env_vars"].append({"env": key, "key": key})
    for raw in cmds:
        key = normalize_command(raw)
        recs = _bucket_records(index, "commands", key, by_id, type_set, platform)
        if recs:
            exact["commands"][key] = recs
        else:
            misses["commands"].append({"cmd": raw, "key": key})
    for raw in comps:
        key = normalize_compat(raw)
        recs = _bucket_records(index, "compat", key, by_id, type_set, platform)
        if recs:
            exact["compat"][key] = recs
        else:
            misses["compat"].append({"component": raw, "key": key})

    search = None
    if q is not None:
        entries = _search_entries(index, type_set, platform)
        identifiers = _identifiers_by_id(index)
        ranked = BM25(entries, identifiers, platform_filter=platform).search(q)
        total = len(ranked)
        dist_counter = Counter(str(rec.get("type") or "") for _s, rec in ranked)
        dist = {k: dist_counter[k] for k in sorted(dist_counter, key=lambda x: (-dist_counter[x], x))}
        cards_window = ranked[args.offset:args.offset + args.top]
        preview_window = ranked[args.offset + args.top:
                                args.offset + args.top + args.preview_tail]
        cards = [{
            "rank": args.offset + i + 1,
            "id": rec.get("id"),
            "type": rec.get("type"),
            "title": rec.get("title") or "",
            "summary": _clip(rec.get("summary") or "", SUMMARY_CAP),
            "file": rec.get("file") or "",
            "score": round(score, 4),
        } for i, (score, rec) in enumerate(cards_window)]
        preview = [{
            "rank": args.offset + args.top + i + 1,
            "id": rec.get("id"),
            "title": _clip(rec.get("title") or "", TITLE_CAP),
            "short_title": _clip(rec.get("title") or "", TITLE_CAP),
            "type": rec.get("type"),
            "file": rec.get("file") or "",
        } for i, (_score, rec) in enumerate(preview_window)]
        next_offset = args.offset + args.top if (args.offset + args.top) < total else None
        search = {
            "q": q,
            "total": total,
            "type_distribution": dist,
            "offset": args.offset,
            "top": args.top,
            "preview_tail": args.preview_tail,
            "cards": cards,
            "preview": preview,
            "next_offset": next_offset,
        }

    exact_hits = sum(len(v) for bucket in exact.values() for v in bucket.values())
    q_hit = bool(search and search["total"] > 0)
    if args.json:
        emit({
            "mode": "lookup",
            "query": {
                "code": codes, "env": envs, "cmd": cmds, "component": comps,
                "q": q, "platform": platform or None, "type": sorted(type_set) if type_set else None,
            },
            "exact": exact,
            "misses": misses,
            "search": search,
        })
    else:
        _print_exact(exact, by_id)
        _print_misses(misses)
        if search is not None:
            _print_search(search)
    return 0 if (exact_hits or q_hit) else 1


def cmd_show(args, root: Path, index: dict) -> int:
    by_id, _by_file = catalog_maps(index)
    rec = by_id.get(args.ref_id)
    if rec is None:
        message = f"找不到词条：{args.ref_id}"
        if args.json:
            emit({"mode": "show", "error": message, "ref_id": args.ref_id})
        else:
            print(message, file=sys.stderr)
        return 1
    rel = rec.get("file") or ""
    path = root / rel
    if not rel or not path.exists():
        message = f"索引指向的文件不存在：{rel} —— 先运行 python3 scripts/rebuild_generated.py"
        if args.json:
            emit({"mode": "show", "error": message, "ref_id": args.ref_id, "file": rel})
        else:
            print(message, file=sys.stderr)
        return 2
    if args.section:
        try:
            doc = load_file(path) or {}
        except Exception as exc:
            return fail(f"读不到 {rel}（{exc}）", 2)
        content = doc.get("content") if isinstance(doc, dict) and isinstance(doc.get("content"), dict) else {}
        if args.section not in content:
            message = f"词条 {args.ref_id} 没有 content.{args.section} 段"
            if args.json:
                emit({"mode": "show", "error": message, "ref_id": args.ref_id,
                      "file": rel, "section": args.section})
            else:
                print(message, file=sys.stderr)
            return 1
        value = _jsonable(content[args.section])
        if args.json:
            emit({"mode": "show", "id": args.ref_id, "file": rel,
                  "section": args.section, "data": value})
        else:
            print(yaml.safe_dump(value, allow_unicode=True, sort_keys=False,
                                 default_flow_style=False, width=10 ** 9).rstrip("\n"))
        return 0
    if args.json:
        try:
            doc = load_file(path) or {}
        except Exception as exc:
            return fail(f"读不到 {rel}（{exc}）", 2)
        emit({"mode": "show", "id": args.ref_id, "file": rel,
              "section": None, "entry": _jsonable(doc)})
    else:
        text = path.read_text(encoding="utf-8")
        sys.stdout.write(text if text.endswith("\n") else text + "\n")
    return 0


def _categories_text(rec: dict) -> str:
    ap = rec.get("applies_to") if isinstance(rec.get("applies_to"), dict) else {}
    cats = ap.get("categories")
    if isinstance(cats, list) and cats:
        return ",".join(str(c) for c in cats)
    return "-"


def cmd_list(args, root: Path, index: dict) -> int:
    known = [str(t) for t in (index.get("types") or [])]
    type_filter = args.type_filter
    if type_filter and known and type_filter not in known:
        return fail(f"未知 type：{type_filter}；可用类型：{'、'.join(known)}", 2)
    platform = (args.platform or "").strip()
    entries = []
    for rec in index.get("catalog") or []:
        if not isinstance(rec, dict) or not rec.get("id"):
            continue
        if type_filter and rec.get("type") != type_filter:
            continue
        if not platform_ok(rec, platform):
            continue
        entries.append(rec)
    if type_filter:
        entries.sort(key=lambda r: str(r.get("id") or ""))
    else:
        entries.sort(key=lambda r: (str(r.get("type") or ""), str(r.get("id") or "")))
    if args.json:
        emit({
            "mode": "list",
            "type": type_filter,
            "types": known,
            "platform": platform or None,
            "count": len(entries),
            "entries": [{
                "id": r.get("id"),
                "type": r.get("type"),
                "categories": ((r.get("applies_to") or {}).get("categories")
                               if isinstance(r.get("applies_to"), dict) else None) or [],
                "title": r.get("title") or "",
                "file": r.get("file") or "",
            } for r in entries],
        })
    else:
        if not type_filter:
            print(f"可用类型（references/_types.yaml）：{'、'.join(known)}")
        for r in entries:
            print(f"{r.get('id')} | {_categories_text(r)} | {r.get('title') or ''}")
    return 0 if entries else 1


def _add_common(parser):
    parser.add_argument("--root", default=argparse.SUPPRESS, help="仓库根（默认当前仓库）")
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                        help="机器可读输出")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ref_query.py",
        description="references 本地确定性查询（lookup / show / list）",
    )
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="仓库根（默认脚本所在仓库）")
    parser.add_argument("--json", action="store_true", help="机器可读输出")
    sub = parser.add_subparsers(dest="command", required=True)

    lp = sub.add_parser("lookup", help="精确键 + BM25 查询")
    _add_common(lp)
    lp.add_argument("--code", action="append", nargs="+", default=None, metavar="CODE",
                    help="错误码（数字 / 0x / E* 等，可给多个）")
    lp.add_argument("--env", action="append", nargs="+", default=None, metavar="NAME",
                    help="环境变量名（可给多个）")
    lp.add_argument("--cmd", action="append", nargs="+", default=None, metavar="CMD",
                    help="命令 / 工具名 / 子命令（可给多个）")
    lp.add_argument("--component", action="append", nargs="+", default=None, metavar="COMP",
                    help="兼容矩阵组件名或版本（可给多个）")
    lp.add_argument("--q", default=None, help="BM25 自由文本查询")
    lp.add_argument("--platform", default=None, help="平台过滤（含 cross 或未填的保留）")
    lp.add_argument("--type", dest="type_filter", default=None,
                    help="类型过滤，逗号分隔（如 methodology,tool）")
    lp.add_argument("--top", type=int, default=5, help="摘要卡条数（默认 5，仅作用 --q；精确键全量）")
    lp.add_argument("--offset", type=int, default=0, help="--q 结果翻页起点（默认 0）")
    lp.add_argument("--preview-tail", type=int, default=10, metavar="N",
                    help="摘要卡之后速览区条数（默认 10）")

    sp = sub.add_parser("show", help="按 id 读单条全文或指定段")
    _add_common(sp)
    sp.add_argument("ref_id", help="词条 id")
    sp.add_argument("--section", choices=list(SECTION_FIELDS), default=None,
                    help="只输出该段（content.<section>）")

    lsp = sub.add_parser("list", help="按 type 列词条")
    _add_common(lsp)
    lsp.add_argument("--type", dest="type_filter", default=None, help="类型（不传列全部）")
    lsp.add_argument("--platform", default=None, help="平台过滤（含 cross 或未填的保留）")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    root = Path(args.root).resolve() if args.root else DEFAULT_ROOT
    index, err = load_index(root)
    if err:
        return fail(err, 2)
    if args.command == "lookup":
        return cmd_lookup(args, root, index)
    if args.command == "show":
        return cmd_show(args, root, index)
    if args.command == "list":
        return cmd_list(args, root, index)
    return fail(f"未知子命令：{args.command}", 2)


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
