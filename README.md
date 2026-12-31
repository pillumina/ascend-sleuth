<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <img alt="ascend-sleuth" src="docs/assets/logo.svg" width="460">
  </picture>
</p>

<h1 align="center">昇腾 NPU 训练与推理故障诊断知识库</h1>

<p align="center"><strong>Ascend Sleuth</strong> · Diagnostic knowledge base for Huawei Ascend NPU</p>

<p align="center">
  <a href="https://www.hiascend.com/"><img alt="platform: Ascend NPU" src="https://img.shields.io/badge/platform-Ascend%20NPU-CC0000?logo=huawei&logoColor=white"></a>
  <a href="https://agentskills.io/"><img alt="Agent Skills compliant" src="https://img.shields.io/badge/Agent%20Skills-compliant-8B5CF6.svg"></a>
  <a href="https://opensource.org/licenses/MIT"><img alt="License: MIT" src="https://img.shields.io/badge/License-MIT-yellow.svg"></a>
  <a href="https://pillumina.github.io/ascend-sleuth/"><img alt="Landing page" src="https://img.shields.io/badge/landing%20page-online-FF6B5B"></a>
</p>

训练卡在某一步，最后一条日志显示通信超时。是通信本身出了问题，还是有一个进程先退出，其他进程一直在等？单看最后一条报错很难判断。

ascend-sleuth 帮你排查昇腾 NPU 上的训练和推理问题，包括中断（卡住、崩溃、内存不足）、精度异常（loss 发散、FP8 精度下降）和性能退化（吞吐下降、通信耗时占比过高）。它把散落在笔记、聊天记录和 wiki 里的经验整理成案例，并保留 A2-910B、A3-910C、A5-950 等平台的适用条件。

遇到问题时，agent 先查官方资料和已有结论，再用现场证据逐条核对相似案例。找不到符合条件的案例，就继续查日志，必要时对照部署版本读源码。新案例经过审核、去重后才能入库。多个案例共有的排查方法可以单独整理成词条。

skill 按 [Agent Skills](https://agentskills.io/) 标准打包，可在 pi、Claude Code、Codex、MiniMax Code、DeepSeek Harness（DSH）等支持该标准的 agent 中运行；推荐 DSH，面板加载见下文。

![ascend-sleuth 架构](docs/diagrams/ascend-sleuth-architecture.svg)

架构总览：诊断、沉淀、演进三条闭环与三层知识；细节见[工作原理](#工作原理)。

## 快速开始

### 安装

一条命令装完：把仓 clone 到 `~/ascend-sleuth`，为已安装的 agent 建 skills 链接，再跑一次本机体检。

```sh
curl -fsSL https://raw.githubusercontent.com/pillumina/ascend-sleuth/main/install.sh | sh -s -- --dir ~/ascend-sleuth
```

Windows PowerShell（脚本带 UTF-8 BOM，`irm` 取回的字符串要先去掉 BOM 才能当脚本解析）：

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/pillumina/ascend-sleuth/main/install.ps1).TrimStart([char]0xFEFF))) -Dir "$HOME\ascend-sleuth"
```

想装到别处：POSIX 把 `--dir` 换成你要的目录，PowerShell 换 `-Dir`，或设环境变量 `SLEUTH_INSTALL_DIR`。不写就是 `~/ascend-sleuth`。

不想用 `curl | sh`、或想自己看每一步时，用等价的三行：

```bash
git clone https://github.com/pillumina/ascend-sleuth.git
cd ascend-sleuth
python3 scripts/install.py
```

`scripts/install.py` 做五件事：有需要时先 `git pull --ff-only`（工作区有改动就只提示、不拉），跑 `scripts/enable_agent_skills.py` 建链接并复核，检测到 DSH Desktop 时自动装好七个默认插件（按现状快检补缺、换装落后快照；`--no-plugins` 跳过，检测不到或装不了时只提示），跑 `scripts/doctor.py` 体检，最后打印下一步。它不装任何 Python 包：缺依赖时把体检给出的修复命令打出来，装不装由你决定。重跑同一条命令就是更新，也会顺带更新已装的 DSH 插件。

skills 是项目级的，不是全局安装：安装器只在检出目录里建链接，agent 只有在这个目录里开的会话才看得到它们。装完要把 agent 切到这个目录：命令行型先 `cd` 进去再启动，编辑器型与 DSH Desktop 把这个文件夹作为工程打开。在会话里调用 `/<name>`。安装器收尾会打印这个目录的绝对路径，以及每家已接好的 agent 怎么打开它。

知识库同步的默认行为与配置见 [部署与协作](docs/guide/git-workflow.md) 的「诊断读侧的同步」一节。

不同 agent 与系统要做的事不一样：

| 情况 | 要做什么 |
|---|---|
| Linux / macOS 上的 DSH | clone 完即可用：`.dsh/skills` 是仓库跟踪的 symlink |
| 其他 agent（Claude Code、Cursor、Trae、CodeBuddy、Codex、MiniMax Code） | 项目级 skills 目录不进版本库，由 `enable_agent_skills.py` 在本机建。幂等，可重复执行 |
| Windows | Git 默认不还原 symlink，`.dsh/skills` 会落成文本文件，agent 发现不了 skills；安装器会把它建好，细节见 [windows-setup.md](docs/guide/windows-setup.md) |

`git pull` 更新 SKILL.md 后：DSH 热刷新即时生效，其余 agent 重新加载会话即可。

### 使用示例

查一个设置、学一项技能和排查一次故障，可以分别这样问。

```text
/ask 我把 ASCEND_PROCESS_LOG_PATH 改了，为什么当前服务的日志还在原目录？
/learn 我想学会从不同进程的日志里找出最早出错的那个进程。
```

排查现场问题时，把症状、框架版本和相关日志放在一起。

```
/diagnose

客户 A5-950 训练在 step ~3000 hang，all_to_all timeout，world_size=128。
框架 mindspeed-llm 2.5.0。报错栈尾：
[粘贴相关 rank 的日志片段]
```

在这个例子里，agent 先查 `training/mindspeed-llm/` 下的案例。即使超时报错相同，也要核对版本和各个进程出错的先后顺序。缺少关键日志时，它会说明还要采集哪些内容，以及这些内容能区分哪几种原因。

确认命中后，答复会解释判断依据和剩余风险，给出适用的修复与回退方法，并保留案例编号、历史命中数（`hits`）和误诊数（`misdiagnoses`）供核对。没有匹配的案例时会继续排查。

诊断过程会记入本地记录（trace）。中途退出后，用 `/resume-diagnosis` 接着查。

### 在 DeepSeek Harness 中加载面板

推荐用官方的 [DeepSeek Harness Desktop](https://www.deepseek.com/harness/)：诊断、知识库与演进状态在同一界面，日常操作都在这里完成。

安装器检测到 DSH Desktop 且能定位当前 profile 时会自动装好七个默认插件。profile 是 DSH 存放插件与设置的目录。七个默认插件是面板包、诊断状态条、诊断画布、实验台、自动沉淀、vllm-kb 接入与 Async Trace。首次装完要完全退出并重开 DSH Desktop 才加载。装好后界面多了三处：

- 会话里的「诊断」tab：当前会话的轨迹、证据与沉淀状态。
- 左侧栏「Ascend Sleuth」整页：知识库、指标、自演进。
- 输入框上方的诊断状态条（copilot 插件）：本会话的诊断进度、在等什么与下一步动作。

自动安装这一步跳过时（DSH 还没建 profile、本机没有 Node，或找不到命令行与运行中实例的地址），安装器的「下一步」会给出原因与补救。在 DSH 会话里调用 `/preload-panel` 可按现状检查并补装；面板 tab 不出现时也用它排障。

打开 [「自动沉淀」](dsh-plugins/dsh-sleuth-autoclose/README.md) 页，可分别开启「自动沉淀」「每日自动打包」和「自动收尾」。新装时三项默认关闭。沉淀任务使用所示模型写本地复盘和草稿，后续手动整理。只需导出诊断时，保持沉淀和收尾关闭，点「立即打包」或开启「每日自动打包」。

之后在 Ascend Sleuth 整页 → 知识库页的「DSH 插件」块可以看到七个包的汇总状态，展开能看逐包明细。有新增包或版本落后时点「安装/更新 DSH 插件」即可安装或更新；块里会按实际结果说明刷新页面即可，还是需要完全退出并重开 DSH Desktop。

### 在其他项目中试用

```bash
npx skills@latest add pillumina/ascend-sleuth -s diagnose -s to-postmortem -s to-reference -s issue-ingest -s knowledge-groom -s resume-diagnosis
```

该方式安装的是 `skills/` 副本，更新需重新安装，也不沉淀回本仓。要在其他仓库中沉淀知识，按 [知识获取：三种起步形态](docs/guide/knowledge-acquisition.md) 配置。

## 工作原理

日常使用中，查不到资料、执行失败或发现内容过期时，系统会先记下问题。请求检查全库后，系统才会归类并给出建议。程序错误用回归测试验证，缺少的内容由对应技能补充，回答质量的变化通过专门的对照实验判断。高风险改动还需要单独授权，所有修改都要经过 PR 审核。

知识分三层按需加载，控制进 agent 上下文的量：

| 层 | 内容 | 加载时机 |
|---|---|---|
| Tier 1 | `triage-tree.yaml`：症状到命名空间的映射 | 始终加载 |
| Tier 2 | `knowledge/` 下的 case 规则 | 命中症状后两阶段加载：先读该命名空间与类别的读侧视图过滤候选，再加载全文验证 |
| Tier 3 | `postmortems/` 下的原始定位记录 | 前两层未命中时关键词检索 |

知识库本体在 `knowledge/`，按框架与类别分目录：

```
knowledge/
├── _index.yaml / _index/   总表与读侧视图（scripts/build_index.py 生成；合入后由主干 job 重建）
├── training/{mindspeed-llm,mindspeed-mm,verl}/
├── inference/{vllm-ascend,sglang}/
├── common/                 多框架共用的权威记录（由 groom 提升）
└── _archive/               软退休的过期 case
```

命名空间下面按性质分目录（如 `inference/vllm-ascend/interrupt/`）。先验知识层在 `references/`，放官方文档与案例沉淀的事实、工具词条与流程，不参与候选路由。

问题按两个维度拆。在哪查：训练还是推理、用什么框架，决定命名空间（如 `training/mindspeed-llm/`）。什么性质：中断、精度还是性能，决定匹配形态（中断用错误签名 grep，精度用数值阈值断言，性能用 profiler 指标比对），三者不混用。

诊断全程写 trace：加载了哪些命名空间、按什么顺序做了哪些检查、工程师提供了什么证据。误诊归因靠它区分 case 错（改知识 YAML）与执行错（改 skill 正文）。两者的修法不同，混在一起会改坏本来正确的 case。

三个闭环驱动整个系统：

| 闭环 | 什么时候发生 | 入口 | 产出 |
|---|---|---|---|
| 诊断闭环 | 每次问题（分钟级） | `/diagnose` | 修复建议 + trace |
| 沉淀闭环 | 定位结束后 / 定期批量 | `/to-postmortem`、`/to-reference`、`/issue-ingest` | 待审队列 → case / reference 词条 |
| 演进闭环 | 内容流程收尾 / 全库体检轮 | `/evolve-check`、`/self-evolve` | signal → 分诊 → 确定性修复 / 内容 / 显式实验 / 高风险授权 → PR（人审） |

每个机制配了什么护栏、每周实际要做什么，见 [自演进元机制](docs/mechanism/evolution-mechanism.md)。

## 适用范围与限制

- 诊断 agent 不访问客户环境，也不改生产：日志、版本与报错由工程师提供，修复建议由人应用。
- 不同 agent 或不同会话可能对同一条指令作出不同理解。团队比较结果时，先核对实际执行了哪些步骤、记录是否齐全，再判断案例本身是否有误。团队内建议使用同一种 agent。
- `data-loss-risk` 的根因不给修复方案，只输出停机、保留现场、通知 owner。
- 案例的版本范围（`compat`）与现场不符，或缺少版本信息时，案例只供排查参考。它不计为命中，也不能直接照用其中的修复方法。
- 输出是给人看的建议，不对接 on-call 或 IM 通知链路。

## skill 清单

<!-- BEGIN generated: skill-roster (scripts/build_docs_index.py；由 docs/_manifest.yaml 生成，勿手改) -->
本仓共 **16 个面向使用者的 skill**，按使用场景分 5 组：

| 场景 | skill | 说明 |
|---|---|---|
| 日常问答（1） | `ask` | 查错误码、环境变量、术语、排查方法或收录情况。可以问遇到问题先查什么，要判断这次故障的根因时转到 diagnose |
| 知识学习（1） | `learn` | 先用 3–5 道题摸底，一次一道，再按 0–5 级技能地图讲解和练习。进度保存在本地 learn-progress/，下次可以接着学 |
| 日常诊断（2） | `diagnose` | 根据版本、日志和现场现象排查中断、精度或性能问题 |
|  | `resume-diagnosis` | 从上次的记录继续排查，核对已有证据和待确认的问题 |
| 知识沉淀（4） | `to-postmortem` | 把对话、日志或排查笔记整理成待审核的案例草稿 |
|  | `to-reference` | 把手册、经验或多个案例里的共性整理成有出处的词条 |
|  | `issue-ingest` | 从上游 issue 里筛选有排查价值的问题，生成案例草稿 |
|  | `reference-ingest` | 批量扫描文档仓库，核对来源并整理词条 |
| 维护与演进（8） | `eval-ingest` | 把 GitHub 或本地 issue 整理成评测候选，补齐答案并审核后才用于评测 |
|  | `knowledge-groom` | 审核案例草稿、检查重复和过期内容，更新知识库 |
|  | `self-evolve` | 查看反复出现的问题，建议先改什么、怎样验证，等你选择后再执行 |
|  | `evolve-drive` | 运行多组对照实验或继续上次的搜索，需要能启动子 agent 的会话 |
|  | `evolve-check` | 工作结束时自动记录发现的问题，无需单独调用 |
|  | `skill-review` | 按你的要求检查技能是否好用，例如能否少问一轮就给出可执行的建议 |
|  | `preload-panel` | 在 DSH 中加载面板，按环境选择临时加载或安装插件，排查安装后看不到页面的问题 |
|  | `doctor` | 检查本机能运行哪些流程、缺少什么依赖，给出修复方法。检查时不安装软件 |
<!-- END generated: skill-roster -->

每个 skill 的触发条件与操作细节见各自的 `skills/<name>/SKILL.md`。

## 文档

- [文档总目录](docs/README.md)：全部文档按"什么时候读"分层
- [演示走查](docs/demo-walkthrough.md)：从一次诊断到知识演化的完整演示，不需要动手
- [诊断面板](dsh-plugins/ascend-panel/README.md)：DSH 会话中的可视化面板（可选增强）
- [知识获取](docs/guide/knowledge-acquisition.md)：三种起步形态与稀疏拉取白名单
- [部署与协作](docs/guide/git-workflow.md)：集中式与框架式 fork 两种部署、目录归属、审核与门控
- [术语表](CONTEXT.md)：case / postmortem / groom / trace / reference 的规范定义

## 许可

MIT，见 [LICENSE](LICENSE)。
