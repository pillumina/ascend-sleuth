// client 半测试：模块形态、两个注册面、纯组件的渲染文本与格式化工具。
// 用 vm + mock React，不依赖 DSH、不碰浏览器；视觉与交互仍要在真机看一眼。

import assert from 'node:assert/strict'
import test from 'node:test'
import vm from 'node:vm'
import { readFileSync } from 'node:fs'

const src = readFileSync(new URL('../lib/client.js', import.meta.url), 'utf8')
const listFixture = JSON.parse(readFileSync(new URL('./fixtures/list.json', import.meta.url), 'utf8'))
const detailFixture = JSON.parse(readFileSync(new URL('./fixtures/detail.json', import.meta.url), 'utf8'))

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

function loadPlugin() {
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
  const React = makeReact()
  const plugin = definition.factory((name) => {
    assert.equal(name, 'react')
    return React
  })
  assert.ok(plugin && typeof plugin === 'object')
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

test('模块形态与两个注册面', () => {
  const { plugin } = loadPlugin()
  assert.equal(plugin.name, 'dsh-rsi-observatory')
  assert.ok(plugin.inject.includes('slots'))
  assert.ok(plugin.inject.includes('connection'))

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
  assert.ok(main, '应注册 main 整页')
  assert.equal(main.entry.key, 'rsi-observatory')
  assert.equal(typeof main.entry.component, 'function')
  assert.ok(side, '应注册侧栏图标')
  assert.equal(side.entry.id, 'rsi-observatory')
  assert.equal(side.entry.order, 50)
  assert.equal(side.entry.label, '实验台')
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
  assert.equal(t.formatScore(0.3333), '0.33')
  assert.equal(t.formatScore(null), '—')
  assert.equal(t.pairedText({ b: 1, c: 0, n: 9 }), '改后更好 1 · 改前更好 0 · 共 9 对样本')
  assert.equal(t.stageSummary({ id: 'gate', summary: 'accept · ok' }), '通过 · 结论详情见下方')
  assert.equal(t.formatCost(detailFixture.conclusion), '98万 词元 · 9 对样本')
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

test('目录列表跑实验与提案两种模式', () => {
  const { plugin } = loadPlugin()
  const first = listFixture.experiments[0]
  const experiments = textOf(plugin.__test.CatalogList({
    mode: 'experiments', experiments: listFixture.experiments, proposals: [],
    selectedKey: first.eventId, onSelect() {},
  }))
  assert.match(experiments, new RegExp(first.title.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))
  assert.match(experiments, /证据不足|通过/)

  const proposals = textOf(plugin.__test.CatalogList({
    mode: 'proposals', experiments: [], proposals: listFixture.proposals,
    selectedKey: '', onSelect() {},
  }))
  assert.ok(proposals.includes(listFixture.proposals[0].title))
  assert.ok(!proposals.includes(listFixture.proposals[0].proposalId))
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
  assert.match(rollout, /对照 9 条/)
  assert.match(rollout, /执行情况/)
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
    stages: [{ id: 'judge', label: '评分', state: 'recorded', summary: '逐样本评分如下', fields: ['15866：对照 1 / 候选 1'] }],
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
  assert.match(text, /对照列显示原流程的结果/)
  assert.match(text, /解决了样本问题/)
  assert.match(text, /Cannot find option named/)
})

function visible(node) {
  if (Array.isArray(node)) return node.map(visible).join(' ')
  if (!node || typeof node !== 'object') return node
  if (node.type === 'details' && !node.props?.open) return visible(node.children[0])
  return visible(node.children || [])
}

test('提案标题与样本名保留操作和版本，原始编号可展开核对', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  const proposal = { id: 'T2', proposalId: 'T2', title: 'T1: 9.0.T3', problem: '[T1] 恢复合并' }
  const list = t.CatalogList({ mode: 'proposals', proposals: [proposal] })
  const detail = t.ProposalDetail({ proposal, experiments: [
    { title: '关闭合并（T1）', eventId: 'a', problem: 'T1 关闭合并' },
    { title: '[X2] 恢复合并', eventId: 'b' },
  ] })
  for (const node of [list, detail]) {
    assert.match(visible(node), /9\.0\.T3.*恢复合并/)
    assert.doesNotMatch(visible(node), /T1|T2|X2/)
  }
  assert.match(visible(detail), /关闭合并/)
  assert.match(textOf(detail), /提案编号 T2.*原标题 T1: 9\.0\.T3/)
})

test('实验列表与旧版摘要按内容显示，展开后保留原始编号', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  const list = textOf(t.CatalogList({ mode: 'experiments', experiments: [
    { eventId: 'E-a', title: 'T1', problem: 'T2', experimentId: 'T1', proposalId: 'T2', component: '问答' },
    { eventId: 'E-b', title: 'T2：关闭请求合并', problem: '9.0.T3 启动失败' },
  ] }))
  assert.match(list, /问答.*关闭请求合并.*9\.0\.T3/)
  assert.doesNotMatch(list, /T[12]/)
  const stages = [
    { id: 'attribute', summary: '使用了 1 个真实样本：T2', fields: ['T2'] },
    { id: 'select_candidate', summary: '候选：T1', fields: ['T1'] },
    { id: 'propose', summary: 'T1：关闭请求合并' },
  ]
  const closed = textOf(t.StageTrack({ stages }))
  assert.match(closed, /使用了 1 个真实样本.*关闭请求合并/)
  assert.doesNotMatch(closed, /T[12]/)
  assert.match(textOf(t.StageTrack({ stages, openId: 'attribute' })), /T2/)
})

test('评分表直接展示问题，原始编号只在展开时可见', () => {
  const { plugin } = loadPlugin()
  const table = plugin.__test.SampleScores({ record: {
    baseline: { per_sample: { T1: 0, T2: 1, T4: 1 } },
    candidate: { per_sample: { T1: 1, T2: 0, T4: 1 } },
    sample_context: [{ id: 'T1', title: 'T1: 升级到 9.0.T3 后还能启动吗？' }, { id: 'T2', title: 'T2' }],
  } })
  assert.match(visible(table), /升级到 9\.0\.T3/)
  assert.match(visible(table), /未记录问题标题/)
  assert.match(visible(table), /改后答对.*改后答错.*不变/)
  assert.doesNotMatch(visible(table), /T[124]/)
  assert.match(textOf(table), /样本编号 T1.*样本编号 T2.*样本编号 T4/)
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

test('缺口列表可读', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.Gaps({ gaps: ['rolled_back', 'id_collision'] }))
  assert.match(text, /已回滚/)
  assert.match(text, /实验编号重复/)
})
