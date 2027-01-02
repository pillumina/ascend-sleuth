#!/usr/bin/env python3
# verify_case_draft.py —— case 草稿/知识库的结构校验（无 checker 的缺口补位）
#
# 为什么需要（实测缺口）：to-postmortem 的流程里有「步骤 4 语义校验」，但**没有对应的
# 确定性工具**——本次写 VLLM-ASC-12430 草稿时，写侧连犯三类字段级错误且都逃过了产出：
#   ① 正文里把 CANN 打成 "CANNN"（错别字，任何检查都不看正文）；
#   ② YAML 双引号标量里内嵌裸 `"`，整份草稿解析失败——直到 groom 才发现；
#   ③ `diagnosis` 漏了「前提核验」这一步，是复核时补的，不是写时被拦下的。
# 三类的共同点：**机械可判、且确定性影响下游**（解析失败 → 索引重建整条链红；
# 字段缺失/枚举错 → 阶段一筛不到、阶段二判不了）。CI 的 build_index 只在 case 进
# knowledge/ 后才会解析它，草稿在 inbox 期间完全没有门。
#
# 本脚本补的就是这段：草稿（inbox）与正式库（knowledge/）同一套判据。
#
# 判据（只做机械可判项，判断性的不碰——原则六）：
#   P0 解析：YAML 可解析（解析失败即红）
#   P0 结构：顶层 cases 为非空 list；每条含必需字段；字段非空
#   P0 枚举：category / severity / fix_type 取值合法
#   P0 交叉：ref_knowledge 的 ref 必须存在于 references/ 且 status: active；role 合法
#   P0 指针：source_ref.repo 必须写成 org/repo，且能在 source-catalog.d 里解析到（fast_path: false 也算）
#   P0 判别式：quickly_check.primary 必须有 command_template 与 expected；
#              expected 的 `regex:` 部分必须可编译；不得含空分支（如 `foo|`——恒真，
#              会让该 case 对任何输入都成为候选，实测 VLLM-ASC-11312 即此形态）
#   P1 诊断：diagnosis 为非空 list，每步含 check
#
# 用法：
#   python3 scripts/verify_case_draft.py <file-or-dir> [...]   # 校验指定草稿/目录
#   python3 scripts/verify_case_draft.py --all                 # 校验 knowledge/ 全库
#   python3 scripts/verify_case_draft.py --all --check         # 同（CI 模式，对称其余校验脚本）
#
# 退出码：0 = 全通过；1 = 有 P0 失败；2 = 仅 P1 提示
#
# 依赖：PyYAML

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

try:
    import yaml  # noqa: F401
except ImportError:
    sys.exit("需要 PyYAML：pip install pyyaml")

import _domains
from _cli import main_entry
from _entry import iter_case_files
from _yaml import load_file  # noqa: E402  （解析后端单一事实源）
from exec_log_path import resolve_traces
from _trace_state import case_kind, derive, is_terminal, load_vocab  # noqa: E402  （traces/ 锚主检出，worktree 里没有）
import source_catalog  # noqa: E402  （source_ref 指针要能在源码仓目录里解析）
from verify_references import is_entry_file  # noqa: E402  （词条判定只有一处定义：跳过生成物与 `_` 目录）

VALID_ROLES = {"signature-source", "fix-methodology", "root-cause-context"}
VALID_CATEGORIES = {"interrupt", "precision", "performance"}
VALID_SEVERITIES = {"benign", "service-affecting", "data-loss-risk"}
VALID_FIX_TYPES = {"env-var", "config-change", "code-patch", "pending-investigation"}

_ENTRY_ID_CACHE = {}


def entry_ids(root: Path | None) -> set:
    """非默认域的条目 id；`related_entries` 的校验分母。"""
    if root is None:
        return set()
    key = str(root.resolve())
    if key in _ENTRY_ID_CACHE:
        return _ENTRY_ID_CACHE[key]
    ids = set()
    domains = _domains.load_registry(root)
    default = _domains.default_domain(domains)
    prefixes = _domains.root_prefixes(domains)
    for path, rel in iter_case_files(root):
        name = _domains.domain_of(rel, prefixes)
        if not name or name == default:
            continue
        if any(part.startswith("_") for part in Path(rel).parts):
            continue
        try:
            doc = load_file(path) or {}
        except yaml.YAMLError:
            continue
        if not isinstance(doc, dict):     # 顶层是列表或标量的坏文件：跳过，不中断整轮枚举
            continue
        for case in doc.get("cases") or []:
            if isinstance(case, dict) and case.get("id"):
                ids.add(str(case["id"]))
    _ENTRY_ID_CACHE[key] = ids
    return ids


REQUIRED_FIELDS = ("id", "title", "category", "symptoms", "quickly_check",
                   "diagnosis", "root_cause", "fix", "severity", "fix_type")

# 升格闸门（EV-2026-097）：自诊断 case 默认须反馈闭环，未闭环则只认强外部证据并走 owner 双签。
# 为什么按来源分：issue-ingest 管道 case 的"闭环"是维护者结论 / fix PR 已经替它确认过
# （其 verification 档位即证明），现场没有 session 可闭环；自诊断 case 没有任何外部验证，
# 纯推断档（investigation）升格等于把猜测写进知识库。
STRONG_EVIDENCE = {"upstream-fix-merged", "upstream-maintainer-confirmed",
                   "upstream-official-doc", "engineer-report"}
WEAK_EVIDENCE = {"investigation", None, ""}

# 「无命中」的判定必须与诊断面板的 `activeCaseKindOf` 同源（见 is_no_hit_case）：
# 占位串与字面量空值都不是 case id。两处判据分家会造出"面板说已闭环、闸门拦下"的反例。
EMPTY_CASE = re.compile(r"^(null|none|nil|n/?a|unknown)$", re.I)
# 与面板、写入口同一口径：非空且非占位串即命中（`_trace_state.case_kind`）。
VOCAB = load_vocab(Path(__file__).resolve().parents[1])
PLACEHOLDER_CASE = re.compile(r"^pending[-_]investigation\b", re.I)


def load_reference_index(root: Path):
    """references/ 下所有词条的 id → (status, path)。用于校验 ref_knowledge 悬挂/非 active。"""
    index = {}
    refs = root / "references"
    if not refs.is_dir():
        return index
    for path in sorted(refs.rglob("*.yaml")):
        # 生成物：`_` 前缀文件（_types / _summary-index / _code-gaps）与 `_` 前缀目录
        # （`_procedure-index/` 的流程分片）。分片里也有 `id`/`type` 字段（它们是选择器行），
        # 混进词条索引会让词条数与 ref_knowledge 校验都指向不该进诊断上下文的东西。
        # 判据只在 verify_references 定义一处：它按 references/ 内的相对路径判，检出目录
        # 的祖先带 `_` 前缀时不至于把整层词条漏掉。
        if not is_entry_file(path, refs):
            continue
        try:
            data = load_file(path)
        except Exception:
            continue
        if isinstance(data, dict) and data.get("id") and data.get("type"):
            index[data["id"]] = (data.get("status"), path)
    return index


def check_regex(expected: str, where: str, fail):
    """expected 形如 `regex:<pat>`；校验可编译且无空分支（空分支恒真）。"""
    if not isinstance(expected, str) or not expected.strip():
        fail(f"{where}: expected 为空")
        return
    pat = expected[len("regex:"):] if expected.startswith("regex:") else expected
    try:
        re.compile(pat)
    except re.error as exc:
        fail(f"{where}: expected 的 regex 不可编译（{exc}）：{expected!r}")
        return
    # 空分支：顶层或分组内的 `|` 两侧为空，如 `foo|`、`a|b|`、`(|x)`
    if re.search(r"(\|(?=[|)])|(?<=[|(])\|)", pat) or pat.endswith("|"):
        fail(f"{where}: expected 含空分支（恒真，会让该 case 对任何输入都成为候选）：{expected!r}")


def check_case_shape(case, where, fail, root):
    """派发和入库共用。知识快照包含条目库，不包含 references 和现场记录。"""
    for field in REQUIRED_FIELDS:
        if field not in case or case[field] in (None, "", [], {}):
            fail(f"{where}: 缺必需字段或为空 `{field}`")

    if case.get("category") not in VALID_CATEGORIES:
        fail(f"{where}: category 非法 `{case.get('category')}`（合法：{sorted(VALID_CATEGORIES)}）")
    if case.get("severity") not in VALID_SEVERITIES:
        fail(f"{where}: severity 非法 `{case.get('severity')}`（合法：{sorted(VALID_SEVERITIES)}）")
    related = case.get("related_entries")
    if related is not None:
        if not isinstance(related, list) or not all(isinstance(x, str) and x for x in related):
            fail(f"{where}: related_entries 应为非空字符串组成的列表")
        else:
            known = entry_ids(root)
            for rid in related:
                if rid not in known:
                    fail(f"{where}: related_entries 指向不存在的条目 `{rid}`（只认非默认域的条目 id）")
    if case.get("fix_type") not in VALID_FIX_TYPES:
        fail(f"{where}: fix_type 非法 `{case.get('fix_type')}`（合法：{sorted(VALID_FIX_TYPES)}）")

    qc = case.get("quickly_check")
    if isinstance(qc, dict):
        for key in ("primary", "fallback"):
            branch = qc.get(key)
            if branch is None:
                if key == "primary":
                    fail(f"{where}: quickly_check 缺 primary")
                continue
            if not isinstance(branch, dict):
                fail(f"{where}: quickly_check.{key} 不是映射")
                continue
            for sub in ("command_template", "expected"):
                if not branch.get(sub):
                    fail(f"{where}: quickly_check.{key} 缺 `{sub}`")
            if branch.get("expected"):
                check_regex(branch["expected"], f"{where} quickly_check.{key}", fail)
    elif "quickly_check" in case:
        fail(f"{where}: quickly_check 不是映射")

    steps = case.get("diagnosis")
    if isinstance(steps, list):
        if not steps:
            fail(f"{where}: diagnosis 为空")
        for i, step in enumerate(steps, 1):
            # 步骤有两种形态：判别式（check）与命令式（command_template + expected），
            # 允许任一种；两者都没有才是空步。schema 见 CLAUDE.md 的 case schema 节。
            if not isinstance(step, dict):
                fail(f"{where}: diagnosis 第 {i} 步不是映射")
                continue
            if not any(step.get(k) for k in ("check", "command_template", "expected")):
                fail(f"{where}: diagnosis 第 {i} 步既无 `check` 也无 `command_template`/`expected`（空步）")
    elif "diagnosis" in case:
        fail(f"{where}: diagnosis 不是列表")


def check_case(case, path: Path, ref_index: dict, fail, warn, root: Path | None = None):
    cid = case.get("id") or "<无 id>"
    where = f"{path.name}#{cid}"
    check_case_shape(case, where, fail, root)
    for entry in case.get("ref_knowledge") or []:
        if not isinstance(entry, dict):
            fail(f"{where}: ref_knowledge 条目不是映射")
            continue
        rid, role = entry.get("ref"), entry.get("role")
        if role not in VALID_ROLES:
            fail(f"{where}: ref_knowledge role 非法 `{role}`（合法：{sorted(VALID_ROLES)}）")
        if rid not in ref_index:
            fail(f"{where}: ref_knowledge 悬挂引用 `{rid}`（references/ 下无此 id）")
        elif ref_index[rid][0] != "active":
            fail(f"{where}: ref_knowledge 指向非 active 词条 `{rid}`（status={ref_index[rid][0]}）")

    check_source_ref(case, path, root or Path(__file__).resolve().parent.parent, fail, warn)


_CATALOGS: dict = {}
_CATALOG_WARNED: set = set()


def catalog_for(root: Path):
    """按仓库根加载源码仓目录；目录不存在时返回 None（私有部署没有它时只给警告）。"""
    root = Path(root)
    if root not in _CATALOGS:
        data_dir = source_catalog.default_dir(root)
        _CATALOGS[root] = source_catalog.load_catalog(data_dir) if data_dir.is_dir() else None
    return _CATALOGS[root]


def check_source_ref(case, path: Path, root: Path, fail, warn):
    """source_ref 是代码指针：repo 要写成 org/repo，且能在源码仓目录里解析到。"""
    raw = case.get("source_ref")
    if raw is None:
        return
    entries = raw if isinstance(raw, list) else [raw]
    label = f"{path.name}#{case.get('id') or '<无 id>'} source_ref"
    if not entries:
        fail(f"{label}: 不能是空列表（要么写指针，要么删掉该字段）")
        return
    cat = catalog_for(root)
    if cat is not None and cat.problems and root not in _CATALOG_WARNED:
        _CATALOG_WARNED.add(root)
        for problem in cat.problems:
            warn(f"source_ref: 源码仓目录有问题——{problem}")
    for index, entry in enumerate(entries, 1):
        where = f"{label}[{index}]" if len(entries) > 1 else label
        if not isinstance(entry, dict):
            fail(f"{where}: 不是映射")
            continue
        repo = entry.get("repo")
        if not isinstance(repo, str) or not repo.strip():
            fail(f"{where}: 缺 repo")
            continue
        repo = repo.strip()
        if not re.fullmatch(r"[^/\s]+/[^/\s]+", repo):
            fail(f"{where}: repo 要写成 org/repo（现在是 `{repo}`）")
            continue
        if cat is None:
            warn(f"{where}: 源码仓目录不可用，跳过 repo 解析校验")
            continue
        if cat.lookup(repo)[1] is None and cat.sources_for(repo) is None:
            fail(f"{where}: repo `{repo}` 不在源码仓目录（source-catalog.d）")
        ref = entry.get("ref")
        if ref is not None and (not isinstance(ref, str) or not ref.strip()):
            fail(f"{where}: ref 为空或不是字符串")


def case_source_session_of(case):
    """草稿的 source_session；缺则 None（→ 视为管道 case，升格闸门不适用）。"""
    v = case.get("source_session")
    return v if isinstance(v, str) and v else None


def is_no_hit_case(active_case):
    """`active_case` 是不是「没有命中」——判据与诊断面板的 `activeCaseKindOf` 同源。

    占位串（`pending-investigation` 系）与字面量空值（`null` / `none` / `N/A`）都不是 case id。
    两处不同源会造出可跑通的反例：同一份 trace 面板判「已闭环」、闸门判「未闭环」并拦下，
    而这类单正是面板「待沉淀」批量入口会选中的那些。
    """
    v = str(active_case or "").strip()
    return (not v) or bool(EMPTY_CASE.match(v)) or bool(PLACEHOLDER_CASE.match(v))


def trace_closure(root: Path, sid: str):
    """来源 trace 的闭环信号：`feedback.outcome` / `status` / `active_case`。

    闭环有两条轴（词表见仓库根 `trace-status.yaml`）：
      - 命中 case：`feedback.outcome == resolved`（feedback 轴记"那个 case 的 fix 行不行"）；
      - 无命中 case：没有 case 可归属，结果只记 `status: resolved`（它表示"这单已收尾、根因
        定位明确"，不表示 fix 生效；无命中单本来就没有 case 的 fix 可验证，所以收尾即闭环）。
        面板的闭环命令就是这么写的：不写 feedback。此前闸门只读 feedback，导致"无命中但已收尾"
        的新形态 case 永远过不了闸——而这类恰是知识增长的主路径（无命中才会产出新 case）。

    `traces/` 是 gitignored 的共享运行时件、锚在主检出——worktree 里通常不存在，故必须走
    `resolve_traces()` 解析，不能假定 `<root>/traces/`。取不到返回 None（按未闭环处理）。
    """
    traces_dir = resolve_traces(root)
    p = Path(traces_dir) / (sid + ".yaml")
    if not p.exists():
        return None
    try:
        d = load_file(p) or {}
    except Exception:
        return None
    fb = d.get("feedback") or {}
    if not isinstance(fb, dict):
        fb = {}
    active = d.get("active_case")
    # 「是否闭环」只由判据库算一次：命中单看反馈结果、无命中单看状态（两条轴的口径在
    # `_trace_state.derive` 里）。闸门不再自己复写一遍，避免与面板/结算分叉。
    return {
        "outcome": fb.get("outcome"),
        "status": d.get("status"),
        "active_case": str(active) if active is not None else None,
        "closed": bool(derive(d, set())["closed"]),
    }


def gate_case(case, path: Path, root: Path, fail, warn):
    """升格闸门（EV-2026-097）。返回 'pass' | 'cosign' | 'block' | 'skip'。"""
    cid = case.get("id") or "<无 id>"
    where = f"{path.name}#{cid}"
    sid = case_source_session_of(case)
    if not sid:
        # 管道 case：外部验证已构成闭环证据，闸门不适用（保持既有行为）
        return "skip"

    tr = trace_closure(root, sid) or {}
    outcome = tr.get("outcome")
    status = tr.get("status")
    # 无命中单的闭环由 status 承载（status: resolved = 已收尾，与"fix 生效"无关）；但**只在
    # 没有显式反馈结论时**——status 不能覆盖 not_resolved / partial / pending（那些是"明确
    # 没闭环"或"还没回报"）。
    closed = bool(tr.get("closed"))
    ver = (case.get("verification") or {}).get("source")

    if closed or outcome == "resolved":
        return "pass"
    if ver in STRONG_EVIDENCE:
        warn(f"{where}: 自诊断且未闭环（来源 trace feedback.outcome={outcome}, "
             f"status={status}, active_case={tr.get('active_case')}），"
             f"但 verification={ver} 属强外部证据档 → **需 owner 双签**方可升格（C 方案例外）")
        return "cosign"
    fail(f"{where}: 自诊断且未闭环（来源 trace feedback.outcome={outcome}, status={status}）、"
         f"verification={ver}。目前只有推断，暂不能入库。请等现场确认修复生效后更新来源记录"
         f"（命中案例时将 feedback.outcome 设为 resolved，未命中时将 status 设为 resolved）。"
         f"如需在结单前入库，须先补充强外部证据（上游修复 PR、维护者确认、官方文档或工程师实测反馈），"
         f"再由两位负责人共同批准。")
    return "block"


def gate_promotion(case, path, root, fail, warn):
    """先核对单案例审核，再按来源检查结单或外部证据。普通结构检查不依赖本机队列。"""
    from groom_causality import promotion_issue
    from groom_common import load_assessment, shared_inbox

    key = path.parent.name if path.name == "case.yaml" else path.name.removesuffix(".case.yaml")
    try:
        doc = load_assessment(shared_inbox(root), key)
        issue = promotion_issue(doc, path, case)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        issue = f"无法核对审核记录（{exc}）"
    if issue:
        fail(f"{path.name}：不能升格。{issue}")
        return "block"
    return gate_case(case, path, root, fail, warn)


def check_file(path: Path, ref_index: dict, fail, warn, root: Path | None = None):
    try:
        data = load_file(path)
    except Exception as exc:
        fail(f"{path}: YAML 解析失败 —— {exc}")
        return
    if not isinstance(data, dict) or "cases" not in data:
        fail(f"{path}: 顶层缺 `cases` 键")
        return
    cases = data["cases"]
    if not isinstance(cases, list) or not cases:
        fail(f"{path}: `cases` 必须是非空列表")
        return
    for case in cases:
        if not isinstance(case, dict):
            fail(f"{path}: cases 条目不是映射")
            continue
        check_case(case, path, ref_index, fail, warn, root)


def is_generated_view(path: Path, kb_dir: Path) -> bool:
    """检索视图与生成物：`_` 开头的文件名，或 `knowledge/` 下的 `_index*` 目录。

    为什么按 `knowledge/` 内的相对路径判而不是绝对路径 `parts`：祖先目录名以 `_index`
    开头时（如检出在 `C:\\_index-work\\ascend-sleuth`），绝对路径判会把整层知识文件都
    当成视图滤掉，`--all` 以「无目标文件（跳过）」退出 0——一份没校验的库看起来很干净。

    视图只存在于库内：`knowledge/` 之外的文件不按视图处理，哪怕所在目录叫 `_index*`。
    这类文件是调用方点名要看的那一个，不该被目录名吞掉。"""
    if path.name.startswith("_"):
        return True
    try:
        parts = path.resolve().relative_to(kb_dir.resolve()).parts[:-1]
    except ValueError:
        return False
    return any(part.startswith("_index") for part in parts)


def collect_targets(root: Path, args):
    paths = []
    if args.all:
        paths.extend(sorted((root / "knowledge").rglob("*.yaml")))
    for t in args.targets:
        p = Path(t)
        if not p.is_absolute():
            p = (Path.cwd() / p).resolve()
        if p.is_dir():
            # 从目录扫描草稿时排除配套的来源记录。正式库和显式点名的文件照常检查。
            for entry in sorted(p.rglob("*.yaml")):
                if not entry.is_relative_to(root / "knowledge"):
                    if entry.name == "sources.yaml" and entry.with_name("case.yaml").is_file():
                        continue
                    if entry.name.endswith(".sources.yaml") and entry.with_name(
                            entry.name.removesuffix(".sources.yaml") + ".case.yaml").is_file():
                        continue
                paths.append(entry)
        else:
            paths.append(p)
    # 非默认域的条目按域声明校验（scripts/check_signature_entry.py），不走软件 case 的
    # 必填字段与三个枚举——两套字段不同，混在一处会把硬件条目判成缺 quickly_check。
    domains = _domains.load_registry(root)
    default = _domains.default_domain(domains)
    prefixes = _domains.root_prefixes(domains)
    skip_heads = {head for head, name in prefixes.items() if name != default}
    kb_root = (root / "knowledge").resolve()

    def under_other_domain(p: Path) -> bool:
        try:
            rel = p.resolve().relative_to(kb_root)
        except ValueError:
            return False
        return bool(rel.parts) and rel.parts[0] in skip_heads

    # 跳过检索视图与生成物：knowledge/_index*/ 下是视图（文件名如 training__verl.yaml，
    # 不以 `_` 开头，故必须按目录判），不是 case 本体。
    return [p for p in paths if not is_generated_view(p, kb_root) and not under_other_domain(p)]


def main():
    root = Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description="case 草稿/知识库结构校验")
    ap.add_argument("targets", nargs="*", help="草稿文件或目录（缺省配合 --all）")
    ap.add_argument("--all", action="store_true", help="校验 knowledge/ 全库")
    ap.add_argument("--root", default=None, help="仓库根（闸门读 traces/ 用；默认当前目录）")
    ap.add_argument("--check", action="store_true", help="CI 模式（输出口径与其他校验脚本一致）")
    ap.add_argument("--gate", action="store_true",
                    help="升格闸门（用 --root 指定仓库根以读 traces/；默认当前目录）。"
                         "所有草稿须通过单案例因果审核，带 source_session 时另查结单状态")
    args = ap.parse_args()

    if not args.all and not args.targets:
        ap.error("给至少一个目标，或用 --all")

    targets = collect_targets(root, args)
    targets = [p for p in targets if p.exists()]
    if args.gate and (not targets or any(not Path(t).exists() for t in args.targets)):
        print("verify_case_draft: 找不到待升格的草稿，请核对路径", file=sys.stderr)
        return 1
    if not targets:
        print("verify_case_draft: 无目标文件（跳过）")
        return 0

    ref_index = load_reference_index(root)
    fails, warns = [], []

    def fail(msg):
        fails.append(msg)

    def warn(msg):
        warns.append(msg)

    for path in targets:
        check_file(path, ref_index, fail, warn, root)

    # 升格闸门（EV-2026-097）：结构检查之外，另判「自诊断 case 是否够格升格」
    gate_stats = None
    if args.gate:
        gate_root = Path(args.root).resolve() if getattr(args, "root", None) else Path.cwd()
        stats = {"pass": 0, "cosign": 0, "block": 0, "skip": 0}
        for path in targets:
            try:
                data = load_file(path)
            except Exception:
                continue
            for case in (data or {}).get("cases") or []:
                if isinstance(case, dict):
                    stats[gate_promotion(case, path, gate_root, fail, warn)] += 1
        gate_stats = stats

    for w in warns:
        print(f"  ⚠ {w}")
    for m in fails:
        print(f"  ✗ {m}")

    if gate_stats is not None:
        print(f"  升格闸门：通过 {gate_stats['pass']} · 需双签 {gate_stats['cosign']} · "
              f"拦下 {gate_stats['block']} · 免查结单（管道 case）{gate_stats['skip']}")

    if fails:
        print(f"verify_case_draft: {len(fails)} 个问题（{len(targets)} 个文件）")
        return 1
    print(f"verify_case_draft: 通过（{len(targets)} 个文件；references 索引 {len(ref_index)} 条）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
