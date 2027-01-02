#!/usr/bin/env python3
# build_index.py —— 生成索引的**两个面**（Tier 2 阶段一）
#
#   knowledge/_index.yaml              总表（机器面）：嵌套 YAML，面板 / 排序器 / 门按字段读它
#   knowledge/_index/<ns>__<cat>.list  读侧视图（人/agent 面）：**一行一条 case** 的文本
#
# 设计决策见 docs/adr/0002-retrieval-no-rag-lightweight-index.md（不上向量检索、索引由生成器产）
# 与 docs/adr/0004-capacity-governance.md（格子容量 + 本文件末尾那节读侧形态与上限口径）：
#   - 两个面都是生成物，提交进 git，随 case 变更一起 diff / 评审
#   - 把"阶段一只加载索引字段"从 prompt 纪律变成结构保证：阶段一 = 读命中 (ns×category)
#     的那一份读侧视图（类分片按 category、ns 分片兜底，均由本脚本生成）
#   - 读侧视图为什么不是 YAML（2026-09-29，EV-2026-160）：阶段一由人/agent 读，YAML 的缩进、
#     引号、字段名、嵌套在百余条规模上要多花三成 token（同一格实测 23449 → 16442），
#     而那些字符对判断没有贡献。信息不丢：字段一一对应，只有 `hash`（只服务新鲜度门）不进读侧；
#     `file` 不进每一行——视图头注给"条目所在目录"，只在路径不统一时才逐行带 `file`
#     （全库有 1 条例外：`knowledge/inference/sglang/` 下没有 category 层）。
#   - 每条 case 记 content hash 在总表里，--check 校验新鲜度（groom 每次跑，可挂 CI）
#
# 一致性门是**覆盖检查**，不是逐字节相同（2026-09-22；起因：并发提交时生成物天天撞）：
#   `--check`     每条 case 的读侧行与总表条目都在、且与 case 内容对得上；
#   `--canonical` 附带「与重新生成一遍逐字节相同」的自检——**不作门**，只在归一化后确认用。
#   为什么门不能是逐字节：生成物随 PR 提交，两个人并发时文件会以「内容齐全、顺序不同」
#   的形态合到一起，那是**对的**；逐字节把它判红，就逼人再跑一遍收尾命令。
#   头注不含数字（条数 / 容量 / 日期）：数字进 git 就会在并发合并时撞行、或漂移成错的数。
#   要数字现算：`python3 scripts/index_counts.py`；要读入成本现算：`scripts/index_read_cost.py`。
#
# 两个面**故意都不配 merge=union**：总表还是嵌套 YAML（行级合并会拼坏），读侧视图虽然已是
# 平铺行、但同一格的并发仍会在总表上撞一次——所以冲突动作没变：重跑本脚本（机械、无判断）。
# 若将来把总表也压成平铺列表，两处才谈得上开 union（见 .gitattributes 的注释）。
#
# 用法：
#   python3 scripts/build_index.py              # 重新生成总表 + 全部读侧视图（改动后跑它，都提交）
#   python3 scripts/build_index.py --check      # 门：覆盖检查（有问题 exit 1，报错给重跑命令）
#   python3 scripts/build_index.py --check --canonical   # 附带逐字节自检（归一化后确认用）
#
# 依赖：PyYAML（pip install pyyaml）。_archive/ 下的退休 case 不进活跃索引
# （复活检查由 groom 直接读目录完成）。

import argparse
import hashlib
import re
import sys
from pathlib import Path

import _domains
from _entry import category_dir_of, iter_case_docs, iter_case_files, namespace_of
from _lexical import tokens_of
from _stdio import write_text_lf
import score_entries
from _cli import main_entry

try:
    import yaml
    from _yaml import load_file  # 解析后端单一事实源（快路径见 _yaml.py）
except ImportError:
    sys.exit("需要 PyYAML：pip install pyyaml")

# 容量阈值**不在这里**：本文件只产数据（条数在这里，读入成本在 index_read_cost.py），
# 阈值是治理政策，住在 `metrics/gates.yaml`（一处），体检脚本据此判越界并给动作。
# 为什么把这两个常数删掉（2026-09-29）：它们曾是"按条数拆格"的政策来源，而实测每条成本
# 是估算的 3.6 倍——政策与量放在同一个文件里，改一个忘另一个时无人发现。


def case_hash(path: Path) -> str:
    # 归一 CRLF 后再哈希：本哈希**按字节**算，而 Windows 上文件可能被写成 CRLF。
    # 不归一的话，Windows 重建索引并提交后，Linux CI 检出的是 LF → 哈希对不上 →
    # `--check` 判 STALE（红），而失败信息只说"过期"，看不出是行尾所致。
    # LF 文件归一后不变，故对已有索引是无操作。
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:12]


# 签名面字面量（EV-2026-111）：从 quickly_check 的 expected 正则里挑**纯字面量**分支放进行内，
# 让阶段一能在不读 case 本体的情况下按"报错原文命中"排序（此前行内只有 score，排序只能按分数，
# 而实测 score 与相关性无关：25 条 fixture 上 top3 只有 5/25）。
_SIG_RE = re.compile(r"^[\w.\- ]{5,32}$")


def sig_literals(case) -> list:
    """quickly_check.expected 的字面量分支 → 去重、上限 6 条。

    只收纯字面量（字母/数字/下划线/点/连字符/空格，5~32 字符）：带正则元字符的分支
    （`\\(\\d+\\)`、`.*`）在输入里匹配不到字面量，放进行里只是噪音。取不到就返回空。
    """
    out = []
    for group in (case.get("quickly_check") or {}).values():
        exp = str((group or {}).get("expected") or "")
        if not exp.startswith("regex:"):
            continue
        for alt in exp[len("regex:"):].split("|"):
            alt = alt.strip()
            if _SIG_RE.match(alt) and alt not in out:
                out.append(alt)
    return out[:6]


def _range_str(v) -> str:
    """range / cann / hdk 这类取值 → 可读串。**字符串要原样用，不能逐字符 join**。

    为什么要防（2026-09-29 实测）：schema 期望这几项是列表，但库里有一条 case 把 `cann` 写成了
    字符串 `"<9.1.0.beta2"`——`",".join("<9.1.0.beta2")` 会把它拆成
    `<,9,.,1,.,0,.,b,e,t,a,2` 写进索引行，软匹配时读的人只会看到一串乱码。
    这里只让**渲染**健壮；那条 case 的字段类型属 compat 面（高风险），不在本次改动里改。
    """
    if isinstance(v, str):
        return v.strip()
    return ",".join(str(x) for x in (v or []))


def compat_summary(compat) -> str:
    """compat 列表压成一行可 grep 的概要："fw A >=1.0,<2.0; fw B >=3.0 (cann:>=8.0)" """
    if not compat:
        return ""
    parts = []
    for c in compat:
        fw = c.get("framework", "?")
        rng = _range_str(c.get("ranges"))
        extra = []
        if c.get("cann"):
            extra.append("cann:" + _range_str(c["cann"]))
        if c.get("hdk"):
            extra.append("hdk:" + _range_str(c["hdk"]))
        s = f"{fw} {rng}".strip()
        if extra:
            s += " (" + "; ".join(extra) + ")"
        parts.append(s)
    return "; ".join(parts)


def quickly_check_summary(qc) -> dict:
    """只保留阶段一过滤所需字段：command_template + expected（rank_selector 等细节留在全量 body）"""
    out = {}
    for key in ("primary", "fallback"):
        block = (qc or {}).get(key)
        if not block:
            continue
        out[key] = {
            "command": block.get("command_template", ""),
            "expected": block.get("expected", ""),
        }
    return out


def _collect_domain_rows(root, path, rel, doc, ns, domain_name, domains, namespaces):
    """非默认域的条目 → 索引行。

    与软件 case 的差别只有两处：索引轴（`category`）的取值集与索引字段的来源（`index_projection`）
    都来自域声明。生成端不写死 `signature` / `family` 这类字段名，换一个同形态的域只改声明。
    """
    schema = _domains.load_entry_schema(root, _domains.lookup(domains, domain_name))
    values = (schema.get("category") or {}).get("values") or []
    projection = schema.get("index_projection") or {}

    def mapped(paths):
        out = []
        for path_expr in paths or []:
            value = _domains.resolve_path(case, doc, path_expr)
            if isinstance(value, list):
                out.extend(str(v) for v in value if v)
            elif value:
                out.append(str(value))
        return out

    for case in doc.get("cases", []):
        category = case.get("category", "")
        if values and category not in values:
            raise ValueError(
                f"{path}: 条目 {case.get('id', '?')} category {category!r} 非法"
                f"（{domain_name} 声明的取值：{values}）"
            )
        if case.get("verified") is not True:
            continue              # 未验证条目不进视图：不判归属、不查表
        title = case.get("title", "") or ""
        symptoms = _domains.resolve_path(case, doc, projection.get("symptoms") or "symptoms") or []
        if not isinstance(symptoms, list):
            symptoms = [symptoms]
        row = {
            "id": case.get("id", ""),
            "title": title[:160] + ("…" if len(title) > 160 else ""),
            "category": category,
            "tags": mapped(projection.get("tags")),
            "compat": "",
            "confidence": {"score": None},
            "symptoms": [(str(s)[:120] + ("…" if len(str(s)) > 120 else "")) for s in symptoms[:1]],
            "sig": mapped(projection.get("sig")),
            "tok": sorted(tokens_of(title + " " + " ".join(str(x) for x in symptoms)))[:12],
            "platforms": [str(p) for p in (case.get("platforms") or [])],
            "file": (Path("knowledge") / rel).as_posix(),
            "hash": case_hash(path),
        }
        namespaces.setdefault(ns, {}).setdefault(category, []).append(row)


def derived_views(ns, domains) -> dict:
    """非默认域的代际视图：按条目的 `platforms` 派生，不进 `_index.yaml`（总表仍一条条目一行）。"""
    default = _domains.default_domain(domains)
    out = {}
    for d in domains:
        name = str(d.get("name") or "")
        if not name or name == default:
            continue
        by_gen = {}
        for cat, rows in (ns.get(name) or {}).items():
            for row in rows:
                for platform in row.get("platforms") or []:
                    gen = str(platform).split("-")[0].strip().lower()
                    if gen:
                        by_gen.setdefault(gen, {}).setdefault(cat, []).append(row)
        for gen, gcells in sorted(by_gen.items()):
            out[f"{name}__{gen}"] = gcells
            for cat, rows in gcells.items():
                out[f"{name}__{gen}__{cat}"] = {cat: rows}
    return out


def collect(root: Path, scores=None):
    """扫 knowledge/**/*.yaml → {namespace: {category: [索引条目, ...]}}
    ADR-0004：目录按 (framework × category) 分层；索引按格子分组，
    格子是阶段一实际被扫的单元，cap 语义精确到格子。

    `scores` 是 `scripts/score_entries.py` 算出来的 {case_id: {score, source, ...}}。
    **分数不再从案例文件读**：案例只为内容层的决定而改，不因观测而改；分数是记录计数与冷启动
    先验的派生值，只存在索引生成物里（`docs/mechanism/diagnosis-observability.md` 3.4）。
    """
    namespaces = {}
    if scores is None:
        import score_entries
        scores = score_entries.compute(root)["cases"]
    domains = _domains.load_registry(root)
    default = _domains.default_domain(domains)
    prefixes = _domains.root_prefixes(domains)
    # 只有非默认域的根会改变命名空间折叠；默认域的三个根（training / inference / common）
    # 仍按原规则折进 ns。
    domain_roots = tuple(head for head, name in prefixes.items() if name != default)
    for path, rel, doc in iter_case_docs(root):
        # 命名空间折叠规则只在 _entry 一处；这里只消费结果。
        ns = namespace_of(rel, domain_roots)
        domain_name = _domains.domain_of(rel, prefixes)
        if domain_name and domain_name != default:
            # 非默认域：索引轴取值由域声明给出，未验证的条目不进视图。
            _collect_domain_rows(root, path, rel, doc, ns, domain_name, domains, namespaces)
            continue
        for case in doc.get("cases", []):
            category = case.get("category", "")
            # 三分类强制（废弃 other）：非法 category 直接红——路由层依赖 category 分发，
            # other 会变成不可达格子（2026-08 重分类 5 条 other 的教训）
            if category not in CATEGORIES:
                raise ValueError(
                    f"{path}: case {case.get('id', '?')} category {category!r} 非法"
                    "（三分类强制：interrupt / precision / performance，无 other）"
                )
            namespaces.setdefault(ns, {}).setdefault(category, []).append({
                "id": case.get("id", ""),
                # F5 行宽压缩（EV-2026-030）：title 截 160、platforms 移除、tags 截 6
                "title": (case.get("title", "")[:160] + ("…" if len(case.get("title", "") or "") > 160 else "")),
                "category": category,
                "tags": (case.get("tags") or [])[:6],
                "compat": compat_summary(case.get("compat")),
                "confidence": {
                    # ADR-0004 要求索引行保留 `confidence` 这个键（读侧契约不改）；
                    # 但它的**来源**换了：过去读案例本体的 `confidence.score`（由 agent 判断重算），
                    # 现在读 score_entries 由「记录计数 + 冷启动先验（verification ×
                    # investigation_quality）+ 可选 score_override」算出的分数。
                    # 案例文件因此不再有 confidence 块：观测不再改知识条目。
                    "score": (scores.get(case.get("id", "")) or {}).get("score"),
                },
                # F2 行瘦身（EV-2026-023）：索引只留 symptoms 首条摘要（~120 字）作阶段一
                # 过滤；完整 symptoms/quickly_check 移 case 本体，阶段二加载候选后验证。
                "symptoms": [
                    (s[:120] + ("…" if len(s) > 120 else ""))
                    for s in (case.get("symptoms") or [])[:1]
                ],
                # EV-2026-111：签名面字面量 + token 集合入行——阶段一按"报错原文命中 → token 交集
                # → score"排序的唯一依据。实测（25 条 fixture）：只有 score 时 top3=5；只加 sig=10；
                # sig+tok=13（中位名次 20 → 3）。tok 取全部症状的 token（上限 12），因为判别信号
                # 常只在第二条症状里，而 symptoms 摘要只留首条 120 字（实测后者会漏掉一半信号）。
                "sig": sig_literals(case),
                "tok": sorted(tokens_of(
                    str(case.get("title", "")) + " "
                    + " ".join(str(x) for x in (case.get("symptoms") or []))
                ))[:12],
                "file": (Path("knowledge") / rel).as_posix(),
                "hash": case_hash(path),
            })
    return namespaces


def shard_slug(ns: str) -> str:
    """namespace → 读侧视图的文件名（/ → __，避免目录层级）。扩展名是 `.list`：**它不是 YAML**。"""
    return ns.replace("/", "__") + ".list"


SHARD_SUFFIX = ".list"
LEGACY_SHARD_SUFFIX = ".yaml"      # 2026-09-29 前的分片扩展名（读侧换成文本行后回收）


def shard_path(root: Path, ns: str) -> Path:
    return root / "knowledge" / "_index" / shard_slug(ns)


# ---------------------------------------------------------------------------
# 读侧视图（阶段一实际读的那份）——一行一条 case
# ---------------------------------------------------------------------------
# 字段与总表行一一对应，缺省字段整段省略（省行宽）；`category` 只在 ns 兜底分片里才有区分度，
# 但两个面共用同一套投影，冗余三个 token 换"一处定义"。`file` 与 `hash` 不进读侧：
# 前者可由 id 推出（`knowledge/<ns>/<category>/<id>.yaml`，全库实测零例外），后者只服务新鲜度门。
READ_FIELDS = ("id", "category", "title", "symptoms", "sig", "tok", "compat", "tags", "score")
# 只在"这一份视图的条目路径不统一"时才出现的字段（正常情况由头注给目录，见 view_dir）
OPTIONAL_FIELDS = ("file", "platforms")
SEP = " | "


def _cell(v) -> str:
    """值 → 单行、且不含行内分隔符的字符串。

    `|` 折成 `¦`：它同时是字段分隔符，出现在值里会把一行切成两截（解析回来就错了）。
    换行折成空格：一行一条是硬约束（grep 命中即整条）。
    """
    return " ".join(str(v or "").split()).replace("|", "¦")


def _trunc(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n] + "…"


def _dir_of(row) -> str:
    """一条 case 所在目录（从 `file` 取，去掉文件名）。"""
    return "/".join(str(row.get("file", "")).split("/")[:-1])


def view_dir(rows) -> str:
    """这一份视图里条目所在目录：唯一 → 返回它；不唯一 → 空串（那就逐行带 `file`）。

    为什么不让读者按"`knowledge/<ns>/<category>/<id>.yaml`"自己推（独立预核 2026-09-29 抓的）：
    全库有 1 条例外——`knowledge/inference/sglang/` 下没有 category 层，那条 case 的路径推不出来。
    由头注给一次目录（每份文件 ~15 token），比每行带 `file`（~17 token/行）省得多，也不依赖
    "id 一定等于文件名"这个**约定**（仓里没有校验器钉它）。
    """
    dirs = {_dir_of(r) for r in rows}
    return dirs.pop() if len(dirs) == 1 else ""


def compact_line(row, with_file: bool = False) -> str:
    """一条 case 的索引行 → 读侧视图的一行（`字段: 值`，按 READ_FIELDS 顺序）。

    截断口径与总表行一致（title 160、症状首条 120，见 collect()）：两个面读同一批字段，
    只是排版不同——读侧的判断证据（`sig` 报错字面量、`tok` 关键词、`tags`、`compat`）一个不少。
    `with_file=True` 时才带 `file`（只有"该视图条目路径不统一"时用，见 view_dir）。
    """
    score = (row.get("confidence") or {}).get("score")
    fields = [
        ("id", _cell(row.get("id"))),
        ("category", _cell(row.get("category"))),
        ("title", _trunc(_cell(row.get("title")), 160)),
        ("symptoms", _trunc(_cell((row.get("symptoms") or [""])[0]), 120)),
        ("sig", _cell("; ".join(map(str, row.get("sig") or [])))),
        ("tok", _cell("; ".join(map(str, row.get("tok") or [])))),
        ("compat", _cell(row.get("compat"))),
        ("tags", _cell("; ".join(map(str, row.get("tags") or [])))),
        ("score", "" if score is None else str(score)),
        ("platforms", _cell("; ".join(map(str, row.get("platforms") or [])))),
        ("file", _cell(row.get("file")) if with_file else ""),
    ]
    return SEP.join(f"{k}: {v}" for k, v in fields if v)


def parse_read_line(line: str) -> dict:
    """读侧视图的一行 → {字段: 值}（缺省字段不在结果里）。

    只认「关键词: 值」按首冒号切分：值里的 `|` 在生成时已折成 `¦`，所以字段一定是 SEP 切出来的；
    值里自带冒号（标题、报错原文都可能有）也不影响——切的是每段的第一个 `: `。
    只解析 READ_FIELDS + OPTIONAL_FIELDS 里的键，别的段落静默跳过（手改进来的杂质不该被当成字段）。
    """
    out = {}
    for part in line.split(SEP):
        k, sep, v = part.partition(": ")
        if sep and k in READ_FIELDS + OPTIONAL_FIELDS:
            out[k] = v
    return out


def render_shard(ns, cells) -> str:
    # 类分片（ns 含 "__"）与 ns 分片共用本渲染；头注区分加载语义：
    # category 已定 → diagnose 只读类分片（F4 EV-2026-025）；category 未定/缺失 → 回退 ns 分片（F1 EV-2026-022）
    is_cat = "__" in ns
    proto = (
        "# 阶段一加载协议（F1 EV-2026-022 + F4 EV-2026-025）：category 已定时 diagnose 只读命中"
        " (namespace×category) 的类分片，不读整库总表。"
        if is_cat
        else "# 阶段一加载协议（F1 EV-2026-022）：category 未定 / 类分片缺失时 diagnose 回退读本"
        " namespace 分片，不读整库总表。"
    )
    rows = [r for cat in cells for r in cells[cat]]
    d = view_dir(rows)
    header = "\n".join([
        "# GENERATED FILE —— 阶段一读侧视图（一行一条 case），不要手改。",
        "# 由 scripts/build_index.py 生成、随 PR 提交；字段顺序：" + " / ".join(READ_FIELDS),
        "# 为什么不是 YAML：这份东西由人/agent 读，缩进/引号/字段名/嵌套要多花三成 token（同信息）。",
        (f"# 条目所在目录：{d}/（阶段二按它定位 case 本体）" if d else
         "# 本视图条目路径不统一：每行都带 file 字段（阶段二按它定位 case 本体）"),
        "# hash 不在读侧（只服务新鲜度门，在总表里）。",
        "# 软匹配照旧：compat 不符或无法比较只当线索、不排除（不算命中、不给 fix）；sig 是报错字面量（逐字命中即强候选）、tok 是关键词。",
        "# 本文件**故意没配 merge=union**：同一格并发仍会在总表上撞一次——重跑 `python3 scripts/build_index.py`。",
        proto,
        "# 本分片：" + ns,
        "",
    ])
    lines = [compact_line(r, with_file=(not d or _dir_of(r) != d)) for r in rows]
    return header + "\n".join(lines) + ("\n" if lines else "")


def shard_dirty(root: Path, ns, cells) -> list:
    """返回过期/缺失分片（[] = 新鲜）。"""
    p = shard_path(root, ns)
    if not p.exists():
        return [(ns, "(分片缺失)")]
    if p.read_text(encoding="utf-8") != render_shard(ns, cells):
        return [(ns, "(分片过期)")]
    return []



def render(namespaces, score_source: str = "records") -> str:
    header = "\n".join([
        "# GENERATED FILE —— 由 scripts/build_index.py 生成，不要手改。",
        "# 随 PR 提交。本文件**故意没配 merge=union**（嵌套结构做行级合并会拼坏 YAML，见 .gitattributes）：",
        "# 两人在同一格并发会撞一次，解决动作是重跑 `python3 scripts/build_index.py`（机械、无判断）。",
        "# 阶段一加载协议：本文件是总表（兜底 + 跨库比对）；diagnose 只读命中的最小分片",
        "# （knowledge/_index/<ns>__<category>.list；category 未定回退 <ns>.list），候选 ≤5 过滤后",
        "# 按 file 字段定位做阶段二全量加载。",
        "# 本文件**不写数字**（条数 / 容量 / 日期）：数字一进 git，两人并发合并时要么撞同一行、",
        "# 要么漂移成错的数。要看数字就现算：`python3 scripts/index_counts.py`",
        "# （容量治理的格子口径见该脚本与 docs/adr/0004）。",
        "# 一致性门是**覆盖检查**（每条 case 的索引行都在、且与 case 内容对得上），不是逐字节相同——",
        "# 逐字节的门会把「两边各加一条、顺序与重新生成不同」的、内容正确的文件判红。要归一化就重跑一次生成器。",
        "# `--canonical` 是那个「重跑后应当逐字节相同」的自检，供收尾/排查用，不作门。",
        "# 分数的来源（score_entries.py：记录计数 + 冷启动先验 + 可选 score_override）："
        + SCORE_SOURCE_NOTE.get(score_source, score_source),
        "",
    ])
    body = yaml.safe_dump(
        {"namespaces": {k: namespaces[k] for k in sorted(namespaces)}},
        allow_unicode=True, sort_keys=False, default_flow_style=False, width=100,
    )
    return header + body


def stale_entries(root: Path, namespaces):
    """兼容薄壳：只取 hash 层的过期（[(ns, id, file)]）。新代码用 coverage_problems。"""
    problems = coverage_problems(root, namespaces)
    if problems is None:
        return None
    out = []
    for p in problems:
        if "过期" in p or "库里没有" in p or "不可读" in p:
            out.append(("-", p.split("：", 1)[-1].split("（")[0], p))
    return out


def shard_rows(root: Path):
    """已提交的读侧视图 → ({文件名: {case id: 行原文}}, broken)。

    比对单位是**整行原文**（不是解析出来的字段）：门要问的是"这一行是不是生成器会写的那一行"。
    **按文件分开存**：同一 id 会在两份视图里出现（类视图 + ns 兜底视图），而两边的行**故意可以不同**
    （路径是否统一决定带不带 `file`），所以"跨文件行必须一致"不再是有效的判据——每个文件各自对账
    （见 coverage_problems）。
    broken 收集三类"不能挑一份信"的情况：① 有 git 冲突标记；② 旧形态（`.yaml`）分片没回收；
    ③ 某一行解析不出 id。
    """
    by_file, broken = {}, []
    shard_dir = root / "knowledge" / "_index"
    for legacy in sorted(shard_dir.glob(f"*{LEGACY_SHARD_SUFFIX}")):
        broken.append(f"{legacy.name}: 旧形态分片（读侧视图现在是 `.list` 文本行）——"
                      "重跑 `python3 scripts/build_index.py` 回收")
    for p in sorted(shard_dir.glob(f"*{SHARD_SUFFIX}")):
        raw = p.read_text(encoding="utf-8")
        if any(m in raw for m in ("<<<<<<<", ">>>>>>>")):
            broken.append(f"{p.name}: 有 git 冲突标记——重跑 `python3 scripts/build_index.py`（生成物，不必手判留哪份）")
            continue
        rows = {}
        for line in raw.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            cid = parse_read_line(line).get("id")
            if not cid:
                broken.append(f"{p.name}: 有一行解析不出 id（读侧视图是 `字段: 值 | …`）——"
                              f"重跑 `python3 scripts/build_index.py`：{line[:60]}")
                continue
            rows[cid] = line
        by_file[p.name] = rows
    return by_file, broken


def shard_lines(root: Path):
    """兼容薄壳：把按文件的行合成 {id: 行原文}（测试与既有调用用它；跨文件不一致不报）。"""
    by_file, broken = shard_rows(root)
    merged = {}
    for rows in by_file.values():
        merged.update(rows)
    return merged, broken


def duplicate_ids(root: Path):
    """(文件名, id, 次数)：同一条 case 在一个索引文件里出现多次。

    为什么单列：行级合并/重复 rebase 会把同一段**原样保留两份**（内容完全相同 → git 不报冲突，
    行比对也一致），只按 id 建字典的话第二份被静静吃掉——文件里那条重复就一直留着。
    两个面的记法不同：总表是 YAML 缩进条目（`- id: X`），读侧视图是 `id: X | …` 打头的行。
    """
    out = []
    shard_dir = root / "knowledge" / "_index"
    files = [root / "knowledge" / "_index.yaml"] + sorted(shard_dir.glob(f"*{SHARD_SUFFIX}"))
    for p in files:
        if not p.exists():
            continue
        seen = {}
        try:
            text = p.read_text(encoding="utf-8")
        except Exception:
            continue
        if p.suffix == SHARD_SUFFIX:
            for line in text.splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    cid = parse_read_line(line).get("id")
                    if cid:
                        seen[cid] = seen.get(cid, 0) + 1
        else:
            # 条目是缩进的（总表里还多一层），所以不能用 ^- id:
            for cid in re.findall(r"^\s*- id:\s*(\S+)", text, re.M):
                seen[cid] = seen.get(cid, 0) + 1
        for cid, n in sorted(seen.items()):
            if n > 1:
                out.append((p.name, cid, n))
    return out


def library_id_problems(root: Path):
    """条目 id 的唯一性，以及「案例文件名 = id」——记录层的地基判据。

    为什么值得一道门：记录用条目**自己的 `id`** 建键，不取文件名——先验侧两者常不一致
    （实测如此，所以记录带 `kind` 区分 case / ref），案例侧目前一致但没有门保证。撞车或错位的
    后果都不是报错而是**静默合并**：两条条目在记录与面板排行里合成一条；文件名与 id 不一致时，
    按文件名推出来的路径（阶段二定位用的那个约定）会落空。

    先验侧只查唯一性，不查文件名与 id 是否相同：那边的文件名是给人读的英文短语，id 另有一套
    历史命名，两者不一致是现状而不是缺陷。
    """
    problems = []
    seen = {}
    for path, rel in iter_case_files(root, include_archive=True):
        display = Path("knowledge") / rel
        try:
            doc = load_file(path) or {}
        except yaml.YAMLError as e:
            problems.append(f"{display}: 解析失败（{e}）")
            continue
        for c in (doc.get("cases") or []):
            cid = c.get("id")
            if not cid:
                problems.append(f"{display}: case 缺 id")
                continue
            if cid != path.stem:
                problems.append(f"{display}: 文件名 {path.stem!r} 与 case id {cid!r} 不一致"
                                "（记录按 id 建键，按文件名推不出这条的路径）")
            if cid in seen:
                problems.append(f"案例 id 重复：{cid!r} 同时出现在 {seen[cid]} 与 {display}")
            else:
                seen[cid] = display
    rdir = root / "references"
    rseen = {}
    for f in sorted(rdir.rglob("*.yaml")) if rdir.is_dir() else []:
        if f.name.startswith("_"):
            continue
        try:
            doc = load_file(f) or {}
        except yaml.YAMLError:
            continue
        if not (isinstance(doc, dict) and doc.get("id")):
            continue
        rid = str(doc["id"])
        if rid in rseen:
            problems.append(f"先验 id 重复：{rid!r} 同时出现在 {rseen[rid]} 与 {f.relative_to(root)}")
        else:
            rseen[rid] = f.relative_to(root)
    overlap = sorted(set(seen) & set(rseen))
    if overlap:
        problems.append(f"案例与先验的 id 撞车：{overlap}（记录按 kind 区分，但面板按 id 索引）")
    return problems


def header_problems(root: Path, score_source: str):
    """总表头注里的「分数来源」那一行要与本次重建一致。

    为什么它该进 `--check`：覆盖检查只比条目，不比头注；而头注那行是**唯一**告诉读者
    「这一次的分是记录算的还是先验值」的地方。它错了不会让任何数变错，只会让读者按错强度
    读分数——正是这类"只影响解读、不影响数据"的字段最容易烂掉（`--canonical` 能看出来，
    但它不作门，CI 不跑）。
    """
    out = root / "knowledge" / "_index.yaml"
    if not out.exists():
        return []
    want = SCORE_SOURCE_NOTE.get(score_source, score_source)
    try:
        head = out.read_text(encoding="utf-8").split("namespaces:", 1)[0]
    except OSError:
        return []
    for line in head.splitlines():
        if line.startswith("# 分数的来源"):
            return [] if line.rstrip().endswith(want) else [
                f"knowledge/_index.yaml: 头注的分数来源与本次重建不一致（应为「{want}」）"
                "——重跑 `python3 scripts/build_index.py`"]
    return ["knowledge/_index.yaml: 头注缺「分数的来源」一行——重跑 `python3 scripts/build_index.py`"]


CATEGORIES = ("interrupt", "precision", "performance")

#: 索引头注里那句「这一次的分数是从哪来的」。写的是**模式**不是数字：生成物里不写数字
#: （条数会漂移、并在并发合并时撞行），要看数字现算 `python3 scripts/score_entries.py`。
#: 为什么必须披露：记录缺失时分数退回冷启动先验，读的人若不知道，会把「先验分」当成
#: 「按现场表现算出来的分」——那是两种不同强度的证据（体检器 `metrics_health.py` 同时报出这一项）。
#: 小样本保护也要披露：有效反馈不足 `MIN_FEEDBACK_FOR_RANKING` 条的条目，排序分同样停在先验
#: （原始后验分在 `score_entries.py --json` 的 `raw_posterior` 里）。门槛值取自算分脚本，
#: 不在这里另写一份——改门槛时头注跟着改。
SCORE_SOURCE_NOTE = {
    "records": f"达到 {score_entries.MIN_FEEDBACK_FOR_RANKING} 条有效反馈的条目按记录计数算，"
               f"其余条目停在冷启动先验",
    "prior": f"本次没有条目达到 {score_entries.MIN_FEEDBACK_FOR_RANKING} 条有效反馈，"
             f"全部分数都是冷启动先验值（体检器会报出这一项）",
    "records+prior": f"部分条目达到 {score_entries.MIN_FEEDBACK_FOR_RANKING} 条有效反馈并按记录计数算，"
                      f"其余条目停在冷启动先验（体检器会报出这一项）",
    "mixed": f"记录、先验与人工覆盖三种来源并存（体检器会报出这一项）",
}


def dir_category_problems(root: Path):
    """目录说一个性质、case 字段说另一个性质 → 报。

    为什么值得一道门：`collect()` 的 namespace 从**目录**取、category 从**字段**取。于是一条放在
    `interrupt/` 目录里却写着 `category: precision` 的 case 会静默落进 precision 格子——索引自洽、
    实体也合法，只有**按目录找**的时候错位（人翻目录、以及将来按目录切子族时）。没有任何别的
    信号会报这件事：`--check` 只比对索引与字段、`verify_case_draft.py` 只看字段取值。

    **作用域边界**（别读成"目录层的性质一律管得住"）：只判"目录里表达性质的那一层"，即
    `common/<性质>/` 与 `<负载类型>/<框架>/<性质>/`。`knowledge/<负载类型>/<框架>/platforms/**`
    这一支整体不受本门约束——`collect()` 在那里也不把 `platforms` 当性质层（ns 会把这一层一起
    收进去），门与索引口径一致地不管它。当前库里没有这种形态，且平台背景文档已废弃；写在这里是
    为了下一个改这道门的人知道边界在哪，而不是以为漏了。
    """
    problems = []
    domains = _domains.load_registry(root)
    default = _domains.default_domain(domains)
    prefixes = _domains.root_prefixes(domains)
    domain_roots = tuple(head for head, name in prefixes.items() if name != default)
    domain_axes = {}
    for d in domains:
        if d.get("name") == default:
            continue
        schema = _domains.load_entry_schema(root, d)
        domain_axes[str(d.get("name"))] = set((schema.get("category") or {}).get("values") or [])
    for path, rel in iter_case_files(root):
        domain_name = _domains.domain_of(rel, prefixes)
        if domain_name and domain_name != default:
            parts = Path(rel).parts
            axes = domain_axes.get(domain_name) or set()
            want = parts[1] if len(parts) >= 3 and parts[1] in axes else ""
        else:
            want = category_dir_of(rel, CATEGORIES, domain_roots)
        if not want:
            continue
        try:
            doc = load_file(path) or {}
        except Exception as e:
            problems.append(f"{path.name}: YAML 读不动（{type(e).__name__}: {str(e)[:60]}）")
            continue
        for case in doc.get("cases", []) or []:
            got = case.get("category")
            if got != want:
                problems.append(
                    f"knowledge/{rel.as_posix()}：case {case.get('id', '?')} 的 category={got!r}"
                    f" 与所在目录 {want}/ 不一致——目录是「按目录找」与子族拆分的依据，"
                    f"改字段或挪文件（两者对齐后才重建索引）"
                )
    return problems


def _rows_of(path: Path):
    """一个索引文件里的 {case id: 索引行}（总表与分片同构）。读不动就抛——调用侧给可执行的话。"""
    doc = load_file(path) or {}
    rows = {}
    for cells in (doc.get("namespaces") or {}).values():
        for cases in cells.values():
            for c in cases or []:
                if isinstance(c, dict) and c.get("id"):
                    rows[c["id"]] = c
    return rows


def coverage_problems(root: Path, namespaces):
    """**覆盖检查**（这是门）：每份读侧视图与总表是否都收全了 case，且与 case 内容对得上。

    为什么门不是"逐字节和重建结果相同"：合并后文件的**内容是对的**（两边各加的条目都在），
    只是条目顺序可能与「重新生成一遍」不同——两个面都**故意没配 merge=union**，重跑之前的合并结果
    就是"内容对、顺序不标准"。逐字节的门会把那种正确的文件判红，白付一次收尾成本。

    **三个面都要对账**（独立预核 2026-09-29 指出"只在别处找得到就算过"是个洞）：
      ① 每一格自己的那份视图里必须有它自己的条目，且**行原文与生成器一致**；
      ② ns 兜底视图（category 未定时读的那份）里也必须都有；
      ③ 总表比 content hash——"只改了不参与索引的字段"（fix / severity / root_cause）在读侧行上
         看不出来，靠它兜住。
    """
    shard_dir = root / "knowledge" / "_index"
    if not shard_dir.is_dir():
        return None
    problems = []
    by_file, broken = shard_rows(root)
    problems += broken
    for name, cid, n in duplicate_ids(root):
        problems.append(f"{name} 里 {cid} 出现 {n} 次（重复条目）——重跑 `python3 scripts/build_index.py`")
    expected, cell_dir = {}, {}
    for ns, cells in namespaces.items():
        for cat, cases in cells.items():
            cell_dir[(ns, cat)] = view_dir(cases)          # 该格条目路径是否统一（决定要不要逐行带 file）
            for c in cases:
                expected[c["id"]] = (ns, cat, c)
    # ① 类视图：条目在、行对得上
    for cid, (ns_name, cat, c) in sorted(expected.items()):
        fname = shard_slug(f"{ns_name}__{cat}")
        rows = by_file.get(fname)
        if rows is None:
            continue                      # 文件缺失已由下面的"文件在场"一条覆盖
        got = rows.get(cid)
        if got is None:
            problems.append(f"{fname} 里缺 {cid}（{c['file']}）——跑 `python3 scripts/build_index.py`")
        else:
            d = cell_dir[(ns_name, cat)]
            want = compact_line(c, with_file=(not d or _dir_of(c) != d))
            if got != want:
                problems.append(f"{fname} 里 {cid} 这一行与 case 内容对不上"
                                f"——case 改了没重建、或行被手改过？跑 `python3 scripts/build_index.py`")
    # ② ns 兜底视图：条目在（行可能因路径统一性而与类视图不同，故只查在不在）
    for ns_name in sorted(namespaces):
        rows = by_file.get(shard_slug(ns_name))
        if rows is None:
            continue
        for cat in sorted(namespaces[ns_name]):
            for c in namespaces[ns_name][cat]:
                if c["id"] not in rows:
                    problems.append(f"{shard_slug(ns_name)}（ns 兜底视图，category 未定时读它）里缺 {c['id']}"
                                    f"——跑 `python3 scripts/build_index.py`")
    # ③ 多余的条目：任何视图里有、库里没有
    seen_ids = set()
    for name, rows in sorted(by_file.items()):
        for cid in rows:
            seen_ids.add(cid)
            if cid not in expected:
                problems.append(f"{name} 里有、库里没有：{cid}——case 被删/移走了没重建，跑 `python3 scripts/build_index.py`")
    # 代际视图：由 platforms 派生，行内容与基础行一致；这里核对在场与行原文
    derived = derived_views(namespaces, _domains.load_registry(root))
    for key, cells in derived.items():
        rows = by_file.get(shard_slug(key))
        if rows is None:
            continue
        # 派生视图按整份 payload 决定是否逐行带 file（与 render_shard 一致）；按格判会在
        # 同代际跨层（如 hardware__a2 同时有 board 与 server）时误报行不一致。
        all_cases = [c for cases in cells.values() for c in cases]
        d = view_dir(all_cases)
        for cat, cases in cells.items():
            for c in cases:
                got = rows.get(c["id"])
                if got is None:
                    problems.append(f"{shard_slug(key)} 里缺 {c['id']}——跑 `python3 scripts/build_index.py`")
                    continue
                want = compact_line(c, with_file=(not d or _dir_of(c) != d))
                if got != want:
                    problems.append(f"{shard_slug(key)} 里 {c['id']} 这一行与 case 内容对不上"
                                    "——重跑 `python3 scripts/build_index.py`")
    # 文件本身的在场与回收：少一份 = 阶段一在某条路径上读不到（退化），多一份 = 退休格子没清
    want_files = set()
    for ns_name, cells in namespaces.items():
        want_files.add(shard_slug(ns_name))
        want_files.update(shard_slug(f"{ns_name}__{cat}") for cat in cells)
    want_files.update(shard_slug(key) for key in derived)
    have_files = {p.name for p in shard_dir.glob(f"*{SHARD_SUFFIX}")}
    for name in sorted(want_files - have_files):
        problems.append(f"读侧视图缺失：knowledge/_index/{name}——跑 `python3 scripts/build_index.py`")
    for name in sorted(have_files - want_files):
        problems.append(f"多余的读侧视图（格子已不存在）：knowledge/_index/{name}——跑 `python3 scripts/build_index.py` 回收")
    legacy = sorted(p.name for p in shard_dir.glob(f"*{LEGACY_SHARD_SUFFIX}"))
    if legacy:
        problems.append(f"旧形态分片未回收：{', '.join(legacy)}——跑 `python3 scripts/build_index.py`")

    master = root / "knowledge" / "_index.yaml"
    if not master.exists():
        problems.append("总表不存在（knowledge/_index.yaml）——跑 `python3 scripts/build_index.py`")
    else:
        try:
            mrows = _rows_of(master)
        except Exception as e:
            problems.append(f"总表 YAML 读不动（{type(e).__name__}：{str(e)[:80]}）——"
                            "多半是合并把嵌套结构拼坏了，重跑 `python3 scripts/build_index.py` 归一化")
            mrows = {}
        for cid, (_ns, _cat, want) in sorted(expected.items()):
            got = mrows.get(cid)
            if got is None:
                problems.append(f"总表缺条目：{cid}——跑 `python3 scripts/build_index.py`")
            elif got.get("hash") != want["hash"] or got != want:
                problems.append(f"总表条目与 case 内容不一致（含 hash）：{cid}——重跑 `python3 scripts/build_index.py`")
        for cid in sorted(set(mrows) - set(expected)):
            problems.append(f"总表里有、库里没有：{cid}——重跑 `python3 scripts/build_index.py`")
    return problems


def canonical_dirty(root: Path, namespaces, score_source: str = "records"):
    """逐字节自检（`--canonical`，不作门）：分片与总表是否与"重新生成一遍"完全相同。

    用途是收尾/排查——union 合并后文件通常是"内容对、顺序不标准"，跑一次生成器即归一化，
    这条自检用来确认那一刻确实归位了。**不作 CI 门**：那会把正确的合并结果判红。
    """
    dirty = []
    out = root / "knowledge" / "_index.yaml"
    if not out.exists() or out.read_text(encoding="utf-8") != render(namespaces, score_source):
        dirty.append("knowledge/_index.yaml")
    for nsk, cells in namespaces.items():
        for key, payload in [(nsk, cells)] + [(f"{nsk}__{cat}", {cat: cases})
                                              for cat, cases in cells.items()]:
            p = shard_path(root, key)
            if not p.exists() or p.read_text(encoding="utf-8") != render_shard(key, payload):
                dirty.append(f"knowledge/_index/{shard_slug(key)}")
    return dirty


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true",
                    help="覆盖检查（门）：每条 case 的读侧行与总表条目都在、且与 case 内容一致")
    ap.add_argument("--canonical", action="store_true",
                    help="附加逐字节自检（不作门）：确认生成物与「重新生成一遍」完全相同")
    ap.add_argument("--root", default=None, help="仓库根目录（默认：脚本上两级）")
    args = ap.parse_args()
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[1]

    scored = score_entries.compute(root)
    ns = collect(root, scored["cases"])
    score_source = scored["meta"]["score_source"]
    if args.check:
        # 目录与字段的一致先查：它与索引覆盖无关（错位 case 的索引行是自洽的），
        # 所以不能挂在 coverage_problems 里（那个在分片目录缺失时整块跳过）。
        dir_problems = dir_category_problems(root) + library_id_problems(root)
        # 头注过期与内容问题分开报：前者重跑生成器就好，后者要改字段或挪文件。
        header_bad = header_problems(root, score_source)
        problems = coverage_problems(root, ns)
        if problems is None:
            print("读侧视图目录不存在（knowledge/_index/）——先运行 scripts/build_index.py 生成")
            for p in dir_problems:
                print(f"索引问题：{p}")
            sys.exit(1)
        problems = dir_problems + header_bad + problems
        if problems:
            for p in problems:
                print(f"索引问题：{p}")
            if header_bad:
                print(f"\n{len(problems)} 处：其中 {len(header_bad)} 处是生成物头注过期，"
                      "跑一次重建即可：\n  python3 scripts/build_index.py")
            elif dir_problems:
                print(f"\n{len(problems)} 处，其中 case 内容问题 {len(dir_problems)} 处"
                      "（目录与 category 不一致 / id 重复或与文件名不一致）："
                      "改字段或挪文件，重建索引修不了它们。")
            else:
                print(f"\n{len(problems)} 处。生成物（读侧视图与总表）随 PR 提交，跑一次重建即可：")
                print("  python3 scripts/build_index.py")
            sys.exit(1)
        if args.canonical:
            dirty = canonical_dirty(root, ns, score_source)
            if dirty:
                print("逐字节自检：以下生成物与「重新生成一遍」不同（内容已覆盖全部 case，只是顺序/注释未归一）：")
                for d in dirty:
                    print(f"  {d}")
                print("归一化（可选，随时可跑）：python3 scripts/build_index.py")
                sys.exit(1)
        n_cases = sum(len(cases) for cells in ns.values() for cases in cells.values())
        n_shards = (len(ns) + sum(len(c) for c in ns.values())
                    + len(derived_views(ns, _domains.load_registry(root))))
        tail = "，且与重新生成一遍逐字节相同" if args.canonical else ""
        print(f"索引覆盖完整：{n_cases} 条 case 的读侧行与总表条目都在（读侧视图 {n_shards} 个）{tail}。")
        return

    out = root / "knowledge" / "_index.yaml"
    write_text_lf(out, render(ns, score_source))
    shard_dir = root / "knowledge" / "_index"
    shard_dir.mkdir(exist_ok=True)
    expected = set()
    for nsk, cells in ns.items():
        # ns 级读侧视图（保留：category 未定/回退/其他消费者）
        p = shard_path(root, nsk)
        write_text_lf(p, render_shard(nsk, cells))
        expected.add(p.name)
        # F4（EV-2026-025）：category 级 <ns>__<category>.list——路由已定 category 时
        # 阶段一只读该格，避免整 ns（vllm-ascend 百余行）进上下文
        for cat, cases in cells.items():
            cp = shard_path(root, f"{nsk}__{cat}")
            write_text_lf(cp, render_shard(f"{nsk}__{cat}", {cat: cases}))
            expected.add(cp.name)
    # 代际视图：按 platforms 派生（已知平台时直读）；不进总表，避免同一 id 在机器面出现两次。
    for key, payload in derived_views(ns, _domains.load_registry(root)).items():
        p = shard_path(root, key)
        write_text_lf(p, render_shard(key, payload))
        expected.add(p.name)
    # 回收：① 格子退休后的旧读侧视图；② 2026-09-29 前那一代 `.yaml` 分片（形态已换成文本行）
    for pattern in (f"*{SHARD_SUFFIX}", f"*{LEGACY_SHARD_SUFFIX}"):
        for old in shard_dir.glob(pattern):
            if old.name not in expected:
                old.unlink()
    n_cases = sum(len(cases) for cells in ns.values() for cases in cells.values())
    derived_count = len(derived_views(ns, _domains.load_registry(root)))
    n_shards = len(ns) + sum(len(c) for c in ns.values()) + derived_count
    print(f"已生成 {out} + {n_shards} 个读侧视图（{n_cases} 条 case）")
    print("读入成本现算：python3 scripts/index_read_cost.py（改上限前先看它）")


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
