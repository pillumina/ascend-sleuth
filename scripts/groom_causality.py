"""核对草稿中的主张和来源引文。证据能否推出结论由审核人判断。"""

import json
import re
from functools import lru_cache
from itertools import groupby
from pathlib import Path

import yaml

from exec_log_path import resolve_traces
from groom_common import case_fingerprint, json_case, load_yaml, sha256_full, stable_sha


PROMOTING = ("new_pattern", "variant")
EVIDENCE_CHANGED = "原文核对项已变化，请用原工作单和返回结果重新记录并确认"
REVIEW_SCHEMA = "groom-causal/v2"
REQUIRED_FIELDS = {"symptoms": "现象", "root_cause": "根因", "fix": "处置"}
CAUSAL_LEVELS = {"block": "强制拦截", "review": "人工确认", "advisory": "仅提示"}
EFFECTS = {"verified": "效果已验证", "unverified": "效果未验证", "not_applicable": "仅保护或待调查"}
# 批量生成和面板刷新时只解析一次同一仓库的共享目录，证据文件仍逐次重读。
_trace_root = lru_cache(maxsize=16)(resolve_traces)


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, dict)):
        for part in value.values() if isinstance(value, dict) else value:
            yield from _strings(part)


def _trace_evidence(inbox, case):
    """仅取本单用户提供的原文。摘要、agent 的解释和后续队列状态不能充当观测。"""
    sid = _text(case.get("source_session"))
    if not sid or inbox.name != "inbox" or inbox.parent.name != "postmortems":
        return {}
    if not re.fullmatch(r"[\w.-]+", sid) or sid in (".", ".."):
        raise ValueError("source_session 必须是单个会话名")
    path = _trace_root(inbox.parent.parent.resolve()) / f"{sid}.yaml"
    if path.is_symlink():
        raise ValueError("来源记录不能是符号链接")
    if not path.is_file():
        return {}
    try:
        doc = load_yaml(path)
    except yaml.YAMLError as exc:
        raise ValueError("来源记录无法解析") from exc
    events = doc.get("trace") if isinstance(doc, dict) else None
    texts = {}
    for i, event in enumerate(events if isinstance(events, list) else [], 1):
        if not isinstance(event, dict) or event.get("role") != "user":
            continue
        ev = event.get("evidence")
        if not isinstance(ev, dict):
            continue
        inline = list(_strings(ev.get("inline")))
        quotes = ev.get("quotes")
        originals = []
        for q in quotes if isinstance(quotes, list) else []:
            if isinstance(q, dict) and _text(q.get("quote")):
                originals.append({k: q.get(k) for k in ("file", "line", "quote")})
        if inline or originals:
            # 文件、行号和次序参与版本比较。不能拼接不同文件或事件构成一条引文。
            texts[f"trace:{i}"] = {"inline": inline, "quotes": originals}
    return texts


def source_texts(path: Path, case=None) -> dict:
    """来源限于同名材料、目录内固定文件和共享队列对应的 trace。永不打开结果里的路径。"""
    if path.name == "case.yaml":
        paths = [path.with_name("postmortem.md"), path.with_name("sources.yaml")]
        inbox = path.parent.parent
    elif path.name.endswith(".case.yaml"):
        stem = path.name.removesuffix(".case.yaml")
        paths = [path.with_name(stem + suffix) for suffix in (".md", ".sources.yaml")]
        inbox = path.parent
    else:
        return {}
    # 收尾先把草稿移至 inbox/.done/<key>/ 再校验，诊断记录仍在原共享目录。
    if inbox.name == ".done":
        inbox = inbox.parent
    elif inbox.parent.name == ".done":
        inbox = inbox.parent.parent
    texts = _trace_evidence(inbox, case or {})
    for p in paths:
        if p.is_symlink():
            raise ValueError(f"来源文件不能是符号链接：{p.name}")
        if p.exists():
            texts[p.name] = p.read_text(encoding="utf-8-sig")
    return texts


def source_hashes(texts):
    return {name: sha256_full(value) if isinstance(value, str) else stable_sha(json_case(value))
            for name, value in texts.items()}


def _pointer(text):
    """逐行判断。仅有定位符、结单词和空行的整段文字不能作证。"""
    return all(_pointer_line(line) for line in text.splitlines())


def _pointer_line(text):
    return not text.strip() or bool(re.fullmatch(
        r"(?:#*\s*原文见\s*[:：]\s*[^\n]+|#*\s*https?://\S+"
        r"|(?:issue|pr|pull request|工单)\s*#?\d+|(?:[\w.-]+/[\w.-]+)?#\d+"
        r"|(?:status\s*[:：]\s*)?(?:resolved|closed|merged|已结单|已解决|已合入)"
        r"|\S+\.(?:md|txt|log|yaml|json|pdf)(?::\d+(?:-\d+)?|#L\d+(?:-L?\d+)?)?)",
        text.strip(), re.IGNORECASE))


class _SourceLoader(yaml.SafeLoader):
    """证据不能被同名条目静默覆盖。"""

    def construct_mapping(self, node, deep=False):
        data = super().construct_mapping(node, deep)
        if len(data) != len(node.value):
            raise ValueError(f"第 {node.start_mark.line + 1} 行开始的映射有重复键")
        return data


def review_sources(texts, issues):
    """只向比较者提供能逐段引用的材料。定位信息仅参与来源指纹。"""
    sources = {}
    for name, text in texts.items():
        if name.startswith("trace:"):
            parts = text["inline"] + [q["quote"] for q in text["quotes"]]
            if evidence := [s for s in parts if not _pointer(s)]:
                sources[name] = evidence
            continue
        if _pointer(text):
            continue
        if name != "sources.yaml" and not name.endswith(".sources.yaml"):
            sources[name] = [text]
            continue
        try:
            doc = yaml.load(text, Loader=_SourceLoader)
        except ValueError as exc:
            issues.append(f"{name} 无法解析，{exc}")
            continue
        except yaml.YAMLError:
            issues.append(f"{name} 无法解析，请核对来源记录")
            continue
        if not isinstance(doc, dict) or "evidence_map" not in doc:
            # 旧目录稿只读明确的 detail，不能把 claim、origin 等元数据当作用户原文。
            detail = _text(doc.get("detail")) if isinstance(doc, dict) else ""
            if not detail or _pointer(detail) or any(k in doc for k in ("claim", "origin", "quote")):
                issues.append(f"{name} 缺少 evidence_map，请按出处补录原文")
            else:
                sources[name] = [detail]
            continue
        entries = doc["evidence_map"]
        if not isinstance(entries, dict) or not entries:
            issues.append(f"{name} 的 evidence_map 缺少记录")
            continue
        for key, entry in entries.items():
            entry = entry if isinstance(entry, dict) else {}
            quote = entry.get("quote")
            excerpts = quote if isinstance(quote, list) else [quote]
            if (_text(key) and excerpts and all(_text(s) and not _pointer(s) for s in excerpts)
                    and _text(entry.get("origin")) and _text(entry.get("claim"))):
                sources[f"map:{key}"] = excerpts
            else:
                issues.append(f"{name} 的 {key} 缺少结论、出处或原文")
    return sources


def case_sources(case, texts, issues):
    return with_verification(case, review_sources(texts, issues))


def with_verification(case, sources):
    """只在没有随附原文时回退到验证记录。采集命令和预期输出不充当来源。"""
    if sources:
        return sources
    detail = dict(case_evidence(case)).get("verification.detail")
    return {"verification.detail": [s for s in _strings(detail) if not _pointer(s)]}


def numbered_sources(sources):
    """按来源和原文顺序编号。每行来自同一段，不拼接，保留缩进和空行。"""
    rows = {}
    n = 0
    for name, excerpts in sources.items():
        rows[name] = {}
        for excerpt in excerpts:
            for line in excerpt.split("\n"):
                n += 1
                rows[name][n] = line
    return rows


def resolve_evidence(review, sources):
    """从已核对版本的本地原文还原引用。复核和升格仍按原句校验。"""
    if not isinstance(review, dict):
        return review
    refs = {n: (name, line) for name, rows in numbered_sources(sources).items()
            for n, line in rows.items()}

    def resolve(item):
        if not isinstance(item, dict) or "source_ref" not in item:
            return item
        item = dict(item)
        n = item.pop("source_ref")
        if type(n) is not int or n not in refs or "source" in item or "quote" in item:
            # 不允许越界、布尔值或以原句覆盖无效编号。
            return {**item, "source": "", "quote": ""}
        return {**item, "source": refs[n][0], "quote": refs[n][1]}

    review = dict(review)
    if isinstance(review.get("links"), list):
        review["links"] = [resolve(link) for link in review["links"]]
    if "fix_effect" in review:
        review["fix_effect"] = resolve(review["fix_effect"])
    return review


def preflight_sources(case, texts):
    """派发前检查缺项，保留解析过的随附材料供同一稿生成核对项和比较输入。"""
    issues = []
    sources = review_sources(texts, issues)
    for field, label in REQUIRED_FIELDS.items():
        if not any(s.strip() for s in _strings(case.get(field))):
            issues.append(f"草稿缺少{label}（{field}）")
    if not any(_text(s) for _, v in case_evidence(case) for s in _strings(v)):
        issues.append("缺少可引用的诊断判据或验证记录")
    if not any(with_verification(case, sources).values()):
        issues.append("请补充现场原文或 verification.detail，链接和结单状态不能作证")
    return sources, issues


def case_evidence(case):
    """只列可引用的诊断判据和验证记录。编号对应草稿步骤，不从模型给出的路径取值。"""
    verification = case.get("verification")
    if isinstance(verification, dict):
        yield "verification.detail", verification.get("detail")
    for i, step in enumerate(case.get("diagnosis") or [], 1):
        if isinstance(step, dict):
            for field in ("check", "expected", "evidence"):
                yield f"diagnosis.{i}.{field}", step.get(field)


def case_refs(case):
    return {key: value for key, value in case_evidence(case) if _text(value)}


def expand_review_refs(review, draft):
    """按本单草稿展开明确选中的字段。无效引用留给引文校验拦截，不猜测替代位置。"""
    def expand(link):
        ref = link.get("claim_ref") if isinstance(link, dict) else None
        # 单项编号与单元素数组等价。布尔值不是编号，范围仍由 _draft_claim 检查。
        if type(ref) is int:
            return {**link, "claim_ref": [ref]}
        if ref == "all":
            value = draft.get(_text(link.get("field")))
            refs = list(range(1, len(value) + 1)) if isinstance(value, list) else [1]
            return {**link, "claim_ref": refs}
        # 只解一层误加的引号，仍由 _draft_claim 校验类型、范围和连续性。
        if isinstance(ref, str) and re.fullmatch(r"\s*\[[0-9,\s]+\]\s*", ref):
            try:
                return {**link, "claim_ref": json.loads(ref)}
            except ValueError:
                pass
        return link

    review = dict(review)
    if "case_ref" in review:
        key = review.pop("case_ref")
        valid = isinstance(key, str) and "case_quote" not in review
        review["case_quote"] = case_refs(draft).get(key, "") if valid else ""
    if isinstance(review.get("links"), list):
        review["links"] = [expand(link) for link in review["links"]]
    return review


def _draft_claim(link, value):
    """仅定位草稿字段。编号从 1 开始，连续条目保留原顺序，不跨字段或嵌套对象。"""
    parts = value if isinstance(value, list) else [value]
    if "claim_ref" in link:
        refs = link["claim_ref"]
        if ("claim" in link or not isinstance(refs, list) or not refs
                or not all(type(n) is int and 1 <= n <= len(parts) for n in refs)
                or any(b != a + 1 for a, b in zip(refs, refs[1:]))
                or not all(_text(parts[n - 1]) for n in refs)):
            return ""
        return "\n".join(parts[n - 1] for n in refs)

    claim = _text(link.get("claim"))
    if not claim:
        return ""
    # 兼容旧结果。保留标点、数字、否定词和词间边界，只合并连续空白。
    needle = " ".join(claim.split())
    for is_text, group in groupby(parts, key=lambda item: bool(_text(item))):
        # 嵌套对象切断连续文本，但其中的单句和两侧各自的连续条目仍能定位。
        texts = ["\n".join(group)] if is_text else _strings(list(group))
        if any(needle in " ".join(s.split()) for s in texts):
            return claim
    return ""


def _check_quote(item, sources, label, issues):
    source = _text(item.get("source"))
    quote = _text(item.get("quote"))
    # 原句可以跨连续正文行。定位符单独占行时，截取其中的编号也不能充当原文。
    def contains(excerpt):
        if quote not in excerpt:
            return False
        for valid, rows in groupby(excerpt.split("\n"), key=lambda line: not line.strip() or not _pointer_line(line)):
            if valid and quote in "\n".join(rows):
                return True
        return False

    if not quote or _pointer(quote) or not any(contains(s) for s in sources.get(source, [])):
        issues.append(f"quote-mismatch：{label}的来源引文缺失或与指定原文不符")


def source_limits(review):
    """只在本地向审核人展示材料边界，不据此改变入库决定。"""
    coverage = review.get("coverage") if isinstance(review, dict) else None
    limits = coverage.get("source_limits") if isinstance(coverage, dict) else None
    return [_text(s) for s in limits if _text(s)] if isinstance(limits, list) else []


# 只提示可复查的文字差异。词形不同、分句或并列出现都不足以判定技术结论错误。
_VERSION = re.compile(r"(?<![a-zA-Z0-9])([a-zA-Z][a-zA-Z0-9_]{1,23}?)[ -]?[vV]?"
                      r"(\d+(?:\.\d+){1,4})(?![a-zA-Z0-9]|\.\d)")
_NO_MATCH = re.compile(r"(?:未|没有|没)(?:能)?(?:命中|发现|见到?|报错|上报|报出|(?:搜索?|检索|查找?|匹配|检测|检出|观察|观测)(?:到|出)?)"
                       r"|(?:无|没有|没|未见)(?:相关|硬件|任何)?(?:报错|告警|错误)")
_EXCLUSION = re.compile(r"(?:不是|并非|不存在|排除|确认无|(?:^|为)(?:非|无(?!法|从|需|关|论|明确|足够)))"
                        r"(?P<object>[^，。；、\n]{0,16}?(?:故障|异常|问题))")
_LIMIT = re.compile(r"不代表|不等于|尚未|待确认|可能|疑似|推测|尚无"
                    r"|(?:不|未|不宜|难以|尚难|无法|不能|不可|不应|不足以|未能)"
                    r"(?:完全|彻底|直接|明确|据此)?(?:确认|判断|说明|证明|认定|排除|推断|\s*$)")
_CAUSE = re.compile(r"导致|引发|引起|造成|所致|触发|因此|所以|致使|使得|caused? by|leads? to", re.I)
_COINCIDENCE = re.compile(r"同时|同期|并列|共现|伴随|同一时间|时间一致")
_SIGNAL = re.compile(r"(?<![a-zA-Z0-9_])[A-Z][A-Z0-9_]{2,23}(?:-[A-Z0-9_]+)*(?![a-zA-Z0-9_])")
_METRIC = re.compile(r"(?<![a-zA-Z0-9_])[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+(?![a-zA-Z0-9_])")
_INDEPENDENT_CHECK = re.compile(r"\s*(?:独立(?:测试|检查|检测|验证)|交叉验证)(?:已|确认|证实|确认已)?\s*")


def _exclusion_question(cause, sources):
    """只豁免完整、同对象的独立测试结论；其他表述仍交人核实。"""
    texts = list(_strings(sources))

    def mentions(text):
        for part in re.split(r"[，,。；;\n]|但是?|然而|不过", text):
            for match in _EXCLUSION.finditer(part):
                # 因此/故之后仍可作出断言，不能用前面的未命中或另一个分句取消它。
                before = re.split(r"因此|所以|故", part[:match.start()])[-1]
                after = part[match.end():]
                if not (_LIMIT.search(before) or re.search(r"没(?:有)?(?:能)?$", before)
                        or _LIMIT.search(after) or re.search(r"尚待|仍待|有待|[？?]", after)):
                    yield match["object"].strip()

    claims = set(mentions(cause))
    negative = any(_NO_MATCH.search(s) or "撤回" in s or (_EXCLUSION.search(s) and
                   (_LIMIT.search(s) or re.search(r"若|如果|没(?:有)?(?:能)?排除|[？?]", s))) for s in texts)
    if not claims or not negative:
        return None
    confirmed = set()
    contested = set()
    for text in texts:
        for part in re.split(r"[，,。；;\n]", text):
            objects = {m["object"].strip() for m in _EXCLUSION.finditer(part)}
            contested.update(objects - set(mentions(part)))
            if "撤回" in part:
                # 指代无法机械定位时保留疑点，不能用另一节选的肯定句覆盖撤回。
                contested.update(objects or claims)
        proof = set()
        # 节选中同对象的结论须为直接独立结论。额外范围、条件或后续说明不作豁免，
        # 无需猜测其语义，也不跨节选把一个测试名称和另一处结论拼成依据。
        for part in filter(str.strip, re.split(r"[，,。；;\n]", text)):
            match = _EXCLUSION.search(part)
            if (match and _INDEPENDENT_CHECK.fullmatch(part[:match.start()])
                    and not part[match.end():].strip()):
                proof.add(match["object"].strip())
            elif match and match["object"].strip() not in claims:
                continue
            elif not (_NO_MATCH.search(part) and not match):
                break
        else:
            confirmed.update(proof)
    if claims - (confirmed - contested):
        return "原文有未命中或受限的观测，草稿排除了故障，请核对还有哪些独立排除依据"
    return None


def _asserted(part, pattern):
    # 区分「无法证明」「不可导致」与描述故障本身的「不可纠正」「无法读取」。
    match = pattern.search(part)
    return match is not None and not _LIMIT.search(part[:match.start()])


def _causal_clauses(text):
    for sentence in re.split(r"[。！？]", text):
        prev = ""
        for part in re.split(r"[，,；;\n]+(?!\s*(?:导致|引发|造成|所以|因此))", sentence):
            if _asserted(part, _CAUSE):
                yield prev, part
            prev = part


def _root_question(cause, original, linked):
    """标题能说明归属。草稿补出的方向和后果需单独核对。"""
    def compact(text):
        return re.sub(r"[\s，,。；;「」“”]", "", text).casefold()

    roots = re.findall(r"^[ \t>*#-]*(?:原文)?(?:问题)?根因[ \t]*[:：]([^\n]+)", original, re.M)
    generic = not linked and (_COINCIDENCE.search(original) or "所以" in cause)
    if not roots:
        if generic:
            return "草稿写明因果，原文未找到直接因果表述，请核对时序、对照或机制依据"
        return None
    # 「安装固件时，…」只交代场景。前缀本身含因果或共现时不能略过。
    context = re.match(r"^([^，,。；;\n]{1,40}(?:时|期间|过程中))[，,]\s*", cause)
    if context and not (_CAUSE.search(context[1]) or _COINCIDENCE.search(context[1])):
        cause = cause[context.end():]
    claim = compact(re.sub(r"[，,]\s*(?:所以|因此)", "", cause))
    if any(claim == compact(line) and not _COINCIDENCE.search(line) for line in roots):
        return None
    if any(compact(cause) in compact(line) for line in original.splitlines() if _asserted(line, _CAUSE)):
        return None
    extra, reversed_order = False, False
    for line in roots:
        root = compact(line)
        if root and len(claim) > len(root) and claim.startswith(root):
            extra = True
        parts = [compact(p) for p in re.split(r"[，,；;]", line) if compact(p)]
        if len(parts) == 2 and all(p in claim for p in parts) and claim.index(parts[1]) < claim.index(parts[0]):
            reversed_order = True
    if extra:
        return "原文列出了根因，请单独核对草稿追加的结果及因果方向是否有依据"
    if generic or reversed_order:
        return "原文列出了根因，请核对草稿中的因果方向和后果是否也有依据，不能只凭标题推断时序"
    return None


def _causal_question(cause, original):
    asserted = list(_causal_clauses(cause))
    if not asserted:
        return None
    linked = [part for _, part in _causal_clauses(original)]
    signals = set()
    # 前一分句并列上报多个信号，下一分句只笼统说「错误导致复位」时，核对归属。
    # 原文仍只取直接写明因果的分句，避免把共现项当成证据。
    for prev, part in asserted:
        signals.update(_SIGNAL.findall(part))
        subject = _CAUSE.split(part, maxsplit=1)[0]
        if (not _SIGNAL.search(subject) and re.search(r"上报|报错|出现|检出|记录", prev)
                and not re.search(r"仅|只是|无关|另有", prev)):
            reported = set(_SIGNAL.findall(prev))
            if len(reported) > 1:
                signals.update(reported)

    signals &= set(_SIGNAL.findall(original))
    explained = set(_SIGNAL.findall("\n".join(linked)))
    uncertain = set()
    for part in re.split(r"[，,。；;\n]", original):
        if _COINCIDENCE.search(part) or (_CAUSE.search(part) and not _asserted(part, _CAUSE)):
            uncertain.update(_SIGNAL.findall(_CAUSE.split(part, maxsplit=1)[0]))
    if signals - explained and (signals & explained or (signals - explained) & uncertain):
        names = "、".join(sorted(signals - explained)[:4])
        return f"根因涉及 {names}，原文未对这些项写明因果，请核对时序并分清共现与致因"
    return _root_question(cause, original, linked)


def _listed_metrics(original):
    """标题后可接一行或多行同名判据。遇到空行或其他内容即停止。"""
    listed = None
    for line in [*original.splitlines(), ""]:
        if listed is not None and _METRIC.match(line.lstrip(" \t*-0123456789.、")):
            listed.update(_METRIC.findall(line))
            continue
        if listed and len(listed) > 1:
            yield from listed
        listed = set(_METRIC.findall(line)) if re.search(r"计数|指标|判据|检查项|SMART", line) else None


def _procedure_feedback(case, original, questions, suggestions):
    """只针对原文明确列举的判据、分支和分析段独有的操作提示核对。"""
    diagnosis = [v for k, v in case_evidence(case) if k.startswith("diagnosis.")]
    fix = "\n".join(_strings(case.get("fix")))
    steps = "\n".join(_strings([fix, diagnosis]))
    if re.search(r"否则|反之", original):
        branches = re.search(r"否则|反之|有.{1,32}无|无.{1,32}有", steps, re.S)
        if not branches and len(re.findall(r"若|如果|时则", steps)) < 2:
            questions.append("原文有条件分支，诊断与处置中未找到对应分支，请核对判据和两种操作")

    names = set(_listed_metrics(original))
    if names:
        quick = case.get("quickly_check")
        checks = quick.values() if isinstance(quick, dict) else ()
        expected = [v.get("expected") for v in checks if isinstance(v, dict)]
        # 采集命令提到计数名，不能代替对结果的判断。
        fields = [case.get("title"), case.get("symptoms"), case.get("root_cause"), steps, expected]
        missing = names - set(_METRIC.findall("\n".join(_strings(fields))))
        if missing:
            # 缺少同名项不代表操作有变。漏掉决定处置的分支仍要单独核对。
            suggestions.append("草稿未列出原文中的判据名称，可补充 " + "、".join(sorted(missing)[:6]))

    # 按小标题和空行分段，避免把后续备注或日志算进解决措施。
    sections = re.split(r"\n(?:[ \t]*\n|(?=[ \t>*#-]*[\u4e00-\u9fff]{2,12}[ \t]*[:：]))", original)
    analysis = [s for s in sections if re.match(r"^[ \t>*#-]*(?:原文)?原因分析\s*[:：]", s)]
    solution = [s for s in sections if re.match(r"^[ \t>*#-]*(?:原文)?(?:解决措施|处理方案|解决方案)\s*[:：]", s)]
    if analysis and solution:
        actions = re.compile(r"下电|上电|断电|重启|回滚|卸载|重装")
        only_analysis = set(actions.findall(" ".join(analysis))) - set(actions.findall(" ".join(solution)))
        extra = set(actions.findall(fix)) & only_analysis
        if extra:
            questions.append("处置中的操作仅见于原因分析，未见于解决措施，请核对适用范围：" + "、".join(sorted(extra)))


def evidence_feedback(case, sources):
    """分开返回需要人确认的疑点和仅供参考的文字差异。"""
    original = "\n".join(_strings(sources))
    if not original.strip():
        return [], []
    cause = "\n".join(_strings(case.get("root_cause")))
    questions = []
    versions = {}
    for name, version in _VERSION.findall(original):
        versions.setdefault(name.lower(), set()).add(version)
    for field in ("title", "symptoms", "root_cause", "fix"):
        for text in _strings(case.get(field)):
            for name, version in _VERSION.findall(text):
                known = versions.get(name.lower())
                if known and not any(v == version or v.startswith(version + ".") or version.startswith(v + ".")
                                     for v in known):
                    other = "、".join(sorted(known)[:3])
                    questions.append(f"草稿写 {name}{version}，原文中 {name} 的版本为 {other}，请核对对象和版本")

    if question := _exclusion_question(cause, sources):
        questions.append(question)
    if question := _causal_question(cause, original):
        questions.append(question)

    suggestions = []
    for excerpts in sources.values():
        _procedure_feedback(case, "\n".join(_strings(excerpts)), questions, suggestions)
    return list(dict.fromkeys(questions)), list(dict.fromkeys(suggestions))


def evidence_questions(case, sources):
    """工作单仍给出两类线索，请比较者判断遗漏是否改变实际操作。"""
    questions, suggestions = evidence_feedback(case, sources)
    return questions + suggestions


def link_reasons(review, verdict):
    links = review.get("links") if isinstance(review, dict) else None
    return [f"{REQUIRED_FIELDS.get(_text(link.get('field')), '主张')}：{_text(link.get('reason'))}"
            for link in (links if isinstance(links, list) else [])
            if isinstance(link, dict) and link.get("verdict") == verdict and _text(link.get("reason"))]


def source_questions(assessment):
    """汇总原文推测和脚本查出的证据疑点，交人判断能否采信。"""
    review = assessment.get("causal_review")
    questions = link_reasons(review, "source_uncertain")
    questions.extend(link_reasons(review, "needs_review"))
    questions.extend(assessment.get("reviewer_questions") or [])
    checks = assessment.get("evidence_questions")
    return list(dict.fromkeys(questions + (checks if isinstance(checks, list) else [])))


def feedback_lines(row):
    """记录报告和人工决定页共用分项说明。判重理由另列，避免重复展示。"""
    seen = set()
    for key, label in (("causal_issues", "强制拦截"), ("quote_issues", "修正引文"),
                       ("causal_questions", "人工确认"), ("causal_suggestions", "仅提示"),
                       ("review_reasons", "待核")):
        for item in row.get(key) or []:
            if key != "review_reasons" or item not in seen:
                yield f"[{label}] {item}"
                seen.add(item)


def evidence_changed(assessment, case, texts):
    """记录前不接受模型自报的疑点。重放旧结果后，新疑点需要重新确认。"""
    questions, _ = evidence_feedback(case, case_sources(case, texts, []))
    return assessment.get("evidence_questions", []) != questions


def claim_issues(review, claims, sources, required, mismatches, *, observations, cause):
    """各域提供待核字段、观测字段和根因字段。这里仅核实原文、字段覆盖和证据缺口。"""
    issues = []
    links = review.get("links")
    seen = set()
    observed = {s.strip() for s in _strings(claims.get(observations))}
    cause_quotes = set()
    for i, link in enumerate(links if isinstance(links, list) else [], 1):
        if not isinstance(link, dict):
            issues.append(f"第 {i} 项缺少结论和出处")
            continue
        field = _text(link.get("field"))
        claim = _draft_claim(link, claims.get(field))
        label = f"审核第 {i} 项（{required.get(field, field)}）"
        if field not in required:
            issues.append(f"第 {i} 项的审核字段不在本稿要求中")
            continue
        if not claim:
            mismatches.append(f"quote-mismatch：{label}的结论无法定位，请检查 {field} 内的编号或原句")
        seen.add(field)
        reason = _text(link.get("reason"))
        # 有争议或仅需润色的主张同样检查引文和理由。旧式缺证、反证和未知值不能降级。
        verdict = link.get("verdict")
        if verdict not in ("supported", "needs_review", "advisory") and not (
                field == cause and verdict == "source_uncertain"):
            issues.append(f"{label}：{reason or '缺证据或有矛盾'}")
            continue
        _check_quote(link, sources, label, mismatches)
        if field == cause and _text(link.get("quote")):
            cause_quotes.add(_text(link.get("quote")))
        if not reason or reason.split() in (claim.split(), _text(link.get("quote")).split()):
            issues.append(f"{label}：请说明引文如何支持结论，不能只复述原句")
    for field, label in required.items():
        if field not in seen:
            issues.append(f"缺少{label}的证据核对")
    if cause_quotes and all(any(q in symptom for symptom in observed) for q in cause_quotes):
        issues.append("根因只引用了现象片段，请补上联系现象与根因的证据")

    coverage = review.get("coverage")
    if not isinstance(coverage, dict) or not _text(coverage.get("checked")):
        issues.append("缺少核对范围与关键条件")
    else:
        limits = coverage.get("source_limits", [])
        if not isinstance(limits, list) or any(not _text(s) for s in limits):
            issues.append("source_limits 请用短句列表记录材料局限，没有则填 []")
        if coverage.get("scope") not in ("full", "focused"):
            issues.append(f"必要证据未能核对：{coverage['checked']}")
        missing = coverage.get("omissions")
        if not isinstance(missing, list):
            issues.append("缺少来源与草稿的遗漏对照")
        elif missing:
            issues.extend(f"草稿遗漏：{_text(item) or '请说明缺失的条件或步骤'}" for item in missing)

    return issues


def review_issues(review, case, texts, *, quote_issues=None):
    """记录时单列定位错误。批准与升格复查时合并返回所有阻断项。"""
    if not isinstance(review, dict) or not review:
        return ["缺少单案例因果审核，请重跑 groom"]
    if review.get("schema") != REVIEW_SCHEMA:
        return ["缺少逐段证据，请用新版工作单重跑 groom"]
    issues = []
    mismatches = issues if quote_issues is None else quote_issues
    observations_by_key = dict(case_evidence(case))
    sources = case_sources(case, texts, issues)
    evidence = _text(review.get("case_quote"))
    if ("case_ref" in review or not evidence
            or not any(evidence in s for s in _strings(observations_by_key))):
        mismatches.append("quote-mismatch：案例引文缺失或不在诊断判据、验证记录中，请补全证据")

    issues.extend(claim_issues(review, case, sources, REQUIRED_FIELDS, mismatches,
                               observations="symptoms", cause="root_cause"))

    effect = review.get("fix_effect")
    unverified = any("效果未验证" in s for s in _strings(case.get("fix")))
    if not isinstance(effect, dict) or not _text(effect.get("reason")):
        issues.append("缺少修复效果的独立判断")
    elif effect.get("status") == "verified":
        if unverified:
            issues.append("草稿注明效果未验证，与审核结果矛盾，请核实后重新评估")
        _check_quote(effect, sources, "修复效果", mismatches)
    elif effect.get("status") == "unverified":
        if not unverified:
            issues.append("请在草稿 fix 中注明「效果未验证」并重跑 groom")
    elif effect.get("status") == "not_applicable":
        if case.get("severity") != "data-loss-risk" and case.get("fix_type") != "pending-investigation":
            issues.append("只有停机保护或待调查的案例可免核修复效果")
    else:
        issues.append(f"修复效果不明或与原文矛盾：{effect['reason']}")
    return issues


def promotion_issue(doc, path: Path, case: dict, *, deciding=False, closing=False):
    """批准、升格和本地登记时重读材料，旧决定不能沿用到新内容。"""
    a = doc.get("assessment") or {}
    if not doc.get("assessment_id") or not a.get("causal_review"):
        return "缺少有效的单案例因果审核，请重跑 groom"
    if doc.get("draft_sha256") != case_fingerprint(case):
        return "草稿已变化，请重跑 groom"
    try:
        texts = source_texts(path, case)
    except (ValueError, OSError) as exc:
        return f"来源无法读取，请检查后重跑 groom（{exc}）"
    if a.get("source_hashes") != source_hashes(texts):
        return "复盘或来源材料已变化，请重跑 groom"
    issues = review_issues(a["causal_review"], case, texts)
    recorded = (a.get("causal_issues") or []) + (a.get("quote_issues") or [])
    if issues or recorded:
        return "；".join(issues or recorded)
    if not closing and evidence_changed(a, case, texts):
        return EVIDENCE_CHANGED
    questions = source_questions(a)
    if questions and not deciding:
        human = doc.get("human_decision") or {}
        if not (doc.get("human_decision_valid") and human.get("decision") in PROMOTING
                and human.get("assessment_id") == doc["assessment_id"]
                and human.get("content_sha256")
                and human.get("content_sha256") == (doc.get("content_binding") or {}).get("sha256")):
            return "；".join(questions)
    return None
