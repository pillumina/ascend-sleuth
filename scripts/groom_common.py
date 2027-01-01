#!/usr/bin/env python3
# groom_common.py —— Agent Groom 的确定性公共层（无模型调用、无网络调用）
#
# 这一层只做四件事，四个脚本共用同一份口径：
#   1. 找到仓库、找到"共享 inbox"（草稿与评估状态都锚在主检出，worktree 里跑也写同一份）；
#   2. 草稿发现（兼容现有平铺 `<id>.case.yaml` 与 V2 目录形态 `<uuid>/case.yaml`）；
#   3. 评估状态文件的读写（原子写 + 同克隆写锁 + 人决定与 agent 建议分家）；
#   4. git / YAML 的小工具。
#
# 为什么状态文件落在 inbox 下而不是 case 文件里：
#   - 草稿是**产出物**，评估是**过程状态**。把 assessment 写进 case.yaml 会让"草稿内容"
#     与"读过它的哪一版知识"耦合，重跑 groom 就会改草稿字节（草稿一旦提交过 PR，
#     字节变化意味着 PR diff 变化），而且人决定会与 agent 建议互相覆盖。
#   - 评估与提交记录留在本地 inbox。新 PR 只给评审者展示简报，旧 PR 仍可按原有标记收尾。

import hashlib
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - 环境问题，明确报错而不是静默
    sys.exit("需要 PyYAML：pip install pyyaml")

from _fs import atomic_write_text as _atomic_write_text, dump_yaml as _fs_dump_yaml

from exec_log_path import log_lock, resolve_checkout_dir  # noqa: E402
import _yaml  # noqa: E402

SCHEMA_ASSESSMENT = "groom-assessment/v1"
SCHEMA_SNAPSHOT = "groom-snapshot/v1"
SCHEMA_WORK_ORDER = "groom-work-order/v3"
SCHEMA_RESULT = "groom-result/v1"

VALID_CLASSIFICATIONS = ("duplicate", "covered", "variant", "new_pattern", "ambiguous")
VALID_CONFIDENCE = ("high", "medium", "low")
VALID_AXES = ("root_cause", "mechanism", "trigger", "symptoms", "fix", "environment", "verification")
VALID_AXIS_VERDICTS = ("same", "different", "unknown")
VALID_HUMAN_DECISIONS = ("new_pattern", "variant", "covered", "defer", "reject")


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def run_git(args, cwd, check=True, timeout=120):
    """跑一条 git 命令。stdout/stderr 一律 UTF-8 解码（Windows 控制台代码页不参与）。"""
    proc = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失败（{proc.returncode}）：{proc.stderr.strip()}")
    return proc


def repo_root(path: Path) -> Path:
    p = run_git(["rev-parse", "--show-toplevel"], cwd=path)
    return Path(p.stdout.strip()).resolve()


def short_sha(sha: str) -> str:
    return (sha or "")[:12]


def file_sha(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:16]


def atomic_write_text(path: Path, text: str) -> None:
    """同目录临时文件 + fsync + os.replace；实现见 _fs。"""
    _atomic_write_text(path, text)


def dump_yaml(obj) -> str:
    return _fs_dump_yaml(obj, width=1000)


def load_yaml(path: Path):
    # 走 `_yaml` 的快路径：libyaml 的 CSafeLoader，解析结果与 safe_load 相同（异常措辞随解析
    # 后端略有差异）；没编出 C 扩展时回落纯 Python。沉淀队列一次取数要解析上百份草稿与评估
    # 记录，没有 C 扩展时这项开销明显。
    with open(path, encoding="utf-8-sig") as fh:
        return yaml.load(fh, Loader=_yaml.Loader)


def load_json(path: Path):
    with open(path, encoding="utf-8-sig") as fh:
        return json.load(fh)


def json_case(value):
    """完整案例中的 YAML 日期在工作单和记录复核时统一按 ISO 文本比较。"""
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: json_case(v) for k, v in value.items()}
    if isinstance(value, list):
        return [json_case(v) for v in value]
    return value


def dump_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def sanitize_key(key: str) -> str:
    """草稿 key → 文件名安全形式。保留可读前缀，后缀加内容哈希防碰撞。"""
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", key).strip("-") or "draft"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
    return f"{safe[:80]}-{digest}"


def shared_inbox(root: Path) -> Path:
    """草稿队列与 groom 状态都落在**主检出**的 inbox（worktree 里跑也一致）。"""
    path, _where, _rel = resolve_checkout_dir("inbox", root)
    return Path(path)


@dataclass
class Draft:
    key: str
    case_path: Path
    layout: str                  # flat | directory
    postmortem_path: Path = None
    sources_path: Path = None

    def relative_case(self, root: Path) -> str:
        try:
            return str(self.case_path.resolve().relative_to(root.resolve())).replace("\\", "/")
        except ValueError:
            return str(self.case_path)


def find_drafts(inbox: Path) -> list:
    """扫描 inbox，返回可消费草稿。

    两种形态：
      - flat：`<case-id>.case.yaml` + 可选同名 `.md` 和本地 `.sources.yaml`；
      - directory：`<uuid>/case.yaml`（V2 预留形态）+ 可选 `postmortem.md` / `sources.yaml`。
    刻意不读 `<uuid>/sources.yaml` 当作草稿：它是来源说明，不承载 case 内容。
    """
    drafts = []
    if not inbox.is_dir():
        return drafts
    for path in sorted(inbox.glob("*.case.yaml")):
        if path.name.startswith("_"):
            continue
        stem = path.name[: -len(".case.yaml")]
        md = inbox / f"{stem}.md"
        sources = inbox / f"{stem}.sources.yaml"
        drafts.append(Draft(key=stem, case_path=path, layout="flat",
                            postmortem_path=md if md.exists() else None,
                            sources_path=sources if sources.exists() else None))
    for child in sorted(inbox.iterdir()):
        if not child.is_dir() or child.name.startswith(".") or child.name.startswith("_"):
            continue
        case = child / "case.yaml"
        if not case.exists():
            continue
        pm = child / "postmortem.md"
        src = child / "sources.yaml"
        drafts.append(Draft(key=child.name, case_path=case, layout="directory",
                            postmortem_path=pm if pm.exists() else None,
                            sources_path=src if src.exists() else None))
    return drafts


def draft_source_sha(draft: Draft) -> str:
    """本地记录绑定案例原稿和可选的同名复盘，与登记时使用相同的换行处理。"""
    return stable_sha([p.read_text(encoding="utf-8") if p else None
                       for p in (draft.case_path, draft.postmortem_path)])


def draft_cases(draft: Draft) -> list:
    data = load_yaml(draft.case_path)
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise ValueError(f"{draft.case_path}: 顶层缺 `cases` 列表")
    if not all(isinstance(c, dict) for c in data["cases"]):
        raise ValueError(f"{draft.case_path}: cases 列表中含有非案例条目")
    return data["cases"]


def assessment_path(inbox: Path, key: str) -> Path:
    return inbox / ".groom" / "assessments" / f"{sanitize_key(key)}.yaml"


def aggregation_review_reason(assessment, *, reviewed=False):
    """用已有判重结果解释复核原因。旧评估也能展示，无需重新比较。"""
    if not assessment.get("review_required"):
        return ""
    kind = assessment.get("proposed_novelty")
    candidate = assessment.get("candidate_case")
    if candidate and kind == "covered":
        return f"需人工确认候选 {candidate} 是否已覆盖本稿"
    if candidate and kind == "duplicate":
        return f"需人工确认本稿是否与候选 {candidate} 重复"
    if candidate and kind == "variant":
        return f"需人工确认本稿是否为候选 {candidate} 的变体"
    if kind == "new_pattern" and assessment.get("confidence") == "medium":
        ids = [str(c["candidate_case"]) for c in assessment.get("alternatives") or []
               if isinstance(c, dict) and c.get("candidate_case")
               and c.get("classification") == "new_pattern" and c.get("confidence") == "medium"]
        subject = f"与候选 {'、'.join(ids)} 比较时的" if ids else ""
        return f"{subject}判重置信度为 medium，需人工确认是否独立成案"
    if reviewed and kind == "new_pattern" and assessment.get("confidence") == "high":
        return "已有独立复核记录，需人工确认最终结论"
    return ""


def assessment_guard(inbox: Path) -> Path:
    """清理与写入共用的目录级互斥锁路径。

    为什么需要它：`groom_cleanup` 删 sidecar、再按「还有没有人引用」删快照；如果这中间
    另一个进程写了新评估（引用同一个 commit），引用扫描会漏掉它。`write_assessment`
    与清理都先拿这把锁，就把「写评估」与「删评估+删快照」串起来；单文件锁管不了跨文件
    的引用判定。
    """
    return inbox / ".groom" / "assessments" / ".guard"


def load_assessment(inbox: Path, key: str) -> dict:
    path = assessment_path(inbox, key)
    if not path.exists():
        return {}
    data = load_yaml(path)
    return data if isinstance(data, dict) else {}


def write_assessment(inbox: Path, key: str, doc: dict) -> Path:
    """写评估状态：目录级清理锁 + 单文件写锁 + 原子替换。

    两把锁的返回值都要看：Windows 上 `log_lock` 争用 10 秒后会 yield False，照写就等于
    「无锁写入」，清理的引用扫描会漏掉这份新评估。拿不到锁就抛错，让调用方非 0 退出——
    宁可这次写失败，也不要写进去却没人知道。
    """
    path = assessment_path(inbox, key)
    with log_lock(assessment_guard(inbox)) as guarded:
        if not guarded:
            raise RuntimeError("assessment guard lock unavailable（清理进行中或平台无锁原语）")
        with log_lock(path) as locked:
            if not locked:
                raise RuntimeError(f"assessment write lock unavailable: {path}")
            atomic_write_text(path, dump_yaml(doc))
    return path


def case_id_of(case: dict) -> str:
    return str(case.get("id") or "").strip()


def draft_text_of(case: dict) -> str:
    """给候选检索用的草稿文本：症状与根因/修复都进，标签与标题进。

    为什么把 root_cause/fix 也放进检索：措辞完全不同的两条知识，症状可能只共享
    `HCCL` 一个词，但根因里的"collective timeout"与修复里的"重配 IP"是对得上的。
    检索只负责**把候选端到人/agent 面前**，不负责判重。
    """
    symptoms = case.get("symptoms") or []
    if isinstance(symptoms, str):
        symptoms = [symptoms]
    parts = [
        str(case.get("title") or ""),
        " ".join(str(s) for s in symptoms),
        str(case.get("root_cause") or ""),
        str(case.get("fix") or ""),
        " ".join(str(t) for t in (case.get("tags") or [])),
    ]
    # diagnosis 的命令与期望里常带错误码/环境变量，是强检索信号
    for step in case.get("diagnosis") or []:
        if isinstance(step, dict):
            parts.append(str(step.get("command_template") or ""))
            parts.append(str(step.get("expected") or ""))
    return "\n".join(p for p in parts if p)


def sha_of_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def case_fingerprint(case: dict) -> str:
    """草稿 case 的内容指纹（用于判断评估之后草稿是否被改过）。"""
    return sha_of_text(json.dumps(json_case(case), ensure_ascii=False, sort_keys=True))


# 评估授权绑定的是**安全相关的 Case 内容**，不是文件字节：升格时 id / 文件名 / title 可以变，
# 但根因、修复、适用条件、严重度、诊断/修复步骤（含顺序与 rollback）变了，旧评估就不再授权。
CANONICAL_CONTENT_FIELDS = (
    "category", "tags", "symptoms", "root_cause", "fix", "compat", "platforms",
    "severity", "fix_side_effects", "fix_type",
    "quickly_check", "diagnosis", "verification",
)
#: 这些列表的顺序没有语义（集合），可以排序；其余列表（尤其 diagnosis）必须保序。
SET_LIKE_FIELDS = {"tags", "platforms", "fix_side_effects"}


def _canon_value(value, id_token=None, sort_list=False):
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        text = value  # 命令、正则与修复中的空白可能有语义，必须逐字绑定。
        if id_token:
            # 升格时草稿建议 id → 最终 Case ID 是允许的变化；判据里的 id 只是占位符。
            text = re.sub(rf"(?<![A-Za-z0-9_-]){re.escape(str(id_token))}(?![A-Za-z0-9_-])",
                          "<CASE_ID>", text)
        return text
    if isinstance(value, list):
        items = [_canon_value(v, id_token, sort_list=False) for v in value]
        if sort_list:
            return sorted(items, key=lambda v: json.dumps(v, ensure_ascii=False, sort_keys=True))
        return items
    if isinstance(value, dict):
        return {str(k): _canon_value(v, id_token) for k, v in sorted(value.items())}
    return value


def canonical_case_content(case: dict) -> dict:
    """把 case 压成可比较的安全内容（不含 id / 文件名 / title / 观测字段）。

    `quickly_check` / `diagnosis` 里出现本 case 的 id 时，先换成 `<CASE_ID>`：
    升格允许改 id，同一条判据不应因为 id 改名而被判成"内容变了"。
    `diagnosis` 的步骤顺序、`fix_on_mismatch`、`rollback`、`severity`、`fix_side_effects`
    都进入绑定；只对 tags / platforms / fix_side_effects 这类集合列表排序。
    """
    id_token = case.get("id")
    out = {}
    for field in CANONICAL_CONTENT_FIELDS:
        if field in case:
            out[field] = _canon_value(case[field], id_token,
                                      sort_list=field in SET_LIKE_FIELDS)
    return out


def sha256_full(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_content_sha(case: dict) -> str:
    return sha256_full(json.dumps(canonical_case_content(case), ensure_ascii=False, sort_keys=True))


def stable_sha(obj) -> str:
    return sha256_full(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def work_order_id(order: dict) -> str:
    """工作单的身份：快照 commit + 草稿指纹 + 候选集。结果必须回显它。"""
    identity = {
        "schema": order.get("schema"),
        "snapshot_commit": (order.get("snapshot") or {}).get("commit"),
        "draft": order.get("draft"),
        "candidates": sorted(order.get("candidates") or [], key=lambda c: str(c.get("id"))),
    }
    if "agent_input" in order:
        # 单稿输入按序号补读，格式和候选顺序都要绑定。保留原工作单的指纹算法。
        identity["agent_input"] = order["agent_input"]
        identity["candidates"] = order.get("candidates")
        if "evidence_format" in order:
            identity["evidence_format"] = order["evidence_format"]
        if "detail_format" in order:
            identity["detail_format"] = order["detail_format"]
        if "inline_prompt_sha256" in order:
            identity["inline_prompt_sha256"] = order["inline_prompt_sha256"]
            if "evidence_questions" in order:
                identity["evidence_questions"] = order["evidence_questions"]
    return stable_sha(identity)


def compute_assessment_id(commit: str, draft_key: str, draft_sha: str, content_sha: str,
                          candidate_bindings: list, result_hashes: list, reviewer_hashes: list,
                          source_sha: str = "", evidence_questions=()) -> str:
    """一次评估的身份：同一 commit + 同一草稿内容 + 同一候选内容 + 同一结果字节。"""
    return stable_sha({
        "schema": "groom-assessment-id/v2",
        "commit": commit,
        "draft_key": draft_key,
        "draft_sha256": draft_sha,
        **({"source_sha256": source_sha} if source_sha else {}),
        **({"evidence_questions": evidence_questions} if evidence_questions else {}),
        "content_sha256": content_sha,
        "candidates": sorted(candidate_bindings, key=lambda c: str(c.get("id"))),
        "results": sorted(result_hashes),
        "reviewers": sorted(reviewer_hashes),
    })


def normalize_commit(repo: Path, ref: str):
    """ref → commit（失败返回 None）。"""
    proc = run_git(["rev-parse", "--verify", f"{ref}^{{commit}}"], cwd=repo, check=False)
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None


def is_ancestor(repo: Path, older: str, newer: str) -> bool:
    if not older or not newer:
        return False
    return run_git(["merge-base", "--is-ancestor", older, newer], cwd=repo, check=False).returncode == 0


def knowledge_changes(repo: Path, older: str, newer: str) -> list:
    proc = run_git(["diff", "--name-only", f"{older}..{newer}", "--", "knowledge"], cwd=repo, check=False)
    if proc.returncode != 0:
        return []
    # 生成物不是知识内容：索引重建不应把评估判成 stale。
    return [l for l in proc.stdout.splitlines()
            if l.strip() and "knowledge/_index" not in l.replace("\\", "/")]
