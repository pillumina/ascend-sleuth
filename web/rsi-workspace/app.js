'use strict';

/* ============================================================ 基础 */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[c]));

function fmt(value, digits = 3) {
  if (value === null || value === undefined || value === '') return '未知';
  if (typeof value === 'string') return value;
  if (typeof value !== 'number' || !isFinite(value)) return '未知';
  return String(Number(value.toFixed(digits)));
}
function pct(value) {
  return value === null || value === undefined ? '未知' : (value * 100).toFixed(1) + '%';
}
function clone(value) { return JSON.parse(JSON.stringify(value)); }
function getPath(obj, path) {
  return path.split('.').reduce((acc, key) => (acc == null ? acc : acc[key]), obj);
}
function setPath(obj, path, value) {
  const keys = path.split('.');
  let cur = obj;
  for (let i = 0; i < keys.length - 1; i += 1) {
    if (cur[keys[i]] == null || typeof cur[keys[i]] !== 'object') cur[keys[i]] = {};
    cur = cur[keys[i]];
  }
  cur[keys[keys.length - 1]] = value;
}
function saveJSON(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch (_) {} }
function loadJSON(key) { try { return JSON.parse(localStorage.getItem(key) || 'null'); } catch (_) { return null; } }

class ApiError extends Error {
  constructor(error) {
    super((error && error.message) || '请求失败');
    this.code = (error && error.code) || 'E_INTERNAL';
    this.details = (error && error.details) || {};
  }
}

async function api(endpoint, payload = {}) {
  let res;
  try {
    res = await fetch('/api/' + endpoint, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-RSI-Token': document.querySelector('meta[name="rsi-token"]')?.content || '',
      },
      body: JSON.stringify(payload),
    });
  } catch (err) {
    throw new ApiError({ code: 'E_NETWORK', message: '连不上工作区服务：' + err.message });
  }
  let json;
  try { json = await res.json(); } catch (_) {
    throw new ApiError({ code: 'E_BODY', message: `服务返回 ${res.status}，不是 JSON` });
  }
  if (!json.ok) throw new ApiError(json.error);
  return json.value;
}

function toast(message, kind = '') {
  const wrap = $('#toasts');
  const el = document.createElement('div');
  el.className = 'toast ' + kind;
  el.textContent = message;
  wrap.appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .2s'; }, 4200);
  setTimeout(() => el.remove(), 4600);
}

function badge(text, kind = 'plain') { return `<span class="badge ${kind}">${esc(text)}</span>`; }

const STATUS_KIND = {
  prepared: 'ok', generated: 'acc', confirm: 'manual', convertible: 'warn',
  missing: 'bad', unsupported: 'plain', optional: 'plain',
};
const LEVEL_KIND = { error: 'bad', warn: 'warn', manual: 'manual', info: 'plain' };
const LEVEL_LABEL = { error: '错误', warn: '警告', manual: '需人工确认', info: '信息' };
const KIND_LABEL = { enforced: '程序强制', instruction: 'Agent 遵守', review: '人工审核' };

/* ============================================================ 状态 */

const EMPTY_DRAFT = () => ({
  id: 'draft-' + Date.now().toString(36),
  algorithm: '',
  recipe: '',
  target: 'skill',
  component: '',
  goal: '',
  experimentName: '',
  experimentKind: 'real',
  seed: {},
  arms: [],
  composition: 'parallel',
  primaryArm: '',
  samples: {},
  override: { params: {}, budget: {}, seed: 0, userRules: [] },
  materials: {},
});

const S = {
  boot: null,
  draft: loadJSON('rsi-workspace-draft-v1') || EMPTY_DRAFT(),
  recipeEdits: loadJSON('rsi-workspace-recipe-edits-v1') || {},
  globalEdit: loadJSON('rsi-workspace-global-edit-v1') || null,
  overrideCache: loadJSON('rsi-workspace-overrides-v1') || {},
  view: 'algorithm',
  configTab: 'global',
  seedKind: 'file',
  seedFiles: null,
  candidates: null,
  seedPreview: null,
  materials: null,
  dataset: null,
  protocol: null,
  pkg: null,
  experiments: null,
  expDetail: null,
  changes: null,
  changeDetail: null,
  changeDiff: null,
  delivery: null,
  compare: { ids: [], goal: 'param', result: null },
  drafts: null,
  sampleRole: 'eval',
  sampleQuery: '',
  materialTab: 'requirements',
  datasetSource: '',
  datasets: null,
  datasetPreview: null,
  datasetFile: null,
  dataflow: null,
  pipeline: null,
  busy: null,
  invalidDraftInputs: new Set(),
  token: 0,
};

function invalidatePackage() {
  S.designRevision = (S.designRevision || 0) + 1;
  if (S.pkg) S.stalePackage = S.pkg.id;
  S.pkg = null;
  S.materials = null; S.dataset = null; S.protocol = null;
}

function saveDraft() {
  const fingerprint = JSON.stringify(S.draft);
  if (S.draftFingerprint !== undefined && S.draftFingerprint !== fingerprint) invalidatePackage();
  S.draftFingerprint = fingerprint;
  if (S.boot) S.overrideCache[S.draft.algorithm] = clone(S.draft.override);
  saveJSON('rsi-workspace-draft-v1', S.draft);
  saveJSON('rsi-workspace-overrides-v1', S.overrideCache);
}
function saveRecipeCache() { saveJSON('rsi-workspace-recipe-edits-v1', S.recipeEdits); }
function saveGlobalCache() { saveJSON('rsi-workspace-global-edit-v1', S.globalEdit); }

function alg() {
  if (!S.boot) return null;
  return S.boot.algorithms.find((item) => item.id === S.draft.algorithm) || null;
}
function targetInfo(id) {
  return (S.boot?.targets || []).find((item) => item.id === id) || null;
}
function defaultTarget(descriptor) {
  const targets = descriptor?.targets || [];
  const ready = targets.find((id) => targetInfo(id)?.evalReady);
  return ready || targets[0] || 'skill';
}

/* ============================================================ 导航 */

const VIEWS = [
  ['algorithm', '算法与目标', '选算法、看参数与材料要求'],
  ['config', '配置', '全局、算法、覆盖与生效值'],
  ['seed', '种子候选', '从文件、提交或历史候选取起点'],
  ['materials', '实验材料', '按算法动态准备样本与评测'],
  ['dataset', '数据检查', '格式、重叠、答案与泄露风险'],
  ['pipeline', 'Pipeline', '六点流水线、实现与数据流'],
  ['protocol', '实验约束', '强制项、指令项与人工审核项'],
  ['package', '执行包', '生成新的执行包'],
  ['packages', '执行包管理', '读取、恢复、派生、重跑与导入导出'],
  ['experiments', '实验记录', '读取 RSIStore 的真实记录'],
  ['compare', '实验对比', '条件差异、分数、逐样本与可比性'],
  ['proposals', 'Proposal 追踪', '所有实验的候选树、Diff 与 PR'],
  ['drafts', '草稿', '保存的条件与下一轮起点'],
  ['architecture', '理解 RSI', '概念、数据流与当前实验实际使用'],
];

const NAV_GROUPS = [
  ['设计实验', ['algorithm', 'config', 'seed', 'protocol', 'package', 'pipeline']],
  ['材料浏览', ['materials', 'dataset']],
  ['实验记录', ['experiments', 'compare', 'proposals', 'packages', 'drafts']],
  ['理解 RSI', ['architecture']],
];

function renderNav() {
  let index = 0;
  const labelOf = Object.fromEntries(VIEWS.map(([id, label]) => [id, label]));
  $('#nav').innerHTML = NAV_GROUPS.map(([group, ids]) => {
    const rows = ids.map((id) => {
      index += 1;
      return `<button class="nav-btn ${S.view === id ? 'active' : ''}" data-act="nav" data-view="${id}">
        <span class="ix">${String(index).padStart(2, '0')}</span>
        <span class="label">${esc(labelOf[id] || id)}</span></button>`;
    }).join('');
    return `<div class="nav-group"><div class="nav-group-label">${esc(group)}</div>${rows}</div>`;
  }).join('');
  if (S.boot) {
    $('#sideFoot').innerHTML = `
      检出：<span class="mono">${esc(S.boot.root)}</span><br>
      记录：<span class="mono">${esc(S.boot.base)}</span><br>
      HEAD：<span class="mono">${esc((S.boot.head || '').slice(0, 10))}</span>`;
  } else {
    $('#sideFoot').textContent = '连接工作区服务…';
  }
}

function setPage(title, sub, actions = '') {
  $('#pageTitle').textContent = title;
  $('#pageSub').textContent = sub;
  $('#pageActions').innerHTML = actions;
}

function loading() { return '<div class="loading"><span class="spinner"></span>读取中</div>'; }

function render() {
  renderNav();
  const fn = VIEW_FNS[S.view];
  S.token += 1;
  fn(S.token);
}
document.addEventListener('click', (event) => {
  const el = event.target.closest('[data-act]');
  if (!el) return;
  const act = el.dataset.act;
  if (act === 'nav') { S.view = el.dataset.view; render(); }
});

/* ============================================================ 视图：算法 */

function renderAlgorithm() {
  const boot = S.boot;
  setPage('算法与目标', '算法从搜索循环注册表、recipe 与 config/rsi/algorithms/ 发现；切换算法不会丢掉未保存的配置编辑。');
  if (!boot) { $('#view').innerHTML = loading(); return; }
  const current = alg();
  const cards = boot.algorithms.map((item) => {
    const materials = item.materials || [];
    const required = materials.filter((m) => m.state === 'required').length;
    const readyTargets = (item.targets || []).filter((id) => targetInfo(id)?.evalReady);
    return `
      <article class="card selectable ${current && current.id === item.id ? 'selected' : ''}"
               data-act="pick-algorithm" data-id="${esc(item.id)}">
        <div class="spread">
          <div class="row" style="gap:8px">
            <h2 style="margin:0">${esc(item.title || item.id)}</h2>
            ${badge(item.family === 'loop' ? '搜索循环' : '提案策略', item.family === 'loop' ? 'acc' : 'manual')}
            ${item.declared ? badge('已声明', 'plain') : badge('自动生成', 'warn')}
          </div>
          <span class="dim small">${esc(item.version || '')}</span>
        </div>
        <p class="muted small" style="margin:8px 0 10px">${esc(item.description || '没有描述')}</p>
        <div class="row small">
          <span class="chip">${materials.length} 类材料</span>
          <span class="chip">${required} 类必需</span>
          <span class="chip">${readyTargets.length}/${(item.targets || []).length} 个目标可评</span>
        </div>
        <div class="row small dim" style="margin-top:8px">
          ${(item.targets || []).slice(0, 5).map((id) => `<span class="chip">${esc(id)}</span>`).join('')}
        </div>
      </article>`;
  }).join('');

  const detail = current ? `
    <section class="card" style="margin-top:14px">
      <div class="spread"><h2>${esc(current.title)} · 本次实验</h2>
        <button class="btn primary" data-act="nav" data-view="config">去配置</button></div>
      <div class="grid two">
        <div>
          <label class="field">优化对象（target）
            <select data-change="target">
              ${(current.targets || []).map((id) => {
                const t = targetInfo(id);
                return `<option value="${esc(id)}" ${S.draft.target === id ? 'selected' : ''}>
                  ${esc(id)}${t && !t.evalReady ? '（评测面未实现）' : ''}</option>`;
              }).join('')}
            </select>
          </label>
          <label class="field" style="margin-top:10px">目标组件
            <input data-bind="component" value="${esc(S.draft.component)}" placeholder="如 skills/diagnose/SKILL.md">
          </label>
          <label class="field" style="margin-top:10px">实验目标
            <input data-bind="goal" value="${esc(S.draft.goal)}" placeholder="一句话：这次要验证什么">
          </label>
        </div>
        <div>
          <dl class="kv">
            <dt>执行家族</dt><dd>${esc(current.family)}（${current.family === 'loop'
              ? '由 loop / experiment arms 驱动' : '由提案策略入口执行'}）</dd>
            <dt>动作</dt><dd>${(current.execution.actions || []).map((a) =>
              `<span class="chip">${esc(a.kind)} · ${esc(a.actor)}</span>`).join(' ') || '未声明'}</dd>
            <dt>可恢复</dt><dd>${current.capabilities.resume ? '是（有状态恢复）' : '未登记'}</dd>
            <dt>逐样本分数</dt><dd>${esc(current.capabilities.perSampleScores || '未声明')}</dd>
          </dl>
        </div>
      </div>
      ${current.unsupported?.length ? `
        <h3>当前不支持</h3>
        <ul class="small muted">${current.unsupported.map((item) => `<li>${esc(item)}</li>`).join('')}</ul>` : ''}
      <h3>参数（默认值来自 recipe 或搜索循环）</h3>
      <div class="table-wrap"><table class="data">
        <thead><tr><th>参数</th><th>类型</th><th>默认</th><th>含义</th></tr></thead>
        <tbody>${(current.params || []).map((p) => `
          <tr><td class="mono">${esc(p.name)}</td><td>${esc(p.type)}</td>
          <td class="mono">${esc(JSON.stringify(p.default))}</td>
          <td class="muted">${esc(p.description || '—')}</td></tr>`).join('') ||
          '<tr><td colspan="4" class="dim">这个算法没有可调参数。</td></tr>'}</tbody>
      </table></div>
    </section>` : '';

  $('#view').innerHTML = `<div class="grid three">${cards}</div>${detail}
    ${boot.warnings?.length ? `<div class="notice warn" style="margin-top:14px">
      <b>发现告警</b>：${boot.warnings.map(esc).join('；')}</div>` : ''}`;
}

async function pickAlgorithm(id) {
  if (S.draft.algorithm === id) return;
  S.overrideCache[S.draft.algorithm] = clone(S.draft.override);
  S.draft.algorithm = id;
  const descriptor = alg();
  S.draft.recipe = descriptor.recipe || '';
  S.draft.override = S.overrideCache[id] ? clone(S.overrideCache[id])
    : { params: {}, budget: {}, seed: 0, userRules: [] };
  S.draft.target = defaultTarget(descriptor);
  S.draft.component = '';
  S.draft.seed = {};
  S.draft.arms = [];
  S.draft.composition = 'parallel';
  S.draft.primaryArm = '';
  S.draft.samples = {};
  S.materials = null; S.dataset = null; S.protocol = null; S.pkg = null;
  S.datasetSource = ''; S.datasetPreview = null; S.materialTab = 'requirements';
  saveDraft();
  render();
}
document.addEventListener('click', (event) => {
  const el = event.target.closest('[data-act="pick-algorithm"]');
  if (el) pickAlgorithm(el.dataset.id);
});

/* ============================================================ 视图：配置 */

function renderConfig(token) {
  const tab = S.configTab;
  const tabs = [['global', '全局配置'], ['algorithm', '算法配置'], ['override', '实验覆盖'], ['effective', '生效值与差异']];
  setPage('配置', '全局配置是部署共用项；算法配置是当前 recipe 原文；覆盖只作用于本次实验。',
    '<button class="btn" data-act="reload-config">从磁盘重读</button>');
  $('#view').innerHTML = `
    <div class="tabs">${tabs.map(([id, label]) => `
      <button class="tab ${tab === id ? 'active' : ''}" data-act="config-tab" data-tab="${id}">${label}</button>`).join('')}
    </div><div id="configBody">${loading()}</div>`;
  if (tab === 'global') renderGlobalConfig(token);
  else if (tab === 'algorithm') renderAlgorithmConfig(token);
  else if (tab === 'override') renderOverride();
  else renderEffective(token);
}

async function renderGlobalConfig(token) {
  const body = $('#configBody');
  try {
    if (!S.globalEdit) {
      const data = await api('config/global');
      S.globalEdit = { text: data.text, sha: data.sha256, path: data.path, exists: data.exists, dirty: false };
      saveGlobalCache();
    }
  } catch (err) { body.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; return; }
  if (token !== S.token) return;
  const edit = S.globalEdit;
  body.innerHTML = `
    <div class="grid two">
      <section class="card">
        <div class="spread"><h2>sleuth.config.yaml</h2>
          <span>${edit.dirty ? badge('有未保存修改', 'warn') : badge('与磁盘一致', 'ok')}</span></div>
        <p class="small muted">路径：<span class="mono">${esc(edit.path)}</span>。这里改的是共享部署配置，会影响本机所有会话。</p>
        <textarea class="code" id="globalText" spellcheck="false"></textarea>
        <div class="row" style="margin-top:10px">
          <button class="btn" data-act="validate-global">校验</button>
          <button class="btn primary" data-act="save-global">保存</button>
          <button class="btn ghost" data-act="reset-global">恢复磁盘版本</button>
          <span class="small dim" id="globalStatus"></span>
        </div>
      </section>
      <section class="card">
        <h2>校验结果</h2>
        <div id="globalResult" class="small muted">点「校验」检查语法与策略；保存前会自动校验。</div>
      </section>
    </div>`;
  $('#globalText').value = edit.text;
  $('#globalText').addEventListener('input', (event) => {
    edit.text = event.target.value; edit.dirty = true; invalidatePackage(); saveGlobalCache();
  });
}

async function validateGlobal() {
  const text = $('#globalText')?.value ?? S.globalEdit?.text ?? '';
  const result = await api('config/global/validate', { text });
  S.globalEdit.text = text;
  renderGlobalResult(result);
  return result;
}

function renderGlobalResult(result) {
  const box = $('#globalResult');
  if (!box) return;
  const errors = result.errors || [];
  const warnings = result.warnings || [];
  if (!errors.length) {
    box.innerHTML = `<div class="notice">校验通过。</div>
      ${warnings.length ? `<ul class="small" style="margin:10px 0 0">${warnings.map((w) => `<li>${esc(w)}</li>`).join('')}</ul>` : ''}
      ${result.summary ? `<dl class="kv small" style="margin-top:12px">
        ${Object.entries(result.summary).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(
          typeof v === 'object' ? JSON.stringify(v) : v)}</dd>`).join('')}</dl>` : ''}`;
  } else {
    box.innerHTML = `<div class="notice bad"><b>校验失败</b><ul style="margin:6px 0 0">${errors.map((e) => `<li>${esc(e)}</li>`).join('')}</ul></div>`;
  }
}

async function saveGlobal() {
  try {
    const result = await api('config/global/save', {
      text: $('#globalText').value, expectedSha: S.globalEdit.sha,
    });
    if (!result.ok) { renderGlobalResult(result); toast('配置未保存：校验失败', 'bad'); return; }
    S.globalEdit.sha = result.sha256; S.globalEdit.exists = true;
    S.globalEdit.dirty = false; saveGlobalCache();
    renderGlobalResult(result);
    toast('已保存；原文件备份在 ' + (result.backup || '运行时目录'), 'ok');
    renderConfig(S.token);
  } catch (err) { toast(err.message, 'bad'); }
}

async function renderAlgorithmConfig(token) {
  const body = $('#configBody');
  const descriptor = alg();
  if (!descriptor) { body.innerHTML = '<div class="notice">先选算法。</div>'; return; }
  try {
    if (!S.recipeEdits[descriptor.id]) {
      const data = await api('config/algorithm', {
        algorithm: descriptor.id, recipe: S.draft.recipe || '',
      });
      S.recipeEdits[descriptor.id] = {
        text: data.text || '', sha: data.sha256 || '', path: data.path || '',
        recipe: data.recipe || '', exists: data.exists, dirty: false,
        error: data.error || '', configFile: !!data.configFile,
        file: data.file || '', files: data.files || [],
        options: data.options || [],
      };
      saveRecipeCache();
    }
  } catch (err) { body.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; return; }
  if (token !== S.token) return;
  const edit = S.recipeEdits[descriptor.id];
  const options = descriptor.recipeOptions || [];
  const fileOptions = edit.files || [];
  body.innerHTML = `
    <div class="grid two">
      <section class="card">
        <div class="spread"><h2>${esc(edit.recipe || (edit.file ? edit.file.split('/').pop() : '算法配置'))}</h2>
          <span>${edit.dirty ? badge('有未保存修改', 'warn') : badge('与磁盘一致', 'ok')}</span></div>
        <p class="small muted">路径：<span class="mono">${esc(edit.path || '未定位')}</span>。
          ${edit.configFile ? '这里改的是该算法声明的配置文件；保存后执行入口直接读它。'
            : '这里改的是算法 recipe；会影响所有选了这个 recipe 的实验。'}</p>
        ${edit.configFile && fileOptions.length > 1 ? `<label class="field" style="margin-bottom:8px">配置文件
          <select data-act="pick-config-file">${fileOptions.map((item) =>
            `<option value="${esc(item.path)}" ${item.path === edit.file ? 'selected' : ''}>${esc(item.label || item.path)}</option>`).join('')}
          </select></label>` : ''}
        ${!edit.configFile && options.length > 1 ? `<label class="field" style="margin-bottom:8px">recipe
          <select data-act="pick-recipe">${options.map((id) =>
            `<option value="${esc(id)}" ${id === S.draft.recipe ? 'selected' : ''}>${esc(id)}</option>`).join('')}
          </select></label>` : ''}
        ${edit.error ? `<div class="notice warn">${esc(edit.error)}</div>` : ''}
        <textarea class="code" id="recipeText" spellcheck="false"></textarea>
        <div class="row" style="margin-top:10px">
          <button class="btn" data-act="validate-recipe">校验</button>
          <button class="btn primary" data-act="save-recipe">保存</button>
          <button class="btn ghost" data-act="reset-recipe">恢复磁盘版本</button>
        </div>
      </section>
      <section class="card">
        <h2>参数含义</h2>
        <div class="table-wrap"><table class="data">
          <thead><tr><th>参数</th><th>默认</th><th>含义</th></tr></thead>
          <tbody>${(descriptor.params || []).map((p) => `
            <tr><td class="mono">${esc(p.name)}</td><td class="mono">${esc(JSON.stringify(p.default))}</td>
            <td class="muted">${esc(p.description || '—')}</td></tr>`).join('') ||
            '<tr><td colspan="3" class="dim">没有可调参数。</td></tr>'}</tbody></table></div>
        <h3>校验结果</h3>
        <div id="recipeResult" class="small muted">修改后点「校验」。</div>
      </section>
    </div>`;
  $('#recipeText').value = edit.text;
  $('#recipeText').addEventListener('input', (event) => {
    edit.text = event.target.value; edit.dirty = true; invalidatePackage(); saveRecipeCache();
  });
}

async function saveRecipe() {
  const descriptor = alg();
  const edit = S.recipeEdits[descriptor.id];
  try {
    const result = await api('config/algorithm/save', {
      algorithm: descriptor.id, text: $('#recipeText').value, expectedSha: edit.sha,
      file: edit.file || '',
    });
    if (!result.ok) {
      $('#recipeResult').innerHTML = `<div class="notice bad">${result.errors.map(esc).join('<br>')}</div>`;
      toast('recipe 未保存：校验失败', 'bad'); return;
    }
    edit.text = $('#recipeText').value; edit.sha = result.sha256; edit.dirty = false;
    saveRecipeCache();
    $('#recipeResult').innerHTML = `<div class="notice">已保存。${result.warnings?.length
      ? '<br>' + result.warnings.map(esc).join('<br>') : ''}</div>`;
    toast('recipe 已保存', 'ok');
  } catch (err) { toast(err.message, 'bad'); }
}

function renderOverride() {
  const descriptor = alg();
  if (!descriptor) { $('#configBody').innerHTML = '<div class="notice">先选算法。</div>'; return; }
  const override = S.draft.override;
  const params = (descriptor.params || []).filter((p) => p.name !== 'seed');
  const budget = descriptor.budget || {};
  const kinds = budget.kinds || ['target_runs', 'worker_calls', 'tokens'];
  $('#configBody').innerHTML = `
    <div class="grid two">
      <section class="card">
        <h2>算法参数覆盖</h2>
        <p class="small muted">只写与默认值不同的项；不写就沿用 recipe/搜索循环的默认值。这里不改全局配置与 recipe 原文。</p>
        ${Object.hasOwn(override.params || {}, 'seed') ? '<div class="notice bad">params.seed 无效。<button class="btn" data-act="clear-param-seed">删除旧参数，使用共享随机种子</button></div>' : ''}
        <div class="grid two">
          ${params.map((p) => {
            const value = override.params?.[p.name];
            const shown = value === undefined ? '' : (typeof value === 'object' ? JSON.stringify(value) : value);
            return `<label class="field">${esc(p.name)}
              <input data-param="${esc(p.name)}" value="${esc(shown)}"
                placeholder="${esc(JSON.stringify(p.default))}">
              <span class="dim">${esc(p.type)} · ${esc(p.description || '')}</span>
            </label>`;
          }).join('') || '<p class="dim small">这个算法没有可调参数。</p>'}
        </div>
      </section>
      <section class="card">
        <h2>预算</h2>
        <div class="grid two">
          ${kinds.map((kind) => `<label class="field">${esc(kind)}
            <input type="number" min="1" data-budget="${esc(kind)}"
              value="${override.budget?.[kind] ?? ''}" placeholder="留空用默认">
            <span class="dim">${esc(budget.semantics?.[kind] || '')}</span></label>`).join('')}
        </div>
        <label class="field" style="margin-top:12px">共享随机种子（所有 Arm 使用同一整数）
          <input type="number" data-bind="override.seed" value="${override.seed ?? 0}">
        </label>
        <label class="field" style="margin-top:12px">用户补充要求（一行一条，写进执行包）
          <textarea class="code" style="min-height:120px" data-lines="override.userRules">${esc((override.userRules || []).join('\n'))}</textarea>
        </label>
        <div class="notice" style="margin-top:12px">预算与参数只进本次执行包；保存全局或 recipe 要去对应页签。</div>
      </section>
    </div>
    <section class="card" style="margin-top:14px">
      <div class="spread"><h2>实验设计：Arms</h2>
        <button class="btn ghost" data-act="arm-add">新增 Arm</button></div>
      <p class="small muted">不填 Arms 时沿用 control + candidate。参数字段来自注册表；留空沿用默认值。随机种子统一在上方设置，Arm 的 params.seed 不生效且禁止填写。</p>
      <div class="list">${(S.draft.arms || []).map((arm, index) => renderArmEditor(arm, index)).join('') || '<p class="dim">当前使用默认 control + candidate。</p>'}</div>
      <div class="grid two" style="margin-top:10px">
        <label class="field">组合方式
          <select data-bind="composition">
            <option value="parallel" ${S.draft.composition === 'parallel' ? 'selected' : ''}>parallel（并列比较）</option>
            <option value="sequential" ${S.draft.composition === 'sequential' ? 'selected' : ''}>sequential（前一组最佳文本传给后一组）</option>
          </select></label>
        <label class="field">最终复评样本角色
          <select data-bind="evalRole"><option value="">按已选样本默认（可能重复评估）</option><option value="dev" ${S.draft.evalRole === 'dev' ? 'selected' : ''}>dev（GEPA 搜索 eval 之外的独立复评）</option><option value="eval" ${S.draft.evalRole === 'eval' ? 'selected' : ''}>eval（GEPA 搜索集重复评估）</option></select></label>
        <label class="field">Primary Arm（预先指定的主要结果）
          <select data-bind="primaryArm"><option value="">使用编译器默认</option>${(S.draft.arms?.length ? S.draft.arms.filter((a) => a.enabled !== false).map((a) => a.name) : ['control', 'candidate']).map((name) => `<option value="${esc(name)}" ${S.draft.primaryArm === name ? 'selected' : ''}>${esc(name)}</option>`).join('')}</select>
        </label>
      </div>
    </section>
    <section class="card" style="margin-top:14px">
      <h2>种子候选与样本</h2>
      <div class="row small">
        种子：${S.draft.seed?.path ? badge(S.draft.seed.path, 'ok') : S.draft.seed?.text ? badge(`内联文本 · ${S.draft.seed.text.length} 字符`, 'ok') : badge('未选', 'bad')}
        <button class="btn ghost" data-act="nav" data-view="seed">去选种子</button>
        样本：${Object.entries(S.draft.samples || {}).filter(([, v]) => v?.length)
          .map(([k, v]) => `<span class="chip">${esc(k)} ${v.length}</span>`).join(' ') || badge('未选', 'bad')}
        <button class="btn ghost" data-act="nav" data-view="materials">去选样本</button>
      </div>
    </section>`;
}

function renderArmEditor(arm, index) {
  const descriptor = (S.boot.algorithms || []).find((a) => a.loop === arm.loop || a.id === arm.loop) || alg();
  const loops = [...new Set((S.boot.algorithms || []).filter((a) => a.family === 'loop').map((a) => a.loop || a.id))];
  if (arm.loop && !loops.includes(arm.loop)) loops.push(arm.loop);
  const recipes = [...new Set(['', ...(descriptor?.recipeOptions || []), arm.recipe || ''])];
  const field = (group, p) => `<label class="field">${esc(p.name)}<input data-arm-param="${esc(p.name)}" data-arm-group="${group}" data-arm-index="${index}" data-value-type="${esc(p.type || 'number')}" value="${esc(typeof arm[group]?.[p.name] === 'object' ? JSON.stringify(arm[group][p.name]) : arm[group]?.[p.name] ?? '')}" placeholder="${esc(JSON.stringify(p.default) ?? '默认')}"><span class="dim">${esc(p.description || '')}</span></label>`;
  return `<article class="card"><div class="spread"><label><input type="checkbox" data-arm-enabled="${index}" ${arm.enabled === false ? '' : 'checked'}>启用 Arm</label><div class="row"><button class="btn ghost" data-act="arm-copy" data-index="${index}">复制</button><button class="btn ghost" data-act="arm-del" data-index="${index}">删除</button></div></div>
    <div class="grid three"><label class="field">Name<input data-arm-field="name" data-arm-index="${index}" value="${esc(arm.name || '')}"></label>
    <label class="field">Loop<select data-arm-field="loop" data-arm-index="${index}">${loops.map((v) => `<option ${v === arm.loop ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select></label>
    <label class="field">Recipe<select data-arm-field="recipe" data-arm-index="${index}">${recipes.map((v) => `<option value="${esc(v)}" ${v === (arm.recipe || '') ? 'selected' : ''}>${esc(v || '使用默认')}</option>`).join('')}</select></label></div>
    <h3>搜索参数</h3><div class="grid three">${(descriptor?.params || []).filter((p) => p.name !== 'seed').map((p) => field('params', p)).join('')}</div>
    <h3>预算覆盖</h3><div class="grid three">${(descriptor?.budget?.kinds || ['target_runs', 'worker_calls', 'tokens']).map((name) => field('budget', {name, type:'number', description:descriptor?.budget?.semantics?.[name]})).join('')}</div>
    ${Object.hasOwn(arm.params || {}, 'seed') ? '<div class="notice bad">params.seed 无效，请在高级 JSON 中删除，改用共享随机种子。</div>' : ''}
    <details><summary>高级 JSON（保留未列出的原生参数）</summary><div class="grid two">${['params', 'budget'].map((key) => `<label class="field">${key}<textarea class="code" data-arm-json="${key}" data-arm-index="${index}" style="min-height:90px">${esc(JSON.stringify(arm[key] || {}, null, 2))}</textarea></label>`).join('')}</div></details></article>`;
}

async function renderEffective(token) {
  const body = $('#configBody');
  body.innerHTML = loading();
  const fingerprint = JSON.stringify(S.draft);
  try {
    const data = await api('design/compile', { draft: clone(S.draft) });
    if (token !== S.token || fingerprint !== JSON.stringify(S.draft)) return;
    if (S.invalidDraftInputs.size) throw new Error('有未保存的无效参数，请返回覆盖页修正。');
    const effective = data.effective;
    if (data.blocking?.length) throw new Error(data.blocking.join('；'));
    if (!effective || !Array.isArray(effective.arms)) throw new Error('编译接口没有返回有效 Arms；不能据此判断执行参数。');
    body.innerHTML = `<section class="card"><h2>编译后的实际执行条件</h2><p>共享随机种子：<b class="mono">${esc(effective.randomSeed)}</b> · 组合：${esc(data.composition || S.draft.composition)} · Primary：${esc(data.spec?.primary_arm || S.draft.primaryArm || '编译器默认')}</p><p class="small muted">下列值来自生成执行包使用的同一编译器。</p></section><div class="grid two" style="margin-top:14px">${effective.arms.map((arm) => `<section class="card"><h2>${esc(arm.name)} · ${esc(arm.loop)}</h2><dl class="kv"><dt>Recipe</dt><dd>${esc(arm.recipe || '默认')}</dd><dt>参数</dt><dd><pre class="block">${esc(JSON.stringify(arm.params || {}, null, 2))}</pre></dd><dt>预算</dt><dd><pre class="block">${esc(JSON.stringify(arm.budget || {}, null, 2))}</pre></dd></dl></section>`).join('')}</div>`;
  } catch (err) { if (token === S.token) body.innerHTML = `<div class="notice bad">无法编译当前草稿：${esc(err.message)}</div>`; }
}

/* ============================================================ 视图：种子 */

async function renderSeed(token) {
  invalidateSeedPreview();
  const descriptor = alg();
  setPage('种子候选', '种子是起点内容；随机种子是打乱顺序的整数。两者分开设置。');
  if (!descriptor) { $('#view').innerHTML = '<div class="notice">先选算法。</div>'; return; }
  $('#view').innerHTML = `
    <div class="grid two">
      <section class="card">
        <div class="tabs" style="margin-bottom:10px">
          ${[['file', '当前检出文件'], ['commit', '指定提交'], ['candidate', '历史候选'], ['inline', '内联文本']]
            .map(([id, label]) => `<button class="tab ${S.seedKind === id ? 'active' : ''}"
              data-act="seed-kind" data-kind="${id}">${label}</button>`).join('')}
        </div>
        <div id="seedPicker">${loading()}</div>
      </section>
      <section class="card">
        <h2>预览</h2>
        <div class="row" style="margin-bottom:8px">
          <label class="field grow">Region（可修改范围）
            <select id="seedRegion"><option value="">未指定（按 Target 规则）</option></select>
          </label>
          <label class="field" style="max-width:100px">起始行
            <input type="number" id="seedStart" min="1" placeholder="1"
              value="${S.draft.seed?.selection?.startLine || ''}">
          </label>
          <label class="field" style="max-width:100px">结束行
            <input type="number" id="seedEnd" min="1" placeholder="末行"
              value="${S.draft.seed?.selection?.endLine || ''}">
          </label>
        </div>
        <div id="seedPreview" class="small muted">选一个来源查看内容与版本。</div>
        <div class="row" style="margin-top:10px">
          <button class="btn primary" data-act="use-seed" disabled>用这个作为种子</button>
          <span class="dim small" id="seedMeta"></span>
        </div>
      </section>
    </div>
    ${S.draft.seed?.path || S.draft.seed?.text ? `<div class="notice" style="margin-top:14px">
      当前种子范围：${S.draft.seed.selection ? `第 ${S.draft.seed.selection.startLine}–${S.draft.seed.selection.endLine} 行` : '全文'} · ${esc(S.draft.seed.region || '未指定 Region')}<br>来源：<span class="mono">${esc(S.draft.seed.path || '内联文本')}</span>
      ${S.draft.seed.rev ? ' · 版本 ' + esc(S.draft.seed.rev.slice(0, 10)) : ''}
      ${S.draft.seed.digest ? ' · ' + esc(S.draft.seed.digest.slice(0, 12)) : ''}</div>` : ''}`;
  await loadSeedPicker(token);
  await loadSeedRegions(token);
}

async function loadSeedRegions(token) {
  const select = $('#seedRegion');
  if (!select) return;
  try {
    const data = await api('seed/regions', { target: S.draft.target });
    if (token !== S.token || !$('#seedRegion')) return;
    for (const region of data.regions || []) {
      const option = document.createElement('option');
      option.value = region.id;
      option.textContent = `${region.id} — ${region.description}`;
      select.appendChild(option);
    }
    if (S.draft.seed?.region) select.value = S.draft.seed.region;
  } catch (_) { /* region 只是收窄，不阻塞种子 */ }
}

async function loadSeedPicker(token) {
  const box = $('#seedPicker');
  try {
    if (S.seedKind === 'file') {
      const data = await api('seed/files', { target: S.draft.target });
      if (token !== S.token) return;
      S.seedFiles = data.files || [];
      box.innerHTML = `<div class="row small" style="margin-bottom:8px">
          ${esc(S.draft.target)} 下 ${S.seedFiles.length} 个候选文件，按路径排序。
        </div>
        <div class="list" style="max-height:420px;overflow:auto">${S.seedFiles.map((f) => `
          <button type="button" class="list-item ${S.seedPreview?.path === f.path ? 'active' : ''}"
               data-act="preview-file" data-path="${esc(f.path)}">
            <div class="grow"><div class="mono ellipsis">${esc(f.path)}</div>
              <div class="dim small">${f.bytes} 字节</div></div>
            <span class="chip">选择</span>
          </button>`).join('') || '<div class="empty"><b>没有候选文件</b>换一个目标或改用历史候选。</div>'}</div>`;
    } else if (S.seedKind === 'candidate') {
      const data = await api('seed/candidates');
      if (token !== S.token) return;
      S.candidates = data.candidates || [];
      box.innerHTML = `<div class="small dim" style="margin-bottom:8px">运行时目录里的历史候选（selected.py / candidate.patch / result.json）。</div>
        <div class="list" style="max-height:420px;overflow:auto">${S.candidates.map((f) => `
          <button type="button" class="list-item ${S.seedPreview?.path === f.path ? 'active' : ''}"
               data-act="preview-candidate" data-path="${esc(f.path)}">
            <div class="grow"><div class="mono ellipsis">${esc(f.name)}</div>
              <div class="dim small">${esc(f.summary || f.bytesLabel)}</div></div>
            <span class="chip">选择</span>
          </button>`).join('') || '<div class="empty"><b>还没有历史候选</b>先跑一次实验，或改用文件。</div>'}</div>`;
    } else if (S.seedKind === 'commit') {
      box.innerHTML = `
        <label class="field">提交号
          <input id="seedRev" placeholder="HEAD 或完整/短 sha" value="${esc(S.draft.seed?.rev || '')}">
        </label>
        <label class="field" style="margin-top:10px">文件路径
          <input id="seedPath" placeholder="skills/diagnose/SKILL.md"
            value="${esc(S.draft.seed?.path || '')}">
        </label>
        <button class="btn" style="margin-top:12px" data-act="preview-commit">读取该版本</button>`;
    } else {
      box.innerHTML = `
        <label class="field">直接粘贴内容
          <textarea class="code" id="seedInline" style="min-height:300px" placeholder="粘贴起点文本">${esc(S.draft.seed?.text || '')}</textarea>
        </label>
        <button class="btn" style="margin-top:12px" data-act="preview-inline">检查内容</button>`;
    }
  } catch (err) { box.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; }
}

function invalidateSeedPreview() {
  S.seedRequest = (S.seedRequest || 0) + 1;
  S.seedPreview = null;
  const meta = $('#seedMeta');
  if (meta) meta.textContent = '输入已变更；采用时将重新检查当前内容与范围。';
  const button = $('[data-act="use-seed"]');
  if (button) button.disabled = !S.seedSource && S.seedKind !== 'inline' && S.seedKind !== 'commit';
}

function currentSeedSpec() {
  let spec;
  if (S.seedKind === 'inline') spec = { kind: 'inline', text: $('#seedInline')?.value || '' };
  else if (S.seedKind === 'commit') spec = { kind: 'commit', rev: $('#seedRev')?.value.trim(), path: $('#seedPath')?.value.trim() };
  else spec = clone(S.seedSource || {});
  if (!spec.kind) throw new Error('先选一个来源。');
  const startText = $('#seedStart')?.value || '';
  const endText = $('#seedEnd')?.value || '';
  delete spec.selection;
  if (startText || endText) {
    const start = Number(startText), end = Number(endText);
    if (!startText || !endText || !Number.isInteger(start) || !Number.isInteger(end) || start < 1 || end < start) throw new Error('请填写完整行范围，要求 1 ≤ 起始行 ≤ 结束行。');
    spec.selection = { startLine: start, endLine: end };
  }
  return { ...spec, target: S.draft.target, region: $('#seedRegion')?.value || '' };
}

async function previewSeed(spec) {
  if (spec) S.seedSource = clone(spec);
  invalidateSeedPreview();
  const request = S.seedRequest;
  const token = S.token;
  try {
    const scoped = currentSeedSpec();
    const data = await api('seed/inspect', { seed: scoped });
    if (request !== S.seedRequest || token !== S.token) return null;
    S.seedPreview = { ...data, spec: scoped };
    renderSeedPreview();
    return S.seedPreview;
  } catch (err) { if (request === S.seedRequest) { const button = $('[data-act="use-seed"]'); if (button) button.disabled = true; } toast(err.message, 'bad'); return null; }
}

function renderSeedPreview() {
  const box = $('#seedPreview');
  const data = S.seedPreview;
  if (!box) return;
  if (!data) { box.innerHTML = '<span class="small muted">选一个来源查看内容与版本。</span>'; return; }
  box.innerHTML = `
    <dl class="kv small" style="margin-bottom:8px">
      <dt>来源</dt><dd class="mono">${esc(data.path || '内联文本')}</dd>
      <dt>版本</dt><dd class="mono">${esc(data.rev || '未记录')}</dd>
      <dt>摘要</dt><dd class="mono">${esc(data.digest.slice(0, 16))}…</dd>
      <dt>大小</dt><dd>${data.bytes} 字节 · ${data.lines} 行${data.wholeFile ? ' · 整文件' : ''}</dd>
      <dt>Region</dt><dd>${esc(data.region || '未指定')} · ${esc(data.scope?.mutationScope || '按 Target/ArtifactRule 收窄')}</dd>
      <dt>Path 许可</dt><dd>${data.scope?.pathAllowed === true ? '在 Target 允许路径内' :
        data.scope?.pathAllowed === false ? '不在 Target 允许路径内' : '未判断'}</dd>
      <dt>整文件替换</dt><dd>${esc(data.scope?.wholeFileReplace || 'unverified')}（整文件读取不等于允许整文件替换）</dd>
    </dl>
    ${data.warnings?.length ? `<div class="notice warn">${data.warnings.map(esc).join('<br>')}</div>` : ''}
    <details style="margin-top:8px"><summary class="small">完整上下文（选区外只读）</summary>
      <pre class="block" style="max-height:240px">${esc(data.contextPreview || data.preview)}</pre></details>
    <p class="small">当前采用范围：${data.selection ? `第 ${data.selection.startLine}–${data.selection.endLine} 行（行号含首尾）` : '全文'}。选区外上下文保留为只读。</p>
    <label class="field">原文（可选择文本后取行范围）<textarea class="code" id="seedSourceText" readonly style="min-height:240px">${esc(data.sourceText ?? data.fullText ?? data.contextPreview ?? data.preview)}</textarea></label>
    <button class="btn" data-act="seed-selection-lines" ${!data.sourceText && !data.fullText && data.truncated ? 'disabled' : ''}>将原文选区设为行范围</button>
    <details><summary>将采用的文本</summary><pre class="block" id="seedText">${esc(data.preview)}</pre></details>`;
  const meta = $('#seedMeta');
  if (meta) meta.textContent = '预览已更新；采用前会再次检查。';
  const button = $('[data-act="use-seed"]');
  if (button) button.disabled = false;
}

async function useSeed() {
  const data = await previewSeed();
  if (!data) return;
  const spec = clone(data.spec);
  if (spec.kind !== 'inline') delete spec.text;
  delete S.draft.mutationScope;
  S.draft.seed = { ...spec, digest: data.digest, rev: data.rev, path: data.path,
    region: data.region || spec.region || '',
    selection: data.selection || spec.selection || null,
    scope: data.scope || null, target: data.target || S.draft.target };
  saveDraft();
  toast('已设为本次种子', 'ok');
  render();
}

/* ============================================================ 视图：材料 */

async function renderMaterials(token) {
  const descriptor = alg();
  setPage('实验材料', '先看仓库里有什么数据，再看当前算法需要什么，最后绑定到本次实验。');
  if (!descriptor) { $('#view').innerHTML = '<div class="notice">先选算法。</div>'; return; }
  if (S.materialTab !== 'requirements') {
    $('#view').innerHTML = materialTabs() + '<div id="materialsAlt">' + loading() + '</div>';
    if (S.materialTab === 'explorer') await renderDatasetExplorer(token);
    else if (S.materialTab === 'roles') await renderDataRoles(token);
    else await renderDataFlow(token);
    return;
  }
  $('#view').innerHTML = loading();
  try {
    const data = await api('materials', {
      algorithm: descriptor.id, target: S.draft.target,
      seed: S.draft.seed, samples: S.draft.samples,
      materials: S.draft.materials,
    });
    if (token !== S.token) return;
    S.materials = data;
    const roles = [...new Set((data.materials || []).map((m) => m.role || m.id)
      .filter((r) => ['train', 'dev', 'eval', 'audit'].includes(r)))];
    if (descriptor.id === "gepa" && !roles.includes("dev")) roles.push("dev");
    if (!roles.includes(S.sampleRole)) S.sampleRole = roles[0] || 'eval';
    const samples = S.boot.samples || [];
    const selected = (role) => new Set(S.draft.samples?.[role] || []);
    const query = S.sampleQuery.trim().toLowerCase();
    const visible = samples.filter((s) => !query
      || s.id.toLowerCase().includes(query) || (s.title || '').toLowerCase().includes(query));
    const mine = selected(S.sampleRole);

    $('#view').innerHTML = materialTabs() + `
      <div class="grid three">
        <div class="card stat"><b>${data.summary.total}</b><span>材料项</span></div>
        <div class="card stat"><b class="${data.summary.blocked ? 'cell-bad' : 'cell-ok'}">${data.summary.blocked}</b><span>缺失的必需材料</span></div>
        <div class="card stat"><b>${data.summary.verdict}</b><span>当前判断</span></div>
      </div>
      <div class="grid two" style="margin-top:14px">
        <section>
          ${data.materials.map((m) => `
            <article class="card" style="margin-bottom:12px">
              <div class="spread">
                <div class="row" style="gap:8px"><h2 style="margin:0">${esc(m.label)}</h2>
                  ${badge(m.statusLabel, STATUS_KIND[m.status] || 'plain')}</div>
                <span class="dim small">${esc(m.role || m.id)}</span>
              </div>
              <p class="small muted" style="margin:8px 0">${esc(m.description || '')}</p>
              ${m.statusDetail ? `<p class="small">当前：${esc(m.statusDetail)}</p>` : ''}
              <p class="small">用途：${esc(m.description || m.label)}。${m.role ? '数据角色：' + esc(m.role) + '。' : ''}</p>
              ${!['seed', 'optimizer'].includes(m.id) && !['generated', 'unsupported'].includes(m.status) && !['train', 'dev', 'eval', 'audit'].includes(m.role || m.id) ? `<label class="field">本次材料路径（填写实际文件；生成包时检查）<input data-bind="materials.${esc(m.id)}.path" value="${esc(S.draft.materials?.[m.id]?.path || '')}" placeholder="本机绝对路径或仓库相对路径"></label><button class="btn ghost" data-act="check-materials">刷新材料检查</button>` : ''}
              ${m.reuse?.length ? `<p class="small">现有材料路径：${m.reuse.map((path) => `<span class="mono">${esc(path)}</span>`).join('、')}</p>` : ''}
              ${m.format ? `<p class="small"><span class="dim">格式：</span>${esc(m.format)}</p>` : ''}
              ${m.fields?.length ? `<p class="small"><span class="dim">必要字段：</span><span class="mono">${esc(m.fields.join(', '))}</span></p>` : ''}
              ${m.nextAction ? `<div class="notice warn small">${esc(m.nextAction)}</div>` : ''}
              <div class="grid two" style="margin-top:8px">
                ${m.prepare?.length ? `<div><div class="dim small">怎么准备</div><ul class="small muted">${m.prepare.map((x) => `<li>${esc(x)}</li>`).join('')}</ul></div>` : ''}
                ${m.validate?.length ? `<div><div class="dim small">怎么校验</div><ul class="small muted">${m.validate.map((x) => `<li>${esc(x)}</li>`).join('')}</ul></div>` : ''}
              </div>
              ${m.reuse?.length ? `<p class="small dim" style="margin-top:6px">可复用：<span class="mono">${esc(m.reuse.join('、'))}</span></p>` : ''}
            </article>`).join('')}
        </section>
        <section class="card" style="align-self:start;position:sticky;top:16px">
          <h2>选择样本</h2>
          <div class="tabs" style="margin-bottom:8px">
            ${roles.map((role) => `<button class="tab ${S.sampleRole === role ? 'active' : ''}"
              data-act="sample-role" data-role="${role}">${esc(role)} · ${(S.draft.samples?.[role] || []).length}</button>`).join('')}
          </div>
          <input class="input" style="width:100%" placeholder="按 id 或标题过滤"
            data-act="sample-query" value="${esc(S.sampleQuery)}">
          <div class="list" style="max-height:520px;overflow:auto;margin-top:10px">
            ${visible.map((s) => `
              <label class="list-item" style="cursor:pointer">
                <div class="grow" style="min-width:0">
                  <div class="mono ellipsis">${esc(s.id)}</div>
                  <div class="dim small ellipsis">${esc(s.purpose)} · ${esc(s.status)}${s.hasGroundTruth ? ' · 有答案' : ' · 无答案'}</div>
                  <div class="small muted ellipsis">${esc(s.title || '')}</div>
                </div>
                <input type="checkbox" data-sample="${esc(s.id)}" data-role="${esc(S.sampleRole)}"
                  ${mine.has(s.id) ? 'checked' : ''}>
              </label>`).join('') || '<div class="empty"><b>没有匹配的样本</b>换个过滤词。</div>'}
          </div>
          <p class="small dim" style="margin-top:8px">选中的样本只进本次实验；不会改样本状态或文件。</p>
        </section>
      </div>`;
  } catch (err) { $('#view').innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; }
}

/* ============================================================ 数据浏览器（材料页签） */

function materialTabs() {
  const tabs = [['requirements', '算法需求与绑定'], ['explorer', '数据来源'],
                ['roles', '数据角色说明'], ['flow', '数据流']];
  return `<div class="tabs">${tabs.map(([id, label]) => `
    <button class="tab ${S.materialTab === id ? 'active' : ''}"
      data-act="material-tab" data-tab="${id}">${esc(label)}</button>`).join('')}</div>`;
}

async function renderDatasetExplorer(token) {
  const box = $('#materialsAlt');
  if (!box) return;
  try {
    const data = await api('datasets', { algorithm: S.draft.algorithm });
    if (token !== S.token) return;
    S.datasets = data;
    if (!S.datasetSource) S.datasetSource = data.sources.find((s) => s.exists)?.id || '';
    const selected = data.sources.find((s) => s.id === S.datasetSource) || data.sources[0];
    box.innerHTML = `
      <div class="grid two">
        <section class="card">
          <h2>仓库与本地数据来源（${data.sources.filter((s) => s.exists).length}/${data.sources.length} 存在）</h2>
          <p class="small muted">存在不等于可用。兼容性按治理用途、SampleStore、Evaluator 与隔离规则判断。</p>
          <div class="list" style="max-height:620px;overflow:auto">
            ${data.sources.map((source) => `
              <div class="list-item ${selected && selected.id === source.id ? 'active' : ''}"
                   data-act="dataset-source" data-id="${esc(source.id)}" style="cursor:pointer;align-items:flex-start">
                <div class="grow" style="min-width:0">
                  <div class="spread"><b class="ellipsis">${esc(source.label)}</b>
                    ${badge(source.compatibility.level, source.compatibility.level === 'direct' ? 'ok'
                      : source.compatibility.level === 'conditional' ? 'warn'
                      : source.compatibility.level === 'convert' ? 'manual' : 'plain')}</div>
                  <div class="small dim mono ellipsis">${esc(source.path)}${source.exists ? '' : ' · 不存在'}</div>
                  <div class="small muted">${source.exists ? `${source.fileCount} 个文件 · ${source.validCount} 条有效` : '未检出'} · ${esc(source.format)}</div>
                </div>
              </div>`).join('')}
          </div>
        </section>
        <section class="card" id="datasetDetail">${renderDatasetDetail(selected)}</section>
      </div>`;
  } catch (err) { box.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; }
}

function renderDatasetDetail(source) {
  if (!source) return '<p class="small muted">选一个来源。</p>';
  return `
    <div class="spread"><h2>${esc(source.label)}</h2>
      ${badge(source.compatibility.level, source.compatibility.level === 'direct' ? 'ok' : 'warn')}</div>
    <p class="small muted">${esc(source.compatibility.reason)}</p>
    <dl class="kv small">
      <dt>用途</dt><dd>${esc(source.purpose)}</dd>
      <dt>路径</dt><dd class="mono">${esc(source.path)}<br>${esc(source.absolute)}</dd>
      <dt>存在</dt><dd>${source.exists ? '是' : '否'} · ${source.fileCount} 个文件 · ${source.validCount} 条有效</dd>
      <dt>格式与结构</dt><dd>${esc(source.format)}<br><span class="muted">${esc(source.structure)}</span></dd>
      <dt>来源与生产</dt><dd>${esc(source.origin)}</dd>
      <dt>消费者</dt><dd class="mono">${esc(source.consumers.join('、'))}</dd>
      <dt>已用于 RSI</dt><dd>${source.usedInRsi ? `是（${source.usedSamples} 条样本出现在实验记录）` : '未发现'}</dd>
      <dt>隔离与限制</dt><dd>${esc(source.limits)}</dd>
    </dl>
    <div class="row" style="margin-top:10px">
      <button class="btn" data-act="dataset-preview" data-id="${esc(source.id)}">查看真实样本</button>
      <button class="btn ghost" data-act="copy-path" data-path="${esc(source.absolute)}">复制绝对路径</button>
    </div>
    <div id="datasetPreview" style="margin-top:12px">${S.datasetPreview && S.datasetPreview.source === source.id
      ? renderDatasetPreview(S.datasetPreview) : ''}</div>`;
}

function renderDatasetPreview(preview) {
  if (!preview.available) return `<div class="notice warn">${esc(preview.reason)}</div>`;
  const structured = preview.structured
    ? `<pre class="block" style="max-height:220px">${esc(JSON.stringify(preview.structured, null, 2))}</pre>` : '';
  return `
    <div class="tabs">
      <button class="tab active">原始文件</button>
    </div>
    <p class="small dim mono">${esc(preview.path)} · ${preview.bytes} 字节</p>
    ${(preview.files || []).length ? `<details><summary class="small">目录文件（${preview.files.length}）</summary>
      <div class="list" style="max-height:180px;overflow:auto">${(preview.files || []).map((file) =>
        `<div class="list-item" data-act="dataset-file" data-source="${esc(preview.source)}"
          data-path="${esc(file.path)}" style="cursor:pointer">
          <span class="mono grow ellipsis">${esc(file.path)}</span><span class="dim small">${file.bytes} B</span></div>`).join('')}
      </div></details>` : ''}
    ${S.datasetFile?.source === preview.source ? `<div class="notice small" style="margin-top:8px">
      <b class="mono">${esc(S.datasetFile.path)}</b><br>${S.datasetFile.restricted ? esc(S.datasetFile.reason) :
      `<pre class="block" style="max-height:220px">${esc(S.datasetFile.raw || '')}</pre>`}</div>` : ''}
    ${preview.exposure ? `<div class="notice small"><b>暴露边界</b>：给 Agent ${esc(preview.exposure.agent)}；给 Evaluator ${esc(preview.exposure.evaluator)}；${esc(preview.exposure.protected)}</div>` : ''}
    <pre class="block" style="max-height:320px">${esc(preview.raw)}</pre>
    ${preview.truncated ? '<p class="small dim">预览已截断。</p>' : ''}
    <h3>结构化字段</h3>${structured || '<p class="small dim">该文件不是结构化 YAML/JSON。</p>'}`;
}

async function loadDatasetPreview(id) {
  try {
    S.datasetPreview = await api('datasets/preview', { source: id });
    renderDatasetExplorer(S.token);
  } catch (err) { toast(err.message, 'bad'); }
}

async function renderDataRoles(token) {
  const box = $('#materialsAlt');
  if (!box) return;
  try {
    const data = await api('datasets', { algorithm: S.draft.algorithm });
    if (token !== S.token) return;
    box.innerHTML = `
      <div class="notice">同一个词在三个层面含义不同：物理位置（目录）、治理用途（purpose/status）、当前算法消费角色（train/eval/...）。下表分开写。</div>
      <div class="grid two" style="margin-top:12px">
        ${data.roles.map((role) => `<section class="card">
          <div class="spread"><h2>${esc(role.label)}</h2>
            ${role.requiredByAlgorithm ? badge('当前算法需要', 'ok') : badge(role.isDataset ? '数据集' : '运行产物', 'plain')}</div>
          <p class="small muted">${esc(role.what)}</p>
          <dl class="kv small">
            <dt>为什么需要</dt><dd>${esc(role.why)}</dd>
            <dt>产生</dt><dd>${esc(role.produced)}</dd>
            <dt>消费</dt><dd>${esc(role.consumed)}</dd>
            <dt>读取者</dt><dd class="mono">${esc(role.readers.join('、') || '—')}</dd>
            <dt>仓库例子</dt><dd class="mono">${esc(role.examples.join('、'))}</dd>
            <dt>可获取样本</dt><dd>${role.available} 条</dd>
            <dt>区别</dt><dd>${esc(role.distinction)}</dd>
          </dl>
        </section>`).join('')}
      </div>`;
  } catch (err) { box.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; }
}

async function renderDataFlow(token) {
  const box = $('#materialsAlt');
  if (!box) return;
  try {
    const data = await api('dataflow', { algorithm: S.draft.algorithm });
    if (token !== S.token) return;
    S.dataflow = data;
    box.innerHTML = `
      <section class="card">
        <h2>${esc(data.algorithm)} 的数据流</h2>
        <p class="small muted">按当前算法声明的角色与动作生成，不是统一流程图。</p>
        <div class="row" style="align-items:stretch;gap:6px;flex-wrap:wrap">
          ${data.nodes.map((node, index) => `
            <div class="card" style="min-width:150px;flex:1;padding:10px">
              <div class="small dim">${String(index + 1).padStart(2, '0')}</div>
              <b class="small">${esc(node.label)}</b>
              <div class="small muted">${esc(node.detail)}</div>
            </div>${index < data.nodes.length - 1 ? '<div style="align-self:center" class="dim">→</div>' : ''}`).join('')}
        </div>
        <div class="grid three" style="margin-top:14px">
          <div class="card"><h3>运行前</h3><div class="small">${data.beforeRun.map(esc).join('、') || '无'}</div></div>
          <div class="card"><h3>运行中</h3><div class="small">${data.duringRun.map(esc).join('、') || '无'}</div></div>
          <div class="card"><h3>运行后</h3><div class="small">${data.afterRun.map(esc).join('、') || '无'}</div></div>
        </div>
        <p class="small dim" style="margin-top:10px">${data.notes.map(esc).join(' ')}</p>
      </section>`;
  } catch (err) { box.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; }
}

/* ============================================================ 视图：Pipeline */

async function renderPipeline(token) {
  setPage('Pipeline 与 Stage', '只读展示当前六点流水线、实现、输入输出与算法的关系。');
  $('#view').innerHTML = loading();
  try {
    const data = await api('pipeline', { algorithm: S.draft.algorithm });
    if (token !== S.token) return;
    S.pipeline = data;
    $('#view').innerHTML = `
      <div class="grid two">
        <section class="card">
          <div class="spread"><h2>当前 Pipeline：${esc(data.active)}</h2>
            <button class="btn ghost" data-act="nav" data-view="pipeline">刷新</button></div>
          <p class="small muted">${esc(data.description)}</p>
          <dl class="kv small">
            <dt>来源</dt><dd class="mono">${esc(data.sources.pipeline)}</dd>
            <dt>配置文件</dt><dd class="mono">${esc((data.sources.pipelineConfig || []).join('、') || '未声明')}</dd>
            <dt>算法</dt><dd>${esc(data.algorithm?.id || '未选')} · ${esc(data.algorithm?.family || '')}</dd>
            <dt>Loop / State</dt><dd>${esc(data.algorithm?.loop || '—')} · ${esc(data.algorithm?.stateSchema || '—')}</dd>
          </dl>
        </section>
        <section class="card">
          <h2>Policy 与约束</h2>
          <dl class="kv small">
            <dt>主指标</dt><dd>${esc(data.policy.primaryMetric || '未配置')}</dd>
            <dt>主成本</dt><dd>${esc(data.policy.primaryCost || '未配置')}</dd>
            <dt>自动化档位</dt><dd>${esc(data.policy.autonomy || '未配置')}</dd>
            <dt>硬约束</dt><dd>${esc((data.policy.hardConstraints || []).join('、') || '无')}</dd>
          </dl>
          ${data.algorithm ? `<h3>算法动作</h3><div class="row small">${(data.algorithm.actions || []).map((a) =>
            `<span class="chip">${esc(a.kind)} · ${esc(a.actor)}</span>`).join('') || '—'}</div>` : ''}
        </section>
      </div>
      <section class="card" style="margin-top:14px">
        <h2>六个 Stage（按执行顺序）</h2>
        <div class="table-wrap"><table class="data">
          <thead><tr><th>#</th><th>点</th><th>实现</th><th>执行者</th><th>职责</th><th>输入</th><th>输出</th><th>消费者</th></tr></thead>
          <tbody>${data.stages.map((stage, index) => `<tr>
            <td class="num">${index + 1}</td><td class="mono">${esc(stage.point)}</td>
            <td class="mono">${esc(stage.stageId)}<br><span class="dim small">${esc(stage.source)}</span></td>
            <td>${esc(stage.execution)}</td><td class="small muted">${esc(stage.description)}</td>
            <td class="small">${esc(stage.inputs.join('；'))}</td>
            <td class="small">${esc(stage.outputs.join('；'))}</td>
            <td class="small">${esc(stage.consumers.join('、'))}</td></tr>`).join('')}</tbody>
        </table></div>
      </section>
      <section class="card" style="margin-top:14px">
        <h2>可选预设</h2>
        <div class="grid three">${data.presets.map((preset) => `<div class="card">
          <div class="spread"><b>${esc(preset.name)}</b>${preset.name === data.active ? badge('当前', 'acc') : ''}</div>
          <p class="small muted">${esc(preset.description)}</p>
          <div class="small mono">${Object.entries(preset.stages || {}).map(([k, v]) => `${esc(k)}=${esc(v)}`).join('<br>')}</div>
        </div>`).join('')}</div>
      </section>
      <p class="small dim" style="margin-top:10px">${data.notes.map(esc).join(' ')}</p>`;
  } catch (err) { $('#view').innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; }
}

/* ============================================================ 视图：数据检查 */

async function renderDataset(token) {
  setPage('数据检查', '只做确定性可判的检查；判不了的标为需人工确认，不判定数据合格。');
  const selection = S.draft.samples || {};
  const total = Object.values(selection).reduce((sum, ids) => sum + (ids?.length || 0), 0);
  if (!total) {
    $('#view').innerHTML = `<div class="empty"><b>还没有选样本</b>
      先在「实验材料」里选一组样本，再回来检查。</div>`;
    return;
  }
  $('#view').innerHTML = loading();
  try {
    const data = await api('dataset/inspect', {
      samples: selection, target: S.draft.target, algorithm: S.draft.algorithm,
    });
    if (token !== S.token) return;
    S.dataset = data;
    const summary = data.summary;
    $('#view').innerHTML = `
      <div class="grid three">
        <div class="card stat"><b>${summary.total}</b><span>样本</span></div>
        <div class="card stat"><b class="${summary.errors ? 'cell-bad' : 'cell-ok'}">${summary.errors}</b><span>错误</span></div>
        <div class="card stat"><b>${summary.warnings} / ${summary.manual}</b><span>警告 / 需人工确认</span></div>
      </div>
      <div class="notice ${summary.errors ? 'bad' : 'warn'}" style="margin-top:14px">
        <b>${esc(data.verdict)}</b>。${data.notes.map(esc).join(' ')}
      </div>
      <div class="grid two" style="margin-top:14px">
        <section class="card">
          <h2>检查项</h2>
          ${data.checks.map((c) => `
            <div class="check">
              <div class="mark">${c.level === 'error' ? '✕' : c.level === 'warn' ? '!' : c.level === 'manual' ? '?' : '·'}</div>
              <div>
                <div class="spread"><b>${esc(c.title)}</b>${badge(LEVEL_LABEL[c.level], LEVEL_KIND[c.level])}</div>
                <div class="detail small muted">${esc(c.detail)}</div>
                ${c.advice ? `<div class="advice small">处理建议：${esc(c.advice)}</div>` : ''}
                ${c.sampleIds?.length ? `<div class="small dim mono">${esc(c.sampleIds.join('、'))}</div>` : ''}
              </div>
            </div>`).join('')}
        </section>
        <section class="card">
          <h2>样本明细</h2>
          <div class="table-wrap"><table class="data">
            <thead><tr><th>样本</th><th>角色</th><th>用途</th><th>答案</th><th>置信度</th></tr></thead>
            <tbody>${data.items.map((item) => item.error ? `
              <tr><td class="mono">${esc(item.id)}</td><td colspan="4" class="cell-bad">${esc(item.error)}</td></tr>` : `
              <tr><td class="mono">${esc(item.id)}</td><td>${esc(item.roles.join('、'))}</td>
                <td>${esc(item.purpose)}</td>
                <td>${item.hasGroundTruth ? '有' : '<span class="cell-bad">无</span>'}</td>
                <td class="small">${esc(item.groundTruthConfidence || '未标注')}</td></tr>`).join('')}</tbody>
          </table></div>
          <p class="small dim" style="margin-top:8px">样本内容预览与原始证据在样本文件里；工作区不改样本。</p>
        </section>
      </div>`;
  } catch (err) { $('#view').innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; }
}

/* ============================================================ 视图：实验约束 */

async function renderProtocol(token) {
  const descriptor = alg();
  setPage('实验约束', '约束来自 TargetSpec、Policy、评测面与本次覆盖；工作区不新增规则。');
  if (!descriptor) { $('#view').innerHTML = '<div class="notice">先选算法。</div>'; return; }
  $('#view').innerHTML = loading();
  try {
    const data = await api('protocol', {
      algorithm: descriptor.id, target: S.draft.target, component: S.draft.component,
      recipe: S.draft.recipe, goal: S.draft.goal, samples: S.draft.samples,
      override: S.draft.override,
    });
    if (token !== S.token) return;
    S.protocol = data;
    const groups = ['enforced', 'instruction', 'review'];
    $('#view').innerHTML = `
      <div class="grid three">
        ${groups.map((kind) => `<div class="card stat"><b>${data.counts[kind] || 0}</b>
          <span>${esc(KIND_LABEL[kind])}</span></div>`).join('')}
      </div>
      <div class="grid two" style="margin-top:14px">
        ${groups.map((kind) => `
          <section class="card">
            <h2>${esc(KIND_LABEL[kind])}</h2>
            <p class="small muted">${kind === 'enforced' ? '程序会在校验、路径或预算处拦下。'
              : kind === 'instruction' ? '原样写进执行包，只有执行者遵守。'
              : '实验跑完也不会自动通过，要人确认。'}</p>
            ${data.items.filter((i) => i.kind === kind).map((item) => `
              <div class="check"><div class="mark">${kind === 'enforced' ? '■' : kind === 'instruction' ? '→' : '?'}</div>
                <div><b>${esc(item.title)}</b>
                  <div class="detail small">${esc(item.detail)}</div>
                  <div class="small dim mono">${esc(item.source)}</div>
                  ${item.rule ? `<div class="advice small muted">${esc(item.rule)}</div>` : ''}
                </div></div>`).join('') || '<p class="dim small">没有这一类条目。</p>'}
          </section>`).join('')}
      </div>
      <p class="small dim" style="margin-top:12px">${data.notes.map(esc).join(' ')}</p>`;
  } catch (err) { $('#view').innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; }
}

/* ============================================================ 视图：执行包 */

function renderPackage() {
  const descriptor = alg();
  setPage('执行包', '把配置、种子、样本、约束与入口写成一个目录；交给 Agent 时只需引用这个包。');
  if (!descriptor) { $('#view').innerHTML = '<div class="notice">先选算法。</div>'; return; }
  const pkg = S.pkg;
  const selection = Object.entries(S.draft.samples || {}).filter(([, ids]) => ids?.length);
  $('#view').innerHTML = `
    <div class="grid two">
      <section class="card">
        <h2>本次输入</h2>
        <div class="grid two" style="margin-bottom:8px">
          <label class="field">实验名称
            <input data-bind="experimentName" value="${esc(S.draft.experimentName || '')}" placeholder="例如 GEPA 4/8 参数对照">
          </label>
          <label class="field">实验类型
            <select data-bind="experimentKind">
              <option value="real" ${S.draft.experimentKind === 'real' || !S.draft.experimentKind ? 'selected' : ''}>真实模型实验</option>
              <option value="functional" ${S.draft.experimentKind === 'functional' ? 'selected' : ''}>functional 功能验收</option>
              <option value="unknown" ${S.draft.experimentKind === 'unknown' ? 'selected' : ''}>unknown（历史包，请重选）</option>
            </select>
          </label>
        </div>
        <dl class="kv small">
          <dt>算法</dt><dd>${esc(descriptor.title)} · ${esc(descriptor.family)}</dd>
          <dt>对象</dt><dd>${esc(S.draft.target)} · ${esc(S.draft.component || '未填组件')}</dd>
          <dt>目标</dt><dd>${esc(S.draft.goal || '未填')}</dd>
          <dt>种子</dt><dd class="mono">${esc(S.draft.seed?.path || (S.draft.seed?.text ? '内联文本' : '未选'))}</dd>
          <dt>样本</dt><dd>${selection.map(([r, ids]) => `${esc(r)} ${ids.length}`).join('、') || '未选'}</dd>
          <dt>覆盖</dt><dd class="mono">${esc(JSON.stringify(S.draft.override || {}))}</dd>
        </dl>
        <div class="row" style="margin-top:12px">
          <button class="btn primary" data-act="build-package">生成执行包</button>
          <button class="btn" data-act="nav" data-view="protocol">先看约束</button>
        </div>
        <p class="small dim" style="margin-top:8px">生成前会跑配置、材料与数据检查；有错误时不建议交给 Agent。</p>
      </section>
      <section class="card">
        <h2>执行包</h2>
        <div id="packageBody" class="small muted">${S.stalePackage ? `草稿条件已更改，旧包 ${esc(S.stalePackage)} 需重新生成；历史包仍可在管理页查看。` : '还没有生成。'}</div>
      </section>
    </div>
    ${pkg ? renderPackageResult(pkg) : ''}`;
  if (pkg) bindPackageResult(pkg);
}

async function renderPackagesPage() {
  setPage('执行包管理', '读取、恢复、派生、重跑、导入导出；原始包只读。');
  $('#view').innerHTML = '<div id="packagesPanel">' + loading() + '</div>';
  await loadPackages();
}

async function loadPackages() {
  const box = $('#packagesPanel');
  if (!box) return;
  try {
    const data = await api('packages');
    S.packages = data;
    const q = (S.packageQuery || '').toLowerCase();
    const rows = (data.packages || []).filter((item) => !q ||
      [item.displayName, item.experimentName, item.packageId, item.algorithm?.id]
        .join(' ').toLowerCase().includes(q));
    box.innerHTML = `<section class="card"><div class="spread"><h2>执行包管理（${data.count}）</h2>
      <div class="row"><button class="btn ghost" data-act="packages-refresh">刷新扫描</button>
        <button class="btn ghost" data-act="copy-text" data-value="${esc(data.root)}">复制存储目录</button></div></div>
      <p class="small muted">统一存储目录：<span class="mono">${esc(data.root)}</span></p>
      <p class="small dim">每个执行包是独立文件夹；原始包只读，恢复/派生生成新草稿，不改历史包。</p>
      <div class="row" style="margin:10px 0">
        <input class="input grow" id="packageDirImport" placeholder="粘贴包含 package.yaml 的绝对目录路径">
        <button class="btn primary" data-act="packages-import-dir">从目录导入</button>
      </div>
      <details class="small" style="margin-bottom:8px"><summary>高级迁移：ZIP 导入/导出</summary>
        <div class="row" style="margin-top:6px"><input class="input grow" id="packageZipImport" placeholder="zip 绝对路径">
          <button class="btn ghost" data-act="packages-import">导入 zip</button></div>
        <p class="dim">ZIP 仅用于跨机迁移；同机交付优先直接使用目录。</p>
      </details>
      <input class="input" data-package-search value="${esc(S.packageQuery || '')}" placeholder="按实验名称、算法或 Package ID 搜索" style="margin-bottom:8px">
      <div class="list" style="max-height:320px;overflow:auto">${rows.map((item) => `
        <div class="list-item" data-act="package-open" data-id="${esc(item.packageId)}" style="cursor:pointer">
          <div class="grow"><div class="spread"><b title="${esc(item.displayName || item.packageId)}">${esc(item.displayName || item.experimentName || item.packageId)}</b>
            ${badge(item.integrity?.status || 'unknown', item.integrity?.status === 'reproducible' ? 'ok' : 'warn')}</div>
            <div class="small dim mono">${esc(item.packageId)}</div>
            <div class="small muted">${esc(item.createdAt || '时间未知')} · ${esc(item.algorithm?.id || '算法未知')} ·
              ${(item.arms || []).map((a) => esc(a.name)).join('、') || 'Arms 未知'} ·
              ${item.runCount || 0} 个 Runs · ${esc(item.experimentKind || 'unknown')}</div>
            <div class="small dim mono ellipsis">${esc(item.relativePath || item.path)}</div>
          </div></div>`).join('') || '<div class="empty">没有匹配的执行包。</div>'}</div>
      <div id="packageDetail"></div></section>`;
  } catch (err) { box.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; }
}

async function openPackageLifecycle(id) {
  try {
    const detail = await api('packages/detail', { package: id });
    S.packageDetail = detail;
    const box = $('#packageDetail');
    if (!box) return;
    box.innerHTML = `<div class="card" style="margin-top:10px">
      <div class="spread"><div><h3>${esc(detail.displayName || detail.experimentName || detail.packageId)}</h3>
        <div class="mono small">${esc(detail.packageId)}</div></div>
        ${badge(detail.integrity.status, detail.integrity.status === 'reproducible' ? 'ok' : 'warn')}</div>
      <dl class="kv small">
        <dt>实验名称</dt><dd>${esc(detail.experimentName || '未知')} · ${esc(detail.experimentKind || 'unknown')}</dd>
        <dt>Package ID</dt><dd class="mono">${esc(detail.packageId)}</dd>
        <dt>目录</dt><dd class="mono">${esc(detail.path)} <button class="btn ghost" data-act="copy-text" data-value="${esc(detail.path)}">复制目录</button></dd>
        <dt>AGENT-TASK</dt><dd class="mono">${esc(detail.agentTaskPath || '')} <button class="btn ghost" data-act="copy-text" data-value="${esc(detail.agentTaskPath || '')}">复制路径</button></dd>
        <dt>创建时间</dt><dd>${esc(detail.createdAt || '未知')}</dd>
        <dt>算法 / 组件</dt><dd>${esc(detail.algorithm?.id || '未知')} · ${esc(detail.component || '')}</dd>
        <dt>主要生效配置</dt><dd class="small">${esc(((detail.experimentSpec || {}).arms || []).length
          ? detail.experimentSpec.arms.map((a) => `${a.name}: ${JSON.stringify(a.params || {})}`).join(' · ')
          : JSON.stringify((detail.effective || {}).params || {}))}</dd>
        <dt>Runs</dt><dd>${(detail.runs || []).map((run) => run.eventId
          ? `<button class="btn ghost" data-act="open-experiment" data-id="${esc(run.eventId)}">${esc(run.runId || run.experimentId || '记录')}</button>`
          : esc(run.runId || run.experimentId || '')).join(' ') || '没有记录'}</dd>
        <dt>Run 计划</dt><dd>${(detail.runPlans || []).map((run) => esc((run.runId || '') + ' · ' + (run.status || 'prepared'))).join('、') || '没有独立 Run 副本'}</dd>
        <dt>完整性</dt><dd>${(detail.integrity.checks || []).map((check) => esc(check.id + ': ' + check.status)).join(' · ')}</dd>
        <dt>派生来源</dt><dd class="mono">${esc(detail.provenance?.parentPackageId || '无')}</dd>
      </dl>
      <div class="row">
        <button class="btn" data-act="package-restore" data-id="${esc(id)}">恢复为草稿</button>
        <button class="btn" data-act="package-rerun" data-id="${esc(id)}">生成独立 Run</button>
        <button class="btn ghost" data-act="package-derive" data-id="${esc(id)}">派生新包</button>
        <button class="btn ghost" data-act="copy-detail-task" data-id="${esc(id)}">复制完整 Agent 指令</button>
      </div>
      <details class="small" style="margin-top:8px"><summary>高级迁移：ZIP 导出 / 换行迁移</summary>
        <div class="row" style="margin-top:6px">
          <button class="btn ghost" data-act="package-export" data-id="${esc(id)}">导出 zip</button>
          <button class="btn ghost" data-act="package-migrate" data-id="${esc(id)}">检查换行迁移</button>
        </div>
      </details>
      ${renderRunCommand(detail)}
      <div id="deriveEditor"></div>
      <details style="margin-top:8px"><summary class="small">文件与原始条件</summary>
        <p class="small mono">${(detail.files || []).map((file) => esc(file.path)).join(' · ')}</p>
        <pre class="block small">${esc(JSON.stringify(detail.conditions || {}, null, 2))}</pre>
        <pre class="block small">${esc(detail.agentTask || '')}</pre>
      </details></div>`;
  } catch (err) { toast(err.message, 'bad'); }
}

function runCommand(pkg) {
  if (pkg.runCommand) return pkg.runCommand;
  if (!(pkg.functional || pkg.experimentKind === 'functional' || pkg.manifest?.functional)) return '';
  const quote = (v) => "'" + String(v).replaceAll("'", "''") + "'";
  return `python ${quote(S.boot.root.replaceAll('\\', '/') + '/scripts/rsi_workspace.py')} run --package ${quote(pkg.id || pkg.packageId)} --driver functional --root ${quote(S.boot.root)} --base ${quote(S.boot.base)}`;
}

function renderRunCommand(pkg) {
  const command = runCommand(pkg);
  if (!command) {
    if (pkg.experimentKind === 'unknown') {
      return '<h3>执行类型未知</h3><p class="small muted">这是旧包，无法可靠区分真实实验与 functional 验收。先恢复为草稿并重新选择类型，再生成新包；不要直接执行旧命令。</p>';
    }
    const task = pkg.agentTask || '';
    const match = task.match(/```bash\n([\s\S]*?)```/);
    return `<h3>真实模型实验执行</h3><p class="small muted">按 AGENT-TASK.md 的真实入口执行；不要使用 functional 命令。页面不调度任务。</p>
      ${match ? `<pre class="block">${esc(match[1].trim())}</pre><button class="btn" data-act="copy-agent-task">复制完整 Agent 指令</button>` : '<p class="small dim">AGENT-TASK.md 没有可展示的命令。</p>'}`;
  }
  return `<h3>从终端完整执行</h3><p class="small muted">在 PowerShell 中运行下列命令。每次创建独立 Run，通过现有实验状态机执行；functional 为确定性功能驱动，不代表模型收益或研究结论。页面不调度任务。</p><pre class="block">${esc(command)}</pre><button class="btn" data-act="copy-run-command" data-command="${esc(command)}" style="margin-top:8px">复制命令</button>`;
}

async function openDeriveEditor(id) {
  try {
    const restored = await api('packages/restore', {package:id});
    const parent = restored.draft;
    S.derivation = {id, parent:clone(parent), changes:{}};
    const box = $('#deriveEditor');
    if (!box) return;
    const field = (path, label, type = 'text') => `<label class="field">${esc(label)}<input type="${type}" data-derive-path="${esc(path)}" value="${esc(getPath(parent, path) ?? '')}"></label>`;
    const numeric = (p) => /^(int|integer|float|number)/.test(p.type || '');
    box.innerHTML = `<section class="card" style="margin-top:14px"><h3>从 ${esc(id)} 派生</h3><p class="small muted">表单值来自父包冻结条件；只提交与父条件不同的字段。未编辑字段保留父包值。</p>
      <div class="grid three">${field('goal', '目标')}${field('override.seed', '共享随机种子', 'number')}${field('primaryArm', 'Primary Arm')}
      <label class="field">组合方式<select data-derive-path="composition">${['parallel', 'sequential'].map((v) => `<option ${v === parent.composition ? 'selected' : ''}>${v}</option>`).join('')}</select></label></div>
      ${(parent.arms || []).map((arm, i) => {
        const desc = S.boot.algorithms.find((a) => a.id === arm.loop || a.loop === arm.loop) || alg();
        const params = [...new Set([...(desc?.params || []).filter((p) => p.name !== 'seed' && numeric(p)).map((p) => p.name), ...Object.keys(arm.params || {}).filter((k) => typeof arm.params[k] === 'number' && k !== 'seed')])];
        return `<h3>Arm ${esc(arm.name)} · ${esc(arm.loop)} · ${esc(arm.recipe || '默认')}</h3><div class="grid three">${params.map((name) => field(`arms.${i}.params.${name}`, name, 'number')).join('')}${Object.keys(arm.budget || {}).map((name) => field(`arms.${i}.budget.${name}`, '预算 ' + name, 'number')).join('')}</div>`;
      }).join('')}
      ${!parent.arms?.length ? `<div class="grid three">${(alg()?.params || []).filter((p) => p.name !== 'seed' && numeric(p)).map((p) => field('override.params.' + p.name, p.name, 'number')).join('')}</div>` : ''}
      <details><summary>父包完整条件（只读）</summary><pre class="block">${esc(JSON.stringify(parent, null, 2))}</pre></details><h3>待提交差异</h3><pre class="block" id="deriveDiff">没有修改</pre><button class="btn primary" data-act="derive-build" disabled style="margin-top:10px">生成派生包</button></section>`;
  } catch (err) { toast(err.message, 'bad'); }
}

function renderPackageResult(pkg) {
  const blocking = pkg.blocking || [];
  const manifest = pkg.manifest || {};
  const name = pkg.experimentName || manifest.experimentName || manifest.draftId || pkg.id;
  const display = pkg.displayName || manifest.displayName || name;
  const taskPath = pkg.agentTaskPath || `${pkg.path}/AGENT-TASK.md`;
  const eff = manifest.effective || {};
  const effArms = (manifest.experimentSpec || {}).arms || [];
  return `
    <section class="card" style="margin-top:14px">
      <div class="spread">
        <div><div class="small dim">实验名称</div><h2>${esc(name)}</h2>
          <div class="mono small">${esc(display)}</div></div>
        <span>${pkg.ready ? badge('就绪', 'ok') : badge('未就绪：不要执行', 'bad')}</span>
      </div>
      <dl class="kv small" style="margin-top:10px">
        <dt>Package ID</dt><dd class="mono">${esc(pkg.id)}</dd>
        <dt>目录</dt><dd class="mono">${esc(pkg.path)} <button class="btn ghost" data-act="copy-package-dir">复制</button></dd>
        <dt>AGENT-TASK</dt><dd class="mono">${esc(taskPath)} <button class="btn ghost" data-act="copy-agent-task-path">复制路径</button></dd>
        <dt>主要生效配置</dt><dd class="small">${esc(effArms.length ? effArms.map((a) => `${a.name}: ${JSON.stringify(a.params || {})}`).join(' · ') : JSON.stringify(eff.params || {}))}</dd>
        <dt>摘要</dt><dd class="mono">${esc(pkg.digest.slice(0, 16))}</dd>
      </dl>
      ${blocking.length ? `<div class="notice bad"><b>阻塞项</b><ul style="margin:6px 0 0">${blocking.map((b) => `<li>${esc(b)}</li>`).join('')}</ul></div>` : ''}
      ${renderRunCommand(pkg)}
      <div class="grid two" style="margin-top:12px">
        <div>
          <h3>文件</h3>
          <ul class="small mono">${pkg.files.map((f) => `<li>${esc(f)}</li>`).join('')}</ul>
        </div>
        <div>
          <h3>Agent 指令</h3>
          <pre class="block" style="max-height:360px" id="agentTaskText">${esc(pkg.agentTask || '（没有生成 AGENT-TASK.md）')}</pre>
          <div class="row" style="margin-top:8px">
            <button class="btn" data-act="copy-agent-task">复制完整 Agent 指令</button>
          </div>
        </div>
      </div>
    </section>`;
}

function bindPackageResult(pkg) {
  const box = $('#packageBody');
  if (box) box.innerHTML = `<b>${esc(pkg.id)}</b><br>${esc(pkg.path)}`;
}

async function buildPackage() {
  const button = $('[data-act="build-package"]');
  if (button) button.disabled = true;
  try {
    if (S.invalidDraftInputs.size || $('input:invalid,textarea.bad')) throw new Error('有尚未保存的无效输入；修正后再生成。');
    const draft = clone(S.draft);
    const fingerprint = JSON.stringify(draft);
    const revision = S.designRevision || 0;
    const data = await api('package', { draft });
    if (fingerprint !== JSON.stringify(S.draft) || revision !== (S.designRevision || 0)) { S.stalePackage = data.id; toast('生成期间草稿已变化，请重新生成。', 'bad'); return; }
    saveDraft();
    S.pkg = data; S.stalePackage = null;
    renderPackage();
    toast(data.ready ? '执行包已生成' : '执行包已生成，但有阻塞项', data.ready ? 'ok' : 'bad');
  } catch (err) {
    toast(err.message, 'bad');
  } finally { if (button) button.disabled = false; }
}

/* ============================================================ 视图：实验记录 */

async function renderExperiments(token) {
  setPage('实验记录', '数据只来自 RSIStore；缺失信息显示为未知，不补 0。');
  $('#view').innerHTML = loading();
  try {
    const data = await api('experiments');
    if (token !== S.token) return;
    S.experiments = data;
    if (S.expDetail && !S.expDetail.experiment) S.expDetail = null;
    if (S.expDetail && !data.experiments.find((e) => e.eventId === S.expDetail.experiment.eventId)) {
      S.expDetail = null;
    }
    $('#view').innerHTML = `
      <div class="grid two">
        <section class="card">
          <div class="spread"><h2>实验（${data.count}）</h2>
            <button class="btn ghost" data-act="refresh-experiments">刷新</button></div>
          <p class="small muted">源：<span class="mono">${esc(data.source.path)}</span></p>
          <div class="list" style="max-height:560px;overflow:auto">
            ${data.experiments.map((e) => `
              <div class="list-item ${S.expDetail?.experiment?.eventId === e.eventId ? 'active' : ''}"
                   data-act="open-experiment" data-id="${esc(e.eventId)}" style="cursor:pointer;align-items:flex-start">
                <div class="grow" style="min-width:0">
                  <div class="spread"><b class="ellipsis">${esc(e.title)}</b>
                    ${badge(e.decision || '未知', e.decision === 'accept' ? 'ok' : e.decision === 'insufficient' ? 'warn' : 'plain')}</div>
                  <div class="small dim mono">${esc(e.experimentId)} · ${esc(e.algorithm || '算法未知')}${e.algorithmVersion ? ' ' + esc(e.algorithmVersion) : ''}</div>
                  <div class="small muted">${esc(e.target)} · ${esc(e.component || '组件未记录')} · ${esc(e.at)}</div>
                  <div class="small">基线 ${fmt(e.baselineScore)} → 候选 ${fmt(e.candidateScore)}
                    ${e.paired ? ` · 配对 b=${e.paired.b} c=${e.paired.c} n=${e.paired.n}` : ' · 配对未知'}</div>
                </div>
                <span class="chip">${e.samples.length} 样本</span>
              </div>`).join('') || '<div class="empty"><b>还没有实验记录</b>先跑一个实验并写回 RSIStore。</div>'}
          </div>
        </section>
        <section class="card">
          <h2>明细</h2>
          <div id="experimentDetail">${S.expDetail ? renderExperimentDetail(S.expDetail) : '<p class="small muted">点左侧一条实验看逐样本分数、成本与原因。</p>'}</div>
        </section>
      </div>`;
  } catch (err) { $('#view').innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; }
}

function renderExperimentDetail(detail) {
  const e = detail.experiment;
  const ids = [...new Set([...Object.keys(e.perSample.baseline), ...Object.keys(e.perSample.candidate)])];
  const costs = Object.entries(e.costs || {});
  return `
    <div class="spread"><b>${esc(e.title)}</b>
      <button class="btn ghost" data-act="open-proposal-page" data-experiment="${esc(e.experimentId || '')}">Proposal 追踪</button>
      <button class="btn" data-act="draft-from-experiment" data-id="${esc(e.eventId)}">从这条生成草稿</button></div>
    <dl class="kv small" style="margin-top:10px">
      <dt>算法</dt><dd>${esc(e.algorithm || '未知')} ${esc(e.algorithmVersion || '')}</dd>
      <dt>对象</dt><dd>${esc(e.target)} · ${esc(e.component || '未知')}</dd>
      <dt>评测面</dt><dd>${esc(e.evalProfile || '未知')} · 执行 ${esc(e.execution || '未知')}${e.exploratory ? ' · 探索性' : ''}</dd>
      <dt>判定</dt><dd>${esc(e.decision || '未知')}</dd>
      <dt>原因</dt><dd>${esc(e.reason || '未记录')}</dd>
      <dt>已知缺口</dt><dd>${e.gaps.length ? esc(e.gaps.join('、')) : '无'}</dd>
    </dl>
    <h3>逐样本</h3>
    <div class="table-wrap"><table class="data">
      <thead><tr><th>样本</th><th class="num">基线</th><th class="num">候选</th><th class="num">变化</th></tr></thead>
      <tbody>${ids.map((id) => {
        const b = e.perSample.baseline[id]; const c = e.perSample.candidate[id];
        const delta = b === undefined || c === undefined ? null : c - b;
        return `<tr><td class="mono">${esc(id)}</td><td class="num">${b ?? '未知'}</td>
          <td class="num">${c ?? '未知'}</td>
          <td class="num ${delta > 0 ? 'cell-ok' : delta < 0 ? 'cell-bad' : ''}">${delta === null ? '未知' : (delta > 0 ? '+' : '') + delta}</td></tr>`;
      }).join('') || '<tr><td colspan="4" class="dim">没有逐样本分数。</td></tr>'}</tbody></table></div>
    <h3>成本</h3>
    ${costs.length ? `<table class="data"><thead><tr><th>维度</th><th class="num">基线</th><th class="num">候选</th></tr></thead>
      <tbody>${costs.map(([name, v]) => `<tr><td>${esc(name)}</td><td class="num">${fmt(v.baseline)}</td>
        <td class="num">${fmt(v.candidate)}</td></tr>`).join('')}</tbody></table>` : '<p class="small dim">没有成本记录。</p>'}
    <h3>候选与交付</h3>
    <div id="changesPanel" class="small muted">读取候选…</div>`;
}

async function openExperiment(id) {
  S.view = 'experiments';
  try {
    const data = await api('experiments', { id });
    S.expDetail = data;
    S.changes = null; S.changeDetail = null; S.changeDiff = null; S.delivery = null;
    await renderExperiments(S.token);
    await loadChanges(data.experiment.experimentId);
  } catch (err) { toast(err.message, 'bad'); }
}

async function loadChanges(experimentId) {
  const box = $('#changesPanel');
  if (!box) return;
  try {
    S.changes = await api('experiments/changes', { experiment: experimentId });
    renderChangesPanel();
  } catch (err) {
    box.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`;
  }
}

function candidateOrder(nodes) {
  const ordered = []; const seen = new Set();
  const visit = (arm, parent, depth) => nodes.filter((n) => n.arm === arm && (n.parentId || '') === parent).forEach((node) => {
    if (seen.has(node.nodeId)) return;
    seen.add(node.nodeId); ordered.push({ node, depth }); visit(arm, node.nativeId, depth + 1);
  });
  [...new Set(nodes.map((n) => n.arm))].forEach((arm) => visit(arm, '', 0));
  nodes.forEach((node) => { if (!seen.has(node.nodeId)) ordered.push({ node, depth: 0 }); });
  return ordered;
}

function changeBadge(node) {
  const gate = node.decision || '未判定';
  const search = node.status || '未记录';
  return `${badge('搜索 ' + search, 'plain')} ${badge('Gate ' + gate,
    gate === 'accept' ? 'ok' : gate === 'reject' ? 'bad' : 'warn')}`;
}

function renderChangesPanel() {
  const box = $('#changesPanel');
  if (!box || !S.changes) return;
  const view = S.changes;
  if (!view.runs.length) {
    box.innerHTML = `<div class="notice warn">没有可读取的候选记录。${esc(
      (view.gaps || []).map((gap) => gap.detail).join('；'))}</div>`;
    return;
  }
  const runs = view.runs.map((run) => {
    const ordered = candidateOrder(run.nodes);
    return `<div class="card" style="margin-bottom:10px">
      <div class="spread"><b>${esc(run.runId)}</b>
        ${badge(run.source, 'plain')} ${badge(run.nodes.length + ' 个节点', 'plain')}</div>
      <div class="list" style="margin-top:8px">
        ${ordered.map(({ node, depth }) => `<div class="list-item"
          data-act="change-node" data-id="${esc(node.nodeId)}"
          data-experiment="${esc(view.experimentId || '')}" style="cursor:pointer;padding-left:${12 + depth * 18}px">
          <div class="grow" style="min-width:0">
            <div class="row" style="gap:6px"><span class="mono">${esc(node.arm ? node.arm + " / " + node.nativeId : node.nativeId)}</span>
              ${node.isSeed ? badge('Seed', 'acc') : ''} ${changeBadge(node)}</div>
            <div class="small muted ellipsis">${esc(node.summary || '无摘要')} · ${esc(
              node.files.join('、') || '文件未知')}</div>
            <div class="small dim">${node.parentId ? 'parent ' + esc(node.parentId) : '根节点'} ·
              ${node.scores && Object.keys(node.scores).length ? esc(Object.entries(node.scores).map(([k, v]) => k + '=' + fmt(v)).join(' · ')) : '无评分'} ·
              ${esc(node.at || '时间未知')}</div>
          </div>
        </div>`).join('')}
      </div>
    </div>`;
  }).join('');
  const gaps = (view.gaps || []).concat(...view.runs.map((run) => run.gaps || []));
  box.innerHTML = `
    <div class="row" style="margin-bottom:8px">
      ${badge(`${view.coverage.nodes} 个可读节点`, 'plain')}
      ${badge(`${view.coverage.withContent} 个有完整内容`, view.coverage.withContent ? 'ok' : 'warn')}
      ${badge(`${view.coverage.withParent} 个有父节点`, 'plain')}
      ${view.coverage.bound ? badge('已绑定本次实验', 'ok') : badge('未确认运行绑定', 'warn')}
    </div>
    ${gaps.length ? `<div class="notice warn small">${gaps.map((gap) => esc(gap.detail)).join('；')}</div>` : ''}
    ${runs}
    <div id="changeNodePanel" style="margin-top:10px"></div>`;
}

async function openChangeNode(nodeId, experimentId) {
  try {
    S.changeDetail = await api('experiments/changes/detail', {
      node: nodeId, experiment: experimentId || '',
    });
    S.changeDiff = null; S.delivery = null;
    renderChangeNode();
    await loadChangeDiff(S.changeDetail.node.recordedDiffKind === 'unified' ? 'recorded' : 'parent');
  } catch (err) { toast(err.message, 'bad'); }
}

function renderChangeNode() {
  const box = $('#changeNodePanel');
  if (!box || !S.changeDetail) return;
  const d = S.changeDetail;
  const node = d.node;
  const scores = Object.entries(node.scores || {});
  const feedback = Object.entries(node.feedback || {});
  box.innerHTML = `
    <div class="card">
      <div class="spread"><b>${esc(node.nativeId)}</b>
        <span>${changeBadge(node)}</span></div>
      <dl class="kv small">
        <dt>Node</dt><dd class="mono">${esc(node.nodeId)}</dd>
        <dt>Parent</dt><dd class="mono">${esc(node.parentId || '无（根/Seed）')}</dd>
        <dt>目标 / 文件</dt><dd>${esc(node.target || '未知')} · <span class="mono">${esc(node.files.join('、') || '未知')}</span></dd>
        <dt>摘要</dt><dd>${esc(node.summary || '未记录')}</dd>
        <dt>预期 / 证据</dt><dd>${esc(node.expected || '未记录')} · ${esc((node.evidence || []).join('、') || '无证据引用')}</dd>
        <dt>来源</dt><dd class="mono">${esc(node.source.kind)} · ${esc(node.source.file || '')}${node.snapshotCount ? ' · ' + node.snapshotCount + ' 份快照' : ''}</dd>
        <dt>时间</dt><dd>${esc(node.at || '未记录')}</dd>
        <dt>Base Rev</dt><dd class="mono">${esc(node.baseRev || '未记录')}</dd>
        <dt>Diff 捕获</dt><dd>${node.capture ? esc(node.capture.status + (node.capture.error ? ' · ' + node.capture.error : '')) : '未记录'} ${node.verifiedDiff === false ? '（声明 Diff 未经捕获验证）' : ''}</dd>
        <dt>搜索状态</dt><dd>${esc(node.status || '未记录')}</dd>
        <dt>Gate 判定</dt><dd>${esc(node.decision || '未记录')} ${esc(node.conclusionRef || '')}</dd>
        <dt>发布授权</dt><dd>未记录（Gate accept 不等于发布授权）</dd>
      </dl>
      ${node.gaps?.length ? `<div class="notice warn small">${node.gaps.map((gap) => esc(gap.detail)).join('；')}</div>` : ''}
      <h3>评分（连续值原样保留）</h3>
      ${scores.length ? `<table class="data"><tbody>${scores.map(([k, v]) =>
        `<tr><td class="mono">${esc(k)}</td><td class="num">${fmt(v, 6)}</td></tr>`).join('')}</tbody></table>` :
        '<p class="small dim">没有评分记录。</p>'}
      <h3>Feedback</h3>
      ${feedback.length ? `<table class="data"><tbody>${feedback.map(([k, v]) =>
        `<tr><td class="mono">${esc(k)}</td><td class="small">${esc(String(v))}</td></tr>`).join('')}</tbody></table>` :
        '<p class="small dim">没有反馈记录。</p>'}
      ${Object.keys(node.feedbackDetails || {}).length ? `<details><summary class="small">反馈细节</summary>
        <table class="data"><tbody>${Object.entries(node.feedbackDetails).map(([k, v]) =>
          `<tr><td class="mono">${esc(k)}</td><td class="small">${esc(String(v))}</td></tr>`).join('')}</tbody></table></details>` : ''}
      <h3>回归</h3>
      ${Object.keys(node.regression || {}).length ? `<table class="data"><tbody>${Object.entries(node.regression).map(([k, v]) =>
        `<tr><td class="mono">${esc(k)}</td><td class="small">${esc(String(v))}</td></tr>`).join('')}</tbody></table>` :
        '<p class="small dim">没有回归记录。</p>'}
      <h3>成本</h3>
      ${Object.keys(node.costs || {}).length ? `<table class="data"><tbody>${Object.entries(node.costs).map(([k, v]) =>
        `<tr><td class="mono">${esc(k)}</td><td class="num">${fmt(v, 6)}</td></tr>`).join('')}</tbody></table>` :
        '<p class="small dim">没有成本记录。</p>'}
      <h3>Diff</h3>
      <div class="row">
        <button class="btn" data-act="change-diff" data-against="parent">与 Parent</button>
        <button class="btn" data-act="change-diff" data-against="seed">与 Seed</button>
        <button class="btn" data-act="change-diff" data-against="recorded">原始记录</button>
        <button class="btn ghost" data-act="change-mode" data-mode="side">并排视图</button>
        <button class="btn ghost" data-act="change-mode" data-mode="unified">统一视图</button>
      </div>
      <div id="changeDiffBox" style="margin-top:8px">${S.changeDiff ? renderChangeDiff(S.changeDiff) : '<p class="small dim">选择一种 Diff。</p>'}</div>
      <h3>PR 交付</h3>
      <div id="changeDeliveryBox">${S.delivery ? renderDelivery(S.delivery) : '<p class="small dim">读取中…</p>'}</div>
    </div>`;
  loadDelivery(node.nodeId, d.run.runId);
}

async function loadChangeDiff(against, mode) {
  const detail = S.changeDetail;
  if (!detail) return;
  try {
    S.changeDiff = await api('experiments/changes/diff', {
      node: detail.node.nodeId, against,
      mode: mode || (S.changeDiff?.mode || 'unified'),
      experiment: S.changes?.experimentId || '',
    });
    const box = $('#changeDiffBox');
    if (box) box.innerHTML = renderChangeDiff(S.changeDiff);
  } catch (err) { toast(err.message, 'bad'); }
}

function renderChangeDiff(diff) {
  if (!diff.available) {
    return `<div class="notice warn small">${esc(diff.reason || 'Diff 不可用')}
      ${(diff.gaps || []).map((gap) => '<br>' + esc(gap.detail)).join('')}</div>`;
  }
  if (diff.mode === 'side') {
    return `<div class="table-wrap"><table class="data"><thead><tr><th class="num">左</th><th>Parent</th>
      <th class="num">右</th><th>候选</th></tr></thead><tbody>${(diff.rows || []).map((row) =>
        `<tr class="${row.kind === 'insert' ? 'cell-ok' : row.kind === 'delete' ? 'cell-bad' : ''}">
          <td class="num">${row.leftNo ?? ''}</td><td class="mono">${esc(row.left ?? '')}</td>
          <td class="num">${row.rightNo ?? ''}</td><td class="mono">${esc(row.right ?? '')}</td></tr>`).join('')}
      </tbody></table></div>`;
  }
  const text = diff.unified || (diff.files || []).map((file) => file.unified).join('\n');
  return `<pre class="block" style="max-height:480px">${esc(text || '（空 Diff）')}</pre>
    ${diff.truncated ? '<p class="small dim">Diff 已截断。</p>' : ''}`;
}

async function loadDelivery(nodeId, runId) {
  const box = $('#changeDeliveryBox');
  if (!box) return;
  try {
    S.delivery = await api('experiments/changes/delivery', { node: nodeId });
    box.innerHTML = renderDelivery(S.delivery, nodeId, runId);
  } catch (err) {
    box.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`;
  }
}

function renderDelivery(delivery) {
  if (!delivery.linked) {
    return `<div class="notice small">${esc(delivery.reason)}</div>
      <div class="row" style="margin-top:8px">
        <input class="input" data-delivery="repo" placeholder="owner/repo">
        <input class="input" data-delivery="number" placeholder="PR number" style="max-width:120px">
        <button class="btn" data-act="delivery-link">关联已有 PR</button>
      </div>`;
  }
  const s = delivery.snapshot;
  if (!s) {
    return `<div class="notice small">已关联 ${esc(delivery.link.url)}，尚未查询状态。
      <button class="btn" data-act="delivery-refresh">查询</button></div>`;
  }
  const cons = delivery.consistency || {};
  return `
    <div class="row"><b>${esc(delivery.link.repo)}#${esc(delivery.link.number)}</b>
      ${badge(s.merged ? '已合入' : s.state || '未知', s.merged ? 'ok' : 'plain')}
      ${badge('验证 ' + (cons.level || 'unknown'),
        cons.level === 'verified' ? 'ok' : cons.level === 'error' ? 'bad' : 'manual')}
      ${s.stale ? badge('查询失败，快照过期', 'warn') : ''}</div>
    <p class="small"><a href="${esc(s.url || delivery.link.url)}" target="_blank" rel="noreferrer">${esc(s.title || 'PR')}</a></p>
    <dl class="kv small">
      <dt>Base</dt><dd class="mono">${esc(s.base?.ref || '')} ${esc(s.base?.sha || '')}</dd>
      <dt>Head</dt><dd class="mono">${esc(s.head?.ref || '')} ${esc(s.head?.sha || '')}</dd>
      <dt>Merge SHA</dt><dd class="mono">${esc(s.merge_commit_sha || '未合入/未知')}</dd>
      <dt>查询时间</dt><dd>${esc(s.fetched_at || '未知')}</dd>
      <dt>文件</dt><dd>${(s.files || []).map((f) => esc(f.filename) + (f.patchTruncated ? '（patch 截断）' : '')).join('、') || '未知'}</dd>
      <dt>Review</dt><dd>${(s.reviews || []).map((r) => esc(r.state + ' @' + (r.commit_id || 'commit?') + ' ' + (r.submitted_at || ''))).join('<br>') || '无记录'}</dd>
      <dt>CI</dt><dd>${(s.checks || []).map((c) => esc(c.name + ' ' + (c.conclusion || c.status || '') + ' @' + (c.head_sha || ''))).join('<br>') || '无记录'}</dd>
      <dt>一致性</dt><dd>${esc(cons.reason || '未判断')}</dd>
      <dt>合入后验证</dt><dd>${esc(s.postMerge || '未记录')}</dd>
    </dl>
    ${(cons.checks || []).length ? `<div class="notice warn small">${cons.checks.map((c) => esc(c.detail)).join('；')}</div>` : ''}
    ${(s.errors || []).length ? `<div class="notice warn small">查询问题：${s.errors.map((e) => esc(e)).join('；')}</div>` : ''}
    ${(s.files || []).length ? `<details><summary class="small">PR 实际修改文件与 patch</summary>
      ${(s.files || []).map((f) => `<div class="small" style="margin-top:6px"><b class="mono">${esc(f.filename)}</b>
        ${f.patchTruncated ? '（patch 截断/未提供）' : ''}
        ${f.patch ? `<pre class="block" style="max-height:220px">${esc(f.patch)}</pre>` : ''}</div>`).join('')}
      </details>` : ''}
    <button class="btn" data-act="delivery-refresh">重新查询</button>`;
}

async function draftFromExperiment(id) {
  try {
    const draft = await api('experiments/draft', { id });
    S.draft = { ...EMPTY_DRAFT(), ...draft };
    if (S.draft.algorithm && !S.boot.algorithms.find((a) => a.id === S.draft.algorithm)) {
      toast('这条记录的算法不在当前检出：草稿保留算法名，但配置页会报未知算法。', 'bad');
    }
    saveDraft();
    await api('drafts', { action: 'save', draft: S.draft });
    toast('已生成下一轮草稿', 'ok');
    S.view = 'config'; S.configTab = 'override';
    render();
  } catch (err) { toast(err.message, 'bad'); }
}

/* ============================================================ 视图：对比 */

function renderCompare(token) {
  setPage('实验对比', '至少选两个实验；先看可比性，再看分数与逐样本。');
  if (!S.experiments) {
    $('#view').innerHTML = loading();
    api('experiments').then((data) => {
      S.experiments = data;
      if (token === S.token) renderCompare(token);
    }).catch((err) => { $('#view').innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; });
    return;
  }
  const items = S.experiments.experiments;
  const chosen = new Set(S.compare.ids);
  $('#view').innerHTML = `
    <div class="grid two">
      <section class="card">
        <h2>选择实验（${chosen.size}/6）</h2>
        <div class="list" style="max-height:420px;overflow:auto">
          ${items.map((e) => `
            <label class="list-item" style="cursor:pointer;align-items:flex-start">
              <div class="grow" style="min-width:0">
                <div class="ellipsis"><b>${esc(e.title)}</b></div>
                <div class="small dim mono">${esc(e.experimentId)} · ${esc(e.algorithm || '算法未知')}</div>
                <div class="small muted">${esc(e.target)} · 基线 ${fmt(e.baselineScore)} → 候选 ${fmt(e.candidateScore)}</div>
              </div>
              <input type="checkbox" data-compare="${esc(e.eventId)}" ${chosen.has(e.eventId) ? 'checked' : ''}>
            </label>`).join('') || '<div class="empty"><b>没有可比较的实验</b></div>'}
        </div>
      </section>
      <section class="card">
        <h2>研究问题</h2>
        <label class="field">本次研究的目标变量
          <select id="goalVariable">
            <option value="algorithm" ${S.compare.goal === 'algorithm' ? 'selected' : ''}>算法（GEPA vs ReAPO 等）</option>
            <option value="param" ${S.compare.goal === 'param' ? 'selected' : ''}>参数或预算</option>
            <option value="ablation" ${S.compare.goal === 'ablation' ? 'selected' : ''}>消融 / 组件</option>
            <option value="" ${S.compare.goal === '' ? 'selected' : ''}>不声明</option>
          </select>
        </label>
        <div class="row" style="margin-top:12px">
          <button class="btn primary" data-act="run-compare" ${chosen.size < 2 ? 'disabled' : ''}>开始比较</button>
          <span class="small dim">选中的实验会按条件表逐项对照；意外变化会被标出来。</span>
        </div>
        <div class="notice" style="margin-top:12px">不同算法的 rounds 与 target_runs 不等价；预算不同不能只归因于算法。</div>
      </section>
    </div>
    <div id="compareResult">${S.compare.result ? renderCompareResult(S.compare.result) : ''}</div>`;
}

function renderCompareResult(result) {
  const cmp = result.comparability;
  const rows = result.perSample.rows || [];
  return `
    <div class="notice ${cmp.verdict === '不可直接比较' ? 'bad' : cmp.verdict === '条件一致，可直接比较' ? '' : 'warn'}"
         style="margin-top:14px"><b>${esc(cmp.verdict)}</b></div>
    <div class="grid two" style="margin-top:14px">
      <section class="card">
        <h2>条件差异</h2>
        <div class="table-wrap"><table class="data">
          <thead><tr><th>条件</th>${result.experiments.map((e) => `<th>${esc(e.experimentId)}</th>`).join('')}</tr></thead>
          <tbody>${result.conditions.rows.map((row) => `
            <tr class="${row.differs ? '' : 'dim'}"><td>${esc(row.key)}</td>
              ${row.values.map((v) => `<td class="small ${row.differs ? 'cell-mid' : ''}">${esc(
                typeof v === 'object' ? JSON.stringify(v) : (v ?? '未知'))}</td>`).join('')}</tr>`).join('')}</tbody>
        </table></div>
        ${result.unexpectedDifferences.length ? `<div class="notice warn" style="margin-top:10px">
          声明变量之外的差异：${result.unexpectedDifferences.map((d) => esc(d.key)).join('、')}</div>` : ''}
      </section>
      <section class="card">
        <h2>可比性</h2>
        ${cmp.checks.map((c) => `<div class="check"><div class="mark">${
          c.level === 'error' ? '✕' : c.level === 'warn' ? '!' : c.level === 'manual' ? '?' : '·'}</div>
          <div><div class="spread"><b>${esc(c.title)}</b>${badge(LEVEL_LABEL[c.level] || c.level, LEVEL_KIND[c.level] || 'plain')}</div>
            <div class="detail small muted">${esc(c.detail)}</div>
            ${c.advice ? `<div class="advice small">${esc(c.advice)}</div>` : ''}</div></div>`).join('')}
      </section>
    </div>
    <section class="card" style="margin-top:14px">
      <h2>总体结果</h2>
      ${barChart(result.scores)}
      <div class="legend" style="margin:6px 0 10px"><span><i class="bar-b" style="background:var(--ink-3)"></i>基线</span>
        <span><i style="background:var(--acc)"></i>候选</span></div>
      <div class="table-wrap"><table class="data">
        <thead><tr><th>实验</th><th>算法</th><th class="num">基线</th><th class="num">候选</th><th class="num">差值</th><th>配对 b/c/n</th></tr></thead>
        <tbody>${result.scores.map((row) => `<tr><td class="mono">${esc(row.experiment)}</td>
          <td>${esc(row.algorithm || '未知')}</td><td class="num">${fmt(row.baseline)}</td>
          <td class="num">${fmt(row.candidate)}</td>
          <td class="num ${row.delta > 0 ? 'cell-ok' : row.delta < 0 ? 'cell-bad' : ''}">${row.delta === null ? '未知' : (row.delta > 0 ? '+' : '') + fmt(row.delta)}</td>
          <td>${row.paired ? `b=${row.paired.b} c=${row.paired.c} n=${row.paired.n}` : '未知'}</td></tr>`).join('')}</tbody>
      </table></div>
    </section>
    <div class="grid two" style="margin-top:14px">
      <section class="card">
        <h2>逐样本结果</h2>
        ${result.perSample.available ? `
          ${lineChart(result)}
          <div class="table-wrap" style="margin-top:10px"><table class="data">
            <thead><tr><th>样本</th>${result.experiments.map((e) => `<th class="num">${esc(e.experimentId)}</th>`).join('')}</tr></thead>
            <tbody>${rows.map((row) => `<tr><td class="mono">${esc(row.sample)}</td>
              ${row.cells.map((cell) => `<td class="num ${cell.delta > 0 ? 'cell-ok' : cell.delta < 0 ? 'cell-bad' : ''}">
                ${cell.baseline ?? '?'}→${cell.candidate ?? '?'}</td>`).join('')}</tr>`).join('')}</tbody>
          </table></div>` : `<p class="small muted">${esc(result.perSample.reason)}</p>`}
      </section>
      <section class="card">
        <h2>资源消耗</h2>
        ${result.resources.available ? `<div class="table-wrap"><table class="data">
          <thead><tr><th>维度</th>${result.experiments.map((e) => `<th>${esc(e.experimentId)}</th>`).join('')}</tr></thead>
          <tbody>${result.resources.rows.map((row) => `<tr><td>${esc(row.name)}</td>
            ${row.values.map((v) => `<td class="small">${fmt(v.baseline)} → ${fmt(v.candidate)}</td>`).join('')}</tr>`).join('')}</tbody>
        </table></div>` : `<p class="small muted">${esc(result.resources.reason)}</p>`}
        <h3>回归与改善</h3>
        ${result.regressions.rows.map((row) => `<div class="small" style="margin-bottom:6px">
          <span class="mono">${esc(row.experiment)}</span>：
          ${row.improvements ? badge(`改善 ${row.improvements}`, 'ok') : ''}
          ${row.regressions ? badge(`回归 ${row.regressions}`, 'bad') : ''}
          ${row.worse.length ? `<div class="dim mono">回归样本：${esc(row.worse.join('、'))}</div>` : ''}
        </div>`).join('') || '<p class="small dim">没有逐样本回归数据。</p>'}
      </section>
    </div>
    <p class="small dim" style="margin-top:12px">${result.notes.map(esc).join(' ')}</p>`;
}

function barChart(rows) {
  const width = 760; const height = 240; const pad = { l: 42, r: 16, t: 16, b: 54 };
  const innerW = width - pad.l - pad.r; const innerH = height - pad.t - pad.b;
  const max = Math.max(0.001, ...rows.flatMap((r) => [r.baseline ?? 0, r.candidate ?? 0]));
  const groupW = innerW / Math.max(1, rows.length);
  const barW = Math.max(10, Math.min(34, groupW / 3));
  const y = (v) => pad.t + innerH - (v / max) * innerH;
  const parts = [];
  for (let i = 0; i <= 4; i += 1) {
    const value = (max / 4) * i; const yy = y(value);
    parts.push(`<line class="grid-line" x1="${pad.l}" y1="${yy}" x2="${width - pad.r}" y2="${yy}"/>`);
    parts.push(`<text x="${pad.l - 6}" y="${yy + 4}" text-anchor="end">${value.toFixed(2)}</text>`);
  }
  rows.forEach((row, i) => {
    const cx = pad.l + groupW * i + groupW / 2;
    const b = row.baseline; const c = row.candidate;
    if (b !== null && b !== undefined) parts.push(`<rect class="bar-b" x="${cx - barW - 2}" y="${y(b)}" width="${barW}" height="${pad.t + innerH - y(b)}" rx="2"/>`);
    if (c !== null && c !== undefined) parts.push(`<rect class="bar-c" x="${cx + 2}" y="${y(c)}" width="${barW}" height="${pad.t + innerH - y(c)}" rx="2"/>`);
    const label = row.experiment.length > 14 ? row.experiment.slice(0, 12) + '…' : row.experiment;
    parts.push(`<text x="${cx}" y="${height - 26}" text-anchor="middle">${esc(label)}</text>`);
  });
  parts.push(`<line class="axis" x1="${pad.l}" y1="${pad.t + innerH}" x2="${width - pad.r}" y2="${pad.t + innerH}"/>`);
  return `<svg class="chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="基线候选分数柱状图">${parts.join('')}</svg>`;
}

function lineChart(result) {
  const rows = result.perSample.rows || [];
  if (!rows.length) return '';
  const width = 760; const height = 220; const pad = { l: 36, r: 16, t: 16, b: 36 };
  const innerW = width - pad.l - pad.r; const innerH = height - pad.t - pad.b;
  const series = result.experiments.map((exp, index) => {
    let cumulative = 0;
    return {
      name: exp.experimentId,
      color: ['var(--acc)', 'var(--ok)', 'var(--manual)', 'var(--warn)'][index % 4],
      values: rows.map((row) => {
        const cell = row.cells[index];
        cumulative += cell.delta || 0;
        return cumulative;
      }),
    };
  });
  const all = series.flatMap((s) => s.values);
  const min = Math.min(0, ...all); const max = Math.max(1, ...all);
  const x = (i) => pad.l + (rows.length === 1 ? innerW / 2 : (innerW * i) / (rows.length - 1));
  const y = (v) => pad.t + innerH - ((v - min) / (max - min)) * innerH;
  const parts = [];
  const zero = y(0);
  parts.push(`<line class="axis" x1="${pad.l}" y1="${zero}" x2="${width - pad.r}" y2="${zero}"/>`);
  series.forEach((s) => {
    const points = s.values.map((v, i) => `${x(i)},${y(v)}`).join(' ');
    parts.push(`<polyline fill="none" stroke="${s.color}" stroke-width="2" points="${points}"/>`);
    s.values.forEach((v, i) => parts.push(`<circle cx="${x(i)}" cy="${y(v)}" r="2.6" fill="${s.color}"/>`));
  });
  parts.push(`<text x="${pad.l}" y="${height - 10}">按共同样本序号累计净改善（候选 - 基线）</text>`);
  return `<svg class="chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="累计净改善折线图">${parts.join('')}</svg>
    <div class="legend">${series.map((s) => `<span><i style="background:${s.color}"></i>${esc(s.name)}</span>`).join('')}</div>`;
}

async function runCompare() {
  const goal = $('#goalVariable')?.value ?? '';
  if (S.compare.ids.length < 2) return;
  try {
    const data = await api('experiments/compare', { ids: S.compare.ids, goalVariable: goal });
    S.compare.result = data;
    S.compare.goal = goal;
    renderCompare(S.token);
    toast('比较完成', 'ok');
  } catch (err) { toast(err.message, 'bad'); }
}

/* ============================================================ 视图：草稿 */

async function renderDrafts(token) {
  setPage('草稿', '草稿只存条件，不跑实验；可从历史实验生成下一轮起点。');
  $('#view').innerHTML = loading();
  try {
    const data = await api('drafts', { action: 'list' });
    if (token !== S.token) return;
    S.drafts = data.drafts || [];
    $('#view').innerHTML = `
      <section class="card">
        <div class="spread"><h2>已保存草稿（${S.drafts.length}）</h2>
          <button class="btn primary" data-act="save-draft">保存当前草稿</button></div>
        <p class="small muted">运行时目录：<span class="mono">${esc(S.boot.base)}/workspace/drafts</span></p>
        <div class="list">
          ${S.drafts.map((d) => `
            <div class="list-item" style="align-items:flex-start">
              <div class="grow" style="min-width:0">
                <div class="ellipsis"><b>${esc(d.id)}</b></div>
                <div class="small dim mono">${esc(d.algorithm || '算法未填')} · ${esc(d.target || '目标未填')} · ${esc(d.component || '组件未填')}</div>
                <div class="small muted ellipsis">${esc(d.goal || '没有目标说明')}</div>
                <div class="small dim">更新 ${esc(d.updatedAt || d.createdAt || '')}${d.fromExperiment ? ' · 来自 ' + esc(d.fromExperiment) : ''}</div>
              </div>
              <div class="row">
                <button class="btn" data-act="load-draft" data-id="${esc(d.id)}">载入</button>
                <button class="btn ghost danger" data-act="delete-draft" data-id="${esc(d.id)}">删除</button>
              </div>
            </div>`).join('') || '<div class="empty"><b>还没有草稿</b>先在执行包页生成一次，或从实验记录里复制条件。</div>'}
        </div>
      </section>`;
  } catch (err) { $('#view').innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; }
}

async function saveDraftServer() {
  try {
    await api('drafts', { action: 'save', draft: S.draft });
    toast('草稿已保存', 'ok');
    renderDrafts(S.token);
  } catch (err) { toast(err.message, 'bad'); }
}

async function loadDraftServer(id) {
  try {
    const data = await api('drafts', { action: 'get', id });
    S.draft = { ...EMPTY_DRAFT(), ...data.draft };
    S.overrideCache[S.draft.algorithm] = clone(S.draft.override || {});
    saveDraft();
    toast('已载入草稿', 'ok');
    S.view = 'config'; S.configTab = 'override';
    render();
  } catch (err) { toast(err.message, 'bad'); }
}

/* ============================================================ 事件绑定 */

async function renderArchitecture() {
  if (!S.pipeline && S.draft?.algorithm) {
    try { S.pipeline = await api('pipeline', { algorithm: S.draft.algorithm }); }
    catch (_) { /* 读不到时下面显示声明缺失 */ }
  }
  const d = S.draft || {};
  const descriptor = alg();
  const concepts = [
    ['TargetSpec', '改哪一类对象；固定权限与工件规则', 'scripts/evolve/targets/base.py'],
    ['RegionSpec', '已登记的可修改区域；工作台只能收窄', 'scripts/evolve/regions.py'],
    ['ArtifactRule', '路径许可、体积上限与写前检查', 'scripts/evolve/targets/artifacts.py'],
    ['Object Type', '评估对象（diagnosis/case/...），不等于 Target', 'scripts/evolve/object_types.py'],
    ['ExperimentSpec', '一次多臂实验的描述', 'scripts/evolve/experiment_spec.py'],
    ['ArmSpec', '一组算法/recipe/参数/预算/角色', 'scripts/evolve/experiment_spec.py'],
    ['LoopSpec', '搜索循环注册项与参数默认值', 'scripts/evolve/loops/registry.py'],
    ['Pipeline / Stage', '一组 Stage 选择，不等于搜索循环', 'scripts/evolve/stages.py'],
    ['SearchLoop / State', '算法状态机与可恢复状态', 'scripts/evolve/loops/'],
    ['Candidate / Snapshot', '待评估版本；不必有 Proposal', 'scripts/evolve/loops/contract.py'],
    ['Proposal', '带修改说明、工件与证据的提案', 'scripts/evolve/proposal_engine.py'],
    ['Gate / Decision', '按证据与 Policy 作正式判定', 'scripts/evolve/decision.py'],
    ['RSIStore', '实验与关联事件持久记录', 'scripts/evolve/store/'],
    ['Proposal Traceability', '候选、Diff、PR 的只读追踪', 'scripts/evolve/workspace/changes.py'],
  ];
  const rows = concepts.map(([name, what, source]) => `<tr>
    <td class="mono">${esc(name)}</td><td>${esc(what)}</td>
    <td class="mono small">${esc(source)}</td></tr>`).join('');
  const stages = (S.pipeline?.stages || []).map((stage) => `<li>
    <b>${esc(stage.stageId)}</b> · ${esc(stage.execution || '')} · ${esc(stage.description || '')}
    <span class="dim small">— ${esc(stage.source || '')}</span></li>`).join('') ||
    '<li class="dim">未读取 Pipeline；到 Pipeline 页查看实际注册项。</li>';
  const state = descriptor?.family === 'policy' ? 'Policy / 原生脚本入口' :
    descriptor?.loop ? `Loop: ${descriptor.loop}` : '未选择';
  const arms = (d.arms || []).filter((arm) => arm.enabled !== false);
  $('#view').innerHTML = `
    <div class="grid two">
      <section class="card">
        <h2>本次实验</h2>
        <dl class="kv small">
          <dt>算法</dt><dd>${esc(descriptor?.label || d.algorithm || '未选')} · ${esc(state)}</dd>
          <dt>Target / Component</dt><dd>${esc(d.target || '未选')} · ${esc(d.component || '未填')}</dd>
          <dt>Region</dt><dd>${esc(d.seed?.region || '未指定')} · ${esc(d.seed?.scope?.mutationScope || '按规则')}</dd>
          <dt>Seed</dt><dd class="mono">${esc(d.seed?.path || (d.seed?.text ? '内联文本' : '未选'))}</dd>
          <dt>Composition</dt><dd>${esc(d.composition || 'parallel')} · Primary ${esc(d.primaryArm || '未指定')}</dd>
          <dt>Arms</dt><dd>${arms.length ? arms.map((a) => esc(a.name)).join('、') : '默认 control + candidate'}</dd>
          <dt>评估角色</dt><dd>${esc(Object.entries(d.samples || {}).filter(([, v]) => v?.length)
            .map(([k, v]) => k + '=' + v.length).join(' · ') || '未绑定')}</dd>
        </dl>
        <div class="notice small">Registry 声明、执行入口绑定、本次运行证据是三件事；这里展示的是前两件与当前草稿，不宣称已经执行。
          <button class="btn ghost" data-act="open-proposal-page">看真实候选实例</button></div>
      </section>
      <section class="card">
        <h2>数据流</h2>
        <pre class="block small">Seed → Arm/Loop(spec, params, budget)
     → State/Action → Candidate
     → Evaluator 评分 → Gate 判定
     → Proposal/候选记录 → PR（显式关联）
     → RSIStore / 实验记录</pre>
        <p class="small muted">搜索内 selected、Gate accept、发布授权、PR merge 是四种状态，不能合并展示。</p>
      </section>
    </div>
    <section class="card" style="margin-top:14px">
      <h2>概念与源码位置</h2>
      <div class="table-wrap"><table class="data"><thead><tr><th>概念</th><th>边界</th><th>源码</th></tr></thead>
        <tbody>${rows}</tbody></table></div>
    </section>
    <section class="card" style="margin-top:14px">
      <h2>当前 Pipeline Stage（声明）</h2>
      <ul class="small">${stages}</ul>
      <p class="small dim">Stage 只有出现在运行事件里才算执行证据；未运行时不标“已使用”。</p>
    </section>`;
  setPage('理解 RSI', '从当前草稿出发理解概念；这里只读，不修改实验。');
}

async function renderProposals() {
  setPage('Proposal 追踪', '直接浏览所有有真实记录的候选；树只按记录里的 Parent 连接，不补造关系。');
  $('#view').innerHTML = `<div class="proposal-grid">
    <section class="card"><h2>实验与 Run</h2>
      <input class="input" data-proposal-search placeholder="搜索实验、Target、Algorithm">
      <select class="input" data-proposal-origin style="margin-top:6px">
        <option value="">全部来源</option><option value="execution">execution</option>
        <option value="probe">probe</option><option value="manual">manual</option>
        <option value="import">import</option><option value="unknown">unknown</option>
      </select>
      <div id="proposalExperiments" class="list" style="max-height:620px;overflow:auto;margin-top:8px">${loading()}</div>
    </section>
    <section class="card"><h2>Candidate Evolution Tree</h2>
      <div id="proposalTree" class="small muted">选左侧一条实验。</div></section>
    <section class="card"><h2>候选与提案</h2>
      <div id="proposalDetailBody" class="small muted">选一个候选。</div></section>
  </div>`;
  try {
    const data = await api('experiments');
    S.proposalExperiments = data.experiments || [];
    renderProposalExperimentList();
    const target = S.proposalExperiments.find((item) => item.experimentId === S.proposalExperiment)
      || S.proposalExperiments[0];
    if (target) await loadProposalExperiment(target.experimentId);
  } catch (err) { $('#proposalExperiments').innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; }
}

function renderProposalExperimentList() {
  const box = $('#proposalExperiments');
  if (!box) return;
  const query = (S.proposalQuery || '').toLowerCase();
  const origin = S.proposalOrigin || '';
  const rows = (S.proposalExperiments || []).filter((item) => (!origin || (item.origin || 'unknown') === origin)
    && (!query || [item.title, item.algorithm, item.target, item.component, item.experimentId]
      .join(' ').toLowerCase().includes(query)));
  box.innerHTML = rows.map((item) => `<div class="list-item ${S.proposalExperiment === item.experimentId ? 'active' : ''}"
    data-act="proposal-experiment" data-id="${esc(item.experimentId)}" style="cursor:pointer">
    <div class="grow"><div class="spread"><b style="white-space:normal" title="${esc(item.title)}">${esc(item.title)}</b>
      ${badge(item.decision || '未知', item.decision === 'accept' ? 'ok' : 'warn')}</div>
      <div class="small dim mono">${esc(item.experimentId)} · ${esc(item.algorithm || '算法未知')}</div>
      <div class="small muted">${esc(item.target)} · ${esc(item.component || '组件未记录')} · ${esc(item.at || '')}</div>
      <div class="small">${badge('origin ' + (item.origin || 'unknown'), 'plain')}
        ${item.exploratory ? badge('探索/探针', 'warn') : ''}
        ${S.proposalChanges?.experimentId === item.experimentId
          ? `${S.proposalChanges.coverage.nodes} 个候选 · ${S.proposalChanges.coverage.runs} 个 Run`
          : '点开读取候选'}</div></div></div>`).join('') ||
    '<div class="empty">没有匹配的实验记录。</div>';
}

async function loadProposalExperiment(experimentId) {
  S.proposalExperiment = experimentId;
  S.proposalChanges = null; S.proposalNode = null; S.proposalDiff = null;
  $('#proposalDetailBody').innerHTML = '<span class="small muted">读取中…</span>';
  renderProposalExperimentList();
  $('#proposalTree').innerHTML = loading();
  try {
    S.proposalChanges = await api('experiments/changes', { experiment: experimentId });
    const meta = S.proposalChanges.experiment;
    const head = $('#proposalTree');
    if (head) head.insertAdjacentHTML('beforebegin', `<div id="proposalMeta" class="notice small">
      <b>${esc(meta?.title || experimentId)}</b> · origin ${esc(meta?.origin || 'unknown')} ·
      ${esc(meta?.runId || 'Run 未知')} · ${esc(meta?.packageId || 'Package 未知')} ·
      记录：<span class="mono">${esc(S.proposalChanges.recordPath || '未知')}</span></div>`);
    document.querySelectorAll('#proposalMeta').forEach((el, index, all) => { if (index < all.length - 1) el.remove(); });
    renderProposalTree();
    const all = (S.proposalChanges.runs || []).flatMap((run) => run.nodes || []);
    const first = all.find((node) => !node.isSeed) || all[0];
    if (first) await openProposalNode(first.nodeId, experimentId);
  } catch (err) { $('#proposalTree').innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; }
}

function renderProposalTree() {
  const box = $('#proposalTree');
  if (!box || !S.proposalChanges) return;
  const view = S.proposalChanges;
  if (!view.runs.length) {
    box.innerHTML = `<div class="notice warn">${esc((view.gaps || []).map((g) => g.detail).join('；') || '没有可读取的候选')}</div>`;
    return;
  }
  box.innerHTML = `<div class="small muted" style="margin-bottom:6px">
    coverage: ${view.coverage.nodes} nodes / ${view.coverage.withContent} 有内容 / ${view.coverage.withParent} 有 Parent
    ${view.coverage.bound ? '· 已绑定实验' : '· 未确认绑定'}
    ${(view.gaps || []).length ? '· ' + view.gaps.map((g) => esc(g.detail)).join('；') : ''}</div>` +
    view.runs.map((run) => {
    const ordered = candidateOrder(run.nodes);
    return `<div class="small dim mono" style="margin:6px 0">${esc(run.runId)} · ${run.source}</div>
      ${ordered.map(({ node, depth }) => `<div class="list-item ${S.proposalNode?.node.nodeId === node.nodeId ? 'active' : ''}"
        data-act="proposal-node" data-id="${esc(node.nodeId)}" data-experiment="${esc(view.experimentId || '')}"
        style="cursor:pointer;padding-left:${10 + depth * 18}px">
        <div class="grow"><div class="row" style="gap:6px"><span class="mono">${esc(node.arm ? node.arm + " / " + node.nativeId : node.nativeId)}</span>
          ${node.isSeed ? badge('Seed', 'acc') : ''} ${badge(node.status || '未记录', 'plain')}
          ${node.decision ? badge('Gate ' + node.decision, node.decision === 'accept' ? 'ok' : 'warn') : ''}</div>
          <div class="small muted ellipsis">${esc(node.summary || '无摘要')} · ${esc((node.files || []).join('、') || '文件未知')}</div>
          <div class="small dim">${node.scores && Object.keys(node.scores).length
            ? esc(Object.entries(node.scores).map(([k, v]) => k + '=' + fmt(v)).join(' · ')) : '无评分'}
            ${node.parentId ? ' · parent ' + esc(node.parentId) : ''}</div></div></div>`).join('')}`;
  }).join('');
}

async function openProposalNode(nodeId, experimentId) {
  try {
    S.proposalNode = await api('experiments/changes/detail', { node: nodeId, experiment: experimentId });
    S.proposalDiff = await api('experiments/changes/diff', { node: nodeId, against: 'parent',
      mode: 'unified', experiment: experimentId });
    S.delivery = await api('experiments/changes/delivery', { node: nodeId });
    renderProposalDetail();
    renderProposalTree();
  } catch (err) { toast(err.message, 'bad'); }
}

function renderProposalDetail() {
  const box = $('#proposalDetailBody');
  const d = S.proposalNode;
  if (!box || !d) return;
  const n = d.node;
  const scores = Object.entries(n.scores || {});
  const feedback = Object.entries(n.feedback || {});
  const regression = Object.entries(n.regression || {});
  box.innerHTML = `<div class="spread"><b class="mono">${esc(n.nativeId)}</b>
    ${badge((d.statuses.search || '未记录'), 'plain')} ${badge('Gate ' + (d.statuses.gate || '未判定'),
      d.statuses.gate === 'accept' ? 'ok' : 'warn')}</div>
    <dl class="kv small">
      <dt>Candidate</dt><dd class="mono">${esc(n.nodeId)}</dd>
      <dt>Parent</dt><dd class="mono">${esc(n.parentId || '无（Seed/根）')}</dd>
      <dt>Proposal</dt><dd class="mono">${esc(n.nativeKind)} · ${esc(n.nativeId)}</dd>
      <dt>目标 / 文件</dt><dd>${esc(n.target || '未知')} · ${esc((n.files || []).join('、') || '未知')}</dd>
      <dt>修改原因</dt><dd>${esc(n.summary || '未记录')}</dd>
      <dt>预期 / 证据</dt><dd>${esc(n.expected || '未记录')} · ${esc((n.evidence || []).join('、') || '无')}</dd>
      <dt>时间 / Base</dt><dd>${esc(n.at || '未知')} · <span class="mono">${esc(n.baseRev || '未记录')}</span></dd>
      <dt>发布授权</dt><dd>未记录（Gate accept 不等于发布授权）</dd>
    </dl>
    ${n.gaps?.length ? `<div class="notice warn small">${n.gaps.map((g) => esc(g.detail)).join('；')}</div>` : ''}
    <h3>评分与 Feedback</h3>
    ${scores.length ? `<table class="data"><tbody>${scores.map(([k, v]) =>
      `<tr><td class="mono">${esc(k)}</td><td class="num">${fmt(v, 6)}</td></tr>`).join('')}</tbody></table>` : '<p class="small dim">无评分</p>'}
    ${feedback.length ? `<p class="small">${feedback.map(([k, v]) => esc(k + '=' + String(v))).join(' · ')}</p>` : ''}
    ${regression.length ? `<p class="small">回归：${regression.map(([k, v]) => esc(k + '=' + String(v))).join(' · ')}</p>` : ''}
    <div class="row" style="margin-top:8px">
      <button class="btn" data-act="proposal-diff" data-against="parent">Parent Diff</button>
      <button class="btn" data-act="proposal-diff" data-against="seed">Seed Diff</button>
      <button class="btn ghost" data-act="proposal-diff" data-against="recorded">Recorded</button>
      <button class="btn ghost" data-act="proposal-mode" data-mode="side">Side-by-side</button>
      <button class="btn ghost" data-act="proposal-mode" data-mode="unified">Unified</button>
    </div>
    <div id="proposalDiffBox" style="margin-top:8px">${renderChangeDiff(S.proposalDiff)}</div>
    <div class="row" style="margin-top:8px">
      <button class="btn ghost" data-act="proposal-experiment-open" data-experiment="${esc(S.proposalChanges?.experimentId || '')}">查看实验记录</button>
      <button class="btn ghost" data-act="proposal-use-seed" data-id="${esc(n.nodeId)}">用此候选作新 Seed</button>
    </div>
    <h3>PR 交付</h3><div id="proposalDelivery">${renderDelivery(S.delivery)}</div>`;
}

const VIEW_FNS = {
  algorithm: renderAlgorithm,
  config: renderConfig,
  seed: renderSeed,
  materials: renderMaterials,
  dataset: renderDataset,
  pipeline: renderPipeline,
  protocol: renderProtocol,
  package: renderPackage,
  packages: renderPackagesPage,
  experiments: renderExperiments,
  compare: renderCompare,
  proposals: renderProposals,
  drafts: renderDrafts,
  architecture: renderArchitecture,
};

document.addEventListener('click', async (event) => {
  const tab = event.target.closest('[data-act="config-tab"]');
  if (tab) { S.configTab = tab.dataset.tab; render(); return; }
  const mtab = event.target.closest('[data-act="material-tab"]');
  if (mtab) { S.materialTab = mtab.dataset.tab; S.datasetPreview = null; render(); return; }
  const dsource = event.target.closest('[data-act="dataset-source"]');
  if (dsource) { S.datasetSource = dsource.dataset.id; S.datasetPreview = null; renderMaterials(S.token); return; }
  const dpreview = event.target.closest('[data-act="dataset-preview"]');
  if (dpreview) { await loadDatasetPreview(dpreview.dataset.id); return; }
  const dfile = event.target.closest('[data-act="dataset-file"]');
  if (dfile) {
    try {
      S.datasetFile = await api('datasets/file', { source: dfile.dataset.source,
        path: dfile.dataset.path });
      renderDatasetExplorer(S.token);
    } catch (err) { toast(err.message, 'bad'); }
    return;
  }
  const copyPath = event.target.closest('[data-act="copy-path"]');
  if (copyPath) {
    const text = copyPath.dataset.path || '';
    if (navigator.clipboard && text) { await navigator.clipboard.writeText(text); toast('已复制路径', 'ok'); }
    else toast('浏览器不允许剪贴板访问', 'bad');
    return;
  }
  const seedKind = event.target.closest('[data-act="seed-kind"]');
  if (seedKind) { S.seedKind = seedKind.dataset.kind; S.seedSource = null; invalidateSeedPreview(); render(); return; }
  const role = event.target.closest('[data-act="sample-role"]');
  if (role) { S.sampleRole = role.dataset.role; renderMaterials(S.token); return; }
  const file = event.target.closest('[data-act="preview-file"]');
  if (file) { previewSeed({ kind: 'file', path: file.dataset.path }); return; }
  const cand = event.target.closest('[data-act="preview-candidate"]');
  if (cand) { previewSeed({ kind: 'candidate', path: cand.dataset.path }); return; }
  const action = event.target.closest('[data-act]');
  if (!action) return;
  const act = action.dataset.act;
  if (act === 'validate-global') { try { await validateGlobal(); toast('校验完成', 'ok'); } catch (err) { toast(err.message, 'bad'); } }
  else if (act === 'save-global') await saveGlobal();
  else if (act === 'reset-global') { S.globalEdit = null; saveGlobalCache(); render(); }
  else if (act === 'reload-config') {
    S.globalEdit = null; S.recipeEdits = {}; saveGlobalCache(); saveRecipeCache();
    toast('已从磁盘重读'); render();
  }
  else if (act === 'validate-recipe') {
    try {
      const edit = S.recipeEdits[S.draft.algorithm] || {};
      const data = await api('config/algorithm/validate', {
        algorithm: S.draft.algorithm, text: $('#recipeText').value,
        recipe: S.draft.recipe, file: edit.file || '',
      });
      $('#recipeResult').innerHTML = data.ok
        ? `<div class="notice">校验通过。${data.file ? '文件：' + esc(data.file) : ''}
            ${(data.warnings || []).map(esc).join('<br>')}</div>`
        : `<div class="notice bad">${data.errors.map(esc).join('<br>')}</div>`;
    } catch (err) { toast(err.message, 'bad'); }
  }
  else if (act === 'save-recipe') await saveRecipe();
  else if (act === 'reset-recipe') {
    delete S.recipeEdits[S.draft.algorithm]; saveRecipeCache(); render();
  }
  else if (act === 'preview-commit') {
    previewSeed({ kind: 'commit', rev: $('#seedRev').value.trim(), path: $('#seedPath').value.trim() });
  }
  else if (act === 'preview-inline') {
    previewSeed({ kind: 'inline', text: $('#seedInline').value });
  }
  else if (act === 'seed-selection-lines') {
    const text = $('#seedSourceText');
    if (!text || text.selectionStart === text.selectionEnd) { toast('先在原文中选中要采用的文本。', 'bad'); return; }
    $('#seedStart').value = text.value.slice(0, text.selectionStart).split('\n').length;
    $('#seedEnd').value = text.value.slice(0, text.selectionEnd - (text.value[text.selectionEnd - 1] === '\n' ? 1 : 0)).split('\n').length;
    invalidateSeedPreview();
  }
  else if (act === 'use-seed') await useSeed();
  else if (act === 'build-package') await buildPackage();
  else if (act === 'copy-detail-task') {
    const text = S.packageDetail?.agentTask || '';
    if (navigator.clipboard && text) { await navigator.clipboard.writeText(text); toast('已复制完整 Agent 指令', 'ok'); }
    else { toast('没有可复制的 AGENT-TASK 或浏览器拒绝访问', 'bad'); }
  }
  else if (act === 'copy-text') {
    const text = action.dataset.value || '';
    if (navigator.clipboard && text) { await navigator.clipboard.writeText(text); toast('已复制', 'ok'); }
    else { toast('浏览器不允许剪贴板访问', 'bad'); }
  }
  else if (act === 'copy-package-dir') {
    const text = S.pkg?.path || '';
    if (navigator.clipboard && text) { await navigator.clipboard.writeText(text); toast('已复制执行包目录', 'ok'); }
    else { toast('浏览器不允许剪贴板访问', 'bad'); }
  }
  else if (act === 'copy-agent-task-path') {
    const text = S.pkg?.agentTaskPath || (S.pkg?.path ? `${S.pkg.path}/AGENT-TASK.md` : '');
    if (navigator.clipboard && text) { await navigator.clipboard.writeText(text); toast('已复制 AGENT-TASK 路径', 'ok'); }
    else { toast('浏览器不允许剪贴板访问', 'bad'); }
  }
  else if (act === 'copy-agent-task') {
    const text = $('#agentTaskText')?.textContent || '';
    if (navigator.clipboard && text) { await navigator.clipboard.writeText(text); toast('已复制', 'ok'); }
    else { toast('浏览器不允许剪贴板访问', 'bad'); }
  }
  else if (act === 'refresh-experiments') { S.expDetail = null; render(); }
  else if (act === 'open-experiment') await openExperiment(action.dataset.id);
  else if (act === 'proposal-experiment') await loadProposalExperiment(action.dataset.id);
  else if (act === 'proposal-node') await openProposalNode(action.dataset.id, action.dataset.experiment);
  else if (act === 'proposal-diff') {
    try {
      S.proposalDiff = await api('experiments/changes/diff', { node: S.proposalNode.node.nodeId,
        against: action.dataset.against, mode: S.proposalDiff?.mode || 'unified',
        experiment: S.proposalChanges?.experimentId || '' });
      $('#proposalDiffBox').innerHTML = renderChangeDiff(S.proposalDiff);
    } catch (err) { toast(err.message, 'bad'); }
  }
  else if (act === 'proposal-mode') {
    try {
      S.proposalDiff = await api('experiments/changes/diff', { node: S.proposalNode.node.nodeId,
        against: S.proposalDiff?.against || 'parent', mode: action.dataset.mode,
        experiment: S.proposalChanges?.experimentId || '' });
      $('#proposalDiffBox').innerHTML = renderChangeDiff(S.proposalDiff);
    } catch (err) { toast(err.message, 'bad'); }
  }
  else if (act === 'proposal-experiment-open') {
    const id = action.dataset.experiment;
    S.view = 'experiments'; S.expDetail = null; render();
    if (id) { try { await openExperiment(id); } catch (_) {} }
  }
  else if (act === 'proposal-use-seed') {
    try {
      const detail = await api('experiments/changes/detail', { node: action.dataset.id });
      S.draft.seed = { kind: 'inline', text: detail.node.content || '', target: S.draft.target,
        region: S.draft.seed?.region || '', restoredFrom: detail.node.nodeId };
      S.draft.seed.digest = detail.node.contentSha256 || '';
      saveDraft(); toast('已把该候选内容设为草稿 Seed；原文件以包/历史为准', 'ok');
      S.view = 'seed'; render();
    } catch (err) { toast(err.message, 'bad'); }
  }
  else if (act === 'open-proposal-page') {
    S.proposalExperiment = action.dataset.experiment || '';
    S.view = 'proposals'; render();
  }
  else if (act === 'package-open') await openPackageLifecycle(action.dataset.id);
  else if (act === 'package-restore') {
    try {
      const data = await api('packages/restore', { package: action.dataset.id });
      S.draft = { ...EMPTY_DRAFT(), ...data.draft };
      saveDraft();
      toast('已从执行包恢复为草稿；原包未修改', 'ok');
      S.view = 'seed'; render();
    } catch (err) { toast(err.message, 'bad'); }
  }
  else if (act === 'package-rerun') {
    try {
      const data = await api('packages/rerun', { package: action.dataset.id });
      alert(`已生成独立 Run 副本：\n${data.runId}\n${data.packagePath}\n\n原包未修改。`);
    } catch (err) { toast(err.message, 'bad'); }
  }
  else if (act === 'package-derive') await openDeriveEditor(action.dataset.id);
  else if (act === 'derive-build') {
    try {
      const data = await api('packages/derive', { package: S.derivation.id, changes: S.derivation.changes });
      toast(`已派生 ${data.id}`, 'ok');
      await loadPackages(); await openPackageLifecycle(data.id);
      const box = $('#deriveEditor');
      if (box) box.innerHTML = `<h3>实际条件差异</h3><pre class="block">${esc(JSON.stringify(data.provenance?.changes || data.draftDiff || [], null, 2))}</pre>`;
    } catch (err) { toast(err.message, 'bad'); }
  }
  else if (act === 'copy-run-command') {
    try { await navigator.clipboard.writeText(action.dataset.command); toast('已复制执行命令', 'ok'); }
    catch (_) { toast('请从命令框手动复制。', 'bad'); }
  }
  else if (act === 'check-materials') renderMaterials(S.token);
  else if (act === 'packages-refresh') { await loadPackages(); }
  else if (act === 'packages-import-dir') {
    const path = $('#packageDirImport')?.value.trim();
    if (!path) { toast('粘贴包含 package.yaml 的绝对目录路径', 'bad'); return; }
    try {
      const data = await api('packages/import-dir', { path });
      toast(`已${data.reused ? '复用' : '导入'} ${data.packageId}`, 'ok');
      await loadPackages();
    } catch (err) { toast(err.message, 'bad'); }
  }
  else if (act === 'package-export') {
    const path = prompt('导出 zip 的绝对路径');
    if (!path) return;
    try {
      const data = await api('packages/export', { package: action.dataset.id, path });
      toast(`已导出 ${data.path}`, 'ok');
    } catch (err) { toast(err.message, 'bad'); }
  }
  else if (act === 'package-migrate') {
    try {
      const found = await api('packages/migrate', { package: action.dataset.id });
      if (!found.migratable) { toast('不可迁移：' + found.reason, 'bad'); return; }
      if (!confirm('仅换行符差异。生成迁移包？原包不会被修改。')) return;
      const data = await api('packages/migrate', { package: action.dataset.id, apply: true });
      toast(`已生成迁移包 ${data.packageId}`, 'ok');
      await loadPackages();
    } catch (err) { toast(err.message, 'bad'); }
  }
  else if (act === 'packages-import') {
    const path = $('#packageZipImport')?.value.trim();
    if (!path) { toast('粘贴 zip 绝对路径', 'bad'); return; }
    try {
      const data = await api('packages/import', { path });
      toast(`已导入 ${data.packageId}`, 'ok');
      await loadPackages();
    } catch (err) { toast(err.message, 'bad'); }
  }
  else if (act === 'clear-param-seed') { delete S.draft.override.params.seed; saveDraft(); renderOverride(); }
  else if (act === 'arm-add') {
    S.draft.arms = S.draft.arms || [];
    const name = `arm${S.draft.arms.length + 1}`;
    S.draft.arms.push({ name, loop: alg()?.loop || 'gepa', recipe: S.draft.recipe || '',
      params: {}, budget: {} });
    saveDraft(); renderConfig(S.token);
  }
  else if (act === 'arm-copy') {
    const index = Number(action.dataset.index);
    const copy = clone(S.draft.arms[index]);
    copy.name = `${copy.name}-copy`;
    S.draft.arms.splice(index + 1, 0, copy);
    saveDraft(); renderConfig(S.token);
  }
  else if (act === 'arm-del') {
    S.draft.arms.splice(Number(action.dataset.index), 1);
    S.invalidDraftInputs.clear();
    saveDraft(); renderConfig(S.token);
  }
  else if (act === 'change-node') await openChangeNode(action.dataset.id, action.dataset.experiment);
  else if (act === 'change-diff') await loadChangeDiff(action.dataset.against);
  else if (act === 'change-mode') await loadChangeDiff(S.changeDiff?.against || 'recorded', action.dataset.mode);
  else if (act === 'delivery-link') {
    const repo = document.querySelector('[data-delivery="repo"]')?.value.trim();
    const number = document.querySelector('[data-delivery="number"]')?.value.trim();
    if (!repo || !number) { toast('填 PR 的 owner/repo 与编号', 'bad'); return; }
    try {
      await api('delivery/link', { node: S.changeDetail.node.nodeId, repo, number,
        experiment: S.changes?.experimentId || '' });
      toast('已关联；点“查询”获取平台状态', 'ok');
      await loadDelivery(S.changeDetail.node.nodeId);
    } catch (err) { toast(err.message, 'bad'); }
  } else if (act === 'delivery-refresh') {
    try {
      toast('查询平台状态…');
      await api('delivery/refresh', { node: S.changeDetail.node.nodeId });
      await loadDelivery(S.changeDetail.node.nodeId);
      toast('状态已更新', 'ok');
    } catch (err) { toast(err.message, 'bad'); }
  }
  else if (act === 'draft-from-experiment') await draftFromExperiment(action.dataset.id);
  else if (act === 'run-compare') await runCompare();
  else if (act === 'save-draft') await saveDraftServer();
  else if (act === 'load-draft') await loadDraftServer(action.dataset.id);
  else if (act === 'delete-draft') {
    try {
      await api('drafts', { action: 'delete', id: action.dataset.id });
      toast('已删除', 'ok'); renderDrafts(S.token);
    } catch (err) { toast(err.message, 'bad'); }
  }
});

document.addEventListener('input', (event) => {
  const el = event.target;
  if (['seedInline', 'seedRev', 'seedPath', 'seedRegion', 'seedStart', 'seedEnd'].includes(el.id)) invalidateSeedPreview();
  if (el.dataset.derivePath) {
    const path = el.dataset.derivePath;
    const before = getPath(S.derivation.parent, path);
    const after = el.type === 'number' ? Number(el.value) : el.value;
    if (el.value === '' || JSON.stringify(before) === JSON.stringify(after)) delete S.derivation.changes[path];
    else S.derivation.changes[path] = after;
    $('#deriveDiff').textContent = Object.entries(S.derivation.changes).map(([key, value]) => `${key}: ${JSON.stringify(getPath(S.derivation.parent, key)) ?? '未设置'} → ${JSON.stringify(value)}`).join('\n') || '没有修改';
    $('[data-act="derive-build"]').disabled = !Object.keys(S.derivation.changes).length;
    return;
  }
  if (el.dataset.proposalSearch !== undefined) {
    S.proposalQuery = el.value;
    renderProposalExperimentList();
    return;
  }
  if (el.dataset.armParam) {
    const arm = S.draft.arms?.[Number(el.dataset.armIndex)];
    if (!arm) return;
    const group = el.dataset.armGroup;
    const inputKey = `arm-${el.dataset.armIndex}-${group}-${el.dataset.armParam}`;
    S.invalidDraftInputs.delete(inputKey);
    arm[group] ||= {};
    el.setCustomValidity('');
    if (!el.value) delete arm[group][el.dataset.armParam];
    else {
      let value = el.value;
      if (/^(int|integer|float|number|bool|boolean|array|object|list)/.test(el.dataset.valueType || '')) {
        try { value = JSON.parse(value); } catch (_) { el.setCustomValidity('请填写对应类型的 JSON 值'); S.invalidDraftInputs.add(inputKey); invalidatePackage(); return; }
      }
      el.setCustomValidity(''); arm[group][el.dataset.armParam] = value;
    }
    saveDraft();
  } else if (el.dataset.armField) {
    const arm = S.draft.arms?.[Number(el.dataset.armIndex)];
    if (arm) {
      const oldName = arm.name;
      arm[el.dataset.armField] = el.value;
      if (el.dataset.armField === 'loop') arm.recipe = '';
      if (el.dataset.armField === 'name') {
        if (S.draft.primaryArm === oldName) S.draft.primaryArm = arm.name;
        const primary = document.querySelector('[data-bind="primaryArm"]');
        if (primary) primary.innerHTML = '<option value="">使用编译器默认</option>' +
          S.draft.arms.filter((a) => a.enabled !== false).map((a) =>
            `<option value="${esc(a.name)}" ${S.draft.primaryArm === a.name ? 'selected' : ''}>${esc(a.name)}</option>`).join('');
      }
      saveDraft();
    }
  } else if (el.dataset.armJson) {
    const arm = S.draft.arms?.[Number(el.dataset.armIndex)];
    if (!arm) return;
    try {
      const parsed = JSON.parse(el.value || '{}');
      if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') throw new Error('需要 JSON 对象');
      if (el.dataset.armJson === 'params' && Object.hasOwn(parsed, 'seed')) throw new Error('params.seed 禁止填写');
      arm[el.dataset.armJson] = parsed;
      S.invalidDraftInputs.delete(`arm-${el.dataset.armIndex}-${el.dataset.armJson}`);
      el.classList.remove('bad');
      saveDraft();
    } catch (_) {
      S.invalidDraftInputs.add(`arm-${el.dataset.armIndex}-${el.dataset.armJson}`);
      el.classList.add('bad');
      invalidatePackage();
      toast('Arm 需要 JSON 对象，且禁止 params.seed；修改未保存', 'bad');
    }
  } else if (el.dataset.armEnabled !== undefined) {
    const arm = S.draft.arms?.[Number(el.dataset.armEnabled)];
    if (arm) { arm.enabled = el.checked; saveDraft(); }
  } else if (el.dataset.param !== undefined) {
    if (!S.draft.override) S.draft.override = { params: {}, budget: {}, seed: 0, userRules: [] };
    if (!S.draft.override.params) S.draft.override.params = {};
    S.invalidDraftInputs.delete('param-' + el.dataset.param);
    const parameter = (alg()?.params || []).find((p) => p.name === el.dataset.param);
    let value = el.value;
    if (value && /^(int|integer|float|number|bool|boolean|array|object|list)/.test(parameter?.type || '')) { try { value = JSON.parse(value); } catch (_) { S.invalidDraftInputs.add('param-' + el.dataset.param); invalidatePackage(); el.setCustomValidity('请填写对应类型的 JSON 值'); return; } }
    el.setCustomValidity('');
    if (value === '' || value === null) delete S.draft.override.params[el.dataset.param];
    else S.draft.override.params[el.dataset.param] = value;
    saveDraft();
  } else if (el.dataset.budget !== undefined) {
    if (!S.draft.override) S.draft.override = { params: {}, budget: {}, seed: 0, userRules: [] };
    if (!S.draft.override.budget) S.draft.override.budget = {};
    if (el.value === '') delete S.draft.override.budget[el.dataset.budget];
    else S.draft.override.budget[el.dataset.budget] = Number(el.value);
    saveDraft();
  } else if (el.dataset.bind) {
    const value = el.type === 'number' ? Number(el.value || 0) : el.value;
    setPath(S.draft, el.dataset.bind, value);
    saveDraft();
  } else if (el.dataset.lines) {
    setPath(S.draft, el.dataset.lines, el.value.split('\n').map((s) => s.trim()).filter(Boolean));
    saveDraft();
  } else if (el.dataset.act === 'sample-query') {
    S.sampleQuery = el.value;
    clearTimeout(window.__sampleTimer);
    window.__sampleTimer = setTimeout(() => renderMaterials(S.token), 200);
  }
});

document.addEventListener('change', (event) => {
  const el = event.target;
  if (el.dataset.packageSearch !== undefined) {
    S.packageQuery = el.value;
    loadPackages();
    return;
  }
  if (el.dataset.bind && el.tagName === 'SELECT') {
    setPath(S.draft, el.dataset.bind, el.value);
    saveDraft();
    return;
  }
  if (el.dataset.proposalOrigin !== undefined) {
    S.proposalOrigin = el.value;
    renderProposalExperimentList();
    return;
  }
  if (el.id === 'seedRegion') invalidateSeedPreview();
  if (el.dataset.armField === 'loop') { renderOverride(); return; }
  if (el.dataset.armJson) { if (!el.classList.contains('bad')) renderOverride(); return; }
  if (el.matches('[data-sample]')) {
    const role = el.dataset.role;
    const ids = new Set(S.draft.samples?.[role] || []);
    if (el.checked) ids.add(el.dataset.sample); else ids.delete(el.dataset.sample);
    S.draft.samples = S.draft.samples || {};
    if (ids.size) S.draft.samples[role] = [...ids]; else delete S.draft.samples[role];
    saveDraft();
    renderMaterials(S.token);
  } else if (el.matches('[data-compare]')) {
    const ids = new Set(S.compare.ids);
    if (el.checked) { if (ids.size >= 6) { el.checked = false; toast('最多选 6 个', 'bad'); return; } ids.add(el.dataset.compare); }
    else ids.delete(el.dataset.compare);
    S.compare.ids = [...ids];
    S.compare.result = null;
    renderCompare(S.token);
  } else if (el.dataset.change === 'target') {
    S.draft.target = el.value;
    S.draft.component = '';
    saveDraft();
    S.materials = null; S.dataset = null; S.protocol = null; S.pkg = null;
    render();
  } else if (el.dataset.act === 'pick-recipe') {
    S.draft.recipe = el.value;
    delete S.recipeEdits[S.draft.algorithm];
    saveDraft(); saveRecipeCache(); render();
  } else if (el.dataset.act === 'pick-config-file') {
    const algorithm = S.draft.algorithm;
    api('config/algorithm', { algorithm, file: el.value }).then((data) => {
      S.recipeEdits[algorithm] = {
        text: data.text || '', sha: data.sha256 || '', path: data.path || '',
        recipe: data.recipe || '', exists: data.exists, dirty: false,
        error: data.error || '', configFile: !!data.configFile,
        file: data.file || '', files: data.files || [],
        options: data.options || [],
      };
      saveRecipeCache(); render();
    }).catch((err) => toast(err.message, 'bad'));
  }
});

/* ============================================================ 启动 */

async function boot() {
  renderNav();
  $('#view').innerHTML = loading();
  try {
    S.boot = await api('bootstrap');
  } catch (err) {
    $('#view').innerHTML = `<div class="notice bad"><b>工作区服务不可用</b><br>${esc(err.message)}<br>
      在仓库根执行 <span class="mono">python3 scripts/rsi_workspace.py serve</span> 后刷新。</div>`;
    return;
  }
  const algorithms = S.boot.algorithms || [];
  if (!algorithms.find((a) => a.id === S.draft.algorithm)) {
    S.draft.algorithm = (algorithms.find((a) => a.id === 'gepa') || algorithms[0])?.id || '';
  }
  const descriptor = alg();
  if (descriptor) {
    if (!descriptor.targets.includes(S.draft.target)) S.draft.target = defaultTarget(descriptor);
    if (!S.draft.recipe) S.draft.recipe = descriptor.recipe || '';
    if (!S.draft.component) {
      try {
        const data = await api('seed/files', { target: S.draft.target });
        const preferred = data.files.find((f) => f.path === 'skills/diagnose/SKILL.md');
        S.draft.component = preferred?.path || data.files[0]?.path || '';
      } catch (_) { /* 组件可留空 */ }
    }
  }
  saveDraft();
  $('#foot').textContent = `工作区 v1 · 检出 ${S.boot.root} · 运行时 ${S.boot.base}。本页只读 RSIStore 与样本，写入限于配置、recipe、草稿与执行包。`;
  render();
}

boot();
