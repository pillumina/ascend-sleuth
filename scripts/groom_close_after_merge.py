#!/usr/bin/env python3
# groom_close_after_merge.py —— 确认 PR 合入后的统一收尾入口。
#
# 为什么需要它：Copilot 查到 PR 已合入后，后台要按同一套证据做收尾：核对本地登记的
# 提交信息、从合入提交读取产物、隔离并核对草稿、写回 trace，最后清评估记录与
# 无引用快照。groom 开场发现记录里已是 merged 的事项也走这里，两条入口共用一份实现。
#
# 它与 `groom_close_draft.py` 的分工：后者只处理没有 PR 记录的本地沉淀部署（`--no-pr`），
# 不做 PR body 与合入提交核对；本脚本只处理「已合入」这一档，写状态前先确认合入提交在基准
# ref 上（`--allow-unmerged` 显式跳过，等于不核对合入状态），证据不足不写状态。
#
# 用法：
#   python3 scripts/groom_close_after_merge.py --draft-key <key> --pr-url <url> --pr-head <sha> --merge <sha>
#   python3 scripts/groom_close_after_merge.py --pr-body-file <body> --merge <sha>  # 旧 PR
#
# 默认只打印计划；`--apply` 才写。收尾成功后默认调用 `groom_cleanup.py --post-merge`
# 的同一实现（`--no-cleanup` 可关，用于只补收尾、留给下一轮清理的场景）。
#
# 退出码：0 = 全部处理完（含跳过）；2 = 有证据不足或执行失败。

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import uuid
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - 环境问题，明确报错而不是静默
    sys.exit("需要 PyYAML：pip install pyyaml")

from _cli import main_entry
from exec_log_path import log_lock, resolve_traces
from groom_common import (
    assessment_guard, canonical_content_sha, dump_json, find_drafts, load_assessment, now_iso,
    repo_root, run_git, sha256_full, shared_inbox,
)
from groom_close_draft import (
    TARGET_STATE, append_log, knowledge_cases, plan_one,
    promoted_postmortem, writeback_trace,
)
from groom_recheck import (
    _changed_cases, local_record, parse_markers, submission_delta, submission_id, validate_marker,
)
from _pr_status import load_ledger

MARKER_SCHEMA = "groom-pr/v2"


def _binding_mismatches(marker: dict, doc: dict) -> list:
    """marker 与本地评估是否同一次评估、同一份内容、同一个决定。"""
    human = doc.get("human_decision") or {}
    binding = doc.get("content_binding") or {}
    pairs = (
        ("assessment_id", doc.get("assessment_id"), marker.get("assessment_id")),
        ("content_sha256", binding.get("sha256"), marker.get("assessed_content_sha256")),
        ("human_decision", human.get("decision"), marker.get("human_decision")),
        ("human_assessment_id", human.get("assessment_id"),
         marker.get("human_decision_assessment_id")),
        ("human_content_sha256", human.get("content_sha256"),
         marker.get("human_decision_content_sha256")),
    )
    return [name for name, got, want in pairs if str(got or "") != str(want or "")]


def _git_show(root: Path, commit: str, rel: str):
    proc = run_git(["show", f"{commit}:{rel}"], cwd=root, check=False)
    if proc.returncode != 0:
        return None, f"读取 {commit}:{rel} 失败：{proc.stderr.strip()}"
    return proc.stdout, None


def _rev(root: Path, ref: str):
    """ref → 完整提交 SHA；解析不到返回 (None, 原因)。"""
    ref = str(ref or "").strip()
    if not ref:
        return None, "空的 ref"
    proc = run_git(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
                   cwd=root, check=False)
    sha = (proc.stdout or "").strip()
    if proc.returncode != 0 or not sha:
        return None, f"本地解析不到 {ref}"
    return sha, ""


def default_base_ref(root: Path) -> str:
    """核对合入状态用的基准 ref：本机提 PR 的目标；没有目标时退到 main、master。

    为什么不退到 HEAD：groom 的 worktree、临时检出都可能停在未合入的分支上，拿 HEAD 当基准
    等于让「合入提交在基准上」恒真，未合入的提交会被静默收尾。两个名字都解析不到时返回空串，
    由 `verify_merged` 拒绝并给 `--base-ref` / `--allow-unmerged` 两条出路。
    """
    candidates = []
    try:
        import pr_status
        candidates.append(pr_status.effective_base(root))
    except Exception:
        pass
    candidates += ["main", "master"]
    for ref in candidates:
        sha, _why = _rev(root, ref)
        if sha:
            return ref
    return ""


def verify_merged(root: Path, merge: str, base_ref: str) -> tuple:
    """确认 merge 是 base_ref 的祖先，也就是这份提交真的合入到了这条基准上。

    为什么要有这一步：本脚本把「合入提交」当内容来源，而 `git show <sha>:<path>` 对任何
    提交都成立，包括从没合入的分支提交。少了这一步，「合入后收尾」就退化成「调用方说合入
    就合入」，与「合入前不写终态」相抵。返回 (ok, 原因)；原因写给人看，带下一步动作。
    """
    merge_sha, why = _rev(root, merge)
    if merge_sha is None:
        return False, f"合入提交解析不到：{why}（是不是少了 --fetch，或 SHA 写错？）"
    base_sha, why = _rev(root, base_ref)
    if base_sha is None:
        hint = (f"找不到基准 ref {base_ref}：{why}" if str(base_ref).strip()
                else "本机解析不到提 PR 的目标，也没有 main / master 分支")
        return False, (f"{hint}。先 `git fetch <remote> <branch>`，或用 --base-ref <ref> 指定基准；"
                       "基准确实取不到、又要继续时加 --allow-unmerged（等于跳过合入状态核对）")
    proc = run_git(["merge-base", "--is-ancestor", merge_sha, base_sha], cwd=root, check=False)
    if proc.returncode == 0:
        return True, ""
    if proc.returncode == 1:
        return False, (f"{merge_sha[:12]} 不在 {base_ref} 上：本地可能没 fetch 到合入提交，"
                       "也可能这份提交还没合入。先 `git fetch <remote> <branch>`；确认没合入就停，"
                       "确实要以它收尾才加 --allow-unmerged（那等于不核对合入状态）")
    return False, f"git merge-base 失败：{(proc.stderr or '').strip()}"



def _case_path(root: Path, case_id: str):
    """在 knowledge/ 里找最终 case 的仓库相对路径。"""
    base = root / "knowledge"
    if not base.is_dir():
        return None
    for path in sorted(base.rglob("*.yaml")):
        if path.name.startswith("_") or "_archive" in path.parts:
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8-sig", errors="replace"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        for case in data.get("cases") or []:
            if isinstance(case, dict) and str(case.get("id") or "") == case_id:
                return path
    return None


def _case_sha_from_text(text: str, case_id: str):
    try:
        data = yaml.safe_load(io.StringIO(text))
    except Exception as exc:
        return None, f"提交内容不是合法 YAML：{exc}"
    if not isinstance(data, dict):
        return None, "提交内容顶层不是对象"
    for case in data.get("cases") or []:
        if isinstance(case, dict) and str(case.get("id") or "") == case_id:
            return canonical_content_sha(case), None
    return None, f"提交内容里找不到 case {case_id}"


def _text_sha(text: str) -> str:
    return sha256_full(text.replace("\r\n", "\n").replace("\r", "\n"))


def _isolated_root(root: Path, merge: str):
    """在合入提交上建隔离检出：内容核对与索引检查都不读当前工作树。

    工作树可能停在合入前的分支，也没有主干 job 重建后的生成物；收尾的判断对象是
    「合入提交里的内容」，所以固定这份 commit 单独检出。临时目录放在共享 inbox 下，
    落在插件 shell 的 workspace-write 根里。
    """
    parent = shared_inbox(root) / ".groom" / "tmp"
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return None, f"创建临时目录失败：{exc}"
    path = parent / f"close-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    proc = run_git(["worktree", "add", "--detach", "--quiet", str(path), merge],
                   cwd=root, check=False)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        return None, (detail[-1] if detail else f"git worktree add 退出 {proc.returncode}")
    return path, None


def _remove_isolated(root: Path, path: Path) -> None:
    proc = run_git(["worktree", "remove", "--force", str(path)], cwd=root, check=False)
    if proc.returncode != 0 and path.exists():
        shutil.rmtree(path, ignore_errors=True)
        run_git(["worktree", "prune"], cwd=root, check=False)


def _rebuild_index(root: Path):
    """按固定内容重建生成物，供 cleanup 的 post-merge 索引检查使用。"""
    script = root / "scripts" / "build_index.py"
    if not script.is_file():
        return False, "检出里没有 build_index.py"
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        proc = subprocess.run([sys.executable, str(script)], cwd=str(root),
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", env=env, timeout=180)
    except subprocess.TimeoutExpired:
        return False, "build_index 超时"
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        return False, (detail[-1] if detail else f"build_index 退出 {proc.returncode}")
    return True, ""


def plan_marker(root: Path, inbox: Path, marker: dict, merge: str) -> dict:
    """算一份 marker 的收尾计划；证据不足时 status=error 并给原因。"""
    key = str(marker.get("draft") or "")
    result = {"draft": key, "status": "error", "decision": None, "case_id": None,
              "state": None, "target_path": None, "reason": None}
    errors = validate_marker(marker)
    if errors:
        result["reason"] = "marker 无效：" + "；".join(errors)
        return result
    decision = str(marker.get("human_decision") or "")
    if decision not in TARGET_STATE:
        result["reason"] = f"不是终态决定（{decision}），不收尾"
        return result
    result["decision"] = decision
    result["state"] = TARGET_STATE[decision]

    drafts = {d.key: d for d in find_drafts(inbox)}
    draft = drafts.get(key)
    if draft is None:
        if marker.get("files_sha256"):
            result["reason"] = "登记核对后草稿已移出队列，请重新检查"
            return result
        result["status"] = "skipped"
        result["reason"] = "草稿不在 inbox（可能已收尾或已撤销）"
        return result
    try:
        doc = load_assessment(inbox, key)
    except Exception as exc:
        result["reason"] = f"评估记录读不出：{exc}"
        return result
    if not doc:
        result["reason"] = "没有本地评估记录"
        return result
    if marker.get("files_sha256"):
        try:
            if local_record(inbox, draft, marker["submitted_case_id"], closing=True) != marker:
                raise ValueError("草稿或评估已变化，保留待核对")
        except (OSError, ValueError, RuntimeError) as exc:
            result["reason"] = str(exc)
            return result
    mismatch = _binding_mismatches(marker, doc)
    if mismatch:
        result["reason"] = "marker 与本地评估不一致：" + "、".join(mismatch)
        return result

    if decision == "covered":
        path = promoted_postmortem(root, key=key, override=None)
        if path is None:
            result["reason"] = "covered 缺转正后的 postmortem（目录形草稿用 --postmortem 另行收尾）"
            return result
        rel = path.resolve().relative_to(root.resolve()).as_posix()
        text, why = _git_show(root, merge, rel)
        if why:
            result["reason"] = why
            return result
        sha = _text_sha(text)
        result["target_path"] = rel
        result["content_sha256"] = sha
    else:
        case_id = str(marker.get("submitted_case_id") or marker.get("case_id") or "").strip()
        if not case_id:
            result["reason"] = "marker 没有 case id"
            return result
        path = _case_path(root, case_id)
        if path is None:
            result["reason"] = f"knowledge/ 里找不到 {case_id}"
            return result
        rel = path.resolve().relative_to(root.resolve()).as_posix()
        text, why = _git_show(root, merge, rel)
        if why:
            result["reason"] = why
            return result
        sha, why = _case_sha_from_text(text, case_id)
        if why:
            result["reason"] = why
            return result
        if sha != marker.get("assessed_content_sha256"):
            result["reason"] = ("合入提交里的内容与 marker 记录的指纹不一致（评审可能改过内容），"
                                "保留待收尾，人工核对后再推")
            return result
        result["target_path"] = rel
        result["content_sha256"] = sha
        result["case_id"] = case_id

    knowledge = knowledge_cases(root)
    plan = plan_one(doc, draft, root, knowledge, result["case_id"], None)
    if plan["status"] == "ignored":
        result["status"] = "skipped"
        result["reason"] = plan["reason"]
        return result
    if plan["status"] != "ready":
        result["reason"] = plan["reason"]
        return result
    if decision != "covered" and plan["case_id"] != result["case_id"]:
        result["reason"] = (f"marker 的 case id 与本地评估不一致（{result['case_id']} ≠ "
                            f"{plan['case_id']}）")
        return result
    result.update({"status": "ready", "case_id": plan["case_id"], "state": plan["state"],
                   "session": plan["session"], "decision": decision, "plan": plan})
    return result


def _closelog_last(inbox: Path, key: str):
    """收尾日志里该草稿的最后一条 closed 记录；评估文件已删时用来续跑清理。"""
    path = inbox / ".groom" / "close-log.jsonl"
    if not path.is_file():
        return None
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return None
    last = None
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if (isinstance(record, dict) and record.get("draft") == key
                and record.get("status") == "closed"):
            last = record
    return last


def _same_commit(root: Path, left: str, right: str) -> bool:
    """两个提交标识是否同一个提交：短 SHA 与完整 SHA 视为相同。

    解析不到的（例如日志里被手改坏的值）退回字面比较，不因此放行。
    """
    a, _ = _rev(root, left)
    b, _ = _rev(root, right)
    if a and b:
        return a == b
    return str(left) == str(right)


def _markers_from_sidecars(root: Path, inbox: Path, keys: list, merge: str = "") -> tuple:
    """没有 PR body 时，用本地评估记录构造 marker。

    A 方案：评估本身就在本地 sidecar 里，PR body 只是给评审看的副本；
    收尾只需要 sidecar 的评估 ID、内容指纹与人决定。
    """
    markers = []
    for key in keys:
        try:
            doc = load_assessment(inbox, key)
        except Exception as exc:
            return [], f"评估记录读不出：{key}：{exc}"
        if not doc:
            # 收尾已成功、评估文件已被首轮清理删除：用收尾日志续跑，
            # 否则被引用而没有删掉的快照永远清不到。
            record = _closelog_last(inbox, key)
            if not record:
                return [], f"没有本地评估记录，也没有收尾记录：{key}"
            recorded_merge = str(record.get("merge") or "")
            if not recorded_merge or (merge and not _same_commit(root, recorded_merge, merge)):
                return [], (f"收尾日志的合入提交与本次不一致（记录 "
                            f"{recorded_merge[:12] or '空'}，本次 {merge[:12] or '空'}）；"
                            "不跨合入提交复用清理记录")
            case_id = str(record.get("case_id") or key)
            markers.append({
                "schema": MARKER_SCHEMA,
                "category": str(record.get("category") or ""),
                "review_required": str(record.get("review_required") or "false"),
                "candidate_case": str(record.get("candidate_case") or ""),
                "draft": key,
                "human_decision": record.get("decision"),
                "approval_stale": False,
                "assessed_commit": str(record.get("assessed_commit")
                                        or record.get("merge") or ""),
                "assessment_id": str(record.get("assessment_id") or ""),
                "assessed_content_sha256": str(record.get("assessed_content_sha256") or ""),
                "human_decision_assessment_id": str(record.get("assessment_id") or ""),
                "human_decision_content_sha256": str(record.get("assessed_content_sha256") or ""),
                "submitted_case_id": case_id,
                "case_id": case_id,
                "proposed_novelty": "new_pattern",
            })
            continue
        human = doc.get("human_decision") or {}
        binding = doc.get("content_binding") or {}
        provenance = doc.get("provenance") or {}
        decision = str(human.get("decision") or "")
        candidate = str(human.get("candidate_case")
                        or doc.get("candidate_case") or "")
        # variant / duplicate 的落点是候选 case，不是草稿自己的 ID。
        case_id = (candidate if decision in ("variant", "duplicate") and candidate
                   else str(doc.get("draft_case_id") or key))
        markers.append({
            "schema": MARKER_SCHEMA,
            "category": str(doc.get("draft_category") or doc.get("category") or ""),
            "review_required": "true" if (doc.get("assessment") or {}).get(
                "review_required", doc.get("review_required")) is True else "false",
            "candidate_case": candidate,
            "draft": key,
            "human_decision": human.get("decision"),
            "approval_stale": False,
            "assessed_commit": str(provenance.get("compared_against_commit") or ""),
            "assessment_id": str(doc.get("assessment_id") or ""),
            "assessed_content_sha256": str(binding.get("sha256") or ""),
            "human_decision_assessment_id": str(human.get("assessment_id") or ""),
            "human_decision_content_sha256": str(human.get("content_sha256") or ""),
            "submitted_case_id": case_id,
            "case_id": case_id,
            "proposed_novelty": "new_pattern",
        })
    return markers, None


def submitted_records(root, inbox, keys, prs, url, head, merge):
    """登记过的草稿只认本地版本。合入提交必须实际新增或更新了对应案例。"""
    batch = {k for k, item in prs.items() if item.get("url") == url}
    if set(keys) != batch or len(keys) != len(batch):
        raise ValueError("请按同一 PR 的完整草稿清单收尾")
    drafts = {d.key: d for d in find_drafts(inbox)}
    records = []
    for key in keys:
        entry = prs.get(key) or {}
        saved = entry.get("groom") or {}
        if (not head or not url or url != entry.get("url")
                or head != saved.get("head") or entry.get("state") != "merged"):
            raise ValueError(f"{key} PR 链接、状态或最新提交与本地记录不符")
        if key in drafts:
            record = local_record(inbox, drafts[key], saved.get("case_id"), closing=True)
            if submission_id(url, head, record) != entry.get("submission_id"):
                raise ValueError(f"{key} 提交后草稿、评估或批准已变化")
        else:
            # 首轮已经移出队列，允许同一次提交续跑清理。
            prior = _closelog_last(inbox, key) or {}
            if (not prior.get("submission_id") or prior["submission_id"] != entry.get("submission_id")
                    or not _same_commit(root, prior["merge"], merge)):
                raise ValueError(f"{key} 已不在草稿队列，请核对收尾记录")
            previous, why = _markers_from_sidecars(root, inbox, [key], merge)
            if why or previous[0]["assessment_id"] != prior["assessment_id"]:
                raise ValueError(why or f"{key} 原评估记录已变化")
            record = dict(previous[0], submitted_case_id=saved["case_id"])
        records.append(record)
    delta = submission_delta(root, merge + "^1", merge, records)
    if any(prs[k]["groom"].get("delta") != delta for k in keys):
        raise ValueError("合入提交的案例或季度复盘与本地登记的改动不一致")
    # 旧登记可能只核过文件中的首条案例，不能只凭文件指纹让整份内容出队。
    approved = {r["submitted_case_id"] for r in records if r["human_decision"] != "covered"}
    if {case["id"] for case in _changed_cases(root, merge + "^1", merge)} != approved:
        raise ValueError("合入提交的案例清单与本地批准不一致")
    return records


@contextmanager
def _archive_verified(inbox, marker):
    """先移出待处理路径，再核对实际拿到的文件。写回或记日志失败时恢复原稿。"""
    key = marker["draft"]
    with log_lock(assessment_guard(inbox)) as locked:
        if not locked:
            raise RuntimeError("无法锁定草稿评估，请重试")
        matches = [d for d in find_drafts(inbox) if d.key == key]
        if len(matches) != 1:
            raise ValueError(f"{key} 草稿不存在或不唯一，请核对")
        draft = matches[0]
        target = inbox / ".done" / key
        if target.exists():
            raise ValueError(f"收尾目录已存在，保留两份草稿：{target}")
        moved = []
        try:
            if draft.layout == "directory":
                target.parent.mkdir(parents=True, exist_ok=True)
                draft.case_path.parent.rename(target)
                moved.append((draft.case_path.parent, target))
            else:
                target.mkdir(parents=True)
                for src in (draft.case_path, draft.postmortem_path, draft.sources_path):
                    if src:
                        dst = target / src.name
                        src.rename(dst)
                        moved.append((src, dst))
            pm = target / ("postmortem.md" if draft.layout == "directory" else f"{key}.md")
            src = target / ("sources.yaml" if draft.layout == "directory" else f"{key}.sources.yaml")
            archived = replace(draft, case_path=target / draft.case_path.name,
                               postmortem_path=pm if pm.exists() else None,
                               sources_path=src if src.exists() else None)
            if marker.get("files_sha256"):
                if local_record(inbox, archived, marker["submitted_case_id"], closing=True) != marker:
                    raise ValueError("草稿或评估已变化，请重新核对")
            elif _binding_mismatches(marker, load_assessment(inbox, key)):
                raise ValueError("评估或批准已变化，请重新核对")
            if draft.case_path.exists() or (draft.layout == "flat" and any(
                    (inbox / f"{key}{suffix}").exists() for suffix in (".md", ".sources.yaml"))):
                raise ValueError("隔离草稿时出现同名文件，请重新核对")
            yield [str(dst) for _, dst in moved]
        except Exception:
            for src, dst in reversed(moved):
                if src.exists():
                    raise RuntimeError(f"已有同名新稿，未覆盖。原稿保留在 {target}")
                dst.rename(src)
            if draft.layout == "flat" and target.is_dir() and not any(target.iterdir()):
                target.rmdir()
            raise


def run(args) -> int:
    root = repo_root(Path(args.repo).resolve() if args.repo else Path.cwd())
    inbox = shared_inbox(root)
    if not inbox.is_dir():
        print(f"找不到 inbox：{inbox}", file=sys.stderr)
        return 2
    merge = args.merge or ""
    if not merge:
        print("需要 --merge（合入提交 SHA）", file=sys.stderr)
        return 2
    if not getattr(args, "allow_unmerged", False):
        ok, why = verify_merged(root, merge,
                                getattr(args, "base_ref", None) or default_base_ref(root))
        if not ok:
            print(why, file=sys.stderr)
            return 2
    body = ""
    markers = []
    if args.pr_body_file:
        body_path = Path(args.pr_body_file)
        if not body_path.is_file():
            print(f"读不到 PR body：{body_path}", file=sys.stderr)
            return 2
        body = body_path.read_text(encoding="utf-8-sig", errors="replace")
        markers = parse_markers(body)
        if args.draft_key:
            wanted = set(args.draft_key)
            markers = [m for m in markers if str(m.get("draft") or "") in wanted]
    keys = [m.get("draft") for m in markers] if args.pr_body_file else args.draft_key
    prs = load_ledger(root)["prs"]
    head, url = getattr(args, "pr_head", None), getattr(args, "pr_url", None)
    if head or url or getattr(args, "submission_id", None) or any("groom" in (prs.get(key) or {}) for key in keys or []):
        if args.pr_body_file or not keys:
            print("本地登记的提交请用 --draft-key 收尾，不读取 PR 正文", file=sys.stderr)
            return 2
        try:
            if getattr(args, "submission_id", None) and args.submission_id != [
                    (prs.get(k) or {}).get("submission_id") for k in keys]:
                raise ValueError("预览后本地登记已变化，请重新预览")
            markers = submitted_records(root, inbox, keys, prs, url, head, merge)
        except (ValueError, OSError, RuntimeError) as exc:
            print(f"保留待收尾：{exc}", file=sys.stderr)
            return 2
    elif not args.pr_body_file:
        if not keys:
            print("需要 --draft-key 或旧 PR 的 --pr-body-file", file=sys.stderr)
            return 2
        markers, why = _markers_from_sidecars(root, inbox, keys, merge)
        if why:
            print(why, file=sys.stderr)
            return 2
    if not markers:
        if args.json:
            print(dump_json({"applied": bool(args.apply), "results": []}))
        else:
            print("PR body 里没有可处理的评估标记。")
        return 0

    content, why = _isolated_root(root, merge)
    if content is None:
        print(f"无法在合入提交 {merge[:12]} 上建立隔离检出：{why}", file=sys.stderr)
        return 2

    traces = Path(args.traces) if args.traces else resolve_traces(root)
    results = []
    failed = False
    cleanup_report = None
    try:
        if not args.no_cleanup:
            # cleanup 的 post-merge 索引检查读的是这份隔离检出；先按固定内容重建生成物。
            rebuilt, rebuild_why = _rebuild_index(content)
            if not rebuilt:
                print(f"隔离检出的索引重建失败：{rebuild_why}", file=sys.stderr)
                if head or url:
                    return 2
        plans = [plan_marker(content, inbox, marker, merge) for marker in markers]
        blocked = (head or url) and any(p["status"] == "error" for p in plans)
        for marker, plan in zip(markers, plans):
            if plan["status"] == "ready" and args.apply and not blocked:
                try:
                    with _archive_verified(inbox, marker) as moved:
                        if head and load_ledger(root)["prs"].get(plan["draft"]) != prs[plan["draft"]]:
                            raise ValueError("计划生成后 PR 登记已变化，请重新核对")
                        if plan.get("session"):
                            plan["trace"] = writeback_trace(content, traces, plan["session"],
                                                            plan["state"], plan["case_id"])
                            if plan["trace"].startswith("error:"):
                                raise RuntimeError(plan["trace"])
                        append_log(inbox, {
                            "at": now_iso(), "draft": plan["draft"], "decision": plan["decision"],
                            "case_id": plan["case_id"], "state": plan["state"],
                            "session": plan.get("session"), "trace": plan.get("trace", "skipped"),
                            "moved": moved, "status": "closed",
                            "mode": "after-merge", "merge": merge,
                            "submission_id": (prs.get(plan["draft"]) or {}).get("submission_id"),
                            "assessed_commit": marker.get("assessed_commit"),
                            "assessment_id": marker.get("assessment_id"),
                            "assessed_content_sha256": marker.get("assessed_content_sha256"),
                            # 合入提交里这份产物的全文哈希：new_pattern/variant 与标记的评估指纹
                            # 相同；covered 没有可比的评估指纹，靠这一列留底供事后对账。
                            "content_sha256": plan.get("content_sha256"),
                            "target_path": plan.get("target_path"),
                            "category": marker.get("category"),
                            "review_required": marker.get("review_required"),
                            "candidate_case": marker.get("candidate_case"),
                        })
                        plan["moved"] = moved
                except Exception as exc:
                    plan["status"] = "error"
                    plan["reason"] = f"收尾失败：{exc}"
            if plan["status"] == "error":
                failed = True
            results.append({k: v for k, v in plan.items() if k != "plan"})

        if args.apply and not args.no_cleanup and not failed:
            try:
                from groom_cleanup import cleanup as cleanup_fn
                cleanup_report = cleanup_fn(body or markers, content,
                                            args.base or f"{merge}^1", merge,
                                            apply=True, post_merge=True, draft_keys=args.draft_key)
            except Exception as exc:
                cleanup_report = {"ok": False, "error": str(exc)}
            if isinstance(cleanup_report, dict) and cleanup_report.get("ok") is False:
                failed = True

        if args.json:
            print(dump_json({"ok": not failed, "applied": bool(args.apply), "merge": merge,
                             "results": results, "cleanup": cleanup_report}))
        else:
            for r in results:
                print(f"{r['status']:<8} {r['draft']}"
                      + (f" → {r['state']}" if r.get("state") else "")
                      + (f" · {r['reason']}" if r.get("reason") else ""))
            if cleanup_report is not None:
                kept = cleanup_report.get("deleted", {}).get("kept", []) if isinstance(cleanup_report, dict) else []
                print(f"\n清理：{'完成' if cleanup_report.get('ok') else '未完成'}"
                      + (f"（保留 {len(kept)} 项）" if kept else ""))
                if not cleanup_report.get("ok"):
                    for finding in cleanup_report.get("findings") or []:
                        print(f"清理失败：{finding.get('code')} {finding.get('message')}")
                    if cleanup_report.get("error"):
                        print(f"清理失败：{cleanup_report['error']}")
        return 2 if failed else 0
    finally:
        _remove_isolated(root, content)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PR 合入后的统一收尾入口")
    ap.add_argument("--submission-id", action="append", help="按草稿顺序传入预览时的提交标识")
    ap.add_argument("--pr-head", help="平台确认的 PR 最新提交号")
    ap.add_argument("--pr-url", help="已合入的 PR 链接")
    ap.add_argument("--pr-body-file", default=None,
                    help="PR body 文件（含 groom marker）；不给时用 --draft-key 从本地评估收尾")
    ap.add_argument("--merge", required=True, help="合入提交 SHA")
    ap.add_argument("--base", default=None, help="合入前 base（默认 <merge>^1）")
    ap.add_argument("--base-ref", default=None,
                    help="核对合入状态用的基准 ref（默认取提 PR 目标，本机取不到退到 main / master）")
    ap.add_argument("--allow-unmerged", action="store_true",
                    help="跳过「合入提交在基准 ref 上」的核对（只用于基准取不到的离线场景）")
    ap.add_argument("--draft-key", action="append", default=None,
                    help="只处理这些草稿 key（可重复）")
    ap.add_argument("--repo", default=None, help="仓库根（默认当前目录）")
    ap.add_argument("--traces", default=None, help="traces 目录（默认主检出那一份）")
    ap.add_argument("--apply", action="store_true", help="真正执行；不给只打印计划")
    ap.add_argument("--no-cleanup", action="store_true",
                    help="收尾成功后不调用清理（留给下一轮 groom 补清）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        return run(args)
    except RuntimeError as exc:
        print(f"失败：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
