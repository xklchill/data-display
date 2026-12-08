const KEY = "schema-lens-session";
const COLORS = ["#0e6b56", "#c46a2f", "#2a6291", "#8a6232", "#6d4c7d", "#3e7d4f", "#a33b32", "#4d6d78"];

const state = {
  sessionId: sessionStorage.getItem(KEY) || "",
  catalog: null,
  detail: null,
  record: null,
  fileId: "",
  row: 0,
  selectedPath: "",
  highlightId: "",
  busy: false,
};

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[ch]));
}

function banner(kind, text) {
  const el = document.getElementById("banner");
  if (!text) {
    el.hidden = true;
    el.textContent = "";
    el.className = "banner";
    return;
  }
  el.hidden = false;
  el.className = `banner ${kind || "info"}`;
  el.textContent = text;
}

async function api(path, options = {}) {
  const opts = { ...options };
  const headers = new Headers(options.headers || {});
  if (typeof opts.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  opts.headers = headers;
  const res = await fetch(path, opts);
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    let msg = data && data.detail ? data.detail : `请求失败（${res.status}）`;
    if (typeof msg !== "string") msg = JSON.stringify(msg);
    if (res.status === 404 && msg.includes("会话不存在")) {
      sessionStorage.removeItem(KEY);
      state.sessionId = "";
    }
    const error = new Error(msg);
    error.status = res.status;
    throw error;
  }
  return data;
}

async function ensureSession(force) {
  if (!force && state.sessionId) return state.sessionId;
  const data = await api("/api/session", { method: "POST" });
  state.sessionId = data.session_id;
  sessionStorage.setItem(KEY, state.sessionId);
  return state.sessionId;
}

async function refreshCatalog() {
  await ensureSession(false);
  try {
    state.catalog = await api(`/api/session/${state.sessionId}`);
  } catch (error) {
    if (String(error.message).includes("会话不存在")) {
      await ensureSession(true);
      state.catalog = await api(`/api/session/${state.sessionId}`);
      banner("info", "服务已重启，内存中的文件已清空。请重新上传。");
      return;
    }
    throw error;
  }
}

function fmtClass(format) {
  return `fmt fmt-${format}`;
}

function formatTime(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function renderCatalog() {
  const root = document.getElementById("catalog");
  const catalog = state.catalog;
  if (!catalog) {
    root.innerHTML = `<p class="empty">正在读取列表…</p>`;
    return;
  }
  const lead = catalog.file_count
    ? ""
    : `<p class="empty">还没有文件。上传一个数据集，或载入试用样例，它会按 JSON / JSONL / CSV / TSV / Excel 出现在下面。</p>`;
  const groups = catalog.groups.map((group) => {
    const files = group.files.length
      ? group.files.map((file) => {
          const tag = file.has_nested_table ? `<span class="tag">含嵌套表</span>` : "";
          const sheets = file.sheet_count > 1 ? `<span>${file.sheet_count} 个工作表</span>` : "";
          const fresh = file.id === state.highlightId ? " is-new" : "";
          return `<div class="file-row${fresh}">
            <button class="file-open" data-open="${esc(file.id)}">
              <span class="file-name">${esc(file.filename)}</span>
              <span class="file-meta">
                <span>${file.row_count} 条</span>
                <span>${esc(file.size_label)}</span>
                <span>${esc(formatTime(file.uploaded_at))}</span>
                ${sheets}
                ${tag}
              </span>
            </button>
            <button class="btn danger" data-del="${esc(file.id)}">移除</button>
          </div>`;
        }).join("")
      : `<p class="empty">暂无文件</p>`;
    return `<section class="cat">
      <div class="cat-head"><h3><span class="${fmtClass(group.format)}">${esc(group.format)}</span></h3><span class="count">${group.files.length} 个文件</span></div>
      <p class="muted cat-desc">${esc(group.description)}</p>
      ${files}
    </section>`;
  }).join("");
  root.innerHTML = lead + groups;
}

function renderSamples(samples) {
  const root = document.getElementById("sample-list");
  root.innerHTML = samples.map((sample) => (
    `<button class="btn" data-sample="${esc(sample.name)}"><span class="${fmtClass(sample.format)}">${esc(sample.format)}</span> ${esc(sample.name)}</button>`
  )).join("") || `<p class="empty">没有样例文件。</p>`;
}

function fieldMap() {
  const map = new Map();
  (state.detail.fields || []).forEach((field) => map.set(field.path, field));
  return map;
}

function chartSelection() {
  const map = fieldMap();
  const selected = map.get(state.selectedPath);
  let left = map.get(state.detail.default_cat) || null;
  let right = map.get(state.detail.default_num) || null;
  if (selected && selected.dist_kind === "categorical") left = selected;
  if (selected && (selected.dist_kind === "numeric" || selected.dist_kind === "empty")) {
    if (selected.dist_kind === "numeric") right = selected;
    else left = selected;
  }
  if (left && right && left.path === right.path) right = null;
  return { left, right };
}

function barsHtml(field, alt) {
  if (!field) return `<p class="muted">没有可画的字段。</p>`;
  if (!field.bars || !field.bars.length) {
    return `<p class="muted">标识字段或取值过空，未做分桶。</p>`;
  }
  const max = Math.max(...field.bars.map((bar) => bar.value), 1);
  return field.bars.map((bar) => {
    const width = Math.max(2, Math.round((bar.value / max) * 100));
    return `<div class="bar-row"><span class="bar-label" title="${esc(bar.label)}">${esc(bar.label)}</span><div class="bar-track"><div class="bar-fill${alt ? " alt" : ""}" style="width:${width}%"></div></div><span class="bar-val">${esc(bar.display)}</span></div>`;
  }).join("");
}

function renderCharts() {
  const host = document.getElementById("charts");
  if (!host || !state.detail) return;
  const { left, right } = chartSelection();
  const cards = [];
  if (left) {
    cards.push(`<article class="chart-card"><h3>${esc(left.dist_title)} · ${esc(left.role)}</h3>${barsHtml(left, false)}</article>`);
  }
  if (right) {
    cards.push(`<article class="chart-card"><h3>${esc(right.dist_title)} · ${esc(right.role)}</h3>${barsHtml(right, true)}</article>`);
  }
  host.className = `charts${cards.length < 2 ? " one" : ""}`;
  host.innerHTML = cards.join("") || `<p class="muted">这个文件没有可展示的分布。</p>`;
  const hint = document.getElementById("dist-hint");
  if (hint) {
    const name = state.selectedPath ? `当前字段：${state.selectedPath}。` : "";
    hint.textContent = `${name}点击字段表中的一行，切换这里的分布。`;
  }
}

function pieHtml(parts) {
  if (!parts || !parts.length) return `<p class="muted">没有字段。</p>`;
  const total = parts.reduce((sum, part) => sum + part.value, 0) || 1;
  let acc = 0;
  const stops = parts.map((part, index) => {
    const start = (acc / total) * 100;
    acc += part.value;
    const end = (acc / total) * 100;
    const color = COLORS[index % COLORS.length];
    return `${color} ${start.toFixed(2)}% ${end.toFixed(2)}%`;
  }).join(", ");
  const legend = parts.map((part, index) => (
    `<li><i style="background:${COLORS[index % COLORS.length]}"></i><span>${esc(part.label)}</span> <b>${esc(part.display)}</b></li>`
  )).join("");
  return `<div class="pie-wrap"><div class="pie" style="background:conic-gradient(${stops})"></div><ul class="legend">${legend}</ul></div>`;
}

function treeHtml(node) {
  const children = (node.children || []).map(treeHtml).join("");
  return `<li><span class="node"><b>${esc(node.name)}</b><i>${esc(node.type || "")}</i></span>${children ? `<ul>${children}</ul>` : ""}</li>`;
}

function treeHasNest(node) {
  return (node.children || []).some((child) => (
    child.type === "nested_table" || String(child.type).includes("[]") || (child.children || []).length > 0 || treeHasNest(child)
  ));
}

function formatCodeHtml(fmt) {
  const lines = (fmt && fmt.format_lines) || [];
  if (!lines.length) return esc((fmt && fmt.format_text) || "{}");
  // 不渲染行尾的 `// 类型 · 角色` 注释，只显示干净的单条结构。
  return lines.map((line) => {
    const cls = line.kind === "note" ? "fc-code fc-note" : "fc-code";
    return `<span class="${cls}">${esc(line.code)}</span>`;
  }).join("\n");
}

function displayWidth(text) {
  let width = 0;
  for (const ch of String(text)) {
    const code = ch.codePointAt(0);
    const wide = (code >= 0x1100 && code <= 0x115f) || (code >= 0x2e80 && code <= 0xa4cf && code !== 0x303f)
      || (code >= 0xac00 && code <= 0xd7a3) || (code >= 0xf900 && code <= 0xfaff) || (code >= 0xfe30 && code <= 0xfe4f)
      || (code >= 0xff00 && code <= 0xff60) || (code >= 0xffe0 && code <= 0xffe6);
    width += wide ? 2 : 1;
  }
  return width;
}

function currentFormat() {
  if (state.record && state.record.record_format) return state.record.record_format;
  return state.detail && state.detail.record_format;
}

function renderRecord() {
  const record = state.record;
  const fmtHost = document.getElementById("format-panel");
  const rawHost = document.getElementById("raw-panel");
  const usageHost = document.getElementById("usage-panel");
  const nestedHost = document.getElementById("nested-panel");
  const fmt = currentFormat();
  if (fmtHost) {
    if (!fmt) {
      fmtHost.innerHTML = `<p class="muted">这个文件没有数据行。</p>`;
    } else {
      const legend = `<p class="fmt-legend">长文本和长表格会截断，用 <code>…</code> 表示；完整内容见下方「当前样本原文」。</p>`;
      fmtHost.innerHTML = `<pre class="fmt-code" id="fmt-code">${formatCodeHtml(fmt)}</pre>${legend}`;
      const rootLabel = document.getElementById("format-root");
      if (rootLabel) rootLabel.textContent = fmt.root_label || "";
      const note = document.getElementById("format-note");
      if (note) note.textContent = fmt.note || "";
    }
  }
  if (rawHost) {
    if (!record) {
      rawHost.innerHTML = `<p class="muted">这个文件没有数据行。</p>`;
    } else {
      const label = document.getElementById("raw-label");
      if (label) label.textContent = `${record.position_label}${record.raw_truncated ? "（原文过长，已截断）" : ""}`;
      rawHost.innerHTML = `<pre class="raw fmt-raw" id="raw-code">${esc(record.raw)}</pre>`;
    }
  }
  if (usageHost) {
    const usage = (fmt && fmt.usage) || [];
    usageHost.innerHTML = usage.length
      ? `<details class="usage"><summary>读取方式（Python 示例）</summary><pre class="usage-code">${esc(usage.join("\n"))}</pre></details>`
      : "";
  }
  const pos = document.getElementById("position");
  if (pos && record) pos.textContent = record.position_label;
  if (!nestedHost) return;
  if (!record || !record.nested_tables || !record.nested_tables.length) {
    nestedHost.innerHTML = "";
    return;
  }
  const blocks = record.nested_tables.map((table) => {
    const head = table.columns.map((col) => `<th>${esc(col)}</th>`).join("");
    const body = table.rows.map((row) => `<tr>${row.map((cell) => `<td>${esc(cell)}</td>`).join("")}</tr>`).join("");
    const sizeNote = table.truncated
      ? `显示前 ${table.rows.length} 行 × ${table.columns.length} 列，完整 ${table.total_rows} 行 × ${table.total_cols} 列。`
      : `${table.total_cols} 列 × ${table.total_rows} 行`;
    return `<div class="nested"><h3>${esc(table.path)}</h3><p class="muted">${sizeNote}</p><div class="table-scroll"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div></div>`;
  }).join("");
  nestedHost.innerHTML = `<section class="block"><h2>嵌表预览</h2><p class="muted">把这一条里的 header + rows 或 table_array 展成表格，方便核对列。</p>${blocks}</section>`;
}

function renderDetail() {
  const detail = state.detail;
  const file = detail.file;
  const root = document.getElementById("detail");
  const labels = detail.record_labels || [];
  const options = labels.map((item) => `<option value="${item.index}">${esc(item.label)}</option>`).join("");
  const sheetControl = file.sheets && file.sheets.length > 1
    ? `<label class="field">工作表<select id="sheet-select">${file.sheets.map((name) => `<option value="${esc(name)}"${name === file.active_sheet ? " selected" : ""}>${esc(name)}</option>`).join("")}</select></label>`
    : (file.active_sheet ? `<label class="field">工作表<strong>${esc(file.active_sheet)}</strong></label>` : "");
  const warnings = (file.warnings || []).length
    ? `<div class="callout">${file.warnings.map((item) => esc(item)).join("<br>")}</div>`
    : "";
  const rows = (detail.fields || []).map((field) => (
    `<tr data-path="${esc(field.path)}" class="${field.path === state.selectedPath ? "is-selected" : ""}"><td><code>${esc(field.path)}</code></td><td>${esc(field.type)}</td><td>${esc(field.role)}</td><td class="num">${esc(field.null_rate_label)}</td><td class="num">${esc(field.unique_label)}</td><td>${esc(field.example)}</td></tr>`
  )).join("");
  const nestedTree = treeHasNest(detail.tree || { children: [] });
  const treeNote = nestedTree
    ? "由字段路径展开。嵌套表停在表对象上，并带上 header / rows。"
    : "扁平行：列名即字段路径。Excel 先选工作表，再按列推断。";
  const jumpNote = detail.label_truncated ? `<p class="muted">下拉列出前 ${labels.length} 条，可输入序号跳到任意一行。</p>` : "";
  const sid = state.sessionId;
  const fid = file.id;
  root.innerHTML = `
    <div class="detail-bar">
      <button class="btn ghost" id="back" type="button">← 返回文件列表</button>
      <p class="badge local">本地自动解析，不调用大模型</p>
    </div>
    <div class="stats">
      <div class="stat"><span>文件名</span><strong>${esc(file.filename)}</strong></div>
      <div class="stat"><span>格式</span><strong><span class="${fmtClass(file.format)}">${esc(file.format)}</span></strong></div>
      <div class="stat"><span>样本量</span><strong>${file.row_count} 条</strong></div>
      <div class="stat"><span>当前查看</span><strong id="position">${state.record ? esc(state.record.position_label) : "—"}</strong></div>
      <div class="stat"><span>大小</span><strong>${esc(file.size_label)}</strong></div>
      <div class="stat"><span>上传时间</span><strong>${esc(formatTime(file.uploaded_at))}</strong></div>
    </div>
    <p class="note">${esc(file.note || "")}</p>
    ${warnings}
    <div class="controls">
      ${sheetControl}
      <label class="field">选择记录<select id="row-select"${detail.record_total ? "" : " disabled"}>${options}</select></label>
      <button class="btn" id="prev" type="button">上一条</button>
      <button class="btn" id="next" type="button">下一条</button>
      <label class="field">跳到序号<input id="row-jump" type="number" min="1" max="${Math.max(detail.record_total, 1)}" value="${state.row + 1}"></label>
      <button class="btn" id="row-go" type="button">跳转</button>
    </div>
    ${jumpNote}
    <section class="block format-hero">
      <div class="format-title">
        <h2>单条数据格式</h2>
        <span class="fmt-chip" id="format-root"></span>
      </div>
      <p class="lead">下面是<strong>一条样本</strong>的完整格式，按这个结构读取 / 调用。</p>
      <p class="muted" id="format-note"></p>
      <div class="format-grid">
        <div class="format-pane">
          <div class="pane-head">
            <h3>格式模板 <span>一条记录的结构 + 示例值</span></h3>
            <button class="btn small" type="button" data-copy="fmt-code">复制</button>
          </div>
          <div id="format-panel"></div>
        </div>
        <div class="format-pane">
          <div class="pane-head">
            <h3>当前样本原文 <span id="raw-label"></span></h3>
            <button class="btn small" type="button" data-copy="raw-code">复制</button>
          </div>
          <div id="raw-panel"></div>
        </div>
      </div>
      <div id="usage-panel"></div>
    </section>
    <div id="nested-panel"></div>
    <section class="block secondary">
      <h2>字段清单与类型推断</h2>
      <p class="muted">路径、类型、角色、缺失率、唯一值和示例都来自本地规则，不是模型判断。</p>
      <div class="table-scroll">
        <table>
          <thead><tr><th>路径</th><th>类型</th><th>角色</th><th class="num">缺失率</th><th class="num">唯一值</th><th>示例</th></tr></thead>
          <tbody>${rows || `<tr><td colspan="6">没有字段</td></tr>`}</tbody>
        </table>
      </div>
    </section>
    <section class="block secondary">
      <h2>类型构成</h2>
      <div id="pie">${pieHtml(detail.type_parts)}</div>
    </section>
    <section class="block secondary">
      <h2>整集分布</h2>
      <p class="muted" id="dist-hint"></p>
      <div id="charts"></div>
    </section>
    <section class="block">
      <h2>${nestedTree ? "嵌套结构树" : "字段结构"}</h2>
      <p class="muted">${treeNote}</p>
      <ul class="tree">${treeHtml(detail.tree || { name: "单条记录", type: "object", children: [] })}</ul>
    </section>
    <section class="block">
      <h2>导出 schema 摘要</h2>
      <p class="muted">给 data agent 用的字段说明。导出的是结构摘要，不是整份原文件。</p>
      <div class="exports">
        <a class="btn primary" href="/api/session/${sid}/files/${fid}/export?fmt=json">下载 JSON</a>
        <a class="btn" href="/api/session/${sid}/files/${fid}/export?fmt=md">下载 Markdown</a>
      </div>
    </section>
  `;
  renderRecord();
  renderCharts();
  const selected = root.querySelector("tr.is-selected");
  if (selected) selected.scrollIntoView({ block: "nearest" });
}

async function openFile(id) {
  document.getElementById("home").hidden = true;
  const root = document.getElementById("detail");
  root.hidden = false;
  root.innerHTML = `<p class="muted">正在读取这个文件…</p>`;
  state.fileId = id;
  state.row = 0;
  await ensureSession(false);
  state.detail = await api(`/api/session/${state.sessionId}/files/${id}`);
  state.selectedPath = state.detail.default_cat || (state.detail.fields[0] && state.detail.fields[0].path) || "";
  state.record = state.detail.record_total
    ? await api(`/api/session/${state.sessionId}/files/${id}/records/0`)
    : null;
  renderDetail();
}

async function loadRow(index) {
  const total = state.detail.record_total;
  if (!Number.isInteger(index) || index < 0 || index >= total) {
    banner("err", `序号要在 1 到 ${total} 之间。`);
    return;
  }
  banner("", "");
  state.row = index;
  state.record = await api(`/api/session/${state.sessionId}/files/${state.fileId}/records/${index}`);
  const select = document.getElementById("row-select");
  if (select && ![...select.options].some((option) => option.value === String(index))) {
    const option = document.createElement("option");
    option.value = String(index);
    option.textContent = state.record.label;
    select.appendChild(option);
  }
  if (select) select.value = String(index);
  const jump = document.getElementById("row-jump");
  if (jump) jump.value = String(index + 1);
  renderRecord();
}

async function uploadFile(file) {
  if (!file || state.busy) return;
  state.busy = true;
  banner("info", `正在解析 ${file.name} …`);
  try {
    await ensureSession(false);
    const body = new FormData();
    body.append("file", file);
    const data = await api(`/api/session/${state.sessionId}/upload`, { method: "POST", body });
    state.catalog = data.catalog;
    state.highlightId = data.file.id;
    renderCatalog();
    banner("ok", `已归入 ${data.file.format}：${data.file.filename}（${data.file.row_count} 条）。点击列表中的文件名查看结构。`);
    const row = document.querySelector(`[data-open="${data.file.id.replace(/"/g, "")}"]`);
    if (row) row.scrollIntoView({ block: "nearest" });
  } catch (error) {
    if (String(error.message).includes("会话不存在")) {
      await ensureSession(true);
      banner("err", "会话已重置，请再上传一次。");
    } else {
      banner("err", error.message);
    }
  } finally {
    state.busy = false;
  }
}

async function loadSample(name) {
  if (state.busy) return;
  state.busy = true;
  banner("info", `正在载入 ${name} …`);
  try {
    await ensureSession(false);
    const data = await api(`/api/session/${state.sessionId}/samples/${encodeURIComponent(name)}`, { method: "POST" });
    state.catalog = data.catalog;
    state.highlightId = data.file.id;
    renderCatalog();
    banner("ok", `已归入 ${data.file.format}：${data.file.filename}（${data.file.row_count} 条）。点击文件名进入详情。`);
  } catch (error) {
    banner("err", error.message);
  } finally {
    state.busy = false;
  }
}

async function route() {
  const match = (location.hash || "").match(/^#\/f\/([^/]+)$/);
  if (!match) {
    document.getElementById("home").hidden = false;
    document.getElementById("detail").hidden = true;
    try {
      await refreshCatalog();
      renderCatalog();
    } catch (error) {
      banner("err", error.message);
    }
    return;
  }
  try {
    await openFile(decodeURIComponent(match[1]));
  } catch (error) {
    banner("err", error.message);
    location.hash = "#/";
  }
}

function bind() {
  const input = document.getElementById("file");
  const drop = document.getElementById("drop");
  input.addEventListener("change", () => {
    const file = input.files && input.files[0];
    input.value = "";
    if (file) uploadFile(file);
  });
  drop.addEventListener("dragover", (event) => {
    event.preventDefault();
    drop.classList.add("is-over");
  });
  drop.addEventListener("dragleave", () => drop.classList.remove("is-over"));
  drop.addEventListener("drop", (event) => {
    event.preventDefault();
    drop.classList.remove("is-over");
    const files = event.dataTransfer && event.dataTransfer.files;
    if (!files || !files.length) return;
    if (files.length > 1) banner("info", "一次只能上传一个文件，已接收第一个。");
    uploadFile(files[0]);
  });
  document.getElementById("sample-list").addEventListener("click", (event) => {
    const button = event.target.closest("[data-sample]");
    if (button) loadSample(button.dataset.sample);
  });
  document.getElementById("catalog").addEventListener("click", async (event) => {
    const del = event.target.closest("[data-del]");
    if (del) {
      try {
        state.catalog = await api(`/api/session/${state.sessionId}/files/${del.dataset.del}`, { method: "DELETE" });
        if (state.highlightId === del.dataset.del) state.highlightId = "";
        renderCatalog();
        banner("ok", "已从列表移除。文件只存在于内存，移除后即丢弃。");
      } catch (error) {
        banner("err", error.message);
      }
      return;
    }
    const open = event.target.closest("[data-open]");
    if (open) location.hash = `#/f/${encodeURIComponent(open.dataset.open)}`;
  });
  const detail = document.getElementById("detail");
  detail.addEventListener("click", async (event) => {
    const copy = event.target.closest("[data-copy]");
    if (copy) {
      const target = document.getElementById(copy.dataset.copy);
      const text = target ? target.textContent : "";
      try {
        await navigator.clipboard.writeText(text);
        copy.textContent = "已复制";
      } catch {
        copy.textContent = "复制失败";
      }
      setTimeout(() => { copy.textContent = "复制"; }, 1500);
      return;
    }
    if (event.target.closest("#back")) {
      location.hash = "#/";
      return;
    }
    if (event.target.closest("#prev")) {
      loadRow(state.row - 1);
      return;
    }
    if (event.target.closest("#next")) {
      loadRow(state.row + 1);
      return;
    }
    if (event.target.closest("#row-go")) {
      const value = Number(document.getElementById("row-jump").value);
      loadRow(value - 1);
      return;
    }
    const row = event.target.closest("tr[data-path]");
    if (row && state.detail) {
      state.selectedPath = row.getAttribute("data-path");
      detail.querySelectorAll("tr[data-path]").forEach((tr) => {
        tr.classList.toggle("is-selected", tr.getAttribute("data-path") === state.selectedPath);
      });
      renderCharts();
    }
  });
  detail.addEventListener("change", async (event) => {
    if (event.target.id === "row-select") {
      loadRow(Number(event.target.value));
      return;
    }
    if (event.target.id === "sheet-select") {
      banner("info", "正在切换工作表…");
      try {
        state.detail = await api(`/api/session/${state.sessionId}/files/${state.fileId}/sheet`, {
          method: "POST",
          body: JSON.stringify({ sheet: event.target.value }),
        });
        state.row = 0;
        state.selectedPath = state.detail.default_cat || (state.detail.fields[0] && state.detail.fields[0].path) || "";
        state.record = state.detail.record_total
          ? await api(`/api/session/${state.sessionId}/files/${state.fileId}/records/0`)
          : null;
        renderDetail();
        banner("ok", `已切换到工作表「${event.target.value}」。`);
      } catch (error) {
        banner("err", error.message);
      }
    }
  });
  detail.addEventListener("keydown", (event) => {
    if (event.target.id === "row-jump" && event.key === "Enter") {
      loadRow(Number(event.target.value) - 1);
    }
  });
  window.addEventListener("hashchange", () => {
    route();
  });
}

async function init() {
  bind();
  try {
    await ensureSession(false);
    const samples = await api("/api/samples");
    renderSamples(samples.samples || []);
    await route();
  } catch (error) {
    banner("err", error.message);
  }
}

init();
