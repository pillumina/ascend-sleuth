#!/usr/bin/env python3
# exec_log_path.py —— exec-log 的路径解析（单一事实源）
#
# 为什么需要它（2026-09-10 修一个结构缺陷）：
#   原先 exec-log 固定写在 `<检出>/metrics/skill-exec-log.yaml`，而它是 .gitignore 运行时件。
#   本仓库又**强制每个 agent/session 在独立 worktree 里工作**（CLAUDE.md「多 agent 协作」）——
#   两条叠加的后果实测如下（在临时仓库复现）：
#     ① 代理在 worktree 里收尾落了记录 → **主检出读不到**，而主检出正是用户会话的 cwd、
#        也是 DSH 面板读数据的地方 → "执行现场"区块常年空着，可见性形同虚设；
#     ② 收工 `git worktree remove` → 记录**随 worktree 一起消失**——流水直接丢，谈不上"统一执行记录"。
#        注（2026-09-14 更正）：这里原写"甚至要 `--force`，因为那份未跟踪文件"，实测（git 2.39）
#        是**不用 `--force` 也不报错**——gitignore 的未跟踪件不计入 dirty，随 worktree **静默**
#        一并被删。这条丢失路径比原先以为的更安静，这正是"跨 session 复用的运行时件必须锚到主检出"
#        的硬理由。
#   即：一个 per-worktree 的运行时文件，被拿来当"全流程观测记录"用，语义不成立。
#
# 现在的语义（同一克隆内共享）：
#   路径 = **主检出**（`git rev-parse --git-common-dir` 的父目录）下的 metrics/skill-exec-log.yaml。
#   同一克隆的所有 worktree 共写/共读同一份：
#     - 代理在任意 worktree 收尾落的记录，主检出立即能读到（面板可见）；
#     - worktree 清理不再丢数据（文件不在 worktree 内）；
#     - 无 git（沙箱/CI）时退化为检出内路径，保证隔离与可跑。
#   并发：多个 worktree 可能同时 append —— 该文件是 read-modify-write，**写侧必须持锁**
#   （见 log_skill_exec.py 的 flock），这也正是 CLAUDE.md「串行操作」那条纪律的适用场景。
#
# 边界（不假装）：**跨克隆/跨机不聚合**——本文件只解决"同一克隆内的一致性"。要跨机，
#   得让**聚合值**（不是流水）进 git（如 metrics/timeline.yaml），见 tail_exec_log.py --summary
#   与 docs/mechanism/operations.md。
#
# 用法（调用方共用）：
#   from exec_log_path import LOG_REL, resolve
#   path, where = resolve(root, explicit=args.log, local=args.local)
#   path, where = resolve_rel(root, MEASURE_LOG_REL)      # 第二个共享件（口径同一条）
#
# 2026-09 泛化：**"同一克隆共享的运行件"不只 exec-log 一件**。`metrics/ev-measure-log.yaml`
#   （EV 卡预测的实测记录，判据「声明了却没测」的数据源）有一模一样的两个约束：面板读主检出、
#   worktree 清理不能丢数据。所以共享件路径解析与写锁原语都收在本模块，不再各写一份
#   （抄两份 = 口径漂移的经典来源；本模块的注释已经因为同一原因被引用过多次）。
#   `src-code/`（按版本平铺的上游源码缓存，见 scripts/src_fetch.py）是第三件：同样 .gitignore、
#   同样"新 worktree 没有它、worktree 清理连它一起删"，而且**更贵**（一次 clone 是分钟级 + 上百 MB）。
#   它多一层语义：缓存根共享，**版本目录各自独立**（并发诊断各读各版本，不共享可变检出）。

import os
import subprocess
import time
from contextvars import ContextVar
from contextlib import contextmanager
from pathlib import Path

LOG_REL = Path("metrics") / "skill-exec-log.yaml"
# EV 卡预测的实测记录（reviewer 跑 ev_measure.py --run 时 append 一笔）
MEASURE_LOG_REL = Path("metrics") / "ev-measure-log.yaml"
# 按版本平铺的上游源码缓存根（scripts/src_fetch.py 用；版本目录在其下）
SRC_CODE_REL = Path("src-code")
# 文档面摄取的上游正文缓存根（scripts/gc_docs.py 用；<org>/<repo>/<commit12>/ 在其下）
REF_DOCS_REL = Path("ref-docs")

# where 的含义（人读输出里直接标注，防止把"本地"读成"全系统"）
WHERE_LABEL = {
    "explicit": "指定路径（--log）",
    "local": "检出内（--local 强制）",
    "shared": "同一克隆共享（主检出 metrics/；所有 worktree 共写共读）",
    "fallback": "检出内（无 git 环境，退化）",
}
# src-code 的 where 标签（同一条语义，不同目录名——标签里点明目录，读的人不必回查代码）
WHERE_LABEL_SRC = {
    "explicit": "指定路径（--dest）",
    "local": "检出内（--local 强制）",
    "shared": "同一克隆共享（主检出 src-code/；所有 worktree 共读共写）",
    "fallback": "检出内（无 git 环境，退化）",
}


def _git_common_dir(root: Path):
    """git common dir 的绝对路径；失败返回 None（不抛）。"""
    root = Path(root).resolve()
    for args in (
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        ["git", "rev-parse", "--git-common-dir"],
    ):
        try:
            r = subprocess.run(args, capture_output=True, text=True, cwd=str(root),
                               encoding="utf-8", errors="replace")
        except Exception:
            continue
        if r.returncode != 0:
            continue
        # 老版本 git（如 2.28）不认识 --path-format，会把它原样打进 stdout 多一行；
        # 取最后一行才是路径。相对路径按 root 解析，否则父目录会退化成 "."，
        # traces/ 等共享件就变成相对路径（面板读时间线时报「必须是绝对路径」）。
        lines = [line.strip() for line in (r.stdout or "").splitlines() if line.strip()]
        if not lines:
            continue
        p = Path(lines[-1])
        if not p.is_absolute():
            p = root / p
        return p.resolve()
    return None


def main_checkout(root: Path):
    """主检出根（同一克隆的"共享侧"）；拿不到返回 None。

    这套语义**不只用于 exec-log**：`traces/` 同样是各检出各一份的运行时件，而周批的指标
    生产者（trace_metrics.py）要读它——在 worktree 里跑会静默读不到（2026-09-10 实测：
    worktree 里 `traces/` 不存在 → "未找到任何 traces/*.yaml" → 周批会产出**空诊断指标**）。
    所以 metrics_snapshot.py 也用它来定位 traces 该读哪一份。
    """
    common = _git_common_dir(Path(root))
    if common is None:
        return None
    main_root = common.parent              # <主检出>/.git → <主检出>
    if (main_root / ".git").exists() or (main_root / "metrics").exists():
        return main_root
    return None


def resolve_rel(root: Path, rel: Path, explicit: Path = None, local: bool = False):
    """任意共享运行件 → (path, where)。绝不抛异常——取不到就老实退化。

    `resolve()` 是本函数在 exec-log 上的特例（保留旧签名，三个调用方不动）。
    """
    root = Path(root)
    if explicit is not None:
        return Path(explicit), "explicit"
    if local:
        return root / Path(rel), "local"
    main_root = main_checkout(root)
    if main_root is not None:
        return main_root / Path(rel), "shared"
    return root / Path(rel), "fallback"


def resolve(root: Path, explicit: Path = None, local: bool = False):
    """exec-log 的路径解析（保留原签名）。"""
    return resolve_rel(root, LOG_REL, explicit=explicit, local=local)


def resolve_src_code(root: Path, explicit: Path = None, local: bool = False):
    """源码缓存根的路径解析 → (cache_root, where)。语义与 resolve 完全同条（同一克隆共享）。"""
    return resolve_rel(root, SRC_CODE_REL, explicit=explicit, local=local)


def describe_src(path: Path, where: str) -> str:
    return f"{path}（{WHERE_LABEL_SRC.get(where, where)}）"


WHERE_LABEL_REF = {
    "explicit": "指定路径（--dest）",
    "local": "检出内（--local 强制）",
    "shared": "同一克隆共享（主检出 ref-docs/；所有 worktree 共读共写）",
    "fallback": "检出内（无 git 环境，退化）",
}


def describe_ref(path: Path, where: str) -> str:
    return f"{path}（{WHERE_LABEL_REF.get(where, where)}）"


def resolve_ref_docs(root: Path, explicit: Path = None, local: bool = False):
    """上游文档正文缓存根的路径解析 → (cache_root, where)。语义与 src-code 完全同条。

    为什么同条：抓下来的正文同样是 .gitignore 件，同样"新 worktree 没有它、worktree 清理连它
    一起删"，而重新抓取要付网络与限流成本。锚到主检出后，同一克隆的所有 worktree 共读一份，
    多个摄取批次不必各自重抓。
    """
    return resolve_rel(root, REF_DOCS_REL, explicit=explicit, local=local)


# ---------------------------------------------------------------- 检出侧运行时件的统一解析
# 除上面三件**文件**外，还有若干**目录**级运行时件（下表）。它们与"跨 session 复用"同一条语义，
# 但写侧常常是 agent 按 prose 写相对路径（`traces/<session>.yaml`、`postmortems/inbox/...`），
# 于是同一克隆里"在哪个检出跑"决定了记录落在哪——worktree 里写的记录主检出读不到、worktree 一清
# 就静默消失（`git worktree remove` 对 ignore 件不报错、不需 --force）。把它们收进同一张表 + 同一个
# 解析入口（scripts/shared_dir.py 是对 agent 的 CLI），跨侧可见性就从"看人在哪跑"变成结构保证。
CHECKOUT_DIRS = {
    "traces": Path("traces"),                              # 诊断轨迹（误诊归因的唯一依据）
    "inbox": Path("postmortems") / "inbox",                # to-postmortem / issue-ingest 草稿队列
    "proposals-sessions": Path("proposals") / "sessions",  # 自演进会话进度
    "proposals-tasks": Path("proposals") / "tasks",
    "proposals-reviews": Path("proposals") / "reviews",
    "proposals-experiments": Path("proposals") / "experiments",
    "ref-docs": Path("ref-docs"),                          # 上游文档正文缓存（scripts/gc_docs.py 的抓取面）
    # 结算游标（settle_trace_feedback / settle_s2_feedback 的幂等状态）——纯本地运行时件，
    # 与摄取记录（ingest-state.json 的 sources.<repo>）分家：记录要跨机同步故 tracked 走 PR，
    # 游标只在本地判「这个 session 结算过没有」，进 git 只会让每次结算都变成一次 PR。
    "settle-state": Path(".settle-state.json"),
    # 一次诊断的本机记录（含逐次工具调用明细与 token 账单）：gitignored，锚主检出——
    # 面板与汇总脚本读的是主检出那一份，写侧在 worktree 里跑也要落在同处。
    "entry-activity-local": Path("metrics") / "entry-activity.local",
    # 自演进样本/结论/执行记录（.s2-replay/evolve/）：候选队列与结论只追加，worktree 清理
    # 时不能跟着消失；面板与 brief 读主检出那一份，写侧在 worktree 跑也要落同处。
    "evolve": Path(".s2-replay") / "evolve",
    # learn skill 的学习进度（每主题一份 YAML）：gitignored，锚主检出——跨 worktree 共读共写，
    # worktree 清理不丢；面板与指标不消费，只供 learn skill 续接时读取。
    "learn-progress": Path("learn-progress"),
}


def resolve_checkout_dir(name: str, root: Path, local: bool = False):
    """上表某个目录 → (path, where, rel)。名字不认识 → (None, "unknown", None)。"""
    rel = CHECKOUT_DIRS.get(name)
    if rel is None:
        return None, "unknown", None
    path, where = resolve_rel(root, rel, explicit=None, local=local)
    return path, where, rel


def describe_checkout_dir(path: Path, rel: Path, where: str) -> str:
    """人读一行：**点明它落在哪个检出**（防把"这份"读成"全系统"）。"""
    if where == "shared":
        return f"{path}（同一克隆共享：主检出 {rel}/，所有 worktree 共读共写）"
    if where == "local":
        return f"{path}（检出内 {rel}/，--local 强制）"
    return f"{path}（检出内 {rel}/：无 git 环境，退化）"


def resolve_traces(root: Path) -> Path:
    """`traces/` 该读/写哪一份 = **主检出**那一份（worktree 里往往为空）。

    写侧（诊断按 prose 写 trace）与读侧（面板 / 周批指标 / 结算脚本）必须指向同一份，否则
    "记录了但看不见"与"读不到就当成没有"同时发生。无 git 环境退化为传入的 root。
    """
    main = main_checkout(Path(root))
    return ((main if main is not None else Path(root)) / CHECKOUT_DIRS["traces"]).resolve()


_lock_error = ContextVar("log_lock_error", default="")


def log_lock_error() -> str:
    """最近一次取锁失败的原因，供收到 False 的调用方展示。"""
    return _lock_error.get()


@contextmanager
def log_lock(path: Path):
    """共享运行件的跨进程写锁。yield True=已持锁 / False=取锁失败，原因见 log_lock_error()。

    read-modify-write 无锁 = 后写覆盖先写（丢记录）或算出重复 seq。原先只实现了 flock，
    于是"无 fcntl 的平台（Windows）退化为不加锁"——而 Windows 是本仓明确支持的开发平台
    （见 docs/guide/windows-setup.md），等价于**在 Windows 上静默丢记录**：端到端演练实测
    10 条并发写入只落 2 条（rehearse_evolve_loop 的共享 exec-log 段）。现在补上
    Windows 的等价原语（msvcrt.locking），两平台都真持锁。缺少锁组件或 Windows 等待超时都返回 False。
    两个共享件（exec-log / ev-measure-log）共用本原语。
    """
    _lock_error.set("")
    lock_path = path.with_suffix(path.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import fcntl
    except ImportError:
        fcntl = None
    if fcntl is not None:
        with open(lock_path, "a+") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield True
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return
    try:
        import msvcrt
    except ImportError:
        _lock_error.set("本机没有 fcntl 或 msvcrt 锁组件")
        yield False
        return
    # msvcrt.locking 锁的是"从当前文件位置开始的 N 字节"，所以被锁文件必须先有那 1 字节。
    # 用非阻塞 + 退避轮询而不是 LK_LOCK：后者在争用超时后直接抛异常，写侧拿不到锁就丢记录，
    # 而"等一会儿"正是这里想要的语义。
    # open 也在轮询循环内：宿主重启瞬间旧进程还握着文件句柄时，open("a+b") 本身就可能被
    # 拒绝（Permission denied），把 open 与 locking 一起轮询，两种情况都等而不是立刻抛。
    reason = "等待超时"
    deadline = time.monotonic() + 10.0
    fh = None
    while time.monotonic() < deadline:
        try:
            if fh is None:
                fh = open(lock_path, "a+b")
            if os.path.getsize(lock_path) == 0:
                fh.write(b"\0")
                fh.flush()
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            break
        except OSError as exc:
            reason = f"{'打开' if fh is None else '锁定'} {lock_path} 失败（{exc}）。请检查写权限或其他进程是否占用。"
            if fh is not None:
                try:
                    fh.close()
                except OSError:
                    pass
                fh = None
            time.sleep(0.02)
    if fh is None:
        _lock_error.set(reason)
    try:
        yield fh is not None
    finally:
        if fh is not None:
            try:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            finally:
                fh.close()


def write_refused_message(what: str, path: Path, exc: OSError) -> str:
    """文件层拒绝的一句话：带真实路径与系统原因。

    开锁文件、建目录、替换文件都会被系统拒绝（Windows 上是 `[Errno 13]`）。
    这类错误不能只报成「写失败」：面板要据此给可复制指令，终端要据此查属性与 ACL
    （`exec_log_path` 管共享运行件的落点与锁，措辞也放在这里，避免各写一份）。
    路径取异常自带的 filename（真正失败的那一个），取不到才退回传入路径。
    """
    failed = getattr(exc, "filename", None) or str(path)
    reason = getattr(exc, "strerror", None) or exc.__class__.__name__
    return f"{what}写不进去：{failed}（{reason}）"


def describe(path: Path, where: str) -> str:
    return f"{path}（{WHERE_LABEL.get(where, where)}）"
