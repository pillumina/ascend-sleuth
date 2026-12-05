#!/usr/bin/env python3
"""域注册表与签名条目的校验：形状、字段、样本回放、同形签名提醒。

为什么需要这道门（三个后果都是静默的）：
  ① 签名正则写错不会报错，只会一直不命中——那条知识等于不存在；
  ② 条目缺字段时索引仍然生成，只是那一行缺信息，读的人以为库里没有这条；
  ③ 注册表的路径写错时域静默不生效，行为退回软件域，没有任何提示。

判据分级：
  - 让 CI 变红：注册表形状（默认域唯一、根目录存在且不重叠、非默认域的根与域名一致）、条目必填字段与签名可编译、
    `category` 取值、`verified` 类型、`verified: true` 的样本回放（正反分支各有命中样本，
    且 fallback 至少有一个只命中自己的样本）。
  - 只提醒：未验证条目的样本不中、两条条目签名相同。

用法：
  python3 scripts/check_signature_entry.py --check
"""

import argparse
import re
from pathlib import Path

import yaml

from _cli import main_entry
from _domains import (default_domain, domain_of, load_entry_schema, load_registry,
                      lookup, resolve_path, root_prefixes)
from _entry import iter_case_files

EVIDENCE_LEVELS = {"device-observed", "official-doc", "community-case", "inferred"}
SEVERITIES = {"benign", "service-affecting", "data-loss-risk"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _compile(pattern, where, problems):
    if not isinstance(pattern, str) or not pattern.strip():
        problems.append(f"{where}: 正则为空")
        return None
    try:
        return re.compile(pattern)
    except re.error as exc:
        problems.append(f"{where}: 正则编译失败（{exc}）：{pattern!r}")
        return None


def _norm_root(rel) -> str:
    rel = str(rel).strip()
    return rel[:-1] if rel.endswith("/") else rel


def registry_problems(root: Path, domains) -> list:
    problems = []
    if not domains:
        return ["domains.yaml 缺失或 domains 列表为空"]

    names = []
    for i, d in enumerate(domains, 1):
        name = str(d.get("name") or "").strip()
        if not name:
            problems.append(f"第 {i} 个域缺 name")
        elif name in names:
            problems.append(f"域名重复：{name}")
        else:
            names.append(name)

    defaults = [d for d in domains if d.get("default") is True]
    if len(defaults) != 1:
        problems.append(f"default: true 必须恰好一个，实际 {len(defaults)} 个")

    roots = []
    for d in domains:
        name = str(d.get("name") or "?")
        kr = d.get("knowledge_roots")
        if not isinstance(kr, list) or not kr:
            problems.append(f"{name}: knowledge_roots 应为非空列表")
        else:
            for rel in kr:
                if not (Path(root) / str(rel)).is_dir():
                    problems.append(f"{name}: knowledge_roots 指向的目录不存在：{rel}")
                roots.append((_norm_root(rel), name))
        if d.get("default") is not True and isinstance(kr, list) and kr:
            heads = {_norm_root(rel).split("/")[1] for rel in kr
                     if str(rel).startswith("knowledge/") and len(_norm_root(rel).split("/")) > 1}
            if len(heads) != 1:
                problems.append(f"{name}: 非默认域的 knowledge_roots 必须在同一个顶层目录下（实际 {sorted(heads)}）")
            elif name not in heads:
                problems.append(
                    f"{name}: 域名与知识根的顶层目录不一致（{sorted(heads)[0]}）——"
                    "判域读的是 knowledge/_index/<域名>.list，名字对不上会读不到视图"
                )
        if d.get("default") is not True:
            pack = d.get("pack")
            if not pack:
                problems.append(f"{name}: 非默认域缺 pack（域包目录）")
            elif not (Path(root) / str(pack)).is_dir():
                problems.append(f"{name}: pack 指向的目录不存在：{pack}")
            else:
                pack_dir = Path(root) / str(pack)
                for fn in ("flow.md", "sedimentation.md", "entry-schema.yaml"):
                    if not (pack_dir / fn).is_file():
                        problems.append(f"{name}: 域包缺 {fn}（{pack}）")
        else:
            schema = d.get("entry_schema")
            if not schema:
                problems.append(f"{name}: 缺 entry_schema")
            elif not (Path(root) / str(schema)).is_file():
                problems.append(f"{name}: entry_schema 指向的文件不存在：{schema}")

    for i, (a, an) in enumerate(roots):
        for b, bn in roots[i + 1:]:
            if an == bn:
                continue
            if a == b or a.startswith(b + "/") or b.startswith(a + "/"):
                problems.append(f"知识根重叠：{an} 的 {a} 与 {bn} 的 {b}")
    return problems


def _check_actions(actions, where, problems):
    if not isinstance(actions, list) or not actions:
        problems.append(f"{where}: actions 应为非空列表")
        return
    for i, action in enumerate(actions, 1):
        if not isinstance(action, dict) or not action.get("do"):
            problems.append(f"{where}: actions 第 {i} 条缺 do")
            continue
        if action.get("severity") not in SEVERITIES:
            problems.append(
                f"{where}: actions 第 {i} 条 severity {action.get('severity')!r} 非法"
                f"（合法：{sorted(SEVERITIES)}）"
            )


def _check_commands(commands, where, problems):
    if not isinstance(commands, list) or not commands:
        problems.append(f"{where}: evidence_commands 应为非空列表")
        return
    for i, cmd in enumerate(commands, 1):
        if not isinstance(cmd, dict) or not cmd.get("cmd"):
            problems.append(f"{where}: evidence_commands 第 {i} 条缺 cmd")


def _check_entry(case, path, where, doc, schema, problems, warnings, seen):
    cid = case.get("id")
    if not cid:
        problems.append(f"{where}: 条目缺 id")
        return
    if str(cid) != path.stem:
        problems.append(f"{where}: 条目 id {cid!r} 与文件名 {path.stem!r} 不一致")

    for key in schema.get("required") or []:
        if key not in case:
            problems.append(f"{where}#{cid}: 缺必填字段 {key}")

    values = (schema.get("category") or {}).get("values") or []
    category = case.get("category")
    if values and category not in values:
        problems.append(f"{where}#{cid}: category {category!r} 不在 {values}")

    verified = case.get("verified")
    if not isinstance(verified, bool):
        problems.append(f"{where}#{cid}: verified 必须是 true 或 false")
        verified = False

    sig = case.get("signature")
    branches = {}
    if not isinstance(sig, dict) or not sig.get("primary"):
        problems.append(f"{where}#{cid}: signature.primary 必填")
    else:
        for branch in ("primary", "fallback"):
            if sig.get(branch):
                rx = _compile(sig[branch], f"{where}#{cid}: signature.{branch}", problems)
                if rx is not None:
                    branches[branch] = rx

    samples = case.get("sample_log")
    if not isinstance(samples, list) or not all(isinstance(s, str) and s.strip() for s in samples):
        problems.append(f"{where}#{cid}: sample_log 应为非空字符串组成的列表")
        samples = []
    if verified and not samples:
        problems.append(f"{where}#{cid}: verified 为 true 时 sample_log 不能为空")

    hits = {}
    if samples and branches:
        for branch, rx in branches.items():
            hits[branch] = [i for i, s in enumerate(samples) if rx.search(s)]
        primary_hits = set(hits.get("primary", []))
        for branch in ("primary", "fallback"):
            if branch not in branches:
                continue
            if not hits.get(branch):
                msg = f"{where}#{cid}: 没有样本命中 signature.{branch}"
                (problems if verified else warnings).append(msg)
        if "fallback" in branches and hits.get("fallback") and verified:
            own = [i for i in hits["fallback"] if i not in primary_hits]
            if not own:
                problems.append(
                    f"{where}#{cid}: fallback 没有只命中自己的样本——同一段日志两个分支都命中时，"
                    "fallback 等于没被验证（补一个只含 fallback 特征的样本）"
                )

    _check_actions(case.get("actions"), f"{where}#{cid}", problems)
    _check_commands(case.get("evidence_commands"), f"{where}#{cid}", problems)

    evidence_level = case.get("evidence_level")
    if evidence_level is not None and evidence_level not in EVIDENCE_LEVELS:
        problems.append(f"{where}#{cid}: evidence_level {evidence_level!r} 非法（合法：{sorted(EVIDENCE_LEVELS)}）")
    if case.get("verified") and evidence_level is None:
        warnings.append(f"{where}#{cid}: 缺 evidence_level，按 inferred 处理（只能到待确认）")
    confirm = case.get("confirm_with")
    if confirm is not None:
        if (not isinstance(confirm, dict) or not confirm.get("cmd")
                or not isinstance(confirm.get("expect"), str) or not confirm.get("expect")):
            problems.append(f"{where}#{cid}: confirm_with 应含 cmd 与 expect（expect 为非空字符串）")
    differential = case.get("differential")
    if differential is not None and not isinstance(differential, str):
        problems.append(f"{where}#{cid}: differential 应为字符串")
    severities = {a.get("severity") for a in (case.get("actions") or []) if isinstance(a, dict)}
    if "service-affecting" in severities and confirm is None:
        warnings.append(f"{where}#{cid}: service-affecting 条目没有 confirm_with，只能到待确认")

    variants = case.get("variants")
    if variants is not None:
        if not isinstance(variants, list) or not variants:
            problems.append(f"{where}#{cid}: variants 应为非空列表")
        else:
            for i, variant in enumerate(variants, 1):
                vwhere = f"{where}#{cid}: variants 第 {i} 条"
                if not isinstance(variant, dict):
                    problems.append(f"{vwhere}: 不是映射")
                    continue
                plats = variant.get("platforms")
                if not isinstance(plats, list) or not plats or not all(
                        isinstance(x, str) and x for x in plats):
                    problems.append(f"{vwhere}: platforms 应为非空字符串列表")
                extra = set(variant) - {"platforms", "actions", "evidence_commands", "symptoms", "cause"}
                if extra:
                    problems.append(f"{vwhere}: 不允许的字段 {sorted(extra)}（只写平台专属的动作与命令）")
                if "actions" in variant:
                    _check_actions(variant["actions"], vwhere, problems)
                if "evidence_commands" in variant:
                    _check_commands(variant["evidence_commands"], vwhere, problems)

    if not case.get("source"):
        problems.append(f"{where}#{cid}: source 必填")
    if not DATE_RE.match(str(case.get("last_verified") or "")):
        problems.append(f"{where}#{cid}: last_verified 应为 YYYY-MM-DD")

    projection = schema.get("index_projection") or {}
    for key in ("sig", "tags"):
        exprs = projection.get(key) or []
        if exprs and not any(
            resolve_path(case, doc, expr) not in (None, "", [], {}) for expr in exprs
        ):
            problems.append(
                f"{where}#{cid}: index_projection.{key} 的 {exprs} 都取不到值"
            )

    if isinstance(sig, dict) and sig.get("primary"):
        key = re.sub(r"\s+", "", str(sig["primary"]))
        if key in seen:
            warnings.append(f"{where}#{cid}: 与 {seen[key]} 的 signature.primary 相同")
        else:
            seen[key] = f"{where}#{cid}"


def entry_problems(root: Path, domains, warnings) -> list:
    problems = []
    prefixes = root_prefixes(domains)
    default = default_domain(domains)
    seen = {}
    checked_schemas = set()
    for path, rel in iter_case_files(root):
        if any(part.startswith("_") for part in Path(rel).parts):
            continue          # _meta/ 放域声明，不是条目
        name = domain_of(rel, prefixes)
        if not name or name == default:
            continue
        domain = lookup(domains, name)
        schema = load_entry_schema(root, domain)
        where = (Path("knowledge") / rel).as_posix()
        if not schema:
            problems.append(f"{where}: 域 {name} 的 entry_schema 读不出来")
            continue
        if name not in checked_schemas:
            checked_schemas.add(name)
            projection = schema.get("index_projection")
            if not isinstance(projection, dict) or not projection.get("sig"):
                problems.append(
                    f"{where}: 域 {name} 的 entry_schema 缺 index_projection.sig"
                    "（索引行的 sig 列取哪些字段没有声明）"
                )
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            problems.append(f"{where}: YAML 解析失败（{exc}）")
            continue
        if not isinstance(doc, dict):
            problems.append(f"{where}: 顶层不是映射")
            continue
        for key in schema.get("file_required") or []:
            if not doc.get(key):
                problems.append(f"{where}: 缺文件级必填字段 {key}")
        cases = doc.get("cases")
        if not isinstance(cases, list) or not cases:
            problems.append(f"{where}: `cases` 必须是非空列表")
            continue
        for case in cases:
            if not isinstance(case, dict):
                problems.append(f"{where}: cases 条目不是映射")
                continue
            _check_entry(case, path, where, doc, schema, problems, warnings, seen)
    return problems


def check(root: Path):
    domains = load_registry(root)
    problems = registry_problems(root, domains)
    warnings = []
    if domains:
        problems.extend(entry_problems(root, domains, warnings))
    return problems, warnings


def main():
    ap = argparse.ArgumentParser(description="域注册表与签名条目校验")
    ap.add_argument("--check", action="store_true", help="CI 模式（输出与退出码同其他校验脚本）")
    ap.add_argument("--root", default=None, help="仓库根（默认本脚本上一级）")
    args = ap.parse_args()

    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent.parent
    problems, warnings = check(root)
    for w in warnings:
        print(f"  ⚠ {w}")
    for p in problems:
        print(f"  ✗ {p}")
    if problems:
        print(f"check_signature_entry: {len(problems)} 个问题")
        return 1
    print(f"check_signature_entry: 通过（{len(warnings)} 条提醒）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
