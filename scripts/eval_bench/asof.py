"""as-of 沙箱基元：把代码仓或 ascend-sleuth 知识库恢复到某个历史时刻，并生成盲化题面。

两条路：
- 源码仓：`git archive` 导出截止时间前最后一个 commit（或显式指定的 commit），不带 `.git`，
  并检查修复 commit 不在导出历史的祖先链里。
- ascend-sleuth 知识库：同样优先走 git 历史；再按题目剥离 issue 相关条目（正文、索引分片、
  生成物 `knowledge/_index.yaml` 一起清）。

题面盲化：去掉 `expected`、修复 PR 与 issue 标题，样本 id 用哈希别名，元数据不带分层标签。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Iterable

import yaml


def _find_repo_root(start: Path) -> Path:
    for parent in (start, *start.parents):
        if (parent / ".git").exists() or (parent / "scripts" / "evolve").is_dir():
            return parent
    return start.parents[2] if len(start.parents) > 2 else start.parent


_DATE_PATTERNS = (
    re.compile(r"(?:created_at|updated_at|date|discovered_at|verified_at)\s*:\s*['\"]?(\d{4}-\d{2}-\d{2})"),
    re.compile(r"转正[：:]\s*knowledge-groom\s+(\d{4}-\d{2}-\d{2})"),
    re.compile(r"\b(\d{4}-\d{2}-\d{2})\b"),
)
_QUARTER_RE = re.compile(r"^(\d{4})-Q([1-4])$")
_SLEUTH_READ_SIDE = (
    "skills",
    "knowledge",
    "references",
    "domain-packs",
    "triage-tree.d",
    "domains.yaml",
    "triage-tree.yaml",
    "AGENTS.md",
    "CLAUDE.md",
)
_STATE_FILES = (
    "ingest-state.json",
    "reference-ingest-state.json",
    "trace-status.yaml",
)
_STATE_DIRS = ("metrics", ".s2-replay", "traces")

ORIGIN_KEY_RE = re.compile(
    r"^(?:github|gitcode):[^#\s]+#\d+$"
    r"|^internal:inc-\d{8}-[0-9a-f]{6,12}$",
)
"""来源指纹的两种合法形态：开源 `github:owner/repo#123` / `gitcode:owner/repo#123`，
内部 `internal:inc-YYYYMMDD-<hex>`。

训练域（MindSpeed、verl）与硬件域的故障没有公开的 GitHub 号，此前防泄题剥离与
封存检查对它们是盲的；这道指纹给每道题 / 每个样本一个可选的统一来源标识。
正则整体锚定（`^` / `$`），判定入口是 `is_valid_origin_key`。
"""

_PREFIX_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:MSLLM|VERL|COMMON)-(\d+)(?![A-Za-z0-9_])"
    r"|(?<![A-Za-z0-9_])hw-([a-z0-9][a-z0-9-]*)",
)
"""全领域前缀编号：训练域 `MSLLM-` / `VERL-`、通用域 `COMMON-`、硬件域 `hw-`。

这些编号与 vllm-ascend 的 GitHub 号形态不同，剥离与封存检查原先只认 GitHub 号。
"""


def is_valid_origin_key(s: Any) -> bool:
    """`s` 是否是合法来源指纹（`ORIGIN_KEY_RE` 的两种形态之一）。"""
    return bool(ORIGIN_KEY_RE.fullmatch(str(s or "")))


def _cutoff_date(cutoff_utc: str) -> str:
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", str(cutoff_utc).strip())
    if not m:
        msg = f"Invalid cutoff_utc timestamp (expected ISO YYYY-MM-DD...): {cutoff_utc!r}"
        raise ValueError(msg)
    return m.group(1)


def _extract_entry_date(text: str) -> str | None:
    for pat in _DATE_PATTERNS[:2]:
        m = pat.search(text)
        if m:
            return m.group(1)
    return None


def _references_issue(text: str, issue_number: int) -> bool:
    num = str(issue_number)
    return bool(
        re.search(rf"(?:issues|pull)/{num}(?![A-Za-z0-9_])", text)
        or re.search(rf"(?<![A-Za-z0-9_])VLLM-ASC-{num}(?![A-Za-z0-9_])", text)
        or re.search(rf"vllm-ascend#{num}(?![A-Za-z0-9_])", text),
    )


def _references_origin(text: str, origin_key: str) -> bool:
    """`text` 是否字面引用了 `origin_key`（大小写敏感）。

    指纹是完整标识（`internal:inc-20270101-a1b2c3d4` 或 `github:owner/repo#123`），
    出现即视为题面引用了那个来源。
    """
    key = str(origin_key or "")
    return bool(key) and key in str(text or "")


def _references_any_prefix(text: str) -> bool:
    """`text` 是否引用了任一全领域前缀编号（`MSLLM-` / `VERL-` / `COMMON-` / `hw-`）。

    硬件域的 `hw-` 标识没有数字部分，它靠指纹通道（`_references_origin` 的字面匹配）
    剥离；这里只回答「题面是否出现了这类前缀编号」。
    """
    return bool(_PREFIX_REF_RE.search(str(text or "")))


def _references_prefixed(text: str, number: int) -> bool:
    """`text` 是否用训练域 / 通用域前缀引用了 `number`（如 `MSLLM-1234`）。"""
    num = re.escape(str(number))
    return bool(
        re.search(
            rf"(?<![A-Za-z0-9_])(?:MSLLM|VERL|COMMON)-{num}(?![A-Za-z0-9_])",
            str(text or ""),
        ),
    )


_PR_CITE_RE = re.compile(r"(?:pull/|#|(?<![A-Za-z0-9_])PR\s*(?:[:#]\s*|\s+))(\d{3,6})(?![A-Za-z0-9_])")
r"""PR 引用的词法形态：`pull/N`、`#N`、`PR #N`、`PR:N`、裸写 `PR N`。

单捕获组，`findall` 直接得到数字串。`PR` 分支用 ASCII 环视做边界而不是 `\b`：Python 3 默认
Unicode 模式下 `\b` 把汉字当 `\w`，会漏掉 `含PR 11459的修复`；而 `(?<![A-Za-z0-9_])` 既放行汉字
紧邻，又拦住 `950PR 1784`（昇腾芯片型号后接算力数字）这类词尾误命中。`\s+` 允许换行，所以
YAML 折行的 `fix PR\n      11459` 也能命中。
"""

_PR_QUALIFIED_CITE_RE = re.compile(
    r"(?:(?P<owner>[A-Za-z0-9_.-]+)/)?(?P<repo>[A-Za-z0-9_.-]+)/pull/(?P<num_pull>\d{3,6})(?![A-Za-z0-9_])"
    r"|(?:(?P<owner2>[A-Za-z0-9_.-]+)/)?(?P<repo2>[A-Za-z0-9_.-]+)#(?P<num_hash>\d{3,6})(?![A-Za-z0-9_])",
)
"""带显式仓库前缀的 PR 引用：`owner/repo#N`、`repo#N`、`owner/repo/pull/N`、`repo/pull/N`。

与 `_PR_CITE_RE` 分开，因为需要同时取到仓库名与编号；裸引用（`#N`、`pull/N`、`PR #N`）仍由
`_PR_CITE_RE` 匹配。`PR#N` 里的 `PR` 是关键字不是仓库名，交给裸引用分支。
"""


class _PrRef(int):
    """带仓库来源的 PR 号；按 int 比较与哈希，兼容既有返回 `tuple[int, ...]` 的调用方。"""

    repo: str | None

    def __new__(cls, value: int, repo: str | None = None) -> "_PrRef":
        obj = super().__new__(cls, int(value))
        obj.repo = repo
        return obj


def _normalize_repo(repo: Any) -> tuple[str | None, str] | None:
    """把 `owner/repo`、短名或仓库 URL 归一成 `(owner, repo)`（小写）；无效输入返回 None。"""
    raw = str(repo or "").strip()
    if not raw:
        return None
    raw = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.-]*://[^/]+/", "", raw)
    raw = raw.split("#", 1)[0].split("?", 1)[0].strip("/")
    parts = [part for part in raw.split("/") if part]
    if not parts:
        return None
    name = parts[-1].removesuffix(".git").casefold()
    if not name:
        return None
    owner = parts[-2].casefold() if len(parts) >= 2 else None
    return owner, name


def _repo_key(repo: Any) -> str:
    """仓库的规范字符串（小写 `owner/repo` 或短名），用于摘要与去重。"""
    parsed = _normalize_repo(repo)
    if parsed is None:
        return ""
    owner, name = parsed
    return f"{owner}/{name}" if owner else name


def _repo_matches(left: Any, right: Any) -> bool:
    """两个仓库是否视为同一仓库：短名与 `owner/repo` 互相匹配；双方都给 owner 时必须一致。"""
    left_parsed = _normalize_repo(left)
    right_parsed = _normalize_repo(right)
    if left_parsed is None or right_parsed is None:
        return False
    left_owner, left_name = left_parsed
    right_owner, right_name = right_parsed
    if left_name != right_name:
        return False
    if left_owner and right_owner and left_owner != right_owner:
        return False
    return True


def _parse_pr_ref(ref: Any) -> tuple[str | None, int] | None:
    """解析 PR 来源：`owner/repo#N`、`repo#N`、`owner/repo/pull/N`、URL 或裸号。"""
    if isinstance(ref, _PrRef):
        return getattr(ref, "repo", None), int(ref)
    if isinstance(ref, int) and not isinstance(ref, bool):
        return None, ref
    if isinstance(ref, (tuple, list)) and len(ref) == 2:
        repo, num = ref
        try:
            return (str(repo) if repo else None), int(num)
        except (TypeError, ValueError):
            return None
    text = str(ref or "").strip()
    if not text:
        return None
    url = re.match(
        r"^[a-zA-Z][a-zA-Z0-9+.-]*://[^/]+/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/(?:pull|issues)/(\d+)/?$",
        text,
    )
    if url:
        return f"{url.group(1)}/{url.group(2)}", int(url.group(3))
    match = re.match(
        r"^(?:(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+)|(?P<short>[A-Za-z0-9_.-]+))?"
        r"(?:#|/pull/|pull/)(?P<num>\d+)$",
        text,
    )
    if not match:
        return None
    num = int(match.group("num"))
    if match.group("owner"):
        return f"{match.group('owner')}/{match.group('repo')}", num
    if match.group("short"):
        return match.group("short"), num
    return None, num


def _coerce_pr_targets(prs: Iterable[Any]) -> list[tuple[str | None, int]]:
    """把 PR 剥离目标统一成 `(repo, number)`，去重后按编号排序。"""
    seen: dict[tuple[str, int], tuple[str | None, int]] = {}
    for item in prs or ():
        parsed = _parse_pr_ref(item)
        if parsed is None:
            continue
        repo, num = parsed
        key = (_repo_key(repo), num)
        seen.setdefault(key, (repo, num))
    return sorted(seen.values(), key=lambda item: (item[1], _repo_key(item[0])))


def _iter_pr_citations(text: str) -> Iterable[tuple[str | None, int]]:
    """扫描文本里的 PR 引用，产出 `(显式仓库或 None, 编号)`。"""
    body = str(text or "")
    qualified_spans: list[tuple[int, int]] = []
    for match in _PR_QUALIFIED_CITE_RE.finditer(body):
        if match.group("num_hash") is not None:
            owner = match.group("owner2")
            repo = match.group("repo2")
            if owner is None and repo.casefold() == "pr":
                continue
            qualified_spans.append(match.span())
            yield (f"{owner}/{repo}" if owner else repo), int(match.group("num_hash"))
        else:
            owner = match.group("owner")
            repo = match.group("repo")
            qualified_spans.append(match.span())
            yield (f"{owner}/{repo}" if owner else repo), int(match.group("num_pull"))
    for match in _PR_CITE_RE.finditer(body):
        if any(start <= match.start() < end for start, end in qualified_spans):
            continue
        yield None, int(match.group(1))


def _repos_from_path(path: Path, workspace: Path) -> set[str]:
    """按知识库目录归属仓库：`knowledge/<inference|training>/<repo>/...`。"""
    try:
        rel = path.relative_to(workspace).parts
    except ValueError:
        rel = path.parts
    if len(rel) >= 4 and rel[0] == "knowledge" and rel[1] in ("inference", "training"):
        return {rel[2]}
    return set()


def _upstream_repos_from_text(text: str) -> set[str]:
    """从知识库 YAML 的 `cases[].upstream[].repo`（或单案例顶层 `upstream[].repo`）取仓库归属。"""
    try:
        data = yaml.safe_load(text)
    except Exception:  # noqa: BLE001 - 非 YAML 或解析失败时按无法归属处理
        return set()
    if not isinstance(data, dict):
        return set()
    cases = data.get("cases")
    if not isinstance(cases, list):
        cases = [data]
    repos: set[str] = set()
    for case in cases:
        if not isinstance(case, dict):
            continue
        for upstream in case.get("upstream") or []:
            if isinstance(upstream, dict) and upstream.get("repo"):
                repos.add(str(upstream["repo"]))
    return repos


def _file_repos(path: Path, workspace: Path, text: str, *, parse_upstream: bool = True) -> set[str]:
    repos = _repos_from_path(path, workspace)
    if parse_upstream:
        repos |= _upstream_repos_from_text(text)
    return repos


def _references_pr(
    text: str,
    pr_numbers: Iterable[Any],
    *,
    file_repos: Iterable[str] = (),
) -> bool:
    """`text` 是否引用了目标 PR 中的任一条。

    带显式仓库前缀的引用只在仓库与目标一致时命中；裸引用（`#N`、`pull/N`、`PR #N`）只在
    文件归属仓库与目标一致时命中，文件无法归属（无目录归属、无 `upstream[].repo`）或目标
    本身没有仓库信息时保守命中。
    """
    targets = _coerce_pr_targets(pr_numbers)
    if not targets:
        return False
    repos = [repo for repo in file_repos if repo]
    targets_by_num: dict[int, list[str | None]] = {}
    for repo, num in targets:
        targets_by_num.setdefault(num, []).append(repo)
    for cited_repo, num in _iter_pr_citations(text):
        target_repos = targets_by_num.get(num)
        if not target_repos:
            continue
        if cited_repo is not None:
            if any(repo is None or _repo_matches(cited_repo, repo) for repo in target_repos):
                return True
            continue
        for repo in target_repos:
            if repo is None or not repos or any(_repo_matches(candidate, repo) for candidate in repos):
                return True
    return False


def opaque_alias(sample_id: str) -> str:
    """Return the opaque case alias shown to contestants instead of the issue-based sample id."""
    return "case-" + hashlib.sha256(str(sample_id).encode("utf-8")).hexdigest()[:12]


def _prune_index_entries(index_path: Path, removed_ids: set[str]) -> int:
    """Drop `- id: <removed_id>` list items from a generated index YAML; return items removed."""
    if not index_path.is_file() or not removed_ids:
        return 0
    lines = index_path.read_text(encoding="utf-8").splitlines(keepends=True)
    out: list[str] = []
    skipping_indent: int | None = None
    removed = 0
    item_re = re.compile(r"^(\s*)- id: (.+?)\s*$")
    for ln in lines:
        if skipping_indent is not None:
            stripped = ln.strip()
            indent = len(ln) - len(ln.lstrip())
            if stripped == "" or (indent > skipping_indent) or (indent == skipping_indent and not ln.lstrip().startswith("- ")):
                continue
            skipping_indent = None
        m = item_re.match(ln)
        if m and m.group(2) in removed_ids:
            skipping_indent = len(m.group(1))
            removed += 1
            continue
        out.append(ln)
    if removed:
        index_path.write_text("".join(out), encoding="utf-8")
    return removed


def _quarter_after_cutoff(name: str, cutoff_day: str) -> bool:
    m = _QUARTER_RE.match(name)
    if not m:
        return False
    year, quarter = int(m.group(1)), int(m.group(2))
    q_start = f"{year:04d}-{(quarter - 1) * 3 + 1:02d}-01"
    return q_start > cutoff_day


def _cites_any(
    text: str,
    stem: str,
    issues: tuple[int, ...],
    prs: tuple[int, ...] = (),
    origin_keys: tuple[str, ...] = (),
    *,
    file_repos: Iterable[str] = (),
) -> bool:
    """题面是否引用了剥离清单里的任一编号或来源指纹。

    三条通道：GitHub issue 号（连同训练域 / 通用域的同号前缀形态）、修复 PR 号、
    来源指纹（字面匹配）。指纹通道同时兜住硬件域 `hw-` 这类没有数字部分的标识。
    """
    if any(_references_issue(text, n) or str(n) in stem for n in issues):
        return True
    if _references_pr(text, prs, file_repos=file_repos):
        return True
    if any(_references_origin(text, k) or k in stem for k in origin_keys):
        return True
    # 全领域前缀编号：题面引用了 `MSLLM-` / `VERL-` / `COMMON-` 形态的号，
    # 且号与剥离清单里的号一致时也算命中（`_references_any_prefix` 先做一次快筛）。
    if _references_any_prefix(text) and any(_references_prefixed(text, n) for n in issues):
        return True
    return False


def truncate_sleuth_kb_asof(
    workspace: Path,
    cutoff_utc: str,
    *,
    exclude_issue: int | None = None,
    exclude_prs: Iterable[int] = (),
    strip_issues: tuple[int, ...] = (),
    strip_prs: tuple[int, ...] = (),
    strip_paths: tuple[str, ...] = (),
    strip_origin_keys: Iterable[str] = (),
    by_date: bool = True,
) -> dict[str, int]:
    """Scrub a working copy of Ascend-Sleuth so the evaluated case cannot be answered from it.

    Two modes share this function. `asof-git` (by_date=True): remove knowledge cases and
    postmortems dated after `cutoff_utc`, plus everything citing `exclude_issue` or `exclude_prs`.
    `current-stripped` (by_date=False): keep today's knowledge base but remove (a) the
    evaluated case's own entries (`exclude_issue`, `exclude_prs`), (b) entries of other evaluation
    cases (`strip_issues`, `strip_prs`, their issue and fixing PR numbers) and the files named in
    `strip_paths`, so one case cannot leak another's answer. In both modes removed IDs are pruned
    from `triage-tree.yaml`, the `knowledge/_index/*.list` shards and the generated
    `knowledge/_index.yaml`, and mutable ingestion/metrics state files are deleted.

    The two layers consume different sets. `knowledge/` and `postmortems/` hold one case per
    entry, so they are checked against the whole strip set (`exclude_issue`, `strip_issues`,
    `strip_prs`). `references/` docs are multi-topic prior knowledge; there only the evaluated
    case's own issue (`exclude_issue`), its own fixing PRs (`exclude_prs`) and `strip_paths`
    apply. Handing `references/` the full `strip_prs` would let one three-digit cross-repo PR
    number delete an active reference doc for every case in the pack.

    Args:
        workspace: Mutable working copy of an Ascend-Sleuth checkout (never run on main checkout).
        cutoff_utc: ISO-8601 UTC cutoff timestamp (typically the evaluated issue's `created_at`).
        exclude_issue: Optional GitHub issue number to scrub unconditionally regardless of date.
        exclude_prs: The evaluated case's own fixing PR numbers. Entries (including `references/`
            docs) citing any of them are removed regardless of date.
        strip_issues: Other issue numbers whose entries must be removed regardless of date.
        strip_prs: PR numbers whose citing entries must be removed (a case that names the fix PR
            of an evaluation case gives away its root cause even if it never cites the issue).
            Consumed by `knowledge/` and `postmortems/` only, not by `references/`.
            Each entry can be a bare int, `owner/repo#N`, or a `_PrRef` from `_pr_numbers`:
            repo-qualified citations only match the same repo, and bare citations only match
            entries whose directory / `upstream[].repo` belongs to the same repo (unknown
            file affiliation matches conservatively).
        strip_paths: Repo-relative file paths to remove unconditionally.
        strip_origin_keys: 来源指纹（`origin_key`）。题面字面引用了任一指纹的条目一并移除，
            用于没有公开 GitHub 号的内部故障（训练域 / 硬件域）。
        by_date: Also remove entries dated after `cutoff_utc` (False for `current-stripped`).

    Returns:
        Summary counts of kept references, removed post-cutoff files, and removed state artifacts.
    """
    cutoff_day = _cutoff_date(cutoff_utc)
    removed_ids: set[str] = set()
    removed_post_cutoff = 0
    kept_refs = 0
    removed_state = 0
    origin_keys = tuple(strip_origin_keys)

    refs_dir = workspace / "references"
    if refs_dir.is_dir():
        for path in sorted(refs_dir.rglob("*")):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            rel = path.relative_to(workspace).as_posix()
            file_repos = _repos_from_path(path, workspace)
            if (
                (exclude_issue is not None and _references_issue(text, exclude_issue))
                or _references_pr(text, exclude_prs, file_repos=file_repos)
                or rel in strip_paths
            ):
                path.unlink()
                removed_post_cutoff += 1
            else:
                kept_refs += 1

    pr_targets = _coerce_pr_targets(exclude_prs) + _coerce_pr_targets(strip_prs)
    target_repos = [repo for repo, _num in pr_targets if repo]
    target_pr_nums = {num for _repo, num in pr_targets}

    kb_dir = workspace / "knowledge"
    if kb_dir.is_dir():
        for path in sorted(kb_dir.rglob("*.yaml")):
            if path.name.startswith("_"):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            entry_day = _extract_entry_date(text)
            issues = ((exclude_issue,) if exclude_issue is not None else ()) + tuple(strip_issues)
            file_repos = _repos_from_path(path, workspace)
            needs_upstream = not file_repos or any(
                not any(_repo_matches(candidate, repo) for candidate in file_repos)
                for repo in target_repos
            )
            if needs_upstream and target_pr_nums:
                cited_pr_nums = {int(match.group(1)) for match in _PR_CITE_RE.finditer(text)}
                if cited_pr_nums & target_pr_nums:
                    file_repos |= _upstream_repos_from_text(text)
            is_excluded = bool(issues or strip_prs or origin_keys) and _cites_any(
                text, path.stem, issues, strip_prs, origin_keys, file_repos=file_repos,
            )
            rel = path.relative_to(workspace).as_posix()
            if is_excluded or rel in strip_paths or (by_date and entry_day is not None and entry_day > cutoff_day):
                removed_ids.add(path.stem)
                path.unlink()
                removed_post_cutoff += 1

    pm_dir = workspace / "postmortems"
    if pm_dir.is_dir():
        for child in sorted(pm_dir.iterdir()):
            if child.is_dir() and _quarter_after_cutoff(child.name, cutoff_day):
                shutil.rmtree(child)
                removed_post_cutoff += 1
            elif child.is_file():
                text = child.read_text(encoding="utf-8", errors="ignore")
                entry_day = _extract_entry_date(text)
                issues = ((exclude_issue,) if exclude_issue is not None else ()) + tuple(strip_issues)
                file_repos = _repos_from_path(child, workspace)
                is_excluded = bool(issues or strip_prs or origin_keys) and _cites_any(
                    text, child.stem, issues, strip_prs, origin_keys, file_repos=file_repos,
                )
                if is_excluded or (by_date and entry_day is not None and entry_day > cutoff_day):
                    child.unlink()
                    removed_post_cutoff += 1

    if removed_ids:
        for tree_path in (workspace / "triage-tree.yaml", *sorted((workspace / "knowledge" / "_index").glob("*.list"))):
            if not tree_path.is_file():
                continue
            lines = tree_path.read_text(encoding="utf-8").splitlines(keepends=True)
            kept = [ln for ln in lines if not any(rid in ln for rid in removed_ids)]
            tree_path.write_text("".join(kept), encoding="utf-8")
        # The generated index `knowledge/_index.yaml` carries each case's title and symptoms,
        # so a removed case must disappear from it too, not only from the `.list` shards.
        removed_index_entries = _prune_index_entries(workspace / "knowledge" / "_index.yaml", removed_ids)
    else:
        removed_index_entries = 0

    for fname in _STATE_FILES:
        fpath = workspace / fname
        if fpath.is_file():
            fpath.unlink()
            removed_state += 1
    for dname in _STATE_DIRS:
        dpath = workspace / dname
        if dpath.is_dir():
            shutil.rmtree(dpath)
            removed_state += 1

    return {
        "kept_references": kept_refs,
        "removed_post_cutoff_files": removed_post_cutoff,
        "removed_state_files": removed_state,
        "removed_case_ids": len(removed_ids),
        "removed_index_entries": removed_index_entries,
    }


def _copy_read_side(source_root: Path, dest_dir: Path) -> None:
    for rel in ("skills", "knowledge", "references", "domain-packs", "triage-tree.d"):
        src = source_root / rel
        if src.is_dir():
            shutil.copytree(src, dest_dir / rel, symlinks=False)
    for rel in ("domains.yaml", "triage-tree.yaml", "AGENTS.md", "CLAUDE.md"):
        src = source_root / rel
        if src.is_file():
            shutil.copy2(src, dest_dir / rel)


def git_head(root: Path) -> str | None:
    proc = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None


REPO_ROOT = Path(__file__).resolve().parents[2]


def kb_digest(root: Path | None = None) -> str:
    """知识库读侧内容摘要：对 `knowledge/` 与 `references/` 的文件按相对路径排序取哈希。

    默认取运行器所在仓库根；调用方传入剥离前的源检出根（`--sleuth-root` 或仓库根），
    不要传逐题剥离后的沙箱目录，否则没有沙箱的组与有沙箱的组摘要必然不同。
    """
    base_root = Path(root) if root is not None else REPO_ROOT
    h = hashlib.sha256()
    for dirname in ("knowledge", "references"):
        base = base_root / dirname
        if not base.is_dir():
            continue
        paths = sorted(
            (p for p in base.rglob("*") if p.is_file()),
            key=lambda p: p.relative_to(base_root).as_posix(),
        )
        for path in paths:
            rel = path.relative_to(base_root).as_posix()
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            h.update(f"{rel}:{digest}\n".encode("utf-8"))
    return h.hexdigest()


def strip_set_entries(
    issues: tuple[int, ...] | list[int] | set[int] = (),
    prs: tuple[int, ...] | list[int] | set[int] | tuple[Any, ...] = (),
    paths: tuple[str, ...] | list[str] | set[str] = (),
    *,
    origin_keys: tuple[str, ...] | list[str] | set[str] = (),
) -> list[str]:
    """把剥离清单（issue 号、修复 PR 号、重叠文件路径、来源指纹）展开成排序后的条目。

    带仓库来源的 PR 写成 `pr:<repo>#<num>`，让同一编号在不同仓库下得到不同摘要。
    """
    entries = [f"issue:{int(n)}" for n in issues]
    for item in prs:
        parsed = _parse_pr_ref(item)
        if parsed is not None and parsed[0]:
            entries.append(f"pr:{_repo_key(parsed[0])}#{parsed[1]}")
        elif parsed is not None:
            entries.append(f"pr:{parsed[1]}")
        else:
            entries.append(f"pr:{int(item)}")
    entries += [f"path:{p}" for p in paths]
    entries += [f"origin:{k}" for k in origin_keys]
    return sorted(set(entries))


def strip_set_sha256(
    issues: tuple[int, ...] | list[int] | set[int] = (),
    prs: tuple[int, ...] | list[int] | set[int] = (),
    paths: tuple[str, ...] | list[str] | set[str] = (),
    *,
    origin_keys: tuple[str, ...] | list[str] | set[str] = (),
) -> str:
    """剥离清单的确定性摘要；空清单也有确定摘要，不写成 unknown。

    空清单的摘要固定为 `sha256("[]")`，指纹通道只在 `origin_keys` 非空时改变摘要。
    """
    payload = json.dumps(
        strip_set_entries(issues, prs, paths, origin_keys=origin_keys),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def values_sha256(values: Any = ()) -> str:
    """通用字符串清单摘要（与 `strip_set_sha256` 空清单摘要一致）。"""
    payload = json.dumps(sorted(str(v) for v in values), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def overlap_strip_set_sha256(manifest_cases: list[dict[str, Any]], current_id: str) -> str:
    """某道题在 `current-stripped` 模式下实际剥离清单的摘要。

    题库里有 `origin_key` 时，指纹进清单，摘要随之改变；修复 PR 带 `owner/repo#N` 来源时
    以 `pr:<repo>#N` 进清单，与只写裸号的历史摘要不同。
    """
    issues, prs, paths = overlap_strip_set(manifest_cases, current_id)
    origin_keys = overlap_origin_keys(manifest_cases, current_id)
    return strip_set_sha256(issues, prs, paths, origin_keys=origin_keys)


def _pr_numbers(case: dict[str, Any]) -> list[int]:
    out: list[int] = []
    seen: set[tuple[str, int]] = set()
    for ref in case.get("fixing_pr_refs") or []:
        parsed = _parse_pr_ref(ref)
        if parsed is None:
            continue
        repo, num = parsed
        key = (_repo_key(repo), num)
        if key in seen:
            continue
        seen.add(key)
        out.append(_PrRef(num, repo))
    return sorted(out, key=lambda n: (int(n), _repo_key(getattr(n, "repo", None))))


def overlap_strip_set(
    manifest_cases: list[dict[str, Any]], current_id: str
) -> tuple[tuple[int, ...], tuple[int, ...], tuple[str, ...]]:
    """What to strip for `current_id` in `current-stripped` mode.

    Returns `(issues, prs, paths)`: for every evaluation case other than the current one,
    its issue number and fixing PR numbers (an entry that cites another case's fix gives that
    case away just as much), plus the files listed in its `upstream_kb_overlap`; and the fixing
    PR numbers of the current case (an entry that names the fix PR gives away the root cause
    even when it never cites the issue, e.g. `VLLM-ASC-7871` for case 8427).

    The return shape is unchanged: source fingerprints travel in the parallel
    `overlap_origin_keys`. A case without an `issue_number` (an internal fault identified only by
    its fingerprint) contributes its PRs and overlap paths but no issue number — the missing
    field is skipped, not raised.
    """
    issues: set[int] = set()
    pr_by_key: dict[tuple[str, int], int] = {}
    paths: set[str] = set()

    def _add_prs(case: dict[str, Any]) -> None:
        for number in _pr_numbers(case):
            key = (_repo_key(getattr(number, "repo", None)), int(number))
            pr_by_key.setdefault(key, number)

    for case in manifest_cases:
        if str(case.get("id")) == str(current_id):
            _add_prs(case)
            continue
        raw_issue = case.get("issue_number")
        if raw_issue is not None:
            try:
                issues.add(int(raw_issue))
            except (TypeError, ValueError):
                pass  # 缺号或非整数的题（内部故障用 origin_key 标识）跳过
        _add_prs(case)
        paths.update(str(p) for p in case.get("upstream_kb_overlap") or [])
    prs = tuple(sorted(pr_by_key.values(), key=lambda n: (int(n), _repo_key(getattr(n, "repo", None)))))
    return tuple(sorted(issues)), prs, tuple(sorted(paths))


def overlap_origin_keys(manifest_cases: list[dict[str, Any]], current_id: str) -> tuple[str, ...]:
    """其他题的来源指纹（`origin_key`），排序后的元组。

    没有 `origin_key` 的题跳过。指纹是剥离清单的第四条通道，与 `overlap_strip_set`
    的三元组并列，不改那个元组的形状。
    """
    keys: set[str] = set()
    for case in manifest_cases:
        if str(case.get("id")) == str(current_id):
            continue
        key = case.get("origin_key")
        if not key:
            continue
        keys.add(str(key))
    return tuple(sorted(keys))


def stage_sleuth_asof(
    source_root: Path,
    dest_dir: Path,
    cutoff_utc: str,
    *,
    exclude_issue: int | None = None,
    exclude_prs: Iterable[int] = (),
    kb_mode: str = "asof-git",
    strip_issues: tuple[int, ...] = (),
    strip_prs: tuple[int, ...] = (),
    strip_paths: tuple[str, ...] = (),
    strip_origin_keys: Iterable[str] = (),
) -> dict[str, Any]:
    """Export read-side Ascend-Sleuth assets into `dest_dir`, then scrub.

    `kb_mode`:
    - `current-stripped` (default for the runner): copy today's working tree and strip the
      evaluated case plus the other evaluation cases listed in `strip_issues` / `strip_prs` / `strip_paths`.
      Measures how much today's ascend-sleuth helps when it cannot have seen this case.
    - `asof-git`: the historical mode below. Measures how much the repository as it existed
      at `cutoff_utc` helps. Scores from the two modes are not comparable.
    Both modes forward `exclude_issue` and `exclude_prs`: a reference doc that already cited the
    fixing PR at the cutoff (post-merge cases) must go in the historical mode too.

    Preferred path (`truncation_method: asof-git`): `git archive` the commit that was HEAD
    at `cutoff_utc` in `source_root`'s own history, so the sandbox is exactly what the
    repository contained at that moment (skills, references and indexes included).
    When `source_root` has git history but no commit precedes the cutoff, the sandbox is left
    empty (`asof-git-empty`): at that moment the repository contained nothing, so there is
    nothing the contestant may see. Fallback (`asof-copy`, only when `source_root` has no git
    history at all): copy the current working tree and rely on `truncate_sleuth_kb_asof`, which
    can only remove knowledge cases that carry a recognised date field. The method used is
    returned in the stats so runners can record it.

    Args:
        source_root: Source Ascend-Sleuth repository root.
        dest_dir: Destination directory created cleanly for the sandboxed run.
        cutoff_utc: ISO-8601 UTC cutoff timestamp.
        exclude_issue: Optional GitHub issue number to scrub unconditionally.
        exclude_prs: The evaluated case's own fixing PR numbers; forwarded to both modes.
        kb_mode: `current-stripped` or `asof-git` (see above).
        strip_issues: Other evaluation cases' issue numbers to strip in `current-stripped`.
        strip_prs: All evaluation cases' fixing PR numbers to strip in `current-stripped`
            (`knowledge/` and `postmortems/` only).
        strip_paths: Repo-relative files (other cases' overlap entries) to strip.
        strip_origin_keys: Other evaluation cases' source fingerprints (`origin_key`) to strip in
            `current-stripped`: entries citing one of them literally are removed. The historical
            mode keeps them, like the other strip channels — that mode measures the repository as
            it was, not a scrubbed version of it.

    Returns:
        Truncation statistics with `truncation_method` and `sleuth_commit`.
    """
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    if kb_mode == "current-stripped":
        _copy_read_side(source_root, dest_dir)
        stats = truncate_sleuth_kb_asof(
            dest_dir, cutoff_utc, exclude_issue=exclude_issue, exclude_prs=exclude_prs, strip_issues=strip_issues,
            strip_prs=strip_prs, strip_paths=strip_paths, strip_origin_keys=strip_origin_keys, by_date=False,
        )
        stats["truncation_method"] = "current-stripped"
        stats["sleuth_commit"] = git_head(source_root)
        return stats
    if kb_mode != "asof-git":
        msg = f"kb_mode must be 'current-stripped' or 'asof-git', got {kb_mode!r}"
        raise ValueError(msg)
    method = "asof-copy"
    resolved_sha = None
    if _is_git_repo(source_root):
        rev = subprocess.run(
            ["git", "-C", str(source_root), "rev-list", "-1", f"--before={cutoff_utc}", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if rev.returncode != 0:
            msg = f"git could not resolve a commit before {cutoff_utc!r} in {source_root}: {rev.stderr.strip()}"
            raise ValueError(msg)
        resolved_sha = rev.stdout.strip()
        if resolved_sha:
            ls = subprocess.run(
                ["git", "-C", str(source_root), "ls-tree", "--name-only", resolved_sha],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            present = set(ls.stdout.splitlines())
            paths = [p for p in _SLEUTH_READ_SIDE if p in present]
            if paths:
                archive = subprocess.Popen(
                    ["git", "-C", str(source_root), "archive", "--format=tar", resolved_sha, *paths],
                    stdout=subprocess.PIPE,
                )
                try:
                    subprocess.run(["tar", "-xf", "-", "-C", str(dest_dir)], stdin=archive.stdout, check=True)
                    if archive.wait() != 0:
                        msg = f"git archive failed for {resolved_sha} in {source_root}"
                        raise RuntimeError(msg)
                finally:
                    if archive.stdout is not None:
                        archive.stdout.close()
                method = "asof-git"
    if method == "asof-copy" and _is_git_repo(source_root):
        method = "asof-git-empty"  # git history exists but starts after the cutoff
    if method == "asof-copy":
        _copy_read_side(source_root, dest_dir)
    stats = truncate_sleuth_kb_asof(dest_dir, cutoff_utc, exclude_issue=exclude_issue, exclude_prs=exclude_prs)
    stats["truncation_method"] = method
    stats["sleuth_commit"] = resolved_sha if method == "asof-git" else None
    return stats


def _is_git_repo(path: Path) -> bool:
    return (path / ".git").exists() or ((path / "HEAD").is_file() and (path / "objects").is_dir())


def _discover_mirrors(mirrors_dir: Path) -> dict[str, Path]:
    """Discover local git mirrors under `mirrors_dir` (`owner/repo` or flat `<repo>`)."""
    if not mirrors_dir.is_dir():
        msg = f"Mirrors directory does not exist: {mirrors_dir}"
        raise FileNotFoundError(msg)
    found: dict[str, Path] = {}
    for first in sorted(mirrors_dir.iterdir()):
        if not first.is_dir() or first.name.startswith("."):
            continue
        if _is_git_repo(first):
            found[first.name] = first
            continue
        for second in sorted(first.iterdir()):
            if second.is_dir() and not second.name.startswith(".") and _is_git_repo(second):
                found[f"{first.name}/{second.name}"] = second
    return found


def _assert_not_ancestor(mirror_repo: Path, resolved_sha: str, forbid_shas: list[str]) -> None:
    """Reject snapshots whose history already contains any forbidden fixing commit."""
    for sha in forbid_shas:
        if not sha:
            continue
        exists = subprocess.run(
            ["git", "-C", str(mirror_repo), "cat-file", "-e", f"{sha}^{{commit}}"],
            capture_output=True,
            check=False,
        )
        if exists.returncode != 0:
            continue
        anc = subprocess.run(
            ["git", "-C", str(mirror_repo), "merge-base", "--is-ancestor", sha, resolved_sha],
            capture_output=True,
            check=False,
        )
        if anc.returncode == 0:
            msg = f"Time-travel leak: forbidden commit {sha} is an ancestor of {resolved_sha} in {mirror_repo}"
            raise ValueError(msg)


def prepare_repo_asof(
    mirror_repo: Path,
    dest_dir: Path,
    *,
    cutoff_utc: str | None = None,
    pinned_sha: str | None = None,
    forbid_shas: list[str] | None = None,
) -> str:
    """Export a clean history-free source snapshot at `pinned_sha` or `cutoff_utc`.

    Uses `git archive` instead of `git clone` so evaluated agents cannot inspect post-cutoff
    commits via `git log`.

    Args:
        mirror_repo: Local git repository or bare mirror for the target codebase.
        dest_dir: Empty destination directory where source files are extracted.
        cutoff_utc: ISO-8601 UTC cutoff used when `pinned_sha` is omitted.
        pinned_sha: Explicit commit SHA to export; takes precedence over `cutoff_utc`.
        forbid_shas: Optional commit SHAs forbidden from appearing in the exported ancestry.

    Returns:
        Resolved full 40-character commit SHA exported to `dest_dir`.
    """
    if pinned_sha:
        rev_cmd = ["git", "-C", str(mirror_repo), "rev-parse", "--verify", f"{pinned_sha}^{{commit}}"]
    elif cutoff_utc:
        rev_cmd = ["git", "-C", str(mirror_repo), "rev-list", "-1", f"--before={cutoff_utc}", "HEAD"]
    else:
        msg = "Either pinned_sha or cutoff_utc is required."
        raise ValueError(msg)

    rev_proc = subprocess.run(rev_cmd, capture_output=True, text=True, encoding="utf-8", check=True)
    resolved_sha = rev_proc.stdout.strip()
    if not resolved_sha:
        msg = f"No commit found in {mirror_repo} before {cutoff_utc!r}"
        raise ValueError(msg)
    if forbid_shas:
        _assert_not_ancestor(mirror_repo, resolved_sha, forbid_shas)

    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    archive = subprocess.Popen(
        ["git", "-C", str(mirror_repo), "archive", "--format=tar", resolved_sha],
        stdout=subprocess.PIPE,
    )
    try:
        subprocess.run(
            ["tar", "-xf", "-", "-C", str(dest_dir)],
            stdin=archive.stdout,
            check=True,
        )
        if archive.wait() != 0:
            msg = f"git archive failed for {resolved_sha} in {mirror_repo}"
            raise RuntimeError(msg)
    finally:
        if archive.stdout is not None:
            archive.stdout.close()
    return resolved_sha


def prepare_workspace_asof(
    dest_dir: Path,
    *,
    cutoff_utc: str | None = None,
    sample_path: Path | None = None,
    mirrors_dir: Path | None = None,
    repo_paths: dict[str, Path] | None = None,
    include_repos: list[str] | None = None,
    pinned_commits: dict[str, str] | None = None,
    forbid_shas: list[str] | None = None,
) -> dict[str, Any]:
    """Export one or more arbitrary local repositories as history-free as-of snapshots.

    Supports single-repo evaluation as well as arbitrary user-specified multi-repo mirrors
    (e.g., `vllm-ascend` alone, `vllm-ascend + vllm`, or a full local ecosystem mirror root).
    When `sample_path` is provided, automatically reads `asof_cutoff_utc`, `pinned_commits`,
    and `expected.fix_commit` (for leak verification) without copying answer fields into `dest_dir`.

    Args:
        dest_dir: Destination workspace root receiving exported repos and `workspace_manifest.json`.
        cutoff_utc: ISO-8601 UTC cutoff timestamp; optional if `sample_path` is supplied.
        sample_path: Optional `eval/bench/inference-v1/samples/*.yaml` supplying cutoff, pins, and fix SHA.
        mirrors_dir: Optional directory containing git mirrors (`owner/repo` or `<repo>`).
        repo_paths: Optional explicit mapping `repo_key -> local_git_path` for arbitrary repos.
        include_repos: Optional filter restricting which repo keys from `mirrors_dir` are exported.
        pinned_commits: Optional mapping `repo_key -> commit_sha` overriding `--cutoff` per repo.
        forbid_shas: Optional commit SHAs forbidden from appearing in any exported repo ancestry.

    Returns:
        Workspace summary dict with `cutoff_utc`, `exported` (`repo_key -> sha`), and
        `skipped_post_cutoff` (repos with no commit prior to `cutoff_utc`).
    """
    pins: dict[str, str] = dict(pinned_commits or {})
    forbidden: list[str] = list(forbid_shas or [])
    effective_cutoff = cutoff_utc
    if sample_path is not None:
        raw = yaml.safe_load(sample_path.read_text(encoding="utf-8"))
        proposed = raw.get("proposed") or {}
        expected = raw.get("expected") or {}
        if not effective_cutoff:
            effective_cutoff = str(proposed.get("asof_cutoff_utc") or "")
        for key, sha in (proposed.get("pinned_commits") or {}).items():
            pins.setdefault(str(key), str(sha))
        fix_sha = expected.get("fix_commit")
        if fix_sha:
            forbidden.append(str(fix_sha))
        for extra_sha in proposed.get("fixing_pr_merge_shas") or []:
            if extra_sha and str(extra_sha) not in forbidden:
                forbidden.append(str(extra_sha))
    if not effective_cutoff:
        msg = "Either cutoff_utc or sample_path with asof_cutoff_utc is required."
        raise ValueError(msg)

    targets: dict[str, Path] = {}
    if mirrors_dir is not None:
        discovered = _discover_mirrors(mirrors_dir)
        if include_repos:
            missing = [r for r in include_repos if r not in discovered]
            if missing:
                msg = f"Requested repo(s) not found under {mirrors_dir}: {missing}"
                raise FileNotFoundError(msg)
            for key in include_repos:
                targets[key] = discovered[key]
        else:
            targets.update(discovered)
    if repo_paths:
        for key, path in repo_paths.items():
            if not _is_git_repo(path):
                msg = f"Not a git repository: {path}"
                raise ValueError(msg)
            targets[key] = path
    if not targets:
        msg = "No repositories selected; provide --mirrors-dir and/or --repo-path."
        raise ValueError(msg)

    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    exported: dict[str, str] = {}
    skipped: list[str] = []
    for key in sorted(targets.keys()):
        mirror = targets[key]
        pin = pins.get(key)
        repo_dest = dest_dir.joinpath(*key.split("/"))
        if not pin:
            chk = subprocess.run(
                ["git", "-C", str(mirror), "rev-list", "-1", f"--before={effective_cutoff}", "HEAD"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            if not chk.stdout.strip():
                skipped.append(key)
                continue
        sha = prepare_repo_asof(
            mirror,
            repo_dest,
            cutoff_utc=effective_cutoff,
            pinned_sha=pin,
            forbid_shas=forbidden,
        )
        exported[key] = sha

    summary = {
        "cutoff_utc": effective_cutoff,
        "exported": exported,
        "skipped_post_cutoff": skipped,
    }
    (dest_dir / "workspace_manifest.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return summary


def stage_case_input(
    sample_path: Path,
    out_dir: Path,
    *,
    include_title: bool = False,
    opaque_id: bool = True,
) -> Path:
    """Write a blinded, answer-free problem statement for agent execution.

    Strips `expected`, `fixing_pr_refs`, and (by default) the issue `title` so root-cause
    clues embedded in upstream issue titles do not leak into evaluation. With `opaque_id`
    (the default) the sample id, which is the upstream GitHub issue number, is replaced by a
    hash alias in both the header and `case_meta.json`, so a contestant with network access
    cannot look the issue up. `case_meta.json` deliberately omits stratification labels
    (`tier`, `root_cause_axis`, `difficulty`): they narrow the search space for the contestant.

    Args:
        sample_path: Path to an `eval/bench/inference-v1/samples/*.yaml` sample file.
        out_dir: Output directory receiving `problem.md` and `case_meta.json`.
        include_title: Whether to include the upstream issue title in `problem.md`.
        opaque_id: Replace the issue-based sample id with a hash alias (default True).

    Returns:
        Path to the written `problem.md`.
    """
    raw = yaml.safe_load(sample_path.read_text(encoding="utf-8"))
    inp = raw.get("input") or {}
    proposed = raw.get("proposed") or {}
    out_dir.mkdir(parents=True, exist_ok=True)

    shown_id = opaque_alias(str(raw["id"])) if opaque_id else str(raw["id"])
    header = f"# Problem: {shown_id}\n\n"
    if include_title and inp.get("title"):
        header += f"## Title\n\n{inp['title']}\n\n"
    body = str(inp.get("body") or inp.get("phenomenon") or "").strip()
    problem_path = out_dir / "problem.md"
    problem_path.write_text(f"{header}## Report\n\n{body}\n", encoding="utf-8")

    meta = {
        "id": shown_id,
        "repo": proposed.get("repo", "vllm-project/vllm-ascend"),
        "required_repos": proposed.get("required_repos") or [proposed.get("repo", "vllm-project/vllm-ascend")],
        "asof_cutoff_utc": proposed.get("asof_cutoff_utc"),
        "pinned_commits": proposed.get("pinned_commits") or {},
    }
    (out_dir / "case_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return problem_path
