// dsh-rsi-observatory —— 浏览器半：实验台整页
//
// 席位：main 的 keyed 条目 rsi-observatory（整页）+ sidebar.panellist（左侧图标「实验台」）。
// 只读：全部数据来自 host 的 rsi-list / rsi-detail 两条 RPC；本文件不读文件、不解析 JSONL、
// 不写仓库。判定、阶段、缺口都由 scripts/rsi_observatory.py 派生，这里只做展示。
//
// 产物格式与 dsh-sleuth-copilot 相同：window.__ModuleLoader__.load({ id, factory })，
// 不引构建工具；改本文件后 bump package.json 的 version 并按原路重装。

window.__ModuleLoader__.load({
  id: 'dsh-rsi-observatory',
  factory(require) {
    const React = require('react')
    const h = React.createElement

    const CHANNEL = '/rsi-observatory'
    const PLUGIN_VERSION = '0.21.0'
    const PANEL_ID = 'rsi-observatory'
    const PANEL_LABEL = '实验台'

    const TABS = [
      { id: 'overview', label: '实验概览' },
      { id: 'proposal', label: '改动方案' },
      { id: 'events', label: '操作记录' },
    ]

    const DECISION_LABEL = {
      accept: '通过',
      reject: '拒绝',
      insufficient: '证据不足',
      unknown: '未知',
    }
    const DECISION_TONE = {
      accept: 'ok',
      reject: 'bad',
      insufficient: 'warn',
      unknown: 'muted',
    }
    const GAP_LABEL = {
      no_conclusion: '缺少结论',
      no_cost: '缺少成本数据',
      unknown_decision: '还没有结论',
      no_rollout: '缺少执行记录',
      rolled_back: '已回滚',
      id_collision: '实验编号重复',
      unknown_stop_reason: '停止原因未记录',
      no_candidates: '没有 candidate',
      candidate_without_digest: 'candidate 缺文本摘要',
      no_dataset: '没有样本记录',
      missing_model: '模型未记录',
      missing_tokens: 'tokens 消耗未记录',
      missing_actor: '执行者未记录',
      missing_purpose: '目的未记录',
      missing_source_revision: '原始提交未记录',
    }
    // 搜索与验证记录里「未记录」的字段名；和缺口共用 gapLabel，避免两套词表。
    const MISSING_LABEL = {
      model: '模型',
      tokens: 'tokens',
      actor: '执行者',
      purpose: '目的',
      source_revision: '原始提交',
    }
    const SOURCE_LABEL = {
      source_experiment_id: '来源实验',
      source_run_id: '来源运行',
      source_candidate_id: 'source candidate',
      source_revision: '原始提交',
      actor: '执行者',
      purpose: '目的',
    }
    const STOP_LABEL = {
      budget: '预算用尽',
      worker_calls_budget: 'worker 调用用尽',
      population: 'candidate pool full',
      perfect_score: '满分停止',
      no_unreflected_pareto: '没有待反射的 candidate',
      baseline_control: 'baseline 不产 candidate',
      complete: '跑完',
    }
    const SCALE_LABEL = { binary_0_1: '0/1 二元' }
    const DIRECTION_LABEL = { higher_is_better: '越高越好', lower_is_better: '越低越好' }
    const KIND_LABEL = {
      experiment: '实验',
      proposal: '提案',
      decision: '判定',
      rollout: '执行',
      archive: '归档',
    }
    const COPY = {
      loading: '正在读取实验记录…',
      emptyTitle: '还没有实验记录',
      emptyBody: '实验记录库里还没有数据。跑一次实验后回到这里刷新。',
      emptySource: '数据源',
      retry: '重试',
      refresh: '刷新',
      readOnly: '只读浏览',
      noProposal: '这条实验没有保存改动提案。',
      noEvents: '这条实验还没有操作记录。',
      noStageFields: '这个环节没有留下记录。',
      searchScope: '搜索记录 = candidate pool 与停止原因。它不是配对判定，结论仍由验证实验给出。',
      sourceTitle: '来源与评分',
      candidatesTitle: 'candidate',
      noCandidates: '这条搜索记录没有 candidate。',
      unknownTime: '时间未记录',
    }

    // ---- 纯展示工具（测试直接调用，不碰 DOM） ------------------------------------

    function decisionLabel(value) {
      const key = String(value || '')
      if (!key) return '未记录'
      return DECISION_LABEL[key] || key
    }

    function decisionTone(value) {
      return DECISION_TONE[String(value || '')] || 'muted'
    }

    function gapLabel(value) {
      const key = String(value || '')
      return GAP_LABEL[key] || MISSING_LABEL[key] || key
    }

    function stopLabel(value) {
      const key = String(value || '')
      if (!key) return '未记录'
      return STOP_LABEL[key] || key
    }

    function scoringText(scoring) {
      if (!scoring || typeof scoring !== 'object') return '未记录'
      const parts = [
        scoring.id,
        scoring.version,
        SCALE_LABEL[String(scoring.scale || '')] || scoring.scale,
        DIRECTION_LABEL[String(scoring.direction || '')] || scoring.direction,
      ]
      return parts.filter(Boolean).join(' · ') || '未记录'
    }

    function formatScore(value) {
      if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
      return new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 }).format(value)
    }

    function compactNumber(value) {
      if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
      return new Intl.NumberFormat('zh-CN', {
        notation: 'compact', maximumFractionDigits: 1,
      }).format(value)
    }

    function formatDuration(ms) {
      if (typeof ms !== 'number' || !Number.isFinite(ms)) return '—'
      if (ms < 1000) return Math.round(ms) + ' 毫秒'
      const seconds = ms / 1000
      if (seconds < 60) return seconds.toFixed(seconds < 10 ? 1 : 0) + ' 秒'
      const minutes = seconds / 60
      if (minutes < 60) return minutes.toFixed(minutes < 10 ? 1 : 0) + ' 分钟'
      return (minutes / 60).toFixed(1) + ' 小时'
    }

    function formatCost(conclusion) {
      const cost = conclusion && conclusion.cost
      if (!cost || typeof cost !== 'object') return '—'
      const primary = conclusion.metrics && conclusion.metrics.cost_primary
      const item = (primary && cost[primary]) || cost.tokens
      if (item && typeof item === 'object') {
        const paired = typeof cost.paired === 'number' ? cost.paired : null
        const value = primary === 'time'
          ? formatDuration(item.candidate)
          : (primary === 'calls' ? compactNumber(item.candidate) + ' 次'
            : compactNumber(item.candidate) + ' tokens')
        return value + (paired !== null ? ' · ' + paired + ' 对样本' : '')
      }
      if (typeof cost === 'number') return String(cost)
      return '—'
    }

    function backendLabel(value) {
      return { local: '本地记录', memory: '内存记录' }[String(value || '')] || String(value || '未知来源')
    }

    function formatAt(value) {
      const text = String(value || '')
      if (!text) return COPY.unknownTime
      return text.replace('T', ' ').replace(/(\+|Z).*$/, '')
    }

    function pairedText(paired) {
      if (!paired || typeof paired !== 'object') return '—'
      return '候选独家胜出 ' + String(paired.b) + ' · 新增失败 ' + String(paired.c)
        + ' · 样本 ' + String(paired.n)
    }

    function constraintLabel(name) {
      return { knowledge: '知识使用', source: '源码使用', tool: '工具使用' }[String(name)]
        || String(name)
    }

    function stageStateLabel(state) {
      return String(state) === 'recorded' || String(state) === 'evidence' ? '有记录' : '暂无记录'
    }

    function stageTone(stage) {
      const state = String((stage && stage.state) || '')
      return state === 'evidence' || state === 'recorded' ? 'ok' : 'muted'
    }

    function stageStateClass(stage) {
      return stageTone(stage) === 'ok' ? 'rsi-state-ok' : 'rsi-state-muted'
    }

    function stageSummary(stage) {
      const text = String((stage && stage.summary) || '')
      if (String(stage && stage.id) === 'gate') {
        const key = (text.match(/^(accept|reject|insufficient)\b/) || [])[1]
        return key ? decisionLabel(key) + ' · 结论详情见下方' : text
      }
      return text
    }

    function eventKinds(history) {
      const seen = []
      for (const row of history || []) {
        const kind = String((row && row.kind) || '')
        if (kind && seen.indexOf(kind) < 0) seen.push(kind)
      }
      return seen
    }

    // ---- 小组件 ----------------------------------------------------------------

    function Dot(props) {
      return h('span', { class: 'rsi-dot rsi-dot-' + String(props.tone || 'muted'), 'aria-hidden': 'true' })
    }

    function Chip(props) {
      return h('span', { class: 'rsi-chip' }, props.children)
    }

    function EmptyState(props) {
      const source = props && props.source
      return h('div', { class: 'rsi-empty' },
        h('div', { class: 'rsi-empty-title' }, COPY.emptyTitle),
        h('p', { class: 'rsi-text' }, COPY.emptyBody),
        source ? h('div', { class: 'rsi-source' },
          COPY.emptySource + '：' + String(source.backend || '') + ' · ' + String(source.path || source.base || ''),
        ) : null,
        h('div', { class: 'rsi-actions' },
          h('button', { class: 'rsi-btn', type: 'button', onClick: props && props.onRefresh }, COPY.refresh),
        ),
      )
    }

    function ErrorState(props) {
      const message = props && props.message ? String(props.message) : '未知错误'
      return h('div', { class: 'rsi-error', role: 'alert' },
        h('div', { class: 'rsi-error-title' }, '读取失败'),
        h('pre', { class: 'rsi-pre rsi-error-body' }, message),
        h('div', { class: 'rsi-actions' },
          h('button', { class: 'rsi-btn', type: 'button', onClick: props && props.onRefresh }, COPY.retry),
        ),
      )
    }

    function SourceBar(props) {
      const mode = props && props.mode
      const source = props && props.source
      const generatedAt = props && props.generatedAt
      if (mode === 'prepare') {
        return h('div', { class: 'rsi-source' },
          h('span', { class: 'rsi-badge' }, h(Dot, { tone: 'warn' }), '本地写入'),
          h('span', null, '写入范围：当前检出的工作树（sleuth.config.yaml、既有 recipe、运行时实验配置包）；不提交、不推送'),
        )
      }
      if (mode === 'resources') {
        return h('div', { class: 'rsi-source' },
          h('span', { class: 'rsi-badge' }, h(Dot, { tone: 'ok' }), '只读'),
          h('span', null, '数据来源：运行时样本库、eval/samples、算法注册表与本地实验配置包'),
        )
      }
      if (mode === 'validation') {
        return h('div', { class: 'rsi-source' },
          h('span', { class: 'rsi-badge' }, h(Dot, { tone: 'warn' }), '生成配置'),
          h('span', null, '只读搜索记录与 state；写入运行时验证工作目录；验证由 Agent 执行'),
        )
      }
      if (mode === 'compare') {
        return h('div', { class: 'rsi-source' },
          h('span', { class: 'rsi-badge' }, h(Dot, { tone: 'ok' }), '只读'),
          h('span', null, '条件：各自实验配置包或事件快照；结果：实验记录里的指标读数'),
        )
      }
      return h('div', { class: 'rsi-source' },
        h('span', { class: 'rsi-badge' }, h(Dot, { tone: 'ok' }), COPY.readOnly),
        source ? h('span', null, '数据来源：' + backendLabel(source.backend) + ' · ' + String(source.path || source.base || '')) : null,
        generatedAt ? h('span', null, '读取于 ' + formatAt(generatedAt)) : null,
      )
    }

    function SummaryStrip(props) {
      const experiment = props.experiment || {}
      const conclusion = props.conclusion || {}
      const paired = experiment.paired
      const cells = [
        { key: '结论', value: decisionLabel(experiment.decision), tone: decisionTone(experiment.decision) },
        { key: '样本', value: paired ? String(paired.n) : '—', tone: 'muted' },
        { key: '成本', value: formatCost(conclusion), tone: 'muted' },
        { key: '回滚', value: experiment.rolledBack ? '是' : '否', tone: experiment.rolledBack ? 'warn' : 'muted' },
      ]
      return h('div', { class: 'rsi-strip' }, cells.map(function (cell) {
        return h('div', { class: 'rsi-strip-cell', key: cell.key },
          h('div', { class: 'rsi-k' }, cell.key),
          h('div', { class: 'rsi-v' }, h(Dot, { tone: cell.tone }), String(cell.value)),
        )
      }))
    }

    function StageTrack(props) {
      const stages = props.stages || []
      const openId = props.openId || ''
      const onToggle = props.onToggle || function () {}
      if (!stages.length) return h('div', { class: 'rsi-text' }, '没有环节记录。')
      return h('div', null,
        h('div', { class: 'rsi-section-head' },
          h('h3', { class: 'rsi-h3' }, '实验环节'),
          h('span', { class: 'rsi-hint' }, '按执行顺序排列；没有记录的环节会标为「暂无记录」'),
        ),
        h('ol', { class: 'rsi-stages' }, stages.map(function (stage, index) {
          const open = String(openId) === String(stage.id)
          return h('li', { key: stage.id, class: 'rsi-stage' },
            h('button', {
              class: 'rsi-stage-btn', type: 'button',
              'aria-expanded': open ? 'true' : 'false',
              onClick: function () { onToggle(open ? '' : String(stage.id)) },
            },
            h('span', { class: 'rsi-stage-index', 'aria-hidden': 'true' }, String(index + 1).padStart(2, '0')),
            h('span', { class: 'rsi-stage-copy' },
              h('span', { class: 'rsi-stage-label' }, String(stage.label || stage.id)),
              h('span', { class: 'rsi-stage-summary' }, stageSummary(stage)),
            ),
            h('span', { class: 'rsi-state-pill ' + stageStateClass(stage) },
              stageStateLabel(stage.state)),
            ),
            open ? h('div', { class: 'rsi-stage-body' },
              h('p', { class: 'rsi-text' }, String(stage.summary || '')),
              (stage.fields || []).length
                ? h('div', { class: 'rsi-code-list' }, stage.fields.map(function (field) {
                  return h('code', { key: field, class: 'rsi-code' }, field)
                }))
                : h('p', { class: 'rsi-hint' }, COPY.noStageFields),
            ) : null,
          )
        })),
      )
    }

    function verdictSentence(decision, conclusion) {
      const key = String(decision || '')
      const reason = String((conclusion && conclusion.reason) || '')
      if (key === 'accept') return 'candidate 通过：质量没有变差，主成本下降达到要求。'
      if (key === 'reject') if (reason.includes('硬约束')) return 'candidate 未通过：硬约束或回归检查没有通过。'
      if (key === 'reject') return 'candidate 未通过：质量或成本没有达到门槛。'
      if (key === 'insufficient') return '证据不足：现有样本还不足以判断这条 candidate 是否更好。'
      return '这条实验还没有结论。'
    }

    function reasonSentence(conclusion) {
      const reason = String((conclusion && conclusion.reason) || '')
      if (!reason) return '没有记录原因。'
      if (reason.startsWith('主指标非劣')) return '质量没有变差，主成本下降达到要求。'
      if (reason.includes('硬约束')) return '硬约束或回归检查没有通过，不能接受。'
      if (reason.startsWith('没有方向不一致')) return '没有成对差异，质量证据不足。'
      return reason
    }

    function DecisionPanel(props) {
      const conclusion = props.conclusion || {}
      const experiment = props.experiment || {}
      const gates = conclusion.metrics && conclusion.metrics.constraints
      const constraints = gates && typeof gates === 'object' ? gates : null
      const costDims = conclusion.metrics && conclusion.metrics.cost_dimensions
      const p = conclusion.p_value
      const alpha = conclusion.alpha_eff
      const hasTest = typeof p === 'number' && Number.isFinite(p) && p >= 0 && p <= 1
        && typeof alpha === 'number' && alpha > 0 && alpha < 1
      const ci = conclusion.ci || {}
      const hasInterval = typeof ci.low === 'number' && typeof ci.high === 'number'
      const significance = hasTest ? (p <= alpha ? '达到本次统计检验门槛' : '尚未达到本次统计检验门槛')
        : hasInterval ? (ci.low > 0 || ci.high < 0 ? '记录的配对差值区间未跨 0' : '记录的配对差值区间跨 0，差异证据不足')
          : '尚未记录可用的显著性检验'
      const rows = [
        ['结论', decisionLabel(experiment.decision)],
        ['原因', reasonSentence(conclusion)],
        ['成对比较', pairedText(experiment.paired)],
        ['p 值', conclusion.p_value === undefined || conclusion.p_value === null ? '未记录' : String(conclusion.p_value)],
        ['判定阈值', conclusion.alpha_eff === undefined || conclusion.alpha_eff === null ? '—' : String(conclusion.alpha_eff)],
        ['平均分', '基线 ' + formatScore(experiment.baselineScore) + ' / 候选 ' + formatScore(experiment.candidateScore)],
        ['成本', formatCost(conclusion)],
      ]
      return h('div', { class: 'rsi-card' },
        h('h3', { class: 'rsi-h3' }, '结论'),
        h('p', { class: 'rsi-verdict-copy' }, verdictSentence(experiment.decision, conclusion)),
        h('p', { class: 'rsi-text' }, '显著性：' + significance,
          hasTest ? '（p=' + p + '，本次门槛=' + alpha + '）' : ''),
        h('p', { class: 'rsi-hint' }, '显著性说明差异的统计证据，不等于收益大小；是否接受还要看质量和成本。'),
        h('details', { class: 'rsi-fold rsi-decision-details' },
          h('summary', null, '看判定细节'),
          h('dl', { class: 'rsi-kv' }, rows.map(function (row) {
            return h('div', { class: 'rsi-kv-row', key: row[0] },
              h('dt', null, row[0]), h('dd', null, row[1]))
          })),
          constraints ? h('div', { class: 'rsi-sub' },
            h('h4', { class: 'rsi-h4' }, '约束检查'),
            h('ul', { class: 'rsi-list-plain' }, Object.keys(constraints).map(function (name) {
              const item = constraints[name] || {}
              return h('li', { key: name },
                constraintLabel(name) + '：' + decisionLabel(item.decision)
                  + (item.paired !== undefined ? ' · ' + String(item.paired) + ' 对样本' : ''),
              )
            })),
          ) : null,
          costDims && typeof costDims === 'object' ? h('div', { class: 'rsi-sub' },
            h('h4', { class: 'rsi-h4' }, '成本明细'),
            h('ul', { class: 'rsi-list-plain' }, Object.keys(costDims).map(function (name) {
              const item = costDims[name] || {}
              const ratio = item.baseline ? (item.candidate / item.baseline) : null
              return h('li', { key: name },
                ({ tokens: 'tokens', elapsed_ms: '耗时', tool_calls: '工具调用', full_body_reads: '全文读取' }[name] || name)
                  + '：baseline ' + (name === 'elapsed_ms' ? formatDuration(item.baseline) : compactNumber(item.baseline))
                  + ' / candidate ' + (name === 'elapsed_ms' ? formatDuration(item.candidate) : compactNumber(item.candidate))
                  + (ratio === null ? '' : ' · 比值 ' + ratio.toFixed(2)),
              )
            })),
          ) : null,
        ),
      )
    }

    function SampleScores(props) {
      const record = props.record || {}
      const baseline = record.baseline && record.baseline.per_sample
      const candidate = record.candidate && record.candidate.per_sample
      if (!baseline || !candidate) return null
      const ids = Object.keys(baseline)
      if (!ids.length) return null
      const isOfflineTooling = record.execution === 'manual' && record.target_kind === 'tooling' && record.exploratory
      const context = {}
      for (const item of record.sample_context || []) {
        if (item && item.id) context[String(item.id)] = String(item.title || '')
      }
      return h('div', { class: 'rsi-card' },
        h('h3', { class: 'rsi-h3' }, '逐样本评分'),
        h('p', { class: 'rsi-explainer' },
          isOfflineTooling
            ? '基线与候选版本使用同一组用例。正确表示输出满足用例预期。'
            : '基线是未改动的原流程，候选版本是改动后的流程。',
          isOfflineTooling ? '' : '「正确」表示独立评审认为输出解决了样本问题；「变化」是候选相对基线的结果。',

        ),
        h('div', {
          class: 'rsi-table-wrap', tabIndex: 0, role: 'region',
          'aria-label': '逐样本评分表',
        },
          h('table', { class: 'rsi-table' },
            h('caption', { class: 'rsi-caption' }, '同一批样本在基线与候选版本下的结果'),
            h('thead', null, h('tr', null,
              h('th', { scope: 'col' }, '样本 / 问题'),
              h('th', { scope: 'col' }, '基线'),
              h('th', { scope: 'col' }, '候选版本'),
              h('th', { scope: 'col' }, '变化'),
            )),
            h('tbody', null, ids.map(function (id) {
              const delta = candidate[id] - baseline[id]
              const title = context[id]
              return h('tr', { key: id },
                h('th', { scope: 'row', class: 'rsi-sample-cell' },
                  h('span', { class: 'rsi-sample-id' }, String(id)),
                  title ? h('span', { class: 'rsi-sample-title' }, title) : null,
                ),
                h('td', null, baseline[id] === 1 ? '正确' : '错误'),
                h('td', null, candidate[id] === 1 ? '正确' : '错误'),
                h('td', { class: delta > 0 ? 'rsi-good' : (delta < 0 ? 'rsi-bad' : 'rsi-muted') },
                  delta > 0 ? '修好' : (delta < 0 ? '变差' : '不变')),
              )
            })),
          ),
        ),
      )
    }

    function RolloutBlock(props) {
      const rollout = props.rollout || {}
      const arms = rollout.arms && typeof rollout.arms === 'object' ? rollout.arms : {}
      const samples = Array.isArray(rollout.samples) ? rollout.samples : []
      return h('div', { class: 'rsi-card' },
        h('h3', { class: 'rsi-h3' }, '执行情况'),
        h('dl', { class: 'rsi-kv' },
          h('div', { class: 'rsi-kv-row' }, h('dt', null, '执行组'),
            h('dd', null, 'baseline ' + String(arms.baseline === undefined ? '—' : arms.baseline)
              + ' 条 / candidate ' + String(arms.candidate === undefined ? '—' : arms.candidate) + ' 条')),
          h('div', { class: 'rsi-kv-row' }, h('dt', null, '样本数'),
            h('dd', null, String(samples.length))),
          h('div', { class: 'rsi-kv-row' }, h('dt', null, '工作区'),
            h('dd', null, String(rollout.workspace || '—'))),
          h('div', { class: 'rsi-kv-row' }, h('dt', null, '已回滚'),
            h('dd', null, rollout.rolled_back ? '是' : '否')),
        ),
        samples.length ? h('p', { class: 'rsi-hint' }, '样本：' + samples.slice(0, 12).join(' · ')
          + (samples.length > 12 ? ' …' : '')) : null,
      )
    }

    function DiffBody(props) {
      const diff = String(props.diff || '')
      if (!diff) return null
      return h('div', { class: 'rsi-diff-lines' }, diff.split('\n').map(function (line, index) {
        const tone = line.startsWith('+++') || line.startsWith('---') ? 'meta'
          : line.startsWith('+') ? 'add'
            : line.startsWith('-') ? 'del'
              : line.startsWith('@@') ? 'hunk' : ''
        return h('span', { key: index, class: 'rsi-diff-line' + (tone ? ' rsi-diff-' + tone : '') },
          line || ' ')
      }))
    }

    function ProposalVersions(props) {
      const versions = props.versions || []
      const groups = {}
      versions.forEach(function (version) {
        const key = version.artifactSha256 || ('未记录摘要 · ' + version.eventId)
        if (!groups[key]) groups[key] = []
        groups[key].push(version)
      })
      const [left, setLeft] = React.useState(0)
      const [right, setRight] = React.useState(Math.max(0, versions.length - 1))
      const [comparison, setComparison] = React.useState(null)
      const [comparing, setComparing] = React.useState(false)
      React.useEffect(function () { setComparison(null) }, [left, right, props.versions])
      if (!versions.length) return null
      function choice(value, setter, label) {
        return h('label', { class: 'rsi-field' }, label,
          h('select', { value: value, onChange: function (event) { setter(Number(event.target.value)) } },
            versions.map(function (version, index) {
              return h('option', { key: index, value: index }, formatAt(version.at) + ' · ' + version.eventId
                + ' · ' + decisionLabel(version.decision) + ' · 产物 ' + version.artifactSha256.slice(0, 8))
            })))
      }
      function snapshot(version) {
        if (!version) return null
        return h('section', null,
          h('p', null, '记录 ' + version.eventId + ' · 实验 ' + (version.experimentId || '未记录')),
          props.onOpenRecord ? h('button', { type: 'button', class: 'rsi-link', onClick: function () { props.onOpenRecord(version.eventId) } }, '打开该验证记录') : null,
          h('p', null, '判定：' + decisionLabel(version.decision)),
          h('details', null, h('summary', null, '查看该版本记录的补丁'),
            version.diff ? h(DiffBody, { diff: version.diff }) : h('p', null, '未记录 Diff')))
      }
      const a = versions[left]
      const b = versions[right]
      return h('details', { class: 'rsi-fold' },
        h('summary', null, '变更与验证记录（' + Object.keys(groups).length + ' 份改动，' + versions.length + ' 条事件）'),
        Object.keys(groups).map(function (key) {
          const own = groups[key]
          return h('section', { key: key }, h('h4', null, '改动产物 ' + key.slice(0, 12)),
            h('p', null, '记录判定：' + own.map(function (item) { return decisionLabel(item.decision) }).join('、')),
            h('p', { class: 'rsi-hint' }, own.some(function (item) { return item.decision === 'reject' || item.decision === 'rejected' })
              ? '存在拒绝记录，请查看对应实验。' : '这些记录未表明存在拒绝结果；不能据此断言没有负面结果。'))
        }),
        h('p', null, '版本来自原始事件中的提案快照。相同内容可能对应不同评估；时间顺序不代表父子关系。'),
        h('div', { class: 'rsi-two' }, choice(left, setLeft, '左侧版本'), choice(right, setRight, '右侧版本')),
        a && b ? h('p', null, a.artifactSha256 === b.artifactSha256 ? '两条记录的改动产物相同。' : '两条记录的改动产物不同；可展开两侧补丁核对。') : null,
        h('button', { class: 'rsi-btn', disabled: comparing || !a || !b,
          onClick: async function () {
            setComparing(true)
            try {
              const result = await prepRpc(props.sessionId || '', 'proposal-compare', { eventA: a.eventId, eventB: b.eventId })
              setComparison({ left: a.eventId, right: b.eventId, result: result })
            } catch (error) { setComparison({ left: a.eventId, right: b.eventId, result: { ok: false, errors: [String(error.message || error)] } }) }
            finally { setComparing(false) }
          },
        }, comparing ? '正在比较…' : '查看两个版本之间的 Diff'),
        comparison && a && b && comparison.left === a.eventId && comparison.right === b.eventId ? h('section', null,
          !comparison.result.ok ? h('p', { role: 'alert' }, (comparison.result.errors || ['无法比较']).join('；'))
            : h('div', null,
              h('p', null, comparison.result.basis === 'candidate-text' ? '比较同一文件的候选正文。' : '缺少可比的候选正文，以下比较两份补丁文本，不代表最终文件差异。'),
              comparison.result.identical ? h('p', null, '比较内容相同。') : h(DiffBody, { diff: comparison.result.diff }))) : null,
        h('div', { class: 'rsi-two' }, snapshot(a), snapshot(b)))
    }

    function ProposalPanel(props) {
      const proposal = props.proposal || {}
      const artifact = proposal.artifact && typeof proposal.artifact === 'object' ? proposal.artifact : {}
      const files = Array.isArray(artifact.files) ? artifact.files : []
      const diff = typeof artifact.diff === 'string' ? artifact.diff : ''
      const change = proposal.changeSummary || null
      const [evidenceCatalog, setEvidenceCatalog] = React.useState(null)
      const [evidenceError, setEvidenceError] = React.useState('')
      React.useEffect(function () {
        if (!proposal.id) return undefined
        let alive = true
        prepRpc(props.sessionId || '', 'traces').then(function (data) {
          if (!data.ok) throw new Error('诊断记录列表读取失败')
          if (alive) { setEvidenceCatalog(data.traces || []); setEvidenceError('') }
        }).catch(function (failure) { if (alive) setEvidenceError(String(failure.message || failure)) })
        return function () { alive = false }
      }, [props.sessionId, proposal.id])
      if (!proposal || Object.keys(proposal).length === 0) {
        return h('div', { class: 'rsi-empty' }, COPY.noProposal)
      }
      const rows = [
        ['提案编号', String(proposal.id || '—')],
        ['EV 卡', String((proposal.artifact && proposal.artifact.ev_card) || '未绑定')],
        ['目标对象', String(proposal.target || '—')],
        ['影响范围', String(proposal.component || '—')],
        ['改动类型', String(proposal.artifact_kind || '—')],
        ['状态', String(proposal.status || '—')],
        ['预期效果', String(proposal.expected || '—')],
        ['风险', String(proposal.risk || '—')],
        ['回滚方式', String(proposal.rollback || '—')],
        ['是否回滚', proposal.rolled_back ? '是' : '否'],
      ]
      return h('div', { class: 'rsi-card' },
        h('h3', { class: 'rsi-h3' }, '改动方案'),
        h(ProposalVersions, { versions: proposal.versions || [], sessionId: props.sessionId, onOpenRecord: props.onOpenRecord }),
        h('p', { class: 'rsi-hint' }, '改动提交：' + String(artifact.commit || proposal.commit || '未关联')
          + '；PR：' + String(proposal.pr || artifact.pr || '未关联')),
        h('p', { class: 'rsi-hint' }, '依据编号如未能打开，表示未关联到可打开的记录。登记时请保存诊断记录编号、内容摘要和引用条目；提交号与 PR 分别登记，不使用算法版本代替。'),
        evidenceError ? h('p', { role: 'alert' }, evidenceError) : null,
        change && (change.why || []).map(function (reference) {
          const trace = (evidenceCatalog || []).find(function (item) { return item.id === reference })
          return trace ? h(EvidenceButton, { key: reference, sessionId: props.sessionId, traceId: trace.id, sha256: trace.sha256, step: 1 })
            : h('p', { key: reference, class: 'rsi-hint' }, evidenceCatalog === null ? '正在核对依据…' : '未关联到可打开的记录：' + reference)
        }),
        h(ProposalGlance, { change: change }),
        change && change.basis !== 'missing' ? h('details', { class: 'rsi-fold' },
          h('summary', null, '改动原文摘录（新增 ' + change.addedLines + ' 行，删除 ' + change.removedLines + ' 行）'),
          change.removedPreview.length ? h('div', null, h('strong', null, '删除'), h('pre', null, change.removedPreview.join('\n'))) : null,
          change.addedPreview.length ? h('div', null, h('strong', null, '新增'), h('pre', null, change.addedPreview.join('\n'))) : null,
          change.previewTruncated ? h('p', { class: 'rsi-hint' }, '摘录已截取；完整内容见下方「改动内容」。') : null) : null,
        h('details', { class: 'rsi-fold' }, h('summary', null, '方案字段（编号、风险、回滚方式）'),
          h('dl', { class: 'rsi-kv' }, rows.map(function (row) {
            return h('div', { class: 'rsi-kv-row', key: row[0] },
              h('dt', null, row[0]), h('dd', null, row[1]))
          }))),
        files.length ? h('div', { class: 'rsi-sub' },
          h('h4', { class: 'rsi-h4' }, '改动文件'),
          h('div', { class: 'rsi-code-list' }, files.map(function (file) {
            return h('code', { key: String(file), class: 'rsi-code' }, String(file))
          })),
        ) : null,
        diff ? h('details', { class: 'rsi-fold', open: diff.split('\n').length <= 14 },
          h('summary', null,
            '改动内容',
            artifact.stats
              ? h('span', { class: 'rsi-hint' }, ' · ' + String(artifact.stats.files || files.length)
                + ' 个文件 · +' + String(artifact.stats.additions || 0)
                + ' / -' + String(artifact.stats.deletions || 0))
              : null,
          ),
          h('div', { class: 'rsi-diff-wrap' }, h(DiffBody, { diff: diff })),
        ) : null,
      )
    }

    function HistoryList(props) {
      const history = props.history || []
      const kind = props.kind || 'all'
      const openId = props.openId || ''
      const onToggle = props.onToggle || function () {}
      if (!history.length) return h('div', { class: 'rsi-empty' }, COPY.noEvents)
      const kinds = eventKinds(history)
      const visible = history.filter(function (row) { return kind === 'all' || String(row.kind) === kind })
      return h('div', null,
        h('div', { class: 'rsi-toolbar' },
          h('button', {
            class: 'rsi-fchip', type: 'button', 'aria-pressed': kind === 'all' ? 'true' : 'false',
            onClick: function () { props.onKind && props.onKind('all') },
          }, '全部'),
          kinds.map(function (name) {
            return h('button', {
              key: name, class: 'rsi-fchip', type: 'button',
              'aria-pressed': kind === name ? 'true' : 'false',
              onClick: function () { props.onKind && props.onKind(name) },
            }, KIND_LABEL[name] || name)
          }),
          h('span', { class: 'rsi-hint' }, String(visible.length) + ' 条'),
        ),
        h('ul', { class: 'rsi-events', 'aria-label': '操作记录' }, visible.map(function (row) {
          const id = String(row.eventId || '')
          const open = openId === id
          return h('li', { key: id || String(row.at), class: 'rsi-event' },
            h('button', {
              class: 'rsi-event-btn', type: 'button',
              'aria-expanded': open ? 'true' : 'false',
              onClick: function () { onToggle(open ? '' : id) },
            },
            h('span', { class: 'rsi-event-at' }, formatAt(row.at)),
            h('span', { class: 'rsi-event-kind' }, KIND_LABEL[String(row.kind)] || String(row.kind)),
            h('span', { class: 'rsi-event-sum' }, String(row.summary || '')),
            ),
            open ? h('div', { class: 'rsi-event-body' },
              row.truncated ? h('p', { class: 'rsi-hint' }, '内容超过 4KB，长字符串已截断。') : null,
              h('pre', { class: 'rsi-pre' }, JSON.stringify(row.data || {}, null, 2)),
            ) : null,
          )
        })),
      )
    }

    function Gaps(props) {
      const gaps = props.gaps || []
      if (!gaps.length) return null
      return h('div', { class: 'rsi-gaps' }, gaps.map(function (gap) {
        return h('span', { key: gap, class: 'rsi-gap' }, gapLabel(gap))
      }))
    }

    function DetailTabs(props) {
      const tab = props.tab
      const onTab = props.onTab
      return h('div', { class: 'rsi-tabs', role: 'tablist', 'aria-label': '实验视图' },
        TABS.map(function (item) {
          const selected = tab === item.id
          return h('button', {
            key: item.id, class: 'rsi-tab', type: 'button', role: 'tab',
            'aria-selected': selected ? 'true' : 'false',
            tabIndex: selected ? 0 : -1,
            onClick: function () { onTab(item.id) },
          }, item.label)
        }),
      )
    }

    function SummaryCells(props) {
      const cells = props.cells || []
      return h('div', { class: 'rsi-strip' }, cells.map(function (cell) {
        return h('div', { class: 'rsi-strip-cell', key: cell.key },
          h('div', { class: 'rsi-k' }, cell.key),
          h('div', { class: 'rsi-v' }, h(Dot, { tone: cell.tone || 'muted' }), String(cell.value)),
        )
      }))
    }

    // 搜索记录：candidate pool 与停止原因；没有配对判定，也不该出现「结论」卡。
    function SearchMechanism(props) {
      const rounds = props.rounds || []
      if (!rounds.length) return null
      const explanations = {
        gepa: '根据失败样本的反馈提出多个改法。默认保留在不同样本上各有长处的版本，再从中选择继续修改的版本；最终按完整评分的均分选择结果。实际选择方式以本记录的选择器为准。',
        skillopt: '每次看一小批样本，分别总结做对和做错的地方，再修改说明。改后用另一组检查样本评分，均分严格变好才保留。',
        reapo: '从失败或低分样本中找共同原因，根据反馈修改提示词，再用同一组样本测试。可以重新使用以前的版本；最终返回已完成测试且均分最高的版本。',
      }
      return h('section', { class: 'rsi-card' },
        h('h3', null, '算法如何选择候选'),
        h('p', null, '搜索内评分用于指导改动。额外评估分单独展示；是否独立取决于样本角色和内容版本，不能仅凭分数判定收益。'),
        rounds.map(function (round, index) {
          const details = round.search_details || {}
          return h('details', { key: index, class: 'rsi-fold' },
            h('summary', null, String(round.arm || '未记录实验臂') + ' · ' + String(round.loop || '未知算法') + ' · 最优 ' + String(round.best_id || '未记录')),
            h('p', null, explanations[round.loop] || '该算法的选择机制尚未提供说明，以下仅展示记录值。'),
            h('p', null, '搜索均分 ' + formatScore(round.best_score) + ' · 额外评估分 ' + formatScore(round.eval_score)),
            h('p', null, '停止原因：' + stopLabel(round.stop_reason)),
            details.select_stage ? h('p', null, '实际选择器：' + details.select_stage) : null,
            Array.isArray(details.pareto) ? h('p', null, 'Pareto 候选：' + (details.pareto.join('、') || '空集合')) : null,
            details.accepted !== undefined ? h('p', null, '接受次数：' + details.accepted + ' · 当前批次数：' + String(details.batches_done === undefined ? '未记录' : details.batches_done)) : null,
            !round.search_details ? h('p', null, '历史记录缺少算法过程字段，不从当前配置补填。') : null,
            h('details', null, h('summary', null, '原始算法过程记录'), h('pre', null, JSON.stringify(details, null, 2))))
        }))
    }

    const ALGORITHM_GUIDE = {
      baseline: {
        target: '现有提示词、诊断说明或其他待改内容（只做对照）',
        what: '先用现有内容跑一次样本，记录改动前的分数。',
        fit: '想知道现在的效果如何，给之后的改动提供对照。',
        materials: '现有内容（初始版本）和用于评分的样本。',
        results: '每个样本的分数和平均分。它不修改内容。',
        scope: '这是对照运行，不是自动优化算法。',
      },
      gepa: {
        target: '提示词、诊断说明、知识内容或可评分的文本和代码；以所选目标允许的范围为准',
        what: '根据失败反馈提出多个改法，保留在不同样本上各有长处的版本，继续比较和改进。',
        fit: '不确定哪种改法更好，希望同时尝试几种方向。',
        materials: '现有内容、用于尝试改动的样本，以及每次失败的评分反馈。',
        results: '在评分表里比较各个改法。默认会保留没有被其他版本全面超过的版本（Pareto），最终按均分等规则选出一个结果。',
        scope: '本仓实现了基于反馈的改写和可配置的版本选择，不直接调用官方 GEPA 库。搜索中用过的样本不能再当作最终独立验证。',
      },
      skillopt: {
        target: '可编辑的说明文本；本仓按已登记目标限制改动范围',
        what: '每次看一小批样本，总结做对和做错的地方，再小步修改说明；用另一组样本检查，严格变好才保留。',
        fit: '已有成功和失败样本，想逐步改善一份诊断说明。',
        materials: '现有说明、供改写参考的样本（train），以及检查每次改动的另一组样本（dev）。',
        results: '查看改前改后的检查分数，以及为什么保留或放弃这次改动。反复用来选版本的检查样本也需要另做最终验证。',
        scope: '本仓目前实现小批次改写和评分后保留的快更新部分；原版跨多轮积累长期改写指导的部分尚未实现。',
      },
      reapo: {
        target: '提示词或 skill 诊断说明文本',
        what: '先分析失败或低分样本，找出共同原因，根据反馈修改提示词，再重新测试。',
        fit: '已经知道哪些样本做得不好，希望针对这些问题改进诊断说明。',
        materials: '现有说明、固定的一组样本，以及失败反馈；有预期答案、实际输出和执行记录时也可用于分析。',
        results: '查看每次修改后的分数和失败反馈。改差了可以重新使用以前的版本，最后选已完成测试且平均分最高的版本。',
        example: '例如：多个失败样本都在没确认软件版本时套用了修复办法，可以据此补充版本核对要求，再测试改后是否少犯这类错误。',
        scope: '模型根据已有反馈决定先查什么、再改什么。若只提供分数，它只能看到低分样本，拿不到具体失败原因；有失败反馈时应一并提供。',
      },
      loo: {
        target: '现有规则或知识单元；本仓支持 skill、知识和工具目标',
        what: '逐个比较保留某段规则和去掉这段规则后的效果，判断它是否有帮助。',
        fit: '想检查哪些规则或知识有用，哪些可能重复或拖累效果。',
        materials: '要检查的规则或知识列表，以及同一组测试样本。',
        results: '看去掉某项后分数升了还是降了。若去掉后反而更好，可以考虑修改或精简；工作台只给建议，不自动删除。',
        scope: '这是留一检查（LOO），不负责生成新的改法。',
      },
      alphaevolve: {
        target: '已有场景中的程序方案或提案；当前工作台使用场景里已准备的评分',
        what: '反复提出和测试程序改法，保留结果正确、表现较好且特点不同的方案，再继续改进。',
        fit: '已经能用程序检查结果是否正确，并给性能或效果打分。',
        materials: '程序方案、检查正确性的方法、要优化的分数和用于区分方案特点的指标。',
        results: '先看结果是否正确，再看分数和保留了哪些不同类型的方案。',
        scope: '本工作台目前只接入按已有评分挑选方案的部分，需先准备场景和评分，不能等同于原版完整的程序生成与演进系统。',
      },
    }

    function AlgorithmHelp(props) {
      const guide = ALGORITHM_GUIDE[props.id]
      if (!guide) return h('p', { class: 'rsi-hint' }, '此算法尚未提供用途说明，请核对其材料要求和评分定义。')
      return h('section', { class: 'rsi-glance' },
        h('strong', null, props.id + '：' + guide.what),
        h('p', { class: 'rsi-text' }, '适合：' + guide.fit),
        h('p', { class: 'rsi-hint' }, '优化对象：' + guide.target),
        h('details', { class: 'rsi-fold' }, h('summary', null, '需要什么材料、结果怎么看'),
          h('p', null, guide.materials), h('p', null, guide.results),
          guide.example ? h('p', null, guide.example) : null,
          h('p', { class: 'rsi-hint' }, guide.scope)),
        props.compare ? h('details', { class: 'rsi-fold' }, h('summary', null, '查看算法用途对照表'),
          h('div', { class: 'rsi-table-wrap' }, h('table', { class: 'rsi-table' },
            h('thead', null, h('tr', null, ['算法', '优化对象', '做什么', '适合什么目标', '看什么结果'].map(function (label) { return h('th', { key: label, scope: 'col' }, label) }))),
            h('tbody', null, Object.keys(ALGORITHM_GUIDE).map(function (id) {
              const item = ALGORITHM_GUIDE[id]
              return h('tr', { key: id }, h('th', { scope: 'row' }, id), h('td', null, item.target), h('td', null, item.what), h('td', null, item.fit), h('td', null, item.results))
            }))))) : null)
    }

    function AuditScoreTable(props) {
      const details = props.details || {}
      const units = details.audit_units || []
      return h('section', null,
        h('p', { class: 'rsi-hint' }, '效用 = 完整版本均分 − 移除单元后均分。效用为负表示移除后反而更好；收缩建议仍需独立复核。'),
        units.length ? h('div', { class: 'rsi-table-wrap' }, h('table', { class: 'rsi-table' },
          h('thead', null, h('tr', null, ['审计单元', '效用', '建议', '逐样本完整/移除分数'].map(function (label) { return h('th', { key: label, scope: 'col' }, label) }))),
          h('tbody', null, units.map(function (unit) {
            const samples = Array.from(new Set(Object.keys(unit.base_scores || {}).concat(Object.keys(unit.ablated_scores || {})))).sort()
            const queued = (details.shrink_queue || []).some(function (item) { return item.unit_id === unit.id })
            return h('tr', { key: unit.id }, h('th', { scope: 'row' }, unit.label || unit.id),
              h('td', null, formatScore((details.utilities || {})[unit.id])), h('td', null, queued ? '进入收缩建议队列' : '未列入队列'),
              h('td', null, samples.map(function (id) { return h('div', { key: id }, id + '：' + formatScore((unit.base_scores || {})[id]) + ' / ' + formatScore((unit.ablated_scores || {})[id])) })))
          })))) : h('p', { class: 'rsi-hint' }, '历史记录未保存审计单元明细，无法还原消融评分表。'))
    }

    function CandidateScoreMatrix(props) {
      const search = props.search || {}
      const candidates = search.candidates || []
      const rounds = search.rounds || []
      const arms = Array.from(new Set(rounds.map(function (r) { return String(r.arm || '') })
        .concat(candidates.map(function (c) { return String(c.arm || '') }))))
      return h('section', { class: 'rsi-card' },
        h('h3', { class: 'rsi-h3' }, '算法评分明细'),
        h('p', { class: 'rsi-hint' }, '按算法查看候选评分或消融效用。数字来自实际记录；— 表示未记录，不按 0 处理。独立评估请看候选验证结果。'),
        arms.map(function (arm) {
          const round = rounds.find(function (r) { return String(r.arm || '') === arm }) || {}
          const details = round.search_details || {}
          const own = candidates.filter(function (c) { return String(c.arm || '') === arm })
          const samples = Array.from(new Set((details.search_samples || details.dev_samples || []).concat(
            [].concat.apply([], own.map(function (c) { return Object.keys(c.scores || {}) }))))).sort()
          const pareto = Array.isArray(details.pareto) ? details.pareto.map(String) : null
          return h('section', { key: arm, class: 'rsi-arm' },
            h('h4', null, (arm || '未记录实验臂') + (round.loop ? ' · ' + round.loop : '')),
            h('details', { class: 'rsi-fold' }, h('summary', null, '这个算法做什么？'), h(AlgorithmHelp, { id: round.loop })),
            round.loop === 'loo' ? h(AuditScoreTable, { details: details }) : null,
            round.loop === 'skillopt' ? h('p', { class: 'rsi-hint' }, '以下是每次改动后的检查样本评分（dev）。均分必须严格高于当时保留的版本才接受；还需另用样本验证最终效果。') : null,
            round.loop === 'reapo' ? h('p', { class: 'rsi-hint' }, '当前正在修改的版本：' + String(details.active_id || '未记录') + '；表中分数来自用于改写的样本，最终会另选得分最高的完整测试版本。') : null,
            round.loop !== 'loo' ? h('h4', null, '候选 × 样本评分表') : null,
            round.loop === 'gepa' ? h('p', { class: 'rsi-hint' }, 'Pareto：不存在另一完整评分候选在所有样本上都不差、且至少一个样本更好。它不是总分最高的同义词；最终最优另按均分等规则选出。'
              + (pareto === null ? ' 本记录未保存 Pareto 集合，不从当前代码推算。' : ' 此处标记的是记录结束时的 Pareto 集合。')) : null,
            samples.length ? h('div', { class: 'rsi-table-wrap', tabIndex: 0, role: 'region', 'aria-label': arm + ' 逐样本评分矩阵' },
              h('table', { class: 'rsi-table rsi-score-matrix' },
                h('thead', null, h('tr', null,
                  h('th', { scope: 'col' }, '候选'), h('th', { scope: 'col' }, ({ skillopt: '改后检查均分', reapo: '改写样本均分', baseline: '原始版本均分' })[round.loop] || '搜索均分'), h('th', { scope: 'col' }, '选择结果'), h('th', { scope: 'col' }, '已评分'),
                  samples.map(function (sample) { return h('th', { key: sample, scope: 'col' }, sample) }))),
                h('tbody', null, own.map(function (candidate) {
                  const id = String(candidate.candidate_id)
                  const badges = []
                  if (String(round.best_id) === id) badges.push('最终最优')
                  if (pareto && pareto.indexOf(id) >= 0) badges.push('Pareto')
                  const decision = candidate.decision || {}
                  if (decision.accepted === true) badges.push('接受')
                  if (decision.accepted === false) badges.push('拒绝')
                  return h('tr', { key: id, class: String(round.best_id) === id ? 'rsi-score-best' : '' },
                    h('th', { scope: 'row' }, id === 'seed' ? '初始版本' : id),
                    h('td', null, formatScore(candidate.mean_score)),
                    h('td', null, badges.join(' · ') || '—',
                      decision.reason ? h('details', null, h('summary', null, '决策依据'),
                        h('p', null, '改后检查均分 ' + formatScore(decision.score) + '；当时保留版本 ' + formatScore(decision.baseline)),
                        h('code', null, decision.reason)) : null),
                    h('td', null, samples.filter(function (sample) { return typeof (candidate.scores || {})[sample] === 'number' }).length + '/' + samples.length),
                    samples.map(function (sample) {
                      const value = (candidate.scores || {})[sample]
                      const feedback = (candidate.feedback || {})[sample]
                      return h('td', { key: sample }, formatScore(value),
                        feedback ? h('details', null, h('summary', null, '评分反馈'), h('p', { class: 'rsi-text' }, String(feedback))) : null)
                    }))
                })))) : round.loop !== 'loo' ? h('p', { class: 'rsi-hint' }, '这条历史记录没有逐样本评分，无法还原评分表。') : null,
            h('details', { class: 'rsi-fold' }, h('summary', null, '评分定义与选择依据'),
              props.scoring ? h('p', null, scoringText(props.scoring)) : h('p', null, '评分器定义未记录；不能从数字猜测 0/1 或其他量表。'),
              h(MetricHelp, { guide: props.guide, id: 'best_score', label: '均分怎么算？' }),
              h(MetricHelp, { guide: props.guide, id: 'pareto', label: 'Pareto 如何影响选择？' })))
        }))
    }

    function SearchDetail(props) {
      const [view, setView] = React.useState(props.initialView || 'overview')
      const detail = props.detail || {}
      const fallback = props.search || {}
      const search = detail.search && typeof detail.search === 'object' ? detail.search : {}
      const data = Object.keys(search).length ? search : fallback
      const missing = Array.isArray(detail.missing) && detail.missing.length
        ? detail.missing : (fallback.missing || [])
      const sourceRefs = detail.sourceRefs || fallback.source || {}
      const stages = Array.isArray(detail.stages) ? detail.stages : []
      const candidates = Array.isArray(data.candidates) ? data.candidates : []
      const usage = data.usage && typeof data.usage === 'object' ? data.usage : {}
      const values = usage.values && typeof usage.values === 'object' ? usage.values : {}
      const usageMissing = Array.isArray(usage.missing) ? usage.missing : []
      const config = data.config_snapshot && typeof data.config_snapshot === 'object'
        ? data.config_snapshot : {}
      const dataset = data.dataset && typeof data.dataset === 'object' ? data.dataset : {}
      const roles = dataset.roles && typeof dataset.roles === 'object' ? dataset.roles : {}
      const stopReason = String(data.stop_reason || fallback.stopReason || '')
      const candidateCount = candidates.length || Number(fallback.candidates || 0)
      const primary = (data.rounds || []).find(function (round) { return round.arm === data.primary_arm }) || {}
      const sourceKeys = Object.keys(sourceRefs)
      const cells = [
        { key: '停止原因', value: stopLabel(stopReason), tone: stopReason ? 'muted' : 'warn' },
        { key: '候选', value: String(candidateCount) + ' 个', tone: 'muted' },
        { key: '主臂搜索均分', value: formatScore(primary.best_score === undefined ? fallback.primaryScore : primary.best_score), tone: 'muted' },
        { key: '目标执行', value: values.target_runs === undefined ? '—' : String(values.target_runs), tone: 'muted' },
      ]
      return h('div', null,
        h('div', { class: 'rsi-exp-head' },
          h('div', null,
            h('h2', { class: 'rsi-h2' }, String(fallback.title || data.purpose || '(未命名搜索)')),
            h('p', { class: 'rsi-meta' },
              String(fallback.runId || data.run_id || '—'),
              ' · ',
              String(fallback.experimentId || '—'),
              fallback.component ? ' · ' + String(fallback.component) : '',
            ),
          ),
          h('div', { class: 'rsi-verdict' }, h(Dot, { tone: 'muted' }), '只读搜索'),
        ),
        h('p', { class: 'rsi-scope' }, '搜索已产出候选；是否优于原版本，需要候选验证。显著性：搜索阶段未检验。'),
        detail.truncated ? h('p', { class: 'rsi-hint' }, '内容超过 4KB，长字符串已截断。') : null,
        h(SummaryCells, { cells: cells }),
        primary.best_id ? h('p', { class: 'rsi-text' }, '主臂选中 ' + primary.best_id + '。接下来可到「候选验证」检查是否带来实际改善。') : null,
        h('div', { class: 'rsi-tabs', role: 'group', 'aria-label': '搜索详情视图' }, [
          ['overview', '结果与演进'], ['scores', '评分明细'], ['records', '材料与记录'],
        ].map(function (tab) { return h('button', { key: tab[0], type: 'button', class: 'rsi-tab',
          'aria-pressed': view === tab[0], onClick: function () { setView(tab[0]) } }, tab[1]) })),
        view === 'scores' ? h(CandidateScoreMatrix, { search: data, scoring: detail.scoring, guide: detail.metricGuide }) : null,
        view === 'overview' ? h('div', null,
        h(EvolutionView, { search: data, guide: detail.metricGuide }),
        h('button', { class: 'rsi-btn', type: 'button', onClick: function () { setView('scores') } }, '查看候选逐样本评分表'),
        h('p', { class: 'rsi-hint' }, '要查看每个候选在每个样本上的具体分数与反馈，切换到「评分明细」。')) : null,
        view === 'records' ? h('div', null,
        h(Gaps, { gaps: (detail && detail.gaps) || fallback.gaps || [] }),
        h(TrustPanel, { trust: detail.trust }),
        h('details', { class: 'rsi-fold' }, h('summary', null, '阶段记录与原始算法字段'),
          h(StageTrack, { stages: stages, openId: props.openStage, onToggle: props.onStage }),
          h(SearchMechanism, { rounds: data.rounds || [] })),
        h('details', { class: 'rsi-card rsi-fold' },
          h('summary', { class: 'rsi-h3' }, COPY.candidatesTitle + ' 明细表（' + candidateCount + '）'),
          candidates.length
            ? h('div', { class: 'rsi-table-wrap', tabIndex: 0, role: 'region', 'aria-label': 'candidate 列表' },
              h('table', { class: 'rsi-table' },
                h('thead', null, h('tr', null,
                  h('th', { scope: 'col' }, 'arm'),
                  h('th', { scope: 'col' }, 'candidate'),
                  h('th', { scope: 'col' }, 'parent candidate'),
                  h('th', { scope: 'col' }, '均分'),
                  h('th', { scope: 'col' }, '文本摘要'),
                )),
                h('tbody', null, candidates.slice(0, 12).map(function (item) {
                  const digest = String(item.text_digest || '')
                  return h('tr', { key: String(item.run_id) + '/' + String(item.candidate_id) },
                    h('td', null, String(item.arm || '—')),
                    h('td', null, String(item.candidate_id || '—')),
                    h('td', null, String(item.parent || '—')),
                    h('td', null, formatScore(item.mean_score)),
                    h('td', null, digest ? digest.slice(0, 12) + '…' : '未记录'),
                  )
                })),
              ),
            )
            : h('p', { class: 'rsi-hint' }, COPY.noCandidates),
          candidates.length > 12
            ? h('p', { class: 'rsi-hint' }, '还有 ' + String(candidates.length - 12) + ' 个 candidate 未显示。')
            : null,
        ),
        h('div', { class: 'rsi-card' },
          h('h3', { class: 'rsi-h3' }, '数据集与消耗'),
          h('dl', { class: 'rsi-kv' }, Object.keys(roles).map(function (role) {
            return h('div', { class: 'rsi-kv-row', key: role },
              h('dt', null, String(role)),
              h('dd', null, (roles[role] || []).map(String).join('、') || '—'))
          })),
          h('p', { class: 'rsi-hint' },
            '目标执行 ' + String(values.target_runs === undefined ? '—' : values.target_runs)
              + ' · worker 调用 ' + String(values.worker_calls === undefined ? '—' : values.worker_calls)
              + ' · 样本内容摘要 ' + String(Object.keys(dataset.sample_digests || {}).length) + ' 条'),
          h(Gaps, { gaps: Array.from(new Set(usageMissing.concat(missing))) }),
        ),
        sourceKeys.length || config.policy_hash
          ? h('div', { class: 'rsi-card' },
            h('h3', { class: 'rsi-h3' }, COPY.sourceTitle),
            h('dl', { class: 'rsi-kv' },
              sourceKeys.map(function (key) {
                return h('div', { class: 'rsi-kv-row', key: key },
                  h('dt', null, SOURCE_LABEL[key] || key),
                  h('dd', null, String(sourceRefs[key])))
              }),
              config.policy_hash
                ? h('div', { class: 'rsi-kv-row' },
                  h('dt', null, '配置摘要'), h('dd', null, String(config.policy_hash).slice(0, 12) + '…'))
                : null,
            ),
          )
          : null) : null,
      )
    }

    // 验证记录新增的来源、评分定义、PR 快照与缺失项；旧记录没有这些字段时不渲染。
    function ProvenancePanel(props) {
      const detail = props.detail || {}
      const scoring = detail.scoring
      const source = detail.sourceRefs || {}
      const delivery = detail.delivery
      const missing = Array.isArray(detail.missing) ? detail.missing : []
      const sourceKeys = Object.keys(source)
      if (!scoring && !sourceKeys.length && !delivery && !missing.length) return null
      const rows = []
      if (scoring) rows.push(['评分定义', scoringText(scoring)])
      for (const key of sourceKeys) rows.push([SOURCE_LABEL[key] || key, String(source[key])])
      if (delivery) {
        rows.push(['PR 关联', String(delivery.repo || '—') + ' #' + String(delivery.number || '—')])
        rows.push(['PR head', String(delivery.head_sha || '—')])
      }
      return h('div', { class: 'rsi-card' },
        h('h3', { class: 'rsi-h3' }, COPY.sourceTitle),
        rows.length ? h('dl', { class: 'rsi-kv' }, rows.map(function (row) {
          return h('div', { class: 'rsi-kv-row', key: row[0] },
            h('dt', null, row[0]), h('dd', null, row[1]))
        })) : null,
        missing.length ? h('div', { class: 'rsi-sub' },
          h('h4', { class: 'rsi-h4' }, '未记录项'),
          h(Gaps, { gaps: missing }),
        ) : null,
      )
    }

    // ---- 本地实验准备 ------------------------------------------------------------

    const PREP_STEPS = [
      ['algorithm', '1 目标与算法', '选择改进对象、修改范围和实验目标'],
      ['config', '2 参数', '沿用默认，或只调整本次实验'],
      ['seed', '3 初始版本', '选择优化前的文本；与随机种子分别设置'],
      ['samples', '4 样本', '按角色绑定样本，预览内容'],
      ['check', '5 检查与生成', '材料、约束、生成配置与命令'],
    ]
    const PREP_STATUS_LABEL = {
      prepared: '已准备', confirm: '需人工确认', missing: '缺失',
      convertible: '可转换', optional: '可选', unsupported: '不支持',
      generated: '运行中生成',
    }
    const PREP_PURPOSE_LABEL = {
      evaluation: '评测', regression: '回归', test: '测试', holdout: '封存',
      field: '现场', feedback: '反馈',
    }
    const PREP_OBJECT_LABEL = {
      diagnosis: '诊断', case: '案例条目', reference: '参考条目',
      trace: '交互记录',
    }
    const PREP_SOURCE_LABEL = { runtime: '运行时库', core: '仓库 core' }
    const PREP_LOOP_KIND_LABEL = { search: '搜索', control: '未改动基线', audit: '审计' }
    const PREP_TARGET_LABEL = { skill: '诊断说明与流程', knowledge: '知识条目', tooling: '分析工具', harness: 'Agent 运行环境' }
    const PREP_ROLE_LABEL = { train: '训练样本', dev: '开发样本', eval: '评估样本', audit: '审计样本' }

    // 只用于程序生成的摘要；用户目标、路径与执行指令保留原文。
    function prepReadable(value) {
      const names = Object.assign({}, PREP_TARGET_LABEL, PREP_ROLE_LABEL, {
        case_hit: '诊断命中率', tokens: 'Token 消耗', calls: '工具调用次数', arena: '诊断配对回放',
        target_runs: '目标流程执行次数', test: '测试集', holdout: '封存样本', core: '核心样本',
        safety: '安全要求', fix: '修复建议', regression: '回归评估', REGIONS: '已登记的修改范围',
        diff: '补丁', auto_merge: '自动合入', candidate: '候选版本', active: '已启用',
        subagent: '子 Agent', evaluate: '评估', reflect: '根据失败反馈改写',
      })
      let text = String(value || '')
      Object.keys(REGION_NAMES).forEach(function (id) { text = text.split(id).join(REGION_NAMES[id]) })
      return text.replace(/\b[a-zA-Z_]+\b/g, function (word) { return names[word] || word })
    }

    function PrepReadable(props) {
      const raw = String(props.value || '—')
      const readable = prepReadable(raw)
      return h('span', null, readable,
        readable !== raw ? h('details', { class: 'rsi-fold' }, h('summary', null, '查看原始字段'), h('code', null, raw)) : null)
    }

    function prepWord(map, value) {
      const key = String(value || '')
      return map[key] || key
    }

    function prepStatusLabel(value) {
      return PREP_STATUS_LABEL[String(value || '')] || String(value || '')
    }

    function prepDraftKey(root) {
      return 'rsi-prep-draft-v1:' + String(root || '')
    }

    function loadPrepDraft(root) {
      try {
        if (typeof localStorage === 'undefined') return null
        const raw = localStorage.getItem(prepDraftKey(root))
        return raw ? JSON.parse(raw) : null
      } catch (error) {
        return null
      }
    }

    // 返回是否存成功：宿主禁用本地存储时，界面提示草稿只保留在当前页面。
    function savePrepDraft(draft, root) {
      try {
        if (typeof localStorage !== 'undefined' && draft) {
          localStorage.setItem(prepDraftKey(root), JSON.stringify(draft))
          return true
        }
      } catch (error) {
        // 存不下不影响准备
      }
      return false
    }

    function prepDefaultDraft(boot) {
      const target = (boot.defaults && boot.defaults.target) || 'skill'
      const loops = (boot.loops || []).filter(function (loop) {
        return loop.kind === 'search' && loop.targets.indexOf(target) >= 0
      })
      const gepa = loops.find(function (loop) { return loop.id === 'gepa' })
      const preferred = (boot.defaults && boot.defaults.loop) || ''
      const loop = (loops.find(function (item) { return item.id === preferred }) || {}).id
        || (gepa ? 'gepa' : (loops[0] && loops[0].id) || '')
      const preferredRecipe = (boot.defaults && boot.defaults.recipe) || ''
      const recipe = ((boot.recipes || []).find(function (item) {
        return item.id === preferredRecipe && item.loop === loop
      }) || (boot.recipes || []).find(function (item) {
        return item.loop === loop
      }) || {}).id || ''
      return {
        experimentName: '', target: target, component: '', loop: loop,
        recipe: recipe, control: false, evalRole: '', goal: '', userRules: [],
        seed: {}, samples: {}, override: { params: {}, budget: {}, seed: 0 },
        algorithmKind: 'loop', policyId: '', scenarioPath: '', goalPreset: '',
      }
    }

    function prepRoles(boot, draft) {
      const ids = [draft.loop]
      if (draft.control) ids.push('baseline')
      const roles = []
      let search = false
      for (const id of ids) {
        const loop = (boot.loops || []).find(function (item) { return item.id === id })
        if (!loop) continue
        if (loop.kind === 'search') search = true
        for (const role of loop.roles || []) {
          if (roles.indexOf(role) < 0) roles.push(role)
        }
      }
      if (search && roles.indexOf('dev') < 0 && roles.indexOf('eval') < 0) {
        roles.push('eval')
      }
      return roles.length ? roles : ['eval']
    }

    function prepRpc(sessionId, action, payload) {
      return makeRpc()('rsi-prep', {
        sessionId: sessionId, action: action, payload: payload || {},
      })
    }

    function PrepMaterials(props) {
      const data = props.materials
      if (!data) return h('p', { class: 'rsi-hint' }, '还没有检查材料。')
      if (data.ok === false) {
        return h('p', { class: 'rsi-bad' },
          String((data.error && data.error.message) || (data.errors || []).join('；')))
      }
      const summary = data.summary || {}
      return h('div', { class: 'rsi-prep-block' },
        h('p', { class: 'rsi-prep-verdict' }, String(summary.verdict || '')),
        h('table', { class: 'rsi-table' },
          h('thead', null, h('tr', null,
            h('th', { scope: 'col' }, '材料'),
            h('th', { scope: 'col' }, '状态'),
            h('th', { scope: 'col' }, '说明'),
            h('th', { scope: 'col' }, '下一步'),
          )),
          h('tbody', null, (data.materials || []).map(function (row) {
            return h('tr', { key: row.id },
              h('td', null, prepReadable(row.label || row.id)),
              h('td', null, prepStatusLabel(row.status)),
              h('td', null, h(PrepReadable, { value: row.detail })),
              h('td', null, h(PrepReadable, { value: row.nextAction })),
            )
          })),
        ),
      )
    }

    function PrepProtocol(props) {
      const data = props.protocol
      if (!data) return h('p', { class: 'rsi-hint' }, '还没有读取实验约束。')
      if (data.ok === false) {
        return h('p', { class: 'rsi-bad' },
          String((data.error && data.error.message) || (data.errors || []).join('；')))
      }
      const groups = [
        ['enforced', '程序强制执行'],
        ['instruction', '执行者需要遵守'],
        ['review', '需要人工审核'],
      ]
      return h('div', { class: 'rsi-prep-block' },
        h('p', { class: 'rsi-hint' },
          '强制 ' + String((data.counts || {}).enforced || 0)
          + ' · 指令 ' + String((data.counts || {}).instruction || 0)
          + ' · 人工 ' + String((data.counts || {}).review || 0)),
        groups.map(function (group) {
          const rows = (data.items || []).filter(function (item) {
            return item.kind === group[0]
          })
          if (!rows.length) return null
          return h('div', { class: 'rsi-sub', key: group[0] },
            h('h4', { class: 'rsi-h4' }, group[1]),
            h('ul', { class: 'rsi-list-plain' }, rows.map(function (item) {
              const raw = String(item.detail || '')
              let readable = raw
              if (['object', 'scoring', 'hard', 'budget', 'visibility', 'autonomy', 'checks', 'regression', 'isolation'].indexOf(item.id) >= 0) {
                readable = prepReadable(raw)
              }
              return h('li', { key: item.id },
                String(item.title) + '：' + readable,
                readable !== raw ? h('details', { class: 'rsi-fold' }, h('summary', null, '查看原始字段'), h('code', null, raw)) : null)
            })),
          )
        }),
      )
    }

    function PrepEffective(props) {
      const data = props.effective
      if (!data) return h('p', { class: 'rsi-hint' }, '还没有计算生效值。')
      const rows = (data.paramDetail || []).concat(data.budgetDetail || [])
      return h('div', { class: 'rsi-prep-block' },
        (data.errors || []).length
          ? h('ul', { class: 'rsi-list-plain' }, data.errors.map(function (item, index) {
            return h('li', { key: 'e' + index, class: 'rsi-bad' }, String(item))
          }))
          : h('p', { class: 'rsi-good' }, '生效值没有校验错误'),
        h('p', null, '本次算法：' + String(data.loop || '未选择') + '；目标流程最多执行 '
          + String((data.budget || {}).target_runs === undefined ? '未记录' : data.budget.target_runs) + ' 次。'),
        h('details', { class: 'rsi-fold' }, h('summary', null, '参数原值与来源（高级）'),
        h('table', { class: 'rsi-table' },
          h('thead', null, h('tr', null,
            h('th', { scope: 'col' }, '键'),
            h('th', { scope: 'col' }, '生效值'),
            h('th', { scope: 'col' }, '来源'),
          )),
          h('tbody', null, rows.map(function (row) {
            return h('tr', { key: row.key },
              h('td', null, String(row.key)),
              h('td', null, JSON.stringify(row.effective)),
              h('td', null, (row.layers || []).map(function (layer) {
                return String(layer.source || '')
              }).join(' → ') || String(row.source || '')),
            )
          })),
        ),
        h('p', { class: 'rsi-hint' },
          '算法 ' + String(data.loop || '—') + ' · recipe ' + String(data.recipe || '—'))),
      )
    }

    function PrepSamples(props) {
      const samples = props.samples || []
      const role = props.role || 'eval'
      const selected = (props.selected && props.selected[role]) || []
      const query = String(props.query || '').toLowerCase()
      const rows = samples.filter(function (item) {
        if (!query) return true
        return (String(item.id) + ' ' + String(item.title)).toLowerCase().indexOf(query) >= 0
      }).slice(0, 80)
      if (!rows.length) return h('p', { class: 'rsi-hint' }, '没有匹配的样本。')
      return h('div', { class: 'rsi-table-wrap', tabIndex: 0, role: 'region',
                        'aria-label': '样本列表' },
        h('table', { class: 'rsi-table' },
          h('thead', null, h('tr', null,
            h('th', { scope: 'col' }, '选择'),
            h('th', { scope: 'col' }, '样本'),
            h('th', { scope: 'col' }, '用途 / 状态'),
            h('th', { scope: 'col' }, '类型 / 来源'),
          )),
          h('tbody', null, rows.map(function (item) {
            return h('tr', { key: item.id },
              h('td', null, h('input', {
                type: 'checkbox',
                checked: selected.indexOf(String(item.id)) >= 0,
                onChange: function () { props.onToggle(String(item.id)) },
              })),
              h('td', null,
                h('button', { class: 'rsi-link', type: 'button',
                              onClick: function () { props.onPreview(String(item.id)) } },
                  String(item.id) + ' · ' + String(item.title || '')),
              ),
              h('td', null,
                prepWord(PREP_PURPOSE_LABEL, item.purpose) + ' / '
                + prepWord(PREP_STATUS_LABEL, item.status)),
              h('td', null,
                prepWord(PREP_OBJECT_LABEL, item.objectType) + ' · '
                + prepWord(PREP_SOURCE_LABEL, item.sourceKind) + ' · '
                + String(item.path || '')),
            )
          })),
        ),
      )
    }

    function ExecInstruction(props) {
      const [notice, setNotice] = React.useState('')
      const instruction = buildAgentInstruction(props)
      function start() {
        setNotice(agentSessionNotice(startAgentSession(instruction, props.root)))
      }
      function copy() {
        setNotice(copyText(instruction) ? '完整指令已复制到剪贴板。'
          : '复制失败；请展开下方内容手动选择。')
      }
      return h('div', { class: 'rsi-prep-block rsi-exec' },
        h('div', { class: 'rsi-actions' },
          h('button', {
            class: 'rsi-btn rsi-btn-primary', type: 'button', onClick: start,
          }, '新建会话并填入指令'),
          h('button', { class: 'rsi-btn', type: 'button', onClick: copy }, '复制完整指令'),
        ),
        h('p', { class: 'rsi-hint' },
          '会新开一个对话 Session，并把完整执行指令放进输入框；发送前可以修改。'
          + ' 没有新建会话接口时退回复制，不把指令塞进当前会话。'),
        notice ? h('p', { class: 'rsi-hint' }, notice) : null,
        h('details', { class: 'rsi-fold' },
          h('summary', null, '查看完整指令'),
          h('pre', { class: 'rsi-pre rsi-pre-sm' }, instruction),
        ),
      )
    }

    const CONFIG_LABELS = { population: '最多尝试多少个版本', min_score: '低于或等于此分数时分析失败', seed: '随机种子',
      target_runs: '最多执行样本次数', worker_calls: '最多调用改写模型次数', tokens: 'Token 上限',
      epochs: '样本重复训练轮数', batch_size: '每批样本数量', reflection_minibatch: '每次分析的样本数量',
      rounds: '最多改写轮数', failure_limit: '最多查看的失败样本数', feedback_mode: '提供给模型的反馈范围',
      rollback_policy: '改差后的恢复方式', optimizer_model: '负责改写的模型', description: '说明', use_when: '适用情况',
      loop: '算法', version: '版本', params: '算法参数', budget: '运行预算', roles: '样本用途',
      evolution: '实验与演进设置', deployment: '本机部署信息', policy: '评估和审批规则', store: '记录存储',
      backend: '存储方式', path: '文件路径', role: '本机用途', pipeline: '执行流程', schema: '配置格式版本' }

    function ConfigFields(props) {
      const value = props.value
      const path = props.path || []
      if (value && typeof value === 'object') {
        const array = Array.isArray(value)
        return h('div', { class: 'rsi-stack' }, Object.keys(value).map(function (key) {
          const child = value[key]
          const label = CONFIG_LABELS[key] || key
          function change(next) {
            const copy = array ? value.slice() : Object.assign({}, value)
            copy[key] = next
            props.onChange(copy)
          }
          return child && typeof child === 'object' ? h('details', { key: key, open: path.length < 1, class: 'rsi-fold' },
            h('summary', null, label), h(ConfigFields, { value: child, path: path.concat(key), onChange: change }))
            : h('label', { key: key, class: 'rsi-field' }, h('span', null, label, h('small', { class: 'rsi-hint' }, ' · ' + path.concat(key).join('.'))),
              h(ConfigFields, { value: child, path: path.concat(key), onChange: change }))
        }), array ? h('button', { type: 'button', class: 'rsi-btn', onClick: function () { props.onChange(value.concat('')) } }, '添加一项') : null)
      }
      if (typeof value === 'boolean') return h('select', { class: 'rsi-select', value: String(value), onChange: function (e) { props.onChange(e.target.value === 'true') } },
        h('option', { value: 'true' }, '开启'), h('option', { value: 'false' }, '关闭'))
      return h('input', { class: 'rsi-input', type: typeof value === 'number' ? 'number' : 'text', step: 'any',
        value: value === null ? '' : String(value), placeholder: value === null ? '未设置' : '',
        onChange: function (e) {
          if (typeof value === 'number') { if (e.target.value !== '' && Number.isFinite(Number(e.target.value))) props.onChange(Number(e.target.value)) }
          else props.onChange(e.target.value)
        } })
    }

    function ExperimentSettings(props) {
      let values
      try { values = JSON.parse(props.text || '{}') } catch (_) { return h('p', { class: 'rsi-bad' }, '高级参数不是有效 JSON，请展开原文修正。') }
      const defaults = props.defaults || {}
      if (!values || typeof values !== 'object' || Array.isArray(values)) return h('p', null, '参数必须是对象。')
      return h('div', null, Array.from(new Set(Object.keys(defaults).concat(Object.keys(values)))).map(function (key) {
        const enabled = Object.prototype.hasOwnProperty.call(values, key)
        function update(value, remove) {
          const next = Object.assign({}, values)
          if (remove) delete next[key]
          else next[key] = value
          props.onChange(next)
        }
        return h('div', { key: key, class: 'rsi-field' },
          h('label', null, h('input', { type: 'checkbox', checked: enabled, onChange: function (e) { update(defaults[key] === undefined ? values[key] : defaults[key], !e.target.checked) } }),
            '本次调整：' + (CONFIG_LABELS[key] || key)),
          enabled ? h(ConfigFields, { value: { [key]: values[key] }, onChange: function (next) { update(next[key]) } })
            : h('small', { class: 'rsi-hint' }, '沿用默认：' + JSON.stringify(defaults[key])))
      }))
    }

    function PrepPanel(props) {
      const sessionId = props && props.sessionId ? String(props.sessionId) : ''
      // initial* 只给测试静态渲染用；宿主里不传，仍走 bootstrap。
      const [boot, setBoot] = React.useState((props && props.initialBoot) || null)
      const [draft, setDraft] = React.useState((props && props.initialDraft) || null)
      const [step, setStep] = React.useState((props && props.initialStep) || 'algorithm')
      const [error, setError] = React.useState('')
      const [notice, setNotice] = React.useState(null)
      const [busy, setBusy] = React.useState('')
      const [configTab, setConfigTab] = React.useState('effective')
      const [configRecipe, setConfigRecipe] = React.useState('gepa-default')
      const [configText, setConfigText] = React.useState('')
      const [configDocument, setConfigDocument] = React.useState(null)
      const [configFormat, setConfigFormat] = React.useState('form')
      const [configFormEdited, setConfigFormEdited] = React.useState(false)
      const [configDrafts, setConfigDrafts] = React.useState({})
      const [scenarioFiles, setScenarioFiles] = React.useState([])
      const [configMeta, setConfigMeta] = React.useState(null)
      const [configResult, setConfigResult] = React.useState(null)
      const [overrideText, setOverrideText] = React.useState('{}')
      const [overrideBudget, setOverrideBudget] = React.useState('{}')
      const [overrideSeed, setOverrideSeed] = React.useState(0)
      const [seedMode, setSeedMode] = React.useState('file')
      const [seedFiles, setSeedFiles] = React.useState([])
      const [seedFile, setSeedFile] = React.useState('')
      const [seedPreview, setSeedPreview] = React.useState(null)
      const [seedStart, setSeedStart] = React.useState(1)
      const [seedEnd, setSeedEnd] = React.useState(0)
      const [seedInline, setSeedInline] = React.useState('')
      const [sampleRole, setSampleRole] = React.useState('eval')
      const [sampleQuery, setSampleQuery] = React.useState('')
      const [samplePreview, setSamplePreview] = React.useState(null)
      const [effective, setEffective] = React.useState(null)
      const [materials, setMaterials] = React.useState(null)
      const [protocol, setProtocol] = React.useState(null)
      const [generated, setGenerated] = React.useState(null)
      const [preps, setPreps] = React.useState([])
      const [prepChoice, setPrepChoice] = React.useState('')
      const [prepOpen, setPrepOpen] = React.useState(false)
      const [prepBusy, setPrepBusy] = React.useState('')
      const [prepError, setPrepError] = React.useState('')
      const [replaced, setReplaced] = React.useState(null)
      const [storageOk, setStorageOk] = React.useState(true)

      function say(kind, text) {
        setNotice({ kind: kind, text: String(text || '') })
      }

      function fail(failure) {
        setNotice({ kind: 'bad', text: String((failure && failure.message) || failure) })
      }

      function patch(update) {
        setGenerated(null)
        setDraft(function (current) {
          const next = Object.assign({}, current || {}, update)
          if (!Object.prototype.hasOwnProperty.call(update, "confirmMaterials")) next.confirmMaterials = false
          savePrepDraft(next, boot && boot.root)
          return next
        })
      }

      function patchOverride(update) {
        setGenerated(null)
        setDraft(function (current) {
          const base = current || {}
          const next = Object.assign({}, base, {
            override: Object.assign({}, base.override || {}, update), confirmMaterials: false,
          })
          savePrepDraft(next, boot && boot.root)
          return next
        })
      }

      React.useEffect(function () {
        let alive = true
        prepRpc(sessionId, 'bootstrap').then(function (data) {
          if (!alive) return
          if (!data.ok) {
            setError(String((data.error && data.error.message) || '准备数据读取失败'))
            return
          }
          setBoot(data)
          const stored = loadPrepDraft(data.root)
          const incoming = props && props.incoming
          const initial = incoming && incoming.draft ? Object.assign(prepDefaultDraft(data), incoming.draft) : (stored || prepDefaultDraft(data))
          if (incoming && incoming.step) setStep(incoming.step)
          if (incoming && incoming.package) setGenerated(incoming.package)
          if (incoming && incoming.draft) {
            if (stored && JSON.stringify(stored) !== JSON.stringify(incoming.draft)) {
              setReplaced({ draft: stored, label: incoming.label || '带入的配置' })
            }
            setStorageOk(savePrepDraft(initial, data.root))
          }
          setDraft(initial)
          setConfigRecipe(String(initial.recipe || ((data.recipes || [])[0] || {}).id || ''))
          setOverrideText(JSON.stringify((initial.override || {}).params || {}, null, 2))
          setOverrideBudget(JSON.stringify((initial.override || {}).budget || {}, null, 2))
          setOverrideSeed(Number((initial.override || {}).seed || 0))
          setSampleRole((prepRoles(data, initial))[0] || 'eval')
        }).catch(function (failure) {
          if (alive) setError(String((failure && failure.message) || failure))
        })
        return function () { alive = false }
      }, [sessionId])

      React.useEffect(function () {
        let alive = true
        prepRpc(sessionId, 'preps').then(function (data) {
          if (!alive) return
          if (data && data.ok) setPreps(data.preps || [])
          else setPrepError((data && data.error && data.error.message) || '实验配置包读不出')
        }).catch(function (failure) {
          if (alive) setPrepError(String((failure && failure.message) || failure))
        })
        return function () { alive = false }
      }, [sessionId])

      function applyPrep(id) {
        setPrepBusy(id)
        setPrepError('')
        prepRpc(sessionId, 'prep-load', { id: id, reuse: false }).then(function (data) {
          if (!data || !data.ok) {
            setPrepError((data && data.errors || []).join('；')
              || (data && data.error && data.error.message) || '实验配置包应用失败')
            return
          }
          const next = data.draft
          setDraft(next)
          savePrepDraft(next, boot && boot.root)
          setConfigRecipe(String(next.recipe || ((boot.recipes || [])[0] || {}).id || ''))
          setOverrideText(JSON.stringify((next.override || {}).params || {}, null, 2))
          setOverrideBudget(JSON.stringify((next.override || {}).budget || {}, null, 2))
          setOverrideSeed(Number((next.override || {}).seed || 0))
          setSeedMode(next.seed && next.seed.kind === 'inline' ? 'inline' : 'file')
          setSampleRole((prepRoles(boot, next))[0] || 'eval')
          setGenerated(data.package || null)
          setStep('check')
          say('ok', '已应用实验配置包 ' + String(id) + '，改完后再点生成实验配置包。')
        }).catch(function (failure) {
          setPrepError(String((failure && failure.message) || failure))
        }).finally(function () { setPrepBusy('') })
      }

      React.useEffect(function () {
        if (!boot || step !== 'config' || (configTab !== 'global' && configTab !== 'recipe')) return undefined
        if (configTab === 'recipe' && !configRecipe) return undefined
        const key = configTab + ':' + (configTab === 'recipe' ? configRecipe : '')
        const cached = configDrafts[key]
        if (cached) {
          setConfigMeta(cached.meta); setConfigText(cached.text); setConfigDocument(cached.document); setConfigFormat(cached.format); setConfigFormEdited(Boolean(cached.formEdited))
          return undefined
        }
        let alive = true
        setBusy('config'); setConfigMeta(null)
        prepRpc(sessionId, 'read', { kind: configTab, id: configRecipe }).then(function (data) {
          if (!alive) return
          if (!data.ok) throw new Error((data.error || {}).message || '配置读取失败')
          setConfigMeta(data); setConfigText(data.text || ''); setConfigDocument(data.document || null)
          setConfigFormat(data.document ? 'form' : 'yaml')
          setConfigFormEdited(false)
          setConfigDrafts(function (current) { return Object.assign({}, current, { [key]: { meta: data, text: data.text || '', document: data.document, format: data.document ? 'form' : 'yaml' } }) })
        }).catch(function (error) { if (alive) fail(error) }).finally(function () { if (alive) setBusy('') })
        return function () { alive = false }
      }, [step, configTab, configRecipe, sessionId, boot && boot.root])

      React.useEffect(function () {
        if (!boot || !draft || step !== 'seed' || draft.algorithmKind === 'policy') return undefined
        let alive = true
        prepRpc(sessionId, 'seed-files', { target: draft.target, component: draft.component }).then(function (data) {
          if (!alive || !data.ok) return
          setSeedFiles(data.files || [])
          const allowed = (data.files || []).filter(function (file) { return file.allowed })
          if (!(draft.seed || {}).text && allowed.length === 1) readSeed(allowed[0].path)
          else if ((draft.seed || {}).path) {
            setSeedFile(draft.seed.path); setSeedStart(draft.seed.start || 1); setSeedEnd(draft.seed.end || 0)
            prepRpc(sessionId, 'read', { kind: 'seed', path: draft.seed.path, target: draft.target, component: draft.component }).then(function (preview) {
              if (alive && preview.ok) setSeedPreview(preview)
            }).catch(function (failure) { if (alive) fail(failure) })
          }
        }).catch(function (failure) { if (alive) fail(failure) })
        return function () { alive = false }
      }, [step, draft && draft.target, draft && draft.component, sessionId, boot && boot.root])

      React.useEffect(function () {
        if (!boot || !draft || draft.algorithmKind !== 'policy') return undefined
        let alive = true
        prepRpc(sessionId, 'scenario-files', {}).then(function (data) { if (alive && data.ok) setScenarioFiles(data.files || []) }).catch(function (failure) { if (alive) fail(failure) })
        return function () { alive = false }
      }, [draft && draft.algorithmKind, sessionId, boot && boot.root])

      React.useEffect(function () {
        if (!boot || !draft || step !== 'config' || (configTab !== 'effective' && configTab !== 'override')) return undefined
        let alive = true
        prepRpc(sessionId, 'effective', { draft: draft }).then(function (data) { if (alive) setEffective(data) }).catch(function (failure) { if (alive) fail(failure) })
        return function () { alive = false }
      }, [step, configTab, draft, sessionId, boot && boot.root])

      React.useEffect(function () {
        if (!boot || !draft || step !== 'check' || draft.algorithmKind === 'policy') return undefined
        let alive = true
        setBusy('check'); setMaterials(null); setProtocol(null)
        const requestDraft = draftForRequest()
        if (!requestDraft) { setBusy(''); return undefined }
        Promise.all([prepRpc(sessionId, 'materials', { draft: requestDraft }),
          prepRpc(sessionId, 'protocol', { draft: requestDraft })]).then(function (data) {
          if (alive) { setMaterials(data[0]); setProtocol(data[1]) }
        }).catch(function (failure) { if (alive) fail(failure) })
          .finally(function () { if (alive) setBusy('') })
        return function () { alive = false }
      }, [step, draft, sessionId, boot && boot.root])

      if (error) {
        return h('div', { class: 'rsi-prep' }, h('div', { class: 'rsi-error', role: 'alert' },
          h('div', { class: 'rsi-error-title' }, '实验准备读取失败'), h('pre', { class: 'rsi-pre' }, error)))
      }

      if (!boot || !draft) {
        return h('div', { class: 'rsi-prep' }, h('p', { class: 'rsi-text' }, '正在读取准备数据…'))
      }

      const policies = boot.proposalPolicies || []
      const isPolicy = draft.algorithmKind === 'policy'
      const currentPolicy = policies.find(function (item) { return item.id === draft.policyId })
      const loops = boot.loops.filter(function (loop) {
        return loop.kind === 'search' && loop.targets.indexOf(draft.target) >= 0
      })
      const regions = boot.regions.filter(function (region) {
        return region.targetKind === draft.target
      })
      const recipes = boot.recipes.filter(function (recipe) {
        return !draft.loop || recipe.loop === draft.loop
      })
      const roles = prepRoles(boot, draft)
      const selectedCount = function (role) {
        return ((draft.samples || {})[role] || []).length
      }

      function setTarget(target) {
        const region = (boot.regions || []).find(function (item) {
          return item.id === draft.component
        })
        const keepRegion = region && region.targetKind === target ? draft.component : ''
        const kept = (boot.loops || []).find(function (item) {
          return item.id === draft.loop && item.kind === 'search'
            && item.targets.indexOf(target) >= 0
        })
        const fallback = (boot.loops || []).find(function (item) {
          return item.kind === 'search' && item.targets.indexOf(target) >= 0
        })
        setGenerated(null)
        patch({
          target: target, component: keepRegion,
          loop: kept ? kept.id : ((fallback || {}).id || ''),
          recipe: '', evalRole: '', control: false,
        })
      }

      function setLoop(loopId) {
        const recipe = draft.recipe && (boot.recipes.find(function (item) {
          return item.id === draft.recipe && item.loop === loopId
        })) ? draft.recipe : ''
        const nextRecipe = recipe || ((boot.recipes.find(function (item) {
          return item.loop === loopId
        }) || {}).id || '')
        setConfigRecipe(nextRecipe)
        setGenerated(null)
        patch({ algorithmKind: 'loop', policyId: '', loop: loopId, recipe: nextRecipe })
      }

      function setAlgorithm(value) {
        if (value.indexOf('policy:') === 0) {
          setGenerated(null)
          patch({ algorithmKind: 'policy', policyId: value.slice(7), loop: '', recipe: '' })
          return
        }
        setLoop(value)
      }

      function cacheConfig(update) {
        const key = configTab + ':' + (configTab === 'recipe' ? configRecipe : '')
        const next = Object.assign({ meta: configMeta, text: configText, document: configDocument, format: configFormat, formEdited: configFormEdited }, update)
        setConfigDrafts(function (current) { return Object.assign({}, current, { [key]: next }) })
        setGenerated(null)
      }

      async function switchConfigFormat(format) {
        if (format === configFormat) return
        if (configFormat === 'form' && !configFormEdited) {
          setConfigFormat(format); cacheConfig({ format: format }); return
        }
        setBusy('config-format')
        try {
          const data = await prepRpc(sessionId, 'config-render', configFormat === 'form' ? { document: configDocument } : { text: configText })
          if (!data.ok) throw new Error((data.error || {}).message || '配置无法转换')
          setConfigText(data.text); setConfigDocument(data.document); setConfigFormat(format)
          setConfigFormEdited(false)
          cacheConfig({ text: data.text, document: data.document, format: format, formEdited: false })
        } catch (failure) { fail(failure) } finally { setBusy('') }
      }

      function loadConfig(kind, recipeId) {
        setBusy('config')
        setConfigResult(null)
        const payload = kind === 'recipe'
          ? { kind: 'recipe', id: recipeId || configRecipe }
          : { kind: 'global' }
        prepRpc(sessionId, 'read', payload).then(function (data) {
          if (!data.ok) {
            say('bad', (data.error && data.error.message) || '读取失败')
            return
          }
          setConfigMeta(data)
          setConfigText(String(data.text || ''))
          setConfigDocument(data.document || null)
          setConfigFormat(data.document ? 'form' : 'yaml')
          setConfigFormEdited(false)
          const key = kind + ':' + (kind === 'recipe' ? recipeId || configRecipe : '')
          setConfigDrafts(function (current) { return Object.assign({}, current, { [key]: { meta: data, text: data.text || '', document: data.document, format: data.document ? 'form' : 'yaml' } }) })
        }).catch(fail).finally(function () { setBusy('') })
      }

      function validateConfig() {
        setBusy('validate')
        prepRpc(sessionId, 'validate', {
          kind: configTab, id: configRecipe, text: configText,
          ...(configFormat === 'form' && configFormEdited ? { document: configDocument } : {}),
        }).then(function (data) {
          setConfigResult(data)
          say(data.ok ? 'ok' : 'bad', data.ok ? '校验通过' : '校验未通过')
        }).catch(fail).finally(function () { setBusy('') })
      }

      function saveConfig() {
        setBusy('save')
        prepRpc(sessionId, 'save', {
          kind: configTab, id: configRecipe, text: configText,
          ...(configFormat === 'form' && configFormEdited ? { document: configDocument } : {}),
          expectedSha: configMeta ? String(configMeta.sha256 || '') : '',
        }).then(function (data) {
          setConfigResult(data)
          if (data.ok) {
            setConfigMeta(function (current) {
              return Object.assign({}, current || {}, { sha256: data.sha256 })
            })
            cacheConfig({ meta: Object.assign({}, configMeta, { sha256: data.sha256 }) })
            say('ok', '已保存 ' + String(data.saved || '') + '，备份 ' + String(data.backup || '无'))
          } else {
            say('bad', (data.errors || []).join('；') || '保存被拒绝')
          }
        }).catch(fail).finally(function () { setBusy('') })
      }

      function parseOverride() {
        let params
        let budget
        try {
          params = JSON.parse(overrideText || '{}')
          budget = JSON.parse(overrideBudget || '{}')
        } catch (failure) {
          say('bad', '覆盖值不是合法 JSON：' + String((failure && failure.message) || failure))
          return null
        }
        if (!params || typeof params !== 'object' || Array.isArray(params)
            || !budget || typeof budget !== 'object' || Array.isArray(budget)) {
          say('bad', '覆盖值必须是 JSON 对象')
          return null
        }
        return { params: params, budget: budget, seed: Number(overrideSeed) || 0 }
      }

      function draftForRequest() {
        if (isPolicy) return draft
        const override = parseOverride()
        if (!override) return null
        const current = draft.override || {}
        const changed = JSON.stringify(current.params || {}) !== JSON.stringify(override.params)
          || JSON.stringify(current.budget || {}) !== JSON.stringify(override.budget)
          || Number(current.seed || 0) !== Number(override.seed || 0)
        if (changed) patchOverride(override)
        return Object.assign({}, draft, {
          override: Object.assign({}, current, override),
        })
      }

      function applyOverride() {
        const override = parseOverride()
        if (!override) return
        patchOverride(override)
        say('ok', '覆盖已应用到草稿')
      }

      function loadSeedFiles() {
        setBusy('seed-files')
        prepRpc(sessionId, 'seed-files', {
          target: draft.target, component: draft.component,
        }).then(function (data) {
          setSeedFiles(data.files || [])
          if (!(data.files || []).length) say('bad', '没有找到可用的初始版本文件')
        }).catch(fail).finally(function () { setBusy('') })
      }

      function readSeed(path) {
        if (!path) return
        setBusy('seed')
        prepRpc(sessionId, 'read', {
          kind: 'seed', path: path, target: draft.target, component: draft.component,
        }).then(function (data) {
          if (!data.ok) {
            say('bad', (data.error && data.error.message) || '读取初始版本失败')
            return
          }
          setSeedFile(path)
          setSeedPreview(data)
          setSeedStart(1)
          setSeedEnd(data.lines || 0)
          patch({ seed: { kind: 'file', path: path, text: data.text, start: 1, end: data.lines,
            sha256: data.sha256, sourceRevision: boot.head }, parentCandidate: null })
          say('ok', '已使用完整文件作为初始版本；需要时可调整行范围。')
          if (!data.allowed) say('bad', String(data.why || '初始版本路径不在允许改动面'))
        }).catch(fail).finally(function () { setBusy('') })
      }

      function sliceSeed() {
        setBusy('seed')
        prepRpc(sessionId, 'seed-slice', {
          path: seedFile, start: seedStart, end: seedEnd,
          target: draft.target, component: draft.component,
        }).then(function (data) {
          if (!data.ok) {
            say('bad', (data.error && data.error.message) || '截取失败')
            return
          }
          patch({ parentCandidate: null, seed: {
            kind: 'file', path: seedFile, start: seedStart, end: seedEnd,
            text: data.text, sha256: data.sha256,
          } })
          say('ok', '已截取 ' + String(data.start) + '–' + String(data.end)
            + ' 行，' + String(data.bytes) + ' 字节')
        }).catch(fail).finally(function () { setBusy('') })
      }

      function useInlineSeed() {
        if (!seedInline.trim()) {
          say('bad', '先粘贴初始版本文本')
          return
        }
        patch({ parentCandidate: null, seed: { kind: 'inline', text: seedInline } })
        say('ok', '已使用内联初始版本文本')
      }

      function activeSampleRole() {
        return roles.indexOf(sampleRole) >= 0 ? sampleRole : (roles[0] || 'eval')
      }

      function toggleSample(sampleId) {
        const role = activeSampleRole()
        const current = (draft.samples || {})[role] || []
        const ids = current.indexOf(sampleId) >= 0
          ? current.filter(function (item) { return item !== sampleId })
          : current.concat(sampleId)
        patch({ samples: Object.assign({}, draft.samples || {}, {
          [role]: ids,
        }) })
      }

      function previewSample(sampleId) {
        setBusy('sample')
        prepRpc(sessionId, 'read', { kind: 'sample', id: sampleId })
          .then(function (data) { setSamplePreview(data) })
          .catch(fail).finally(function () { setBusy('') })
      }

      function computeEffective() {
        const requestDraft = draftForRequest()
        if (!requestDraft) return
        setBusy('effective')
        prepRpc(sessionId, 'effective', { draft: requestDraft }).then(function (data) {
          setEffective(data)
          if (!data.ok) say('bad', '生效值有错误')
        }).catch(fail).finally(function () { setBusy('') })
      }

      function checkMaterials() {
        const requestDraft = draftForRequest()
        if (!requestDraft) return
        setBusy('materials')
        prepRpc(sessionId, 'materials', { draft: requestDraft }).then(function (data) {
          setMaterials(data)
          if (!data.ok) say('bad', (data.error && data.error.message) || '材料检查失败')
        }).catch(fail).finally(function () { setBusy('') })
      }

      function loadProtocol() {
        const requestDraft = draftForRequest()
        if (!requestDraft) return
        setBusy('protocol')
        prepRpc(sessionId, 'protocol', { draft: requestDraft }).then(function (data) {
          setProtocol(data)
        }).catch(fail).finally(function () { setBusy('') })
      }

      function generate() {
        const requestDraft = draftForRequest()
        if (!requestDraft) return
        setBusy('generate')
        prepRpc(sessionId, 'generate', { draft: requestDraft }).then(function (data) {
          if (!data.ok) {
            say('bad', (data.errors || []).join('；') || (data.error && data.error.message)
              || '生成失败')
            return
          }
          setGenerated(data)
          prepRpc(sessionId, 'preps').then(function (listed) {
            if (listed && listed.ok) setPreps(listed.preps || [])
          }).catch(function () {})
          say('ok', '已生成实验配置包：' + String(data.dir))
        }).catch(fail).finally(function () { setBusy('') })
      }

      function renderAlgorithm() {
        const current = loops.find(function (loop) { return loop.id === draft.loop })
        const canControl = Boolean(current && current.kind === 'search')
        const target = boot.targets.find(function (item) { return item.id === draft.target })
        const region = boot.regions.find(function (item) { return item.id === draft.component })
        const algorithmValue = isPolicy ? 'policy:' + String(draft.policyId || '') : draft.loop
        const algorithmSelect = h('label', { class: 'rsi-field' },
          h('span', null, '算法'),
          h('select', {
            class: 'rsi-select', value: algorithmValue,
            onChange: function (event) { setAlgorithm(event.target.value) },
          },
          h('optgroup', { label: '搜索循环' },
            h('option', { value: '' }, '（先选循环）'),
            loops.map(function (item) {
              return h('option', { key: item.id, value: item.id },
                item.id + ' · ' + prepWord(PREP_LOOP_KIND_LABEL, item.kind)
                + ' · ' + item.version)
            })),
          policies.length ? h('optgroup', { label: '非原生策略' },
            policies.map(function (item) {
              return h('option', { key: 'policy:' + item.id, value: 'policy:' + item.id },
                item.label + '（独立命令）')
            })) : null),
        )
        if (isPolicy) {
          return h('div', null, algorithmSelect,
            h(AlgorithmHelp, { id: draft.policyId, compare: true }),
            currentPolicy ? h('p', { class: 'rsi-hint' },
              String(currentPolicy.description)) : null,
            h('p', { class: 'rsi-hint' },
              '非原生策略不生成 ExperimentSpec，也不使用 Seed/样本角色；场景文件自带 candidate 与评分。'),
            h('label', { class: 'rsi-field' },
              h('span', null, '场景文件路径（JSON / YAML，可多个，每行一个）'),
              h('textarea', {
                class: 'rsi-textarea rsi-textarea-sm', value: (draft.scenarioPaths || [draft.scenarioPath || '']).join('\n'),
                placeholder: 'examples/scene-a.json\nexamples/scene-b.yaml',
                onChange: function (event) { const paths = event.target.value.split('\n'); patch({ scenarioPaths: paths, scenarioPath: paths[0] || '' }) },
              }),
            ),
            scenarioFiles.length ? h('details', { class: 'rsi-fold', open: true }, h('summary', null, '选择已有场景文件'),
              scenarioFiles.map(function (file) {
                const selected = draft.scenarioPaths || (draft.scenarioPath ? [draft.scenarioPath] : [])
                return h('label', { key: file.path, class: 'rsi-field' }, h('span', null,
                  h('input', { type: 'checkbox', checked: selected.indexOf(file.path) >= 0, onChange: function () {
                    const paths = selected.indexOf(file.path) >= 0 ? selected.filter(function (path) { return path !== file.path }) : selected.concat(file.path)
                    patch({ scenarioPaths: paths, scenarioPath: paths[0] || '' })
                  } }), file.path + ' · ' + file.candidates + ' 个方案'))
              })) : null,
            h('p', { class: 'rsi-hint' }, '多个场景会分别冻结、运行和保存结果；不会把不同场景的分数混成一个总分。'),
            h('label', { class: 'rsi-field' },
              h('span', null, '实验名'),
              h('input', {
                class: 'rsi-input', value: draft.experimentName,
                placeholder: '留空则按草稿摘要生成 id',
                onChange: function (event) { patch({ experimentName: event.target.value }) },
              }),
            ),
            h('label', { class: 'rsi-field' },
              h('span', null, '实验目标（可以不填）'),
              h('textarea', {
                class: 'rsi-textarea rsi-textarea-sm', value: draft.goal,
                placeholder: '会写进任务卡',
                onChange: function (event) { patch({ goal: event.target.value }) },
              }),
              h('small', { class: 'rsi-hint' }, '留空时，Agent 会依据区域、初始版本、样本和评分机制开展优化，方向会比较宽。'),
            ),
            h('label', { class: 'rsi-field' },
              h('span', null, '用户补充规则（一行一条）'),
              h('textarea', {
                class: 'rsi-textarea rsi-textarea-sm',
                value: (draft.userRules || []).join('\n'),
                onChange: function (event) {
                  patch({ userRules: event.target.value.split('\n')
                    .map(function (item) { return item.trim() })
                    .filter(Boolean) })
                },
              }),
            ),
          )
        }
        return h('div', null,
          h('label', { class: 'rsi-field' }, h('span', null, '这次要达到什么'),
            h('select', { class: 'rsi-select', value: draft.goalPreset === 'custom' ? '' : (draft.goalPreset || ''), onChange: function (event) {
              patch({ goalPreset: event.target.value, control: Boolean(event.target.value) })
            } }, h('option', { value: '' }, '自定义探索（暂不判断是否采纳）'),
              h('option', { value: 'tokens' }, '省 Token，质量不降'),
              h('option', { value: 'quality' }, '提高诊断正确率'),
              h('option', { value: 'calls' }, '减少工具调用，质量不降'))),
          h('p', { class: 'rsi-hint' }, draft.goalPreset === 'quality'
            ? '以诊断命中率评估改进；成本上限沿用生效策略，采纳需要独立验证。'
            : draft.goalPreset ? '诊断命中率不下降，主成本至少降低 10%；硬约束继续沿用策略。'
              : '探索包仍可执行；尚未明确评估目标时，不能据此直接采纳。'),
          algorithmSelect,
          h(AlgorithmHelp, { id: draft.loop, compare: true }),
          h('div', { class: 'rsi-two' },
            h('label', { class: 'rsi-field' },
              h('span', null, '改进对象'),
              h('select', {
                class: 'rsi-select', value: draft.target,
                onChange: function (event) { setTarget(event.target.value) },
              }, boot.targets.map(function (item) {
                return h('option', { key: item.id, value: item.id }, ({skill: '诊断说明与流程', knowledge: '知识条目', harness: 'Agent 运行环境', tooling: '分析工具'})[item.id] || item.id)
              })),
            ),
            h('label', { class: 'rsi-field' },
              h('span', null, '修改范围'),
              h('select', {
                class: 'rsi-select', value: draft.component,
                onChange: function (event) { patch({ component: event.target.value }) },
              }, h('option', { value: '' }, '（先选区域）'),
                regions.map(function (item) {
                  return h('option', { key: item.id, value: item.id }, REGION_NAMES[item.id] || item.description || item.id)
                })),
            ),
          ),
          target ? h('details', { class: 'rsi-fold' }, h('summary', null, '修改范围与执行限制'), h('p', { class: 'rsi-hint' },
            String(target.description || '') + ' · 评测面 '
            + String(target.evalLabel || target.evalProfile)
            + (target.evalReady ? '（已实现）' : '（未实现，标 exploratory）')
            + ' · 审批档位 ' + String(target.authority))) : null,
          region ? h('details', { class: 'rsi-fold' }, h('summary', null, '查看修改范围原始说明'),
            h('p', { class: 'rsi-hint' }, String(region.description || ''))) : null,
          h('label', { class: 'rsi-field' },
            h('span', null, '参数模板（可选）'),
            h('select', {
              class: 'rsi-select', value: draft.recipe,
              onChange: function (event) {
                setConfigRecipe(event.target.value)
                patch({ recipe: event.target.value })
              },
            }, h('option', { value: '' }, '（沿用算法默认参数）'),
              recipes.map(function (item) {
                return h('option', { key: item.id, value: item.id },
                  ({ 'gepa-default': 'GEPA 默认模板', 'reapo-default': 'ReAPO 默认模板', 'skillopt-fast': 'SkillOpt 快速模板' })[item.id] || item.id)
              })),
          ),
          current ? h('details', { class: 'rsi-fold' }, h('summary', null, '查看样本角色与默认算法参数'), h('p', { class: 'rsi-hint' },
            '需要的样本角色：' + (current.roles || []).join('、')
            + ' · 默认参数：' + JSON.stringify(current.params || {}))) : null,
          h('div', { class: 'rsi-two' },
            h('label', { class: 'rsi-field' },
              h('span', null, '实验名'),
              h('input', {
                class: 'rsi-input', value: draft.experimentName,
                placeholder: '留空则按草稿摘要生成 id',
                onChange: function (event) { patch({ experimentName: event.target.value }) },
              }),
            ),
            h('label', { class: 'rsi-field' },
              h('span', null, '评估样本用途'),
              h('select', {
                class: 'rsi-select', value: draft.evalRole,
                onChange: function (event) { patch({ evalRole: event.target.value }) },
              }, h('option', { value: '' }, '（自动选择评估或开发样本）'),
                roles.filter(function (role) {
                  return role === 'dev' || role === 'eval'
                }).map(function (role) {
                  return h('option', { key: role, value: role }, ({eval: '评估样本', dev: '开发样本', train: '训练样本', audit: '审计样本'})[role] || role)
                })),
            ),
          ),
          h('label', { class: 'rsi-field' },
            h('span', null, '实验目标（可以不填）'),
            h('textarea', {
              class: 'rsi-textarea rsi-textarea-sm', value: draft.goal,
              placeholder: '这次实验要验证什么；会写进 AGENT-TASK.md',
              onChange: function (event) { patch({ goal: event.target.value }) },
            }),
            h('small', { class: 'rsi-hint' }, '留空时，Agent 会依据区域、初始版本、样本和评分机制开展优化，方向会比较宽。'),
          ),
          h('label', { class: 'rsi-field' },
            h('span', null, '用户补充规则（一行一条）'),
            h('textarea', {
              class: 'rsi-textarea rsi-textarea-sm',
              value: (draft.userRules || []).join('\n'),
              placeholder: '执行者必须遵守的补充要求',
              onChange: function (event) {
                patch({ userRules: event.target.value.split('\n')
                  .map(function (item) { return item.trim() })
                  .filter(Boolean) })
              },
            }),
          ),
          h('label', { class: 'rsi-check' },
            h('input', {
              type: 'checkbox', checked: Boolean(draft.control && canControl),
              disabled: !canControl,
              onChange: function (event) { patch({ control: event.target.checked }) },
            }),
            '同时运行未改动的基线方案'
            + (canControl ? '' : '（只有搜索循环可用）'),
          ),
        )
      }

      function renderConfig() {
        if (isPolicy) {
          return h('p', { class: 'rsi-hint' },
            '非原生策略没有 recipe/ExperimentSpec 配置；策略参数写在场景文件的 alphaevolve 段。')
        }
        const tabs = [
          ['global', '全局默认设置'], ['recipe', '算法默认设置'],
          ['override', '仅本次调整'], ['effective', '本次实际参数'],
        ]
        return h('div', null,
          h('button', { class: 'rsi-btn rsi-btn-primary', type: 'button', onClick: function () { setStep('seed') } }, '沿用默认继续'),
          h('details', { class: 'rsi-fold' }, h('summary', null, '高级设置：本次调整、全局配置和算法模板'),
          h('div', { class: 'rsi-prep-tabs' }, tabs.map(function (item) {
            return h('button', {
              key: item[0], type: 'button', class: 'rsi-tab',
              'aria-selected': configTab === item[0] ? 'true' : 'false',
              onClick: function () {
                setConfigTab(item[0])
                setConfigResult(null)
                setConfigMeta(null)
                setConfigText('')
              },
            }, item[1])
          }))),
          configTab === 'global' || configTab === 'recipe' ? h('div', null,
            configTab === 'recipe' ? h('label', { class: 'rsi-field' },
              h('span', null, '参数模板文件'),
              h('select', {
                class: 'rsi-select', value: configRecipe,
                onChange: function (event) {
                  setConfigRecipe(event.target.value)
                  setConfigResult(null)
                },
              }, boot.recipes.map(function (item) {
                return h('option', { key: item.id, value: item.id },
                  item.id + ' · ' + String(item.loop || ''))
              })),
            ) : h('p', { class: 'rsi-hint' },
              '文件：' + String((boot.config || {}).path || 'sleuth.config.yaml')
              + (configMeta ? ' · sha ' + String(configMeta.sha256).slice(0, 12) + '…' : '')),
            h('div', { class: 'rsi-actions' },
              h('button', {
                class: 'rsi-btn', type: 'button', disabled: busy !== '',
                onClick: function () { loadConfig(configTab, configRecipe) },
              }, '重新读取（放弃未保存修改）'),
              h('button', {
                class: 'rsi-btn', type: 'button', disabled: busy !== '' || !configMeta,
                onClick: validateConfig,
              }, '校验'),
              h('button', {
                class: 'rsi-btn rsi-btn-primary', type: 'button', disabled: busy !== '' || !configMeta,
                onClick: saveConfig,
              }, '保存'),
            ),
            h('div', { class: 'rsi-actions' },
              h('button', { type: 'button', class: 'rsi-btn', disabled: busy !== '' || !configMeta, onClick: function () { switchConfigFormat('form') } }, '字段表单'),
              h('button', { type: 'button', class: 'rsi-btn', disabled: busy !== '' || !configMeta, onClick: function () { switchConfigFormat('yaml') } }, 'YAML 原文')),
            !configMeta ? h('p', { role: 'status' }, '正在自动读取配置…') : null,
            configMeta && configFormat === 'form' ? h('div', null,
              h('p', { class: 'rsi-hint' }, '表单按 YAML 字段生成。保存后会重新排版，原注释不保留；需要保留注释时请使用 YAML 原文。'),
              h(ConfigFields, { value: configDocument, onChange: function (document) { setConfigDocument(document); setConfigFormEdited(true); cacheConfig({ document: document, formEdited: true }) } })) : null,
            configFormat === 'yaml' ? h('textarea', {
              class: 'rsi-textarea', value: configText, spellCheck: false,
              onChange: function (event) { setConfigText(event.target.value); cacheConfig({ text: event.target.value }) },
            }) : null,
            configResult ? h('div', { class: 'rsi-prep-result' },
              (configResult.errors || []).map(function (item, index) {
                return h('p', { key: 'e' + index, class: 'rsi-bad' }, String(item))
              }),
              (configResult.warnings || []).map(function (item, index) {
                return h('p', { key: 'w' + index, class: 'rsi-warn' }, String(item))
              }),
              configResult.ok ? h('p', { class: 'rsi-good' },
                '校验通过' + (configResult.saved ? ' · 已保存 ' + configResult.saved : '')) : null,
            ) : null,
            configTab === 'global'
              ? h('p', { class: 'rsi-hint' }, '保存会写 sleuth.config.yaml；先校验，冲突时要求刷新。')
              : h('p', { class: 'rsi-hint' }, '保存只允许已存在的 recipe 文件；新 recipe 走仓库 PR。'),
          ) : null,
          configTab === 'override' ? h('div', null,
            h('p', { class: 'rsi-text' }, '这些调整只用于本次实验；同名设置会替代默认值，不会改动全局或算法配置文件。'),
            h('h4', null, '算法参数'),
            h(ExperimentSettings, { text: overrideText, defaults: (effective && effective.params) || ((boot.loops.find(function (loop) { return loop.id === draft.loop }) || {}).params || {}),
              onChange: function (next) { setOverrideText(JSON.stringify(next, null, 2)); patchOverride({ params: next }) } }),
            h('h4', null, '运行预算'),
            h(ExperimentSettings, { text: overrideBudget, defaults: (effective && effective.budget) || {},
              onChange: function (next) { setOverrideBudget(JSON.stringify(next, null, 2)); patchOverride({ budget: next }) } }),
            h('details', { class: 'rsi-fold' }, h('summary', null, '高级：直接编辑参数 JSON'),
            h('div', { class: 'rsi-two' },
              h('label', { class: 'rsi-field' },
                h('span', null, '本次算法参数（JSON）'),
                h('textarea', {
                  class: 'rsi-textarea rsi-textarea-sm', value: overrideText,
                  onChange: function (event) { setOverrideText(event.target.value) },
                }),
              ),
              h('label', { class: 'rsi-field' },
                h('span', null, '本次预算（JSON）'),
                h('textarea', {
                  class: 'rsi-textarea rsi-textarea-sm', value: overrideBudget,
                  onChange: function (event) { setOverrideBudget(event.target.value) },
                }),
              ),
            )),
            h('label', { class: 'rsi-field' },
              h('span', null, '随机种子'),
              h('input', {
                class: 'rsi-input', type: 'number', value: overrideSeed,
                onChange: function (event) { setOverrideSeed(Number(event.target.value) || 0) },
              }),
            ),
            h('div', { class: 'rsi-actions' },
              h('button', { class: 'rsi-btn', type: 'button', onClick: applyOverride },
                '应用到草稿'),
            ),
            h('p', { class: 'rsi-hint' },
              '覆盖值只影响生成时写进 ExperimentSpec 的 params/budget/seed；不改全局配置。'),
          ) : null,
          configTab === 'effective' ? h('div', null,
            h('p', { class: 'rsi-text' }, '这里显示合并默认设置和本次调整后，实验真正会使用的参数，以及每项设置来自哪里。'),
            h('div', { class: 'rsi-actions' },
              h('button', { class: 'rsi-btn', type: 'button', disabled: busy !== '',
                            onClick: computeEffective }, '刷新本次实际参数'),
            ),
            h(PrepEffective, { effective: effective }),
          ) : null,
        )
      }

      function renderSeed() {
        if (isPolicy) {
          return h('p', { class: 'rsi-hint' },
            '非原生策略的 candidate 由场景文件提供，不需要 Seed；准备页不生成 seed 文本。')
        }
        const seed = draft.seed || {}
        return h('div', null,
          h('div', { class: 'rsi-prep-tabs' },
            h('button', {
              type: 'button', class: 'rsi-tab',
              'aria-selected': seedMode === 'file' ? 'true' : 'false',
              onClick: function () { setSeedMode('file') },
            }, '从文件'),
            h('button', {
              type: 'button', class: 'rsi-tab',
              'aria-selected': seedMode === 'inline' ? 'true' : 'false',
              onClick: function () { setSeedInline(String((draft.seed || {}).text || seedInline)); setSeedMode('inline') },
            }, '粘贴或编辑文本'),
          ),
          seedMode === 'file' ? h('div', null,
            h('div', { class: 'rsi-actions' },
              h('button', { class: 'rsi-btn', type: 'button', disabled: busy !== '',
                            onClick: loadSeedFiles }, '刷新可用文件'),
            ),
            h('label', { class: 'rsi-field' },
              h('span', null, '文件'),
              h('select', {
                class: 'rsi-select', value: seedFile,
                onChange: function (event) { readSeed(event.target.value) },
              }, h('option', { value: '' }, '（选一个文件）'),
                seedFiles.map(function (item) {
                  return h('option', { key: item.path, value: item.path },
                    item.path + ' · ' + String(item.bytes || 0) + ' 字节' + (item.allowed ? '' : ' · 不在允许改动面'))
                })),
            ),
            seedPreview ? h('div', null,
              h('p', { class: 'rsi-hint' },
                String(seedPreview.path) + ' · ' + String(seedPreview.lines)
                + ' 行 · ' + String(seedPreview.bytes) + ' 字节'
                + (seedPreview.allowed ? '' : ' · ' + String(seedPreview.why || ''))),
              h('textarea', {
                class: 'rsi-textarea rsi-textarea-preview', readOnly: true,
                value: String(seedPreview.text || ''),
              }),
              h('div', { class: 'rsi-two' },
                h('label', { class: 'rsi-field' },
                  h('span', null, '起始行'),
                  h('input', {
                    class: 'rsi-input', type: 'number', min: 1, value: seedStart,
                    onChange: function (event) { setSeedStart(Number(event.target.value) || 1) },
                  }),
                ),
                h('label', { class: 'rsi-field' },
                  h('span', null, '结束行'),
                  h('input', {
                    class: 'rsi-input', type: 'number', min: 1, value: seedEnd,
                    onChange: function (event) { setSeedEnd(Number(event.target.value) || 0) },
                  }),
                ),
              ),
              h('div', { class: 'rsi-actions' },
                h('button', { class: 'rsi-btn rsi-btn-primary', type: 'button',
                              disabled: busy !== '', onClick: sliceSeed },
                  '截取并使用'),
              ),
            ) : null,
          ) : h('div', null,
            h('textarea', {
              class: 'rsi-textarea', value: seedInline,
              placeholder: '粘贴初始 candidate 文本',
              onChange: function (event) { setSeedInline(event.target.value) },
            }),
            h('div', { class: 'rsi-actions' },
              h('button', { class: 'rsi-btn rsi-btn-primary', type: 'button',
                            onClick: useInlineSeed }, '使用这段文本'),
            ),
          ),
          h('p', { class: 'rsi-hint' },
            seed.text
              ? '当前初始版本：' + String(seed.text.length) + ' 字符 · '
                + String(seed.sha256 || '').slice(0, 12) + '…'
                + (seed.path ? ' · ' + seed.path : '')
              : '还没有选初始版本；GEPA 必须有初始 candidate 文本。'),
        )
      }

      function renderSamples() {
        if (isPolicy) {
          return h('p', { class: 'rsi-hint' },
            '非原生策略的场景文件自带 candidate 与评分，不需要在样本库里绑定 train/dev/eval。')
        }
        const activeRole = activeSampleRole()
        return h('div', null,
          h('div', { class: 'rsi-prep-tabs' }, roles.map(function (role) {
            return h('button', {
              key: role, type: 'button', class: 'rsi-tab',
              'aria-selected': activeRole === role ? 'true' : 'false',
              onClick: function () { setSampleRole(role) },
            }, (({eval: '评估样本', dev: '开发样本', train: '训练样本', audit: '审计样本'})[role] || role) + ' ' + String(selectedCount(role)))
          })),
          h('table', { class: 'rsi-table rsi-prep-table' },
            h('thead', null, h('tr', null,
              h('th', { scope: 'col' }, '样本库'),
              h('th', { scope: 'col' }, '路径'),
              h('th', { scope: 'col' }, '条数'),
            )),
            h('tbody', null, (boot.sampleSources || []).map(function (item) {
              return h('tr', { key: item.id },
                h('td', null, String(item.label)),
                h('td', null, String(item.path)),
                h('td', null, String(item.count)),
              )
            })),
          ),
          h('div', { class: 'rsi-two' },
            h('label', { class: 'rsi-field' },
              h('span', null, '搜索样本'),
              h('input', {
                class: 'rsi-input', value: sampleQuery,
                onChange: function (event) { setSampleQuery(event.target.value) },
              }),
            ),
            h('p', { class: 'rsi-hint' },
              '其他来源（交互记录、case、ixn）先经 evolve sample 导入 SampleStore，不能直接当实验样本。'),
          ),
          h(PrepSamples, {
            samples: boot.samples || [], role: activeRole, selected: draft.samples,
            query: sampleQuery, onToggle: toggleSample, onPreview: previewSample,
          }),
          samplePreview && samplePreview.ok ? h('div', { class: 'rsi-prep-block' },
            h('h4', { class: 'rsi-h4' },
              '样本 ' + String(samplePreview.sample.id) + ' 预览'),
            h('p', { class: 'rsi-hint' },
              String(samplePreview.sample.purpose)
              + ' · ' + String(samplePreview.sample.objectType)
              + ' · 有标准答案：' + (samplePreview.sample.hasGroundTruth ? '是' : '否')),
            h('pre', { class: 'rsi-pre rsi-pre-sm' },
              JSON.stringify(samplePreview.sample.input, null, 2)),
          ) : null,
        )
      }

      function renderCheck() {
        if (isPolicy) {
          return h('div', null,
            h('div', { class: 'rsi-actions' },
              h('button', { class: 'rsi-btn rsi-btn-primary', type: 'button',
                            disabled: busy !== '', onClick: generate },
                '生成运行任务卡'),
            ),
            h('label', { class: 'rsi-check' },
              h('input', {
                type: 'checkbox', checked: Boolean(draft.overwrite),
                onChange: function (event) { patch({ overwrite: event.target.checked }) },
              }),
              '覆盖同名实验配置包',
            ),
            generated ? h('div', { class: 'rsi-prep-block' },
              h('h4', { class: 'rsi-h4' }, '已生成运行任务卡'),
              generated.scenarios ? h('table', { class: 'rsi-table' },
                h('thead', null, h('tr', null, h('th', null, '场景文件'), h('th', null, '独立实验包'))),
                h('tbody', null, generated.scenarios.map(function (item) { return h('tr', { key: item.id }, h('td', null, item.sourcePath), h('td', null, item.id)) }))) : null,
              h('p', { class: 'rsi-hint' }, String(generated.dir || '')),
              h('ul', { class: 'rsi-list-plain' },
                Object.keys(generated.files || {}).map(function (key) {
                  const path = String(generated.files[key])
                  return h('li', { key: key }, path.split('/').pop())
                })),
              h('h4', { class: 'rsi-h4' }, '执行指令'),
              h(ExecInstruction, {
                dir: generated.absolute || generated.dir, task: generated.task,
                root: boot.root,
              }),
            ) : null,
          )
        }
        return h('div', null,
          h('div', { class: 'rsi-actions' },
            h('button', { class: 'rsi-btn', type: 'button', disabled: busy !== '',
                          onClick: checkMaterials }, '重新检查材料'),
            h('button', { class: 'rsi-btn', type: 'button', disabled: busy !== '',
                          onClick: loadProtocol }, '重新读取通过条件'),
            h('button', { class: 'rsi-btn rsi-btn-primary', type: 'button',
                          disabled: busy !== '', onClick: generate },
              ['tokens', 'quality', 'calls'].indexOf(draft.goalPreset) < 0 || (materials && ((materials.summary || {}).blocked || ((((materials.summary || {}).counts || {}).confirm) && !draft.confirmMaterials)))
                ? '仍要生成（标记为探索）' : '生成实验配置包'),
          ),
          h('label', { class: 'rsi-check' },
            h('input', {
              type: 'checkbox', checked: Boolean(draft.overwrite),
              onChange: function (event) { patch({ overwrite: event.target.checked }) },
            }),
            '覆盖同名实验配置包',
          ),
          materials && (((materials.summary || {}).counts || {}).confirm) ? h('label', { class: 'rsi-check' },
            h('input', { type: 'checkbox', checked: Boolean(draft.confirmMaterials), onChange: function (event) { patch({ confirmMaterials: event.target.checked }) } }),
            '已逐项确认下列人工项，包括样本用途与 Agent 执行能力；这不代表实验已验证') : null,
          h('div', { class: 'rsi-two' },
            h('div', null,
              h('h4', { class: 'rsi-h4' }, '材料状态'),
              h(PrepMaterials, { materials: materials })),
            h('div', null,
              h('h4', { class: 'rsi-h4' }, '实验约束'),
              h(PrepProtocol, { protocol: protocol })),
          ),
          generated ? h('div', { class: 'rsi-prep-block' },
            h('h4', { class: 'rsi-h4' }, '已生成实验配置包'),
            h('p', { class: 'rsi-hint' }, (generated.manifest || {}).exploratory ? '探索包：不能据此直接采纳，需要补齐评估条件并独立验证。' : '已准备验证；是否采纳以独立评估结果为准。'),
            h('p', { class: 'rsi-hint' },
              String(generated.dir) + ' · 材料：'
              + String((generated.materials || {}).verdict || '')),
            h('ul', { class: 'rsi-list-plain' },
              Object.keys(generated.files || {}).map(function (key) {
                const path = String(generated.files[key])
                return h('li', { key: key }, path.split('/').pop())
              })),
            h('h4', { class: 'rsi-h4' }, '执行指令'),
            h(ExecInstruction, {
              dir: generated.absolute || generated.dir, task: generated.task,
              root: boot.root,
            }),
          ) : null,
        )
      }

      const bodyByStep = {
        algorithm: renderAlgorithm,
        config: renderConfig,
        seed: renderSeed,
        samples: renderSamples,
        check: renderCheck,
      }
      const currentStep = PREP_STEPS.find(function (item) { return item[0] === step })
        || PREP_STEPS[0]

      return h('div', { class: 'rsi-prep' },
        h('div', { class: 'rsi-prep-head' },
          h('div', null,
            h('h2', { class: 'rsi-h2' }, '实验准备'),
            h('p', { class: 'rsi-meta' },
              '检出 ' + String(boot.root) + ' · 起始提交 ' + String(boot.head || 'unknown')
              + ' · 配置 ' + String((boot.config || {}).path || '')),
          ),
          h('div', { class: 'rsi-actions' },
            h('button', {
              class: 'rsi-btn', type: 'button',
              onClick: function () { setPrepOpen(!prepOpen) },
            }, '从实验配置包恢复'),
          ),
        ),
        prepOpen ? h('div', { class: 'rsi-prep-block' },
          h('div', { class: 'rsi-two' },
            h('label', { class: 'rsi-field' },
              h('span', null, '最近 10 个实验配置包'),
              h('select', {
                class: 'rsi-select', value: prepChoice,
                onChange: function (event) { setPrepChoice(event.target.value) },
              }, h('option', { value: '' }, '（先选实验配置包）'),
                preps.slice(0, 10).map(function (item) {
                  return h('option', { key: item.id, value: item.id },
                    item.id + ' · ' + String(item.kind) + ' · ' + formatAt(item.createdAt))
                })),
            ),
            h('div', { class: 'rsi-actions' },
              h('button', {
                class: 'rsi-btn rsi-btn-primary', type: 'button',
                disabled: !prepChoice || prepBusy !== '',
                onClick: function () { applyPrep(prepChoice) },
              }, '应用'),
            ),
          ),
          prepError ? h('p', { class: 'rsi-warn' }, prepError) : null,
          !preps.length ? h('p', { class: 'rsi-hint' }, '还没有本地实验配置包。') : null,
        ) : null,
        h('p', { class: 'rsi-scope' },
          '准备页只改当前检出的工作树文件：sleuth.config.yaml、既有 recipe 与运行时实验配置包；不提交、不推送，也不调用模型。'),
        (boot.warnings || []).length ? h('ul', { class: 'rsi-list-plain rsi-warn' },
          boot.warnings.map(function (item, index) {
            return h('li', { key: 'w' + index }, String(item))
          })) : null,
        notice ? h('p', { class: 'rsi-notice ' + String(notice.kind || '') }, notice.text) : null,
        draft && draft.attribution ? h('p', { class: 'rsi-notice ok' },
          '目标区域来自归因结果 ' + String(draft.attribution.id || '').slice(0, 8)
            + '；生成实验配置包时会校验该归因仍推荐 ' + String(draft.component || '') + '，并把归因材料写进 manifest。',
          h('button', { type: 'button', class: 'rsi-btn', onClick: function () { patch({ attribution: null }) } },
            '解除关联')) : null,
        h('div', { class: 'rsi-actions' },
          h('button', { type: 'button', class: 'rsi-btn', disabled: !draft,
            title: '丢弃当前未生成的草稿，回到默认配置；可以恢复',
            onClick: function () {
              setReplaced({ draft: draft, label: '空白草稿' })
              const fresh = prepDefaultDraft(boot)
              setGenerated(null)
              setDraft(fresh)
              setStorageOk(savePrepDraft(fresh, boot && boot.root))
            } }, '从空白开始')),
        draft && draft.parentCandidate ? h('p', { class: 'rsi-notice ok' },
          '初始版本来自实验 ' + String(draft.parentCandidate.experimentId || '') + ' 的候选 '
            + String(draft.parentCandidate.arm || '') + '/' + String(draft.parentCandidate.candidateId || '')
            + '（摘要 ' + String(draft.parentCandidate.textDigest || '').slice(0, 12)
            + '）。生成时会重读候选并校验摘要，原实验记录不变；新实验 manifest 记录这条派生关系。') : null,
        replaced ? h('p', { class: 'rsi-notice' },
          '已用' + replaced.label + '替换之前未生成的草稿。',
          h('button', { type: 'button', class: 'rsi-btn', onClick: function () {
            setDraft(replaced.draft)
            savePrepDraft(replaced.draft, boot && boot.root)
            setReplaced(null)
          } }, '恢复之前的草稿')) : null,
        !storageOk ? h('p', { class: 'rsi-notice bad' },
          '这个宿主不允许本地存储，草稿只保留在当前页面；离开前请先生成实验配置包。') : null,
        h('nav', { class: 'rsi-steps', 'aria-label': '实验准备步骤' },
          PREP_STEPS.map(function (item) {
            return h('button', {
              key: item[0], type: 'button', class: 'rsi-step-btn',
              'aria-pressed': step === item[0] ? 'true' : 'false',
              onClick: function () { setStep(item[0]) },
            },
            h('span', { class: 'rsi-step-label' }, item[1]),
            h('span', { class: 'rsi-step-desc' }, item[2]))
          })),
        h('p', { class: 'rsi-hint' }, currentStep[2]),
        h('section', { class: 'rsi-card rsi-prep-card' }, bodyByStep[step]()),
        h('div', { class: 'rsi-actions' },
          PREP_STEPS.findIndex(function (item) { return item[0] === step }) > 0 ? h('button', {
            class: 'rsi-btn', onClick: function () { setStep(PREP_STEPS[PREP_STEPS.findIndex(function (item) { return item[0] === step }) - 1][0]) }
          }, '上一步') : null,
          step !== 'check' ? h('button', { class: 'rsi-btn rsi-btn-primary', onClick: function () {
            setStep(PREP_STEPS[PREP_STEPS.findIndex(function (item) { return item[0] === step }) + 1][0])
          } }, '下一步') : null),
      )
    }

    // ---- 整页 ------------------------------------------------------------------

    function ProposalDetail(props) {
      const proposal = props.proposal || {}
      const linked = props.experiments || []
      const problem = linked.map(function (item) { return item.problem }).find(Boolean) || ''
      return h('div', null,
        h('div', { class: 'rsi-exp-head' },
          h('div', null,
            h('h2', { class: 'rsi-h2' }, String(proposal.title || '改动方案')),
            h('p', { class: 'rsi-meta' }, '提案编号 ' + String(proposal.proposalId || '—')
              + (proposal.component ? ' · ' + String(proposal.component) : '')),
          ),
          h('div', { class: 'rsi-verdict' }, '只读提案'),
        ),
        problem ? h('p', { class: 'rsi-problem-line' }, '要解决的问题：' + String(problem)) : null,
        h('p', { class: 'rsi-scope' },
          '提案 = 一条待验证的改动；实验 = 把提案放到真实样本上跑一次 baseline。'),
        h(ProposalPanel, { proposal: proposal }),
        h('div', { class: 'rsi-card' },
          h('h3', { class: 'rsi-h3' }, '关联实验'),
          linked.length ? h('div', { class: 'rsi-link-list' }, linked.map(function (item) {
            return h('button', {
              key: item.eventId, class: 'rsi-link-row', type: 'button',
              onClick: function () { props.onOpen(item.eventId) },
            },
            h('span', { class: 'rsi-link-title' }, String(item.title || item.problem || '未命名实验')),
            h('span', { class: 'rsi-link-meta' }, decisionLabel(item.decision)
              + ' · ' + formatAt(item.at)),
            )
          })) : h('p', { class: 'rsi-hint' }, '这条提案还没有关联实验。'),
        ),
      )
    }

    // ---- 运行记录与工作台 ------------------------------------------------------

    // ---- 工作台：开始页、归因、可信度、指标说明、演进过程、改动摘要、配对统计 --------------

    // 开始页按实验人员的问题组织入口，而不是按底层阶段。每个入口落到一个视图。
    const SCENARIOS = [
      { id: 'attribution', mode: 'attribution', title: '我有 Trace，想知道哪里值得改',
        body: '选诊断 Trace，读已记录的归因或交给 Agent 归因，得到推荐修改的区域与证据。' },
      { id: 'direct', mode: 'prepare', title: '我已经知道要改什么',
        body: '跳过归因，直接选目标区域、算法、初始版本与样本，生成实验配置包。' },
      { id: 'materials', mode: 'resources', title: '找合适的实验材料',
        body: '浏览样本、算法与历史实验配置包；预览样本内容和用途。' },
      { id: 'running', mode: 'records', filter: 'trial', title: '看实验过程中发生了什么',
        body: '每条算法试跑的候选演进、选择依据、额外评估与停止原因。' },
      { id: 'proposal', mode: 'records', filter: 'validation', title: '看每个 Proposal 改了什么',
        body: '先看一句话摘要、改动位置、原因与评估结论，再按需展开完整 Diff。' },
      { id: 'compare', mode: 'compare', title: '比较不同实验',
        body: '条件差异、核心指标、逐样本结果，以及能否做显著性判断。' },
      { id: 'continue', mode: 'validation', title: '从历史版本继续',
        body: '从算法试跑里选一个候选：验证它，或把它作为新实验的初始版本继续优化。' },
    ]

    function HomePanel(props) {
      const records = props.records || []
      const preps = (props.preps || []).filter(function (item) { return !item.broken && item.status === 'new' })
      const trials = records.filter(function (row) { return row.kind === 'trial' && row.item.candidates > 0
        && !records.some(function (other) { return other.kind === 'validation' && other.item.source
          && other.item.source.source_experiment_id === row.item.experimentId
          && other.item.source.source_candidate_id === row.item.bestCandidateId }) })
      const gaps = records.filter(function (row) { return row.kind === 'validation'
        && (row.item.decision === 'insufficient' || (row.item.gaps || []).length) })
      function group(title, rows, empty, render) {
        return h('section', { class: 'rsi-card' }, h('h3', { class: 'rsi-h3' }, title + (rows.length ? ' · ' + rows.length + ' 条' : '')),
          rows.length ? rows.slice(0, 8).map(render) : h('p', { class: 'rsi-hint' }, empty),
          rows.length > 8 ? h('p', { class: 'rsi-hint' }, '显示最近 8 条；完整列表可从对应分区查看。') : null)
      }
      return h('div', { class: 'rsi-home' },
        h('section', { class: 'rsi-card' }, h('h2', null, '用实验验证一次改进是否值得采用'),
          h('p', null, '选择初始版本和材料，交给 Agent 执行，再比较质量与成本。搜索只产生候选，采纳需要独立验证。'),
          h('button', { class: 'rsi-btn rsi-btn-primary', type: 'button', onClick: function () { props.onGo('prepare') } }, '创建第一次实验'),
          h('button', { class: 'rsi-btn', type: 'button', onClick: function () { props.onGo('attribution') } }, '从诊断记录找改进建议')),
        props.prepsError ? h('p', { role: 'alert' }, '准备包列表读取失败：' + props.prepsError) : null,
        group('待执行的准备包', preps, '还没有待执行包。创建实验后可在这里重新打开执行指令。', function (item) {
          return h('button', { key: item.id, class: 'rsi-link-row', onClick: function () { props.onOpenPrep(item.id) } }, item.id + ' · 打开执行指令')
        }),
        group('待验证的候选', trials, '暂无未关联验证的搜索候选。可新建实验产生候选。', function (row) {
          return h('button', { key: row.key, class: 'rsi-link-row', onClick: function () { props.onOpenRecord(row.key) } },
            String(REGION_NAMES[row.item.component] || row.item.title || row.item.experimentId) + ' · ' + formatAt(row.at) + ' · 查看候选并核对独立验证')
        }),
        group('待补证的结果', gaps, '暂无待补证记录。运行后可在实验分区查看结果。', function (row) {
          return h('div', { key: row.key, class: 'rsi-link-row' }, String(row.item.title || row.key) + ' · ' + decisionLabel(row.item.decision),
            h('button', { class: 'rsi-link', onClick: function () { (props.onOpenProposal || props.onOpenRecord)(row.key) } }, '看方案'),
            h('button', { class: 'rsi-link', onClick: function () { props.onGo('compare', null, row.key) } }, '对比并查看缺什么'))
        }),
        h('details', { class: 'rsi-card rsi-fold' }, h('summary', null, '最近的运行'),
          records.slice(0, 4).map(function (row) { return h('button', { key: row.key, class: 'rsi-link-row',
            onClick: function () { props.onOpenRecord(row.key) } }, recordKindLabel(row.kind) + ' · ' + String(row.item.title || row.key)) })))
    }

    const TRUST_LABEL = {
      verified: '现场核过', reported: '工程师说过', inferred: '推断', unknown: '未记录',
      'recorded-evidence': '来自已记录的归因事件', 'agent-inferred': 'Agent 推断，需要人复核',
    }
    const TRUST_TONE = {
      verified: 'ok', reported: 'warn', inferred: 'warn', unknown: 'muted',
      'recorded-evidence': 'ok', 'agent-inferred': 'warn',
    }
    const TRUST_STATE = {
      recorded: ['已记录', 'ok'], partial: ['部分记录', 'warn'],
      missing: ['未记录', 'bad'], na: ['不适用', 'muted'],
    }
    const TRUST_LEVEL = {
      high: ['关键信息齐全', 'ok'], medium: ['部分信息缺失', 'warn'], low: ['关键信息缺失，结论需谨慎', 'bad'],
    }

    function TrustTag(props) {
      const key = String(props.trust || 'unknown')
      return h('span', { class: 'rsi-tag rsi-tag-' + (TRUST_TONE[key] || 'muted') },
        TRUST_LABEL[key] || key)
    }

    // 一次实验的可信度：用了什么材料、基于什么版本、改了什么、结论是什么。只展示记录值。
    function TrustPanel(props) {
      const trust = props.trust
      if (!trust || !Array.isArray(trust.items)) return null
      const level = TRUST_LEVEL[trust.level] || ['未判断', 'muted']
      return h('section', { class: 'rsi-card' },
        h('div', { class: 'rsi-card-head' },
          h('h3', { class: 'rsi-h3' }, '这次实验能信几分'),
          h('span', { class: 'rsi-verdict' }, h(Dot, { tone: level[1] }), level[0])),
        h('div', { class: 'rsi-trust-grid' }, trust.items.map(function (item) {
          const state = TRUST_STATE[item.state] || [item.state, 'muted']
          return h('div', { key: item.key, class: 'rsi-trust-item', title: item.note || '' },
            h('span', { class: 'rsi-k' }, item.label),
            h('span', { class: 'rsi-trust-value' }, item.value === null || item.value === undefined
              ? h('span', { class: 'rsi-missing' }, state[0]) : String(item.value)),
            h('span', { class: 'rsi-hint' }, h(Dot, { tone: state[1] }), ' ', state[0],
              item.note ? ' · ' + item.note : ''))
        })),
        (trust.warnings || []).length ? h('ul', { class: 'rsi-list-plain rsi-warn-list' },
          trust.warnings.map(function (text, index) { return h('li', { key: index }, text) })) : null,
      )
    }

    // 指标说明：是什么 / 怎么算 / 为什么重要 / 如何影响选择。说明来自后端 METRIC_GUIDE。
    function MetricHelp(props) {
      const entry = props.guide && props.guide[props.id]
      if (!entry) return null
      return h('details', { class: 'rsi-metric-help' },
        h('summary', { title: entry.what }, props.label || '这个指标是什么？'),
        h('dl', { class: 'rsi-help-list' },
          h('dt', null, '是什么'), h('dd', null, entry.what),
          h('dt', null, '怎么算'), h('dd', null, entry.how),
          h('dt', null, '为什么重要'), h('dd', null, entry.why),
          h('dt', null, '如何影响选择或评估'), h('dd', null, entry.effect)))
    }

    function evaluationText(evaluation) {
      if (!evaluation) return ''
      const paired = evaluation.paired || {}
      const counts = paired.n !== undefined && paired.n !== null
        ? '（b=' + paired.b + '，c=' + paired.c + '，n=' + paired.n + '）' : ''
      return decisionLabel(evaluation.decision) + counts
    }

    // 一眼看懂改了什么：位置与行数来自 Diff；预期收益与实际评估分两行，不混写。
    function ProposalGlance(props) {
      const change = props.change
      if (!change) return null
      if (change.basis === 'missing') {
        return h('section', { class: 'rsi-glance' },
          h('p', { class: 'rsi-glance-head' }, String(change.description || '改动方案')),
          h('p', { class: 'rsi-hint' }, '这条提案没有记录 Diff，无法核对具体改了什么。'))
      }
      const locations = change.locations || []
      return h('section', { class: 'rsi-glance', 'aria-label': '改动摘要' },
        h('p', { class: 'rsi-glance-head' }, String(change.description || change.headline)),
        h('p', { class: 'rsi-glance-sub' }, String(change.headline)),
        h('dl', { class: 'rsi-glance-rows' },
          h('dt', null, '改了哪里'),
          h('dd', null, h('ul', { class: 'rsi-list-plain' }, locations.map(function (item, index) {
            const where = item.section ? '「' + item.section + '」' : item.line ? '第 ' + item.line + ' 行附近' : ''
            return h('li', { key: index },
              h('code', { class: 'rsi-code' }, String(item.file || '未记录文件')), ' ', where,
              '：+' + item.added + ' / −' + item.removed,
              (item.newSymbols || []).length ? h('span', { class: 'rsi-hint' },
                ' · 新增 ' + item.newSymbols.join('、')) : null)
          }).concat(change.moreLocations ? [h('li', { key: 'more', class: 'rsi-hint' },
            '还有 ' + change.moreLocations + ' 处，见完整 Diff')] : []))),
          (change.why || []).length ? h('dt', { title: '提案记录的证据引用' }, '依据') : null,
          (change.why || []).length ? h('dd', null, change.why.join('；')) : null,
          h('dt', null, '预期收益'),
          h('dd', null, change.expected ? String(change.expected) : h('span', { class: 'rsi-missing' }, '未记录'),
            h('span', { class: 'rsi-tag rsi-tag-muted' }, '提案作者的预期，未经验证')),
          h('dt', null, '实际评估'),
          h('dd', null, change.evaluation
            ? h('span', null, h(Dot, { tone: decisionTone(change.evaluation.decision) }), ' ',
              evaluationText(change.evaluation),
              change.evaluation.reason ? h('span', { class: 'rsi-hint' }, ' · ' + change.evaluation.reason) : null)
            : h('span', { class: 'rsi-missing' }, '还没有独立评估结论')),
        ),
      )
    }

    function scoreTone(value) {
      if (typeof value !== 'number') return 'muted'
      return value >= 0.999 ? 'ok' : value <= 0.001 ? 'bad' : 'warn'
    }

    function armLineage(candidates) {
      const byId = {}
      for (const item of candidates) byId[String(item.candidate_id)] = item
      const children = {}
      const roots = []
      for (const item of candidates) {
        const parent = item.parent === null || item.parent === undefined ? '' : String(item.parent)
        if (parent && byId[parent]) (children[parent] = children[parent] || []).push(item)
        else roots.push(item)
      }
      const rows = []
      const seen = {}
      function walk(item, depth) {
        const id = String(item.candidate_id)
        if (seen[id]) return
        seen[id] = true
        rows.push({ item: item, depth: depth })
        for (const child of children[id] || []) walk(child, depth + 1)
      }
      for (const root of roots) walk(root, 0)
      return rows
    }

    // 演进过程：按实验臂画候选谱系（parent → child），标出 Pareto、最终最优与当前活动候选；
    // 搜索内逐样本分与搜索后额外评估分开显示。只用记录里的字段，不按当前配置补。
    function EvolutionView(props) {
      const search = props.search || {}
      const guide = props.guide || {}
      const rounds = Array.isArray(search.rounds) ? search.rounds : []
      const candidates = Array.isArray(search.candidates) ? search.candidates : []
      if (!rounds.length && !candidates.length) return null
      const arms = rounds.length ? rounds : [{ arm: '', loop: '' }]
      return h('section', { class: 'rsi-card' },
        h('h3', { class: 'rsi-h3' }, '演进过程'),
        h('p', { class: 'rsi-hint' }, '每个实验臂从 seed 出发；缩进表示由哪个父候选改写而来。方块是该候选在每个搜索样本上的得分。'),
        arms.map(function (round, index) {
          const arm = String(round.arm || '')
          const own = candidates.filter(function (item) { return !arm || String(item.arm || '') === arm })
          const details = round.search_details || {}
          const pareto = Array.isArray(details.pareto) ? details.pareto.map(String) : null
          const samples = Array.from(new Set([].concat.apply([], own.map(function (item) {
            return Object.keys(item.scores || {})
          })))).sort()
          const budget = round.budget || {}
          const used = budget.used || {}
          const evalScores = details.eval_scores || {}
          return h('div', { key: arm || index, class: 'rsi-arm' },
            h('div', { class: 'rsi-arm-head' },
              h('strong', null, (arm || '主臂') + (round.loop ? ' · ' + round.loop : '')),
              round.algorithm_version ? h('span', { class: 'rsi-hint' }, ' 算法版本 ' + round.algorithm_version + '（不是本次改动的提交）') : null,
              h('span', { class: 'rsi-hint' }, ' · 停止：' + stopLabel(round.stop_reason))),
            own.length ? h('ol', { class: 'rsi-tree' }, armLineage(own).map(function (row) {
              const item = row.item
              const id = String(item.candidate_id)
              const badges = []
              if (String(round.best_id) === id) badges.push(['最终最优', 'ok'])
              if (pareto && pareto.indexOf(id) >= 0) badges.push(['Pareto', 'run'])
              if (details.active_id !== undefined && String(details.active_id) === id) badges.push(['当前修改版本', 'warn'])
              return h('li', { key: id, class: 'rsi-tree-row', style: { paddingLeft: (row.depth * 18) + 'px' } },
                h('span', { class: 'rsi-tree-id' }, row.depth ? '↳ ' + id : id),
                h('span', { class: 'rsi-tree-score' }, formatScore(item.mean_score)),
                h('span', { class: 'rsi-cells', 'aria-label': '逐样本得分' }, samples.map(function (sample) {
                  const value = (item.scores || {})[sample]
                  return h('span', {
                    key: sample, class: 'rsi-cell rsi-cell-' + scoreTone(value),
                    title: sample + '：' + (typeof value === 'number' ? formatScore(value) : '未评分'),
                  })
                })),
                badges.map(function (badge) {
                  return h('span', { key: badge[0], class: 'rsi-tag rsi-tag-' + badge[1] }, badge[0])
                }))
            })) : h('p', { class: 'rsi-hint' }, '这个实验臂没有记录候选。'),
            h('div', { class: 'rsi-arm-foot' },
              details.select_stage ? h('span', null, '选择器 ', h('code', { class: 'rsi-code' }, details.select_stage)) : null,
              details.propose_stage ? h('span', null, '生成 ', h('code', { class: 'rsi-code' }, details.propose_stage)) : null,
              details.accepted !== undefined ? h('span', null, '接受 ' + details.accepted + ' 次') : null,
              h('span', null, '目标执行 ' + (used.target_runs === undefined ? '—' : used.target_runs)
                + (budget.target_runs ? ' / ' + budget.target_runs : '')),
              used.worker_calls !== undefined ? h('span', null, '改写调用 ' + used.worker_calls
                + (budget.worker_calls ? ' / ' + budget.worker_calls : '')) : null,
            ),
            Object.keys(evalScores).length && Object.keys(evalScores).every(function (key) {
              return samples.indexOf(key) >= 0
            }) ? h('p', { class: 'rsi-warn-text' },
              '额外评估用的样本都参与过搜索，这个分数不是独立评估，不能当作泛化收益。') : null,
            Object.keys(evalScores).length ? h('p', { class: 'rsi-hint' },
              '搜索后额外评估（' + String(details.eval_role || '未记录角色') + '）：均分 ' + formatScore(round.eval_score)
                + ' · ' + Object.keys(evalScores).map(function (key) {
                return key + '=' + formatScore(evalScores[key])
              }).join('，')) : null,
            pareto ? h(MetricHelp, { guide: guide, id: 'gepa.pareto', label: 'Pareto 是怎么选的？' }) : null,
            details.accepted !== undefined ? h(MetricHelp, { guide: guide, id: 'skillopt.accepted', label: '接受次数怎么算？' }) : null,
            details.active_id !== undefined ? h(MetricHelp, { guide: guide, id: 'reapo.active', label: '当前活动候选是什么？' }) : null,
            round.eval_score !== undefined && round.eval_score !== null
              ? h(MetricHelp, { guide: guide, id: 'eval_score', label: '额外评估分和搜索分有什么区别？' }) : null,
          )
        }))
    }

    // 配对统计：只有两条独立验证记录、样本集合与内容版本一致时才给区间与 p 值。
    function CompareStats(props) {
      const stats = props.stats
      if (!stats) return h('section', { class: 'rsi-card' }, h('h3', null, '显著性判断'), h('p', null, '这份记录未提供统计结果，暂时无法判断。'))
      const significance = stats.significance || {}
      const interval = stats.confidenceInterval || {}
      return h('section', { class: 'rsi-card' },
        h('h3', { class: 'rsi-h3' }, '显著性判断'),
        h('p', { class: 'rsi-verdict-copy' }, !stats.available || significance.state === 'unknown' || !significance.state
          ? '证据不足，暂时无法判断' : significance.state === 'significant'
            ? '差异达到统计显著' + (significance.favored ? '，方向有利于 ' + significance.favored : '')
            : '差异尚未达到统计显著'),
        significance.reason ? h('p', null, significance.reason) : null,
        !stats.available ? h('div', null,
          h('p', { class: 'rsi-verdict-copy' }, '不能做可靠判断'),
          h('ul', { class: 'rsi-list-plain' }, (stats.reasons || []).map(function (reason, index) {
            return h('li', { key: index }, h(Dot, { tone: 'warn' }), ' ', reason)
          })),
        ) : h('div', null,
          h('p', null, '逐样本差值（B − A）的 95% 置信区间：',
            h('strong', null, '[' + formatScore(interval.low === undefined ? interval[0] : interval.low) + ', '
              + formatScore(interval.high === undefined ? interval[1] : interval.high) + ']'),
            '，n = ' + stats.n + '。'),
          stats.binary ? h('p', null, 'B 胜 ' + stats.binary.wins + ' 个样本、负 ' + stats.binary.losses
            + ' 个；单侧精确 McNemar p = ' + formatScore(stats.binary.oneSidedP) + '（假设：B 优于 A）。') : null,
          significance.pValue !== undefined ? h('p', null, '双侧精确配对检验 p = ' + String(significance.pValue) + '；判断门槛 α = ' + significance.alpha) : null,
          (stats.warnings || []).map(function (text, index) {
            return h('p', { key: index, class: 'rsi-warn-text' }, text)
          }),
        ),
        h('p', { class: 'rsi-hint' }, String(stats.note || '')),
        h('details', { class: 'rsi-fold' }, h('summary', null, '什么是显著性？'),
          h('p', null, '它衡量观察到的差异是否超出检验模型下通常的波动。未达到显著不等于没有改善，达到显著也不代表收益很大。'),
          h('p', null, '这里是探索性比较：二元分数用双侧精确检验，连续评分至少 30 对时看 95% 区间是否跨 0；尚未校正反复比较，不能代替实验的正式接受决定。')),
      )
    }

    const ATTR_STATUS = {
      actionable: ['有值得尝试的改进建议，可以选一项建立实验', 'ok'],
      needs_agent_selection: ['多个区域证据相当，需要人或 Agent 选一个', 'warn'],
      needs_agent_attribution: ['有归因事件但对不上已登记区域，建议 Agent 归因', 'warn'],
      no_recorded_attribution: ['这些 Trace 没有已记录的归因事件，建议交给 Agent 归因', 'warn'],
      no_action: ['没有可推荐的区域', 'muted'],
    }

    function TraceRow(props) {
      const item = props.item
      const facts = (item.facts || []).filter(function (fact) { return fact.value })
      const kb = item.knowledgeBase || {}
      return h('label', { class: 'rsi-trace-row' + (props.checked ? ' is-checked' : '') },
        h('input', { type: 'checkbox', checked: props.checked, onChange: props.onToggle }),
        h('span', { class: 'rsi-trace-main' },
          h('span', { class: 'rsi-trace-title' }, item.title || item.id),
          h('span', { class: 'rsi-trace-meta' },
            item.id + ' · ' + (item.createdAt ? formatAt(item.createdAt) : '时间未记录')
              + ' · ' + item.events + ' 步'
              + (item.recordedAttributions ? ' · ' + item.recordedAttributions + ' 条归因事件' : '')),
          h('span', { class: 'rsi-trace-facts' },
            facts.map(function (fact) {
              return h('span', { key: fact.field, class: 'rsi-tag rsi-tag-' + (TRUST_TONE[fact.trust] || 'muted'),
                title: fact.field + ' · 来源 ' + fact.source + ' · ' + (TRUST_LABEL[fact.trust] || fact.trust) },
              fact.value)
            }),
            h('span', { class: 'rsi-tag rsi-tag-muted', title: '知识库版本；dirty 表示当时有未提交改动' },
              'KB ' + (kb.rev || '未记录') + (kb.dirty ? ' · dirty' : '')))),
      )
    }

    const REGION_NAMES = {
      'diagnose.routing_hints': '先问什么、往哪个方向查',
      'diagnose.verification_checklist': '怎样确认候选原因有足够证据',
      'diagnose.trace_evidence': '怎样写清诊断过程和证据',
      'diagnose.source_usage': '怎样查找和使用源码',
      'diagnose.knowledge_usage': '怎样查找已有案例和参考资料',
      'knowledge.case_content': '修改已有案例的内容',
      'knowledge.reference_content': '修改参考资料的内容',
      'harness.scheduler': '调整任务顺序、预算和停止条件',
      'tooling.source_fetch': '改进下载和缓存源码的工具',
      'tooling.source_catalog': '补充源码仓库和查找线索',
    }

    function EvidenceButton(props) {
      const [data, setData] = React.useState(null)
      const [error, setError] = React.useState('')
      const [busy, setBusy] = React.useState(false)
      async function open() {
        setError(''); setBusy(true)
        try {
          let sha = props.sha256
          if (!sha && props.current) {
            const catalog = await prepRpc(props.sessionId || '', 'traces')
            const trace = (catalog.traces || []).find(function (item) { return item.id === props.traceId })
            sha = trace && trace.sha256
          }
          const result = await prepRpc(props.sessionId || '', 'trace-step', {
            traceId: props.traceId, step: props.step || 1, sha256: sha,
          })
          if (!result.ok) throw new Error((result.error || {}).message || (result.errors || []).join('；') || '证据读取失败')
          setData(result)
        } catch (failure) { setError(String(failure.message || failure)) }
        finally { setBusy(false) }
      }
      return h('div', null,
        h('button', { type: 'button', class: 'rsi-link', disabled: busy, onClick: open },
          busy ? '正在读取原文…' : '打开诊断原文：' + props.traceId + ' · 第 ' + (props.step || 1) + ' 条'),
        error ? h('p', { role: 'alert', class: 'rsi-warn' }, error) : null,
        data ? h('section', { class: 'rsi-prep-block', 'aria-label': '诊断证据上下文' },
          h('button', { type: 'button', class: 'rsi-link', onClick: function () { setData(null) } }, '收起原文'),
          data.events.map(function (row) { return h('div', { key: row.position },
            h('h4', null, '第 ' + row.position + ' 条' + (row.position === data.step ? '（引用位置）' : '（相邻上下文）')),
            h('pre', { class: 'rsi-pre' }, JSON.stringify(row.event, null, 2))) })) : null)
    }

    function RegionCard(props) {
      const region = props.region
      const evidence = region.evidence || []
      const explanation = region.explanation || {}
      const hasExplanation = explanation.problem || explanation.suggestion
      const verification = region.citationVerification
      const checks = verification && verification.checks || []
      const checkReasons = {
        unknown_trace: '找不到对应诊断记录', invalid_step: '步骤位置不正确',
        quote_too_short: '引用原文不足八个字符', quote_not_found: '该步骤中没有找到这段原文',
      }
      return h('article', { class: 'rsi-region' },
        h('div', { class: 'rsi-region-head' },
          h('strong', null, String(explanation.title || REGION_NAMES[region.region] || '诊断改进建议')),
          h('button', { type: 'button', class: 'rsi-btn rsi-btn-primary', onClick: props.onUse }, '按这条建议新建实验')),
        explanation.problem ? h('p', null, h('strong', null, '记录里发生了什么：'), String(explanation.problem)) : null,
        explanation.suggestion ? h('p', null, h('strong', null, '建议怎么改：'), String(explanation.suggestion)) : null,
        explanation.expectedBenefit ? h('p', null, h('strong', null, '改后希望有什么帮助（尚未验证）：'), String(explanation.expectedBenefit)) : null,
        explanation.uncertainty ? h('p', { class: 'rsi-hint' }, '还不能确定什么：', String(explanation.uncertainty)) : null,
        !hasExplanation ? h('p', { class: 'rsi-hint' }, '这份结果还没有通俗解释。可以重新分析，也可以展开查看原建议。') : null,
        verification && verification.total > 0 ? h('p', { class: verification.matched < verification.total ? 'rsi-warn-text' : 'rsi-hint' },
          '引用原文：找到 ' + verification.matched + '/' + verification.total + ' 处。'
          + (verification.matched < verification.total ? '有引用未找到，请展开查看依据。' : '这只说明原文存在，不表示建议一定正确。')) : null,
        h('details', { class: 'rsi-fold' }, h('summary', null, '查看依据与完整建议'),
          h('p', null, '修改位置：', REGION_NAMES[region.region] || '其他区域', '（', h('code', null, region.region), '）'),
          h('p', null, String(region.description || '')),
          h('p', { class: 'rsi-hint' }, '对应文件：', (region.files || []).map(function (file) {
            return h('code', { key: file, class: 'rsi-code' }, file)
          })),
          region.change ? h('p', null, h('strong', null, '供实验使用的完整修改建议：'), String(region.change)) : null,
          h('h4', null, '为什么提出这条建议'),
          h('ul', { class: 'rsi-list-plain' }, evidence.map(function (item, index) {
            return h('li', { key: index }, h('code', { class: 'rsi-code' }, item.traceId), ' ',
              item.kind ? '[' + item.kind + '] ' : '', String(item.evidence || '（事件没有写证据原文）'))
          })),
          checks.length ? h('div', null, h('h4', null, '引用了哪些原文'),
            h('ul', { class: 'rsi-list-plain' }, checks.map(function (check, index) {
              const material = (props.materials || []).find(function (item) { return (item.id || item.trace_id) === check.traceId }) || {}
              return h('li', { key: index },
                h(EvidenceButton, { sessionId: props.sessionId, traceId: check.traceId, step: check.step, sha256: material.sha256 }),
                h('q', null, String(check.quote || '')), h('p', { class: check.matched ? 'rsi-hint' : 'rsi-warn-text' },
                  check.matched ? '在对应步骤找到了这段原文。' : checkReasons[check.reason] || '未找到对应原文。'))
            }))) : null,
          region.hard ? h('p', null, 'Trace 已记录 ' + region.hard + ' 条执行错误。') : null,
          !verification || verification.rate === null ? h('p', { class: 'rsi-hint' }, '未提供可核对的引用，核验率未知。') : null,
          region.confidence !== undefined || region.agentConfidence !== undefined && region.agentConfidence !== null
            ? h('p', { class: 'rsi-hint' }, '历史 Agent 自评分：' + String(region.agentConfidence === undefined ? region.confidence : region.agentConfidence) + '（未校准，不作为归因正确概率或排序依据）') : null,
          verification ? h('details', { class: 'rsi-fold' }, h('summary', null, '引文匹配结果'),
            h('p', null, '引文核验率 = 原文匹配的去重引文数 / 全部去重引文数。只检查引用能否找到，不计算判断正确的概率。'),
            h('pre', null, JSON.stringify(verification, null, 2))) : null),
      )
    }

    function AttributionResult(props) {
      const result = props.result
      const status = ATTR_STATUS[result.status] || [result.status || '旧版结果未记录状态', 'muted']
      const regions = result.regions || []
      return h('section', { class: 'rsi-card' },
        h('div', { class: 'rsi-card-head' },
          h('h3', { class: 'rsi-h3' }, (result.engine === 'agent' ? 'Agent 归因' : '规则归因') + ' · '
            + formatAt(result.createdAt)),
          h(TrustTag, { trust: result.trust })),
        h('p', null, h(Dot, { tone: status[1] }), ' ', status[0]),
        h('h4', null, '这次分析发现了什么'),
        h('p', { class: 'rsi-text' }, String(result.summary || '这份历史结果未记录总结，请查看区域证据或重新归因。')),
        regions.length ? h('p', { class: 'rsi-hint' }, '下面是改进建议。是否有效，还需要通过实验判断。') : null,
        regions.some(function (region) { return !region.explanation || !(region.explanation.problem || region.explanation.suggestion) }) && props.onAgent
          ? h('div', null, h('button', { type: 'button', class: 'rsi-btn', onClick: props.onAgent }, '重新分析，生成通俗解释'),
            h('p', { class: 'rsi-hint' }, '会生成一份新结果，原记录保留。')) : null,
        h('h4', null, '建议改哪里（' + regions.length + '）'),
        regions.map(function (region) {
          return h(RegionCard, { key: region.region, region: region, sessionId: props.sessionId,
            materials: result.materials || result.attributions || [],
            onUse: function () { props.onUse(result, region) } })
        }),
        !regions.length && props.onAgent ? h('button', { type: 'button', class: 'rsi-btn', onClick: props.onAgent },
          '把这些 Trace 交给 Agent 归因') : null,
        h('details', { class: 'rsi-fold' },
          h('summary', null, '使用了哪些诊断记录与版本（' + (result.materials || result.attributions || []).length + ' 条 Trace）'),
          h('ul', { class: 'rsi-list-plain' }, (result.materials || result.attributions || []).map(function (item) {
            const kb = item.knowledgeBase || {}
            return h('li', { key: item.id || item.trace_id },
              h('code', { class: 'rsi-code' }, item.id || item.trace_id), ' sha256 ',
              String(item.sha256 || '').slice(0, 12),
              item.knowledgeBase ? ' · KB ' + (kb.rev || '未记录') + (kb.dirty ? '（dirty）' : '') : ' · 旧版结果未记录版本')
          })),
          h('p', { class: 'rsi-hint' }, '快照 ' + String(result.snapshotId || '—') + ' · 来源 '
            + String(result.sourceId || '—') + ' · ' + (result.privacy === 'local-only' ? '仅保存在本机' : String(result.privacy || '')))),
      )
    }

    function AttributionPanel(props) {
      const [traces, setTraces] = React.useState([])
      const [traceErrors, setTraceErrors] = React.useState([])
      const [selected, setSelected] = React.useState([])
      const [query, setQuery] = React.useState('')
      const [results, setResults] = React.useState([])
      const [pending, setPending] = React.useState([])
      const [error, setError] = React.useState('')
      const [notice, setNotice] = React.useState('')
      const [busy, setBusy] = React.useState('')
      const [tick, setTick] = React.useState(0)
      React.useEffect(function () {
        let alive = true
        Promise.all([prepRpc(props.sessionId, 'traces'), prepRpc(props.sessionId, 'attributions')])
          .then(function (data) {
            if (!alive) return
            if (!data[0].ok) throw new Error((data[0].error || {}).message || 'Trace 读取失败')
            if (!data[1].ok) throw new Error((data[1].error || {}).message || '归因历史读取失败')
            setTraces(data[0].traces || [])
            setTraceErrors(data[0].errors || [])
            setResults(data[1].results || [])
            setPending(data[1].pending || [])
            if ((data[1].errors || []).length) setError('部分历史归因文件无法读取')
          }).catch(function (failure) { if (alive) setError(String(failure.message || failure)) })
        return function () { alive = false }
      }, [props.sessionId, tick])
      const chosen = traces.filter(function (item) { return selected.indexOf(item.id) >= 0 })
      const needle = query.trim().toLowerCase()
      const shown = needle ? traces.filter(function (item) {
        return (item.id + ' ' + (item.title || '') + ' ' + (item.facts || []).map(function (fact) {
          return fact.value || ''
        }).join(' ')).toLowerCase().indexOf(needle) >= 0
      }) : traces
      function toggle(id) {
        setSelected(function (current) {
          return current.indexOf(id) >= 0 ? current.filter(function (value) { return value !== id }) : current.concat(id)
        })
      }
      async function run(action, payload, label) {
        setBusy(label)
        setError('')
        setNotice('')
        try {
          const data = await prepRpc(props.sessionId, action, payload)
          if (!data.ok) throw new Error((data.error || {}).message || (data.errors || []).join('；') || '操作失败')
          return data
        } catch (failure) {
          setError(String(failure.message || failure))
          return null
        } finally { setBusy('') }
      }
      async function analyze() {
        const data = await run('attribute', { traces: chosen.map(function (item) {
          return { id: item.id, sha256: item.sha256 }
        }) }, 'rule')
        if (data) setResults(function (current) { return [data.result].concat(current) })
      }
      async function agent(list) {
        const data = await run('attribution-task', { traces: list.map(function (item) {
          return { id: item.id || item.trace_id, sha256: item.sha256 }
        }) }, 'agent')
        if (!data) return
        setPending(function (current) { return [Object.assign({ written: false }, data.task)].concat(current) })
        setNotice(agentSessionNotice(startAgentSession(data.instruction, props.boot && props.boot.root))
          + ' Agent 写完后点「导入 Agent 结果」。')
      }
      async function importTask(task) {
        const data = await run('attribution-import', { taskId: task.id }, 'import:' + task.id)
        if (!data) return
        setResults(function (current) { return [data.result].concat(current) })
        setPending(function (current) { return current.filter(function (item) { return item.id !== task.id }) })
      }
      async function use(result, region) {
        const data = await run('attribution-prepare', {
          target: region.target_kind || 'skill', component: region.region,
          attribution: { id: result.id, snapshotId: result.snapshotId, sourceId: result.sourceId },
        }, 'prepare:' + region.region)
        if (!data) return
        const draft = Object.assign(prepDefaultDraft(props.boot), data.draftPatch)
        props.onOpenPrepare({ draft: draft, label: '归因结果 ' + region.region + ' · ' + data.notice })
      }
      return h('div', { class: 'rsi-stack' },
        h('section', { class: 'rsi-card' },
          h('div', { class: 'rsi-card-head' },
            h('h2', { class: 'rsi-h2' }, '从 Trace 找到值得改的地方'),
            h('button', { type: 'button', class: 'rsi-btn', onClick: function () { props.onSkip() } },
              '已知道要改什么？直接新建实验')),
          h('p', { class: 'rsi-text' }, '选几份诊断记录，看看当时哪里做得不好、哪些地方值得改。可以查看记录中已有的归因，也可以让 Agent 重新分析，说明发生了什么、建议怎么改、还有什么不能确定。记录与结果只保存在本机。'),
          error ? h('p', { role: 'alert', class: 'rsi-bad' }, error) : null,
          notice ? h('p', { role: 'status', class: 'rsi-notice' }, notice) : null,
          h('div', { class: 'rsi-toolbar' },
            h('input', { class: 'rsi-input', type: 'search', placeholder: '按 id、摘要、平台、框架筛选',
              value: query, onChange: function (event) { setQuery(event.target.value) } }),
            h('span', { class: 'rsi-hint' }, '已选 ' + chosen.length + ' / ' + traces.length),
            h('button', { type: 'button', class: 'rsi-btn', onClick: function () { setTick(tick + 1) } }, '刷新')),
          h('div', { class: 'rsi-trace-list' }, shown.length ? shown.map(function (item) {
            return h(TraceRow, { key: item.id, item: item, checked: selected.indexOf(item.id) >= 0,
              onToggle: function () { toggle(item.id) } })
          }) : h('p', { class: 'rsi-hint' }, traces.length ? '没有匹配的 Trace。' : '本机 traces/ 目录里没有 Trace。')),
          traceErrors.length ? h('p', { class: 'rsi-hint' }, '读不出的 Trace：' + traceErrors.map(function (item) {
            return item.id + '（' + item.error + '）'
          }).join('；')) : null,
          h('div', { class: 'rsi-actions' },
            h('button', { type: 'button', class: 'rsi-btn rsi-btn-primary', disabled: !!busy || !chosen.length,
              onClick: analyze }, busy === 'rule' ? '正在归因…' : '用已记录的归因分析'),
            h('button', { type: 'button', class: 'rsi-btn', disabled: !!busy || !chosen.length,
              onClick: function () { agent(chosen) } }, busy === 'agent' ? '正在生成任务…' : '交给 Agent 归因')),
        ),
        pending.length ? h('section', { class: 'rsi-card' },
          h('h3', { class: 'rsi-h3' }, '等待 Agent 写回（' + pending.length + '）'),
          pending.map(function (task) {
            return h('div', { key: task.id, class: 'rsi-pending' },
              h('span', null, formatAt(task.createdAt) + ' · ' + (task.traces || []).map(function (item) {
                return item.id
              }).join('、')),
              h('button', { type: 'button', class: 'rsi-btn', disabled: busy === 'import:' + task.id,
                onClick: function () { importTask(task) } }, '导入 Agent 结果'),
              h('span', { class: 'rsi-hint' }, '写入位置 ' + task.outputPath))
          })) : null,
        h('h3', { class: 'rsi-h3' }, '归因结果（' + results.length + '）'),
        results.length ? results.map(function (result) {
          return h(AttributionResult, { key: result.id, result: result, onUse: use, sessionId: props.sessionId,
            onAgent: function () { agent(result.materials || result.attributions || []) } })
        }) : h('p', { class: 'rsi-hint' }, '还没有归因结果。'),
      )
    }

    const MODES = [
      { id: 'home', label: '总览', group: 'home' },
      { id: 'prepare', label: '新建实验', group: 'experiments' },
      { id: 'records', label: '运行记录', group: 'experiments' },
      { id: 'compare', label: '结果对比', group: 'experiments' },
      { id: 'attribution', label: '问题分析', group: 'improvements' },
      { id: 'validation', label: '验证候选', group: 'improvements' },
      { id: 'resources', label: '材料', group: 'resources' },
    ]
    const NAV_GROUPS = [
      { id: 'home', label: '总览', mode: 'home' },
      { id: 'experiments', label: '实验', mode: 'records' },
      { id: 'improvements', label: '改进', mode: 'attribution' },
      { id: 'resources', label: '材料', mode: 'resources' },
    ]
    function modeGroup(mode) { return (MODES.find(function (item) { return item.id === mode }) || {}).group }

    const RECORD_FILTERS = [
      { id: 'all', label: '全部' },
      { id: 'trial', label: '算法试跑' },
      { id: 'validation', label: '验证实验' },
      { id: 'running', label: '进行中' },
    ]

    // 新用户帮助：只解释概念性控件，不给每个按钮加说明。
    // 帮助文案用原生 title（鼠标悬停即可）与运行记录标题下的常驻说明。
    const HELP = {
      modes: {
        home: '按你要解决的问题选入口。',
        attribution: '从 Trace 找到值得改的区域；归因是可选的前置步骤。',
        records: '查看算法试跑、验证实验与进行中的运行；点一行看详情。',
        validation: '从一条候选生成 proposal，再配置并交给 Agent 跑验证实验。',
        compare: '选两条历史记录，横向对比实验条件与结果。',
        prepare: '配置算法、样本与初始版本，生成实验配置包和执行指令。',
        resources: '查看样本、算法与已有实验配置包。',
      },
      filters: {
        all: '显示全部运行记录。',
        trial: '算法试跑：搜索循环产出候选，只记候选与停止原因，不给配对结论。',
        validation: '验证实验：拿一条候选与 baseline 在同一批样本上配对判定。',
        running: '已登记但还没写成记录的运行；由 Agent 执行，面板只读。',
      },
      records: {
        trial: '算法试跑：搜索候选，不产生 accept/reject/证据不足。',
        validation: '验证实验：baseline 与 candidate 配对，才给出判定。',
        running: '进行中：运行状态已登记，结果还没写成记录。',
      },
      compare: {
        source: '两条记录各自读取自己的实验配置包或事件快照；不读当前配置。',
        target: '选择另一条记录；两边各自读取自己的快照。',
        swap: '交换左右两条记录。',
      },
    }

    const PHASE_LABEL = { arm: '取动作', eval: '评估', done: '已完成', unknown: '读不到状态' }
    const ACTION_LABEL = {
      evaluate: '评分', reflect: '反思提案', optimize: '优化', merge: '合并', stop: '停止',
    }
    const SAMPLE_COMMANDS = [
      {
        id: 'trace', label: '从诊断 trace', arg: '<trace 文件>',
        template: function (arg) {
          return 'python scripts/evolve.py sample new --from trace --trace "' + arg + '"'
        },
      },
      {
        id: 'case', label: '从 case 文件', arg: '<case YAML>',
        template: function (arg) {
          return 'python scripts/evolve.py sample new --from postmortem --case "' + arg + '"'
        },
      },
      {
        id: 'issues', label: '从 GitHub issue', arg: '<owner/name>',
        template: function (arg) {
          return 'python scripts/evolve.py sample ingest-issues --repo "' + arg + '"'
        },
      },
      {
        id: 'pilot', label: '从 pilot 任务', arg: '<tasks.json>',
        template: function (arg) {
          return 'python scripts/evolve.py sample import-pilot --tasks "' + arg + '"'
        },
      },
    ]

    function phaseLabel(value) {
      const key = String(value || '')
      if (!key) return '未知'
      return PHASE_LABEL[key] || key
    }

    function actionLabel(value) {
      const key = String(value || '')
      if (!key) return '—'
      return ACTION_LABEL[key] || key
    }

    // ---- 对比页 ------------------------------------------------------------------
    // 条件来自各自实验配置包或事件快照；结果复用 RSI 已登记的指标与记录读数。
    // 这里只做格式化与画图，不补缺失值，也不把两次的条件差异算成优劣。

    const CONDITION_GROUP_ORDER = [
      'algorithm', 'config', 'seed', 'dataset', 'materials', 'constraints', 'evaluation',
    ]
    const COMPARE_SOURCE_LABEL = {
      prep: '实验配置包快照',
      event: '记录快照',
      none: '无快照',
      missing: '缺失',
    }
    const COMPARE_MISSING_LABEL = {
      prep: '实验配置包',
      spec: '实验配置',
      params: '配置参数',
      effective: '生效值',
      policy: '策略快照',
      policy_from_event: '策略取自事件快照',
      seed: '初始版本',
      dataset: '数据集',
      budget: '预算',
      prep_integrity: '实验配置包摘要不一致',
      model: '模型',
      tokens: 'tokens',
      actor: '执行者',
      purpose: '目的',
      source_revision: '原始提交',
      root_cause: 'Root Cause',
    }
    const METRIC_ROLE_LABEL = {
      primary: '主指标', constraint: '约束指标', hard: '硬约束', readout: '读数',
    }
    const METRIC_DIRECTION_LABEL = {
      high: '越高越好', low: '越低越好', pass: '通过/不通过',
    }

    function conditionGroupLabel(group) {
      const labels = {
        algorithm: '算法', config: '配置参数', seed: '初始版本', dataset: '数据集',
        materials: '实验材料', constraints: '约束', evaluation: '评分与判定',
      }
      return labels[String(group || '')] || String(group || '其他')
    }

    function recordKindLabel(value) {
      return { trial: '算法试跑', validation: '验证实验', running: '进行中' }[String(value || '')]
        || String(value || '记录')
    }

    function recordPhaseLabel(value) {
      return String(value || '') === 'search' ? '算法试跑' : '验证实验'
    }

    function compareSourceLabel(value) {
      return COMPARE_SOURCE_LABEL[String(value || '')] || String(value || '未记录')
    }

    function compareMissingLabel(value) {
      return COMPARE_MISSING_LABEL[String(value || '')] || gapLabel(value)
    }

    function formatCompareNumber(value) {
      if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
      if (Number.isInteger(value)) return String(value)
      return String(Number(value.toFixed(4)))
    }

    function compareValueText(value, present, key) {
      if (present === false || value === null || value === undefined) return '未记录'
      const field = String(key || '')
      if (Array.isArray(value)) {
        if (!value.length) return '—'
        return value.map(function (item) {
          return item && typeof item === 'object' ? JSON.stringify(item) : String(item)
        }).join('、')
      }
      if (typeof value === 'object') {
        if (field.indexOf('scoring') >= 0) return scoringText(value)
        if (field.indexOf('paired') >= 0) return pairedText(value)
        if (field.indexOf('stages') >= 0) {
          return Object.keys(value).map(function (name) {
            return name + '=' + String(value[name])
          }).join('；')
        }
        if (field.indexOf('digests') >= 0) {
          return String(Object.keys(value).length) + ' 条样本摘要'
        }
        return JSON.stringify(value)
      }
      if (typeof value === 'boolean') return value ? '是' : '否'
      if (typeof value === 'number') return formatCompareNumber(value)
      if (typeof value === 'string' && value.length > 16
        && (field.indexOf('digest') >= 0 || field.indexOf('sha256') >= 0)) {
        return value.slice(0, 12) + '…'
      }
      return String(value)
    }

    function metricValueText(value, present, metricId) {
      if (present === false || value === null || value === undefined) return '未记录'
      const id = String(metricId || '')
      if (typeof value !== 'number' || !Number.isFinite(value)) return String(value)
      if (id === 'cost.tokens' || id === 'usage.target_runs' || id === 'usage.worker_calls') {
        return compactNumber(value)
      }
      if (id === 'cost.ms') return formatDuration(value)
      if (id.indexOf('score') >= 0 || id.indexOf('.b') >= 0 || id.indexOf('.c') >= 0
        || id === 'paired.n') {
        return formatScore(value)
      }
      return formatCompareNumber(value)
    }

    function formatDelta(value) {
      if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
      return (value > 0 ? '+' : '') + formatCompareNumber(value)
    }

    function formatRate(value) {
      if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
      return (value > 0 ? '+' : '') + (value * 100).toFixed(1) + '%'
    }

    function metricTone(row) {
      if (!row || row.comparable === false) return 'muted'
      const delta = row.delta
      if (typeof delta !== 'number' || !Number.isFinite(delta) || delta === 0) return 'muted'
      if (String(row.direction) === 'pass') return 'muted'
      const higher = String(row.direction) !== 'low'
      return (delta > 0) === higher ? 'good' : 'bad'
    }

    function checkTone(level) {
      return { error: 'bad', warn: 'warn', manual: 'muted', info: 'run' }[String(level)] || 'muted'
    }

    function metricSourceText(value) {
      const source = String(value || '')
      if (!source) return '未记录'
      return source.replace(/^experiment\./, '').replace(/^conclusion\./, '')
    }

    function budgetText(budget) {
      const arms = Object.keys(budget || {})
      if (!arms.length) return '未记录'
      return arms.map(function (name) {
        const item = budget[name] || {}
        const parts = []
        if (item.target_runs !== null && item.target_runs !== undefined) {
          parts.push('目标执行 ' + String(item.target_runs))
        }
        if (item.worker_calls !== null && item.worker_calls !== undefined) {
          parts.push('worker 调用 ' + String(item.worker_calls))
        }
        return name + '：' + (parts.join(' · ') || '未设上限')
      }).join('；')
    }

    function armText(run) {
      const index = Number(run && run.armIndex)
      const count = Number(run && run.armCount)
      const name = String((run && run.arm) || '—')
      if (!count || !isFinite(index)) return name
      return name + '（' + String(Math.min(index + 1, count)) + '/' + String(count) + '）'
    }

    function rolesText(roles) {
      const keys = Object.keys(roles || {})
      if (!keys.length) return '未记录'
      return keys.map(function (key) {
        const ids = (roles[key] || []).map(String).join('、')
        return key + '：' + (ids || '—')
      }).join('；')
    }

    // 输入框桥：整页组件拿不到 inputActions，只有挂在输入框面的组件拿得到。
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
        // 剪贴板不可用：交给调用方提示手工复制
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

    // 实验执行只走一条路：新建对话 Session，把完整指令放进它的输入框。
    // 面板不再提供建状态 / 取动作 / 回写结果等逐步入口；底层 CLI 能力保留，由 Agent 调用。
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

    function buildAgentInstruction(props) {
      const dir = String((props && props.dir) || '').trim()
      const task = String((props && props.task) || '').trim()
      return [
        '# 执行受控实验',
        '',
        dir ? '实验配置包：`' + dir + '`' : '',
        '由你（Agent）完成整个实验流程：建实验状态、反复取动作、回写 evaluate / reflect / merge / optimize 结果、读结果并写搜索记录。',
        '不要把这套状态机交给用户手动驱动；用户只负责把这条指令发给你。',
        '动作字段以 `experiment arms next` 的返回为准；动作协议见 `scripts/evolve/experiment_session.py`。',
        '',
        task || '（实验配置包没有任务卡；按 `AGENT-TASK.md` 与 `protocol.md` 执行。）',
      ].join('\n').trim()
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

    function agentSessionNotice(result) {
      if (result === 'session') return '已新建对话 Session，完整指令已填入输入框；检查后按 Enter 发送。'
      if (result === 'copy-no-workspace') {
        return '没有找到实验配置包所在目录的工作区，完整指令已复制；请先在侧栏打开该目录为工作区，再新建会话粘贴。'
      }
      if (result === 'failed-no-workspace') {
        return '没有找到实验配置包所在目录的工作区，也没能写入剪贴板；请先打开该目录为工作区，再手动复制下方指令。'
      }
      if (result === 'copy') return '这个宿主没有可用的新建会话接口，完整指令已复制到剪贴板；请新开会话粘贴。'
      return '没能新建会话，也没能写入剪贴板；请展开下方指令手动复制。'
    }

    function recordRow(row, selectedKey, onSelect) {
      const item = row.item || {}
      const selected = String(row.key) === String(selectedKey)
      let tone = 'muted'
      let title = ''
      let meta = []
      let result = ''
      if (row.kind === 'running') {
        tone = item.phase === 'done' ? 'warn' : 'run'
        title = String(item.prepId || '(未命名运行)')
        meta = [
          '算法 ' + String(item.loop || '—') + ' · ' + phaseLabel(item.phase)
            + ' · ' + armText(item),
          '当前动作 ' + actionLabel(item.pendingKind)
            + ' · 决策 ' + String(item.decisions || 0) + ' 条',
        ]
        result = item.phase === 'done' ? '待写记录' : phaseLabel(item.phase)
      } else if (row.kind === 'trial') {
        tone = (item.gaps || []).length ? 'warn' : 'ok'
        title = String(item.title || item.component || '(未命名试跑)')
        meta = [
          String(item.runId || '—') + ' · ' + String(item.component || '—'),
          '停止：' + stopLabel(item.stopReason) + ' · 候选版本 '
            + String(item.candidates || 0) + ' 个',
        ]
        result = '主实验得分 ' + formatScore(item.primaryScore)
      } else {
        tone = decisionTone(item.decision)
        title = String(item.title || '(未命名实验)')
        meta = [
          String(item.proposalId || '—') + (item.target ? ' · ' + String(item.target) : ''),
          String(item.experimentId || '') + (item.paired ? ' · ' + pairedText(item.paired) : ''),
        ]
        result = decisionLabel(item.decision)
      }
      return h('li', { key: row.key, class: 'rsi-record-item' },
        h('button', {
          class: 'rsi-record-row', type: 'button',
          'aria-current': selected ? 'true' : 'false',
          onClick: function () { onSelect(row.key) },
        },
        h('span', { class: 'rsi-record-kind', title: HELP.records[row.kind] },
          h(Dot, { tone: tone }),
          h('span', null, recordKindLabel(row.kind)),
        ),
        h('span', { class: 'rsi-record-main' },
          h('span', { class: 'rsi-record-title', title: title }, title),
          meta.filter(Boolean).map(function (line, index) {
            return h('span', { class: 'rsi-record-meta', key: 'm' + index, title: line }, line)
          }),
        ),
        h('span', { class: 'rsi-record-result' }, result),
        h('span', { class: 'rsi-record-time' }, formatAt(row.at)),
      ))
    }

    function RecordList(props) {
      const rows = props.rows || []
      const selectedKey = String(props.selectedKey || '')
      const onSelect = props.onSelect || function () {}
      const emptyText = String(props.emptyText || '还没有运行记录。')
      if (!rows.length) return h('div', { class: 'rsi-records-empty' }, emptyText)
      return h('div', { class: 'rsi-record-table', role: 'group', 'aria-label': '运行记录' },
        h('div', { class: 'rsi-record-columns', 'aria-hidden': 'true' },
          h('span', null, '类型'),
          h('span', null, '记录'),
          h('span', null, '结果'),
          h('span', null, '时间'),
        ),
        h('ul', { class: 'rsi-record-list' }, rows.map(function (row) {
          return recordRow(row, selectedKey, onSelect)
        })),
      )
    }

    function RecordFilterBar(props) {
      const counts = props.counts || {}
      const filter = props.filter || 'all'
      const onFilter = props.onFilter || function () {}
      return h('div', { class: 'rsi-filterbar', role: 'group', 'aria-label': '记录筛选' },
        RECORD_FILTERS.map(function (item) {
          return h('button', {
            key: item.id, class: 'rsi-fchip', type: 'button',
            title: HELP.filters[item.id],
            'aria-pressed': filter === item.id ? 'true' : 'false',
            onClick: function () { onFilter(item.id) },
          }, item.label + ' ' + String(counts[item.id] || 0))
        }),
      )
    }

    function RecordsPanel(props) {
      const rows = props.rows || []
      return h('section', { class: 'rsi-records', 'aria-labelledby': 'rsi-records-title' },
        h('div', { class: 'rsi-records-head' },
          h('div', null,
            h('h2', { class: 'rsi-h2', id: 'rsi-records-title' }, '运行记录 ',
              h('span', { class: 'rsi-records-count' }, String(rows.length))),
            h('p', { class: 'rsi-hint' },
              '按时间倒序；点一行看详情。算法试跑只搜索候选，验证实验才把候选与未改动的基线配对，'
              + '给出通过、拒绝或证据不足。'),
          ),
          h('div', { class: 'rsi-records-tools' },
            h(RecordFilterBar, {
              filter: props.filter, counts: props.counts, onFilter: props.onFilter,
            }),
            h('details', { class: 'rsi-help' },
              h('summary', {
                class: 'rsi-help-btn', title: '查看术语说明',
                'aria-label': '查看算法试跑、验证实验与证据不足的说明',
              }, '?'),
              h('div', { class: 'rsi-help-panel' },
                h('h4', { class: 'rsi-h4' }, '这些记录怎么读'),
                h('dl', { class: 'rsi-help-list' },
                  h('div', null,
                    h('dt', null, '算法试跑'),
                    h('dd', null,
                      '搜索循环产出候选；只记录候选、停止原因与消耗，不给配对结论。')),
                  h('div', null,
                    h('dt', null, '验证实验'),
                    h('dd', null,
                      '拿一条候选与 baseline 在同一批样本上各跑一次，按配对结果判定。')),
                  h('div', null,
                    h('dt', null, '进行中'),
                    h('dd', null,
                      '已登记但还没写成记录；建状态、取动作和回写结果都由 Agent 执行。')),
                  h('div', null,
                    h('dt', null, '证据不足'),
                    h('dd', null,
                      '样本量不够、没有方向性差异、差异不显著或成本超预算；'
                      + '它不等于失败，表示还不能下结论。')),
                ),
              ),
            ),
          ),
        ),
        h(RecordList, {
          rows: rows, selectedKey: props.selectedKey, onSelect: props.onSelect,
          emptyText: props.emptyText,
        }),
      )
    }

    function RunDetail(props) {
      const run = props.run || {}
      const statePath = String(run.state || '')
      const specPath = String(run.spec || '')
      const bundle = specPath.replace(/[\\/][^\\/]+$/, '')
      return h('div', null,
        h('div', { class: 'rsi-exp-head' },
          h('div', null,
            h('h2', { class: 'rsi-h2' }, String(run.prepId || '(未命名运行)')),
            h('p', { class: 'rsi-meta' },
              '算法 ' + String(run.loop || '—'),
              ' · ' + String(run.target || '—'),
              run.component ? ' · ' + String(run.component) : '',
            ),
          ),
          h('div', { class: 'rsi-verdict' },
            h(Dot, { tone: run.phase === 'done' ? 'warn' : 'run' }),
            run.phase === 'done' ? '待写记录' : '进行中',
            h('span', { class: 'rsi-hint' }, formatAt(run.startedAt))),
        ),
        h('p', { class: 'rsi-scope' },
          run.phase === 'done'
            ? '这次运行已经跑完，但还没写成记录：执行实验的 Agent 跑完 arms result 后会以「算法试跑」出现在列表里。'
            : '这条运行还没写成记录：状态在实验配置包里，建状态、取动作与回写结果都由执行它的 Agent 完成。'),
        run.stateError ? h('p', { class: 'rsi-warn' }, String(run.stateError)) : null,
        h(SummaryCells, {
          cells: [
            { key: '阶段', value: phaseLabel(run.phase), tone: 'run' },
            { key: 'current arm', value: armText(run) },
            { key: '当前动作', value: actionLabel(run.pendingKind) },
            { key: '决策', value: String(run.decisions || 0) + ' 条' },
          ],
        }),
        h('div', { class: 'rsi-card' },
          h('h3', { class: 'rsi-h3' }, '运行信息'),
          h('dl', { class: 'rsi-kv' },
            h('div', { class: 'rsi-kv-row' },
              h('dt', null, '开始时间'), h('dd', null, formatAt(run.startedAt))),
            h('div', { class: 'rsi-kv-row' },
              h('dt', null, '实验配置包'), h('dd', null, bundle || '未记录')),
            h('div', { class: 'rsi-kv-row' },
              h('dt', null, '状态文件'), h('dd', null, statePath || '未记录')),
            h('div', { class: 'rsi-kv-row' },
              h('dt', null, '预算上限'), h('dd', null, budgetText(run.budget))),
            h('div', { class: 'rsi-kv-row' },
              h('dt', null, '数据集'), h('dd', null, rolesText(run.datasetRoles))),
          ),
        ),
        h('p', { class: 'rsi-hint' },
          '面板不驱动实验状态机：建状态、取下一动作、回写 evaluate/reflect 结果都由 Agent 执行。'
          + ' 要重新执行，到「新建实验」生成执行指令并新建对话。'),
      )
    }

    function splitCandidateText(value) {
      return String(value || '').replace(/\r\n/g, '\n')
    }

    function candidateTakeInstruction(payload) {
      return [
        '请从搜索记录里取出候选正文，不要改文件，也不要生成 proposal：',
        '实验：' + String(payload.experimentId || ''),
        'run：' + String(payload.runId || ''),
        'candidate：' + String(payload.candidateId || ''),
        payload.statePath ? 'state：' + String(payload.statePath) : '',
        '输出 candidate.new_text 的完整正文；如果还需要 old_text，一并给出原文片段。',
        '不要输出摘要、diff 或省略号。',
      ].filter(Boolean).join('\n')
    }

    function validationCandidateLabel(item, rounds) {
      const id = String(item.candidate_id || '未记录编号')
      const arm = String(item.arm || '')
      const round = (rounds || []).find(function (value) { return String(value.arm || '') === arm }) || {}
      const roles = { baseline: '基线对照', gepa: 'GEPA 搜索', skillopt: 'SkillOpt 搜索', reapo: 'ReAPO 搜索', loo: '留一审计' }
      const parts = [id === 'seed' ? '初始版本' : '演进候选 ' + id,
        (roles[round.loop] || '实验臂') + (arm ? '（' + arm + '）' : '（未记录名称）'),
        '搜索均分 ' + formatScore(item.mean_score)]
      if (round.best_id === id) parts.push('该臂最优')
      if (item.parent) parts.push('基于 ' + (item.parent === 'seed' ? '初始版本' : item.parent))
      return parts.join(' · ')
    }

    function ValidationPanel(props) {
      const sessionId = String(props.sessionId || '')
      const records = props.records || []
      const boot = props.boot || null
      const rpc = props.rpc
      const trials = React.useMemo(function () {
        return records.filter(function (row) { return row && row.kind === 'trial' })
      }, [records])
      const [trialKey, setTrialKey] = React.useState('')
      const [detail, setDetail] = React.useState(null)
      const [detailPhase, setDetailPhase] = React.useState('idle')
      const [detailError, setDetailError] = React.useState('')
      const [candidateId, setCandidateId] = React.useState('')
      const [candidateArm, setCandidateArm] = React.useState('')
      const [candidateRead, setCandidateRead] = React.useState(null)
      const [candidateText, setCandidateText] = React.useState('')
      const [fromState, setFromState] = React.useState(false)
      const [sourceRevision, setSourceRevision] = React.useState('')
      const [summary, setSummary] = React.useState('')
      const [expected, setExpected] = React.useState('')
      const [risk, setRisk] = React.useState('低')
      const [rollback, setRollback] = React.useState('恢复原文件')
      const [selectedSamples, setSelectedSamples] = React.useState([])
      const [output, setOutput] = React.useState('')
      const [judge, setJudge] = React.useState('')
      const [runner, setRunner] = React.useState('')
      const [policy, setPolicy] = React.useState('')
      const [advanced, setAdvanced] = React.useState(false)
      const [saving, setSaving] = React.useState(false)
      const [saveError, setSaveError] = React.useState('')
      const [saveNotice, setSaveNotice] = React.useState('')
      const [saved, setSaved] = React.useState(null)
      const [confirmFull, setConfirmFull] = React.useState(false)
      const [hintTask, setHintTask] = React.useState(null)
      const [loadedProposal, setLoadedProposal] = React.useState(null)
      const [readError, setReadError] = React.useState('')
      const [confirmDerived, setConfirmDerived] = React.useState(false)
      const [manualText, setManualText] = React.useState(false)

      const trial = trials.find(function (row) { return row.key === trialKey }) || null
      const trialItem = (trial && trial.item) || {}
      const search = (detail && detail.search) || {}
      const candidates = React.useMemo(function () {
        const seen = {}
        const rows = []
        for (const item of (search.candidates || [])) {
          const id = String(item.candidate_id || '')
          const identity = JSON.stringify([String(item.arm || ''), id])
          if (!id || seen[identity]) continue
          seen[identity] = true
          rows.push(item)
        }
        return rows
      }, [search.candidates])
      const selectedCandidate = candidates.find(function (item) {
        return String(item.candidate_id) === String(candidateId) && String(item.arm || '') === candidateArm
      }) || null
      const sampleRows = ((boot && boot.samples) || []).filter(function (item) {
        return item && item.path && item.purpose === 'evaluation' && item.status === 'active'
      })
      const candidateKind = (candidateRead && candidateRead.textKind) || ''
      const needsExpansion = Boolean(candidateRead && candidateRead.text
        && candidateKind === 'hint' && !manualText)

      React.useEffect(function () {
        if (!trials.length) {
          setTrialKey('')
          return
        }
        setTrialKey(function (current) {
          return trials.some(function (row) { return row.key === current })
            ? current : trials[0].key
        })
      }, [trials])

      React.useEffect(function () {
        if (!trialKey || typeof rpc !== 'function') {
          setDetail(null)
          setDetailPhase('idle')
          return undefined
        }
        let alive = true
        setDetailPhase('loading')
        setDetailError('')
        setDetail(null)
        setCandidateId('')
        setCandidateRead(null)
        setConfirmFull(false)
        setHintTask(null)
        setLoadedProposal(null)
        setReadError('')
        setConfirmDerived(false)
        setManualText(false)
        setSaved(null)
        rpc('rsi-detail', { sessionId: sessionId, experimentId: trialKey }).then(function (data) {
          if (!alive) return
          setDetail(data)
          setDetailPhase('ready')
          const rows = (data && data.search && data.search.candidates) || []
          const first = rows.find(function (item) { return item && item.candidate_id })
          setCandidateId(first ? String(first.candidate_id) : '')
          setCandidateArm(first ? String(first.arm || '') : '')
          setSourceRevision(String(
            (trialItem.source && trialItem.source.source_revision)
              || (data && data.search && data.search.source_revision) || ''))
        }).catch(function (failure) {
          if (!alive) return
          setDetailPhase('error')
          setDetailError(String((failure && failure.message) || failure))
        })
        return function () { alive = false }
      }, [trialKey, sessionId, rpc])

      React.useEffect(function () {
        if (!trialKey || !candidateId || !selectedCandidate || !search.target) {
          setCandidateRead(null)
          setCandidateText('')
          setFromState(false)
          return undefined
        }
        let alive = true
        setCandidateRead({ state: 'loading' })
        setSaveError('')
        setSaveNotice('')
        setConfirmFull(false)
        setHintTask(null)
        setLoadedProposal(null)
        setReadError('')
        setConfirmDerived(false)
        setManualText(false)
        setSaved(null)
        prepRpc(sessionId, 'candidate-read', {
          experimentId: String(trialItem.experimentId || ''),
          candidateId: String(candidateId),
          target: String(search.target || ''),
          component: String(search.component || ''),
          sourceRevision: String(sourceRevision || ''),
          textDigest: String(selectedCandidate.text_digest || ''),
          arm: String(selectedCandidate.arm || ''),
        }).then(function (data) {
          if (!alive) return
          setCandidateRead(data || {})
          if (data && data.text) {
            setCandidateText(splitCandidateText(data.text))
            setFromState(true)
          } else {
            setCandidateText('')
            setFromState(false)
          }
        }).catch(function (failure) {
          if (!alive) return
          setCandidateRead({ ok: false, errors: [String((failure && failure.message) || failure)] })
          setCandidateText('')
          setFromState(false)
        })
        return function () { alive = false }
      }, [trialKey, candidateId, candidateArm, sourceRevision, sessionId, search.target, search.component])

      function toggleSample(id) {
        setSelectedSamples(function (current) {
          return current.indexOf(id) >= 0
            ? current.filter(function (item) { return item !== id })
            : current.concat([id])
        })
      }

      function save() {
        setSaveError('')
        setSaveNotice('')
        if (!candidateText.trim()) {
          setSaveError('候选正文为空；先读取或粘贴完整正文。')
          return
        }
        if (!summary.trim() || !expected.trim() || !risk.trim() || !rollback.trim()) {
          setSaveError('summary / expected / risk / rollback 都要填写。')
          return
        }
        if (!selectedSamples.length) {
          setSaveError('至少选择一条验证样本。')
          return
        }
        if (needsExpansion) {
          setSaveError('这是搜索短提示，不是完整替换文本；先点「生成扩写指令」交给 Agent。')
          return
        }
        if (!confirmFull) {
          setSaveError('请先确认这段候选正文是完整替换文本。')
          return
        }
        const samples = sampleRows.filter(function (item) {
          return selectedSamples.indexOf(item.id) >= 0
        }).map(function (item) { return item.path })
        setSaving(true)
        prepRpc(sessionId, 'validation-save', {
          experimentId: String(trialItem.experimentId || ''),
          runId: String(search.run_id || ''),
          candidateId: String(candidateId),
          candidateText: candidateText,
          textDigest: String((selectedCandidate && selectedCandidate.text_digest) || ''),
          arm: String((selectedCandidate && selectedCandidate.arm) || ''),
          target: String(search.target || ''),
          component: String(search.component || ''),
          sourceRevision: sourceRevision,
          summary: summary, expected: expected, risk: risk, rollback: rollback,
          samples: samples, output: output.trim(),
          judge: judge.trim(), runner: runner.trim(), policy: policy.trim(),
          confirmFull: true,
        }).then(function (data) {
          if (!data || !data.ok) {
            setSaveError(((data && data.errors) || []).join('；')
              || (data && data.error && data.error.message) || '验证配置保存失败')
            return
          }
          setSaved(data)
        }).catch(function (failure) {
          setSaveError(String((failure && failure.message) || failure))
        }).finally(function () { setSaving(false) })
      }

      function selectedSamplePaths() {
        return sampleRows.filter(function (item) {
          return selectedSamples.indexOf(item.id) >= 0
        }).map(function (item) { return item.path })
      }

      function createHintTask() {
        setSaveError('')
        setSaveNotice('')
        if (!selectedSamples.length) {
          setSaveError('至少选择一条验证样本。')
          return
        }
        const id = 'hint-' + String(candidateId || 'candidate').replace(/[^A-Za-z0-9._-]+/g, '-')
          + '-' + Date.now().toString(36)
        prepRpc(sessionId, 'validation-task', {
          id: id,
          experimentId: String(trialItem.experimentId || ''),
          runId: String(search.run_id || ''),
          candidateId: String(candidateId),
          text: candidateText,
          textDigest: String((selectedCandidate && selectedCandidate.text_digest) || ''),
          arm: String((selectedCandidate && selectedCandidate.arm) || ''),
          target: String(search.target || ''),
          component: String(search.component || ''),
          sourceRevision: sourceRevision,
          samples: selectedSamplePaths(), output: output.trim(),
          judge: judge.trim(), runner: runner.trim(), policy: policy.trim(),
        }).then(function (data) {
          if (!data || !data.ok) {
            setSaveError(((data && data.errors) || []).join('；') || '扩写任务生成失败')
            return
          }
          setHintTask(data)
          setLoadedProposal(null)
          setSaveNotice('扩写任务已生成；让 Agent 写完后点「读取 proposal」。')
        }).catch(function (failure) {
          setSaveError(String((failure && failure.message) || failure))
        })
      }

      function readProposal() {
        if (!hintTask) return
        setReadError('')
        setLoadedProposal(null)
        prepRpc(sessionId, 'validation-read', { id: hintTask.id }).then(function (data) {
          if (!data || !data.ok) {
            setReadError(((data && data.errors) || []).join('；') || 'proposal 读不出')
            return
          }
          setLoadedProposal(data)
          setConfirmDerived(false)
        }).catch(function (failure) {
          setReadError(String((failure && failure.message) || failure))
        })
      }

      function finalizeProposal() {
        if (!hintTask || !loadedProposal) return
        if (!confirmDerived) {
          setReadError('请先确认这是扩写后的完整候选。')
          return
        }
        setReadError('')
        prepRpc(sessionId, 'validation-finalize', {
          id: hintTask.id, samples: selectedSamplePaths(), output: output.trim(),
          judge: judge.trim(), runner: runner.trim(), policy: policy.trim(),
        }).then(function (data) {
          if (!data || !data.ok) {
            setReadError(((data && data.errors) || []).join('；') || '验证指令生成失败')
            return
          }
          setSaved(data)
          setSaveNotice('验证指令已生成。')
        }).catch(function (failure) {
          setReadError(String((failure && failure.message) || failure))
        })
      }

      function startSession() {
        if (!saved || !saved.instruction) return
        const result = startAgentSession(saved.instruction, boot && boot.root)
        setSaveNotice(agentSessionNotice(result))
      }

      function copyInstruction() {
        if (!saved || !saved.instruction) return
        setSaveNotice(copyText(saved.instruction) ? '完整指令已复制。'
          : '复制失败；请展开下方指令手动选择。')
      }

      if (!trials.length) {
        return h('div', { class: 'rsi-empty' },
          '还没有可用的算法试跑。',
          h('p', { class: 'rsi-text' },
            '验证实验从一条搜索候选开始；先跑一次算法试跑，或在资源管理里确认准备包状态。'))
      }

      return h('div', { class: 'rsi-validation' },
        h('div', { class: 'rsi-exp-head' },
          h('div', null,
            h('h2', { class: 'rsi-h2' }, '验证实验'),
            h('p', { class: 'rsi-meta' },
              '从算法试跑选一条候选，生成 proposal；验证实验仍由 Agent 在会话里执行。'),
          ),
          h('details', { class: 'rsi-help' },
            h('summary', { class: 'rsi-help-btn', title: '查看候选正文说明' }, '?'),
            h('div', { class: 'rsi-help-panel' },
              h('h4', { class: 'rsi-h4' }, '候选正文是什么'),
              h('p', { class: 'rsi-hint' },
                '是 proposal candidate.new_text 的完整候选文本，不是摘要、不是 diff。'
                + ' modify 还需要 old_text：目标文件里被替换的原文片段；本页按来源提交自动读取。'),
              h('p', { class: 'rsi-hint' },
                '优先从搜索 state 的 candidates[].text 读；读不到就从搜索工作区/Agent 取，或手工粘贴。'
                + ' 粘贴后会用 sha256 与记录的 text_digest 比对，不一致不能生成 proposal。'),
            ),
          ),
        ),
        h('div', { class: 'rsi-card' },
          h('div', { class: 'rsi-field' },
            h('span', null, '来源算法试跑'),
            h('select', {
              class: 'rsi-select', value: trialKey,
              onChange: function (event) { setTrialKey(event.target.value) },
            }, trials.map(function (row) {
              return h('option', { key: row.key, value: row.key },
                String((row.item && row.item.title) || row.key)
                + ' · ' + String((row.item && row.item.experimentId) || ''))
            })),
          ),
          detailPhase === 'loading' ? h('p', { class: 'rsi-hint' }, '正在读取候选…') : null,
          detailError ? h('p', { class: 'rsi-warn' }, detailError) : null,
          h('div', { class: 'rsi-two' },
            h('label', { class: 'rsi-field' },
              h('span', null, '候选'),
              h('select', {
                class: 'rsi-select', value: JSON.stringify([candidateArm, candidateId]),
                onChange: function (event) {
                  const identity = JSON.parse(event.target.value)
                  setCandidateArm(identity[0]); setCandidateId(identity[1])
                },
              }, candidates.map(function (item) {
                const identity = JSON.stringify([String(item.arm || ''), String(item.candidate_id)])
                return h('option', { key: identity, value: identity },
                  validationCandidateLabel(item, search.rounds || []))
              })),
            ),
            h('label', { class: 'rsi-field' },
              h('span', null, '来源提交'),
              h('input', {
                class: 'rsi-input', value: sourceRevision,
                onChange: function (event) { setSourceRevision(event.target.value) },
                placeholder: '搜索记录的 source_revision',
              }),
            ),
          ),
          candidateRead && candidateRead.ok && selectedCandidate ? h('button', {
            class: 'rsi-btn', type: 'button',
            onClick: async function () {
              try {
                const result = await prepRpc(sessionId, 'candidate-fork', {
                  experimentId: String(trialItem.experimentId || ''), candidateId: String(candidateId),
                  target: String(search.target || ''), component: String(search.component || ''),
                  sourceRevision: String(sourceRevision || ''), textDigest: String(selectedCandidate.text_digest || ''),
                  arm: String(selectedCandidate.arm || ''),
                })
                if (!result.ok) throw new Error((result.errors || []).join('；') || '派生失败')
                const next = Object.assign(prepDefaultDraft(boot), result.draftPatch)
                if (props.onOpenPrepare) {
                  props.onOpenPrepare({ draft: next, label: '候选 ' + String(selectedCandidate.arm || '') + '/' + String(candidateId) })
                }
              } catch (failure) { setSaveError(String(failure.message || failure)) }
            },
          }, '以此候选新建演进实验') : null,
          candidateRead && candidateRead.state === 'loading'
            ? h('p', { class: 'rsi-hint' }, '正在读取候选正文…') : null,
          candidateRead && candidateRead.ok === false
            ? h('div', { class: 'rsi-warn' },
              h('p', null, (candidateRead.errors || []).join('；')),
              candidateRead.statePath ? h('p', { class: 'rsi-hint' },
                'state：' + String(candidateRead.statePath)) : null,
              h('div', { class: 'rsi-actions' },
                h('button', {
                  class: 'rsi-btn', type: 'button',
                  onClick: function () {
                    setSaveNotice(copyText(candidateTakeInstruction({
                      experimentId: trialItem.experimentId,
                      runId: search.run_id,
                      candidateId: candidateId,
                      statePath: candidateRead.statePath,
                    })) ? '取正文指令已复制。' : '复制失败。')
                  },
                }, '复制取正文指令'),
              )) : null,
          candidateRead && candidateRead.text && candidateKind
            ? h('p', { class: needsExpansion ? 'rsi-warn' : 'rsi-hint' },
              (candidateKind === 'full' ? '完整替换文本：'
                : candidateKind === 'hint'
                  ? (manualText ? '原候选是搜索短提示；你已手工编辑，保存时按完整文本重新检查。'
                    : '搜索短提示：')
                  : '无法自动判断，请确认：')
              + String(candidateRead.textKindReason || ''))
            : null,
          needsExpansion ? h('div', { class: 'rsi-warn' },
            h('p', null,
              '这段正文是搜索短提示，不是完整替换文本；不能直接生成 proposal。'),
            h('p', { class: 'rsi-hint' },
              '先生成扩写指令，让 Agent 读目标文件并写出完整 new_text/proposal.json，再回页面读取。'),
            h('div', { class: 'rsi-actions' },
              h('button', { class: 'rsi-btn rsi-btn-primary', type: 'button',
                onClick: createHintTask }, '生成扩写指令'),
            ),
          ) : null,
          h('label', { class: 'rsi-field' },
            h('span', null,
              '候选正文 new_text',
              fromState ? h('span', { class: 'rsi-src' }, ' 已从 state 读取') : null),
            h('textarea', {
              class: 'rsi-input rsi-textarea', rows: 12, value: candidateText,
              placeholder: '粘贴这条候选的完整 new_text；不是摘要，也不是 diff。',
              onChange: function (event) {
                setCandidateText(event.target.value)
                setFromState(false)
                setManualText(true)
                setConfirmFull(false)
              },
            }),
          ),
          candidateRead && candidateRead.digestMatch === false
            ? h('p', { class: 'rsi-warn' }, '候选正文摘要与记录不一致，保存会被阻断。')
            : null,
          candidateRead && candidateRead.file
            ? h('p', { class: 'rsi-hint' },
              '目标文件：' + String(candidateRead.file)
              + ' · old_text 自动取来源提交'
              + (candidateRead.fileChars === null ? '（读不到，保存会被阻断）' : ''))
            : null,
          candidateText.trim() && !needsExpansion
            ? h('label', { class: 'rsi-check' },
              h('input', {
                type: 'checkbox', checked: confirmFull,
                onChange: function (event) { setConfirmFull(event.target.checked) },
              }),
              '我确认这段候选正文是完整替换文本，不是摘要或 diff',
            ) : null,
        ),
        h('div', { class: 'rsi-card' },
          h('h3', { class: 'rsi-h3' }, 'Proposal 摘要'),
          h('p', { class: 'rsi-hint' },
            '候选正文与 old_text 由页面校验；这里只填需要人判断的字段。'),
          h('div', { class: 'rsi-two' },
            h('label', { class: 'rsi-field' },
              h('span', null, 'summary *'),
              h('input', { class: 'rsi-input', value: summary,
                onChange: function (event) { setSummary(event.target.value) } })),
            h('label', { class: 'rsi-field' },
              h('span', null, 'expected *'),
              h('input', { class: 'rsi-input', value: expected,
                onChange: function (event) { setExpected(event.target.value) } })),
            h('label', { class: 'rsi-field' },
              h('span', null, 'risk *'),
              h('input', { class: 'rsi-input', value: risk,
                onChange: function (event) { setRisk(event.target.value) } })),
            h('label', { class: 'rsi-field' },
              h('span', null, 'rollback *'),
              h('input', { class: 'rsi-input', value: rollback,
                onChange: function (event) { setRollback(event.target.value) } })),
          ),
        ),
        h('div', { class: 'rsi-card' },
          h('h3', { class: 'rsi-h3' }, '验证配置'),
          h('p', { class: 'rsi-hint' },
            '只接受 purpose=evaluation 的 active 样本；judge/runner/policy 可留空，由 Agent 在会话里补。'),
          h('div', { class: 'rsi-sample-list' },
            sampleRows.length ? sampleRows.map(function (item) {
              return h('label', { class: 'rsi-check', key: item.id },
                h('input', {
                  type: 'checkbox', checked: selectedSamples.indexOf(item.id) >= 0,
                  onChange: function () { toggleSample(item.id) },
                }),
                String(item.id) + ' · ' + String(item.title || '') + ' · ' + String(item.path),
              )
            }) : h('p', { class: 'rsi-hint' }, '没有可选的 evaluation active 样本。'),
          ),
          h('div', { class: 'rsi-two' },
            h('label', { class: 'rsi-field' },
              h('span', null, '输出目录（可选）'),
              h('input', { class: 'rsi-input', value: output,
                placeholder: '默认：验证工作目录/flow',
                onChange: function (event) { setOutput(event.target.value) } })),
            h('label', { class: 'rsi-field' },
              h('span', null, '高级配置'),
              h('button', { class: 'rsi-btn', type: 'button',
                onClick: function () { setAdvanced(!advanced) },
              }, advanced ? '收起 judge / runner' : '展开 judge / runner')),
          ),
          advanced ? h('div', { class: 'rsi-two' },
            h('label', { class: 'rsi-field' },
              h('span', null, 'judge.json 路径'),
              h('input', { class: 'rsi-input', value: judge,
                onChange: function (event) { setJudge(event.target.value) } })),
            h('label', { class: 'rsi-field' },
              h('span', null, 'runner argv（JSON）'),
              h('input', { class: 'rsi-input', value: runner,
                onChange: function (event) { setRunner(event.target.value) } })),
            h('label', { class: 'rsi-field' },
              h('span', null, 'policy.yaml 路径'),
              h('input', { class: 'rsi-input', value: policy,
                onChange: function (event) { setPolicy(event.target.value) } })),
          ) : null,
          h('div', { class: 'rsi-actions' },
            h('button', {
              class: 'rsi-btn rsi-btn-primary', type: 'button',
              disabled: saving || needsExpansion || !confirmFull,
              onClick: save,
            }, saving ? '正在生成…'
              : (needsExpansion ? '先扩写为完整候选' : '生成 proposal 与验证指令')),
          ),
          saveError ? h('p', { class: 'rsi-warn' }, saveError) : null,
          saveNotice ? h('p', { class: 'rsi-hint' }, saveNotice) : null,
        ),
        hintTask ? h('div', { class: 'rsi-card' },
          h('h3', { class: 'rsi-h3' }, '扩写任务'),
          h('p', { class: 'rsi-hint' },
            String(hintTask.id) + ' · ' + String(hintTask.dir)
            + ' · proposal 路径：' + String(hintTask.proposalPath || '')),
          h('div', { class: 'rsi-actions' },
            h('button', {
              class: 'rsi-btn rsi-btn-primary', type: 'button',
              onClick: function () {
                const result = startAgentSession(hintTask.instruction, boot && boot.root)
                setSaveNotice(agentSessionNotice(result))
              },
            }, '新建会话并填入扩写指令'),
            h('button', { class: 'rsi-btn', type: 'button',
              onClick: function () {
                setSaveNotice(copyText(hintTask.instruction) ? '扩写指令已复制。' : '复制失败。')
              },
            }, '复制扩写指令'),
            h('button', { class: 'rsi-btn', type: 'button', onClick: readProposal },
              '读取 proposal'),
          ),
          h('details', { class: 'rsi-fold' },
            h('summary', null, '查看扩写指令'),
            h('pre', { class: 'rsi-pre rsi-pre-sm' }, String(hintTask.instruction || '')),
          ),
          readError ? h('p', { class: 'rsi-warn' }, readError) : null,
          loadedProposal ? h('div', { class: 'rsi-prep-block' },
            h('h4', { class: 'rsi-h4' }, '读取到的 proposal'),
            h('p', { class: 'rsi-hint' },
              '目标文件：' + String((loadedProposal.candidate || {}).file || '—')
              + ' · new_text ' + String((loadedProposal.candidate || {}).new_text || '').length + ' 字符'
              + ' · 这是扩写后的新候选，不是原搜索候选。'),
            h('pre', { class: 'rsi-pre rsi-pre-sm' },
              String((loadedProposal.candidate || {}).new_text || '').slice(0, 2000)),
            h('label', { class: 'rsi-check' },
              h('input', {
                type: 'checkbox', checked: confirmDerived,
                onChange: function (event) { setConfirmDerived(event.target.checked) },
              }),
              '我确认这是 Agent 扩写后的完整候选，验证对象是它，不是原搜索候选',
            ),
            h('div', { class: 'rsi-actions' },
              h('button', {
                class: 'rsi-btn rsi-btn-primary', type: 'button',
                onClick: finalizeProposal,
              }, '生成验证指令'),
            ),
          ) : null,
        ) : null,
        saved ? h('div', { class: 'rsi-card' },
          h('h3', { class: 'rsi-h3' }, '已生成验证配置'),
          h('p', { class: 'rsi-hint' },
            String(saved.id) + ' · ' + String(saved.dir) + ' · 输出：' + String(saved.output)),
          h('div', { class: 'rsi-actions' },
            h('button', { class: 'rsi-btn rsi-btn-primary', type: 'button',
              onClick: startSession }, '新建会话并填入指令'),
            h('button', { class: 'rsi-btn', type: 'button',
              onClick: copyInstruction }, '复制完整指令'),
          ),
          h('details', { class: 'rsi-fold' },
            h('summary', null, '查看完整指令'),
            h('pre', { class: 'rsi-pre rsi-pre-sm' }, String(saved.instruction || '')),
          ),
        ) : null,
      )
    }

    function algorithmTask(text) {
      const name = String(text || '').trim() || '<算法名或论文链接>'
      return [
        '接入搜索算法：' + name,
        '',
        '按 skills/integrate-algorithm 的流程做：',
        '1. 读论文与参考实现，映射成本仓的 evaluate / reflect / optimize 等动作；',
        '2. 新增 scripts/evolve/loops/<name>.py；',
        '3. 在 scripts/evolve/loops/registry.py 登记 LoopSpec；',
        '4. 新增 config/rsi/recipes/<name>.yaml，roles 必须等于该循环的 required_roles；',
        '5. 跑 tests/self_evolution/test_loop_contract.py 与 test_recipes.py；',
        '6. 补 docs/guide/algorithm-recipes.md 的算法表。',
        '',
        '验收：loop_ids() 含新 id；recipe 校验通过；两个测试全绿；之后在新建实验的算法下拉里可选。',
      ].join('\n')
    }

    function ResourcesPanel(props) {
      const sessionId = props.sessionId || ''
      const boot = props.boot || {}
      const [kind, setKind] = React.useState('trace')
      const [arg, setArg] = React.useState('')
      const [algorithm, setAlgorithm] = React.useState('')
      const [notice, setNotice] = React.useState('')
      const [preview, setPreview] = React.useState(null)
      const [previewError, setPreviewError] = React.useState('')
      const [previewBusy, setPreviewBusy] = React.useState(false)
      const [preps, setPreps] = React.useState([])
      const [prepError, setPrepError] = React.useState('')
      const [prepBusy, setPrepBusy] = React.useState('')
      const [prepDetail, setPrepDetail] = React.useState(null)
      const [prepLimit, setPrepLimit] = React.useState(50)
      const [policyCommand, setPolicyCommand] = React.useState('')
      const samples = boot.samples || []
      const loops = boot.loops || []
      const policies = boot.proposalPolicies || []
      const recipes = boot.recipes || []
      const sources = boot.sampleSources || []
      const current = SAMPLE_COMMANDS.find(function (item) { return item.id === kind }) || SAMPLE_COMMANDS[0]
      const command = current.template(String(arg || '').trim() || current.arg)

      function loadPreps() {
        setPrepError('')
        prepRpc(sessionId, 'preps').then(function (data) {
          if (data && data.ok) setPreps(data.preps || [])
          else setPrepError((data && data.error && data.error.message) || '实验配置包读不出')
        }).catch(function (failure) {
          setPrepError(String((failure && failure.message) || failure))
        })
      }

      React.useEffect(loadPreps, [sessionId])
      React.useEffect(function () {
        if (preview && typeof document !== 'undefined') {
          const heading = document.getElementById('rsi-material-preview')
          if (heading) heading.focus()
        }
      }, [preview])
      React.useEffect(function () { if (props.prepId) openPrep(props.prepId) }, [props.prepId])
      React.useEffect(function () {
        if (prepDetail && typeof document !== 'undefined') {
          const heading = document.getElementById('rsi-prep-detail')
          if (heading) heading.focus()
        }
      }, [prepDetail])

      function openPrep(id) {
        setPrepBusy(id)
        setPrepError('')
        prepRpc(sessionId, 'prep-load', { id: id, reuse: false }).then(function (data) {
          if (data && data.ok) {
            setPrepDetail(data)
            return
          }
          if (data && data.prep) {
            setPrepDetail({
              prep: data.prep,
              package: { files: data.prep.files || {}, task: '' },
              warnings: [],
            })
          }
          setPrepError((data && data.errors || []).join('；')
            || (data && data.error && data.error.message) || '实验配置包打开失败')
        }).catch(function (failure) {
          setPrepError(String((failure && failure.message) || failure))
        }).finally(function () { setPrepBusy('') })
      }

      function applyPrep(id) {
        setPrepBusy(id)
        setPrepError('')
        prepRpc(sessionId, 'prep-load', { id: id }).then(function (data) {
          if (!data || !data.ok) {
            setPrepError((data && data.errors || []).join('；')
              || (data && data.error && data.error.message) || '实验配置包应用失败')
            return
          }
          savePrepDraft(data.draft, boot.root)
          setPrepDetail(data)
          if (props.onOpenPrepare) props.onOpenPrepare({ draft: data.draft, step: 'algorithm', label: '实验配置包 ' + id })
        }).catch(function (failure) {
          setPrepError(String((failure && failure.message) || failure))
        }).finally(function () { setPrepBusy('') })
      }
      function fillSample() {
        setNotice(fillNotice(fillComposer(command)))
      }
      function fillAlgorithm() {
        setNotice(fillNotice(fillComposer(algorithmTask(algorithm))))
      }
      const algorithmRows = loops.map(function (item) {
        return {
          id: item.id, version: item.version, kind: item.kind,
          targets: item.targets || [], roles: item.roles || [],
          recipes: recipes.filter(function (recipe) {
            return String(recipe.loop) === String(item.id)
          }).map(function (recipe) { return String(recipe.id) }),
          policy: false, command: '',
        }
      }).concat(policies.map(function (item) {
        return {
          id: item.id, version: '', kind: 'proposal policy / non-native',
          targets: [], roles: [], recipes: [], policy: true,
          command: String(item.command || ''),
        }
      }))

      function previewSample(id) {
        setPreviewError(''); setPreview(null); setPreviewBusy(true)
        prepRpc(sessionId, 'read', { kind: 'sample', id: id }).then(function (data) {
          if (data && data.ok) setPreview(data.sample || null)
          else setPreviewError((data && data.error && data.error.message) || '样本读不出')
        }).catch(function (failure) {
          setPreviewError(String((failure && failure.message) || failure))
        }).finally(function () { setPreviewBusy(false) })
      }
      return h('div', { class: 'rsi-prep' },
        h('div', { class: 'rsi-prep-head' },
          h('div', null,
            h('h2', { class: 'rsi-h2' }, '资源管理'),
            h('p', { class: 'rsi-meta' },
              '样本 ' + String(samples.length) + ' 条 · 算法 ' + String(loops.length + policies.length)
              + ' 个 · recipe ' + String(recipes.length) + ' 份'),
          ),
        ),
        h('p', { class: 'rsi-scope' },
          '样本与算法来自运行时样本库、eval/samples 与算法注册表。这两页只读；接入动作只生成命令或任务卡，写入由会话里的 agent 做。'),
        h('div', { class: 'rsi-material-grid' },
          h('section', { class: 'rsi-card' },
            h('h3', { class: 'rsi-h3' }, '样本一览'),
            h('p', { class: 'rsi-hint' }, '共 ' + samples.length + ' 条；先按用途选材料，再查看评分依据。'),
            ['evaluation', 'regression', 'test', 'holdout', 'other'].map(function (purpose) {
              const own = samples.filter(function (item) { return purpose === 'other'
                ? ['evaluation', 'regression', 'test', 'holdout'].indexOf(item.purpose) < 0 : item.purpose === purpose })
              if (!own.length) return null
              return h('section', { key: purpose }, h('h4', null, prepWord(PREP_PURPOSE_LABEL, purpose) + ' · ' + own.length + ' 条'),
                h('div', { class: 'rsi-material-list' }, own.map(function (item) {
                  return h('button', { key: item.id, type: 'button', class: 'rsi-link-row',
                    onClick: function () { previewSample(item.id) } }, String(item.id) + ' · ' + String(item.title || ''))
                })))
            })),
          h('section', { class: 'rsi-card rsi-material-detail' },
            h('h3', { id: 'rsi-material-preview', tabIndex: -1 }, preview ? '样本 ' + preview.id + ' 预览' : '查看实际样本'),
            previewBusy ? h('p', { role: 'status' }, '正在读取样本…') : null,
            previewError ? h('p', { role: 'alert' }, previewError) : null,
            preview ? h('div', null,
              h('p', { class: 'rsi-hint' }, preview.nonDiagnostic ? '读数核对或交互质量材料，不是诊断任务。' : '诊断材料；是否适合评估还需核对标准答案和评分要求。'),
              h('dl', { class: 'rsi-kv' }, [
                ['用途', prepWord(PREP_PURPOSE_LABEL, preview.purpose)], ['来源', JSON.stringify(preview.source || preview.origin || '未记录')],
                ['文件路径', preview.path || '未记录'], ['样本版本', preview.version || '未记录'],
                ['标准答案', preview.hasGroundTruth ? '有' : '未记录'], ['答案访问', preview.answerAccess || '未记录'],
                ['评分标准', JSON.stringify(preview.rubric || {})], ['期望字段', (preview.expectedKeys || []).join('、') || '未记录'],
              ].map(function (row) { return h('div', { class: 'rsi-kv-row', key: row[0] }, h('dt', null, row[0]), h('dd', null, row[1])) })),
              h('button', { class: 'rsi-btn rsi-btn-primary', type: 'button', disabled: ['test', 'holdout'].indexOf(preview.purpose) >= 0,
                onClick: function () { if (props.onOpenPrepare) props.onOpenPrepare({
                  draft: { samples: { eval: [preview.id] } }, step: 'samples', label: '材料 ' + preview.id }) } }, '用于新实验'),
              h('h4', null, '样本输入'), h('pre', { class: 'rsi-pre' }, JSON.stringify(preview.input, null, 2)),
              h('details', { class: 'rsi-fold' }, h('summary', null, '标准答案与评估依据'),
                h('pre', { class: 'rsi-pre' }, preview.expected === null ? '测试或封存答案不向搜索展示。' : JSON.stringify(preview.expected || {}, null, 2))),
              preview.objectType === 'trace' && typeof preview.source === 'string' ? h(EvidenceButton, {
                sessionId: sessionId, current: true, traceId: preview.source.replace(/^.*[\\/]/, '').replace(/\.yaml$/, ''), step: 1 }) : null,
            ) : h('p', null, '从左侧选择一条样本；测试和封存用途不能用于搜索。'))),
        h('div', { class: 'rsi-prep-card rsi-card' },
          h('h3', { class: 'rsi-h3' }, '算法一览'),
          algorithmRows.length ? h('div', { class: 'rsi-table-wrap', tabIndex: 0, role: 'region',
                                            'aria-label': '算法列表' },
            h('table', { class: 'rsi-table' },
              h('thead', null, h('tr', null,
                h('th', { scope: 'col' }, '算法'),
                h('th', { scope: 'col' }, '类型'),
                h('th', { scope: 'col' }, '目标 / 角色'),
                h('th', { scope: 'col' }, '参数模板'),
                h('th', { scope: 'col' }, '操作'),
              )),
              h('tbody', null, algorithmRows.map(function (item) {
                return h('tr', { key: item.id },
                  h('td', null, String(item.id) + (item.version ? ' · ' + String(item.version) : '')),
                  h('td', null, prepWord(PREP_LOOP_KIND_LABEL, item.kind)),
                  h('td', null, (item.targets.map(function (id) { return prepWord(PREP_TARGET_LABEL, id) }).join('、') || '—') + ' / '
                    + (item.roles.map(function (id) { return prepWord(PREP_ROLE_LABEL, id) }).join('、') || '—')),
                  h('td', null, item.recipes.join('、') || '—'),
                  h('td', null, item.policy ? h('button', {
                    class: 'rsi-link', type: 'button',
                    onClick: function () { setPolicyCommand(item.command) },
                  }, '查看命令') : '—'),
                )
              })),
            )) : h('p', { class: 'rsi-hint' }, '没有已登记的算法。'),
          policyCommand ? h('div', { class: 'rsi-prep-block' },
            h('h4', { class: 'rsi-h4' }, '非原生策略命令'),
            h('pre', { class: 'rsi-pre rsi-pre-sm' }, policyCommand),
          ) : null,
        ),
        h('div', { class: 'rsi-prep-card rsi-card' },
          h('h3', { class: 'rsi-h3' }, '实验配置包一览'),
          h('p', { class: 'rsi-hint' },
            '本地运行时实验配置包；打开保留原包与原执行指令；复制为新实验才创建新草稿，不自动开跑。'),
          preps.length ? h('div', { class: 'rsi-table-wrap', tabIndex: 0, role: 'region',
                                    'aria-label': '实验配置包列表' },
            h('table', { class: 'rsi-table' },
              h('thead', null, h('tr', null,
                h('th', { scope: 'col' }, '实验配置包'),
                h('th', { scope: 'col' }, '类型'),
                h('th', { scope: 'col' }, '创建时间'),
                h('th', { scope: 'col' }, '算法 / 策略'),
                h('th', { scope: 'col' }, '改进对象'),
                h('th', { scope: 'col' }, '状态'),
                h('th', { scope: 'col' }, '操作'),
              )),
              h('tbody', null, preps.slice(0, prepLimit).map(function (item) {
                return h('tr', { key: item.id },
                  h('td', null, h('button', {
                    class: 'rsi-link', type: 'button',
                    onClick: function () { openPrep(item.id) },
                  }, String(item.id))),
                  h('td', null, String(item.kind)),
                  h('td', null, formatAt(item.createdAt)),
                  h('td', null, String(item.loop || item.policy || '—')),
                  h('td', null, prepWord(PREP_TARGET_LABEL, item.target) || '—'),
                  h('td', null, item.broken ? '损坏' : ({
                    new: '未运行', running: '进行中', done: '已完成',
                  }[item.status] || String(item.status || '—'))),
                  h('td', null,
                    h('button', {
                      class: 'rsi-link', type: 'button', disabled: prepBusy !== '',
                      onClick: function () { openPrep(item.id) },
                    }, '打开'),
                    ' ',
                    h('button', {
                      class: 'rsi-link', type: 'button',
                      disabled: prepBusy !== '' || item.broken,
                      onClick: function () { applyPrep(item.id) },
                    }, '复制为新实验')),
                )
              })),
            )) : h('p', { class: 'rsi-hint' }, '还没有本地实验配置包。'),
          preps.length > prepLimit ? h('div', { class: 'rsi-actions' },
            h('button', {
              class: 'rsi-btn', type: 'button',
              onClick: function () { setPrepLimit(prepLimit + 50) },
            }, '加载更多（还有 ' + String(preps.length - prepLimit) + ' 个）'),
          ) : null,
          prepError ? h('p', { class: 'rsi-warn' }, prepError) : null,
          prepDetail ? h('div', { class: 'rsi-prep-block' },
            h('h4', { class: 'rsi-h4', id: 'rsi-prep-detail', tabIndex: -1 }, '实验配置包 ' + String(prepDetail.prep.id) + ' 概览'),
            h('p', { class: 'rsi-hint' },
              String(prepDetail.prep.kind) + ' · ' + String(prepDetail.prep.path || '')
              + ' · ' + String(prepDetail.prep.status || '')),
            (prepDetail.prep.errors || []).length ? h('ul', { class: 'rsi-list-plain rsi-warn' },
              prepDetail.prep.errors.map(function (item, index) {
                return h('li', { key: 'e' + index }, String(item))
              })) : null,
            h('ul', { class: 'rsi-list-plain' },
              Object.keys(prepDetail.package.files || {}).map(function (key) {
                return h('li', { key: key }, String(prepDetail.package.files[key]))
              })),
            h('h4', { class: 'rsi-h4' }, '执行指令'),
            h(ExecInstruction, {
              dir: prepDetail.package.absolute || prepDetail.package.dir
                || prepDetail.prep.path,
              task: prepDetail.package.task,
              root: boot.root,
            }),
            h('div', { class: 'rsi-actions' },
              h('button', {
                class: 'rsi-btn rsi-btn-primary', type: 'button',
                disabled: prepBusy !== '' || prepDetail.prep.broken,
                onClick: function () { applyPrep(prepDetail.prep.id) },
              }, '复制为新实验')),
          ) : null,
        ),
        h('div', { class: 'rsi-prep-card rsi-card' },
          h('h3', { class: 'rsi-h3' }, '接入样本'),
          h('div', { class: 'rsi-two' },
            h('label', { class: 'rsi-field' },
              h('span', null, '来源'),
              h('select', {
                class: 'rsi-select', value: kind,
                onChange: function (event) { setKind(event.target.value) },
              }, SAMPLE_COMMANDS.map(function (item) {
                return h('option', { key: item.id, value: item.id }, item.label)
              })),
            ),
            h('label', { class: 'rsi-field' },
              h('span', null, '参数'),
              h('input', {
                class: 'rsi-input', value: arg,
                placeholder: current.arg,
                onChange: function (event) { setArg(event.target.value) },
              }),
            ),
          ),
          h('pre', { class: 'rsi-pre rsi-pre-sm' }, command),
          h('div', { class: 'rsi-actions' },
            h('button', { class: 'rsi-btn rsi-btn-primary', type: 'button', onClick: fillSample },
              '填入输入框'),
          ),
          h('p', { class: 'rsi-hint' },
            '页面不写样本库：导入由会话里的 agent 执行 sample 命令完成，写入后刷新这里可见。'),
        ),
        h('div', { class: 'rsi-prep-card rsi-card' },
          h('h3', { class: 'rsi-h3' }, '接入算法'),
          h('label', { class: 'rsi-field' },
            h('span', null, '论文链接或算法名'),
            h('input', {
              class: 'rsi-input', value: algorithm,
              placeholder: '例如 https://arxiv.org/abs/… 或算法名',
              onChange: function (event) { setAlgorithm(event.target.value) },
            }),
          ),
          h('div', { class: 'rsi-actions' },
            h('button', { class: 'rsi-btn rsi-btn-primary', type: 'button', onClick: fillAlgorithm },
              '生成任务卡并填入输入框'),
          ),
          h('p', { class: 'rsi-hint' },
            '接入由 agent 按 skills/integrate-algorithm 执行：改循环模块与注册表、写 recipe、过测试；登记后算法自动出现在新建实验的下拉里。'),
        ),
        notice ? h('p', { class: 'rsi-notice ok' }, notice) : null,
      )
    }

    // ---- 对比页组件 --------------------------------------------------------------

    function ComparePicker(props) {
      const records = props.records || []
      const options = records.filter(function (row) {
        return row && row.kind !== 'running' && row.key
      })
      if (!options.length) {
        return h('div', { class: 'rsi-empty' },
          '还没有可对比的实验记录。',
          h('p', { class: 'rsi-text' },
            '先跑完一次算法试跑或验证实验，记录写进实验库后这里会列出。'))
      }
      const a = String(props.a || '')
      const b = String(props.b || '')
      function label(row) {
        const item = row.item || {}
        const identity = String(item.experimentId || item.runId || item.title || '(未命名实验)')
        const title = String(item.title || '')
        return recordKindLabel(row.kind) + ' · ' + identity
          + (title && title !== identity ? ' · ' + title : '') + ' · ' + formatAt(row.at)
      }
      return h('div', { class: 'rsi-card rsi-compare-picker' },
        h('h3', { class: 'rsi-h3' }, '选择两条实验记录'),
        h('p', { class: 'rsi-explainer' },
          '条件与结果都按这两条记录自己的实验配置包或事件快照展示；没有快照的字段标「未记录」，不读当前配置补值。'),
        h('div', { class: 'rsi-two' },
          h('label', { class: 'rsi-field' },
            h('span', null, 'A（左侧）'),
            h('select', {
              class: 'rsi-select', value: a, title: HELP.compare.source,
              onChange: function (event) { props.onChangeA && props.onChangeA(event.target.value) },
            }, options.map(function (row) {
              return h('option', { key: row.key, value: row.key }, label(row))
            })),
          ),
          h('label', { class: 'rsi-field' },
            h('span', null, 'B（右侧）'),
            h('select', {
              class: 'rsi-select', value: b, title: HELP.compare.target,
              onChange: function (event) { props.onChangeB && props.onChangeB(event.target.value) },
            }, options.map(function (row) {
              return h('option', {
                key: row.key, value: row.key, disabled: row.key === a && options.length > 1,
              }, label(row))
            })),
          ),
        ),
        h('div', { class: 'rsi-actions' },
          h('span', { class: 'rsi-hint' }, '共 ' + String(options.length) + ' 条可对比记录'),
          h('button', {
            class: 'rsi-btn', type: 'button', title: HELP.compare.swap, onClick: props.onSwap,
          }, '交换 A / B'),
        ),
      )
    }

    function ConditionTable(props) {
      const rows = props.rows || []
      const experiments = props.experiments || []
      const grouped = {}
      for (const row of rows) {
        const group = String(row.group || 'other')
        if (!grouped[group]) grouped[group] = []
        grouped[group].push(row)
      }
      const order = CONDITION_GROUP_ORDER.filter(function (group) { return grouped[group] })
      if (!rows.length) return h('div', { class: 'rsi-card rsi-empty' }, '没有条件记录。')
      return h('div', { class: 'rsi-card' },
        h('h3', { class: 'rsi-h3' }, '实验条件'),
        h('p', { class: 'rsi-explainer' },
          'A、B 分别对应上面选择的两条记录；底色加深的行表示两侧不同。来源标签说明该值来自实验配置包还是实验事件。'),
        order.map(function (group) {
          return h('div', { class: 'rsi-compare-group', key: group },
            h('h4', { class: 'rsi-h4' }, conditionGroupLabel(group)),
            h('div', { class: 'rsi-table-wrap', tabIndex: 0, role: 'region',
                       'aria-label': conditionGroupLabel(group) + '对比' },
              h('table', { class: 'rsi-table rsi-compare-table' },
                h('thead', null, h('tr', null,
                  h('th', { scope: 'col' }, '条件'),
                  h('th', { scope: 'col' }, 'A · ' + String((experiments[0] || {}).experimentId || '实验 A')),
                  h('th', { scope: 'col' }, 'B · ' + String((experiments[1] || {}).experimentId || '实验 B')),
                  h('th', { scope: 'col' }, '说明'),
                )),
                h('tbody', null, grouped[group].map(function (row) {
                  return h('tr', { key: row.key, class: row.differs ? 'rsi-diff-row' : '' },
                    h('th', { scope: 'row' },
                      h('span', { class: 'rsi-compare-key' }, String(row.label || row.key)),
                      h('details', { class: 'rsi-fold' }, h('summary', null, '字段来源'), h('code', null, String(row.key))),
                    ),
                    [0, 1].map(function (index) {
                      return h('td', { key: index },
                        row.present && row.present[index]
                          ? h('span', {
                            class: 'rsi-compare-value',
                            title: typeof row.values[index] === 'string' ? row.values[index] : undefined,
                          }, compareValueText(row.values[index], true, row.key))
                          : h('span', { class: 'rsi-missing' }, '未记录'),
                        h('span', { class: 'rsi-src' },
                          compareSourceLabel((row.sources || [])[index])),
                      )
                    }),
                    h('td', { class: row.differs ? 'rsi-warn' : 'rsi-muted' },
                      !row.present || !row.present.some(Boolean) ? '双方未记录'
                        : !row.present.every(Boolean) ? '一侧未记录' : row.differs ? '两侧不同' : '相同'),
                  )
                })),
              ),
            ),
          )
        }),
      )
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
      return h('div', { class: 'rsi-card' },
        h('h3', { class: 'rsi-h3' }, '实验结果'),
        h('p', { class: 'rsi-explainer' },
          '数值直接取自实验记录；差值 = B − A，变化率 = 差值 / |A|。可比性不足时仍给算术差值，并在说明里标注。'),
        visible.length ? h('div', { class: 'rsi-table-wrap', tabIndex: 0, role: 'region',
                                    'aria-label': '实验结果对比' },
          h('table', { class: 'rsi-table rsi-compare-table' },
            h('thead', null, h('tr', null,
              h('th', { scope: 'col' }, '指标'),
              h('th', { scope: 'col' }, 'A · ' + String((experiments[0] || {}).experimentId || '实验 A')),
              h('th', { scope: 'col' }, 'B · ' + String((experiments[1] || {}).experimentId || '实验 B')),
              h('th', { scope: 'col' }, '差值（B − A）'),
              h('th', { scope: 'col' }, '变化率'),
              h('th', { scope: 'col' }, '说明'),
            )),
            h('tbody', null, visible.map(function (row) {
              const tone = metricTone(row)
              return h('tr', { key: row.id },
                h('th', { scope: 'row', title: String(row.description || '') },
                  h('span', { class: 'rsi-compare-key' }, String(row.label || row.id)),
                  h(MetricHelp, { guide: props.guide, id: row.id, label: '说明' }),
                  h('span', { class: 'rsi-src' },
                    (METRIC_ROLE_LABEL[String(row.role)] || String(row.role || ''))
                      + ' · ' + (METRIC_DIRECTION_LABEL[String(row.direction)] || String(row.direction || ''))),
                ),
                [0, 1].map(function (index) {
                  return h('td', { key: index, title: metricSourceText((row.sources || [])[index]) },
                    row.present[index]
                      ? h('span', { class: 'rsi-compare-value' },
                        metricValueText(row.values[index], true, row.id))
                      : h('span', { class: 'rsi-missing' }, '未记录'),
                  )
                }),
                h('td', { class: 'rsi-' + tone }, formatDelta(row.delta)),
                h('td', { class: 'rsi-' + tone }, formatRate(row.rate)),
                h('td', { class: 'rsi-hint' }, String(row.note || '')),
              )
            })),
          ),
        ) : h('p', { class: 'rsi-hint' }, '两次实验都没有可比的数值指标。'),
        missing.length ? h('div', { class: 'rsi-sub' },
          h('h4', { class: 'rsi-h4' }, '缺失指标'),
          h('p', { class: 'rsi-hint' },
            '这些指标在记录里没有数值，未做推算：' + missing.map(function (row) {
              return String(row.label || row.id)
            }).join('、')),
        ) : null,
      )
    }

    function BarChart(props) {
      const bars = (props.bars || []).filter(function (bar) {
        return (bar.values || []).some(function (value) {
          return typeof value === 'number' && Number.isFinite(value)
        })
      })
      if (!bars.length) return null
      const experiments = props.experiments || []
      const width = 720
      const labelW = 150
      const valueW = 108
      const rowH = 44
      const top = 28
      const plotW = width - labelW - valueW
      let max = 1e-9
      for (const bar of bars) {
        for (const value of bar.values || []) {
          if (typeof value === 'number' && Number.isFinite(value)) max = Math.max(max, Math.abs(value))
        }
      }
      const height = top + bars.length * rowH + 8
      return h('div', { class: 'rsi-card' },
        h('h3', { class: 'rsi-h3' }, '结果柱状图'),
        h('p', { class: 'rsi-explainer' },
          '只画记录里已有的数值；缺失的一侧留空。柱长按两次的最大绝对值归一化，不代表绝对量级。'),
        h('figure', { class: 'rsi-chart' },
          h('svg', { viewBox: '0 0 ' + String(width) + ' ' + String(height),
                     role: 'img', 'aria-label': '两次实验结果柱状图' },
            bars.map(function (bar, index) {
              const y = top + index * rowH
              return h('g', { key: bar.id },
                h('text', { class: 'rsi-chart-label', x: 0, y: y + 15 }, String(bar.label || bar.id)),
                (bar.values || [null, null]).slice(0, 2).map(function (value, side) {
                  if (typeof value !== 'number' || !Number.isFinite(value)) {
                    return h('text', {
                      key: side, class: 'rsi-missing',
                      x: labelW + 4, y: y + (side === 0 ? 14 : 30),
                    }, '未记录')
                  }
                  const length = Math.max(1, Math.abs(value) / max * plotW)
                  return h('g', { key: side },
                    h('rect', {
                      x: labelW, y: y + (side === 0 ? 2 : 18), width: length, height: 12,
                      rx: 3, class: side === 0 ? 'rsi-chart-bar-a' : 'rsi-chart-bar-b',
                    }, h('title', null,
                      (side === 0 ? 'A' : 'B') + ' ' + String(bar.label || bar.id)
                        + '：' + metricValueText(value, true, bar.id))),
                    h('text', {
                      class: 'rsi-chart-value', x: labelW + length + 6,
                      y: y + (side === 0 ? 13 : 29),
                    }, metricValueText(value, true, bar.id)),
                  )
                }),
              )
            }),
          ),
          h('div', { class: 'rsi-legend' },
            h('span', { class: 'rsi-legend-item' },
              h('span', { class: 'rsi-legend-dot rsi-legend-dot-a' }),
              'A · ' + String((experiments[0] || {}).experimentId || '实验 A')),
            h('span', { class: 'rsi-legend-item' },
              h('span', { class: 'rsi-legend-dot rsi-legend-dot-b' }),
              'B · ' + String((experiments[1] || {}).experimentId || '实验 B')),
          ),
        ),
      )
    }

    function LineChart(props) {
      const chart = props.chart || {}
      const series = chart.series || []
      const labels = chart.labels || []
      if (!chart.available) {
        return h('div', { class: 'rsi-card' },
          h('h3', { class: 'rsi-h3' }, String(props.title || '折线图')),
          h('p', { class: 'rsi-hint' }, String(chart.reason || '没有可画的数据。')))
      }
      const width = 720
      const height = 248
      const padL = 46
      const padR = 16
      const padT = 18
      const padB = 34
      const plotW = width - padL - padR
      const plotH = height - padT - padB
      const values = []
      for (const item of series) {
        for (const value of item.values || []) {
          if (typeof value === 'number' && Number.isFinite(value)) values.push(value)
        }
      }
      if (!values.length) return null
      const min = Math.min.apply(null, values)
      const max = Math.max.apply(null, values)
      const span = max - min || Math.abs(max) || 1
      function xAt(index) {
        const count = Math.max(1, labels.length - 1)
        return padL + (labels.length <= 1 ? plotW / 2 : plotW * index / count)
      }
      function yAt(value) {
        return padT + plotH * (1 - (value - min) / span)
      }
      const grid = [0, 0.5, 1].map(function (ratio) {
        const value = min + span * ratio
        const y = yAt(value)
        return h('g', { key: ratio },
          h('line', { class: 'rsi-chart-grid', x1: padL, x2: width - padR, y1: y, y2: y }),
          h('text', { class: 'rsi-chart-value', x: 2, y: y + 3 }, formatScore(value)))
      })
      const xLabels = labels.map(function (label, index) {
        if (labels.length > 7 && index !== 0 && index !== labels.length - 1
          && index % Math.ceil(labels.length / 5) !== 0) return null
        return h('text', {
          key: index, class: 'rsi-chart-value', x: xAt(index), y: height - 12,
          textAnchor: 'middle',
        }, String(label))
      })
      return h('div', { class: 'rsi-card' },
        h('h3', { class: 'rsi-h3' }, String(props.title || '折线图')),
        props.caption ? h('p', { class: 'rsi-explainer' }, String(props.caption)) : null,
        h('figure', { class: 'rsi-chart' },
          h('svg', { viewBox: '0 0 ' + String(width) + ' ' + String(height),
                     role: 'img', 'aria-label': String(props.title || '折线图') },
            grid,
            xLabels,
            series.map(function (item, seriesIndex) {
              const points = item.values || []
              const paths = []
              let current = ''
              for (let index = 0; index < points.length; index += 1) {
                const value = points[index]
                if (typeof value !== 'number' || !Number.isFinite(value)) {
                  if (current) paths.push(current)
                  current = ''
                  continue
                }
                const point = (current ? 'L' : 'M') + xAt(index) + ' ' + yAt(value)
                current += ' ' + point
              }
              if (current) paths.push(current)
              const cls = seriesIndex % 2 === 0 ? 'a' : 'b'
              return h('g', { key: item.experimentId || seriesIndex },
                paths.map(function (path, pathIndex) {
                  return h('path', {
                    key: pathIndex, d: path.trim(),
                    class: 'rsi-chart-line rsi-chart-line-' + cls,
                  })
                }),
                points.map(function (value, index) {
                  if (typeof value !== 'number' || !Number.isFinite(value)) return null
                  return h('circle', {
                    key: index, cx: xAt(index), cy: yAt(value), r: 3.4,
                    class: 'rsi-chart-dot-' + cls,
                  }, h('title', null,
                    String(item.label || item.experimentId) + ' · '
                      + String(labels[index] === undefined ? index + 1 : labels[index])
                      + '：' + formatScore(value)))
                }),
              )
            }),
          ),
          h('div', { class: 'rsi-legend' }, series.map(function (item, index) {
            return h('span', { class: 'rsi-legend-item', key: item.experimentId || index },
              h('span', { class: 'rsi-legend-dot rsi-legend-dot-' + (index % 2 === 0 ? 'a' : 'b') }),
              String(item.label || item.experimentId || ('序列 ' + String(index + 1))))
          })),
          chart.reason ? h('p', { class: 'rsi-hint' }, String(chart.reason)) : null,
        ),
      )
    }

    function CompareSnapshots(props) {
      const snapshots = props.snapshots || []
      return h('div', { class: 'rsi-card' },
        h('h3', { class: 'rsi-h3' }, '快照与缺失'),
        h('p', { class: 'rsi-explainer' },
          '条件与结果只来自各自的实验配置包或实验事件快照；不读当前 sleuth.config.yaml，也不按当前注册表重算。'),
        h('div', { class: 'rsi-two' }, snapshots.map(function (snap, index) {
          const prep = snap.prep || {}
          const integrity = prep.integrity || []
          const missing = snap.missing || []
          return h('div', { class: 'rsi-compare-card', key: snap.eventId || index },
            h('h4', { class: 'rsi-h4' }, String(prep.id || snap.experimentId || '实验')),
            h('p', { class: 'rsi-hint' },
              compareSourceLabel(snap.source) + ' · ' + recordPhaseLabel(snap.phase)
                + ' · ' + formatAt(snap.at)),
            prep.found
              ? h('p', { class: 'rsi-hint' },
                '实验配置包 ' + String(prep.id) + ' · head ' + String(prep.head || '—')
                  + ' · 生成于 ' + formatAt(prep.createdAt))
              : h('p', { class: 'rsi-hint' }, '没有找到同名实验配置包，条件回退到实验事件快照。'),
            integrity.length ? h('ul', { class: 'rsi-list-plain' },
              integrity.map(function (item) {
                const text = item.status === 'ok' ? '摘要一致'
                  : (item.status === 'mismatch' ? '摘要不一致' : '未记录摘要')
                return h('li', {
                  key: item.name,
                  class: item.status === 'mismatch' ? 'rsi-warn' : '',
                }, String(item.file) + '：' + text)
              })) : null,
            missing.length
              ? h('div', { class: 'rsi-gaps' }, missing.map(function (item) {
                return h('span', { key: item, class: 'rsi-gap' }, compareMissingLabel(item))
              }))
              : h('p', { class: 'rsi-hint' }, '没有标记缺失项。'),
          )
        })),
      )
    }

    function CompareView(props) {
      const data = props.data || {}
      const experiments = data.experiments || []
      const snapshots = data.snapshots || []
      const checks = (data.comparability && data.comparability.checks) || []
      const verdict = (data.comparability && data.comparability.verdict) || '未判断'
      const cards = experiments.map(function (item, index) {
        const snapshot = snapshots[index] || {}
        return h('div', { class: 'rsi-compare-card', key: item.eventId || index },
          h('div', { class: 'rsi-compare-card-top' },
            h('span', { class: 'rsi-chip' }, index === 0 ? 'A' : 'B'),
            h('span', { class: 'rsi-hint' }, compareSourceLabel(snapshot.source)),
          ),
          h('h2', { class: 'rsi-h2' },
            String((String(item.phase) === 'search' && item.experimentId)
              ? item.experimentId
              : (item.title || '(未命名实验)'))),
          h('p', { class: 'rsi-meta' },
            String(String(item.phase) === 'search'
              ? (item.runId || item.experimentId || '—')
              : (item.experimentId || '—'))
              + ' · ' + recordPhaseLabel(item.phase)
              + (String(item.phase) === 'search' && item.component
                ? ' · ' + String(item.component) : '')
              + ' · ' + formatAt(item.at)),
          h('p', { class: 'rsi-hint' },
            String(item.phase) === 'search'
              ? '停止：' + stopLabel(item.stopReason)
              : '判定：' + decisionLabel(item.decision)),
        )
      })
      return h('div', { class: 'rsi-compare' },
        h('div', { class: 'rsi-compare-cards' }, cards),
        h('div', { class: 'rsi-card' },
          h('h3', { class: 'rsi-h3' }, '可比性'),
          h('p', { class: 'rsi-verdict-copy' }, verdict),
          checks.length ? h('ul', { class: 'rsi-list-plain' }, checks.map(function (check) {
            return h('li', { key: check.id, class: check.level === 'error' ? 'rsi-bad' : '' },
              h(Dot, { tone: checkTone(check.level) }),
              ' ' + String(check.title || check.id) + '：' + String(check.detail || ''))
          })) : h('p', { class: 'rsi-hint' }, '没有发现条件差异。'),
        ),
        h(CompareStats, { stats: data.statistics }),
        h(ResultMetricTable, { metrics: data.resultMetrics || [], experiments: experiments,
          guide: data.metricGuide }),
        h('details', { class: 'rsi-fold' }, h('summary', null, '实验条件逐项对照'),
          h(ConditionTable, { rows: data.conditions || [], experiments: experiments })),
        h(BarChart, { bars: (data.charts && data.charts.bars) || [], experiments: experiments }),
        h(LineChart, {
          chart: (data.charts && data.charts.sampleLines) || {},
          title: '逐样本分数',
          caption: '每条线是一条记录在共同样本上的 candidate 分数；缺失点留空，不补 0。',
        }),
        h(LineChart, {
          chart: (data.charts && data.charts.candidateLines) || {},
          title: '候选版本得分序列',
          caption: '按各自记录的 candidate 顺序画；两条线不表示同一迭代对齐。',
        }),
        h(CompareSnapshots, { snapshots: snapshots }),
        (data.notes || []).length
          ? h('p', { class: 'rsi-hint' }, (data.notes || []).join(' '))
          : null,
      )
    }

    function ComparePanel(props) {
      const sessionId = String(props.sessionId || '')
      const records = props.records || []
      const rpc = props.rpc
      const refreshKey = Number(props.refreshKey || 0)
      const options = React.useMemo(function () {
        return records.filter(function (row) {
          return row && row.kind !== 'running' && row.key
        })
      }, [records])
      const [a, setA] = React.useState(props.initialA || '')
      const [b, setB] = React.useState('')
      const [data, setData] = React.useState(null)
      const [phase, setPhase] = React.useState('idle')
      const [error, setError] = React.useState('')

      React.useEffect(function () {
        const keys = options.map(function (row) { return row.key })
        if (!keys.length) {
          setA('')
          setB('')
          return
        }
        setA(function (current) {
          return keys.indexOf(current) >= 0 ? current : keys[0]
        })
        setB(function (current) {
          const chosenA = keys.indexOf(a) >= 0 ? a : keys[0]
          if (keys.indexOf(current) >= 0 && current !== chosenA) return current
          return keys.find(function (key) { return key !== chosenA }) || ''
        })
      }, [options, a])

      React.useEffect(function () {
        if (!a || !b || a === b || typeof rpc !== 'function') {
          setData(null)
          setPhase('idle')
          setError('')
          return undefined
        }
        let alive = true
        setData(null)
        setPhase('loading')
        setError('')
        rpc('rsi-compare', {
          sessionId: sessionId, experimentA: a, experimentB: b,
          refresh: refreshKey > 0,
        }).then(function (payload) {
          if (!alive) return
          setData(payload)
          setPhase('ready')
        }).catch(function (failure) {
          if (!alive) return
          setPhase('error')
          setError(String((failure && failure.message) || failure))
        })
        return function () { alive = false }
      }, [a, b, sessionId, refreshKey])

      function onChangeA(value) {
        setA(value)
        if (value === b) {
          const next = options.find(function (row) { return row.key !== value })
          setB(next ? next.key : '')
        }
      }

      function onChangeB(value) {
        setB(value)
        if (value === a) {
          const next = options.find(function (row) { return row.key !== value })
          setA(next ? next.key : '')
        }
      }

      return h('div', { class: 'rsi-compare' },
        h('div', { class: 'rsi-exp-head' },
          h('div', null,
            h('h2', { class: 'rsi-h2' }, '实验对比'),
            h('p', { class: 'rsi-meta' },
              '两条历史记录的条件与结果并列；条件来自实验配置包或事件快照，结果复用 RSI 指标与记录读数。'),
          ),
        ),
        h(ComparePicker, {
          records: records, a: a, b: b,
          onChangeA: onChangeA, onChangeB: onChangeB,
          onSwap: function () { const previous = a; setA(b); setB(previous) },
        }),
        phase === 'loading' ? h('div', { class: 'rsi-text' }, '正在读取两条记录的快照…') : null,
        phase === 'error'
          ? h(ErrorState, { message: error, onRefresh: props.onRefresh })
          : null,
        phase === 'ready' && data ? h(CompareView, { data: data }) : null,
        phase === 'idle' && (a && b && a !== b)
          ? h('p', { class: 'rsi-hint' }, '选择完成后会自动读取对比数据。')
          : null,
      )
    }

    function Page(props) {
      const sessionId = (props && props.sessionId) || ''
      const [phase, setPhase] = React.useState('loading')
      const [list, setList] = React.useState(null)
      const [error, setError] = React.useState('')
      const [mode, setMode] = React.useState('home')
      const [incoming, setIncoming] = React.useState(null)
      const [compareKey, setCompareKey] = React.useState('')
      const [prepId, setPrepId] = React.useState('')
      const [homePreps, setHomePreps] = React.useState([])
      const [prepsError, setPrepsError] = React.useState('')
      const [filter, setFilter] = React.useState('all')
      const [selectedKey, setSelectedKey] = React.useState('')
      const [tab, setTab] = React.useState('overview')
      const [detail, setDetail] = React.useState(null)
      const [detailPhase, setDetailPhase] = React.useState('idle')
      const [detailError, setDetailError] = React.useState('')
      const [refreshTick, setRefreshTick] = React.useState(0)
      const [openStage, setOpenStage] = React.useState('')
      const [openEvent, setOpenEvent] = React.useState('')
      const [eventKind, setEventKind] = React.useState('all')
      const [runs, setRuns] = React.useState([])
      const [runsError, setRunsError] = React.useState('')
      const [boot, setBoot] = React.useState(null)
      const [bootError, setBootError] = React.useState('')

      const rpc = React.useMemo(function () { return makeRpc() }, [])

      const source = list && list.source
      const experiments = (list && list.experiments) || []
      const searches = (list && list.searches) || []

      // 运行记录 = 已完成的算法试跑与验证实验，加上实验配置包里登记、还没写记录的进行中运行。
      const records = React.useMemo(function () {
        const rows = []
        for (const item of searches) {
          rows.push({ kind: 'trial', key: String(item.eventId || ''), at: String(item.at || ''), item: item })
        }
        for (const item of experiments) {
          rows.push({ kind: 'validation', key: String(item.eventId || ''), at: String(item.at || ''), item: item })
        }
        for (const item of runs) {
          if (!item || item.finishedAt) continue
          rows.push({
            kind: 'running', key: 'run:' + String(item.prepId || ''),
            at: String(item.startedAt || ''), item: item,
          })
        }
        rows.sort(function (a, b) {
          if (a.at === b.at) return a.key < b.key ? 1 : -1
          return a.at < b.at ? 1 : -1
        })
        return rows
      }, [experiments, searches, runs])

      const filterCounts = React.useMemo(function () {
        const out = { all: records.length, trial: 0, validation: 0, running: 0 }
        for (const row of records) out[row.kind] = (out[row.kind] || 0) + 1
        return out
      }, [records])

      const visible = records.filter(function (row) {
        return filter === 'all' || row.kind === filter
      })
      const activeKey = (function () {
        if (mode !== 'records') return ''
        if (visible.some(function (row) { return row.key === String(selectedKey) })) {
          return String(selectedKey)
        }
        return visible.length ? visible[0].key : ''
      })()
      const activeRecord = records.find(function (row) { return row.key === activeKey }) || null
      const activeTrial = activeRecord && activeRecord.kind === 'trial' ? activeRecord.item : null
      const activeRun = activeRecord && activeRecord.kind === 'running' ? activeRecord.item : null
      const active = activeRecord && activeRecord.kind === 'validation' ? activeRecord.item : null

      React.useEffect(function () {
        let alive = true
        setPhase('loading')
        setError('')
        rpc('rsi-list', { sessionId: sessionId, refresh: refreshTick > 0 })
          .then(function (data) {
            if (!alive) return
            setList(data)
            setPhase('ready')
          })
          .catch(function (failure) {
            if (!alive) return
            setPhase('error')
            setError(String((failure && failure.message) || failure))
          })
        return function () { alive = false }
      }, [sessionId, refreshTick])

      React.useEffect(function () {
        if (mode !== 'records' && mode !== 'home') return undefined
        let alive = true
        prepRpc(sessionId, 'runs', {}).then(function (data) {
          if (!alive) return
          setRuns((data && data.runs) || [])
          setRunsError('')
        }).catch(function (failure) {
          if (!alive) return
          setRunsError(String((failure && failure.message) || failure))
        })
        return function () { alive = false }
      }, [mode, sessionId, refreshTick])

      React.useEffect(function () {
        if (mode !== 'resources' && mode !== 'validation' && mode !== 'attribution') return undefined
        let alive = true
        setBootError('')
        prepRpc(sessionId, 'bootstrap', {}).then(function (data) {
          if (!alive) return
          if (data && data.ok) setBoot(data)
          else setBootError('准备数据读取失败')
        }).catch(function (failure) {
          if (!alive) return
          setBootError(String((failure && failure.message) || failure))
        })
        return function () { alive = false }
      }, [mode, sessionId, refreshTick])

      React.useEffect(function () {
        if (mode !== 'records' || !activeRecord
          || activeRecord.kind === 'running') {
          setDetailPhase('idle')
          setDetail(null)
          return undefined
        }
        let alive = true
        setDetailPhase('loading')
        setDetailError('')
        // 换记录时先清掉旧明细：试跑页不能拿上一条验证明细的来源与阶段来渲染。
        setDetail(null)
        rpc('rsi-detail', { sessionId: sessionId, experimentId: activeRecord.key, refresh: refreshTick > 0 })
          .then(function (data) {
            if (!alive) return
            setDetail(data)
            setDetailPhase('ready')
          })
          .catch(function (failure) {
            if (!alive) return
            setDetailPhase('error')
            setDetailError(String((failure && failure.message) || failure))
          })
        return function () { alive = false }
      }, [activeKey, sessionId, refreshTick, mode])

      React.useEffect(function () {
        if (mode !== 'home') return undefined
        let alive = true
        prepRpc(sessionId, 'preps').then(function (data) {
          if (!data.ok) throw new Error('列表读取失败')
          if (alive) { setHomePreps(data.preps || []); setPrepsError('') }
        }).catch(function (failure) { if (alive) setPrepsError(String(failure.message || failure)) })
        return function () { alive = false }
      }, [mode, sessionId, refreshTick])

      function refresh() {
        setRefreshTick(function (value) { return value + 1 })
      }

      function selectRecord(key) {
        setSelectedKey(key)
        setTab('overview')
        setOpenStage('')
        setOpenEvent('')
      }

      function switchMode(next) {
        setMode(next)
        setDetail(null)
        setDetailPhase('idle')
        setSelectedKey('')
        if (next !== 'prepare') setIncoming(null)
      }

      function go(next, nextFilter, recordKey) {
        switchMode(next)
        if (nextFilter) setFilter(nextFilter)
        if (next === 'compare') setCompareKey(recordKey || '')
      }

      function openRecord(key) {
        switchMode('records')
        setFilter('all')
        setSelectedKey(key)
      }

      function openPrepare(payload) {
        switchMode('prepare')
        setIncoming(payload || null)
      }

      if (phase === 'error') {
        return h('div', { class: 'rsi-page' }, h('div', { class: 'rsi-inner' },
          h('header', { class: 'rsi-head' },
            h('div', null,
              h('h1', { class: 'rsi-title' }, '实验台'),
              h('p', { class: 'rsi-sub' }, 'Ascend Sleuth · 实验记录与准备', ' · ', PLUGIN_VERSION),
            ),
          ),
          h(ErrorState, { message: error, onRefresh: refresh }),
        ))
      }

      const conclusion = (detail && detail.conclusion) || {}
      const rollout = (detail && detail.rollout) || {}
      const record = (detail && detail.record) || {}
      const proposal = (detail && detail.proposal) || {}
      const emptyText = runsError
        ? '进行中的运行读不出：' + runsError
        : '还没有运行记录。到「新建实验」生成实验配置包，跑完 arms result 后记录会出现在这里。'

      function renderRecordDetail() {
        if (!activeRecord) {
          if (!records.length) return null
          return h('div', { class: 'rsi-text' },
            visible.length ? '从上表选一条记录。' : '当前筛选没有记录。')
        }
        if (activeRecord.kind === 'running') {
          return h(RunDetail, { run: activeRun || {} })
        }
        if (activeRecord.kind === 'trial') {
          return detailPhase === 'error'
            ? h(ErrorState, { message: detailError, onRefresh: refresh })
            : h(SearchDetail, {
              detail: detail, search: activeTrial,
              openStage: openStage, onStage: setOpenStage,
            })
        }
        return h('div', null,
          h('div', { class: 'rsi-exp-head' },
            h('div', null,
              h('h2', { class: 'rsi-h2' }, String(active.title || '(未命名实验)')),
              h('p', { class: 'rsi-meta' },
                String(active.experimentId || '—'),
                ' · ',
                String(active.proposalId || '—'),
                active.target ? ' · ' + String(active.target) : '',
              ),
            ),
            h('div', { class: 'rsi-verdict' },
              h(Dot, { tone: decisionTone(active.decision) }),
              h('span', null, decisionLabel(active.decision)),
              h('span', { class: 'rsi-hint' }, formatAt(active.at)),
            ),
          ),
          h('p', { class: 'rsi-scope' },
            '一次验证实验将一条候选改动与未改动的基线放在同一批样本上比较；样本是否代表真实诊断，需要核对材料用途。'),
          active.problem ? h('p', { class: 'rsi-problem-line' },
            '要解决的问题：' + String(active.problem)) : null,
          h(Gaps, { gaps: (detail && detail.gaps) || active.gaps || [] }),
          detailPhase === 'error'
            ? h(ErrorState, { message: detailError, onRefresh: refresh })
            : h('div', null,
              h(DetailTabs, { tab: tab, onTab: setTab }),
              detailPhase === 'loading' && !detail
                ? h('div', { class: 'rsi-text' }, COPY.loading)
                : h('section', { class: 'rsi-panel', role: 'tabpanel' },
                  tab === 'overview' ? h('div', null,
                    h(ProposalGlance, { change: proposal && proposal.changeSummary }),
                    h(SummaryStrip, {
                      experiment: {
                        decision: active.decision,
                        paired: (detail && detail.experiment && detail.experiment.paired) || active.paired,
                        baselineScore: active.baselineScore,
                        candidateScore: active.candidateScore,
                        rolledBack: active.rolledBack,
                      },
                      conclusion: conclusion,
                    }),
                    h(StageTrack, {
                      stages: (detail && detail.stages) || [],
                      openId: openStage,
                      onToggle: setOpenStage,
                    }),
                    h(DecisionPanel, {
                      experiment: {
                        decision: active.decision,
                        paired: (detail && detail.experiment && detail.experiment.paired) || active.paired,
                        baselineScore: active.baselineScore,
                        candidateScore: active.candidateScore,
                      },
                      conclusion: conclusion,
                    }),
                    h(TrustPanel, { trust: detail && detail.trust }),
                    h(ProvenancePanel, { detail: detail }),
                    h(RolloutBlock, { rollout: rollout, record: record }),
                    h(SampleScores, { record: record }),
                  ) : null,
                  tab === 'proposal' ? h(ProposalPanel, { proposal: proposal, sessionId: sessionId, onOpenRecord: openRecord }) : null,
                  tab === 'events' ? h(HistoryList, {
                    history: (detail && detail.history) || [],
                    kind: eventKind,
                    openId: openEvent,
                    onKind: setEventKind,
                    onToggle: setOpenEvent,
                  }) : null,
                ),
            ),
        )
      }

      return h('div', { class: 'rsi-page' }, h('div', { class: 'rsi-inner' },
        h('header', { class: 'rsi-head' },
          h('div', null,
            h('h1', { class: 'rsi-title' }, '实验台'),
            h('p', { class: 'rsi-sub' }, 'Ascend Sleuth · 实验记录与准备', ' · ', PLUGIN_VERSION),
          ),
          h('div', { class: 'rsi-head-actions' },
            h(SourceBar, { mode: mode, source: source, generatedAt: list && list.generatedAt }),
            h('button', { class: 'rsi-btn', type: 'button', onClick: refresh }, COPY.refresh),
          ),
        ),
        h('div', { class: 'rsi-body' },
          h('nav', { class: 'rsi-side', 'aria-label': '实验台视图' },
            h('div', { class: 'rsi-mode' }, NAV_GROUPS.map(function (item) {
              return h('button', {
                key: item.id, class: 'rsi-mode-btn', type: 'button',
                title: item.label,
                'aria-pressed': modeGroup(mode) === item.id ? 'true' : 'false',
                onClick: function () { switchMode(item.mode) },
              }, item.label + (item.id === 'records' ? ' ' + String(records.length) : ''))
            })),
          ),
          h('main', { class: 'rsi-main' },
            ['experiments', 'improvements'].indexOf(modeGroup(mode)) >= 0 ? h('nav', { class: 'rsi-prep-tabs', 'aria-label': '分区操作' },
              MODES.filter(function (item) { return item.group === modeGroup(mode) }).map(function (item) {
                return h('button', { key: item.id, class: 'rsi-tab', 'aria-pressed': mode === item.id ? 'true' : 'false',
                  onClick: function () { switchMode(item.id) } }, item.label)
              })) : null,
            phase === 'loading' ? h('div', { class: 'rsi-text' }, COPY.loading) : null,
            mode === 'home' ? h(HomePanel, { records: records, preps: homePreps, prepsError: prepsError, onGo: go, onOpenRecord: openRecord, onOpenProposal: function (key) { openRecord(key); setTab('proposal') }, onOpenPrep: function (id) { setPrepId(id); switchMode('resources') } }) : null,
            mode === 'records'
              ? h('div', null,
                h(RecordsPanel, {
                  rows: visible, counts: filterCounts, filter: filter,
                  selectedKey: activeKey, onSelect: selectRecord,
                  onFilter: setFilter, emptyText: emptyText,
                }),
                renderRecordDetail())
              : null,
            mode === 'validation'
              ? (bootError
                ? h(ErrorState, { message: bootError, onRefresh: refresh })
                : boot
                  ? h(ValidationPanel, {
                    sessionId: sessionId, records: records, rpc: rpc, boot: boot,
                    onOpenPrepare: openPrepare,
                  })
                  : h('div', { class: 'rsi-text' }, '正在读取样本与区域…'))
              : null,
            mode === 'compare'
              ? h(ComparePanel, {
                sessionId: sessionId, records: records, rpc: rpc,
                refreshKey: refreshTick, onRefresh: refresh, initialA: compareKey,
              })
              : null,
            mode === 'attribution' && bootError ? h(ErrorState, { message: bootError, onRefresh: refresh }) : null,
            mode === 'attribution' && !boot && !bootError ? h('p', null, '正在读取归因材料…') : null,
            mode === 'attribution' && boot ? h(AttributionPanel, {
              sessionId: sessionId, boot: boot, onOpenPrepare: openPrepare,
              onSkip: function () { openPrepare(null) },
            }) : null,
            mode === 'prepare' ? h(PrepPanel, { sessionId: sessionId, incoming: incoming }) : null,
            mode === 'resources'
              ? (bootError
                ? h(ErrorState, { message: bootError, onRefresh: refresh })
                : boot
                  ? h(ResourcesPanel, {
                    sessionId: sessionId, boot: boot, prepId: prepId,
                    onOpenPrepare: openPrepare,
                  })
                  : h('div', { class: 'rsi-text' }, '正在读取样本与算法…'))
              : null,
          ),
        ),
      ))
    }

    // ---- RPC 与装配 -------------------------------------------------------------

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
        if (!outer || outer.ok !== true) {
          const failure = outer && outer.error
          throw new Error(failure && failure.message ? failure.message : 'RPC 失败')
        }
        return outer.value
      }
    }

    function Icon(props) {
      const size = props && typeof props.size === 'number' ? props.size : 18
      return h('svg', {
        viewBox: '0 0 24 24', width: size, height: size, fill: 'none',
        stroke: 'currentColor', strokeWidth: 1.55, strokeLinecap: 'round',
        strokeLinejoin: 'round', 'aria-hidden': 'true',
      },
        h('rect', { x: 3.4, y: 3.4, width: 17.2, height: 17.2, rx: 5 }),
        h('path', { d: 'M7 15.2h10' }),
        h('path', { d: 'M7 11.4h6.4' }),
        h('path', { d: 'M7 7.6h4' }),
        h('circle', { cx: 16.6, cy: 7.6, r: 1.35, fill: 'currentColor', stroke: 'none' }),
      )
    }

    const CSS = `
      .rsi-page{height:100%;overflow:auto;box-sizing:border-box;container-type:inline-size;
        padding:0;background:
          radial-gradient(1100px 360px at 8% -8%, color-mix(in srgb,var(--rsi-run) 7%,transparent), transparent 72%),
          var(--dsw-alias-bg-layer-1);
        color:var(--dsw-alias-label-primary);
        font-family:var(--font-sans,ui-sans-serif,system-ui,-apple-system,"PingFang SC",sans-serif);
        --rsi-ok:#15803d;--rsi-bad:#b42318;--rsi-warn:#a16207;--rsi-run:#2563eb;--rsi-muted:#64748b;
        --rsi-border:color-mix(in srgb,currentColor 10%,transparent);
        --rsi-border-strong:color-mix(in srgb,currentColor 16%,transparent);
        --rsi-surface:color-mix(in srgb,var(--dsw-alias-bg-layer-2,#fff) 92%,transparent);
        --rsi-surface-raised:var(--dsw-alias-bg-layer-2,#fff);
        --rsi-shadow:0 12px 34px color-mix(in srgb,currentColor 7%,transparent);
        --rsi-radius:12px;--rsi-radius-sm:8px;--rsi-gap:14px;
        font-variant-numeric:tabular-nums}
      body[data-ds-dark-theme] .rsi-page{
        --rsi-ok:#6ee7a0;--rsi-bad:#fca5a5;--rsi-warn:#fcd34d;--rsi-run:#93c5fd;--rsi-muted:#a8b0bd;
        --rsi-border:color-mix(in srgb,#fff 13%,transparent);
        --rsi-border-strong:color-mix(in srgb,#fff 20%,transparent);
        --rsi-surface:color-mix(in srgb,#111827 88%,transparent);
        --rsi-surface-raised:#111827;
        --rsi-shadow:0 18px 44px rgba(0,0,0,.28)}
      .rsi-inner{max-width:1240px;margin:0 auto;padding:0 28px 48px;box-sizing:border-box}
      .rsi-head{position:sticky;top:0;z-index:10;display:flex;align-items:flex-end;
        justify-content:space-between;gap:18px;flex-wrap:wrap;padding:18px 0 14px;
        border-bottom:1px solid var(--rsi-border);
        background:color-mix(in srgb,var(--dsw-alias-bg-layer-1,#fff) 86%,transparent);
        backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px)}
      .rsi-head-actions{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
      .rsi-title{margin:0;font-size:22px;line-height:1.2;font-weight:700;letter-spacing:-.02em}
      .rsi-sub{margin:4px 0 0;font-size:12.5px;color:var(--dsw-alias-label-secondary)}
      .rsi-body{display:flex;flex-direction:column;gap:14px;margin-top:14px;align-items:stretch}
      .rsi-side{position:static;display:flex;align-items:center;min-width:0;border:1px solid var(--rsi-border);
        border-radius:10px;padding:6px 8px;background:var(--rsi-surface);box-shadow:none}
      .rsi-mode{display:flex;gap:4px;padding:3px;margin:0;border-radius:999px;width:100%;max-width:680px;
        background:color-mix(in srgb,currentColor 5%,transparent)}
      .rsi-mode-btn{flex:1;min-height:30px;padding:4px 10px;border:0;border-radius:999px;background:none;
        color:var(--dsw-alias-label-secondary);font:inherit;font-size:12px;cursor:pointer;white-space:nowrap}
      .rsi-mode-btn[aria-pressed="true"]{background:var(--rsi-surface-raised);color:var(--dsw-alias-label-primary);
        box-shadow:0 1px 3px color-mix(in srgb,currentColor 12%,transparent)}
      .rsi-records{border:1px solid var(--rsi-border);border-radius:var(--rsi-radius);padding:14px 16px;
        margin-bottom:14px;background:var(--rsi-surface);box-shadow:var(--rsi-shadow)}
      .rsi-records-head{display:flex;align-items:flex-start;justify-content:space-between;gap:14px;
        flex-wrap:wrap;margin-bottom:10px}
      .rsi-records-head .rsi-h2{font-size:16px}
      .rsi-records-count{font-size:12px;font-weight:500;color:var(--dsw-alias-label-secondary);
        margin-left:4px}
      .rsi-records-head .rsi-filterbar{margin:0}
      .rsi-records-tools{display:flex;align-items:flex-start;gap:8px;flex-wrap:wrap;justify-content:flex-end}
      .rsi-help{position:relative;flex:none}
      .rsi-help-btn{display:inline-flex;align-items:center;justify-content:center;width:26px;height:26px;
        border:1px solid var(--rsi-border);border-radius:50%;background:var(--rsi-surface);
        color:var(--dsw-alias-label-secondary);font-size:12px;font-weight:650;cursor:pointer;
        list-style:none;user-select:none}
      .rsi-help-btn::-webkit-details-marker{display:none}
      .rsi-help-btn::marker{content:''}
      .rsi-help-btn:hover,.rsi-help[open] .rsi-help-btn{color:var(--dsw-alias-label-primary);
        border-color:var(--rsi-border-strong);background:var(--rsi-surface-raised)}
      .rsi-help-panel{position:absolute;right:0;top:30px;z-index:30;width:340px;
        max-width:min(340px,80vw);padding:12px 14px;border:1px solid var(--rsi-border-strong);
        border-radius:10px;background:var(--rsi-surface-raised);box-shadow:var(--rsi-shadow)}
      .rsi-help-panel .rsi-h4{margin-top:0}
      .rsi-help-list{display:grid;gap:8px;margin:0}
      .rsi-help-list dt{font-size:12px;font-weight:650}
      .rsi-help-list dd{margin:2px 0 0;font-size:11px;line-height:1.5;
        color:var(--dsw-alias-label-secondary)}
      .rsi-record-table{border:1px solid var(--rsi-border);border-radius:10px;overflow:hidden}
      .rsi-record-columns,.rsi-record-row{display:grid;grid-template-columns:92px minmax(0,1fr) 128px 112px;
        gap:12px;align-items:start}
      .rsi-record-columns{padding:7px 12px;border-bottom:1px solid var(--rsi-border);
        font-size:10.5px;color:var(--dsw-alias-label-secondary);
        background:var(--rsi-surface-raised)}
      .rsi-record-list{list-style:none;margin:0;padding:0;max-height:264px;overflow:auto}
      .rsi-record-item{border-bottom:1px solid var(--rsi-border)}
      .rsi-record-item:last-child{border-bottom:0}
      .rsi-record-row{width:100%;border:0;background:none;padding:10px 12px;text-align:left;
        color:inherit;font:inherit;cursor:pointer}
      .rsi-record-row:hover{background:color-mix(in srgb,currentColor 4%,transparent)}
      .rsi-record-row[aria-current="true"]{background:color-mix(in srgb,var(--rsi-run) 10%,transparent);
        box-shadow:inset 3px 0 0 var(--rsi-run)}
      .rsi-record-row:focus-visible{outline:2px solid var(--rsi-run);outline-offset:-2px}
      .rsi-record-kind{display:flex;align-items:center;gap:6px;font-size:11px;
        color:var(--dsw-alias-label-secondary);white-space:nowrap}
      .rsi-record-main{display:grid;gap:2px;min-width:0}
      .rsi-record-title{font-size:13px;font-weight:650;line-height:1.35;
        white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
      .rsi-record-meta{font-size:11px;line-height:1.4;color:var(--dsw-alias-label-secondary);
        white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
      .rsi-record-result{font-size:12px;font-weight:600;line-height:1.4;overflow-wrap:anywhere}
      .rsi-record-time{font-size:11px;line-height:1.4;color:var(--dsw-alias-label-secondary);
        text-align:right;white-space:nowrap}
      .rsi-records-empty{padding:18px 12px;text-align:center;font-size:12px;
        color:var(--dsw-alias-label-secondary)}
      .rsi-validation{display:grid;gap:14px;min-width:0}
      .rsi-textarea{min-height:180px;resize:vertical;font-family:var(--font-mono,monospace);
        font-size:12px;line-height:1.45}
      .rsi-sample-list{display:grid;gap:4px;max-height:190px;overflow:auto;
        margin:6px 0 12px;padding:8px 10px;border:1px solid var(--rsi-border);
        border-radius:8px;background:var(--rsi-surface)}
      .rsi-sample-list .rsi-check{margin:0;font-size:11.5px;line-height:1.45}
      .rsi-main{min-width:0}
      .rsi-exp-head{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;flex-wrap:wrap}
      .rsi-h2{margin:0;font-size:18px;line-height:1.35;font-weight:680;letter-spacing:-.015em}
      .rsi-meta{margin:5px 0 0;font-size:12px;color:var(--dsw-alias-label-secondary);word-break:break-word}
      .rsi-verdict{display:inline-flex;align-items:center;gap:7px;min-height:28px;padding:4px 10px;
        border:1px solid var(--rsi-border);border-radius:999px;font-size:12.5px;background:var(--rsi-surface)}
      .rsi-hint{font-size:11px;line-height:1.5;color:var(--dsw-alias-label-secondary)}
      .rsi-gaps{display:flex;gap:6px;flex-wrap:wrap;margin:10px 0 0}
      .rsi-gap{font-size:11px;padding:2px 8px;border-radius:999px;border:1px solid var(--rsi-border);
        color:var(--rsi-warn);background:color-mix(in srgb,var(--rsi-warn) 7%,transparent)}
      .rsi-tabs{display:flex;gap:16px;margin:18px 0 0;border-bottom:1px solid var(--rsi-border)}
      .rsi-tab{appearance:none;border:0;border-bottom:2px solid transparent;background:none;
        padding:8px 2px 9px;font:inherit;font-size:13px;color:var(--dsw-alias-label-secondary);cursor:pointer}
      .rsi-tab[aria-selected="true"]{color:var(--dsw-alias-label-primary);
        border-bottom-color:var(--rsi-run);font-weight:650}
      .rsi-panel{padding:18px 0 0}
      .rsi-strip{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:18px}
      .rsi-strip-cell{padding:12px 14px;border:1px solid var(--rsi-border);border-radius:10px;
        min-width:0;background:var(--rsi-surface)}
      .rsi-k{font-size:10.5px;letter-spacing:.04em;color:var(--dsw-alias-label-secondary)}
      .rsi-v{display:flex;align-items:center;gap:6px;margin-top:6px;font-size:15px;font-weight:650;
        white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
      .rsi-section-head{display:flex;align-items:baseline;justify-content:space-between;gap:12px;margin:0 0 8px}
      .rsi-h3{margin:0 0 10px;font-size:13px;font-weight:650;letter-spacing:0;color:var(--dsw-alias-label-primary)}
      .rsi-h4{margin:12px 0 6px;font-size:12px;font-weight:650}
      .rsi-verdict-copy{margin:0 0 10px;font-size:13px;line-height:1.6}
      .rsi-scope{margin:10px 0 0;font-size:11.5px;line-height:1.55;color:var(--dsw-alias-label-secondary)}
      .rsi-problem-line{margin:12px 0 0;padding:10px 12px;border-left:3px solid var(--rsi-warn);
        border-radius:0 8px 8px 0;background:color-mix(in srgb,var(--rsi-warn) 7%,transparent);
        font-size:12.5px;line-height:1.55}
      .rsi-link-list{display:grid;gap:6px}
      .rsi-link-row{display:flex;align-items:center;justify-content:space-between;gap:12px;width:100%;
        padding:9px 10px;border:1px solid var(--rsi-border);border-radius:8px;background:var(--rsi-surface);
        color:inherit;font:inherit;text-align:left;cursor:pointer}
      .rsi-link-row:hover{background:color-mix(in srgb,currentColor 4%,transparent)}
      .rsi-link-title{font-size:12.5px;font-weight:600;min-width:0;overflow:hidden;text-overflow:ellipsis;
        white-space:nowrap}
      .rsi-link-meta{font-size:11px;color:var(--dsw-alias-label-secondary);white-space:nowrap}
      .rsi-decision-details{margin-top:4px}
      .rsi-stages{list-style:none;margin:0 0 18px;padding:0}
      .rsi-stage{position:relative}
      .rsi-stage:not(:last-child)::after{content:"";position:absolute;left:18px;top:38px;bottom:-2px;
        width:1px;background:var(--rsi-border)}
      .rsi-stage-btn{display:grid;grid-template-columns:30px minmax(0,1fr) auto;align-items:center;gap:11px;
        width:100%;border:0;border-radius:8px;background:none;padding:8px 4px;cursor:pointer;
        color:inherit;text-align:left}
      .rsi-stage-btn:hover{background:color-mix(in srgb,currentColor 4%,transparent)}
      .rsi-stage-index{display:inline-flex;align-items:center;justify-content:center;width:26px;height:26px;
        border-radius:50%;border:1px solid var(--rsi-border-strong);background:var(--rsi-surface);
        font-size:10px;color:var(--dsw-alias-label-secondary);position:relative;z-index:1}
      .rsi-stage-copy{display:flex;flex-direction:column;gap:2px;min-width:0}
      .rsi-stage-label{display:block;font-size:13px;font-weight:650;line-height:1.35}
      .rsi-stage-summary{display:block;margin-top:1px;font-size:11.5px;line-height:1.45;
        color:var(--dsw-alias-label-secondary);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
      .rsi-state-pill{font-size:10.5px;padding:2px 7px;border-radius:999px;border:1px solid var(--rsi-border);
        color:var(--dsw-alias-label-secondary);background:var(--rsi-surface);white-space:nowrap}
      .rsi-state-ok{color:var(--rsi-ok);border-color:color-mix(in srgb,var(--rsi-ok) 30%,transparent);
        background:color-mix(in srgb,var(--rsi-ok) 8%,transparent)}
      .rsi-state-muted{color:var(--rsi-muted)}
      .rsi-stage-body{padding:0 0 12px 41px}
      .rsi-card{border:1px solid var(--rsi-border);border-radius:var(--rsi-radius);padding:16px 18px;
        margin-bottom:14px;background:var(--rsi-surface);box-shadow:var(--rsi-shadow)}
      .rsi-kv{margin:0;display:grid;gap:8px}
      .rsi-kv-row{display:grid;grid-template-columns:104px minmax(0,1fr);gap:12px;font-size:12.5px;line-height:1.5}
      .rsi-kv-row dt{color:var(--dsw-alias-label-secondary)}
      .rsi-kv-row dd{margin:0;overflow-wrap:anywhere}
      .rsi-sub{margin-top:12px;padding-top:10px;border-top:1px solid var(--rsi-border)}
      .rsi-list-plain{margin:0;padding-left:18px;font-size:12.5px;line-height:1.6}
      .rsi-table-wrap{max-width:100%;overflow:auto;max-height:380px;border:1px solid var(--rsi-border);
        border-radius:10px;outline:none}
      .rsi-table-wrap:focus-visible{outline:2px solid var(--rsi-run);outline-offset:2px}
      .rsi-table{width:100%;border-collapse:separate;border-spacing:0;font-size:12.5px;min-width:460px}
      .rsi-caption{display:table-caption;width:100%;box-sizing:border-box;padding:10px 12px;text-align:left;
        font-size:11px;color:var(--dsw-alias-label-secondary);background:var(--rsi-surface);
        border-bottom:1px solid var(--rsi-border);white-space:normal}
      .rsi-table th,.rsi-table td{padding:8px 12px;border-bottom:1px solid var(--rsi-border);text-align:left}
      .rsi-table thead th{position:sticky;top:0;z-index:1;background:var(--rsi-surface-raised);
        color:var(--dsw-alias-label-secondary);font-weight:600}
      .rsi-table tbody th{font-weight:550;background:var(--rsi-surface)}
      .rsi-sample-cell{max-width:360px}
      .rsi-sample-id{display:block;font-weight:650}
      .rsi-sample-title{display:block;margin-top:2px;font-size:10.5px;line-height:1.35;font-weight:400;
        color:var(--dsw-alias-label-secondary);overflow-wrap:anywhere}
      .rsi-explainer{margin:0 0 10px;font-size:11.5px;line-height:1.6;color:var(--dsw-alias-label-secondary)}
      .rsi-table tr:last-child th,.rsi-table tr:last-child td{border-bottom:0}
      .rsi-good{color:var(--rsi-ok);font-weight:600}
      .rsi-bad{color:var(--rsi-bad);font-weight:600}
      .rsi-muted{color:var(--rsi-muted)}
      .rsi-code-list{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
      .rsi-code{font-family:var(--font-mono,ui-monospace,Menlo,Consolas,monospace);font-size:11px;
        padding:2px 7px;border:1px solid var(--rsi-border);border-radius:5px;background:var(--rsi-surface)}
      .rsi-pre{margin:8px 0 0;padding:13px 14px;border:1px solid var(--rsi-border);border-radius:9px;
        font-family:var(--font-mono,ui-monospace,Menlo,Consolas,monospace);font-size:11.5px;
        line-height:1.65;white-space:pre-wrap;word-break:break-word;max-height:420px;overflow:auto;
        background:color-mix(in srgb,currentColor 3%,transparent)}
      .rsi-fold summary{cursor:pointer;font-size:12px;font-weight:600;color:var(--dsw-alias-label-primary)}
      .rsi-diff-wrap{margin-top:8px;border:1px solid var(--rsi-border);border-radius:9px;overflow:auto;
        max-height:360px;background:color-mix(in srgb,currentColor 3%,transparent)}
      .rsi-diff-lines{display:flex;flex-direction:column;min-width:max-content;
        font-family:var(--font-mono,ui-monospace,Menlo,Consolas,monospace);font-size:11.5px;line-height:1.6}
      .rsi-diff-line{padding:0 12px;white-space:pre}
      .rsi-diff-add{background:color-mix(in srgb,var(--rsi-ok) 12%,transparent);color:var(--rsi-ok)}
      .rsi-diff-del{background:color-mix(in srgb,var(--rsi-bad) 10%,transparent);color:var(--rsi-bad)}
      .rsi-diff-hunk{color:var(--rsi-run);background:color-mix(in srgb,var(--rsi-run) 7%,transparent)}
      .rsi-diff-meta{color:var(--dsw-alias-label-secondary)}
      .rsi-toolbar{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-bottom:10px}
      .rsi-filterbar{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin:0 0 14px}
      .rsi-filterbar .rsi-fchip{font-size:11.5px;padding:4px 11px}
      .rsi-fchip{border:1px solid var(--rsi-border);background:var(--rsi-surface);border-radius:999px;
        padding:3px 10px;font:inherit;font-size:11px;color:var(--dsw-alias-label-secondary);cursor:pointer}
      .rsi-fchip[aria-pressed="true"]{background:color-mix(in srgb,var(--rsi-run) 11%,transparent);
        color:var(--rsi-run);border-color:color-mix(in srgb,var(--rsi-run) 30%,transparent)}
      .rsi-events{list-style:none;margin:0;padding:0}
      .rsi-event{border-bottom:1px solid var(--rsi-border)}
      .rsi-event:last-child{border-bottom:0}
      .rsi-event-btn{display:grid;grid-template-columns:124px 66px minmax(0,1fr);gap:12px;width:100%;
        border:0;border-radius:7px;background:none;padding:9px 6px;cursor:pointer;
        text-align:left;color:inherit;font:inherit;font-size:12px}
      .rsi-event-btn:hover{background:color-mix(in srgb,currentColor 4%,transparent)}
      .rsi-event-at{font-family:var(--font-mono,ui-monospace,Menlo,Consolas,monospace);
        font-size:11px;color:var(--dsw-alias-label-secondary)}
      .rsi-event-kind{font-size:10.5px;color:var(--dsw-alias-label-secondary);text-align:left}
      .rsi-event-sum{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-weight:550}
      .rsi-event-body{padding:0 6px 12px 202px}
      .rsi-text{margin:8px 0;font-size:12.5px;line-height:1.6;color:var(--dsw-alias-label-secondary)}
      .rsi-empty,.rsi-error{border:1px solid var(--rsi-border);border-radius:var(--rsi-radius);
        padding:26px;margin-top:18px;background:var(--rsi-surface);box-shadow:var(--rsi-shadow)}
      .rsi-empty-title,.rsi-error-title{font-size:15px;font-weight:680;margin-bottom:4px}
      .rsi-error-title{color:var(--rsi-bad)}
      .rsi-error-body{max-height:260px}
      .rsi-source{display:flex;align-items:center;gap:10px;flex-wrap:wrap;font-size:11px;
        color:var(--dsw-alias-label-secondary)}
      .rsi-badge{display:inline-flex;align-items:center;gap:5px}
      .rsi-dot{width:7px;height:7px;border-radius:50%;flex:none;background:var(--rsi-muted)}
      .rsi-dot-ok{background:var(--rsi-ok)} .rsi-dot-bad{background:var(--rsi-bad)}
      .rsi-dot-warn{background:var(--rsi-warn)} .rsi-dot-run{background:var(--rsi-run)}
      .rsi-dot-muted{background:var(--rsi-muted)}
      .rsi-actions{display:flex;gap:8px;margin-top:14px}
      .rsi-btn{border:1px solid var(--rsi-border);border-radius:8px;background:var(--rsi-surface);
        padding:6px 13px;font:inherit;font-size:12px;color:var(--dsw-alias-label-primary);cursor:pointer}
      .rsi-btn:hover{background:color-mix(in srgb,currentColor 6%,transparent)}
      .rsi-btn:focus-visible,.rsi-record-row:focus-visible,.rsi-tab:focus-visible,
      .rsi-stage-btn:focus-visible,.rsi-event-btn:focus-visible,.rsi-mode-btn:focus-visible,
      .rsi-fchip:focus-visible,.rsi-help-btn:focus-visible{
        outline:2px solid var(--rsi-run);outline-offset:2px}
      @container (max-width:860px){
        .rsi-mode{min-width:0;overflow-x:auto}
        .rsi-records{padding:12px}
        .rsi-help-panel{position:static;width:100%;max-width:none;margin-top:6px}
        .rsi-record-columns{display:none}
        .rsi-record-row{grid-template-columns:minmax(0,1fr) auto;gap:3px 12px;padding:9px 12px}
        .rsi-record-kind{grid-column:1;grid-row:1}
        .rsi-record-result{grid-column:2;grid-row:1;text-align:right}
        .rsi-record-main{grid-column:1;grid-row:2}
        .rsi-record-time{grid-column:2;grid-row:2;text-align:right;align-self:end}
        .rsi-strip{grid-template-columns:repeat(2,minmax(0,1fr))}
        .rsi-event-btn{grid-template-columns:104px 60px minmax(0,1fr)}
        .rsi-event-body{padding-left:6px}
      }
      @container (max-width:560px){
        .rsi-inner{padding:0 16px 36px}
        .rsi-head{padding:14px 0 12px}
        .rsi-strip{grid-template-columns:repeat(2,minmax(0,1fr))}
        .rsi-table{display:block;width:100%;min-width:0}
        .rsi-caption{display:block;width:100%}
        .rsi-table thead{display:none}
        .rsi-table,.rsi-table tbody,.rsi-table tr,.rsi-table th,.rsi-table td{display:block}
        .rsi-table tr{border-bottom:1px solid var(--rsi-border);padding:9px 12px}
        .rsi-table tr:last-child{border-bottom:0}
        .rsi-table tbody th{background:none;padding:2px 0 6px;font-weight:650;max-width:none}
        .rsi-sample-title{white-space:normal}
        .rsi-table td{padding:2px 0;border:0;display:flex;justify-content:space-between;gap:12px}
        .rsi-table td::before{color:var(--dsw-alias-label-secondary);font-size:11px}
        .rsi-table td:nth-child(2)::before{content:"基线"}
        .rsi-table td:nth-child(3)::before{content:"候选版本"}
        .rsi-table td:nth-child(4)::before{content:"变化"}
        .rsi-prep-table td::before{content:none}
        .rsi-stage-btn{grid-template-columns:28px minmax(0,1fr);align-items:start}
        .rsi-state-pill{grid-column:2;justify-self:start;margin-top:4px}
        .rsi-stage-copy{min-width:0}
        .rsi-stage-body{padding-left:39px}
        .rsi-event-btn{grid-template-columns:96px minmax(0,1fr)}
        .rsi-event-kind{grid-column:2;grid-row:2}
      }
      @container (max-width:420px){
        .rsi-strip{grid-template-columns:1fr}
      }
      .rsi-prep{display:grid;gap:14px;min-width:0}
      .rsi-prep-head{display:flex;justify-content:space-between;gap:14px;flex-wrap:wrap}
      .rsi-h2{margin:0;font-size:18px;line-height:1.25;font-weight:700}
      .rsi-scope{margin:0;padding:9px 11px;border:1px solid var(--rsi-border);border-radius:8px;
        background:var(--rsi-surface);font-size:12px;color:var(--dsw-alias-label-secondary)}
      .rsi-notice{margin:0;padding:8px 11px;border-radius:8px;font-size:12.5px;
        border:1px solid var(--rsi-border);background:var(--rsi-surface)}
      .rsi-notice.ok{color:var(--rsi-ok);border-color:color-mix(in srgb,var(--rsi-ok) 40%,transparent)}
      .rsi-notice.bad{color:var(--rsi-bad);border-color:color-mix(in srgb,var(--rsi-bad) 40%,transparent)}
      .rsi-steps{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:8px}
      .rsi-step-btn{display:grid;gap:3px;text-align:left;padding:9px 10px;border:1px solid var(--rsi-border);
        border-radius:9px;background:var(--rsi-surface);color:inherit;font:inherit;cursor:pointer;min-width:0}
      .rsi-step-btn[aria-pressed="true"]{border-color:color-mix(in srgb,var(--rsi-run) 55%,transparent);
        background:color-mix(in srgb,var(--rsi-run) 10%,var(--rsi-surface))}
      .rsi-step-label{font-size:12.5px;font-weight:650}
      .rsi-step-desc{font-size:11px;line-height:1.4;color:var(--dsw-alias-label-secondary)}
      .rsi-prep-card{padding:16px}
      .rsi-prep-tabs{display:flex;gap:4px;flex-wrap:wrap;margin:4px 0 12px;
        border-bottom:1px solid var(--rsi-border)}
      .rsi-prep-tabs .rsi-tab{padding:7px 10px}
      .rsi-two{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:14px}
      .rsi-field{display:grid;gap:5px;margin:9px 0;font-size:12.5px;
        color:var(--dsw-alias-label-secondary);min-width:0}
      .rsi-input,.rsi-select,.rsi-textarea{width:100%;box-sizing:border-box;border:1px solid var(--rsi-border-strong);
        border-radius:8px;background:var(--rsi-surface-raised);color:var(--dsw-alias-label-primary);
        padding:7px 9px;font:inherit;font-size:12.5px}
      .rsi-input:focus-visible,.rsi-select:focus-visible,.rsi-textarea:focus-visible{
        outline:2px solid var(--rsi-run);outline-offset:1px}
      .rsi-textarea{min-height:180px;font-family:var(--font-mono,ui-monospace,SFMono-Regular,Menlo,monospace);
        line-height:1.5;resize:vertical}
      .rsi-textarea-sm{min-height:92px}
      .rsi-textarea-preview{min-height:220px}
      .rsi-check{display:flex;align-items:center;gap:8px;margin:10px 0;font-size:12.5px}
      .rsi-actions{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0}
      .rsi-prep-block{margin-top:12px;min-width:0}
      .rsi-prep-verdict{margin:6px 0;font-size:13px;font-weight:650}
      .rsi-list-plain{margin:6px 0;padding-left:18px;font-size:12.5px;line-height:1.6}
      .rsi-pre-sm{max-height:220px;overflow:auto;font-size:12px}
      .rsi-prep-result{margin-top:10px;padding:9px 11px;border:1px solid var(--rsi-border);
        border-radius:8px;background:var(--rsi-surface)}
      .rsi-prep-result p{margin:3px 0}
      .rsi-warn{color:var(--rsi-warn);font-weight:600}
      .rsi-prep-side{display:grid;gap:8px}
      .rsi-prep-table{min-width:420px}
      .rsi-compare{display:grid;gap:14px;min-width:0}
      .rsi-compare-picker .rsi-field{margin:6px 0}
      .rsi-compare-cards{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
      .rsi-compare-card{border:1px solid var(--rsi-border);border-radius:var(--rsi-radius);
        padding:14px 16px;background:var(--rsi-surface);min-width:0}
      .rsi-compare-card-top{display:flex;align-items:center;justify-content:space-between;gap:8px;
        margin-bottom:6px}
      .rsi-chip{display:inline-flex;align-items:center;justify-content:center;min-width:22px;
        height:22px;padding:0 7px;border:1px solid var(--rsi-border-strong);border-radius:999px;
        font-size:11px;font-weight:650;color:var(--dsw-alias-label-secondary)}
      .rsi-compare-group{margin-top:14px}
      .rsi-compare-table{min-width:620px}
      .rsi-compare-table td{vertical-align:top}
      .rsi-compare-key{display:block;font-weight:600}
      .rsi-compare-value{display:block;overflow-wrap:anywhere}
      .rsi-src{display:block;margin-top:2px;font-size:10px;font-weight:400;
        color:var(--dsw-alias-label-secondary);overflow-wrap:anywhere}
      .rsi-diff-row{background:color-mix(in srgb,var(--rsi-warn) 7%,transparent)}
      .rsi-missing{color:var(--rsi-warn);font-size:11.5px}
      .rsi-chart{margin:8px 0 0}
      .rsi-chart svg{display:block;width:100%;height:auto;max-height:360px;overflow:visible}
      .rsi-chart-label{font-size:11px;fill:var(--dsw-alias-label-primary)}
      .rsi-chart-value{font-size:10px;fill:var(--dsw-alias-label-secondary)}
      .rsi-chart .rsi-missing{fill:var(--rsi-warn)}
      .rsi-chart-grid{stroke:var(--rsi-border);stroke-width:1}
      .rsi-chart-bar-a{fill:var(--rsi-run)}
      .rsi-chart-bar-b{fill:var(--rsi-warn)}
      .rsi-chart-line{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
      .rsi-chart-line-a{stroke:var(--rsi-run)}
      .rsi-chart-line-b{stroke:var(--rsi-warn)}
      .rsi-chart-dot-a{fill:var(--rsi-run)}
      .rsi-chart-dot-b{fill:var(--rsi-warn)}
      .rsi-legend{display:flex;gap:14px;flex-wrap:wrap;margin-top:6px;font-size:11px;
        color:var(--dsw-alias-label-secondary)}
      .rsi-legend-item{display:inline-flex;align-items:center;gap:6px}
      .rsi-legend-dot{width:8px;height:8px;border-radius:2px;flex:none}
      .rsi-legend-dot-a{background:var(--rsi-run)}
      .rsi-legend-dot-b{background:var(--rsi-warn)}
      @container (max-width:860px){
        .rsi-compare-cards{grid-template-columns:1fr}
      }
      @media (max-width:820px){
        .rsi-steps{grid-template-columns:repeat(2,minmax(0,1fr))}
        .rsi-two{grid-template-columns:1fr}
      }
      @media (prefers-reduced-motion:no-preference){
        .rsi-record-row,.rsi-btn,.rsi-tab,.rsi-stage-btn,.rsi-event-btn,.rsi-fchip,.rsi-mode-btn,.rsi-step-btn{
          transition:background-color .16s ease,color .16s ease,border-color .16s ease}
      }
      .rsi-stack{display:grid;gap:14px;min-width:0}
      .rsi-card-head{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:6px}
      .rsi-card-head .rsi-h3,.rsi-card-head .rsi-h2{margin:0}
      .rsi-btn-primary{background:var(--rsi-run);border-color:var(--rsi-run);color:#fff}
      .rsi-btn-primary:hover{background:color-mix(in srgb,var(--rsi-run) 86%,#000)}
      .rsi-btn:disabled{opacity:.5;cursor:not-allowed}
      .rsi-tag{display:inline-flex;align-items:center;gap:4px;margin-left:6px;padding:1px 7px;border-radius:999px;
        font-size:10.5px;line-height:1.6;border:1px solid var(--rsi-border);white-space:nowrap}
      .rsi-tag-ok{color:var(--rsi-ok);background:color-mix(in srgb,var(--rsi-ok) 8%,transparent)}
      .rsi-tag-warn{color:var(--rsi-warn);background:color-mix(in srgb,var(--rsi-warn) 8%,transparent)}
      .rsi-tag-bad{color:var(--rsi-bad);background:color-mix(in srgb,var(--rsi-bad) 8%,transparent)}
      .rsi-tag-run{color:var(--rsi-run);background:color-mix(in srgb,var(--rsi-run) 8%,transparent)}
      .rsi-tag-muted{color:var(--rsi-muted)}
      .rsi-home{display:grid;gap:16px}
      .rsi-material-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:16px;align-items:start}.rsi-material-list{max-height:260px;overflow:auto}.rsi-material-detail{position:sticky;top:12px;min-width:0}.rsi-material-detail dd{overflow-wrap:anywhere}@media(max-width:760px){.rsi-material-grid{display:flex;flex-direction:column}.rsi-material-detail{order:-1;position:static;width:100%}.rsi-material-grid>section{min-width:0;width:100%}} .rsi-home-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:10px}
      .rsi-home-card{display:grid;gap:6px;align-content:start;text-align:left;padding:14px 16px;min-height:96px;
        border:1px solid var(--rsi-border);border-radius:var(--rsi-radius);background:var(--rsi-surface);
        color:inherit;font:inherit;cursor:pointer}
      .rsi-home-card:hover{border-color:var(--rsi-run);background:var(--rsi-surface-raised)}
      .rsi-home-card:focus-visible{outline:2px solid var(--rsi-run);outline-offset:2px}
      .rsi-home-title{font-size:14px;font-weight:650}
      .rsi-home-body{font-size:12px;line-height:1.5;color:var(--dsw-alias-label-secondary)}
      .rsi-glance{margin:0 0 16px;padding:14px 16px;border-radius:var(--rsi-radius);
        border:1px solid color-mix(in srgb,var(--rsi-run) 30%,transparent);
        background:color-mix(in srgb,var(--rsi-run) 5%,var(--rsi-surface))}
      .rsi-glance-head{margin:0;font-size:15px;font-weight:680}
      .rsi-glance-sub{margin:4px 0 10px;font-size:12px;color:var(--dsw-alias-label-secondary)}
      .rsi-glance-rows{display:grid;grid-template-columns:84px minmax(0,1fr);gap:6px 12px;margin:0;font-size:12.5px;line-height:1.55}
      .rsi-glance-rows dt{color:var(--dsw-alias-label-secondary)}
      .rsi-glance-rows dd{margin:0;min-width:0;overflow-wrap:anywhere}
      .rsi-glance-rows .rsi-list-plain{margin:0;padding-left:16px}
      .rsi-trust-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:8px;margin-top:8px}
      .rsi-trust-item{display:grid;gap:3px;padding:9px 11px;border:1px solid var(--rsi-border);border-radius:8px;min-width:0}
      .rsi-trust-value{font-size:12.5px;font-weight:600;overflow-wrap:anywhere}
      .rsi-warn-list li,.rsi-warn-text{color:var(--rsi-warn);font-size:12.5px;margin:6px 0}
      .rsi-metric-help{display:inline-block;margin-left:6px;font-size:11px}
      .rsi-metric-help summary{cursor:pointer;color:var(--rsi-run);list-style:none;display:inline}
      .rsi-metric-help summary::-webkit-details-marker{display:none}
      .rsi-metric-help[open]{display:block;margin:6px 0;padding:8px 10px;border:1px solid var(--rsi-border);
        border-radius:8px;background:var(--rsi-surface-raised);font-weight:400}
      .rsi-arm{padding:12px 0;border-top:1px solid var(--rsi-border)}
      .rsi-score-matrix th[scope="row"]{position:sticky;left:0;background:var(--rsi-surface);z-index:1;white-space:nowrap}
      .rsi-score-matrix td{font-variant-numeric:tabular-nums}
      .rsi-score-matrix .rsi-score-best{background:color-mix(in srgb,var(--rsi-run) 7%,var(--rsi-surface))}
      .rsi-score-matrix .rsi-text{min-width:180px;max-width:340px;white-space:pre-wrap}
      .rsi-arm:first-of-type{border-top:0}
      .rsi-arm-head{font-size:13px;margin-bottom:6px}
      .rsi-arm-foot{display:flex;gap:14px;flex-wrap:wrap;margin-top:6px;font-size:11.5px;color:var(--dsw-alias-label-secondary)}
      .rsi-tree{list-style:none;margin:0;padding:0;display:grid;gap:3px}
      .rsi-tree-row{display:flex;align-items:center;gap:10px;font-size:12px;min-height:24px}
      .rsi-tree-id{min-width:72px;font-family:var(--font-mono,ui-monospace,Menlo,Consolas,monospace)}
      .rsi-tree-score{min-width:44px;font-weight:650;text-align:right}
      .rsi-cells{display:inline-flex;gap:2px}
      .rsi-cell{width:12px;height:12px;border-radius:3px;background:var(--rsi-border-strong)}
      .rsi-cell-ok{background:var(--rsi-ok)}
      .rsi-cell-warn{background:var(--rsi-warn)}
      .rsi-cell-bad{background:color-mix(in srgb,var(--rsi-bad) 75%,transparent)}
      .rsi-trace-list{display:grid;gap:6px;max-height:340px;overflow:auto;margin:8px 0}
      .rsi-trace-row{display:flex;gap:10px;align-items:flex-start;padding:9px 11px;border:1px solid var(--rsi-border);
        border-radius:8px;cursor:pointer}
      .rsi-trace-row.is-checked{border-color:var(--rsi-run);background:color-mix(in srgb,var(--rsi-run) 6%,transparent)}
      .rsi-trace-main{display:grid;gap:3px;min-width:0}
      .rsi-trace-title{font-size:12.5px;font-weight:620;overflow-wrap:anywhere}
      .rsi-trace-meta{font-size:11px;color:var(--dsw-alias-label-secondary)}
      .rsi-trace-facts .rsi-tag:first-child{margin-left:0}
      .rsi-region{padding:12px 0;border-top:1px solid var(--rsi-border)}
      .rsi-region-head{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
      .rsi-region-head .rsi-btn{margin-left:auto}
      .rsi-pending{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:6px 0;font-size:12px}
      .rsi-toolbar .rsi-input{max-width:320px}

    `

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
        uiWorkspaceService = workspace && typeof workspace.startSession === 'function'
          ? workspace : null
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
            name: 'main',
            key: PANEL_ID,
          }, Page)), 'rsi-observatory: main page'))
          disposers.push(ctx.effect(() => slots.inject('sidebar.panellist', () => slots.register({
            name: 'sidebar.panellist',
            id: PANEL_ID,
            order: 50,
            label: PANEL_LABEL,
          }, Icon)), 'rsi-observatory: sidebar icon'))
          // 输入框面的桥：整页组件拿不到 inputActions，只有这个面的组件拿得到。
          disposers.push(ctx.effect(() => slots.inject('conversation.input.right', () => slots.register({
            name: 'conversation.input.right',
            id: PANEL_ID + '-composer',
            order: 70,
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
      HomePanel, SCENARIOS, TrustPanel, MetricHelp, ProposalGlance, EvolutionView, CompareStats,
      AttributionResult, armLineage,
      Page, ProposalDetail, EmptyState, ErrorState, SourceBar, SummaryStrip, StageTrack,
      DecisionPanel, RolloutBlock, SampleScores, ProposalPanel, HistoryList, Gaps, DetailTabs,
      SearchDetail, CandidateScoreMatrix, AuditScoreTable, AlgorithmHelp, ALGORITHM_GUIDE, ProvenancePanel, SummaryCells,
      RecordList, RecordFilterBar, RecordsPanel, RunDetail, ResourcesPanel, ValidationPanel,
      candidateTakeInstruction, ComposerBridge, validationCandidateLabel,
      ComparePanel, ComparePicker, CompareView, ConditionTable, ResultMetricTable,
      BarChart, LineChart, CompareSnapshots,
      PrepPanel, ConfigFields, PrepMaterials, PrepProtocol, PrepEffective, PrepSamples, ExecInstruction,
      buildAgentInstruction, agentSessionNotice, matchWorkspaceId, startAgentSession,
      PREP_STEPS, prepDefaultDraft, prepRoles,
      MODES, NAV_GROUPS, RECORD_FILTERS, HELP, SAMPLE_COMMANDS, PHASE_LABEL, ACTION_LABEL,
      phaseLabel, actionLabel, budgetText, armText, rolesText, algorithmTask,
      fillComposer, fillNotice,
      decisionLabel, decisionTone, gapLabel, stopLabel, scoringText,
      formatScore, formatCost, formatAt, pairedText, stageSummary, eventKinds,
      conditionGroupLabel, compareSourceLabel, compareMissingLabel,
      compareValueText, metricValueText, formatDelta, formatRate, metricTone,
      checkTone, recordKindLabel, recordPhaseLabel,
    }

    return plugin
  },
})
