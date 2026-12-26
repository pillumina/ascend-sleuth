#!/usr/bin/env python3
# groom_close_after_merge.py —— 确认 PR 合入后的统一收尾入口。
#
# 为什么需要它：Copilot 查到 PR 已合入后，后台要按同一套证据做收尾：核对 PR body
# 里的评估标记、从合入提交读取产物、写回 trace、把草稿移出 inbox，最后清评估记录与
# 无引用快照。groom 开场发现记录里已是 merged 的事项也走这里，两条入口共用一份实现。
#
# 它与 `groom_close_draft.py` 的分工：后者只处理没有 PR 记录的本地沉淀部署（`--no-pr`），
# 不做 PR body 与合入提交核对；本脚本只处理「已合入」这一档，写状态前先确认合入提交在基准
# ref 上（`--allow-unmerged` 显式跳过，等于不核对合入状态），证据不足不写状态。
#
# 用法：
#   python3 scripts/groom_close_after_merge.py --pr-body-file <body> --merge <sha>
#   python3 scripts/groom_close_after_merge.py --pr-body-file <body> --merge <sha> --apply
#   python3 scripts/groom_close_after_merge.py --pr-body-file <body> --merge <sha> \
#       --draft-key <key> --apply                  # 单条查询只收尾选中的草稿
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
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - 环境问题，明确报错而不是静默
    sys.exit("需要 PyYAML：pip install pyyaml")

from _cli import main_entry
from exec_log_path import resolve_traces
import pr_status
from groom_common import (
    source_changed, postmortem_matches,
    Draft, assessment_action, canonical_content_sha, compute_submission_id, dump_json,
    case_fingerprint, draft_cases, quarterly_postmortem,
    find_drafts, load_assessment, now_iso, repo_root, run_git, sha256_full, shared_inbox,
)
from groom_close_draft import (
    TARGET_STATE, append_log, knowledge_cases, move_draft, plan_one,
    promoted_postmortem, source_session_of, writeback_trace,
)
from groom_recheck import parse_markers, validate_marker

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
    plan = plan_one(doc, draft, root, knowledge, None, None)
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
            "category": str(doc.get("category") or ""),
            "review_required": "true" if doc.get("review_required") is True else "false",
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


def _render_marker_body(markers: list) -> str:
    """把本地评估构造的 marker 渲染成 cleanup 能重新解析的 body。"""
    fields = ("schema", "draft", "case_id", "submitted_case_id", "category",
              "assessed_commit", "assessment_id", "assessed_content_sha256",
              "proposed_novelty", "candidate_case", "human_decision",
              "human_decision_assessment_id", "human_decision_content_sha256",
              "review_required")
    blocks = []
    for marker in markers:
        lines = ["<!-- groom-assessment"]
        for name in fields:
            value = marker.get(name)
            lines.append(f"{name}: {'' if value is None else value}")
        lines.append("-->")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _run_body_legacy(args) -> int:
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
    else:
        if not args.draft_key:
            print("需要 --pr-body-file，或用 --draft-key 从本地评估记录收尾", file=sys.stderr)
            return 2
        markers, why = _markers_from_sidecars(root, inbox, args.draft_key, merge)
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
                print(f"警告：隔离检出的索引重建失败：{rebuild_why}", file=sys.stderr)
        for marker in markers:
            plan = plan_marker(content, inbox, marker, merge)
            if plan["status"] == "ready" and args.apply:
                draft = {d.key: d for d in find_drafts(inbox)}[plan["draft"]]
                try:
                    if plan.get("session"):
                        plan["trace"] = writeback_trace(content, traces, plan["session"],
                                                        plan["state"], plan["case_id"])
                    plan["moved"] = move_draft(draft, inbox / ".done", apply=True)
                    append_log(inbox, {
                        "at": now_iso(), "draft": plan["draft"], "decision": plan["decision"],
                        "case_id": plan["case_id"], "state": plan["state"],
                        "session": plan.get("session"), "trace": plan.get("trace", "skipped"),
                        "moved": plan["moved"], "status": "closed",
                        "mode": "after-merge", "merge": merge,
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
                except Exception as exc:
                    plan["status"] = "error"
                    plan["reason"] = f"收尾失败：{exc}"
            if plan["status"] == "error":
                failed = True
            results.append({k: v for k, v in plan.items() if k != "plan"})

        if args.apply and not args.no_cleanup and not failed:
            try:
                from groom_cleanup import cleanup as cleanup_fn
                cleanup_report = cleanup_fn(body or _render_marker_body(markers), content,
                                            args.base or f"{merge}^1", merge,
                                            apply=True, post_merge=True)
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


def _close_record(inbox: Path, key: str, submission_id: str, merge: str):
    """找同一份提交的成功收尾记录；旧 key 的其他提交不能冒充完成。"""
    path = inbox / ".groom" / "close-log.jsonl"
    if not path.is_file():
        return None
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return None
    found = None
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict) or record.get("status") != "closed":
            continue
        if record.get("draft") != key or record.get("submission_id") != submission_id:
            continue
        recorded_merge = str(record.get("merge") or "")
        if recorded_merge and merge and not _same_commit(inbox.parent.parent, recorded_merge, merge):
            continue
        found = record
    return found


def _done_evidence_draft(inbox: Path, key: str):
    base = inbox / ".done" / key
    flat_case = base / f"{key}.case.yaml"
    if flat_case.is_file():
        md = base / f"{key}.md"
        return Draft(key=key, case_path=flat_case, layout="flat",
                     postmortem_path=md if md.is_file() else None)
    directory_case = base / "case.yaml"
    if directory_case.is_file():
        pm = base / "postmortem.md"
        src = base / "sources.yaml"
        return Draft(key=key, case_path=directory_case, layout="directory",
                     postmortem_path=pm if pm.is_file() else None,
                     sources_path=src if src.is_file() else None)
    if (base / f"{key}.md").is_file():
        return Draft(key=key, case_path=base / f"{key}.md", layout="markdown")
    return None


def _recovery_drafts(inbox: Path, key: str, current):
    """返回移动所需的原 inbox 路径与读取来源 session 的现存草稿。"""
    if current is not None:
        return current, current
    done = _done_evidence_draft(inbox, key)
    if done is None:
        return None, None
    if done.layout == "markdown":
        return Draft(key=key, case_path=inbox / f"{key}.md", layout="markdown"), done
    if done.layout == "directory":
        case = inbox / key / "case.yaml"
        pm = inbox / key / "postmortem.md"
        original = Draft(key=key, case_path=case, layout="directory",
                         postmortem_path=pm if pm.is_file() else None)
    else:
        case = inbox / f"{key}.case.yaml"
        md = inbox / f"{key}.md"
        original = Draft(key=key, case_path=case, layout="flat",
                         postmortem_path=md if md.is_file() else None)
    return original, done


def _base_ref_for_entries(root: Path, entries: list, args) -> str:
    explicit = str(getattr(args, "base_ref", None) or "").strip()
    if explicit:
        return explicit
    from groom_sweep import _match_remote
    for entry in entries:
        base = str((entry or {}).get("base") or "").strip()
        if not base:
            continue
        if base.startswith("refs/remotes/"):
            candidates = [base]
        else:
            remote = _match_remote(root, entry) or "origin"
            prefix = base.split("/", 1)[0] if "/" in base else ""
            branch = base.split("/", 1)[1] if prefix in ("origin", "upstream", "fork") else base
            candidates = [f"refs/remotes/{remote}/{branch}", base]
        for ref in candidates:
            if _rev(root, ref)[0]:
                return ref
    return default_base_ref(root)


def _merge_diff_base(root: Path, merge: str, head: str, submission: dict):
    proc = run_git(["rev-list", "--parents", "-n", "1", merge], cwd=root, check=False)
    parts = (proc.stdout or "").strip().split()
    if proc.returncode != 0 or not parts:
        return None, "合入提交的父提交读取失败"
    if merge == head:
        base, why = _rev(root, submission.get("base_commit"))
        if base is None:
            return None, "fast-forward 收尾需要可解析的 submission.base_commit"
        return base, ""
    if len(parts) < 2:
        return None, "合入提交没有 first parent，无法确定本 PR 的变更"
    if len(parts) > 2 and head not in parts[2:]:
        return None, "普通合并提交的非首位父提交不含 submission.head_commit"
    return parts[1], ""


def _change_for_path(root: Path, base: str, merge: str, rel: str):
    proc = run_git(["diff", "--name-status", f"{base}..{merge}", "--", rel],
                   cwd=root, check=False)
    lines = [line for line in (proc.stdout or "").splitlines() if line.strip()]
    if proc.returncode != 0:
        return None, f"first-parent diff 读取失败：{(proc.stderr or '').strip()}"
    if len(lines) != 1:
        return None, f"目标路径在本 PR 的 first-parent diff 中匹配 {len(lines)} 次"
    status = lines[0].split("\t", 1)[0]
    is_new = status.startswith("A")
    if status.startswith("R"):
        exists = run_git(["cat-file", "-e", f"{base}:{rel}"], cwd=root, check=False)
        is_new = exists.returncode != 0
    return {"status": status, "is_new": is_new}, ""


def _case_at_path(root: Path, merge: str, rel: str, case_id: str):
    text, why = _git_show(root, merge, rel)
    if why:
        return None, why
    try:
        data = yaml.safe_load(io.StringIO(text))
    except Exception as exc:
        return None, f"合入内容不是合法 YAML：{exc}"
    cases = data.get("cases") if isinstance(data, dict) else None
    matches = [case for case in (cases or []) if isinstance(case, dict)
               and str(case.get("id") or "") == case_id]
    if len(matches) != 1:
        return None, f"{rel} 中 case {case_id} 匹配 {len(matches)} 次"
    return matches[0], ""


def _already_done_plan(record: dict, submission: dict):
    return {
        "draft": record.get("draft"), "decision": record.get("decision"),
        "case_id": record.get("case_id"), "state": record.get("state"),
        "session": record.get("session"), "trace": record.get("trace", "skipped"),
        "moved": record.get("moved") or [], "status": "already-done",
        "reason": "同一份提交已收尾，本轮只补清理",
        "submission_id": record.get("submission_id"),
        "head_commit": record.get("head_commit"),
        "target_path": record.get("target_path"),
        "content_sha256": record.get("content_sha256"),
        "cleanup_record": dict(submission, status="closed"),
    }


def _plan_submission(content: Path, root: Path, inbox: Path, key: str,
                     entry: dict, merge: str, args) -> dict:
    result = {"draft": key, "status": "error", "decision": None, "case_id": None,
              "state": None, "session": None, "trace": "skipped", "moved": [],
              "reason": None, "merge": merge, "submission_id": None}
    try:
        doc = load_assessment(inbox, key)
    except Exception as exc:
        result["reason"] = f"评估记录读不出：{exc}"
        return result
    submission = doc.get("submission") if isinstance(doc, dict) else None
    submission = dict(submission) if isinstance(submission, dict) else {}
    entry_sid = str((entry or {}).get("submission_id") or "")
    sid = str(submission.get("submission_id") or entry_sid)
    result["submission_id"] = sid or None
    if sid:
        closed = _close_record(inbox, key, sid, merge)
        if closed and isinstance(closed.get("submission"), dict):
            return _already_done_plan(closed, closed["submission"])
    if not submission:
        result["code"] = "missing-submission-binding"
        result["reason"] = "missing-submission-binding：本地评估没有本次提交绑定"
        return result

    required = ("schema", "draft", "action", "assessment_id",
                "assessed_commit", "assessed_content_sha256",
                "submitted_content_sha256", "target_path", "base_commit", "submission_id")
    if submission.get("action") != "postmortem_only":
        required += ("case_id",)
    missing = [name for name in required if not str(submission.get(name) or "")]
    head_value = str(submission.get("head_commit") or submission.get("head") or "")
    if not head_value:
        missing.append("head_commit")
    if missing:
        result["code"] = "missing-submission-binding"
        result["reason"] = "missing-submission-binding：提交绑定缺 " + ", ".join(missing)
        return result
    if submission.get("schema") != "groom-submission/v1" or submission.get("draft") != key:
        result["reason"] = "submission schema 或草稿键不匹配"
        return result
    if compute_submission_id(submission) != submission.get("submission_id"):
        result["reason"] = "submission_id 与提交绑定内容不一致"
        return result

    from groom_sweep import _identity_error, _pr_ident
    identity = _identity_error(entry or {})
    ident = _pr_ident(entry or {})
    if identity or not all(ident):
        result["code"] = "identity-mismatch"
        result["reason"] = identity or "PR 身份缺 host、完整 repo 或 number"
        return result
    expected_url = str(getattr(args, "pr_url", None) or "")
    if expected_url and _pr_ident(dict(entry, url=expected_url)) != ident:
        result["code"] = "identity-mismatch"
        result["reason"] = "命令指定的 PR 与草稿台账不属于同一 PR"
        return result
    state = str(entry.get("state") or "").lower()
    # 显式 Git 模式仍核验目标分支祖先、PR 身份、提交头和内容，绝不覆盖已关闭记录。
    git_only = getattr(args, "allow_git_only", False) and state in ("open", "unknown")
    if state != "merged" and not git_only and not getattr(args, "allow_unmerged", False):
        result["reason"] = f"PR 当前不是 merged（{entry.get('state') or 'unknown'}）"
        return result
    if str(entry.get("submission_id") or "") != str(submission.get("submission_id") or ""):
        result["code"] = "submission-mismatch"
        result["reason"] = "PR 台账已经关联另一份 submission，不用旧结果清理新版本"
        return result

    action = str(submission.get("action") or submission.get("decision") or "")
    binding = doc.get("content_binding") or {}
    if (doc.get("assessment_id") != submission.get("assessment_id")
            or str(binding.get("sha256") or "") != str(submission.get("assessed_content_sha256") or "")
            or assessment_action(doc) != action):
        result["code"] = "submission-mismatch"
        result["reason"] = "当前评估已在提交后变化，停用旧 submission"
        return result

    head, head_why = _rev(root, head_value)
    if head is None:
        result["reason"] = f"提交头解析失败：{head_why}"
        return result
    entry_head, _ = _rev(root, entry.get("head"))
    platform_head, _ = _rev(root, getattr(args, "pr_head", None))
    if entry_head != head or (platform_head and platform_head != head):
        result["code"] = "head-mismatch"
        result["reason"] = "PR 当前 head 与 submission.head_commit 不一致"
        return result
    result["head_commit"] = head
    diff_base, why = _merge_diff_base(content, merge, head, submission)
    if diff_base is None:
        result["code"] = "head-mismatch" if "head_commit" in why else "missing-evidence"
        result["reason"] = why
        return result
    rel = str(submission.get("target_path") or "").replace("\\", "/")
    if not rel or rel.startswith("/") or ".." in rel.split("/"):
        result["reason"] = "submission.target_path 不是安全的仓库相对路径"
        return result
    change, why = _change_for_path(content, diff_base, merge, rel)
    if change is None:
        result["code"] = "pr-diff-mismatch"
        result["reason"] = why
        return result
    if action == "new_pattern" and not change["is_new"]:
        result["reason"] = "new_pattern 的目标在本 PR 中不是新增"
        return result
    if action == "variant" and change["is_new"]:
        result["reason"] = "variant 的目标在本 PR 中不是修改已有 Case"
        return result
    if action not in TARGET_STATE:
        result["reason"] = f"submission.action 不是终态动作（{action}）"
        return result

    case_id = str(submission.get("submitted_case_id") or submission.get("case_id") or "")
    if action in ("postmortem_only", "covered"):
        if action == "postmortem_only" and (case_id or not quarterly_postmortem(rel)):
            result["reason"] = "仅复盘须指向季度目录下的复盘文件，不能绑定案例编号"
            return result
        if not rel.startswith("postmortems/") or "/inbox/" in rel or "/.done/" in rel:
            result["reason"] = "covered 的目标不是转正后的 postmortem"
            return result
        text, why = _git_show(content, merge, rel)
        if why:
            result["reason"] = why
            return result
        content_sha = _text_sha(text)
        if action == "covered" and case_id not in knowledge_cases(content):
            result["reason"] = f"covered 的候选 {case_id} 不在合入后的 knowledge/ 里"
            return result
    else:
        case, why = _case_at_path(content, merge, rel, case_id)
        if case is None:
            result["reason"] = why
            return result
        content_sha = canonical_content_sha(case)
        if content_sha != str(submission.get("assessed_content_sha256") or ""):
            result["code"] = "content-mismatch"
            result["reason"] = "合入内容与评估指纹不一致"
            return result
        if str(case.get("category") or "") != str(submission.get("category") or ""):
            result["reason"] = "合入 Case 分类与 submission 不一致"
            return result
    if content_sha != str(submission.get("submitted_content_sha256") or ""):
        result["code"] = "content-mismatch"
        result["reason"] = "合入内容与 submitted_content_sha256 不一致，保留待核对"
        return result

    current = next((draft for draft in find_drafts(inbox) if draft.key == key), None)
    move_draft, evidence_draft = _recovery_drafts(inbox, key, current)
    if evidence_draft is None:
        result["code"] = "missing-draft"
        result["reason"] = "草稿不在 inbox 或 .done，且没有匹配的成功收尾记录"
        return result
    if action == "postmortem_only":
        try:
            cases = draft_cases(evidence_draft)
            if (len(cases) != 1 or case_fingerprint(cases[0]) != doc.get("draft_sha256")
                    or source_changed(evidence_draft, doc) or not postmortem_matches(evidence_draft, text)):
                result["reason"] = "复盘来源草稿与评估不一致"
                return result
        except Exception as exc:
            result["reason"] = f"复盘草稿读取失败，保留待核对。{exc}"
            return result
    session, session_reason, ambiguous = source_session_of(evidence_draft)
    if ambiguous:
        result["reason"] = session_reason
        return result
    result.update({
        "status": "ready", "decision": action, "case_id": case_id,
        "state": TARGET_STATE[action], "session": session,
        "trace": "pending" if session else "skipped", "reason": session_reason,
        "target_path": rel, "content_sha256": content_sha,
        "cleanup_record": dict(submission, status="ready"),
        "_move_draft": move_draft,
    })
    return result


def _public_plan(plan: dict) -> dict:
    return {key: value for key, value in plan.items()
            if not key.startswith("_") and key != "cleanup_record"}


def _result_summary(results: list) -> dict:
    return {
        "completed": sum(item.get("status") in ("closed", "already-done") for item in results),
        "ready": sum(item.get("status") == "ready" for item in results),
        "pending": sum(item.get("status") in ("pending", "skipped") for item in results),
        "failed": sum(item.get("status") in ("error", "failed", "cleanup-failed")
                      for item in results),
    }


def _run_submissions(args) -> int:
    root = repo_root(Path(args.repo).resolve() if args.repo else Path.cwd())
    inbox = shared_inbox(root)
    if not inbox.is_dir():
        print(f"找不到 inbox：{inbox}", file=sys.stderr)
        return 2
    merge, why = _rev(root, args.merge)
    if merge is None:
        print(f"合入提交解析不到：{why}", file=sys.stderr)
        return 2
    try:
        ledger = pr_status.load_ledger(root)
    except Exception as exc:
        print(f"PR 记录读不出：{exc}", file=sys.stderr)
        return 2
    prs = ledger.get("prs") if isinstance(ledger.get("prs"), dict) else {}
    entries = [prs.get(key) if isinstance(prs.get(key), dict) else {} for key in args.draft_key]
    base_ref = _base_ref_for_entries(root, entries, args)
    if not getattr(args, "allow_unmerged", False):
        ok, why = verify_merged(root, merge, base_ref)
        if not ok:
            print(why, file=sys.stderr)
            return 2
    content, why = _isolated_root(root, merge)
    if content is None:
        print(f"无法在合入提交 {merge[:12]} 上建立隔离检出：{why}", file=sys.stderr)
        return 2
    traces = Path(args.traces) if args.traces else resolve_traces(root)
    results, cleanup_report = [], None
    try:
        plans = [_plan_submission(content, root, inbox, key, prs.get(key), merge, args)
                 for key in args.draft_key]
        targets = {}
        for plan in plans:
            if plan.get("status") == "ready":
                targets.setdefault(plan.get("target_path"), []).append(plan)
        for duplicates in targets.values():
            if len(duplicates) > 1:
                for plan in duplicates:
                    plan["status"] = "error"
                    plan["code"] = "ambiguous-target"
                    plan["reason"] = "多份草稿指向同一目标路径，无法唯一归属"
                    plan.pop("cleanup_record", None)

        for plan in plans:
            if plan.get("status") == "ready" and args.apply:
                try:
                    if plan.get("session"):
                        plan["trace"] = writeback_trace(content, traces, plan["session"],
                                                        plan["state"], plan["case_id"])
                    if str(plan["trace"]).startswith("error:"):
                        plan["status"] = "error"
                        plan["reason"] = "trace 回写失败，草稿保留在队列：" + str(plan["trace"])[6:]
                    else:
                        plan["moved"] = move_draft(plan["_move_draft"], inbox / ".done", apply=True)
                        submission = dict(plan["cleanup_record"])
                        submission.pop("status", None)
                        append_log(inbox, {
                            "at": now_iso(), "draft": plan["draft"],
                            "decision": plan["decision"], "case_id": plan["case_id"],
                            "state": plan["state"], "session": plan.get("session"),
                            "trace": plan.get("trace", "skipped"), "moved": plan["moved"],
                            "status": "closed", "mode": "after-merge", "merge": merge,
                            "submission_id": plan.get("submission_id"),
                            "head_commit": plan.get("head_commit"),
                            "assessed_commit": submission.get("assessed_commit"),
                            "assessment_id": submission.get("assessment_id"),
                            "assessed_content_sha256": submission.get("assessed_content_sha256"),
                            "submitted_content_sha256": submission.get("submitted_content_sha256"),
                            "content_sha256": plan.get("content_sha256"),
                            "target_path": plan.get("target_path"),
                            "category": submission.get("category"),
                            "candidate_case": submission.get("candidate_case"),
                            "validation": submission.get("validation"),
                            "submission": submission,
                        })
                        plan["status"] = "closed"
                        plan["cleanup_record"]["status"] = "closed"
                except Exception as exc:
                    plan["status"] = "error"
                    plan["reason"] = f"收尾失败：{exc}"
            results.append(plan)

        successful = [dict(plan["cleanup_record"], status="closed")
                      for plan in results
                      if plan.get("status") in ("closed", "already-done")
                      and isinstance(plan.get("cleanup_record"), dict)]
        if args.apply and not args.no_cleanup and successful:
            try:
                from groom_cleanup import cleanup_records
                cleanup_report = cleanup_records(
                    successful, content, args.base or f"{merge}^1", merge,
                    apply=True, post_merge=True,
                    pr_label=str(getattr(args, "pr_url", None) or ""))
            except Exception as exc:
                cleanup_report = {"ok": False, "error": str(exc)}
            if not isinstance(cleanup_report, dict) or cleanup_report.get("ok") is False:
                for plan in results:
                    if plan.get("status") in ("closed", "already-done"):
                        plan["status"] = "cleanup-failed"
                        plan["reason"] = (cleanup_report.get("error")
                                          if isinstance(cleanup_report, dict) else str(cleanup_report))

        public = [_public_plan(plan) for plan in results]
        failed = any(plan.get("status") in ("error", "failed", "cleanup-failed") for plan in results)
        payload = {"ok": not failed, "applied": bool(args.apply), "merge": merge,
                   "results": public, "draft_results": public,
                   "summary": _result_summary(public), "cleanup": cleanup_report}
        if args.json:
            print(dump_json(payload))
        else:
            for item in public:
                print(f"{item['status']:<14} {item['draft']}"
                      + (f" · {item['reason']}" if item.get("reason") else ""))
        return 2 if failed else 0
    finally:
        _remove_isolated(root, content)


def run(args) -> int:
    if getattr(args, "draft_key", None):
        return _run_submissions(args)
    return _run_body_legacy(args)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PR 合入后的统一收尾入口")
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
    ap.add_argument("--pr-url", default=None, help="本次收尾预期对应的 PR URL")
    ap.add_argument("--allow-git-only", action="store_true",
                    help="仅供显式启用 Git 证据的 sweep 调用，仍校验合入提交在目标分支上")
    ap.add_argument("--pr-head", default=None, help="平台返回的 PR headRefOid（有则与 submission 核对）")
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
