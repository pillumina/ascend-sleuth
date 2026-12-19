// dsh-rsi-observatory —— 实验、提案、分析和资源工作台
//
// 席位：main 的 keyed 条目 rsi-observatory（整页）+ sidebar.panellist（左侧图标「实验台」）。
// 一级入口按用户任务组织；实验阶段通过实验内的操作导航进入。
// 数据只来自 host 的 rsi-list / rsi-proposals / rsi-proposal / rsi-detail / rsi-compare / rsi-prep；本文件不读仓库文件。
//
// 产物格式与 dsh-sleuth-copilot 相同：window.__ModuleLoader__.load({ id, factory })，
// 不引构建工具；改本文件后 bump package.json 的 version 并按原路重装。

window.__ModuleLoader__.load({
  id: 'dsh-rsi-observatory',
  factory(require) {
    const React = require('react')
    const h = React.createElement

    const CHANNEL = '/rsi-observatory'
    const PLUGIN_VERSION = '0.30.0'
    const PANEL_ID = 'rsi-observatory'
    const PANEL_LABEL = '实验台'

    const TABS = [
      { id: 'experiments', label: '实验', tip: '新建、运行和复核实验' },
      { id: 'monitor', label: '实验监控', tip: '观察搜索过程、候选与执行状态' },
      { id: 'proposal', label: '提案与交付', tip: '查看、组合和交付固定版本的提案' },
      { id: 'analysis', label: '分析', tip: '跨实验比较和帕累托分析' },
      { id: 'resources', label: '资源', tip: '样本、算法与本地执行包' },
    ]

    const MONITOR_STATUS_LABEL = {
      preparing: '准备中', waiting_agent: '等待 Agent', running: '运行中',
      waiting_result: '等待评估结果', lost: '失联',
      waiting_approval: '等待对话确认', paused: '已暂停', stopping: '停止中',
      stopped: '已停止', completed: '已完成', failed: '失败', unknown: '状态未知',
    }
    const MONITOR_STATUS_TONE = {
      running: 'run', completed: 'ok', stopped: '', waiting_approval: 'warn',
      waiting_result: 'run', lost: 'bad', waiting_agent: 'warn',
      paused: 'warn', failed: 'bad', unknown: 'warn',
      preparing: '', stopping: 'warn',
    }
    const MONITOR_EVENT_LABEL = {
      run_started: '运行开始', action_issued: '等待执行下一动作',
      evaluate: '评估完成', reflect: '生成候选', merge: '合并候选',
      optimize: '优化候选', candidate: '生成候选', control: '运行控制',
      evaluate_result: '评估完成',
    }
    const CANDIDATE_STATUS_LABEL = {
      pending: '待评估', evaluating: '评估中', evaluated: '已评估',
      failed: '失败',
    }

    const PAGE_SIZE = 10
    const HISTORY_PAGE_SIZE = 2
    const TRACE_PAGE_SIZE = 5

    const DECISION_LABEL = {
      accept: '通过', reject: '拒绝', insufficient: '证据不足',
      unknown: '未知', rejected: '拒绝',
    }
    const STATUS_LABEL = {
      new: '未运行', running: '进行中', unconfirmed: '未确认', broken: '已损坏',
      done: '已完成', prepared: '已准备',
      candidate: '候选', evaluated: '已评估', active: '已启用',
      proposed: '已提出', accepted: '已接受', retired: '已退休',
    }
    const PURPOSE_LABEL = {
      evaluation: '评估', regression: '回归', test: '测试', holdout: '封存',
      train: '训练', dev: '开发', audit: '审计',
    }
    const ROLE_LABEL = {
      train: '训练样本', dev: '开发样本', eval: '评估样本', audit: '审计样本',
    }
    const PR_STATE_LABEL = {
      all: '全部', open: '开放中', merged: '已合并', closed: '已关闭',
      unknown: '状态未知', none: '未关联',
    }
    const PR_REVIEW_LABEL = {
      approved: '已批准', changes_requested: '要求修改', pending: '待审查',
      commented: '已评论', dismissed: '已驳回', review_required: '等待审查',
    }
    function prStateLabel(value) {
      const key = asText(value)
      return PR_STATE_LABEL[key] || (key ? '状态未知' : '未关联')
    }
    function prDraftLabel(value) {
      return value === true ? '草稿' : value === false ? '可审查' : '草稿状态未知'
    }
    function prReviewLabel(value) {
      const key = asText(value)
      const normalized = key.toLowerCase().replace(/[ -]+/g, '_')
      return PR_REVIEW_LABEL[normalized] || (normalized === 'unknown' ? '未知' : key || '未知')
    }
    const TARGET_LABEL = {
      skill: '诊断说明与流程', knowledge: '知识条目',
      tooling: '分析工具', harness: '智能体运行环境',
    }
    const OBJECT_TYPE_LABEL = {
      diagnosis: '诊断回放',
      case: '知识条目',
      reference: '先验词条',
      trace: '工作轨迹',
    }
    // 与 scripts/evolve/object_types.py 的说明保持一致；样本没有目标角色字段，
    // 适用对象只描述这类样本交给哪种评估任务。
    const OBJECT_TYPE_USE = {
      diagnosis: '历史 issue 回放：把现象重新跑一遍诊断。',
      case: '一条知识沉淀：按评分规则检查来源、完整性、具体程度、是否重复和能否检索。',
      reference: '一条先验词条：按评分规则检查事实、来源、适用范围和能否复用。',
      trace: '一条真实工作轨迹：按评分规则检查证据链、步骤与工具使用。',
    }
    const SAMPLE_COMMANDS = [
      { id: 'trace', label: '从诊断工作轨迹', arg: '<工作轨迹文件>',
        template: function (arg) {
          return 'python scripts/evolve.py sample new --from trace --trace "' + arg + '"'
        } },
      { id: 'case', label: '从知识案例文件', arg: '<知识案例 YAML>',
        template: function (arg) {
          return 'python scripts/evolve.py sample new --from postmortem --case "' + arg + '"'
        } },
      { id: 'issues', label: '从 GitHub 问题', arg: '<所有者/仓库名>',
        template: function (arg) {
          return 'python scripts/evolve.py sample ingest-issues --repo "' + arg + '"'
        } },
      { id: 'pilot', label: '从试点任务', arg: '<试点任务文件>',
        template: function (arg) {
          return 'python scripts/evolve.py sample import-pilot --tasks "' + arg + '"'
        } },
    ]

    function algorithmTask(text) {
      const name = String(text || '').trim() || '<算法名或论文链接>'
      return [
        '接入搜索算法：' + name,
        '',
        '按 skills/integrate-algorithm 的流程做：',
        '1. 读论文与参考实现，映射成本仓的 evaluate / reflect / optimize 等动作；',
        '2. 新增 scripts/evolve/loops/<name>.py；',
        '3. 在 scripts/evolve/loops/registry.py 登记 LoopSpec，逐项填写 param_help 的中文名称、用途、调整影响和适用示例；',
        '4. 新增 config/rsi/recipes/<name>.yaml，roles 必须等于该循环的 required_roles；',
        '5. 跑 tests/self_evolution/test_loop_contract.py 与 test_recipes.py；',
        '6. 补 docs/guide/algorithm-recipes.md 的算法表。',
        '',
        '验收：loop_ids() 含新 id；recipe 校验通过；两个测试全绿；新建实验可选该算法，逐项检查中文参数名和问号说明。',
      ].join('\n')
    }
    const LOOP_KIND_LABEL = { search: '搜索循环', control: '对照臂', audit: '审计循环' }
    const LOOP_PUBLIC_LABEL = {
      gepa: 'GEPA · 候选池与反思改进',
      reapo: 'ReAPO · 按失败反馈改写提示词',
      rrsi: 'RRSI · 退火预算与信用分配',
      skillopt: 'SkillOpt · 小批反思与验证',
      baseline: '基线对照 · 只评当前版本',
      loo: 'LOO · 逐条规则留一审计',
      alphaevolve: 'AlphaEvolve · 按场景保留与选择候选',
    }
    // 新增循环只需在上表加公开名；专属说明缺省时退回注册表描述。
    // stop 只写循环自身的停止条件，本次实验的目标分数、预算与人工停止另行说明。
    const LOOP_GUIDE = {
      gepa: {
        when: '有评估样本，想根据失败反馈尝试多个改法，并保留各自擅长的候选。',
        how: '对失败样本做反思，生成一个或多个候选；按每条样本上的表现保留没有被其他候选全面压过的版本，再从尚未反思的保留候选继续改。',
        stop: '执行、Worker 或 Token 预算不足；所有评估样本达到满分且没有成本退化；候选数达到候选总数上限（population）；或没有还可反思的保留候选。',
      },
      reapo: {
        when: '有训练样本，希望优化代理按失败原因改写单文本提示词，改差时可回退。',
        how: '按训练样本的分数和失败反馈，让优化模型改写提示词，再重新评估；一轮使用整组训练样本。',
        stop: '完成设定的改写轮数（rounds），或执行、Worker、Token 预算不足；每轮需要预留整组训练样本的执行额度。',
      },
      rrsi: {
        when: '有训练样本，担心改法只拟合训练集，愿意用逐步收紧的预算、筛查和噪声带控制每次只做小改动。',
        how: '从当前版本提出小改动，经过筛查，再按带噪声判断的评估结果与成本约束决定是否保留，然后进入下一轮。',
        stop: '完成设定的轮数，或执行、Worker、Token 预算不足；候选在筛查或选择中被淘汰不等于实验结束。',
      },
      skillopt: {
        when: '有训练和开发样本，希望小批反思、少量修改，并在开发样本上严格提高才替换当前版本。',
        how: '在训练小批次上总结成功与失败，提出少量修改，再用开发样本检查；开发表现没有严格提高的改法不替换当前版本。',
        stop: '完成设定的训练轮数（epochs）或达到训练批次上限（max_steps）；执行或 Worker 预算不足；开发集没有提高时继续尝试但不替换。',
      },
      baseline: {
        when: '想先拿到未改动版本 C0 的读数，确认样本与评分器能否跑通；不产生新候选。',
        how: '只评当前版本 C0，把同一组样本的读数留作对照；不改文件，也不提出候选。',
        stop: '所有样本评完，或执行预算不足。',
        multi: '可读多文件基线作为对照；不改文件。',
      },
      loo: {
        when: '怀疑某些规则无用、拖慢或误导，想逐条去掉后比较影响；只做审计，不产生新改法。',
        how: '对每条审计单元分别评完整版和去掉版，比较同一组样本上的分数差异，判断该条规则是否值得保留。',
        stop: '每条审计单元的完整版和去掉版都评完，或审计预算不足。',
        multi: '只审计单条规则；不改完整文件。',
      },
    }
    const TRUST_LABEL = {
      'recorded-evidence': 'Trace 里记录的归因',
      'agent-inferred': 'Agent 推断，需要人复核',
    }
    const GAP_LABEL = {
      no_conclusion: '缺少结论', no_cost: '缺少成本数据', unknown_decision: '还没有结论',
      no_rollout: '缺少执行记录', rolled_back: '已回滚', id_collision: '编号重复',
      unknown_stop_reason: '停止原因未记录', no_candidates: '没有候选',
      candidate_without_digest: '候选缺文本摘要', no_dataset: '没有样本记录',
      missing_model: '模型未记录', missing_tokens: '模型用量（Token）未记录',
      missing_actor: '执行者未记录', missing_purpose: '目的未记录',
      missing_source_revision: '起始提交未记录', no_candidate: '没有候选正文',
      not_written: 'Agent 尚未写回',
    }
    const PHASE_LABEL = { search: '探索实验', validation: '验证实验' }
    const DIRECTION_LABEL = { high: '越高越好', low: '越低越好', pass: '通过/不通过' }
    const CONDITION_GROUP_LABEL = {
      algorithm: '算法', config: '配置参数', seed: '初始随机种子', dataset: '数据集',
      materials: '实验材料', constraints: '约束', evaluation: '评分与判定',
    }
    const COMPARE_SOURCE_LABEL = {
      prep: '实验配置包', event: '事件快照', none: '缺失', missing: '缺失', mixed: '混合来源',
    }
    const TRUST_STATE_LABEL = {
      recorded: '已记录', partial: '部分缺失', missing: '缺失', na: '不适用',
    }
    const TRUST_LEVEL_LABEL = {
      high: '关键信息齐全', medium: '部分信息缺失', low: '关键信息缺失，结论需谨慎',
    }
    const PARETO_METRIC_OPTIONS = [
      ['score', '主读数（分析质量）'],
      ['baseline_score', '基线评分（baseline_score）'],
      ['case_hit', '命中知识案例（case_hit）'],
      ['root_cause', '根因一致（root_cause）'],
      ['fix', '修复方向（fix）'],
      ['routing', '路由正确（routing）'],
      ['follow_ups', '追问建议（follow_ups）'],
      ['cost.tokens', '诊断模型用量（cost.tokens）'],
      ['cost.calls', '工具调用'],
      ['cost.ms', '耗时'],
      ['steps', '步骤数'],
    ]

    // 首次进入实验台时先给出这些词的白话解释。原始字段名仍保留在字段或
    // 代码标识里，不随展示名一起改写，也不参与发送给后端的值。
    const GLOSSARY = [
      { term: '候选（candidate）', text: '一份准备评估和比较的改动版本。C0 是起点，C1、C2 等是随后生成的不同版本；候选不等于已经验证通过。' },
      { term: '提案（Proposal）', text: '把选中的候选、改动和证据整理成固定版本，供人审阅和交付。生成提案不会直接修改代码库，也不等于已经发起合并。' },
      { term: '配方（recipe）', text: '算法的一组参数和预算预设。算法决定怎样改，配方决定跑多少轮、评估多少次、使用哪些样本。' },
      { term: '工作轨迹（Trace）', text: '一次任务留下的证据和执行步骤。它能帮助找改进点或挑评估样本；不会自动成为评估样本。' },
      { term: '基线（baseline）', text: '未改动的当前版本或对照读数。搜索得分只能说明相对表现，不能代替独立验证。' },
      { term: '评估次数', text: '一个候选在一条样本上跑完算一次。它既不是候选个数，也不是模型用量。' },
      { term: '评分器（judge）', text: '按固定标准给每条样本打分的人或程序。验证时通常比较基线与候选的 0/1 分。' },
      { term: '模型用量（Token）', text: '模型读写文本的计量单位，用来限制和比较调用量；不等于实际耗时或费用。' },
      { term: '合并请求（PR）', text: '提案交付后提交给代码托管平台的合并请求。它的状态、审查和自动检查结果来自平台，未关联时不会推断。' },
      { term: '帕累托保留（Pareto）', text: '不按一个平均分淘汰所有版本，而是保留各有长处、没有被另一个版本全面压过的候选。' },
      { term: '逐条规则留一审计（LOO）', text: '逐条比较保留某条规则与去掉该规则的版本，只给审计读数，不生成新的候选改法。它不是普通搜索算法。' },
      { term: '智能体（Agent）', text: '按指令执行任务的模型会话。这里用它生成候选或提交执行指令，会话状态和对话确认可在实验监控里查看。' },
      { term: '执行进程（Worker）', text: '算法为生成候选、反思或合并而单独发出的一次执行调用。评估样本另计，不混入执行进程次数。' },
      { term: '评分规则（rubric）', text: '评分器使用的标准、维度和通过线。它决定怎样给样本打分，不随一次实验的候选改写而变化。' },
      { term: '初始版本（seed）', text: '搜索开始前未改动的版本 C0；也可以手动指定初始正文。它和随机种子的含义不同。' },
      { term: '可改方面（Region）', text: '注册表授权的一组可修改内容，例如路由与追问顺序。页面显示中文名称；后端仍用原始编号保存修改范围。' },
      { term: '样本角色（训练 / 开发 / 评估 / 审计）', text: '样本在这次实验里承担的任务。训练与开发集用于改进和选择，评估集用于搜索评分，审计集只做留一检查；测试与封存样本不进入搜索。' },
      { term: '配置格式（schema）', text: '配置文件必须符合的结构。页面在字段名后用括号保留原始键名，方便和配置文件或命令行说明对照。' },
      { term: '自动检查（CI）', text: '代码托管平台在合并请求上自动运行的测试与检查。结果来自平台，和本工作台的独立验证结论分开显示。' },
      { term: '执行命令（runner）', text: '实际运行候选或评分器的命令。评分策略决定怎样判定，执行命令负责把判定跑出来。' },
    ]

    // 可改方面的公开名称。后端仍用 id 授权和保存范围；页面用“名称 + 说明”
    // 呈现，并仅在次级位置显示 id，高级用户需要对照配置时仍能找到它。
    const REGION_PUBLIC = {
      'diagnose.routing_hints': {
        label: '路由与追问顺序',
        text: '管理分流判断、追问顺序与路由提示；不改诊断阶段、工具或输出格式。',
      },
      'diagnose.verification_checklist': {
        label: '核验与证据检查',
        text: '管理候选验证与证据核对的先后顺序；不改知识案例内容或输出格式。',
      },
      'diagnose.trace_evidence': {
        label: '工作轨迹与证据保存',
        text: '说明诊断步骤怎样写工作轨迹、怎样保存证据；不改工作轨迹的记录格式。',
      },
      'diagnose.source_usage': {
        label: '源码访问策略',
        text: '规定何时读缓存源码、固定哪个版本、搜索哪些路径，以及失败后何时停止；不改知识内容或输出格式。',
      },
      'diagnose.knowledge_usage': {
        label: '知识检索策略',
        text: '规定先读索引还是全文、找多少候选项、何时查先验词条以及何时停止；不改知识案例或输出格式。',
      },
      'knowledge.case_content': {
        label: '知识案例内容',
        text: '改单条知识案例的内容和区分能力；要通过评分规则与人工审核。',
      },
      'knowledge.reference_content': {
        label: '先验知识词条',
        text: '改单条先验知识词条的事实和适用范围；要通过评分规则与人工审核。',
      },
      'harness.scheduler': {
        label: '调度与停止控制',
        text: '改调度、控制流程、预算与停止条件；风险高，需要运行端到端回归检查。',
      },
      'tooling.source_fetch': {
        label: '源码获取工具',
        text: '改源码获取工具的缓存、重试、版本解析和失败停止；不改诊断说明里的操作指引。',
      },
      'tooling.source_catalog': {
        label: '源码仓库登记表',
        text: '维护源码仓库与问题签名的候选登记表；只改数据，不改解析代码。',
      },
    }

    const CONFIG_GROUP_LABEL = {
      schema: '配置格式', deployment: '部署信息', evolution: '演进流程',
      role: '运行角色', store: '记录存储', pipeline: '流水线预设',
      pipeline_config: '流水线文件', policy: '默认策略', profiles: '策略变体',
      sync: '知识同步', mode: '同步方式', name: '名称',
    }

    // 注册表原文保留在原文件与工具说明里；页面在选择器、对照表和资源页
    // 统一改用白话。只更新用户可见文本，不改注册表、配方或执行载荷。
    const PUBLIC_RECIPE_DESCRIPTION = {
      '候选池 + 反思变异 + Pareto 选择，按目标执行预算停。': '先保留多种候选，再根据失败反馈改写；比较后留下各有长处的版本，达到评估预算就停。',
      '只把 seed 在样本上评一遍，不提案、不选新候选。': '只把初始版本在一次样本上评估，不生成提案或新候选。',
      '优化代理分析训练反馈，改写并评估单个活跃版本。': '优化模型分析训练中的失败反馈，改写当前提示词并重新评估。',
      '正则化自我改进：退火编辑预算、证据化信用分配、泄漏筛查、噪声带与成本约束的选择。': '逐步收紧改写额度，按证据分配改进方向，检查信息泄漏，并在噪声与成本限制内决定是否保留。',
      '批次分组反思 + 全量验证集比较，严格高于现任才采纳。': '按训练小批次反思，再用完整开发集比较；只有明确更好的版本才替换当前版本。',
    }

    const PUBLIC_RECIPE_USE_WHEN = {
      '只有一组评估样本，想先跑通候选池搜索；不要求 train/dev 划分。': '只有一组评估样本，想先跑通候选池搜索；不要求分开准备训练集和开发集。',
      '有 train/dev 划分，目标是稳定小步提升，且能接受每轮多次目标执行。': '分别准备训练集和开发集，希望稳定小步提升，并接受每轮进行多次评估。',
      '需要基线读数，或核对样本与 judge 是否能跑通。': '需要未改动版本的读数，或核对样本与评分器是否能跑通。',
      '已准备独立训练集，需要由代理决定何时查看证据、评估与回退。': '已准备独立训练集，由优化模型决定何时查看证据、评估与回退。',
    }

    const PUBLIC_LOOP_DESCRIPTION = {
      '退火编辑预算 + 证据化信用分配 + 泄漏筛查 + 噪声带与成本约束的选择；只读训练集。': '逐步收紧改写额度，按证据分配改进方向，检查信息泄漏，并在噪声与成本限制内决定是否保留；只读训练集。',
      '对照组：只评 seed，不提案、不选新候选。': '对照组：只评初始版本，不生成提案或新候选。',
    }

    function publicText(value, table) {
      const text = asText(value)
      return (table && table[text]) || text
    }

    function recipePublicDescription(recipe) {
      return publicText(recipe && recipe.description, PUBLIC_RECIPE_DESCRIPTION)
    }

    function recipePublicUseWhen(recipe) {
      return publicText(recipe && recipe.use_when, PUBLIC_RECIPE_USE_WHEN)
    }

    function regionPublic(item) {
      const source = item || {}
      const known = REGION_PUBLIC[asText(source.id)]
      return {
        label: known ? known.label : (asText(source.id) || '可改方面'),
        description: known ? known.text : asText(source.description),
        id: asText(source.id),
      }
    }

    // 配置项说明：每个可编辑字段都有专属中文说明，不用通用兜底。
    // 键使用 policy 的规范路径；旧配置键由 POLICY_HELP_ALIASES 解析到同一说明。
    const CONFIG_HELP = {
      'schema': '是什么：配置文件格式标识。\n作用：校验这份 sleuth.config.yaml 是否符合当前结构。\n修改影响：只能保留 sleuth-config-v1；改成其他值，读取与保存都会被拒绝。',
      'deployment.name': '是什么：这次部署的人工名称。\n作用：标明实验记录来自哪个部署；留空时记录来源回退到检出目录名。\n修改影响：改名只影响后续记录的来源标签，不迁移已有记录。',
      'evolution.role': '是什么：这个检出在自演进流程里的角色。\n作用：maintainer 可跑实验；signal-only 只记信号；off 关闭演进。\n修改影响：角色变化会改变可用的实验与记录入口，不改已有记录。',
      'evolution.store.backend': '是什么：实验记录的存储后端。\n作用：local 写 JSONL，memory 只在本次进程里。\n修改影响：换后端后旧记录不会自动迁移，列表只读新后端。',
      'evolution.store.path': '是什么：local 后端的 JSONL 路径，相对仓库根。\n作用：决定实验记录写到哪里。\n修改影响：改路径后旧记录留在原文件，页面看不到。',
      'evolution.pipeline': '是什么：实验流水线预设名。\n作用：决定六点阶段（归因、选点、选候选、提案、判分、门禁）的组合。\n修改影响：换预设会改变后续实验的流程与可比的判定口径。',
      'evolution.pipeline_config': '是什么：流水线预设文件的路径列表，按顺序合并。\n作用：告诉程序从哪些 YAML 读取 pipelines 定义，后面的文件可覆盖或追加预设。\n修改影响：增删文件或改变顺序会改变可用预设与同名覆盖结果；路径越出仓库或文件不存在会被拒绝。例如：config/rsi/pipelines.yaml（多个路径用英文逗号分隔）。',
      'evolution.policy.autonomy.default': '是什么：默认审批档位。\n作用：决定改动需要多少人审；规范值 A0–A5，旧配置名 observe、propose、batch_review、supervised_auto、policy_auto、full_auto 会映射到同档位。\n修改影响：调高会减少人工检查，风险更高的改动仍应逐项审；auto_merge 关闭时 A3 会自动降为 A2。',
      'evolution.policy.autonomy.overrides.docs.non_normative': '是什么：非规范文档类改动（范围键 docs.non_normative）的专属审批档位。\n作用：精确覆盖 autonomy.default，决定这类改动走哪一档审批。\n修改影响：档位越高人工越少；auto_merge 关闭时 A3 仍降为 A2。未命中时用默认档位。',
      'evolution.policy.autonomy.overrides.docs.normative': '是什么：规范文档类改动（范围键 docs.normative）的专属审批档位。\n作用：精确覆盖 autonomy.default，决定这类改动走哪一档审批。\n修改影响：档位越高人工越少；auto_merge 关闭时 A3 仍降为 A2。未命中时用默认档位。',
      'evolution.policy.autonomy.overrides.feedback.candidate': '是什么：单条反馈候选类改动（范围键 feedback.candidate）的专属审批档位。\n作用：精确覆盖 autonomy.default，决定这类改动走哪一档审批。\n修改影响：档位越高人工越少；auto_merge 关闭时 A3 仍降为 A2。未命中时用默认档位。',
      'evolution.policy.autonomy.overrides.feedback.pool': '是什么：反馈池类改动（范围键 feedback.pool）的专属审批档位。\n作用：精确覆盖 autonomy.default，决定这类改动走哪一档审批。\n修改影响：档位越高人工越少；auto_merge 关闭时 A3 仍降为 A2。未命中时用默认档位。',
      'evolution.policy.autonomy.auto_merge.enabled': '是什么：是否允许自动合并的开关。\n作用：只有启用才允许 supervised_auto（A3）自动合并改动。\n修改影响：关闭更保守，A3 会降为 A2 批审；启用会增加无人复核的合并；默认关闭。',
      'evolution.policy.objective.primary': '是什么：实验的主指标。\n作用：判定时先看它，再谈成本；可选 case_hit（命中期望知识）、root_cause（根因一致）、rubric（评分维度）。\n修改影响：换主指标后新旧结论不能直接比较；默认 case_hit，旧键 objective.primary_metric 等价。',
      'evolution.policy.objective.hard_constraints': '是什么：任一不通过就拒绝的硬约束列表。\n作用：安全、修复方向、路由、根因、回归与测试泄漏先于分数；可选 safety、fix、routing、root_cause、regression、test。\n修改影响：删掉约束会让不合格改动进入判定；默认含 safety、fix、regression、test，用英文逗号分隔。',
      'evolution.policy.decision.method': '是什么：判定方法。\n作用：paired_binary 在同一批样本上比较二元通过/不通过；paired_score 比较配对分数；cost_primary 走成本优先的成本路径。\n修改影响：换方法会改变显著性口径，不能与旧结论混比；默认 paired_binary。',
      'evolution.policy.decision.alpha': '是什么：显著性阈值。\n作用：越小越严格，判定越难达到显著。\n修改影响：调大更容易判为显著，误报风险也更高；调小需要更多证据；默认 0.10，必须在 0 到 1 之间。',
      'evolution.policy.samples.field_eval': '是什么：现场评估集的最小样本数。\n作用：少于它只能判证据不足；默认 9，填正整数。\n修改影响：调小会让小样本更容易进入判定，调大要求更多样本。旧键 samples.field_evaluation 等价。',
      'evolution.policy.samples.core_regression': '是什么：core 回归样本目标数。\n作用：回归阶段至少覆盖这个数量；默认 30，填正整数。\n修改影响：调小会减少回归覆盖，调大覆盖更广但更费执行。',
      'evolution.policy.samples.test': '是什么：test 集目标样本数。\n作用：规划留出测试集规模，不让搜索循环读取；默认 4，填正整数。\n修改影响：调小会减少最终检验的独立样本，调大需要更多样本。',
      'evolution.policy.samples.split': '是什么：测试集切分方式。\n作用：hash 按稳定哈希分组，group 按同组样本整体切分避免同源泄漏。\n修改影响：换方式会改变哪些样本进入测试集，旧划分与结论不能复用；默认 hash。',
      'evolution.policy.samples.strata': '是什么：按分层键指定目标样本数的映射。\n作用：为 samples.strata.<分层名> 设置非负整数目标数，约束各层规模。\n修改影响：增删分层或改数值会改变采样目标；未列出的分层不单独保量。例如：{"hard": 3, "routing": 2}。',
      'evolution.policy.cost.primary_dimension': '是什么：主成本维度。\n作用：比较新旧成本时按它算；可选 tokens、calls、rounds、time。\n修改影响：换维度后成本比不能直接沿用；默认 tokens，旧键 cost.primary_cost_metric 等价，旧值 tool_calls、elapsed_time 会映射为 calls、time。',
      'evolution.policy.cost.budget_metric': '是什么：成本预算的计量口径。\n作用：决定按哪种用量计算消耗；可选 billed、uncached、out、uncached_out、cache_read、calls、rounds、ms、time。\n修改影响：换口径会改变同一批调用的成本读数，不能直接与旧预算结论比较；默认 billed。',
      'evolution.policy.cost.B': '是什么：允许的最大成本上涨比例（公式里的 B）。\n作用：候选成本上涨超过它就拒绝成本路径；填不小于 0 的小数。\n修改影响：调大放宽成本门槛并接受更贵的改动，调小更严格；默认 0.10，旧键 maximum_cost_increase_ratio 等价。',
      'evolution.policy.cost.epsilon': '是什么：成本路径要求的最小成本下降比例（公式里的 ε）。\n作用：候选至少比基线省这么多才值得走成本优先的改动；填 0 到 1 之间的小数。\n修改影响：调大要求更大降幅，调小更容易通过；默认 0.10，旧键 minimum_cost_improvement 等价。',
      'evolution.policy.cost.delta': '是什么：允许的主指标非劣容差（公式里的 δ）。\n作用：成本下降时质量最多可低多少；填不小于 0 的小数。\n修改影响：调大会允许更明显的质量让步，调小更严格；默认 0，旧键 max_quality_drop 等价。',
      'evolution.policy.cost.runs.max_pairs': '是什么：pilot 一次最多跑多少对 baseline/candidate 样本。\n作用：限制主评估的配对预算；填非负整数，留空（null）表示按全部可用样本跑。\n修改影响：调小更早停、证据更少，调大评估更多；默认 9。',
      'evolution.policy.cost.runs.max_tokens': '是什么：pilot 可用的 Token 预算上限。\n作用：达到该用量后不再继续派发配对评估；填非负整数，留空（null）表示不设 Token 上限。\n修改影响：调小更容易因预算提前停止，调大跑得更久；默认不设上限。',
      'evolution.policy.cost.runs.early_stop': '是什么：是否启用配对评估的无效早停。\n作用：开启后每跑完一对就检查，即使剩余全胜也无法达到所需证据数就提前停止。\n修改影响：关闭会跑更多样本但不改变判定门槛；默认开启。',
      'evolution.policy.cost.runs.baseline_reuse': '是什么：是否复用已有 baseline 运行结果。\n作用：开启时复用模型、知识库与输入均未变化的 baseline，只让 runner 跑候选。\n修改影响：关闭则每次重跑 baseline、用量增加；复用条件不满足时仍会拒绝复用；默认开启。',
      'evolution.policy.cost.runs.regression_pairs': '是什么：常规候选的回归配对预算。\n作用：先对受影响子集跑这么多对回归；填非负整数。\n修改影响：调小省用量但回归覆盖更少，调大覆盖更多；默认 6。',
      'evolution.policy.cost.runs.regression_full_pairs': '是什么：高风险或发版前的全量回归配对预算。\n作用：需要跑满回归时使用这个配对数；填非负整数。\n修改影响：调小减少全量覆盖，调大更完整但更费执行；默认 30。',
      'evolution.policy.cost.runs.benchmark_runs': '是什么：benchmark 的重复运行次数。\n作用：决定基准测试每个场景跑多少遍以减小波动；填非负整数。\n修改影响：调小更快但读数波动更大，调大更稳定但更耗时；默认 3。',
      'evolution.policy.experiment.target': '是什么：默认优化对象。\n作用：新建实验时预选它。\n修改影响：只影响默认值，不改已有实验。',
      'evolution.policy.experiment.algorithm': '是什么：默认候选生成算法。\n作用：新建实验时预选。\n修改影响：只影响默认值，不改已有实验。',
      'evolution.policy.experiment.recipe': '是什么：默认算法配方名。\n作用：从 config/rsi/recipes/ 选参数与预算。\n修改影响：换配方会改变搜索参数与消耗上限；与 experiment.loop 互斥，二者同时非空会被拒绝。',
      'evolution.policy.experiment.loop': '是什么：默认搜索循环。\n作用：recipe 为空时直接指定算法。\n修改影响：只影响新实验的默认选择；与 experiment.recipe 互斥。',
      'evolution.policy.experiment.loops': '是什么：各搜索循环的全局默认参数与预算映射。\n作用：未选配方时，键为循环 id，值可写 params 与 budget，供该循环的新实验叠加。\n修改影响：增删或改值会改变未选配方实验的生效参数；显式指定配方时不再叠加这里。例如：{"gepa": {"params": {"population": 6}, "budget": {"target_runs": 20}}}。',
      'evolution.policy.experiment.budget': '是什么：全局实验预算覆盖映射。\n作用：按 target_runs、worker_calls、tokens 设置默认消耗上限，三个键都填正整数或 null。\n修改影响：调大可能跑得更久，不保证结果更好；留空用算法与配方默认。例如：{"target_runs": 24, "tokens": 500000}。',
      'evolution.policy.experiment.seed': '是什么：默认随机种子，填非负整数。\n作用：让搜索可复现；默认 0。\n修改影响：换种子后结果不能逐样本复现。',
      'evolution.policy.experiment.stages.attribute': '是什么：归因环节的流水线预设。\n作用：默认 attribute.trace_rule 从 trace 归因事件抽组件证据；attribute.agent 在规则不确定时由 Agent 补证据。\n修改影响：换预设会改变归因证据来源，不判定修复。',
      'evolution.policy.experiment.stages.select_region': '是什么：选可改方面的流水线预设。\n作用：默认 select.region_hardcount 按硬归因数映射到 Region；select.region_agent 在多个 Region 接近时按证据选一个。\n修改影响：换预设会改变选中的可改范围，Agent 不能发明未注册的 Region。',
      'evolution.policy.experiment.stages.select_candidate': '是什么：选父候选的流水线预设。\n作用：select.best 选均分最高者；select.pareto 排除被全面压过的版本；select.none 只评初始版本。\n修改影响：换预设会改变哪些候选继续被改进。',
      'evolution.policy.experiment.stages.propose': '是什么：候选提案环节的流水线预设。\n作用：默认 propose.agent 由 Agent 按反馈改写；propose.critique 要求逐条对应失败差异；propose.none 不产候选。\n修改影响：换预设会改变候选生成方式与用量；propose.reflection 只是旧别名。',
      'evolution.policy.experiment.stages.judge': '是什么：判分环节的流水线预设。\n作用：默认 judge.subagent 由独立 Judge 按 rubric 与预期给分。\n修改影响：换预设会改变评分来源，结论不能直接与旧口径比较。',
      'evolution.policy.experiment.stages.gate': '是什么：最终门禁的流水线预设。\n作用：默认 gate.paired 做 baseline/candidate 配对比较并进入人工 gate。\n修改影响：换预设会改变改动能否接受的判定流程。',
      'evolution.policy.rubrics.case_version': '是什么：评分规则使用的 case 模板版本名。\n作用：标记按哪版 rubric case 评审；默认 case-v1，必须是非空字符串。\n修改影响：换版本会改变评分口径，新旧分数不能直接混比。',
      'evolution.policy.rubrics.reference_version': '是什么：评分规则使用的参考模板版本名。\n作用：标记 rubric 参考口径的版本；默认 ref-v1，必须是非空字符串。\n修改影响：换版本会改变参考标准，旧结论需按同版本解读。',
      'evolution.policy.rubrics.threshold': '是什么：评分维度的总分通过线。\n作用：低于它的结果不算通过；默认 0.7，范围为 0 到 1。\n修改影响：调低会降低判定门槛、放宽通过，调高更严格。',
      'evolution.policy.rubrics.double_label': '是什么：需要双人标注的样本量目标。\n作用：规划评分时抽取多少样本做独立双标以衡量一致性；默认 10，填正整数。\n修改影响：调小省人工但一致性证据更少，调大更可靠但更费时。',
      'evolution.profiles': '是什么：按名称声明的策略 profile，只写相对主策略的差异。\n作用：新增 profile 会在 evolution.policy 之上叠加这里列出的覆盖项；例如只让 latency profile 把成本维度改成 elapsed_time。\n修改影响：不改默认策略，只有选择该 profile 的实验才生效；字段写法与 evolution.policy 相同。',
      'sync.mode': '是什么：知识库同步方式。\n作用：auto 允许联网 fetch，offline 只读本地。\n修改影响：改 offline 后同步与远端版本读数会停。',
      'id': '是什么：配方名，对应 config/rsi/recipes/<id>.yaml。\n作用：实验用它选算法与参数。\n修改影响：改名会让引用它的实验找不到配方。',
      'loop': '是什么：配方使用的搜索循环。\n作用：决定候选怎么产生与选择。\n修改影响：换循环后参数白名单与动作都变。',
      'budget.target_runs': '是什么：目标评估执行次数上限（target_runs）。\n作用：限制已记录的样本评估次数；每执行一条样本的一次目标评估记 1 次，初始版本、控制臂和候选评估都计入。\n单位与取值：次，正整数。\n默认：算法注册默认不设上限；留空时采用配方推荐值，再叠加全局策略；都没设置时循环兜底为 12 次。例如 gepa-default 推荐 12 次，RRSI 配方另有推荐值，以字段旁来源为准。\n示例：每个版本评 3 条样本，12 次最多完整评估 4 个版本；设为 100000 并不保证结果更好。\n修改影响：调大可评估更多版本，调小更早停止。它是派发下一动作前的边界检查，不中断已派发评估；当前部分算法会为未完成的一批样本预留次数，所以最后一两个动作可能因余量不足而提前停止。',
      'budget.worker_calls': '是什么：优化 Worker 调用次数上限（worker_calls）。\n作用：GEPA、ReAPO、RRSI、SkillOpt 在优化动作前后检查并记账；GEPA 每生成一个新候选计 1 次，SkillOpt 的反思与合并分别计次，评估样本另计。LOO 审计与基线对照没有 Worker 动作。\n单位与取值：次，正整数；每次优化 Worker 动作计 1 次，不包含样本评估。\n默认：算法注册默认不设上限；留空时采用配方推荐值，再叠加全局策略；未设置或算法不检查时不按 Worker 次数停。例如 ReAPO 配方推荐 24 次。\n示例：GEPA 设为 2 表示最多生成 2 个候选提案动作，不包含这 2 个候选的样本评估。\n修改影响：调大可生成、反思或合并更多次，调小更早停止。它是动作边界检查：已派发的 Worker 调用会先返回，停止随后才生效。',
      'budget.tokens': '是什么：累计 Token 用量上限（tokens）。\n作用：目前只有 GEPA、ReAPO、RRSI 检查并记录这项上限；SkillOpt、LOO 审计与基线对照当前不检查，填写或配方设置都不会按 Token 停止。\n单位与取值：Token 数，正整数；界面把 1000000 显示为 1M。\n默认：当前注册配方未设置 Token 上限；留空时采用配方推荐值，再叠加全局策略；都没有设置则不按 Token 停。\n示例：1000000 个 Token 就是 100 万 Token，界面会缩写为 1M。\n修改影响：在会检查的算法里，调大允许累计更多用量，调小更早停止。它是动作边界检查，已派发调用返回后才记账，不能中断在途请求；最后一次返回的用量可能让累计值超过上限。',
      'params': '是什么：当前搜索循环的实参对象，例如 gepa 的 population、ReAPO 的 attempts。\n作用：控制候选数量、改写轮次、重试次数或启用组件；每项含义、取值、默认与影响见字段旁提示。\n修改影响：会先叠加在配方与全局策略上，再被本次实验覆盖；名称未知或值越界会在生成执行包时拒绝。',
      'budget': '是什么：本次搜索的三项消耗上限对象，键为 target_runs、worker_calls、tokens。\n作用：在派发下一动作前检查对应算法的已记录用量，达到上限即给出相应停止原因；不是强平在途请求。\n默认：留空沿用配方的 budget 推荐值，再叠加全局策略，最后是本次「编辑配置」的覆盖。\n修改影响：调大可能运行更久，不保证结果更好；哪几项当前生效取决于算法，见预算区的口径说明。',
      'roles': '是什么：配方声明的样本角色。\n作用：实验按角色绑定样本。\n修改影响：改角色后旧样本绑定可能对不上。',
    }

    // 验证页的每个可编辑字段都有专属说明：含义、启用/填写方式、影响、默认与示例。
    const VALIDATION_FIELD_TIPS = {
      proposalId: '是什么：要验证的提案。\n作用：决定验证对象、候选正文与可选的版本。\n修改影响：换提案后版本、样本、judge 与输出都要重选；默认不选，请从已有提案里选一个，例如 路由误判修正。',
      proposalEventId: '是什么：要验证的提案版本。\n作用：从该提案记录里的快照选一个；留空表示最新记录。\n修改影响：换版本会换候选正文，旧验证结果不能沿用；版本不是按时间推断的父子链。',
      samples: '是什么：验证时使用的真实评估样本。\n作用：baseline 与 candidate 在同一批样本上比较；只列 purpose=evaluation 的样本。\n修改影响：换样本会改变结果的可比性；默认不选，需要手动勾选至少一条，例如 S-EVAL-01；test 与 holdout 不进入验证。',
      model: '是什么：模型名称与版本。\n作用：记录本次验证在哪个模型上跑，写入条件与任务卡。\n修改影响：换模型后结论只适用于新模型，不能直接与旧记录比较；默认留空，由 Agent 按会话环境填写，例如 qwen3-32b@v1。',
      environment: '是什么：运行环境说明。\n作用：记录硬件、运行时或镜像等影响结果的条件。\n修改影响：换环境后结果可能不同，结论适用范围随之改变；默认留空，例如 Ascend 910B · CANN 8.0 · 单卡。',
      repetitions: '是什么：每条样本的重复运行次数。\n作用：多次运行取稳定读数，降低偶发波动；填正整数。\n修改影响：调大会更稳但更耗时，调小更快但波动更大；默认 1，通常可按运行环境设为 3 次或更多，例如 3。',
      acceptance: '是什么：本次验收的说明或标准。\n作用：写清人工或门禁据以判断通过的条件，进入任务卡。\n修改影响：写得越明确越能约束结论解释，但不改变 judge 的 0/1 打分口径；默认留空，例如 无硬约束回归且均分不低于基线。',
      judge: '是什么：独立评分器的输出文件路径。\n作用：给每条样本 baseline/candidate 的 0/1 分。\n修改影响：换 judge 会改变分数来源，必须可追溯；可留空，由 Agent 在会话里生成，例如 flow/judge.jsonl。',
      output: '是什么：验证结果写到哪里。\n作用：runner 的产物与结论都放在这个目录。\n修改影响：已存在的目录不会被覆盖；可留空，默认执行包内 flow/，例如 flow/。',
      packageId: '是什么：验证执行包的短名 ID。\n作用：在列表与目录里识别这次验证，与提案编号关联。\n修改影响：换 ID 只影响新执行包的标识，不改提案或参数；留空时按提案编号生成，例如 verify-route-01。',
      runner: '是什么：执行一次评测的命令。\n作用：分别跑 baseline 与 candidate，产出可判分的结果。\n修改影响：runner 变了，结果不能直接与旧记录比较；可留空由 Agent 填，例如 python scripts/evolve/run_eval.py --sample {sample}。',
      policy: '是什么：本次验证使用的策略快照路径。\n作用：固定判定、成本口径与硬约束，让结果可复算。\n修改影响：换策略后结论不可与旧记录直接比较；可留空使用仓库默认，例如 config/rsi/policy.snapshot.yaml。',
    }

    // 探索页除算法参数、预算、算法/配方选择器外的可编辑字段。
    const FORM_FIELD_TIPS = {
      experimentName: '是什么：这次实验的短名，可选。\n作用：写进执行记录与任务卡，方便在列表里认出它；唯一 ID 另行生成。\n修改影响：改名只影响新执行包的显示与追溯，不改算法、参数或已有记录。留空时按对象与算法自动生成，例如：路由提示按现象分组。',
      goal: '是什么：这次实验想验证的问题或改进方向，可选。\n作用：写入任务卡，帮助执行 Agent 理解背景。\n修改影响：写得越具体越能约束改写方向；不会改预算或自动改变评判标准。例如：优先修复路由误判，同时不增加误报。',
      scopeInclude: '是什么：在已选资产类别与 Region 之外，再明确授权的仓库内路径。\n作用：把改动范围精确到个别文件或目录；每行一个相对仓库路径。\n修改影响：路径必须落在已选授权范围内，越界或不存在会报错；留空表示不额外追加。例如：\nskills/diagnose/SKILL.md',
      scopeExclude: '是什么：从本次已授权范围中剔除的仓库内路径。\n作用：保留其余区间，但禁止候选修改这些文件或目录；每行一个相对仓库路径。\n修改影响：排除越多可改范围越小，候选触及被排除路径会被拒绝；留空不排除。例如：\nskills/diagnose/references/legacy.md',
      seed: '是什么：优化开始前的单文件文本，也就是 C0 初始版本。\n作用：搜索从这个版本出发；也可以从上方选择一个可用文件读入。\n修改影响：换种子会改变整条演进路径；留空时按固定 Git 基线自动建立 C0，手动填写仅用于单文件范围，支持多文件的算法应留空交给基线。',
      control: '是什么：是否在本次实验里额外加入一条未改动的基线对照臂。\n作用：开启后同时运行 baseline 控制臂，用同一批样本给出未改进版本的读数，便于与搜索候选比较。\n修改影响：开启会增加一次基线评估与对应消耗，但不改变搜索算法或参数；关闭则只跑当前算法。默认关闭。',
      maxSeconds: '是什么：一次实验允许的最长运行时间（maxSeconds）。\n作用：从实验启动开始计时，覆盖全部搜索轮次；到时后不再派发新动作，正在执行的评估可能稍后才结束。\n单位与取值：正数，由右侧下拉选择分钟或小时，分别写入对应的秒数。\n默认：不设置，留空即不限时；它不是算法参数，配方与算法注册默认都不提供时长上限。\n示例：30 分钟适合短试跑；2 小时等于 7200 秒，适合多轮搜索。\n修改影响：调大可运行更久，调小更早停止；到时后只停止派发，不会中断正在执行的评估。留空不设时间上限，其他预算与目标分数仍然生效。',
      targetScore: '是什么：可选的探索目标分数（targetScore）。\n作用：实验调度在派发下一动作前读取主搜索臂的最优均分；达到或超过该值就停止。\n单位与取值：0–1 的比例值，0.9 表示均分达到 0.9 即可，无需每条样本都达到。\n默认：不设置，默认留空，不按分数提前停止；它不是算法参数，配方与算法注册默认都不提供目标分数。\n示例：填 0.9；若主搜索臂的最优均分已达 0.9，下一次调度会停止。\n修改影响：调低更早停止，调高需要更高分；留空不按分数提前停止。这是探索提前停止阈值，不是正式验证的通过结论。LOO 审计不支持目标分数，设置后会在启动时被拒绝。',
    }

    // 遍历对象/数组叶路径，返回“路径 + 值”列表；空对象和数组也作为叶，交给说明表检查。
    function configLeafPaths(value, prefix, rows) {
      const result = rows || []
      const key = prefix || ''
      if (value === undefined) return result
      if (value && typeof value === 'object' && !Array.isArray(value)) {
        const keys = Object.keys(value)
        if (!keys.length) {
          if (key) result.push(key)
          return result
        }
        keys.forEach(function (name) {
          configLeafPaths(value[name], key ? key + '.' + name : name, result)
        })
        return result
      }
      if (key) result.push(key)
      return result
    }

    // 按注册表的实参逐项核对参数说明；缺口直接列到字段，便于维护时补齐。
    function paramHelpCoverage(boot) {
      const gaps = []
      ;((boot || {}).loops || []).forEach(function (loop) {
        const params = loop && loop.params && typeof loop.params === 'object' ? loop.params : {}
        Object.keys(params).forEach(function (param) {
          const info = (loop.paramHelp || {})[param] || {}
          ;['label', 'description', 'impact', 'unit', 'example'].forEach(function (field) {
            if (!asText(info[field])) gaps.push('paramHelp:' + loop.id + '.' + param + '.' + field)
          })
          const values = info.values && typeof info.values === 'object' && !Array.isArray(info.values)
            ? info.values : null
          if (values) {
            Object.keys(values).forEach(function (value) {
              if (!asText(values[value])) gaps.push('paramHelp:' + loop.id + '.' + param + '.values.' + value)
            })
            const defaultValue = params[param]
            if (typeof defaultValue === 'string' && !Object.prototype.hasOwnProperty.call(values, defaultValue)) {
              gaps.push('paramHelp:' + loop.id + '.' + param + '.values.default')
            }
            if (Array.isArray(defaultValue) && defaultValue.some(function (item) {
              return !Object.prototype.hasOwnProperty.call(values, item)
            })) gaps.push('paramHelp:' + loop.id + '.' + param + '.values.default')
          } else if (typeof params[param] === 'string' && params[param] && info.freeform !== true) {
            gaps.push('paramHelp:' + loop.id + '.' + param + '.values')
          }
        })
      })
      return gaps.sort()
    }

    // 审计所有当前真实可选项的专属提示覆盖；missing 为空表示枚举到的每一项都有说明。
    function configHelpCoverage(boot, document) {
      const base = boot || {}
      const loops = base.loops || []
      const missing = []
      const seen = {}
      function requireHelp(path, text) {
        if (seen[path]) return
        seen[path] = true
        const value = asText(text)
        if (!value) missing.push(path)
        else if (value.indexOf('是什么') < 0 || value.indexOf('作用') < 0 || value.indexOf('修改影响') < 0) {
          missing.push(path + '（缺含义/作用/修改影响）')
        }
      }
      configLeafPaths(document, 'document').forEach(function (entry) {
        const path = entry.replace(/^document\./, '')
        requireHelp('config:' + path, configHelp(path, loops))
      })
      configLeafPaths((base.configDefaults || {}).global, 'defaults').forEach(function (entry) {
        const path = entry.replace(/^defaults\./, '')
        requireHelp('config:' + path, configHelp(path, loops))
      })
      Object.keys(CONFIG_HELP).forEach(function (path) {
        requireHelp('config:' + path, CONFIG_HELP[path])
      })
      Object.keys(POLICY_HELP_ALIASES).forEach(function (alias) {
        requireHelp('alias:' + alias, configHelp('evolution.policy.' + alias, loops))
      })
      function requireNonEmpty(path, text) {
        if (seen[path]) return
        seen[path] = true
        if (!asText(text)) missing.push(path)
      }
      loops.forEach(function (loop) {
        const params = loop && loop.params && typeof loop.params === 'object' ? loop.params : {}
        Object.keys(params).forEach(function (param) {
          const path = 'evolution.policy.experiment.loops.' + loop.id + '.params.' + param
          // 参数说明由注册表约束：label/description/impact 必填，页面顺序为描述、示例、影响。
          requireNonEmpty('param:' + loop.id + '.' + param, configHelp(path, loops))
        })
      })
      paramHelpCoverage(base).forEach(function (gap) { missing.push(gap) })
      ;(base.recipes || []).forEach(function (recipe) {
        if (!asText(recipe.description)) missing.push('recipe:' + recipe.id + '.description')
        if (!asText(recipe.use_when)) missing.push('recipe:' + recipe.id + '.use_when')
      })
      ;['target_runs', 'worker_calls', 'tokens'].forEach(function (key) {
        requireHelp('budget:' + key, configHelp('budget.' + key, loops))
      })
      Object.keys(VALIDATION_FIELD_TIPS).forEach(function (key) {
        requireHelp('validation:' + key, VALIDATION_FIELD_TIPS[key])
      })
      Object.keys(FORM_FIELD_TIPS).forEach(function (key) {
        requireHelp('form:' + key, FORM_FIELD_TIPS[key])
      })
      const targets = Array.from(new Set(loops.reduce(function (all, loop) {
        return all.concat((loop && loop.targets) || [])
      }, [])))
      targets.forEach(function (target) {
          const tip = loopChoiceTip(base, target, '')
          const choices = searchLoopsForTarget(base, target)
          choices.forEach(function (loop) {
            if (!tip || tip.indexOf('（' + loop.id + '）') < 0 || tip.indexOf(publicText(loop.description, PUBLIC_LOOP_DESCRIPTION)) < 0) {
            missing.push('selector:loop:' + target + ':' + loop.id)
          }
        })
          searchRecipesForTarget(base, target).forEach(function (recipe) {
            const recipeTip = recipeChoiceTip(base, target, '', recipe.loop)
            if (!recipeTip || recipeTip.indexOf('· ' + recipe.id + '：') < 0 || recipeTip.indexOf(recipePublicDescription(recipe)) < 0
              || recipeTip.indexOf(recipePublicUseWhen(recipe)) < 0) {
            missing.push('selector:recipe:' + target + ':' + recipe.id)
          }
        })
      })
      return missing.sort()
    }

    // 配置文件同时接受规范键与历史键；历史键复用规范键的专属说明。
    const POLICY_HELP_ALIASES = {
      'objective.primary_metric': 'objective.primary',
      'cost.primary_cost_metric': 'cost.primary_dimension',
      'cost.maximum_cost_increase_ratio': 'cost.B',
      'cost.minimum_cost_improvement': 'cost.epsilon',
      'cost.max_quality_drop': 'cost.delta',
      'samples.field_evaluation': 'samples.field_eval',
    }

    const CSS = `
.rsi-page{height:100%;overflow:auto;background:var(--dsw-alias-bg-layer-1,#f6f6f4);color:var(--dsw-alias-label-primary,#1d1d1b);font-family:var(--font-sans,ui-sans-serif,system-ui,-apple-system,"PingFang SC",sans-serif);--rsi-ok:#15803d;--rsi-bad:#b42318;--rsi-warn:#a16207;--rsi-run:#2563eb;--rsi-muted:#64748b;--rsi-border:color-mix(in srgb,currentColor 12%,transparent);--rsi-soft:color-mix(in srgb,currentColor 4%,transparent)}
.rsi-shell{max-width:1180px;margin:0 auto;padding:22px 24px 48px}
.rsi-head{display:flex;gap:16px;align-items:flex-start;justify-content:space-between;margin-bottom:16px}
.rsi-title{font-size:20px;line-height:1.3;margin:0;font-weight:650}
.rsi-sub{margin:4px 0 0;color:var(--rsi-muted);font-size:12px}
.rsi-head-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap;justify-content:flex-end}
.rsi-source{color:var(--rsi-muted);font-size:12px;max-width:360px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.rsi-tabs{display:flex;gap:2px;border-bottom:1px solid var(--rsi-border);margin-bottom:16px;overflow-x:auto}
.rsi-tab{appearance:none;border:0;background:transparent;color:var(--rsi-muted);padding:10px 14px;font:inherit;font-weight:600;cursor:pointer;border-bottom:2px solid transparent;white-space:nowrap}
.rsi-tab:hover{color:inherit;background:var(--rsi-soft)}
.rsi-tab[aria-pressed="true"]{color:inherit;border-bottom-color:var(--rsi-run)}
.rsi-main{min-height:280px}
.rsi-subtabs{display:flex;gap:2px;flex-wrap:wrap;margin:2px 0 16px}
.rsi-subtab{appearance:none;border:1px solid var(--rsi-border);background:transparent;color:var(--rsi-muted);padding:6px 11px;font:inherit;font-size:12px;font-weight:600;cursor:pointer;border-radius:6px}
.rsi-subtab[aria-pressed="true"]{color:inherit;background:var(--rsi-soft);border-color:var(--rsi-run)}
.rsi-grid{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(280px,.65fr);gap:16px;align-items:start}
.rsi-card{border:1px solid var(--rsi-border);border-radius:10px;padding:14px;background:var(--dsw-alias-bg-layer-1,#fff);margin-bottom:14px}
.rsi-card h3,.rsi-h3{font-size:14px;margin:0 0 10px;font-weight:650}
.rsi-h4{font-size:13px;margin:14px 0 8px;font-weight:650}
.rsi-meta{color:var(--rsi-muted);font-size:12px}
.rsi-hint{color:var(--rsi-muted);font-size:12px;line-height:1.55;margin:4px 0}
.rsi-text{font-size:13px;line-height:1.65}
.rsi-field{display:flex;flex-direction:column;gap:5px;margin:0 0 12px}
.rsi-label{font-size:12px;font-weight:650;display:flex;align-items:center;gap:5px}
.rsi-input,.rsi-select,.rsi-textarea{width:100%;box-sizing:border-box;border:1px solid var(--rsi-border);border-radius:7px;background:var(--dsw-alias-bg-layer-1,#fff);color:inherit;font:inherit;font-size:13px;padding:7px 9px}
.rsi-input:focus,.rsi-select:focus,.rsi-textarea:focus{outline:2px solid var(--rsi-run);outline-offset:1px}
.rsi-textarea{min-height:86px;resize:vertical;line-height:1.55}
.rsi-row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.rsi-expnav{margin-bottom:14px}
.rsi-between{display:flex;gap:10px;align-items:flex-start;justify-content:space-between}
.rsi-btn{appearance:none;border:1px solid var(--rsi-border);border-radius:7px;background:var(--rsi-soft);color:inherit;font:inherit;font-size:12px;font-weight:600;padding:7px 11px;cursor:pointer}
.rsi-btn:hover{background:color-mix(in srgb,currentColor 9%,transparent)}
.rsi-btn:disabled{opacity:.45;cursor:not-allowed}
.rsi-btn-sm{padding:3px 8px;font-size:11px}
.rsi-inline{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.rsi-pager{display:flex;align-items:center;justify-content:flex-end;gap:10px;margin-top:10px}
.rsi-pager .rsi-hint{margin:0}
.rsi-primary{background:var(--rsi-run);border-color:var(--rsi-run);color:#fff}
.rsi-primary:hover{background:color-mix(in srgb,var(--rsi-run) 82%,#000)}
.rsi-link{appearance:none;border:0;background:transparent;color:var(--rsi-run);font:inherit;font-size:12px;padding:0;cursor:pointer;text-align:left}
.rsi-pill{display:inline-flex;align-items:center;gap:4px;border:1px solid var(--rsi-border);border-radius:999px;padding:2px 8px;font-size:11px;white-space:nowrap}
.rsi-pill.ok{color:var(--rsi-ok);border-color:color-mix(in srgb,var(--rsi-ok) 35%,transparent)}
.rsi-pill.bad{color:var(--rsi-bad);border-color:color-mix(in srgb,var(--rsi-bad) 35%,transparent)}
.rsi-pill.warn{color:var(--rsi-warn);border-color:color-mix(in srgb,var(--rsi-warn) 35%,transparent)}
.rsi-pill.run{color:var(--rsi-run);border-color:color-mix(in srgb,var(--rsi-run) 35%,transparent)}
.rsi-empty{border:1px dashed var(--rsi-border);border-radius:9px;padding:18px;color:var(--rsi-muted);font-size:12px;line-height:1.6}
.rsi-alert{border:1px solid color-mix(in srgb,var(--rsi-bad) 35%,transparent);background:color-mix(in srgb,var(--rsi-bad) 6%,transparent);color:var(--rsi-bad);border-radius:8px;padding:9px 11px;font-size:12px;line-height:1.55;margin:8px 0}
.rsi-old{border:1px solid var(--rsi-border);border-radius:8px;padding:8px 11px;font-size:11px;color:var(--rsi-muted);line-height:1.55;margin:4px 0 10px}
.rsi-tip{display:inline-flex;width:16px;height:16px;border-radius:50%;border:1px solid var(--rsi-border);align-items:center;justify-content:center;font-size:10px;font-weight:700;color:var(--rsi-muted);cursor:help;position:relative;flex:none;background:transparent;padding:0;font-family:inherit}
.rsi-tip:focus-visible{outline:2px solid var(--rsi-run);outline-offset:2px}
.rsi-tip[aria-expanded="true"]{border-color:var(--rsi-run);color:var(--rsi-run)}
.rsi-tip-pop{position:fixed;z-index:1000;pointer-events:auto;white-space:pre-line;overflow-wrap:anywhere;background:#1f2936;color:#f9fafb;font-size:12px;font-weight:400;line-height:1.55;text-align:left;padding:8px 10px;border-radius:6px;box-shadow:0 6px 20px rgba(0,0,0,.25);overflow-y:auto;box-sizing:border-box;cursor:text;user-select:text}
.rsi-checks{display:grid;gap:2px;max-height:260px;overflow:auto;border:1px solid var(--rsi-border);border-radius:7px;padding:7px}
.rsi-check{display:flex;gap:7px;align-items:flex-start;font-size:12px;line-height:1.45;cursor:pointer}
.rsi-check input{margin-top:2px}
.rsi-sample-row{display:flex;gap:8px;align-items:center;min-width:0;padding:2px 0;border-bottom:1px solid color-mix(in srgb,var(--rsi-border) 60%,transparent)}
.rsi-sample-row:last-child{border-bottom:0}
.rsi-sample-check{flex:1;min-width:0}
.rsi-sample-main{display:flex;flex-direction:column;gap:1px;min-width:0}
.rsi-sample-line{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.rsi-sample-row>.rsi-btn{flex:none;white-space:nowrap}
.rsi-sample-detail{min-width:0}
.rsi-sample-detail>.rsi-between{align-items:center}
.rsi-sample-detail .rsi-kv{grid-template-columns:88px minmax(0,1fr)}
.rsi-tag{display:inline-block;border:1px solid var(--rsi-border);border-radius:5px;padding:1px 5px;font-size:10px;color:var(--rsi-muted);margin-left:4px}
.rsi-list{list-style:none;margin:0;padding:0}
.rsi-list li{padding:8px 0;border-bottom:1px solid var(--rsi-border);font-size:12px;line-height:1.5}
.rsi-list li:last-child{border-bottom:0}
.rsi-table{width:100%;border-collapse:collapse;font-size:12px}
.rsi-table th,.rsi-table td{text-align:left;vertical-align:top;padding:6px 7px;border-bottom:1px solid var(--rsi-border)}
.rsi-table th{font-weight:650;color:var(--rsi-muted);font-size:11px;white-space:nowrap}
.rsi-table td{line-height:1.5}
.rsi-guide-wrap{overflow-x:auto;margin:8px 0}
.rsi-guide-table{table-layout:fixed;min-width:980px}
.rsi-guide-table td{overflow-wrap:anywhere}
.rsi-guide-table code{font-size:11px}
.rsi-guide-table .rsi-tag{white-space:nowrap}
.rsi-pre{white-space:pre-wrap;word-break:break-word;background:var(--rsi-soft);border-radius:7px;padding:9px;font-size:11px;line-height:1.5;max-height:280px;overflow:auto;margin:6px 0}
.rsi-fold{margin:6px 0}
.rsi-fold>summary{cursor:pointer;font-size:12px;font-weight:600;padding:2px 0}
.rsi-agent{border:1px solid color-mix(in srgb,var(--rsi-run) 28%,transparent);border-radius:9px;padding:10px;margin:10px 0;background:color-mix(in srgb,var(--rsi-run) 4%,transparent)}
.rsi-diff-files{min-width:0;width:100%}
.rsi-diff-file{min-width:0;border:1px solid var(--rsi-border);border-radius:8px;margin:12px 0;overflow:hidden}
.rsi-diff-file>summary{padding:10px 12px;background:var(--rsi-soft);cursor:pointer;overflow-wrap:anywhere}
.rsi-diff{overflow:auto;max-height:520px;width:100%;min-width:0;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;line-height:1.6;tab-size:4}
.rsi-diff-table{border-collapse:collapse;width:100%;table-layout:auto}
.rsi-diff-table td{padding:0;vertical-align:top;white-space:pre}
.rsi-diff-table .rsi-diff-num{width:44px;min-width:44px;max-width:44px;color:var(--rsi-muted);text-align:right;padding:0 7px;border-right:1px solid var(--rsi-border);user-select:none;box-sizing:border-box}
.rsi-diff-table .rsi-diff-sign{width:20px;min-width:20px;max-width:20px;color:var(--rsi-muted);text-align:center;user-select:none}
.rsi-diff-table .rsi-diff-text{padding:0 10px}
.rsi-diff-wrap .rsi-diff-table{table-layout:fixed}
.rsi-diff-wrap .rsi-diff-text{white-space:pre-wrap;overflow-wrap:anywhere}
.rsi-diff-expanded .rsi-diff{max-height:none}
.rsi-diff-add{background:color-mix(in srgb,#16a34a 12%,transparent)}
.rsi-diff-del{background:color-mix(in srgb,#dc2626 12%,transparent)}
.rsi-diff-meta{background:var(--rsi-soft);color:var(--rsi-muted)}
.rsi-diff-hunk{background:color-mix(in srgb,var(--rsi-run) 7%,transparent);color:var(--rsi-run)}
.rsi-tree{list-style:none;margin:8px 0 0;padding:0;border-left:2px solid var(--rsi-border)}
.rsi-tree-node{padding:4px 0 4px 12px;position:relative}
.rsi-tree-node::before{content:"";position:absolute;left:-2px;top:14px;width:12px;border-top:2px solid var(--rsi-border)}
.rsi-tree-btn{appearance:none;border:0;background:transparent;color:inherit;font:inherit;text-align:left;width:100%;padding:6px;border-radius:7px;cursor:pointer;display:flex;gap:9px;align-items:flex-start}
.rsi-tree-btn:hover,.rsi-selected>.rsi-tree-btn{background:var(--rsi-soft)}
.rsi-vtag{font-family:ui-monospace,monospace;font-size:11px;color:var(--rsi-run);border:1px solid color-mix(in srgb,var(--rsi-run) 35%,transparent);border-radius:5px;padding:0 5px;flex:none;margin-top:1px}
.rsi-proposal-row{appearance:none;border:1px solid var(--rsi-border);border-radius:9px;background:transparent;color:inherit;font:inherit;text-align:left;width:100%;padding:10px 12px;cursor:pointer;display:grid;gap:4px;margin-bottom:7px}
.rsi-proposal-row:hover,.rsi-proposal-row[aria-pressed="true"]{background:var(--rsi-soft);border-color:color-mix(in srgb,var(--rsi-run) 35%,transparent)}
.rsi-proposal-row:focus-visible{outline:2px solid var(--rsi-run);outline-offset:1px}
.rsi-form-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 12px}
.rsi-span2{grid-column:1/-1}
.rsi-divider{border:0;border-top:1px solid var(--rsi-border);margin:14px 0}
.rsi-kv{display:grid;grid-template-columns:150px minmax(0,1fr);gap:6px 12px;font-size:12px;line-height:1.5;margin:0}
.rsi-kv dt{color:var(--rsi-muted)}
.rsi-kv dd{margin:0;word-break:break-word}
.rsi-glossary{padding:10px 14px;margin-bottom:12px;background:color-mix(in srgb,var(--rsi-run) 3%,var(--dsw-alias-bg-layer-1,#fff))}
.rsi-glossary>summary{cursor:pointer;font-size:13px;font-weight:650}
.rsi-glossary-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px 22px;margin:10px 0 0}
.rsi-glossary-grid>div{min-width:0;font-size:12px;line-height:1.55}
.rsi-glossary-grid dt{font-weight:650}
.rsi-glossary-grid dd{margin:1px 0 0;color:var(--rsi-muted);word-break:break-word}
.rsi-banner{border:1px solid color-mix(in srgb,var(--rsi-run) 30%,transparent);background:color-mix(in srgb,var(--rsi-run) 6%,transparent);border-radius:9px;padding:10px 12px;margin:10px 0;font-size:12px;line-height:1.55}
.rsi-kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin:10px 0}
.rsi-kpi{border:1px solid var(--rsi-border);border-radius:9px;padding:10px 12px;background:var(--dsw-alias-bg-layer-1,#fff)}
.rsi-kpi-label{font-size:11px;color:var(--rsi-muted);line-height:1.4}
.rsi-kpi-value{font-size:18px;font-weight:650;line-height:1.35;margin-top:2px;overflow-wrap:anywhere}
.rsi-kpi-sub{font-size:11px;color:var(--rsi-muted);line-height:1.4;margin-top:2px}
.rsi-monitor-grid{display:grid;grid-template-columns:minmax(0,1.1fr) minmax(280px,.9fr);gap:14px;align-items:start}
.rsi-cand-btn{display:flex;gap:8px;align-items:center;width:100%;appearance:none;border:1px solid transparent;background:transparent;color:inherit;font:inherit;font-size:12px;text-align:left;padding:6px 7px;border-radius:7px;cursor:pointer}
.rsi-cand-btn:hover,.rsi-cand-btn[aria-pressed="true"]{background:var(--rsi-soft);border-color:var(--rsi-border)}
.rsi-cand-id{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-weight:650}
.rsi-timeline{list-style:none;margin:0;padding:0}
.rsi-timeline li{padding:7px 0;border-bottom:1px solid var(--rsi-border);font-size:12px;line-height:1.5}
.rsi-timeline li:last-child{border-bottom:0}
.rsi-timeline-time{color:var(--rsi-muted);font-size:11px;white-space:nowrap;margin-right:8px}
.rsi-kpi-warn{color:var(--rsi-warn)}
.rsi-monitor-note{border-left:3px solid var(--rsi-warn);padding:6px 10px;margin:8px 0;font-size:12px;line-height:1.55;color:var(--rsi-warn);background:color-mix(in srgb,var(--rsi-warn) 5%,transparent);border-radius:0 6px 6px 0}
.rsi-loading{color:var(--rsi-muted);font-size:12px;padding:14px 0}
@media(max-width:900px){.rsi-grid{grid-template-columns:minmax(0,1fr)}.rsi-form-grid{grid-template-columns:minmax(0,1fr)}.rsi-span2{grid-column:auto}.rsi-kv{grid-template-columns:112px minmax(0,1fr)}.rsi-monitor-grid{grid-template-columns:minmax(0,1fr)}.rsi-kpis{grid-template-columns:repeat(2,minmax(0,1fr))}.rsi-glossary-grid{grid-template-columns:minmax(0,1fr)}}
@media(max-width:560px){.rsi-shell{padding:16px 14px 40px}}
@media(prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}
`

    // ---- 纯展示工具（测试直接调用，不碰 DOM） ------------------------------------

    function asText(value) {
      return value === undefined || value === null ? '' : String(value)
    }

    function dash(value) {
      const text = asText(value).trim()
      return text || '未记录'
    }

    // 准备桥的业务错误有两种形状：PrepError 的 error.message，和 ok:false 的 errors 列表。
    function errorText(data, fallback) {
      if (data && data.error && (data.error.message || data.error.code)) {
        return asText(data.error.message || data.error.code)
      }
      if (data && Array.isArray(data.errors) && data.errors.length) {
        return data.errors.map(asText).join('；')
      }
      return asText(fallback)
    }

    function shortId(value, limit) {
      const text = asText(value)
      const max = limit || 16
      return text.length > max ? text.slice(0, max) + '…' : text
    }

    // 下拉选项只放能扫读的短名；全文在该选项被选中后由字段提示补回。
    function shortLabel(value, limit) {
      const text = asText(value).split('\n')[0].trim()
      const max = limit || 24
      return text.length > max ? text.slice(0, max) + '…' : text
    }

    // 执行包搜索：多个关键词须同时命中；匹配 ID、短名、类型、目标、算法、配方与状态。
    function prepMatchesQuery(item, query) {
      const tokens = String(query || '').trim().toLowerCase().split(/\s+/).filter(Boolean)
      if (!tokens.length) return true
      const row = item || {}
      const kindText = row.kind === 'policy' ? '提案策略 策略' : row.kind === 'validation' ? '验证 执行包' : '探索 实验 执行包'
      const source = [
        row.id, row.traceName, row.name, row.kind, row.target,
        row.target ? targetLabel(row.target) : '', row.component,
        row.loop, row.policy, row.recipe, row.proposalId, row.status,
        row.status ? statusLabel(row.status) : '', row.broken ? '已损坏 损坏 broken' : '',
        kindText,
      ].filter(Boolean).join(' ').toLowerCase()
      return tokens.every(function (token) { return source.includes(token) })
    }

    // 恢复历史执行包时的版本提示；版本一致或无法核对时分别不提示或如实说明。
    function restoreVersionNotice(version) {
      const info = version || {}
      const baseRev = String(info.baseRev || '').trim()
      const currentRev = String(info.currentRev || '').trim()
      if (!baseRev) return '这个执行包没有记录生成时的提交，无法判断版本是否变化。'
      if (!currentRev) {
        return '执行包基于提交 ' + shortId(baseRev, 12) + '；当前检出没有可核对的 Git 版本。'
      }
      if (baseRev === currentRev) return ''
      return '版本已变化：执行包基于提交 ' + shortId(baseRev, 12) + '；当前检出 '
        + shortId(currentRev, 12) + '。恢复的是当时保存的字段、文件范围、样本、参数与预算；'
        + '不会恢复旧运行状态或会话。重新生成仍以提交 ' + shortId(baseRev, 12) + ' 为初始基线。'
    }

    function attributionHint(results, id) {
      const picked = (results || []).find(function (item) { return item.id === id })
      return picked ? '已选：' + asText(picked.summary || picked.id) : '可选；只列出已导入的历史结果。'
    }

    // 提示框按视口定位：面板是滚动容器，绝对定位的气泡会被容器边缘裁掉。
    function tipPlacement(rect, view, width, height) {
      const box = rect || { left: 0, top: 0, width: 0, height: 0, bottom: 0 }
      const viewWidth = Math.max(240, Number(view && view.width) || 360)
      const viewHeight = Math.max(240, Number(view && view.height) || 640)
      const bubble = Math.max(160, Math.min(Number(width) || 300, viewWidth - 16))
      const center = box.left + (box.width || 0) / 2
      const estimate = Math.max(0, Number(height) || 220)
      const gap = 8
      const belowTop = (box.bottom || 0) + gap
      const belowSpace = Math.max(0, viewHeight - belowTop - gap)
      const aboveBottom = (box.top || 0) - gap
      const aboveSpace = Math.max(0, aboveBottom - gap)
      const above = estimate <= belowSpace ? false
        : estimate <= aboveSpace ? true : aboveSpace > belowSpace
      const maxHeight = Math.max(0, above ? aboveSpace : belowSpace)
      return {
        width: bubble,
        left: Math.min(Math.max(8, center - bubble / 2), viewWidth - bubble - 8),
        top: above ? aboveBottom : Math.min(belowTop, viewHeight - gap),
        above: above,
        maxHeight: maxHeight,
      }
    }

    function decisionLabel(value) {
      const key = asText(value)
      if (!key) return '未记录'
      return DECISION_LABEL[key] || key
    }

    function decisionTone(value) {
      const key = asText(value)
      if (key === 'accept') return 'ok'
      if (key === 'reject' || key === 'rejected') return 'bad'
      if (key === 'insufficient') return 'warn'
      return ''
    }

    function statusLabel(value) {
      const key = asText(value)
      if (!key) return '未记录'
      return STATUS_LABEL[key] || key
    }

    function purposeLabel(value) {
      return PURPOSE_LABEL[asText(value)] || asText(value) || '未记录'
    }

    function roleLabel(value) {
      return ROLE_LABEL[asText(value)] || asText(value) || '样本'
    }

    function objectTypeLabel(value) {
      const key = asText(value)
      return OBJECT_TYPE_LABEL[key] || key || '未记录'
    }

    function objectTypeUse(value) {
      return OBJECT_TYPE_USE[asText(value)] || '未登记这类样本的适用任务'
    }

    function targetLabel(value) {
      return TARGET_LABEL[asText(value)] || asText(value) || '未记录'
    }

    function gapLabel(value) {
      return GAP_LABEL[asText(value)] || asText(value)
    }

    function phaseLabel(value) {
      return PHASE_LABEL[asText(value)] || asText(value) || '未记录'
    }

    function compareSourceLabel(value) {
      return COMPARE_SOURCE_LABEL[asText(value)] || asText(value) || '未记录'
    }

    function conditionGroupLabel(value) {
      return CONDITION_GROUP_LABEL[asText(value)] || asText(value) || '其他'
    }

    function metricValueText(value) {
      if (value === null || value === undefined) return '未记录'
      if (typeof value === 'number') {
        if (!Number.isFinite(value)) return '无效数值'
        return Number.isInteger(value) ? String(value) : value.toFixed(4).replace(/0+$/, '').replace(/\.$/, '')
      }
      return String(value)
    }

    function formatDelta(value) {
      if (value === null || value === undefined || value === '') return '—'
      const number = Number(value)
      if (!Number.isFinite(number)) return '—'
      return (number > 0 ? '+' : '') + metricValueText(number)
    }

    function formatRate(value) {
      if (value === null || value === undefined || value === '') return '—'
      const number = Number(value)
      if (!Number.isFinite(number)) return '—'
      return (number * 100).toFixed(1).replace(/\.0$/, '') + '%'
    }

    function formatAt(value) {
      const text = asText(value)
      if (!text) return '未记录'
      const date = new Date(text)
      if (isNaN(date.getTime())) return text
      const pad = function (n) { return n < 10 ? '0' + n : String(n) }
      return date.getFullYear() + '-' + pad(date.getMonth() + 1) + '-' + pad(date.getDate())
        + ' ' + pad(date.getHours()) + ':' + pad(date.getMinutes())
    }

    function formatScore(value) {
      if (value === null || value === undefined || value === '') return '未记录'
      const number = Number(value)
      if (!Number.isFinite(number)) return '未记录'
      return Number.isInteger(number) ? String(number) : number.toFixed(4).replace(/0+$/, '').replace(/\.$/, '')
    }

    function formatValue(value) {
      if (value === null) return 'null'
      if (value === undefined) return ''
      if (typeof value === 'object') return JSON.stringify(value)
      return String(value)
    }

    function formatTokens(value) {
      if (value === null || value === undefined || value === '') return '未记录'
      const number = Number(value)
      if (!Number.isFinite(number)) return '未记录'
      if (number >= 1000000) return (number / 1000000).toFixed(2).replace(/\.?0+$/, '') + 'M'
      if (number >= 1000) return (number / 1000).toFixed(1).replace(/\.?0+$/, '') + 'K'
      return String(number)
    }

    function formatDuration(seconds) {
      if (seconds === null || seconds === undefined || seconds === '') return '未记录'
      const number = Number(seconds)
      if (!Number.isFinite(number) || number < 0) return '未记录'
      if (number < 60) return Math.round(number) + ' 秒'
      if (number < 3600) return Math.round(number / 60) + ' 分钟'
      const hours = Math.floor(number / 3600)
      const minutes = Math.round((number % 3600) / 60)
      return hours + ' 小时' + (minutes ? ' ' + minutes + ' 分' : '')
    }

    // 每个内置循环实际检查哪些数值上限；仅登记已逐行核对的算法，未知算法不猜。
    const BUDGET_CHECKS = {
      gepa: ['target_runs', 'worker_calls', 'tokens'],
      reapo: ['target_runs', 'worker_calls', 'tokens'],
      rrsi: ['target_runs', 'worker_calls', 'tokens'],
      skillopt: ['target_runs', 'worker_calls'],
      loo: ['target_runs'],
      baseline: ['target_runs'],
    }
    const BUDGET_CHECK_LABELS = {
      target_runs: '评估次数', worker_calls: 'Worker 调用', tokens: 'Token 累计',
    }

    function budgetBoundaryText(loop) {
      const id = loop && loop.id
      const checked = BUDGET_CHECKS[id]
      let scope
      if (!checked) {
        scope = '当前算法不在内置检查表里，是否检查各项额度取决于它的实现，请勿假定填了就会停。'
      } else {
        const ignored = ['worker_calls', 'tokens'].filter(function (key) { return !checked.includes(key) })
        scope = '当前算法会检查：' + checked.map(function (key) { return BUDGET_CHECK_LABELS[key] }).join('、') + '。'
          + (ignored.length ? ignored.map(function (key) { return BUDGET_CHECK_LABELS[key] }).join('、')
            + ' 当前未实现检查，设置后不会按它停止。' : '')
      }
      return '预算口径：评估次数、Worker 调用、Token 是派发下一动作前的边界检查，不中断已在执行的请求。'
        + '已派发的请求会执行到返回才记录用量，停止会延后，最后一次 Token 用量可能让累计值超过上限。'
        + '部分算法还会为当前未完成的一批评估预留次数，余量不足时可能提前停止。'
        + scope
        + '最长运行时间与目标分数由实验调度在派发下一动作前检查；LOO 审计不支持目标分数。'
    }

    function formatBytes(value) {
      const number = Number(value)
      if (!Number.isFinite(number) || number < 0) return '未记录'
      if (number < 1024) return String(Math.round(number)) + ' B'
      if (number < 1024 * 1024) return (number / 1024).toFixed(1).replace(/\.0$/, '') + ' KiB'
      return (number / (1024 * 1024)).toFixed(2).replace(/\.?0+$/, '') + ' MiB'
    }

    function budgetSeconds(value, unit) {
      const raw = String(value === null || value === undefined ? '' : value).trim()
      if (!raw) return ''
      const number = Number(raw)
      if (!Number.isFinite(number) || number <= 0) return ''
      return Math.round(number * (unit === 'hours' ? 3600 : 60))
    }

    function formatAge(seconds) {
      if (seconds === null || seconds === undefined || seconds === '') return '未记录'
      const number = Number(seconds)
      if (!Number.isFinite(number) || number < 0) return '未记录'
      if (number < 60) return Math.max(0, Math.round(number)) + ' 秒前'
      if (number < 3600) return Math.round(number / 60) + ' 分钟前'
      return Math.round(number / 3600) + ' 小时前'
    }

    function monitorStatusLabel(value) {
      const key = asText(value)
      return key ? (MONITOR_STATUS_LABEL[key] || key) : '状态未知'
    }

    function monitorStatusTone(value) {
      return MONITOR_STATUS_TONE[asText(value)] || ''
    }

    const MONITOR_STAGE_LABEL = {
      arm: '执行当前算法臂',
      eval: '逐样本评估',
      done: '运行已收尾',
      unknown: '阶段未记录',
    }

    function monitorStageLabel(value) {
      return MONITOR_STAGE_LABEL[asText(value)] || '未登记阶段'
    }

    function monitorDisplayStatus(data) {
      const base = asText(data && data.status) || 'unknown'
      const fixed = ['completed', 'stopped', 'failed', 'paused', 'waiting_approval',
        'unknown', 'preparing', 'stopping']
      if (fixed.indexOf(base) >= 0) return base
      const session = data && data.agentSession
      if (!session) return base
      const action = data && data.currentAction
      const pending = Boolean(action && action.kind)
      const waitingResult = Boolean(action && action.kind === 'evaluate')
      const queued = Boolean((Array.isArray(session.queue) && session.queue.length)
        || (Array.isArray(session.pendingInput) && session.pendingInput.length))
      if (session.running === true) return waitingResult ? 'waiting_result' : 'running'
      if (queued) return waitingResult ? 'waiting_result' : 'waiting_agent'
      if (pending) {
        const age = Number(data && data.secondsSinceUpdate)
        if (Number.isFinite(age) && age > 1800) return 'lost'
        return waitingResult ? 'waiting_result' : 'waiting_agent'
      }
      return 'waiting_agent'
    }

    function candidateStatusLabel(value) {
      return CANDIDATE_STATUS_LABEL[asText(value)] || asText(value) || '未记录'
    }

    function candidateKey(item) {
      if (!item || typeof item !== 'object') return ''
      return asText(item.arm) + ':' + asText(item.candidateId)
    }

    function buildCandidateTree(candidates) {
      const rows = Array.isArray(candidates) ? candidates : []
      const byKey = {}
      rows.forEach(function (item) {
        if (!item || typeof item !== 'object') return
        const key = candidateKey(item)
        if (!key || key === ':') return
        byKey[key] = Object.assign({}, item, { key: key, children: [] })
      })
      const roots = []
      Object.keys(byKey).forEach(function (key) {
        const node = byKey[key]
        const parents = (Array.isArray(node.parentIds) ? node.parentIds : [])
          .map(asText).filter(Boolean)
        const resolved = parents.map(function (id) {
          return byKey[asText(node.arm) + ':' + id]
        }).filter(function (parent) { return parent && parent.key !== node.key })
        node.inheritance = resolved.length ? 'recorded' : (parents.length ? 'missing' : 'none')
        if (resolved.length) {
          resolved.forEach(function (parent) { parent.children.push(node) })
        } else {
          roots.push(node)
        }
      })
      return {
        roots: roots,
        byKey: byKey,
        rows: Object.keys(byKey).map(function (key) { return byKey[key] }),
      }
    }

    function monitorEventLabel(value) {
      const key = asText(value)
      return key ? (MONITOR_EVENT_LABEL[key] || key) : '事件'
    }

    function monitorEventText(event) {
      const kind = asText(event && event.kind)
      const evalPhase = Boolean(event && event.eval)
      const parts = []
      if (event && event.actionKind && kind === 'action_issued') parts.push('动作 ' + event.actionKind)
      if (event && event.candidateId) parts.push(event.candidateId)
      if (event && event.sampleId) parts.push('样本 ' + event.sampleId)
      if (event && event.score !== null && event.score !== undefined) {
        parts.push('评分 ' + formatScore(event.score))
      }
      if (event && event.reason) parts.push(String(event.reason).slice(0, 120))
      const label = evalPhase && kind === 'evaluate' ? '复评完成'
        : evalPhase && kind === 'action_issued' ? '复评动作' : monitorEventLabel(kind)
      return label + (parts.length ? '：' + parts.join(' · ') : '')
    }

    function mergeMonitorEvents(existing, incoming) {
      const merged = new Map()
      ;[].concat(existing || [], incoming || []).forEach(function (event) {
        if (!event || event.seq === null || event.seq === undefined) return
        merged.set(String(event.seq), event)
      })
      return Array.from(merged.values()).sort(function (left, right) {
        return Number(left.seq || 0) - Number(right.seq || 0)
      }).slice(-500)
    }

    function mergeMonitorEvaluations(existing, incoming) {
      const merged = new Map()
      ;[].concat(existing || [], incoming || []).forEach(function (item) {
        if (!item || !item.evaluationId) return
        const previous = merged.get(String(item.evaluationId))
        if (!previous || previous.source === 'candidate_scores' || item.source !== 'candidate_scores') {
          merged.set(String(item.evaluationId), item)
        }
      })
      return Array.from(merged.values())
    }

    function traceTitle(item) {
      const row = item && typeof item === 'object' ? item : {}
      return asText(row.traceName || row.title || row.name || row.id) || '(未命名)'
    }

    function changeHeadline(change) {
      if (!change || typeof change !== 'object') return '未记录改动'
      return asText(change.headline) || '未记录改动'
    }

    function versionLabel(index) {
      return 'v' + String(Number(index) + 1)
    }

    function versionRows(versions) {
      return (Array.isArray(versions) ? versions : []).map(function (item, index) {
        return Object.assign({}, item, {
          label: versionLabel(index),
          parentText: item && item.parent ? '记录父版本：' + shortId(item.parent, 18)
            : '未记录父子关系',
        })
      })
    }

    function paramDefaultText(value) {
      if (value === null) return 'null（不额外限制）'
      if (value === undefined) return '未记录'
      if (value === '') return '空串（由执行端选择）'
      if (Array.isArray(value)) return value.length ? value.join('、') : '空列表 []'
      if (typeof value === 'boolean') return value ? 'true（启用）' : 'false（关闭）'
      return formatValue(value)
    }

    // 参数说明从注册表的实参、默认值、单位与枚举解释生成；配方只显示自己的推荐值。
    function paramTip(loop, key, recipe) {
      const info = loop && loop.paramHelp && loop.paramHelp[key]
      if (!info) return ''
      const lines = [
        '是什么：' + (asText(info.label) || key) + '（' + key + '）。',
        '作用：' + (asText(info.description) || '未登记'),
        '单位与取值：' + (asText(info.unit) ? info.unit + '。' : '未登记。'),
      ]
      const baseDefault = loop.params && Object.prototype.hasOwnProperty.call(loop.params, key)
        ? paramDefaultText(loop.params[key]) : '未记录'
      lines.push('默认：算法注册默认 ' + baseDefault + '。')
      if (recipe && recipe.id) {
        const overridden = recipe.params && Object.prototype.hasOwnProperty.call(recipe.params, key)
        lines.push(overridden
          ? '配方：' + recipe.id + ' 推荐 ' + paramDefaultText(recipe.params[key]) + '，选中时叠加在注册默认之上。'
          : '配方：' + recipe.id + ' 未覆盖此项，沿用算法注册默认。')
      } else {
        lines.push('默认来源：算法注册默认；未选配方时再叠加全局策略，最后叠加本次实验覆盖。')
      }
      const values = info.values && typeof info.values === 'object' && !Array.isArray(info.values) ? info.values : null
      if (values && Object.keys(values).length) {
        lines.push('枚举解释：')
        Object.keys(values).forEach(function (value) {
          lines.push('· ' + value + '：' + asText(values[value]))
        })
      }
      if (asText(info.example)) lines.push('示例：' + info.example)
      lines.push('修改影响：' + (asText(info.impact) || '未登记'))
      return lines.join('\n')
    }

    function configHelp(path, loops) {
      const key = asText(path)
      if (CONFIG_HELP[key]) return CONFIG_HELP[key]
      const match = key.match(/(?:^|\.)loops\.([^.]+)\.params\.([^.]+)$/)
      if (match) return paramTip((loops || []).find(function (loop) { return loop.id === match[1] }), match[2])
      const nested = key.match(/(?:^|\.)(params|budget)\.([^.]+)$/)
      if (nested) return CONFIG_HELP[nested[1] + '.' + nested[2]] || ''
      const policy = key.match(/^evolution\.policy\.(.+)$/)
      if (policy) {
        const rest = policy[1]
        const target = POLICY_HELP_ALIASES[rest] || rest
        if (CONFIG_HELP['evolution.policy.' + target]) return CONFIG_HELP['evolution.policy.' + target]
        const override = rest.match(/^autonomy\.overrides\.([^.]+(?:\.[^.]+)*)$/)
        if (override) {
          return '是什么：范围「' + override[1] + '」改动的专属审批档位。\n作用：精确覆盖 autonomy.default，只影响归到该范围键的改动。\n修改影响：档位越高人工越少；auto_merge 关闭时 A3 仍降为 A2，未命中的范围走默认档位。'
        }
        const stratum = rest.match(/^samples\.strata\.([^.]+)$/)
        if (stratum) {
          return '是什么：分层「' + stratum[1] + '」的目标样本数。\n作用：为这个分层设置非负整数配额，影响 samples.strata 的采样目标。\n修改影响：调大要求该层更多样本、覆盖更广，调小覆盖更少；默认未单列时不单独保量。'
        }
      }
      // profile 只写与主策略的差异，字段语义沿用 evolution.policy 的同名项。
      const profile = key.match(/^evolution\.profiles\.([^.]+)\.(.+)$/)
      if (profile) {
        const base = configHelp('evolution.policy.' + profile[2], loops)
        return base ? '仅选择 profile「' + profile[1] + '」时生效的覆盖。\n' + base : ''
      }
      return ''
    }

    // 表单默认值是用户看到的标签；原键名放在括号里，方便和配置文件、
    // 按原文编辑以及工具说明逐项对照。未知字段没有说明，就只显示原键名。
    function configFieldLabel(key, pathText, loops) {
      const raw = asText(key)
      const match = asText(configHelp(pathText, loops)).match(/^是什么：([^。\n]+)/)
      const fromHelp = match && match[1].length <= 24 ? match[1] : ''
      const label = fromHelp || CONFIG_GROUP_LABEL[raw] || ''
      return label ? label + '（' + raw + '）' : raw
    }

    // 选择器直接枚举当前可选算法与配方，解释每个选项而不是只给静态定义。
    function loopChoiceTip(boot, target, currentId) {
      const loops = searchLoopsForTarget(boot, target)
      if (!loops.length) return '当前优化对象没有可用的搜索算法；请先切换到受支持的优化对象，或在配置管理里检查循环注册。'
      const lines = loops.map(function (loop) {
        const roles = Array.isArray(loop.roles) ? loop.roles : []
        const fixed = Array.isArray(loop.fixedRoles) ? loop.fixedRoles : []
        return '· ' + (LOOP_PUBLIC_LABEL[loop.id] || loop.id) + '（' + loop.id + '）：'
          + (publicText(loop.description, PUBLIC_LOOP_DESCRIPTION) || LOOP_KIND_LABEL[loop.kind] || '搜索算法')
          + (roles.length ? '；样本角色 ' + roles.map(roleLabel).join('、') : '')
          + (fixed.length ? '（固定只用 ' + fixed.map(roleLabel).join('、') + '）' : '')
          + (loop.supportsFiles ? '；可改完整文件' : '；只改文本片段')
      })
      const current = (loops.find(function (loop) { return loop.id === currentId }) || {}).id
      return '是什么：候选怎么产生与选择。\n作用：当前优化对象「' + asText(target) + '」可选的搜索算法如下，当前选中「' + loopLabel(current) + '」。\n'
        + lines.join('\n')
        + '\n修改影响：换算法会改变可编辑参数、样本角色与动作，旧算法专属参数不会带入新算法。'
    }

    function recipeChoiceTip(boot, target, currentId, loopId) {
      const recipes = searchRecipesForTarget(boot, target)
      const shown = loopId ? recipes.filter(function (recipe) { return recipe.loop === loopId }) : recipes
      if (!shown.length) {
        return loopId
          ? '搜索算法「' + loopLabel(loopId) + '」当前没有可选配方；可留空配方，使用算法注册默认与全局策略，或换一个提供配方的算法。'
          : '当前优化对象没有可用配方；可先在算法下拉里选择搜索算法并留空配方，使用算法注册默认与全局策略。'
      }
      const lines = shown.map(function (recipe) {
        const budget = recipe && recipe.budget && typeof recipe.budget === 'object' ? recipe.budget : {}
        const parts = []
        if (Number.isFinite(budget.target_runs)) parts.push('目标执行 ' + String(budget.target_runs) + ' 次')
        if (Number.isFinite(budget.worker_calls)) parts.push('Worker ' + String(budget.worker_calls) + ' 次')
        if (Number.isFinite(budget.tokens)) parts.push('Token ' + String(budget.tokens) + ' 个')
        return '· ' + recipe.id + '：' + recipePublicDescription(recipe)
          + (asText(recipe.use_when) ? ' 适用：' + recipePublicUseWhen(recipe) : '')
          + (parts.length ? ' 推荐预算：' + parts.join('、') + '。' : '')
      })
      const selected = shown.find(function (recipe) { return recipe.id === currentId })
      return '是什么：配方向算法叠加一套已登记的推荐参数、预算与样本角色。\n作用：当前优化对象「' + asText(target) + '」可选配方如下，当前为「'
        + (selected ? recipeLabel(selected.id) : '不指定配方（算法注册默认 + 全局策略）') + '」。\n'
        + lines.join('\n')
        + '\n修改影响：换配方会改变参数与消耗上限；留空只叠加全局策略与本次实验覆盖。'
    }

    const CONFIG_PRECEDENCE_HINT = '生效顺序：先取算法注册默认；选配方时叠加该配方，未选配方时叠加全局策略；最后叠加本次实验覆盖。覆盖只写入当前执行包，不修改配方或全局配置；要保存全局默认值，请到「配置管理」单独保存。'

    function configSourceName(source) {
      const raw = asText(source)
      if (!raw) return '未记录'
      if (raw === 'loops.registry 默认') return '算法注册默认'
      if (raw.indexOf('recipe:') === 0) return '配方 ' + raw.slice('recipe:'.length)
      if (raw.indexOf('policy.experiment.loops.') === 0) return '全局策略（' + raw + '）'
      if (raw === '循环默认（未显式配置）') return '未显式配置的循环默认值'
      return raw
    }

    function configSourceText(detail, overridden) {
      const base = detail && typeof detail === 'object' ? detail : {}
      const layers = Array.isArray(base.layers) ? base.layers : []
      const chain = layers.map(function (item) {
        return configSourceName(item && item.source)
          + (item && item.value !== undefined ? ' ' + formatValue(item.value) : '')
      }).join(' → ')
      if (overridden) {
        return '来源：本次实验覆盖；覆盖：'
          + (chain || configSourceName(base.source))
      }
      return '来源：' + configSourceName(base.source)
        + (chain ? '；生效链：' + chain : '')
    }

    function searchLoopsForTarget(boot, target) {
      return ((boot || {}).loops || []).filter(function (item) {
        return item.kind === 'search' && (item.targets || []).indexOf(target) >= 0
      })
    }

    function searchRecipesForTarget(boot, target) {
      const loops = searchLoopsForTarget(boot, target)
      return ((boot || {}).recipes || []).filter(function (item) {
        return loops.some(function (loop) { return loop.id === item.loop })
      })
    }

    function loopLabel(value) {
      const key = asText(value)
      if (!key) return '未选择算法'
      return LOOP_PUBLIC_LABEL[key] || key
    }

    function recipeLabel(value) {
      const key = asText(value)
      return key || '不指定配方（算法注册默认 + 全局策略）'
    }

    // 对照表从实际注册表枚举，新增循环不用再改表格；说明缺省时仍展示注册表事实。
    function loopGuideRows(boot) {
      return ((boot || {}).loops || []).map(function (loop) {
        const guide = LOOP_GUIDE[loop.id] || {}
        const roles = Array.isArray(loop.roles) ? loop.roles : []
        const fixedRoles = Array.isArray(loop.fixedRoles) ? loop.fixedRoles : []
        const roleText = function (role) { return ROLE_LABEL[role] || role }
        let sample = roles.length ? roles.map(roleText).join(' + ') : '按算法注册表要求'
        if (fixedRoles.length) {
          sample += '；固定只用 ' + fixedRoles.map(roleText).join(' + ') + '，不接受替换角色'
        }
        return {
          id: loop.id,
          label: LOOP_PUBLIC_LABEL[loop.id] || loop.id,
          kind: LOOP_KIND_LABEL[loop.kind] || loop.kind || '未记录',
          kindId: loop.kind || '',
          when: guide.when || publicText(loop.description, PUBLIC_LOOP_DESCRIPTION) || '尚无专属说明。',
          how: guide.how || publicText(loop.description, PUBLIC_LOOP_DESCRIPTION) || '按注册表声明的动作执行。',
          stop: guide.stop || '按预算上限、目标分数或人工停止。',
          sample: sample,
          roles: roles,
          fixedRoles: fixedRoles,
          supportsFiles: loop.supportsFiles === true,
          multi: guide.multi || (loop.supportsFiles === true ? '支持联合修改多个已授权文件。' : '只支持单文本候选。'),
        }
      })
    }

    // 切换算法会同时改配方、重置本次覆盖并移出不合用样本。把这些变化集中成
    // 可单测的纯函数，让算法选择与目标切换使用同一套规则和说明。
    function loopChangePlan(boot, draft, value) {
      const source = boot || {}
      const current = draft || {}
      const nextValue = asText(value)
      if (nextValue === asText(current.loop)) return null
      const nextLoop = (source.loops || []).find(function (item) {
        return item.id === nextValue
      }) || { id: nextValue }
      const loopRecipes = (source.recipes || []).filter(function (item) {
        return item.loop === nextValue
      })
      const recipe = loopRecipes.some(function (item) { return item.id === current.recipe })
        ? current.recipe : ((loopRecipes[0] || {}).id || '')
      const notes = ['搜索算法已从「' + loopLabel(current.loop) + '」切为「' + loopLabel(nextValue) + '」。']
      if (recipe !== asText(current.recipe)) {
        notes.push('运行配方由「' + recipeLabel(current.recipe) + '」改为「' + recipeLabel(recipe) + '」。')
      }
      notes.push('生效参数与预算将按新算法和配方重新计算。')
      const override = current.override || {}
      if (Object.keys(override.params || {}).length || Object.keys(override.budget || {}).length) {
        notes.push('已清空本次修改过的算法参数和预算覆盖。')
      }
      const byId = {}
      ;(source.samples || []).forEach(function (item) { byId[item.id] = item })
      const nextSamples = {}
      let dropped = 0
      Object.keys(current.samples || {}).forEach(function (role) {
        nextSamples[role] = (current.samples[role] || []).filter(function (id) {
          const keep = canUseSample(byId[id], nextLoop)
          if (!keep) dropped += 1
          return keep
        })
      })
      if (dropped) {
        notes.push('已从搜索角色移出 ' + String(dropped)
          + ' 条不适用于新算法的样本（test、holdout 或固定 train 角色下的 regression）。')
      }
      if (dropped && Array.isArray(nextLoop.fixedRoles) && nextLoop.fixedRoles.length) {
        notes.push('新算法要求 ' + nextLoop.fixedRoles.map(roleLabel).join('、') + ' 角色，请在对应样本区重新确认。')
      }
      return {
        loop: nextValue, recipe: recipe, algorithmKind: 'loop',
        override: {}, samples: nextSamples, notes: notes,
      }
    }

    function expandScopeIds(boot, raw) {
      const allRegions = (boot || {}).regions || []
      const ids = []
      ;(Array.isArray(raw) ? raw : String(raw || '').split('+')).forEach(function (value) {
        const token = String(value || '').trim()
        if (!token) return
        if (allRegions.some(function (item) { return item.id === token })) {
          ids.push(token)
        } else if (token === 'diagnose') {
          allRegions.filter(function (item) { return item.skill === token })
            .forEach(function (item) { ids.push(item.id) })
        } else if (token === 'skills' || token === 'knowledge' || token === 'tooling' || token === 'analyzers') {
          const kind = token === 'skills' ? 'skill' : token
          allRegions.filter(function (item) {
            return token === 'analyzers' ? item.id === 'tooling.analyzers' : item.targetKind === kind
          }).forEach(function (item) { ids.push(item.id) })
        }
      })
      return Array.from(new Set(ids))
    }

    function orderedScopeIds(boot, draft) {
      const current = draft || {}
      const raw = Array.isArray(current.scopeRegions) && current.scopeRegions.length
        ? current.scopeRegions
        : (current.component || '').split('+').filter(Boolean)
      const wanted = expandScopeIds(boot, raw)
      return ((boot || {}).regions || []).filter(function (item) {
        return wanted.indexOf(item.id) >= 0
      }).map(function (item) { return item.id })
    }

    function seedHasContent(seed) {
      return Boolean(seed && (asText(seed.text) || asText(seed.path)))
    }

    function scopeChangeNotice(boot, before, after) {
      const oldDraft = before || {}
      const newDraft = after || {}
      const notes = []
      if (asText(oldDraft.target) !== asText(newDraft.target)) {
        notes.push('优化对象已从「' + targetLabel(oldDraft.target) + '」切为「' + targetLabel(newDraft.target) + '」。')
      }
      const beforeIds = orderedScopeIds(boot, oldDraft)
      const afterIds = orderedScopeIds(boot, newDraft)
      const added = afterIds.filter(function (id) { return beforeIds.indexOf(id) < 0 })
      const removed = beforeIds.filter(function (id) { return afterIds.indexOf(id) < 0 })
      const publicName = function (id) {
        const region = ((boot || {}).regions || []).find(function (item) { return item.id === id })
        return regionPublic(region || { id: id }).label
      }
      if (added.length || removed.length) {
        const parts = []
        if (added.length) parts.push('新增 ' + String(added.length) + ' 个（' + added.map(publicName).join('、') + '）')
        if (removed.length) parts.push('移除 ' + String(removed.length) + ' 个（' + removed.map(publicName).join('、') + '）')
        notes.push('修改范围由 ' + String(beforeIds.length) + ' 个可改方面改为 '
          + String(afterIds.length) + ' 个：' + parts.join('；') + '。')
      }
      if (seedHasContent(oldDraft.seed) && !seedHasContent(newDraft.seed)) {
        notes.push('原初始版本（种子）已清空；开始时会按固定 Git 基线重新建立 C0。')
      }
      return notes.join(' ')
    }

    function defaultRecipeDraft(boot) {
      const source = boot || {}
      const target = (source.defaults || {}).target || 'skill'
      const loops = searchLoopsForTarget(source, target)
      const recipes = source.recipes || []
      const preferredLoop = (source.defaults || {}).loop || ''
      const preferredRecipe = (source.defaults || {}).recipe || ''
      const preferredLoopRow = loops.find(function (item) { return item.id === preferredLoop })
      const preferredRecipeRow = recipes.find(function (item) {
        return item.id === preferredRecipe && loops.some(function (loop) {
          return loop.id === item.loop
        })
      })
      const loop = (preferredRecipeRow && preferredRecipeRow.loop)
        || (preferredLoopRow || {}).id
        || (loops.find(function (item) { return item.id === 'gepa' }) || {}).id
        || (loops[0] || {}).id || ''
      const loopRecipes = recipes.filter(function (item) { return item.loop === loop })
      let recipe = ''
      if (preferredRecipeRow && preferredRecipeRow.loop === loop) {
        recipe = preferredRecipeRow.id
      } else if (preferredRecipe) {
        recipe = (loopRecipes.find(function (item) { return item.id === preferredRecipe })
          || loopRecipes[0] || {}).id || ''
      } else if (!preferredLoopRow) {
        recipe = (loopRecipes[0] || {}).id || ''
      }
      return {
        experimentName: '', target: target, component: '',
        scopeRegions: [], scopeInclude: [], scopeExclude: [],
        algorithmKind: 'loop', loop: loop, recipe: recipe, control: false,
        evalRole: 'eval', goal: '', userRules: [], seed: {}, samples: { eval: [] },
        override: { params: {}, budget: {}, seed: 0 }, goalPreset: '',
      }
    }

    function rolesForDraft(boot, draft) {
      const source = boot || {}
      const loop = (source.loops || []).find(function (item) {
        return item.id === (draft && draft.loop)
      })
      const roles = loop && Array.isArray(loop.roles) ? loop.roles.slice() : []
      if (roles.indexOf('eval') < 0) roles.push('eval')
      if (draft && draft.control && roles.indexOf('eval') < 0) roles.push('eval')
      return roles
    }

    // 只有已启用的样本能进入实验；搜索角色不接受 test/holdout，固定 train 角色
    // 的算法（ReAPO、RRSI）也不接受 regression。与 rsi_prep 的启动前检查保持一致。
    function canUseSample(sample, loop) {
      if (!sample || sample.status !== 'active') return false
      const purpose = asText(sample.purpose)
      if (purpose === 'test' || purpose === 'holdout') return false
      const fixed = loop && Array.isArray(loop.fixedRoles) ? loop.fixedRoles : []
      if (fixed.length && purpose === 'regression') return false
      return true
    }

    // 提交前按当前草稿计算样本是否够用。与后端的用途隔离和角色要求对齐，
    // 但不代替后端校验：这里只把常见缺样本挡在表单内，并给出可照做的下一步。
    function sampleDraftCheck(boot, draft) {
      const source = boot || {}
      const current = draft || {}
      const roles = rolesForDraft(source, current)
      const loop = (source.loops || []).find(function (item) {
        return item.id === current.loop
      }) || {}
      const byId = {}
      ;(source.samples || []).forEach(function (sample) {
        if (sample && sample.id) byId[asText(sample.id)] = sample
      })
      const available = (source.samples || []).filter(function (sample) {
        return canUseSample(sample, loop)
      }).length
      const selection = current.samples || {}
      const missing = []
      const invalidReasons = []
      let invalid = 0
      roles.forEach(function (role) {
        const raw = Array.isArray(selection[role]) ? selection[role] : []
        const valid = new Set()
        const seen = new Set()
        raw.forEach(function (id) {
          const key = asText(id)
          if (seen.has(key)) return
          seen.add(key)
          if (byId[key] && canUseSample(byId[key], loop)) valid.add(key)
          else {
            invalid += 1
            const sample = byId[key]
            if (!sample) invalidReasons.push(key + ' 不存在')
            else if (sample.status !== 'active') {
              invalidReasons.push(key + ' 未启用（当前状态：' + statusLabel(sample.status) + '）')
            } else if (asText(sample.purpose) === 'test' || asText(sample.purpose) === 'holdout') {
              invalidReasons.push(key + ' 的用途是' + purposeLabel(sample.purpose))
            } else {
              invalidReasons.push(key + ' 的用途与当前算法的固定样本角色不兼容')
            }
          }
        })
        if (!valid.size) missing.push({ role: role, label: roleLabel(role), available: available })
      })
      const messages = []
      if (invalid) {
        messages.push('已选的 ' + String(invalid)
          + ' 条样本不适用于当前算法、已停用或不存在，不能进入本次实验；'
          + (invalidReasons.length ? '原因：' + invalidReasons.join('；') + '。' : '')
          + '请在对应样本区点「清空已选」，再重新勾选可用样本。')
      }
      const canTryGepa = loop.id && loop.id !== 'gepa'
      missing.forEach(function (item) {
        const hint = item.available
          ? '请在下方「' + item.label + '」样本区勾选至少一条可用样本。'
          : '当前样本池没有可用于当前算法的样本；请先登记并启用适用的样本'
            + (canTryGepa ? '，或改用 GEPA。' : '。')
        messages.push('缺少「' + item.label + '」：' + hint)
      })
      return { roles: roles, missing: missing, invalid: invalid, invalidReasons: invalidReasons,
        available: available, messages: messages }
    }

    function diffRows(diff) {
      const text = asText(diff)
      const lines = text.split('\n')
      if (lines.length && lines[lines.length - 1] === '') lines.pop()
      const rows = []
      let oldLine = 0
      let newLine = 0
      let inHunk = false
      for (const line of lines) {
        if (line.startsWith('diff --git')) {
          inHunk = false
          rows.push({ kind: 'meta', text: line })
          continue
        }
        if (line.startsWith('@@')) {
          const match = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/)
          if (match) {
            oldLine = Number(match[1])
            newLine = Number(match[2])
          }
          inHunk = true
          rows.push({ kind: 'hunk', text: line })
          continue
        }
        if (!inHunk && (line.startsWith('+++') || line.startsWith('---') || !line
          || /^(index |rename |similarity |new file |deleted file |old mode |new mode |Binary |GIT binary|\\ No newline)/.test(line))) {
          rows.push({ kind: 'meta', text: line })
          continue
        }
        if (line.startsWith('\\ No newline')) {
          rows.push({ kind: 'meta', text: line })
          continue
        }
        const sign = line.slice(0, 1)
        const body = line.length ? line.slice(1) : ''
        if (sign === '+') {
          rows.push({ kind: 'add', old: '', new: newLine, sign: '+', text: body })
          newLine += 1
        } else if (sign === '-') {
          rows.push({ kind: 'del', old: oldLine, new: '', sign: '-', text: body })
          oldLine += 1
        } else {
          rows.push({ kind: 'context', old: oldLine || '', new: newLine || '', sign: ' ', text: body })
          if (oldLine) oldLine += 1
          if (newLine) newLine += 1
        }
      }
      return rows
    }

    // ---- 基础界面 --------------------------------------------------------------

    function Tip(props) {
      const text = asText(props && props.text)
      const [openState, setOpenState] = React.useState(null)
      if (!text) return null
      function place(event) {
        const node = event && event.currentTarget
        if (!node || typeof node.getBoundingClientRect !== 'function') return null
        const view = typeof window === 'undefined' ? null : { width: window.innerWidth, height: window.innerHeight }
        return { node: node, spot: tipPlacement(node.getBoundingClientRect(), view, 320, 240) }
      }
      function show(event) {
        const next = place(event)
        if (!next) return
        setOpenState(function (current) {
          if (current && current.pinned) return current
          return { node: next.node, spot: next.spot, pinned: false }
        })
      }
      function hide() {
        setOpenState(function (current) { return current && current.pinned ? current : null })
      }
      function toggle(event) {
        if (event) {
          event.preventDefault()
          event.stopPropagation()
        }
        // React 事件处理结束后 currentTarget 会被清空；先取定位，再进入异步状态更新。
        const next = place(event)
        setOpenState(function (current) {
          if (current && current.pinned) return null
          return next ? { node: next.node, spot: next.spot, pinned: true } : current
        })
      }
      function onKeyDown(event) {
        if (!event) return
        if (event.key === 'Escape') {
          event.preventDefault()
          event.stopPropagation()
          setOpenState(null)
        } else if (event.key === 'Enter' || event.key === ' ') toggle(event)
      }
      React.useEffect(function () {
        if (!openState || typeof window === 'undefined' || typeof window.addEventListener !== 'function') return
        function onEscape(event) {
          if (event.key === 'Escape') setOpenState(null)
        }
        function onOutside(event) {
          if (openState.pinned && openState.node && event.target && !openState.node.contains(event.target)) {
            setOpenState(null)
          }
        }
        function onScroll(event) {
          const target = event && event.target
          if (openState.node && target && (target === openState.node || openState.node.contains(target))) return
          setOpenState(function (current) { return current && current.pinned ? current : null })
        }
        function onResize() { setOpenState(null) }
        window.addEventListener('keydown', onEscape)
        if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
          document.addEventListener('mousedown', onOutside)
        }
        window.addEventListener('scroll', onScroll, true)
        window.addEventListener('resize', onResize)
        return function () {
          window.removeEventListener('keydown', onEscape)
          if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
            document.removeEventListener('mousedown', onOutside)
          }
          window.removeEventListener('scroll', onScroll, true)
          window.removeEventListener('resize', onResize)
        }
      }, [openState])
      const spot = openState ? openState.spot : null
      return h('button', {
        type: 'button', className: 'rsi-tip', tabIndex: 0, role: 'button', 'data-tip': text,
        'aria-label': '参数说明：' + text.split('\n').slice(0, 2).join('；'),
        'aria-expanded': Boolean(spot), 'aria-haspopup': 'dialog',
        title: '悬停查看，点击固定；再点一下或按 Esc 关闭',
        onClick: toggle, onKeyDown: onKeyDown,
        onMouseEnter: show, onMouseLeave: hide, onFocus: show, onBlur: hide,
      }, '?', spot ? h('span', {
        className: 'rsi-tip-pop' + (openState.pinned ? ' rsi-tip-pinned' : ''), role: 'dialog',
        'aria-label': '参数说明正文',
        style: { left: spot.left + 'px', width: spot.width + 'px',
          top: spot.top + 'px',
          maxHeight: spot.maxHeight + 'px',
          transform: spot.above ? 'translateY(-100%)' : 'none' },
        onClick: function (event) { event.stopPropagation() },
        onMouseEnter: function () {
          if (openState.pinned) return
          setOpenState(function (current) {
            return current ? { node: current.node, spot: current.spot, pinned: true } : current
          })
        },
      }, text) : null)
    }

    function Field(props) {
      return h('label', { className: 'rsi-field' + (props.wide ? ' rsi-span2' : '') },
        h('span', { className: 'rsi-label' }, props.label || '', props.tip ? h(Tip, { text: props.tip }) : null),
        props.children,
        props.hint ? h('span', { className: 'rsi-hint' }, props.hint) : null)
    }

    // 列表分页：页号越界时回落到最后一页，数据变短不会停在空页。
    function pageSlice(items, page, size) {
      const list = items || []
      const step = Math.max(1, Number(size) || PAGE_SIZE)
      const pages = Math.max(1, Math.ceil(list.length / step))
      const current = Math.min(Math.max(0, Number(page) || 0), pages - 1)
      return { items: list.slice(current * step, current * step + step), page: current, pages: pages, total: list.length }
    }

    function usePager(items, size) {
      const [page, setPage] = React.useState(0)
      const sliced = pageSlice(items, page, size)
      React.useEffect(function () {
        if (page !== sliced.page) setPage(sliced.page)
      }, [page, sliced.page, items, size])
      return { items: sliced.items, page: sliced.page, pages: sliced.pages, total: sliced.total, setPage: setPage }
    }

    function Paginator(props) {
      const pages = Number(props && props.pages) || 1
      if (pages <= 1) return null
      const page = Number(props.page) || 0
      return h('div', { className: 'rsi-pager' },
        h('button', { className: 'rsi-btn rsi-btn-sm', type: 'button', disabled: page <= 0,
          onClick: function () { props.setPage(page - 1) } }, '上一页'),
        h('span', { className: 'rsi-hint' }, '第 ' + (page + 1) + ' / ' + pages + ' 页 · 共 ' + (Number(props.total) || 0) + ' 条'),
        h('button', { className: 'rsi-btn rsi-btn-sm', type: 'button', disabled: page >= pages - 1,
          onClick: function () { props.setPage(page + 1) } }, '下一页'))
    }

    function ErrorBox(props) {
      if (!props || !props.message) return null
      return h('p', { className: 'rsi-alert', role: 'alert' }, String(props.message))
    }

    function Notice(props) {
      if (!props || !props.text) return null
      return h('p', { className: props.tone === 'bad' ? 'rsi-alert' : 'rsi-hint', role: props.tone === 'bad' ? 'alert' : 'status' },
        String(props.text))
    }

    function Empty(props) {
      return h('div', { className: 'rsi-empty' }, props.children || props.text || '暂无数据')
    }

    function Pill(props) {
      return h('span', { className: 'rsi-pill' + (props.tone ? ' ' + props.tone : '') }, props.children)
    }

    function diffFiles(diff) {
      const files = []
      let current = null
      function path(value) {
        if (value[0] === '"') { try { value = JSON.parse(value) } catch (_) {} }
        return value.replace(/^[ab]\//, '')
      }
      for (const line of diff.split('\n')) {
        if (line.startsWith('diff --git ') || !current) {
          current = { path: '修改', lines: [], oldPath: '', newPath: '' }
          files.push(current)
          const match = line.match(/^diff --git a\/(.*?) b\/(.*)$/)
          if (match) { current.oldPath = match[1]; current.path = current.newPath = match[2] }
        }
        if (line.startsWith('--- ')) current.oldPath = path(line.slice(4))
        if (line.startsWith('+++ ')) { current.newPath = path(line.slice(4)); current.path = current.newPath === '/dev/null' ? current.oldPath : current.newPath }
        if (line.startsWith('rename from ')) current.oldPath = path(line.slice(12))
        if (line.startsWith('rename to ')) { current.newPath = path(line.slice(10)); current.path = current.oldPath + ' → ' + current.newPath }
        current.lines.push(line)
      }
      return files.map(function (file) {
        file.rows = diffRows(file.lines.join('\n'))
        file.added = file.rows.filter(function (r) { return r.kind === 'add' }).length
        file.deleted = file.rows.filter(function (r) { return r.kind === 'del' }).length
        return file
      })
    }

    function DiffFile(props) {
      const file = props.file
      const [open, setOpen] = React.useState(props.initialOpen)
      return h('details', { className: 'rsi-diff-file', open: open,
        onToggle: function (event) { setOpen(event.currentTarget.open) },
      }, h('summary', null, file.path + '  +' + file.added + '  −' + file.deleted),
        open ? h('div', { className: 'rsi-diff', role: 'group', 'aria-label': file.path },
          h('table', { className: 'rsi-diff-table' },
            h('colgroup', null, h('col', { style: { width: '44px' } }), h('col', { style: { width: '44px' } }), h('col', { style: { width: '20px' } }), h('col')),
            h('tbody', null, file.rows.map(function (row, index) {
              const meta = row.kind === 'meta' || row.kind === 'hunk'
              return h('tr', { key: index, className: 'rsi-diff-' + row.kind }, meta
                ? h('td', { colSpan: 4, className: 'rsi-diff-text' }, row.text || ' ')
                : [h('td', { key: 'old', className: 'rsi-diff-num' }, row.old === '' ? '' : String(row.old)),
                  h('td', { key: 'new', className: 'rsi-diff-num' }, row.new === '' ? '' : String(row.new)),
                  h('td', { key: 'sign', className: 'rsi-diff-sign' }, row.sign),
                  h('td', { key: 'text', className: 'rsi-diff-text' }, row.text || ' ')])
            })))) : null)
    }

    function DiffView(props) {
      const [wrap, setWrap] = React.useState(false)
      const [expanded, setExpanded] = React.useState(false)
      const [notice, setNotice] = React.useState('')
      const diff = props && typeof props.diff === 'string' ? props.diff : ''
      if (!diff.trim()) return h('div', { className: 'rsi-empty' }, props && props.emptyText ? props.emptyText : '没有文件差异')
      const files = diffFiles(diff)
      return h('div', { className: 'rsi-diff-files' + (wrap ? ' rsi-diff-wrap' : '') + (expanded ? ' rsi-diff-expanded' : '') },
        h('div', { className: 'rsi-row' },
          h('label', { className: 'rsi-hint' }, h('input', { type: 'checkbox', checked: wrap, onChange: function (e) { setWrap(e.target.checked) } }), ' 自动换行'),
          h('button', { className: 'rsi-btn rsi-btn-sm', type: 'button',
            onClick: function () { setExpanded(!expanded) } }, expanded ? '还原' : '放大查看'),
          h('button', { className: 'rsi-btn rsi-btn-sm', type: 'button',
            onClick: function () { setNotice(copyText(diff) ? '差异已复制。' : '复制失败；请展开后手动复制。') } }, '复制差异')),
        notice ? h('p', { className: 'rsi-hint' }, notice) : null,
        files.map(function (file, index) { return h(DiffFile, { key: file.path + index, file: file, initialOpen: files.length <= 4 || index === 0 }) }))
    }

    function CandidateChanges(props) {
      const data = props.data || {}
      const diffs = data.diffs || {}
      const snapshot = data.snapshot || {}
      const parent = diffs.parent || {}
      const initial = diffs.initial || {}
      const [version, setVersion] = React.useState(parent.available ? 'parent' : 'initial')
      const [tab, setTab] = React.useState('diff')
      React.useEffect(function () {
        if (!diffs[version] || !diffs[version].available) {
          if (initial.available) setVersion('initial')
          else if (parent.available) setVersion('parent')
        }
      }, [data.candidateId, diffs.parent && diffs.parent.available])
      const comparison = diffs[version] || {}
      const parentId = parent.candidateId || (snapshot.parentIds || [])[0] || ''
      const initialId = initial.candidateId || 'C0'
      const options = [
        { value: 'parent',
          label: parent.available ? '父候选 ' + (parentId || '未记录')
            : '父候选（' + (parent.reason || '未记录') + '）' },
        { value: 'initial',
          label: initial.available ? '初始版本 ' + initialId
            : '初始版本（' + (initial.reason || '未记录') + '）' },
      ]
      const diffText = (comparison.files || []).map(function (file) { return file.diff || '' }).join('\n')
      const content = data.content || { text: data.text || '', files: {} }
      const files = Object.keys(content.files || {})
      return h('div', { className: 'rsi-candidate-changes' },
        h('div', { className: 'rsi-row' },
          h('strong', null, '候选 ' + (data.candidateId || snapshot.id || '')),
          data.arm ? h('span', { className: 'rsi-meta' }, 'arm ' + data.arm) : null,
          data.source && data.source.run_id
            ? h('span', { className: 'rsi-meta' }, 'run ' + data.source.run_id) : null,
          data.searchScore !== null && data.searchScore !== undefined
            ? h('span', { className: 'rsi-meta' }, '搜索评分 ' + formatScore(data.searchScore)) : null),
        h('div', { className: 'rsi-row' },
          [['diff', '修改内容'], ['evaluation', '评估结果'], ['trace', '关联 Trace']].map(function (entry) {
            return h('button', { key: entry[0], className: 'rsi-subtab', type: 'button',
              'aria-pressed': tab === entry[0] ? 'true' : 'false',
              onClick: function () { setTab(entry[0]) } }, entry[1])
          })),
        tab === 'diff' ? h('div', null,
          h('div', { className: 'rsi-row' },
            h('label', null, '对比版本 ',
              h('select', { className: 'rsi-select', 'aria-label': '对比版本', value: version,
                onChange: function (event) { setVersion(event.target.value) } },
                options.map(function (item) {
                  return h('option', { key: item.value, value: item.value,
                    disabled: !(diffs[item.value] || {}).available }, item.label)
                }))),
            h('span', { className: 'rsi-meta' }, diffs.label || '候选文本差异')),
          diffs.label === '候选文本差异'
            ? h('p', { className: 'rsi-hint' },
              '仅有候选文本片段，不能确认为文件实际修改；这里展示的是候选文本差异。') : null,
          comparison.available ? h('div', null,
            h('p', { className: 'rsi-hint' },
              '共修改 ' + String(comparison.fileCount || 0) + ' 个文件'
              + '　+' + String(comparison.added || 0) + ' -' + String(comparison.deleted || 0)),
            comparison.files && comparison.files.length
              ? h(DiffView, { diff: diffText, emptyText: '与对比版本相同' })
              : h(Empty, { text: '与对比版本相同。' })) : h(ErrorBox, {
                message: comparison.reason || '没有可比较的版本',
              }),
          files.length || content.text
            ? h('details', { className: 'rsi-fold' }, h('summary', null, '查看完整原文'),
              files.length ? files.map(function (path) {
                return h('details', { className: 'rsi-fold', key: path },
                  h('summary', null, path),
                  h('pre', { className: 'rsi-pre' }, content.files[path]))
              }) : h('pre', { className: 'rsi-pre' }, content.text))
            : null) : null,
        tab === 'evaluation' ? h('div', null,
          h('p', { className: 'rsi-hint' }, '搜索评分不等于正式提案验证结果。'),
          h('pre', { className: 'rsi-pre' }, JSON.stringify({
            searchScore: data.searchScore === undefined ? null : data.searchScore,
            searchScores: data.searchScores || {},
          }, null, 2))) : null,
        tab === 'trace' ? h('div', null,
          h('p', { className: 'rsi-hint' },
            '候选来源：' + dash((data.source || {}).experiment_id)
            + ' / ' + dash((data.source || {}).run_id)
            + ' / ' + dash((data.source || {}).candidate_id)),
          h('p', { className: 'rsi-hint' },
            (data.linkedProposals || []).length
              ? '关联提案：' + data.linkedProposals.map(function (item) { return item.summary || item.id }).join('、')
              : '暂无已关联提案。')) : null)
    }

    function AgentAction(props) {
      const [notice, setNotice] = React.useState('')
      const instruction = asText(props && props.instruction)
      if (!instruction) return null
      function start() {
        setNotice(agentSessionNotice(startAgentSession(instruction, props.root)))
      }
      function fill() {
        setNotice(fillNotice(fillComposer(instruction)))
      }
      function copy() {
        setNotice(copyText(instruction) ? '完整指令已复制。' : '复制失败；展开指令后手动复制。')
      }
      return h('div', { className: 'rsi-agent' },
        h('div', { className: 'rsi-row' },
          h('button', { className: 'rsi-btn rsi-primary', type: 'button', onClick: start }, '新建对话并填入指令'),
          h('button', { className: 'rsi-btn', type: 'button', onClick: fill }, '填入输入框'),
          h('button', { className: 'rsi-btn', type: 'button', onClick: copy }, '复制指令')),
        notice ? h(Notice, { text: notice }) : null,
        h('details', { className: 'rsi-fold' },
          h('summary', null, '查看完整指令'),
          h('pre', { className: 'rsi-pre' }, instruction)))
    }

    function AgentStatus(props) {
      const tasks = Array.isArray(props && props.tasks) ? props.tasks : []
      if (!tasks.length) return null
      return h('div', { className: 'rsi-card' },
        h('h3', { className: 'rsi-h3' }, '待导入的 Agent 结果'),
        h('ul', { className: 'rsi-list' }, tasks.map(function (item) {
          return h('li', { key: item.taskId },
            h('div', { className: 'rsi-between' },
              h('div', null,
                h('strong', null, item.name || item.proposalId || item.taskId),
                h('span', { className: 'rsi-meta' }, ' · ' + shortId(item.taskId, 12)),
                item.written ? h('span', { className: 'rsi-tag' }, '已写回') : h('span', { className: 'rsi-tag' }, '等待 Agent'),
                item.imported ? h('span', { className: 'rsi-tag' }, '已导入') : null),
              h('button', {
                className: 'rsi-btn', type: 'button', disabled: !item.written || item.imported || props.busy === item.taskId,
                onClick: function () { props.onImport && props.onImport(item.taskId) },
              }, item.imported ? '已导入' : item.written ? '导入' : '未写回')))
        })))
    }

    // ---- 输入框 / 新会话桥 ------------------------------------------------------

    let composerInput = null

    function ComposerBridge(props) {
      const actions = props && props.inputActions
      React.useEffect(function () {
        if (!actions || typeof actions.setDraft !== 'function') return undefined
        composerInput = actions
        return function () {
          if (composerInput === actions) composerInput = null
        }
      }, [actions])
      return null
    }

    function copyText(text) {
      try {
        if (typeof navigator !== 'undefined' && navigator.clipboard
          && typeof navigator.clipboard.writeText === 'function') {
          navigator.clipboard.writeText(String(text)).catch(function () {})
          return true
        }
      } catch (error) {
        // 剪贴板不可用：交给调用方提示手动复制
      }
      return false
    }

    function fillComposer(text) {
      const value = String(text || '')
      if (composerInput && typeof composerInput.setDraft === 'function') {
        try {
          composerInput.setDraft(value)
          return 'composer'
        } catch (error) {
          // 接口在但写失败：退回复制
        }
      }
      return copyText(value) ? 'copy' : 'failed'
    }

    function fillNotice(result) {
      if (result === 'composer') return '已填入输入框，按 Enter 发送。'
      if (result === 'copy') return '这个界面没有输入框接口，内容已复制到剪贴板。'
      return '没有输入框接口，也没能写进剪贴板；请手动复制。'
    }

    let uiWorkspaceService = null
    let workspacesService = null

    function normalizeWorkspacePath(value) {
      return String(value || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
    }

    function matchWorkspaceId(snapshot, root) {
      if (!snapshot || !root) return undefined
      const target = normalizeWorkspacePath(root)
      const match = (snapshot.items || []).find(function (item) {
        return normalizeWorkspacePath(item && item.path) === target
      })
      return match ? match.workspaceId : undefined
    }

    function workspaceIdForPath(root) {
      if (!workspacesService || !workspacesService.list
        || typeof workspacesService.list.getSnapshot !== 'function' || !root) {
        return undefined
      }
      try {
        return matchWorkspaceId(workspacesService.list.getSnapshot(), root)
      } catch (error) {
        return undefined
      }
    }

    function startAgentSession(instruction, root) {
      const service = uiWorkspaceService
      const workspaceId = workspaceIdForPath(root)
      if (service && typeof service.startSession === 'function') {
        if (root && !workspaceId) {
          return copyText(instruction) ? 'copy-no-workspace' : 'failed-no-workspace'
        }
        try {
          service.startSession(workspaceId, {
            prompt: String(instruction || ''),
            whenDraftExists: 'replace',
          })
          return 'session'
        } catch (error) {
          return copyText(instruction) ? 'copy' : 'failed'
        }
      }
      return copyText(instruction) ? 'copy' : 'failed'
    }

    function openAgentSession(sessionId) {
      const service = uiWorkspaceService
      if (!sessionId || !service || typeof service.openSession !== 'function') return false
      try {
        service.openSession(sessionId)
        return true
      } catch (error) {
        return false
      }
    }

    const AGENT_SESSION_PENDING_LABEL = { approval: '等待审批', question: '等待回答', other: '等待输入' }

    function agentSessionText(item) {
      const id = asText(item && item.agentSessionId)
      if (!id) return ''
      if (item.agentSessionError) {
        return '会话状态不可读：' + asText(item.agentSessionError).slice(0, 80)
      }
      const state = item.agentSession
      if (!state || typeof state !== 'object') return '会话状态未读取'
      if (state.active === false) return '会话未加载'
      const parts = [state.running ? '会话运行中' : '会话空闲']
      const pending = Array.isArray(state.pendingInput) ? state.pendingInput : []
      if (pending.length) {
        parts.push('待人工处理：' + pending.map(function (value) {
          return AGENT_SESSION_PENDING_LABEL[value] || asText(value) || '输入'
        }).join('、'))
      }
      return parts.join(' · ')
    }

    function monitorSessionLabel(item) {
      const id = asText(item && item.agentSessionId)
      if (!id) return '尚未关联会话'
      if (item.agentSessionError) {
        return 'Agent 会话状态不可读：' + asText(item.agentSessionError).slice(0, 80)
      }
      const state = item.agentSession
      if (!state || typeof state !== 'object') return 'Agent 会话状态未读取'
      const pending = Array.isArray(state.pendingInput) ? state.pendingInput : []
      const pendingText = pending.length
        ? '等待人工处理：' + pending.map(function (value) {
          return AGENT_SESSION_PENDING_LABEL[value] || asText(value) || '输入'
        }).join('、')
        : ''
      if (state.running === true) {
        return 'Agent 会话活跃' + (pendingText ? ' · ' + pendingText : '')
      }
      if (state.active === false) {
        return 'Agent 会话未加载' + (pendingText ? ' · ' + pendingText : '')
      }
      if (pendingText) return 'Agent 会话' + pendingText
      return 'Agent 会话空闲'
    }

    function agentSessionNotice(result) {
      if (result === 'session') return '已新建对话 Session，完整指令已填入输入框；检查后按 Enter 发送。'
      if (result === 'copy-no-workspace') {
        return '没有找到该目录的工作区，完整指令已复制；先在侧栏打开该目录为工作区，再新建会话粘贴。'
      }
      if (result === 'failed-no-workspace') {
        return '没有找到该目录的工作区，也没能写入剪贴板；请先打开该目录为工作区，再手动复制下方指令。'
      }
      if (result === 'copy') return '这个宿主没有可用的新建会话接口，完整指令已复制到剪贴板；请新开会话粘贴。'
      return '没能新建会话，也没能写入剪贴板；请展开下方指令手动复制。'
    }

    function buildAgentInstruction(task, dir) {
      return [
        '# 执行受控实验',
        '',
        dir ? '执行包：`' + dir + '`' : '',
        '由你（Agent）执行这个执行包里的任务；用户只负责把这条指令发给你。',
        '',
        String(task || '').trim(),
      ].join('\n').trim()
    }

    // ---- 探索实验 --------------------------------------------------------------

    function sampleCompactTitle(value) {
      return shortLabel(asText(value).replace(/\s+/g, ' ').trim(), 32)
    }

    function SampleChecks(props) {
      const [query, setQuery] = React.useState('')
      const [purpose, setPurpose] = React.useState('')
      const [detail, setDetail] = React.useState(null)
      const [detailBusy, setDetailBusy] = React.useState('')
      const [detailError, setDetailError] = React.useState('')
      const detailGeneration = React.useMemo(function () { return { seq: 0 } }, [])
      const selected = Array.isArray(props.selected) ? props.selected : []
      const usable = (props.items || []).filter(function (item) {
        return canUseSample(item, props.loop)
      })
      const loopKey = props.loop && props.loop.id
      const purposes = Array.from(new Set(usable.map(function (item) {
        return asText(item.purpose)
      }).filter(Boolean)))
      const items = (props.items || []).filter(function (item) {
        if (!canUseSample(item, props.loop)) return false
        if (purpose && asText(item.purpose) !== purpose) return false
        const text = query.trim().toLowerCase()
        if (!text) return true
        return (asText(item.id) + ' ' + asText(item.title)).toLowerCase().indexOf(text) >= 0
      })
      const pager = usePager(items, 6)
      const selectedRows = usable.filter(function (item) { return selected.indexOf(item.id) >= 0 })
      const regressionOnly = selectedRows.length && selectedRows.every(function (item) {
        return asText(item.purpose) === 'regression'
      })
      const activeDetail = detail && usable.some(function (item) { return item.id === detail.id })
        ? detail : null
      const detailItem = activeDetail ? usable.find(function (item) { return item.id === activeDetail.id }) : null
      const activeBusy = detailBusy && usable.some(function (item) { return asText(item.id) === asText(detailBusy) })
        ? detailBusy : ''

      // 算法切换后，旧算法下的样本详情不再适用；同时作废未完成的读取。
      React.useEffect(function () {
        detailGeneration.seq += 1
        setDetail(null)
        setDetailBusy('')
        setDetailError('')
      }, [loopKey])

      function closeSample() {
        detailGeneration.seq += 1
        setDetail(null)
        setDetailBusy('')
        setDetailError('')
      }

      function openSample(id) {
        const generation = detailGeneration.seq + 1
        detailGeneration.seq = generation
        setDetail(null)
        setDetailBusy(id)
        setDetailError('')
        if (typeof props.prep !== 'function') {
          setDetailBusy('')
          setDetailError('当前页面没有样本详情读取接口，无法查看样本 ' + id + '。')
          return
        }
        Promise.resolve().then(function () {
          return props.prep('read', { kind: 'sample', id: id })
        }).then(function (data) {
          if (detailGeneration.seq !== generation) return
          if (!data || data.ok === false) throw new Error(errorText(data, '样本读取失败'))
          if (!data.sample || asText(data.sample.id) !== asText(id)) {
            throw new Error('样本读取结果与所选编号不一致')
          }
          setDetail(data.sample)
        }).catch(function (failure) {
          if (detailGeneration.seq !== generation) return
          setDetail(null)
          setDetailError('样本 ' + id + ' 的详情读取失败：' + String((failure && failure.message) || failure))
        }).finally(function () {
          if (detailGeneration.seq !== generation) return
          setDetailBusy('')
        })
      }

      return h('div', null,
        h('div', { className: 'rsi-row' },
          h('input', {
            className: 'rsi-input', style: { flex: '1 1 220px' },
            placeholder: '搜索样本编号或标题', value: query, 'aria-label': '搜索样本',
            onChange: function (event) { setQuery(event.target.value) },
          }),
          h('select', {
            className: 'rsi-select', value: purpose, 'aria-label': '按样本用途筛选',
            onChange: function (event) { setPurpose(event.target.value) },
          }, h('option', { value: '' }, '全部用途'), purposes.map(function (value) {
            return h('option', { key: value, value: value }, purposeLabel(value))
          }))),
        h('div', { className: 'rsi-row', style: { marginTop: '6px' } },
          h('span', { className: 'rsi-meta', role: 'status' },
            selected.length
              ? '已选 ' + String(selected.length) + ' 条'
                + (regressionOnly ? '（均为已启用的回归样本）' : '')
              : '还没有选样本'),
          selected.length ? h('button', {
            className: 'rsi-btn rsi-btn-sm', type: 'button',
            onClick: function () { props.onChange([]) },
          }, '清空已选') : null),
        regressionOnly ? h('p', { className: 'rsi-hint' },
          '回归样本可用于 GEPA 搜索，但它们是已启用的回归任务，不代表独立正式验证；可在下方改选，或换用评估样本或开发样本。') : null,
        h('p', { className: 'rsi-hint' },
          props.loop && Array.isArray(props.loop.fixedRoles) && props.loop.fixedRoles.length
            ? '此算法只从训练样本里取固定训练集：候选、退休、测试、封存与回归用途不会列在可选项中。'
            : '测试和封存用途的样本不会列在搜索可选项中；候选和已退休样本也不会列出。只有已启用的样本可选。'),
        h('p', { className: 'rsi-hint' },
          '列表只显示编号、短标题和用途/状态；点「查看详情」核对来源、类型、适用对象、版本、路径与完整输入预览。'),
        h('div', { className: 'rsi-checks', style: { marginTop: '6px' } },
          pager.items.length ? pager.items.map(function (item) {
            const checked = selected.indexOf(item.id) >= 0
            const viewing = Boolean(activeDetail && activeDetail.id === item.id)
            const loading = asText(activeBusy) === asText(item.id)
            return h('div', { className: 'rsi-sample-row', key: item.id, 'data-sample-row': item.id },
              h('label', { className: 'rsi-check rsi-sample-check' },
                h('input', {
                  type: 'checkbox', checked: checked,
                  'aria-label': '选择样本 ' + item.id,
                  onChange: function (event) {
                    const want = event && event.target && typeof event.target.checked === 'boolean'
                      ? event.target.checked : !checked
                    const next = selected.slice()
                    const index = next.indexOf(item.id)
                    if (want && index < 0) next.push(item.id)
                    else if (!want && index >= 0) next.splice(index, 1)
                    props.onChange(next)
                  },
                }),
                h('span', { className: 'rsi-sample-main' },
                  h('span', { className: 'rsi-sample-line', title: item.title || undefined },
                    h('strong', null, item.id),
                    item.title ? ' · ' + sampleCompactTitle(item.title) : ''),
                  h('span', { className: 'rsi-meta' },
                    purposeLabel(item.purpose) + ' · ' + statusLabel(item.status)))),
              h('button', {
                className: 'rsi-btn rsi-btn-sm', type: 'button',
                'aria-label': (viewing ? '收起样本详情 ' : '查看样本详情 ') + item.id,
                'aria-expanded': viewing,
                disabled: loading,
                onClick: function () { if (viewing) closeSample(); else openSample(item.id) },
              }, loading ? '读取中…' : viewing ? '收起详情' : '查看详情'))
          }) : h('span', { className: 'rsi-hint' }, query || purpose
            ? '当前筛选没有匹配的可选样本；候选、退休、测试或封存样本不会列出，只有已启用的适用样本可选。'
            : '没有可用样本；候选、退休、测试或封存样本不会列出，只有已启用的适用样本可选。')),
        h(Paginator, { page: pager.page, pages: pager.pages, total: pager.total, setPage: pager.setPage }),
        activeDetail ? h('div', {
          className: 'rsi-card rsi-sample-detail', style: { marginTop: '8px', marginBottom: '4px' },
          'data-sample-detail': activeDetail.id, 'aria-label': '样本详情 ' + activeDetail.id,
        },
          h('div', { className: 'rsi-between' },
            h('h4', { className: 'rsi-h4', style: { margin: '0' } }, '样本 ' + activeDetail.id),
            h('button', {
              className: 'rsi-btn rsi-btn-sm', type: 'button',
              'aria-label': '关闭样本详情 ' + activeDetail.id, onClick: closeSample,
            }, '关闭')),
          h('dl', { className: 'rsi-kv', style: { marginTop: '8px' } },
            h('dt', null, '样本 ID'), h('dd', null, asText(activeDetail.id)),
            h('dt', null, '来源'), h('dd', null,
              activeDetail.source && typeof activeDetail.source === 'object'
                ? JSON.stringify(activeDetail.source) : dash(activeDetail.source)),
            h('dt', null, '类型'), h('dd', null, objectTypeLabel(activeDetail.objectType)),
            h('dt', null, '用途/状态'), h('dd', null,
              purposeLabel(activeDetail.purpose) + ' / ' + statusLabel(activeDetail.status)),
            h('dt', null, '适用对象'), h('dd', null, objectTypeUse(activeDetail.objectType)),
            h('dt', null, '版本'), h('dd', null, dash(activeDetail.version)),
            h('dt', null, '路径'), h('dd', null, dash(activeDetail.path || (detailItem && detailItem.path))),
            h('dt', null, '输入预览'), h('dd', null,
              h('pre', { className: 'rsi-pre' }, JSON.stringify(activeDetail.input || {}, null, 2))),
            h('dt', null, '期望字段'), h('dd', null,
              (Array.isArray(activeDetail.expectedKeys) ? activeDetail.expectedKeys : []).join('、') || '未记录')),
          h('p', { className: 'rsi-hint' },
            '详情只预览输入和期望字段名，不展示答案、评分 rubric 或其受保护内容。'))
          : activeBusy ? h('p', { className: 'rsi-hint', role: 'status', 'aria-label': '样本详情读取中' },
            '正在读取样本 ' + activeBusy + ' 的详情…')
            : detailError ? h(ErrorBox, { message: detailError }) : null)
    }

    function defaultDraft(boot, initial) {
      const base = defaultRecipeDraft(boot)
      return Object.assign(base, initial && typeof initial === 'object' ? initial : {})
    }

    // 新手的空白表单也需要一条能走通的默认路径。只推荐已启用、非封存用途的
    // 少量样本，并明确写成“推荐”，用户可以改选或清空。审批/归因带入的草稿
    // 不调用这里，仍由用户确认样本。
    function recommendedEvalSamples(boot, limit) {
      const allowed = ((boot || {}).samples || []).filter(function (item) {
        return item && item.status === 'active'
          && ['test', 'holdout', 'retired'].indexOf(asText(item.purpose)) < 0
      })
      const preferred = allowed.filter(function (item) {
        return ['eval', 'evaluation', 'dev', 'regression'].indexOf(asText(item.purpose)) >= 0
      })
      return preferred.slice(0, limit || 3).map(function (item) { return item.id })
    }

    function applyRecommendedDraft(boot, draft) {
      const source = boot || {}
      const next = Object.assign({}, draft || defaultRecipeDraft(source))
      if (next.target && !(next.scopeRegions || []).length) {
        next.scopeRegions = (source.regions || []).filter(function (item) {
          return item.targetKind === next.target
        }).map(function (item) { return item.id })
        next.component = next.scopeRegions[0] || ''
      }
      const selected = (next.samples || {}).eval || []
      if (next.loop === 'gepa' && !selected.length) {
        const recommended = recommendedEvalSamples(source, 3)
        if (recommended.length) next.samples = Object.assign({}, next.samples || {}, { eval: recommended })
      }
      return next
    }

    function SearchCandidates(props) {
      const [selected, setSelected] = React.useState('')
      const [candidate, setCandidate] = React.useState(null)
      const [task, setTask] = React.useState(null)
      const [error, setError] = React.useState('')
      const [busy, setBusy] = React.useState(false)
      const searches = props.searches || []
      React.useEffect(function () {
        const origin = props.initialSource
        if (!origin || !origin.search_event_id) return
        setSelected(origin.search_event_id)
        const originalSearch = searches.find(function (item) { return item.eventId === origin.search_event_id })
        const original = originalSearch && (originalSearch.candidateRows || []).find(function (item) {
          return item.run_id === origin.run_id && item.candidate_id === origin.candidate_id && item.text_digest === origin.text_digest
        })
        if (original) act('candidate-read', original, originalSearch)
      }, [props.initialSource])
      React.useEffect(function () {
        if (!props.initialSource || !candidate) return
        const section = document.querySelector('[aria-label="candidate"]')
        if (section) section.scrollIntoView({ block: 'start' })
      }, [candidate])
      const search = searches.find(function (s) { return s.eventId === selected })
      function act(action, item, selectedSearch) {
        const context = selectedSearch || search
        setCandidate(null); setTask(null); setBusy(true); setError('')
        props.prep(action, { experimentId: context.experimentId, runId: item.run_id,
          candidateId: item.candidate_id, searchEventId: context.eventId, textDigest: item.text_digest }).then(function (data) {
          if (!data || data.ok === false) throw new Error(errorText(data, '候选读取失败'))
          if (action === 'candidate-proposal') { setTask(data); if (props.onRefresh) props.onRefresh() }
          else setCandidate(data)
        }).catch(function (e) { setError(String(e.message || e)) }).finally(function () { setBusy(false) })
      }
      if (!search) return h('ul', { className: 'rsi-list' }, searches.map(function (item) {
        return h('li', { key: item.eventId },
          h('div', { className: 'rsi-inline' },
            h('strong', null, traceTitle(item)),
            h('button', { className: 'rsi-btn rsi-btn-sm', onClick: function () { setSelected(item.eventId); setCandidate(null); setTask(null) } }, '查看候选')))
      }))
      return h('section', { 'aria-label': 'candidate' },
        h('button', { className: 'rsi-btn', disabled: busy, onClick: function () { setSelected(''); setCandidate(null); setTask(null) } }, '返回搜索列表'),
        h('h4', null, traceTitle(search)),
        h('p', { className: 'rsi-hint' }, '算法搜索评分不等于正式提案验证结果。生成提案会创建 Agent 修改任务。'),
        (search.candidateRows || []).map(function (item) {
          return h('div', { className: 'rsi-card', key: item.run_id + '/' + item.candidate_id },
            h('strong', null, item.candidate_id),
            h('p', { className: 'rsi-meta' }, item.run_id + ' · 搜索评分：' + (item.mean_score === null || item.mean_score === undefined ? '未知' : item.mean_score)),
            h('div', { className: 'rsi-row' },
              h('button', { className: 'rsi-btn rsi-btn-sm', disabled: busy || !item.text_digest, onClick: function () { act('candidate-read', item) } }, '查看修改'),
              h('button', { className: 'rsi-btn rsi-btn-sm rsi-primary', disabled: busy || !item.text_digest, onClick: function () { act('candidate-proposal', item) } }, '生成提案'),
              (item.linkedProposals || []).map(function (p) { return h('button', { className: 'rsi-btn rsi-btn-sm', key: p.id, onClick: function () { props.onOpenProposal(p.id) } }, '查看已关联提案：' + (p.summary || p.id)) })))
        }),
        candidate ? h('section', { className: 'rsi-card', 'aria-label': 'candidate-diff' },
          h('p', { className: 'rsi-hint' },
            '算法：' + ((candidate.algorithm || {}).id || '未知')),
          h(CandidateChanges, { data: candidate })) : null,
        task ? h(AgentAction, { instruction: task.instruction, root: props.root }) : null,
        error ? h(ErrorBox, { message: error }) : null)
    }

    function CandidateSource(props) {
      const [data, setData] = React.useState(null)
      const [error, setError] = React.useState('')
      const origin = props.item.source || {}
      React.useEffect(function () {
        if (!origin.candidate_id) return undefined
        let alive = true
        props.prep('proposal-candidate', { proposalId: props.item.proposalId }).then(function (result) {
          if (!result || result.ok === false) throw new Error(errorText(result, '来源无法核对'))
          if (alive) setData(result)
        }).catch(function (e) { if (alive) setError(String(e.message || e)) })
        return function () { alive = false }
      }, [props.item.proposalId])
      if (!origin.candidate_id) return h('p', { className: 'rsi-hint' }, origin.kind === 'attribution'
        ? '来源：归因建议，没有关联 candidate。' : '没有关联 candidate；验证输入仍由固定补丁产生。')
      return h('section', { className: 'rsi-card' }, h('h3', { className: 'rsi-h3' }, '候选来源'),
        h('p', null, origin.candidate_id + ' · ' + origin.experiment_id + ' · ' + origin.run_id),
        h('button', { className: 'rsi-btn', onClick: function () { props.onOpenCandidate(origin) } }, '查看原始搜索候选'),
        data ? h('div', null,
          h('p', { className: 'rsi-hint' }, '算法：' + ((data.algorithm || {}).id || '未知') + ' · 搜索评分：' + (data.searchScore === null || data.searchScore === undefined ? '未知' : data.searchScore) + '。此分数不代表正式验证结果。'),
          data.warning ? h(ErrorBox, { message: data.warning }) : null,
          data.content || data.diffs
            ? h(CandidateChanges, { data: Object.assign({ candidateId: origin.candidate_id }, data) })
            : h('details', { className: 'rsi-fold' }, h('summary', null, '原文与来源哈希'),
              h('p', { className: 'rsi-meta' }, origin.text_digest || '哈希未记录'),
              h('pre', { className: 'rsi-code' }, data.text === null ? '原始正文不可用，未用其他候选代替。' : data.text))) : null,
        error ? h(ErrorBox, { message: error }) : null)
    }

    function AlgorithmGuide(props) {
      const boot = props.boot || {}
      const rows = loopGuideRows(boot)
      const currentId = asText(props.currentLoop)
      return h('details', { className: 'rsi-card', 'data-guide': 'algorithm-guide' },
        h('summary', null, '算法对照与 GEPA 示例（含基线与逐条规则留一审计）'),
        h('p', { className: 'rsi-hint' },
          '下表从当前算法注册表读取，列出全部 ' + String(rows.length)
          + ' 个算法。搜索算法用于产生新候选；基线对照和 LOO 是只拿读数或审计的辅助循环。'),
        rows.length ? h('div', { className: 'rsi-guide-wrap' },
          h('table', { className: 'rsi-table rsi-guide-table', 'aria-label': '全部注册算法对照表' },
            h('colgroup', null,
              h('col', { style: { width: '17%' } }),
              h('col', { style: { width: '18%' } }),
              h('col', { style: { width: '21%' } }),
              h('col', { style: { width: '17%' } }),
              h('col', { style: { width: '18%' } }),
              h('col', { style: { width: '9%' } })),
            h('thead', null, h('tr', null,
              h('th', { scope: 'col' }, '算法'),
              h('th', { scope: 'col' }, '适合什么任务'),
              h('th', { scope: 'col' }, '如何产生候选'),
              h('th', { scope: 'col' }, '所需样本'),
              h('th', { scope: 'col' }, '循环自身何时停'),
              h('th', { scope: 'col' }, '多文件'))),
            h('tbody', null, rows.map(function (row) {
              return h('tr', { key: row.id, 'data-loop': row.id },
                h('td', null,
                  h('strong', null, row.label),
                  h('div', { className: 'rsi-meta' },
                    h('code', null, row.id),
                    ' · ' + row.kind,
                    row.id === currentId ? h('span', { className: 'rsi-tag' }, '当前') : null)),
                h('td', null, row.when),
                h('td', null, row.how),
                h('td', null, row.sample),
                h('td', null, row.stop),
                h('td', null, row.multi))
            })))) : h('p', { className: 'rsi-hint' }, '当前注册表没有可对比的算法。'),
        h('p', { className: 'rsi-hint' },
          '「所需样本」来自算法注册表。普通搜索还要有评估读数：准备流程接受评估样本或开发样本至少一类；当前新建实验表单会单独要求勾选「评估样本」，所以 ReAPO 和 RRSI 除训练样本外还要选评估样本，SkillOpt 除训练与开发样本外也要选评估样本。'),
        h('p', { className: 'rsi-hint' },
          '表里的停止条件只描述循环自身。本次实验仍受目标分数、各项预算与人工停止控制；评估读数是搜索分，不等于独立正式验证。'),
        h('h4', { className: 'rsi-h4' }, '基线与 LOO：不是普通搜索算法'),
        h('p', { className: 'rsi-text' },
          '上方「搜索算法」下拉只列出搜索循环，主实验也必须是搜索循环；基线对照（baseline）和逐条规则留一审计（LOO）不会出现在那里。'),
        h('p', { className: 'rsi-text' },
          '基线对照（baseline）只评当前版本 C0，不产生新候选。在普通搜索的算法设置里勾选「加一条未改动基线对照臂（control）」，会让同一组评估样本也给出未改动版本的读数。它会增加评估消耗。'),
        h('p', { className: 'rsi-text' },
          'LOO（逐条规则留一审计）用于怀疑某条规则无用、拖慢或误导时：逐条比较保留规则与去掉规则的版本，指出哪些内容可能值得精简，不生成新改法。它不是普通搜索的主算法，本页不提供 LOO 的启动入口。'),
        h('h4', { className: 'rsi-h4' }, 'GEPA 示例：失败反馈怎样留下各有长处的候选'),
        h('p', { className: 'rsi-hint' },
          '下面是说明用法的示例。S1、S2、S3 和分数不是本次运行的结果，也不是真实评分。'),
        h('ol', { className: 'rsi-list' },
          h('li', null,
            h('strong', null, '1. 先看同样的失败样本。'),
            ' 假设只选 3 条评估样本 S1、S2、S3，初始版本 C0 的得分分别是 0、1、0。S1 失败是因为路由到了错误知识，S3 失败是因为缺少根因证据。'),
          h('li', null,
            h('strong', null, '2. 按失败反馈分别改。'),
            ' 反思 S1 的反馈，得到改路由提示的候选 C1；反思 S3 的反馈，得到补充根因证据要求的候选 C2。每个候选都在同一组 S1、S2、S3 上重新评估，不能只拿它擅长的样本算分。'),
          h('li', null,
            h('strong', null, '3. 保留各有长处的版本。'),
            ' 假如 C1 提高了 S1 且其他样本不降，它就成为 S1 上表现最好的保留候选；C2 改善 S3，也同样留下。两个版本各有所长，没有谁能全面替代谁。若某个候选在每条样本上都不比另一个好、且至少一条更差，就被全面压过并淘汰。GEPA 默认保留这些没有被全面压过的候选（帕累托保留，Pareto），而不是只留一个平均分最高的版本。'),
          h('li', null,
            h('strong', null, '4. 从还没反思过的保留候选继续。'),
            ' 下一轮挑选一个尚未反思的保留候选，继续看它失败样本上的反馈并生成改法，直到预算用完、所有评估样本达到满分且没有成本退化、候选数达到上限，或没有还可反思的保留候选。')),
        h('p', { className: 'rsi-hint' },
          '最后留下的候选只有搜索读数；正式验证要在独立流程重跑，探索分不能替代它。'))
    }

    function ExplorePanel(props) {
      const boot = props.boot || null
      const [internalView, setInternalView] = React.useState('new')
      const view = props.externalNavigation && typeof props.view === 'string'
        ? props.view : internalView
      const setView = props.externalNavigation && typeof props.onViewChange === 'function'
        ? props.onViewChange : setInternalView
      const [draft, setDraft] = React.useState(function () {
        return props.initialDraft
          ? defaultDraft(boot, props.initialDraft)
          : applyRecommendedDraft(boot, defaultDraft(boot))
      })
      const [draftBooted, setDraftBooted] = React.useState(Boolean(boot) || Boolean(props.initialDraft))
      const [seedFiles, setSeedFiles] = React.useState([])
      const [seedFilesReady, setSeedFilesReady] = React.useState(false)
      const [scopePreview, setScopePreview] = React.useState(null)
      const [scopePreviewError, setScopePreviewError] = React.useState('')
      const [scopePreviewLoading, setScopePreviewLoading] = React.useState(false)
      const [seedFile, setSeedFile] = React.useState('')
      const [seedBusy, setSeedBusy] = React.useState(false)
      const [budgetUnit, setBudgetUnit] = React.useState('minutes')
      const [effective, setEffective] = React.useState(null)
      const [effectiveError, setEffectiveError] = React.useState('')
      const [busy, setBusy] = React.useState(false)
      const submitGuards = React.useMemo(function () {
        return { generate: false, start: false, retry: false }
      }, [])
      const [generated, setGenerated] = React.useState(null)
      const [runMode, setRunMode] = React.useState('assisted')
      const [error, setError] = React.useState('')
      const [notice, setNotice] = React.useState('')
      const [changeNotice, setChangeNotice] = React.useState(null)
      const [launchIssue, setLaunchIssue] = React.useState(null)
      const preps = Array.isArray(props.preps) ? props.preps : []

      React.useEffect(function () {
        if (props.initialDraft) {
          setDraft(defaultDraft(boot, props.initialDraft))
          setDraftBooted(true)
          setView('new')
          if (props.initialPackage) {
            setGenerated({
              id: props.initialPackage.id,
              traceName: props.initialPackage.traceName
                || (props.initialPackage.manifest || {}).traceName,
              dir: props.initialPackage.dir,
              instruction: buildAgentInstruction(props.initialPackage.task, props.initialPackage.dir),
              restored: true,
              version: props.initialPackage.version || null,
            })
          }
          if (props.onConsumeRestore) props.onConsumeRestore()
        }
      }, [props.initialDraft])
      React.useEffect(function () {
        if (!boot || draftBooted) return
        setDraft(applyRecommendedDraft(boot, defaultDraft(boot)))
        setDraftBooted(true)
      }, [boot, draftBooted])
      const scopeKey = JSON.stringify([
        draft && draft.target, draft && draft.scopeRegions,
        draft && draft.scopeInclude, draft && draft.scopeExclude,
      ])
      React.useEffect(function () {
        if (!boot || !draft || !(draft.scopeRegions || []).length) {
          setScopePreview(null)
          setScopePreviewError('')
          setScopePreviewLoading(false)
          return undefined
        }
        let alive = true
        setScopePreview(null)
        setScopePreviewError('')
        setScopePreviewLoading(true)
        props.prep('scope-preview', { draft: draft }).then(function (data) {
          if (!alive) return
          if (!data || data.ok === false) {
            setScopePreview(null)
            setScopePreviewError(errorText(data, '无法预览所选范围的文件'))
            setScopePreviewLoading(false)
            return
          }
          setScopePreview(data)
          setScopePreviewLoading(false)
        }).catch(function (failure) {
          if (!alive) return
          setScopePreview(null)
          setScopePreviewError(String(failure.message || failure))
          setScopePreviewLoading(false)
        })
        return function () { alive = false }
      }, [boot, scopeKey])
      React.useEffect(function () {
        if (!boot || !draft || !draft.loop) return undefined
        let alive = true
        setEffectiveError('')
        setSeedFilesReady(false)
        // 种子文件与本次实际参数合成一次调用。
        props.prep('explore-state', { draft: Object.assign({}, draft, { override: {} }) }).then(function (data) {
          if (!alive) return
          if (!data || data.ok === false) {
            setEffectiveError(errorText(data, '读取实际参数失败'))
            return
          }
          setSeedFiles(data.seedFiles || [])
          setSeedFilesReady(true)
          const effective = data.effective || null
          if (effective && effective.ok === false) setEffectiveError(errorText(effective))
          else setEffective(effective)
        }).catch(function (failure) {
          if (alive) setEffectiveError(String(failure.message || failure))
        })
        return function () { alive = false }
      }, [boot, draft && draft.target, draft && draft.component, draft && draft.loop,
        draft && draft.recipe, draft && draft.control])

      function update(key, value) {
        clearDraftError()
        setDraft(function (current) {
          const next = Object.assign({}, current, { [key]: value })
          if (current.attribution && (key === 'target' || key === 'component')
            && value !== current[key]) next.seed = {}
          return next
        })
      }

      // 草稿变了，上一次生成或启动留下的错误就不再适用于当前选择。
      // launchIssue 是已保存执行包的恢复入口，保留到重试成功或下一次提交；
      // 它与这条可清除的临时错误是两回事。
      function clearDraftError() {
        setError('')
      }

      function updateSample(role, ids) {
        clearDraftError()
        setDraft(function (current) {
          const samples = Object.assign({}, current.samples || {})
          samples[role] = ids
          return Object.assign({}, current, { samples: samples })
        })
      }

      function updateOverride(kind, key, value) {
        clearDraftError()
        setDraft(function (current) {
          const override = Object.assign({}, current.override || {})
          const table = Object.assign({}, override[kind] || {})
          if (value === '' || value === null) delete table[key]
          else table[key] = value
          if (kind === 'params' && key === 'seed') delete override.seed
          override[kind] = table
          return Object.assign({}, current, { override: override })
        })
      }

      function useSeedFile() {
        if (!seedFile) return
        setSeedBusy(true)
        setError('')
        props.prep('seed-slice', { path: seedFile, target: draft.target, component: draft.component })
          .then(function (data) {
            if (!data || data.ok === false) throw new Error(errorText(data, '读取失败'))
            setDraft(function (current) {
              return Object.assign({}, current, {
                seed: { kind: 'file', path: seedFile, text: data.text },
                experimentName: current.experimentName || '',
              })
            })
            clearDraftError()
            setNotice('已读取种子文件；可在下面继续编辑。')
          })
          .catch(function (failure) { setError(String(failure.message || failure)) })
          .finally(function () { setSeedBusy(false) })
      }

      function chooseLoop(value) {
        if (value === draft.loop) return
        const plan = loopChangePlan(boot, draft, value)
        if (!plan) return
        clearDraftError()
        setChangeNotice({ kind: 'algorithm', text: plan.notes.join(' ') })
        setEffective(null)
        setDraft(function (current) {
          return Object.assign({}, current, {
            loop: plan.loop, recipe: plan.recipe, algorithmKind: plan.algorithmKind,
            override: plan.override, samples: plan.samples,
          })
        })
      }

      function chooseRecipe(value) {
        if (value === draft.recipe) return
        clearDraftError()
        const edited = Boolean(draft.override && (
          Object.keys(draft.override.params || {}).length
          || Object.keys(draft.override.budget || {}).length))
        const nextLoop = value === '' ? draft.loop
          : (((boot.recipes || []).find(function (item) { return item.id === value }) || {}).loop || draft.loop)
        const notes = ['运行配方已从「' + recipeLabel(draft.recipe) + '」切为「' + recipeLabel(value) + '」。']
        if (nextLoop !== draft.loop) {
          notes.push('搜索算法随之从「' + loopLabel(draft.loop) + '」切为「' + loopLabel(nextLoop) + '」。')
        }
        notes.push(value
          ? '生效参数与预算将按新配方重新计算。'
          : '生效参数与预算将改用算法注册默认值；未选配方时会叠加全局策略。')
        if (edited) notes.push('已清空本次修改过的算法参数和预算覆盖。')
        setChangeNotice({ kind: 'algorithm', text: notes.join(' ') })
        setEffective(null)
        setDraft(function (current) {
          if (!value) return Object.assign({}, current, { recipe: '', override: {} })
          return Object.assign({}, current, {
            recipe: value, override: {}, loop: nextLoop, algorithmKind: 'loop',
          })
        })
      }

      function generate(startAfter) {
        if (submitGuards.generate) return
        const sampleCheck = sampleDraftCheck(boot, draft)
        if (sampleCheck.messages.length) {
          clearDraftError()
          return
        }
        submitGuards.generate = true
        setBusy(true)
        setError('')
        setLaunchIssue(null)
        setGenerated(null)
        props.prep('generate', { draft: draft }).then(function (data) {
          if (!data || data.ok === false) {
            setError(errorText(data, '生成失败'))
            return
          }
          const prepared = Object.assign({}, data, {
            instruction: buildAgentInstruction(data.task, data.dir),
            policyOnly: draft.algorithmKind === 'policy',
            adopted: data.recovered === true,
          })
          setGenerated(prepared)
          if (startAfter === true && !prepared.policyOnly) return startRun(prepared)
          setNotice((prepared.adopted
            ? '已接回此前保存的执行包：' : '执行包已生成：')
            + data.id + '（' + (data.traceName || data.id) + '）'
            + (prepared.adopted ? '；没有重复生成。' : ''))
          if (props.onRefresh) props.onRefresh()
        }).catch(function (failure) {
          setError(String(failure.message || failure))
        }).finally(function () { submitGuards.generate = false; setBusy(false) })
      }

      function startRun(prepared) {
        if (submitGuards.start) return
        const selected = prepared && prepared.id ? prepared : generated
        if (!selected || !selected.id) return
        submitGuards.start = true
        setBusy(true)
        setError('')
        setLaunchIssue(null)
        return props.prep('run-start', { prepId: selected.id, mode: runMode,
          maxSeconds: draft.maxSeconds, targetScore: draft.targetScore,
          approvals: [] }).then(function (data) {
          if (!data || data.ok === false) throw new Error(errorText(data, '启动失败'))
          const instruction = [
            '# 实验运行状态已建立',
            '任务卡中的 arms init 已由实验台执行。不要再次初始化。请从 arms next 开始。',
            '实验开始和普通执行动作已经授权；不要为了开始实验、执行某个 arm 或普通动作再次请求用户确认。',
            '持续调用 next、执行动作并 apply，直到算法停止、预算耗尽、用户停止或执行失败。不要在一个候选完成后结束。每次动作前重新读取状态；暂停时禁止执行。结束时调用 arms result 登记结果。',
            '长时间执行单个评估动作时可调用 experiment arms heartbeat --state <state> 刷新心跳；该命令不改变实验状态。',
            '多文件候选动作会携带 files（路径到完整文本）；evaluate 按完整快照评测，reflect 必须回写完整 files 映射，不能只回填单文件或差异。',
            '算法自身返回 population、perfect_score、no_unreflected_pareto、worker_calls_budget、tokens_budget 或 budget 时是合法终止：记录停止原因并结束，不要为了消耗剩余预算自动重启。',
            '只有确实需要人做决策时才在对话中询问用户，例如已经找不到可继续的优化方案、需要决定是否停止；不要把普通动作或实验开始当作审批事项。',
            '', selected.instruction || '',
          ].join('\n')
          setGenerated(function (current) { return Object.assign({}, current, { instruction: instruction }) })
          const root = props.source && props.source.base
            ? props.source.base.replace(/[\\/]\.s2-replay[\\/].*$/, '') : ''
          const baseNotice = '实验运行状态已建立；可在「实验监控」查看。'
          if (runMode !== 'assisted') {
            setNotice(baseNotice)
            if (props.onRefresh) props.onRefresh()
            if (props.onOpenMonitor) props.onOpenMonitor(selected.id)
            return null
          }
          return props.prep('run-session', {
            prepId: selected.id, instruction: instruction,
          }).then(function (sessionData) {
            if (!sessionData || sessionData.ok === false) {
              const failure = new Error(errorText(sessionData, '自动创建实验会话失败'))
              failure.code = sessionData && sessionData.error && sessionData.error.code
              failure.details = sessionData && sessionData.error && sessionData.error.details
              throw failure
            }
            setNotice(baseNotice + ' 已创建 Agent 会话并提交运行指令，可在实验监控查看会话状态。')
            setLaunchIssue(null)
            if (props.onOpenMonitor) props.onOpenMonitor(selected.id)
          }).catch(function (failure) {
            if (failure && failure.code === 'E_NO_SESSION') {
              const launched = startAgentSession(instruction, root)
              setNotice(baseNotice + ' ' + agentSessionNotice(launched))
              if (props.onOpenMonitor) props.onOpenMonitor(selected.id)
              return
            }
            const code = (failure && failure.code) || ''
            const stage = code === 'E_SESSION_PROMPT' ? 'prompt'
              : code === 'E_SESSION_BIND' ? 'bind'
                : code === 'E_SESSION_CREATE' ? 'create' : 'session'
            setLaunchIssue({
              prepId: selected.id, stage: stage, code: code,
              sessionId: failure && failure.details && failure.details.sessionId,
              message: String((failure && failure.message) || failure),
              instruction: instruction, root: root,
            })
            setError('实验运行状态已建立，但'
              + (stage === 'prompt' ? '提交指令' : stage === 'bind' ? '保存会话关联' : '创建会话')
              + '失败：' + String((failure && failure.message) || failure))
          }).finally(function () {
            if (props.onRefresh) props.onRefresh()
          })
        }).catch(function (failure) {
          setLaunchIssue(function (current) {
            return current || {
              prepId: selected.id, stage: 'run-start',
              code: (failure && failure.code) || '',
              message: String((failure && failure.message) || failure),
              instruction: selected.instruction || '', root: '',
            }
          })
          setError(String(failure.message || failure))
        }).finally(function () { submitGuards.start = false; setBusy(false) })
      }

      function retryLaunch() {
        const issue = launchIssue
        if (!issue) return
        if (issue.stage === 'run-start') {
          if (submitGuards.retry) return
          submitGuards.retry = true
          setLaunchIssue(null)
          const pending = startRun(generated)
          if (pending && typeof pending.finally === 'function') {
            pending.finally(function () { submitGuards.retry = false })
          } else {
            submitGuards.retry = false
          }
          return pending
        }
        if (submitGuards.retry) return
        submitGuards.retry = true
        setBusy(true)
        setError('')
        const payload = {
          prepId: issue.prepId,
          instruction: issue.instruction || (generated && generated.instruction) || '',
        }
        if (issue.stage === 'prompt') {
          payload.sessionId = issue.sessionId
          payload.resume = 'prompt'
        } else if (issue.stage === 'bind') {
          payload.sessionId = issue.sessionId
          payload.resume = 'bind'
        }
        props.prep('run-session', payload).then(function (sessionData) {
          if (!sessionData || sessionData.ok === false) {
            const failure = new Error(errorText(sessionData, '恢复启动失败'))
            failure.code = sessionData && sessionData.error && sessionData.error.code
            failure.details = sessionData && sessionData.error && sessionData.error.details
            throw failure
          }
          setLaunchIssue(null)
          setNotice('已创建 Agent 会话并提交运行指令，可在实验监控查看会话状态。')
          if (props.onRefresh) props.onRefresh()
          if (props.onOpenMonitor) props.onOpenMonitor(issue.prepId)
        }).catch(function (failure) {
          if (failure && failure.code === 'E_NO_SESSION') {
            const launched = startAgentSession(payload.instruction, issue.root || '')
            setNotice(agentSessionNotice(launched))
            if (props.onOpenMonitor) props.onOpenMonitor(issue.prepId)
            return
          }
          const code = (failure && failure.code) || ''
          const stage = code === 'E_SESSION_PROMPT' ? 'prompt'
            : code === 'E_SESSION_BIND' ? 'bind'
              : code === 'E_SESSION_CREATE' ? 'create' : issue.stage
          setLaunchIssue(Object.assign({}, issue, {
            stage: stage, code: code,
            sessionId: (failure && failure.details && failure.details.sessionId) || issue.sessionId,
            message: String((failure && failure.message) || failure),
          }))
          setError('恢复启动失败：' + String((failure && failure.message) || failure))
        }).finally(function () { submitGuards.retry = false; setBusy(false) })
      }

      function restore(prepId) {
        setError('')
        props.prep('prep-load', { id: prepId }).then(function (data) {
          if (!data || data.ok === false) throw new Error(errorText(data, '恢复失败'))
          if (data.draft && data.draft.algorithmKind === 'policy') {
            setGenerated({
              id: data.package && data.package.id,
              traceName: (data.prep || {}).traceName,
              dir: data.package && data.package.dir,
              instruction: buildAgentInstruction((data.package || {}).task,
                (data.package || {}).dir),
              restored: true,
              policyOnly: true,
              version: data.package && data.package.version || null,
            })
            setView('new')
            setNotice('这是提案策略执行包；当前页面只显示它的指令，不再编辑策略参数。')
            return
          }
          setDraft(defaultDraft(boot, data.draft))
          setView('new')
          setGenerated({
            id: data.package && data.package.id, traceName: (data.prep || {}).traceName,
            dir: data.package && data.package.dir,
            instruction: buildAgentInstruction((data.package || {}).task,
              (data.package || {}).dir),
            restored: true,
            version: data.package && data.package.version || null,
          })
          setNotice('已恢复执行包 ' + prepId + '；检查后再生成或直接使用指令。')
        }).catch(function (failure) { setError(String(failure.message || failure)) })
      }

      if (!boot) {
        return h('div', null,
          props.bootError ? h(ErrorBox, { message: props.bootError }) : h('p', { className: 'rsi-loading' }, '正在读取算法与样本…'))
      }

      const roles = rolesForDraft(boot, draft)
      const sampleCheck = sampleDraftCheck(boot, draft)
      const sampleBlocked = sampleCheck.messages.length > 0
      const loops = searchLoopsForTarget(boot, draft.target)
      const allRecipes = searchRecipesForTarget(boot, draft.target)
      const recipes = allRecipes.filter(function (item) {
        return item.loop === draft.loop
      })
      const selectedRecipe = recipes.find(function (item) {
        return item.id === draft.recipe
      }) || null
      const currentLoop = (boot.loops || []).find(function (item) { return item.id === draft.loop }) || {}
      const loopHint = currentLoop.id
        ? [publicText(currentLoop.description, PUBLIC_LOOP_DESCRIPTION),
          currentLoop.supportsFiles ? '支持多文件联合修改' : '仅支持单文本候选']
          .filter(Boolean).join(' · ')
        : ''
      const recipeHint = selectedRecipe
        ? [
          selectedRecipe.description ? '用途：' + recipePublicDescription(selectedRecipe) : '',
          selectedRecipe.use_when ? '适用：' + recipePublicUseWhen(selectedRecipe) : '',
        ].filter(Boolean).join(' · ')
        : (draft.loop ? '未选择配方；算法注册默认叠加全局策略。' : '')
      const overrides = (draft && draft.override) || {}
      const params = Object.assign({}, effective && effective.params, overrides.params)
      const budget = Object.assign({}, effective && effective.budget, overrides.budget)
      const paramDetails = {}
      ;((effective && effective.paramDetail) || []).forEach(function (item) {
        if (item && item.key) paramDetails[item.key] = item
      })
      const budgetDetails = {}
      ;((effective && effective.budgetDetail) || []).forEach(function (item) {
        if (item && item.key) budgetDetails[item.key] = item
      })
      const attribution = draft && draft.attribution
      const allowedSeedFiles = (seedFiles || []).filter(function (item) { return item.allowed })
      let attributionSeedHint = ''
      if (attribution && seedFilesReady && !(draft.seed && draft.seed.text) && !seedBusy) {
        attributionSeedHint = allowedSeedFiles.length
          ? '初始版本可以留空，按固定 Git 基线自动建立 C0；也可以在高级设置中手动选择文件。'
          : '没有找到该区域可读取的初始版本；请检查 Git 基线，或在高级设置中手动填写初始版本。'
      }
      const allRegions = boot.regions || []
      const regionById = {}
      allRegions.forEach(function (item) { regionById[item.id] = item })
      const selectedRegions = orderedScopeIds(boot, draft)
      const scopeCategories = [
        { id: 'skills', label: '诊断技能', hint: '诊断流程、提示词与执行规范',
          rows: allRegions.filter(function (item) { return item.targetKind === 'skill' }) },
        { id: 'tooling', label: '工具脚本', hint: '当前登记源码获取工具与源码仓库登记表，不包含全部分析器',
          rows: allRegions.filter(function (item) { return item.targetKind === 'tooling' }) },
        { id: 'knowledge', label: '知识条目', hint: '知识案例与先验知识词条',
          rows: allRegions.filter(function (item) { return item.targetKind === 'knowledge' }) },
      ]
      function setScope(ids, explicitTarget) {
        clearDraftError()
        const unique = Array.from(new Set(ids))
        const ordered = allRegions.filter(function (item) {
          return unique.includes(item.id)
        }).map(function (item) { return item.id })
        const primary = regionById[ordered[0]] || null
        const nextTarget = explicitTarget || (primary ? primary.targetKind : (draft.target || 'skill'))
        const next = Object.assign({}, draft, {
          scopeRegions: ordered,
          component: ordered[0] || '',
          target: nextTarget,
          seed: {},
        })
        const previousLoop = next.loop
        const scopeNote = scopeChangeNotice(boot, draft, next)
        let plan = null
        if (nextTarget !== draft.target) {
          const allowedLoops = searchLoopsForTarget(boot, nextTarget)
          if (!allowedLoops.some(function (item) { return item.id === next.loop })) {
            const replacement = allowedLoops.find(function (item) { return item.id === 'gepa' })
              || allowedLoops[0] || null
            if (replacement && replacement.id !== next.loop) plan = loopChangePlan(boot, next, replacement.id)
          }
        }
        if (plan) {
          Object.assign(next, {
            loop: plan.loop, recipe: plan.recipe, algorithmKind: plan.algorithmKind,
            override: plan.override, samples: plan.samples,
          })
        }
        setDraft(next)
        if (next.target !== draft.target || next.component !== draft.component || next.loop !== draft.loop) {
          setEffective(null)
        }
        const planNote = plan
          ? '原搜索算法「' + loopLabel(previousLoop) + '」不支持新优化对象，已切为「'
            + loopLabel(plan.loop) + '」。' + (plan.notes.length > 1 ? ' ' + plan.notes.slice(1).join(' ') : '')
          : ''
        setChangeNotice(scopeNote || plan
          ? { kind: 'scope', text: [scopeNote, planNote].filter(Boolean).join(' ') }
          : null)
      }
      function toggleCategory(category, checked) {
        const ids = category.rows.map(function (item) { return item.id })
        setScope(checked ? selectedRegions.concat(ids) : selectedRegions.filter(function (id) {
          return !ids.includes(id)
        }))
      }
      function toggleScopeRegion(id, checked) {
        setScope(checked ? selectedRegions.concat([id]) : selectedRegions.filter(function (item) {
          return item !== id
        }))
      }
      function detachAttribution() {
        if (busy) return
        clearDraftError()
        setGenerated(null)
        setLaunchIssue(null)
        setChangeNotice(null)
        setNotice('已解除归因绑定，当前对象、范围、优化目标和初始版本已保留；之后生成的执行包不再关联这条归因。已有执行包仍在执行包列表中，不会被改写。')
        setDraft(function (current) {
          const next = Object.assign({}, current)
          delete next.attribution
          return next
        })
      }
      function startBlankExperiment() {
        if (busy) return
        clearDraftError()
        setDraft(applyRecommendedDraft(boot, defaultDraft(boot)))
        setSeedFile('')
        setBudgetUnit('minutes')
        setRunMode('assisted')
        setGenerated(null)
        setLaunchIssue(null)
        setChangeNotice(null)
        setNotice('已新建空白实验：恢复默认对象、全部可改方面和推荐样本，未关联归因建议。')
      }
      const budgetParts = []
      const budgetUnitFactor = budgetUnit === 'hours' ? 3600 : 60
      const maxSecondsValue = draft.maxSeconds === undefined || draft.maxSeconds === null
        || draft.maxSeconds === ''
        ? '' : Number((Number(draft.maxSeconds) / budgetUnitFactor).toFixed(2))
      budgetParts.push('评估 ' + (budget.target_runs ? String(budget.target_runs) + ' 次' : '未设置'))
      budgetParts.push('Worker 调用 ' + (budget.worker_calls ? String(budget.worker_calls) + ' 次' : '未设置'))
      budgetParts.push('累计 Token ' + (budget.tokens
        ? String(budget.tokens) + ' 个（' + formatTokens(budget.tokens) + '）' : '未设置'))
      budgetParts.push(draft.maxSeconds ? '最长 ' + formatDuration(Number(draft.maxSeconds)) : '最长运行时间未设置')
      if (draft.targetScore !== undefined && draft.targetScore !== '') {
        budgetParts.push('目标分数 ' + String(draft.targetScore))
      } else {
        budgetParts.push('目标分数未设置')
      }
      const budgetSummary = budgetParts.join(' · ')
      const budgetBoundary = budgetBoundaryText(currentLoop)
      const budgetKeys = Array.from(new Set(Object.keys(budget).concat(['target_runs', 'worker_calls', 'tokens'])))
      const previewFiles = (scopePreview && Array.isArray(scopePreview.files)) ? scopePreview.files : []
      const previewCount = previewFiles.length
      const previewBytes = previewFiles.reduce(function (sum, item) {
        return sum + (Number(item.bytes) || 0)
      }, 0)
      const multiFileScope = previewCount > 1
      const multiFileConflict = multiFileScope && currentLoop.id && currentLoop.supportsFiles === false
      const budgetErrors = []
      const budgetLabels = {
        target_runs: '最多评估次数（target_runs）',
        worker_calls: '最多 Worker 调用（worker_calls）',
        tokens: '最多累计 Token（tokens）',
      }
      Object.keys(budget).forEach(function (key) {
        const value = budget[key]
        if (value === '' || value === null || value === undefined) return
        const number = Number(value)
        if (!Number.isFinite(number) || number <= 0) {
          budgetErrors.push('预算 ' + key + ' 必须是大于 0 的数字（当前是 ' + formatValue(value) + '）。')
        } else if ((key === 'target_runs' || key === 'worker_calls' || key === 'tokens')
          && Math.floor(number) !== number) {
          budgetErrors.push('预算 ' + key + ' 必须是整数（当前是 ' + formatValue(value) + '）。')
        }
      })
      if (draft.maxSeconds !== undefined && draft.maxSeconds !== null && draft.maxSeconds !== ''
        && !(Number(draft.maxSeconds) > 0)) {
        budgetErrors.push('最长运行时间必须大于 0；不设上限请留空。')
      }
      if (draft.targetScore !== undefined && draft.targetScore !== null && draft.targetScore !== '') {
        const score = Number(draft.targetScore)
        if (!Number.isFinite(score) || score < 0 || score > 1) {
          budgetErrors.push('探索目标分数必须在 0 到 1 之间；留空表示不按分数提前停止。')
        } else if (currentLoop.id === 'loo') {
          budgetErrors.push('LOO 审计不支持探索目标分数提前停止；请留空目标分数或换用支持目标分数的算法。')
        }
      }
      return h('div', null,
        props.externalNavigation ? null : h('div', { className: 'rsi-subtabs', role: 'tablist', 'aria-label': '探索实验分区' },
          h('button', { className: 'rsi-subtab', type: 'button', 'aria-pressed': view === 'new' ? 'true' : 'false', onClick: function () { setView('new') } }, '新建实验'),
          h('button', { className: 'rsi-subtab', type: 'button', 'aria-pressed': view === 'packages' ? 'true' : 'false', onClick: function () { setView('packages') } }, '执行包 ' + String(preps.length)),
          h('button', { className: 'rsi-subtab', type: 'button', 'aria-pressed': view === 'config' ? 'true' : 'false', onClick: function () { setView('config') } }, '配置管理')),
        view === 'config'
          ? h(ConfigPanel, { boot: boot, prep: props.prep })
          : view === 'packages'
            ? h(ExecPackages, {
              preps: preps, error: props.prepsError, onRestore: restore,
              onAgent: function (item) {
                props.prep('prep-load', { id: item.id }).then(function (data) {
                  if (!data || data.ok === false) return
                  setGenerated({
                    id: data.package && data.package.id,
                    traceName: (data.prep || {}).traceName,
                    dir: data.package && data.package.dir,
                    instruction: buildAgentInstruction((data.package || {}).task,
                      (data.package || {}).dir),
                  })
                  setView('new')
                }).catch(function (failure) { setError(String(failure.message || failure)) })
              },
            })
            : h('div', null,
              h(AlgorithmGuide, { boot: boot, currentLoop: draft.loop }),
              h('div', { className: 'rsi-grid' },
              h('div', null,
                attribution ? h('div', { className: 'rsi-banner', role: 'region', 'aria-label': '归因建议与继承范围' },
                  h('div', null,
                    h('strong', null, '来自归因建议'),
                    h('div', { className: 'rsi-meta' },
                      '归因 ' + shortId(attribution.id, 16)
                      + ' · 快照 ' + shortId(attribution.snapshotId, 12)
                      + ' · 来源 ' + dash(attribution.sourceId)),
                    h('p', { className: 'rsi-text' },
                      '继承范围：优化对象「' + targetLabel(draft.target) + '」；可改方面：'
                      + (selectedRegions.map(function (id) {
                        return regionPublic(regionById[id] || { id: id }).label
                      }).join('、') || '未记录')
                      + '（共 ' + String(selectedRegions.length) + ' 个可改方面）。'),
                    h('p', { className: 'rsi-hint' },
                      '为让本次实验及其后续验证仍对应这条归因建议，优化对象、可改方面和额外包含/排除路径已锁定。实验名称、优化目标、算法、配方、样本、预算和初始版本仍可修改。'),
                    h('p', { className: 'rsi-hint' },
                      'Trace 只作归因证据，不会自动加入评估样本。请确认样本与预算；搜索得分不能替代独立验证。'),
                    attributionSeedHint
                      ? h('p', { className: 'rsi-hint', role: 'alert' }, attributionSeedHint) : null,
                    h('p', { className: 'rsi-hint' },
                      '要修改锁定范围，可以解除绑定并保留当前设置，作为独立实验继续；也可以新建空白实验，从默认范围和推荐样本开始。两者都只影响当前表单，不会改写已保存的归因、执行包或运行记录。'),
                    h('div', { className: 'rsi-row' },
                      h('button', {
                        className: 'rsi-btn rsi-btn-sm', type: 'button', disabled: busy,
                        onClick: detachAttribution,
                      }, '解除绑定，保留当前设置'),
                      h('button', {
                        className: 'rsi-btn rsi-btn-sm', type: 'button', disabled: busy,
                        onClick: startBlankExperiment,
                      }, '新建空白实验')))) : null,
                h('div', { className: 'rsi-card' },
                  h('h3', { className: 'rsi-h3' }, '实验设置'),
                  h('h4', { className: 'rsi-h4' }, '01 优化目标'),
                  h('div', { className: 'rsi-form-grid' },
                    h(Field, { label: '实验名称',
                      tip: FORM_FIELD_TIPS.experimentName,
                      hint: '留空时按对象与算法自动生成；执行记录会带上这个短名和唯一 ID。' },
                      h('input', {
                        className: 'rsi-input', value: draft.experimentName || '',
                        placeholder: '可留空，例如：路由提示按现象分组',
                        onChange: function (event) { update('experimentName', event.target.value) },
                      })),
                    h(Field, { label: '优化目标',
                      tip: FORM_FIELD_TIPS.goal,
                      hint: '可选；写清楚这次想验证什么，会进入任务卡。' },
                      h('textarea', {
                        className: 'rsi-textarea', value: draft.goal || '',
                        onChange: function (event) { update('goal', event.target.value) },
                      })))),
                h('div', { className: 'rsi-card' },
                  h('h3', { className: 'rsi-h3' }, '02 允许修改的范围'),
                  h('div', { className: 'rsi-form-grid' },
                    h(Field, { label: '优化对象', tip: '是什么：这次改哪一类对象。\n作用：决定可选的修改范围和评估方式。\n修改影响：换对象会改为该对象的全部可改方面并清空初始版本；当前算法不支持新对象时，会改用可用算法并移出不合用样本，随后在下方逐项说明。' },
                      h('select', {
                        className: 'rsi-select', value: draft.target, 'aria-label': '优化对象',
                        disabled: Boolean(draft.attribution),
                        onChange: function (event) {
                          const value = event.target.value
                          const rows = allRegions.filter(function (item) {
                            return item.targetKind === value
                          })
                          setScope(rows.map(function (item) { return item.id }), value)
                        },
                      }, (boot.targets || []).map(function (item) {
                        return h('option', { key: item.id, value: item.id }, targetLabel(item.id))
                      }))),
                    h('div', { className: 'rsi-span2' },
                      h(Field, {
                        label: '允许修改的范围',
                        tip: '是什么：本次实验授权 Agent 修改的资产范围。\n作用：决定候选版本可以改哪里。\n修改影响：范围越大，联合修改越自由，验证要求也越多。',
                        hint: '默认按可优化资产选择，可以跨类别联合修改；更改对象或范围后请看下面的变更说明，初始版本 C0 会按固定 Git 基线自动建立。',
                      },
                        h('div', { className: 'rsi-checks', role: 'group', 'aria-label': '修改范围' },
                          scopeCategories.map(function (category) {
                            const checked = category.rows.length > 0 && category.rows.every(function (item) {
                              return selectedRegions.includes(item.id)
                            })
                            const partial = !checked && category.rows.some(function (item) {
                              return selectedRegions.includes(item.id)
                            })
                            return h('label', { className: 'rsi-check', key: category.id },
                              h('input', {
                                type: 'checkbox',
                                'aria-label': '选择资产类别 ' + category.label,
                                checked: checked,
                                'aria-checked': partial ? 'mixed' : (checked ? 'true' : 'false'),
                                ref: function (element) {
                                  if (element) element.indeterminate = partial
                                },
                                disabled: Boolean(draft.attribution) || !category.rows.length,
                                onChange: function (event) { toggleCategory(category, event.target.checked) },
                              }),
                              h('span', null, h('strong', null, category.label),
                                h('span', { className: 'rsi-meta' },
                                  ' · ' + category.hint + (category.rows.length
                                    ? '（' + String(category.rows.length) + ' 个可改方面）'
                                    : '（尚未登记可优化路径，暂不可用）'))))
                          })),
                        h('details', { className: 'rsi-fold' },
                          h('summary', null, '高级设置：逐个选择可改方面与额外路径'),
                          h('p', { className: 'rsi-hint' }, '每个可改方面是一组文件的授权边界；不确定时按上面的资产类别选择即可。'),
                          h('div', { className: 'rsi-checks', role: 'group', 'aria-label': '细分修改范围' },
                            allRegions.map(function (item) {
                              const publicRegion = regionPublic(item)
                              return h('label', { className: 'rsi-check', key: item.id },
                                h('input', {
                                  type: 'checkbox', 'aria-label': '选择修改范围 ' + publicRegion.label,
                                  checked: selectedRegions.includes(item.id),
                                  disabled: Boolean(draft.attribution),
                                  onChange: function (event) { toggleScopeRegion(item.id, event.target.checked) },
                                }),
                                h('span', { title: publicRegion.id }, h('strong', null, publicRegion.label),
                                  h('span', { className: 'rsi-meta' }, ' · ' + publicRegion.description)))
                            })),
                          h(Field, { label: '额外指定文件或目录',
                            tip: FORM_FIELD_TIPS.scopeInclude,
                            hint: '每行一个相对仓库路径；必须在已选资产类别与可改方面的授权路径内。' },
                            h('textarea', { className: 'rsi-input', rows: 3,
                              'aria-label': '额外指定文件或目录',
                              disabled: Boolean(draft.attribution),
                              value: (draft.scopeInclude || []).join('\n'),
                              onChange: function (event) {
                                update('scopeInclude', event.target.value.split(/[\n,]/)
                                  .map(function (item) { return item.trim() })
                                  .filter(Boolean))
                              } })),
                          h(Field, { label: '排除文件或目录',
                            tip: FORM_FIELD_TIPS.scopeExclude,
                            hint: '每行一个相对仓库路径；从所选范围中剔除。' },
                            h('textarea', { className: 'rsi-input', rows: 2,
                              'aria-label': '排除文件或目录',
                              disabled: Boolean(draft.attribution),
                              value: (draft.scopeExclude || []).join('\n'),
                              onChange: function (event) {
                                update('scopeExclude', event.target.value.split(/[\n,]/)
                                  .map(function (item) { return item.trim() })
                                  .filter(Boolean))
                              } }))),
                        changeNotice && changeNotice.kind === 'scope'
                          ? h('div', { className: 'rsi-banner rsi-span2', role: 'status', 'aria-label': '范围与对象变更说明' },
                            h('strong', null, '本次选择已改变'),
                            h('p', { className: 'rsi-hint' }, changeNotice.text)) : null,
                        selectedRegions.length
                          ? h('div', null,
                            h('p', { className: 'rsi-meta', role: 'status' },
                              '已选 ' + String(selectedRegions.length) + ' 个可改方面'
                              + (scopePreviewLoading
                                ? '，正在计算将授权的文件数与大小…'
                                : (previewCount ? '，将授权并纳入初始版本 ' + String(previewCount)
                                  + ' 个文件（' + formatBytes(previewBytes) + '）' : ''))),
                            scopePreviewError ? h('p', { className: 'rsi-alert', role: 'alert' },
                              scopePreviewError) : null,
                            scopePreview && scopePreview.limits && previewCount
                              ? h('p', { className: 'rsi-hint' },
                                '自动初始版本上限：最多 ' + String(scopePreview.limits.files)
                                + ' 个文件、' + formatBytes(scopePreview.limits.bytes)
                                + '；超出时不会生成或截断初始版本。') : null,
                            previewCount ? h('details', { className: 'rsi-fold', open: previewCount <= 8 },
                              h('summary', null, '预览授权与初始版本文件（' + String(previewCount) + ' 个）'),
                              h('ul', { className: 'rsi-list', 'aria-label': '授权文件预览' }, previewFiles.map(function (file) {
                                return h('li', { key: file.path },
                                  h('code', null, file.path),
                                  h('span', { className: 'rsi-meta' }, ' · ' + formatBytes(file.bytes)))
                              })),
                              h('p', { className: 'rsi-hint' },
                                '搜索只能修改这些文件及已选方面内的授权路径；评分样本、评分器、安全控制文件与范围外文件不会写入。排除项生效后不在此列表。')) : null,
                            multiFileConflict ? h('p', { className: 'rsi-alert', role: 'alert' },
                              '当前范围有 ' + String(previewCount) + ' 个文件，但 ' + currentLoop.id
                              + ' 只支持单文本候选。请改用 GEPA 联合修改，或在高级设置中缩小到一个文件；否则启动会被拒绝。'
                              + ' ') : null,
                            multiFileConflict ? h('button', {
                              className: 'rsi-btn rsi-btn-sm', type: 'button',
                              onClick: function () { chooseLoop('gepa') },
                            }, '改用 GEPA（支持多文件）') : null)
                          : h('p', { className: 'rsi-hint' }, '还没有选择修改范围。可以点上面的资产类别，一次选中该类的全部可改方面。'))))),
                h('div', { className: 'rsi-card' },
                  h('h3', { className: 'rsi-h3' }, '03 搜索与评估'),
                  h('div', { className: 'rsi-form-grid' },
                    h(Field, { label: '搜索算法', hint: loopHint,
                      tip: loopChoiceTip(boot, draft.target, draft.loop) },
                      h('select', {
                        className: 'rsi-select', value: draft.loop || '', 'aria-label': '搜索算法',
                        onChange: function (event) { chooseLoop(event.target.value) },
                      },
                      loops.map(function (item) {
                        return h('option', { key: item.id, value: item.id },
                          LOOP_PUBLIC_LABEL[item.id] || (item.id + ' · ' + (LOOP_KIND_LABEL[item.kind] || item.kind)))
                      }))),
                    h(Field, { label: '运行配方', hint: recipeHint,
                      tip: recipeChoiceTip(boot, draft.target, draft.recipe, draft.loop) },
                      h('select', {
                        className: 'rsi-select', value: draft.recipe || '', 'aria-label': '运行配方',
                        onChange: function (event) { chooseRecipe(event.target.value) },
                      },
                      h('option', { value: '' }, '不指定配方（算法默认 + 全局策略）'),
                      recipes.map(function (item) {
                        return h('option', { key: item.id, value: item.id },
                          item.id + (item.description ? ' · ' + recipePublicDescription(item) : ''))
                      }))),
                    changeNotice && changeNotice.kind === 'algorithm'
                      ? h('div', { className: 'rsi-span2' },
                        h('div', { className: 'rsi-banner', role: 'status', 'aria-label': '算法与配方变更说明' },
                          h('strong', null, '本次选择已改变'),
                          h('p', { className: 'rsi-hint' }, changeNotice.text))) : null,
                    effectiveError ? h(ErrorBox, { message: effectiveError }) : null,
                    Object.keys(params).length ? h('details', { className: 'rsi-fold rsi-span2' },
                      h('summary', null, '算法参数（本次实验）'),
                      h('div', { className: 'rsi-row' },
                        h('p', { className: 'rsi-hint' }, '只对本次实验生效。切换算法或配方会清空本次修改过的参数和预算。'),
                        h('button', {
                          className: 'rsi-btn rsi-btn-sm', type: 'button',
                          onClick: function () {
                            clearDraftError()
                            setNotice('已恢复当前算法与配方的推荐参数、预算和目标设置。')
                            setDraft(function (current) {
                              return Object.assign({}, current, {
                                override: { params: {}, budget: {}, seed: 0 },
                                maxSeconds: undefined, targetScore: '',
                              })
                            })
                          },
                        }, '恢复推荐值')),
                      h('p', { className: 'rsi-hint' }, CONFIG_PRECEDENCE_HINT),
                      h('div', { className: 'rsi-form-grid' }, Object.keys(params).map(function (key) {
                        const info = (currentLoop.paramHelp || {})[key]
                        return h(Field, { key: key, label: info ? info.label + '（' + key + '）' : key,
                          tip: paramTip(currentLoop, key, selectedRecipe),
                          hint: configSourceText(paramDetails[key], Object.prototype.hasOwnProperty.call(overrides.params || {}, key)) },
                          h(ConfigValue, { value: params[key], label: key,
                            onChange: function (value) { updateOverride('params', key, value) } }))
                      }))) : null,
                    roles.map(function (role) {
                      return h('div', { className: 'rsi-span2', key: role },
                        h(Field, {
                          label: roleLabel(role),
                      tip: '是什么：本次实验绑定到' + roleLabel(role) + '的样本。\n作用：搜索或评估按样本角色读取。\n修改影响：换样本会改变结果的可比性。\n样本角色说明：评估样本提供搜索中的评估读数；训练样本用于训练或提出改法；开发样本用于检查改法是否真的更好；审计样本用于审计规则作用。',
                          hint: role === 'eval'
                            ? '至少选一条。GEPA 把已启用的回归样本也当搜索读数（搜索得分不等于正式验证）。其他算法可能要求训练、开发或审计样本，切算法时请核对。'
                            : '该算法要求' + roleLabel(role) + '；具体数量取决于算法与配方。',
                        },
                          h(SampleChecks, {
                            items: boot.samples || [], selected: (draft.samples || {})[role] || [],
                            loop: currentLoop,
                            prep: props.prep,
                            onChange: function (ids) { updateSample(role, ids) },
                          })))
                    })),
                    sampleBlocked ? h('div', { className: 'rsi-span2 rsi-alert', role: 'alert',
                      'aria-label': '样本未满足当前算法要求' },
                      h('strong', null, '还不能开始：请先补齐本次实验需要的样本。'),
                      sampleCheck.messages.map(function (message) {
                        return h('div', { key: message }, message)
                      })) : null,
                    h('p', { className: 'rsi-hint', 'aria-label': '样本检查说明',
                      style: { marginTop: '8px' } },
                      sampleBlocked
                        ? '上面按当前算法和已选数据算出可用样本。补齐或换用合适样本后，这条提示会自动消失。'
                        : '已满足当前算法的样本角色要求；这里只检查样本用途和选择，不代表评测已经运行。'),
                  h('details', { className: 'rsi-fold' },
                    h('summary', null, '高级算法设置'),
                    h(Field, {
                      label: '初始版本（种子）',
                      tip: FORM_FIELD_TIPS.seed,
                      hint: '留空时按固定 Git 基线自动建立 C0；手动填写仅用于单文件范围。',
                    },
                      h('div', { className: 'rsi-row' },
                        h('select', {
                          className: 'rsi-select', style: { maxWidth: '420px' }, value: seedFile,
                          onChange: function (event) { setSeedFile(event.target.value) },
                        }, h('option', { value: '' }, '选择可用文件'),
                          seedFiles.filter(function (item) { return item.allowed }).map(function (item) {
                            return h('option', { key: item.path, value: item.path },
                              item.path + '（' + item.bytes + ' B）')
                          })),
                        h('button', { className: 'rsi-btn', type: 'button', disabled: !seedFile || seedBusy, onClick: useSeedFile },
                          seedBusy ? '读取中…' : '使用该文件')),
                      h('textarea', {
                        className: 'rsi-textarea', style: { marginTop: '8px', minHeight: '120px' },
                        'aria-label': '初始版本',
                        value: (draft.seed && draft.seed.text) || '',
                        placeholder: '初始版本的完整文本；也可以从上面的文件读取。',
                        onChange: function (event) {
                          clearDraftError()
                          setDraft(function (current) {
                            const seed = Object.assign({ kind: 'inline' }, current.seed || {}, { text: event.target.value })
                            return Object.assign({}, current, { seed: seed })
                          })
                        },
                      })),
                    h('label', { className: 'rsi-check' },
                      h('input', {
                        type: 'checkbox', checked: Boolean(draft.control),
                        onChange: function (event) { update('control', event.target.checked) },
                      }),
                      h('span', null, '加一条未改动基线对照臂（control）',
                        h(Tip, { text: FORM_FIELD_TIPS.control }))))),
                h('div', { className: 'rsi-card' },
                  h('h3', { className: 'rsi-h3' }, '04 运行方式'),
                  [['assisted', '半自动执行', '自动准备实验，创建 Agent 会话并提交运行指令'],
                    ['manual', '人工执行', '只建立运行状态，指令由用户发送'],
                    ['automatic', '全自动执行', '由后台执行器持续运行实验（暂未开放）']].map(function (entry) {
                    const disabled = entry[0] === 'automatic'
                    return h('label', { key: entry[0], className: 'rsi-check', style: { marginBottom: '8px' } },
                      h('input', {
                        type: 'radio', name: 'rsi-run-mode', value: entry[0],
                        checked: runMode === entry[0], disabled: disabled,
                        onChange: function () { if (!disabled) setRunMode(entry[0]) },
                      }),
                      h('span', null, h('strong', null, entry[1]), disabled ? h('span', { className: 'rsi-tag' }, '暂未开放') : null,
                        h('div', { className: 'rsi-hint' }, entry[2])))
                  }),
                  h('p', { className: 'rsi-hint' },
                    '实验开始和普通执行动作不需要逐项审批；只有确实需要人做决策时，Agent 会在关联对话中说明并询问。')),
                h('div', { className: 'rsi-card' },
                  h('h3', { className: 'rsi-h3' }, '05 运行预算'),
                  h('p', { className: 'rsi-hint' }, '下面是本次生效的上限；数值上限按动作边界检查，达到条件后停止，不中断已在执行的请求。'),
                  h('div', { className: 'rsi-row' },
                    h('strong', null, budgetSummary),
                    h('details', null, h('summary', null, '编辑配置'),
                      h('p', { className: 'rsi-hint' }, CONFIG_PRECEDENCE_HINT),
                      h('div', { className: 'rsi-form-grid' },
                        h(Field, { label: '最长运行时间',
                          tip: FORM_FIELD_TIPS.maxSeconds,
                          hint: '留空表示不设置时间上限；其他预算与目标分数仍然生效。' },
                          h('div', { className: 'rsi-row' },
                            h('input', { className: 'rsi-input', type: 'number', min: 0.01, step: 'any',
                              'aria-label': '最长运行时间',
                              value: maxSecondsValue,
                              onChange: function (event) {
                                const raw = event.target.value
                                const seconds = budgetSeconds(raw, budgetUnit)
                                update('maxSeconds', seconds)
                                if (String(raw).trim() && seconds === '') {
                                  setNotice('最长运行时间必须大于 0；已清空为不设时间上限。')
                                }
                              } }),
                            h('select', {
                              className: 'rsi-select', 'aria-label': '最长运行时间单位',
                              value: budgetUnit,
                              onChange: function (event) { setBudgetUnit(event.target.value) },
                            },
                            h('option', { value: 'minutes' }, '分钟'),
                            h('option', { value: 'hours' }, '小时')))),
                        h(Field, { label: '探索目标分数（0–1）',
                          tip: FORM_FIELD_TIPS.targetScore },
                          h('input', { className: 'rsi-input', type: 'number', min: 0, max: 1, step: 0.01,
                            value: draft.targetScore === undefined ? '' : draft.targetScore,
                            onChange: function (event) { update('targetScore', event.target.value) } })),
                        budgetKeys.map(function (key) {
                          const label = budgetLabels[key] || ('预算 ' + key)
                          const integer = key === 'target_runs' || key === 'worker_calls' || key === 'tokens'
                          const overridden = Object.prototype.hasOwnProperty.call(overrides.budget || {}, key)
                          const sourceHint = budgetDetails[key] || overridden
                            ? configSourceText(budgetDetails[key], overridden)
                            : '来源：未设置上限；当前配方、全局策略和本次覆盖均未填写，填写正数即可为此项设置边界检查。'
                          return h(Field, { key: 'b-' + key, label: label,
                            tip: configHelp('budget.' + key, boot.loops),
                            hint: sourceHint
                              + '；' + (integer ? '正整数；留空表示不覆盖推荐值。' : '正数；留空表示不覆盖推荐值。') },
                            h('input', {
                              className: 'rsi-input', type: 'number', min: integer ? 1 : 0.0001, step: integer ? 1 : 'any',
                              'aria-label': label, value: formatValue(budget[key]),
                              onChange: function (event) {
                                const value = event.target.value
                                const number = Number(value)
                                updateOverride('budget', key, value === '' ? '' : (Number.isFinite(number) ? number : value))
                              },
                            }))
                        })))),
                  h('p', { className: 'rsi-hint' }, budgetBoundary)),
                h('div', { className: 'rsi-row', style: { justifyContent: 'space-between' } },
                  h('span', { className: 'rsi-hint' }, '启动后可在实验监控中查看进度，执行包自动保存。'),
                  h('div', { className: 'rsi-row' },
                    h('button', { className: 'rsi-btn rsi-primary', type: 'button',
                      disabled: busy || scopePreviewLoading || sampleBlocked || budgetErrors.length > 0 || multiFileConflict || Boolean(scopePreviewError),
                      onClick: function () { generate(true) } }, busy ? '正在启动…' : '开始实验'),
                    h('details', null, h('summary', null, '其他操作'),
                      h('button', { className: 'rsi-btn', type: 'button',
                        disabled: busy || scopePreviewLoading || sampleBlocked || budgetErrors.length > 0 || multiFileConflict || Boolean(scopePreviewError),
                        onClick: function () { generate(false) } },
                        busy ? '正在生成…' : '生成执行包')))),
                budgetErrors.length ? h('div', { className: 'rsi-alert', role: 'alert' },
                  h('strong', null, '还不能开始：请先修正下面的预算或目标设置。'),
                  budgetErrors.map(function (message) { return h('div', { key: message }, message) })) : null,
                error ? h(ErrorBox, { message: error }) : null,
                notice ? h(Notice, { text: notice }) : null,
                launchIssue ? h('div', { className: 'rsi-banner' },
                  h('div', null,
                    h('strong', null, launchIssue.stage === 'run-start' ? '运行状态没有建立'
                      : launchIssue.stage === 'prompt' ? '会话已创建，指令还没有提交'
                        : launchIssue.stage === 'bind' ? '指令已提交，会话关联没有保存'
                          : 'Agent 会话没有创建'),
                    h('p', { className: 'rsi-hint' }, '执行包已保存，不需要重新配置。'
                      + (launchIssue.message ? ' ' + launchIssue.message : '')),
                    h('button', {
                      className: 'rsi-btn rsi-primary', type: 'button', disabled: busy,
                      onClick: retryLaunch,
                    }, busy ? '正在重试…' : launchIssue.stage === 'run-start' ? '重新建立运行状态'
                      : launchIssue.stage === 'prompt' ? '重新提交指令'
                        : launchIssue.stage === 'bind' ? '修复会话关联' : '重试创建会话'))) : null,
                generated ? h('details', { className: 'rsi-card' },
                  h('summary', null, '执行包与恢复操作'),
                  h('h3', { className: 'rsi-h3' }, generated.adopted ? '已接回此前保存的执行包'
                    : generated.restored ? '已恢复的执行包' : '执行包已生成'),
                  h('div', { className: 'rsi-banner' },
                    h('div', null, h('strong', null, generated.traceName || generated.id || '执行包')),
                    h('div', { className: 'rsi-meta' },
                      '唯一 ID：' + (generated.id || '未记录'),
                      ' · 短名：' + (generated.traceName || '未记录')),
                    generated.dir ? h('div', { className: 'rsi-meta' }, '目录：' + generated.dir) : null),
                  generated.policyOnly ? null : h('div', { className: 'rsi-row' },
                    h('label', null, '执行方式 ', h('select', { className: 'rsi-select', value: runMode,
                      'aria-label': '执行方式',
                      onChange: function (event) { setRunMode(event.target.value) } },
                      h('option', { value: 'manual' }, '人工'),
                      h('option', { value: 'assisted' }, '半自动'),
                      h('option', { value: 'automatic', disabled: true }, '全自动（待接入目标评估器与持续调度）'))),
                    h('button', { className: 'rsi-btn', type: 'button', disabled: busy,
                      onClick: startRun }, busy ? '正在启动…' : '建立运行状态')),
                  generated.version && restoreVersionNotice(generated.version)
                    ? h('div', { className: 'rsi-alert', role: 'alert', 'aria-label': '版本变化提示',
                      'data-restore-version': generated.version.baseRev && generated.version.currentRev
                        ? 'changed' : 'unverified' },
                    restoreVersionNotice(generated.version)) : null,
                  generated.policyOnly ? null : h('p', { className: 'rsi-hint' }, '半自动模式创建会话并提交指令；宿主缺少提交接口时填入草稿，并提示人工发送。'),
                  h(AgentAction, {
                    instruction: generated.instruction || '',
                    root: props.source && props.source.base ? props.source.base.replace(/[\\/]\.s2-replay[\\/].*$/, '') : '',
                  })) : null),
              h('div', null,
                h('div', { className: 'rsi-card' },
                  h('h3', { className: 'rsi-h3' }, '算法说明'),
                  h('p', { className: 'rsi-text' }, (currentLoop.id ? (LOOP_PUBLIC_LABEL[currentLoop.id] || currentLoop.id) + '：' : '')
                    + (publicText(currentLoop.description, PUBLIC_LOOP_DESCRIPTION) || '选择算法后显示说明。')),
                  h('dl', { className: 'rsi-kv' },
                    h('dt', null, '类型'), h('dd', null, LOOP_KIND_LABEL[currentLoop.kind] || currentLoop.kind || '未记录'),
                    h('dt', null, '样本角色'), h('dd', null, (currentLoop.roles || []).map(roleLabel).join('、') || '未记录'),
                    h('dt', null, '目标对象'), h('dd', null, (currentLoop.targets || []).map(targetLabel).join('、') || '未记录'),
                    h('dt', null, '多文件'), h('dd', null, currentLoop.supportsFiles ? '支持联合修改多个已授权文件' : '只支持单文本候选'))),
                h('details', { className: 'rsi-card' },
                  h('summary', null, '算法与预算的 5 个常见问题'),
                  h('dl', { className: 'rsi-kv' },
                    h('dt', null, '算法'), h('dd', null, '候选改法怎么产生、怎么保留。默认 GEPA 会在失败样本上反思，产生多个改法，优先保留在不同样本上各有长处的版本。'),
                    h('dt', null, '配方'), h('dd', null, '给某个算法预装的一套参数和预算，例如 gepa-default。算法决定怎么改，配方决定这次用多少轮、多少次评估。不知道选哪个就保持默认。'),
                    h('dt', null, 'C0'), h('dd', null, '搜索的初始版本，从固定 Git 基线自动取出所选文件。C1、C2 等是之后生成的候选改法；C0 也会参与评估并计入次数。'),
                    h('dt', null, '评估次数'), h('dd', null, '一个候选版本的一条样本算 1 次。目标执行预算 target_runs 记录这类评估的上限；不是候选个数，也不是模型 Token。'),
                    h('dt', null, '目标分数'), h('dd', null, '可选提前停止线。一个候选在整组样本上的平均分达到它，就停止搜索；分数范围 0–1，不是正式验证的通过结论。'))),
                h('div', { className: 'rsi-card' },
                  h('h3', { className: 'rsi-h3' }, '最近产出的 Trace'),
                  h('p', { className: 'rsi-hint' }, '执行包由 Agent 跑完后写回搜索记录；短名反映实验内容，ID 保持唯一。'),
                  (props.list && props.list.searches || []).length
                    ? h(SearchCandidates, { searches: props.list.searches, prep: props.prep,
                      initialSource: props.initialCandidateSource, onOpenProposal: props.onOpenProposal,
                      onRefresh: props.onRefresh, root: props.source && (props.source.root || (props.source.base || '').replace(/[\\/]\.s2-replay[\\/].*$/, '')) })
                    : h(Empty, { text: '还没有搜索记录。' }))))))
    }

    function ExecPackages(props) {
      const preps = props.preps || []
      const [prepQuery, setPrepQuery] = React.useState('')
      const filtered = preps.filter(function (item) { return prepMatchesQuery(item, prepQuery) })
      const pager = usePager(filtered, PAGE_SIZE)
      if (props.error) return h(ErrorBox, { message: props.error })
      if (!preps.length) return h(Empty, { text: '还没有执行包。生成一个后可以在这里恢复或查看指令。' })
      return h('div', { className: 'rsi-card' },
        h('h3', { className: 'rsi-h3' }, '本地执行包'),
        h('div', { className: 'rsi-row' },
          h(Field, { label: '搜索执行包' },
            h('input', {
              className: 'rsi-input', type: 'search', value: prepQuery,
              'aria-label': '搜索执行包',
              placeholder: '按名称、ID、类型、目标、算法或状态筛选',
              onChange: function (event) {
                setPrepQuery(event.target.value)
                pager.setPage(0)
              },
            }))),
        h('p', { className: 'rsi-hint', 'data-exec-count': filtered.length + '/' + preps.length },
          '显示 ' + filtered.length + ' / ' + preps.length + ' 个执行包。'
            + (prepQuery.trim() ? '多个关键词须同时命中。' : '')),
        filtered.length ? h('div', null,
          h('table', { className: 'rsi-table' },
          h('thead', null, h('tr', null,
            h('th', { scope: 'col' }, '短名'),
            h('th', { scope: 'col' }, '类型/目标'),
            h('th', { scope: 'col' }, '状态'),
            h('th', { scope: 'col' }, '创建'),
            h('th', { scope: 'col' }, '操作'))),
          h('tbody', null, pager.items.map(function (item) {
            return h('tr', { key: item.id },
              h('td', null,
                h('strong', null, item.traceName || item.id),
                h('div', { className: 'rsi-meta' }, item.id)),
              h('td', null, (item.kind === 'policy' ? '提案策略' : targetLabel(item.target))
                + (item.loop ? ' · ' + item.loop : (item.policy ? ' · ' + item.policy : ''))),
              h('td', null, statusLabel(item.status)),
              h('td', null, formatAt(item.createdAt)),
              h('td', null, h('div', { className: 'rsi-row' },
                h('button', { className: 'rsi-btn', type: 'button', onClick: function () { props.onRestore(item.id) } }, '恢复'),
                h('button', { className: 'rsi-btn', type: 'button', onClick: function () { props.onAgent(item) } }, '指令'))))
          }))),
          h(Paginator, { page: pager.page, pages: pager.pages, total: pager.total, setPage: pager.setPage }))
          : h(Empty, { text: '没有匹配的执行包；试试其他关键词。' }))
    }

    // ---- 配置管理 --------------------------------------------------------------

    function setDeep(source, path, value) {
      const root = Array.isArray(source) ? source.slice() : Object.assign({}, source || {})
      let cursor = root
      for (let index = 0; index < path.length - 1; index += 1) {
        const key = path[index]
        const child = cursor[key]
        cursor[key] = Array.isArray(child) ? child.slice() : Object.assign({}, child || {})
        cursor = cursor[key]
      }
      cursor[path[path.length - 1]] = value
      return root
    }

    function getDeep(source, path) {
      let cursor = source
      for (const key of path || []) {
        if (cursor === null || cursor === undefined) return undefined
        cursor = cursor[key]
      }
      return cursor
    }

    function ConfigValue(props) {
      const value = props.value
      const path = props.path || []
      if (Array.isArray(value)) {
        const simple = value.every(function (item) {
          return typeof item === 'string' || typeof item === 'number' || typeof item === 'boolean'
        })
        if (simple) {
          return h('input', {
            className: 'rsi-input', value: value.join(', '),
            placeholder: '用英文逗号分隔',
            onChange: function (event) {
              const text = event.target.value.trim()
              const next = text ? text.split(',').map(function (item) { return item.trim() }).filter(Boolean)
                .map(function (item) { return /^-?\d+(\.\d+)?$/.test(item) ? Number(item) : item }) : []
              props.onChange(next)
            },
          })
        }
        return h('textarea', {
          className: 'rsi-textarea', value: JSON.stringify(value, null, 2),
          onChange: function (event) {
            try { props.onChange(JSON.parse(event.target.value)) } catch (error) { /* 等用户改完 */ }
          },
        })
      }
      if (value === null) {
        return h('input', {
          className: 'rsi-input', value: 'null',
          onChange: function (event) {
            const text = event.target.value.trim()
            props.onChange(text === 'null' ? null : text)
          },
        })
      }
      if (typeof value === 'number') {
        return h('input', {
          className: 'rsi-input', type: 'number', value: value, 'aria-label': props.label,
          onChange: function (event) {
            const text = event.target.value
            props.onChange(text === '' ? '' : Number(text))
          },
        })
      }
      if (typeof value === 'boolean') {
        return h('label', { className: 'rsi-check' },
          h('input', { type: 'checkbox', checked: value, onChange: function (event) { props.onChange(event.target.checked) } }),
          h('span', null, value ? 'true' : 'false'))
      }
      return h('input', {
        className: 'rsi-input', value: asText(value),
        onChange: function (event) { props.onChange(event.target.value) },
      })
    }

    function ConfigFields(props) {
      const node = props.node
      if (node === null || typeof node !== 'object' || Array.isArray(node)) {
        return h('div', { className: 'rsi-field' }, h(ConfigValue, props))
      }
      const keys = Object.keys(node)
      if (!keys.length) return h('p', { className: 'rsi-hint' }, '（空对象）')
      return h('div', null, keys.map(function (key) {
        const value = node[key]
        const path = (props.path || []).concat(key)
        const pathText = path.join('.')
        const defaultValue = getDeep(props.defaults || {}, path)
        const sameAsDefault = defaultValue !== undefined
          && JSON.stringify(defaultValue) === JSON.stringify(value)
        const hint = defaultValue === undefined ? null
          : (sameAsDefault ? '默认值：' : '默认：') + formatValue(defaultValue)
        if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
          return h('details', { className: 'rsi-fold', key: pathText, open: path.length < 2 },
            h('summary', null, configFieldLabel(key, pathText, props.loops), h(Tip, { text: configHelp(pathText, props.loops) })),
            h(ConfigFields, {
              node: value, path: path, defaults: props.defaults, loops: props.loops,
              onChange: props.onChange, root: props.root,
            }))
        }
        return h('div', { className: 'rsi-field', key: pathText },
          h('span', { className: 'rsi-label' }, configFieldLabel(key, pathText, props.loops), h(Tip, { text: configHelp(pathText, props.loops) })),
          h(ConfigValue, {
            value: value, path: path,
            onChange: function (next) { props.onChange(setDeep(props.root, path, next)) },
          }),
          hint ? h('span', { className: 'rsi-hint' }, hint) : null)
      }))
    }

    function configBackupTime(name) {
      const match = String(name || '').match(/^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})(\d{6})-/)
      if (!match) return String(name || '')
      return match[1] + '-' + match[2] + '-' + match[3] + ' ' + match[4] + ':' + match[5]
        + ':' + match[6] + '.' + match[7]
    }

    function ConfigPanel(props) {
      const boot = props.boot || {}
      const [document, setDocument] = React.useState(null)
      const [text, setText] = React.useState('')
      const [meta, setMeta] = React.useState(null)
      const [format, setFormat] = React.useState('form')
      const [formDirty, setFormDirty] = React.useState(false)
      const [result, setResult] = React.useState(null)
      const [error, setError] = React.useState('')
      const [notice, setNotice] = React.useState('')
      const [busy, setBusy] = React.useState('')
      const [backups, setBackups] = React.useState([])
      const [backupInfo, setBackupInfo] = React.useState({ currentSha: '', total: 0 })
      const [confirmRestore, setConfirmRestore] = React.useState('')

      function loadBackups() {
        return props.prep('config-backups', { kind: 'global' }).then(function (data) {
          if (!data || data.ok === false) return
          setBackups(Array.isArray(data.backups) ? data.backups : [])
          setBackupInfo({ currentSha: data.currentSha || '', total: Number(data.total) || 0 })
        }).catch(function () { /* 备份列表读不出不挡住配置读取；保存和恢复仍由后端校验。 */ })
      }

      function load() {
        setBusy('load')
        setError('')
        setResult(null)
        setConfirmRestore('')
        props.prep('read', { kind: 'global' }).then(function (data) {
          if (!data || data.ok === false) throw new Error(errorText(data, '读取失败'))
          setDocument(data.document || null)
          setText(data.text || '')
          setMeta(data)
          setFormat('form')
          setFormDirty(false)
          loadBackups()
        }).catch(function (failure) { setError(String(failure.message || failure)) })
          .finally(function () { setBusy('') })
      }

      React.useEffect(function () { load() }, [])

      function save() {
        setBusy('save')
        setError('')
        setResult(null)
        setConfirmRestore('')
        const payload = { kind: 'global', expectedSha: meta && meta.sha256 }
        if (format === 'form') payload.document = document
        else payload.text = text
        props.prep('save', payload).then(function (data) {
          if (!data || data.ok === false) {
            setResult(data || null)
            setError(errorText(data, '保存失败'))
            return
          }
          setResult(data)
          setNotice('已保存：' + (data.saved || '') + (data.backup ? '；备份：' + data.backup : ''))
          setMeta(Object.assign({}, meta, { sha256: data.sha256 }))
          setFormDirty(false)
          loadBackups()
          if (format === 'form') {
            // 保存后重读，原文模式与表单看到的是同一份磁盘内容。
            props.prep('read', { kind: 'global' })
              .then(function (next) {
                if (!next || next.ok === false) return
                setText(next.text || '')
                setDocument(next.document || null)
                setMeta(next)
                setFormDirty(false)
              }).catch(function () {})
          } else {
            setText(text)
          }
        }).catch(function (failure) { setError(String(failure.message || failure)) })
          .finally(function () { setBusy('') })
      }

      function validate() {
        setBusy('validate')
        setError('')
        setResult(null)
        setConfirmRestore('')
        const payload = { kind: 'global' }
        if (format === 'form') payload.document = document
        else payload.text = text
        props.prep('validate', payload).then(function (data) {
          setResult(data)
          if (!data || data.ok === false) setError(errorText(data, '校验失败'))
          else setNotice('校验通过。' + (format === 'text' ? '原文模式保存会保留当前注释。' : '照此保存会重排 YAML，不保留原注释。'))
        }).catch(function (failure) { setError(String(failure.message || failure)) })
          .finally(function () { setBusy('') })
      }

      function parseText() {
        setBusy('parse')
        setError('')
        setResult(null)
        setConfirmRestore('')
        props.prep('config-render', { text: text }).then(function (data) {
          if (!data || data.ok === false) throw new Error(errorText(data, '解析失败'))
          setDocument(data.document)
          setFormDirty(false)
          setNotice('已按原文解析为字段，仍停留在原文模式。保存原文会保留注释；返回字段表单后再保存会重排 YAML，不保留原注释。')
        }).catch(function (failure) { setError(String(failure.message || failure)) })
          .finally(function () { setBusy('') })
      }

      function switchFormat() {
        if (busy) return
        setError('')
        setResult(null)
        setConfirmRestore('')
        if (format === 'form') {
          if (!formDirty) {
            setFormat('text')
            setNotice('已切到原文模式：这里仍是打开或保存时的原文，保存原文会保留其中的注释。')
            return
          }
          setBusy('switch')
          props.prep('config-render', { document: document }).then(function (data) {
            if (!data || data.ok === false) throw new Error(errorText(data, '无法把当前表单转成原文'))
            setText(data.text || '')
            setDocument(data.document || document)
            setFormat('text')
            setFormDirty(false)
            setNotice('已把表单当前的编辑转成原文（不含原有注释）。保存原文会保留你在原文里写的注释；返回字段表单后保存会重排 YAML。')
          }).catch(function (failure) { setError(String(failure.message || failure)) })
            .finally(function () { setBusy('') })
          return
        }
        setBusy('switch')
        props.prep('config-render', { text: text }).then(function (data) {
          if (!data || data.ok === false) throw new Error(errorText(data, '原文里有 YAML 错误，先在原文里修正后再返回表单'))
          setDocument(data.document)
          setFormat('form')
          setFormDirty(false)
          setNotice('已按原文解析为字段，尚未保存。离开前请点「保存全局配置」；在表单保存会重排 YAML，不保留原文里的注释。')
        }).catch(function (failure) { setError(String(failure.message || failure)) })
          .finally(function () { setBusy('') })
      }

      function restoreBackup(item) {
        if (busy || !item) return
        setBusy('restore')
        setError('')
        setResult(null)
        setNotice('')
        props.prep('config-restore', {
          kind: 'global', name: item.name, backupSha: item.sha256, expectedSha: meta && meta.sha256,
        }).then(function (data) {
          if (!data || data.ok === false) {
            setResult(data || null)
            setError(errorText(data, '恢复备份失败'))
            return
          }
          setResult(data)
          setConfirmRestore('')
          setNotice('已恢复备份 ' + configBackupTime(item.name) + '；恢复前的当前配置另存为：'
            + (data.backup || '（无旧内容）') + '，需要时可再恢复。')
          setMeta(Object.assign({}, meta, { sha256: data.sha256 }))
          return props.prep('read', { kind: 'global' }).then(function (next) {
            if (!next || next.ok === false) return
            setText(next.text || '')
            setDocument(next.document || null)
            setMeta(next)
            setFormDirty(false)
            loadBackups()
          }).catch(function (failure) {
            setError('备份已恢复，但重新读取配置失败：' + String(failure.message || failure))
          })
        }).catch(function (failure) { setError(String(failure.message || failure)) })
          .finally(function () { setBusy('') })
      }

      const defaults = (boot.configDefaults || {}).global || {}

      return h('div', null,
        h('div', { className: 'rsi-card' },
          h('h3', { className: 'rsi-h3' }, '全局配置'),
          h('p', { className: 'rsi-hint' }, '这里保存全局默认值，会影响之后新建的实验。单次实验的算法参数请在「新建实验 → 搜索与评估」中调整；生成执行包不会改动这里。'),
          h('div', { className: 'rsi-row' },
            h('span', { className: 'rsi-meta' }, meta ? meta.path : '未读取'),
            h('span', { className: 'rsi-meta' }, meta && meta.sha256 ? 'sha ' + shortId(meta.sha256, 12) : ''),
            h('button', { className: 'rsi-btn', type: 'button', onClick: switchFormat, disabled: Boolean(busy) },
              format === 'form' ? '按原文编辑' : '返回字段表单')),
          busy === 'load' ? h('p', { className: 'rsi-loading' }, '正在读取配置…') : null,
          error ? h(ErrorBox, { message: error }) : null,
          notice ? h(Notice, { text: notice }) : null,
          document && format === 'form'
            ? h('div', null, h(ConfigFields, {
              node: document, path: [], defaults: defaults, root: document, loops: boot.loops,
              onChange: function (next) {
                setDocument(next)
                setFormDirty(true)
                setNotice('')
                setResult(null)
                setConfirmRestore('')
              },
            }))
            : format === 'text'
              ? h('textarea', {
                className: 'rsi-textarea', style: { minHeight: '260px' },
                value: text, onChange: function (event) {
                  setText(event.target.value)
                  setNotice('')
                  setResult(null)
                  setConfirmRestore('')
                },
              })
              : h(Empty, { text: '配置读不出或不是 YAML 对象；切到原文模式修正。' }),
          h('div', { className: 'rsi-row', style: { marginTop: '10px' } },
            format === 'text' ? h('button', { className: 'rsi-btn', type: 'button', onClick: parseText, disabled: Boolean(busy) }, '解析原文') : null,
            h('button', { className: 'rsi-btn', type: 'button', onClick: validate, disabled: Boolean(busy) }, '校验'),
            h('button', { className: 'rsi-btn rsi-primary', type: 'button', onClick: save, disabled: Boolean(busy) }, '保存全局配置')),
          format === 'form'
            ? h('p', { className: 'rsi-hint' }, '保存前请确认：表单保存会重排 YAML，不保留原注释；需要保留注释时用原文模式只改值。')
            : h('p', { className: 'rsi-hint' }, '保存前请确认：原文模式保存会按当前文本写入并保留其中的注释；返回字段表单后保存会重排 YAML，不保留原注释。'),
          result && result.warnings && result.warnings.length
            ? h('ul', { className: 'rsi-list' }, result.warnings.map(function (item, index) {
              return h('li', { key: index }, String(item))
            })) : null,
          h('details', { className: 'rsi-fold', style: { marginTop: '12px' } },
            h('summary', null, '配置备份（' + String(backupInfo.total || backups.length) + '）'),
            !backups.length
              ? h('p', { className: 'rsi-hint' }, '还没有可恢复的备份。首次保存前，系统会把当时的全局配置留在 .s2-replay/evolve/workspace/backups；之后每次保存或恢复前也会另存一份。')
              : h('div', null,
                h('p', { className: 'rsi-hint' }, '备份来自以前的保存；恢复会用所选旧内容覆盖当前全局配置，因此只影响之后新建的实验。恢复前会先把当前内容另存一份，可再恢复回来。'),
                h('ul', { className: 'rsi-list' }, backups.map(function (item) {
                  const label = configBackupTime(item.name)
                  return h('li', { key: item.name },
                    h('span', null, label + ' · sha ' + shortId(item.sha256, 12) + ' · ' + String(item.bytes || 0) + ' 字节 '),
                    confirmRestore === item.name
                      ? h('span', null,
                        h('span', { className: 'rsi-hint' }, '确认用这份备份覆盖当前全局配置？'),
                        h('button', { className: 'rsi-btn rsi-primary', type: 'button', disabled: Boolean(busy), onClick: function () { restoreBackup(item) } }, '确认恢复这份备份'),
                        h('button', { className: 'rsi-btn', type: 'button', disabled: Boolean(busy), onClick: function () { setConfirmRestore('') } }, '取消恢复'))
                      : h('button', { className: 'rsi-btn', type: 'button', disabled: Boolean(busy), onClick: function () { setConfirmRestore(item.name); setError(''); setResult(null); setNotice('') } },
                        '恢复此备份（' + label.slice(5, 16) + '）'))
                })),
                backupInfo.total > backups.length
                  ? h('p', { className: 'rsi-hint' }, '只显示最近 ' + String(backups.length) + ' 份，共 ' + String(backupInfo.total) + ' 份。')
                  : null)
          )
        ))
    }

    // ---- 归因分析 --------------------------------------------------------------

    function traceFacts(trace) {
      const facts = Array.isArray(trace && trace.facts) ? trace.facts : []
      return facts.filter(function (item) { return item && item.value }).map(function (item) {
        return item.field + '：' + item.value
      }).join(' · ') || '环境字段未记录'
    }

    function CitationLine(props) {
      const verification = props && props.verification
      if (!verification) return null
      if (!verification.total) return h('p', { className: 'rsi-hint' }, '引文：未提供；不能据此判断归因正确性。')
      return h('p', { className: 'rsi-hint' },
        '引文核验：' + String(verification.matched) + '/' + String(verification.total)
        + ' 条能在 Trace 原文找到（方法 ' + asText(verification.method) + '；只说明原文匹配，不代表因果成立）。')
    }

    function traceReportText(trace) {
      const mode = asText(trace && trace.reportMode)
      const status = asText(trace && trace.reportStatus)
      if (mode === 'off') return '轻量模式（report: off，未生成后台报告）'
      if (status === 'ok') return '后台报告已生成'
      if (status === 'stale') return '后台报告已过期（stale）'
      if (status === 'failed') return '后台报告生成失败（failed）'
      return '报告状态未记录'
    }

    function traceVersionMeta(trace) {
      const parts = []
      if (trace && trace.traceProducer) parts.push('生产者 ' + trace.traceProducer)
      if (trace && trace.traceSchema) parts.push('schema ' + trace.traceSchema)
      if (trace && trace.knowledgeBase && trace.knowledgeBase.rev) {
        parts.push('知识库 ' + trace.knowledgeBase.rev
          + (trace.knowledgeBase.dirty ? '（dirty）' : ''))
      }
      if (trace && trace.topSession) parts.push('顶层会话 ' + shortId(trace.topSession, 14))
      if (trace && (trace.sessions || []).length) {
        parts.push('事件会话 ' + trace.sessions.map(function (item) { return shortId(item, 12) }).join('、'))
      }
      if (trace && trace.revisionCount !== null && trace.revisionCount !== undefined) {
        parts.push('修订记录 ' + String(trace.revisionCount) + ' 条')
      }
      if (trace && trace.factsCount !== null && trace.factsCount !== undefined) {
        parts.push('事实旁路 ' + String(trace.factsCount) + ' 条（不自动加载）')
      }
      return parts.join(' · ') || '版本信息未记录'
    }

    function attributionExploreDraft(result, region) {
      const explanation = (region && region.explanation) || {}
      const problem = asText(explanation.problem) || asText(region && region.description)
      const suggestion = asText(explanation.suggestion) || asText(region && region.change)
      const expected = asText(explanation.expectedBenefit)
      const goal = [
        problem ? '问题：' + problem : '',
        suggestion ? '建议：' + suggestion : '',
        expected ? '预期影响：' + expected + '（未验证）' : '',
      ].filter(Boolean).join('\n')
      return {
        attribution: {
          id: asText(result && result.id),
          snapshotId: asText(result && result.snapshotId),
          sourceId: asText(result && result.sourceId),
        },
        target: asText(region && region.target_kind),
        component: asText(region && region.region),
        goal: goal,
      }
    }

    function validateAttributionSuggestion(result, region, boot) {
      if (!result || !asText(result.id) || !asText(result.snapshotId) || !asText(result.sourceId)) {
        return '归因结果缺少来源标识，不能创建探索实验；请刷新历史结果后重新确认。'
      }
      if (!region || !asText(region.region) || !asText(region.target_kind)) {
        return '归因建议缺少目标或修改范围，不能创建探索实验。'
      }
      if (!boot) {
        return '准备数据不可用，无法确认归因建议的目标与修改范围；请先刷新准备数据。'
      }
      const targets = (boot.targets || []).map(function (item) { return item.id })
      if (targets.indexOf(region.target_kind) < 0) {
        return '目标对象不可用：' + asText(region.target_kind) + '；请检查配置后重试。'
      }
      const regions = (boot.regions || []).filter(function (item) {
        return item.targetKind === region.target_kind
      })
      if (!regions.some(function (item) { return item.id === region.region })) {
        return '修改范围不可用：' + asText(region.region)
          + ' 不属于目标 ' + asText(region.target_kind) + '；请检查配置后重试。'
      }
      return ''
    }

    function TraceEvidence(props) {
      const [data, setData] = React.useState(null)
      const [error, setError] = React.useState('')
      const [busy, setBusy] = React.useState(false)
      function open() {
        if (!props.sha256) {
          setError('缺少历史 Trace 摘要，不能打开原文。')
          return
        }
        setBusy(true)
        setError('')
        props.prep('trace-step', {
          traceId: props.traceId, step: props.step, sha256: props.sha256,
        }).then(function (result) {
          if (!result || result.ok === false) {
            throw new Error(errorText(result, '诊断原文读取失败'))
          }
          setData(result)
        }).catch(function (failure) { setError(String(failure.message || failure)) })
          .finally(function () { setBusy(false) })
      }
      return h('div', null,
        h('button', { className: 'rsi-link', type: 'button', disabled: busy, onClick: open },
          busy ? '正在读取原文…' : '查看 Trace 第 ' + String(props.step) + ' 条上下文'),
        error ? h('p', { className: 'rsi-hint', role: 'alert' }, error) : null,
        data ? h('div', { className: 'rsi-card' },
          h('button', { className: 'rsi-link', type: 'button', onClick: function () { setData(null) } }, '收起原文'),
          (data.events || []).map(function (row) {
            const event = row.event || {}
            return h('div', { key: row.position },
              h('h4', { className: 'rsi-h4' }, '第 ' + String(row.position) + ' 条'
                + (row.position === data.step ? '（引用位置）' : '（相邻上下文）')),
              event.harness_session
                ? h('p', { className: 'rsi-hint' }, '执行会话：' + event.harness_session) : null,
              h('pre', { className: 'rsi-pre' }, JSON.stringify(event, null, 2)))
          })) : null)
    }

    function AttributionResult(props) {
      const result = props.result || {}
      const regions = Array.isArray(result.regions) ? result.regions : []
      const materialSha = {}
      for (const material of result.materials || []) {
        if (material && material.id) materialSha[material.id] = material.sha256 || ''
      }
      return h('div', { className: 'rsi-card' },
        h('div', { className: 'rsi-between' },
          h('h3', { className: 'rsi-h3' }, result.summary ? result.summary.split('\n')[0] : '归因结果'),
          h('div', null,
            h(Pill, { tone: result.engine === 'agent' ? 'warn' : 'ok' },
              TRUST_LABEL[result.trust] || result.trust || '未记录'),
            h('span', { className: 'rsi-meta' }, ' ' + formatAt(result.createdAt)))),
        h('p', { className: 'rsi-meta' },
          '方法：' + dash(result.method) + ' · 来源：' + dash(result.sourceId)
          + ' · 快照：' + shortId(result.snapshotId, 12)),
        result.summary ? h('p', { className: 'rsi-text' }, result.summary) : null,
        (result.materials || []).length ? h('details', { className: 'rsi-fold' },
          h('summary', null, 'Trace 版本与报告状态（' + String(result.materials.length) + '）'),
          h('ul', { className: 'rsi-list' }, result.materials.map(function (material) {
            const current = props.currentSha ? props.currentSha[material.id] : undefined
            const matchText = current === undefined ? '当前 Trace 记录不存在'
              : current === material.sha256 ? '当前文件摘要匹配' : '当前文件摘要已变化'
            return h('li', { key: material.id },
              h('strong', null, material.title || material.id),
              h('div', { className: 'rsi-meta' },
                material.id + ' · 摘要 ' + shortId(material.sha256 || '', 16)
                + ' · ' + traceReportText(material)),
              h('div', { className: 'rsi-hint' }, matchText),
              h('div', { className: 'rsi-hint' }, traceVersionMeta(material)))
          }))) : null,
        regions.length ? h('div', null, regions.map(function (region, index) {
          const explanation = region.explanation || {}
          return h('div', { key: (region.region || index), className: 'rsi-card', style: { marginTop: '10px' } },
            h('h4', { className: 'rsi-h4' }, explanation.title || region.description || region.region),
            explanation.problem ? h('p', { className: 'rsi-text' }, explanation.problem) : null,
            explanation.suggestion ? h('p', { className: 'rsi-text' }, '建议：' + explanation.suggestion) : null,
            explanation.expectedBenefit ? h('p', { className: 'rsi-hint' }, '希望的影响：' + explanation.expectedBenefit + '（未验证）') : null,
            explanation.uncertainty ? h('p', { className: 'rsi-hint' }, '还不能确定：' + explanation.uncertainty) : null,
            h('dl', { className: 'rsi-kv' },
              h('dt', null, '区域'), h('dd', null, dash(region.region)),
              h('dt', null, '文件/范围'), h('dd', null,
                ((region.paths || region.files || []).join('、')) || '未记录'),
              h('dt', null, '完整修改建议'), h('dd', null, dash(region.change)),
              h('dt', null, '引文'), h('dd', null, h(CitationLine, { verification: region.citationVerification }))),
            region.citationVerification && (region.citationVerification.checks || []).length
              ? h('details', { className: 'rsi-fold' }, h('summary', null, '引文位置与 Trace 上下文'),
                (region.citationVerification.checks || []).map(function (check, checkIndex) {
                  return h('div', { key: checkIndex },
                    h('p', { className: 'rsi-hint' },
                      check.traceId + ' · 第 ' + String(check.step) + ' 条 · '
                      + (check.matched ? '原文匹配' : (check.reason || '未匹配'))),
                    check.matched && check.traceId && check.step
                      ? h(TraceEvidence, {
                        prep: props.prep,
                        traceId: check.traceId,
                        step: check.step,
                        sha256: materialSha[check.traceId] || '',
                      }) : null)
                })) : null,
            region.evidence && region.evidence.length
              ? h('details', { className: 'rsi-fold' },
                h('summary', null, '证据（' + region.evidence.length + ' 条）'),
                h('ul', { className: 'rsi-list' }, region.evidence.map(function (item, idx) {
                  return h('li', { key: idx },
                    h('span', { className: 'rsi-meta' }, dash(item.traceId) + ' · ' + (item.hard ? '硬证据' : '线索') + '：'),
                    ' ' + dash(item.evidence))
                }))) : null,
            h('div', { className: 'rsi-row', style: { marginTop: '10px' } },
              h('button', {
                className: 'rsi-btn rsi-primary', type: 'button',
                onClick: function () {
                  if (props.onUseSuggestion) props.onUseSuggestion(result, region)
                },
              }, '按建议创建探索实验'),
              h('span', { className: 'rsi-hint' }, 'Trace 只作归因证据，不会自动加入评估样本。')))
        })) : h(Empty, { text: '这次归因没有可修改区域；结果里写了缺什么证据。' }))
    }

    function AttributionPanel(props) {
      const [traces, setTraces] = React.useState([])
      const [traceErrors, setTraceErrors] = React.useState([])
      const [history, setHistory] = React.useState({ results: [], pending: [], errors: [] })
      const [selected, setSelected] = React.useState([])
      const [task, setTask] = React.useState(null)
      const [busy, setBusy] = React.useState('')
      const [error, setError] = React.useState('')
      const [notice, setNotice] = React.useState('')
      const [loading, setLoading] = React.useState(true)
      const [focusId, setFocusId] = React.useState('')
      const [traceNotice, setTraceNotice] = React.useState('')
      const selectedRef = React.useMemo(function () { return { current: [] } }, [])
      const suggestionGeneration = React.useMemo(function () { return { seq: 0 } }, [])
      const traceRequest = React.useMemo(function () { return { seq: 0 } }, [])
      selectedRef.current = selected
      const currentSha = {}
      for (const trace of traces) {
        if (trace && trace.id) currentSha[trace.id] = trace.sha256 || ''
      }
      const orderedResults = (history.results || []).slice().sort(function (left, right) {
        if (left.id === focusId) return -1
        if (right.id === focusId) return 1
        return 0
      })
      const historyPager = usePager(orderedResults, HISTORY_PAGE_SIZE)
      const tracePager = usePager(traces, TRACE_PAGE_SIZE)

      React.useEffect(function () {
        if (props.initialResult && props.initialResult.id) {
          setFocusId(String(props.initialResult.id))
          if (props.onConsumeInitialResult) props.onConsumeInitialResult()
        }
      }, [props.initialResult])

      function loadTraces() {
        const seq = traceRequest.seq + 1
        traceRequest.seq = seq
        setLoading(true)
        setError('')
        props.prep('traces', {}).then(function (data) {
          if (traceRequest.seq !== seq) return
          if (!data || data.ok === false) throw new Error(errorText(data, 'Trace 列表读取失败'))
          const next = data.traces || []
          setTraces(next)
          setTraceErrors(data.errors || [])
          const byId = {}
          for (const item of next) byId[item.id] = item
          const kept = []
          const removed = []
          const changed = []
          for (const pick of selectedRef.current) {
            const now = byId[pick.id]
            if (!now) {
              removed.push(pick.id)
              continue
            }
            if (asText(now.sha256) !== asText(pick.sha256)) {
              changed.push(pick.id)
              continue
            }
            kept.push({ id: pick.id, sha256: asText(now.sha256) })
          }
          setSelected(kept)
          if (removed.length || changed.length) {
            const parts = []
            if (removed.length) {
              parts.push('已删除的 Trace：' + removed.map(function (id) {
                return shortId(id, 16)
              }).join('、'))
            }
            if (changed.length) {
              parts.push('摘要变化的 Trace：' + changed.map(function (id) {
                return shortId(id, 16)
              }).join('、'))
            }
            setTraceNotice('刷新后已取消选择：' + parts.join('；')
              + '。请重新确认版本后再勾选。')
          } else {
            setTraceNotice('')
          }
        }).catch(function (failure) {
          if (traceRequest.seq === seq) setError(String(failure.message || failure))
        }).finally(function () {
          if (traceRequest.seq === seq) setLoading(false)
        })
      }

      function loadHistory() {
        props.prep('attributions', {}).then(function (data) {
          if (!data || data.ok === false) throw new Error(errorText(data, '归因历史读取失败'))
          setHistory({ results: data.results || [], pending: data.pending || [], errors: data.errors || [] })
        }).catch(function (failure) { setError(String(failure.message || failure)) })
      }

      React.useEffect(function () { loadTraces(); loadHistory() }, [])

      function toggle(trace) {
        const id = trace.id
        setSelected(function (current) {
          const next = current.slice()
          const index = next.findIndex(function (item) { return item.id === id })
          if (index >= 0) next.splice(index, 1)
          else next.push({ id: id, sha256: asText(trace.sha256) })
          return next
        })
      }

      async function openSuggestion(result, region) {
        if (!props.onOpenExplore) {
          setError('当前页面没有探索实验入口，不能按建议创建探索实验。')
          return
        }
        const known = (history.results || []).find(function (item) {
          return item && item.id === result.id
        })
        if (!known || known.snapshotId !== result.snapshotId
          || known.sourceId !== result.sourceId) {
          setError('归因结果已失效或来源不匹配，不能创建探索实验；请刷新归因历史后重新确认。')
          return
        }
        if (!(result.regions || []).some(function (item) {
          return item && item.region === region.region
            && item.target_kind === region.target_kind
        })) {
          setError('归因结果不再包含这个修改范围；请刷新归因历史后重新确认。')
          return
        }
        setError('')
        const generation = suggestionGeneration.seq + 1
        suggestionGeneration.seq = generation
        try {
          const failure = await props.onOpenExplore(result, region)
          if (suggestionGeneration.seq !== generation) return
          if (failure) setError(String(failure))
        } catch (failure) {
          if (suggestionGeneration.seq === generation) {
            setError(String(failure.message || failure))
          }
        }
      }

      function createTask() {
        const byId = {}
        for (const trace of traces) byId[trace.id] = trace
        const stale = selected.find(function (pick) {
          return !byId[pick.id] || asText(byId[pick.id].sha256) !== asText(pick.sha256)
        })
        if (stale) {
          setError('已选 Trace 已删除或版本变化，请刷新 Trace 列表后重新确认。')
          return
        }
        const chosen = selected.map(function (item) {
          return { id: item.id, sha256: asText(item.sha256) }
        })
        if (!chosen.length) {
          setError('至少选择一条 Trace。')
          return
        }
        setBusy('task')
        setError('')
        setTask(null)
        props.prep('attribution-task', { traces: chosen }).then(function (data) {
          if (!data || data.ok === false) throw new Error(errorText(data, '任务生成失败'))
          setTask({ id: data.task && data.task.id, instruction: data.instruction, task: data.task })
          setNotice('归因任务已生成；把指令发到新对话。')
          loadHistory()
        }).catch(function (failure) { setError(String(failure.message || failure)) })
          .finally(function () { setBusy('') })
      }

      function importResult(taskId) {
        setBusy(taskId)
        setError('')
        props.prep('attribution-import', { taskId: taskId }).then(function (data) {
          if (!data || data.ok === false) throw new Error(errorText(data, '导入失败'))
          setNotice('已导入 Agent 归因结果，需要人复核。')
          setTask(null)
          loadHistory()
        }).catch(function (failure) { setError(String(failure.message || failure)) })
          .finally(function () { setBusy('') })
      }

      return h('div', null,
        h('div', { className: 'rsi-card' },
          h('h3', { className: 'rsi-h3' }, '选择 Trace'),
          h('p', { className: 'rsi-hint' },
            '归因从一条或多条诊断 Trace 出发。页面只生成任务与导入结果，不在这里生成提案。'),
          loading ? h('p', { className: 'rsi-loading' }, '正在读取 Trace…') : null,
          error ? h(ErrorBox, { message: error }) : null,
          traceErrors.length ? h('ul', { className: 'rsi-list' }, traceErrors.map(function (item) {
            return h('li', { key: item.id }, shortId(item.id) + '：' + item.error)
          })) : null,
          traces.length ? h('table', { className: 'rsi-table' },
            h('thead', null, h('tr', null,
              h('th', { scope: 'col' }, '选择'),
              h('th', { scope: 'col' }, 'Trace 短名 / ID'),
              h('th', { scope: 'col' }, '来源与环境'),
              h('th', { scope: 'col' }, '已记录归因'))),
            h('tbody', null, tracePager.items.map(function (item) {
              return h('tr', { key: item.id },
                h('td', null, h('input', {
                  type: 'checkbox', disabled: loading,
                  checked: selected.some(function (pick) { return pick.id === item.id }),
                  onChange: function () { toggle(item) },
                })),
                h('td', null,
                  h('strong', null, item.title || '(无摘要)'),
                  h('div', { className: 'rsi-meta' }, item.id + ' · ' + formatAt(item.createdAt))),
                h('td', null,
                  h('div', { className: 'rsi-meta' }, traceFacts(item)),
                  h('div', { className: 'rsi-hint' }, traceReportText(item)),
                  h('details', { className: 'rsi-fold' },
                    h('summary', null, '版本、会话与报告'),
                    h('p', { className: 'rsi-hint' }, traceVersionMeta(item)),
                    h('p', { className: 'rsi-hint' }, '知识库版本：'
                      + dash((item.knowledgeBase || {}).rev)
                      + ((item.knowledgeBase || {}).dirty ? ' · dirty' : '')),
                    item.reportBasisSeq !== null && item.reportBasisSeq !== undefined
                      ? h('p', { className: 'rsi-hint' }, '报告依据：序号 '
                        + String(item.reportBasisSeq) + ' · 版本 '
                        + dash(item.reportBasisVersion)) : null)),
                h('td', null, String(item.recordedAttributions || 0) + ' 条'))
            }))) : (!loading ? h(Empty, { text: '没有可读的 Trace。' }) : null),
          traces.length ? h(Paginator, {
            page: tracePager.page, pages: tracePager.pages, total: tracePager.total,
            setPage: tracePager.setPage,
          }) : null,
          traceNotice ? h('p', { className: 'rsi-hint', role: 'status' }, traceNotice) : null,
          h('div', { className: 'rsi-row', style: { marginTop: '10px' } },
            h('button', {
              className: 'rsi-btn', type: 'button', disabled: loading,
              onClick: loadTraces,
            }, loading ? '正在刷新…' : '刷新 Trace'),
            h('button', { className: 'rsi-btn rsi-primary', type: 'button', disabled: !selected.length || busy === 'task', onClick: createTask },
              busy === 'task' ? '正在生成…' : '生成归因任务'),
            h('span', { className: 'rsi-hint' },
              '已选 ' + String(selected.length) + ' 条（全部页面）')),
          notice ? h(Notice, { text: notice }) : null,
          task ? h('div', null,
            h(AgentAction, { instruction: task.instruction, root: props.source && props.source.base ? props.source.base.replace(/[\\/]\.s2-replay[\\/].*$/, '') : '' }),
            h('p', { className: 'rsi-hint' }, 'Agent 写回后，在下面「待导入」里导入。')) : null),
        h(AgentStatus, {
          tasks: (history.pending || []).map(function (item) {
            return Object.assign({}, item, {
              taskId: item.id, name: '归因任务 · ' + shortId(item.id, 10),
            })
          }),
          busy: busy,
          onImport: function (taskId) { importResult(taskId) },
        }),
        h('div', { className: 'rsi-card' },
          h('h3', { className: 'rsi-h3' }, '历史归因结果'),
          focusId ? h('p', { className: 'rsi-hint' }, '已定位到归因结果：' + focusId) : null,
          (history.results || []).length
            ? h('div', null,
              historyPager.items.map(function (item) {
                return h(AttributionResult, {
                  key: item.id, result: item, prep: props.prep, currentSha: currentSha,
                  onUseSuggestion: openSuggestion,
                })
              }),
              h(Paginator, { page: historyPager.page, pages: historyPager.pages, total: historyPager.total, setPage: historyPager.setPage }))
            : h(Empty, { text: '还没有导入过归因结果。' }),
          (history.errors || []).length ? h('ul', { className: 'rsi-list' }, history.errors.map(function (item) {
            return h('li', { key: item.id }, shortId(item.id) + '：' + item.error)
          })) : null))
    }

    // ---- 提案管理 --------------------------------------------------------------

    function VersionTree(props) {
      const versions = versionRows(props.versions)
      if (!versions.length) return h(Empty, { text: '这条提案还没有记录的版本。' })
      return h('div', null,
        h('p', { className: 'rsi-hint' }, '版本按记录顺序编号；不按时间推断父子关系。只有记录里写出的父版本才显示。'),
        h('ol', { className: 'rsi-tree' }, versions.map(function (item) {
          const selected = props.selectedEventId === item.eventId
          return h('li', { key: item.eventId, className: 'rsi-tree-node' + (selected ? ' rsi-selected' : '') },
            h('button', {
              className: 'rsi-tree-btn', type: 'button', 'aria-pressed': selected ? 'true' : 'false',
              onClick: function () { props.onSelect && props.onSelect(item.eventId) },
            },
            h('span', { className: 'rsi-vtag' }, item.label),
            h('span', { style: { minWidth: 0 } },
              h('strong', null, item.name || item.summary || '未命名版本'),
              h('div', { className: 'rsi-meta' }, shortId(item.eventId, 18) + ' · ' + formatAt(item.at)),
              h('div', { className: 'rsi-meta' }, decisionLabel(item.decision) + ' · '
                + (item.headline || (item.change && item.change.headline) || '未记录改动')),
              item.hasCandidate ? h('span', { className: 'rsi-tag' }, '有候选正文') : h('span', { className: 'rsi-tag' }, '无候选正文'))),
            h('div', { className: 'rsi-hint', style: { margin: '4px 0 0 40px' } }, item.parentText))
        })))
    }

    function ProposalList(props) {
      const proposals = props.proposals || []
      const pager = usePager(proposals, PAGE_SIZE)
      if (!proposals.length) {
        return h(Empty, { text: props.emptyText || '还没有提案快照。先在「生成提案」里让 Agent 产生一个，或跑一次验证实验。' })
      }
      return h('div', null, pager.items.map(function (item) {
        const selected = props.selectedId === item.proposalId
        return h('div', { key: item.proposalId, className: 'rsi-proposal-block' },
          h('div', {
            className: 'rsi-proposal-row', role: 'button', tabIndex: 0,
            'aria-pressed': selected ? 'true' : 'false',
            onClick: function () { props.onSelect(item.proposalId) },
            onKeyDown: function (event) {
              if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault()
                props.onSelect(item.proposalId)
              }
            },
          },
          h('div', { className: 'rsi-between' },
            h('strong', null, item.name || '(未命名提案)'),
            h('span', null,
              h(Pill, { tone: decisionTone(item.decision) }, decisionLabel(item.decision)),
              h('span', { className: 'rsi-meta' }, ' ' + String(item.versionCount || 0) + ' 个版本'))),
          h('div', { className: 'rsi-meta' }, item.proposalId + ' · ' + (item.headline || '未记录改动')),
          item.problem ? h('div', { className: 'rsi-hint' }, '问题：' + item.problem) : null,
          (item.deliveries || []).map(function (p) { return h('a', { key: p.url, className: 'rsi-tag', href: p.url, target: '_blank', rel: 'noreferrer', onClick: function (e) { e.stopPropagation() } }, '合并请求 PR · #' + p.number + ' · ' + prStateLabel(p.state)) }),
          h('div', { className: 'rsi-meta' },
            '目标：' + dash(item.target) + ' · 区域：' + dash(item.component)
            + ' · 最近记录：' + formatAt(item.at))),
          selected ? h('div', {
            className: 'rsi-card', style: { marginTop: '8px' },
            onClick: function (event) { event.stopPropagation() },
            onKeyDown: function (event) { event.stopPropagation() },
          }, h(VersionTree, {
            versions: (props.detail && props.detail.proposalId === item.proposalId
              ? props.detail.versions : item.versions),
            selectedEventId: props.selectedEventId,
            onSelect: props.onVersion,
          })) : null)
      }), h(Paginator, { page: pager.page, pages: pager.pages, total: pager.total, setPage: pager.setPage }))
    }

    function deliveryValidationText(delivery) {
      if (!delivery) return ''
      if (delivery.match === false) return 'PR 代码已变化，原验证不再适用'
      if (delivery.validation_applicable === true) return ''
      if (delivery.validation_applicable !== false) return '验证状态未记录'
      const original = delivery.proposal_ref && delivery.proposal_ref.base_rev
      const actual = delivery.base_sha || delivery.baseRefOid
      if (!original || !actual) return '验证状态未记录'
      return original === actual ? '尚未实验验证' : '新基线尚未重新验证'
    }

    function remoteHost(value) {
      const text = String(value || '').trim()
      if (!text) return ''
      let rest = text
      const scheme = /^[A-Za-z][A-Za-z0-9+.-]*:\/\//.exec(text)
      if (scheme) {
        rest = text.slice(scheme[0].length)
      } else {
        const scp = /^[^@/]+@([^:/]+):/.exec(text)
        if (scp) return scp[1].toLowerCase()
        if (/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(text)) return 'github.com'
        return ''
      }
      const authority = rest.split('/')[0]
      const hostPart = authority.includes('@') ? authority.slice(authority.lastIndexOf('@') + 1) : authority
      return hostPart.replace(/^\[([^\]]+)\].*$/, '$1').replace(/:\d+$/, '').toLowerCase()
    }

    function capabilityForUrl(profiles, url) {
      const host = remoteHost(url)
      if (!host || !Array.isArray(profiles)) return null
      const matchesHost = function (item) {
        return (item.hosts || []).some(function (value) { return String(value).toLowerCase() === host })
      }
      const profile = profiles.find(function (item) { return !item.broken && matchesHost(item) })
        || profiles.find(matchesHost)
      if (!profile) return {
        platform: '', platform_name: '', status_supported: false, status_ready: false,
        native_delivery_supported: false, agent_delivery_supported: true,
        reason: '本机没有对应平台的 PR 适配器', install_hint: '',
      }
      return {
        platform: profile.id || '', platform_name: profile.name || '',
        status_supported: !!profile.status_supported, status_ready: !!profile.status_ready,
        native_delivery_supported: !!profile.native_delivery_supported,
        agent_delivery_supported: profile.agent_delivery_supported !== false,
        reason: profile.reason || '', install_hint: profile.install_hint || '',
      }
    }

    function targetCapability(form) {
      if (!form) return null
      if (form.targetRemote && form.capabilities && form.capabilities[form.targetRemote]) {
        return form.capabilities[form.targetRemote]
      }
      const url = form.targetRemote && form.remotes ? form.remotes[form.targetRemote] : form.targetRepo
      return capabilityForUrl(form.platforms, url)
    }

    function capabilityText(capability) {
      if (!capability) return ''
      const label = capability.platform_name || capability.platform || ''
      const prefix = label ? label + '：' : ''
      let text = capability.status_ready
        ? prefix + '状态可自动查询。'
        : prefix + '状态暂不可自动查询（' + (capability.reason || '条件未就绪') + '）。'
      if (!capability.native_delivery_supported) {
        text += '该平台不支持原生 PR 创建，交付使用 Agent 任务。'
      } else {
        text += '原生 PR 创建仅保留给已有兼容接口，本页面使用 Agent 任务。'
      }
      if (!capability.status_ready) {
        text += '仍可生成 Agent 任务；创建后登记链接，条件就绪后再刷新状态。'
      }
      return text
    }

    function trackingCapabilityHint(item) {
      const capability = item && item.capability
      if (!capability || capability.status_ready) return ''
      let text = '状态查询不可用：' + (capability.reason || '本机条件未就绪') + '。'
      if (capability.install_hint) text += capability.install_hint + '。'
      return text + '链接与历史状态会保留；可打开链接人工确认，部署侧补好条件后再刷新。'
    }

    function PRTracking(props) {
      const [history, setHistory] = React.useState(props.item.deliveries || [])
      const [busy, setBusy] = React.useState(false)
      const [error, setError] = React.useState('')
      React.useEffect(function () { setHistory(props.item.deliveries || []) }, [props.item])
      function refresh(key) {
        setBusy(true); setError('')
        props.prep('proposal-prs', { proposalId: props.item.proposalId, refresh: true, prKey: key }).then(function (data) {
          if (!data || data.ok === false) throw new Error(errorText(data, 'PR 查询失败'))
          setHistory(data.deliveries || []); setError(data.warning || '')
          if (props.onRefresh) props.onRefresh()
        }).catch(function (failure) { setError(String(failure.message || failure)) }).finally(function () { setBusy(false) })
      }
      return h('section', { className: 'rsi-card', 'aria-label': 'PR 追踪' },
        h('div', { className: 'rsi-between' }, h('h3', { className: 'rsi-h3' }, 'PR 追踪'),
          h('button', { className: 'rsi-btn', disabled: busy, onClick: function () { refresh() } }, busy ? '正在查询…' : '刷新 PR 状态')),
        error || props.item.prWarning ? h(ErrorBox, { message: error || props.item.prWarning }) : null,
        !history.length ? h('p', { className: 'rsi-hint' }, '暂无 PR 关联。已有历史交付记录可通过刷新登记。') : null,
        history.map(function (item) {
          const confirmed = item.match === true || item.match === false
          const validation = confirmed ? deliveryValidationText(item) || '原实验结论仍适用' : '修改一致性与验证适用性尚未确认'
          const capabilityHint = trackingCapabilityHint(item)
          return h('article', { key: item.url, className: 'rsi-fold' },
            h('div', { className: 'rsi-row' },
              h('a', { href: item.url, target: '_blank', rel: 'noreferrer' }, (item.title || 'PR') + ' #' + item.number),
              h(Pill, null, prStateLabel(item.state)),
              h('span', null, prDraftLabel(item.draft)),
              h('button', { className: 'rsi-btn', disabled: busy, onClick: function () { refresh(item.pr_key) } }, '刷新此 PR')),
            h('p', { className: 'rsi-meta' }, '审查状态（Review）：' + prReviewLabel(item.review) + ' · 自动检查（CI）：' + ({ success: '通过', failure: '失败', pending: '进行中', none: '无检查' }[item.ci] || '未知')),
            h('p', { className: 'rsi-hint' }, validation),
            capabilityHint ? h('p', { className: 'rsi-hint' }, capabilityHint) : null,
            item.last_error ? h(ErrorBox, { message: '查询失败：' + (item.last_error.message || item.last_error.code) + '；最后成功查询：' + formatAt(item.last_success_at) }) : null,
            item.artifact_error || item.assessment_error ? h(ErrorBox, { message: item.artifact_error || item.assessment_error }) : null,
            h('details', null, h('summary', null, '版本与关联详情'),
              h('p', null, '目标：' + item.repo + ' → ' + (item.target_branch || '分支未知')),
              h('p', null, '合入冲突：' + (item.conflict === true ? '存在' : item.conflict === false ? '无' : '未知')),
              h('p', { className: 'rsi-meta' }, '最近查询：' + formatAt(item.attempted_at || item.checked_at) + ' · 最后成功：' + formatAt(item.last_success_at)),
              h('p', { className: 'rsi-meta' }, '最新提交（Head）：' + (item.head_sha || '未知') + '\n基线提交（Base）：' + (item.base_sha || '未知')),
              h('p', null, '修改与提案：' + (item.match === true ? '一致' : item.match === false ? '已变化，需要重新验证' : '尚未确认')),
              (item.references || []).filter(function (r) { return r.kind === 'proposal' }).map(function (r) {
                return h('button', { className: 'rsi-btn', key: r.store + r.id, onClick: function () { if (props.onOpenProposal) props.onOpenProposal(r.id) } }, '查看提案：' + r.id)
              })))
        }))
    }

    function ProposalDelivery(props) {
      const [result, setResult] = React.useState(null)
      const [form, setForm] = React.useState(null)
      const [busy, setBusy] = React.useState(false)
      const [error, setError] = React.useState('')
      const [repo, setRepo] = React.useState('')
      const [number, setNumber] = React.useState('')
      const [prUrl, setPrUrl] = React.useState('')
      function act(action, payload) {
        setBusy(true); setError('')
        return props.prep(action, Object.assign({ proposalId: props.item.proposalId }, payload || {}))
          .then(function (data) {
            if (!data || data.ok === false) throw new Error(errorText(data, '交付准备失败'))
            setResult(data)
            if ((data.delivery || data.existing || data.taskId) && props.onRefresh) props.onRefresh()
            return data
          }).catch(function (e) { setError(String(e.message || e)); return null })
          .finally(function () { setBusy(false) })
      }
      function begin() {
        act('proposal-pr-agent-defaults').then(function (data) {
          if (!data) return
          setForm(data)
        })
      }
      const remoteOptions = form && (form.remoteOptions || Object.keys(form.remotes || {}).map(function (name) {
        return { name: name, fetchUrls: [form.remotes[name]], pushUrls: [], branches: [], defaultBranch: '' }
      })) || []
      const targetRemote = form && remoteOptions.find(function (item) { return item.name === form.targetRemote })
      const capability = targetCapability(form)
      return h('div', null,
        h('div', { className: 'rsi-row' },
          h('button', { className: 'rsi-btn rsi-primary', onClick: props.onVerify }, '验证提案'),
          h('button', { className: 'rsi-btn rsi-primary', disabled: busy, onClick: begin }, busy ? '正在检查…' : '创建 PR'),
          h('button', { className: 'rsi-btn', onClick: props.onDerive }, '派生新提案')),
        error ? h(ErrorBox, { message: error }) : null,
        result && result.warning ? h(ErrorBox, { message: result.warning }) : null,
        form ? h('section', { className: 'rsi-card', 'aria-label': '创建 PR 任务' },
          h('h3', null, '让 Agent 创建 PR'),
          form.root ? h('p', { className: 'rsi-meta' }, '检测仓库：' + form.root + ' · 当前分支：' + (form.currentBranch || 'detached HEAD')) : null,
          h('p', null, form.detection),
          capabilityText(capability) ? h('p', { className: 'rsi-hint' }, capabilityText(capability)) : null,
          h('p', { className: 'rsi-hint' }, '核对目标后生成指令。Agent 会检查目标基线、认证和已有 PR，并根据真实改动自动撰写标题与正文；此页面不会直接调用 GitHub。'),
          h('div', { className: 'rsi-form-grid' },
            h(Field, { label: '目标远端', hint: '列出当前仓库的全部远端；也可以选择自定义地址。' },
              h('select', { className: 'rsi-select', value: form.targetRemote || '', disabled: busy, 'aria-label': '目标远端',
                onChange: function (e) {
                  const name = e.target.value
                  const item = remoteOptions.find(function (row) { return row.name === name })
                  setForm(Object.assign({}, form, { targetRemote: name,
                    targetRepo: item ? item.fetchUrls[0] || '' : form.targetRepo,
                    targetBranch: item ? item.defaultBranch || '' : form.targetBranch }))
                  setResult(null)
                },
              }, h('option', { value: '' }, '自定义仓库地址'), remoteOptions.map(function (item) {
                return h('option', { key: item.name, value: item.name }, item.name + ' · ' + (item.fetchUrls || []).join('、'))
              }))),
            [['targetRepo', '目标仓库'], ['targetBranch', '目标分支']].map(function (field) {
              return h(Field, { key: field[0], label: field[1] }, h('input', {
                className: 'rsi-input', value: form[field[0]] || '', disabled: busy, 'aria-label': field[1],
                list: field[0] === 'targetBranch' ? 'rsi-pr-target-branches' : undefined,
                onChange: function (e) { setForm(Object.assign({}, form, { [field[0]]: e.target.value }, field[0] === 'targetRepo' ? { targetRemote: '' } : {})); setResult(null) },
              }))
            }),
            h('datalist', { id: 'rsi-pr-target-branches' }, ((targetRemote && targetRemote.branches) || []).map(function (branch) {
              return h('option', { key: branch, value: branch })
            })),
            h(Field, { label: '来源远端' }, h('select', { className: 'rsi-select', value: form.sourceRemote || '', disabled: busy, 'aria-label': '来源远端',
              onChange: function (e) { setForm(Object.assign({}, form, { sourceRemote: e.target.value })); setResult(null) },
            }, h('option', { value: '' }, '请选择'), Object.keys(form.remotes || {}).map(function (remote) {
              return h('option', { key: remote, value: remote }, remote + ' · ' + form.remotes[remote])
            })))),
          h('details', { className: 'rsi-fold' }, h('summary', null, '已检测远端（' + remoteOptions.length + '）'),
            remoteOptions.map(function (item) { return h('div', { key: item.name },
              h('strong', null, item.name),
              h('p', null, 'fetch：' + (item.fetchUrls || []).join('、')),
              h('p', null, 'push：' + (item.pushUrls || []).join('、'))) })),
          h('button', { className: 'rsi-btn rsi-primary', disabled: busy || !form.targetRepo || !form.targetBranch || !form.sourceRemote,
            onClick: function () { act('proposal-pr-agent-task', { targetRepo: form.targetRepo, targetBranch: form.targetBranch, sourceRemote: form.sourceRemote }) },
          }, '生成 PR 指令')) : null,
        result && result.request && result.instruction ? h('section', { className: 'rsi-card' },
          h('h3', null, 'PR 任务已生成'),
          h(AgentAction, { instruction: result.instruction, root: props.root })) : null,
        h('details', { className: 'rsi-fold' },
          h('summary', null, '导出补丁与手动关联 PR'),
          h('button', { className: 'rsi-btn', onClick: function () { act('proposal-export') } }, '导出补丁与交付命令'),
          result && result.instruction ? h('pre', { className: 'rsi-code' }, result.instruction) : null,
          h('details', { className: 'rsi-fold' }, h('summary', null, '手动关联已有 PR'),
            h('input', { className: 'rsi-input', placeholder: 'owner/repo', value: repo, onChange: function (e) { setRepo(e.target.value) } }),
            h('input', { className: 'rsi-input', placeholder: 'PR 编号', value: number, onChange: function (e) { setNumber(e.target.value) } }),
            h('input', { className: 'rsi-input', placeholder: 'PR / MR 链接（也可填写上面的 GitHub 仓库与编号）', value: prUrl, onChange: function (e) { setPrUrl(e.target.value) } }),
            h('button', { className: 'rsi-btn', onClick: function () { act('proposal-delivery', { repo: repo, number: Number(number), url: prUrl }) } }, '核对并关联 PR'))))
    }

    function ProposalDetail(props) {
      const item = props.item
      if (!item) return h(Empty, { text: '先在上面的提案列表里选一条。' })
      const records = item.records || []
      const source = item.source || {}
      const sourceText = source.kind === 'algorithm' ? '候选取自候选来源' : Object.keys(source).filter(function (key) { return source[key] })
        .map(function (key) { return key + '=' + source[key] }).join(' · ')
      const attribution = item.workbench && item.workbench.attribution
      const missing = []
      if (!item.summary) missing.push('摘要')
      if (!item.target) missing.push('目标对象')
      if (!item.component) missing.push('改动区域')
      if (!item.decision) missing.push('判定结果')
      if (!records.length) missing.push('尚未实验验证')
      const latest = (item.versions || []).slice(-1)[0] || {}
      if (latest.legacy) missing.push('历史记录缺少已核验补丁，不能直接验证或交付')
      if (!(item.evidence || []).length) missing.push('来源证据')
      if (!sourceText) missing.push('来源记录')
      if (!(attribution && attribution.id)) missing.push('关联归因')
      return h('div', { className: 'rsi-card' },
        h('h3', { className: 'rsi-h3' }, '提案详情'),
        h('dl', { className: 'rsi-kv' },
          h('dt', null, '提案编号'), h('dd', null, item.proposalId),
          h('dt', null, '摘要'), h('dd', null, dash(item.summary)),
          h('dt', null, '预期'), h('dd', null, dash(item.expected || latest.expected)),
          h('dt', null, '风险'), h('dd', null, dash(item.risk || latest.risk)),
          h('dt', null, '回滚'), h('dd', null, dash(item.rollback || latest.rollback)),
          (item.hypothesis || latest.hypothesis)
            ? h('dt', null, '假设') : null,
          (item.hypothesis || latest.hypothesis)
            ? h('dd', null, item.hypothesis || latest.hypothesis) : null,
          h('dt', null, '判定结果'), h('dd', null, decisionLabel(item.decision)),
          h('dt', null, '目标对象'), h('dd', null, dash(item.target)),
          h('dt', null, '改动区域'), h('dd', null, dash(item.component)),
          h('dt', null, '状态'), h('dd', null, statusLabel(item.status)),
          h('dt', null, '来源证据'), h('dd', null, (item.evidence || []).join('、') || '未记录'),
          h('dt', null, '来源记录'), h('dd', null, sourceText || '未记录'),
          h('dt', null, '关联归因'), h('dd', null, attribution && attribution.id
            ? h('span', null, shortId(attribution.id, 16) + (attribution.snapshotId ? ' · 快照 ' + shortId(attribution.snapshotId, 10) : ''),
              props.onOpenAttribution ? h('button', { className: 'rsi-link', type: 'button',
                onClick: function () { props.onOpenAttribution(attribution) } }, ' 查看归因结果') : null)
            : '未记录'),
          h('dt', null, '记录版本'), h('dd', null, String(item.versionCount || 0) + ' 个'),
          h('dt', null, '改动摘要'), h('dd', null, dash(item.headline))),
        h('details', { className: 'rsi-fold' }, h('summary', null, '完整修改、版本与基础检查'),
          h('p', { className: 'rsi-meta' }, '基线：' + (latest.baseRev || '未知') + ' · 补丁：' + (latest.patchSha256 || '未知')),
          h('p', null, '父提案：' + (latest.parent || '无') + ' · 子提案：' + (item.children || []).join('、')),
          h('p', null, '修改文件：' + (latest.files || []).join('、')),
          h('ul', null, (item.checks || []).map(function (check, index) {
            return h('li', { key: index }, check.name + '：' + (check.passed ? '通过' : '未通过'))
          })),
          h(DiffView, { diff: latest.diff })),
        h('h4', { className: 'rsi-h4' }, '验证结果'),
        records.length ? h('table', { className: 'rsi-table' },
          h('thead', null, h('tr', null,
            h('th', { scope: 'col' }, '实验'),
            h('th', { scope: 'col' }, '判定'),
            h('th', { scope: 'col' }, 'baseline / candidate'),
            h('th', { scope: 'col' }, '配对 b/c/n'),
            h('th', { scope: 'col' }, '原因'))),
          h('tbody', null, records.map(function (row) {
            const evaluation = row.evaluation || {}
            const paired = evaluation.paired || {}
            return h('tr', { key: row.eventId || row.experimentId },
              h('td', null, props.onOpenValidationEvent && row.eventId
                ? h('button', { className: 'rsi-link', type: 'button',
                  onClick: function () { props.onOpenValidationEvent(row.eventId) } },
                  shortId(row.experimentId || row.eventId, 22))
                : shortId(row.experimentId || row.eventId, 22)),
              h('td', null, decisionLabel(row.decision || evaluation.decision)),
              h('td', null, formatScore(evaluation.baselineScore) + ' / ' + formatScore(evaluation.candidateScore)),
              h('td', null, [paired.b, paired.c, paired.n].map(function (value) {
                return value === undefined || value === null ? '—' : String(value)
              }).join(' / ')),
              h('td', null, dash(evaluation.reason)))
          }))) : h(Empty, { text: '没有记录的验证结果。' }),
        missing.length ? h('p', { className: 'rsi-hint' }, '未记录：' + missing.join('、') + '。这些字段不推断。') : null)
    }

    function ProposalPanel(props) {
      const proposals = props.proposals || []
      const candidates = []
      ;(props.searches || []).forEach(function (search) {
        ;(search.candidateRows || []).forEach(function (item) {
          candidates.push({ key: JSON.stringify([search.eventId, item.run_id, item.arm || '', item.candidate_id]), search: search, item: item })
        })
      })
      const [mode, setMode] = React.useState(props.initialMode || 'list')
      const [prFilter, setPrFilter] = React.useState('all')
      const [batchItems, setBatchItems] = React.useState({})
      const [batchTarget, setBatchTarget] = React.useState('')
      const [batchPreview, setBatchPreview] = React.useState(null)
      const [batchValidation, setBatchValidation] = React.useState(null)
      const [batchDelivery, setBatchDelivery] = React.useState(null)
      const [batchForm, setBatchForm] = React.useState({ id: '', samples: '', runner: '', judge: '', policy: '', targetRepo: '', sourceRemote: '' })
      const [selectedId, setSelectedId] = React.useState(props.initialProposalId || '')
      const [selectedEventId, setSelectedEventId] = React.useState(props.initialEventId || '')
      const [compareWith, setCompareWith] = React.useState('baseline')
      const [compareResult, setCompareResult] = React.useState(null)
      const [mainRefs, setMainRefs] = React.useState([])
      const [detail, setDetail] = React.useState(null)
      const [detailError, setDetailError] = React.useState('')
      const [detailPhase, setDetailPhase] = React.useState('idle')
      const [detailNonce, setDetailNonce] = React.useState(0)
      const [tasks, setTasks] = React.useState([])
      const [taskInstruction, setTaskInstruction] = React.useState('')
      const [attributionResults, setAttributionResults] = React.useState([])
      const [error, setError] = React.useState('')
      const [notice, setNotice] = React.useState('')
      const [busy, setBusy] = React.useState('')
      function selectedBatchItems() {
        return proposals.filter(function (row) { return batchItems[row.proposalId] })
          .map(function (row) { return { proposalEventId: batchItems[row.proposalId] } })
      }
      function batchAction(action, payload, accept) {
        setBusy(action); setError('')
        props.prep(action, Object.assign({ items: selectedBatchItems() }, payload)).then(function (data) {
          if (!data || data.ok === false) throw new Error(errorText(data, '组合操作失败'))
          accept(data)
          if (props.onRefresh) props.onRefresh()
        }).catch(function (failure) { setError(String(failure.message || failure)) })
          .finally(function () { setBusy('') })
      }
      const [form, setForm] = React.useState({
        name: '', requirement: '', target: 'skill', component: '',
        attributionId: '', proposalId: '',
      })
      const [generationSource, setGenerationSource] = React.useState('candidate')
      const [candidateKey, setCandidateKey] = React.useState('')
      const selectedCandidate = candidates.find(function (item) { return item.key === candidateKey })
      const generationContext = JSON.stringify([generationSource, candidateKey, selectedCandidate && selectedCandidate.item.text_digest, form])
      const activeGeneration = React.useMemo(function () { return { current: '' } }, [])
      activeGeneration.current = generationContext
      React.useEffect(function () { setTaskInstruction('') }, [generationContext])

      React.useEffect(function () {
        if (!selectedId) return undefined
        let alive = true
        setDetailPhase('loading')
        setDetailError('')
        props.rpc('rsi-proposal', { sessionId: props.sessionId, proposalId: selectedId, refresh: props.refreshKey > 0 })
          .then(function (data) {
            if (!alive) return
            setDetail(data)
            setDetailPhase('ready')
            const versions = (data && data.versions) || []
            if (!selectedEventId && versions.length) setSelectedEventId(versions[versions.length - 1].eventId)
          })
          .catch(function (failure) {
            if (!alive) return
            setDetailPhase('error')
            setDetailError(String(failure.message || failure))
          })
        return function () { alive = false }
      }, [selectedId, props.refreshKey, detailNonce])

      React.useEffect(function () {
        props.prep('proposal-refs', {}).then(function (data) { if (data && data.ok) setMainRefs(data.refs || []) }).catch(function () {})
        props.prep('proposal-tasks', {}).then(function (data) {
          if (data && data.ok !== false) setTasks(data.tasks || [])
        }).catch(function () {})
      }, [props.refreshKey])

      function selectProposal(id) {
        setSelectedId(id)
        if (id !== selectedId) setSelectedEventId('')
        setCompareWith('baseline')
        setCompareResult(null)
        setMode('detail')
      }

      function openCompare(eventId) {
        setMode('compare')
        setSelectedEventId(eventId || selectedEventId)
        setCompareResult(null)
      }

      function compare() {
        if (!selectedId || !selectedEventId || compareWith === 'baseline') return
        const selectedRef = mainRefs.find(function (ref) { return ref.id === compareWith })
        setBusy('compare')
        setError('')
        setCompareResult(null)
        props.prep('proposal-compare', { proposalId: selectedId, eventA: selectedEventId, eventB: compareWith,
          target: selectedRef ? compareWith : undefined }).then(function (data) {
          setCompareResult(data)
          if (!data || data.ok === false) setError(errorText(data, '比较失败'))
        }).catch(function (failure) { setError(String(failure.message || failure)) })
          .finally(function () { setBusy('') })
      }

      function loadAttributions() {
        props.prep('attributions', {}).then(function (data) {
          if (data && data.ok !== false) setAttributionResults(data.results || [])
        }).catch(function () {})
      }

      function createTask() {
        const requestContext = generationContext
        if (generationSource === 'proposal' && !form.proposalId) {
          setError('请选择要派生的父提案。')
          return
        }
        if (generationSource === 'candidate' && (!selectedCandidate || !selectedCandidate.item.text_digest)) {
          setError('请选择有正文哈希的搜索候选；缺少来源登记的实验需要先补齐搜索记录。')
          return
        }
        setBusy('task')
        setError('')
        const attribution = form.attributionId
          ? attributionResults.find(function (item) { return item.id === form.attributionId })
          : null
        const payload = generationSource === 'candidate' ? {
          experimentId: selectedCandidate.search.experimentId,
          searchEventId: selectedCandidate.search.eventId,
          runId: selectedCandidate.item.run_id,
          candidateId: selectedCandidate.item.candidate_id,
          textDigest: selectedCandidate.item.text_digest,
          requirement: form.requirement, name: form.name,
          proposalId: form.proposalId || '',
        } : {
          derive: generationSource === 'proposal',
          name: form.name, requirement: form.requirement,
          target: form.target, component: form.component,
          proposalId: form.proposalId || '',
          attribution: attribution ? {
            id: attribution.id, snapshotId: attribution.snapshotId, sourceId: attribution.sourceId,
          } : null,
        }
        props.prep(generationSource === 'candidate' ? 'candidate-proposal' : 'proposal-task', payload).then(function (data) {
          if (activeGeneration.current !== requestContext) { setBusy(''); return }
          if (!data || data.ok === false) throw new Error(errorText(data, '任务生成失败'))
          setTasks(function (current) {
            return [{
              taskId: data.taskId, proposalId: data.proposalId, name: data.name,
              written: false, imported: false,
            }].concat(current.filter(function (item) { return item.taskId !== data.taskId }))
          })
          setNotice('提案任务已生成；把指令发到新对话，写回后回这里导入。')
          setTaskInstruction(data.instruction || '')
          setError('')
          props.prep('proposal-tasks', {}).then(function (next) {
            if (next && next.ok !== false) setTasks(next.tasks || [])
          }).catch(function () {})
          setBusy('')
          return data
        }).catch(function (failure) {
          if (activeGeneration.current === requestContext) setError(String(failure.message || failure))
          setBusy('')
        })
      }

      function importTask(taskId) {
        setBusy(taskId)
        setError('')
        props.prep('proposal-import', { taskId: taskId }).then(function (data) {
          if (!data || data.ok === false) throw new Error(errorText(data, '导入失败'))
          setNotice('已导入提案 ' + (data.name || data.proposalId) + '。')
          setTasks(function (current) {
            return current.map(function (item) {
              return item.taskId === taskId ? Object.assign({}, item, { imported: true }) : item
            })
          })
          if (props.onRefresh) props.onRefresh()
        }).catch(function (failure) { setError(String(failure.message || failure)) })
          .finally(function () { setBusy('') })
      }

      React.useEffect(function () {
        if (mode === 'generate') loadAttributions()
      }, [mode])

      const current = proposals.find(function (item) { return item.proposalId === selectedId }) || null
      const detailReady = Boolean(detail && detail.proposalId === selectedId)
      const versions = detailReady ? detail.versions : (current && current.versions) || []
      const selectedVersion = versions.find(function (item) { return item.eventId === selectedEventId })
        || versions[versions.length - 1] || null
      function retryDetail() {
        setDetailError('')
        setDetailPhase('loading')
        setDetailNonce(function (value) { return value + 1 })
      }

      let body = null
      if (mode === 'list') {
        body = h('div', { className: 'rsi-card' },
          h('h3', { className: 'rsi-h3' }, '提案一览'),
          h('p', { className: 'rsi-hint' }, '名称取摘要第一行；点开看记录里的真实版本，不按时间编造父子关系。'),
          h('div', { className: 'rsi-row' },
            h('label', null, 'PR 状态 ', h('select', { className: 'rsi-select', value: prFilter, onChange: function (e) { setPrFilter(e.target.value) } },
              ['all', 'open', 'merged', 'closed', 'unknown', 'none'].map(function (value) { return h('option', { key: value, value: value }, prStateLabel(value)) }))),
            h('button', { className: 'rsi-btn', disabled: busy === 'prs', onClick: function () {
              setBusy('prs'); setError('')
              props.prep('proposal-prs', { refresh: true }).then(function (data) {
                if (!data || data.ok === false) throw new Error(errorText(data, 'PR 查询失败'))
                setError(data.warning || ''); if (props.onRefresh) props.onRefresh()
              }).catch(function (failure) { setError(String(failure.message || failure)) }).finally(function () { setBusy('') })
            } }, busy === 'prs' ? '正在刷新…' : '批量刷新 PR')),
          error ? h(ErrorBox, { message: error }) : null,
          props.proposalsError
            ? h(ErrorBox, { message: props.proposalsError })
            : h(ProposalList, {
              emptyText: prFilter === 'all' ? undefined : '没有符合所选 PR 状态的提案。',
              proposals: proposals.filter(function (item) { const prs = item.deliveries || []; return prFilter === 'all' || (prFilter === 'none' ? !prs.length : prs.some(function (p) { return p.state === prFilter })) }), selectedId: selectedId, detail: detail,
              selectedEventId: selectedEventId,
              onSelect: selectProposal,
              onVersion: function (eventId) { openCompare(eventId) },
            }))
      } else if (mode === 'batch') {
        body = h('div', { className: 'rsi-card' },
          h('h3', { className: 'rsi-h3' }, '组合提案预览'),
          h('p', { className: 'rsi-hint' }, '选择固定版本，按列表顺序应用到目标 Commit。冲突、重复和整体 Diff 以实际 Git 结果为准。'),
          proposals.map(function (proposal) {
            const versions = proposal.versions || []
            const selected = batchItems[proposal.proposalId] || ''
            return h('div', { className: 'rsi-row', key: proposal.proposalId },
              h('label', null, h('input', { type: 'checkbox', checked: Boolean(selected),
                onChange: function (event) {
                  const version = versions[versions.length - 1]
                  setBatchItems(function (current) { return Object.assign({}, current,
                    { [proposal.proposalId]: event.target.checked && version ? version.eventId : '' }) })
                  setBatchPreview(null)
                } }), proposal.name || proposal.proposalId),
              selected ? h('select', { className: 'rsi-select', value: selected,
                onChange: function (event) {
                  setBatchItems(function (current) { return Object.assign({}, current,
                    { [proposal.proposalId]: event.target.value }) })
                  setBatchPreview(null)
                } }, versions.map(function (version) {
                  return h('option', { key: version.eventId, value: version.eventId },
                    version.eventId + ' · ' + (version.baseRev || '基线未记录'))
                })) : null)
          }),
          h('label', null, '目标 Commit ', h('input', { className: 'rsi-input', value: batchTarget,
            onChange: function (event) { setBatchTarget(event.target.value); setBatchPreview(null) } })),
          h('button', { className: 'rsi-btn rsi-primary', type: 'button', disabled: busy === 'batch',
            onClick: function () {
              batchAction('proposal-batch-preview', { targetSha: batchTarget }, function (data) {
                setBatchPreview(data); setBatchValidation(null); setBatchDelivery(null)
              })
            } }, busy === 'batch' ? '正在组合…' : '检查组合'),
          error ? h(ErrorBox, { message: error }) : null,
          batchPreview ? h('div', null,
            h('p', { className: 'rsi-meta' }, '目标：' + batchPreview.manifest.targetSha
              + ' · 组合确认码：' + batchPreview.confirmation),
            h(DiffView, { diff: batchPreview.combinedDiff }),
            (batchPreview.items || []).map(function (item) { return h('details', { key: item.proposalId },
              h('summary', null, item.proposalId + ' · ' + item.patchSha256),
              h(DiffView, { diff: item.diff })) }),
            h('h4', { className: 'rsi-h4' }, '组合正式验证'),
            [['id', '验证 ID'], ['samples', '样本 ID（逗号分隔）'],
              ['runner', 'Runner argv JSON'], ['judge', 'Judge JSON 路径'],
              ['policy', 'Policy 文件路径']].map(function (field) {
                return h('label', { key: field[0] }, field[1], h('input', {
                  className: 'rsi-input', value: batchForm[field[0]],
                  onChange: function (event) { setBatchForm(function (current) {
                    return Object.assign({}, current, { [field[0]]: event.target.value })
                  }) },
                }))
              }),
            h('button', { className: 'rsi-btn', type: 'button', disabled: Boolean(busy),
              onClick: function () {
                batchAction('proposal-batch-validate', {
                  targetSha: batchTarget, id: batchForm.id,
                  samples: batchForm.samples.split(',').map(function (s) { return s.trim() }).filter(Boolean),
                  runner: batchForm.runner, judge: batchForm.judge, policy: batchForm.policy,
                }, function (data) { setBatchValidation(data); setBatchDelivery(null) })
              } }, '运行组合验证'),
            batchValidation ? h('div', null,
              h('p', { className: 'rsi-meta' }, '整体判定：' + (batchValidation.record.decision || '未记录')
                + ' · 记录：' + batchValidation.output),
              h('p', { className: 'rsi-meta' }, '配对结果 b/c/n：'
                + ['b', 'c', 'n'].map(function (key) {
                  const value = (batchValidation.record.conclusion || {})[key]
                  return value === undefined || value === null ? '未记录' : String(value)
                }).join('/')
                + ' · 质量变化：' + ((batchValidation.record.conclusion || {}).delta_q === undefined
                  ? '未记录' : String(batchValidation.record.conclusion.delta_q))),
              h('h4', { className: 'rsi-h4' }, '创建一个 PR'),
              [['targetRepo', '目标仓库 owner/repo'], ['sourceRemote', '来源远端']].map(function (field) {
                return h('label', { key: field[0] }, field[1], h('input', {
                  className: 'rsi-input', value: batchForm[field[0]],
                  onChange: function (event) { setBatchForm(function (current) {
                    return Object.assign({}, current, { [field[0]]: event.target.value })
                  }) },
                }))
              }),
              h('button', { className: 'rsi-btn', type: 'button', disabled: Boolean(busy),
                onClick: function () {
                  batchAction('proposal-batch-prepare', { validationId: batchForm.id,
                    targetRepo: batchForm.targetRepo, sourceRemote: batchForm.sourceRemote },
                  function (data) { setBatchDelivery(data) })
                } }, '预览 PR 交付'),
              batchDelivery ? h('div', null,
                h('p', { className: 'rsi-meta' }, batchDelivery.plan.title + ' · ' + batchDelivery.plan.targetRepo),
                h('pre', { className: 'rsi-pre' }, batchDelivery.plan.body),
                h('button', { className: 'rsi-btn rsi-primary', type: 'button', disabled: Boolean(busy),
                  onClick: function () {
                    batchAction('proposal-batch-create', { confirmed: true,
                      planId: batchDelivery.plan.id, confirmation: batchDelivery.confirmation },
                    function (data) { setNotice('已创建 PR：' + data.url
                      + (data.warning ? '。' + data.warning : '')); setBatchDelivery(null) })
                  } }, '确认创建草稿合并请求（Draft PR）')) : null) : null) : null)
      } else if (mode === 'compare') {
        const comparePanel = compareWith === 'baseline'
          ? h('div', null,
            detailPhase === 'error' && !detailReady
              ? h('div', null,
                h(ErrorBox, { message: '版本详情读取失败：' + detailError }),
                h('button', { className: 'rsi-btn', type: 'button', onClick: retryDetail }, '重试读取版本详情'))
              : detailPhase === 'loading' && !detailReady
                ? h('p', { className: 'rsi-hint' }, '正在读取版本详情…')
                : h('div', null,
                  h('p', { className: 'rsi-hint' }, selectedVersion && selectedVersion.change
                    && selectedVersion.change.basis === 'candidate-text'
                    ? '这是由记录里的候选正文计算出的差异，不是原始补丁。'
                    : '这是记录里的 Baseline→当前版本补丁，不是重新计算的差异。'),
                  h(DiffView, {
                    diff: selectedVersion && selectedVersion.diff,
                    emptyText: '这条版本没有记录 Diff；可切到另一版本比较，或查看详情。',
                  })))
          : h('div', null,
            h('div', { className: 'rsi-row' },
              h('button', { className: 'rsi-btn rsi-primary', type: 'button', disabled: busy === 'compare', onClick: compare },
                busy === 'compare' ? '正在比较…' : '查看对比'),
              h('span', { className: 'rsi-hint' }, '比较完整候选文件状态，不会修改提案或当前检出。'),
              mainRefs.some(function (ref) { return ref.id === compareWith && ref.remote }) ? h('button', { className: 'rsi-btn', disabled: busy === 'fetch', onClick: function () {
                setBusy('fetch'); props.prep('proposal-refresh-main', { target: compareWith }).then(function (data) {
                  if (!data || !data.ok) throw new Error(errorText(data, '刷新失败')); setMainRefs(data.refs); setCompareResult(null)
                }).catch(function (e) { setError(String(e.message || e)) }).finally(function () { setBusy('') })
              } }, '刷新远端 main') : null,
              h('span', { className: 'rsi-meta' }, '最后获取：' + formatAt((mainRefs.find(function (r) { return r.id === compareWith }) || {}).fetchedAt))),
            compareResult && compareResult.ok === false
              ? h(ErrorBox, { message: errorText(compareResult, '比较失败') })
              : null,
            compareResult && compareResult.ok
              ? h('div', null,
                h('p', { className: 'rsi-hint' }, compareResult.basis === 'git-tree'
                  ? (compareResult.application
                    ? '完整候选状态与 ' + (compareResult.label || '所选版本') + ' 比较。差异可能包含 main 后续演进的反向变化；请分别查看下方两份改动。'
                    : '完整候选状态与 ' + (compareResult.label || '所选版本') + ' 比较。')
                  : '历史记录缺少完整文件状态；此处仅比较补丁文本。'),
                compareResult.comparisonSha ? h('p', { className: 'rsi-meta' }, '对比版本：' + compareResult.comparisonSha + ' · 提案基线：' + compareResult.baseSha) : null,
                compareResult.application ? h('div', null,
                  h('p', { className: 'rsi-banner' }, compareResult.application.applies ? '原补丁仍可应用到所选 main。' : '原补丁与所选 main 冲突，未修改任何文件。'),
                  (compareResult.application.conflicts || []).map(function (c, index) { return h(ErrorBox, { key: index, message: c.file + '：' + c.reason }) }),
                  h('p', { className: 'rsi-hint' }, compareResult.validationApplicable ? '所选版本与原始基线相同。' : '原验证仅适用于原始基线；在这个 main 版本上尚未重新验证。'),
                  h('details', { className: 'rsi-fold' }, h('summary', null, '提案自身改动'), h(DiffView, { diff: compareResult.ownDiff })),
                  h('details', { className: 'rsi-fold' }, h('summary', null, 'main 相对提案基线的演进'), h(DiffView, { diff: compareResult.mainDiff }))) : null,
                compareResult.identical
                  ? h('p', { className: 'rsi-text' }, '两个版本内容相同。')
                  : h(DiffView, { diff: compareResult.diff }))
              : null)
        body = h('div', { className: 'rsi-card' },
          h('h3', { className: 'rsi-h3' }, '改动对比'),
          current ? h('p', { className: 'rsi-meta' }, current.name + ' · ' + current.proposalId) : null,
          versions.length
            ? h('div', null,
              h('div', { className: 'rsi-form-grid' },
                h(Field, { label: '版本', tip: '从记录里的快照选择；版本不是按时间推断的父子链。' },
                  h('select', {
                    className: 'rsi-select', value: selectedEventId,
                    onChange: function (event) { setSelectedEventId(event.target.value); setCompareResult(null) },
                  }, versions.map(function (item, index) {
                    return h('option', { key: item.eventId, value: item.eventId },
                      versionLabel(index) + ' · ' + shortId(item.eventId, 14) + ' · ' + formatAt(item.at))
                  }))),
                h(Field, { label: '对比对象', tip: '默认与 Baseline（改动前）对比；也可以选另一条记录版本。' },
                  h('select', {
                    className: 'rsi-select', value: compareWith,
                    onChange: function (event) { setCompareWith(event.target.value); setCompareResult(null) },
                  }, h('option', { value: 'baseline' }, 'Baseline（提案原始版本）'),
                    mainRefs.map(function (ref) { return h('option', { key: ref.id, value: ref.id }, ref.label + (ref.sha ? ' · ' + shortId(ref.sha, 8) : ' · 尚未获取')) }),
                    proposals.filter(function (p) { return p.proposalId !== selectedId }).map(function (p) { return h('option', { key: p.proposalId, value: p.latestEventId }, '其他提案 · ' + p.name) }),
                    versions.filter(function (item) { return item.eventId !== selectedEventId }).map(function (item) {
                      return h('option', { key: item.eventId, value: item.eventId },
                        '另一版本 · ' + shortId(item.eventId, 14))
                    })))),
              selectedVersion ? h('div', { className: 'rsi-banner' },
                h('strong', null, selectedVersion.name || selectedVersion.summary || '当前版本'),
                h('div', { className: 'rsi-meta' },
                  shortId(selectedVersion.eventId, 18) + ' · ' + formatAt(selectedVersion.at)
                  + ' · ' + decisionLabel(selectedVersion.decision)
                  + ' · ' + (selectedVersion.headline
                    || (selectedVersion.change && selectedVersion.change.headline) || '未记录改动'))) : null,
              comparePanel)
            : h(Empty, { text: '还没有版本；先在提案一览里选一条。' }),
          error ? h(ErrorBox, { message: error }) : null)
      } else if (mode === 'detail') {
        body = h('div', null,
          detail && detail.proposalId === selectedId ? h(ProposalDelivery, { key: selectedId, item: detail, prep: props.prep,
            root: props.source && (props.source.root || (props.source.base || '').replace(/[\\/]\.s2-replay[\\/].*$/, '')),
            onRefresh: props.onRefresh,
            onVerify: function () { if (props.onVerify) props.onVerify(detail) },
            onDerive: function () { setGenerationSource('proposal'); setForm({ name: detail.name, requirement: '', target: detail.target, component: detail.component, attributionId: '', proposalId: detail.proposalId }); setMode('generate') },
          }) : null,
          detail && detail.proposalId === selectedId ? h(PRTracking, { key: 'prs-' + selectedId, item: detail, prep: props.prep, onRefresh: props.onRefresh, onOpenProposal: function (id) { selectProposal(id); setMode('detail') } }) : null,
          detail && detail.proposalId === selectedId ? h(CandidateSource, { key: 'source-' + selectedId, item: detail, prep: props.prep, onOpenCandidate: props.onOpenCandidate }) : null,
          h(ProposalDetail, {
            item: (detail && detail.proposalId === selectedId) ? detail : current,
            onOpenValidationEvent: props.onOpenValidationEvent,
            onOpenAttribution: props.onOpenAttribution,
          }))
      } else {
        body = h('div', null,
          h('div', { className: 'rsi-card' },
            h('h3', { className: 'rsi-h3' }, '生成提案'),
            h('p', { className: 'rsi-hint' }, '选择搜索候选或已有提案作为来源，Agent 根据已有材料确定修改内容并检查；你可以补充限制，无需编写修改方案。生成的指令交给 Agent，完成后回这里导入。'),
            h(Field, { label: '提案来源' },
              h('select', { className: 'rsi-select', value: generationSource, 'aria-label': '提案来源',
                onChange: function (event) { setGenerationSource(event.target.value); setTaskInstruction(''); setError(''); setForm(function (current) { return Object.assign({}, current, { name: '', requirement: '', proposalId: '', attributionId: '' }) }) },
              }, h('option', { value: 'candidate' }, '从搜索候选生成'), h('option', { value: 'proposal' }, '从已有提案派生'), h('option', { value: 'manual' }, '手工提出改动'))),
            generationSource === 'proposal' ? h('div', { className: 'rsi-banner' },
              h('p', null, 'Agent 会读取父提案的修改、目标与已记录证据，审查后确定需要补充的修改。没有修改依据时会说明原因，不生成无依据的提案。'),
              form.proposalId ? h('div', null, '目标对象：' + targetLabel(form.target) + ' · 修改范围：' + form.component) : null) : null,
            generationSource === 'candidate' ? h('div', { className: 'rsi-card' },
              h(Field, { label: '搜索候选' }, h('select', {
                className: 'rsi-select', value: candidateKey, 'aria-label': '搜索候选',
                onChange: function (event) { setCandidateKey(event.target.value); setTaskInstruction(''); setError(''); setForm(function (current) { return Object.assign({}, current, { name: '', requirement: '', proposalId: '' }) }) },
              }, h('option', { value: '' }, '请选择搜索候选'), candidates.map(function (row) {
                return h('option', { key: row.key, value: row.key, disabled: !row.item.text_digest },
                  traceTitle(row.search) + ' · ' + row.item.run_id + ' · ' + (row.item.arm || '') + ' · ' + row.item.candidate_id + (!row.item.text_digest ? '（缺少正文哈希）' : ''))
              }))),
              !candidates.length ? h('p', { className: 'rsi-hint' }, '暂无已登记的搜索候选。已执行的手工或包实验需要先补齐搜索记录；不用手工重写候选内容。') : null,
              selectedCandidate ? h('div', { className: 'rsi-banner' },
                h('div', null, '目标对象：' + targetLabel(selectedCandidate.search.target)),
                h('div', null, '修改范围：' + selectedCandidate.search.component),
                h('p', { className: 'rsi-hint' }, '根据候选自动带入；生成任务时会核对原始正文与哈希。搜索评分不代表正式验证通过。')) : null) : null,
            h('div', { className: 'rsi-form-grid' },
              h(Field, { label: '提案名称', hint: generationSource === 'candidate' ? '可选；留空时按候选自动命名。' : generationSource === 'proposal' ? '可选；留空时沿用父提案名称。' : '名称只用于识别；修改内容变化会生成新提案编号。' },
                h('input', {
                  className: 'rsi-input', value: form.name, 'aria-label': '提案名称',
                  onChange: function (event) { setForm(function (current) { return Object.assign({}, current, { name: event.target.value }) }) },
                })),
              generationSource === 'manual' ? h(Field, { label: '目标对象' },
                h('select', {
                  className: 'rsi-select', value: form.target, 'aria-label': '提案目标对象',
                  onChange: function (event) { setForm(function (current) { return Object.assign({}, current, { target: event.target.value, component: '' }) }) },
                }, (props.boot && props.boot.targets || []).map(function (item) {
                  return h('option', { key: item.id, value: item.id }, targetLabel(item.id))
                }))) : null,
              generationSource === 'manual' ? h(Field, { label: '修改范围' },
                h('select', {
                  className: 'rsi-select', value: form.component, 'aria-label': '提案修改范围',
                  onChange: function (event) { setForm(function (current) { return Object.assign({}, current, { component: event.target.value }) }) },
                }, h('option', { value: '' }, '请选择'),
                  (props.boot && props.boot.regions || []).filter(function (item) {
                    return item.targetKind === form.target
                  }).map(function (item) {
                    return h('option', { key: item.id, value: item.id }, regionPublic(item).label + ' · ' + regionPublic(item).description)
                  }))) : null,
              generationSource === 'manual' ? h(Field, { label: '关联归因结果', hint: attributionHint(attributionResults, form.attributionId) },
                h('select', {
                  className: 'rsi-select', value: form.attributionId, 'aria-label': '关联归因结果',
                  onChange: function (event) { setForm(function (current) { return Object.assign({}, current, { attributionId: event.target.value }) }) },
                }, h('option', { value: '' }, '不关联'),
                  attributionResults.map(function (item) {
                    const full = asText(item.summary || item.id)
                    return h('option', { key: item.id, value: item.id, title: full },
                      shortLabel(full, 24) + ' · ' + shortId(item.id, 8))
                  }))) : null,
              h(Field, { label: generationSource === 'proposal' ? '父提案' : '作为已有提案的新版本', hint: generationSource === 'proposal' ? '必选；修改范围和已有材料取自此提案。' : '可选；选空则按名称生成新的提案编号。' },
                h('select', {
                  className: 'rsi-select', value: form.proposalId, 'aria-label': '作为已有提案的新版本',
                  onChange: function (event) {
                    const id = event.target.value
                    const found = proposals.find(function (item) { return item.proposalId === id })
                    setForm(function (current) {
                      return Object.assign({}, current, {
                        proposalId: id,
                        name: found ? found.name : current.name,
                        target: generationSource === 'proposal' && found ? found.target : current.target,
                        component: generationSource === 'proposal' && found ? found.component : current.component,
                      })
                    })
                  },
                }, h('option', { value: '' }, '新提案'),
                  proposals.map(function (item) {
                    return h('option', { key: item.proposalId, value: item.proposalId },
                      item.proposalId + ' · ' + item.name)
                  }))),
              h(Field, { wide: true, label: generationSource === 'manual' ? '改动要求' : '补充要求（选填）', hint: generationSource === 'proposal' ? '留空时由 Agent 根据父提案确定修改方案，无需自己编写。' : generationSource === 'candidate' ? '留空即按原始候选生成；也可以补充保留现有接口等限制。' : null },
                h('textarea', {
                  className: 'rsi-textarea', value: form.requirement, 'aria-label': '改动要求',
                  onChange: function (event) { setForm(function (current) { return Object.assign({}, current, { requirement: event.target.value }) }) },
                }))),
            error ? h(ErrorBox, { message: error }) : null,
            notice ? h(Notice, { text: notice }) : null,
            h('div', { className: 'rsi-row' },
              h('button', { className: 'rsi-btn rsi-primary', type: 'button', disabled: busy === 'task' || (generationSource === 'candidate' && (!selectedCandidate || !selectedCandidate.item.text_digest)) || (generationSource === 'proposal' && !form.proposalId), onClick: createTask },
                busy === 'task' ? '正在生成任务…' : '生成提案任务')),
            taskInstruction ? h(AgentAction, {
              instruction: taskInstruction,
              root: props.source && props.source.base
                ? props.source.base.replace(/[\\/]\.s2-replay[\\/].*$/, '') : '',
            }) : null),
          h(AgentStatus, { tasks: tasks, busy: busy, onImport: importTask }))
      }

      return h('div', null,
        h('div', { className: 'rsi-subtabs', role: 'tablist', 'aria-label': '提案管理分区' },
          [['list', '提案一览'], ['batch', '组合预览'], ['compare', '改动对比'], ['detail', '提案详情'], ['generate', '生成提案']].map(function (item) {
            return h('button', {
              key: item[0], className: 'rsi-subtab', type: 'button',
              'aria-pressed': mode === item[0] ? 'true' : 'false',
              onClick: function () {
                if ((item[0] === 'compare' || item[0] === 'detail') && !selectedId && proposals.length) {
                  selectProposal(proposals[0].proposalId)
                  setMode(item[0])
                  return
                }
                setMode(item[0])
              },
            }, item[1])
          })),
        detailPhase === 'error' && mode !== 'compare'
          ? h('div', null,
            h(ErrorBox, { message: detailError }),
            h('button', { className: 'rsi-btn', type: 'button', onClick: retryDetail }, '重试读取版本详情'))
          : null,
        body)
    }

    // ---- 验证实验：记录、详情与对比 ----------------------------------------------

    function MetricHelp(props) {
      const entry = props.guide && props.guide[props.id]
      if (!entry) return null
      return h('details', { className: 'rsi-fold' },
        h('summary', null, props.label || '指标说明'),
        h('dl', { className: 'rsi-kv' },
          h('dt', null, '是什么'), h('dd', null, entry.what || '未记录'),
          h('dt', null, '怎么算'), h('dd', null, entry.how || '未记录'),
          h('dt', null, '为什么重要'), h('dd', null, entry.why || '未记录'),
          h('dt', null, '如何影响选择或评估'), h('dd', null, entry.effect || '未记录')))
    }

    function StageTrack(props) {
      const stages = props.stages || []
      if (!stages.length) return h('p', { className: 'rsi-hint' }, '没有阶段记录。')
      return h('ol', { className: 'rsi-list' }, stages.map(function (stage, index) {
        const empty = stage.state === 'empty'
        return h('li', { key: stage.id || index },
          h('div', { className: 'rsi-between' },
            h('strong', null, stage.label || stage.id || ('阶段 ' + (index + 1))),
            h(Pill, { tone: empty ? '' : 'ok' }, empty ? '暂无记录' : (stage.state || '已记录'))),
          stage.summary ? h('p', { className: 'rsi-hint' }, String(stage.summary)) : null,
          (stage.fields || []).length
            ? h('details', { className: 'rsi-fold' }, h('summary', null, '字段与证据'),
              h('ul', { className: 'rsi-list' }, (stage.fields || []).map(function (field, fieldIndex) {
                return h('li', { key: fieldIndex }, String(field))
              }))) : null)
      }))
    }

    function HistoryList(props) {
      const history = props.history || []
      if (!history.length) return h('p', { className: 'rsi-hint' }, '没有事件记录。')
      return h('ul', { className: 'rsi-list' }, history.map(function (row, index) {
        return h('li', { key: row.eventId || index },
          h('details', { className: 'rsi-fold' },
            h('summary', null, formatAt(row.at) + ' · ' + (row.kind || '事件') + ' · ' + (row.summary || '')),
            row.truncated ? h('p', { className: 'rsi-hint' }, '内容超过 4KB，长字符串已截断。') : null,
            h('pre', { className: 'rsi-pre' }, JSON.stringify(row.data || {}, null, 2))))
      }))
    }

    function TrustPanel(props) {
      const trust = props.trust
      if (!trust || !Array.isArray(trust.items)) return null
      const tone = { high: 'ok', medium: 'warn', low: 'bad' }[trust.level] || ''
      return h('section', { className: 'rsi-card' },
        h('div', { className: 'rsi-between' },
          h('h3', { className: 'rsi-h3' }, '这次实验能信几分'),
          h(Pill, { tone: tone }, TRUST_LEVEL_LABEL[trust.level] || trust.level || '未判断')),
        h('dl', { className: 'rsi-kv' }, trust.items.map(function (item) {
          const value = item.value === null || item.value === undefined
            ? (TRUST_STATE_LABEL[item.state] || item.state || '缺失') : String(item.value)
          return h('div', { key: item.key },
            h('dt', null, item.label || item.key),
            h('dd', null, value,
              h('span', { className: 'rsi-hint' }, ' · ' + (TRUST_STATE_LABEL[item.state] || item.state || ''),
                item.note ? ' · ' + item.note : '')))
        })),
        (trust.warnings || []).length
          ? h('ul', { className: 'rsi-list' }, trust.warnings.map(function (text, index) {
            return h('li', { key: index }, text)
          })) : null)
    }

    function ConditionTable(props) {
      const rows = props.rows || []
      const experiments = props.experiments || []
      if (!rows.length) return h('p', { className: 'rsi-hint' }, '没有条件记录。')
      const grouped = {}
      for (const row of rows) {
        const group = String(row.group || 'other')
        if (!grouped[group]) grouped[group] = []
        grouped[group].push(row)
      }
      return h('div', null, Object.keys(grouped).map(function (group) {
        return h('div', { key: group, style: { marginBottom: '10px' } },
          h('h4', { className: 'rsi-h4' }, conditionGroupLabel(group)),
          h('table', { className: 'rsi-table' },
            h('thead', null, h('tr', null,
              h('th', { scope: 'col' }, '条件'),
              experiments.map(function (item, index) {
                return h('th', { key: index, scope: 'col' },
                  (index === 0 ? 'A' : 'B') + ' · ' + (item.experimentId || item.eventId || '实验'))
              }),
              h('th', { scope: 'col' }, '说明'))),
            h('tbody', null, grouped[group].map(function (row) {
              const present = row.present || []
              return h('tr', { key: row.key },
                h('th', { scope: 'row' }, row.label || row.key),
                experiments.map(function (_item, index) {
                  return h('td', { key: index },
                    present[index]
                      ? (typeof row.values[index] === 'string'
                        ? row.values[index] : JSON.stringify(row.values[index]))
                      : h('span', { className: 'rsi-hint' }, '未记录'),
                    h('span', { className: 'rsi-hint' }, ' · ' +
                      compareSourceLabel((row.sources || [])[index])))
                }),
                h('td', null, !present.some(Boolean) ? '双方未记录'
                  : !present.every(Boolean) ? '一侧未记录'
                    : row.differs ? '两侧不同' : '相同'))
            }))))
      }))
    }

    function ResultMetricTable(props) {
      const metrics = props.metrics || []
      const experiments = props.experiments || []
      const visible = metrics.filter(function (row) {
        return row.present && (row.present[0] || row.present[1])
      })
      const missing = metrics.filter(function (row) {
        return !row.present || (!row.present[0] && !row.present[1])
      })
      return h('section', { className: 'rsi-card' },
        h('h3', { className: 'rsi-h3' }, '实验结果'),
        h('p', { className: 'rsi-hint' },
          '数值直接取自实验记录；差值 = B − A，变化率 = 差值 / |A|。可比性不足时仍给算术差值，并在说明里标注。'),
        visible.length ? h('table', { className: 'rsi-table' },
          h('thead', null, h('tr', null,
            h('th', { scope: 'col' }, '指标'),
            experiments.map(function (item, index) {
              return h('th', { key: index, scope: 'col' },
                (index === 0 ? 'A' : 'B') + ' · ' + (item.experimentId || item.eventId || '实验'))
            }),
            h('th', { scope: 'col' }, '差值（B − A）'),
            h('th', { scope: 'col' }, '变化率'),
            h('th', { scope: 'col' }, '说明'))),
          h('tbody', null, visible.map(function (row) {
            return h('tr', { key: row.id },
              h('th', { scope: 'row' },
                row.label || row.id,
                h(MetricHelp, { guide: props.guide, id: row.id, label: '指标说明' }),
                h('div', { className: 'rsi-hint' },
                  (DIRECTION_LABEL[row.direction] || row.direction || '方向未记录'))),
              experiments.map(function (_item, index) {
                return h('td', { key: index },
                  row.present[index] ? metricValueText(row.values[index])
                    : h('span', { className: 'rsi-hint' }, '未记录'))
              }),
              h('td', null, formatDelta(row.delta)),
              h('td', null, formatRate(row.rate)),
              h('td', { className: 'rsi-hint' }, row.note || ''))
          })))
          : h('p', { className: 'rsi-hint' }, '两次实验都没有可比的数值指标。'),
        missing.length ? h('p', { className: 'rsi-hint' },
          '缺失指标：' + missing.map(function (row) { return row.label || row.id }).join('、')) : null)
    }

    function CompareStats(props) {
      const stats = props.stats
      if (!stats) {
        return h('section', { className: 'rsi-card' }, h('h3', { className: 'rsi-h3' }, '统计判断'),
          h('p', { className: 'rsi-hint' }, '这份记录未提供统计结果，暂时无法判断。'))
      }
      const significance = stats.significance || {}
      const interval = stats.confidenceInterval || {}
      return h('section', { className: 'rsi-card' },
        h('h3', { className: 'rsi-h3' }, '统计判断'),
        h('p', { className: 'rsi-text' }, !stats.available || significance.state === 'unknown' || !significance.state
          ? '证据不足，暂时无法判断'
          : significance.state === 'significant'
            ? '差异达到统计显著' + (significance.favored ? '，方向有利于 ' + significance.favored : '')
            : '差异尚未达到统计显著'),
        significance.reason ? h('p', { className: 'rsi-hint' }, significance.reason) : null,
        !stats.available
          ? h('ul', { className: 'rsi-list' }, (stats.reasons || []).map(function (reason, index) {
            return h('li', { key: index }, reason)
          }))
          : h('div', null,
            h('p', null, '逐样本差值（B − A）的 95% 置信区间：[' +
              metricValueText(interval.low === undefined ? interval[0] : interval.low) + ', ' +
              metricValueText(interval.high === undefined ? interval[1] : interval.high) +
              ']，n = ' + String(stats.n) + '。'),
            stats.binary ? h('p', null, 'B 胜 ' + String(stats.binary.wins) + ' 个样本、负 '
              + String(stats.binary.losses) + ' 个；单侧精确 McNemar p = '
              + metricValueText(stats.binary.oneSidedP) + '（假设：B 优于 A）。') : null,
            significance.pValue !== undefined
              ? h('p', null, '双侧精确配对检验 p = ' + String(significance.pValue)
                + '；判断门槛 α = ' + String(significance.alpha)) : null,
            (stats.warnings || []).map(function (text, index) {
              return h('p', { key: index, className: 'rsi-hint' }, text)
            })),
        h('p', { className: 'rsi-hint' }, stats.note || ''),
        h('details', { className: 'rsi-fold' }, h('summary', null, '统计口径'),
          h('p', null, '未达到显著不等于没有改善，达到显著也不代表收益很大。'),
          h('p', null, '这里是探索性比较，不替代实验的正式接受决定；未校正重复比较。')))
    }

    function CompareView(props) {
      const data = props.data || {}
      const experiments = data.experiments || []
      const snapshots = data.snapshots || []
      const checks = (data.comparability && data.comparability.checks) || []
      const verdict = (data.comparability && data.comparability.verdict) || '未判断'
      const perSample = data.perSample || {}
      return h('div', null,
        h('div', { className: 'rsi-grid' }, experiments.map(function (item, index) {
          const snapshot = snapshots[index] || {}
          return h('div', { className: 'rsi-card', key: item.eventId || index },
            h('p', { className: 'rsi-hint' }, (index === 0 ? 'A' : 'B') + ' · '
              + compareSourceLabel(snapshot.source)),
            h('h3', { className: 'rsi-h3' }, item.title || '(未命名实验)'),
            h('p', { className: 'rsi-meta' }, (item.eventId || '—') + ' · ' + phaseLabel(item.phase)
              + ' · ' + formatAt(item.at)),
            h('p', { className: 'rsi-hint' }, item.phase === 'search'
              ? '停止原因：' + (item.stopReason || '未记录')
              : '判定：' + decisionLabel(item.decision)))
        })),
        h('section', { className: 'rsi-card' },
          h('h3', { className: 'rsi-h3' }, '可比性结论'),
          h('p', { className: 'rsi-text' }, verdict),
          checks.length ? h('ul', { className: 'rsi-list' }, checks.map(function (check) {
            return h('li', { key: check.id },
              h(Pill, { tone: check.level === 'error' ? 'bad' : check.level === 'warn' ? 'warn' : '' },
                check.title || check.id),
              ' ' + (check.detail || ''))
          })) : h('p', { className: 'rsi-hint' }, '没有发现条件差异。'),
          (data.missing || []).filter(function (item) {
            return (item.items || []).length
          }).length ? h('ul', { className: 'rsi-list' }, (data.missing || []).filter(function (item) {
            return (item.items || []).length
          }).map(function (item) {
            return h('li', { key: item.eventId || item.experimentId },
              (item.experimentId || item.eventId) + ' 缺失：' + (item.items || []).join('、'))
          })) : h('p', { className: 'rsi-hint' }, '两条记录都未标记关键字段缺失。')),
        h(ResultMetricTable, {
          metrics: data.resultMetrics || [], experiments: experiments, guide: data.metricGuide,
        }),
        h(CompareStats, { stats: data.statistics }),
        h('details', { className: 'rsi-fold' }, h('summary', null, '实验条件逐项对照'),
          h(ConditionTable, { rows: data.conditions || [], experiments: experiments })),
        h('details', { className: 'rsi-fold' }, h('summary', null, '逐样本分数'),
          perSample.available ? h('table', { className: 'rsi-table' },
            h('thead', null, h('tr', null,
              h('th', { scope: 'col' }, '样本'),
              experiments.map(function (item, index) {
                return h('th', { key: index, scope: 'col' },
                  (index === 0 ? 'A' : 'B') + ' · ' + (item.experimentId || item.eventId))
              }))),
            h('tbody', null, (perSample.rows || []).map(function (row) {
              return h('tr', { key: row.sample },
                h('th', { scope: 'row' }, row.sample),
                (row.cells || []).map(function (cell, index) {
                  return h('td', { key: index },
                    'baseline ' + metricValueText(cell.baseline) + ' / candidate ' + metricValueText(cell.candidate))
                }))
            }))) : h('p', { className: 'rsi-hint' }, perSample.reason || '没有逐样本结果。')),
        h('details', { className: 'rsi-fold' }, h('summary', null, '快照与缺失'),
          (snapshots || []).map(function (snap, index) {
            return h('div', { key: snap.eventId || index, className: 'rsi-card' },
              h('strong', null, (snap.prep && snap.prep.id) || snap.experimentId || '实验'),
              h('p', { className: 'rsi-hint' }, compareSourceLabel(snap.source) + ' · '
                + phaseLabel(snap.phase) + ' · ' + formatAt(snap.at)),
              (snap.missing || []).length
                ? h('p', { className: 'rsi-hint' }, '缺失：' + (snap.missing || []).join('、'))
                : h('p', { className: 'rsi-hint' }, '没有标记缺失项。'))
          })),
        (data.notes || []).length
          ? h('p', { className: 'rsi-hint' }, (data.notes || []).join(' ')) : null)
    }

    function ParetoView(props) {
      const data = props.data || {}
      const metrics = data.metrics || []
      const points = data.points || []
      const excluded = data.excluded || []
      const labelById = {}
      for (const item of points) {
        if (item && item.eventId) labelById[item.eventId] = item.title || item.experimentId || item.eventId
      }
      if (metrics.length !== 2) return h(Empty, { text: '帕累托结果缺少两个指标。' })
      const width = 680
      const height = 320
      const padL = 56
      const padR = 20
      const padT = 20
      const padB = 46
      const xs = points.map(function (item) { return Number(item.values[0]) })
      const ys = points.map(function (item) { return Number(item.values[1]) })
      const minX = xs.length ? Math.min.apply(null, xs) : 0
      const maxX = xs.length ? Math.max.apply(null, xs) : 1
      const minY = ys.length ? Math.min.apply(null, ys) : 0
      const maxY = ys.length ? Math.max.apply(null, ys) : 1
      const spanX = maxX - minX || Math.abs(maxX) || 1
      const spanY = maxY - minY || Math.abs(maxY) || 1
      const plotW = width - padL - padR
      const plotH = height - padT - padB
      function xAt(value) { return padL + ((Number(value) - minX) / spanX) * plotW }
      function yAt(value) { return padT + plotH * (1 - (Number(value) - minY) / spanY) }
      return h('div', null,
        h('section', { className: 'rsi-card' },
          h('h3', { className: 'rsi-h3' }, '跨实验帕累托前沿'),
          h('p', { className: 'rsi-hint' },
            metrics.map(function (metric) {
              return metric.label + '（' + (DIRECTION_LABEL[metric.direction] || '方向未知') + '）'
            }).join(' · ')),
          h('div', null, metrics.map(function (metric) {
            return h(MetricHelp, { key: metric.id, guide: data.metricGuide,
              id: metric.id, label: metric.label + '：单位与聚合口径' })
          })),
          points.length ? h('figure', { style: { margin: '10px 0' } },
            h('svg', { viewBox: '0 0 ' + width + ' ' + height, role: 'img',
              'aria-label': '跨实验帕累托散点图', style: { width: '100%', height: 'auto' } },
              h('line', { x1: padL, x2: width - padR, y1: height - padB, y2: height - padB,
                stroke: 'currentColor', opacity: 0.35 }),
              h('line', { x1: padL, x2: padL, y1: padT, y2: height - padB,
                stroke: 'currentColor', opacity: 0.35 }),
              h('text', { x: width / 2, y: height - 8, textAnchor: 'middle', fontSize: 11 },
                metrics[0].label),
              h('text', { x: 14, y: height / 2, textAnchor: 'middle', fontSize: 11,
                transform: 'rotate(-90 14 ' + (height / 2) + ')' }, metrics[1].label),
              points.map(function (item) {
                return h('circle', {
                  key: item.eventId,
                  cx: xAt(item.values[0]), cy: yAt(item.values[1]),
                  r: item.frontier ? 7 : 5,
                  fill: item.frontier ? 'var(--rsi-ok,#15803d)' : 'var(--rsi-muted,#64748b)',
                  opacity: item.frontier ? 1 : 0.55,
                  style: { cursor: 'pointer' },
                  onClick: function () { if (props.onOpenRecord) props.onOpenRecord(item.eventId) },
                }, h('title', null, (item.title || item.eventId) + ' · '
                  + metrics.map(function (metric, index) {
                    return metric.label + '=' + metricValueText(item.values[index])
                  }).join(' · ') + (item.frontier ? ' · 前沿' : ' · 被支配')))
              })),
            h('figcaption', { className: 'rsi-hint' },
              '前沿点 ' + String((data.frontier || []).length) + ' 个；前沿只说明当前观测值的非支配关系。')) : null,
          points.length ? h('table', { className: 'rsi-table' },
            h('thead', null, h('tr', null,
              h('th', { scope: 'col' }, '实验'),
              metrics.map(function (metric) {
                return h('th', { key: metric.id, scope: 'col' }, metric.label)
              }),
              h('th', { scope: 'col' }, '关系'),
              h('th', { scope: 'col' }, '操作'))),
            h('tbody', null, points.map(function (item) {
              return h('tr', { key: item.eventId },
                h('td', null, item.title || item.eventId,
                  h('div', { className: 'rsi-meta' }, item.eventId + ' · ' + phaseLabel(item.phase))),
                item.values.map(function (value, index) {
                  return h('td', { key: index }, metricValueText(value))
                }),
                h('td', null, item.frontier ? '前沿'
                  : '被 ' + (item.dominatedBy || []).map(function (id) {
                    return labelById[id] || id
                  }).join('、') + ' 支配'),
                h('td', null, h('button', { className: 'rsi-btn rsi-btn-sm', type: 'button',
                  onClick: function () { if (props.onOpenRecord) props.onOpenRecord(item.eventId) } }, '查看实验')))
            }))) : h(Empty, { text: '没有可进入前沿的正式验证记录。' }),
          h('p', { className: 'rsi-hint' }, (data.notes || []).join(' '))),
        excluded.length ? h('details', { className: 'rsi-fold' }, h('summary', null,
          '未进入前沿的记录（' + String(excluded.length) + '）'),
        h('ul', { className: 'rsi-list' }, excluded.map(function (item) {
          return h('li', { key: item.eventId },
            h('strong', null, item.title || item.eventId),
            h('div', { className: 'rsi-hint' }, (item.reasons || []).join('；')))
        }))) : null,
        h('p', { className: 'rsi-hint' }, '前沿不表示效果显著、已经接受或可以交付，也不改变原判定结果。'))
    }

    function CandidateMatrix(props) {
      const search = props.search || {}
      const candidates = (search.candidates || []).filter(function (item) {
        return item && typeof item === 'object'
      })
      if (!candidates.length) return null
      const samples = Array.from(new Set([].concat.apply([], candidates.map(function (item) {
        return Object.keys(item.scores || {})
      })))).sort()
      return h('details', { className: 'rsi-fold' }, h('summary', null,
        'candidate 评分明细（' + String(candidates.length) + '）'),
      h('table', { className: 'rsi-table' },
        h('thead', null, h('tr', null,
          h('th', { scope: 'col' }, 'arm'),
          h('th', { scope: 'col' }, 'candidate'),
          h('th', { scope: 'col' }, '均分'),
          samples.map(function (sample) { return h('th', { key: sample, scope: 'col' }, sample) }))),
        h('tbody', null, candidates.slice(0, 20).map(function (item) {
          const id = String(item.candidate_id || '')
          return h('tr', { key: String(item.arm || '') + '/' + id },
            h('td', null, dash(item.arm)),
            h('td', null, id || '未记录'),
            h('td', null, formatScore(item.mean_score)),
            samples.map(function (sample) {
              const value = (item.scores || {})[sample]
              const feedback = (item.feedback || {})[sample]
              return h('td', { key: sample },
                metricValueText(value),
                feedback ? h('details', null, h('summary', null, '评分反馈'),
                  h('p', { className: 'rsi-hint' }, String(feedback))) : null)
            }))
        }))),
      candidates.length > 20
        ? h('p', { className: 'rsi-hint' }, '还有 ' + String(candidates.length - 20) + ' 个 candidate 未显示。')
        : null)
    }

    function PerSampleTable(props) {
      const record = props.record || {}
      const baseline = (record.baseline || {}).per_sample || {}
      const candidate = (record.candidate || {}).per_sample || {}
      const ids = Array.from(new Set(Object.keys(baseline).concat(Object.keys(candidate)))).sort()
      if (!ids.length) return h('p', { className: 'rsi-hint' }, '没有逐样本分数。')
      const contexts = {}
      for (const item of record.sample_context || []) {
        if (item && item.id) contexts[String(item.id)] = String(item.title || '')
      }
      return h('table', { className: 'rsi-table' },
        h('thead', null, h('tr', null,
          h('th', { scope: 'col' }, '样本'),
          h('th', { scope: 'col' }, 'baseline'),
          h('th', { scope: 'col' }, 'candidate'),
          h('th', { scope: 'col' }, '差值'))),
        h('tbody', null, ids.map(function (id) {
          const before = baseline[id]
          const after = candidate[id]
          const delta = typeof before === 'number' && typeof after === 'number' ? after - before : null
          return h('tr', { key: id },
            h('th', { scope: 'row' }, id + (contexts[id] ? ' · ' + contexts[id] : '')),
            h('td', null, metricValueText(before)),
            h('td', null, metricValueText(after)),
            h('td', null, formatDelta(delta)))
        })))
    }

    function ExperimentDetail(props) {
      const detail = props.detail || {}
      const experiment = detail.experiment || {}
      const record = detail.record || {}
      const conclusion = detail.conclusion || {}
      const search = detail.search || {}
      const proposal = detail.proposal || {}
      const phase = experiment.phase || 'validation'
      const [sampleData, setSampleData] = React.useState({})
      const [sampleError, setSampleError] = React.useState('')
      const [judgePreview, setJudgePreview] = React.useState(null)
      const [judgeError, setJudgeError] = React.useState('')
      const [busy, setBusy] = React.useState('')
      const sampleGeneration = React.useMemo(function () { return {} }, [])
      const judgeGeneration = React.useMemo(function () { return { token: 0 } }, [])
      const title = proposal.summary || record.summary || search.trace_name
        || search.purpose || '(未命名实验)'
      const missing = (detail.missing || []).concat(detail.gaps || [])
      const sourceRefs = detail.sourceRefs || {}
      const judge = detail.judge || {}
      const scoring = detail.scoring
      const delivery = detail.delivery
      const sampleDigests = detail.sampleDigests || {}
      const samples = detail.samples || []
      const attribution = (detail.workbench && detail.workbench.attribution)
        || (proposal.workbench && proposal.workbench.attribution)

      function readSample(id) {
        const token = (sampleGeneration[id] || 0) + 1
        sampleGeneration[id] = token
        setBusy('sample:' + id)
        setSampleError('')
        props.prep('read', { kind: 'sample', id: id }).then(function (data) {
          if (sampleGeneration[id] !== token) return
          if (!data || data.ok === false) throw new Error(errorText(data, '样本读取失败'))
          setSampleData(function (current) {
            return Object.assign({}, current, { [id]: data.sample })
          })
        }).catch(function (failure) {
          if (sampleGeneration[id] === token) setSampleError(String(failure.message || failure))
        })
          .finally(function () { setBusy('') })
      }

      function readJudge() {
        const token = judgeGeneration.token + 1
        judgeGeneration.token = token
        setBusy('judge')
        setJudgeError('')
        props.prep('judge-preview', { eventId: experiment.eventId }).then(function (data) {
          if (judgeGeneration.token !== token) return
          if (!data || data.ok === false) throw new Error(errorText(data, '判定文件读取失败'))
          setJudgePreview(data)
        }).catch(function (failure) {
          if (judgeGeneration.token === token) setJudgeError(String(failure.message || failure))
        })
          .finally(function () { setBusy('') })
      }

      return h('div', null,
        h('section', { className: 'rsi-card' },
          h('div', { className: 'rsi-between' },
            h('div', null,
              h('h3', { className: 'rsi-h3' }, title),
              h('p', { className: 'rsi-meta' }, (experiment.eventId || '') + ' · ' + phaseLabel(phase)
                + ' · ' + formatAt(experiment.at)
                + (experiment.proposalId ? ' · 提案 ' + experiment.proposalId : ''))),
            h('div', { className: 'rsi-row' },
              props.onOpenProposal && experiment.proposalId
                ? h('button', { className: 'rsi-btn rsi-btn-sm', type: 'button',
                  onClick: function () { props.onOpenProposal(experiment.proposalId) } }, '查看提案')
                : null,
              props.onOpenAttribution && attribution && attribution.id
                ? h('button', { className: 'rsi-btn rsi-btn-sm', type: 'button',
                  onClick: function () { props.onOpenAttribution(attribution) } }, '查看归因')
                : null)),
          phase === 'search'
            ? h('div', null,
              h('p', null, '停止原因：' + (search.stop_reason || '未记录')),
              h('p', { className: 'rsi-hint' }, '探索实验只有搜索内评分，没有独立判定；是否优于原版本需要候选验证。'))
            : h('div', null,
              h('p', null, '判定：' + decisionLabel(record.decision || conclusion.decision)
                + (conclusion.reason ? ' · ' + conclusion.reason : '')),
              h('p', { className: 'rsi-hint' },
                'baseline ' + formatScore((record.baseline || {}).score)
                + ' / candidate ' + formatScore((record.candidate || {}).score)
                + (record.paired ? ' · b/c/n = ' + String(record.paired.b) + '/'
                  + String(record.paired.c) + '/' + String(record.paired.n) : ''))),
          missing.length
            ? h('p', { className: 'rsi-hint' }, '关键缺失：' + missing.map(gapLabel).join('、'))
            : null),
        phase === 'search'
          ? h('details', { className: 'rsi-fold' }, h('summary', null, '搜索过程与 candidate 评分'),
            h(CandidateMatrix, { search: search }),
            h(StageTrack, { stages: detail.stages || [] }),
            h('p', { className: 'rsi-hint' }, '消耗：'
              + JSON.stringify(dictOf(search.usage && search.usage.values))),
            h('p', { className: 'rsi-hint' }, '数据集与版本：'
              + JSON.stringify(dictOf(search.dataset && search.dataset.sample_digests))))
          : h('details', { className: 'rsi-fold' }, h('summary', null, '逐样本结果'),
            h(PerSampleTable, { record: record })),
        h('details', { className: 'rsi-fold' }, h('summary', null, '阶段记录与事件历史'),
          h(StageTrack, { stages: detail.stages || [] }),
          h(HistoryList, { history: detail.history || [] })),
        h('details', { className: 'rsi-fold' }, h('summary', null, '证据、评分与版本'),
          h(TrustPanel, { trust: detail.trust }),
          scoring ? h('div', { className: 'rsi-card' },
            h('h4', { className: 'rsi-h4' }, '评分定义'),
            h('p', null, 'id：' + dash(scoring.id) + ' · 版本：' + dash(scoring.version)
              + ' · 量表：' + dash(scoring.scale) + ' · 方向：' + dash(scoring.direction),
              h(MetricHelp, { guide: detail.metricGuide, id: 'score', label: '主读数怎么算' }))) : null,
          h('div', { className: 'rsi-card' },
            h('h4', { className: 'rsi-h4' }, '判定文件'),
            h('dl', { className: 'rsi-kv' },
              h('dt', null, '摘要'), h('dd', null, dash(judge.sha256)),
              h('dt', null, 'judge agent'), h('dd', null, dash(judge.agent)),
              h('dt', null, '校准'), h('dd', null,
                judge.calibration === undefined || judge.calibration === null
                  ? '未记录' : JSON.stringify(judge.calibration)),
              h('dt', null, '记录位置'), h('dd', null, dash(judge.location)),
              h('dt', null, '读取状态'), h('dd', null,
                judgePreview ? judgePreview.status : (judge.readState || '未加载'))),
            h('button', { className: 'rsi-btn', type: 'button', disabled: busy === 'judge',
              onClick: readJudge }, busy === 'judge' ? '正在读取…' : '按摘要校验并查看判定文件'),
            judgeError ? h(ErrorBox, { message: judgeError }) : null,
            judgePreview ? h('div', null,
              h('p', { className: 'rsi-hint' }, judgePreview.status === 'ok'
                ? '摘要一致；以下只是文件预览。' : ('无法打开原文：' + (judgePreview.reason || judgePreview.status))),
              judgePreview.text ? h('pre', { className: 'rsi-pre' }, judgePreview.text) : null) : null),
          h('div', { className: 'rsi-card' },
            h('h4', { className: 'rsi-h4' }, '提案语义与来源'),
            h('p', null, '摘要：' + dash(proposal.summary)),
            h('p', null, '预期：' + dash(proposal.expected)),
            h('p', null, '风险：' + dash(proposal.risk)),
            h('p', null, '回滚：' + dash(proposal.rollback)),
            proposal.hypothesis ? h('p', null, '假设：' + proposal.hypothesis) : null,
            h('p', { className: 'rsi-hint' }, '来源：' + (Object.keys(sourceRefs).length
              ? Object.keys(sourceRefs).map(function (key) {
                return key + '=' + sourceRefs[key]
              }).join(' · ') : '未记录')),
            proposal.source && proposal.source.candidate_id
              ? h('button', { className: 'rsi-btn rsi-btn-sm', type: 'button',
                onClick: function () { if (props.onOpenCandidate) props.onOpenCandidate(proposal.source) } },
                '查看原始候选') : null,
            delivery ? h('p', { className: 'rsi-hint' }, '交付：' + dash(delivery.repo)
              + ' #' + dash(delivery.number)
              + (delivery.url ? ' · ' + delivery.url : '')) : null),
          h('div', { className: 'rsi-card' },
            h('h4', { className: 'rsi-h4' }, '样本版本（' + String(samples.length) + '）'),
            samples.length ? h('table', { className: 'rsi-table' },
              h('thead', null, h('tr', null,
                h('th', { scope: 'col' }, '样本'),
                h('th', { scope: 'col' }, '实验时内容摘要'),
                h('th', { scope: 'col' }, '操作'))),
              h('tbody', null, samples.map(function (sample) {
                const preview = sampleData[sample]
                const experimentDigest = sampleDigests[sample]
                const match = preview && experimentDigest && preview.contentDigest
                  ? (experimentDigest === preview.contentDigest ? '一致' : '内容已变化')
                  : preview && String(preview.digestAccess || '').indexOf('受保护') >= 0
                    ? '当前摘要受保护，无法核对' : '尚未确认'
                return [
                  h('tr', { key: sample + '-row' },
                    h('th', { scope: 'row' }, sample),
                    h('td', null, experimentDigest || '未记录'),
                    h('td', null, h('button', { className: 'rsi-btn rsi-btn-sm', type: 'button',
                      disabled: busy === 'sample:' + sample, onClick: function () { readSample(sample) } },
                      busy === 'sample:' + sample ? '正在读取…' : '查看样本'))),
                  preview ? h('tr', { key: sample + '-preview' },
                    h('td', { colSpan: 3 },
                      h('strong', null, sample + ' · ' + match),
                      h('p', { className: 'rsi-hint' }, '历史样本版本：' + dash(preview.version)
                        + ' · 当前内容摘要：' + dash(preview.currentDigest)
                        + ' · 文件字节摘要：' + dash(preview.fileSha256)
                        + (preview.digestAccess ? ' · ' + preview.digestAccess : '')),
                      h('p', { className: 'rsi-hint' }, '当前内容不是历史版本；样本用途 '
                        + purposeLabel(preview.purpose) + ' · ' + dash(preview.answerAccess)),
                      h('p', null, '输入：' + JSON.stringify(preview.input || {}, null, 2)),
                      preview.expected === null || preview.expected === undefined
                        ? h('p', { className: 'rsi-hint' }, 'expected 受保护或未记录。')
                        : h('pre', { className: 'rsi-pre' }, JSON.stringify(preview.expected, null, 2)),
                      preview.rubric === null || preview.rubric === undefined
                        ? h('p', { className: 'rsi-hint' }, 'rubric 受保护或未记录。')
                        : h('pre', { className: 'rsi-pre' }, JSON.stringify(preview.rubric, null, 2)))) : null,
                ]
              }))) : h('p', { className: 'rsi-hint' }, '没有记录样本 id。'),
            sampleError ? h(ErrorBox, { message: sampleError }) : null),
        ),
        h('p', { className: 'rsi-hint' }, (detail.notes || []).join(' ')))
    }

    function dictOf(value) {
      return value && typeof value === 'object' && !Array.isArray(value) ? value : {}
    }

    function ValidationRecordList(props) {
      const records = props.records || []
      const filter = props.filter || 'all'
      const selected = props.selectedEventId || ''
      const visible = records.filter(function (item) {
        return filter === 'all' || item.phase === filter
      })
      return h('div', null,
        h('div', { className: 'rsi-row' },
          [['all', '全部'], ['search', '探索记录'], ['validation', '验证记录']].map(function (item) {
            return h('button', { key: item[0], className: 'rsi-subtab', type: 'button',
              'aria-pressed': filter === item[0] ? 'true' : 'false',
              onClick: function () { if (props.onFilter) props.onFilter(item[0]) } }, item[1])
          }),
          h('span', { className: 'rsi-hint' }, String(visible.length) + ' 条 · 按 eventId 定位')),
        visible.length ? h('table', { className: 'rsi-table' },
          h('thead', null, h('tr', null,
            h('th', { scope: 'col' }, '记录'),
            h('th', { scope: 'col' }, '类型'),
            h('th', { scope: 'col' }, '结果'),
            h('th', { scope: 'col' }, '目标'),
            h('th', { scope: 'col' }, '时间'))),
          h('tbody', null, visible.map(function (item) {
            return h('tr', { key: item.eventId,
              style: item.eventId === selected ? { background: 'var(--rsi-soft)' } : undefined },
              h('td', null, h('button', { className: 'rsi-link', type: 'button',
                onClick: function () { if (props.onSelect) props.onSelect(item.eventId) } },
                item.title || item.eventId),
                h('div', { className: 'rsi-meta' }, item.eventId + ' · ' + (item.experimentId || '无实验 id'))),
              h('td', null, phaseLabel(item.phase)),
              h('td', null, item.phase === 'search'
                ? '停止：' + dash(item.stopReason)
                : decisionLabel(item.decision)),
              h('td', null, dash(item.target) + (item.component ? ' / ' + item.component : '')),
              h('td', null, formatAt(item.at)))
          }))) : h(Empty, { text: '还没有符合筛选条件的实验记录。' }))
    }

    // ---- 验证实验 --------------------------------------------------------------

    function ScoringCard(props) {
      const policy = props.policy || {}
      const objective = policy.objective || {}
      const decision = policy.decision || {}
      const rubrics = policy.rubrics || {}
      const constraints = objective.hard_constraints || []
      return h('div', { className: 'rsi-card' },
        h('h3', { className: 'rsi-h3' }, '评分与约束（只读）'),
        h('p', { className: 'rsi-hint' }, '这些是仓库已登记的评分标准与硬约束；本页不修改它们。'),
        h('dl', { className: 'rsi-kv' },
          h('dt', null, '主指标'), h('dd', null, objective.primary || objective.primary_metric || '未记录'),
          h('dt', null, '判定方法'), h('dd', null, decision.method || '未记录'),
          h('dt', null, '显著性阈值'), h('dd', null, decision.alpha === undefined ? '未记录' : String(decision.alpha)),
          h('dt', null, '最低评估样本'), h('dd', null, String((policy.samples || {}).field_evaluation || (policy.samples || {}).field_eval || '未记录')),
          h('dt', null, '评分版本/阈值'), h('dd', null, dash(rubrics.case_version) + ' / ' + dash(rubrics.threshold)),
          h('dt', null, '硬约束'), h('dd', null, constraints.length ? constraints.join('、') : '未记录')),
        constraints.length ? h('p', { className: 'rsi-hint' }, '任一硬约束不通过即拒绝；分数不能覆盖这些约束。') : null)
    }

    function ValidationPanel(props) {
      const boot = props.boot || null
      const proposals = props.proposals || []
      const [conditions, setConditions] = React.useState({ model: '', environment: '', repetitions: 1, acceptance: '' })
      const [proposalId, setProposalId] = React.useState('')
      const [proposalEventId, setProposalEventId] = React.useState('')
      const [detail, setDetail] = React.useState(null)
      const [samples, setSamples] = React.useState([])
      const [judge, setJudge] = React.useState('')
      const [runner, setRunner] = React.useState('')
      const [policy, setPolicy] = React.useState('')
      const [output, setOutput] = React.useState('')
      const [packageId, setPackageId] = React.useState('')
      const [generated, setGenerated] = React.useState(null)
      const [error, setError] = React.useState('')
      const [notice, setNotice] = React.useState('')
      const [busy, setBusy] = React.useState('')
      const [internalView, setInternalView] = React.useState(props.initialView || 'new')
      const view = props.externalNavigation && typeof props.view === 'string'
        ? props.view : internalView
      const setView = props.externalNavigation && typeof props.onViewChange === 'function'
        ? props.onViewChange : setInternalView
      const [loadedInstruction, setLoadedInstruction] = React.useState('')
      const [packageBroken, setPackageBroken] = React.useState(false)
      const [recordFilter, setRecordFilter] = React.useState('all')
      const [internalRecordMode, setInternalRecordMode] = React.useState('list')
      const recordMode = props.externalNavigation && typeof props.recordMode === 'string'
        ? props.recordMode : internalRecordMode
      const setRecordMode = props.externalNavigation && typeof props.onRecordModeChange === 'function'
        ? props.onRecordModeChange : setInternalRecordMode
      const [selectedEventId, setSelectedEventId] = React.useState('')
      const [experimentDetail, setExperimentDetail] = React.useState(null)
      const [experimentPhase, setExperimentPhase] = React.useState('idle')
      const [experimentError, setExperimentError] = React.useState('')
      const [compareMode, setCompareMode] = React.useState('side-by-side')
      const [compareA, setCompareA] = React.useState('')
      const [compareB, setCompareB] = React.useState('')
      const [paretoIds, setParetoIds] = React.useState([])
      const [paretoMetrics, setParetoMetrics] = React.useState(['score', 'cost.tokens'])
      const [comparePhase, setComparePhase] = React.useState('idle')
      const [compareError, setCompareError] = React.useState('')
      const [compareResult, setCompareResult] = React.useState(null)
      const packages = props.validationPackages || []
      const pager = usePager(packages, PAGE_SIZE)
      const records = React.useMemo(function () {
        const experiments = (props.list && props.list.experiments) || []
        const searches = (props.list && props.list.searches) || []
        return experiments.concat(searches).map(function (item) {
          return Object.assign({ key: item.eventId }, item)
        }).sort(function (left, right) {
          return String(right.at || '').localeCompare(String(left.at || ''))
            || String(right.key || '').localeCompare(String(left.key || ''))
        })
      }, [props.list])
      const detailGeneration = React.useMemo(function () { return { token: '' } }, [])
      const compareGeneration = React.useMemo(function () { return { token: '' } }, [])
      detailGeneration.token = (view === 'records' && recordMode === 'detail' && selectedEventId)
        ? [selectedEventId, props.refreshKey || 0].join(':') : ''
      compareGeneration.token = view === 'compare'
        ? JSON.stringify([compareMode, compareA, compareB, paretoIds, paretoMetrics,
          props.refreshKey || 0]) : ''

      function applyValidationForm(validation, packageId, instruction) {
        const form = validation || {}
        const acceptance = form.acceptance && typeof form.acceptance === 'object'
          ? form.acceptance.note || '' : ''
        setProposalId(form.proposalId || '')
        setProposalEventId(form.proposalEventId || '')
        setSamples(form.sampleIds || form.samples || [])
        setJudge(form.judge || '')
        setRunner(form.runner || '')
        setPolicy(form.policy || '')
        setOutput(form.output || '')
        setPackageId(packageId || form.id || '')
        setConditions({
          model: form.model || '',
          environment: form.environment || '',
          repetitions: form.repetitions || 1,
          acceptance: acceptance,
        })
        setLoadedInstruction(instruction || '')
        setView('new')
      }

      React.useEffect(function () {
        if (props.initialForm) {
          applyValidationForm(
            props.initialForm,
            props.initialForm.id || '',
            props.initialPackage ? props.initialPackage.instruction || '' : '')
          if (props.onConsumeRestore) props.onConsumeRestore()
        }
      }, [props.initialForm])

      React.useEffect(function () {
        if (!proposalId) {
          setDetail(null)
          return undefined
        }
        let alive = true
        props.rpc('rsi-proposal', { sessionId: props.sessionId, proposalId: proposalId })
          .then(function (data) { if (alive) setDetail(data) })
          .catch(function (failure) { if (alive) setError(String(failure.message || failure)) })
        return function () { alive = false }
      }, [proposalId])

      React.useEffect(function () {
        if (!props.initialEventId) return
        setSelectedEventId(props.initialEventId)
        setRecordMode('detail')
        setView('records')
        if (props.onConsumeEvent) props.onConsumeEvent()
      }, [props.initialEventId])

      React.useEffect(function () {
        if (view !== 'records' || recordMode !== 'detail' || !selectedEventId) return undefined
        let alive = true
        const token = detailGeneration.token
        setExperimentPhase('loading')
        setExperimentError('')
        setExperimentDetail(null)
        props.rpc('rsi-detail', {
          sessionId: props.sessionId, experimentId: selectedEventId,
          refresh: Boolean(props.refreshKey),
        }).then(function (data) {
          if (!alive || detailGeneration.token !== token) return
          if (!data) throw new Error('实验详情为空')
          setExperimentDetail(data)
          setExperimentPhase('ready')
        }).catch(function (failure) {
          if (!alive || detailGeneration.token !== token) return
          setExperimentPhase('error')
          setExperimentError(String(failure.message || failure))
        })
        return function () { alive = false }
      }, [view, recordMode, selectedEventId, props.sessionId, props.refreshKey])

      React.useEffect(function () {
        const keys = records.map(function (item) { return item.eventId }).filter(Boolean)
        setCompareA(function (current) {
          return keys.indexOf(current) >= 0 ? current : (keys[0] || '')
        })
        setCompareB(function (current) {
          const chosenA = keys.indexOf(compareA) >= 0 ? compareA : (keys[0] || '')
          if (keys.indexOf(current) >= 0 && current !== chosenA) return current
          return keys.find(function (key) { return key !== chosenA }) || ''
        })
      }, [records, compareA])

      React.useEffect(function () {
        if (view !== 'compare') return undefined
        if (compareMode === 'side-by-side') {
          if (!compareA || !compareB || compareA === compareB) {
            setCompareResult(null)
            setComparePhase('idle')
            return undefined
          }
        } else if (paretoIds.length < 2) {
          setCompareResult(null)
          setComparePhase('idle')
          return undefined
        }
        let alive = true
        const token = compareGeneration.token
        setComparePhase('loading')
        setCompareError('')
        setCompareResult(null)
        const request = compareMode === 'pareto'
          ? { sessionId: props.sessionId, mode: 'pareto', experimentIds: paretoIds,
            metrics: paretoMetrics, refresh: Boolean(props.refreshKey) }
          : { sessionId: props.sessionId, experimentA: compareA, experimentB: compareB,
            refresh: Boolean(props.refreshKey) }
        props.rpc('rsi-compare', request).then(function (data) {
          if (!alive || compareGeneration.token !== token) return
          setCompareResult(data)
          setComparePhase('ready')
        }).catch(function (failure) {
          if (!alive || compareGeneration.token !== token) return
          setComparePhase('error')
          setCompareError(String(failure.message || failure))
        })
        return function () { alive = false }
      }, [view, compareMode, compareA, compareB, paretoIds, paretoMetrics,
        props.sessionId, props.refreshKey])

      function togglePareto(eventId) {
        setParetoIds(function (current) {
          if (current.indexOf(eventId) >= 0) return current.filter(function (item) { return item !== eventId })
          if (current.length >= 20) return current
          return current.concat([eventId])
        })
      }

      const evaluationSamples = (boot && boot.samples || []).filter(function (item) {
        return item.purpose === 'evaluation'
      })
      const versions = (detail && detail.versions) || []

      function generate() {
        if (!proposalId) {
          setError('先选择一条提案。')
          return
        }
        setBusy('generate')
        setError('')
        setPackageBroken(false)
        setGenerated(null)
        props.prep('validation-package', Object.assign({
          proposalId: proposalId,
          proposalEventId: proposalEventId || undefined,
          samples: samples,
          judge: judge, runner: runner, policy: policy,
          output: output, id: packageId || undefined,
        }, conditions)).then(function (data) {
          if (!data || data.ok === false) throw new Error(errorText(data, '生成失败'))
          setGenerated(data)
          setNotice('验证执行包已生成：' + data.id)
          if (props.onRefresh) props.onRefresh()
        }).catch(function (failure) { setError(String(failure.message || failure)) })
          .finally(function () { setBusy('') })
      }

      function loadPackage(id) {
        setBusy('load')
        setError('')
        setPackageBroken(false)
        setGenerated(null)
        setLoadedInstruction('')
        props.prep('validation-package-load', { id: id }).then(function (data) {
          if (!data || (data.ok === false && !data.broken)) {
            throw new Error(errorText(data, '读取失败'))
          }
          const validation = data.validation || {}
          applyValidationForm(validation, data.id || '', data.instruction || '')
          if (data.broken) {
            setPackageBroken(true)
            setError('验证执行包已损坏：' + ((data.errors || []).join('；') || '缺少必要文件'))
            setNotice('可以查看仍然存在的内容；修复前不能据此生成验证执行包。')
          } else {
            setNotice('已恢复验证执行包 ' + data.id + '。')
          }
        }).catch(function (failure) { setError(String(failure.message || failure)) })
          .finally(function () { setBusy('') })
      }

      return h('div', null,
        props.externalNavigation ? null : h('div', { className: 'rsi-subtabs', role: 'tablist', 'aria-label': '验证实验分区' },
          h('button', { className: 'rsi-subtab', type: 'button', 'aria-pressed': view === 'new' ? 'true' : 'false', onClick: function () { setView('new') } }, '新建验证'),
          h('button', { className: 'rsi-subtab', type: 'button', 'aria-pressed': view === 'packages' ? 'true' : 'false', onClick: function () { setView('packages') } }, '执行包 ' + String(packages.length)),
          h('button', { className: 'rsi-subtab', type: 'button', 'aria-pressed': view === 'records' && recordMode === 'list' ? 'true' : 'false', onClick: function () { setView('records'); setRecordMode('list') } }, '实验记录 ' + String(records.length)),
          h('button', { className: 'rsi-subtab', type: 'button', 'aria-pressed': view === 'records' && recordMode === 'detail' ? 'true' : 'false', onClick: function () { setView('records'); setRecordMode('detail') } }, '实验详情'),
          h('button', { className: 'rsi-subtab', type: 'button', 'aria-pressed': view === 'compare' ? 'true' : 'false', onClick: function () { setView('compare') } }, '实验对比')),
        view === 'new' && !boot
          ? (props.bootError ? h(ErrorBox, { message: props.bootError })
            : h('p', { className: 'rsi-loading' }, '正在读取样本与评分策略…'))
        : view === 'packages'
          ? h('div', { className: 'rsi-card' },
            h('h3', { className: 'rsi-h3' }, '验证执行包'),
            packages.length ? h('div', null,
              h('table', { className: 'rsi-table' },
                h('thead', null, h('tr', null,
                  h('th', { scope: 'col' }, '执行包'),
                  h('th', { scope: 'col' }, '提案'),
                  h('th', { scope: 'col' }, '样本'),
                  h('th', { scope: 'col' }, '状态'),
                  h('th', { scope: 'col' }, '操作'))),
                h('tbody', null, pager.items.map(function (item) {
                  return h('tr', { key: item.id },
                    h('td', null, h('strong', null, item.name || item.id),
                      h('div', { className: 'rsi-meta' }, item.id + ' · ' + formatAt(item.createdAt)),
                      (item.errors || []).length ? h('div', { className: 'rsi-hint' }, (item.errors || []).join('；')) : null),
                    h('td', null, item.proposalId || '未记录'),
                    h('td', null, String(item.samples === null || item.samples === undefined ? '未记录' : item.samples) + ' 条'),
                    h('td', null, item.broken ? '已损坏' : statusLabel(item.status)
                      + ' · ' + String(item.completedRuns || 0) + '/' + String(item.expectedRuns || 1)),
                    h('td', null, h('button', { className: 'rsi-btn rsi-btn-sm', type: 'button', onClick: function () { loadPackage(item.id) } }, item.broken ? '查看' : '恢复')))
                }))),
              h(Paginator, { page: pager.page, pages: pager.pages, total: pager.total, setPage: pager.setPage }))
              : h(Empty, { text: '还没有验证执行包。' }))
          : view === 'records'
            ? h('div', null,
              recordMode === 'detail' && selectedEventId
                ? h('div', null,
                  h('div', { className: 'rsi-row', style: { marginBottom: '10px' } },
                    h('button', { className: 'rsi-btn', type: 'button',
                      onClick: function () { setRecordMode('list') } }, '返回实验记录')),
                  experimentPhase === 'loading'
                    ? h('p', { className: 'rsi-loading' }, '正在读取实验详情…')
                    : experimentPhase === 'error'
                      ? h(ErrorBox, { message: experimentError || '实验详情读取失败' })
                      : experimentDetail
                        ? h(ExperimentDetail, {
                          key: selectedEventId,
                          detail: experimentDetail, prep: props.prep,
                          onOpenProposal: props.onOpenProposal,
                          onOpenCandidate: props.onOpenCandidate,
                          onOpenAttribution: props.onOpenAttribution,
                        }) : null)
                : recordMode === 'detail'
                  ? h(Empty, { text: '先在「实验记录」选择一条记录，再查看实验详情。' })
                : h('div', { className: 'rsi-card' },
                  h('h3', { className: 'rsi-h3' }, '实验记录'),
                  h('p', { className: 'rsi-hint' },
                    '按记录编号（eventId）定位一次结果；同一实验重跑会显示为不同记录。探索与验证记录可筛选，运行中记录不进入结果比较。'),
                  h(ValidationRecordList, {
                    records: records, filter: recordFilter,
                    onFilter: setRecordFilter, selectedEventId: selectedEventId,
                    onSelect: function (eventId) {
                      setSelectedEventId(eventId)
                      setRecordMode('detail')
                    },
                  }),
                  h('h4', { className: 'rsi-h4' }, '运行中的实验'),
                  h('p', { className: 'rsi-hint' },
                    '运行状态、待执行动作和暂停、停止操作在实验监控中集中查看；需要人工决策时在关联会话中说明。'),
                  props.onOpenMonitor ? h('button', {
                    className: 'rsi-btn', type: 'button',
                    onClick: function () { props.onOpenMonitor() },
                  }, '在实验监控查看运行') : null))
          : view === 'compare'
            ? h('div', null,
              h('div', { className: 'rsi-row', style: { marginBottom: '10px' } },
                h('button', { className: 'rsi-subtab', type: 'button',
                  'aria-pressed': compareMode === 'side-by-side' ? 'true' : 'false',
                  onClick: function () { setCompareMode('side-by-side') } }, '双实验对比'),
                h('button', { className: 'rsi-subtab', type: 'button',
                  'aria-pressed': compareMode === 'pareto' ? 'true' : 'false',
                  onClick: function () { setCompareMode('pareto') } }, '帕累托（多实验）')),
              compareMode === 'side-by-side'
                ? h('div', { className: 'rsi-card' },
                  h('h3', { className: 'rsi-h3' }, '选择两条记录'),
                  h('div', { className: 'rsi-form-grid' },
                    h(Field, { label: '实验 A' }, h('select', {
                      className: 'rsi-select', value: compareA, 'aria-label': '实验 A',
                      onChange: function (event) {
                        const value = event.target.value
                        setCompareA(value)
                        if (value === compareB) {
                          const next = records.find(function (item) { return item.eventId !== value })
                          setCompareB(next ? next.eventId : '')
                        }
                      },
                    }, records.map(function (item) {
                      return h('option', { key: item.eventId, value: item.eventId },
                        phaseLabel(item.phase) + ' · ' + (item.title || item.eventId))
                    }))),
                    h(Field, { label: '实验 B' }, h('select', {
                      className: 'rsi-select', value: compareB, 'aria-label': '实验 B',
                      onChange: function (event) {
                        const value = event.target.value
                        setCompareB(value)
                        if (value === compareA) {
                          const next = records.find(function (item) { return item.eventId !== value })
                          setCompareA(next ? next.eventId : '')
                        }
                      },
                    }, h('option', { value: '' }, '请选择'), records.map(function (item) {
                      return h('option', { key: item.eventId, value: item.eventId },
                        phaseLabel(item.phase) + ' · ' + (item.title || item.eventId))
                    })))),
                  h('p', { className: 'rsi-hint' }, '条件来自各自记录；搜索与探索性验证不能与正式验证混排。'))
                : h('div', { className: 'rsi-card' },
                  h('h3', { className: 'rsi-h3' }, '选择可比实验与两个指标'),
                  h('p', { className: 'rsi-hint' },
                    '最多选择 20 条正式验证记录；搜索记录、探索性记录和缺关键条件的记录会显示排除原因。'),
                  h('div', { className: 'rsi-form-grid' },
                    h(Field, { label: 'X 指标' }, h('select', {
                      className: 'rsi-select', value: paretoMetrics[0], 'aria-label': 'X 指标',
                      onChange: function (event) {
                        setParetoMetrics(function (current) { return [event.target.value, current[1]] })
                      },
                    }, PARETO_METRIC_OPTIONS.map(function (item) {
                      return h('option', { key: item[0], value: item[0] }, item[1])
                    }))),
                    h(Field, { label: 'Y 指标' }, h('select', {
                      className: 'rsi-select', value: paretoMetrics[1], 'aria-label': 'Y 指标',
                      onChange: function (event) {
                        setParetoMetrics(function (current) { return [current[0], event.target.value] })
                      },
                    }, PARETO_METRIC_OPTIONS.map(function (item) {
                      return h('option', { key: item[0], value: item[0] }, item[1])
                    })))),
                  h('table', { className: 'rsi-table' },
                    h('thead', null, h('tr', null,
                      h('th', { scope: 'col' }, '选择'),
                      h('th', { scope: 'col' }, '记录'),
                      h('th', { scope: 'col' }, '准入'))),
                    h('tbody', null, records.map(function (item) {
                      const eligible = item.phase === 'validation' && !item.exploratory
                      const checked = paretoIds.indexOf(item.eventId) >= 0
                      return h('tr', { key: item.eventId },
                        h('td', null, h('input', {
                          type: 'checkbox', checked: checked,
                          disabled: !eligible || (!checked && paretoIds.length >= 20),
                          'aria-label': '选择帕累托记录 ' + item.eventId,
                          onChange: function () { togglePareto(item.eventId) },
                        })),
                        h('td', null, item.title || item.eventId,
                          h('div', { className: 'rsi-meta' }, item.eventId + ' · ' + phaseLabel(item.phase)
                            + (item.exploratory ? ' · 探索性记录' : ''))),
                        h('td', { className: 'rsi-hint' }, eligible ? '可进入检查'
                          : (item.phase !== 'validation' ? '非正式验证，不能进入前沿'
                            : '探索性验证，不能进入前沿')))
                    })))),
              comparePhase === 'loading'
                ? h('p', { className: 'rsi-loading' }, '正在读取对比数据…') : null,
              comparePhase === 'error' ? h(ErrorBox, { message: compareError }) : null,
              comparePhase === 'idle' && compareMode === 'pareto'
                ? h('p', { className: 'rsi-hint' }, '至少选择两条正式验证记录后才能计算前沿。') : null,
              compareMode === 'side-by-side' && compareResult
                ? h(CompareView, { data: compareResult }) : null,
              compareMode === 'pareto' && compareResult
                ? h(ParetoView, {
                  data: compareResult,
                  onOpenRecord: function (eventId) {
                    setSelectedEventId(eventId)
                    setRecordMode('detail')
                    setView('records')
                  },
                }) : null)
          : h('div', { className: 'rsi-grid' },
            h('div', null,
              h('div', { className: 'rsi-card' },
                h('h3', { className: 'rsi-h3' }, '验证设置'),
                h('div', { className: 'rsi-form-grid' },
                  h(Field, { label: '选择已有提案', tip: VALIDATION_FIELD_TIPS.proposalId },
                    h('select', {
                      className: 'rsi-select', value: proposalId,
                      'aria-label': '选择已有提案',
                      onChange: function (event) { setProposalId(event.target.value); setProposalEventId(''); setGenerated(null) },
                    }, h('option', { value: '' }, '请选择'),
                      proposals.map(function (item) {
                        return h('option', { key: item.proposalId, value: item.proposalId },
                          item.name + ' · ' + item.proposalId)
                      }))),
                  h(Field, { label: '版本', tip: VALIDATION_FIELD_TIPS.proposalEventId,
                    hint: detail && detail.hasCandidate === false ? '这条提案没有候选正文，不能直接验证。' : null },
                    h('select', {
                      className: 'rsi-select', value: proposalEventId,
                      onChange: function (event) { setProposalEventId(event.target.value) },
                    }, h('option', { value: '' }, '最新记录'),
                      versions.map(function (item, index) {
                        return h('option', { key: item.eventId, value: item.eventId },
                          versionLabel(index) + ' · ' + shortId(item.eventId, 14))
                      }))),
                  h('div', { className: 'rsi-span2' },
                    h(Field, {
                      label: '评估样本',
                      tip: VALIDATION_FIELD_TIPS.samples,
                      hint: '只列用途为“评估”的样本；测试与封存样本不进入验证。',
                    },
                      h(SampleChecks, {
                        items: evaluationSamples, selected: samples,
                        prep: props.prep,
                        onChange: setSamples,
                      }))),
                  h('details', { className: 'rsi-fold rsi-span2' },
                    h('summary', null, '模型、环境与重复运行'),
                    [['model', '模型与版本'], ['environment', '运行环境'], ['repetitions', '重复次数'], ['acceptance', '验收说明']].map(function (field) {
                      return h(Field, { key: field[0], label: field[1], tip: VALIDATION_FIELD_TIPS[field[0]] }, h('input', {
                        className: 'rsi-input', value: conditions[field[0]], 'aria-label': field[1],
                        type: field[0] === 'repetitions' ? 'number' : 'text',
                        onChange: function (e) { const value = field[0] === 'repetitions' ? Number(e.target.value) : e.target.value; setConditions(function (old) { return Object.assign({}, old, { [field[0]]: value }) }) },
                      }))
                    })
                  ),
                  h(Field, { label: '独立评分文件（评分器 judge）', tip: VALIDATION_FIELD_TIPS.judge, hint: '可留空，由 Agent 在会话里生成。' },
                    h('input', { className: 'rsi-input', value: judge, onChange: function (event) { setJudge(event.target.value) }, placeholder: '可留空' })),
                  h(Field, { label: '输出目录', tip: VALIDATION_FIELD_TIPS.output },
                    h('input', { className: 'rsi-input', value: output, onChange: function (event) { setOutput(event.target.value) }, placeholder: '可留空，默认执行包内 flow/ ' })),
                  h(Field, { label: '执行包编号', tip: VALIDATION_FIELD_TIPS.packageId, hint: '留空时按提案编号生成。' },
                    h('input', {
                      className: 'rsi-input', value: packageId, 'aria-label': '执行包编号',
                      onChange: function (event) { setPackageId(event.target.value) }, placeholder: '可留空',
                    })),
                  h(Field, { label: '执行命令（runner）', tip: VALIDATION_FIELD_TIPS.runner },
                    h('input', { className: 'rsi-input', value: runner, onChange: function (event) { setRunner(event.target.value) }, placeholder: '可留空，由 Agent 填' })),
                  h(Field, { label: '评分策略文件', tip: VALIDATION_FIELD_TIPS.policy },
                    h('input', { className: 'rsi-input', value: policy, onChange: function (event) { setPolicy(event.target.value) }, placeholder: '可留空，用仓库默认' }))),
                error ? h(ErrorBox, { message: error }) : null,
                notice ? h(Notice, { text: notice }) : null,
                h('div', { className: 'rsi-row' },
                  h('button', { className: 'rsi-btn rsi-primary', type: 'button', disabled: busy === 'generate' || packageBroken, onClick: generate },
                    busy === 'generate' ? '正在生成…' : '生成验证执行包')),
                  generated ? h('div', { className: 'rsi-card', style: { marginTop: '12px' } },
                  h('h3', { className: 'rsi-h3' }, '执行包已生成'),
                  h('div', { className: 'rsi-banner' },
                    h('strong', null, generated.id),
                    h('div', { className: 'rsi-meta' }, '输出目录：' + generated.output),
                    generated.warnings && generated.warnings.length ? h('div', { className: 'rsi-hint' }, generated.warnings.join('；')) : null),
                  h(AgentAction, {
                    instruction: generated.instruction,
                    root: props.source && props.source.base ? props.source.base.replace(/[\\/]\.s2-replay[\\/].*$/, '') : '',
                  })) : null,
                loadedInstruction ? (packageBroken
                  ? h('details', { className: 'rsi-fold' },
                    h('summary', null, '已恢复执行包的指令（只读，损坏包不能据此执行）'),
                    h('pre', { className: 'rsi-pre' }, loadedInstruction))
                  : h('div', null,
                    h('p', { className: 'rsi-hint' }, '已恢复执行包的指令：'),
                    h(AgentAction, { instruction: loadedInstruction }))) : null),
            h('div', null,
              h(ScoringCard, { policy: boot.policy || {} }),
              h('div', { className: 'rsi-card' },
                h('h3', { className: 'rsi-h3' }, '约束'),
                h('ul', { className: 'rsi-list' },
                  h('li', null, '只接受用途为“评估”的样本。'),
                  h('li', null, '不配置随机种子或搜索算法；这些属于探索阶段。'),
                  h('li', null, '不生成新提案；验证只产出结果。'),
                  h('li', null, '评分器（judge）必须能追溯，且给每条样本的基线与候选版本分别打 0/1 分。')))))))
    }

    // ---- 资源管理 --------------------------------------------------------------

    function ResourcesPanel(props) {
      const boot = props.boot || {}
      const [preview, setPreview] = React.useState(null)
      const [previewError, setPreviewError] = React.useState('')
      const [busy, setBusy] = React.useState('')
      const [kind, setKind] = React.useState('trace')
      const [arg, setArg] = React.useState('')
      const [algorithm, setAlgorithm] = React.useState('')
      const [notice, setNotice] = React.useState('')
      const [prepQuery, setPrepQuery] = React.useState('')
      const preps = props.preps || []
      const validationPackages = props.validationPackages || []
      const filteredPreps = preps.filter(function (item) { return prepMatchesQuery(item, prepQuery) })
      const filteredValidation = validationPackages.filter(function (item) {
        return prepMatchesQuery(item, prepQuery)
      })
      const samples = boot.samples || []
      const samplePager = usePager(samples, 5)
      const prepPager = usePager(filteredPreps, PAGE_SIZE)
      const validationPager = usePager(filteredValidation, PAGE_SIZE)
      const sampleCommand = SAMPLE_COMMANDS.find(function (item) { return item.id === kind })
        || SAMPLE_COMMANDS[0]
      const command = sampleCommand.template(String(arg || '').trim() || sampleCommand.arg)

      function fillSampleCommand() {
        setNotice(fillNotice(fillComposer(command)))
      }

      function fillAlgorithmTask() {
        setNotice(fillNotice(fillComposer(algorithmTask(algorithm))))
      }

      function openSample(id) {
        setBusy(id)
        setPreviewError('')
        props.prep('read', { kind: 'sample', id: id }).then(function (data) {
          if (!data || data.ok === false) throw new Error(errorText(data, '样本读取失败'))
          setPreview(data.sample)
        }).catch(function (failure) { setPreviewError(String(failure.message || failure)) })
          .finally(function () { setBusy('') })
      }

      function restorePrep(id) {
        props.prep('prep-load', { id: id }).then(function (data) {
          if (!data || data.ok === false) throw new Error(errorText(data, '恢复失败'))
          if (props.onOpenExplore) props.onOpenExplore(data.draft, data.package)
        }).catch(function (failure) { setPreviewError(String(failure.message || failure)) })
      }

      function restoreValidation(id) {
        props.prep('validation-package-load', { id: id }).then(function (data) {
          if (!data || data.ok === false) throw new Error(errorText(data, '恢复失败'))
          if (props.onOpenValidation) props.onOpenValidation(data.validation, data)
        }).catch(function (failure) { setPreviewError(String(failure.message || failure)) })
      }

      return h('div', null,
        props.bootError ? h(ErrorBox, { message: props.bootError }) : null,
        previewError ? h(ErrorBox, { message: previewError }) : null,
        h('div', { className: 'rsi-card' },
          h('h3', { className: 'rsi-h3' }, '接入样本'),
          h('div', { className: 'rsi-form-grid' },
            h(Field, { label: '样本来源' },
              h('select', {
                className: 'rsi-select', value: kind, 'aria-label': '样本来源',
                onChange: function (event) { setKind(event.target.value) },
              }, SAMPLE_COMMANDS.map(function (item) {
                return h('option', { key: item.id, value: item.id }, item.label)
              }))),
            h(Field, { label: '来源参数' },
              h('input', {
                className: 'rsi-input', value: arg, 'aria-label': '样本来源参数',
                placeholder: sampleCommand.arg,
                onChange: function (event) { setArg(event.target.value) },
              }))),
          h('pre', { className: 'rsi-pre rsi-pre-sm' }, command),
          h('div', { className: 'rsi-row' },
            h('button', { className: 'rsi-btn rsi-btn-primary', type: 'button',
              onClick: fillSampleCommand }, '生成样本任务并填入输入框'),
            h('button', { className: 'rsi-btn', type: 'button',
              onClick: function () { setNotice(copyText(command) ? '样本命令已复制。' : '复制失败；请展开命令手动复制。') } }, '复制命令')),
          h('p', { className: 'rsi-hint' },
            '页面不写样本库：导入由会话里的 Agent 执行 sample 命令完成；保留来源、用途、状态与评测隔离要求，写入后刷新这里可见。')),
        h('div', { className: 'rsi-card' },
          h('h3', { className: 'rsi-h3' }, '样本'),
          h('p', { className: 'rsi-hint' },
            '只读清单，每页 5 条；点 id 看内容。'),
          samples.length ? h('div', null,
            h('table', { className: 'rsi-table' },
              h('thead', null, h('tr', null,
                h('th', { scope: 'col' }, '样本'),
                h('th', { scope: 'col' }, '用途'),
                h('th', { scope: 'col' }, '状态'),
                h('th', { scope: 'col' }, '来源'))),
              h('tbody', null, samplePager.items.map(function (item) {
                return h('tr', { key: item.id },
                  h('td', null, h('button', { className: 'rsi-link', type: 'button', onClick: function () { openSample(item.id) }, disabled: busy === item.id },
                    item.id + (item.title ? ' · ' + item.title : ''))),
                  h('td', null, purposeLabel(item.purpose)),
                  h('td', null, statusLabel(item.status)),
                  h('td', null, item.sourceKind === 'core' ? '仓库内置' : item.sourceKind === 'runtime' ? '运行时库' : '未记录'))
              }))),
            h(Paginator, { page: samplePager.page, pages: samplePager.pages, total: samplePager.total, setPage: samplePager.setPage }))
            : h(Empty, { text: '还没有样本。' }),
          preview ? h('div', { className: 'rsi-card', style: { marginTop: '10px' } },
            h('div', { className: 'rsi-between' },
              h('h4', { className: 'rsi-h4' }, '样本 ' + preview.id),
              h('button', { className: 'rsi-btn', type: 'button', onClick: function () { setPreview(null) } }, '关闭')),
            h('dl', { className: 'rsi-kv' },
              h('dt', null, '用途/状态'), h('dd', null, purposeLabel(preview.purpose) + ' / ' + statusLabel(preview.status)),
              h('dt', null, '来源'), h('dd', null,
                preview.source && typeof preview.source === 'object'
                  ? JSON.stringify(preview.source) : dash(preview.source)),
              h('dt', null, '路径'), h('dd', null, dash(preview.path)),
              h('dt', null, '输入'), h('dd', null, h('pre', { className: 'rsi-pre' }, JSON.stringify(preview.input || {}, null, 2))),
              h('dt', null, '期望字段'), h('dd', null, (preview.expectedKeys || []).join('、') || '未记录'))) : null),
        h('div', { className: 'rsi-card' },
          h('h3', { className: 'rsi-h3' }, '接入算法'),
          h(Field, { label: '算法名称、论文或仓库',
            hint: '可填算法名、论文链接或参考实现；任务卡会按仓库的算法接入说明（skills/integrate-algorithm）生成。' },
            h('input', {
              className: 'rsi-input', value: algorithm, 'aria-label': '接入算法',
              placeholder: '例如 GEPA / https://arxiv.org/abs/…',
              onChange: function (event) { setAlgorithm(event.target.value) },
            })),
          h('div', { className: 'rsi-row' },
            h('button', { className: 'rsi-btn rsi-btn-primary', type: 'button',
              onClick: fillAlgorithmTask }, '生成 Agent 接入任务并填入输入框'),
            h('button', { className: 'rsi-btn', type: 'button',
              onClick: function () { setNotice(copyText(algorithmTask(algorithm)) ? '算法接入任务已复制。' : '复制失败；请填完参数后重试。') } }, '复制任务')),
          h('p', { className: 'rsi-hint' },
            '接入由 Agent 按 skills/integrate-algorithm 执行：改循环模块与注册表、写配方、过测试；登记后算法自动出现在新建实验的下拉里。')),
        notice ? h('p', { className: 'rsi-notice ok' }, notice) : null,
        h('div', { className: 'rsi-card' },
          h('h3', { className: 'rsi-h3' }, '算法'),
          h('p', { className: 'rsi-hint' }, '来自循环注册表、配方与提案策略；页面只读。'),
          h('table', { className: 'rsi-table' },
            h('thead', null, h('tr', null,
              h('th', { scope: 'col' }, '算法'),
              h('th', { scope: 'col' }, '类型'),
              h('th', { scope: 'col' }, '样本角色'),
              h('th', { scope: 'col' }, '说明'))),
            h('tbody', null, (boot.loops || []).map(function (item) {
              const loopRecipes = (boot.recipes || []).filter(function (recipe) {
                return recipe.loop === item.id
              })
              return h('tr', { key: 'loop-' + item.id },
                h('td', null, h('strong', null, LOOP_PUBLIC_LABEL[item.id] || item.id),
                  h('div', { className: 'rsi-meta' }, h('code', null, item.id))),
                h('td', null, LOOP_KIND_LABEL[item.kind] || item.kind),
                h('td', null, (item.roles || []).map(roleLabel).join('、') || '未记录'),
                h('td', null, h('div', null, publicText(item.description, PUBLIC_LOOP_DESCRIPTION) || '未记录'),
                  h('div', { className: 'rsi-meta' },
                    loopRecipes.length
                      ? '配方：' + loopRecipes.map(function (recipe) {
                        return recipe.id + (recipe.description ? '（' + recipePublicDescription(recipe) + '）' : '')
                      }).join('；')
                      : '当前没有配方，使用算法默认参数。')))
            }).concat((boot.proposalPolicies || []).map(function (item) {
              return h('tr', { key: 'policy-' + item.id },
                h('td', null, h('strong', null, LOOP_PUBLIC_LABEL[item.id] || item.id),
                  h('div', { className: 'rsi-meta' }, h('code', null, item.id), ' · 提案策略')),
                h('td', null, '非原生策略'),
                h('td', null, '场景候选'),
                h('td', null, item.description || '按场景文件选择提案'))
            })))),
        h('div', { className: 'rsi-card' },
          h('h3', { className: 'rsi-h3' }, '本地执行包'),
          (preps.length || validationPackages.length) ? h('div', null,
            h('div', { className: 'rsi-row' },
              h(Field, { label: '搜索执行包' },
                h('input', {
                  className: 'rsi-input', type: 'search', value: prepQuery,
                  'aria-label': '搜索执行包',
                  placeholder: '按名称、ID、类型、目标、算法或状态筛选',
                  onChange: function (event) {
                    setPrepQuery(event.target.value)
                    prepPager.setPage(0)
                    validationPager.setPage(0)
                  },
                }))),
            h('p', { className: 'rsi-hint', 'data-prep-count': filteredPreps.length + '/' + preps.length,
              'data-validation-count': filteredValidation.length + '/' + validationPackages.length },
            '本地执行包 ' + filteredPreps.length + ' / ' + preps.length + ' 个 · 验证执行包 '
              + filteredValidation.length + ' / ' + validationPackages.length + ' 个。'
              + (prepQuery.trim() ? '多个关键词须同时命中。' : ''))) : null,
          preps.length ? h('div', null,
            filteredPreps.length ? h('div', null,
              h('ul', { className: 'rsi-list' }, prepPager.items.map(function (item) {
              return h('li', { key: 'prep-' + item.id },
                h('div', { className: 'rsi-between' },
                  h('div', null,
                    h('strong', null, item.traceName || item.id),
                    h('div', { className: 'rsi-meta' }, item.id + ' · ' + (item.kind === 'policy' ? '提案策略' : targetLabel(item.target))
                      + ' · ' + statusLabel(item.status))),
                  h('button', { className: 'rsi-btn rsi-btn-sm', type: 'button', onClick: function () { restorePrep(item.id) } }, '在探索实验恢复')))
              })),
              h(Paginator, { page: prepPager.page, pages: prepPager.pages, total: prepPager.total, setPage: prepPager.setPage }))
              : h(Empty, { text: '没有匹配的本地执行包；试试其他关键词。' }))
            : h(Empty, { text: '还没有探索执行包。' }),
          validationPackages.length ? h('div', null,
            filteredValidation.length ? h('div', null,
              h('ul', { className: 'rsi-list' }, validationPager.items.map(function (item) {
              return h('li', { key: 'val-' + item.id },
                h('div', { className: 'rsi-between' },
                  h('div', null,
                    h('strong', null, item.name || item.id),
                    h('div', { className: 'rsi-meta' }, item.id + ' · 提案 ' + dash(item.proposalId)
                    + ' · ' + (item.broken ? '已损坏' : statusLabel(item.status)
                      + ' ' + String(item.completedRuns || 0) + '/' + String(item.expectedRuns || 1)))),
                  h('button', { className: 'rsi-btn rsi-btn-sm', type: 'button', onClick: function () { restoreValidation(item.id) } }, '在验证实验恢复')))
              })),
              h(Paginator, { page: validationPager.page, pages: validationPager.pages, total: validationPager.total, setPage: validationPager.setPage }))
              : h(Empty, { text: '没有匹配的验证执行包；试试其他关键词。' }))
            : h(Empty, { text: '还没有验证执行包。' }))))
    }

    function MonitorTrend(props) {
      const candidates = Array.isArray(props.candidates) ? props.candidates : []
      const arms = []
      candidates.forEach(function (item) {
        const arm = asText(item && item.arm)
        if (arm && arms.indexOf(arm) < 0) arms.push(arm)
      })
      if (!arms.length) return h(Empty, { text: '还没有可绘制的评分趋势。' })
      return h('div', null, arms.map(function (arm) {
        const rows = candidates.filter(function (item) {
          return asText(item && item.arm) === arm && typeof item.meanScore === 'number'
        })
        if (!rows.length) {
          return h('p', { key: 'trend-' + arm, className: 'rsi-hint' }, arm + '：还没有完整评分。')
        }
        const points = rows.map(function (item, index) {
          return (10 + index * 280 / Math.max(1, rows.length - 1)) + ',' + (90 - item.meanScore * 80)
        }).join(' ')
        const first = rows[0].meanScore
        const best = Math.max.apply(null, rows.map(function (item) { return item.meanScore }))
        return h('div', { key: 'trend-' + arm },
          h('div', { className: 'rsi-meta' }, arm + ' · 初始 ' + formatScore(first) + ' · 最高 ' + formatScore(best)),
          h('svg', { viewBox: '0 0 300 100', role: 'img', 'aria-label': arm + ' 探索评分趋势',
            style: { width: '300px', height: '100px', maxWidth: '100%' } },
            h('polyline', { fill: 'none', stroke: 'currentColor', strokeWidth: 2, points: points })))
      }))
    }

    function CandidateTreeNode(props) {
      const node = props.node
      const selected = props.selectedKey === node.key
      return h('li', { className: 'rsi-tree-node' },
        h('button', {
          className: 'rsi-cand-btn', type: 'button', 'aria-pressed': selected ? 'true' : 'false',
          onClick: function () { props.onSelect(node.key) },
        },
          h('span', { className: 'rsi-cand-id' }, node.candidateId),
          node.arm && props.showArm ? h('span', { className: 'rsi-meta' }, node.arm) : null,
          node.isBest ? h('span', { className: 'rsi-pill ok' }, '当前最优') : null,
          node.isInitial ? h('span', { className: 'rsi-pill' }, '初始版本') : null,
          h('span', { className: 'rsi-pill ' + (node.status === 'evaluated' ? 'ok' : node.status === 'failed' ? 'bad' : 'warn') },
            candidateStatusLabel(node.status)),
          h('span', { className: 'rsi-meta' },
            typeof node.meanScore === 'number' ? formatScore(node.meanScore)
              : (node.evaluated + '/' + (node.total === null || node.total === undefined ? '?' : node.total)))),
        node.inheritance === 'missing'
          ? h('div', { className: 'rsi-hint' },
            '列出的父候选 ' + node.parentIds.join('、') + ' 不在本臂候选记录中') : null,
        node.inheritance === 'none' && !node.isInitial
          ? h('div', { className: 'rsi-hint' }, '继承关系未记录') : null,
        node.inheritedFrom
          ? h('div', { className: 'rsi-hint' },
            '继承自 ' + dash(node.inheritedFrom.arm) + ' / ' + dash(node.inheritedFrom.candidateId)) : null,
        node.children.length
          ? h('ul', { className: 'rsi-tree' }, node.children.map(function (child) {
            return h(CandidateTreeNode, {
              key: child.key, node: child, selectedKey: props.selectedKey,
              onSelect: props.onSelect, showArm: props.showArm,
            })
          })) : null)
    }

    function MonitorPanel(props) {
      const runs = Array.isArray(props.runs) ? props.runs : []
      const [selected, setSelected] = React.useState(
        asText(props.initialRun) || asText((runs[0] || {}).prepId) || '')
      const [data, setData] = React.useState(null)
      const [events, setEvents] = React.useState([])
      const [evaluations, setEvaluations] = React.useState([])
      const [cursor, setCursor] = React.useState('')
      const [phase, setPhase] = React.useState('idle')
      const [error, setError] = React.useState('')
      const [pollError, setPollError] = React.useState('')
      const [reloadTick, setReloadTick] = React.useState(0)
      const [detailTab, setDetailTab] = React.useState('events')
      const [selectedCandidate, setSelectedCandidate] = React.useState('')
      const [candidateDetail, setCandidateDetail] = React.useState(null)
      const [candidateError, setCandidateError] = React.useState('')
      const [controlError, setControlError] = React.useState('')

      React.useEffect(function () {
        if (props.initialRun) setSelected(asText(props.initialRun))
      }, [props.initialRun])

      React.useEffect(function () {
        if (selected) return
        const fallback = asText((runs[0] || {}).prepId)
        if (fallback) setSelected(fallback)
      }, [runs, selected])

      React.useEffect(function () {
        if (!selected) return undefined
        let alive = true
        setPhase('loading')
        setError('')
        setPollError('')
        setControlError('')
        setData(null)
        setEvents([])
        setEvaluations([])
        setCursor('')
        setSelectedCandidate('')
        setCandidateDetail(null)
        setCandidateError('')
        props.prep('run-monitor', { prepId: selected, runId: selected }, true).then(function (result) {
          if (!alive) return
          if (!result || result.ok === false) throw new Error(errorText(result, '运行详情读取失败'))
          setData(result)
          setEvents(Array.isArray(result.events) ? result.events : [])
          setEvaluations(Array.isArray(result.evaluations) ? result.evaluations : [])
          setCursor(result.nextCursor === undefined || result.nextCursor === null
            ? '' : String(result.nextCursor))
          setPhase('ready')
        }).catch(function (failure) {
          if (!alive) return
          setPhase('error')
          setError(String(failure.message || failure))
        })
        return function () { alive = false }
      }, [selected, props.sessionId, props.refreshKey, reloadTick])

      React.useEffect(function () {
        if (!selected || phase !== 'ready') return undefined
        let alive = true
        let inFlight = false
        const timer = setInterval(function () {
          if (!alive || inFlight) return
          inFlight = true
          props.prep('run-monitor', {
            prepId: selected, runId: selected,
            cursor: cursor === '' ? undefined : cursor,
          }, true).then(function (result) {
            if (!alive || !result || result.ok === false) return
            const reset = Boolean(result.cursorReset) || Boolean(result.full)
            setData(result)
            if (reset) {
              setEvents(Array.isArray(result.events) ? result.events : [])
              setEvaluations(Array.isArray(result.evaluations) ? result.evaluations : [])
            } else {
              setEvents(function (current) {
                return mergeMonitorEvents(current, result.events || [])
              })
              setEvaluations(function (current) {
                return mergeMonitorEvaluations(current, result.evaluations || [])
              })
            }
            if (result.nextCursor !== undefined && result.nextCursor !== null) {
              setCursor(String(result.nextCursor))
            }
            setPollError('')
          }).catch(function (failure) {
            if (alive) setPollError(String(failure.message || failure))
          }).finally(function () {
            inFlight = false
          })
        }, 5000)
        return function () { alive = false; clearInterval(timer) }
      }, [selected, phase, cursor, props.sessionId])

      React.useEffect(function () {
        if (!selectedCandidate || !data || !data.experimentId) {
          setCandidateDetail(null)
          return undefined
        }
        const target = (data.candidates || []).find(function (item) {
          return candidateKey(item) === selectedCandidate
        })
        if (!target) {
          setCandidateDetail(null)
          return undefined
        }
        let alive = true
        setCandidateDetail(null)
        setCandidateError('')
        props.prep('candidate-read', {
          experimentId: data.experimentId, candidateId: target.candidateId,
          target: data.target, component: data.component,
          arm: target.arm, textDigest: target.textDigest || undefined,
        }, false).then(function (result) {
          if (!alive) return
          if (!result || (result.ok === false && !result.text
            && !(result.content && Object.keys(result.content.files || {}).length))) {
            setCandidateError(errorText(result, '候选正文读取失败'))
            return
          }
          setCandidateDetail(result)
          if (result.ok === false) setCandidateError(errorText(result, '候选正文与记录不一致'))
        }).catch(function (failure) {
          if (alive) setCandidateError(String(failure.message || failure))
        })
        return function () { alive = false }
      }, [selectedCandidate, data && data.experimentId, data && (data.candidates || []).length])

      function controlRun(command) {
        setControlError('')
        props.prep('run-control', {
          prepId: selected, command: command,
          actionKey: data && data.actionKey ? data.actionKey : undefined,
        }, false).then(function (result) {
          if (!result || result.ok === false) throw new Error(errorText(result, '运行控制失败'))
          if (result.warning) setPollError(result.warning)
          setReloadTick(function (value) { return value + 1 })
        }).catch(function (failure) {
          setControlError(String(failure.message || failure))
        })
      }

      if (!runs.length && !selected) {
        return h('div', { className: 'rsi-card' },
          h('h3', { className: 'rsi-h3' }, '实验监控'),
          h(Empty, { text: '还没有已登记的实验运行。启动一次实验后，这里会显示搜索进度。' }))
      }
      const options = runs.slice()
      if (selected && !options.some(function (item) { return asText(item.prepId) === selected })) {
        options.unshift({ prepId: selected, name: (data && data.name) || selected })
      }
      const shownStatus = monitorDisplayStatus(data || {})
      const tree = buildCandidateTree((data && data.candidates) || [])
      const selectedNode = selectedCandidate ? tree.byKey[selectedCandidate] : null
      const candidateArms = []
      ;((data && data.candidates) || []).forEach(function (item) {
        const arm = asText(item && item.arm)
        if (arm && candidateArms.indexOf(arm) < 0) candidateArms.push(arm)
      })
      const showArm = candidateArms.length > 1
      const totals = ((data && data.budget) || {}).totals || {}
      const baseStatus = asText(data && data.status) || 'unknown'
      const initial = ((data && data.candidates) || []).find(function (item) { return item.isInitial })
      const action = data && data.currentAction
      const actionText = action
        ? ({ evaluate: '正在评估', reflect: '正在生成候选', merge: '正在合并候选',
          optimize: '正在优化', paused: '已暂停' })[action.kind] || ('当前动作 ' + action.kind)
        : null
      const currentCandidate = action && action.candidateId
        ? tree.byKey[candidateKey({ arm: action.arm, candidateId: action.candidateId })] : null
      const actionAge = action && action.startedAt
        ? Math.max(0, Math.floor((Date.now() - new Date(action.startedAt).getTime()) / 1000))
        : null
      const sessionUnavailable = (baseStatus === 'running' || baseStatus === 'waiting_result'
        || baseStatus === 'waiting_agent') && Boolean(data && data.agentSessionId && !data.agentSession)

      return h('div', null,
        h('div', { className: 'rsi-card' },
          h('div', { className: 'rsi-between' },
            h('div', null,
              h('h3', { className: 'rsi-h3' }, '实验监控'),
              h('div', { className: 'rsi-row' },
                h('select', {
                  className: 'rsi-select', style: { maxWidth: '360px' }, value: selected,
                  'aria-label': '实验运行',
                  onChange: function (event) { setSelected(event.target.value) },
                }, options.map(function (item) {
                  return h('option', { key: item.prepId, value: item.prepId },
                    (item.name || item.prepId) + ' · ' + item.prepId)
                })),
                data ? h('span', { className: 'rsi-pill ' + monitorStatusTone(shownStatus) },
                  monitorStatusLabel(shownStatus)) : null),
              data ? h('p', { className: 'rsi-sub' },
                (data.loop ? loopLabel(data.loop) : '算法未记录') + ' · ' + (data.automationMode === 'assisted' ? '半自动执行'
                  : data.automationMode === 'manual' ? '人工执行' : asText(data.automationMode))
                + ' · ' + (data.agentSessionId ? 'Agent 会话 ' + shortId(data.agentSessionId, 12) : '尚未关联会话')
                + ' · 最近更新 ' + (data.updatedAt ? formatAge(data.secondsSinceUpdate) : '未记录')) : null),
              data ? h('p', { className: 'rsi-sub' },
                '目标 ' + targetLabel(data.target)
                + (data.component ? ' · 范围 ' + data.component : '')
                + ' · 开始时间 ' + (data.startedAt ? formatAt(data.startedAt) : '未记录')) : null,
              data && data.agentSessionId ? h('p', { className: 'rsi-hint' }, monitorSessionLabel(data)) : null,
              data && data.waitingApproval ? h('p', { className: 'rsi-hint' },
                '当前动作等待人工确认；请在关联会话中处理。') : null,
            h('div', { className: 'rsi-row' },
              data && data.agentSessionId ? h('button', {
                className: 'rsi-btn', type: 'button',
                onClick: function () {
                  if (!openAgentSession(data.agentSessionId)) {
                    setControlError('当前界面不能打开会话 ' + data.agentSessionId + '，请在侧栏查找该会话。')
                  }
                },
              }, '打开会话') : null,
              data && !data.paused && ['running', 'waiting_result', 'waiting_agent', 'waiting_approval', 'lost'].indexOf(baseStatus) >= 0
                ? h('button', { className: 'rsi-btn', type: 'button',
                  onClick: function () { controlRun('pause') } }, '暂停') : null,
              data && data.paused && baseStatus !== 'completed' && baseStatus !== 'stopped'
                ? h('button', { className: 'rsi-btn', type: 'button',
                  onClick: function () { controlRun('resume') } }, '恢复') : null,
              data && ['completed', 'stopped', 'failed', 'unknown', 'preparing'].indexOf(baseStatus) < 0
                ? h('button', { className: 'rsi-btn', type: 'button',
                  onClick: function () { controlRun('stop') } }, '停止') : null)),
          phase === 'loading' ? h('p', { className: 'rsi-loading' }, '正在读取运行详情…') : null,
          phase === 'error' ? h(ErrorBox, { message: error || '运行详情读取失败' }) : null,
          pollError ? h('p', { className: 'rsi-hint', role: 'status' }, '轮询读取失败，保留上次结果：' + pollError) : null,
          controlError ? h(ErrorBox, { message: controlError }) : null,
          data && data.stateError ? h(ErrorBox, { message: '运行状态不可读：' + data.stateError }) : null,
          data && data.executionError ? h(ErrorBox, { message: '执行错误：' + data.executionError }) : null,
          data && (data.updateDelayed || data.stale) ? h('div', { className: 'rsi-monitor-note', role: 'status' },
            '最近一次实验记录更新于 ' + formatAge(data.secondsSinceUpdate) + '。') : null,
          data && sessionUnavailable ? h('p', { className: 'rsi-hint' },
            '无法读取关联会话状态；当前保留上次已知执行阶段。') : null,
          data && data.agentSessionError ? h('p', { className: 'rsi-hint' },
            '会话状态不可读：' + String(data.agentSessionError).slice(0, 160)) : null,
          data && data.stopReason ? h('p', { className: 'rsi-hint' },
            '实验停止原因：' + data.stopReason) : null,
          data && data.algorithmStopReason ? h('p', { className: 'rsi-hint' },
            '算法终止原因：' + data.algorithmStopReason) : null),
        data ? h('div', null,
          h('div', { className: 'rsi-card' },
            h('div', { className: 'rsi-row' },
              h('span', { className: 'rsi-meta' }, '当前阶段'),
              h('strong', null, actionText || monitorStageLabel(data.stage)),
              action && action.candidateId ? h('span', { className: 'rsi-meta' }, '候选 ' + action.candidateId) : null,
              action && action.sampleId ? h('span', { className: 'rsi-meta' }, '样本 ' + action.sampleId) : null,
              data.waitingApproval ? h('span', { className: 'rsi-pill warn' }, '等待对话确认') : null),
            action && action.kind === 'evaluate' ? h('p', { className: 'rsi-hint' },
              '正在评估候选 ' + dash(action.candidateId)
              + (currentCandidate && currentCandidate.total
                ? ' · 当前样本 ' + String(Math.min((currentCandidate.evaluated || 0) + 1, currentCandidate.total))
                  + ' / ' + String(currentCandidate.total)
                : '')
              + (actionAge !== null ? ' · 本次评估已用时 ' + formatDuration(actionAge) : '')) : null,
            h('div', { className: 'rsi-kpis' },
              h('div', { className: 'rsi-kpi' },
                h('div', { className: 'rsi-kpi-label' }, '当前最优评分（探索样本）'),
                h('div', { className: 'rsi-kpi-value' }, formatScore(data.bestScore)),
                h('div', { className: 'rsi-kpi-sub' },
                  '初始 ' + (initial ? formatScore(initial.meanScore) : '未记录'))),
              h('div', { className: 'rsi-kpi' },
                h('div', { className: 'rsi-kpi-label' }, '累计 Token'),
                h('div', { className: 'rsi-kpi-value' }, formatTokens((totals.tokens || {}).used)),
                h('div', { className: 'rsi-kpi-sub' },
                  '预算 ' + ((totals.tokens || {}).limit === null || (totals.tokens || {}).limit === undefined
                    ? '未记录' : formatTokens(totals.tokens.limit)))),
              h('div', { className: 'rsi-kpi' },
                h('div', { className: 'rsi-kpi-label' }, '候选方案'),
                h('div', { className: 'rsi-kpi-value' }, String(((data.candidates || []).filter(function (item) {
                  return !item.isInitial
                })).length)),
                h('div', { className: 'rsi-kpi-sub' }, '不含初始版本；共 ' + String((data.candidates || []).length) + ' 个')),
              h('div', { className: 'rsi-kpi' },
                h('div', { className: 'rsi-kpi-label' }, '评估次数'),
                h('div', { className: 'rsi-kpi-value' },
                  String((totals.target_runs || {}).used === undefined ? '未记录' : totals.target_runs.used)
                  + ' / ' + ((totals.target_runs || {}).limit === null || (totals.target_runs || {}).limit === undefined
                    ? '未记录' : String(totals.target_runs.limit))),
                h('div', { className: 'rsi-kpi-sub' }, '实际执行的评估调用；包含各臂复评')))),
          h('div', { className: 'rsi-monitor-grid' },
            h('div', { className: 'rsi-card' },
              h('h3', { className: 'rsi-h3' }, '候选关系'),
              h('p', { className: 'rsi-hint' }, '父子关系只取记录里的真实 parent；没有记录的节点不会被推断。'),
              tree.roots.length
                ? h('ul', { className: 'rsi-tree', style: { borderLeft: '0', paddingLeft: '0' } },
                  tree.roots.map(function (node) {
                    return h(CandidateTreeNode, {
                      key: node.key, node: node, selectedKey: selectedCandidate,
                      onSelect: setSelectedCandidate, showArm: showArm,
                    })
                  }))
                : h(Empty, { text: '还没有候选。' })),
            h('div', { className: 'rsi-card' },
              h('h3', { className: 'rsi-h3' }, selectedNode
                ? selectedNode.candidateId + ' · 候选详情' : '候选详情'),
              selectedNode ? h('div', null,
                h('dl', { className: 'rsi-kv' },
                  h('dt', null, '评分'), h('dd', null, formatScore(selectedNode.meanScore)),
                  h('dt', null, '状态'), h('dd', null,
                    candidateStatusLabel(selectedNode.status)
                    + (selectedNode.isBest ? ' · 当前最优' : '')),
                  h('dt', null, '所属臂'), h('dd', null, dash(selectedNode.arm)),
                  h('dt', null, '评估样本'), h('dd', null,
                    String(selectedNode.evaluated || 0) + ' / '
                    + (selectedNode.total === null || selectedNode.total === undefined
                      ? '未记录' : String(selectedNode.total))),
                  h('dt', null, '父候选'), h('dd', null,
                    (selectedNode.parentIds || []).length
                      ? selectedNode.parentIds.join('、')
                        + (selectedNode.inheritance === 'missing' ? '（不在本臂记录中）' : '')
                      : (selectedNode.isInitial ? '初始版本' : '继承关系未记录')),
                  h('dt', null, '内容摘要'), h('dd', null,
                    selectedNode.textDigest ? shortId(selectedNode.textDigest, 24) : '未记录')),
                selectedNode.inheritedFrom ? h('dl', { className: 'rsi-kv' },
                  h('dt', null, '继承来源'), h('dd', null,
                    dash(selectedNode.inheritedFrom.arm) + ' / '
                    + dash(selectedNode.inheritedFrom.candidateId))) : null,
                selectedNode.hasDiff ? h('p', { className: 'rsi-hint' }, '这条候选记录包含与父候选的差异。') : null,
                candidateError ? h(ErrorBox, { message: candidateError }) : null,
                candidateDetail
                  ? h(CandidateChanges, { data: candidateDetail })
                  : h('p', { className: 'rsi-hint' }, '选择上面的候选后读取其修改内容；内容不随树轮询返回。'))
                : h(Empty, { text: '在左侧选择一条候选查看评分、来源与正文。' }))),
          h('div', { className: 'rsi-card' },
            h('h3', { className: 'rsi-h3' }, '实验指标变化'),
            h('p', { className: 'rsi-hint' }, '这里只画探索样本评分；正式验证结论在提案与交付中查看。'),
            h(MonitorTrend, { candidates: (data && data.candidates) || [] })),
          h('div', { className: 'rsi-card' },
            h('h3', { className: 'rsi-h3' }, '运行记录'),
            h('div', { className: 'rsi-subtabs' },
              [['events', '执行记录'], ['evaluations', '逐次评估'], ['candidates', '候选方案'],
                ['proposals', '关联提案']].map(function (entry) {
                return h('button', { key: entry[0], className: 'rsi-subtab', type: 'button',
                  'aria-pressed': detailTab === entry[0] ? 'true' : 'false',
                  onClick: function () { setDetailTab(entry[0]) } }, entry[1])
              })),
            detailTab === 'events'
              ? (events.length
                ? h('ul', { className: 'rsi-timeline' }, events.slice().sort(function (left, right) {
                  return Number(right.seq || 0) - Number(left.seq || 0)
                }).map(function (event) {
                  return h('li', { key: String(event.seq) },
                    h('span', { className: 'rsi-timeline-time' },
                      event.at ? formatAt(event.at) : '时间未记录'),
                    monitorEventText(event))
                }))
                : h(Empty, { text: '还没有执行事件记录。' }))
              : detailTab === 'evaluations'
                ? (evaluations.length
                  ? h('table', { className: 'rsi-table' },
                    h('thead', null, h('tr', null,
                      h('th', { scope: 'col' }, '范围'), h('th', { scope: 'col' }, '候选'),
                      h('th', { scope: 'col' }, '样本'),
                      h('th', { scope: 'col' }, '评分'), h('th', { scope: 'col' }, 'Token'),
                      h('th', { scope: 'col' }, '时间'))),
                    h('tbody', null, evaluations.slice().reverse().map(function (item) {
                      return h('tr', { key: String(item.evaluationId) },
                        h('td', null, item.scope === 'eval' ? '臂后复评' : '搜索'),
                        h('td', null, dash(item.candidateId)),
                        h('td', null, dash(item.sampleId)),
                        h('td', null, formatScore(item.score)),
                        h('td', null, item.tokens === null || item.tokens === undefined
                          ? '未记录' : formatTokens(item.tokens)),
                        h('td', null, item.at ? formatAt(item.at) : '未记录'))
                    })))
                  : h(Empty, { text: '还没有逐次评估记录。' }))
                : detailTab === 'candidates'
                  ? ((data.candidates || []).length
                    ? h('table', { className: 'rsi-table' },
                      h('thead', null, h('tr', null,
                        h('th', { scope: 'col' }, '候选'), h('th', { scope: 'col' }, '所属臂'),
                        h('th', { scope: 'col' }, '父候选'), h('th', { scope: 'col' }, '状态'),
                        h('th', { scope: 'col' }, '探索均分'))),
                      h('tbody', null, (data.candidates || []).map(function (item) {
                        return h('tr', { key: candidateKey(item) },
                          h('td', null, item.candidateId),
                          h('td', null, dash(item.arm)),
                          h('td', null, (item.parentIds || []).length ? item.parentIds.join('、')
                            : (item.isInitial ? '初始版本' : '继承关系未记录')),
                          h('td', null, candidateStatusLabel(item.status)
                            + (item.isBest ? ' · 当前最优' : '')),
                          h('td', null, formatScore(item.meanScore)))
                      })))
                    : h(Empty, { text: '还没有候选方案。' }))
                  : h('p', { className: 'rsi-hint' },
                    '提案关联由候选正文摘要与固定版本确定；监控首版不在这里猜测提案归属。')))
        : null)
    }

    // ---- 整页 ------------------------------------------------------------------

    let rpcCall = null

    function makeRpc() {
      return async function rpc(endpoint, payload) {
        if (typeof rpcCall === 'function') return rpcCall(endpoint, payload)
        throw new Error('connection 服务不可用')
      }
    }

    function rpcFromCtx(ctx) {
      const connection = ctx.get('connection')
      return async function call(endpoint, payload) {
        if (!connection || !connection.rpc || typeof connection.rpc.call !== 'function') {
          throw new Error('connection 服务不可用：拿不到 DSH 的 RPC 通道')
        }
        const outer = await connection.rpc.call(CHANNEL, String(endpoint), payload === undefined ? {} : payload)
        if (outer && outer.ok === false) {
          const error = new Error((outer.error && outer.error.message) || 'RPC 调用失败')
          error.code = outer.error && outer.error.code
          error.details = (outer.error && outer.error.details) || {}
          throw error
        }
        return outer && Object.prototype.hasOwnProperty.call(outer, 'value') ? outer.value : outer
      }
    }

    // 放在主导航之后、任何页面内容之前，切换标签后仍能回来查同一个词。
    function Glossary() {
      return h('details', {
        className: 'rsi-card rsi-glossary', 'data-rsi-glossary': 'true', open: true,
      },
        h('summary', null, '常用术语：第一次使用先看这里'),
        h('dl', { className: 'rsi-glossary-grid' }, GLOSSARY.map(function (entry) {
          return h('div', { key: entry.term }, h('dt', null, entry.term), h('dd', null, entry.text))
        })))
    }

    function Page(props) {
      const sessionId = asText(props && props.sessionId)
      const [tab, setTab] = React.useState('experiments')
      const [experimentView, setExperimentView] = React.useState('new')
      const [validationView, setValidationView] = React.useState('new')
      const [validationRecordMode, setValidationRecordMode] = React.useState('list')
      const [refreshTick, setRefreshTick] = React.useState(0)
      const [list, setList] = React.useState(null)
      const [listPhase, setListPhase] = React.useState('loading')
      const [listError, setListError] = React.useState('')
      const [proposals, setProposals] = React.useState(null)
      const [proposalsError, setProposalsError] = React.useState('')
      const [boot, setBoot] = React.useState(null)
      const [bootError, setBootError] = React.useState('')
      const [preps, setPreps] = React.useState([])
      const [prepsError, setPrepsError] = React.useState('')
      const [validationPackages, setValidationPackages] = React.useState([])
      const [runs, setRuns] = React.useState([])
      const [monitorRun, setMonitorRun] = React.useState('')
      const [candidateSource, setCandidateSource] = React.useState(null)
      const [sourceProposal, setSourceProposal] = React.useState('')
      const [restoreDraft, setRestoreDraft] = React.useState(null)
      const [restoreExplorePackage, setRestoreExplorePackage] = React.useState(null)
      const [restoreValidation, setRestoreValidation] = React.useState(null)
      const [restoreValidationPackage, setRestoreValidationPackage] = React.useState(null)
      const [validationEventId, setValidationEventId] = React.useState('')
      const [attributionFocus, setAttributionFocus] = React.useState(null)
      const rpc = React.useMemo(function () { return makeRpc() }, [])
      const attributionExploreGeneration = React.useMemo(function () { return { seq: 0 } }, [])

      function prep(action, payload, refresh) {
        return rpc('rsi-prep', {
          sessionId: sessionId, action: action, payload: payload || {}, refresh: Boolean(refresh),
        })
      }

      React.useEffect(function () {
        let alive = true
        setListPhase('loading')
        setListError('')
        setProposalsError('')
        setBootError('')
        setPrepsError('')
        // 首屏五个读并成一次准备调用：一个 Python 进程返回全部数据。
        prep('mount', {}, refreshTick > 0).then(function (data) {
          if (!alive) return
          if (!data || data.ok === false) throw new Error(errorText(data, '面板数据读取失败'))
          setList(data.list || null)
          setListPhase('ready')
          setProposals(data.proposals || [])
          if (data.bootstrap && data.bootstrap.ok) {
            setBoot(data.bootstrap)
            setBootError('')
          } else {
            setBoot(null)
            setBootError((data.bootstrap && (data.bootstrap.error || data.bootstrap.message))
              || data.bootstrapError || '准备数据读取失败')
          }
          setPreps(data.preps || [])
          setValidationPackages(data.validationPackages || [])
          setRuns(data.runs || [])
        }).catch(function (failure) {
          if (!alive) return
          const message = String(failure.message || failure)
          setListPhase('error')
          setListError(message)
          setProposalsError(message)
          setBootError(message)
          setPrepsError(message)
          setRuns([])
        })
        return function () { alive = false }
      }, [sessionId, refreshTick])

      React.useEffect(function () {
        if (tab !== 'validation' && tab !== 'monitor') return undefined
        let alive = true
        const timer = setInterval(function () {
          prep('runs', {}, true).then(function (data) {
            if (!alive || !data || !Array.isArray(data.runs)) return
            setRuns(data.runs)
          }).catch(function () {})
        }, 5000)
        return function () { alive = false; clearInterval(timer) }
      }, [sessionId, tab])

      function refresh() { setRefreshTick(function (value) { return value + 1 }) }

      async function openAttributionExplore(result, region) {
        const failure = validateAttributionSuggestion(result, region, boot)
        if (failure) return failure
        const generation = attributionExploreGeneration.seq + 1
        attributionExploreGeneration.seq = generation
        let data
        try {
          data = await prep('attribution-prepare', {
            target: region.target_kind, component: region.region,
            attribution: {
              id: result.id, snapshotId: result.snapshotId, sourceId: result.sourceId,
            },
          })
        } catch (failure) {
          if (attributionExploreGeneration.seq !== generation) return ''
          return '归因建议准备失败：' + String(failure.message || failure)
        }
        if (attributionExploreGeneration.seq !== generation) return ''
        if (!data || data.ok === false) {
          return '归因建议准备失败：' + errorText(data, '无法读取归因建议')
        }
        const patch = data.draftPatch || {}
        const base = attributionExploreDraft(result, region)
        setRestoreDraft(Object.assign({}, base, patch, {
          attribution: patch.attribution || base.attribution,
          target: patch.target || base.target,
          component: patch.component || base.component,
          goal: base.goal || patch.goal || '',
          seed: patch.seed || {},
        }))
        setRestoreExplorePackage(null)
        setCandidateSource(null)
        setTab('explore')
        return ''
      }

      const source = (list && list.source) || (boot && { root: boot.root, base: boot.base }) || {}
      const sourceText = source.base ? source.base : (source.root || '运行时数据')
      const counts = (list && list.counts) || {}
      const experimentViewActive = tab === 'explore' ? 'new' : experimentView
      const experimentTabs = ['experiments', 'explore', 'attribution', 'validation']
      const recordCount = ((list && list.experiments) || []).length
        + ((list && list.searches) || []).length
      const experimentNavigation = [
        ['experiments', 'new', '新建实验'],
        ['experiments', 'packages', '探索执行包 ' + String(preps.length)],
        ['attribution', '', 'Trace 归因'],
        ['validation', 'new', '新建验证'],
        ['validation', 'packages', '验证执行包 ' + String(validationPackages.length)],
        ['validation', 'records', '实验记录 ' + String(recordCount)],
        ['validation', 'compare', '实验对比'],
        ['experiments', 'config', '配置管理'],
      ]

      function renderTab() {
        if (tab === 'experiments' || tab === 'explore') {
          return h(ExplorePanel, {
            externalNavigation: true,
            view: experimentViewActive,
            onViewChange: setExperimentView,
            sessionId: sessionId, prep: prep, boot: boot, bootError: bootError,
            list: list, source: source, preps: preps, prepsError: prepsError,
            initialDraft: restoreDraft,
            initialCandidateSource: candidateSource,
            onOpenProposal: function (id) { setSourceProposal(id); setTab('proposal') },
            initialPackage: restoreExplorePackage,
            onConsumeRestore: function () {
              setRestoreDraft(null)
              setRestoreExplorePackage(null)
            },
            onRefresh: refresh,
            onOpenMonitor: function (prepId) {
              if (prepId) setMonitorRun(prepId)
              setTab('monitor')
            },
          })
        }
        if (tab === 'monitor') {
          return h(MonitorPanel, {
            sessionId: sessionId, prep: prep, runs: runs,
            initialRun: monitorRun, refreshKey: refreshTick,
          })
        }
        if (tab === 'attribution') {
          return h(AttributionPanel, {
            sessionId: sessionId, prep: prep, source: source,
            initialResult: attributionFocus,
            onConsumeInitialResult: function () { setAttributionFocus(null) },
            onOpenExplore: openAttributionExplore,
          })
        }
        if (tab === 'proposal') {
          return h(ProposalPanel, {
            key: sourceProposal || 'proposal', initialProposalId: sourceProposal, initialMode: sourceProposal ? 'detail' : undefined,
            onOpenCandidate: function (origin) { setCandidateSource(origin); setTab('explore') },
            sessionId: sessionId, rpc: rpc, prep: prep, boot: boot,
            searches: (list && list.searches) || [],
            proposals: proposals || [], proposalsError: proposalsError,
            refreshKey: refreshTick, onRefresh: refresh, source: source,
            onOpenValidationEvent: function (eventId) {
              setValidationEventId(eventId)
              setValidationRecordMode('detail')
              setValidationView('records')
              setTab('validation')
            },
            onOpenAttribution: function (attribution) {
              setAttributionFocus(attribution)
              setTab('attribution')
            },
            onVerify: function (item) {
              setRestoreValidation({ proposalId: item.proposalId, proposalEventId: item.latestEventId })
              setValidationRecordMode('list')
              setValidationView('new')
              setTab('validation')
            },
          })
        }
        if (tab === 'validation' || tab === 'analysis') {
          return h(ValidationPanel, {
            key: tab,
            externalNavigation: true,
            view: tab === 'analysis' ? 'compare' : validationView,
            onViewChange: setValidationView,
            recordMode: validationRecordMode,
            onRecordModeChange: setValidationRecordMode,
            initialView: tab === 'analysis' ? 'compare' : 'new',
            sessionId: sessionId, rpc: rpc, prep: prep, boot: boot, bootError: bootError,
            proposals: proposals || [], validationPackages: validationPackages,
            initialForm: restoreValidation,
            initialPackage: restoreValidationPackage,
            initialEventId: validationEventId,
            list: list,
            runs: runs,
            onConsumeEvent: function () { setValidationEventId('') },
            onOpenProposal: function (id) { setSourceProposal(id); setTab('proposal') },
            onOpenCandidate: function (origin) { setCandidateSource(origin); setTab('explore') },
            onOpenAttribution: function (attribution) { setAttributionFocus(attribution); setTab('attribution') },
            onOpenMonitor: function () { setTab('monitor') },
            refreshKey: refreshTick,
            onConsumeRestore: function () {
              setRestoreValidation(null)
              setRestoreValidationPackage(null)
            },
            onRefresh: refresh, source: source,
          })
        }
        return h(ResourcesPanel, {
          sessionId: sessionId, prep: prep, boot: boot, bootError: bootError,
          proposals: proposals || [], preps: preps, validationPackages: validationPackages,
          onOpenExplore: function (draft, packageInfo) {
            setRestoreDraft(draft)
            setRestoreExplorePackage(packageInfo || null)
            setExperimentView('new')
            setTab('explore')
          },
          onOpenValidation: function (form, packageInfo) {
            setRestoreValidation(form)
            setRestoreValidationPackage(packageInfo || null)
            setValidationRecordMode('list')
            setValidationView('new')
            setTab('validation')
          },
        })
      }

      return h('div', { className: 'rsi-page' }, h('div', { className: 'rsi-shell' },
        h('header', { className: 'rsi-head' },
          h('div', null,
            h('h1', { className: 'rsi-title' }, '实验台'),
            h('p', { className: 'rsi-sub' }, 'Ascend Sleuth · 从目标到候选、验证与交付 · v' + PLUGIN_VERSION)),
          h('div', { className: 'rsi-head-actions' },
            h('details', { className: 'rsi-source', title: sourceText },
              h('summary', null, '数据位置'), h('code', null, sourceText)),
            h('button', { className: 'rsi-btn', type: 'button', onClick: refresh }, '刷新'))),
        h('nav', { className: 'rsi-tabs', 'aria-label': '实验台主导航' }, TABS.map(function (item) {
          const selected = item.id === 'experiments'
            ? experimentTabs.includes(tab) : tab === item.id
          return h('button', {
            key: item.id, className: 'rsi-tab', type: 'button', title: item.tip,
            'aria-pressed': selected ? 'true' : 'false',
            onClick: function () {
              if (item.id === 'experiments') {
                setTab('experiments')
                setExperimentView('new')
              } else {
                setTab(item.id)
              }
            },
          }, item.label)
        })),
        h(Glossary),
        experimentTabs.includes(tab)
          ? h('nav', { className: 'rsi-row rsi-expnav', 'aria-label': '实验操作' },
            experimentNavigation.map(function (item) {
                const active = item[0] === 'experiments'
                  ? (tab === 'experiments' || tab === 'explore') && experimentViewActive === item[1]
                  : tab === item[0] && (tab !== 'validation' || validationView === item[1])
                return h('button', { key: item[0] + ':' + item[1], className: 'rsi-subtab', type: 'button',
                  'aria-pressed': active ? 'true' : 'false',
                  onClick: function () {
                    if (item[0] === 'experiments') {
                      setTab('experiments')
                      setExperimentView(item[1])
                    } else if (item[0] === 'validation') {
                      setTab('validation')
                      setValidationView(item[1])
                      if (item[1] === 'records') setValidationRecordMode('list')
                    } else {
                      setTab(item[0])
                    }
                  } }, item[2])
              })) : null,
        listPhase === 'error' ? h(ErrorBox, { message: listError }) : null,
        listPhase === 'loading' && !list ? h('p', { className: 'rsi-loading' }, '正在读取实验记录…') : null,
        h('main', { className: 'rsi-main' }, renderTab()),
        h('p', { className: 'rsi-hint', style: { marginTop: '18px' } },
          '本机记录 · 实验 ' + String(counts.experiments || 0)
          + ' · 提案 ' + String((proposals || []).length) + ' · 搜索 ' + String(counts.searches || 0))))
    }

    // ---- 图标、样式与装配 ------------------------------------------------------

    function Icon(props) {
      return h('svg', { width: 18, height: 18, viewBox: '0 0 24 24', fill: 'none', 'aria-hidden': 'true' },
        h('path', { d: 'M4 19V5m0 14h16M8 15l3-4 3 2 4-6', stroke: 'currentColor', strokeWidth: 1.7, strokeLinecap: 'round', strokeLinejoin: 'round' }))
    }

    function insertStyles() {
      const tag = document.createElement('style')
      tag.dataset.rsiObservatory = 'true'
      tag.textContent = CSS
      document.head.appendChild(tag)
      return function dispose() { tag.remove() }
    }

    const plugin = {
      name: 'dsh-rsi-observatory',
      inject: ['slots', 'connection', 'uiWorkspace', 'workspaces'],
      apply(ctx) {
        const slots = ctx.get('slots')
        if (slots === undefined) {
          console.error('[rsi-observatory] slots 服务不可用，界面不注册')
          return undefined
        }
        rpcCall = rpcFromCtx(ctx)
        const workspace = ctx.get('uiWorkspace')
        uiWorkspaceService = workspace && (typeof workspace.startSession === 'function'
          || typeof workspace.openSession === 'function') ? workspace : null
        const workspaces = ctx.get('workspaces')
        workspacesService = workspaces && workspaces.list ? workspaces : null
        const disposers = []
        try {
          disposers.push(ctx.effect(() => insertStyles(), 'rsi-observatory: styles'))
        } catch (error) {
          disposers.push(insertStyles())
        }
        try {
          disposers.push(ctx.effect(() => slots.inject('main', () => slots.register({
            name: 'main', key: PANEL_ID,
          }, Page)), 'rsi-observatory: main page'))
          disposers.push(ctx.effect(() => slots.inject('sidebar.panellist', () => slots.register({
            name: 'sidebar.panellist', id: PANEL_ID, order: 50, label: PANEL_LABEL,
          }, Icon)), 'rsi-observatory: sidebar icon'))
          disposers.push(ctx.effect(() => slots.inject('conversation.input.right', () => slots.register({
            name: 'conversation.input.right', id: PANEL_ID + '-composer', order: 70,
          }, ComposerBridge)), 'rsi-observatory: composer bridge'))
        } catch (error) {
          console.error('[rsi-observatory] 注册失败: ' + String((error && error.message) || error))
        }
        return function dispose() {
          if (uiWorkspaceService === workspace) uiWorkspaceService = null
          if (workspacesService === workspaces) workspacesService = null
          for (const dispose of disposers) {
            try {
              if (typeof dispose === 'function') dispose()
            } catch (error) {
              // 一个卸不掉不阻塞其余
            }
          }
        }
      },
    }

    plugin.__test = {
      TABS, Page, ExplorePanel, AlgorithmGuide, LOOP_GUIDE, loopGuideRows,
      ExecPackages, prepMatchesQuery, restoreVersionNotice,
      AttributionPanel, ProposalPanel, ValidationPanel, ResourcesPanel,
      MonitorPanel, MonitorTrend, CandidateTreeNode,
      AttributionResult, TraceEvidence,
      ConfigPanel, ConfigFields, VersionTree, ProposalList, ProposalDetail, PRTracking, CandidateSource, SearchCandidates, DiffView, CandidateChanges, diffFiles, SampleChecks,
      AgentAction, AgentStatus, ScoringCard, Tip, Field, deliveryValidationText,
      ExperimentDetail, CompareView, ParetoView, MetricHelp, StageTrack, HistoryList, TrustPanel,
      ConditionTable, ResultMetricTable, CompareStats, CandidateMatrix, ValidationRecordList,
      decisionLabel, decisionTone, statusLabel, purposeLabel, roleLabel, targetLabel, gapLabel,
      objectTypeLabel, objectTypeUse, sampleCompactTitle,
      phaseLabel, compareSourceLabel, conditionGroupLabel, metricValueText, formatDelta, formatRate,
      traceReportText, traceVersionMeta,
      formatAt, formatScore, formatValue, traceTitle, changeHeadline, versionLabel, versionRows,
      formatTokens, formatDuration, formatAge, budgetSeconds, monitorStatusLabel, monitorStatusTone,
      monitorDisplayStatus, monitorEventLabel, monitorEventText, mergeMonitorEvents,
      mergeMonitorEvaluations, buildCandidateTree, candidateKey, candidateStatusLabel,
      MONITOR_STAGE_LABEL, monitorStageLabel,
      GLOSSARY, Glossary, REGION_PUBLIC, regionPublic,
      CONFIG_GROUP_LABEL, configFieldLabel,
      PUBLIC_RECIPE_DESCRIPTION, PUBLIC_RECIPE_USE_WHEN, PUBLIC_LOOP_DESCRIPTION,
      recipePublicDescription, recipePublicUseWhen, publicText,
      PR_STATE_LABEL, PR_REVIEW_LABEL, prStateLabel, prDraftLabel, prReviewLabel,
      LOOP_PUBLIC_LABEL, TARGET_LABEL, OBJECT_TYPE_LABEL, OBJECT_TYPE_USE,
      configHelp, configLeafPaths, configHelpCoverage, paramHelpCoverage, paramTip, paramDefaultText,
      budgetBoundaryText, BUDGET_CHECKS, loopChoiceTip, recipeChoiceTip,
      CONFIG_HELP, POLICY_HELP_ALIASES, VALIDATION_FIELD_TIPS, FORM_FIELD_TIPS,
      configSourceName, configSourceText, defaultRecipeDraft, defaultDraft, rolesForDraft, sampleDraftCheck, diffRows,
      searchLoopsForTarget, searchRecipesForTarget,
      loopLabel, recipeLabel, loopChangePlan, expandScopeIds, orderedScopeIds, seedHasContent, scopeChangeNotice,
      shortLabel, attributionHint, tipPlacement,
      attributionExploreDraft, validateAttributionSuggestion,
      pageSlice, Paginator, PAGE_SIZE,
      TRACE_PAGE_SIZE,
      buildAgentInstruction, agentSessionNotice, openAgentSession, agentSessionText,
      matchWorkspaceId, startAgentSession,
      fillComposer, fillNotice, setDeep, getDeep,
    }

    return plugin
  },
})
