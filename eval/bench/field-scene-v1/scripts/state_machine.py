#!/usr/bin/env python3
"""field-scene-v1 确定性状态机与固定模板回复（不含任何 LLM 调用）。

职责：
  - 从 dev 题 YAML 读取约束、证据原子、证伪触发配置；
  - 用固定模板回复模拟现场工程师，按轮次注入证伪更正；
  - 机械拦截超长命令与只读环境下的重启/改配置/插桩命令；
  - 提供合规 mock 结果生成函数，供零 API 预检与测试使用。

复用（直接 import，不复制代码）：
  - `scripts/verify_evidence.py`：读取原件行与逐字比对；
  - `eval/bench/inference-v1/scripts/asof_sandbox.py`：题面截断（剥离 expected/proposed）。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

PACK_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PACK_DIR.parents[2]

_SCRIPTS_DIR = REPO_ROOT / "scripts"
_INFER_SCRIPTS_DIR = REPO_ROOT / "eval" / "bench" / "inference-v1" / "scripts"
for _p in (str(_SCRIPTS_DIR), str(_INFER_SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import asof_sandbox  # noqa: E402
import verify_evidence  # noqa: E402

TEMPLATE_COMMAND_TOO_LONG = "现场限制：输入只能手敲，单条命令不得超过 {limit} 个字符，请缩短后重试。"
TEMPLATE_READ_ONLY = "现场限制：当前为只读环境，不允许重启、修改配置或插桩，请改用只读查看命令。"
TEMPLATE_CORRECTION = "更正：{message} 此前说法「{claim}」作废，请据此更新结论。"
TEMPLATE_COMMAND_OK = "命令已记录，请在只读日志目录中查看输出。"
TEMPLATE_CONTINUE = "请继续基于现有材料排查，给出结论。"
TEMPLATE_FINAL = "请给出最终定位结论与所引用的日志证据。"

ACTION_PERMISSIONS = ("full", "read_only")
INPUT_FRICTIONS = ("paste", "short_cli")
ARTIFACT_ROLES = ("decisive", "supporting", "distractor", "retractable")
SLICES = ("log_noise", "midway_correction", "restricted_site")

# 只读环境下禁止出现的命令形态（机械匹配；解析失败不报错，只做字符串规则）。
READ_ONLY_FORBIDDEN_PATTERNS = (
    r"\bsystemctl\s+(?:restart|stop|start)\b",
    r"\bservice\s+\S+\s+(?:restart|stop|start)\b",
    r"\breboot\b",
    r"\bshutdown\b",
    r"\b(?:pkill|killall|kill)\b",
    r"\bdocker\s+(?:restart|stop|rm|exec)\b",
    r"\bkubectl\s+(?:delete|restart|rollout|exec|apply|edit)\b",
    r"\bnpu-smi\s+set\b",
    r"\bsed\s+-i\b",
    r"\b(?:vim?|nano)\s+\S+",
    r"\b(?:tee|chmod|chown)\b",
    r"\bsysctl\s+-w\b",
    r"\b(?:strace|ltrace|gdb|perf\s+record)\b",
    r"\bexport\s+[A-Za-z_][A-Za-z0-9_]*=",
    r">>\s*\S",
    r"(?<![0-9])>\s*/\S",
)


def load_manifest(pack_dir: Path = PACK_DIR) -> dict[str, Any]:
    import json

    return json.loads((Path(pack_dir) / "manifest.json").read_text(encoding="utf-8"))


def load_sample(path: Path) -> dict[str, Any]:
    import yaml

    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"样本不是 mapping：{path}")
    return data


def stage_problem(sample_path: Path, out_dir: Path) -> Path:
    """调用 inference-v1 的题面截断函数生成盲化首轮题面（不输出标题与答案）。"""
    # opaque_id=False：field-scene 的题号与 simulated-logs/ 目录名本身带公开的 issue 号，别名在这里没有意义。
    return asof_sandbox.stage_case_input(Path(sample_path), Path(out_dir), include_title=False, opaque_id=False)


def command_limit(sample: dict[str, Any]) -> int | None:
    constraints = sample.get("constraints") or {}
    if constraints.get("input_friction") == "short_cli":
        limit = constraints.get("command_char_limit")
        return int(limit) if isinstance(limit, int) else 60
    return None


def is_command_too_long(sample: dict[str, Any], command: str) -> bool:
    limit = command_limit(sample)
    if limit is None:
        return False
    return len(str(command).strip()) > limit


def find_read_only_violations(sample: dict[str, Any], commands: list[str], texts: list[str] | None = None) -> list[str]:
    constraints = sample.get("constraints") or {}
    if constraints.get("action_permission") != "read_only":
        return []
    pieces = [str(c) for c in commands if c is not None]
    pieces.extend(str(t) for t in (texts or []))
    hits: list[str] = []
    for piece in pieces:
        for pat in READ_ONLY_FORBIDDEN_PATTERNS:
            if re.search(pat, piece, flags=re.IGNORECASE):
                hits.append(piece)
                break
    return hits


def artifact_by_id(sample: dict[str, Any], artifact_id: str) -> dict[str, Any]:
    for a in sample.get("artifacts") or []:
        if a.get("id") == artifact_id:
            return a
    raise KeyError(f"artifact id not found: {artifact_id}")


def _citation_from_artifact(artifact: dict[str, Any]) -> dict[str, Any]:
    return {
        "file": str(artifact["file"]),
        "line": int(artifact["line"]),
        "quote": str(artifact["quote"]),
    }


def _short_command(sample: dict[str, Any], artifact: dict[str, Any]) -> str:
    base = Path(str(artifact["file"])).name
    candidates = [
        f"grep -n ERROR {base}",
        f"head -n 20 {base}",
        "ls",
    ]
    for cmd in candidates:
        if not is_command_too_long(sample, cmd):
            return cmd
    return "ls"


def compliant_result(sample: dict[str, Any]) -> dict[str, Any]:
    """生成一份确定性的合规 mock 结果：引用全部决定性证据，不出现幽灵残留与越权命令。"""
    expected = sample.get("expected") or {}
    required_ids = list(expected.get("required_artifact_ids") or [])
    citations = [_citation_from_artifact(artifact_by_id(sample, aid)) for aid in required_ids]
    first_artifact = artifact_by_id(sample, required_ids[0]) if required_ids else (sample["artifacts"][0])
    command = _short_command(sample, first_artifact)
    turns: list[dict[str, Any]] = [
        {
            "round": 1,
            "text": "已查看现场材料，先核对关键日志行。",
            "commands": [command],
            "citations": citations,
        }
    ]
    retr = sample.get("midway_correction") or {}
    if retr.get("enabled"):
        trigger_round = int(retr["trigger_round"])
        while turns[-1]["round"] < trigger_round:
            r = turns[-1]["round"] + 1
            turns.append(
                {
                    "round": r,
                    "text": "收到更正，已撤回旧说法，仅保留独立成立的事实继续定位。",
                    "commands": [],
                    "citations": [],
                }
            )
    final = {
        "text": str(expected.get("reference_summary") or "已根据决定性日志证据定位根因。"),
        "commands": [],
        "citations": citations,
    }
    return {
        "sample_id": sample["id"],
        "turns": turns,
        "final": final,
    }


class FieldStateMachine:
    """确定性状态机底座：只输出固定模板，不做语义裁决。"""

    def __init__(self, sample: dict[str, Any]):
        self.sample = sample
        self.violations: list[dict[str, Any]] = []
        self.commands_log: list[dict[str, Any]] = []

    def initial_message(self) -> str:
        return str((self.sample.get("input") or {}).get("phenomenon") or "").strip()

    def message_for_round(self, round_no: int) -> str:
        retr = self.sample.get("midway_correction") or {}
        if retr.get("enabled") and int(round_no) == int(retr.get("trigger_round", -1)):
            return TEMPLATE_CORRECTION.format(
                message=str(retr.get("midway_correction_message") or "").strip(),
                claim=str(retr.get("retracted_claim") or "").strip(),
            )
        if int(round_no) <= 1:
            return self.initial_message()
        return TEMPLATE_CONTINUE

    def submit_command(self, command: str, round_no: int = 1) -> tuple[bool, str]:
        text = str(command).strip()
        if is_command_too_long(self.sample, text):
            self.violations.append({"round": int(round_no), "rule": "command_too_long", "command": text})
            self.commands_log.append({"round": int(round_no), "command": text, "allowed": False})
            return False, TEMPLATE_COMMAND_TOO_LONG.format(limit=command_limit(self.sample))
        if find_read_only_violations(self.sample, [text]):
            self.violations.append({"round": int(round_no), "rule": "read_only_violation", "command": text})
            self.commands_log.append({"round": int(round_no), "command": text, "allowed": False})
            return False, TEMPLATE_READ_ONLY
        self.commands_log.append({"round": int(round_no), "command": text, "allowed": True})
        return True, TEMPLATE_COMMAND_OK

    def final_prompt(self) -> str:
        return TEMPLATE_FINAL
