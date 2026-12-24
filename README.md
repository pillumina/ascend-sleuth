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

昇腾 NPU 上的训练与推理问题集中在中断（hang、crash、OOM）、精度异常（loss 发散、FP8 衰减）与性能退化（吞吐下降、通信占比过高）三类。根因高度重复，相关知识却散落在个人笔记、IM 聊天和 wiki 里；新 case 每周都在出现，A2-910B / A3-910C / A5-950 三代平台的差异还在扩大。

ascend-sleuth 把这些经验整理成结构化知识库。遇到问题时，agent 按症状路由，查先验知识（官方文档与已沉淀事实）框定方向，再加载候选 case 逐条验证；未命中时继续深度排查，可按版本拉源码分析，最后输出定位结论与修复建议。

定位结束后，新知识进入待审队列，由例行维护去重、升格为 case，共性归纳成先验知识。系统也依据使用记录演进：未命中、执行出错、条目过期先记为 signal；深度轮只分诊，确定性 bug 走回归测试，内容缺口走内容 skill，行为质量才进显式实验，高风险改动另做授权，所有改动最终经 PR 人审。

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

在 agent 中调用 `/diagnose`，把客户给的症状、框架版本与日志片段粘贴给它：

```
/diagnose

客户 A5-950 训练在 step ~3000 hang，all_to_all timeout，world_size=128。
框架 mindspeed-llm 2.5.0。报错栈尾：
[粘贴相关 rank 的日志片段]
```

agent 按症状路由到 `training/mindspeed-llm/`，匹配并验证 case。命中时输出四段：结论、证据链（含命中的 `<CASE-ID>`、历史 `hits` 与 `misdiagnoses`）、修复方案与 rollback、可靠度与残余风险。未命中时转深度排查。信息不足时，agent 指出还要向客户补什么。

诊断全程写 trace。被打断时可用 `/resume-diagnosis` 续接。

### 在 DeepSeek Harness 中加载面板

推荐用官方的 [DeepSeek Harness Desktop](https://www.deepseek.com/harness/)：诊断、知识库与演进状态在同一界面，日常操作都在这里完成。

安装器检测到 DSH Desktop 且能定位当前 profile 时会自动装好七个默认插件。profile 是 DSH 存放插件与设置的目录。七个默认插件是面板包、诊断状态条、诊断画布、实验台、自动收尾、vllm-kb 接入与 Async Trace。首次装完要完全退出并重开 DSH Desktop 才加载。装好后界面多了三处：

- 会话里的「诊断」tab：当前会话的轨迹、证据与沉淀状态。
- 左侧栏「Ascend Sleuth」整页：知识库、指标、自演进。
- 输入框上方的诊断状态条（copilot 插件）：本会话的诊断进度、在等什么与下一步动作。

自动安装这一步跳过时（DSH 还没建 profile、本机没有 Node，或找不到命令行与运行中实例的地址），安装器的「下一步」会给出原因与补救。在 DSH 会话里调用 `/preload-panel` 可按现状检查并补装；面板 tab 不出现时也用它排障。

之后在 Ascend Sleuth 整页 → 知识库页的「DSH 插件」块可以看到七个包的汇总状态，展开能看逐包明细。有新增包或版本落后时点「安装/更新 DSH 插件」即可安装或更新；块里会按实际结果说明刷新页面即可，还是需要完全退出并重开 DSH Desktop。

只更新仓库或重启 DSH Desktop 不会把新插件回写到已有 profile。旧环境升级后，设置页的 Ascend Sleuth 能力列表仍会列出 Async Trace（诊断报告异步生成）等已知能力，并标出「未安装」或未加载状态、给出补装指引；也可以在设置页顶部或知识库页的「DSH 插件」块点「安装/更新 DSH 插件」补齐。补装并刷新或重启加载后，该项才出现配置开关，Async Trace 默认仍为关闭。

### 在其他项目中试用

```bash
npx skills@latest add pillumina/ascend-sleuth -s diagnose -s to-postmortem -s to-reference -s issue-ingest -s knowledge-groom -s resume-diagnosis
```

该方式安装的是 `skills/` 副本，更新需重新安装，也不沉淀回本仓。要在其他仓库中沉淀知识，按 [知识获取：三种起步形态](docs/guide/knowledge-acquisition.md) 配置。

## 工作原理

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
- 诊断质量随 agent 变化：prompt 纪律是概率性的，换一个 agent 或换一次会话，结果与 trace 质量可能不同。团队内建议统一 agent。跨 agent 对比时先归因执行差异，再判断是不是知识本身错。
- `data-loss-risk` 的根因不给修复方案，只输出停机、保留现场、通知 owner。
- 版本匹配是软判据：`compat` 不匹配或无法比较只把 case 降为线索，不排除 case；这样的 case 不算命中，不能直接引用它的 fix。
- 输出是给人看的建议，不对接 on-call 或 IM 通知链路。

## skill 清单

<!-- BEGIN generated: skill-roster (scripts/build_docs_index.py；由 docs/_manifest.yaml 生成，勿手改) -->
本仓共 **16 个面向使用者的 skill**，按使用场景分 5 组：

| 场景 | skill | 说明 |
|---|---|---|
| 日常问答（1） | `ask` | 一句话能问完的问题直接答（码、变量值、MAC/SN 这类对象词、某类怎么定位、术语、库里有吗），症状定位转 diagnose |
| 知识学习（1） | `learn` | 从知识库系统学一个主题：先摸底再按 0–5 级技能地图逐题教与考，进度存本地 learn-progress/，可续接 |
| 日常诊断（2） | `diagnose` | — |
|  | `resume-diagnosis` | — |
| 知识沉淀（4） | `to-postmortem` | — |
|  | `to-reference` | — |
|  | `issue-ingest` | — |
|  | `reference-ingest` | — |
| 维护与演进（8） | `eval-ingest` | 评测集补充入口：从 GitHub/本地 issue 建 candidate，补答案、复核入池；不产 case、不自动 active |
|  | `knowledge-groom` | — |
|  | `self-evolve` | — |
|  | `evolve-drive` | 搜索循环与组合实验驱动器，需能起 subagent 的会话 |
|  | `evolve-check` | 内部协议，由内容流程收尾自动转接，不单独调用 |
|  | `skill-review` | 内部协议，由用户显式触发做 skill 质量审视 |
|  | `preload-panel` | 仅 DSH：按本机给模型的工具定装载路，有 cordis_define / cordis_run 热加载，有 plugin_manager 装常驻插件包，DSH Desktop 用安装目录自带的 dsh 命令行装（profile 记成 link），另有脚本经 /api 通路装与插件页粘贴两条备用路；含「装了但 tab 不出现」的排查顺序 |
|  | `doctor` | 本机环境体检：一条命令报「哪些流程能跑、哪些会降级」并给修法；只读，不装包 |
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
