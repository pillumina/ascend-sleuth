#!/usr/bin/env python3
"""只在内存里演示一次 groom 问答，不读写工作区、队列或 Git。"""

import argparse

from _cli import main_entry
from groom_answer import apply_answer
from groom_decision import LABELS, decision_errors
from groom_record import build_assessment
from groom_status import print_decision_prompts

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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--reply", choices=REPLIES, help="模拟一种已知答复")
    mode.add_argument("--interactive", action="store_true", help="在终端选择模拟答复")
    args = parser.parse_args()
    doc = example()
    print("模拟整理 5 份草稿，不会改动知识库。")
    rows = [{"group": group} for group in ("ready", "ready", "skipped", "deferred")]
    rows.append({"draft": doc["draft"], "title": "两次连接超时能否合并",
                 "group": doc["assessment"]["disposition"], **doc["assessment"]})
    print_decision_prompts(rows)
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
        if result["disposition"] == "deferred":
            print("这份先留着，等有新的复测材料再看。其余草稿照常处理。")
        else:
            print(LABELS[result["proposed_novelty"]] + "。"
                  + "".join(result["basis"].values()) + "提交前仍要核对实际改动。")


if __name__ == "__main__":
    raise SystemExit(main_entry(main))
