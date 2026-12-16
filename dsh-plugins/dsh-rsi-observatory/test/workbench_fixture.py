"""为实验台冒烟准备一份自包含的临时检出。

只复制冒烟实际读取的配置、技能与评估样本，再通过准备桥生成一条探索执行包
和两版提案。所有写入都落在调用方给的临时目录，不能碰主检出。
"""

import json
import shutil
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import rsi_prep as prep  # noqa: E402
from evolve.candidate import git  # noqa: E402


SKILL = """\
---
name: diagnose
description: 诊断
---

# Diagnose

## 路由

路由提示与追问顺序。
"""

SAMPLE = """\
id: S-EVAL
status: active
object_type: diagnosis
origin: core
purpose: evaluation
source: github/example/repo#1
input:
  title: 冒烟评估样本
expected:
  resolution: 修复路由
"""

TRACE = """\
title: 冒烟诊断记录
kb_rev: smoke123
model: fixture
trace:
- action: triage
  output: 缺少任务类型
- action: attribution
  component: routing
  attribution_kind: execution
  evidence: 未追问负载类型
"""


def create_proposal(root, base, name, summary, parent=""):
    task = prep.action_proposal_task(root, base, {
        "name": name, "requirement": "把路由提示按现象分组",
        "proposalId": parent, "target": "skill",
        "component": "diagnose.routing_hints",
    })
    if not task.get("ok"):
        raise RuntimeError("生成提案任务失败：" + json.dumps(task, ensure_ascii=False))
    work = Path(task["task"]["workspace"])
    (work / "skills/diagnose/SKILL.md").write_text(
        SKILL + "\n路由：" + summary + "\n", encoding="utf-8")
    draft = {
        "target_kind": "skill",
        "target_component": "diagnose.routing_hints",
        "summary": summary,
        "change": {"files": ["skills/diagnose/SKILL.md"], "diff": "+路由提示\n"},
        "expected": "路由命中提升",
        "risk": "低",
        "rollback": "恢复原文件",
        "evidence": ["冒烟测试"],
    }
    Path(task["outputPath"]).write_text(
        json.dumps(draft, ensure_ascii=False), encoding="utf-8")
    imported = prep.action_proposal_import(root, base, {"taskId": task["taskId"]})
    if not imported.get("ok"):
        raise RuntimeError("导入提案失败：" + json.dumps(imported, ensure_ascii=False))
    return imported


def build(target):
    target = Path(target).resolve()
    target.mkdir(parents=True, exist_ok=True)
    (target / ".gitignore").write_text(".s2-replay/\n__pycache__/\n", encoding="utf-8")
    (target / "CLAUDE.md").write_text("# 冒烟测试检出\n", encoding="utf-8")
    shutil.copy2(ROOT / "sleuth.config.yaml", target / "sleuth.config.yaml")
    shutil.copytree(ROOT / "config" / "rsi", target / "config" / "rsi")
    # 开发宿主按检出定位数据桥；冒烟检出也要有同一份脚本，才能不指向主检出。
    shutil.copytree(ROOT / "scripts", target / "scripts",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    skill = target / "skills" / "diagnose" / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text(SKILL, encoding="utf-8")
    sample = target / "eval" / "samples" / "S-EVAL.yaml"
    sample.parent.mkdir(parents=True, exist_ok=True)
    sample.write_text(SAMPLE, encoding="utf-8")
    trace = target / "traces" / "smoke-trace.yaml"
    trace.parent.mkdir(parents=True, exist_ok=True)
    trace.write_text(TRACE, encoding="utf-8")
    git(target, "init", "-q")
    git(target, "config", "user.email", "smoke@example.com")
    git(target, "config", "user.name", "Smoke")
    git(target, "add", ".")
    git(target, "commit", "-qm", "smoke fixture")
    branch = git(target, "branch", "--show-current").decode().strip()
    git(target, "remote", "add", "origin", "https://git.example.com/team/project.git")
    git(target, "remote", "add", "company", "https://git.company.example/team/project.git")
    git(target, "update-ref", "refs/remotes/company/trunk", "HEAD")
    git(target, "symbolic-ref", "refs/remotes/company/HEAD", "refs/remotes/company/trunk")
    git(target, "config", "branch." + branch + ".remote", "origin")
    git(target, "config", "branch." + branch + ".merge", "refs/heads/release")

    base = target / ".s2-replay" / "evolve"
    generated = prep.action_generate(target, base, {"draft": {
        "experimentName": "smoke explore",
        "target": "skill",
        "component": "diagnose.routing_hints",
        "loop": "gepa",
        "recipe": "gepa-default",
        "control": False,
        "evalRole": "eval",
        "goal": "验证路由提示改写",
        "userRules": [],
        "seed": {"kind": "inline", "text": SKILL},
        "samples": {"eval": ["S-EVAL"]},
        "override": {"params": {}, "budget": {}, "seed": 0},
    }})
    if not generated.get("ok"):
        raise RuntimeError("生成探索执行包失败：" + json.dumps(generated, ensure_ascii=False))

    first = create_proposal(target, base, "冒烟路由提案", "路由提示按现象分组")
    create_proposal(target, base, "冒烟路由提案",
                    "路由提示按现象分组（第二版）", first["proposalId"])
    from evolve.trace_source import LocalTraceSource
    from evolve.workbench_attribution import analyze, catalog
    source = LocalTraceSource(target)
    traces = catalog(target, source)["traces"]
    if not traces:
        raise RuntimeError("冒烟 fixture 没有可读 Trace")
    analyze(target, base, traces, source)
    return target


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: workbench_fixture.py <target-dir>")
    print(build(sys.argv[1]))
