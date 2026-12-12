"use strict";

// 只读展示：从 manifest.json 读出记录列表，点开一条时再取该记录的 JSON。
// 所有文本都走 textContent，不拼 HTML；页面不发 POST 请求。

const PHASE_LABEL = { search: "搜索", validation: "验证" };
const USAGE_LABEL = {
  target_runs: "目标执行次数",
  worker_calls: "worker 调用次数",
  tokens: "token 数",
};
const SOURCE_LABEL = {
  source_experiment_id: "来源实验",
  source_run_id: "来源运行",
  source_candidate_id: "来源候选",
  source_revision: "原始提交",
  actor: "执行者",
  purpose: "目的",
};
const MISSING_LABEL = {
  model: "模型",
  tokens: "token 数",
  actor: "执行者",
  purpose: "目的",
  source_revision: "原始提交",
};
const recordCache = new Map();

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined && text !== null) element.textContent = String(text);
  return element;
}

function add(parent, tag, className, text) {
  const child = node(tag, className, text);
  parent.append(child);
  return child;
}

function block(parent, title) {
  const section = add(parent, "section", "block");
  add(section, "h3", "", title);
  return section;
}

function shown(value) {
  if (value === null || value === undefined || value === "") return "未记录";
  return String(value);
}

function numberText(value) {
  if (value === null || value === undefined) return "未记录";
  if (typeof value !== "number") return String(value);
  return String(Math.round(value * 10000) / 10000);
}

function shortDigest(value) {
  return value ? String(value).slice(0, 12) + "…" : "未记录";
}

function definitionList(parent, rows) {
  const list = add(parent, "dl", "kv");
  for (const [label, value] of rows) {
    add(list, "dt", "", label);
    add(list, "dd", "", typeof value === "number" ? numberText(value) : shown(value));
  }
}

function chips(parent, values, className) {
  if (!values || values.length === 0) {
    add(parent, "p", "hint", "无");
    return;
  }
  for (const value of values) add(parent, "span", "chip" + (className ? " " + className : ""), value);
}

function table(parent, headers, rows) {
  const element = add(parent, "table");
  const headRow = add(add(element, "thead"), "tr");
  for (const header of headers) add(headRow, "th", "", header);
  const body = add(element, "tbody");
  for (const row of rows) {
    const tr = add(body, "tr");
    for (const cell of row) add(tr, "td", "", cell);
  }
  return element;
}

async function fetchJson(url) {
  const response = await fetch(url, { cache: "no-store" });
  if (!response.ok) throw new Error("HTTP " + response.status + "（" + url.pathname + "）");
  return response.json();
}

function manifestUrl() {
  const override = new URLSearchParams(location.search).get("manifest");
  return override ? new URL(override, location.href) : new URL("./manifest.json", location.href);
}

function renderScores(body, record) {
  const section = block(body, "条件与读数");
  const algorithm = record.algorithm || {};
  const model = record.model || {};
  const scoring = record.scoring || {};
  const scores = record.scores || {};
  definitionList(section, [
    ["阶段", PHASE_LABEL[record.phase] || record.phase],
    ["目标", record.target],
    ["组件", record.component],
    ["算法", algorithm.id ? algorithm.id + "@" + shown(algorithm.version) : ""],
    ["模型", model.id || model.revision ? [model.id, model.revision].filter(Boolean).join("@") : ""],
    ["评分定义", scoring.id ? [scoring.id, scoring.version, scoring.scale, scoring.direction].filter(Boolean).join(" · ") : ""],
    ["结论", record.decision],
    ["停止原因", record.stopReason],
    ["基线分", scores.baseline],
    ["候选分", scores.candidate],
    ["主臂分", scores.primary],
    ["配对（变好/变差/总数）",
     scores.paired ? scores.paired.b + "/" + scores.paired.c + "/" + scores.paired.n : ""],
  ]);
}

function renderPerSample(body, record) {
  const perSample = record.perSample || {};
  const baseline = perSample.baseline || {};
  const candidate = perSample.candidate || {};
  const samples = Array.from(new Set([...Object.keys(baseline), ...Object.keys(candidate)])).sort();
  if (samples.length === 0) return;
  const section = block(body, "逐样本分数");
  table(section, ["样本", "基线", "候选"],
        samples.map((sample) => [sample, numberText(baseline[sample]), numberText(candidate[sample])]));
}

function renderDataset(body, record) {
  const dataset = record.dataset || {};
  const roles = dataset.roles || {};
  const names = Object.keys(roles);
  if (names.length === 0) return;
  const section = block(body, "数据集");
  definitionList(section, names.map((role) => [role, (roles[role] || []).join("、")]));
  const digests = dataset.sampleDigests || {};
  const missing = dataset.missing || [];
  add(section, "p", "hint", "内容摘要：" + Object.keys(digests).length + " 条；缺少摘要：" + missing.length + " 条");
  if (missing.length) chips(section, missing, "warn");
}

function renderUsage(body, record) {
  const usage = record.usage || {};
  const values = usage.values || {};
  const budget = record.budget || {};
  const arms = Object.keys(budget);
  if (Object.keys(values).length === 0 && arms.length === 0) return;
  const section = block(body, "预算与消耗");
  definitionList(section, Object.keys(values).map(
    (key) => [USAGE_LABEL[key] || key, values[key]]));
  const missing = usage.missing || [];
  if (missing.length) {
    add(section, "p", "hint", "未记录的消耗项：");
    chips(section, missing.map((key) => USAGE_LABEL[key] || key), "warn");
  }
  if (arms.length) {
    table(section, ["臂", "目标执行上限", "循环内已用"],
          arms.map((arm) => {
            const item = budget[arm] || {};
            const used = item.used || {};
            return [arm, item.target_runs, used.target_runs];
          }));
  }
}

function renderCandidates(body, record) {
  const candidates = record.candidates || [];
  if (candidates.length === 0) return;
  const section = block(body, "候选");
  table(section, ["臂", "候选", "父候选", "均分", "文本摘要"],
        candidates.map((item) => [item.arm, item.candidate_id, item.parent,
                                  numberText(item.mean_score), shortDigest(item.text_digest)]));
}

function renderDiff(body, record) {
  const diff = record.diff || {};
  if (!diff.sha256 && !diff.text) return;
  const section = block(body, "Diff");
  const stats = diff.stats || {};
  definitionList(section, [
    ["摘要", diff.sha256],
    ["基线提交", diff.baseRev],
    ["文件数", stats.files],
    ["新增行", stats.additions],
    ["删除行", stats.deletions],
    ["Diff 文本", diff.included ? "已附带（导出时显式包含）" : "未附带（只发布摘要）"],
  ]);
  if (diff.text) add(section, "pre", "diff", diff.text);
}

function renderDelivery(body, record) {
  const delivery = record.delivery;
  if (!delivery) return;
  const section = block(body, "PR 关联");
  definitionList(section, [
    ["仓库", delivery.repo],
    ["编号", delivery.number],
    ["head sha", delivery.head_sha],
    ["记录时间", delivery.fetched_at],
    ["来源实验", delivery.source_experiment_id],
    ["来源运行", delivery.source_run_id],
    ["来源候选", delivery.source_candidate_id],
  ]);
  if (delivery.url) {
    // 只放行 http/https：导出 JSON 可能被手工改过，不能让它塞进 javascript: 链接。
    let url = null;
    try {
      url = new URL(String(delivery.url));
    } catch (error) {
      url = null;
    }
    if (url && (url.protocol === "http:" || url.protocol === "https:")) {
      const link = add(section, "a", "", delivery.repo + "#" + delivery.number);
      link.href = url.href;
      link.target = "_blank";
      link.rel = "noreferrer";
    }
    add(section, "p", "hint", "链接只是关联快照，不代表已合入。");
  }
}

function renderSource(body, record) {
  const source = record.source || {};
  const keys = Object.keys(source);
  if (keys.length === 0) return;
  const section = block(body, "来源");
  definitionList(section, keys.map((key) => [SOURCE_LABEL[key] || key, source[key]]));
}

function renderMissing(body, record) {
  const missing = record.missing || [];
  const section = block(body, "缺口");
  chips(section, missing.map((key) => MISSING_LABEL[key] || key), "warn");
}

function renderConfig(body, record) {
  const config = record.config || {};
  if (!config.policyHash && !config.profile && !config.pipeline) return;
  const section = block(body, "有效配置");
  definitionList(section, [
    ["配置摘要", config.policyHash],
    ["配置 profile", config.profile],
    ["流水线预设", config.pipeline],
  ]);
}

function renderDetail(body, record) {
  body.replaceChildren();
  add(body, "h2", "", record.title || "(未命名实验)");
  add(body, "p", "meta", [record.experimentId, record.runId, record.at].filter(Boolean).join(" · "));
  renderScores(body, record);
  renderPerSample(body, record);
  renderDataset(body, record);
  renderUsage(body, record);
  renderCandidates(body, record);
  renderDiff(body, record);
  renderDelivery(body, record);
  renderSource(body, record);
  renderMissing(body, record);
  renderConfig(body, record);
}

async function openRecord(baseUrl, entry, button) {
  for (const item of document.querySelectorAll("button.row")) {
    item.setAttribute("aria-pressed", "false");
  }
  if (button) button.setAttribute("aria-pressed", "true");
  history.replaceState(null, "", "#" + encodeURIComponent(entry.eventId || ""));
  const detail = document.getElementById("detail");
  const body = document.getElementById("detail-body");
  detail.hidden = false;
  body.replaceChildren(add(body, "p", "hint", "正在读取 " + entry.path + " …"));
  try {
    const url = new URL(entry.path, baseUrl);
    if (!recordCache.has(url.href)) recordCache.set(url.href, await fetchJson(url));
    renderDetail(body, recordCache.get(url.href));
  } catch (error) {
    body.replaceChildren(add(body, "p", "hint", "读取失败：" + error.message));
  }
}

function renderList(baseUrl, entries) {
  const list = document.getElementById("list");
  list.replaceChildren();
  const buttons = [];
  if (entries.length === 0) {
    add(list, "p", "empty", "manifest 里还没有记录。");
    return buttons;
  }
  entries.sort((left, right) => String(right.at || "").localeCompare(String(left.at || "")));
  for (const entry of entries) {
    const button = add(list, "button", "row");
    button.type = "button";
    button.setAttribute("aria-pressed", "false");
    add(button, "span", "title", shown(entry.title));
    add(button, "span", "meta",
        [PHASE_LABEL[entry.phase] || entry.phase, entry.experimentId, entry.runId,
         entry.namespace].filter(Boolean).join(" · "));
    button.addEventListener("click", () => openRecord(baseUrl, entry, button));
    buttons.push({ entry, button });
  }
  add(list, "p", "hint", "共 " + entries.length + " 条记录；按记录时间倒序。");
  return buttons;
}

async function main() {
  const list = document.getElementById("list");
  document.getElementById("close").addEventListener("click", () => {
    document.getElementById("detail").hidden = true;
    for (const item of document.querySelectorAll("button.row")) {
      item.setAttribute("aria-pressed", "false");
    }
  });
  try {
    const url = manifestUrl();
    const manifest = await fetchJson(url);
    const entries = Array.isArray(manifest.records) ? manifest.records : [];
    const buttons = renderList(url, entries);
    // 深链：#<eventId>（或实验 id）直接打开该条明细。
    const wanted = decodeURIComponent(location.hash.replace(/^#/, ""));
    if (wanted && buttons) {
      const hit = buttons.find(({ entry }) =>
        entry.eventId === wanted || entry.experimentId === wanted);
      if (hit) openRecord(url, hit.entry, hit.button);
    }
  } catch (error) {
    list.replaceChildren();
    add(list, "p", "empty", "读取 manifest.json 失败：" + error.message);
    add(list, "p", "hint", "在本目录启动静态服务器（例如 python3 -m http.server）后再打开页面。");
  }
}

main();
