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
    for remote, key, label in ((primary, "remote-main", "远端"), (upstream, "upstream-main", "上游")):
        if remote:
            refs.append({"id": key, "remote": remote, "ref": f"refs/remotes/{remote}/main",
                         "label": f"{label} {remote}/main"})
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


def defaults(root):
    options = remotes(root)
    source = "fork" if "fork" in options else "origin" if "origin" in options else next(iter(options), "")
    # A fork pushes from itself, so the default target is the upstream repository.
    target = options.get("upstream") or (options.get("origin") if source == "fork" else None) or options.get(source, "")
    return {"sourceRemote": source, "sourceRepo": options.get(source, ""),
            "targetRepo": target, "targetBranch": "main", "remotes": options}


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


def _records(base, proposal_id, repo, branch):
    return [r["data"]["delivery"] for r in open_store(base).read("archive")
            if r.get("proposal_id") == proposal_id and str(r.get("data", {}).get("delivery", {}).get("repo", "")).casefold() == repo.casefold()
            and r["data"]["delivery"].get("target_branch") == branch and r["data"]["delivery"].get("number")]


def _existing(root, base, proposal_id, repo, branch):
    rows = _records(base, proposal_id, repo, branch)
    if rows:
        saved = rows[-1]
        pr = json.loads(gh(root, "pr", "view", str(saved["number"]), "--repo", repo,
            "--json", "number,url,state,isDraft,headRefOid,baseRefOid,baseRefName"))
        pr["match"] = bool(saved.get("match") and pr.get("headRefOid") == saved["head_sha"])
        saved_validation = saved.get("validation_applicable")
        pr["validation_applicable"] = (None if saved_validation is None else bool(
            saved_validation and pr["match"] and pr.get("baseRefOid") == saved.get("base_sha")))
        pr["base_sha"] = pr.get("baseRefOid")
        pr["head_sha"] = pr.get("headRefOid")
        pr["prepared_base_sha"] = saved.get("prepared_base_sha")
        pr["proposal_ref"] = saved.get("proposal_ref")
        return pr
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
            "--json", "number,url,state,isDraft,headRefOid,baseRefOid"))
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
                open_store(base).append("archive", {"delivery": recovered}, proposal_id=proposal_id)
            return pr
    return None


def prepare(root, base, proposal, payload):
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
    experiments = [r for r in open_store(base).read("experiment") if r.get("proposal_id") == proposal.id]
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
            "diff": proposal.artifact["diff"], "files": fixed["files"], "experiments": outcomes, "note": note}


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
                                "--json", "number,url,state,headRefOid,baseRefOid"))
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
            pr = json.loads(gh(root, "pr", "view", url, "--repo", plan["targetRepo"], "--json", "number,url,state,headRefOid,baseRefOid"))
        if pr.get("headRefOid") != head:
            raise DeliveryError("已有 PR 的代码版本与交付分支不同，已停止；请检查已有 PR")
        actual_base = pr.get("baseRefOid")
        delivery = {"repo": plan["targetRepo"], "number": pr["number"], "url": pr["url"],
            "base_sha": actual_base, "prepared_base_sha": sha, "head_sha": head, "target_branch": plan["targetBranch"],
            "source_repo": plan["sourceRepo"], "source_branch": plan["branch"], "state": pr.get("state"),
            "proposal_ref": {"id": proposal.id, "base_rev": fixed["base_rev"], "patch_sha256": fixed["sha256"]},
            "match": True, "validation_applicable": bool(plan["validationApplicable"] and actual_base == sha), "fetched_at": now()}
        open_store(base).append("archive", {"delivery": delivery}, proposal_id=proposal.id)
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
