"""Read-only Git comparisons and confirmed GitHub delivery of an existing Proposal.

Uses the existing patch contract, RSIStore, worktree and cross-process lock.
No search, proposal mutation or experiment execution belongs here.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import uuid
from datetime import datetime, timezone

from exec_log_path import log_lock
from _fs import atomic_write_text
from .candidate import git, commit_rev, inspect_git_patch, CandidateError
from .errors import EvolveError
from .proposal_engine import proposal_candidate
from .store import open_store


class DeliveryError(EvolveError, ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def gh(root, *args):
    try:
        proc = subprocess.run(["gh", *args], cwd=root, capture_output=True,
                              text=True, encoding="utf-8", timeout=120)
    except FileNotFoundError as exc:
        raise DeliveryError("未安装 GitHub CLI（gh），请安装后重试") from exc
    except subprocess.TimeoutExpired as exc:
        raise DeliveryError("GitHub 请求超时；请重试，不会自动重复创建 PR") from exc
    if proc.returncode:
        raise DeliveryError("GitHub 操作失败：" + proc.stderr[-1500:].strip())
    return proc.stdout.strip()


def github_repo(url):
    match = re.fullmatch(r"(?:git@github\.com:|https://github\.com/|ssh://git@github\.com/)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?", url)
    return match[1] if match else None


def remotes(root):
    result = {}
    for name in git(root, "remote").decode().splitlines():
        repo = github_repo(git(root, "remote", "get-url", name).decode().strip())
        if repo:
            result[name] = repo
    return result


def _remote_urls(root):
    """All configured remote names mapped to their first fetch URL."""
    result = {}
    try:
        names = git(root, "remote").decode("utf-8").splitlines()
    except CandidateError:
        return result
    for name in names:
        try:
            urls = git(root, "remote", "get-url", "--all", name).decode("utf-8").splitlines()
        except CandidateError:
            continue
        if urls:
            result[name] = urls[0]
    return result


def _redact_remote_url(url):
    import _pr_status as prs
    return prs._redact_url(str(url or ""))


def _has_plaintext_credentials(url):
    """Reject credentials embedded in custom HTTP(S)/SSH clone URLs."""
    import _pr_status as prs
    return prs.has_plaintext_credentials(url)


def _resolve_target_url(root, target):
    """Resolve a remote name or owner/repo to a URL for platform detection."""
    import _pr_status as prs
    text = str(target or "").strip()
    if not text:
        return ""
    remotes_by_name = _remote_urls(root)
    if text in remotes_by_name:
        return remotes_by_name[text]
    parsed = prs.parse_remote_url(text)
    if parsed.get("host"):
        return text
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", text):
        return "https://github.com/" + text
    return text


def delivery_capability(root, payload=None):
    """Target platform capability: adapter present, local prerequisites ready, native delivery."""
    import _pr_status as prs
    payload = payload or {}
    values = agent_defaults(root)
    target = str(payload.get("targetRepo", values.get("targetRepo")) or "").strip()
    url = _resolve_target_url(root, target)
    adapter = prs.adapter_for_url(prs.load_adapters(), url) if url else None
    return target, url, prs.platform_capability(adapter)


def agent_delivery_required(root, payload, action):
    """Response shape for legacy preview/create callers on non-native platforms."""
    target, _url, capability = delivery_capability(root, payload)
    if target and _has_plaintext_credentials(target):
        return {
            "ok": False,
            "reason": "credentials_in_url",
            "errors": ["目标仓库地址包含明文凭据，请改用本地远端名或移除凭据"],
            "action": action,
            "capability": capability,
        }
    if not target or capability.get("native_delivery_supported"):
        return None
    label = capability.get("platform_name") or capability.get("platform")
    message = ((label + " 不支持原生 PR 创建；请改用 Agent 交付任务。")
               if label else "目标平台不支持原生 PR 创建；请改用 Agent 交付任务。")
    return {
        "ok": False,
        "reason": "agent_delivery_required",
        "errors": [message],
        "action": action,
        "platform": capability.get("platform", ""),
        "native_delivery_supported": False,
        "capability": capability,
        "agentAction": "proposal-pr-agent-task",
        "fallback": {"action": "proposal-pr-agent-task",
                     "proposalId": payload.get("proposalId") or ""},
    }


def _require_native_delivery(root, payload):
    target, _url, capability = delivery_capability(root, payload)
    if target and _has_plaintext_credentials(target):
        raise DeliveryError("目标仓库地址包含明文凭据，请改用本地远端名或移除凭据")
    if target and not capability.get("native_delivery_supported"):
        label = capability.get("platform_name") or capability.get("platform")
        raise DeliveryError((label + " 不支持原生 PR 创建；请改用 Agent 交付任务。")
                            if label else "目标平台不支持原生 PR 创建；请改用 Agent 交付任务。")


def plan_target(base, payload):
    """Read a confirmed/preview plan's target only for early capability routing."""
    proposal_id = str(payload.get("proposalId") or "").strip()
    identifier = str(payload.get("planId") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", proposal_id) \
            or not re.fullmatch(r"[0-9a-f]{32}", identifier):
        return ""
    path = Path(base) / "workspace/deliveries" / proposal_id / (identifier + ".json")
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(plan.get("targetRepo") or "") if isinstance(plan, dict) else ""


def push_url(root, remote, repo):
    urls = git(root, "remote", "get-url", "--push", "--all", remote).decode().splitlines()
    if len(urls) != 1 or github_repo(urls[0]) != repo:
        raise DeliveryError("来源仓库必须只有一个已确认的 GitHub 推送地址")
    return urls[0]


def main_refs(root, base):
    names = git(root, "remote").decode().splitlines()
    refs = [{"id": "local-main", "ref": "refs/heads/main", "label": "本地 main"}]
    primary = "fork" if "fork" in names else "origin" if "origin" in names else None
    upstream = "upstream" if "upstream" in names else "origin" if primary == "fork" and "origin" in names else None
    seen = set()
    roles = [(primary, "remote-main", "远端"), (upstream, "upstream-main", "上游")]
    for remote, key, label in roles:
        if remote and remote not in seen:
            seen.add(remote)
            refs.append({"id": key, "remote": remote, "ref": f"refs/remotes/{remote}/main",
                         "label": f"{label} {remote}/main"})
    # Fetch is local Git: every configured remote can be selected, independent of PR adapters.
    for remote in names:
        if remote not in seen:
            seen.add(remote)
            refs.append({"id": "remote:" + remote, "remote": remote,
                         "ref": f"refs/remotes/{remote}/main",
                         "label": f"远端 {remote}/main"})
    history = open_store(base).read("archive")
    for item in refs:
        try:
            item["sha"] = commit_rev(root, item["ref"])
        except CandidateError:
            item["sha"] = None
        item["fetchedAt"] = next((r["data"]["main_fetch"]["at"] for r in reversed(history)
            if r.get("data", {}).get("main_fetch", {}).get("remote") == item.get("remote")
            and item.get("remote")), None)
    return refs


def refresh_main(root, base, key):
    item = next((r for r in main_refs(root, base) if r["id"] == key and r.get("remote")), None)
    if item is None:
        raise DeliveryError("请选择已配置的远端 main；本地 main 不会被刷新修改")
    git(root, "fetch", "--no-tags", item["remote"], f"refs/heads/main:{item['ref']}")
    record = {"remote": item["remote"], "sha": commit_rev(root, item["ref"]), "at": now()}
    open_store(base).append("archive", {"main_fetch": record})
    return main_refs(root, base)


def apply_on(root, proposal, revision):
    """Apply original bytes only to a disposable index; never touch the checkout."""
    fixed = inspect_git_patch(root, proposal_candidate(proposal))
    revision = commit_rev(root, revision)
    with tempfile.TemporaryDirectory(prefix="proposal-compare-") as td:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(td) / "index"))
        git(root, "read-tree", revision, env=env)
        try:
            git(root, "apply", "--cached", "--whitespace=error", "-",
                input=proposal.artifact["diff"].encode("utf-8"), env=env)
        except CandidateError as exc:
            reason = str(exc)
            conflicts = [{"file": f, "reason": reason} for f in fixed["files"] if f in reason]
            return {"applies": False, "conflicts": conflicts or [{"file": "补丁", "reason": reason}], "sha": revision}
        return {"applies": True, "conflicts": [], "sha": revision,
                "tree": git(root, "write-tree", env=env).decode().strip()}


def compare(root, proposal, revision):
    fixed = inspect_git_patch(root, proposal_candidate(proposal))
    revision = commit_rev(root, revision)
    return {"ok": True, "basis": "git-tree", "baseSha": fixed["base_rev"],
        "comparisonSha": revision, "proposalId": proposal.id,
        "diff": git(root, "diff", "--no-ext-diff", "--no-textconv", "--binary", "--full-index", "--find-renames", revision, fixed["tree"]).decode("utf-8"),
        "ownDiff": proposal.artifact["diff"],
        "mainDiff": git(root, "diff", "--no-ext-diff", "--no-textconv", "--binary", "--find-renames", fixed["base_rev"], revision).decode("utf-8"),
        "application": apply_on(root, proposal, revision),
        "validationApplicable": revision == fixed["base_rev"]}


def preview_batch(root, proposals, revision):
    """在临时 index 上按选定顺序组合固定补丁，不修改工作区。"""
    if len(proposals) < 2:
        raise DeliveryError("请选择至少两个固定版本的提案")
    revision = commit_rev(root, revision)
    seen = set()
    versions = {}
    items = []
    with tempfile.TemporaryDirectory(prefix="proposal-batch-") as td:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(td) / "index"))
        git(root, "read-tree", revision, env=env)
        previous = git(root, "write-tree", env=env).decode().strip()
        for proposal in proposals:
            fixed = inspect_git_patch(root, proposal_candidate(proposal))
            digest = fixed["sha256"]
            if digest in seen:
                raise DeliveryError("选中的提案包含重复补丁：" + proposal.id)
            if proposal.id in versions and versions[proposal.id] != digest:
                raise DeliveryError("同一提案选中了两个不同版本：" + proposal.id)
            seen.add(digest)
            versions[proposal.id] = digest
            try:
                git(root, "apply", "--cached", "--whitespace=error", "-",
                    input=proposal.artifact["diff"].encode("utf-8"), env=env)
            except CandidateError as exc:
                raise DeliveryError("组合补丁冲突（" + proposal.id + "）：" + str(exc)) from exc
            current = git(root, "write-tree", env=env).decode().strip()
            items.append({"proposalId": proposal.id, "patchSha256": digest,
                          "originalBase": fixed["base_rev"],
                          "diff": git(root, "diff", "--binary", "--full-index",
                                      previous, current).decode("utf-8")})
            previous = current
        combined = git(root, "diff", "--binary", "--full-index",
                       revision, previous).decode("utf-8")
    if not combined:
        raise DeliveryError("组合后没有实际改动")
    manifest = {"targetSha": revision, "tree": previous,
                "items": [{key: row[key] for key in ("proposalId", "patchSha256", "originalBase")}
                          for row in items]}
    confirmation = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode("utf-8")).hexdigest()
    return {"ok": True, "manifest": manifest, "confirmation": confirmation,
            "combinedDiff": combined, "items": items}


def validate_batch(root, proposals, revision, samples, output, policy,
                   runner_command, judge_path):
    """组合补丁复用 pilot 的样本、Runner 和配对判定，记录整体结果。"""
    from .pilot import prepare_combination, collect as pilot_collect, decide as pilot_decide
    from .stage_runner import run as stage_run
    from .flow import load_judge, reject_fallback

    if not samples or not runner_command or not Path(judge_path).is_file():
        raise DeliveryError("组合验证需要样本、Runner 命令和真实 Judge 文件")
    preview = preview_batch(root, proposals, revision)
    output = Path(output)
    tasks = prepare_combination(root, preview, samples, output, policy)
    stage_run(output, runner_command)
    candidate_root = Path(tasks["arms"]["candidate"]["root"])
    baseline_root = Path(tasks["arms"]["baseline"]["root"])
    if git(candidate_root, "write-tree").decode().strip() != preview["manifest"]["tree"]:
        raise DeliveryError("Runner 修改了组合补丁，验证结果不可记录")
    try:
        git(candidate_root, "diff", "--exit-code")
    except CandidateError as exc:
        raise DeliveryError("Runner 留下未暂存的改动，验证结果不可记录") from exc
    if git(candidate_root, "ls-files", "--others", "--exclude-standard"):
        raise DeliveryError("Runner 留下未跟踪文件，验证结果不可记录")
    if (commit_rev(baseline_root, "HEAD") != preview["manifest"]["targetSha"]
            or git(baseline_root, "status", "--porcelain")):
        raise DeliveryError("Runner 修改了验证基线")
    reject_fallback(tasks)
    load_judge(Path(judge_path), tasks)
    collected = pilot_collect(output, Path(judge_path))
    result = pilot_decide(output, Path(judge_path), policy,
                          proposal="batch-" + preview["confirmation"][:16])
    record = {"schema": "rsi-proposal-batch-validation-v1",
              "manifest": preview["manifest"], "confirmation": preview["confirmation"],
              "combinedPatchSha256": hashlib.sha256(preview["combinedDiff"].encode("utf-8")).hexdigest(),
              "judgeSha256": hashlib.sha256(Path(judge_path).read_bytes()).hexdigest(),
              "decision": (result.get("conclusion") or {}).get("decision") or "unknown",
              "conclusion": result.get("conclusion"), "collected": collected,
              "at": now()}
    atomic_write_text(output / "batch-validation.json",
                      json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
    return {"ok": True, "record": record, "output": str(output)}


def prepare_batch_delivery(root, base, proposals, validation_path, payload):
    """固定批量交付的版本、验证和目标分支，供创建时复核。"""
    _require_native_delivery(root, payload)
    validation = json.loads(Path(validation_path).read_text(encoding="utf-8"))
    if validation.get("schema") != "rsi-proposal-batch-validation-v1":
        raise DeliveryError("组合验证记录格式不正确")
    values = defaults(root)
    target_repo = payload.get("targetRepo") or values["targetRepo"]
    target_branch = _branch(root, payload.get("targetBranch") or "main")
    source_remote = payload.get("sourceRemote") or values["sourceRemote"]
    source_repo = remotes(root).get(source_remote)
    if not source_repo:
        raise DeliveryError("请选择已配置的 GitHub 来源仓库")
    target_sha = _fetch_target(root, target_repo, target_branch)
    preview = preview_batch(root, proposals, target_sha)
    if (validation.get("confirmation") != preview["confirmation"]
            or validation.get("manifest") != preview["manifest"]):
        raise DeliveryError("组合验证的版本或目标基线与当前预览不一致，请重新验证")
    identifier = uuid.uuid4().hex
    title = str(payload.get("title") or "组合交付 " + "、".join(p.id for p in proposals))
    body = str(payload.get("body") or "")
    if not body:
        body = ("组合提案\n\n" + "\n".join("- " + p.id + " · " + p.summary for p in proposals)
                + "\n\n组合验证判定: " + str(validation.get("decision") or "unknown")
                + "\n目标 Commit: " + target_sha
                + "\n组合摘要: " + preview["confirmation"])
    plan = {"id": identifier, "targetRepo": target_repo, "targetBranch": target_branch,
            "targetSha": target_sha, "sourceRemote": source_remote, "sourceRepo": source_repo,
            "pushUrl": push_url(root, source_remote, source_repo),
            "branch": "codex/proposal-batch-" + preview["confirmation"][:10] + "-" + identifier[:8],
            "title": title, "body": body, "draft": payload.get("draft", True) is not False,
            "confirmation": preview["confirmation"], "manifest": preview["manifest"],
            "validationPath": str(Path(validation_path).resolve()),
            "validationSha256": hashlib.sha256(Path(validation_path).read_bytes()).hexdigest()}
    directory = Path(base) / "workspace/deliveries/batches"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (identifier + ".json")
    atomic_write_text(path, json.dumps(plan, ensure_ascii=False, sort_keys=True))
    return {"ok": True, "plan": plan, "confirmation": hashlib.sha256(path.read_bytes()).hexdigest(),
            "combinedDiff": preview["combinedDiff"], "validation": validation}


def create_batch_delivery(root, base, proposals, payload):
    if payload.get("confirmed") is not True:
        raise DeliveryError("请先确认组合交付预览")
    identifier = str(payload.get("planId") or "")
    if not re.fullmatch(r"[0-9a-f]{32}", identifier):
        raise DeliveryError("组合交付预览不存在")
    directory = Path(base) / "workspace/deliveries/batches"
    path = directory / (identifier + ".json")
    with log_lock(directory / "create") as locked:
        if not locked:
            raise DeliveryError("当前平台无法锁定交付")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != payload.get("confirmation"):
            raise DeliveryError("组合交付确认内容已变化")
        plan = json.loads(raw)
        _require_native_delivery(root, {"targetRepo": plan["targetRepo"]})
        validation = Path(plan["validationPath"])
        if hashlib.sha256(validation.read_bytes()).hexdigest() != plan["validationSha256"]:
            raise DeliveryError("组合验证记录已变化")
        sha = _fetch_target(root, plan["targetRepo"], plan["targetBranch"])
        if sha != plan["targetSha"]:
            raise DeliveryError("目标分支已变化，请重新组合验证")
        preview = preview_batch(root, proposals, sha)
        if (preview["confirmation"] != plan["confirmation"]
                or preview["manifest"] != plan["manifest"]):
            raise DeliveryError("所选提案版本或补丁已变化")
        gh(root, "auth", "status")
        target = json.loads(gh(root, "api", "repos/" + plan["targetRepo"]))
        source = json.loads(gh(root, "api", "repos/" + plan["sourceRepo"]))
        if not source.get("permissions", {}).get("push"):
            raise DeliveryError("来源仓库没有推送权限")
        if source["full_name"] != target["full_name"]:
            network = lambda r: r.get("source", r).get("full_name")
            if network(source) != network(target):
                raise DeliveryError("来源和目标仓库不属于同一 fork 网络")
        if (remotes(root).get(plan["sourceRemote"]) != plan["sourceRepo"]
                or push_url(root, plan["sourceRemote"], plan["sourceRepo"]) != plan["pushUrl"]):
            raise DeliveryError("来源远端已变化")
        work = directory / (identifier + "-worktree")
        if not work.exists():
            try:
                commit_rev(root, "refs/heads/" + plan["branch"])
                git(root, "worktree", "add", str(work), plan["branch"])
            except CandidateError:
                git(root, "worktree", "add", "-b", plan["branch"], str(work), sha)
        if commit_rev(work, "HEAD") == sha:
            if git(work, "status", "--porcelain"):
                raise DeliveryError("交付工作区存在未提交改动")
            git(work, "apply", "--index", "--whitespace=error", "-",
                input=preview["combinedDiff"].encode("utf-8"))
            if git(work, "write-tree").decode().strip() != plan["manifest"]["tree"]:
                raise DeliveryError("交付内容与组合验证不一致")
            git(work, "commit", "-m", plan["title"])
        head = commit_rev(work, "HEAD")
        if (git(work, "rev-parse", "HEAD^{tree}").decode().strip() != plan["manifest"]["tree"]
                or git(work, "status", "--porcelain")):
            raise DeliveryError("交付分支内容与预览不一致")
        if git(work, "rev-list", "--parents", "-n", "1", "HEAD").decode().split()[1:] != [sha]:
            raise DeliveryError("交付提交不基于已验证的目标版本")
        owner = plan["sourceRepo"].split("/")[0]
        matches = json.loads(gh(root, "pr", "list", "--repo", plan["targetRepo"],
            "--head", owner + ":" + plan["branch"], "--base", plan["targetBranch"],
            "--state", "all", "--json", "number,url,state,title,isDraft,headRefOid,baseRefOid,baseRefName"))
        if matches:
            pr = matches[0]
        else:
            git(work, "push", plan["pushUrl"], "HEAD:refs/heads/" + plan["branch"])
            body_path = directory / (identifier + "-body.md")
            atomic_write_text(body_path, plan["body"])
            args = ["pr", "create", "--repo", plan["targetRepo"], "--base", plan["targetBranch"],
                    "--head", owner + ":" + plan["branch"], "--title", plan["title"],
                    "--body-file", str(body_path)]
            if plan["draft"]:
                args.append("--draft")
            url = gh(root, *args)
            pr = json.loads(gh(root, "pr", "view", url, "--repo", plan["targetRepo"],
                "--json", "number,url,state,title,isDraft,headRefOid,baseRefOid,baseRefName"))
        if pr.get("headRefOid") != head:
            raise DeliveryError("PR 代码版本与组合交付分支不同")
        deliveries = []
        for item in plan["manifest"]["items"]:
            existing = [row for row in tracked_deliveries(root, base, item["proposalId"])
                        if row.get("url") == pr["url"]
                        and row.get("proposal_ref") == {
                            "id": item["proposalId"], "base_rev": item["originalBase"],
                            "patch_sha256": item["patchSha256"]}]
            if existing:
                deliveries.append(existing[-1])
                continue
            record = {"repo": plan["targetRepo"], "number": pr["number"], "url": pr["url"],
                "base_sha": pr.get("baseRefOid"), "prepared_base_sha": sha, "head_sha": head,
                "target_branch": plan["targetBranch"], "source_repo": plan["sourceRepo"],
                "source_branch": plan["branch"], "state": pr.get("state"),
                "proposal_ref": {"id": item["proposalId"], "base_rev": item["originalBase"],
                                 "patch_sha256": item["patchSha256"]},
                "batch_confirmation": plan["confirmation"],
                "validation_applicable": pr.get("baseRefOid") == sha, "fetched_at": now()}
            deliveries.append(register_delivery(root, base, item["proposalId"], record, initial=pr))
        warning = None
        if pr.get("baseRefOid") != sha:
            warning = "PR 创建期间目标分支已变化，组合验证不适用于实际基线。"
            body_path = directory / (identifier + "-body.md")
            atomic_write_text(body_path, plan["body"] + "\n\n" + warning)
            try:
                gh(root, "pr", "edit", str(pr["number"]), "--repo", plan["targetRepo"],
                   "--body-file", str(body_path))
            except DeliveryError as exc:
                warning += " PR 正文更新失败：" + str(exc)
        return {"ok": True, "deliveries": deliveries, "url": pr["url"],
                "validationApplicable": pr.get("baseRefOid") == sha, "warning": warning}


def defaults(root):
    options = remotes(root)
    source = "fork" if "fork" in options else "origin" if "origin" in options else next(iter(options), "")
    # A fork pushes from itself, so the default target is the upstream repository.
    target = options.get("upstream") or (options.get("origin") if source == "fork" else None) or options.get(source, "")
    return {"sourceRemote": source, "sourceRepo": options.get(source, ""),
            "targetRepo": target, "targetBranch": "main", "remotes": options}


def agent_defaults(root):
    """Read local Git configuration only; no platform API or authentication required."""
    import _pr_status as prs

    def optional(*args):
        try:
            return git(root, *args).decode("utf-8").strip()
        except CandidateError:
            return ""
    raw_options = {name: optional("remote", "get-url", name)
                   for name in optional("remote").splitlines()}
    options = {name: _redact_remote_url(url) for name, url in raw_options.items()}
    adapters = prs.load_adapters()
    capabilities = {
        name: prs.platform_capability(prs.adapter_for_url(adapters, url))
        for name, url in raw_options.items()
    }
    details = []
    for name in raw_options:
        prefix = "refs/remotes/" + name + "/"
        head = optional("symbolic-ref", "--quiet", "refs/remotes/" + name + "/HEAD")
        branches = [ref[len(prefix):] for ref in optional("for-each-ref", "--format=%(refname)", prefix).splitlines()
                    if ref.startswith(prefix) and ref != prefix + "HEAD"
                    and not any(other.startswith(name + "/") and ref.startswith("refs/remotes/" + other + "/")
                                for other in raw_options)]
        details.append({"name": name,
                        "fetchUrls": [_redact_remote_url(url) for url in
                                      optional("remote", "get-url", "--all", name).splitlines()],
                        "pushUrls": [_redact_remote_url(url) for url in
                                     optional("remote", "get-url", "--push", "--all", name).splitlines()],
                        "defaultBranch": head[len(prefix):] if head.startswith(prefix) else "",
                        "branches": branches,
                        "capability": capabilities[name]})
    branch = optional("symbolic-ref", "--quiet", "--short", "HEAD")
    tracked = optional("config", "--get", "branch." + branch + ".remote") if branch else ""
    merge = optional("config", "--get", "branch." + branch + ".merge") if branch else ""
    target = tracked if tracked in raw_options else next(iter(raw_options)) if len(raw_options) == 1 else ""
    source = (optional("config", "--get", "branch." + branch + ".pushRemote") if branch else "")
    source = source or optional("config", "--get", "remote.pushDefault") or target
    if source not in raw_options:
        source = ""
    remote_head = optional("symbolic-ref", "--quiet", "--short", "refs/remotes/" + target + "/HEAD") if target else ""
    target_branch = merge.removeprefix("refs/heads/") if tracked == target and merge.startswith("refs/heads/") else remote_head.removeprefix(target + "/")
    target_url = _resolve_target_url(root, options.get(target, ""))
    target_capability = prs.platform_capability(prs.adapter_for_url(adapters, target_url))
    return {"targetRepo": options.get(target, ""), "targetRemote": target, "targetBranch": target_branch,
            "remoteOptions": details, "root": str(Path(root).resolve()),
            "sourceRemote": source, "remotes": options, "currentBranch": branch,
            "capabilities": capabilities, "targetCapability": target_capability,
            "platforms": [prs._profile(adapter) for adapter in adapters],
            "detection": "按当前分支的跟踪配置推断，请核对目标。" if target and target_branch else "本地配置不足以确定目标，请选择仓库和分支。"}


def prepare_agent_task(root, base, proposal, payload):
    import _pr_status as prs

    values = agent_defaults(root)
    target_input = str(payload.get("targetRepo", values["targetRepo"]) or "").strip()
    branch = str(payload.get("targetBranch", values["targetBranch"]) or "").strip()
    source = str(payload.get("sourceRemote", values["sourceRemote"]) or "").strip()
    if not target_input:
        raise DeliveryError("请指定要提交的目标仓库，可以填写远端名或仓库地址")
    branch = _branch(root, branch)
    if source not in values["remotes"]:
        raise DeliveryError("请选择本地配置的来源远端")
    target_remote = ""
    if target_input in values["remotes"]:
        target_remote = target_input
    else:
        target_remote = next((name for name, url in values["remotes"].items()
                              if url in (target_input, _redact_remote_url(target_input))), "")
    if target_remote:
        target = values["remotes"][target_remote]
    else:
        if _has_plaintext_credentials(target_input):
            raise DeliveryError("目标仓库地址包含明文凭据，请改用本地远端名或移除凭据")
        target = target_input
    target_url = _resolve_target_url(root, target)
    capability = prs.platform_capability(
        prs.adapter_for_url(prs.load_adapters(), target_url))
    platform_label = capability.get("platform_name") or capability.get("platform") or "目标平台"
    if capability.get("status_ready"):
        status_note = f"状态自动查询：{platform_label} 适配器已就绪。"
    elif capability.get("status_supported"):
        status_note = (f"状态自动查询：{platform_label} 适配器未就绪"
                       f"（{capability.get('reason') or '原因未知'}）。")
    else:
        status_note = "状态自动查询：本机没有目标平台的适配器，登记链接后状态不会自动更新。"
    if capability.get("native_delivery_supported"):
        native_note = "原生自动交付：可用（仅用于已有兼容接口；本任务仍由 Agent 执行）。"
    else:
        native_note = "原生自动交付：不支持；由 Agent 按目标平台实际能力完成。"
    fixed = inspect_git_patch(root, proposal_candidate(proposal))
    directory = Path(base) / "workspace/deliveries" / proposal.id / ("agent-" + uuid.uuid4().hex)
    directory.mkdir(parents=True, exist_ok=True)
    record = directory / "proposal.json"
    patch = directory / "proposal.patch"
    experiments_path = directory / "experiments.json"
    atomic_write_text(record, json.dumps(proposal.to_dict(), ensure_ascii=False, indent=2))
    atomic_write_text(patch, proposal.artifact["diff"])
    reference = {"id": proposal.id, "base_rev": fixed["base_rev"], "patch_sha256": fixed["sha256"]}
    experiments = [r for r in open_store(base).read("experiment")
                   if r.get("proposal_id") == proposal.id and (r.get("data") or {}).get("proposal_ref") == reference]
    atomic_write_text(experiments_path, json.dumps(experiments, ensure_ascii=False, indent=2))
    request = {"proposalId": proposal.id, "targetRepo": _redact_remote_url(target),
               "targetRemote": target_remote, "targetBranch": branch,
               "sourceRemote": source, "sourceRepo": values["remotes"][source],
               "base_rev": fixed["base_rev"], "patchSha256": fixed["sha256"],
               "proposalPath": str(record.resolve()), "patchPath": str(patch.resolve()),
               "experimentsPath": str(experiments_path.resolve()), "draft": True,
               "platform": capability.get("platform", ""), "capability": capability}
    atomic_write_text(directory / "request.json", json.dumps(request, ensure_ascii=False, indent=2))
    instruction = "\n\n".join([
        "# 为已有提案创建 Draft PR / MR", "仓库根目录：" + str(Path(root).resolve()),
        "任务参数：" + json.dumps(request, ensure_ascii=False, indent=2),
        status_note + native_note,
        "用户发送本指令后，由你执行提案提交。先读取仓库 CLAUDE.md、提案快照、原补丁及实际实验记录。"
        "核对原补丁 SHA256 和固定基线，保留原提案与实验记录。",
        "目标以任务参数为准，不默认改投 upstream。检查本地远端、目标分支、推送权限与平台认证；"
        "执行 Git 操作时优先引用任务参数中的本地远端名，不把凭据写入命令行、日志或任务快照。"
        "核对来源远端的全部 push URL，不能推向未选择的仓库；多个推送地址有歧义时先向用户确认。"
        "按实际平台选择可用 CLI 或连接器。不能使用平台工具时说明缺少的条件，不伪造 PR 链接，不打印认证凭据。",
        "获取目标分支最新提交，在独立 worktree 和新 codex/ 分支准备原补丁，不修改当前工作区，不强制推送。"
        "若补丁不能应用或目标基线改变导致需要修改补丁，先生成适配的新提案版本并重新验证，再提交；"
        "不能把修改后的内容继续标为原提案或沿用旧验证。目标中已有的修改不重复提交。",
        "即使补丁可以直接应用，只要目标基线与任务的原基线不同，旧验证结论也不适用于新基线。"
        "未重新验证时只创建 Draft，并在正文写明原基线、目标基线与新基线尚未验证，不能把旧 accept 写成目标已验证。",
        "根据最终真实 diff、提案目标及实际执行的检查自动撰写 PR 标题和正文，遵循仓库 PR 模板。"
        "不要让用户代写实现方案或 PR 文案；未验证项明确写出，不宣称测试通过。",
        "提交前按提案 ID、补丁 SHA256 和目标分支查询已有 PR / MR，避免重复创建。可用时复用已有匹配项；"
        "否则将分支推送到任务指定来源远端，向任务指定目标仓库和分支创建 Draft PR / MR。"
        "返回链接、目标和检查结果，并用仓库 proposal-delivery 关联入口登记链接；不支持自动关联的平台需说明并保留链接。",
    ])
    atomic_write_text(directory / "AGENT-TASK.md", instruction)
    return {"ok": True, "instruction": instruction, "request": request,
            "platform": capability.get("platform", ""), "capability": capability,
            "dir": str(directory.resolve())}


def _branch(root, value):
    if not isinstance(value, str) or not value or value.startswith("-"):
        raise DeliveryError("目标分支不合法")
    git(root, "check-ref-format", "refs/heads/" + value)
    return value


def _fetch_target(root, repo, branch):
    if not isinstance(repo, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise DeliveryError("目标仓库必须为 GitHub owner/repo")
    branch = _branch(root, branch)
    configured = remotes(root)
    remote = next((r for r, value in configured.items() if value.lower() == repo.lower()), None)
    source = remote or f"https://github.com/{repo}.git"
    ref = "refs/rsi-delivery/" + hashlib.sha256((repo + "\0" + branch).encode()).hexdigest()
    git(root, "fetch", "--no-tags", source, "refs/heads/" + branch + ":" + ref)
    return commit_rev(root, ref)


def register_delivery(root, base, proposal_id, record, initial=None):
    import _pr_status as prs
    reference = {"kind": "proposal", "id": proposal_id, "store": str(Path(base).resolve())}
    key = prs.track_pr(root, record["url"], reference, initial=initial)
    # Delivery is immutable audit data; live platform fields belong only to pr-state.json.
    saved = {k: v for k, v in record.items() if k not in ("state", "title", "draft", "review", "ci", "conflict")}
    saved["pr_key"] = key
    open_store(base).append("archive", {"delivery": saved}, proposal_id=proposal_id)
    return saved


def _tracking_source(root, entry):
    """Fetch only from an explicitly associated remote or the unique configured clone address."""
    import _pr_status as prs
    configured = _remote_urls(root)
    explicit = str(entry.get("remote") or "").strip()
    if explicit and explicit in configured:
        return explicit
    parsed = prs.parse_remote_url(entry.get("url") or "")
    host = parsed.get("host") or ""
    if not host:
        return ""
    repo = str(entry.get("repo") or prs._repo_from_url(entry.get("url") or "")).strip("/").lower()
    if not repo:
        return ""
    matches = []
    for name, url in configured.items():
        remote = prs.parse_remote_url(url)
        if remote.get("host") == host and remote.get("repo", "").lower() == repo:
            matches.append((name, url))
    if len({url for _, url in matches}) != 1:
        return ""
    return matches[0][0]


def verify_tracking(root, entry):
    """Compare real PR changes with fixed artifacts, within the existing PR refresh batch."""
    result = dict(entry, assessments=dict(entry.get("assessments") or {}))
    references = [r for r in entry.get("references", []) if r.get("kind") == "proposal"]
    if not references:
        return result
    try:
        head, base = entry.get("head_sha"), entry.get("base_sha")
        if not all(re.fullmatch(r"[0-9a-fA-F]{40,64}", str(sha or "")) for sha in (head, base)):
            raise DeliveryError("平台没有提供完整的 Head 或 Base Commit，修改一致性尚未确认")
        try:
            commit_rev(root, head)
            commit_rev(root, base)
        except CandidateError:
            source = _tracking_source(root, entry)
            if not source:
                raise DeliveryError(
                    "没有与本 PR 主机和仓库唯一匹配的本地远端；补丁一致性尚未确认")
            git(root, "fetch", "--no-tags", source, "--no-write-fetch-head", head, base)
        ancestor = git(root, "merge-base", base, head).decode().strip()
        actual = git(root, "rev-parse", head + "^{tree}").decode().strip()
        for reference in references:
            identity = reference["store"] + "#" + reference["id"]
            try:
                from .proposal_engine import proposal_from_record
                store = open_store(Path(reference["store"]))
                record = store.get_proposal(reference["id"])
                if not record or not record.get("artifact", {}).get("sha256"):
                    raise DeliveryError("固定 Proposal 版本不可用")
                proposal = proposal_from_record(record)
                previous = (entry.get("assessments") or {}).get(identity, {})
                deliveries = [r["data"]["delivery"] for r in store.read("archive")
                    if r.get("proposal_id") == proposal.id and r.get("data", {}).get("delivery", {}).get("url") == entry["url"]]
                bases = [ancestor] if ancestor != head else []
                if ancestor == head or entry.get("state") == "merged":
                    bases += [previous.get("comparison_base")]
                    bases += [d.get("prepared_base_sha") or d.get("base_sha") for d in reversed(deliveries)]
                    bases.append(proposal.artifact["base_rev"])
                matched, comparison_base = False, ancestor
                for basis in dict.fromkeys(b for b in bases if b and b != head):
                    # A historical basis can confirm unchanged contents even after merge,
                    # or a metadata-only head commit; it cannot manufacture new validation.
                    expected = apply_on(root, proposal, basis)
                    if expected["applies"] and actual == expected.get("tree"):
                        matched, comparison_base = True, basis
                        break
                if ancestor == head and not matched:
                    raise DeliveryError("PR 已合入，但缺少可重现当前 Head 的原始比较基线；修改一致性尚未确认")
                validated = any(r.get("data", {}).get("proposal_ref") == {
                    "id": proposal.id, "base_rev": proposal.artifact["base_rev"],
                    "patch_sha256": proposal.artifact["sha256"]} for r in store.read("experiment"))
                result["assessments"][identity] = {"match": matched,
                    "validation_applicable": bool(matched and base == proposal.artifact["base_rev"] and validated
                        and actual == inspect_git_patch(root, proposal_candidate(proposal))["tree"]),
                    "checked_at": now(), "checked_head": head, "comparison_base": comparison_base}
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                result["assessments"][identity] = dict(result["assessments"].get(identity) or {}, match=None, validation_applicable=None, error=str(exc))
        result["artifact_error"] = None
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        result["artifact_error"] = str(exc)
    return result


def tracked_deliveries(root, base, proposal_id=None, *, register=False):
    """Project immutable delivery history onto the common ledger, without copying live state."""
    import _pr_status as prs
    adapters = prs.load_adapters()
    rows = [r for r in open_store(base).read("archive") if r.get("data", {}).get("delivery", {}).get("url")
            and (not proposal_id or r.get("proposal_id") == proposal_id)]
    ledger = prs.load_ledger(root)
    history = {}
    for row in rows:
        delivery = dict(row["data"]["delivery"])
        pid = row.get("proposal_id")
        ref = {"kind": "proposal", "id": pid, "store": str(Path(base).resolve())}
        key = delivery.get("pr_key")
        registration_error = None
        if register:
            try:
                key = prs.track_pr(root, delivery["url"], ref)
                ledger = prs.load_ledger(root)
            except (ValueError, OSError, prs.LedgerError) as exc:
                registration_error = {"code": "E_REGISTRATION", "message": str(exc)}
        if not key and not registration_error:
            identity = dict(delivery, repo=delivery.get("repo") or prs._repo_from_url(delivery["url"]),
                            number=delivery.get("number") or prs._number_from_url(delivery["url"]))
            key = next((k for k, v in ledger.get("tracked_prs", {}).items()
                if prs._check_group_key(v, adapters) == prs._check_group_key(identity, adapters)), None)
        live = ledger.get("tracked_prs", {}).get(key) or {}
        assessment = (live.get("assessments") or {}).get(ref["store"] + "#" + str(pid), {})
        # Old snapshots remain audit data, not evidence of the current platform state.
        item = dict(delivery, proposalId=pid, eventId=row["event_id"], at=row.get("at"), pr_key=key,
            **{k: live.get(k) for k in (*prs.PR_FIELDS, "state", "checked_at", "attempted_at", "last_success_at", "last_error", "artifact_error", "references")})
        adapter = prs.adapter_for_url(adapters, delivery["url"])
        capability = prs.platform_capability(adapter)
        item.update(platform=capability.get("platform", ""),
                    platform_name=capability.get("platform_name", ""),
                    capability=capability)
        item.update(match=assessment.get("match"), validation_applicable=assessment.get("validation_applicable"),
                    assessment_error=assessment.get("error"))
        if registration_error:
            item.update(last_error=registration_error, match=None, validation_applicable=None)
        if live.get("last_error") or live.get("artifact_error"):
            item.update(match=None, validation_applicable=None)
        item["state"] = item.get("state") or "unknown"
        history[(pid, key or delivery["url"])] = item
    return list(history.values())


def _records(base, proposal_id, repo, branch):
    return [r["data"]["delivery"] for r in open_store(base).read("archive")
            if r.get("proposal_id") == proposal_id and str(r.get("data", {}).get("delivery", {}).get("repo", "")).casefold() == repo.casefold()
            and r["data"]["delivery"].get("target_branch") == branch and r["data"]["delivery"].get("number")]


def _existing(root, base, proposal_id, repo, branch):
    rows = _records(base, proposal_id, repo, branch)
    if rows:
        import _pr_status as prs
        tracked = tracked_deliveries(root, base, proposal_id, register=True)
        urls = {r["url"] for r in rows}
        keys = [r["pr_key"] for r in tracked if r["url"] in urls]
        if keys:
            refreshed = prs.refresh_records(root, keys=keys, force=True)
            if not refreshed["ok"]:
                raise DeliveryError("已有 PR 的状态查询失败；请查看 PR 追踪区域，暂不重复创建")
        return next((r for r in reversed(tracked_deliveries(root, base, proposal_id))
                     if r["url"] in urls), None)
    # Persisted confirmation plans recover a PR created just before a process crash,
    # including when the user subsequently generated a different preview.
    directory = Path(base) / "workspace/deliveries" / proposal_id
    for path in sorted(directory.glob("*.json")):
        plan = json.loads(path.read_text(encoding="utf-8"))
        if str(plan.get("targetRepo", "")).casefold() != repo.casefold() or plan.get("targetBranch") != branch or plan.get("proposalId") != proposal_id:
            continue
        owner = plan["sourceRepo"].split("/")[0]
        matches = json.loads(gh(root, "pr", "list", "--repo", repo,
            "--head", owner + ":" + plan["branch"], "--base", branch, "--state", "all",
            "--json", "number,url,state,title,isDraft,headRefOid,baseRefOid,baseRefName"))
        if matches:
            pr = matches[0]
            try:
                expected_head = commit_rev(root, "refs/heads/" + plan["branch"])
            except CandidateError:
                expected_head = None
            record = open_store(base).get_proposal(proposal_id)
            verified_head = False
            if expected_head and record:
                from .proposal_engine import proposal_from_record
                expected = apply_on(root, proposal_from_record(record), plan["targetSha"])
                parents = git(root, "rev-list", "--parents", "-n", "1", expected_head).decode().split()[1:]
                verified_head = (parents == [plan["targetSha"]] and expected.get("applies")
                    and git(root, "rev-parse", expected_head + "^{tree}").decode().strip() == expected["tree"])
            pr["match"] = bool(verified_head and expected_head == pr.get("headRefOid"))
            pr["validation_applicable"] = bool(pr["match"] and plan["validationApplicable"]
                and pr.get("baseRefOid") == plan["targetSha"])
            pr["base_sha"] = pr.get("baseRefOid")
            pr["head_sha"] = pr.get("headRefOid")
            pr["prepared_base_sha"] = plan["targetSha"]
            pr["proposal_ref"] = ({"id": proposal_id, "base_rev": record["artifact"]["base_rev"],
                                   "patch_sha256": plan["patchSha256"]} if record else None)
            if record and plan["patchSha256"] == record.get("artifact", {}).get("sha256"):
                recovered = {"repo": repo, "target_branch": branch, "number": pr["number"], "url": pr["url"],
                    "base_sha": pr.get("baseRefOid"), "prepared_base_sha": plan["targetSha"],
                    "head_sha": pr.get("headRefOid"), "source_repo": plan["sourceRepo"], "source_branch": plan["branch"],
                    "state": pr.get("state"), "match": pr["match"], "validation_applicable": pr["validation_applicable"],
                    "proposal_ref": pr["proposal_ref"],
                    "fetched_at": now()}
                register_delivery(root, base, proposal_id, recovered, initial=pr)
            return pr
    return None


def prepare(root, base, proposal, payload):
    _require_native_delivery(root, payload)
    values = defaults(root)
    target = payload.get("targetRepo") or values["targetRepo"]
    branch = payload.get("targetBranch") or "main"
    source_remote = payload.get("sourceRemote") or values["sourceRemote"]
    source_repo = remotes(root).get(source_remote)
    if not source_repo:
        raise DeliveryError("请选择已配置的 GitHub 来源仓库")
    source_url = push_url(root, source_remote, source_repo)
    previous = _existing(root, base, proposal.id, target, branch)
    if previous:
        return {"ok": True, "existing": previous}
    sha = _fetch_target(root, target, branch)
    application = apply_on(root, proposal, sha)
    fixed = inspect_git_patch(root, proposal_candidate(proposal))
    experiments = [r for r in open_store(base).read("experiment") if r.get("proposal_id") == proposal.id and r.get("data", {}).get("proposal_ref") == {"id": proposal.id, "base_rev": fixed["base_rev"], "patch_sha256": fixed["sha256"]}]
    outcomes = [{"run": r["data"].get("run_id"), "decision": r["data"].get("conclusion", {}).get("decision", "unknown")}
                for r in experiments]
    note = ("尚未实验验证。" if not outcomes else "原基线验证：" + "、".join(r["decision"] for r in outcomes) + "。")
    if sha != fixed["base_rev"]:
        note += "目标分支基线已变化，在新基线上尚未重新验证；原结论不适用于新基线。"
    title = str(payload.get("title") or proposal.summary.splitlines()[0]).strip()
    body = str(payload.get("body") or (proposal.summary + "\n\n预期：" + proposal.expected + "\n风险：" + proposal.risk)).strip()
    # Append authoritative provenance even if the user edits the prose.
    body += f"\n\n{note}\n\nProposal: {proposal.id}\nOriginal base: {fixed['base_rev']}\nTarget base: {sha}\nPatch SHA256: {fixed['sha256']}"
    identifier = uuid.uuid4().hex
    plan = {"id": identifier, "proposalId": proposal.id, "patchSha256": fixed["sha256"],
        "targetRepo": target, "targetBranch": branch, "targetSha": sha,
        "sourceRemote": source_remote, "sourceRepo": source_repo, "pushUrl": source_url,
        "branch": "codex/proposal-" + fixed["sha256"][:10] + "-" + identifier[:8],
        "title": title, "body": body, "draft": payload.get("draft", True) is not False,
        "fetchedAt": now(), "validationApplicable": bool(outcomes) and sha == fixed["base_rev"]}
    if not title or not body:
        raise DeliveryError("请填写 PR 标题与正文")
    directory = Path(base) / "workspace/deliveries" / proposal.id
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (identifier + ".json")
    atomic_write_text(path, json.dumps(plan, ensure_ascii=False, sort_keys=True))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"ok": True, "plan": plan, "confirmation": digest, "application": application,
            "diff": proposal.artifact["diff"], "files": fixed["files"], "experiments": outcomes, "note": note,
            "originalBaseSha": fixed["base_rev"]}


def adaptation_basis(root, base, proposal, payload):
    """Resolve a confirmed preview to the latest target, without changing the proposal."""
    identifier = payload.get("deliveryPlanId")
    if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{32}", identifier):
        raise DeliveryError("请先检查并预览目标分支")
    path = Path(base) / "workspace/deliveries" / proposal.id / (identifier + ".json")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != payload.get("deliveryConfirmation"):
        raise DeliveryError("预览内容已变化，请重新检查")
    plan = json.loads(raw)
    if plan.get("proposalId") != proposal.id or plan.get("patchSha256") != proposal.artifact.get("sha256"):
        raise DeliveryError("提案版本与预览不一致，请重新检查")
    sha = _fetch_target(root, plan["targetRepo"], plan["targetBranch"])
    application = apply_on(root, proposal, sha)
    return {"targetRepo": plan["targetRepo"], "targetBranch": plan["targetBranch"],
            "base_rev": sha, "originalBase": proposal.artifact["base_rev"],
            "conflicts": application.get("conflicts") or [], "checkedAt": now()}


def create(root, base, proposal, payload):
    if payload.get("confirmed") is not True:
        raise DeliveryError("请先查看预览并确认创建 PR")
    identifier = payload.get("planId")
    if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{32}", identifier):
        raise DeliveryError("PR 预览不存在，请重新预览")
    directory = Path(base) / "workspace/deliveries" / proposal.id
    path = directory / (identifier + ".json")
    with log_lock(directory / "create") as locked:
        if not locked:
            raise DeliveryError("当前平台无法锁定交付，请稍后重试")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != payload.get("confirmation"):
            raise DeliveryError("确认内容已变化，请重新预览")
        plan = json.loads(raw)
        _require_native_delivery(root, {"targetRepo": plan.get("targetRepo")})
        fixed = inspect_git_patch(root, proposal_candidate(proposal))
        if plan["proposalId"] != proposal.id or plan["patchSha256"] != fixed["sha256"]:
            raise DeliveryError("Proposal 版本与预览不一致")
        gh(root, "auth", "status")
        target = json.loads(gh(root, "api", "repos/" + plan["targetRepo"]))
        source = json.loads(gh(root, "api", "repos/" + plan["sourceRepo"]))
        if not source.get("permissions", {}).get("push"):
            raise DeliveryError("没有来源仓库的推送权限，请选择可写的 fork")
        if source["full_name"] != target["full_name"]:
            network = lambda r: r.get("source", r).get("full_name")
            if network(source) != network(target):
                raise DeliveryError("来源和目标仓库不属于同一 fork 网络")
        if (remotes(root).get(plan["sourceRemote"]) != plan["sourceRepo"]
                or push_url(root, plan["sourceRemote"], plan["sourceRepo"]) != plan["pushUrl"]):
            raise DeliveryError("来源远端配置已变化，请重新预览")
        existing = _existing(root, base, proposal.id, plan["targetRepo"], plan["targetBranch"])
        if existing:
            return {"ok": True, "existing": existing}
        sha = _fetch_target(root, plan["targetRepo"], plan["targetBranch"])
        if sha != plan["targetSha"]:
            raise DeliveryError("目标分支在确认后发生变化，请重新预览并确认")
        application = apply_on(root, proposal, sha)
        if not application["applies"]:
            raise DeliveryError("补丁与目标分支冲突：" + json.dumps(application["conflicts"], ensure_ascii=False))
        work = directory / (identifier + "-worktree")
        if not work.exists():
            try:
                commit_rev(root, "refs/heads/" + plan["branch"])
                git(root, "worktree", "add", str(work), plan["branch"])
            except CandidateError:
                git(root, "worktree", "add", "-b", plan["branch"], str(work), sha)
        head = commit_rev(work, "HEAD")
        if head == sha:
            if git(work, "status", "--porcelain"):
                raise DeliveryError("交付工作区有未提交改动，已停止；请重新预览")
            git(work, "apply", "--index", "--whitespace=error", "-", input=proposal.artifact["diff"].encode("utf-8"))
            if git(work, "write-tree").decode().strip() != application["tree"]:
                raise DeliveryError("实际修改与固定补丁不一致，已停止交付")
            git(work, "commit", "-m", plan["title"])
            head = commit_rev(work, "HEAD")
        if git(work, "rev-parse", "HEAD^{tree}").decode().strip() != application["tree"] or git(work, "status", "--porcelain"):
            raise DeliveryError("交付分支内容与预览不一致，已停止交付")
        if git(work, "rev-list", "--parents", "-n", "1", "HEAD").decode().split()[1:] != [sha]:
            raise DeliveryError("交付提交不基于已确认的目标版本，已停止推送")
        # Query the exact branch as well: a crash after gh create must not create twice.
        owner = plan["sourceRepo"].split("/")[0]
        matches = json.loads(gh(root, "pr", "list", "--repo", plan["targetRepo"], "--head", owner + ":" + plan["branch"],
                                "--base", plan["targetBranch"], "--state", "all",
                                "--json", "number,url,state,title,isDraft,headRefOid,baseRefOid,baseRefName"))
        if matches:
            pr = matches[0]
        else:
            git(work, "push", plan["pushUrl"], "HEAD:refs/heads/" + plan["branch"])
            body_path = directory / (identifier + "-body.md")
            atomic_write_text(body_path, plan["body"])
            args = ["pr", "create", "--repo", plan["targetRepo"], "--base", plan["targetBranch"],
                    "--head", owner + ":" + plan["branch"], "--title", plan["title"], "--body-file", str(body_path)]
            if plan["draft"]:
                args.append("--draft")
            url = gh(root, *args)
            pr = json.loads(gh(root, "pr", "view", url, "--repo", plan["targetRepo"], "--json", "number,url,state,title,isDraft,headRefOid,baseRefOid,baseRefName"))
        if pr.get("headRefOid") != head:
            raise DeliveryError("已有 PR 的代码版本与交付分支不同，已停止；请检查已有 PR")
        actual_base = pr.get("baseRefOid")
        delivery = {"repo": plan["targetRepo"], "number": pr["number"], "url": pr["url"],
            "base_sha": actual_base, "prepared_base_sha": sha, "head_sha": head, "target_branch": plan["targetBranch"],
            "source_repo": plan["sourceRepo"], "source_branch": plan["branch"], "state": pr.get("state"),
            "proposal_ref": {"id": proposal.id, "base_rev": fixed["base_rev"], "patch_sha256": fixed["sha256"]},
            "match": True, "validation_applicable": bool(plan["validationApplicable"] and actual_base == sha), "fetched_at": now()}
        delivery = register_delivery(root, base, proposal.id, delivery, initial=pr)
        warning = None
        if actual_base != sha:
            warning = "PR 创建期间目标分支已变化，原验证结论不适用；请在 PR 中检查冲突并重新验证。"
            body_path = directory / (identifier + "-body.md")
            atomic_write_text(body_path, plan["body"] + "\n\n" + warning + "\n实际 PR Base: " + str(actual_base))
            try:
                gh(root, "pr", "edit", str(pr["number"]), "--repo", plan["targetRepo"], "--body-file", str(body_path))
            except DeliveryError as exc:
                warning += " PR 正文更新失败：" + str(exc)
        return {"ok": True, "delivery": delivery, "warning": warning}
