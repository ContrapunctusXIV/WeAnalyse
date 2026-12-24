"use strict";

(() => {
  const byId = (id) => document.getElementById(id);
  const conversationList = byId("conversation-list");
  const conversationStatus = byId("conversation-status");
  const moreConversations = byId("more-conversations");
  const messageList = byId("message-list");
  const messageNotice = byId("message-notice");
  const messagesScroll = byId("messages-scroll");
  const loadEarlier = byId("load-earlier");
  const messageSearch = byId("message-search");
  const searchScope = byId("search-scope");
  const clearFilters = byId("clear-filters");
  const conversationKinds = Object.freeze({ friend: "好友", group: "群聊", official: "公众号", unknown: "未知" });
  const messageKinds = Object.freeze({
    text: "文字", image: "图片", voice: "语音", video: "视频", sticker: "表情", link: "链接",
    location: "位置", card: "名片", call: "通话", file: "文件", transfer: "转账", redpacket: "红包",
    quote: "引用", applet: "小程序", system: "系统", other: "其他",
  });
  const sortColumns = new Set(["id", "timestamp", "local_time", "conversation", "sender", "kind"]);
  const deepLinkKeys = Object.freeze({
    conversation_ref__exact: "conversation_ref",
    conversation__exact: "conversation",
    text__contains: "q",
    sender__exact: "sender",
    kind__exact: "kind",
    kind__not: "kind_not",
    direction__exact: "direction",
    timestamp__gte: "timestamp_gte",
    timestamp__lte: "timestamp_lte",
  });

  function makeElement(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function readDeepLink() {
    const params = new URLSearchParams(window.location.search);
    const filters = {};
    for (const [key, target] of Object.entries(deepLinkKeys)) {
      if (params.has(key)) filters[target] = params.get(key) || "";
    }
    let sort = "timestamp";
    let direction = "DESC";
    if (sortColumns.has(params.get("_sort_desc"))) {
      sort = params.get("_sort_desc");
    } else if (sortColumns.has(params.get("_sort"))) {
      sort = params.get("_sort");
      direction = "ASC";
    }
    const hasDeepState = Object.values(filters).some((value) => value !== "") || params.has("_sort") || params.has("_sort_desc");
    const globalInitial = !filters.conversation_ref && !filters.conversation && Boolean(
      filters.q || filters.sender || filters.kind || filters.kind_not || filters.direction
      || filters.timestamp_gte || filters.timestamp_lte,
    );
    return { filters, sort, direction, hasDeepState, globalInitial };
  }

  const deepLink = readDeepLink();
  const state = {
    conversations: [],
    conversationQuery: "",
    conversationsHaveMore: false,
    nextConversationOffset: null,
    selectedRef: deepLink.filters.conversation_ref || null,
    selectedSnapshot: null,
    filters: deepLink.filters,
    sort: deepLink.sort,
    direction: deepLink.direction,
    messages: [],
    hasEarlier: false,
    nextBeforeId: null,
    messageRequest: 0,
    conversationRequest: 0,
    loadingMessages: false,
  };

  function currentConversation() {
    return state.conversations.find((item) => item.conversation_ref === state.selectedRef) || state.selectedSnapshot;
  }

  function isGlobalSearch() {
    return !state.filters.conversation_ref && !state.filters.conversation;
  }

  function avatarText(name) {
    return Array.from(String(name || "?").trim())[0] || "?";
  }

  function localParts(value) {
    const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})/.exec(String(value || ""));
    if (!match) return { date: "未知日期", shortDate: "未知", time: "时间未知", dateTime: "" };
    return {
      date: `${match[1]}-${match[2]}-${match[3]}`,
      shortDate: `${match[2]}-${match[3]}`,
      time: match[4],
      dateTime: String(value),
    };
  }

  async function requestJson(path, params) {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== null && value !== "") query.set(key, String(value));
    }
    const response = await fetch(`${path}?${query.toString()}`, {
      headers: { Accept: "application/json" }, credentials: "same-origin", cache: "no-store",
    });
    let payload;
    try {
      payload = await response.json();
    } catch (_error) {
      throw new Error(`阅读器返回了无效响应（HTTP ${response.status}）。`);
    }
    if (!response.ok) throw new Error(payload.error || `请求失败（HTTP ${response.status}）。`);
    return payload;
  }

  function updateUrl() {
    const params = new URLSearchParams();
    for (const [key, target] of Object.entries(deepLinkKeys)) {
      const value = state.filters[target];
      if (value !== undefined && value !== "") params.set(key, value);
    }
    if (state.direction === "ASC") params.set("_sort", state.sort);
    else if (state.sort !== "timestamp" || deepLink.hasDeepState) params.set("_sort_desc", state.sort);
    const suffix = params.toString();
    window.history.replaceState(null, "", `${window.location.pathname}${suffix ? `?${suffix}` : ""}${window.location.hash}`);
  }

  function renderConversations() {
    conversationList.textContent = "";
    for (const conversation of state.conversations) {
      const item = makeElement("li");
      const button = makeElement("button", "conversation-button");
      const selected = conversation.conversation_ref === state.selectedRef;
      button.type = "button";
      button.dataset.conversationRef = conversation.conversation_ref;
      button.setAttribute("aria-current", selected ? "true" : "false");
      const name = conversation.conversation || "未命名会话";
      const kindLabel = conversationKinds[conversation.conversation_kind] || "未知";
      const date = localParts(conversation.latest_local_time).shortDate;
      button.setAttribute(
        "aria-label", `${name}，${kindLabel}，${conversation.message_count} 条消息，最近日期 ${date}`,
      );
      const avatar = makeElement("span", "avatar", avatarText(name));
      avatar.dataset.kind = conversation.conversation_kind;
      avatar.setAttribute("aria-hidden", "true");
      const main = makeElement("span", "conversation-main");
      const nameRow = makeElement("span", "conversation-name-row");
      nameRow.append(
        makeElement("span", "conversation-name", name),
        makeElement("span", "conversation-kind", kindLabel),
      );
      main.append(nameRow, makeElement("span", "conversation-meta", `${conversation.message_count} 条消息`));
      button.append(avatar, main, makeElement("span", "conversation-date", date));
      button.addEventListener("click", () => selectConversation(conversation.conversation_ref));
      item.append(button);
      conversationList.append(item);
    }
    moreConversations.hidden = !state.conversationsHaveMore;
  }

  async function loadConversations(append = false) {
    const request = ++state.conversationRequest;
    moreConversations.disabled = true;
    if (!append) conversationStatus.textContent = "正在加载会话…";
    const offset = append ? (state.nextConversationOffset || 0) : 0;
    try {
      const payload = await requestJson("/reader-api/conversations", {
        q: state.conversationQuery, limit: 100, offset,
      });
      if (request !== state.conversationRequest) return;
      state.conversations = append ? state.conversations.concat(payload.conversations) : payload.conversations;
      state.conversationsHaveMore = Boolean(payload.has_more);
      state.nextConversationOffset = payload.next_offset;
      conversationStatus.textContent = state.conversations.length ? "" : (state.conversationQuery ? "没有匹配的会话。" : "归档中没有会话。");
      if (!state.selectedRef && state.filters.conversation) {
        const match = state.conversations.find((item) => item.conversation === state.filters.conversation);
        if (match) state.selectedRef = match.conversation_ref;
      }
      if (state.selectedRef) {
        const selected = state.conversations.find((item) => item.conversation_ref === state.selectedRef);
        if (selected) state.selectedSnapshot = selected;
      }
      renderConversations();
      updateHeader();
    } catch (error) {
      if (request !== state.conversationRequest) return;
      conversationStatus.textContent = `会话加载失败：${error.message}`;
      if (!append) {
        state.conversations = [];
        state.conversationsHaveMore = false;
        renderConversations();
      }
    } finally {
      if (request === state.conversationRequest) moreConversations.disabled = false;
    }
  }

  function updateHeader() {
    const global = isGlobalSearch();
    const conversation = currentConversation();
    const avatar = byId("chat-avatar");
    if (global) {
      byId("chat-title").textContent = "全部会话";
      avatar.textContent = "全";
      avatar.dataset.kind = "unknown";
    } else {
      const name = conversation ? conversation.conversation : (state.filters.conversation || "当前会话");
      byId("chat-title").textContent = name;
      avatar.textContent = avatarText(name);
      avatar.dataset.kind = conversation ? conversation.conversation_kind : "unknown";
    }
    if (state.loadingMessages && !state.messages.length) {
      byId("chat-subtitle").textContent = "正在读取最近消息…";
    } else if (!global && conversation) {
      const kindLabel = conversationKinds[conversation.conversation_kind] || "未知";
      byId("chat-subtitle").textContent = `${kindLabel} · ${conversation.message_count || state.messages.length} 条消息`;
    } else {
      byId("chat-subtitle").textContent = `已加载 ${state.messages.length} 条${state.hasEarlier ? " · 还有更多" : ""}`;
    }
    searchScope.value = global ? "global" : "current";
    searchScope.querySelector('option[value="current"]').disabled = !state.selectedRef && !state.filters.conversation;
  }

  function renderFilters() {
    const container = byId("active-filters");
    container.textContent = "";
    const chips = [];
    if (state.filters.q) chips.push(`正文：${state.filters.q}`);
    if (state.filters.conversation) chips.push(`会话：${state.filters.conversation}`);
    if (state.filters.sender) chips.push(`发送者：${state.filters.sender}`);
    if (state.filters.kind) chips.push(`类型：${messageKinds[state.filters.kind] || state.filters.kind}`);
    if (state.filters.kind_not) chips.push(`排除类型：${messageKinds[state.filters.kind_not] || state.filters.kind_not}`);
    if (state.filters.direction) {
      const directions = { sent: "本人发出", received: "收到", unknown: "方向未知" };
      chips.push(`方向：${directions[state.filters.direction] || state.filters.direction}`);
    }
    if (state.filters.timestamp_gte) chips.push(`时间 ≥ ${state.filters.timestamp_gte}`);
    if (state.filters.timestamp_lte) chips.push(`时间 ≤ ${state.filters.timestamp_lte}`);
    for (const text of chips) container.append(makeElement("span", "filter-chip", text));
    clearFilters.hidden = chips.length === 0;
  }

  function setNotice(title, detail = "", options = {}) {
    messageNotice.textContent = "";
    if (!title) return;
    if (options.loading) messageNotice.append(makeElement("span", "loading-indicator"));
    else if (options.empty) messageNotice.append(makeElement("span", "empty-symbol", "◇"));
    messageNotice.append(makeElement("p", "notice-title", title));
    if (detail) messageNotice.append(makeElement("p", "", detail));
    if (options.retry) {
      const retry = makeElement("button", "secondary-button error-button", "重试");
      retry.type = "button";
      retry.addEventListener("click", options.retry);
      messageNotice.append(retry);
    }
    if (options.error) messageNotice.setAttribute("role", "alert");
    else messageNotice.setAttribute("role", "status");
  }

  function appendDateSeparator(date) {
    const item = makeElement("li", "date-separator");
    item.setAttribute("aria-label", `日期 ${date}`);
    item.append(makeElement("span", "", date));
    messageList.append(item);
  }

  function appendMessage(message) {
    if (message.kind === "system") {
      const system = makeElement("li", "system-message");
      const text = makeElement("p", "message-text");
      text.append(makeElement("span", "kind-tag", "系统"), document.createTextNode(message.text || "（无文本摘要）"));
      system.append(text);
      messageList.append(system);
      return;
    }
    const direction = message.direction === "sent" ? "sent" : (message.direction === "received" ? "received" : "unknown");
    const item = makeElement("li", `message-item ${direction}`);
    const global = isGlobalSearch();
    const showSender = message.conversation_kind === "group";
    if (showSender || global) {
      const context = makeElement("div", "message-context");
      if (showSender) context.append(makeElement("span", "message-sender", message.sender || "未知发送者"));
      if (global) context.append(makeElement("span", "message-conversation", message.conversation || "未命名会话"));
      item.append(context);
    }
    const bubble = makeElement("div", "message-bubble");
    bubble.append(makeElement("p", "message-text", message.text || "（空消息）"));
    const footer = makeElement("div", "message-footer");
    if (message.kind !== "text") footer.append(makeElement("span", "kind-tag", messageKinds[message.kind] || "其他"));
    const parts = localParts(message.local_time);
    const time = makeElement("time", "message-time", parts.time);
    if (parts.dateTime) time.dateTime = parts.dateTime;
    footer.append(time);
    bubble.append(footer);
    item.append(bubble);
    messageList.append(item);
  }

  function renderMessages(preserveScroll) {
    const previousHeight = messagesScroll.scrollHeight;
    const previousTop = messagesScroll.scrollTop;
    messageList.textContent = "";
    const chronological = state.sort === "timestamp" || state.sort === "local_time";
    const visible = chronological && state.direction === "DESC"
      ? state.messages.slice().reverse() : state.messages.slice();
    let previousDate = null;
    for (const message of visible) {
      const date = localParts(message.local_time).date;
      if (date !== previousDate) {
        appendDateSeparator(date);
        previousDate = date;
      }
      appendMessage(message);
    }
    loadEarlier.hidden = !state.hasEarlier;
    loadEarlier.textContent = state.direction === "ASC" ? "加载更多" : "加载更早";
    window.requestAnimationFrame(() => {
      if (!preserveScroll) messagesScroll.scrollTop = state.direction === "DESC" ? messagesScroll.scrollHeight : 0;
      else if (state.direction === "DESC") messagesScroll.scrollTop = previousTop + messagesScroll.scrollHeight - previousHeight;
      else messagesScroll.scrollTop = previousTop;
    });
  }

  function messageParams(append) {
    const params = { limit: 50 };
    for (const key of Object.values(deepLinkKeys)) {
      if (state.filters[key] !== undefined && state.filters[key] !== "") params[key] = state.filters[key];
    }
    if (state.direction === "ASC") params._sort = state.sort;
    else params._sort_desc = state.sort;
    if (append && state.nextBeforeId) params.before_id = state.nextBeforeId;
    return params;
  }

  async function loadMessages(append = false) {
    const request = ++state.messageRequest;
    state.loadingMessages = true;
    messagesScroll.setAttribute("aria-busy", "true");
    loadEarlier.disabled = true;
    if (!append) {
      state.messages = [];
      state.hasEarlier = false;
      state.nextBeforeId = null;
      messageList.textContent = "";
      loadEarlier.hidden = true;
      setNotice("正在加载最近消息…", "", { loading: true });
    } else {
      loadEarlier.textContent = "正在加载…";
      setNotice("");
    }
    updateHeader();
    try {
      const payload = await requestJson("/reader-api/messages", messageParams(append));
      if (request !== state.messageRequest) return;
      state.direction = payload.direction;
      state.sort = payload.sort;
      if (append) {
        state.messages = state.messages.concat(payload.messages);
      } else {
        state.messages = payload.messages;
      }
      state.hasEarlier = Boolean(payload.has_more);
      state.nextBeforeId = payload.next_before_id;
      if (!state.selectedSnapshot && state.selectedRef) {
        const match = state.messages.find((item) => item.conversation_ref === state.selectedRef);
        if (match) state.selectedSnapshot = match;
      }
      setNotice("");
      if (!state.messages.length) {
        setNotice(state.filters.q ? "没有找到匹配消息" : "这里还没有消息",
          state.filters.q ? "可以尝试更短的关键词，或切换到全部会话。" : "当前筛选条件下没有可显示的记录。",
          { empty: true });
      }
      renderMessages(append);
    } catch (error) {
      if (request !== state.messageRequest) return;
      setNotice("消息加载失败", error.message, { error: true, retry: () => loadMessages(append) });
      if (!append) {
        state.messages = [];
        state.hasEarlier = false;
        messageList.textContent = "";
        loadEarlier.hidden = true;
      }
    } finally {
      if (request === state.messageRequest) {
        state.loadingMessages = false;
        messagesScroll.setAttribute("aria-busy", "false");
        loadEarlier.disabled = false;
        loadEarlier.textContent = state.direction === "ASC" ? "加载更多" : "加载更早";
        updateHeader();
      }
    }
  }

  function selectConversation(ref) {
    const conversation = state.conversations.find((item) => item.conversation_ref === ref);
    if (!conversation) return;
    state.selectedRef = ref;
    state.selectedSnapshot = conversation;
    state.filters.conversation_ref = ref;
    delete state.filters.conversation;
    searchScope.value = "current";
    updateUrl();
    renderConversations();
    renderFilters();
    updateHeader();
    document.body.classList.add("chat-open");
    void loadMessages(false);
    if (window.matchMedia("(max-width: 760px)").matches) byId("chat-title").focus();
  }

  function applySearchScope() {
    if (searchScope.value === "current" && (state.selectedRef || state.filters.conversation)) {
      if (state.selectedRef) {
        state.filters.conversation_ref = state.selectedRef;
        delete state.filters.conversation;
      }
    } else {
      delete state.filters.conversation_ref;
      delete state.filters.conversation;
    }
  }

  byId("message-search-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const query = messageSearch.value;
    if (query) state.filters.q = query;
    else delete state.filters.q;
    applySearchScope();
    updateUrl();
    renderFilters();
    updateHeader();
    void loadMessages(false);
  });

  searchScope.addEventListener("change", () => {
    applySearchScope();
    updateUrl();
    renderFilters();
    updateHeader();
    void loadMessages(false);
  });

  clearFilters.addEventListener("click", () => {
    for (const key of [
      "q", "conversation", "sender", "kind", "kind_not", "direction", "timestamp_gte", "timestamp_lte",
    ]) delete state.filters[key];
    messageSearch.value = "";
    if (state.selectedRef) {
      state.filters.conversation_ref = state.selectedRef;
      searchScope.value = "current";
    } else {
      delete state.filters.conversation_ref;
      searchScope.value = "global";
    }
    updateUrl();
    renderFilters();
    updateHeader();
    void loadMessages(false);
  });

  let conversationTimer;
  byId("conversation-search").addEventListener("input", (event) => {
    window.clearTimeout(conversationTimer);
    conversationTimer = window.setTimeout(() => {
      state.conversationQuery = event.target.value;
      void loadConversations(false);
    }, 220);
  });

  moreConversations.addEventListener("click", () => void loadConversations(true));
  loadEarlier.addEventListener("click", () => void loadMessages(true));
  byId("back-to-conversations").addEventListener("click", () => {
    document.body.classList.remove("chat-open");
    const buttons = Array.from(conversationList.querySelectorAll("button"));
    const selected = buttons.find((button) => button.dataset.conversationRef === state.selectedRef);
    (selected || byId("conversation-search")).focus();
  });

  async function initialize() {
    messageSearch.value = state.filters.q || "";
    searchScope.value = isGlobalSearch() ? "global" : "current";
    if (deepLink.hasDeepState) document.body.classList.add("chat-open");
    renderFilters();
    updateHeader();
    await loadConversations(false);
    if (!state.selectedRef && !deepLink.globalInitial && state.conversations.length) {
      state.selectedRef = state.conversations[0].conversation_ref;
      state.selectedSnapshot = state.conversations[0];
      state.filters.conversation_ref = state.selectedRef;
    }
    searchScope.value = isGlobalSearch() ? "global" : "current";
    renderConversations();
    renderFilters();
    updateHeader();
    await loadMessages(false);
  }

  void initialize();
})();
