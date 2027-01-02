"""按本单的结构化引用附带证据。日常包优先用脱敏副本，没有副本时用原件。"""

import hashlib
import json
import os
import re
import stat
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath


def safe_relative(name):
    """ZIP 成员要能在不同平台按同一路径解压。"""
    return all(part and not part.endswith((".", " "))
               and not re.search(r'[\\:*?"<>|\x00-\x1f]', part)
               and not PureWindowsPath(part).is_reserved()
               for part in name.split("/"))


def _relative(ref, sid, traces):
    name = ref.replace("\\", "/").removeprefix("./")
    if Path(name).is_absolute():
        # 只做路径前缀比较。读取时仍从本单目录逐层检查，绝不跟随外部路径。
        try:
            name = Path(name).relative_to(traces / "evidence" / sid).as_posix()
        except ValueError:
            return None
    elif name.startswith(("traces/", "evidence/")):
        name = name.removeprefix("traces/")
        prefix = f"evidence/{sid}/"
        if not name.startswith(prefix):
            return None
        name = name[len(prefix):]
    return name if safe_relative(name) else None


def checked_file(traces, member):
    """逐层拒绝链接和 Windows 重解析点。缺失与越界分开记录。"""
    path = traces
    try:
        for part in member.split("/"):
            path = path / part
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("证据路径不能经过链接")
    except (FileNotFoundError, NotADirectoryError):
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve() != path:
        raise ValueError("证据必须是单独的普通文件")
    return path


@contextmanager
def open_evidence(traces, member):
    """打开后复核文件身份，避免把打包期间替换的链接或半份日志交出去。"""
    path = checked_file(traces, member)
    if path is None:
        raise ValueError("打包时证据已移走，请重试")
    before = path.stat()
    with path.open("rb") as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise ValueError("打开证据时文件已变化，请重试")
        yield stream
        current = checked_file(traces, member)
        if current is None:
            raise ValueError("打包时证据已移走，请重试")
        after = current.stat()
        if (not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns
                or before.st_size != after.st_size):
            raise ValueError("打包时证据已变化，请重试")


def _references(doc):
    """保留字段位置，接收端据此找回 inline 和引文，不复制正文。"""
    yield "evidence", doc.get("evidence"), None
    for key in ("trace", "incident_timeline", "upstream_timeline", "revisions", "failure_process"):
        rows = doc.get(key)
        if key == "failure_process" and isinstance(rows, dict):
            rows = rows.get("nodes")
            key += ".nodes"
        for i, row in enumerate(rows if isinstance(rows, list) else []):
            if isinstance(row, dict):
                yield f"{key}[{i}].evidence", row.get("evidence"), row.get("quote")


def hash_stream(stream, target=None):
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
        if target is not None:
            target.write(chunk)
    return digest.hexdigest()


def stream_evidence(traces, member, target=None):
    with open_evidence(traces, member) as stream:
        return hash_stream(stream, target)


def manifest_bytes(manifest):
    return json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2).encode()


def evidence_files(traces, sid, doc, logs=()):
    refs, inline = {}, []
    for field, ev, node_quote in _references(doc):
        if not isinstance(ev, dict):
            if node_quote:
                inline.append(field.removesuffix(".evidence") + ".quote")
            continue
        if ev.get("inline"):
            inline.append(field + ".inline")
        files = ev.get("files")
        names = [ev.get("file"), *(files if isinstance(files, list) else [files])]
        pairs = [(name, ev.get("quote") or node_quote) for name in names]
        quotes = ev.get("quotes")
        if isinstance(quotes, list):
            pairs.extend((q.get("file"), q.get("quote")) for q in quotes if isinstance(q, dict))
        for name, quote in pairs:
            if isinstance(name, str) and name:
                ref = _relative(name, sid, traces)
                key = (ref, ref or name)
                refs[key] = refs.get(key, False) or bool(quote)
        if not any(name for name, _ in pairs) and (node_quote or ev.get("quote") or quotes):
            inline.append(field.removesuffix(".evidence") + ".quote" if node_quote else field)

    files, entries = {}, []
    for name in sorted(logs):
        refs.setdefault((name, name), False)
    for (name, ref), quoted in refs.items():
        entry = {"ref": ref, "quoted": quoted}
        entries.append(entry)
        if not name:
            entry["status"] = "excluded"
            continue
        explicit = name in logs
        original = f"evidence/{sid}/{name}"
        member = original if explicit else f"redacted/{sid}/{name}"
        try:
            path = checked_file(traces, member)
            if path is None and not logs:
                member = original
                path = checked_file(traces, member)
            if path is None:
                if explicit:
                    raise ValueError("找不到指定的原始日志")
                # 单独的日志包只带命令行点名的原件，避免额外附上其他原件。
                entry["status"] = "withheld" if logs and checked_file(traces, original) else "missing"
                continue
        except (OSError, ValueError):
            if explicit:
                raise ValueError("指定日志缺失、不可读或路径不安全") from None
            entry["status"] = "excluded"
            continue
        entry.update(status="original" if member == original else "redacted", member=member)
        # 这里只保留目录和内容摘要，写入时流式复制，避免多份日志一起占用内存。
        digest = stream_evidence(traces, member)
        entry["sha256"] = digest
        files[member] = (traces, digest)
    manifest = {"session_id": sid, "inline": inline, "files": entries}
    files[f"{sid}.evidence.json"] = manifest_bytes(manifest)
    return files


def evidence_groups(manifests, *, v2=False):
    """按清单重建包内路径。旧版每条引用各存一份，手动指定的原件也没有摘要。"""
    groups = {}
    for sid, doc in manifests.items():
        for entry in doc["files"]:
            if not isinstance(entry, dict):
                raise ValueError("ZIP 证据条目格式不符，请移走原文件后重试")
            if "member" not in entry:
                continue
            ref = entry.get("ref")
            folder = {"original": "evidence", "redacted": "redacted"}.get(str(entry.get("status")))
            digest = entry.get("sha256")
            if (not folder or not isinstance(ref, str) or not safe_relative(ref)
                    or (not v2 and (not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest)))):
                raise ValueError("ZIP 与证据清单不符，请移走原文件后重试")
            source = f"{folder}/{sid}/{ref}"
            groups.setdefault(source if v2 else digest, []).append((source, entry))
    for key, copies in groups.items():
        source = min(name for name, _ in copies)
        # 保留一个原文件名，接收端可直接打开压缩包。选择不依赖文件遍历顺序。
        member = source if v2 or len(copies) == 1 else f"shared/{key}/{source.rsplit('/', 1)[-1]}"
        yield member, copies
