# 新人前 10 分钟会碰到的词（术语 | 一句话解释 | 相关 ref-id）
plog | 主机（Host）上的应用进程写的日志。按进程号和时间找报错 | ascend-log-classification
首报错 | 相关日志中最早的 ERROR。后面的错误可能是它引起的 | ascend-process-interrupt-triage
系统类日志 | 设备（Device）上的系统进程和内核写的日志。标准部署（EP）可用 msnpureport 导出 | ascend-log-locations
trace 日志 | 程序先把运行记录留在内存中，出错或进程结束时才写入文件 | ascend-trace-logs
npu-smi | 查卡状态、显存占用与健康状态的命令 | npu-smi-950-device-ops
OOM（207001） | 内存申请失败。先区分是设备显存还是主机内存 | ascend-oom-triage
集合通信 | 多卡之间交换数据的操作（all_reduce 一类） | ascend-hccl-comm-fault-triage
EI 码 | 以 EI 开头的通信错误码。先看是建立连接时出错，还是执行通信任务时出错 | hccl-error-codes
msprof | 采集性能数据的工具，结果写入 PROF_* 目录 | msprof-collect-parse
msprobe | 记录各算子的输入和输出，用来查计算结果从哪一步开始不同 | msprobe-data-dump
标杆 | 用来比较的正常结果，如同一输入在 GPU 或旧版本上的输出 | vllm-infer-precision-triage
溢出（NaN/Inf） | 遇到 NaN（非数值）或 Inf（无穷大）时，先查它在哪一步首次出现，再判断原因 | msprobe-overflow-check
确定性 | 同一输入重复运行，结果的每一位是否都相同 | batch-consistency-and-determinism-switches
batch 一致性 | 同一 token 在一批输入中换个位置，或改变批量大小，输出是否仍然相同 | batch-consistency-and-determinism-switches
慢卡 | 让其他卡等它的那张卡。等待时间占比最大的卡可能是在等别人 | msprof-comm-bottleneck-thresholds
Host Bound | 主机提交任务跟不上设备执行的速度，设备会空等 | profiler-host-bound-triage
绑核 | 把进程或线程固定到指定 CPU 核，减少迁移 | cpu-binding-inspection-procedure
asys | 收集故障现场（日志、调用栈）的工具 | ascend-asys
mssanitizer | 查算子越界、踩踏、竞争、未初始化 | mssanitizer
EP / RC 形态 | 部署形态：EP 是标准形态，RC 是开放形态 | ascend-log-locations
精度模式 | 离线模型转换时决定算子用 fp16 还是 fp32 | atc-precision-mode-and-switches
实验基线 | 在相同条件下测得的改动前的结果，如每次迭代的耗时 | operator-tuning-experiment-method
