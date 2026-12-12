// client 半测试：模块形态、三个注册面、纯组件的渲染文本与格式化工具。
// 用 vm + mock React，不依赖 DSH、不碰浏览器；视觉与交互仍要在真机看一眼。

import assert from 'node:assert/strict'
import test from 'node:test'
import vm from 'node:vm'
import { readFileSync } from 'node:fs'

const src = readFileSync(new URL('../lib/client.js', import.meta.url), 'utf8')
const listFixture = JSON.parse(readFileSync(new URL('./fixtures/list.json', import.meta.url), 'utf8'))
const detailFixture = JSON.parse(readFileSync(new URL('./fixtures/detail.json', import.meta.url), 'utf8'))
const searchDetailFixture = JSON.parse(readFileSync(new URL('./fixtures/search-detail.json', import.meta.url), 'utf8'))
const compareFixture = JSON.parse(readFileSync(new URL('./fixtures/compare.json', import.meta.url), 'utf8'))

function makeReact() {
  return {
    createElement(type, props, ...children) {
      return { type, props: props || {}, children }
    },
    useState(value) { return [value, () => {}] },
    useEffect() {},
    useMemo(fn) { return fn() },
  }
}

function loadPlugin(services = {}, reactOverride = null) {
  let definition = null
  const documentStub = {
    head: { appendChild() {} },
    createElement() {
      return {
        dataset: {},
        textContent: '',
        remove() {},
        setAttribute() {},
      }
    },
  }
  const context = vm.createContext({
    window: { __ModuleLoader__: { load(value) { definition = value } } },
    document: documentStub,
    console,
  })
  vm.runInContext(src, context, { filename: 'client.js' })
  assert.ok(definition, 'client.js 应调用 window.__ModuleLoader__.load')
  assert.equal(definition.id, 'dsh-rsi-observatory')
  const React = reactOverride || makeReact()
  const plugin = definition.factory((name) => {
    assert.equal(name, 'react')
    return React
  })
  assert.ok(plugin && typeof plugin === 'object')
  const slots = {
    inject(name, register) {
      register()
      return () => {}
    },
    register(options, component) { return Object.assign({}, options, { component }) },
  }
  const ctx = {
    get(name) {
      return services[name] !== undefined ? services[name]
        : (name === 'slots' ? slots : undefined)
    },
    effect(fn) {
      const dispose = fn()
      return () => { if (typeof dispose === 'function') dispose() }
    },
  }
  plugin.apply(ctx)
  return { plugin, documentStub }
}

function render(node) {
  if (node === null || node === undefined || node === false) return []
  if (typeof node === 'string' || typeof node === 'number') return [String(node)]
  if (Array.isArray(node)) return node.flatMap(render)
  const props = Object.assign({}, node.props || {})
  if (node.children && node.children.length) {
    props.children = node.children.length === 1 ? node.children[0] : node.children
  }
  if (typeof node.type === 'function') return render(node.type(props))
  return render(node.children || [])
}

function textOf(node) {
  return render(node).join(' ')
}

// 只读默认展开的内容，避免把折叠细节误当成页面首屏。
function visibleTextOf(node) {
  if (node === null || node === undefined || node === false) return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(visibleTextOf).join(' ')
  if (typeof node.type === 'function') return visibleTextOf(node.type(node.props || {}))
  if (node.type === 'details' && !node.props.open) {
    return visibleTextOf(node.children.find(child => child && child.type === 'summary'))
  }
  return visibleTextOf(node.children || [])
}

test('模块形态与三个注册面', () => {
  const { plugin } = loadPlugin()
  assert.equal(plugin.name, 'dsh-rsi-observatory')
  assert.ok(plugin.inject.includes('slots'))
  assert.ok(plugin.inject.includes('connection'))
  assert.ok(plugin.inject.includes('uiWorkspace'))

  const registered = []
  const slots = {
    inject(name, register) {
      const entry = register()
      registered.push({ name, entry })
      return () => {}
    },
    register(options, component) { return Object.assign({}, options, { component }) },
  }
  const ctx = {
    get(name) { return name === 'slots' ? slots : undefined },
    effect(fn) {
      const dispose = fn()
      return () => { if (typeof dispose === 'function') dispose() }
    },
  }
  const dispose = plugin.apply(ctx)
  assert.equal(typeof dispose, 'function')
  const main = registered.find((item) => item.name === 'main')
  const side = registered.find((item) => item.name === 'sidebar.panellist')
  const composer = registered.find((item) => item.name === 'conversation.input.right')
  assert.ok(main, '应注册 main 整页')
  assert.equal(main.entry.key, 'rsi-observatory')
  assert.equal(typeof main.entry.component, 'function')
  assert.ok(side, '应注册侧栏图标')
  assert.equal(side.entry.id, 'rsi-observatory')
  assert.equal(side.entry.order, 50)
  assert.equal(side.entry.label, '实验台')
  assert.ok(composer, '应注册输入框面的桥')
  assert.equal(composer.entry.id, 'rsi-observatory-composer')
  assert.equal(typeof composer.entry.component, 'function')
  dispose()
})

test('判定与缺口的文案映射保留未知枚举原值', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  assert.equal(t.decisionLabel('accept'), '通过')
  assert.equal(t.decisionLabel('reject'), '拒绝')
  assert.equal(t.decisionLabel('insufficient'), '证据不足')
  assert.equal(t.decisionLabel(''), '未记录')
  assert.equal(t.decisionLabel('rejected'), 'rejected')
  assert.equal(t.decisionTone('accept'), 'ok')
  assert.equal(t.decisionTone('reject'), 'bad')
  assert.equal(t.decisionTone('weird'), 'muted')
  assert.equal(t.gapLabel('no_cost'), '缺少成本数据')
  assert.equal(t.gapLabel('custom_gap'), 'custom_gap')
  assert.equal(t.gapLabel('missing_model'), '模型未记录')
  assert.equal(t.gapLabel('model'), '模型')
  assert.equal(t.stopLabel('population'), 'candidate pool full')
  assert.equal(t.stopLabel(''), '未记录')
  assert.equal(t.stopLabel('custom_stop'), 'custom_stop')
  assert.equal(
    t.scoringText({ id: 'subagent_judge', version: 'v1', scale: 'binary_0_1', direction: 'higher_is_better' }),
    'subagent_judge · v1 · 0/1 二元 · 越高越好',
  )
  assert.equal(t.scoringText(null), '未记录')
  assert.equal(t.formatScore(0.3333), '0.33')
  assert.equal(t.formatScore(null), '—')
  assert.equal(t.pairedText({ b: 1, c: 0, n: 9 }), '候选独家胜出 1 · 新增失败 0 · 样本 9')
  assert.equal(t.stageSummary({ id: 'gate', summary: 'accept · ok' }), '通过 · 结论详情见下方')
  assert.equal(t.formatCost(detailFixture.conclusion), '98万 tokens · 9 对样本')
  assert.equal(t.formatCost({}), '—')
  assert.equal(t.formatCost({ cost: { time: { baseline: 10, candidate: 2 }, paired: 1 }, metrics: { cost_primary: 'time' } }), '2 毫秒 · 1 对样本')
  assert.equal(t.eventKinds(detailFixture.history).join(','), 'experiment')
})

test('空态给出数据源与刷新动作', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.EmptyState({
    source: { backend: 'local', path: '/repo/.s2-replay/evolve/rsi-events.jsonl' },
    onRefresh() {},
  }))
  assert.match(text, /还没有实验记录/)
  assert.match(text, /local/)
  assert.match(text, /rsi-events\.jsonl/)
  assert.match(text, /刷新/)
})

test('错误态原样显示错误文本并给重试', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.ErrorState({
    message: 'error: RecordError: invalid JSON in /x/rsi-events.jsonl line 2',
    onRefresh() {},
  }))
  assert.match(text, /读取失败/)
  assert.match(text, /invalid JSON/)
  assert.match(text, /重试/)
})

test('运行记录列表覆盖试跑、验证与进行中三种行', () => {
  const { plugin } = loadPlugin()
  const trial = listFixture.searches[0]
  const validation = listFixture.experiments[0]
  const running = {
    prepId: 'ui-gepa-accept', loop: 'gepa', phase: 'arm', arm: 'gepa',
    armIndex: 0, armCount: 2, pendingKind: 'evaluate', decisions: 3,
    startedAt: '2026-12-08T07:22:59+00:00',
  }
  const text = textOf(plugin.__test.RecordList({
    rows: [
      { kind: 'running', key: 'run:ui-gepa-accept', at: running.startedAt, item: running },
      { kind: 'trial', key: trial.eventId, at: trial.at, item: trial },
      { kind: 'validation', key: validation.eventId, at: validation.at, item: validation },
    ],
    selectedKey: trial.eventId, onSelect() {},
  }))
  assert.match(text, /ui-gepa-accept/)
  assert.match(text, /算法 gepa · 取动作 · gepa（1\/2）/)
  assert.match(text, /当前动作 评分 · 决策 3 条/)
  assert.match(text, new RegExp(trial.runId.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))
  assert.match(text, /停止：candidate pool full/)
  assert.match(text, /候选版本 2 个/)
  assert.match(text, new RegExp(validation.title.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))
  assert.match(text, /candidate pool full|缺少成本数据|证据不足|通过/)
})

test('运行记录区块有标题、筛选与表格列，不再靠横向卡片导航', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.RecordsPanel({
    rows: [{ kind: 'trial', key: 'E-1', at: '2026-12-08T02:04:20+00:00',
             item: { title: '试跑一', runId: 'x/search', primaryScore: 0.2, candidates: 2,
                     stopReason: 'complete' } }],
    counts: { all: 1, trial: 1, validation: 0, running: 0 },
    filter: 'all', onFilter() {}, selectedKey: 'E-1', onSelect() {},
  }))
  assert.match(text, /运行记录/)
  assert.match(text, /算法试跑 1/)
  assert.match(text, /类型/)
  assert.match(text, /记录/)
  assert.match(text, /结果/)
  assert.match(text, /试跑一/)
  assert.match(text, /主实验得分 0\.2/)
  assert.match(text, /这些记录怎么读/)
  assert.match(text, /证据不足/)
  assert.match(text, /它不等于失败/)
  assert.match(plugin.__test.HELP.filters.trial, /不给配对结论/)
  assert.match(plugin.__test.HELP.modes.compare, /横向对比/)
  assert.match(plugin.__test.HELP.modes.validation, /proposal/)
  assert.match(plugin.__test.HELP.records.validation, /配对/)
})

test('运行记录空态与筛选条', () => {
  const { plugin } = loadPlugin()
  const empty = textOf(plugin.__test.RecordList({
    rows: [], selectedKey: '', onSelect() {}, emptyText: '还没有运行记录。',
  }))
  assert.match(empty, /还没有运行记录/)
  const bar = textOf(plugin.__test.RecordFilterBar({
    filter: 'trial', counts: { all: 3, trial: 2, validation: 1, running: 0 },
    onFilter() {},
  }))
  assert.match(bar, /全部 3/)
  assert.match(bar, /算法试跑 2/)
  assert.match(bar, /验证实验 1/)
  assert.match(bar, /进行中 0/)
})

test('进行中明细显示阶段、arm、预算与只读提示，不提供下一步命令', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.RunDetail({
    run: {
      prepId: 'ui-gepa-accept', state: 'D:/repo/.s2-replay/evolve/workspace/prep/ui-gepa-accept/state.json',
      spec: 'D:/repo/.s2-replay/evolve/workspace/prep/ui-gepa-accept/experiment.yaml',
      loop: 'gepa', target: 'skill', component: 'diagnose.routing_hints',
      phase: 'arm', arm: 'gepa', armIndex: 0, armCount: 2, pendingKind: 'evaluate',
      decisions: 3, startedAt: '2026-12-08T07:22:59+00:00',
      budget: { control: { target_runs: 1, worker_calls: null }, gepa: { target_runs: 3 } },
      datasetRoles: { eval: ['13934'] },
    },
  }))
  assert.match(text, /ui-gepa-accept/)
  assert.match(text, /取动作/)
  assert.match(text, /当前动作/)
  assert.doesNotMatch(text, /下一步/)
  assert.match(text, /控制|control：目标执行 1/)
  assert.match(text, /gepa：目标执行 3/)
  assert.match(text, /eval：13934/)
  assert.doesNotMatch(text, /填入下一步命令|arms next --state/)
  assert.match(text, /面板不驱动实验状态机/)
  assert.match(text, /由 Agent 执行/)
})

test('资源管理页列出样本与算法并给出两类接入入口', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.ResourcesPanel({
    sessionId: 's1',
    boot: {
      samples: [{ id: '13934', title: '路由样本', purpose: 'evaluation', status: 'active',
                  sourceKind: 'core', path: 'eval/samples/13934.yaml' }],
      loops: [{ id: 'gepa', version: 2, kind: 'search', targets: ['skill'], roles: ['eval'] }],
      recipes: [{ id: 'gepa-default', loop: 'gepa' }],
      sampleSources: [{ id: 'core', label: 'core 样本', count: 1 }],
    },
  }))
  assert.match(text, /资源管理/)
  assert.match(text, /样本一览/)
  assert.match(text, /13934/)
  assert.match(text, /算法一览/)
  assert.match(text, /gepa-default/)
  assert.match(text, /接入样本/)
  assert.match(text, /接入算法/)
  assert.match(text, /integrate-algorithm/)
})

test('进行中与接入相关的格式化工具', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  assert.equal(t.phaseLabel('arm'), '取动作')
  assert.equal(t.phaseLabel('custom'), 'custom')
  assert.equal(t.phaseLabel(''), '未知')
  assert.equal(t.actionLabel('evaluate'), '评分')
  assert.equal(t.actionLabel(''), '—')
  assert.equal(t.armText({ arm: 'gepa', armIndex: 1, armCount: 2 }), 'gepa（2/2）')
  assert.equal(t.armText({ arm: 'gepa' }), 'gepa')
  assert.equal(t.budgetText({ gepa: { target_runs: 3 } }), 'gepa：目标执行 3')
  assert.equal(t.budgetText({}), '未记录')
  assert.equal(t.rolesText({ eval: ['a', 'b'] }), 'eval：a、b')
  assert.equal(t.fillNotice('copy'), '这个界面没有输入框接口，内容已复制到剪贴板。')
  assert.match(t.algorithmTask('https://x'), /接入搜索算法：https:\/\/x/)
  assert.match(t.algorithmTask(''), /<算法名或论文链接>/)
})

test('阶段派生视图区分有记录与无记录，展开给字段名', () => {
  const { plugin } = loadPlugin()
  const stages = detailFixture.stages
  const closed = textOf(plugin.__test.StageTrack({ stages, openId: '', onToggle() {} }))
  assert.match(closed, /提案/)
  assert.match(closed, /评分/)
  assert.match(closed, /有记录/)
  assert.match(closed, /无记录/)

  const opened = textOf(plugin.__test.StageTrack({ stages, openId: 'propose', onToggle() {} }))
  assert.match(opened, /data\.proposal\.artifact/)
})

test('概览的摘要、判定与执行块', () => {
  const { plugin } = loadPlugin()
  const experiment = listFixture.experiments.find(
    (item) => item.eventId === detailFixture.experiment.eventId,
  )
  assert.ok(experiment, 'fixture 里应有 detail 对应的实验行')
  const summary = textOf(plugin.__test.SummaryStrip({
    experiment: {
      decision: experiment.decision, paired: experiment.paired,
      baselineScore: experiment.baselineScore, candidateScore: experiment.candidateScore,
      rolledBack: experiment.rolledBack,
    },
    conclusion: detailFixture.conclusion,
  }))
  assert.match(summary, /证据不足/)
  assert.match(summary, /9/)

  const decision = textOf(plugin.__test.DecisionPanel({
    experiment: {
      decision: experiment.decision, paired: experiment.paired,
      baselineScore: experiment.baselineScore, candidateScore: experiment.candidateScore,
    },
    conclusion: detailFixture.conclusion,
  }))
  assert.match(decision, /原因/)
  assert.match(decision, /9 条有效样本/)

  const rollout = textOf(plugin.__test.RolloutBlock({ rollout: detailFixture.rollout }))
  assert.match(rollout, /baseline 9 条/)
  assert.match(rollout, /执行情况/)
})

test('整页初次渲染不报错', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.Page({ sessionId: 'session-1' }))
  assert.match(text, /实验台/)
})

test('搜索详情默认聚焦结果与演进，材料移入次级视图', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.SearchDetail({
    detail: searchDetailFixture,
    search: listFixture.searches[0],
    openStage: '', onStage() {},
  }))
  assert.match(text, /只读搜索/)
  assert.match(text, /搜索已产出候选/)
  assert.match(text, /candidate pool full/)
  assert.match(text, /目标执行 6/)
  assert.match(text, /seed/)
  assert.match(text, /c1/)
  assert.match(text, /评分明细/)
  assert.doesNotMatch(text, /数据集与消耗/)
  const records = textOf(plugin.__test.SearchDetail({ detail: searchDetailFixture, initialView: 'records' }))
  assert.match(records, /数据集与消耗/)
  assert.doesNotMatch(text, /baseline 分数|配对判定结果/, '搜索记录不应渲染配对评分表')
})

test('验证记录新增来源、评分、PR 与缺失项；旧记录不渲染空卡', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.ProvenancePanel({
    detail: {
      scoring: { id: 'subagent_judge', version: 'v1', scale: 'binary_0_1', direction: 'higher_is_better' },
      sourceRefs: { source_experiment_id: 'x1', source_run_id: 'x1/gepa', source_candidate_id: 'c1' },
      delivery: {
        repo: 'pillumina/ascend-sleuth', number: 720, head_sha: '77c23dfa',
      },
      missing: ['model', 'actor'],
    },
  }))
  assert.match(text, /来源与评分/)
  assert.match(text, /subagent_judge/)
  assert.match(text, /source candidate/)
  assert.match(text, /PR 关联/)
  assert.match(text, /pillumina\/ascend-sleuth #720/)
  assert.match(text, /模型/)
  assert.equal(plugin.__test.ProvenancePanel({ detail: {} }), null)
})

test('逐样本评分与已记录环节直接来自实验记录', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  const scoreText = textOf(t.SampleScores({
    record: {
      baseline: { per_sample: { 15866: 1 } },
      candidate: { per_sample: { 15866: 1 } },
    },
  }))
  assert.match(scoreText, /逐样本评分/)
  assert.match(scoreText, /15866/)
  assert.match(scoreText, /正确/)
  assert.match(scoreText, /变化/)
  assert.match(scoreText, /不变/)
  const stageText = textOf(t.StageTrack({
    stages: [{ id: 'judge', label: '评分', state: 'recorded', summary: '逐样本评分如下', fields: ['15866：baseline 1 / candidate 1'] }],
    openId: 'judge', onToggle() {},
  }))
  assert.match(stageText, /有记录/)
  assert.match(stageText, /逐样本评分如下/)
})

test('提案视图显示问题与关联实验，不再复用实验概览', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  const text = textOf(t.ProposalDetail({
    proposal: { proposalId: 'P-1', title: '让 310P 支持优先于 triton 残留', component: 'diagnose.routing_hints' },
    experiments: [{
      eventId: 'E-1', proposalId: 'P-1', title: '验证候选',
      problem: '310P 无法识别 Ascend310P3', decision: 'accept', at: '2026-11-21T08:10:00+00:00',
    }],
    onOpen() {},
  }))
  assert.match(text, /让 310P 支持优先于 triton 残留/)
  assert.match(text, /310P 无法识别 Ascend310P3/)
  assert.match(text, /关联实验/)
})

test('逐样本评分解释判定标准并显示问题标题', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.SampleScores({
    record: {
      baseline: { per_sample: { 8186: 0 } },
      candidate: { per_sample: { 8186: 1 } },
      sample_context: [{ id: '8186', title: "[Bug]: Cannot find option named 'Ascend310P3'!" }],
    },
  }))
  assert.match(text, /基线是未改动的原流程/)
  assert.match(text, /解决了样本问题/)
  assert.match(text, /Cannot find option named/)
})

test('离线工具实验按用例结果解释逐样本评分', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.SampleScores({
    record: {
      target_kind: 'tooling', execution: 'manual', exploratory: true,
      baseline: { per_sample: { timeout: 0 } },
      candidate: { per_sample: { timeout: 1 } },
    },
  }))
  assert.match(text, /满足用例预期/)
  assert.doesNotMatch(text, /独立评审|技能/)
  assert.match(text, /timeout 错误 正确 修好/)
})

test('提案面板给出改动文件、预期与回滚', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.ProposalPanel({ proposal: detailFixture.proposal }))
  assert.match(text, /skills\/diagnose\/SKILL\.md/)
  assert.match(text, /预期/)
  assert.match(text, /回滚/)
  assert.match(text, /改动内容/)
})

test('事件流按 kind 过滤并提示截断', () => {
  const { plugin } = loadPlugin()
  const history = detailFixture.history
  const all = textOf(plugin.__test.HistoryList({
    history, kind: 'all', openId: '', onKind() {}, onToggle() {},
  }))
  assert.match(all, /实验记录/)
  assert.match(all, /全部/)

  const filtered = textOf(plugin.__test.HistoryList({
    history, kind: 'decision', openId: '', onKind() {}, onToggle() {},
  }))
  assert.ok(!filtered.includes('实验记录'), '过滤后不应再出现 experiment 行')

  const opened = textOf(plugin.__test.HistoryList({
    history, kind: 'all', openId: history[0].eventId, onKind() {}, onToggle() {},
  }))
  assert.match(opened, /"rolled_back": true/)
})

test('准备页的默认草稿与角色来自原生注册表', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  const boot = {
    defaults: { target: 'skill', loop: '', recipe: '' },
    loops: [
      { id: 'baseline', kind: 'control', targets: ['skill'], roles: ['eval'] },
      { id: 'gepa', kind: 'search', targets: ['skill'], roles: ['eval'] },
      { id: 'skillopt', kind: 'search', targets: ['skill'], roles: ['train', 'dev'] },
    ],
  }
  const draft = t.prepDefaultDraft(boot)
  assert.equal(draft.target, 'skill')
  assert.equal(draft.loop, 'gepa')
  // vm 另一 realm 的数组原型不同，比较序列化结果。
  assert.equal(JSON.stringify(t.prepRoles(boot, draft)), '["eval"]')
  assert.equal(JSON.stringify(t.prepRoles(boot, { loop: 'skillopt', control: true })),
    '["train","dev","eval"]')
})

test('准备页的材料、约束、执行指令与生效值直接取自桥返回值', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  const materials = {
    summary: { verdict: '缺 1 类必需材料' },
    materials: [{ id: 'seed', label: '初始候选文本', status: 'missing', detail: '', nextAction: '选种子' }],
  }
  const materialText = textOf(plugin.__test.PrepMaterials({ materials }))
  assert.match(materialText, /缺 1 类必需材料/)
  assert.match(materialText, /初始候选文本/)
  assert.match(materialText, /缺失/)

  const protocol = {
    counts: { enforced: 1, instruction: 1, review: 0 },
    items: [
      { id: 'a', kind: 'enforced', title: '范围', detail: 'skills/' },
      { id: 'b', kind: 'instruction', title: '目标', detail: '验证路由' },
      { id: 'scoring', kind: 'enforced', title: '评分方式', detail: 'case_hit；tokens' },
      { id: 'goal', kind: 'instruction', title: '实验目标', detail: '排查 tokens 字段' },
    ],
  }
  const protocolText = textOf(t.PrepProtocol({ protocol }))
  assert.match(protocolText, /程序强制执行/)
  assert.match(protocolText, /验证路由/)
  assert.match(protocolText, /诊断命中率；Token 消耗/)
  assert.match(protocolText, /case_hit；tokens/)
  assert.match(protocolText, /排查 tokens 字段/)

  const instruction = t.buildAgentInstruction({
    dir: '/repo/.s2-replay/evolve/workspace/prep/x',
    task: '# 实验任务：x\n执行入口',
  })
  assert.match(instruction, /执行受控实验/)
  assert.match(instruction, /由你（Agent）完成整个实验流程/)
  assert.match(instruction, /实验配置包/)
  assert.match(instruction, /# 实验任务：x/)
  const execText = textOf(t.ExecInstruction({
    dir: '/repo/.s2-replay/evolve/workspace/prep/x',
    task: '# 实验任务：x',
  }))
  assert.match(execText, /新建会话并填入指令/)
  assert.match(execText, /复制完整指令/)
  assert.match(execText, /执行受控实验/)
  assert.doesNotMatch(execText, /填入输入框：建实验状态|填入输入框：取下一个动作/)
  assert.match(t.agentSessionNotice('session'), /已新建对话 Session/)
  assert.match(t.agentSessionNotice('copy'), /复制到剪贴板/)
  assert.match(t.agentSessionNotice('copy-no-workspace'), /没有找到实验配置包所在目录的工作区/)
  assert.equal(t.matchWorkspaceId({
    items: [{ workspaceId: 'w1', path: 'D:\\Repo\\AscendSleuth' }],
  }, 'd:/repo/ascendsleuth/'), 'w1')
  assert.equal(t.matchWorkspaceId({ items: [] }, 'D:/Repo'), undefined)

  const effective = {
    loop: 'gepa', recipe: 'gepa-default', errors: [],
    paramDetail: [{ key: 'population', effective: 2, source: '本次实验覆盖' }],
    budgetDetail: [{ key: 'target_runs', effective: 4, source: '本次实验覆盖' }],
  }
  const effectiveText = textOf(t.PrepEffective({ effective }))
  assert.match(effectiveText, /population/)
  assert.match(effectiveText, /本次实验覆盖/)
})

test('准备页五个步骤在给定 boot/draft 下都能静态渲染', () => {
  const { plugin } = loadPlugin()
  const boot = {
    root: '/repo', head: 'abc', warnings: [],
    config: { path: 'sleuth.config.yaml' },
    defaults: { target: 'skill', loop: 'gepa', recipe: 'gepa-default' },
    loops: [
      { id: 'baseline', kind: 'control', targets: ['skill'], roles: ['eval'],
        params: {}, description: 'baseline' },
      { id: 'gepa', version: 'v2', kind: 'search', targets: ['skill'], roles: ['eval'],
        params: { population: 4 }, description: 'GEPA' },
    ],
    recipes: [{ id: 'gepa-default', loop: 'gepa', description: 'default' }],
    targets: [{ id: 'skill', description: 'skill 文本', evalProfile: 'arena',
                evalReady: true, authority: 'A2' }],
    regions: [{ id: 'diagnose.routing_hints', targetKind: 'skill',
                description: '路由提示', markers: [] }],
    samples: [{ id: 'S-1', title: '样本', purpose: 'evaluation', status: 'active',
                objectType: 'diagnosis', sourceKind: 'core',
                path: 'eval/samples/S-1.yaml' }],
    sampleSources: [{ id: 'core', label: 'core', path: 'eval/samples', count: 1 }],
  }
  const draft = {
    experimentName: 'x', target: 'skill', component: 'diagnose.routing_hints',
    loop: 'gepa', recipe: 'gepa-default', goal: 'g', userRules: [],
    seed: { text: '路由' }, samples: { eval: ['S-1'] },
    override: { params: {}, budget: {}, seed: 0 },
  }
  const algorithmText = textOf(plugin.__test.PrepPanel({
    sessionId: 's1', initialBoot: boot, initialDraft: draft, initialStep: 'algorithm',
  }))
  assert.doesNotMatch(algorithmText, /baseline · 对照/)
  const expected = {
    config: /全局默认设置/,
    seed: /从文件/,
    samples: /S-1/,
    check: /检查材料/,
  }
  for (const [step, pattern] of Object.entries(expected)) {
    const text = textOf(plugin.__test.PrepPanel({
      sessionId: 's1', initialBoot: boot, initialDraft: draft, initialStep: step,
    }))
    assert.match(text, pattern, step + ' 步骤应渲染')
    if (step === 'algorithm') {
      assert.match(text, /gepa · 搜索 · v2/)
      assert.doesNotMatch(text, /vv2/)
    }
  }
})

test('资源管理把非原生策略并入算法一览并留实验配置包入口', () => {
  const { plugin } = loadPlugin()
  const boot = {
    samples: [], sampleSources: [], recipes: [],
    loops: [{ id: 'gepa', version: 'v2', kind: 'search', targets: ['skill'],
              roles: ['eval'] }],
    proposalPolicies: [{ id: 'alphaevolve', label: 'AlphaEvolve 提案选择',
                         description: '按分箱选精英', command: 'experiment search' }],
  }
  const text = textOf(plugin.__test.ResourcesPanel({
    sessionId: 's1', boot: boot,
  }))
  assert.match(text, /alphaevolve/)
  assert.match(text, /proposal policy \/ non-native/)
  assert.match(text, /实验配置包一览/)
  assert.match(text, /gepa · v2/)
  assert.doesNotMatch(text, /vv2/)
})

test('准备页把非原生策略放进算法下拉并给独立场景入口', () => {
  const { plugin } = loadPlugin()
  const boot = {
    root: '/repo', head: 'abc', warnings: [],
    config: { path: 'sleuth.config.yaml' },
    defaults: { target: 'skill', loop: 'gepa', recipe: 'gepa-default' },
    loops: [
      { id: 'baseline', kind: 'control', targets: ['skill'], roles: ['eval'],
        params: {}, description: 'baseline' },
      { id: 'gepa', kind: 'search', targets: ['skill'], roles: ['eval'],
        params: { population: 4 }, description: 'GEPA' },
    ],
    recipes: [{ id: 'gepa-default', loop: 'gepa', description: 'default' }],
    targets: [{ id: 'skill', description: 'skill', evalProfile: 'arena',
                evalReady: true, authority: 'A2' }],
    regions: [{ id: 'diagnose.routing_hints', targetKind: 'skill',
                description: '路由提示', markers: [] }],
    samples: [], sampleSources: [],
    proposalPolicies: [{ id: 'alphaevolve', label: 'AlphaEvolve 提案选择',
                         description: '按分箱选精英', command: '...' }],
  }
  const draft = {
    experimentName: 'policy-x', target: 'skill', component: '',
    loop: '', recipe: '', goal: 'g', userRules: [], seed: {}, samples: {},
    override: { params: {}, budget: {}, seed: 0 },
    algorithmKind: 'policy', policyId: 'alphaevolve', scenarioPath: 'scenario.json',
  }
  const text = textOf(plugin.__test.PrepPanel({
    sessionId: 's1', initialBoot: boot, initialDraft: draft, initialStep: 'algorithm',
  }))
  assert.match(text, /AlphaEvolve 提案选择/)
  assert.match(text, /场景文件路径/)
  assert.match(text, /从实验配置包恢复/)
  const check = textOf(plugin.__test.PrepPanel({
    sessionId: 's1', initialBoot: boot, initialDraft: draft, initialStep: 'check',
  }))
  assert.match(check, /生成运行任务卡/)
})

test('准备页初次挂载显示读取中，不抛错', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.PrepPanel({ sessionId: 's1' }))
  assert.match(text, /正在读取准备数据/)
})

test('对比页并列展示条件、结果、图表与快照来源', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.CompareView({ data: compareFixture }))
  assert.match(text, /算法/)
  assert.match(text, /配置参数/)
  assert.match(text, /Seed/)
  assert.match(text, /数据集/)
  assert.match(text, /实验材料/)
  assert.match(text, /约束/)
  assert.match(text, /实验结果/)
  assert.match(text, /Root Cause/)
  assert.match(text, /Token 消耗/)
  assert.match(text, /差值（B − A）/)
  assert.match(text, /变化率/)
  assert.match(text, /结果柱状图/)
  assert.match(text, /候选版本得分序列/)
  assert.match(text, /实验配置包快照/)
  assert.match(text, /摘要一致/)
  assert.match(text, /未记录/)
})

test('对比选择器列出可对比的记录并区分试跑与验证', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.ComparePicker({
    a: 'E-1', b: 'E-2',
    records: [
      { kind: 'trial', key: 'E-1', at: '2026-12-08T02:04:20+00:00',
        item: { title: 'gepa-routing-preview', runId: 'gepa-routing-preview/search' } },
      { kind: 'validation', key: 'E-2', at: '2026-12-08T07:22:59+00:00',
        item: { title: '候选验证', experimentId: 'EX-1' } },
      { kind: 'running', key: 'run:1', at: '', item: {} },
    ],
  }))
  assert.match(text, /选择两条实验记录/)
  assert.match(text, /算法试跑/)
  assert.match(text, /验证实验/)
  assert.doesNotMatch(text, /run:1/)
  assert.match(text, /交换 A \/ B/)
})

test('验证实验页给出来源试跑、候选正文与样本选择', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.ValidationPanel({
    sessionId: 's1', rpc: async () => ({}),
    boot: {
      root: '/repo',
      samples: [{
        id: 'S-1', title: '路由样本', path: 'eval/samples/S-1.yaml',
        purpose: 'evaluation', status: 'active',
      }],
    },
    records: [{
      kind: 'trial', key: 'E-1', at: '2026-12-08T02:04:20+00:00',
      item: { experimentId: 'demo', title: '路由试跑', source: { source_revision: 'abc123' } },
    }],
  }))
  assert.match(text, /验证实验/)
  assert.match(text, /来源算法试跑/)
  assert.match(text, /候选正文/)
  assert.match(text, /old_text/)
  assert.match(text, /S-1/)
  assert.match(text, /生成 proposal/)
  const help = plugin.__test.candidateTakeInstruction({
    experimentId: 'demo', runId: 'demo/gepa', candidateId: 'c1', statePath: 'state.json',
  })
  assert.match(help, /demo\/gepa/)
  assert.match(help, /state\.json/)
  assert.match(help, /完整正文/)
})

test('对比页初次挂载给出两条记录的选择器', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.ComparePanel({
    sessionId: 's1',
    rpc: async () => ({}),
    records: [
      { kind: 'trial', key: 'E-1', at: '2026-12-08T02:04:20+00:00',
        item: { title: '试跑一' } },
      { kind: 'validation', key: 'E-2', at: '2026-12-08T07:22:59+00:00',
        item: { title: '验证二' } },
    ],
  }))
  assert.match(text, /实验对比/)
  assert.match(text, /选择两条实验记录/)
  assert.match(text, /A（左侧）/)
  assert.match(text, /B（右侧）/)
})

test('执行指令会按实验配置包目录新建会话并写入输入框', () => {
  const calls = []
  const uiWorkspace = {
    startSession(workspaceId, options) { calls.push({ workspaceId, options }) },
  }
  const workspaces = {
    list: {
      getSnapshot() {
        return { items: [{ workspaceId: 'w1', path: 'D:\\Repo\\AscendSleuth' }] }
      },
    },
  }
  const { plugin } = loadPlugin({ uiWorkspace, workspaces })
  const result = plugin.__test.startAgentSession('执行实验', 'd:/repo/ascendsleuth/')
  assert.equal(result, 'session')
  assert.equal(JSON.stringify(calls), JSON.stringify([{
    workspaceId: 'w1',
    options: { prompt: '执行实验', whenDraftExists: 'replace' },
  }]))
})

test('实验配置包目录没有对应工作区时只复制，不在错误目录新建会话', () => {
  const calls = []
  const uiWorkspace = {
    startSession(workspaceId, options) { calls.push({ workspaceId, options }) },
  }
  const workspaces = { list: { getSnapshot() { return { items: [] } } } }
  const { plugin } = loadPlugin({ uiWorkspace, workspaces })
  const result = plugin.__test.startAgentSession('执行实验', 'D:/Repo/Other')
  assert.equal(result, 'failed-no-workspace')
  assert.equal(calls.length, 0)
})

test('对比格式化工具保留缺失标记且按方向着色', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  assert.equal(t.compareValueText(0.2, true, 'score'), '0.2')
  assert.equal(t.compareValueText(null, false, 'score'), '未记录')
  assert.equal(t.compareValueText(true, true, 'seed.random'), '是')
  assert.equal(t.compareValueText(['S-1', 'S-2'], true, 'dataset.role.eval'), 'S-1、S-2')
  assert.equal(t.compareValueText({ id: 'subagent_judge', version: 'v1' }, true,
    'evaluation.scoring'), 'subagent_judge · v1')
  assert.equal(t.compareSourceLabel('event'), '记录快照')
  assert.equal(t.compareMissingLabel('policy_from_event'), '策略取自事件快照')
  assert.equal(t.formatDelta(-0.75), '-0.75')
  assert.equal(t.formatDelta(null), '—')
  assert.equal(t.formatRate(0.3), '+30.0%')
  assert.equal(t.formatRate(null), '—')
  assert.equal(t.metricTone({ delta: 1, direction: 'high', comparable: true }), 'good')
  assert.equal(t.metricTone({ delta: 1, direction: 'low', comparable: true }), 'bad')
  assert.equal(t.metricTone({ delta: 1, direction: 'high', comparable: false }), 'muted')
  assert.equal(t.metricValueText(0.3333, true, 'score'), '0.33')
  assert.equal(t.metricValueText(null, false, 'cost.tokens'), '未记录')
  assert.equal(t.recordKindLabel('trial'), '算法试跑')
  assert.equal(t.recordPhaseLabel('search'), '算法试跑')
})

test('缺口列表可读', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.Gaps({ gaps: ['rolled_back', 'id_collision'] }))
  assert.match(text, /已回滚/)
  assert.match(text, /实验编号重复/)
})

test('开始页按实验人员的问题给入口，每个入口落到已有视图', () => {
  const { plugin } = loadPlugin()
  const { HomePanel, SCENARIOS, MODES } = plugin.__test
  const modes = MODES.map((item) => item.id)
  for (const item of SCENARIOS) assert.ok(modes.includes(item.mode), item.id + ' 落到未知视图')
  assert.equal(modes[0], 'home')
  const text = textOf(HomePanel({ records: [], onGo() {}, onOpenRecord() {} }))
  assert.match(text, /创建第一次实验/)
  assert.match(text, /待执行的准备包/)
  assert.match(text, /待验证的候选/)
  assert.match(text, /待补证的结果/)
  assert.equal(plugin.__test.NAV_GROUPS.length, 4)
})

test('改动摘要把预期收益与实际评估分开，缺评估时明说', () => {
  const { plugin } = loadPlugin()
  const { ProposalGlance } = plugin.__test
  const change = {
    basis: 'recorded-diff', description: '补追问', headline: '改动 a.md，1 处：新增 2 行，删除 1 行',
    locations: [{ file: 'a.md', line: 3, section: '## 路由', added: 2, removed: 1, newSymbols: [] }],
    why: [], expected: 'case_hit 提升', evaluation: null,
  }
  const pending = textOf(ProposalGlance({ change }))
  assert.match(pending, /「## 路由」/)
  assert.match(pending, /提案作者的预期，未经验证/)
  assert.match(pending, /还没有独立评估结论/)
  const judged = textOf(ProposalGlance({ change: Object.assign({}, change, {
    evaluation: { decision: 'accept', paired: { b: 4, c: 0, n: 12 }, reason: '' },
  }) }))
  assert.match(judged, /通过（b=4，c=0，n=12）/)
  assert.match(textOf(ProposalGlance({ change: { basis: 'missing' } })), /没有记录 Diff/)
})

test('演进过程按 parent 画谱系，标 Pareto 与最优，并指出非独立的额外评估', () => {
  const { plugin } = loadPlugin()
  const { EvolutionView, armLineage } = plugin.__test
  const candidates = [
    { arm: 'gepa', candidate_id: 'seed', parent: null, mean_score: 0.25, scores: { a: 0, b: 1 } },
    { arm: 'gepa', candidate_id: 'c2', parent: 'c1', mean_score: 1, scores: { a: 1, b: 1 } },
    { arm: 'gepa', candidate_id: 'c1', parent: 'seed', mean_score: 0.5, scores: { a: 1, b: 0 } },
  ]
  assert.equal(JSON.stringify(armLineage(candidates).map((row) => [row.item.candidate_id, row.depth])),
    JSON.stringify([['seed', 0], ['c1', 1], ['c2', 2]]))
  const text = textOf(EvolutionView({ search: { candidates, rounds: [{
    arm: 'gepa', loop: 'gepa', algorithm_version: 'abc123', best_id: 'c2', stop_reason: 'budget', eval_score: 1,
    budget: { target_runs: 12, used: { target_runs: 12 } },
    search_details: { pareto: ['c2'], select_stage: 'select.pareto', eval_role: 'dev', eval_scores: { a: 1 } },
  }] }, guide: {} }))
  assert.match(text, /最终最优/)
  assert.match(text, /Pareto/)
  assert.match(text, /不是独立评估/)
  assert.match(text, /算法版本 abc123（不是本次改动的提交）/)
  assert.match(text, /目标执行 12 \/ 12/)
})

test('配对统计不可用时列出原因，不给区间', () => {
  const { plugin } = loadPlugin()
  const { CompareStats } = plugin.__test
  const text = textOf(CompareStats({ stats: { available: false, reasons: ['样本内容版本缺失或不同'], note: '探索性' } }))
  assert.match(text, /不能做可靠判断/)
  assert.match(text, /样本内容版本缺失或不同/)
  assert.doesNotMatch(text, /置信区间/)
})

test('可信度面板把缺失项标成未记录，不补值', () => {
  const { plugin } = loadPlugin()
  const { TrustPanel } = plugin.__test
  const text = textOf(TrustPanel({ trust: { level: 'low', warnings: ['这是搜索记录'], items: [
    { key: 'model', label: '模型', value: null, state: 'missing', note: '' },
    { key: 'algorithm', label: '算法与版本', value: 'gepa v2', state: 'recorded', note: '' },
  ] } }))
  assert.match(text, /关键信息缺失/)
  assert.match(text, /模型 未记录/)
  assert.match(text, /gepa v2/)
})

test('评分矩阵显示候选逐样本值、Pareto、缺失和评分反馈', () => {
  const { plugin } = loadPlugin()
  const search = { rounds: [{ arm: 'g', loop: 'gepa', best_id: 'c1', search_details: { pareto: ['c1'], search_samples: ['s1', 's2'] } }],
    candidates: [
      { arm: 'g', candidate_id: 'seed', mean_score: 0, scores: { s1: 0 }, feedback: { s1: '根因未命中' } },
      { arm: 'g', candidate_id: 'c1', mean_score: 0.75, scores: { s1: 1, s2: 0.5 } },
      { arm: 'other', candidate_id: 'c1', scores: {} },
    ] }
  const text = textOf(plugin.__test.CandidateScoreMatrix({ search }))
  assert.match(text, /候选 × 样本评分表/)
  assert.match(text, /s1/)
  assert.match(text, /s2/)
  assert.match(text, /根因未命中/)
  assert.match(text, /1\/2/)
  assert.match(text, /2\/2/)
  assert.match(text, /最终最优 · Pareto/)
  assert.match(text, /没有逐样本评分/)
  assert.match(text, /评分器定义未记录/)
  const view = textOf(plugin.__test.SearchDetail({ detail: { search }, initialView: 'scores' }))
  assert.match(view, /候选 × 样本评分表/)
  assert.doesNotMatch(view, /数据集与消耗/)
})

test('进入配置页自动读取，进入种子页自动列文件并读取唯一文件', async () => {
  const boot = { ok: true, root: '/repo', head: 'abc', loops: [], recipes: [], targets: [], regions: [], samples: [], config: {}, defaults: {} }
  for (const step of ['config', 'seed']) {
    const effects = []
    const requests = []
    const react = makeReact()
    react.useEffect = fn => effects.push(fn)
    const { plugin } = loadPlugin({ connection: { rpc: { async call(_channel, _endpoint, request) {
      requests.push(request)
      const action = request.action
      const value = action === 'bootstrap' ? boot : action === 'seed-files'
        ? { ok: true, files: [{ path: 'skills/diagnose/SKILL.md', allowed: true }] }
        : action === 'read' ? { ok: true, text: 'routing text', lines: 1, document: {}, sha256: 'hash' }
          : { ok: true, preps: [] }
      return { ok: true, value }
    } } } }, react)
    plugin.__test.PrepPanel({ sessionId: 's', initialBoot: boot,
      initialDraft: { target: 'skill', component: 'diagnose.routing_hints', seed: {}, override: {} }, initialStep: step })
    effects.forEach(fn => fn())
    await new Promise(resolve => setImmediate(resolve))
    if (step === 'config') assert.ok(requests.some(r => r.action === 'effective'))
    else {
      assert.ok(requests.some(r => r.action === 'seed-files'))
      assert.ok(requests.some(r => r.action === 'read' && r.payload.path === 'skills/diagnose/SKILL.md'))
    }
  }
})

test('显著性在结论中直接显示，比较区间读取对象字段', () => {
  const { plugin } = loadPlugin()
  const detail = textOf(plugin.__test.DecisionPanel({ conclusion: { p_value: 0.01, alpha_eff: 0.05 }, experiment: {} }))
  assert.match(detail, /显著性：达到本次统计检验门槛/)
  const compare = textOf(plugin.__test.CompareStats({ stats: {
    available: true, n: 40, confidenceInterval: { low: 0.1, high: 0.2 },
    significance: { state: 'significant', alpha: 0.05, favored: 'B', pValue: 0.01 },
  } }))
  assert.match(compare, /差异达到统计显著，方向有利于 B/)
  assert.match(compare, /\[0.1, 0.2\]/)
})

test('配置表单修改数值和布尔值保留类型，不需要手写 YAML', () => {
  const { plugin } = loadPlugin()
  let result
  const root = plugin.__test.ConfigFields({ value: { population: 4, enabled: false }, onChange(value) { result = value } })
  function inputs(node) {
    if (!node || typeof node !== 'object') return []
    if (Array.isArray(node)) return node.flatMap(inputs)
    if (typeof node.type === 'function') return inputs(node.type(node.props))
    return ((node.type === 'input' || node.type === 'select') ? [node] : []).concat(inputs(node.children))
  }
  const fields = inputs(root)
  fields.find(node => node.type === 'input').props.onChange({ target: { value: '8' } })
  assert.equal(result.population, 8)
  fields.find(node => node.type === 'select').props.onChange({ target: { value: 'true' } })
  assert.equal(result.enabled, true)
})

test('算法用途说明支持六种算法对照，LOO 表展示真实消融数据', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.AlgorithmHelp({ id: 'skillopt', compare: true }))
  for (const name of ['baseline', 'gepa', 'skillopt', 'reapo', 'loo', 'alphaevolve']) assert.match(text, new RegExp(name))
  assert.match(text, /材料/)
  assert.match(text, /优化对象/)
  assert.match(text, /严格/)
  const audit = textOf(plugin.__test.AuditScoreTable({ details: {
    audit_units: [{ id: 'u1', label: '路由提示', base_scores: { s: 0.8 }, ablated_scores: { s: 0.9 } }],
    utilities: { u1: -0.1 }, shrink_queue: [{ unit_id: 'u1' }],
  } }))
  assert.match(audit, /路由提示/)
  assert.match(audit, /-0.1/)
  assert.match(audit, /0.8 \/ 0.9/)
  assert.match(audit, /进入收缩建议队列/)
})

test('候选菜单解释种子、实验臂、搜索均分与最优身份', () => {
  const { plugin } = loadPlugin()
  const label = plugin.__test.validationCandidateLabel
  const rounds = [{ arm: 'control', loop: 'baseline', best_id: 'seed' }, { arm: 'search', loop: 'gepa', best_id: 'c2' }]
  assert.match(label({ candidate_id: 'seed', arm: 'control', mean_score: 0.5 }, rounds), /初始版本.*基线对照.*搜索均分.*该臂最优/)
  assert.match(label({ candidate_id: 'c2', arm: 'search', parent: 'seed', mean_score: 0.8 }, rounds), /演进候选 c2.*GEPA 搜索.*该臂最优.*基于 初始版本/)
  assert.doesNotMatch(label({ candidate_id: 'c3', arm: 'unknown' }, []), /该臂最优/)
})

test('Agent 归因结果标明需要复核，并给出文件与证据入口', () => {
  const { plugin } = loadPlugin()
  const { AttributionResult } = plugin.__test
  const text = textOf(AttributionResult({ onUse() {}, onAgent: null, result: {
    engine: 'agent', trust: 'agent-inferred', status: 'actionable', createdAt: '', summary: '路由漏问',
    regions: [{ region: 'diagnose.routing_hints', confidence: 0.6, files: ['skills/diagnose/SKILL.md'],
      description: 'triage', evidence: [{ traceId: 't1', kind: 'agent', evidence: 'step 2' }] }],
    materials: [{ id: 't1', sha256: 'abc', knowledgeBase: { rev: 'r1', dirty: false } }],
  } }))
  assert.match(text, /Agent 推断，需要人复核/)
  assert.match(text, /历史 Agent 自评分：0.6/)
  assert.match(text, /核验率未知/)
  assert.doesNotMatch(text, /置信 60%/)
  assert.match(text, /skills\/diagnose\/SKILL.md/)
  assert.match(text, /KB r1/)
})

test('归因首屏用通俗解释，原文与完整修改要求保留在折叠内容', () => {
  const { plugin } = loadPlugin()
  const region = {
    region: 'diagnose.verification_checklist', files: ['skills/diagnose/SKILL.md'],
    description: '候选验证与证据检查顺序；不改 case 内容与输出 schema',
    change: '保留 output/reason 与 schema 边界的完整修改要求',
    explanation: { title: '证据不够时，先别认定原因', problem: '记录中没有时间线，却认定了原因。',
      suggestion: '缺少直接证据时，告诉用户这只是待验证的原因。',
      expectedBenefit: '希望减少下结论过早的情况。', uncertainty: '是否能改善还需要实验。' },
    evidence: [{ traceId: 'trace-one', kind: 'agent', evidence: '详细分析依据' }],
    citationVerification: { method: 'trace-quote-match-v1', matched: 1, total: 1, rate: 1,
      checks: [{ traceId: 'trace-one', step: 7, quote: '该步骤中的原始证据文字', matched: true }] },
  }
  let chosen = null
  const tree = plugin.__test.AttributionResult({ result: {
    engine: 'agent', trust: 'agent-inferred', status: 'actionable', regions: [region],
  }, onUse(result, item) { chosen = item } })
  const visible = visibleTextOf(tree)
  assert.match(visible, /证据不够时，先别认定原因/)
  assert.match(visible, /记录里发生了什么.*没有时间线/)
  assert.match(visible, /建议怎么改.*待验证的原因/)
  assert.match(visible, /尚未验证.*希望减少下结论过早/)
  assert.match(visible, /还不能确定什么.*需要实验/)
  assert.match(visible, /引用原文：找到 1\/1 处.*不表示建议一定正确/)
  assert.doesNotMatch(visible, /diagnose\.verification_checklist|schema|output\/reason|100%|trace-quote-match/)
  const full = textOf(tree)
  assert.match(full, /第\s+7\s+条/)
  assert.match(full, /该步骤中的原始证据文字/)
  assert.match(full, /保留 output\/reason 与 schema 边界的完整修改要求/)
  function clickUse(node) {
    if (!node || typeof node !== 'object') return
    if (Array.isArray(node)) return node.forEach(clickUse)
    if (typeof node.type === 'function') return clickUse(node.type(node.props))
    if (node.type === 'button' && textOf(node).includes('按这条建议新建实验')) node.props.onClick()
    clickUse(node.children)
  }
  clickUse(tree)
  assert.equal(chosen, region)
})

test('历史归因不代写通俗结论，保留原文并提供重新分析', () => {
  const { plugin } = loadPlugin()
  let requested = false
  const result = { engine: 'agent', status: 'actionable', regions: [{
    region: 'diagnose.trace_evidence', change: '历史完整技术建议', evidence: [],
  }] }
  const tree = plugin.__test.AttributionResult({ result, onUse() {}, onAgent() { requested = true } })
  const visible = visibleTextOf(tree)
  assert.match(visible, /怎样写清诊断过程和证据/)
  assert.match(visible, /这份结果还没有通俗解释/)
  assert.match(visible, /原记录保留/)
  assert.doesNotMatch(visible, /历史完整技术建议/)
  assert.match(textOf(tree), /历史完整技术建议/)
  const button = tree.children.find(node => node && node.type === 'div' &&
    node.children.some(child => child && child.type === 'button' && textOf(child).includes('重新分析')))
  button.children.find(node => node && node.type === 'button').props.onClick()
  assert.equal(requested, true)
})

test('引用未找到时直接提示，不把缺少引用显示为通过', () => {
  const { plugin } = loadPlugin()
  const tree = plugin.__test.AttributionResult({ result: { regions: [{
    region: 'diagnose.trace_evidence', citationVerification: { matched: 0, total: 1, rate: 0,
      checks: [{ traceId: 't', step: 1, quote: '找不到的原文示例', matched: false, reason: 'quote_not_found' }] },
  }] }, onUse() {} })
  assert.match(visibleTextOf(tree), /引用原文：找到 0\/1 处.*有引用未找到/)
  assert.match(textOf(tree), /该步骤中没有找到这段原文/)
})

test('条件双方缺失时明说未记录，不把缺值当一致', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.ConditionTable({ rows: [
    { key: 'dataset.digests', group: 'dataset', label: '样本内容摘要',
      present: [false, false], values: [null, null], sources: ['missing', 'missing'], differs: false },
  ] }))
  assert.match(text, /双方未记录/)
  assert.doesNotMatch(text, / 相同/)
})

test('打开准备页检查步骤时同时读取材料与通过条件', async () => {
  const effects = [], requests = []
  const react = makeReact()
  react.useEffect = fn => effects.push(fn)
  const boot = { ok: true, root: '/repo', loops: [], recipes: [], targets: [], regions: [], samples: [], defaults: {} }
  const { plugin } = loadPlugin({ connection: { rpc: { async call(_channel, _endpoint, request) {
    requests.push(request)
    return { ok: true, value: { ok: true, preps: [], materials: [], items: [], summary: {} } }
  } } } }, react)
  plugin.__test.PrepPanel({ sessionId: 's', initialBoot: boot,
    initialDraft: { target: 'skill', component: 'diagnose.routing_hints', seed: {}, override: {}, samples: {} }, initialStep: 'check' })
  effects.forEach(fn => fn())
  await new Promise(resolve => setImmediate(resolve))
  assert.ok(requests.some(r => r.action === 'materials'))
  assert.ok(requests.some(r => r.action === 'protocol'))
})

test('首页待补证按钮把记录编号带入比较', () => {
  const { plugin } = loadPlugin()
  let destination
  const tree = plugin.__test.HomePanel({
    records: [{ key: 'event-1', kind: 'validation', item: { title: '例子', decision: 'insufficient' } }],
    onGo(...args) { destination = args }, onOpenRecord() {},
  })
  function walk(node) {
    if (!node || typeof node !== 'object') return
    if (Array.isArray(node)) return node.forEach(walk)
    if (node.type === 'button' && textOf(node) === '对比并查看缺什么') node.props.onClick()
    ;(node.children || []).forEach(walk)
  }
  walk(tree)
  assert.deepEqual(destination, ['compare', null, 'event-1'])
})
