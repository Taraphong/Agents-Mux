// @ts-nocheck
// Sidebar controls, chat session reset, view/settings navigation and listeners.
export function installNavigation(dependencies) {
  const {
    $,
    t,
    state,
    messages,
    isWorkMode,
    getConversationTitle,
    getTemporaryChat,
    loadHistoryList,
    updateGeminiToolsVisibility,
    openSettingsView,
    startConnectorsView,
    stopConnectorsView,
    startScheduleView,
    stopScheduleView,
    loadMemoryView,
    loadUsageView,
    startLogsView,
    stopLogsView,
    updateLogsScrollPosition,
    loadServerStatus,
    loadUpdatePanel,
    loadVisibleModels,
    clearPendingSkill,
    renderMessages,
    forgetOpenConversation,
    clearConversationTitle,
    setConversationId,
    setConversationCreatedAt,
    setConversationHandoffId,
    setPersistedMessageCount,
    clearFailedSend,
    setTemporaryChat,
    setEmptyConversationMode,
    nextChatSessionToken,
    bumpHistoryLoadToken,
    setChatBusy,
    setChatBusyOwner,
    resetActiveTurn,
    discardTaskQueue,
    removeTypingIndicator,
    updateSendState,
    resetContext,
    refreshContext,
  } = dependencies;
function activeView() {
  return (
    document.querySelector("nav button.active")?.dataset.view || "chat"
  );
}
function updatePageTitle() {
  const view = activeView();
  // The chat and work modes share the chat view, so both name the conversation;
  // only their fallback title differs.
  const chatTitle = t(isWorkMode() ? "chat.titleAgent" : "chat.title");
  $("page-title").textContent =
    view === "chat"
      ? getConversationTitle() || chatTitle
      : t(`page.${view}`);
}
function applyHistoryHeading() {
  const historyTitle = document.querySelector(".history-title");
  if (historyTitle) {
    historyTitle.textContent = t(
      state.historyViewKind === "agent" ? "sidebar.agentHistory" : "sidebar.history",
    );
  }
}
function updateHistoryFilter() {
  document.querySelectorAll("[data-history-kind]").forEach((button) => {
    button.setAttribute(
      "aria-pressed",
      String(button.dataset.historyKind === state.historyViewKind),
    );
  });
}
function updateModeSwitch() {
  const switcher = $("chat-mode-switch");
  if (!switcher) return;
  const view = activeView();
  // The mode belongs to a conversation: the switch is offered on a fresh chat
  // and goes away once the conversation starts, so a turn cannot change modes
  // halfway through.
  switcher.hidden = view !== "chat" || messages.length > 0;
  document.querySelectorAll("[data-chat-mode]").forEach((button) => {
    button.setAttribute(
      "aria-pressed",
      String(button.dataset.chatMode === state.pageMode),
    );
  });
  // Tool-only controls would look usable here, but the server ignores tools in
  // chat mode, so only the work side shows them.
  $("chat-command-mode").hidden = !isWorkMode();
  updateGeminiToolsVisibility();
}
function applyPageMode(mode, { reloadHistory } = {}) {
  const next = mode === "agent" ? "agent" : "chat";
  const changed = next !== state.pageMode;
  state.pageMode = next;
  // The sidebar follows the mode unless the user browses the other list on
  // purpose; a new or opened conversation starts from its own mode's list.
  state.historyViewKind = state.pageMode;
  updateModeSwitch();
  updatePageTitle();
  updateHistoryFilter();
  applyHistoryHeading();
  // The sidebar lists one mode's conversations, so a mode change reloads it;
  // callers that re-render the list themselves pass false.
  if (reloadHistory ?? changed) loadHistoryList();
}
function updateTemporaryIndicator() {
  const button = $("temporary-chat");
  const label = t(getTemporaryChat() ? "chat.tempStop" : "chat.tempStart");
  button.setAttribute("aria-pressed", String(getTemporaryChat()));
  button.title = label;
  button.setAttribute("aria-label", label);
  // The shortcut is only an entry point: the other views never show it, and
  // it goes away once the conversation has its first message.
  const view = activeView();
  button.hidden = view !== "chat" || messages.length > 0;
  updateModeSwitch();
}
function invalidateChatSession() {
  nextChatSessionToken();
  bumpHistoryLoadToken();
  clearFailedSend();
  setChatBusy(false);
  setChatBusyOwner(0);
  // The turn belonged to the conversation that is being left: a late result
  // must not be able to cancel it or draw its stop divider in the new one.
  resetActiveTurn();
  // The tasks stay saved for the conversation being left; only this page's
  // copy goes away.
  discardTaskQueue();
  removeTypingIndicator();
  updateSendState();
}
function openChatSurface() {
  // The chat surface lives under the chat nav button; both modes render into
  // that one view, so a loaded conversation never needs a page navigation.
  document.querySelector('[data-view="chat"]')?.click();
}
function startNewChat(mode = "new", temporary = false) {
  invalidateChatSession();
  forgetOpenConversation();
  setConversationId(null);
  setConversationCreatedAt(null);
  setConversationHandoffId("");
  clearConversationTitle();
  setPersistedMessageCount(0);
  clearFailedSend();
  setTemporaryChat(temporary);
  resetContext();
  messages.splice(0, messages.length);
  setEmptyConversationMode(mode);
  // Every fresh chat starts safe in plain chat mode and offers the switch
  // again; the mode is only locked once the conversation has its first turn.
  applyPageMode("chat");
  clearPendingSkill();
  updateTemporaryIndicator();
  renderMessages();
  refreshContext();
  openChatSurface();
  closeSidebar();
  $("input").focus();
}
function closeSidebar() {
  document.querySelector("aside").classList.remove("open");
  $("sidebar-backdrop").classList.remove("open");
  $("mobile-menu-toggle").setAttribute("aria-expanded", "false");
}
$("mobile-menu-toggle").addEventListener("click", () => {
  const open = document.querySelector("aside").classList.toggle("open");
  $("sidebar-backdrop").classList.toggle("open", open);
  $("mobile-menu-toggle").setAttribute("aria-expanded", String(open));
});
$("sidebar-backdrop").addEventListener("click", closeSidebar);
// Laptop-width sidebar toggle. The mobile menu button keeps handling narrow
// screens, so this state only applies above 700px.
const SIDEBAR_STORAGE_KEY = "ai-control-center-sidebar-collapsed";
const appRoot = document.querySelector(".app");
let sidebarCollapsed = localStorage.getItem(SIDEBAR_STORAGE_KEY) === "1";
function applySidebarCollapsed(collapsed) {
  appRoot.classList.toggle("sidebar-collapsed", collapsed);
  const button = $("sidebar-toggle");
  button.setAttribute("aria-expanded", String(!collapsed));
  button.textContent = collapsed ? "▤" : "◧";
  // The label follows the action: the button collapses the bar when it is
  // open and expands it from the rail. Keeping the data-i18n attributes in
  // sync lets a language switch translate the current wording.
  const labelKey = collapsed ? "sidebar.expand" : "sidebar.collapse";
  button.dataset.i18nTitle = labelKey;
  button.dataset.i18nAriaLabel = labelKey;
  button.title = t(labelKey);
  button.setAttribute("aria-label", t(labelKey));
}
applySidebarCollapsed(sidebarCollapsed);
$("sidebar-toggle").addEventListener("click", () => {
  sidebarCollapsed = !appRoot.classList.contains("sidebar-collapsed");
  localStorage.setItem(SIDEBAR_STORAGE_KEY, sidebarCollapsed ? "1" : "0");
  applySidebarCollapsed(sidebarCollapsed);
});
// Wide screens can also drag the sidebar edge to pick a width between the
// minimum and the space the content pane needs. The value is remembered per
// browser, like the collapsed state, and the handle is hidden on phones.
const SIDEBAR_WIDTH_STORAGE_KEY = "ai-control-center-sidebar-width";
const SIDEBAR_MIN_WIDTH = 200;
const SIDEBAR_MAX_WIDTH = 520;
const SIDEBAR_DEFAULT_WIDTH = 272;
const sidebarResizer = $("sidebar-resizer");
let sidebarWidth = SIDEBAR_DEFAULT_WIDTH;
function sidebarMaxWidth() {
  // Never let the sidebar eat the content pane: leave room for the chat
  // composer even on a small laptop.
  return Math.max(
    SIDEBAR_MIN_WIDTH,
    Math.min(SIDEBAR_MAX_WIDTH, window.innerWidth - 420),
  );
}
function clampSidebarWidth(width) {
  const value = Number(width);
  if (!Number.isFinite(value)) return SIDEBAR_DEFAULT_WIDTH;
  return Math.round(
    Math.min(Math.max(value, SIDEBAR_MIN_WIDTH), sidebarMaxWidth()),
  );
}
function applySidebarWidth(width, persist = false) {
  sidebarWidth = clampSidebarWidth(width);
  appRoot.style.setProperty("--sidebar-width", `${sidebarWidth}px`);
  if (sidebarResizer) {
    sidebarResizer.setAttribute("aria-valuenow", String(sidebarWidth));
    sidebarResizer.setAttribute("aria-valuemax", String(sidebarMaxWidth()));
  }
  if (persist) {
    localStorage.setItem(SIDEBAR_WIDTH_STORAGE_KEY, String(sidebarWidth));
  }
  return sidebarWidth;
}
applySidebarWidth(
  localStorage.getItem(SIDEBAR_WIDTH_STORAGE_KEY) ?? SIDEBAR_DEFAULT_WIDTH,
);
if (sidebarResizer) {
  let sidebarDrag = null;
  sidebarResizer.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    // The handle is hidden while the icon rail is active; ignore synthetic
    // events that would otherwise resize the hidden sidebar.
    if (appRoot.classList.contains("sidebar-collapsed")) return;
    sidebarDrag = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startWidth: sidebarWidth,
    };
    appRoot.classList.add("sidebar-resizing");
    document.body.classList.add("sidebar-resizing");
    try {
      sidebarResizer.setPointerCapture(event.pointerId);
    } catch {
      // Synthetic pointers and older engines cannot capture; the handle still
      // receives the moves while the pointer stays over it.
    }
    event.preventDefault();
  });
  sidebarResizer.addEventListener("pointermove", (event) => {
    if (!sidebarDrag || event.pointerId !== sidebarDrag.pointerId) return;
    applySidebarWidth(
      sidebarDrag.startWidth + (event.clientX - sidebarDrag.startX),
    );
  });
  function finishSidebarDrag(event) {
    if (!sidebarDrag || event.pointerId !== sidebarDrag.pointerId) return;
    sidebarDrag = null;
    appRoot.classList.remove("sidebar-resizing");
    document.body.classList.remove("sidebar-resizing");
    if (sidebarResizer.hasPointerCapture?.(event.pointerId)) {
      sidebarResizer.releasePointerCapture(event.pointerId);
    }
    applySidebarWidth(sidebarWidth, true);
  }
  sidebarResizer.addEventListener("pointerup", finishSidebarDrag);
  sidebarResizer.addEventListener("pointercancel", finishSidebarDrag);
  sidebarResizer.addEventListener("dblclick", () => {
    applySidebarWidth(SIDEBAR_DEFAULT_WIDTH, true);
  });
  sidebarResizer.addEventListener("keydown", (event) => {
    const step = event.shiftKey ? 48 : 16;
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      applySidebarWidth(
        sidebarWidth + (event.key === "ArrowRight" ? step : -step),
        true,
      );
    } else if (event.key === "Home") {
      event.preventDefault();
      applySidebarWidth(SIDEBAR_DEFAULT_WIDTH, true);
    } else if (event.key === "End") {
      event.preventDefault();
      applySidebarWidth(sidebarMaxWidth(), true);
    }
  });
}
window.addEventListener("resize", () => {
  // The mobile drawer ignores the grid width; keep the stored value intact.
  if (window.innerWidth <= 700) return;
  applySidebarWidth(sidebarWidth);
});
document.querySelectorAll("nav button").forEach((button) =>
  button.addEventListener("click", () => {
    const view = button.dataset.view;
    // The chat surface is the only conversation view; both modes render into
    // it under the chat view id.
    const surface = view;
    document.querySelectorAll("nav button").forEach((b) => b.classList.remove("active"));
    button.classList.add("active");
    // Starting a temporary chat only applies to the chat surface.
    updateTemporaryIndicator();
    document
      .querySelectorAll(".view")
      .forEach((v) => v.classList.remove("active"));
    $(`${surface}-view`).classList.add("active");
    updatePageTitle();
    if (button.dataset.view === "settings") {
      // The form is about to reload with fresh values, so the notice that
      // settings changed elsewhere is no longer useful here.
      openSettingsView();
    }
    if (button.dataset.view === "connectors") {
      startConnectorsView();
    } else {
      stopConnectorsView();
    }
    if (button.dataset.view === "schedule") {
      startScheduleView();
    } else {
      stopScheduleView();
    }
    if (button.dataset.view === "memory") loadMemoryView();
    // The dashboard reads the ledger on every visit so the totals are current
    // after a chat turn or a scheduled job.
    if (button.dataset.view === "usage") loadUsageView();
    if (button.dataset.view === "logs") {
      startLogsView();
    } else {
      stopLogsView();
    }
    updateLogsScrollPosition();
    closeSidebar();
  }),
);
const SETTINGS_SECTIONS = [
  "connection",
  "appearance",
  "models",
  "agent",
  "response",
  "integrations",
  "memory",
  "security",
  "update",
  "server",
  "network",
];
let activeSettingsSection = SETTINGS_SECTIONS[0];
function activateSettingsSection(section) {
  activeSettingsSection = SETTINGS_SECTIONS.includes(section)
    ? section
    : SETTINGS_SECTIONS[0];
  document.querySelectorAll("[data-settings-section]").forEach((button) => {
    const active = button.dataset.settingsSection === activeSettingsSection;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll("[data-settings-panel]").forEach((panel) => {
    panel.classList.toggle(
      "active",
      panel.dataset.settingsPanel === activeSettingsSection,
    );
  });
  // The footer Save settings button does not apply the network mode, so the
  // Web & HTTPS panel points at its own Save mode button instead.
  const footerHint = document.querySelector(".settings-footer-hint");
  if (footerHint) {
    footerHint.dataset.i18n =
      activeSettingsSection === "network"
        ? "network.saveScopeHint"
        : "settings.saveScopeHint";
    footerHint.textContent = t(footerHint.dataset.i18n);
  }
  $("settings-view").scrollTop = 0;
}
document.querySelectorAll("[data-settings-section]").forEach((button) => {
  button.addEventListener("click", () => {
    activateSettingsSection(button.dataset.settingsSection);
    // The network panel reports live server/TLS state too; loading it keeps
    // the unsaved radio selection because renderNetworkState only reselects
    // when nothing is checked.
    if (["server", "network"].includes(button.dataset.settingsSection)) {
      loadServerStatus();
    }
    // Opening the panel refreshes the check result the idle watcher recorded,
    // and the releases/branches list when it is old enough to fetch again.
    if (button.dataset.settingsSection === "update") {
      loadUpdatePanel();
    }
    // The model panel reads the provider list, so it loads when opened.
    if (button.dataset.settingsSection === "models") {
      loadVisibleModels();
    }
  });
});
$("new-chat").addEventListener("click", () => startNewChat("new"));
// The history filter only changes which conversations the sidebar lists; the
// open conversation and its locked mode stay untouched.
document.querySelectorAll("[data-history-kind]").forEach((button) =>
  button.addEventListener("click", () => {
    const kind = button.dataset.historyKind === "agent" ? "agent" : "chat";
    if (kind === state.historyViewKind) return;
    state.historyViewKind = kind;
    updateHistoryFilter();
    applyHistoryHeading();
    loadHistoryList();
  }),
);
document.querySelectorAll("[data-chat-mode]").forEach((button) =>
  button.addEventListener("click", () => {
    // The switch only exists on a fresh chat; a started conversation keeps the
    // mode it was created with and reaches work mode through the offer card.
    if (messages.length) return;
    applyPageMode(button.dataset.chatMode);
    $("input").focus();
  }),
);
$("temporary-chat").addEventListener("click", () =>
  // Clicking the active icon leaves the mode and starts a saved chat.
  startNewChat("new", !getTemporaryChat()),
);
  return {
    activeView,
    updatePageTitle,
    applyHistoryHeading,
    updateHistoryFilter,
    updateModeSwitch,
    applyPageMode,
    updateTemporaryIndicator,
    invalidateChatSession,
    openChatSurface,
    startNewChat,
    closeSidebar,
    activateSettingsSection,
    getActiveSettingsSection: () => activeSettingsSection,
  };
}
