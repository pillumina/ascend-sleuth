#!/usr/bin/env python3
"""DSH 每周自动沉淀。只从已评估的草稿构造提交，不读取用户的暂存区。"""

from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode

import yaml

import _pr_status as prs
import _settings
import groom_recheck
import route_check
from _cli import main_entry
from _kb_sync import deployment_sync_mode, redact_secrets
from exec_log_path import log_lock
from groom_common import (
    CANONICAL_CONTENT_FIELDS, assessment_action, assessment_matches_draft, atomic_write_text, canonical_case_content,
    draft_cases, dump_json, dump_yaml, find_drafts, load_assessment, load_json, repo_root,
    shared_inbox,
)
from verify_pr_body import detect_template, REQUIRED_SECTIONS


class Blocked(RuntimeError):
    """可直接显示在设置页上的原因，不回显命令、凭据或材料。"""


def require(condition, reason):
    if not condition:
        raise Blocked(reason)


def run(root, *args, data=None, env=None):
    try:
        result = subprocess.run(args, cwd=root, capture_output=True, encoding="utf-8",
                                errors="replace", timeout=120, input=data, env=env)
    except (OSError, subprocess.TimeoutExpired):
        raise Blocked(f"{Path(args[0]).name} 不可用或超时") from None
    if result.returncode:
        raise Blocked(f"{Path(args[0]).name} {Path(args[1]).name} 失败，请检查配置、权限和网络")
    return result.stdout.strip()


def script(root, name, *args):
    return json.loads(run(root, sys.executable, str(root / "scripts" / name), *args, "--json"))


def git(root, *args, **kw):
    return run(root, "git", *args, **kw)


def local_target(root):
    require(deployment_sync_mode(root) != "offline", "离线部署不能自动提交")
    settings, _, problem = _settings.load_settings(root)
    t = settings.get("target") or {}
    remote, base = t.get("remote"), t.get("base")
    require(not problem and t.get("source") == "user"
            and t.get("platform") == "github" and remote and base,
            "请先在知识库设置中保存 GitHub 提交目标")
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", remote)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", base),
            "请检查远端和目标分支名称")
    git(root, "check-ref-format", "refs/heads/" + base)
    url = t["url"]
    match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
                         r"([A-Za-z0-9-]+/[A-Za-z0-9_.-]+?)(?:\.git)?", url)
    require(match and match[1].split("/")[1] not in (".", "..")
            and git(root, "remote", "get-url", "--all", remote) == url
            and git(root, "remote", "get-url", "--push", "--all", remote) == url,
            "提交地址已变化或有多个地址，请核对并重新保存目标")
    return dict(remote=remote, base=base, repo=match[1], url=url, root=str(root))


class GitHub:
    """Git 和 PR 使用同一次认证。只允许向 GitHub 的已确认仓库创建新分支。"""

    def __init__(self, root):
        self.root = root
        target = local_target(root)
        token = run(root, "gh", "auth", "token", "--hostname", "github.com")
        require(token, "请先登录 GitHub CLI")
        self.env = dict(os.environ, GH_TOKEN=token, GH_HOST="github.com", GH_PROMPT_DISABLED="1",
                        GIT_TERMINAL_PROMPT="0")
        self.path = "repos/" + target["repo"]
        account = self.api("user")
        info = self.api(self.path)
        require(info["full_name"].lower() == target["repo"].lower()
                and info.get("permissions", {}).get("push") is True
                and re.fullmatch(r"[A-Za-z0-9-]+", account["login"]),
                "请核对 GitHub 仓库和账号的推送权限")
        self.target = dict(target, login=account["login"], userId=account["id"], repoId=info["id"])

    def api(self, path):
        return json.loads(run(self.root, "gh", "api", "--hostname", "github.com", path, env=self.env))

    def check(self, grant):
        require(GitHub(self.root).target == self.target == grant["target"],
                "提交目标或 GitHub 账号已改变，请重新开启自动沉淀")
        current = load_json(shared_inbox(self.root) / ".groom" / "autoclose-config.json")
        require(current.get("enabled") is True and current.get("weekly") == grant,
                "自动沉淀授权已撤销或变更")

    def fetch(self):
        t = self.target
        ref = f"refs/remotes/{t['remote']}/{t['base']}"
        git(self.root, "fetch", "--no-tags", "--no-recurse-submodules", t["remote"],
            f"refs/heads/{t['base']}:{ref}", env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
        commit = git(self.root, "rev-parse", "--verify", ref + "^{commit}")
        require(self.api(self.path + "/git/ref/heads/" + t["base"])["object"]["sha"] == commit,
                "目标分支有更新，请重试")
        return commit

    def find(self, branch, head):
        query = urlencode(dict(state="all", head=self.target["repo"].split("/")[0] + ":" + branch))
        rows = self.api(self.path + "/pulls?" + query)
        require(isinstance(rows, list) and len(rows) <= 1, "无法唯一确认原 PR")
        if not rows:
            return None
        pr = rows[0]
        url = f"https://github.com/{self.target['repo']}/pull/{int(pr['number'])}"
        require(pr["head"]["ref"] == branch and pr["head"]["sha"] == head
                and pr["head"]["repo"]["id"] == pr["base"]["repo"]["id"] == self.target["repoId"]
                and pr["base"]["ref"] == self.target["base"]
                and pr["user"]["id"] == self.target["userId"] and pr["html_url"].lower() == url.lower(),
                "已有 PR 与本次提交不一致，请手动核对原 PR")
        return url

    def push(self, branch, head, grant):
        ref = "refs/heads/" + branch
        url = "https://github.com/" + self.target["repo"] + ".git"
        # 空的 lease 仅允许新建。独立裸仓隔离用户的 pushurl、hooks、镜像配置与凭据助手。
        objects = git(self.root, "rev-parse", "--path-format=absolute", "--git-path", "objects")
        env = {k: v for k, v in self.env.items() if not k.startswith("GIT_")}
        env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=objects)
        with tempfile.TemporaryDirectory() as tmp:
            git(tmp, "init", "--bare", "--template=", env=env)
            existing = git(tmp, "-c", "credential.helper=!gh auth git-credential",
                           "ls-remote", url, ref, env=env)
            if existing:
                require(existing == f"{head}\t{ref}", "专用分支已有其他提交，请手动核对")
                return
            self.check(grant)
            git(tmp, "-c", "credential.helper=!gh auth git-credential", "push",
                f"--force-with-lease={ref}:", url, f"{head}:{ref}", env=env)

    def create(self, branch, head, body, risks, grant):
        require(self.api(self.path + "/git/ref/heads/" + branch)["object"]["sha"] == head,
                "专用分支已改变，停止创建 PR")
        self.check(grant)
        # 显式给出 --head，gh 不会推送当前检出。仅创建，不编辑已有 PR 或自动合入。
        run(self.root, "gh", "pr", "create", "--repo", self.target["repo"],
            "--base", self.target["base"], "--head", branch, "--title", "本周诊断经验",
            "--body-file", "-", *(["--label", "kb/high-risk"] if risks else []),
            data=body, env=self.env)


# 与 to-postmortem 的脱敏要求一致。原始草稿和配套复盘永远不直接复制。
PRIVATE = re.compile(
    r"(?i)\bbearer\s+\S+|\b(?:sk-|gh[pousr]_|github_pat_)[\w.-]+|"
    r"\b(?:password|passwd|token|api[_-]?key|secret|access[_-]?key)\b['\"]?\s*[:=]\s*\S+|"
    r"\b(?:10|127|192\.168|172\.(?:1[6-9]|2\d|3[01])|169\.254)\.(?:\d{1,3}\.){1,2}\d{1,3}\b|"
    r"-----BEGIN [\w ]*PRIVATE KEY|(?:traces|postmortems[/\\]inbox)[/\\]|"
    r"(?:[a-z]:[/\\]users[/\\]|/(?:users|home)/)[^/\s]+"
)


def sanitized(text):
    require(redact_secrets(text) == text and not PRIVATE.search(text), "提交内容可能含敏感信息，请手动脱敏")


# 只接收案例字段。评分覆盖、原始材料、自定义扩展都须人工检查。
CASE_FIELDS = (set(CANONICAL_CONTENT_FIELDS) - {"postmortem_text"}) | {
    "id", "title", "investigation_quality", "source_session", "source_ref", "validation_record",
    "rollback", "next_on_fail", "references", "upstream", "ref_knowledge", "related_entries",
}


def check_route(root, base, path, case):
    tree = yaml.safe_load(git(root, "show", f"{base}:triage-tree.yaml"))
    workload, expected = route_check.case_workload_type_and_nature(root / path, root)
    branches = route_check.effective_branches(tree["natures"], workload, workload_types=tree["workload_types"])
    hits, broken = route_check.hits_for(route_check.case_text(case), branches)
    require(branches and not broken and (not expected or (hits and hits[0][0] == expected)),
            "请手动核对案例路由并补齐必要的词表")


def prepare(root, base, target, draft, item):
    key = item["draft_key"]
    doc = load_assessment(shared_inbox(root), key)
    action = assessment_action(doc)
    prov = doc.get("provenance") or {}
    require(action in ("new_pattern", "variant") and doc.get("draft") == key
            and doc.get("review_state") == "ready" and not doc.get("submission")
            and doc["assessment"].get("disposition") == "ready"
            and doc.get("source_sha256") and prov.get("snapshot_authoritative") is True
            and prov.get("binding_ok") is True
            and prov.get("target_ref") == f"refs/remotes/{target['remote']}/{target['base']}",
            "草稿未就绪或评估目标已变")
    cases = draft_cases(draft)
    require(len(cases) == 1 and assessment_matches_draft(draft, cases[0], doc)
            and cases[0].get("source_session") == item["session_id"], "草稿已变或来源不符")
    case = {k: v for k, v in cases[0].items()
            if k not in ("created_at", "novelty", "covered_by", "variant_of")}
    require(set(case) <= CASE_FIELDS, "含有需手动核对的案例字段")
    cid = case.get("id") if action == "new_pattern" else doc["assessment"]["candidate_case"]
    require(isinstance(cid, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", cid), "案例编号不可用")
    path = groom_recheck.find_case_file(root, base, cid)
    if action == "new_pattern":
        require(not path, "目标已有同名案例")
        ns = re.search(r"(?m)^#\s*建议命名空间[：:]\s*(?:knowledge/)?([\w./-]+)",
                       draft.case_path.read_text(encoding="utf-8"))
        require(ns, "新增案例缺建议命名空间")
        namespace = ns[1].rstrip("/")
        if namespace == "common":
            namespace += "/" + case["category"]
        path = f"knowledge/{namespace}/{cid}.yaml"
    require(path and re.fullmatch(r"knowledge/(?:common|(?:training|inference)/[A-Za-z0-9_-]+)"
                                  r"/[A-Za-z0-9_-]+/" + re.escape(cid) + r"\.yaml", path),
            "案例路径超出授权范围")
    if action == "variant":
        case["id"] = cid
        old = yaml.safe_load(git(root, "show", f"{base}:{path}"))["cases"]
        require(len(old) == 1 and old[0]["id"] == cid and set(old[0]) <= set(case),
                "原案例无法唯一匹配或更新丢失字段")
        if canonical_case_content(old[0]) == canonical_case_content(case):
            return None
    else:
        git(root, "cat-file", "-e", f"{base}:{path.rsplit('/', 1)[0]}")
    check_route(root, base, path, case)
    content = dump_yaml({"cases": [case]})
    sanitized(content)
    return action, path, content


def make_commit(root, base, files, target, timestamp):
    # 从目标树开临时索引，避开 HEAD、工作区、暂存区和 clean 过滤器。
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
        git(root, "read-tree", base, env=env)
        for path, content in files.items():
            # 只写 UTF-8/LF，避开 Windows 文本管道的换行转换。
            source = Path(tmp) / "case.yaml"
            source.write_bytes(content.encode("utf-8"))
            blob = git(root, "hash-object", "-w", "--no-filters", str(source))
            git(root, "update-index", "--add", "--cacheinfo", "100644", blob, path, env=env)
        tree = git(root, "write-tree", env=env)
        for role in ("AUTHOR", "COMMITTER"):
            env[f"GIT_{role}_NAME"] = target["login"]
            env[f"GIT_{role}_EMAIL"] = f"{target['userId']}+{target['login']}@users.noreply.github.com"
            env[f"GIT_{role}_DATE"] = f"{timestamp} +0000"
        head = git(root, "commit-tree", tree, "-p", base, "-m", "knowledge: 本周诊断经验", env=env)
        changed = git(root, "diff", "--no-renames", "--name-only", base, head).splitlines()
        require(set(changed) == set(files), "实际提交范围不符")
        return head


def review(root, base, head, keys):
    findings, result = groom_recheck.check_local(keys, root, base, head)
    errors = [f["code"] for f in findings if f["severity"] == "error"]
    records = result["submissions"]
    require(not errors and len(records) == len(keys)
            and all(r["validation"]["gate"] == "pass" for r in records),
            "提交复核未通过，请手动检查 " + ("、".join(sorted(set(errors))) or "闭环证据"))
    risks = sorted({risk for r in records for risk in r.get("risk_flags", [])})
    lines = []
    for row in result["pr_preview"]:
        title, summary, reason = (str(row[k]).strip() for k in ("title", "summary", "reason"))
        require(title and summary and reason, "缺少改动说明或证据")
        basis = load_assessment(shared_inbox(root), row["draft"])["assessment"]["basis"]
        label = "新增" if row["action"] == "new_pattern" else "更新"
        facts = [summary, reason, basis.get("same_cause"), basis.get("distinguish")]
        detail = "。".join(dict.fromkeys(s.strip().rstrip("。") for s in facts if s))
        lines.append(f"- {label} {row['case_id']} {title.rstrip('。')}。{detail}。")
    require(len(lines) == len(keys), "提交清单不完整")
    body = "## 背景与动机\n\n本周从已闭环的诊断中整理出以下案例，供后续排查同类问题时核验。\n\n"
    body += ("## 变更依据" if risks else "## 初筛结论") + "\n\n" + "\n".join(lines)
    body += ("\n\n## 脱敏自查\n\n已检查常见凭据和内网地址。请复核客户名、日志与集群信息。"
             "\n\n## 完整性\n\n已核对来源、内容增量、案例结构和路由。")
    if risks:
        body += ("\n\n## 触发条件\n\n" + "、".join(risks)
                 + "\n\n## 双签\n\n请领域负责人和体系维护人分别审核。"
                   "\n\n## 影响与回退\n\n变更会影响上述案例的诊断建议。如有误，请回退本次提交。")
    sanitized(body)
    template = detect_template(body)
    require(template and all(f"## {name}" in body for name in REQUIRED_SECTIONS[template]),
            "请人工核对 PR 正文模板")
    return body, risks, {r["draft"]: r["assessment_id"] for r in records}


def ready(root):
    payload = script(root, "sediment_auto.py", "--ready", "--repo", str(root))
    require(payload.get("ok") is not False and isinstance(payload.get("items"), list),
            "无法确认自动草稿清单")
    entries = {}
    for row in payload["items"]:
        item = {k: row[k] for k in ("draft_key", "session_id", "fingerprint")}
        key = item["draft_key"]
        require(all(isinstance(v, str) and v.strip() for v in item.values()) and key not in entries
                and all(re.fullmatch(r"[\w][\w.-]*", v) for v in (item["session_id"], key)),
                "自动草稿清单缺失或重复")
        entries[key] = item
    return entries


def pending_case_ids(inbox, ledger):
    """同一个案例可能从不同诊断起草。已有提交仍在审核时，保留后来的草稿。"""
    pending = set()
    for key, entry in ledger.items():
        if entry.get("state") not in ("open", "unknown"):
            continue
        submission = load_assessment(inbox, key).get("submission") or {}
        cid = submission.get("submitted_case_id") or submission.get("case_id")
        if cid:
            pending.add(cid)
    return pending


def register(root, target, attempt, url):
    keys = list(attempt["items"])
    # 补录不能用旧 PR 覆盖已经重评或改为手动提交的草稿。
    ledger = prs.load_ledger(root)["prs"]
    inbox = shared_inbox(root)
    for key in keys:
        doc = load_assessment(inbox, key)
        current = doc.get("submission") or {}
        require(doc.get("assessment_id") == attempt["assessments"][key]
                and (not current or current.get("head_commit") == attempt["head"])
                and (key not in ledger or ledger[key].get("url") == url),
                "评估或提交记录已改变，请手动补录")
    result = script(root, "groom_recheck.py", "--base", attempt["base"], "--head", attempt["head"],
                    "--record-submission", *(f"--draft-key={key}" for key in keys))
    require(result["ok"] and set(result["recorded"]) == set(keys), "绑定提交失败，等待补录")
    for record in result["submissions"]:
        key = record["draft"]
        before = prs.ledger_sha256(root)
        previous = prs.load_ledger(root)["prs"].get(key)
        if previous is not None:
            require(previous.get("url") == url and previous.get("submission_id") == record["submission_id"],
                    "已有其他登记，请核对原 PR")
            continue
        saved = script(root, "pr_status.py", "--root", str(root), "--set", "--draft", key,
                       "--url", url, "--remote", target["remote"], "--head", attempt["head"],
                       "--submission-id", record["submission_id"], "--expect-sha256", before or "",
                       "--base", f"{target['remote']}/{target['base']}")
        require(saved["ok"], "PR 登记失败，等待补录")


def publish(root, grant_id):
    inbox = shared_inbox(root)
    receipt = inbox / ".groom" / "weekly-attempt.json"
    with log_lock(receipt) as locked:
        require(locked, "没有取得发布锁")
        config = load_json(inbox / ".groom" / "autoclose-config.json")
        grant = config.get("weekly") or {}
        require(config.get("enabled") is True and grant_id and grant.get("id") == grant_id
                and grant.get("provider") and grant.get("model"), "未开启自动沉淀")
        # 只保留上次提交凭据，不另存草稿队列。上次登记不完整时先查原 PR。
        attempt = load_json(receipt) if receipt.exists() else {}
        week = list(date.today().isocalendar()[:2])
        if attempt.get("done"):
            if attempt["done"] == week:
                return {"summary": "本周已提交", "url": attempt["url"]}
            attempt = {}
        items = ready(root)
        if not items and not attempt:
            return {"summary": "没有可提交的增量"}
        gh = GitHub(root)
        target = gh.target
        require(target == grant["target"] == attempt.get("target", target), "请核对上次提交目标与账号")
        url = None
        if attempt:
            head = attempt["head"]
            require(all(re.fullmatch("[0-9a-f]{40}", attempt[key]) for key in ("head", "base", "parent")),
                    "提交凭据损坏")
            branch = f"kb/{target['login']}/sediment-{head[:16]}"
            url = gh.find(branch, head)
            if not url:
                require(all(items.get(k) == v for k, v in attempt["items"].items()),
                        "上次待提交的草稿已变，请手动核对")
                items = attempt["items"]
        if not url:
            base = gh.fetch()
            parent = attempt.get("parent", base)
            git(root, "merge-base", "--is-ancestor", parent, base)
            drafts = {d.key: d for d in find_drafts(inbox)}
            batch, files, skipped = {}, {}, []
            waiting = 0
            action = None
            ledger = prs.load_ledger(root)["prs"]
            pending = pending_case_ids(inbox, ledger)
            for key, item in items.items():
                if key in ledger or key not in drafts:
                    continue
                try:
                    change = prepare(root, parent, target, drafts[key], item)
                except Blocked as exc:
                    skipped.append(str(exc))
                    continue
                if not change:
                    continue
                kind, path, content = change
                if action and kind != action:
                    continue
                if path in files or Path(path).stem in pending:
                    waiting += 1
                    continue
                action = kind
                files[path], batch[key] = content, item
                if len(batch) == 15:
                    break
            require(not attempt or batch == items, "待提交内容已变，请手动核对")
            if not batch:
                if skipped:
                    raise Blocked(skipped[0])
                if waiting:
                    return {"summary": f"{waiting} 份草稿涉及在审案例，保留待复核"}
                return {"summary": "没有可提交的增量"}
            stamp = attempt.get("timestamp", int(time.time()))
            head = make_commit(root, parent, files, target, stamp)
            require(head == attempt.get("head", head), "上次待推送的内容已变")
            branch = f"kb/{target['login']}/sediment-{head[:16]}"
            keys = list(batch)

            def checked():
                body, risks, assessments = review(root, base, head, keys)
                require(assessments == attempt.get("assessments", assessments), "评估已改变，停止发布")
                current = ready(root)
                latest = prs.load_ledger(root)["prs"]
                require(all(current.get(k) == v for k, v in batch.items())
                        and not set(keys).intersection(latest)
                        and not pending_case_ids(inbox, latest).intersection(Path(p).stem for p in files),
                        "草稿已改变或已登记 PR")
                return body, risks, assessments

            _, _, assessments = checked()
            if not attempt:
                require(not gh.find(branch, head), "专用分支已有关联 PR，停止发布")
            attempt = dict(items=batch, head=head, parent=parent, base=base, target=target, timestamp=stamp,
                           remaining=len(items) - len(batch), assessments=assessments)
            atomic_write_text(receipt, dump_json(attempt))
            gh.push(branch, head, grant)
            base = gh.fetch()
            body, risks, _ = checked()
            attempt["base"] = base
            atomic_write_text(receipt, dump_json(attempt))
            url = gh.find(branch, head)
            if not url:
                gh.create(branch, head, body, risks, grant)
                url = gh.find(branch, head)
                require(url, "尚未查到创建的 PR，等待补录")
        register(root, target, attempt, url)
        atomic_write_text(receipt, dump_json({"done": week, "url": url}))
        summary = f"已登记 {len(attempt['items'])} 份案例"
        if attempt.get("remaining"):
            summary += f"，另有 {attempt['remaining']} 份留在本地"
        return {"summary": summary, "url": url}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".")
    parser.add_argument("--json", action="store_true")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--target", action="store_true")
    group.add_argument("--grant")
    args = parser.parse_args()
    try:
        root = repo_root(Path(args.repo).resolve())
        result = {"target": GitHub(root).target} if args.target else publish(root, args.grant)
        print(dump_json(dict(ok=True, **result)))
    except Exception as exc:
        reason = str(exc) if isinstance(exc, Blocked) else f"自动发布未完成（{type(exc).__name__}）"
        print(dump_json(dict(ok=False, message=reason)))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
