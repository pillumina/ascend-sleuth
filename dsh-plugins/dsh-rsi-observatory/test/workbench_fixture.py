"""为实验台冒烟准备一份自包含的临时检出。

只复制冒烟实际读取的配置、技能与评估样本，再通过准备桥生成一条探索执行包
和两版提案。所有写入都落在调用方给的临时目录，不能碰主检出。
"""

import json
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import rsi_prep as prep  # noqa: E402
from evolve.candidate import git  # noqa: E402
from evolve.samples import SampleStore, sample_digest  # noqa: E402
from evolve.store import open_store  # noqa: E402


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


def add_validation_record(root, base, name, *, score, tokens, exploratory=False,
                          scoring=None, digests=None, model="fixture-model"):
    store = open_store(base)
    proposal = {
        "id": "P-smoke-" + name,
        "target": "skill",
        "target_component": "diagnose.routing_hints",
        "summary": "冒烟验证 " + name,
        "expected": "路由命中提升",
        "risk": "低",
        "rollback": "恢复原文件",
        "artifact": {"files": ["skills/diagnose/SKILL.md"], "diff": "+smoke\n",
                     "base_rev": "smoke-base"},
        "candidate": {"candidate_id": "seed"},
        "source": {"kind": "algorithm", "experiment_id": "smoke-search",
                   "run_id": "smoke-search/gepa", "candidate_id": "seed",
                   "text_digest": "seed"},
    }
    judge = base / "workspace" / "smoke-judge.json"
    judge.parent.mkdir(parents=True, exist_ok=True)
    judge.write_text(json.dumps({"meta": {"agent": "smoke-judge",
                                          "calibration": {"passed": True}},
                                 "baseline": {"S-EVAL": 0},
                                 "candidate": {"S-EVAL": 1}}, ensure_ascii=False),
                     encoding="utf-8")
    judge_sha = hashlib.sha256(judge.read_bytes()).hexdigest()
    sample_value = sample_digest(SampleStore(base=base).require("S-EVAL"))
    experiment = {
        "target_kind": "skill",
        "target_component": "diagnose.routing_hints",
        "algorithm": "agent_draft",
        "execution": "subagent",
        "decision": "accept",
        "samples": ["S-EVAL"],
        "sample_context": [{"id": "S-EVAL", "title": "冒烟评估样本"}],
        "baseline": {"score": 0.2, "samples": ["S-EVAL"],
                     "per_sample": {"S-EVAL": 0}},
        "candidate": {"score": score, "samples": ["S-EVAL"],
                      "per_sample": {"S-EVAL": score}},
        "paired": {"b": 1, "c": 0, "n": 1},
        "summary": "冒烟验证 " + name,
        "proposal": "P-smoke-" + name,
        "eval_profile_id": "subagent_judge",
        "eval_ready": False,
        "scoring": scoring or {"id": "subagent_judge", "version": "v1",
                               "scale": "binary_0_1",
                               "direction": "higher_is_better"},
        "judge_sha256": judge_sha,
        "model": model,
        "exploratory": exploratory,
        "validation": {
            "input": {"policy_sha256": "smoke-policy",
                      "metrics": ["per_sample_success", "paired_b_c_n"],
                      "sample_purposes": {"S-EVAL": "evaluation"},
                      "judge": str(judge)},
            "sample_digests": {"S-EVAL": digests or sample_value},
        },
        "proposal_ref": {"id": "P-smoke-" + name, "base_rev": "smoke-base",
                         "patch_sha256": "p" * 64},
        "stage_reports": [
            {"id": "attribute", "label": "问题归因", "state": "recorded",
             "summary": "使用 1 个真实样本", "fields": ["S-EVAL"]},
            {"id": "judge", "label": "评分", "state": "recorded",
             "summary": "逐样本评分如下", "fields": ["S-EVAL：0 / 1"]},
            {"id": "gate", "label": "结论", "state": "recorded",
             "summary": "accept", "fields": ["accept"]},
        ],
    }
    conclusion = {
        "decision": "accept",
        "reason": "冒烟比较",
        "metrics": {"constraints": {"knowledge": {"decision": "accept",
                                                  "paired": 1}}},
        "alpha_eff": 0.1,
        "b": 1, "c": 0, "n": 1,
    }
    if tokens is not None:
        conclusion["cost"] = {"tokens": {"baseline": 0, "candidate": tokens},
                              "paired": 1, "missing": 0}
    store.record_experiment(
        proposal, experiment, conclusion,
        {"samples": [{"short_id": "S-EVAL"}],
         "arms": {"baseline": {"trace_dir": ""}, "candidate": {"trace_dir": ""}},
         "workspace": ""},
        {"arms": {"baseline": [{}], "candidate": [{}]}},
        "accept", experiment_id="EX-" + name)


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
    for index in range(2, 12):
        text = TRACE.replace("title: 冒烟诊断记录", "title: 冒烟诊断记录 " + str(index))
        if index == 11:
            text += "\n- action: attribution\n  component: quickly_check\n  attribution_kind: execution\n  evidence: 未核对候选证据\n"
        (trace.parent / ("smoke-trace-" + str(index).zfill(2) + ".yaml")).write_text(
            text, encoding="utf-8")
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
    bundle = target / generated["dir"]
    state_path = bundle / "state.json"

    def run_evolve(*args):
        completed = subprocess.run(
            [sys.executable, str(target / "scripts" / "evolve.py"), *args],
            cwd=str(target), capture_output=True, text=True, encoding="utf-8")
        if completed.returncode:
            raise RuntimeError("冒烟运行命令失败：" + completed.stderr)
        return completed

    run_evolve("experiment", "arms", "init",
               "--spec", str(bundle / "experiment.yaml"),
               "--state", str(state_path), "--root", str(target),
               "--policy", str(bundle / "policy.yaml"))
    run_evolve("experiment", "arms", "next", "--state", str(state_path))
    run_evolve("experiment", "arms", "apply", "--state", str(state_path),
               "--kind", "evaluate", "--score", "0.2", "--feedback", "路由未命中",
               "--tokens", "50")
    run_evolve("experiment", "arms", "next", "--state", str(state_path))
    reflect = target / "smoke-reflect.txt"
    reflect.write_text(SKILL + "\n## 补充\n\n路由提示改进。\n", encoding="utf-8")
    run_evolve("experiment", "arms", "apply", "--state", str(state_path),
               "--kind", "reflect", "--text-file", str(reflect))
    run_evolve("experiment", "arms", "next", "--state", str(state_path))
    prep.action_run_session_bind(target, base, {
        "prepId": generated["id"], "agentSessionId": "smoke-session"})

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
    digest = sample_digest(SampleStore(base=base).require("S-EVAL"))
    open_store(base).record_search({
        "trace_name": "冒烟搜索", "purpose": "边界验收",
        "component": "diagnose.routing_hints", "stop_reason": "population",
        "dataset": {"roles": {"eval": ["S-EVAL"]},
                    "sample_digests": {"S-EVAL": digest}, "missing": []},
        "usage": {"values": {"target_runs": 2}, "missing": []},
        "rounds": [{"arm": "gepa", "stop_reason": "population",
                    "best_score": 0.5, "eval_score": 0.4}],
        "candidates": [{"arm": "gepa", "run_id": "smoke-search/gepa",
                        "candidate_id": "seed", "mean_score": 0.5,
                        "text_digest": "seed"}],
    }, experiment_id="smoke-search", run_id="smoke-search/search")
    add_validation_record(target, base, "A", score=0.8, tokens=100)
    add_validation_record(target, base, "B", score=0.7, tokens=50)
    add_validation_record(target, base, "C", score=0.6, tokens=120)
    add_validation_record(target, base, "EXPLORE", score=0.9, tokens=10,
                          exploratory=True)
    add_validation_record(target, base, "MISSING", score=0.9, tokens=None)
    add_validation_record(target, base, "DIGEST", score=0.9, tokens=10,
                          digests="changed")
    add_validation_record(target, base, "DIFF", score=0.95, tokens=20,
                          scoring={"id": "subagent_judge", "version": "v2",
                                   "scale": "binary_0_1",
                                   "direction": "higher_is_better"})
    return target


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: workbench_fixture.py <target-dir>")
    print(build(sys.argv[1]))
