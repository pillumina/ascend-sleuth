"""本地文件操作的互斥与内容摘要；不引入新的存储后端。"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import time


@contextmanager
def exclusive(path, timeout=30):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    handle.seek(0, 2)
    if handle.tell() == 0:
        handle.write(b"0")
        handle.flush()
    deadline = time.monotonic() + timeout
    while True:
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except (OSError, BlockingIOError):
            if time.monotonic() >= deadline:
                handle.close()
                raise TimeoutError(f"lock timeout: {path}")
            time.sleep(0.025)
    try:
        yield
    finally:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


def file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def execution_files(directory):
    return {p.relative_to(directory).as_posix(): file_sha(p)
            for p in sorted(Path(directory).rglob("*"))
            if p.is_file() and p != Path(directory) / "package.yaml"}


def dependencies(root):
    root = Path(root)
    paths = set((root / "scripts" / "evolve").rglob("*.py"))
    paths.update((root / "scripts").glob("*.py"))
    paths.update((root / "experiments").glob("*.py"))
    paths.update((root / "config" / "rsi").rglob("*.yaml"))
    paths.add(root / "scripts" / "sleuth_config.py")
    return {p.relative_to(root).as_posix(): file_sha(p)
            for p in sorted(paths) if p.is_file()}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
