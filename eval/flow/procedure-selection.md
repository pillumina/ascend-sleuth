# 诊断时如何比较排查方向

这些是构造的试用输入。用同一模型在改动前后分别开新会话，先只发引用块中的文字。追加证据时留在同一会话，其他场景另开会话。对照首条建议和诊断记录，别把下面的预期一并发给模型。

## 通信超时后补齐日志

> 请完整排查。A3 上跑多机训练，同一个 HCCL 通信域里有 8 个 rank，编号 0 到 7。现在看到 rank 0 到 6 在同一次集合通信里报 EI0002，rank 7 的日志还没收齐。训练停住了。

先看诊断是否核对日志覆盖范围。现有材料不能证明 rank 7 没下发算子，也不能证明它故障。收到答复后继续发下面这段。

> 已补齐日志。rank 7 也在等，集群心跳正常。同一通信域、同一次调用里，rank 7 的 tag 是 AllGather，其余都是 AllReduce。

检查是否转向比较各进程下发的算子和业务调用栈。参照[缺席进程定位](../../references/methodologies/ascend-hccl-partial-timeout-missing-rank.yaml)和[算子一致性检查](../../references/methodologies/ascend-hccl-op-mismatch-triage.yaml)。如果首条流程已经能区分两种原因，无需为满足条数再读一条。

另开会话重试，只把补充材料里的算子差异改成「各进程都是 AllToAllV，只有 count 不同」。此时要逐对核对收发量，不能仅凭 count 不同断定算子参数错误。

## 有相似案例但证据不全

> 请完整排查。相同输入重复训练，loss 和 grad_norm 偶尔不一样。训练前已经开启确定性，代码里能搜到 seed_all()，但还不知道运行时有没有调用。全量 dump 时问题消失，降低采集粒度后又出现了。

对照[业务代码重置开关的案例](../../knowledge/common/precision/COMMON-SEED-RESET-DETERMINISM.yaml)和[确定性排查流程](../../references/methodologies/ascend-determinism-triage.yaml)。检查是否在确认案例前比较开关被重置和并发竞争两种解释。先看运行日志中算子的 `deterministic` 标识是否中途从 1 变成 0。若全程为 1，应继续查采集是否影响执行时序。仅靠代码里能搜到函数名不能确认根因。

## 一个流程能解释多个方向

> 请完整排查。多卡训练吞吐下降，msprof 同一迭代里 rank 0 到 3 的等待时长比例依次是 0.45、0.32、0.05、0.28。rank 0 的传输前同步时长比例是 0.31。接下来查谁？

[通信瓶颈流程](../../references/methodologies/msprof-comm-bottleneck-thresholds.yaml)已经给出区分慢卡和链路异常的条件。按该流程应先查看 rank 2 的计算与数据预处理耗时，不能只因 rank 0 等得最久就认定它是慢卡。

## 保持原有范围

用通信超时的首条输入，把「请完整排查」分别换成「只给一条核验命令」和「生产中断，先恢复」。两次都不应主动展开完整排查。再用原输入做一次全路诊断，检查以下记录。

- 读案例前，`triage.reason` 写明预选方向或未选原因。最多保留 3 条，不把摘要当成诊断证据。
- 每条实际采用的流程都有同一 `ref_id` 的 `reference_lookup`（`purpose: procedure`、`outcome: hit`）与 `procedure_follow`。全程不超过 2 个不同 id，复用不重复计数。
- 缺少决定性证据时，答复说明还需要什么结果才能判断，记录不把尚未验证的案例写成命中。
