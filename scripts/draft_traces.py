"""定时复盘只写本机待审队列，不评估与现有知识的关系。"""

import argparse
import hashlib
import json
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import yaml

from _cli import emit, main_entry
from _yaml import load_text
from exec_log_path import log_lock, log_lock_error, main_checkout
from groom_common import find_drafts
from groom_close_draft import source_sessions
from pack_traces import SESSION, prepare_git_env, probe_directory, read_trace
from sediment_batch import mark_submitted, sed_state
from trace_transition import OFFLOAD_LOCK_DIR
from verify_case_draft import check_case, load_reference_index


def sources(inbox):
    return {sid for draft in find_drafts(inbox) for sid in source_sessions(draft)}


def eligible(path, seen):
    if path.stem in seen:
        return None
    record = read_trace(path)
    if not record:
        return None
    fingerprint, files = record
    raw = files[path.name]
    if sed_state(load_text(raw.decode("utf-8-sig"))) != "none":
        return None
    return {"sid": path.stem, "fingerprint": fingerprint, "sha": hashlib.sha256(raw).hexdigest(),
            "report": hashlib.sha256(files[path.stem + ".report.md"]).hexdigest() if len(files) > 1 else ""}


def scan(root):
    seen = sources(root / "postmortems/inbox")
    items = []
    errors = 0
    for path in sorted((root / "traces").glob("*.yaml")):
        try:
            item = eligible(path, seen)
        except (yaml.YAMLError, ValueError, OSError, TypeError, AttributeError):
            errors += 1
            continue
        if item:
            items.append(item)
    return {"items": items, "errors": errors}


def check_request(root, repo, request):
    config = json.loads((root / "traces/drafting.json").read_text(encoding="utf-8"))
    if (config.get("id") != request or config.get("action") not in ("enable", "now")
            or Path(config["repo"]).resolve() != repo.resolve()):
        raise ValueError("自动沉淀已停止或授权改变")
    return config.get("sandboxMode") == "workspace-write"


def draft_denied(path):
    return ("Windows 沙箱未授权该目录或文件。请更新 DSH 或检查低完整性标签与用户写权限。"
            "可先关闭自动沉淀，切换会话到「完全权限」，点「立即沉淀」。完成后切回工作区写权限再按需开启。"
            f"路径为 {path}")


def preflight(root, repo, request):
    windows = check_request(root, repo, request) and sys.platform == "win32"
    for rel, name in (("postmortems/inbox", ".auto-draft.lock"), ("traces", ".transition-write.lock"),
                      ("traces/" + OFFLOAD_LOCK_DIR, None)):
        dest = root / rel
        lock = dest / name if name else None
        if dest.resolve() != root.resolve() / rel or (lock and lock.is_symlink()):
            raise ValueError(f"请检查写锁路径 {dest}")
        try:
            if lock:
                probe_directory(dest)
                if lock.exists():
                    with lock.open("r+b"):
                        pass
            else:
                # 后台写入器用目录作会话锁，还需能在锁内创建 pid 文件。
                probe = dest / f".draft-probe-{uuid.uuid4().hex}.lock"
                probe.mkdir(parents=True)
                try:
                    probe_directory(probe)
                finally:
                    probe.rmdir()
        except PermissionError as exc:
            if windows and getattr(exc, "winerror", None) not in (32, 33):
                raise ValueError(draft_denied(exc.filename or dest)) from exc
            raise
    return windows


def save(root, repo, request, payload):
    traces = root / "traces"
    inbox = root / "postmortems/inbox"
    sid = payload["sid"]
    if not SESSION.fullmatch(sid):
        raise ValueError("诊断编号无效")
    path = traces / (sid + ".yaml")
    draft = load_text(payload["yaml"])
    cases = draft.get("cases") if isinstance(draft, dict) else None
    if not isinstance(cases, list) or len(cases) != 1 or not isinstance(cases[0], dict):
        raise ValueError("草稿须包含一条 cases 记录")
    case = cases[0]
    if case.get("source_session") != sid or not payload["markdown"].strip():
        raise ValueError("请核对来源会话和复盘正文")
    issues = []
    check_case(case, path, load_reference_index(repo) if case.get('ref_knowledge') else {}, issues.append, lambda _: None, repo)
    if issues:
        raise ValueError("；".join(issues[:3]))
    key = "auto-" + hashlib.sha256(sid.encode()).hexdigest()[:24]
    md = inbox / (key + ".md")
    target = inbox / (key + ".case.yaml")
    draft = {"created_at": datetime.now(timezone.utc).isoformat(), "cases": cases}
    body = yaml.safe_dump(draft, allow_unicode=True, sort_keys=False)
    preflight(root, repo, request)
    with log_lock(inbox / ".auto-draft") as locked:
        if not locked:
            raise ValueError("无法锁定草稿目录。" + log_lock_error())
        item = eligible(path, sources(inbox))
        if not item or item["fingerprint"] != payload["fingerprint"] or item["sha"] != payload["sha"]:
            raise ValueError("来源已变化或已有草稿，请重新扫描")
        check_request(root, repo, request)
        created = []
        try:
            for dest, text in ((md, payload["markdown"]), (target, body)):
                with dest.open("x", encoding="utf-8") as f:
                    created.append(dest)
                    f.write(text)
            _, _, failed = mark_submitted(traces, [sid], target.relative_to(root).as_posix(),
                                          True, root=repo, expected_shas={sid: item["sha"]})
            if failed:
                raise ValueError(failed[0][1])
        except Exception:
            for dest in reversed(created):
                dest.unlink(missing_ok=True)
            raise
    return {"key": key}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--request", required=True)
    ap.add_argument("--save")
    args = ap.parse_args()
    repo = Path(__file__).resolve().parents[1]
    prepare_git_env()
    root = main_checkout(repo)
    if not root or any((root / rel).resolve() != root.resolve() / rel
                       for rel in ("traces", "postmortems/inbox/.auto")):
        emit({"ok": False, "message": "请检查主检出和本地草稿目录"})
        return 2
    try:
        if args.save:
            if not re.fullmatch(r"[a-f0-9-]{36}", args.save):
                raise ValueError("请求编号无效")
            pending = root / "postmortems/inbox/.auto" / (args.save + ".json")
            data = save(root, repo, args.request, json.loads(pending.read_text(encoding="utf-8")))
        else:
            data = scan(root)
            if data["items"] and preflight(root, repo, args.request):
                # 旧诊断可能没有继承目录的新标签。保存时要原子替换原件，不能只检查目录。
                for item in data["items"]:
                    path = root / "traces" / (item["sid"] + ".yaml")
                    try:
                        with path.open("r+b"):
                            pass
                    except PermissionError as exc:
                        item["error"] = str(exc) if getattr(exc, "winerror", None) in (32, 33) else draft_denied(path)
        emit({"ok": True, **data})
    except (yaml.YAMLError, OSError, ValueError, KeyError, TypeError) as exc:
        emit({"ok": False, "message": str(exc)[:500]})
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
