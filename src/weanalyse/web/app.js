"use strict";

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));
const TOKEN = document.querySelector("meta[name=weanalyse-token]").content;
const MESSAGE_TYPES = [
  ["text", "文字"], ["image", "图片"], ["voice", "语音"], ["video", "视频"],
  ["sticker", "表情"], ["link", "链接"], ["location", "位置"], ["card", "名片"],
  ["call", "通话"], ["file", "文件"], ["transfer", "转账"], ["redpacket", "红包"],
  ["quote", "引用"], ["applet", "小程序"], ["system", "系统"], ["other", "其他"],
];
const CONVERSATION_LABELS = { friend: "好友", group: "群聊", official: "公众号", unknown: "未知" };
const SECTION_LABELS = { cover: "封面", highlights: "高光时刻", overview: "数据总览", time: "时间节奏", relations: "人物与群聊", content: "内容档案", method: "方法与隐私" };
const PAGE_SIZE = 50;

const state = {
  step: 1,
  importMode: "file",
  file: null,
  session: null,
  selected: new Set(),
  page: 1,
  preview: null,
  busy: false,
  toastTimer: null,
  saveTimer: null,
};

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function formatNumber(value) {
  return new Intl.NumberFormat("zh-CN").format(Number(value) || 0);
}

function shortDate(value) {
  if (!value) return "无日期";
  const [year, month, day] = value.split("-");
  return `${year}.${month}.${day}`;
}

function clearError() {
  const box = $("#global-message");
  box.hidden = true;
  box.textContent = "";
}

function showError(error) {
  const box = $("#global-message");
  const message = error && error.message ? error.message : String(error);
  box.textContent = error && error.hint ? `${message}\n${error.hint}` : message;
  box.hidden = false;
  box.scrollIntoView({ behavior: "smooth", block: "center" });
}

function toast(message) {
  const node = $("#toast");
  window.clearTimeout(state.toastTimer);
  node.textContent = message;
  node.hidden = false;
  state.toastTimer = window.setTimeout(() => { node.hidden = true; }, 3600);
}

function setBusy(busy, title, detail) {
  state.busy = busy;
  ["#scan-button", "#path-scan-button", "#demo-button", "#to-report-button", "#generate-button"].forEach((selector) => {
    $(selector).disabled = busy;
  });
  $("#scan-progress").hidden = !busy || state.step !== 1;
  $("#filter-progress").hidden = !busy || state.step !== 2;
  $("#generation-status").hidden = !busy || state.step !== 3;
  if (title) {
    $("#scan-progress-title").textContent = title;
    $("#filter-progress-title").textContent = title;
  }
  if (detail) {
    $("#scan-progress-detail").textContent = detail;
    $("#filter-progress-detail").textContent = detail;
  }
}

async function api(path, options = {}) {
  const headers = { "X-WeAnalyse-Token": TOKEN, ...(options.headers || {}) };
  const request = { method: options.method || "POST", headers, body: options.body };
  if (options.json !== undefined) {
    headers["Content-Type"] = "application/json";
    request.body = JSON.stringify(options.json);
  }
  const response = await fetch(path, request);
  let data;
  try { data = await response.json(); } catch { data = { error: `本地服务返回异常（HTTP ${response.status}）` }; }
  if (!response.ok) {
    const error = new Error(data.error || `操作失败（HTTP ${response.status}）`);
    error.hint = data.hint || "";
    throw error;
  }
  return data;
}

function importQuery() {
  const query = new URLSearchParams({
    format: $("#source-format").value,
    timezone: $("#timezone").value,
  });
  if ($("#date-from").value) query.set("start", $("#date-from").value);
  if ($("#date-to").value) query.set("end", $("#date-to").value);
  return query;
}

function validateWindow() {
  const start = $("#date-from").value;
  const end = $("#date-to").value;
  if (start && end && start > end) throw new Error("开始日期不能晚于结束日期。");
}

function uploadAndInspect(file) {
  return new Promise((resolve, reject) => {
    const query = importQuery();
    query.set("filename", file.name);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/import?${query}`);
    xhr.setRequestHeader("X-WeAnalyse-Token", TOKEN);
    xhr.upload.addEventListener("progress", (event) => {
      if (!event.lengthComputable) return;
      const percent = Math.round(event.loaded / event.total * 100);
      $("#scan-progress-detail").textContent = `文件写入本机临时目录 ${percent}%，完成后将自动扫描。`;
    });
    xhr.addEventListener("load", () => {
      let data;
      try { data = JSON.parse(xhr.responseText); } catch { data = { error: "本地服务返回了无法识别的结果。" }; }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data);
      else {
        const error = new Error(data.error || "导入失败。");
        error.hint = data.hint || "";
        reject(error);
      }
    });
    xhr.addEventListener("error", () => reject(new Error("无法连接本机工作台，请确认启动窗口仍在运行。")));
    xhr.send(file);
    $("#scan-progress-detail").textContent = "正在把文件写入本机临时目录…";
  });
}

async function scan() {
  if (state.busy) return;
  clearError();
  try {
    validateWindow();
    setBusy(true, "正在扫描聊天记录…", "大型数据可能需要几分钟，请保持此页面打开。");
    let result;
    if (state.importMode === "file") {
      if (!state.file) throw new Error("请先选择一个聊天导出文件，或改用本地路径。");
      result = await uploadAndInspect(state.file);
    } else {
      const source = $("#source-path").value.trim();
      if (!source) throw new Error("请填写聊天导出文件或目录的本地路径。");
      result = await api("/api/inspect", { json: {
        source,
        format: $("#source-format").value,
        timezone: $("#timezone").value,
        start: $("#date-from").value || null,
        end: $("#date-to").value || null,
      } });
    }
    handleImported(result);
  } catch (error) {
    showError(error);
  } finally {
    setBusy(false);
  }
}

async function loadDemo() {
  if (state.busy) return;
  clearError();
  try {
    setBusy(true, "正在准备虚构演示数据…", "不会读取你的真实聊天记录。");
    handleImported(await api("/api/demo"));
  } catch (error) {
    showError(error);
  } finally {
    setBusy(false);
  }
}

function conversationId(row) {
  return String(row.id ?? row.conversation_id);
}

function updatePersistence(status = {}) {
  const enabled = Boolean(status.enabled);
  $$(".clear-workspace-button").forEach((button) => { button.hidden = !enabled; });
  const cache = $("#cache-status");
  cache.classList.toggle("is-saved", Boolean(status.saved_at && !status.error));
  if (status.error) cache.textContent = "缓存未保存";
  else if (status.saved_at) cache.textContent = "已保存到本机";
  else cache.textContent = enabled ? "导入后自动保存" : "";
  cache.title = status.error || (status.path ? `本机缓存：${status.path}` : "");
}

function applySavedState(saved = {}, restored = false) {
  const imported = saved.import || {};
  if (imported.source) $("#source-path").value = imported.source;
  if (imported.format) $("#source-format").value = imported.format;
  $("#date-from").value = imported.start || "";
  $("#date-to").value = imported.end || "";
  if (restored && state.session) $("#timezone").value = state.session.timezone || "Asia/Shanghai";
  const selection = saved.selection || {};
  if (Object.keys(selection).length) {
    const excluded = new Set(selection.exclude_conversation_ids || []);
    const included = new Set(selection.include_conversation_ids || []);
    state.selected = new Set(state.session.inventory.map(conversationId).filter((id) => (
      !excluded.has(id) && (!included.size || included.has(id))
    )));
    const applyChecks = (name, values) => {
      if (!Array.isArray(values) || !values.length) return;
      const allowed = new Set(values);
      $$(`input[name=${name}]`).forEach((input) => { input.checked = allowed.has(input.value); });
    };
    applyChecks("direction", selection.directions);
    applyChecks("message-kind", selection.message_kinds);
    applyChecks("conversation-kind-filter", selection.conversation_kinds);
  }
  if (restored) {
    const report = saved.report || {};
    if (report.title) $("#report-name").value = report.title;
    if (report.output) $("#output-path").value = report.output;
    if (report.top_n !== undefined) $("#top-n").value = report.top_n;
    if (report.max_words !== undefined) $("#max-words").value = report.max_words;
    if (Array.isArray(report.sections) && report.sections.length) {
      const sections = new Set(report.sections);
      $$("input[name=section]").forEach((input) => { input.checked = sections.has(input.value); });
    }
    $("#anonymize").checked = Boolean(report.anonymize);
    updateReportSummary();
  }
}

function handleImported(result) {
  state.session = result;
  $("#open-import-reader").href = `/reader/import/${result.session_id}`;
  state.selected = new Set(result.inventory.map(conversationId));
  applySavedState(result.saved_state, Boolean(result.restored));
  updatePersistence(result.persistence);
  state.page = 1;
  state.preview = null;
  $("#source-label").textContent = result.source.label || "聊天数据";
  $("#source-format-label").textContent = result.source.format_label || result.source.format;
  $("#source-path-label").textContent = result.source.path;
  $("#source-path-label").title = result.source.path;
  $("#stat-messages").textContent = formatNumber(result.messages);
  $("#stat-conversations").textContent = formatNumber(result.conversations);
  const kinds = result.conversation_kinds || {};
  $("#stat-kind-detail").textContent = Object.entries(kinds).map(([kind, count]) => `${CONVERSATION_LABELS[kind] || kind} ${count}`).join(" · ") || "无会话";
  $("#stat-dates").textContent = result.start && result.end ? `${shortDate(result.start)} – ${shortDate(result.end)}` : "无有效日期";
  $("#stat-marketing").textContent = formatNumber(result.suspected_marketing);
  $("#exclude-marketing").disabled = !result.suspected_marketing;
  $("#summary-window").textContent = result.start && result.end ? `${result.start} → ${result.end}` : "不限 / 无有效日期";
  $("#summary-timezone").textContent = result.timezone;
  $("#report-result").hidden = true;
  renderConversations();
  goStep(2);
  if (result.restored) toast(`已恢复 ${formatNumber(result.messages)} 条本机缓存消息，无需重新扫描。`);
  else if (result.warnings && result.warnings.length) toast(`扫描完成，有 ${result.warnings.length} 条数据质量提示，将写入报告。`);
}

function scheduleStateSave() {
  if (!state.session || !state.session.persistence?.enabled) return;
  window.clearTimeout(state.saveTimer);
  state.saveTimer = window.setTimeout(() => {
    try {
      const selection = buildSelection();
      api("/api/workspace/state", { json: { session_id: state.session.session_id, state: { selection } } })
        .then((result) => updatePersistence(result.persistence)).catch(() => {});
    } catch { /* Incomplete filter selections are not persisted. */ }
  }, 500);
}

async function restoreWorkspace() {
  $("#scan-progress-title").textContent = "正在恢复本机工作区…";
  $("#scan-progress-detail").textContent = "正在读取已保存快照并恢复筛选，不会重新扫描原始聊天目录。";
  $("#scan-progress").hidden = false;
  try {
    const result = await api("/api/workspace", { json: {} });
    updatePersistence(result.persistence);
    if (result.session && !state.session) handleImported(result.session);
    if (result.persistence?.error) showError(new Error(result.persistence.error));
  } catch (error) {
    showError(error);
  } finally {
    $("#scan-progress").hidden = true;
  }
}

async function clearWorkspace() {
  if (state.busy) return;
  if (!window.confirm("只清除 WeAnalyse 保存的本机工作区缓存，不会删除原始微信、MemoTrace 或已生成报告。继续吗？")) return;
  try {
    const result = await api("/api/workspace/clear", { json: {} });
    state.session = null;
    state.selected.clear();
    state.preview = null;
    updatePersistence(result.persistence);
    $("#report-result").hidden = true;
    goStep(1);
    toast("本机工作区缓存已清除。");
  } catch (error) { showError(error); }
}

function goStep(step) {
  if (step > 1 && !state.session) return;
  if (step === 3 && !state.preview) return;
  state.step = step;
  clearError();
  $$("[data-step-panel]").forEach((panel) => { panel.hidden = Number(panel.dataset.stepPanel) !== step; });
  $$("[data-step-indicator]").forEach((indicator) => {
    const number = Number(indicator.dataset.stepIndicator);
    indicator.classList.toggle("is-active", number === step);
    indicator.classList.toggle("is-complete", number < step);
    if (number === step) indicator.setAttribute("aria-current", "step");
    else indicator.removeAttribute("aria-current");
  });
  $$("[data-go-step]").forEach((button) => {
    const target = Number(button.dataset.goStep);
    if (button.closest(".steps")) button.disabled = target > 1 && !state.session;
  });
  window.scrollTo({ top: Math.max(0, $(".steps").offsetTop - 18), behavior: "smooth" });
}

function visibleConversations() {
  const search = $("#conversation-search").value.trim().toLocaleLowerCase();
  const kind = $("#conversation-kind").value;
  const sort = $("#conversation-sort").value;
  const rows = state.session.inventory.filter((row) => {
    const matchesSearch = !search || String(row.name).toLocaleLowerCase().includes(search);
    return matchesSearch && (kind === "all" || row.kind === kind);
  });
  rows.sort((a, b) => {
    if (sort === "name") return String(a.name).localeCompare(String(b.name), "zh-CN");
    if (sort === "recent") return String(b.last_active || "").localeCompare(String(a.last_active || "")) || b.messages - a.messages;
    if (sort === "marketing") return Number(b.suspected_marketing) - Number(a.suspected_marketing) || (b.marketing_score || 0) - (a.marketing_score || 0) || b.messages - a.messages;
    return b.messages - a.messages || String(a.name).localeCompare(String(b.name), "zh-CN");
  });
  return rows;
}

function marketingReasons(row) {
  const reasons = row.marketing_reasons || row.reasons || [];
  return Array.isArray(reasons) ? reasons.join("；") : String(reasons);
}

function conversationRow(row, maxMessages) {
  const id = conversationId(row);
  const selected = state.selected.has(id);
  const tr = element("article", `conversation-row${selected ? "" : " is-excluded"}`);
  tr.dataset.conversationId = id;
  const checkbox = element("input");
  checkbox.type = "checkbox";
  checkbox.checked = selected;
  checkbox.setAttribute("aria-label", `${selected ? "排除" : "保留"}会话 ${row.name}`);
  checkbox.addEventListener("change", () => {
    if (checkbox.checked) state.selected.add(id);
    else state.selected.delete(id);
    state.preview = null;
    tr.classList.toggle("is-excluded", !checkbox.checked);
    checkbox.setAttribute("aria-label", `${checkbox.checked ? "排除" : "保留"}会话 ${row.name}`);
    updateSelectionCounter();
  });
  tr.append(checkbox);

  const avatar = element("span", `conversation-avatar conversation-avatar--${row.kind}`, row.kind === "group" ? "群" : row.kind === "official" ? "订" : String(row.name || "?").slice(0, 1));
  avatar.setAttribute("aria-hidden", "true");
  tr.append(avatar);

  const main = element("div", "conversation-main");
  const nameLine = element("div", "conversation-name-line");
  nameLine.append(element("span", "conversation-name", row.name || "未命名会话"));
  nameLine.append(element("span", "kind-badge", CONVERSATION_LABELS[row.kind] || row.kind));
  if (row.suspected_marketing) {
    const badge = element("span", "marketing-badge", "疑似营销");
    badge.tabIndex = 0;
    badge.title = marketingReasons(row) || "命中营销会话启发式规则，请人工确认";
    badge.setAttribute("role", "button");
    badge.setAttribute("aria-label", `查看 ${row.name} 的疑似营销原因`);
    const explain = () => toast(`${row.name}：${badge.title}`);
    badge.addEventListener("click", explain);
    badge.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); explain(); } });
    nameLine.append(badge);
  }
  main.append(nameLine);
  const rawTypes = Array.isArray(row.message_types)
    ? row.message_types.map((item) => [item.kind, item.count])
    : Object.entries(row.message_types || {});
  const typeEntries = rawTypes.filter(([kind]) => kind !== "system").sort((a, b) => b[1] - a[1]);
  const typeNames = typeEntries.slice(0, 2).map(([kind]) => (MESSAGE_TYPES.find(([value]) => value === kind) || [kind, kind])[1]).join(" / ") || "无内容消息";
  main.append(element("p", "conversation-meta", `${formatNumber(row.active_days)} 天活跃 · ${formatNumber(row.participants)} 位发言人 · ${typeNames}`));
  tr.append(main);

  const volume = element("div", "conversation-volume");
  volume.append(element("strong", "", `${formatNumber(row.messages)} 条`));
  const known = Number(row.sent || 0) + Number(row.received || 0);
  volume.append(element("small", "", known ? `发出 ${Math.round((row.sent || 0) / known * 100)}% · 活跃 ${formatNumber(row.active_days)} 天` : "收发方向未知"));
  const meter = element("div", "mini-meter");
  meter.setAttribute("aria-hidden", "true");
  const fill = element("i");
  fill.style.width = `${Math.max(2, Math.round(row.messages / Math.max(1, maxMessages) * 100))}%`;
  meter.append(fill);
  volume.append(meter);
  tr.append(volume);

  const dates = element("div", "conversation-date");
  dates.append(element("strong", "", shortDate(row.last_active)));
  dates.append(element("span", "", `始于 ${shortDate(row.first_active)}`));
  tr.append(dates);
  return tr;
}

function updateSelectionCounter() {
  if (!state.session) return;
  $("#selection-counter").textContent = `${formatNumber(state.selected.size)} / ${formatNumber(state.session.inventory.length)} 已选`;
  $$("[data-go-step=\"3\"]").forEach((button) => {
    if (button.closest(".steps")) button.disabled = !state.session;
  });
}

function renderConversations() {
  if (!state.session) return;
  const rows = visibleConversations();
  const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  state.page = Math.min(Math.max(1, state.page), pages);
  const start = (state.page - 1) * PAGE_SIZE;
  const visible = rows.slice(start, start + PAGE_SIZE);
  const list = $("#conversation-list");
  list.replaceChildren(...visible.map((row) => conversationRow(row, Math.max(1, ...rows.map((item) => item.messages)))));
  $("#conversation-empty").hidden = rows.length > 0;
  $("#page-label").textContent = `第 ${state.page} / ${pages} 页 · ${formatNumber(rows.length)} 个结果`;
  $("#page-prev").disabled = state.page <= 1;
  $("#page-next").disabled = state.page >= pages;
  const filtering = $("#conversation-search").value.trim() || $("#conversation-kind").value !== "all";
  $("#active-filter-note").hidden = !filtering;
  if (filtering) $("#active-filter-note").textContent = `当前视图有 ${rows.length} 个会话。批量按钮只影响当前筛选结果，其他会话的勾选状态保持不变。`;
  updateSelectionCounter();
}

function setVisibleSelection(checked) {
  visibleConversations().forEach((row) => {
    const id = conversationId(row);
    if (checked) state.selected.add(id);
    else state.selected.delete(id);
  });
  state.preview = null;
  renderConversations();
  scheduleStateSave();
}

function buildSelection() {
  if (!state.session) throw new Error("请先扫描数据。");
  const directions = $$("input[name=direction]:checked").map((input) => input.value);
  const messageKinds = $$("input[name=message-kind]:checked").map((input) => input.value);
  const conversationKinds = $$("input[name=conversation-kind-filter]:checked").map((input) => input.value);
  if (!directions.length) throw new Error("请至少保留一种收发方向。");
  if (!messageKinds.length) throw new Error("请至少保留一种消息类型。");
  if (!conversationKinds.length) throw new Error("请至少保留一种会话类型。");
  return {
    include_conversation_ids: [],
    exclude_conversation_ids: state.session.inventory.filter((row) => !state.selected.has(conversationId(row))).map(conversationId),
    conversation_kinds: conversationKinds,
    message_kinds: messageKinds,
    directions,
  };
}

async function prepareReport() {
  if (state.busy) return;
  clearError();
  try {
    const selection = buildSelection();
    setBusy(true, "正在确认筛选…", "正在统计保留的消息和会话，大型数据需要稍等；无需重新扫描。");
    const preview = await api("/api/preview", { json: { session_id: state.session.session_id, selection } });
    if (!preview.kept_messages) throw new Error("当前筛选没有保留任何消息，请调整会话、类型或方向。");
    state.preview = preview;
    $("#preview-messages").textContent = formatNumber(preview.kept_messages);
    $("#preview-conversations").textContent = formatNumber(preview.kept_conversations);
    $("#preview-removed").textContent = formatNumber(preview.removed_messages);
    const ratio = preview.original_messages ? Math.round(preview.kept_messages / preview.original_messages * 100) : 0;
    $("#preview-ratio").textContent = `${ratio}%`;
    goStep(3);
    updateReportSummary();
  } catch (error) {
    showError(error);
  } finally {
    setBusy(false);
  }
}

function selectedSections() {
  return $$("input[name=section]:checked").map((input) => input.value);
}

function updateReportSummary() {
  const sections = selectedSections();
  const container = $("#selected-chapters");
  if (!sections.length) container.replaceChildren(element("span", "is-empty", "尚未选择章节"));
  else container.replaceChildren(...sections.map((section) => element("span", "", SECTION_LABELS[section])));
  $("#summary-privacy").textContent = $("#anonymize").checked ? "匿名化名称" : "保留原名称";
  $("#sections-error").hidden = sections.length > 0;
}

async function generateReport() {
  if (state.busy) return;
  clearError();
  try {
    const sections = selectedSections();
    if (!sections.length) throw new Error("请至少选择一个报告章节。");
    if (!state.preview) throw new Error("筛选已改变，请返回上一步重新确认。");
    const selection = buildSelection();
    const payload = {
      session_id: state.session.session_id,
      selection,
      sections,
      timezone: state.session.timezone,
      title: $("#report-name").value.trim() || "我的微信数据报告",
      top_n: Number($("#top-n").value),
      max_words: Number($("#max-words").value),
      output: $("#output-path").value.trim() || "outputs/report.html",
      anonymize: $("#anonymize").checked,
    };
    setBusy(true);
    $("#report-result").hidden = true;
    const result = await api("/api/report", { json: payload });
    $("#result-path").textContent = `${result.path} · ${formatNumber(result.selection.kept_messages)} 条消息 / ${formatNumber(result.selection.kept_conversations)} 个会话`;
    $("#open-report").href = result.report_url;
    $("#open-reader").href = result.reader_url;
    $("#report-result").hidden = false;
    $("#report-result").scrollIntoView({ behavior: "smooth", block: "center" });
  } catch (error) {
    showError(error);
  } finally {
    setBusy(false);
  }
}

function selectImportMode(mode) {
  state.importMode = mode;
  $$("[data-import-tab]").forEach((button) => button.setAttribute("aria-selected", String(button.dataset.importTab === mode)));
  $("#file-import").hidden = mode !== "file";
  $("#path-import").hidden = mode !== "path";
  clearError();
}

function setFile(file) {
  if (!file) return;
  state.file = file;
  $("#dropzone-title").textContent = file.name;
  const size = file.size >= 1024 * 1024 ? `${(file.size / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(file.size / 1024))} KB`;
  $("#dropzone-subtitle").textContent = `${size} · 点击可重新选择`;
  clearError();
}

async function initialize() {
  const typeContainer = $("#message-type-filters");
  MESSAGE_TYPES.forEach(([value, label]) => {
    const wrapper = element("label");
    const input = element("input");
    input.type = "checkbox";
    input.name = "message-kind";
    input.value = value;
    input.checked = true;
    wrapper.append(input, element("span", "", label));
    typeContainer.append(wrapper);
  });

  $$("[data-import-tab]").forEach((button) => button.addEventListener("click", () => selectImportMode(button.dataset.importTab)));
  $("#scan-button").addEventListener("click", scan);
  $("#path-scan-button").addEventListener("click", scan);
  $("#source-path").addEventListener("keydown", (event) => { if (event.key === "Enter") scan(); });
  $("#demo-button").addEventListener("click", loadDemo);
  $$(".clear-workspace-button").forEach((button) => button.addEventListener("click", clearWorkspace));
  $("#source-file").addEventListener("change", (event) => setFile(event.target.files[0]));
  const dropzone = $("#dropzone");
  ["dragenter", "dragover"].forEach((name) => dropzone.addEventListener(name, (event) => { event.preventDefault(); dropzone.classList.add("is-dragging"); }));
  ["dragleave", "drop"].forEach((name) => dropzone.addEventListener(name, (event) => { event.preventDefault(); dropzone.classList.remove("is-dragging"); }));
  dropzone.addEventListener("drop", (event) => setFile(event.dataTransfer.files[0]));
  dropzone.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); $("#source-file").click(); } });

  ["#conversation-search", "#conversation-kind", "#conversation-sort"].forEach((selector) => $(selector).addEventListener(selector === "#conversation-search" ? "input" : "change", () => { state.page = 1; renderConversations(); }));
  $("#select-visible").addEventListener("click", () => setVisibleSelection(true));
  $("#unselect-visible").addEventListener("click", () => setVisibleSelection(false));
  $("#exclude-marketing").addEventListener("click", () => {
    const suspects = state.session.inventory.filter((row) => row.suspected_marketing);
    suspects.forEach((row) => state.selected.delete(conversationId(row)));
    state.preview = null;
    renderConversations();
    scheduleStateSave();
    toast(`已取消勾选 ${suspects.length} 个疑似营销会话；可随时重新勾选。`);
  });
  $("#page-prev").addEventListener("click", () => { state.page -= 1; renderConversations(); });
  $("#page-next").addEventListener("click", () => { state.page += 1; renderConversations(); });
  $$("input[name=direction], input[name=conversation-kind-filter]").forEach((input) => input.addEventListener("change", () => { state.preview = null; }));
  $("#lens-all").addEventListener("click", () => {
    $$("input[name=direction]").forEach((input) => { input.checked = true; input.dispatchEvent(new Event("change")); });
  });
  $("#lens-self").addEventListener("click", () => {
    $$("input[name=direction]").forEach((input) => { input.checked = input.value === "sent"; input.dispatchEvent(new Event("change")); });
  });
  typeContainer.addEventListener("change", () => { state.preview = null; });
  $("#step-2").addEventListener("change", scheduleStateSave);
  $("#step-3").addEventListener("change", scheduleStateSave);

  $("#to-report-button").addEventListener("click", prepareReport);
  $$("[data-go-step]").forEach((button) => button.addEventListener("click", () => {
    const target = Number(button.dataset.goStep);
    if (target === 3 && !state.preview) prepareReport();
    else goStep(target);
  }));
  $$("input[name=section]").forEach((input) => input.addEventListener("change", updateReportSummary));
  $("#sections-all").addEventListener("click", () => { $$("input[name=section]").forEach((input) => { input.checked = true; }); updateReportSummary(); });
  $("#sections-essential").addEventListener("click", () => { const keep = new Set(["cover", "highlights", "overview", "method"]); $$("input[name=section]").forEach((input) => { input.checked = keep.has(input.value); }); updateReportSummary(); });
  $("#anonymize").addEventListener("change", updateReportSummary);
  $("#generate-button").addEventListener("click", generateReport);
  $("#regenerate-button").addEventListener("click", () => { $("#report-result").hidden = true; $("#report-name").focus(); });
  updateReportSummary();
  await restoreWorkspace();
}

void initialize();
