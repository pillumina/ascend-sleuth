本文件是 Tier 1 路由数据的**说明与入场判据**（人读面）；负载类型与性质两层本体在 triage-tree.d/*.yaml。
triage-tree.yaml 是生成物（scripts/build_triage_tree.py 拼出来），**不要直接编辑它**——
改负载类型或改词请改 triage-tree.d/ 下的对应文件，然后跑一次：
  python3 scripts/build_triage_tree.py
改完再用 `python3 scripts/build_triage_tree.py --check-sources` 校验源文件（sources 登记、
文件名与性质对得上）。生成物不手改：有主干重建流水线时 PR 只交源文件，没有流水线时本地重建后再提交。
`symptoms` 的每一项是一组正则备选（一个 list），不是自然语言句子：追加症状 = 追加一组能命中日志的正则。
改完同时跑 `--check-coverage`；换一组宽词或侧专属措辞前按 `route_check.py --wide-words` 核对会不会抢别的分支。
**判域在两层之前**：诊断流程第 2 步（路由之前）先读仓库根 `domains.yaml` 的域列表，对每个非默认域读 `knowledge/_index/<域名>.list` 并匹配条目签名，判断这段证据属于硬件还是软件；
命中硬件域时不进本文件的两层路由，走该域在 `domains.yaml` 里 `pack` 下的 `flow.md`。
未命中任何域、或硬件表未命中，才落回下面的负载类型与性质。

Tier 1: 症状 → namespace 路由

路由分两步，**负载类型与性质互不竞争**：

  负载类型（= 训推哪一边，去库里哪一半查）= training / inference —— **由工程师的事实确定，不由症状词判**：
    他贴的材料里写着（训练中 / 推理请求中 / 服务命令）→ 直接用；
    没写 → 在诊断第 1 步问一句（他一定知道）；
    他顺手给了框架名 → 反查库里的检索面（`python3 scripts/route_check.py --framework <fw> --side training|inference`）：
      框架名 → 声明了它的 case 落在哪些命名空间 + `common/`。不按框架名拼目录——
      库外框架名与上游框架名（`vllm-omni`）拼出来的目录不存在，检索面会静默缩到 `common/`，那批 case 一条没查；
      命令报「落在多个命名空间」→ 是基础组件名（CANN、`torch-npu` 这类）不是框架名，改用材料里的真实框架名；
    他一时不答 → 负载类型未知：两种都查，trace 标 workload_type: unknown（保底，不阻塞诊断）；
    中途证据与他说法相反 → 以证据为准，回一句「你说训练、日志是 vllm serve，我按推理走」。
    规模在每种负载类型内部的框架上扩张（新框架 = 该负载类型目录下加一层），负载类型本身不因新框架而增加。

  性质（什么性质）= interrupt / precision / performance —— **在负载类型内按症状判**：
    决定诊断路径 + quickly_check 形态 + 默认工具。三个性质各一份词表、**训推共用**：
    同一个宽词（`\btimeout\b`、`\bOOM\b`、`RuntimeError`）只写一次，不再出现
    「同一正则写在两个分支里、靠分支顺序决定谁先接住」。
    性质判不了 → 该负载类型三个性质的索引一起加载（优雅退化）。

检索面由两类目录组成：`knowledge/<side>/<框架>/<性质>/`（`<side>` 是记号，取值为 training / inference），外加框架无关的 `knowledge/common/`（必拉；它只表示诊断不依赖具体框架，与根因在哪一面无关——根因跨面用 `related_entries` 链接）。

<detected_framework>：工程师提供的框架（/diagnose 从客户提供的信息/报错判断，不跑 pip list）。
它的值**不直接拼目录名**：命名空间按 case 自己声明的 `compat.framework` 反查（声明它的 case 落在哪个命名空间就搜哪个），
所以库外框架名、上游框架名与下游变体都落到真实目录；反查不到就是库外框架，只查 `common/`。
命名空间是**检索面的单元**（一次搜索拿全相关候选），「这条 case 属于哪个框架」由 case 的 `compat.framework` 表达——
两个问题分开，目录名就不必等于框架名。反查口径见 `scripts/route_check.py --framework`。
common/：只引用框架无关物的共性 case 落入此处（`compat` 写 `framework: cross`）。落位判据见
skills/knowledge-groom/SKILL.md 的「命名空间在升格时定」一条。

README + ADR-0005 的"common/ 必拉"已从设计承诺变为可消费资产；search_namespaces 中的 common/ 一项已生效（框架检测失败或首个
namespace 未命中时查它）。

条数与容量现算：`python3 scripts/index_counts.py`（生成物里不写数字——写进去就会在并发合并时撞行或漂移）；新共性 case 的提炼触发条件见
skills/knowledge-groom/SKILL.md。（本文件是 Tier 1 数据，不承载运行时状态播报。）

加词/改词/改分支的入场判据（判据本身见 scripts/trace_metrics.py 的 triage_miss_classes）：
  分支只承担两件事——**作用域路由**（负载类型 × 性质 → search_namespaces）与**常见措辞的省一步捷径**。
  它不承担语义覆盖：含义的模糊归 agent（级联第三级），形态的模糊归正则（设计原则三）。
  故只有三种证据支持改本文件：① 输入里有 token 类信号（错误码/算子名/env 名/文件名/版本）
  而没有任何分支接住；② 加载集合错了（命中的 case 不在被路由到的 namespace 里）；
  ③ 分支误吸（本该走 A 分支的症状被 B 分支抢走）。
  **「没见过这种写法」不是证据**——多语种与换词属语义面，补词不收敛（补的是措辞，不是能力）。
  分支里已有的中文症状词按「捷径」读：它们省一次语义判定，不作为完整性判据。

  性质词表**训推共用**，所以加词时多一条判据：**token 类的负载类型专属词可以进，措辞类的负载类型专属词不行**。
  token 类（`build_train_valid_test_data`、`recv_forward`、`tpot`、`accept_len` 这类函数名/字段名/
  配置名）只在训练（或推理）的输入文本里出现，留在共用词表不会误吸另一边的 case；
  措辞类（`vllm serve`、`训练无法启动` 这类按某一边的说法写的句式）会——另一边的同性质 case
  会掉到别的性质或没命中，而**这种错不会报错**（占位都在、门全绿），只能靠人判断。
  拿不准是哪一类就标 `needs-review` 交人定。

sources:                       # 源文件清单（顺序 = 生成物里的拼接顺序，也是诊断时性质之间的匹配顺序）
  - file: 10-interrupt.yaml
    nature: interrupt
  - file: 20-precision.yaml
    nature: precision
  - file: 30-performance.yaml
    nature: performance

workload_types:                         # 负载类型层：合法负载类型、各自的目录面与检索顺序（负载类型的单一来源是工程师的事实）
  - id: training
    label: 训练
    namespaces:                # 按顺序搜索，最多加载 3 个（框架面只落 1 个命名空间；落在 ≥2 个说明是基础组件名）
      - training/<detected_framework>/
      - common/
    fallback: Tier 3
  - id: inference
    label: 推理
    namespaces:
      - inference/<detected_framework>/
      - common/
    fallback: Tier 3
