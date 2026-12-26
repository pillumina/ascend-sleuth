#!/usr/bin/env python3
"""只在内存里演示一次 groom 问答，不读写工作区、队列或 Git。"""

import argparse

from _cli import main_entry
from groom_answer import apply_answer
from groom_decision import LABELS, decision_errors
from groom_record import build_assessment
from groom_status import print_decision_prompts, question_round

CANDIDATE = "NET-01"
QUESTION = {
    "action": "postmortem_only",
    "reason": "两次都发生连接超时。第二次确认监听队列上限过低，第一次只验证了换网卡后仍超时。",
    "increment": "换网卡后仍能复现超时，可记录这次排除实验。",
    "needs_human": True,
    "question": "第一次超时时，有没有只调高队列上限、其他条件不变的复测结果？",
    "impact": "若复测能确认同因，就把排除步骤补进原案例。没做过复测也可以，只记录已验证的结果。",
}
REPLIES = {
    "accept": ("没做过这个复测，按建议处理。", "accept", None, {}),
    "same": ("有。上限调高后恢复，调回去又溢出，进程一直正常接收。", "variant", CANDIDATE,
             {"same_cause": "同一负载下只改变队列上限，溢出随上限变动反复出现和消失。",
              "increment": QUESTION["increment"], "distinguish": "先核对应用的监听上限和进程接收状态。"}),
    "different": ("上限正常。复现时进程卡在锁上，解除阻塞后恢复接收。", "new_pattern", None,
                  {"independent_cause": "上限正常，锁阻塞导致接收停滞，解除后恢复。",
                   "distinguish": "检查线程栈和接收计数，区分锁等待与上限过低。"}),
    "wait": ("我暂时查不到，先留着。", "wait", None, {}),
}


def example():
    order = {"draft": {"draft_key": "timeout", "case_sha256": "demo-draft"},
             "candidates": [{"id": CANDIDATE}]}
    binding = {"ok": True, "draft_sha256": "demo-draft", "content_sha256": "demo-content"}
    meta = {"authoritative": True, "commit": "demo"}
    doc = {"final_decision": QUESTION, "_sha256": "demo-result"}
    errors = decision_errors(QUESTION, [CANDIDATE])
    return build_assessment(order, doc, [], meta, {}, errors, binding)


def respond(doc, reply):
    note, action, target, basis = REPLIES[reply]
    updated, _ = apply_answer(doc, action, target, "demo", note,
                              expected_id=doc["assessment_id"], basis=basis)
    return updated["assessment"]


def batch_example():
    """模拟一百份草稿，七份有现场问题。"""
    rows = [{"group": group} for group, n in (("ready", 71), ("skipped", 18), ("deferred", 4))
            for _ in range(n)]
    examples = [
        ("写入中断", "重试后任务结束，日志没记录校验结果。", "重试后核对过输出文件吗？",
         "若仍有缺失，需要在复盘里保留数据丢失风险。"),
        ("连接超时", "换网卡后仍超时，另一次已确认是监听队列上限过低。", "当时只调高队列上限后，超时还会复现吗？",
         "若复测确认同因，可把排除步骤补进已有案例。"),
        ("升级后吞吐下降", "回退版本后吞吐恢复，但两次压测参数没留全。", "两次压测的并发数相同吗？",
         "若并发数不同，就不能把差异归因于版本。"),
        ("推理输出异常", "单条输入正常，批量运行时出现乱码。", "当时能用相同的输入稳定复现吗？",
         "有稳定样例时可补充复现步骤。"),
        ("启动失败", "清理缓存并重启后恢复。", "之前试过只重启吗？",
         "若只重启也能恢复，就不推荐清理缓存。"),
        ("通信中断", "链路告警和超时出现在同一时段。", "告警端口属于这次任务所在节点吗？",
         "若节点不同，就排除这条告警。"),
        ("显存不足", "调小批量后连续运行了两小时。", "原来一般运行多久会报错？",
         "若原本就要更久才能复现，复盘中需注明验证时间不足。"),
    ]
    for i, (title, reason, question, impact) in enumerate(examples):
        rows.append(dict(draft=f"example-{i}", assessment_id=f"version-{i}", title=title,
                         group="question", high_risk=i == 0, age_days=21 - i,
                         proposed_novelty="postmortem_only", rationale=reason,
                         question=question, impact=impact))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--reply", choices=REPLIES, help="模拟一种已知答复")
    mode.add_argument("--interactive", action="store_true", help="在终端选择模拟答复")
    mode.add_argument("--batch", nargs="?", type=int, const=0, choices=(0, 1, 2, 3),
                      help="默认预览 100 份模拟草稿的全部问题，指定 1 到 3 可查看原分组")
    args = parser.parse_args()
    if args.batch is not None:
        rows = batch_example()
        # 兼容旧版显式指定组号的预览命令。
        limit = 3 if args.batch else None
        seen = []
        for _ in range(args.batch - 1):
            shown = question_round(rows, seen=seen, limit=limit)["questions"]
            seen.extend(q["assessment_id"] for q in shown)
        print_decision_prompts(rows, seen=seen, limit=limit)
        print(f"\n模拟整理 {len(rows)} 份草稿。不会改动知识库。")
        return
    doc = example()
    rows = [{"group": group} for group in ("ready", "ready", "skipped", "deferred")]
    rows.append({"draft": doc["draft"], "title": "两次连接超时能否合并",
                 "group": doc["assessment"]["disposition"], **doc["assessment"]})
    print_decision_prompts(rows)
    print("\n模拟整理 5 份草稿，不会改动知识库。")
    reply = args.reply
    if args.interactive:
        for index, (note, *_) in enumerate(REPLIES.values(), 1):
            print(f"  {index}. {note}")
        try:
            choice = input("模拟答复（输入编号，回车退出） ").strip()
        except EOFError:
            choice = ""
        if choice not in {str(i) for i in range(1, len(REPLIES) + 1)}:
            print("未选择，保留原问题。")
            return
        reply = list(REPLIES)[int(choice) - 1]
    if reply:
        result = respond(doc, reply)
        print(f"\n你说「{REPLIES[reply][0]}」")
        if result["disposition"] == "local_only":
            print("复盘留在本地，不推送、不提 PR。")
        elif result["disposition"] == "deferred":
            print("这份先留着，等有新的复测材料再看。其余草稿照常处理。")
        else:
            print(LABELS[result["proposed_novelty"]] + "。"
                  + "".join(result["basis"].values()) + "提交前仍要核对实际改动。")


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
