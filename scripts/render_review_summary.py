#!/usr/bin/env python3
# render_review_summary.py —— 审读面渲染：把"含代号的人读文本"渲染成"首次出现即解码"。
#
# 目的（docs/guide/git-workflow.md「人读性与代号约定」）：
#   源文件（YAML 机器字段、docs、SKILL.md）保持词法不变；人审时读**解码视图**而非
#   裸文本——审读面与存储面分离（原则三的延伸：底座词法、人读视图承担解码）。
#
# 用法：
#   python3 scripts/render_review_summary.py --card EV-2026-009 [--root <repo>]
#       把一张 EV 卡的 prose 字段渲染成解码审读稿（机器枚举字段原样列出）
#   python3 scripts/render_review_summary.py --diff <base>..<head> [--root <repo>]
#       把一段 git diff 中出现的代号按文件列成"代号×次数×解码"表 + 未登记告警
#   python3 scripts/render_review_summary.py --scan <path>... [--root <repo>]
#       扫描文件的人读文本，列出未登记代号（渲染告警，非 CI 硬门——可读性是
#       判断性规范，见 docs/guide/git-workflow.md；告警用于"先登记再使用"的自我约束）
#   python3 scripts/render_review_summary.py --scan-changed <path>... --base <ref>
#       增量扫描：只判相对基线新增的行，命中即非零退出（CI 门用）。未跟踪的新文件
#       要先 git add -N 才会进 diff
#
# 词表唯一数据源：docs/glossary.yaml（新增代号先在这里登记，并同时定它的生存范围 scope）。
# 注意：markdown 反引号内的内容不解码（命令/字段名保持原样）。

import argparse
import re
import subprocess
import sys
from pathlib import Path

import yaml
from _cli import main_entry

GLOSSARY_REL = "docs/glossary.yaml"
IDEAS_REL = "proposals/ideas"

# 未登记告警用的家族 pattern（与 glossary.families 兜底一致；词表漏登时仍能发现）
FAMILY_PATTERNS = [
    # 已知的代号族（确证用）：形状明确、含义已定。
    (re.compile(r"\bL[1-3]\b"), "演进对象层"),
    (re.compile(r"\bS[1-3]\b"), "评分源"),
    (re.compile(r"\b[AEMOP][0-9]\b"), "roadmap 事项/落地阶段"),
    (re.compile(r"\bG[1-8]\b"), "治理缺口"),
    (re.compile(r"\bT[0-9]+\b"), "触发信号"),
    (re.compile(r"\bEV-\d{4}-\d{3}\b"), "EV 卡"),
    (re.compile(r"\bPhase [A-E]\b"), "落地阶段"),
]

# 已知局限：识别面**只覆盖上面这些族**。全新前缀（ZQ9 这类）不在其列，
# “未登记代号”的检查看不见它们——写代码的人若引入新族，门不会提醒登记。
# 通用兜底规则试过（任意“大写字母+数字”都算疑似代号），误伤 185 处
# （FP8、TP8、W35、R6 这类技术术语与周次编号），进不了 CI，撤回。
# 现状由 tests/test_render_review_summary.py 的
# test_unknown_prefix_family_is_not_detected 如实钉住。

class Glossary:
    def __init__(self, root: Path):
        self.root = root
        doc = yaml.safe_load((root / GLOSSARY_REL).read_text(encoding="utf-8")) or {}
        self.entries = {}
        for e in doc.get("entries", []):
            tok = e.get("token")
            if tok:
                self.entries[tok] = e
        toks = sorted(self.entries, key=len, reverse=True)
        parts = []
        for t in toks:
            if not t:
                continue
            if t[0].isalnum() and t[-1].isalnum():
                parts.append(r"\b" + re.escape(t) + r"\b")
            else:
                parts.append(re.escape(t))
        self.regex = re.compile("|".join(parts)) if parts else None

    def variant(self, token, rel=None):
        """该 token 在 `rel` 这个文件里的含义条目（variants 命中时）。

        同一字面在不同文件里指不同的东西时，词表用 `variants` 分文件登记——
        A1–A4 在 design-theory.md / design-principles.md 里是设计公理，
        在 roadmap.md 里是 roadmap 事项。scope 只管"能不能裸用"，
        这里管"裸用时指哪个"。

        rel 为 None 时不取 variant（调用方不知道被扫的是哪个文件）。
        """
        e = self.entries.get(token) or {}
        variants = e.get("variants")
        if not isinstance(variants, dict) or not rel:
            return None
        rel = str(rel).replace("\\", "/")
        # 精确路径优先于通配：词表里写了「精确路径优先」就得兑现，
        # 否则 `docs/spec/*` 排在 `docs/spec/x.md` 前面时会盖住精确项。
        wildcard = None
        for pattern, val in variants.items():
            if not isinstance(val, dict):
                continue
            pat = str(pattern).replace("\\", "/")
            if rel == pat:
                return val
            if wildcard is None and pat.endswith("*") and rel.startswith(pat[:-1]):
                wildcard = val
        return wildcard

    def meaning(self, token, rel=None):
        e = self.entries.get(token)
        if not e:
            return None
        v = self.variant(token, rel) or e
        m = v.get("meaning", "")
        # 变体可以有自己的 see：A1 的公理含义出自 design-theory.md，
        # 沿用 entry 级的 see（roadmap.md）会给出错误的定义出处。
        see = v.get("see") or e.get("see")
        return f"{m}（定义：{see}）" if see else m

    def annotate(self, token, rel=None):
        e = self.entries.get(token)
        if not e:
            return token
        v = self.variant(token, rel) or e
        # 内联注释用短义（保持句子可读）；无 short 时回退完整含义
        gloss = v.get("short") or v.get("meaning", "")
        return f"{token}〔{gloss}〕"

    def scope(self, token):
        """本代号允许裸用的文件列表；`["*"]` = 任意。无 scope 字段 = 不限（兼容旧条目）。"""
        e = self.entries.get(token) or {}
        sc = e.get("scope")
        return sc if isinstance(sc, list) else ["*"]

    def out_of_scope(self, token, rel):
        """token 在 rel 这个文件里是否越界（登记了 scope、且 rel 不在其中）。

        rel 一律按 POSIX 比较：scope 与 NEWCOMER_FACING 都是正斜杠书写的路径字面量，
        Windows 上 `docs\\x.md` 会让**每个已登记代号都判成越界**。

        scope 支持尾部通配（`proposals/**` 匹配该目录下全部文件）——
        词表里写了通配却不生效，等于给了个假承诺。
        """
        sc = self.scope(token)
        if "*" in sc:  # 单独的 "*" = 任意文件；"proposals/**" 是路径通配，下面逐条判
            return False
        rel = str(rel).replace("\\", "/")
        for pat in sc:
            pat = str(pat).replace("\\", "/")
            if rel == pat:
                return False
            if pat.endswith("**") and rel.startswith(pat[:-2]):
                return False   # 双星号匹配目录下全部文件
            if pat.endswith("/*") and rel.startswith(pat[:-1]):
                return False   # 单星号匹配下一层
        return True


def split_code_spans(text):
    """切成 (is_code, chunk) 段：``` 围栏与行内反引号内视为代码，不解码。"""
    segs = []
    for p in re.split(r"(```.*?```)", text, flags=re.S):
        if p.startswith("```"):
            segs.append((True, p))
            continue
        for s in re.split(r"(`[^`\n]*`)", p):
            if s.startswith("`") and s.endswith("`") and len(s) > 1:
                segs.append((True, s))
            elif s:
                segs.append((False, s))
    return segs


def walk_text(obj):
    """产出 obj 内全部字符串（用于未知代号扫描）。"""
    if isinstance(obj, dict):
        for v in obj.values():
            yield from walk_text(v)
    elif isinstance(obj, list):
        for it in obj:
            yield from walk_text(it)
    elif isinstance(obj, str):
        yield obj


def decode_text(text, seen, gl, rel=None):
    """已登记代号首次出现 → 加解码注；seen 跨调用记住已解码的 token。

    rel 是被解码文本所在文件（相对仓库根）；用来取该文件对应的 variant 含义。
    """
    if not text or gl.regex is None:
        return text, seen
    out = []
    for is_code, chunk in split_code_spans(text):
        if is_code:
            out.append(chunk)
            continue

        def repl(m, _seen=seen):
            tok = m.group(0)
            if tok in _seen or tok not in gl.entries:
                return tok
            _seen.add(tok)
            return gl.annotate(tok, rel)

        out.append(gl.regex.sub(repl, chunk))
    return "".join(out), seen


EV_INSTANCE = re.compile(r"\bEV-\d{4}-\d{3}\b")


def unknown_tokens(text, gl):
    """人读文本中家族 pattern 命中但词表无条目的代号。
    EV 卡实例号（EV-YYYY-NNN）家族自解释，无需逐张登记，豁免。"""
    found = set()
    for is_code, chunk in split_code_spans(text):
        if is_code:
            continue
        for pat, fam in FAMILY_PATTERNS:
            for m in pat.finditer(chunk):
                tok = m.group(0)
                if EV_INSTANCE.match(tok):
                    continue
                if tok not in gl.entries:
                    found.add((tok, fam))

    return found


# 越界用途的严重度：新人/维护者第一眼就会读到的文件，越界代价最高。
# 清单跟着「新人第一眼读哪篇」走——自演进元机制的唯一技术入口在 docs/mechanism/evolution-mechanism.md，
# 所以它在册；旧的机制入口页已删（内容并入 evolution-mechanism.md），不再单列。
NEWCOMER_FACING = {"README.md", "CONTEXT.md", "docs/mechanism/evolution-mechanism.md"}
# 越界检查的豁免面：
#   - proposals/ ：**只追加的审计档案**（EV 卡记的是当时的决策与 roadmap 事项引用），
#     按今天的范围规则去改历史卡等于篡改审计链。它不在目录豁免里，改为**按行豁免**：
#     全量扫描（--scan）仍豁免整个目录；增量扫描（--scan-changed）不豁免，
#     只判相对基线新增的行——既有卡片的引用不动，新写的方案文档与卡片受检。
#   - docs/adr/ ：决策留痕同理（ADR 记的是当时依据，含被否决方案与 roadmap 事项引用）。
# 范围规则面向**人读面**（README / CONTEXT / 机制文档 / 指南），不追溯档案。
SCOPE_EXEMPT_PREFIX = ("docs/glossary.yaml", "docs/adr/", "eval/golden/")


# 平台代号（A2-910B / A3-910C / A5-950…）与 roadmap 架构事项同形：`\bA2\b` 会在
# "A2-910B" 里命中。平台名是领域语汇（任意文档可用），roadmap 事项才是记账号——
# 因此这里按"后接 -9xx"把平台用法排除掉。同形冲突的背景见 docs/glossary.yaml 头部。
PLATFORM_SUFFIX = re.compile(r"-9\d\d")

# 平台代号的另一种写法：`A2（910B）`、`A2 (910B)`。仓内主流写法不是 `A2-910B`，
# 而是带全角括号的型号，所以只认 `-9xx` 后缀会把合法的平台名判成 roadmap 事项越界。
#
# **只放行无歧义的两种**：`A2-910B`（后缀）与 `A2（910B）`（型号括号）。
# 裸写 `A2`、以及 `A2 单机 16 卡` 这种「后接中文」的形式**不放行**——
# roadmap 事项也长这样（`A2 加载协议子流`），靠正则猜是猜不出来的。
# 这类误报由**扫描面**解决：references/ 与 knowledge/ 是数据面（词条原文照原样保留，
# 见 writing-norms §2），不进人读面的代号门。
PLATFORM_BARE = re.compile(r"\s*[（(]\s*9\d\d[A-Za-z]?\s*[）)]")


def out_of_scope_tokens(text, rel, gl, extra_exempt=()):
    """已登记、但**不该出现在这个文件里**的代号（scope 越界）。

    extra_exempt：调用方额外豁免的前缀。全量扫描把 proposals/ 整个豁免（既有卡片
    是历史记录）；增量扫描不豁免它——只判新增行，按行实现"新写的受检"。
    """
    found = set()
    if rel.startswith(tuple(SCOPE_EXEMPT_PREFIX) + tuple(extra_exempt)):
        return found
    for is_code, chunk in split_code_spans(text):
        if is_code:
            continue
        for tok in gl.entries:
            if not gl.out_of_scope(tok, rel):
                continue
            pat = r"\b" + re.escape(tok) + r"\b" if (tok[0].isalnum() and tok[-1].isalnum()) \
                else re.escape(tok)
            for m in re.finditer(pat, chunk):
                if PLATFORM_SUFFIX.match(chunk, m.end()):
                    continue        # 平台代号（A2-910B），不是 roadmap 事项
                if PLATFORM_BARE.match(chunk, m.end()):
                    continue        # 平台型号写法（A2（910B））
                found.add(tok)
                break
    return found


def expand_paths(paths, root):
    """展开路径：目录 → 其下全部 .md（此前指向目录会直接 IsADirectoryError——
    而 PR 模板写的是"可跑 --scan 自检"，指向 docs/ 是人的第一反应）。

    一律返回 POSIX 相对路径：scope 与 NEWCOMER_FACING 都是正斜杠书写的路径字面量，
    Windows 上 str(Path) 给反斜杠会让**每个代号都判成越界**，且"新人可见面"恒报干净
    （那条结论恰恰是这个工具最要紧的输出）。
    """
    out = []
    for rel in paths:
        p = root / rel
        if p.is_dir():
            # EV 卡是 .yaml：只扫 .md 会漏掉 proposals/ideas/ 下的全部卡片，
            # "新写的卡片受检"就成了一句空话。
            files = sorted(set(p.rglob("*.md")) | set(p.rglob("*.yaml")))
            out.extend(f.relative_to(root).as_posix() for f in files)
        else:
            out.append(str(rel).replace("\\", "/"))
    return out


def emit(label, value, lines, seen, gl, rel=None):
    d, seen = decode_text(str(value), seen, gl, rel)
    lines.append(f"\n**{label}**：{d}")
    return seen


def cmd_card(card_id, root):
    p = root / IDEAS_REL / f"{card_id}.yaml"
    if not p.exists():
        print(f"找不到卡: {p}", file=sys.stderr)
        return 1
    doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    gl = Glossary(root)
    lines = [f"# {card_id} 解码审读稿（渲染自 `{IDEAS_REL}/{card_id}.yaml`）", ""]

    machine = {k: doc.get(k) for k in
               ["id", "layer", "status", "authorization", "dimension",
                "supersedes", "superseded_by", "created_at", "risk",
                "principle_refs", "actual_cost"] if k in doc}
    lines.append("**机器字段**（保持词法——枚举含义查词表/速查表）：")
    lines.append("```yaml")
    lines.append(yaml.safe_dump(machine, allow_unicode=True, sort_keys=False).rstrip())
    lines.append("```")

    card_rel = f"{IDEAS_REL}/{card_id}.yaml"
    seen = set()
    if doc.get("title"):
        seen = emit("标题", doc["title"], lines, seen, gl, card_rel)
    if doc.get("hypothesis"):
        seen = emit("假设", doc["hypothesis"], lines, seen, gl, card_rel)
    if isinstance(doc.get("predicted_effect"), dict):
        pe = doc["predicted_effect"]
        seen = emit("预期效果", f"{pe.get('metric')}：{pe.get('from')} → {pe.get('to')}",
                    lines, seen, gl, card_rel)
    if isinstance(doc.get("source_signals"), list):
        for i, s in enumerate(doc["source_signals"]):
            seen = emit(f"触发信号 {i + 1}", f"{s.get('signal', '')} — {s.get('evidence', '')}",
                        lines, seen, gl, card_rel)
    if isinstance(doc.get("validation"), dict):
        v = doc["validation"]
        for lab, key in [("验证方法", "method"), ("验证基线", "baseline"),
                         ("成功标准", "success_criteria"), ("回滚", "rollback")]:
            if v.get(key):
                seen = emit(lab, v[key], lines, seen, gl, card_rel)
    if isinstance(doc.get("gate"), dict) and doc["gate"].get("condition"):
        seen = emit("闸门条件", doc["gate"]["condition"], lines, seen, gl, card_rel)
    if isinstance(doc.get("decisions"), list):
        for i, d in enumerate(doc["decisions"]):
            lines.append(f"\n**决策 {i + 1}**（{d.get('who')} · {d.get('when')} · {d.get('type')}）：")
            c, seen = decode_text(str(d.get("conclusion", "")), seen, gl, card_rel)
            lines.append(c)

    unknown = set()
    for t in walk_text(doc):
        unknown |= unknown_tokens(t, gl)
    if unknown:
        lines.append("\n> ⚠ 未登记代号（建议先登记 docs/glossary.yaml）：" +
                     "、".join(sorted(f"`{t}`（{f}）" for t, f in unknown)))
    print("\n".join(lines))
    return 0


def cmd_diff(rev_range, root):
    gl = Glossary(root)
    try:
        diff = subprocess.run(
            ["git", "-C", str(root), "diff", "-U0"] + rev_range.split(".."),
            capture_output=True, text=True, check=True, encoding="utf-8", errors="replace").stdout
    except subprocess.CalledProcessError as e:
        print("git diff 失败:", e.stderr, file=sys.stderr)
        return 1
    per_file = {}   # file -> {token: count}
    unknowns = {}   # file -> set((token, fam))
    cur_file = None
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            cur_file = line[6:]
            per_file.setdefault(cur_file, {})
            unknowns.setdefault(cur_file, set())
            continue
        if cur_file is None:
            continue
        if not (line.startswith("+") or line.startswith("-")):
            continue
        if line.startswith(("+++", "---")):
            continue
        text = line[1:]
        if gl.regex is not None:
            for is_code, chunk in split_code_spans(text):
                if is_code:
                    continue
                for m in gl.regex.finditer(chunk):
                    tok = m.group(0)
                    per_file[cur_file][tok] = per_file[cur_file].get(tok, 0) + 1
        for tok, fam in unknown_tokens(text, gl):
            unknowns[cur_file].add((tok, fam))

    lines = ["# 解码 diff（人读视图）", "",
             f"> 范围 `{rev_range}`。源文件未改动；本表把 diff 里出现的代号按文件解码，"
             f"供人审对照，避免裸读满屏代号。未登记代号见各文件告警。", ""]
    any_out = False
    for fname in sorted(per_file):
        codes = per_file[fname]
        if not codes and not unknowns.get(fname):
            continue
        any_out = True
        lines.append(f"## `{fname}`")
        if codes:
            lines.append("| 代号 | 出现次数 | 解码 |")
            lines.append("|---|---|---|")
            for tok in sorted(codes, key=lambda t: (-codes[t], t)):
                lines.append(f"| `{tok}` | {codes[tok]} | {gl.meaning(tok, fname) or '（词表缺含义）'} |")
        if unknowns.get(fname):
            u = sorted(unknowns[fname])
            lines.append("\n> ⚠ 未登记代号（建议先登记 docs/glossary.yaml 再使用）：" +
                         "、".join(f"`{t}`（{f}）" for t, f in u))
        lines.append("")
    if not any_out:
        lines.append("（diff 中无已登记/疑似代号）")
    print("\n".join(lines))
    return 0


def changed_lines(base, root):
    """相对基线的**新增行**：{rel: [(新行号, 基线行号或 None), ...]}。

    为什么按新增行而不是按文件：proposals/ 是只追加的审计档案——既有卡片里的
    代号引用是历史记录，不该因为今天加了一条规则就判它越界（那等于要求改写
    审计链）。但**新写的**方案文档与新写的卡片要受检。目录级豁免做不到这一点：
    新旧卡片在同一目录里，按目录排除就把新写的也一起放过了。

    基线取 <base> 对工作区的两点式比对（含未提交改动）——预核与提交前自查都在
    提交前跑，三点式（merge-base..HEAD）会静默扫出 0 行。
    **未跟踪的新文件不在 diff 里**：要先 git add -N，否则扫不到。

    每条记录带**基线行号**：同一 hunk 里被替换的行能对上基线的那一行，
    纯插入的行没有对应——命中输出据此区分"改动前就有"与"本次新增"。
    """
    r = subprocess.run(
        ["git", "-C", str(root), "diff", "-U0", base],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return None
    out = {}
    cur_file = None
    new_no = 0
    base_no = 0
    pending_del = []
    for line in r.stdout.splitlines():
        if line.startswith("+++ b/"):
            cur_file = line[6:]
            new_no = 0
            base_no = 0
            pending_del = []
            continue
        if line.startswith("@@"):
            # @@ -a,b +c,d @@ —— 新段起点 c，旧段起点 a
            m2 = re.search(r"-(\d+)", line)
            base_no = int(m2.group(1)) if m2 else 0
            m3 = re.search(r"\+(\d+)", line)
            new_no = int(m3.group(1)) if m3 else 0
            pending_del = []
            continue
        if cur_file is None:
            continue
        if line.startswith("+") and not line.startswith("+++"):
            # 替换：前面若有被删的行，它就是基线对应行
            src = pending_del.pop(0) if pending_del else None
            out.setdefault(cur_file, []).append((new_no, src))
            new_no += 1
        elif line.startswith("-") and not line.startswith("---"):
            pending_del.append(base_no)
            base_no += 1
        elif line.startswith(" "):
            new_no += 1
            base_no += 1
    return out


def fence_line_set(text):
    """代码围栏内的行号集合（1 起）。围栏里的代号是命令/字段名（原值），不判。

    逐行判散文会误报：``` 标记在上一行，围栏内容在下一行，
    逐行看围栏标记根本看不到自己在围栏里。
    """
    out = set()
    in_fence = None
    for i, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if in_fence is None:
            # 围栏标记：``` 或 ~~~（CommonMark 两种都算）
            if stripped.startswith("```"):
                in_fence = "```"
                out.add(i)
                continue
            if stripped.startswith("~~~"):
                in_fence = "~~~"
                out.add(i)
                continue
        elif stripped.startswith(in_fence):
            in_fence = None
            out.add(i)
            continue
        if in_fence is not None:
            out.add(i)
    return out


def baseline_line(base, root, rel, lineno):
    """基线版本里该文件某一行���内容（取不到返回 None）。

    门按**整行**判定，所以一行改动前就带着违规代号时，改动它也会命中。
    命中输出里带上改动前的那一行，贡献者才能分清"这行本来就有"与"是我新写的"——
    否则唯一的出路是改历史行，那等于篡改档案。

    lineno 是**基线里的行号**（由 changed_lines 的映射给出），不是新文件的行号：
    用新行号去索引基线文件会取到毫不相干的一行。
    """
    r = subprocess.run(
        ["git", "-C", str(root), "show", base + ":" + str(rel)],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return None
    lines = r.stdout.splitlines()
    if lineno < 1 or lineno > len(lines):
        return None
    return lines[lineno - 1]


def baseline_has_hit(line, rel, literal, kind, gl):
    """基线那一行按门自己的规则会不会被判成同类命中。

    "改动前就有"要能下这个结论，就得用**同一套判据**去看基线那行：
    它在代码 span 里（A2-910B 这类平台写法）、或它本就越界，结论才成立。
    裸子串匹配会把 A2-910B 与 `A2` 里的 A2 也算进去，
    把本次新引入的裸用洗成无责。
    """
    for is_code, chunk in split_code_spans(line):
        if is_code:
            continue
        if kind == "未登记代号":
            for t, _fam in unknown_tokens(chunk, gl):
                if t == literal:
                    return True
        else:
            if literal in out_of_scope_tokens(chunk, rel, gl):
                return True
    return False


def cmd_scan_changed(base, paths, root):
    """""增量扫描：只判相对基线新增的行。命中即非零退出（给 CI 当门用）。

    与 --scan 的分工：--scan 是报告工具，扫全量、命中只报；
    本模式是门禁工具，扫增量、命中即红。存量欠账不因此变红——
    那要靠逐条清理，不是靠门禁逼人改历史。
    """
    gl = Glossary(root)
    changed = changed_lines(base, root)
    if changed is None:
        print("取不到相对 " + base + " 的改动（不是 git 检出，或基线提交不在本地）——"
              "增量扫描无法进行，退出非零。请确认 checkout 带 fetch-depth: 0。",
              file=sys.stderr)
        return 1
    files = expand_paths(paths, root)
    hits = []
    for rel in files:
        if rel not in changed:
            continue
        p = root / rel
        if not p.exists():
            continue
        text = p.read_text(encoding="utf-8")
        file_lines = text.splitlines()
        fence_lines = fence_line_set(text)
        for tok, src in sorted(changed[rel]):
            if tok < 1 or tok > len(file_lines):
                continue
            if tok in fence_lines:
                continue  # 代码围栏内的代号是命令/字段名（原值），不判
            # 行内代码里的代号也是原值
            # 命中行原文与基线对应行号随命中一起记录：命中输出在逐文件循环
            # **之后**统一打印，此前借用循环尾部残留的 file_lines/src——它们
            # 指向最后一个被扫文件，命中行在被扫文件尾、后面还有别的改动文件时
            # 按行号索引就越界（IndexError），取"改动前"也会取错文件的行。
            line_text = file_lines[tok - 1]
            for is_code, chunk in split_code_spans(line_text):
                if is_code:
                    continue
                for t, fam in unknown_tokens(chunk, gl):
                    # 判定用裸 token，展示才带族名——用带族名的片段去匹配基线原文
                    # 会永远匹配不上（基线只有 T13，没有「T13（触发信号）」），
                    # 结论就恒判成"本次改动引入的"。
                    hits.append((rel, tok, "未登记代号", t, t + "（" + fam + "）",
                                 line_text, src))
                for t in out_of_scope_tokens(chunk, rel, gl):
                    hits.append((rel, tok, "越界用途", t, t, line_text, src))
    # 同一行同一 token 落在两个非代码块里时（比如中间隔着行内代码），
    # 全量扫描按 set 去重、增量扫描没有——命中计数会虚高、同一条报两遍。
    hits = list(dict.fromkeys(hits))
    if hits:
        # 只数扫描面内的行——门判的是这些，整条 diff 的行数会让人以为门都判过了
        scanned = set(files)
        total = sum(len(v) for rel, v in changed.items() if rel in scanned)
        print("增量代号扫描：相对 " + base + " 扫描面内新增 " + str(total) +
              " 行，命中 " + str(len(hits)) + " 处")
        for rel, tok, kind, literal, frag, line_text, src in hits:
            print("  " + rel + ":" + str(tok) + " [" + kind + "] " + frag)
            print("      现在：" + line_text.strip()[:80])
            if src is None:
                print("      （本次新增的行，没有改动前的对应行——责任在本次改动）")
                continue
            before = baseline_line(base, root, rel, src)
            if before is None:
                continue
            print("      改动前：" + before.strip()[:80])
            # 判定用**门自己的规则**去看基线那行：基线那行如果也会被判成同类命中，
            # 才是"本来就有"。裸子串匹配不行——基线里的 A2-910B、\`A2\` 都含 A2，
            # 会把本次新引入的裸用洗成无责。
            if baseline_has_hit(before, rel, literal, kind, gl):
                print("      （改动前那行也会被判成同类命中——这个字面本来就有，责任不在本次改动）")
                print("      处置：这行含存量违规。清掉本行的裸代号再跑；确需保留就在 PR 里说明，"
                      "请 reviewer 确认豁免范围。")
            else:
                print("      （改动前那行不会被判成同类命中——是本次改动引入的）")
        return 1
    print("增量代号扫描：相对 " + base + " 的新增行无未登记代号、无越界用途")
    return 0

def cmd_scan(paths, root):
    gl = Glossary(root)
    bad = False
    files = expand_paths(paths, root)

    unknown_hits = {}      # rel -> [(tok, fam)]
    scope_hits = {}        # rel -> [tok]
    for rel in files:
        p = root / rel
        if not p.exists():
            print(f"找不到: {rel}", file=sys.stderr)
            bad = True
            continue
        text = p.read_text(encoding="utf-8")
        unk = unknown_tokens(text, gl)
        if unk:
            unknown_hits[rel] = sorted(unk)
        oos = out_of_scope_tokens(text, rel, gl, extra_exempt=("proposals/",))
        if oos:
            scope_hits[rel] = sorted(oos)

    # 结论必须**总是**打印：静默退出会让"扫过、没事"与"没扫"不可区分
    # （同 evolve-check 的教训——"跑了无信号"必须与"没跑"可分）。
    face = {r: t for r, t in scope_hits.items() if r in NEWCOMER_FACING}
    rest = {r: t for r, t in scope_hits.items() if r not in NEWCOMER_FACING}
    n_unknown = sum(len(v) for v in unknown_hits.values())

    print(f"代号扫描：{len(files)} 个文件")
    if unknown_hits:
        print(f"  ⚠ 未登记代号 {n_unknown} 处——先登记 docs/glossary.yaml：")
        for rel, unk in sorted(unknown_hits.items()):
            print(f"      {rel}: " + "、".join(f"`{tok}`（{fam}）" for tok, fam in unk))
    else:
        print("  ✓ 未登记代号：无")

    print("  越界用途（记账号 A/E/M/O/P/G/T/Phase 只应在各自的计划文档里裸用；"
          "机制文档 / PR body / EV 卡 prose 要引用就写中文含义）：")
    if face:
        for rel, toks in sorted(face.items()):
            print(f"  ⚠ {rel}（新人可见面，优先清理）: {' '.join(toks)}")
    else:
        # 检查面从 NEWCOMER_FACING 派生，不手写第二份——手写的镜像会漂移（这里原先是硬编码的
        # "README / CONTEXT / 机制入口页"，改了集合却不改这行，输出就会撒谎）。
        print(f"  ✓ 新人可见面干净（检查面：{' / '.join(sorted(NEWCOMER_FACING))}）")
    if rest:
        total = sum(len(v) for v in rest.values())
        print(f"  其余 {len(rest)} 个文件共 {total} 个（文件 × 代号）对（可增量清理，逐文件计数）：")
        for rel, toks in sorted(rest.items(), key=lambda kv: -len(kv[1]))[:12]:
            print(f"      {rel}: {len(toks)}")
    else:
        print("  ✓ 其余文件：无越界")
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser(
        description="审读面渲染：代号首次出现即解码（词表 docs/glossary.yaml）")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--card", metavar="EV-YYYY-NNN", help="渲染一张 EV 卡的解码审读稿")
    g.add_argument("--diff", metavar="BASE..HEAD", help="渲染 git diff 的代号解码表")
    g.add_argument("--scan", nargs="+", metavar="PATH", help="扫描文件中的未登记代号")
    g.add_argument("--scan-changed", nargs="+", metavar="PATH",
                   help="增量扫描：只判相对 --base 新增的行，命中即非零退出")
    ap.add_argument("--base", default="origin/main", help="增量扫描的基线（默认 origin/main）")
    ap.add_argument("--root", default=".", help="仓库根目录（默认当前目录）")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    if args.card:
        return cmd_card(args.card, root)
    if args.diff:
        return cmd_diff(args.diff, root)
    if args.scan_changed:
        return cmd_scan_changed(args.base, args.scan_changed, root)
    return cmd_scan(args.scan, root)


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
