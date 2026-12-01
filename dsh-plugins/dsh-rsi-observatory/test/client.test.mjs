// client 半测试：模块形态、两个注册面、纯组件的渲染文本与格式化工具。
// 用 vm + mock React，不依赖 DSH、不碰浏览器；视觉与交互仍要在真机看一眼。

import assert from 'node:assert/strict'
import test from 'node:test'
import vm from 'node:vm'
import { readFileSync } from 'node:fs'

const src = readFileSync(new URL('../lib/client.js', import.meta.url), 'utf8')
const listFixture = JSON.parse(readFileSync(new URL('./fixtures/list.json', import.meta.url), 'utf8'))
const detailFixture = JSON.parse(readFileSync(new URL('./fixtures/detail.json', import.meta.url), 'utf8'))
const searchDetailFixture = JSON.parse(readFileSync(new URL('./fixtures/search-detail.json', import.meta.url), 'utf8'))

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
  assert.equal(t.gapLabel('missing_model'), '模型未记录')
  assert.equal(t.gapLabel('model'), '模型')
  assert.equal(t.stopLabel('population'), '候选池已满')
  assert.equal(t.stopLabel(''), '未记录')
  assert.equal(t.stopLabel('custom_stop'), 'custom_stop')
  assert.equal(
    t.scoringText({ id: 'subagent_judge', version: 'v1', scale: 'binary_0_1', direction: 'higher_is_better' }),
    'subagent_judge · v1 · 0/1 二元 · 越高越好',
  )
  assert.equal(t.scoringText(null), '未记录')
  assert.equal(t.formatScore(0.3333), '0.33')
  assert.equal(t.formatScore(null), '—')
  assert.equal(t.pairedText({ b: 1, c: 0, n: 9 }), '候选胜 1 · 对照胜 0 · 样本 9')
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
  assert.match(proposals, new RegExp(listFixture.proposals[0].proposalId))
})

test('目录列表新增搜索模式：运行身份、停止原因与候选数', () => {
  const { plugin } = loadPlugin()
  const row = listFixture.searches[0]
  const text = textOf(plugin.__test.CatalogList({
    mode: 'searches', experiments: [], searches: listFixture.searches, proposals: [],
    selectedKey: row.eventId, onSelect() {},
  }))
  assert.match(text, new RegExp(row.title))
  assert.match(text, new RegExp(row.runId.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))
  assert.match(text, /停止：候选池已满/)
  assert.match(text, /候选 2 个/)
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

test('整页初次渲染不报错', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.Page({ sessionId: 'session-1' }))
  assert.match(text, /实验台/)
})

test('切换目录时选中键按模式回落', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  const experiments = listFixture.experiments
  const searches = listFixture.searches
  assert.equal(t.activeKeyFor('experiments', searches[0].eventId, experiments, searches), experiments[0].eventId)
  assert.equal(t.activeKeyFor('searches', experiments[0].eventId, experiments, searches), searches[0].eventId)
  assert.equal(t.activeKeyFor('searches', searches[0].eventId, experiments, searches), searches[0].eventId)
  assert.equal(t.activeKeyFor('proposals', experiments[0].eventId, experiments, searches), '')
  assert.equal(t.activeKeyFor('experiments', '', experiments, searches), experiments[0].eventId)
  assert.equal(t.activeKeyFor('experiments', '', [], []), '')
})

test('搜索明细显示停止原因、候选与数据集，不出现判定卡', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.SearchDetail({
    detail: searchDetailFixture,
    search: listFixture.searches[0],
    openStage: '', onStage() {},
  }))
  assert.match(text, /只读搜索/)
  assert.match(text, /候选池与停止原因/)
  assert.match(text, /候选池已满/)
  assert.match(text, /目标执行 6/)
  assert.match(text, /seed/)
  assert.match(text, /c1/)
  assert.match(text, /数据集与消耗/)
  assert.match(text, /模型/)
  assert.ok(!text.includes('逐样本评分'), '搜索记录不应渲染配对评分表')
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
  assert.match(text, /来源候选/)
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
  assert.match(text, /对照是没有改技能的原流程/)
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
      { id: 'baseline', targets: ['skill'], roles: ['eval'] },
      { id: 'gepa', targets: ['skill'], roles: ['eval'] },
      { id: 'skillopt', targets: ['skill'], roles: ['train', 'dev'] },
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

test('准备页的材料、约束、命令与生效值直接取自桥返回值', () => {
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
    ],
  }
  const protocolText = textOf(t.PrepProtocol({ protocol }))
  assert.match(protocolText, /程序强制执行/)
  assert.match(protocolText, /验证路由/)

  const commands = { init: 'python scripts/evolve.py experiment arms init', result: 'result' }
  assert.match(textOf(t.PrepCommands({ commands })), /arms init/)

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
    loops: [{ id: 'gepa', kind: 'search', targets: ['skill'], roles: ['eval'],
              params: { population: 4 }, description: 'GEPA' }],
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
  const expected = {
    config: /全局配置/,
    seed: /从文件/,
    samples: /S-1/,
    check: /检查材料/,
  }
  for (const [step, pattern] of Object.entries(expected)) {
    const text = textOf(plugin.__test.PrepPanel({
      sessionId: 's1', initialBoot: boot, initialDraft: draft, initialStep: step,
    }))
    assert.match(text, pattern, step + ' 步骤应渲染')
  }
})

test('准备页初次挂载显示读取中，不抛错', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.PrepPanel({ sessionId: 's1' }))
  assert.match(text, /正在读取准备数据/)
})

test('缺口列表可读', () => {
  const { plugin } = loadPlugin()
  const text = textOf(plugin.__test.Gaps({ gaps: ['rolled_back', 'id_collision'] }))
  assert.match(text, /已回滚/)
  assert.match(text, /实验编号重复/)
})
