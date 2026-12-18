// The version query only makes the URL distinct from the copies browsers
// cached before nested assets revalidated; the server keeps these no-cache
// because the value is not the file's mtime.
import { I18N, currentLanguage, setCurrentLanguage, t } from "./modules/i18n.js?v=1";
import { installLanguageAwareFetch } from "./modules/api.js?v=1";
import { attachmentExtension, attachmentKind, attachmentSize } from "./modules/chat.js?v=1";
import { forgetActiveTurn, normalizeActiveTurns, rememberActiveTurn, resumeCandidate } from "./modules/active-turn.js?v=1";
import { createHistoryTitleActions, historyMessagePayload, isAutomaticUserPrompt, isSavedAnswer, normalizeConversationTitle, workHandoffPayload } from "./modules/history.js?v=1";
import { WORK_OFFER_SECONDS, createWorkOffer, forgetOfferAnswered, rememberOfferAnswered, wasOfferAnswered } from "./modules/work-offer.js?v=1";
import { connectorCardState } from "./modules/connector-card.js?v=1";
import { isConversationalLiveModel, liveModelChoices, resolveSettingsProvider, resolveSettingsBaseUrl } from "./modules/settings.js?v=1";
import { scheduleRetryText, schedulesSignature } from "./modules/schedules.js?v=1";
import { createViewRefresh } from "./modules/view-refresh.js?v=1";
import { createLiveUpdates } from "./modules/live.js?v=1";
import { liveTransition, pendingApprovalPrompt, pendingApprovals, runningTurnFor } from "./modules/live-state.js?v=1";
import { TASK_QUEUE_LIMIT, createTaskQueue } from "./modules/task-queue.js?v=2";
import {
  HISTORY_SEEN_KEY,
  markSeen,
  parseSeen,
  seedSeen,
  unreadIds,
} from "./modules/history-seen.js?v=1";
import { agentStepKey, agentStepRow, formatAgentStepSeconds, renderMessageSteps, stepOutputText, stepsCopyText, stepsFromPayload, stepsFromProgress, toolLabel } from "./modules/agent-steps.js?v=1";

// The chat surface runs in one of two modes: chat only talks and attaches
// files, while work runs the full agent loop with tool progress and approvals.
// A fresh conversation chooses its mode; once the conversation starts, the
// mode is locked for that history record.
let pageMode = "chat";
// The sidebar can browse the other mode's conversations without touching the
// open conversation; the mode stays locked to what is on screen.
let historyViewKind = pageMode;
const isWorkMode = () => pageMode === "agent";
function historyKind() {
  return isWorkMode() ? "agent" : "chat";
}

const $ = (id) => document.getElementById(id);
installLanguageAwareFetch();
// Monochrome line icons, drawn with currentColor so they follow the theme
// (white on the dark theme, black on the light theme).
const ICONS = {
  copy: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2" /><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" /></svg>',
  edit: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 20h9" /><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z" /></svg>',
  pin: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 17v5" /><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1z" /></svg>',
  pinFilled:
    '<svg class="is-filled" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 17v5" /><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1z" /></svg>',
  lock: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="11" width="18" height="11" rx="2" /><path d="M7 11V7a5 5 0 0 1 10 0v4" /></svg>',
  unlock:
    '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="11" width="18" height="11" rx="2" /><path d="M7 11V7a5 5 0 0 1 9.9-1" /></svg>',
  trash:
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18" /><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" /><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" /><path d="M10 11v6" /><path d="M14 11v6" /></svg>',
};
// Provider whose default base URL may still be replaced when the user switches.
let activeProvider = "openai";
// A custom OpenAI-compatible endpoint is remembered per provider so switching
// away and back does not silently discard it.
const customBaseUrls = {};
// The model picked for each provider is remembered in this browser, so
// switching to another provider and back keeps the earlier model instead of
// resetting to the new provider's first one.
const SELECTED_MODELS_STORAGE_KEY = "ai-control-center-selected-models";
function loadSelectedModels() {
  try {
    const raw = JSON.parse(
      localStorage.getItem(SELECTED_MODELS_STORAGE_KEY) || "{}",
    );
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
    const saved = {};
    Object.entries(raw).forEach(([provider, model]) => {
      if (typeof model === "string" && model.trim())
        saved[provider] = model.trim();
    });
    return saved;
  } catch (error) {
    return {};
  }
}
const selectedModels = loadSelectedModels();
function rememberSelectedModel(provider) {
  const model = currentModel();
  if (!provider || !model || model === "__custom__") return;
  if (selectedModels[provider] === model) return;
  selectedModels[provider] = model;
  try {
    localStorage.setItem(
      SELECTED_MODELS_STORAGE_KEY,
      JSON.stringify(selectedModels),
    );
  } catch (error) {
    /* Private mode can refuse storage; the page still remembers the model. */
  }
}

// Two flat monochrome themes only: white (light) and black (dark). Every theme
// control on the page reads and writes the same stored choice.
const THEME_STORAGE_KEY = "ai-control-center-theme";
const THEMES = ["light", "dark", "auto"];
function systemPrefersDark() {
  // No media query support means the previous default (dark) is kept.
  return !window.matchMedia || !window.matchMedia("(prefers-color-scheme: light)").matches;
}
function resolveTheme(value) {
  if (value === "auto") return systemPrefersDark() ? "dark" : "light";
  return value === "light" ? "light" : "dark";
}
function currentTheme() {
  return document.body.classList.contains("light-theme") ? "light" : "dark";
}
function applyTheme(value) {
  const preference = THEMES.includes(value) ? value : "dark";
  const theme = resolveTheme(preference);
  document.body.classList.toggle("light-theme", theme === "light");
  document.body.dataset.themePreference = preference;
  try {
    localStorage.setItem(THEME_STORAGE_KEY, preference);
  } catch (error) {
    // Private mode can refuse storage; the theme still applies to this page.
  }
  document.querySelectorAll("[data-theme-choice]").forEach((button) => {
    const active = button.dataset.themeChoice === preference;
    button.classList.toggle("active", active);
    button.setAttribute("aria-checked", String(active));
  });
  return theme;
}
// "Auto" follows the device scheme and keeps following it while the page stays
// open; explicit choices ignore later system changes.
if (window.matchMedia) {
  const schemeQuery = window.matchMedia("(prefers-color-scheme: dark)");
  const onSchemeChange = () => {
    if (document.body.dataset.themePreference === "auto") applyTheme("auto");
  };
  if (schemeQuery.addEventListener) schemeQuery.addEventListener("change", onSchemeChange);
  else if (schemeQuery.addListener) schemeQuery.addListener(onSchemeChange);
}
let storedTheme = "dark";
try {
  storedTheme = localStorage.getItem(THEME_STORAGE_KEY) || "dark";
} catch (error) {
  storedTheme = "dark";
}
applyTheme(storedTheme);
document.querySelectorAll("[data-theme-choice]").forEach((button) => {
  button.addEventListener("click", () =>
    applyTheme(button.dataset.themeChoice),
  );
});
const messages = [];
const PROVIDER_LABELS_WEB = {
  openai: "OpenAI / OpenAI-compatible",
  gemini: "Google Gemini",
  anthropic: "Anthropic Claude",
  hf: "Hugging Face",
  or: "OpenRouter",
  groq: "Groq",
  deepseek: "DeepSeek",
  xai: "xAI Grok",
  mistral: "Mistral AI",
  together: "Together AI",
  ollama: "Ollama (local)",
  lmstudio: "LM Studio (local)",
  custom: "Custom (OpenAI-compatible)",
};
const SLASH_COMMANDS = [
  { name: "help", usage: "/help", descKey: "slash.helpDesc" },
  { name: "new", usage: "/new", descKey: "slash.newDesc" },
  { name: "clear", usage: "/clear", descKey: "slash.clearDesc" },
  { name: "temp", usage: "/temp", descKey: "slash.tempDesc" },
  { name: "model", usage: "/model [model]", descKey: "slash.modelDesc" },
  {
    name: "models",
    usage: "/models [provider] [model]",
    descKey: "slash.modelsDesc",
  },
  { name: "status", usage: "/status", descKey: "slash.statusDesc" },
  { name: "context", usage: "/context", descKey: "slash.contextDesc" },
  { name: "compact", usage: "/compact", descKey: "slash.compactDesc" },
  { name: "ping", usage: "/ping", descKey: "slash.pingDesc" },
  {
    name: "fallback",
    usage: "/fallback [model|off]",
    descKey: "slash.fallbackDesc",
  },
  {
    name: "skill",
    usage: "/skill <name> [prompt]",
    descKey: "slash.skillDesc",
  },
  { name: "skills", usage: "/skills", descKey: "slash.skillsDesc" },
];
let defaultSkills = [];
let availableSkills = [];
let pendingSkill = null;
// Set right before submitting an approved tool result, so the saved turn can be
// marked as machine output instead of guessing from its first words.
let pendingToolResult = null;
// Set right before submitting a picked ask_user choice, so the turn the model
// reads is the answer to its question rather than a new request.
let pendingQuestionAnswer = false;
let chatBusy = false;
// One handoff at a time: a second accept while the record is being written would
// create a duplicate work conversation for the same transcript.
let chatHandoffInFlight = false;
// Which send owns the busy state. A finishing turn only clears the composer
// when it still owns it, so a newer send (or a reset session) is never undone
// by an older request, and a turn can never leave the Stop button behind.
let chatBusyOwner = 0;
// Tasks typed while a turn runs wait here and run one at a time, in order.
// Saved conversations mirror the server queue; only a temporary chat (no
// conversation id) keeps its queue in this page.
const taskQueue = createTaskQueue();
// The task the server queue worker is running for the open conversation.
let taskQueueRunning = null;
// Guards against an older queue GET overwriting a newer state.
let taskQueueLoadToken = 0;
// Set when the browser refuses to store the queue so the inline warning can
// tell the user that the queue will not survive a reload.
let taskQueueSaveError = "";
// Pausing stops new queued tasks; the turn already running continues.
let taskQueuePaused = false;
// The waiting task whose text is open in the inline editor, if any.
let editingTaskId = null;
let sendSequence = 0;
let chatSessionToken = 0;
let slashMatches = [];
let slashIndex = 0;
let keyProviders = [];
let hasDiscordToken = false;
let conversationId = null;
// The open conversation is remembered so a page reload does not throw the
// transcript away while an agent turn is still running.
const OPEN_CONVERSATION_STORAGE_KEY = "ai-control-center-open-conversation";
// Turns run on the server even when the page goes away. The ids of the turns
// still waiting for an answer are kept here so a reload can attach again.
const ACTIVE_TURNS_STORAGE_KEY = "ai-control-center-active-turns";
function savedActiveTurns() {
  try {
    return normalizeActiveTurns(
      JSON.parse(localStorage.getItem(ACTIVE_TURNS_STORAGE_KEY) || "[]"),
    );
  } catch (error) {
    return [];
  }
}
function storeActiveTurns(entries) {
  try {
    if (entries.length) {
      localStorage.setItem(ACTIVE_TURNS_STORAGE_KEY, JSON.stringify(entries));
    } else {
      localStorage.removeItem(ACTIVE_TURNS_STORAGE_KEY);
    }
  } catch (error) {
    /* Private mode can refuse storage; the live turn still works. */
  }
}
function rememberRunningTurn(entry) {
  storeActiveTurns(rememberActiveTurn(savedActiveTurns(), entry));
}
function forgetRunningTurn(turnId) {
  if (!turnId) return;
  storeActiveTurns(forgetActiveTurn(savedActiveTurns(), turnId));
}
// A fetch aborted by a reload is not a failed answer. Remember that the page is
// going away so the handler leaves the stored turn for the next page instead of
// saving an error into the conversation.
let pageUnloading = false;
window.addEventListener("pagehide", () => {
  pageUnloading = true;
});
window.addEventListener("beforeunload", () => {
  pageUnloading = true;
});
window.addEventListener("pageshow", () => {
  pageUnloading = false;
});
let conversationCreatedAt = null;
// Set when the opened chat record says it already moved to work mode. The mark
// lives on the server, so every device sees it, not only the browser that
// accepted the question.
let conversationHandoffId = "";
let conversationTitle = null;
let persistedMessageCount = 0;
// Context-window meter. The briefing produced by a compaction sits beside the
// transcript, so the full conversation stays readable while the provider only
// receives the compressed view.
let contextReport = { limit: 0, used: 0, remaining: 0, percent: 0, windows: 0 };
let contextCompaction = null;
let compactionCount = 0;
let contextRequestGeneration = 0;
let historyLoadToken = 0;
let conversationGeneration = null;
const pendingHistoryAppends = new Map();
let pendingAppendFlush = null;
let failedSend = null; // { message, skills }
// A temporary chat answers normally but never writes a history record.
let temporaryChat = false;
let pendingAttachment = null;
// Gemini feature state: the capability report drives the Settings card, and the
// live session state drives the Live API panel.
const geminiSettings = { liveModel: "", agent: "", decisionModel: "" };
let geminiCapabilityReport = null;
let geminiCapabilityLoading = false;
let geminiCapabilityRequest = 0;
const liveState = {
  ws: null,
  mic: null,
  micCtx: null,
  node: null,
  outCtx: null,
  playAt: 0,
  inputLine: null,
  outputLine: null,
  // The reserved attempt covers the token request and the permission prompt,
  // so Stop can cancel a session that does not own a socket yet.
  attempt: null,
  // Translated phase (starting/listening/idle) kept apart from the socket.
  phase: "idle",
  sources: [],
};
let typingIndicator = null;
let typingTicker = null;
let connectionState = {
  connected: false,
  model: "",
  reason: "",
  known: false,
};
let currentHistoryItems = [];
let currentSchedules = [];
let scheduleListSignature = "";
let currentScheduleTimezone = "";
// The job list carries a retry time that changes without user input, so it is
// refreshed while the view is open. Only a changed payload repaints it, which
// keeps the list from flashing and leaves the edit form untouched.

let scheduleLoadInFlight = false;

let currentLogs = [];
let logsFilter = "system";
const AGENT_LOG_PREFIXES = ["chat.", "tool.", "provider.", "schedule.", "discord."];
let logsLoaded = false;
// The number of the newest log line this page has; null loads the whole list.
let logsLastSeq = null;
const LOG_WINDOW = 1000;
let logsError = "";
let emptyConversationMode = "ready";
let modelStatus = { key: "settings.modelNotFetched", vars: {}, title: "" };
let currentChatModels = [];
// The last full (unfiltered) model list for the chat picker, so a save can
// re-apply the shortlist without another network round-trip.
let currentChatModelsAll = [];
// id -> friendly name cache. The picker only holds the filtered list, so a
// hidden model would otherwise lose its readable name in the chat dividers.
const chatModelNameById = new Map();
let currentChatSelected = "";
// Models the user allowed in the chat picker, per provider. A provider without
// an entry is unrestricted, so a fresh install still lists every model.
let visibleModels = {};
let visibleProviders = [];
let visibleModelsList = [];
let visibleModelsRenderedProvider = "";
let visibleModelsRequest = 0;
let visibleModelsError = "";
let chatModelsProvider = "";
let currentScheduleModels = [];
let currentScheduleSelected = "";
let currentScheduleProvider = "";
let currentScheduleEditingId = "";
let scheduleModelsRequest = 0;
let memoryModelsRequest = 0;
let currentFallbackModels = [];
let currentFallbackSelected = "";
let fallbackModelsRequestGeneration = 0;
function setModelStatus(key, vars = {}, title = "") {
  modelStatus = { key, vars, title };
  $("model_status").textContent = t(key, vars);
  $("model_status").title = title;
}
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
      ? conversationTitle || chatTitle
      : t(`page.${view}`);
}
function setConversationTitle(title) {
  conversationTitle = normalizeConversationTitle(title);
  updatePageTitle();
}
function rememberOpenConversation(id) {
  try {
    if (id) localStorage.setItem(OPEN_CONVERSATION_STORAGE_KEY, id);
    else localStorage.removeItem(OPEN_CONVERSATION_STORAGE_KEY);
  } catch (error) {
    /* The reload hint is optional; a private mode can refuse storage. */
  }
}
function forgetOpenConversation() {
  rememberOpenConversation(null);
}
function savedOpenConversation() {
  try {
    return localStorage.getItem(OPEN_CONVERSATION_STORAGE_KEY) || "";
  } catch (error) {
    return "";
  }
}
function applyHistoryHeading() {
  const historyTitle = document.querySelector(".history-title");
  if (historyTitle) {
    historyTitle.textContent = t(
      historyViewKind === "agent" ? "sidebar.agentHistory" : "sidebar.history",
    );
  }
}
function updateHistoryFilter() {
  document.querySelectorAll("[data-history-kind]").forEach((button) => {
    button.setAttribute(
      "aria-pressed",
      String(button.dataset.historyKind === historyViewKind),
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
      String(button.dataset.chatMode === pageMode),
    );
  });
  // Tool-only controls would look usable here, but the server ignores tools in
  // chat mode, so only the work side shows them.
  $("chat-command-mode").hidden = !isWorkMode();
  updateGeminiToolsVisibility();
}
function applyPageMode(mode, { reloadHistory } = {}) {
  const next = mode === "agent" ? "agent" : "chat";
  const changed = next !== pageMode;
  pageMode = next;
  // The sidebar follows the mode unless the user browses the other list on
  // purpose; a new or opened conversation starts from its own mode's list.
  historyViewKind = pageMode;
  updateModeSwitch();
  updatePageTitle();
  updateHistoryFilter();
  applyHistoryHeading();
  // The sidebar lists one mode's conversations, so a mode change reloads it;
  // callers that re-render the list themselves pass false.
  if (reloadHistory ?? changed) loadHistoryList();
}
// Command execution mode is a browser preference, not a per-conversation
// choice: keep the last pick so a reload or a new chat starts with it.
const COMMAND_MODE_STORAGE_KEY = "ai-control-center-command-mode";
function loadCommandMode() {
  try {
    return localStorage.getItem(COMMAND_MODE_STORAGE_KEY) === "auto"
      ? "auto"
      : "manual";
  } catch (error) {
    return "manual";
  }
}
function rememberCommandMode(value) {
  try {
    localStorage.setItem(
      COMMAND_MODE_STORAGE_KEY,
      value === "auto" ? "auto" : "manual",
    );
  } catch (error) {
    /* Private mode can refuse storage; the select still holds the value. */
  }
}
const commandModeSelect = $("chat-command-mode");
commandModeSelect.value = loadCommandMode();
commandModeSelect.addEventListener("change", () => {
  rememberCommandMode(commandModeSelect.value);
});
// A chat that already has turns holds work the work mode could continue, so
// the handoff is offered from then on. A temporary chat promises never to write
// a record, so it stays out of the handoff even though it has turns.
function chatWorkCanMove() {
  return pageMode === "chat" && messages.length > 0 && !temporaryChat;
}
// Carry the open chat into work mode as a new agent conversation. Only the
// offer card under a reply calls this: accepting it is the confirmation, and a
// declined or failed move leaves the chat exactly as it was.
async function performChatHandoff() {
  if (!chatWorkCanMove() || chatBusy || chatHandoffInFlight) return;
  const chatConversationId = conversationId;
  // The chat record says it already moved, so no second copy is made. The
  // server refuses a duplicate as well, which covers another device.
  if (conversationHandoffId) return;
  const firstUser = messages.find((message) => message.role === "user");
  // One snapshot of the open chat only: older records in the sidebar are never
  // merged into the new work conversation.
  const carried = workHandoffPayload({
    title: conversationTitle || firstUser?.content || "",
    messages: messages.slice(),
    sourceId: chatConversationId,
  });
  let saved;
  chatHandoffInFlight = true;
  try {
    if (chatConversationId && pendingHistoryAppends.has(chatConversationId)) {
      // The carried transcript must include every turn already written.
      await flushPendingAppends(chatConversationId);
    }
    const response = await fetch("/api/history", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(carried),
    });
    if (response.status === 409) {
      // Another device already carried this chat. The server sends the work
      // record it made, so this page can point there instead of copying again.
      const conflict = await response.json().catch(() => ({}));
      conversationHandoffId = conflict.work_id || "";
      showNotice(t("chat.handoffExists"), true);
      return;
    }
    if (!response.ok) throw new Error(t("chat.handoffFailed"));
    saved = await response.json();
  } catch (error) {
    // The chat did not move, so the answer did not count: clear it and let the
    // card come back instead of blocking the user from trying again.
    forgetOfferAnswered(localStorage, chatConversationId);
    showNotice(error.message || t("chat.handoffFailed"), true);
    if (chatConversationId === conversationId) {
      messages.forEach((message) => {
        if (message.work_offer) message.work_offer_closed = false;
      });
      renderMessages();
    }
    return;
  } finally {
    chatHandoffInFlight = false;
  }
  if (!chatWorkCanMove()) return;
  invalidateChatSession();
  // The work conversation now owns the transcript; the chat record keeps its
  // place in the chat list as the conversation this work started from.
  conversationId = saved.id;
  conversationCreatedAt = saved.created_at;
  conversationGeneration = saved.generation || null;
  // The work record is a new conversation; the source mark belongs to the chat.
  conversationHandoffId = "";
  persistedMessageCount = carried.messages.length;
  temporaryChat = false;
  rememberOpenConversation(saved.id);
  contextCompaction = null;
  compactionCount = 0;
  // Drop any context reading that still belongs to the old chat.
  contextRequestGeneration += 1;
  emptyConversationMode = "new";
  setConversationTitle(saved.title || carried.title);
  applyPageMode("agent", { reloadHistory: false });
  updateTemporaryIndicator();
  renderMessages();
  refreshContextReport();
  await loadHistoryList();
  showNotice(t("chat.handoffDone"));
  // Accepting the offer promises to continue the work, not only to move the
  // transcript, so the carried request starts its agent turn right away
  // instead of leaving the user in an empty work-mode composer.
  // The continuation is written by the app, not typed by the user: send and
  // store it with the hidden marker so the transcript stays clean.
  await sendChatMessage(t("chat.handoffContinue"), null, null, { hidden: true });
}
// The offer prompt follows the conversation, not the interface language: a Thai
// chat in an English interface still expects a Thai answer.
function conversationLanguage() {
  const lastUser = [...messages].reverse().find(
    (message) =>
      message.role === "user" &&
      !message.tool_result &&
      !message.question_answer &&
      typeof message.content === "string" &&
      message.content.trim(),
  );
  return /[\u0E00-\u0E7F]/.test(lastUser?.content || "") ? "th" : "en";
}
function workOfferContinueText() {
  const language = conversationLanguage();
  return (
    I18N[language]?.["chat.workOfferContinue"] || t("chat.workOfferContinue")
  );
}
// Declining or ignoring the offer keeps the chat: the AI continues the topic in
// chat mode instead of leaving the conversation silent.
function continueChatAfterWorkOffer() {
  const input = $("input");
  // A message the user already started typing is theirs to send: do not
  // replace it with an automatic turn.
  if (chatBusy || input.value.trim()) {
    input.focus();
    return;
  }
  void (async () => {
    if (conversationId && pendingHistoryAppends.has(conversationId)) {
      await flushPendingAppends(conversationId);
    }
    // The automatic turn is context for the model, not a prompt the user
    // typed, so it is sent and stored but kept out of the transcript.
    await sendChatMessage(workOfferContinueText(), null, null, { hidden: true });
  })();
}
// The page asks whether to carry the chat into work mode, under the answer
// that suggested it. No answer within the window continues the chat in chat
// mode. The lifecycle lives in work-offer.js; this only draws it and wires the
// page.
function renderWorkOfferCard(meta) {
  const available = Number(meta.work_offer_until || 0) - Date.now();
  // A re-render must not bring the question back after its answer or timeout,
  // and the saved answer outlives the page: opening the chat again in this
  // browser must not ask a second time.
  if (
    meta.work_offer_closed ||
    available <= 0 ||
    conversationHandoffId ||
    wasOfferAnswered(localStorage, conversationId)
  ) {
    return null;
  }
  const card = document.createElement("div");
  card.className = "work-offer";
  card.setAttribute("role", "group");
  card.setAttribute("aria-label", t("chat.workOfferQuestion"));
  const question = document.createElement("p");
  question.className = "work-offer-question";
  question.textContent = t("chat.workOfferQuestion");
  const note = document.createElement("small");
  note.className = "work-offer-timeout";
  const actions = document.createElement("div");
  actions.className = "work-offer-actions";
  const accept = document.createElement("button");
  accept.type = "button";
  accept.className = "work-offer-accept";
  accept.textContent = t("chat.workOfferYes");
  const decline = document.createElement("button");
  decline.type = "button";
  decline.className = "work-offer-decline";
  decline.textContent = t("chat.workOfferNo");
  actions.append(accept, decline);
  card.append(question, note, actions);
  // Held so a timer that fires after a conversation switch cannot mark the
  // conversation now on screen as answered.
  const offerConversationId = conversationId;
  let offer = null;
  // Declared before the offer so its callbacks can close the same card.
  function close() {
    meta.work_offer_closed = true;
    // Every answer counts, including a decline or the timeout, so the card
    // never comes back for this conversation.
    rememberOfferAnswered(localStorage, offerConversationId);
    if (offer) offer.stop();
    card.remove();
  }
  offer = createWorkOffer({
    seconds: Math.ceil(available / 1000),
    onAccept: () => {
      close();
      performChatHandoff();
    },
    onDecline: () => {
      close();
      continueChatAfterWorkOffer();
    },
    onExpire: () => {
      // A re-render or a conversation switch removes the card; its timer must
      // not continue the new conversation.
      const stillHere = card.isConnected;
      close();
      if (stillHere) continueChatAfterWorkOffer();
    },
    onTick: (seconds) => {
      note.textContent = t("chat.workOfferTimeout", { seconds });
    },
  });
  note.textContent = t("chat.workOfferTimeout", {
    seconds: offer.remainingSeconds(),
  });
  accept.addEventListener("click", () => offer.accept());
  decline.addEventListener("click", () => offer.decline());
  return card;
}
function updateTemporaryIndicator() {
  const button = $("temporary-chat");
  const label = t(temporaryChat ? "chat.tempStop" : "chat.tempStart");
  button.setAttribute("aria-pressed", String(temporaryChat));
  button.title = label;
  button.setAttribute("aria-label", label);
  // The shortcut is only an entry point: the other views never show it, and
  // it goes away once the conversation has its first message.
  const view = activeView();
  button.hidden = view !== "chat" || messages.length > 0;
  updateModeSwitch();
}
function addCommandResult(text, error = false) {
  const el = document.createElement("div");
  el.className = `message assistant command-result${error ? " error" : ""}`;
  const label = document.createElement("span");
  label.className = "command-result-label";
  label.textContent = error ? t("slash.error") : t("slash.commandLabel");
  const body = document.createElement("div");
  body.textContent = text;
  el.append(label, body);
  $("messages").appendChild(el);
  $("messages").scrollTop = $("messages").scrollHeight;
}
function activeSkills(extra = null) {
  const list = [...defaultSkills];
  if (pendingSkill) list.push(pendingSkill);
  if (extra) list.push(extra);
  return [...new Set(list.filter(Boolean))];
}
function updateSkillChip() {
  const chip = $("skill-chip");
  chip.textContent = pendingSkill ? `🧩 ${pendingSkill} ×` : "";
  chip.hidden = !pendingSkill;
}
function setPendingSkill(name) {
  pendingSkill = name;
  updateSkillChip();
}
function clearPendingSkill() {
  pendingSkill = null;
  updateSkillChip();
}
function slashCatalog() {
  return SLASH_COMMANDS.concat(
    availableSkills.map((name) => ({
      name,
      usage: `/${name}`,
      descKey: "slash.skillItemDesc",
      isSkill: true,
    })),
  );
}
function hideSlashMenu() {
  $("slash-menu").hidden = true;
  $("slash-menu").innerHTML = "";
  slashMatches = [];
  slashIndex = 0;
}
function renderSlashMenu() {
  const menu = $("slash-menu");
  menu.innerHTML = "";
  slashMatches.forEach((item, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `slash-item${index === slashIndex ? " active" : ""}`;
    button.dataset.slashIndex = String(index);
    button.setAttribute("role", "option");
    button.setAttribute(
      "aria-selected",
      index === slashIndex ? "true" : "false",
    );
    const code = document.createElement("code");
    code.textContent = item.usage || `/${item.name}`;
    const description = document.createElement("small");
    description.textContent = t(item.descKey);
    button.append(code, description);
    menu.appendChild(button);
  });
  menu.hidden = false;
}
function updateSlashMenu() {
  const value = $("input").value;
  if (!value.startsWith("/") || /\s/.test(value.slice(1))) {
    hideSlashMenu();
    return;
  }
  const query = value.slice(1).toLowerCase();
  slashMatches = slashCatalog()
    .filter((item) => item.name.toLowerCase().startsWith(query))
    .slice(0, 8);
  if (!slashMatches.length) {
    hideSlashMenu();
    return;
  }
  if (slashIndex >= slashMatches.length) slashIndex = 0;
  renderSlashMenu();
}
function applySlashSuggestion(index = slashIndex) {
  const item = slashMatches[index];
  if (!item) return;
  $("input").value = `/${item.name} `;
  resizeInput();
  hideSlashMenu();
  updateSendState();
  $("input").focus();
}
function moveSlashSelection(delta) {
  if (!slashMatches.length) return;
  slashIndex =
    (slashIndex + delta + slashMatches.length) % slashMatches.length;
  renderSlashMenu();
}
async function fetchSettings() {
  const response = await fetch("/api/settings");
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}
function showSlashHelp() {
  const lines = SLASH_COMMANDS.map(
    (item) => `${item.usage} — ${t(item.descKey)}`,
  );
  if (availableSkills.length) {
    lines.push(
      "",
      t("slash.skillsTitle"),
      ...availableSkills.map((name) => `  /${name}`),
    );
  }
  addCommandResult(
    `${t("slash.helpTitle")}\n${t("slash.helpHint")}\n\n${lines.join("\n")}`,
  );
}
function connectionStateText() {
  // setConnectionState() stores readiness as `connected`; reading `.ready`
  // would always report a working model as unavailable.
  return connectionState.connected
    ? t("slash.statusOn")
    : t("slash.statusOff", {
        reason: connectionState.reason || t("status.notConnectedReason"),
      });
}
async function probeModelAvailability(provider, model) {
  // /api/status accepts a provider/model to probe without saving it, so a
  // command can say which model is actually usable (Discord's read-only
  // availability check).
  try {
    const params = new URLSearchParams({
      provider,
      model,
      lang: currentLanguage,
    });
    const response = await fetch(`/api/status?${params.toString()}`);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    return data.ready
      ? t("slash.statusOn")
      : t("slash.statusOff", {
          reason: data.reason || t("status.notConnectedReason"),
        });
  } catch (error) {
    return t("slash.statusOff", { reason: t("status.checkFailed") });
  }
}
async function applySkillCommand(name, prompt) {
  if (!availableSkills.includes(name)) {
    addCommandResult(t("slash.skillMissing", { name }), true);
    return { handled: true };
  }
  if (prompt) {
    return {
      send: true,
      prompt,
      skills: activeSkills(name),
      skill: name,
    };
  }
  setPendingSkill(name);
  addCommandResult(t("slash.skillActivated", { name }));
  return { handled: true };
}
async function runSlashCommand(raw) {
  const body = raw.trim().slice(1).trim();
  const match = body.match(/^(\S+)(?:\s+([\s\S]*))?$/);
  const name = (match?.[1] || "").toLowerCase();
  const rest = (match?.[2] || "").trim();
  if (!name) {
    showSlashHelp();
    return { handled: true };
  }
  let skillName = availableSkills.includes(name)
    ? name
    : availableSkills.find((s) => s.toLowerCase() === name);
  if (skillName) {
    return applySkillCommand(skillName, rest);
  }
  switch (name) {
    case "help":
      showSlashHelp();
      return { handled: true };
    case "new":
    case "clear":
      startNewChat("new");
      addCommandResult(
        t(name === "new" ? "slash.newDone" : "slash.clearDone"),
      );
      return { handled: true };
    case "temp":
      // Same as the header icon: a chat that never writes a history record.
      startNewChat("new", true);
      addCommandResult(t("slash.tempDone"));
      return { handled: true };
    case "model":
    case "status": {
      // "/model <name>" changes only the model, like Discord; "/status" stays
      // a plain check of what is saved.
      if (name === "model" && rest) {
        try {
          const response = await fetch("/api/settings", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ model: rest }),
          });
          const data = await response.json();
          if (!response.ok)
            throw new Error(data.error || `HTTP ${response.status}`);
          await loadChatMeta();
          const provider =
            connectionState.provider || data.provider || "openai";
          addCommandResult(
            t("slash.modelSwitchedState", {
              provider: PROVIDER_LABELS_WEB[provider] || provider,
              model: rest,
              state: await probeModelAvailability(provider, rest),
            }),
          );
        } catch (error) {
          addCommandResult(
            t("slash.switchFailed", { error: error.message }),
            true,
          );
        }
        return { handled: true };
      }
      const data = await refreshConnectionState();
      if (!data) {
        addCommandResult(
          t("status.checkFailed"),
          true,
        );
        return { handled: true };
      }
      // The saved-status answer only proves the key works; the explicit probe
      // also checks that the model is really in the provider's list.
      const state = data.model
        ? await probeModelAvailability(data.provider, data.model)
        : connectionStateText();
      addCommandResult(
        t("slash.modelInfo", {
          provider:
            PROVIDER_LABELS_WEB[data.provider] || data.provider || "-",
          model: data.model || t("model.none"),
          status: state,
        }),
      );
      return { handled: true };
    }
    case "models": {
      let provider = connectionState.provider || "openai";
      const parts = rest.split(/\s+/).filter(Boolean);
      let model = "";
      if (parts.length) {
        const candidate = parts[0].toLowerCase();
        if (PROVIDER_LABELS_WEB[candidate]) {
          provider = candidate;
          model = parts.slice(1).join(" ");
        } else {
          model = parts.join(" ");
        }
      }
      if (model) {
        try {
          const body = { provider, model };
          if (
            connectionState.provider &&
            provider !== connectionState.provider
          ) {
            body.base_url = "";
          }
          const response = await fetch("/api/settings", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          });
          const data = await response.json();
          if (!response.ok)
            throw new Error(data.error || `HTTP ${response.status}`);
          await loadChatMeta();
          addCommandResult(
            t("slash.modelSwitchedState", {
              provider: PROVIDER_LABELS_WEB[provider] || provider,
              model,
              state: await probeModelAvailability(provider, model),
            }),
          );
        } catch (error) {
          addCommandResult(
            t("slash.switchFailed", { error: error.message }),
            true,
          );
        }
        return { handled: true };
      }
      try {
        const response = await fetch(
          `/api/models?provider=${encodeURIComponent(provider)}`,
        );
        const data = await response.json();
        const models = Array.isArray(data.models) ? data.models : [];
        const ids = models.map((item) => String(item.id || item));
        const current =
          provider === (connectionState.provider || "")
            ? String(connectionState.model || "")
            : "";
        // The chat model picker only offers the Settings shortlist, so the
        // command lists the same models (Discord's "ticked" rule).
        const ticked = visibleModelIds(provider);
        let shown = ids;
        let countLine = "";
        if (ticked) {
          const allowed = new Set(ticked.map(String));
          shown = ids.filter((id) => allowed.has(id));
          countLine = t("slash.modelsCount", {
            shown: shown.length,
            total: ids.length,
          });
        }
        // Keep the configured model listed even when the shortlist hides it,
        // exactly like the picker does.
        if (current && !shown.includes(current)) shown = [current, ...shown];
        const listing =
          shown
            .slice(0, 25)
            .map((id) =>
              id === current
                ? t("slash.modelsActive", { model: id })
                : `• ${id}`,
            )
            .join("\n") || t("slash.modelsEmpty");
        const moreNotice =
          shown.length > 25
            ? t("slash.modelsMore", { count: shown.length })
            : "";
        const fallbackNotice = response.ok
          ? ""
          : `${t("model.fallback")}: ${
              data.error || t("status.notConnectedReason")
            }`;
        let statusLine = "";
        if (current) {
          statusLine = t("slash.modelsStatus", {
            model: current,
            state: await probeModelAvailability(provider, current),
          });
        }
        addCommandResult(
          [
            t("slash.modelsTitle", {
              provider: PROVIDER_LABELS_WEB[provider] || provider,
            }),
            countLine,
            fallbackNotice,
            listing,
            moreNotice,
            statusLine,
          ]
            .filter(Boolean)
            .join("\n"),
        );
      } catch (error) {
        addCommandResult(
          t("slash.switchFailed", { error: error.message }),
          true,
        );
      }
      return { handled: true };
    }
    case "context":
      await refreshContextReport();
      addCommandResult(contextDetailsText());
      return { handled: true };
    case "compact":
      await compactContext();
      return { handled: true };
    case "ping": {
      const started = performance.now();
      try {
        const response = await fetch(
          `/api/status?lang=${encodeURIComponent(currentLanguage)}`,
        );
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        await response.json();
        addCommandResult(
          t("slash.pingResult", {
            ms: Math.round(performance.now() - started),
          }),
        );
      } catch (error) {
        addCommandResult(
          t("slash.pingFailed", { error: error.message }),
          true,
        );
      }
      return { handled: true };
    }
    case "fallback": {
      try {
        const settings = await fetchSettings();
        const primaryProvider = settings.provider || "openai";
        const fallbackModel = String(settings.fallback_model || "").trim();
        const fallbackProvider = settings.fallback_provider || primaryProvider;
        if (!rest) {
          // A disabled fallback is never used, so it is reported as unset (the
          // same rule the Discord command applies) instead of showing a model
          // that would not answer.
          let state = t("slash.fallbackNone");
          if (settings.fallback_enabled && fallbackModel) {
            state = t("slash.fallbackState", {
              provider:
                PROVIDER_LABELS_WEB[fallbackProvider] || fallbackProvider,
              model: fallbackModel,
              state: await probeModelAvailability(
                fallbackProvider,
                fallbackModel,
              ),
            });
          }
          addCommandResult(
            t("slash.fallbackInfo", {
              state,
              provider:
                PROVIDER_LABELS_WEB[primaryProvider] || primaryProvider,
              model: settings.model || t("model.none"),
            }),
          );
          return { handled: true };
        }
        // "ปิด" is the Thai word for off and stays an alias so an existing
        // habit of typing it keeps disabling fallback instead of being saved
        // as a model ID.
        const disable = ["off", "none", "disabled", "ปิด"].includes(
          rest.toLowerCase(),
        );
        const response = await fetch("/api/settings", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(
            disable
              ? { fallback_enabled: false }
              : {
                  fallback_enabled: true,
                  fallback_provider: settings.provider,
                  fallback_model: rest,
                },
          ),
        });
        const data = await response.json();
        if (!response.ok)
          throw new Error(data.error || `HTTP ${response.status}`);
        if (disable) {
          addCommandResult(t("slash.fallbackOff"));
        } else {
          // The command saves the fallback on the primary provider, so the
          // probe runs against that provider like the retry would.
          addCommandResult(
            t("slash.fallbackSetState", {
              model: rest,
              state: await probeModelAvailability(primaryProvider, rest),
            }),
          );
        }
      } catch (error) {
        addCommandResult(
          t("slash.fallbackFailed", { error: error.message }),
          true,
        );
      }
      return { handled: true };
    }
    case "skills": {
      try {
        const settings = await fetchSettings();
        availableSkills = (settings.available_skills || []).map(
          (item) => item.name,
        );
        defaultSkills = Array.isArray(settings.skills)
          ? settings.skills.map(String)
          : defaultSkills;
      } catch (error) {
        /* keep the cached list */
      }
      addCommandResult(
        availableSkills.length
          ? `${t("slash.skillsTitle")}\n${availableSkills
              .map((skillName) => `• /${skillName}`)
              .join("\n")}`
          : t("slash.skillsEmpty"),
      );
      return { handled: true };
    }
    case "skill": {
      const parts = rest.split(/\s+/).filter(Boolean);
      const skillName = (parts.shift() || "").toLowerCase();
      if (!skillName) {
        addCommandResult(t("slash.skillUsage"), true);
        return { handled: true };
      }
      return applySkillCommand(skillName, parts.join(" "));
    }
    default:
      addCommandResult(t("slash.unknown", { command: name }), true);
      return { handled: true, keepInput: true };
  }
}
function invalidateChatSession() {
  chatSessionToken += 1;
  historyLoadToken += 1;
  failedSend = null;
  chatBusy = false;
  chatBusyOwner = 0;
  // The turn belonged to the conversation that is being left: a late result
  // must not be able to cancel it or draw its stop divider in the new one.
  activeTurn = null;
  userStopTurnId = null;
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
  conversationId = null;
  conversationCreatedAt = null;
  conversationHandoffId = "";
  conversationTitle = null;
  persistedMessageCount = 0;
  failedSend = null;
  temporaryChat = temporary;
  contextCompaction = null;
  compactionCount = 0;
  messages.splice(0, messages.length);
  emptyConversationMode = mode;
  // Every fresh chat starts safe in plain chat mode and offers the switch
  // again; the mode is only locked once the conversation has its first turn.
  applyPageMode("chat");
  clearPendingSkill();
  updateTemporaryIndicator();
  renderMessages();
  refreshContextReport();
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
// The collapsed sidebar only shows icons, so label the control under the
// pointer (or keyboard focus) instead of relying on the delayed native title.
const RAIL_ITEM_SELECTOR = ".brand-toggle, .new-chat, nav button, .history-item";
const railTooltip = $("rail-tooltip");
let railTooltipSource = null;
let railTooltipTitle = null;
let railTooltipHideTimer = 0;
function cancelRailTooltipHide() {
  if (railTooltipHideTimer) {
    clearTimeout(railTooltipHideTimer);
    railTooltipHideTimer = 0;
  }
}
function scheduleRailTooltipHide() {
  cancelRailTooltipHide();
  // A short delay lets the pointer travel from the icon onto the tooltip
  // across the gap without the tooltip disappearing on the way.
  railTooltipHideTimer = window.setTimeout(hideRailTooltip, 160);
}
function railModeActive() {
  return (
    appRoot.classList.contains("sidebar-collapsed") &&
    window.matchMedia("(min-width: 701px)").matches
  );
}
function showRailTooltip(target) {
  if (!railTooltip || !railModeActive()) return;
  cancelRailTooltipHide();
  const label =
    target.getAttribute("aria-label") || target.getAttribute("title");
  if (!label) return;
  if (railTooltipSource !== target) {
    hideRailTooltip();
    railTooltipSource = target;
    railTooltipTitle = target.getAttribute("title");
  }
  // Keep the native title off the element while the custom tooltip shows, and
  // refresh the cached copy so a language switch restores the newest text.
  const titleAttr = target.getAttribute("title");
  if (titleAttr) {
    railTooltipTitle = titleAttr;
    target.removeAttribute("title");
  }
  railTooltip.textContent = label;
  railTooltip.hidden = false;
  const rect = target.getBoundingClientRect();
  const tip = railTooltip.getBoundingClientRect();
  const top = rect.top + rect.height / 2 - tip.height / 2;
  railTooltip.style.left = `${Math.round(rect.right + 10)}px`;
  railTooltip.style.top = `${Math.round(
    Math.max(8, Math.min(window.innerHeight - tip.height - 8, top)),
  )}px`;
}
function hideRailTooltip() {
  cancelRailTooltipHide();
  // Only restore the cached title when no newer one was set in the meantime:
  // a language switch writes the translated title onto the element first, and
  // restoring the old value would leave the stale language behind.
  if (
    railTooltipSource &&
    railTooltipTitle &&
    !railTooltipSource.hasAttribute("title")
  ) {
    railTooltipSource.setAttribute("title", railTooltipTitle);
  }
  railTooltipSource = null;
  railTooltipTitle = null;
  if (railTooltip) railTooltip.hidden = true;
}
function railItemFrom(node) {
  const item = node?.closest?.(RAIL_ITEM_SELECTOR);
  return item && !item.closest(".history-actions") ? item : null;
}
document.querySelector("aside").addEventListener("pointerover", (event) => {
  const item = railItemFrom(event.target);
  if (item) showRailTooltip(item);
});
document.querySelector("aside").addEventListener("pointerout", (event) => {
  const item = railItemFrom(event.target);
  if (!item) return;
  if (event.relatedTarget && item.contains(event.relatedTarget)) return;
  scheduleRailTooltipHide();
});
document.querySelector("aside").addEventListener("focusin", (event) => {
  const item = railItemFrom(event.target);
  if (item) showRailTooltip(item);
});
document.querySelector("aside").addEventListener("focusout", hideRailTooltip);
document
  .querySelector("aside")
  .addEventListener("pointerleave", scheduleRailTooltipHide);
if (railTooltip) {
  railTooltip.addEventListener("pointerenter", cancelRailTooltipHide);
  railTooltip.addEventListener("pointerleave", scheduleRailTooltipHide);
}
// The whole sidebar is the scroll container (the history list grows with it),
// so a tooltip has to be dismissed when the bar scrolls, not just the list.
document.querySelector("aside").addEventListener("scroll", hideRailTooltip);
window.addEventListener("resize", hideRailTooltip);
$("sidebar-toggle").addEventListener("click", hideRailTooltip);
// Escape dismisses the tooltip without moving focus or the pointer.
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") hideRailTooltip();
});
// The footer names the model that answered, so a fallback or a model switch is
// visible on the reply itself.
function formatUsage(durationMs, usage, model, steps) {
  const duration = Number.isFinite(Number(durationMs))
    ? t("usage.duration", {
        duration: (Number(durationMs) / 1000).toFixed(2),
      })
    : t("usage.unknownDuration");
  const tokens =
    usage?.total_tokens != null
      ? t("usage.tokens", {
          count: usage.total_tokens.toLocaleString(),
        })
      : t("usage.unknownTokens");
  const modelName = model ? modelDisplayName(model) : t("usage.unknownModel");
  const summary = t("usage.summary", { model: modelName, duration, tokens });
  // The tool time is part of the turn, so the footer says how much of it the
  // tools took instead of leaving the reader to guess.
  const toolMs = (Array.isArray(steps) ? steps : []).reduce(
    (total, step) => total + (Number(step.duration_ms) || 0),
    0,
  );
  if (toolMs <= 0) return summary;
  const toolDuration = t("usage.duration", {
    duration: (toolMs / 1000).toFixed(2),
  });
  return `${summary} · ${t("usage.toolsTime", { duration: toolDuration })}`;
}
// Approval tokens expire on the server's clock, so freshness is never measured
// against the browser clock. Every payload that carries an expiry also carries
// the server's own `server_time`; the client turns that pair into a local
// deadline once and compares against the deadline from then on.
function stampApprovalDeadline(meta, serverTimeSeconds) {
  if (!meta || typeof meta !== "object") return;
  const expiresAt = Number(meta.approval_expires_at || 0);
  const serverNow = Number(serverTimeSeconds || 0);
  if (!expiresAt || !serverNow) {
    delete meta.approval_deadline;
    return;
  }
  meta.approval_deadline =
    Date.now() + Math.max(0, (expiresAt - serverNow) * 1000);
}
function isApprovalExpired(meta) {
  const deadline = Number(meta?.approval_deadline || 0);
  return deadline > 0 && deadline <= Date.now();
}
function scheduleApprovalExpiry(meta, button) {
  const deadline = Number(meta?.approval_deadline || 0);
  const remaining = deadline - Date.now();
  if (!(remaining > 0)) return;
  // The chat can sit open past the deadline, so close the control then instead
  // of waiting for a click the server would reject.
  window.setTimeout(() => {
    // Skip when the approval was consumed or the button was replaced before
    // the timer fired.
    if (!meta.approval_id || !button.isConnected || button.messageMeta !== meta) {
      return;
    }
    button.disabled = true;
    button.textContent = t("tool.expired");
    // The conversation is idle again once the approval can no longer be
    // answered, so a waiting queued task may start now.
    updateSendState();
    runNextQueuedTask();
  }, remaining);
}
function renderedApprovalButton(meta) {
  const id = meta?.message_id;
  if (!id) return null;
  return (
    Array.from(document.querySelectorAll("#messages .tool-approval")).find(
      (candidate) => candidate.dataset.messageId === id,
    ) || null
  );
}
function clearApprovalState(meta, conversationIdForSave = null) {
  if (!meta) return;
  const messageId = meta.message_id;
  const hadApproval = Boolean(meta.approval_id || meta.tool_request);
  delete meta.approval_running;
  meta.approval_id = "";
  meta.tool_request = null;
  delete meta.approval_expires_at;
  delete meta.approval_deadline;
  if (hadApproval && conversationIdForSave && messageId) {
    clearStoredApproval(conversationIdForSave, messageId);
  }
}
async function clearStoredApproval(id, messageId) {
  try {
    await fetch(`/api/history/${encodeURIComponent(id)}/approvals/clear`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message_id: messageId }),
    });
  } catch (error) {
    // Best effort: the token is single-use on the server anyway, so a failed
    // cleanup only leaves a button that answers 403.
  }
}
// Model of the last reply shown in the open chat. It resets on every full
// re-render so the divider is rebuilt from the saved messages in order.
let lastRenderedModel = null;
function modelDisplayName(id) {
  const value = String(id || "");
  if (!value) return "";
  // Prefer the cached name: the picker only holds the shortlisted models, so a
  // hidden model would otherwise fall back to its raw id here.
  const cached = chatModelNameById.get(value);
  if (cached) return cached;
  // The model selector is the one source of readable names, so a divider
  // shows the same label the user picked instead of the provider's raw id.
  const match = currentChatModels.find(
    (model) => (model.id || model) === value,
  );
  return match ? String(match.name || match.id || match) : value;
}
function addModelDivider(model) {
  const divider = document.createElement("div");
  divider.className = "session-divider model-divider";
  divider.dataset.model = model;
  const span = document.createElement("span");
  span.textContent = t("chat.modelChanged", {
    model: modelDisplayName(model),
  });
  divider.appendChild(span);
  $("messages").appendChild(divider);
}
function refreshModelDividers() {
  // The model list can arrive after the conversation is drawn (a reload, or a
  // slow provider): relabel the dividers instead of re-rendering the chat.
  document
    .querySelectorAll("#messages .model-divider[data-model]")
    .forEach((divider) => {
      const span = divider.querySelector("span");
      if (!span) return;
      span.textContent = t("chat.modelChanged", {
        model: modelDisplayName(divider.dataset.model),
      });
    });
}
function attachmentKindLabel(kind) {
  return t(`attachment.kind${kind.charAt(0).toUpperCase()}${kind.slice(1)}`);
}
function formatAttachmentSize(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return "";
  if (bytes < 1024) return t("attachment.bytes", { size: Math.round(bytes) });
  if (bytes < 1024 * 1024)
    return t("attachment.kb", {
      size: (bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0),
    });
  return t("attachment.mb", { size: (bytes / (1024 * 1024)).toFixed(1) });
}
function attachmentMetaParts(attachment, name, sizeBytes) {
  const badge = document.createElement("span");
  badge.className = "message-attachment-badge";
  badge.textContent = attachmentKindLabel(attachmentKind(attachment));
  const label = document.createElement("span");
  label.className = "message-attachment-name";
  label.textContent = name;
  const parts = [badge, label];
  const size = formatAttachmentSize(sizeBytes);
  if (size) {
    const sizeEl = document.createElement("span");
    sizeEl.className = "message-attachment-size";
    sizeEl.textContent = size;
    parts.push(sizeEl);
  }
  return parts;
}
function openAttachmentPreview(src, name) {
  const opener = document.activeElement;
  const viewer = document.createElement("div");
  viewer.className = "attachment-viewer";
  viewer.setAttribute("role", "dialog");
  viewer.setAttribute("aria-modal", "true");
  viewer.setAttribute("aria-label", name);
  const image = document.createElement("img");
  image.src = src;
  image.alt = name;
  const close = document.createElement("button");
  close.type = "button";
  close.className = "attachment-viewer-close";
  close.textContent = "×";
  close.setAttribute("aria-label", t("common.close"));
  close.title = t("common.close");
  const dismiss = () => {
    viewer.remove();
    document.removeEventListener("keydown", onKey);
    if (opener?.focus) opener.focus();
  };
  const onKey = (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      dismiss();
    }
    if (event.key === "Tab") {
      // Keep Tab navigation inside the viewer: the close button is the only
      // focusable element, so cycle focus back to it.
      event.preventDefault();
      close.focus();
    }
  };
  close.addEventListener("click", dismiss);
  viewer.addEventListener("click", (event) => {
    if (event.target === viewer) dismiss();
  });
  document.addEventListener("keydown", onKey);
  viewer.append(image, close);
  document.body.appendChild(viewer);
  close.focus();
}
function attachmentFallbackCard(attachment, name, sizeBytes) {
  // A format the browser cannot decode (HEIC is the common one) still needs a
  // readable card: type badge, file name and size instead of a broken image.
  const card = document.createElement("div");
  card.className = "message-attachment-card message-attachment-file";
  const head = document.createElement("div");
  head.className = "message-attachment-head";
  head.append(...attachmentMetaParts(attachment, name, sizeBytes));
  card.appendChild(head);
  return card;
}
function renderMessageAttachment(attachment) {
  const kind = attachmentKind(attachment);
  const name = String(attachment.name || t("attachment.kindFile"));
  const sizeBytes = attachmentSize(attachment);
  const mime = String(attachment.mime_type || "");
  const dataUrl = attachment.data
    ? `data:${mime};base64,${attachment.data}`
    : "";
  if (kind === "image") {
    // The picture is the message, so it carries no file name or size line.
    const preview = attachment.thumbnail || dataUrl;
    if (!preview) return attachmentFallbackCard(attachment, name, sizeBytes);
    const figure = document.createElement("figure");
    figure.className = "message-attachment-card message-attachment-image";
    const image = document.createElement("img");
    image.src = preview;
    image.alt = name;
    image.loading = "lazy";
    image.addEventListener("error", () => {
      // The browser cannot render this format, so fall back to a file card
      // with the name visible in both the composer and the sent message. It
      // keeps the picture's own block above the text bubble.
      const card = attachmentFallbackCard(attachment, name, sizeBytes);
      card.classList.add("message-attachment-standalone");
      figure.replaceWith(card);
    });
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("aria-label", name);
    button.addEventListener("click", () =>
      openAttachmentPreview(dataUrl || preview, name),
    );
    button.appendChild(image);
    figure.appendChild(button);
    const edit = document.createElement("button");
    edit.type = "button";
    edit.className = "message-attachment-edit";
    edit.setAttribute("aria-label", t("imageEdit.editSent"));
    edit.title = t("imageEdit.editSent");
    edit.innerHTML = ICONS.edit;
    edit.addEventListener("click", () => void openImageEditor(attachment, "composer"));
    figure.appendChild(edit);
    return figure;
  }
  if (kind === "audio" || kind === "video") {
    const card = document.createElement("div");
    card.className = "message-attachment-card message-attachment-file";
    const head = document.createElement("div");
    head.className = "message-attachment-head";
    head.append(...attachmentMetaParts(attachment, name, sizeBytes));
    card.appendChild(head);
    if (dataUrl) {
      const media = document.createElement(kind);
      media.controls = true;
      media.preload = "metadata";
      media.src = dataUrl;
      if (kind === "video") media.playsInline = true;
      card.appendChild(media);
    }
    return card;
  }
  if (kind === "code" || kind === "text") {
    const details = document.createElement("details");
    details.className = "message-attachment-card message-attachment-file";
    const summary = document.createElement("summary");
    summary.append(...attachmentMetaParts(attachment, name, sizeBytes));
    const content = String(attachment.content ?? "");
    const lines = content ? content.split(/\r?\n/).length : 0;
    if (lines) {
      const linesEl = document.createElement("span");
      linesEl.className = "message-attachment-lines";
      linesEl.textContent = t("attachment.lines", { count: lines });
      summary.appendChild(linesEl);
    }
    details.appendChild(summary);
    if (content) {
      const code = document.createElement("pre");
      code.className = "message-attachment-code";
      const limit = 8000;
      code.textContent =
        content.length > limit ? content.slice(0, limit) : content;
      details.appendChild(code);
      if (content.length > limit) {
        const note = document.createElement("span");
        note.className = "message-attachment-note";
        note.textContent = attachment.truncated
          ? t("attachment.truncatedNote", {
              shown: attachment.shown_chars,
              total: attachment.total_chars,
            })
          : t("attachment.previewTruncated");
        details.appendChild(note);
      }
    }
    return details;
  }
  const card = document.createElement("div");
  card.className = "message-attachment-card message-attachment-file";
  const head = document.createElement("div");
  head.className = "message-attachment-head";
  head.append(...attachmentMetaParts(attachment, name, sizeBytes));
  card.appendChild(head);
  if (attachment.metadata_only) {
    const note = document.createElement("span");
    note.className = "message-attachment-note";
    note.textContent = t("attachment.metadataOnly");
    card.appendChild(note);
  }
  return card;
}
function messageDisplayText(role, content) {
  // The approval marker is stored exactly as the server wrote it, because the
  // server compares that text to tell which turns must never be replayed to the
  // model. The page shows it in the reader's language instead of the raw
  // English marker, so a Thai chat does not switch language mid-bubble.
  const marker = String(
    (document.body && document.body.dataset.approvalPlaceholder) || "",
  ).trim();
  const value = String(content ?? "");
  if (role !== "assistant" || !marker || value.trim() !== marker) return value;
  return t("tool.approvalPlaceholder");
}
function addMessage(role, content, meta = null, messageIndex = null) {
  // An automatic turn (such as the continuation after the work offer) is
  // context for the model, not something the user typed: it is sent and
  // stored but never drawn in the transcript.
  if (
    role === "user" &&
    (meta?.hidden || isAutomaticUserPrompt(content, I18N))
  ) {
    return;
  }
  // A tool result is context for the model, not a prompt the user typed. The
  // live status line already reports the work, so it never enters the
  // transcript.
  if (role === "user" && meta?.tool_result) {
    return;
  }
  // A stored stop marker draws the same divider the live cancel path shows.
  if (role === "divider") {
    $("messages").appendChild(userStopDivider());
    return;
  }
  // A reply from another model is a boundary in the conversation: mark it once
  // so a new model is never mistaken for the previous one. An approval prompt
  // is page text, not a reply, so it does not open a section of its own.
  const approvalPrompt = Boolean(meta?.approval_id && meta?.tool_request);
  if (role === "assistant" && meta?.model && !approvalPrompt) {
    const model = String(meta.model);
    if (lastRenderedModel && model !== lastRenderedModel) addModelDivider(model);
    lastRenderedModel = model;
  }
  const el = document.createElement("div");
  el.className = `message ${role}`;
  // A reply drawn here is the answer itself, so it gets no bubble. The helper
  // cards (command result, typing indicator, live status) are built elsewhere.
  if (role === "assistant") el.classList.add("answer");
  // Tool rows a saved answer kept sit above its text, where the live card was.
  if (role === "assistant" && Array.isArray(meta?.steps) && meta.steps.length) {
    el.appendChild(renderMessageSteps(meta.steps, t));
  }
  const text = document.createElement("div");
  text.className = "message-text";
  text.textContent = messageDisplayText(role, content);
  el.appendChild(text);
  if (role === "assistant" && String(meta?.reasoning || "").trim()) {
    // A thinking model can return its reasoning. Keep it above the answer in a
    // collapsed block, so the reply is still the first thing the eye finds.
    const thinking = document.createElement("details");
    thinking.className = "message-reasoning";
    const summary = document.createElement("summary");
    summary.textContent = t("chat.reasoningTitle");
    const reasoning = document.createElement("div");
    reasoning.className = "message-reasoning-text";
    reasoning.textContent = String(meta.reasoning).trim();
    thinking.append(summary, reasoning);
    el.insertBefore(thinking, text);
  }
  // A sent file is its own block above the bubble, so the text bubble holds
  // only the words and the file (picture, player or card) keeps its own size.
  let attachmentCard = null;
  if (role === "user" && meta?.attachment?.name) {
    attachmentCard = renderMessageAttachment(meta.attachment);
    attachmentCard.classList.add("message-attachment-standalone");
  }
  if (role === "user" && meta?.skill) {
    const skill = document.createElement("small");
    skill.className = "message-attachment";
    skill.textContent = `🧩 ${meta.skill}`;
    el.appendChild(skill);
  }
  if (role === "assistant" && meta?.question_request) {
    el.appendChild(renderQuestionCard(meta));
  }
  if (role === "assistant" && meta?.work_offer) {
    const offer = renderWorkOfferCard(meta);
    if (offer) el.appendChild(offer);
  }
  const approvalRunning = Boolean(meta?.approval_running);
  if (
    role === "assistant" &&
    meta?.tool_request &&
    meta?.approval_id &&
    !isApprovalExpired(meta)
  ) {
    const approval = document.createElement("button");
    approval.type = "button";
    approval.className = "tool-approval";
    approval.textContent = approvalRunning
      ? t("tool.working")
      : t("tool.approve", {
          name: meta.tool_request.name,
        });
    approval.disabled = approvalRunning;
    approval.toolRequest = meta.tool_request;
    approval.approvalId = meta.approval_id;
    approval.messageMeta = meta;
    if (meta.message_id) approval.dataset.messageId = meta.message_id;
    approval.addEventListener("click", approveToolRequest);
    if (!approvalRunning) scheduleApprovalExpiry(meta, approval);
    el.appendChild(approval);
    // The card shows the redacted copy; the raw request is what the approve
    // button sends back, so it must stay untouched.
    const args = (meta.tool_request_display || meta.tool_request).arguments || {};
    const summary = args.command || args.path || "";
    // A settings change carries neither a command nor a path, so the approval
    // card lists the keys and their new values instead of an empty detail.
    const settingsArg =
      args.settings && typeof args.settings === "object" ? args.settings : null;
    const settingsPreview = settingsArg
      ? `${t("tool.settingsChangeLabel")}\n${Object.entries(settingsArg)
          .map(([key, value]) =>
            `${key}: ${
              typeof value === "string" ? value : JSON.stringify(value)
            }`.slice(0, 300),
          )
          .join("\n")}`
      : "";
    if (summary || args.content || settingsPreview) {
      const detail = document.createElement("small");
      detail.className = "tool-approval-detail";
      const content = String(args.content || "");
      const preview = content
        ? `${t("tool.contentLabel")}\n${content.slice(0, 500)}${content.length > 500 ? "…" : ""}`
        : "";
      detail.textContent = [summary, settingsPreview, preview]
        .filter(Boolean)
        .join("\n");
      el.appendChild(detail);
    }
  }
  if (role === "assistant" && meta) {
    const details = document.createElement("small");
    details.className = "message-meta";
    details.textContent = `${formatUsage(meta.duration_ms, meta.usage, meta.model, meta.steps)}${meta.fallback_used ? t("chat.fallbackUsed", { model: meta.fallback_used }) : ""}`;
    el.appendChild(details);
  }
  if (role === "user" || role === "assistant") {
    const actions = document.createElement("div");
    actions.className = "message-actions";
    const copyButton = document.createElement("button");
    copyButton.type = "button";
    copyButton.className = "message-action";
    const copyLabel = t(
      role === "user" ? "message.copyPrompt" : "message.copyAnswer",
    );
    copyButton.setAttribute("aria-label", copyLabel);
    copyButton.title = copyLabel;
    copyButton.innerHTML = ICONS.copy;
    copyButton.addEventListener("click", () =>
      copyMessageText(
        role === "assistant" && Array.isArray(meta?.steps) && meta.steps.length
          ? `${stepsCopyText(meta.steps, t)}\n\n${content}`
          : content,
      ),
    );
    actions.appendChild(copyButton);
    if (role === "user" && Number.isInteger(messageIndex)) {
      const editButton = document.createElement("button");
      editButton.type = "button";
      editButton.className = "message-action";
      const editLabel = t("message.editPrompt");
      editButton.setAttribute("aria-label", editLabel);
      editButton.title = editLabel;
      editButton.innerHTML = ICONS.edit;
      editButton.addEventListener("click", () =>
        openMessageEditor(messageIndex),
      );
      actions.appendChild(editButton);
    }
    el.appendChild(actions);
  }
  const list = $("messages");
  if (attachmentCard) list.appendChild(attachmentCard);
  list.appendChild(el);
  list.scrollTop = list.scrollHeight;
}
async function copyMessageText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
    } else {
      // Plain HTTP on the LAN is not a secure context, so use the legacy path.
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      const copied = document.execCommand("copy");
      area.remove();
      if (!copied) throw new Error("copy failed");
    }
    showNotice(t("message.copied"));
  } catch (error) {
    showNotice(t("message.copyFailed"), true);
  }
}
let editingMessageIndex = null;
function openMessageEditor(index) {
  const message = messages[index];
  if (!message || message.role !== "user") return;
  editingMessageIndex = index;
  $("message-modal-input").value = message.content || "";
  $("message-modal").classList.add("open");
  $("message-modal-input").focus();
  $("message-modal-input").select();
}
function closeMessageEditor() {
  $("message-modal").classList.remove("open");
  editingMessageIndex = null;
}
async function saveMessageEdit() {
  const confirmButton = $("message-modal-confirm");
  if (editingMessageIndex === null || confirmButton.disabled) return;
  const nextText = $("message-modal-input").value.trim();
  if (!nextText) {
    showNotice(t("message.editEmpty"), true);
    return;
  }
  if (chatBusy) {
    showNotice(t("message.editBusy"), true);
    return;
  }
  confirmButton.disabled = true;
  try {
  const index = editingMessageIndex;
  const prefix = messages.slice(0, index);
  const targetConversationId = conversationId;
  // Editing a prompt that is already covered by the briefing makes the summary
  // wrong, so the compressed context starts over from the edit.
  if (contextCompaction && index < Number(contextCompaction.through)) {
    contextCompaction = null;
  }
  // The chat is named after its first question, so editing that question must
  // rename the conversation too.
  const editsFirstQuestion = !prefix.some(
    (message) => message.role === "user",
  );
  const previousTitle = conversationTitle;
  if (targetConversationId) {
    // Drop queued retries first so loadHistoryList() inside updateHistory()
    // cannot write the removed answers back.
    pendingHistoryAppends.delete(targetConversationId);
    try {
      await updateHistory(targetConversationId, {
        messages: prefix.map(historyMessagePayload),
        compaction: contextCompaction,
        compaction_count: compactionCount,
      });
    } catch (error) {
      showNotice(t("message.editFailed"), true);
      return;
    }
  }
  messages.splice(0, messages.length, ...prefix);
  persistedMessageCount = prefix.length;
  failedSend = null;
  closeMessageEditor();
  renderMessages();
  refreshContextReport();
  if (targetConversationId && editsFirstQuestion) {
    // Runs beside the new answer, so the summary does not delay the reply.
    const renamed = refreshTitleAfterPromptEdit(
      targetConversationId,
      nextText,
      previousTitle,
    );
    if (renamed) renamed.catch(() => {});
  }
  // The old answer went away with the edited prompt, so ask the AI again
  // right away instead of only putting the text back in the composer.
  await sendChatMessage(nextText, null, nextText);
  } finally {
    confirmButton.disabled = false;
  }
}
$("message-modal-cancel").addEventListener("click", closeMessageEditor);
$("message-modal-confirm").addEventListener("click", saveMessageEdit);
$("message-modal").addEventListener("click", (event) => {
  if (event.target === $("message-modal")) closeMessageEditor();
});
function addTypingIndicator(startedAt = null) {
  removeTypingIndicator();
  const el = document.createElement("div");
  el.className = "message assistant typing-indicator";
  el.setAttribute("role", "status");
  el.setAttribute("aria-live", "polite");
  el.setAttribute("aria-label", t("chat.typingThinking"));

  const avatar = document.createElement("span");
  avatar.className = "typing-avatar";
  avatar.setAttribute("aria-hidden", "true");
  avatar.textContent = "✦";

  const dots = document.createElement("span");
  dots.className = "typing-dots";
  dots.setAttribute("aria-hidden", "true");
  for (let i = 0; i < 3; i += 1) {
    dots.appendChild(document.createElement("span"));
  }

  const label = document.createElement("span");
  label.className = "typing-label";
  label.textContent = t("chat.typingThinking");

  const elapsed = document.createElement("span");
  elapsed.className = "typing-elapsed";
  elapsed.setAttribute("aria-hidden", "true");

  el.append(avatar, dots, label, elapsed);
  $("messages").appendChild(el);
  $("messages").scrollTop = $("messages").scrollHeight;
  $("messages").setAttribute("aria-busy", "true");
  $("send").classList.add("is-loading");

  // Wall-clock time, not performance.now(): a reload restores the same turn
  // and its elapsed time from the stored start.
  const started = Number(startedAt) || Date.now();
  el.dataset.startedAt = String(started);
  const update = () => {
    const seconds = Math.max(0, Math.round((Date.now() - started) / 1000));
    const key =
      seconds >= 25
        ? "chat.typingStillWorking"
        : seconds >= 7
          ? "chat.typingWorking"
          : "chat.typingThinking";
    if (label.dataset.key !== key) {
      label.dataset.key = key;
      label.textContent = t(key);
      el.setAttribute("aria-label", t(key));
    }
    elapsed.textContent =
      seconds >= 2 ? t("chat.typingElapsed", { seconds }) : "";
  };
  update();
  typingTicker = setInterval(update, 1000);
  typingIndicator = el;
  return el;
}
function removeTypingIndicator() {
  if (typingTicker) {
    clearInterval(typingTicker);
    typingTicker = null;
  }
  if (typingIndicator) {
    typingIndicator.remove();
    typingIndicator = null;
  }
  $("messages").removeAttribute("aria-busy");
  $("send").classList.remove("is-loading");
}
async function approveToolRequest(event) {
  const button = event.currentTarget;
  const meta = button.messageMeta;
  const targetConversationId = conversationId;
  if (isApprovalExpired(meta)) {
    // The deadline passed while the chat stayed open: never send a request the
    // server is going to reject.
    button.disabled = true;
    button.textContent = t("tool.expired");
    clearApprovalState(meta, targetConversationId);
    return;
  }
  button.disabled = true;
  button.textContent = t("tool.working");
  // Keep the in-flight state on the message: a language switch or a history
  // refresh rebuilds the button, and it must not come back enabled with a
  // token this request is already spending.
  if (meta) meta.approval_running = true;
  // The result belongs to the chat that was open when the tool finished, so
  // hold the session and conversation until then.
  const sessionToken = chatSessionToken;
  try {
    const request = button.toolRequest;
    const response = await fetch("/api/tools/execute", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: request.name,
        arguments: request.arguments,
        approval_id: button.approvalId,
        conversation_id: targetConversationId,
      }),
    });
    const data = await response.json();
    if (!response.ok || !data.ok) {
      // The server reports the real failure in detail; the generic error text
      // alone never says why (a wrong job id, a rejected command).
      const error = new Error(data.detail || data.error || t("tool.error"));
      // 403 is a rejected or already used token. A 400 is fatal too when the
      // server reports that the token was consumed before the tool failed.
      error.consumed = Boolean(data.approval_consumed);
      error.fatal = response.status === 403 || error.consumed;
      throw error;
    }
    if (meta) delete meta.approval_running;
    // The token is single-use; drop it from the message and from the saved
    // record so a re-render or a reopened conversation cannot offer it again.
    clearApprovalState(meta, targetConversationId);
    const liveButton = renderedApprovalButton(meta) || button;
    liveButton.textContent = t("tool.done");
    liveButton.disabled = true;
    if (
      sessionToken !== chatSessionToken ||
      conversationId !== targetConversationId
    ) {
      // Another chat was opened while the tool ran: leave its composer alone.
      return;
    }
    const resultText =
      `${t("tool.resultPrefix")}\n${JSON.stringify(data.result, null, 2)}`;
    if (chatBusy) {
      // Another turn is still running: keep the result in the composer so it is
      // not lost, and remember that the next send carries it.
      $("input").value = resultText;
      resizeInput();
      updateSendState();
      pendingToolResult = { name: request.name };
      return;
    }
    // Send the output directly instead of parking the raw JSON in the composer:
    // the turn becomes a compact tool card, and the server continues the task
    // from it instead of starting a new conversation.
    pendingToolResult = { name: request.name };
    await sendChatMessage(resultText);
  } catch (error) {
    if (meta) delete meta.approval_running;
    button.disabled = Boolean(error.fatal);
    // A consumed approval whose tool then failed carries the real tool error;
    // show it and ask for a new approval instead of the expired label.
    button.textContent = error.consumed
      ? t("tool.failedAfterApproval", { message: error.message })
      : error.fatal
        ? t("tool.expired")
        : t("tool.retry", { message: error.message });
    if (error.fatal) clearApprovalState(meta, targetConversationId);
  }
}
function renderQuestionCard(meta) {
  const card = document.createElement("div");
  card.className = "question-card";
  (meta.question_request.options || []).forEach((option) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "question-option";
    button.textContent = option;
    button.addEventListener("click", () => answerQuestion(meta, card, String(option)));
    card.appendChild(button);
  });
  // The composer still works, so a choice the AI did not think of stays open.
  const hint = document.createElement("small");
  hint.className = "question-hint";
  hint.textContent = t("tool.questionHint");
  card.appendChild(hint);
  return card;
}
async function answerQuestion(meta, card, answer) {
  if (awaitingToolApproval()) {
    // The earlier approval must be answered before the answer starts a turn.
    showNotice(t("queue.approvalPending"), true);
    return;
  }
  // The answer bubble shows the pick, so the card goes as soon as one is made.
  card.remove();
  // A question is answered once: drop it from the message and the saved copy so
  // a reload or reopening the conversation cannot offer it again.
  meta.question_request = null;
  const sourceConversation = conversationId;
  if (meta.message_id && sourceConversation) {
    await clearStoredApproval(sourceConversation, meta.message_id);
  }
  if (chatBusy) {
    // Another turn is still running: keep the answer in the composer so it is
    // not lost, and remember that the next send carries it.
    $("input").value = answer;
    resizeInput();
    updateSendState();
    pendingQuestionAnswer = true;
    return;
  }
  // Another conversation was opened while the saved copy was cleared.
  if (sourceConversation !== conversationId) return;
  pendingQuestionAnswer = true;
  await sendChatMessage(answer);
}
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
      hideSettingsBanner();
      loadSettings();
      loadAuthSessions();
      loadServerStatus();
    }
    if (button.dataset.view === "connectors") {
      loadConnectors();
      connectorRefresh.start();
    } else {
      connectorRefresh.stop();
    }
    if (button.dataset.view === "schedule") {
      loadSchedules();
      startScheduleRefresh();
    } else {
      stopScheduleRefresh();
    }
    if (button.dataset.view === "memory") loadMemory();
    // The dashboard reads the ledger on every visit so the totals are current
    // after a chat turn or a scheduled job.
    if (button.dataset.view === "usage") loadUsage();
    if (button.dataset.view === "logs") {
      loadLogs();
      logsRefresh.start();
    } else {
      logsRefresh.stop();
    }
    updateLogsScrollTopVisibility();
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
      loadUpdateState({ quiet: true });
    }
    // The model panel reads the provider list, so it loads when opened.
    if (button.dataset.settingsSection === "models") {
      loadVisibleModels();
    }
  });
});
// The two tabs are exclusive: anything an agent did (chat turn, tool call,
// provider request, scheduled run, Discord reply) belongs to the agent log and
// never appears in the system log.
function isAgentLog(item) {
  const event = String((item && item.event) || "");
  return AGENT_LOG_PREFIXES.some((prefix) => event.startsWith(prefix));
}
function systemLogs() {
  return currentLogs.filter((item) => !isAgentLog(item));
}
function agentLogs() {
  return currentLogs.filter(isAgentLog);
}
function renderLogFilterState() {
  $("logs-system-count").textContent = String(systemLogs().length);
  $("logs-agent-count").textContent = String(agentLogs().length);
  document.querySelectorAll("[data-logs-filter]").forEach((button) => {
    const active = button.dataset.logsFilter === logsFilter;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", active ? "true" : "false");
  });
  $("logs-filter-hint").textContent = t(
    logsFilter === "agent" ? "logs.agentHint" : "logs.systemHint",
  );
}
// The log list scrolls inside the card on desktop, while on a phone the whole
// page container scrolls, so the jump-up button resets every scroller it can
// be inside of and shows itself only once the reader has scrolled down a bit.
const LOGS_SCROLL_TOP_THRESHOLD = 240;
function logsScrollContainers() {
  return [$("logs-list"), $("logs-view"), document.querySelector(".content")].filter(Boolean);
}
function updateLogsScrollTopVisibility() {
  const button = $("logs-scroll-top");
  if (!button) return;
  // The button lives outside the log card (a card that has a backdrop-filter
  // and a transform would become its containing block and push it off-screen),
  // so it has to hide itself when another view is open.
  const logsOpen = $("logs-view").classList.contains("active");
  const scrolled = logsScrollContainers().some(
    (element) => element.scrollTop > LOGS_SCROLL_TOP_THRESHOLD,
  );
  button.hidden = !(logsOpen && scrolled);
}
function scrollLogsToTop() {
  const smooth = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  logsScrollContainers().forEach((element) => {
    element.scrollTo({ top: 0, behavior: smooth ? "smooth" : "auto" });
  });
}
function renderLogs() {
  renderLogsContent();
  updateLogsScrollTopVisibility();
}
function renderLogsContent() {
  const list = $("logs-list");
  renderLogFilterState();
  if (logsError) {
    list.innerHTML = `<p class="hint">${escapeHtml(t("logs.loadError", { message: logsError }))}</p>`;
    return;
  }
  if (!logsLoaded) {
    list.innerHTML = `<p class="hint">${escapeHtml(t("logs.loading"))}</p>`;
    return;
  }
  const visibleLogs = logsFilter === "agent" ? agentLogs() : systemLogs();
  if (!visibleLogs.length) {
    list.innerHTML = `<p class="hint">${escapeHtml(t(logsFilter === "agent" ? "logs.agentEmpty" : "logs.systemEmpty"))}</p>`;
    return;
  }
  list.innerHTML = visibleLogs
    .slice()
    .reverse()
    .map((item) => {
      const details = Object.entries(item.details || {})
        .map(([key, value]) => `${key}: ${value}`)
        .join(" · ");
      const lineNumber = visibleLogs.length - visibleLogs.indexOf(item);
      return `<div class="log-row ${escapeHtml(item.event || "")}">
        <span class="log-number">${lineNumber}</span>
        <span class="log-command"><span class="log-prompt">$</span> <strong>${escapeHtml(item.event || "event")}</strong> <span class="log-time">${escapeHtml(item.time || "")}</span></span>
        <span class="log-message">${escapeHtml(item.message || "")}</span>
        ${details ? `<span class="log-details">${escapeHtml(details)}</span>` : ""}
      </div>`;
    })
    .join("");
}
document.querySelectorAll("[data-logs-filter]").forEach((button) => {
  button.addEventListener("click", () => {
    logsFilter = button.dataset.logsFilter;
    renderLogs();
  });
});
logsScrollContainers().forEach((element) => {
  element.addEventListener("scroll", updateLogsScrollTopVisibility, { passive: true });
});
$("logs-scroll-top").addEventListener("click", scrollLogsToTop);
let logsLoadInFlight = false;
let logsLoadGeneration = 0;
async function loadLogs() {
  if (logsLoadInFlight) return;
  logsLoadInFlight = true;
  const generation = logsLoadGeneration;
  logsError = "";
  if (!logsLoaded) renderLogs();
  try {
    let after = logsLastSeq;
    let response = await fetch(
      after === null ? "/api/logs" : `/api/logs?after=${after}`,
    );
    let data = await response.json();
    let newest = typeof data.last_seq === "number" ? data.last_seq : null;
    if (after !== null && (newest === null || newest < after)) {
      // The server restarted and its counter began again, so a tail would miss
      // the lines it wrote since. Read the whole list instead.
      after = null;
      response = await fetch("/api/logs");
      data = await response.json();
      newest = typeof data.last_seq === "number" ? data.last_seq : null;
    }
    if (generation !== logsLoadGeneration) return;
    const incoming = Array.isArray(data.items) ? data.items : [];
    if (after === null) {
      // First load, an older server, or a restarted server: replace the list.
      currentLogs = incoming;
    } else if (incoming.length) {
      // Append only the lines that arrived since the last load.
      currentLogs = currentLogs.concat(incoming);
    }
    if (newest !== null) logsLastSeq = newest;
    if (currentLogs.length > LOG_WINDOW) {
      currentLogs = currentLogs.slice(-LOG_WINDOW);
    }
    logsLoaded = true;
  } catch (error) {
    if (generation !== logsLoadGeneration) return;
    logsError = error.message;
  } finally {
    if (generation === logsLoadGeneration) logsLoadInFlight = false;
  }
  if (generation === logsLoadGeneration) renderLogs();
}
$("refresh-logs").addEventListener("click", loadLogs);
$("save-logs").addEventListener("click", async () => {
  try {
    const response = await fetch("/api/logs");
    const data = await response.json();
    const items = Array.isArray(data.items) ? data.items : currentLogs;
    const blob = new Blob([JSON.stringify(items, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `ai-web-log-${new Date().toISOString().replace(/[:.]/g, "-")}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  } catch (error) {
    const button = $("save-logs");
    button.textContent = t("logs.saveFailed");
    setTimeout(() => {
      button.textContent = t("logs.saveFile");
    }, 2500);
  }
});
$("delete-logs").addEventListener("click", async () => {
  if (
    !(await confirmDialog({
      title: t("common.confirmTitle"),
      text: t("logs.deleteConfirm"),
      confirmLabel: t("common.confirm"),
    }))
  )
    return;
  const button = $("delete-logs");
  button.disabled = true;
  try {
    logsLoadGeneration += 1;
    logsLoadInFlight = false;
    const response = await fetch("/api/logs", { method: "DELETE" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "delete failed");
    currentLogs = [];
    logsLastSeq = 0;
    logsLoaded = true;
    renderLogs();
  } catch (error) {
    button.textContent = t("logs.deleteFailed");
    setTimeout(() => {
      button.textContent = t("logs.delete");
    }, 2500);
  } finally {
    button.disabled = false;
  }
});
$("chat-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const content = $("input").value.trim();
  if ((!content && !pendingAttachment) || attachmentPreparing) return;
  // This page's turn or another device's turn in the open conversation: one
  // turn at a time keeps the saved transcript in one order, so a new task
  // waits in the queue and starts when the running turn settles. A waiting
  // tool approval is unfinished work too.
  const busy =
    chatBusy ||
    Boolean(taskQueueRunning) ||
    Boolean(runningTurnFor(liveWorkState.turns, conversationId)) ||
    awaitingToolApproval();
  if (busy) {
    // Slash commands change settings at once, so they cannot wait in a queue.
    if (content.startsWith("/") && !pendingAttachment) {
      hideSlashMenu();
      showNotice(t("queue.commandBusy"), true);
      return;
    }
    const blockedAttachment = attachmentProviderUnsupported();
    if (blockedAttachment) {
      showNotice(
        t("attachment.providerUnsupported", {
          name: blockedAttachment.name,
          mime: blockedAttachment.mime_type,
        }),
        true,
      );
      return;
    }
    if (queueChatMessage(content)) {
      hideSlashMenu();
      void requestNotificationPermission();
    }
    return;
  }
  hideSlashMenu();
  void requestNotificationPermission();
  if (content.startsWith("/") && !pendingAttachment) {
    const submittedInput = $("input").value;
    const clearSubmittedInput = () => {
      if ($("input").value !== submittedInput) return false;
      $("input").value = "";
      resizeInput();
      updateSendState();
      return true;
    };
    try {
      const result = await runSlashCommand(content);
      if (result?.send) {
        if (!connectionState.connected) {
          addCommandResult(
            t("slash.statusOff", {
              reason:
                connectionState.reason || t("status.notConnectedReason"),
            }),
            true,
          );
          return;
        }
        await sendChatMessage(result.prompt, result.skills, submittedInput);
      } else if (clearSubmittedInput()) {
        $("input").focus();
      }
    } catch (error) {
      addCommandResult(
        t("slash.switchFailed", { error: error.message }),
        true,
      );
      clearSubmittedInput();
    }
    return;
  }
  await sendChatMessage(content);
});
function resizeInput() {
  const el = $("input");
  el.style.height = "auto";
  el.style.height = `${Math.min(el.scrollHeight, 140)}px`;
  el.style.overflowY = "auto";
}
// Prompt recall with ArrowUp/ArrowDown, kept per chat. Each conversation has
// its own list, seeded from its saved user messages so recall still works after
// reopening it from history.
const PROMPT_HISTORY_LIMIT = 100;
const promptHistories = new Map();
let promptHistoryKey = null;
let promptHistoryOffset = 0;
let promptHistoryDraft = "";
function promptHistoryKeyForCurrentChat() {
  return conversationId ? `chat:${conversationId}` : `session:${chatSessionToken}`;
}
function resetPromptHistoryCursor() {
  promptHistoryOffset = 0;
  promptHistoryDraft = "";
}
function trimPromptHistory(entries) {
  if (entries.length > PROMPT_HISTORY_LIMIT)
    entries.splice(0, entries.length - PROMPT_HISTORY_LIMIT);
  return entries;
}
function promptHistoryEntries() {
  const key = promptHistoryKeyForCurrentChat();
  if (key !== promptHistoryKey) {
    promptHistoryKey = key;
    resetPromptHistoryCursor();
    if (!promptHistories.has(key)) promptHistories.set(key, []);
  }
  return promptHistories.get(key);
}
function rememberPrompt(text) {
  const value = String(text ?? "").trim();
  if (!value) return;
  const entries = promptHistoryEntries();
  if (entries[entries.length - 1] !== value) entries.push(value);
  trimPromptHistory(entries);
  resetPromptHistoryCursor();
}
function seedPromptHistory(recordMessages) {
  const entries = trimPromptHistory(
    (Array.isArray(recordMessages) ? recordMessages : [])
      .filter(
        (message) =>
          message.role === "user" && !message.tool_result && !message.hidden,
      )
      .map((message) => String(message.content ?? "").trim())
      .filter(Boolean),
  );
  promptHistoryKey = promptHistoryKeyForCurrentChat();
  promptHistories.set(promptHistoryKey, entries);
  resetPromptHistoryCursor();
}
// direction 1 walks back to older prompts, -1 walks forward to the draft.
function recallPromptHistory(direction) {
  const input = $("input");
  const entries = promptHistoryEntries();
  if (!entries.length) return false;
  const value = input.value;
  const caret = input.selectionStart ?? value.length;
  if (promptHistoryOffset === 0) {
    if (direction < 0) return false;
    // Start recalling only from the first line so the arrows still move the
    // caret inside a multi-line draft.
    if (value.slice(0, caret).includes("\n")) return false;
    promptHistoryDraft = value;
  } else if (direction < 0) {
    if (value.slice(input.selectionEnd ?? caret).includes("\n")) return false;
  }
  const next = Math.min(
    Math.max(promptHistoryOffset + direction, 0),
    entries.length,
  );
  if (next === promptHistoryOffset) return false;
  promptHistoryOffset = next;
  input.value = next === 0 ? promptHistoryDraft : entries[entries.length - next];
  const end = input.value.length;
  input.setSelectionRange(end, end);
  resizeInput();
  updateSendState();
  return true;
}
$("input").addEventListener("input", () => {
  resetPromptHistoryCursor();
  resizeInput();
  updateSlashMenu();
  updateSendState();
});
$("input").addEventListener("keydown", (event) => {
  if (!$("slash-menu").hidden) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      moveSlashSelection(1);
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      moveSlashSelection(-1);
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      hideSlashMenu();
      return;
    }
    if (event.key === "Tab" || (event.key === "Enter" && !event.shiftKey)) {
      const selected = slashMatches[slashIndex];
      const exact = selected?.name
        ? $("input").value.trim() === `/${selected.name}`
        : false;
      event.preventDefault();
      if (exact) {
        hideSlashMenu();
        $("chat-form").requestSubmit();
      } else {
        applySlashSuggestion();
      }
      return;
    }
  }
  if (
    !event.isComposing &&
    !event.altKey &&
    !event.ctrlKey &&
    !event.metaKey &&
    !event.shiftKey
  ) {
    if (event.key === "ArrowUp" && recallPromptHistory(1)) {
      event.preventDefault();
      return;
    }
    if (event.key === "ArrowDown" && recallPromptHistory(-1)) {
      event.preventDefault();
      return;
    }
  }
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    $("chat-form").requestSubmit();
  } else if (event.key === "Escape") {
    clearPendingSkill();
  }
});
$("slash-menu").addEventListener("mousedown", (event) => {
  const item = event.target.closest("[data-slash-index]");
  if (!item) return;
  event.preventDefault();
  applySlashSuggestion(Number(item.dataset.slashIndex));
});
let attachmentRequestToken = 0;
let attachmentPreparing = false;
let attachmentNoticeKey = "";
let attachmentNoticeParams = null;
function updateAttachmentChip() {
  const chip = $("attachment-chip");
  const thumb = $("attachment-thumb");
  const kind = $("attachment-kind");
  const isImage =
    Boolean(pendingAttachment) && attachmentKind(pendingAttachment) === "image";
  // A thumbnail that could not be generated (HEIC and other formats the
  // browser cannot decode) has no preview; keep the type badge and file name
  // so the chip never becomes an empty box.
  const preview = pendingAttachment?.thumbnail || "";
  const showImagePreview = isImage && Boolean(preview);
  chip.classList.toggle("is-image", showImagePreview);
  if (showImagePreview) {
    thumb.src = preview;
    thumb.alt = pendingAttachment.name || "";
    thumb.hidden = false;
  } else {
    thumb.removeAttribute("src");
    thumb.alt = "";
    thumb.hidden = true;
  }
  if (pendingAttachment) {
    kind.textContent = attachmentKindLabel(attachmentKind(pendingAttachment));
    kind.hidden = showImagePreview;
    $("attachment-name").textContent = showImagePreview
      ? ""
      : pendingAttachment.name +
        (pendingAttachment.truncated
          ? ` · ${t("attachment.truncatedShort")}`
          : "");
    chip.title = pendingAttachment.metadata_only
      ? t("attachment.metadataOnly")
      : pendingAttachment.truncated
        ? t("attachment.truncatedChip")
        : "";
    chip.hidden = false;
    return;
  }
  kind.hidden = true;
  chip.title = "";
  $("attachment-name").textContent = attachmentNoticeKey
    ? t(attachmentNoticeKey, attachmentNoticeParams || {})
    : "";
  chip.hidden = !attachmentNoticeKey;
}
function clearAttachment() {
  // Invalidate any file read still in flight so its result cannot restore a
  // cleared attachment.
  attachmentRequestToken += 1;
  attachmentPreparing = false;
  pendingAttachment = null;
  attachmentNoticeKey = "";
  attachmentNoticeParams = null;
  $("file-input").value = "";
  updateAttachmentChip();
}
function attachmentNotice(key, params = null) {
  pendingAttachment = null;
  attachmentNoticeKey = key;
  attachmentNoticeParams = params;
  updateAttachmentChip();
}
// Image editor for a pending picture: pen, circle, rectangle, arrow, highlighter
// and text draw onto a canvas copy of the picture, so the flattened result is
// the one file the model receives.
const imageEdit = {
  open: false,
  tool: "pen",
  color: "#f43f5e",
  width: 4,
  shapes: [],
  // Shapes removed by undo wait here, so redo can put them back in order.
  undone: [],
  // A crop replaces the base picture, so the stack keeps the previous base.
  crops: [],
  draft: null,
  move: null,
  selected: -1,
  image: null,
  baseUrl: "",
  zoom: 1,
  showOriginal: false,
  // "pending" edits the attachment in the composer, "composer" copies a sent
  // picture back into the composer as a new attachment.
  source: "pending",
  attachment: null,
};
const IMAGE_EDIT_MAX_SIDE = 1600;
const IMAGE_EDIT_ZOOMS = [1, 2, 4];
// Browsers that cannot blur a canvas region get a blocky pixelate instead.
const IMAGE_EDIT_FILTER = (() => {
  const context = document.createElement("canvas").getContext("2d");
  return Boolean(context) && typeof context.filter === "string";
})();
function imageEditCanvas() {
  return $("image-edit-canvas");
}
function imageEditSourceUrl(attachment) {
  if (!attachment?.data) return "";
  const mime = attachment.mime_type || "image/png";
  return `data:${mime};base64,${attachment.data}`;
}
// Strokes and text keep their visual weight on a small picture and on a large
// one, because the canvas holds the picture's own pixels.
function imageEditScale(context) {
  const longest = Math.max(context.canvas.width, context.canvas.height);
  return Math.min(3, Math.max(0.6, longest / 700));
}
function imageEditPaint(context, shape) {
  const x = Math.min(shape.x0, shape.x1);
  const y = Math.min(shape.y0, shape.y1);
  const width = Math.abs(shape.x1 - shape.x0);
  const height = Math.abs(shape.y1 - shape.y0);
  const scale = imageEditScale(context);
  const lineWidth = Math.max(2, shape.width * scale);
  context.save();
  context.lineCap = "round";
  context.lineJoin = "round";
  context.strokeStyle = shape.color;
  context.fillStyle = shape.color;
  context.lineWidth = lineWidth;
  if (shape.tool === "highlight") {
    // A see-through band keeps the text under it readable, the same way a
    // marker works on paper.
    context.fillStyle = imageEditHexToRgba(shape.color, 0.34);
    context.fillRect(x, y, width, height);
  } else if (shape.tool === "circle") {
    context.beginPath();
    context.ellipse(
      x + width / 2,
      y + height / 2,
      Math.max(width / 2, lineWidth / 2),
      Math.max(height / 2, lineWidth / 2),
      0,
      0,
      Math.PI * 2,
    );
    context.stroke();
  } else if (shape.tool === "rect") {
    context.strokeRect(x, y, width, height);
  } else if (shape.tool === "arrow") {
    imageEditArrow(context, shape, lineWidth);
  } else if (shape.tool === "pen") {
    const points = shape.points || [];
    if (points.length < 2) {
      // The first dot of a stroke, drawn before the pointer has moved.
      const first = points[0] || { x, y };
      context.beginPath();
      context.arc(first.x, first.y, lineWidth / 2, 0, Math.PI * 2);
      context.fill();
    } else {
      context.beginPath();
      points.forEach((point, index) => {
        if (index) context.lineTo(point.x, point.y);
        else context.moveTo(point.x, point.y);
      });
      context.stroke();
    }
  } else if (shape.tool === "text") {
    context.font = `600 ${Math.round(16 * scale + shape.width * 4)}px system-ui, sans-serif`;
    context.textBaseline = "top";
    context.fillText(shape.text, shape.x0, shape.y0);
  } else if (shape.tool === "blur") {
    imageEditBlur(context, shape, x, y, width, height);
  } else if (shape.tool === "number") {
    imageEditNumber(context, shape);
  }
  context.restore();
}
function imageEditHexToRgba(hex, alpha) {
  const value = hex.replace("#", "");
  const red = parseInt(value.slice(0, 2), 16) || 0;
  const green = parseInt(value.slice(2, 4), 16) || 0;
  const blue = parseInt(value.slice(4, 6), 16) || 0;
  return `rgba(${red}, ${green}, ${blue}, ${alpha})`;
}
function imageEditArrow(context, shape, lineWidth) {
  const angle = Math.atan2(shape.y1 - shape.y0, shape.x1 - shape.x0);
  const head = Math.max(10, lineWidth * 3.4);
  context.beginPath();
  context.moveTo(shape.x0, shape.y0);
  context.lineTo(shape.x1, shape.y1);
  context.stroke();
  context.beginPath();
  context.moveTo(shape.x1, shape.y1);
  context.lineTo(
    shape.x1 - head * Math.cos(angle - Math.PI / 7),
    shape.y1 - head * Math.sin(angle - Math.PI / 7),
  );
  context.lineTo(
    shape.x1 - head * Math.cos(angle + Math.PI / 7),
    shape.y1 - head * Math.sin(angle + Math.PI / 7),
  );
  context.closePath();
  context.fill();
}
function imageEditLoad(dataUrl) {
  return new Promise((resolve) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => resolve(null);
    image.src = dataUrl;
  });
}
function imageEditBlur(context, shape, x, y, width, height) {
  // A blurred block hides a name, a phone number or a key before the picture
  // leaves the device.
  const base = imageEdit.image;
  if (!base || width < 2 || height < 2) return;
  context.save();
  context.beginPath();
  context.rect(x, y, width, height);
  context.clip();
  if (IMAGE_EDIT_FILTER) {
    context.filter = `blur(${Math.max(4, Math.round(width / 18))}px)`;
    context.drawImage(base, x, y, width, height, x, y, width, height);
    context.filter = "none";
  } else {
    const cell = Math.max(6, Math.round(Math.min(width, height) / 10));
    const small = document.createElement("canvas");
    small.width = Math.max(1, Math.round(width / cell));
    small.height = Math.max(1, Math.round(height / cell));
    small
      .getContext("2d")
      .drawImage(base, x, y, width, height, 0, 0, small.width, small.height);
    context.imageSmoothingEnabled = false;
    context.drawImage(small, 0, 0, small.width, small.height, x, y, width, height);
    context.imageSmoothingEnabled = true;
  }
  context.restore();
}
function imageEditNumber(context, shape) {
  const radius = shape.radius || 16;
  context.save();
  context.fillStyle = shape.color;
  context.beginPath();
  context.arc(shape.x0, shape.y0, radius, 0, Math.PI * 2);
  context.fill();
  context.fillStyle = "#ffffff";
  context.textAlign = "center";
  context.textBaseline = "middle";
  context.font = `700 ${Math.round(radius * 1.15)}px system-ui, sans-serif`;
  context.fillText(String(shape.n), shape.x0, shape.y0 + 1);
  context.restore();
}
function imageEditBounds(shape) {
  if (shape.tool === "pen") {
    const points = shape.points && shape.points.length ? shape.points : [{ x: shape.x0, y: shape.y0 }];
    const xs = points.map((point) => point.x);
    const ys = points.map((point) => point.y);
    const minX = Math.min(...xs);
    const minY = Math.min(...ys);
    return { x: minX, y: minY, w: Math.max(1, Math.max(...xs) - minX), h: Math.max(1, Math.max(...ys) - minY) };
  }
  if (shape.tool === "number") {
    const radius = shape.radius || 16;
    return { x: shape.x0 - radius, y: shape.y0 - radius, w: radius * 2, h: radius * 2 };
  }
  return {
    x: Math.min(shape.x0, shape.x1),
    y: Math.min(shape.y0, shape.y1),
    w: Math.max(1, Math.abs(shape.x1 - shape.x0)),
    h: Math.max(1, Math.abs(shape.y1 - shape.y0)),
  };
}
function imageEditOutline(context, shape) {
  if (!shape) return;
  const bounds = imageEditBounds(shape);
  context.save();
  context.strokeStyle = "#a5b4fc";
  context.lineWidth = Math.max(1, imageEditScale(context) * 1.5);
  context.setLineDash([6, 4]);
  context.strokeRect(bounds.x - 3, bounds.y - 3, bounds.w + 6, bounds.h + 6);
  context.restore();
}
function imageEditHitTest(point) {
  // The newest mark wins when marks overlap.
  for (let index = imageEdit.shapes.length - 1; index >= 0; index -= 1) {
    const bounds = imageEditBounds(imageEdit.shapes[index]);
    const pad = 4;
    if (
      point.x >= bounds.x - pad &&
      point.x <= bounds.x + bounds.w + pad &&
      point.y >= bounds.y - pad &&
      point.y <= bounds.y + bounds.h + pad
    ) {
      return index;
    }
  }
  return -1;
}
function imageEditMoveShape(shape, dx, dy) {
  shape.x0 += dx;
  shape.y0 += dy;
  shape.x1 += dx;
  shape.y1 += dy;
  if (shape.points) {
    shape.points = shape.points.map((point) => ({ x: point.x + dx, y: point.y + dy }));
  }
}
function imageEditDeleteSelected() {
  if (imageEdit.selected < 0) return;
  imageEdit.shapes.splice(imageEdit.selected, 1);
  imageEdit.selected = -1;
  imageEdit.undone = [];
  imageEditRedraw();
  imageEditAnnounce("imageEdit.announceDelete");
}
function imageEditAnnounce(key) {
  $("image-edit-live").textContent = t(key);
}
function imageEditUpdateSize() {
  const canvas = imageEditCanvas();
  $("image-edit-size").textContent = `${canvas.width} × ${canvas.height} px`;
}
function imageEditApplyZoom() {
  const canvas = imageEditCanvas();
  const viewport = $("image-edit-viewport");
  $("image-edit-zoom").textContent = `${imageEdit.zoom}×`;
  if (imageEdit.zoom === 1) {
    canvas.style.width = "";
    canvas.style.height = "";
    canvas.style.maxWidth = "";
    canvas.style.maxHeight = "";
    viewport.scrollTop = 0;
    viewport.scrollLeft = 0;
  } else {
    canvas.style.width = `${canvas.width * imageEdit.zoom}px`;
    canvas.style.height = `${canvas.height * imageEdit.zoom}px`;
    canvas.style.maxWidth = "none";
    canvas.style.maxHeight = "none";
  }
}
function imageEditStepZoom(direction) {
  const index = IMAGE_EDIT_ZOOMS.indexOf(imageEdit.zoom);
  const next = Math.min(
    IMAGE_EDIT_ZOOMS.length - 1,
    Math.max(0, (index < 0 ? 0 : index) + direction),
  );
  imageEdit.zoom = IMAGE_EDIT_ZOOMS[next];
  imageEditApplyZoom();
  imageEditRedraw();
}
async function imageEditCrop(shape) {
  const canvas = imageEditCanvas();
  const x = Math.max(0, Math.round(Math.min(shape.x0, shape.x1)));
  const y = Math.max(0, Math.round(Math.min(shape.y0, shape.y1)));
  const width = Math.min(canvas.width - x, Math.round(Math.abs(shape.x1 - shape.x0)));
  const height = Math.min(canvas.height - y, Math.round(Math.abs(shape.y1 - shape.y0)));
  if (width < 16 || height < 16) return;
  // The crop keeps the marks that were drawn so far, so undo restores the base
  // picture and its marks instead of a second copy of them.
  const full = document.createElement("canvas");
  full.width = canvas.width;
  full.height = canvas.height;
  full.getContext("2d").drawImage(canvas, 0, 0);
  const cropped = document.createElement("canvas");
  cropped.width = width;
  cropped.height = height;
  cropped.getContext("2d").drawImage(full, x, y, width, height, 0, 0, width, height);
  const dataUrl = cropped.toDataURL("image/png");
  const image = await imageEditLoad(dataUrl);
  if (!image) return;
  imageEdit.crops.push({
    baseUrl: imageEdit.baseUrl,
    shapes: imageEdit.shapes,
    width: canvas.width,
    height: canvas.height,
  });
  imageEdit.image = image;
  imageEdit.baseUrl = dataUrl;
  imageEdit.shapes = [];
  imageEdit.undone = [];
  imageEdit.selected = -1;
  canvas.width = width;
  canvas.height = height;
  imageEditApplyZoom();
  imageEditUpdateSize();
  imageEditRedraw();
  imageEditAnnounce("imageEdit.announceCrop");
}
async function imageEditUndoCrop() {
  const entry = imageEdit.crops.pop();
  if (!entry) return;
  const image = await imageEditLoad(entry.baseUrl);
  if (!image) return;
  imageEdit.image = image;
  imageEdit.baseUrl = entry.baseUrl;
  imageEdit.shapes = entry.shapes;
  imageEdit.undone = [];
  imageEdit.selected = -1;
  const canvas = imageEditCanvas();
  canvas.width = entry.width;
  canvas.height = entry.height;
  imageEditApplyZoom();
  imageEditUpdateSize();
  imageEditRedraw();
}
function imageEditDownload() {
  const name = String(imageEdit.attachment?.name || "image").replace(/\.[^.]+$/, "");
  const link = document.createElement("a");
  link.href = imageEditCanvas().toDataURL("image/png");
  link.download = `${name}-edited.png`;
  document.body.appendChild(link);
  link.click();
  link.remove();
}
function imageEditRedraw() {
  const canvas = imageEditCanvas();
  const context = canvas.getContext("2d");
  if (!context) return;
  context.clearRect(0, 0, canvas.width, canvas.height);
  if (imageEdit.image) {
    context.drawImage(imageEdit.image, 0, 0, canvas.width, canvas.height);
  }
  if (!imageEdit.showOriginal) {
    for (const shape of imageEdit.shapes) imageEditPaint(context, shape);
    if (imageEdit.draft) imageEditPaint(context, imageEdit.draft);
    if (imageEdit.selected >= 0) {
      imageEditOutline(context, imageEdit.shapes[imageEdit.selected]);
    }
  }
  $("image-edit-undo").disabled = !imageEdit.shapes.length && !imageEdit.crops.length;
  $("image-edit-redo").disabled = !imageEdit.undone.length;
  $("image-edit-clear").disabled = !imageEdit.shapes.length;
  $("image-edit-zoom-out").disabled = imageEdit.zoom <= IMAGE_EDIT_ZOOMS[0];
  $("image-edit-zoom-in").disabled =
    imageEdit.zoom >= IMAGE_EDIT_ZOOMS[IMAGE_EDIT_ZOOMS.length - 1];
}
function imageEditPoint(event) {
  const canvas = imageEditCanvas();
  const rect = canvas.getBoundingClientRect();
  // The canvas keeps the picture's own pixel size; CSS only scales it down, so
  // the pointer has to be mapped back to that size before drawing.
  const scaleX = canvas.width / (rect.width || canvas.width || 1);
  const scaleY = canvas.height / (rect.height || canvas.height || 1);
  return {
    x: Math.min(canvas.width, Math.max(0, (event.clientX - rect.left) * scaleX)),
    y: Math.min(canvas.height, Math.max(0, (event.clientY - rect.top) * scaleY)),
  };
}
function setImageEditPressed(selector, dataKey, value) {
  document.querySelectorAll(selector).forEach((button) => {
    button.setAttribute(
      "aria-pressed",
      String(button.dataset[dataKey] === String(value)),
    );
  });
}
function setImageEditTool(tool) {
  imageEdit.tool = tool;
  imageEdit.move = null;
  if (tool !== "select") imageEdit.selected = -1;
  setImageEditPressed("[data-image-tool]", "imageTool", imageEdit.tool);
  $("image-edit-text-row").hidden = imageEdit.tool !== "text";
  if (imageEdit.tool === "text") $("image-edit-text").focus();
  if (imageEdit.open) {
    imageEditAnnounce(`imageEdit.${imageEdit.tool}`);
    imageEditRedraw();
  }
}
function undoImageEdit() {
  const shape = imageEdit.shapes.pop();
  if (shape) {
    imageEdit.undone.push(shape);
    imageEdit.selected = -1;
    imageEditRedraw();
    return;
  }
  void imageEditUndoCrop();
}
function redoImageEdit() {
  const shape = imageEdit.undone.pop();
  if (!shape) return;
  imageEdit.shapes.push(shape);
  imageEditRedraw();
}
function setImageEditColor(color) {
  imageEdit.color = color;
  setImageEditPressed("[data-image-color]", "imageColor", imageEdit.color);
}
function setImageEditWidth(width) {
  imageEdit.width = width;
  setImageEditPressed("[data-image-width]", "imageWidth", imageEdit.width);
}
function closeImageEditor() {
  imageEdit.open = false;
  imageEdit.draft = null;
  imageEdit.image = null;
  imageEdit.attachment = null;
  $("image-edit-modal").classList.remove("open");
}
async function openImageEditor(
  attachment = pendingAttachment,
  source = "pending",
) {
  if (!attachment || attachmentKind(attachment) !== "image") return;
  const dataUrl = imageEditSourceUrl(attachment);
  const image = dataUrl ? await imageEditLoad(dataUrl) : null;
  if (!image) return;
  imageEdit.image = image;
  imageEdit.attachment = attachment;
  imageEdit.source = source;
  imageEdit.baseUrl = dataUrl;
  imageEdit.shapes = [];
  imageEdit.undone = [];
  imageEdit.crops = [];
  imageEdit.draft = null;
  imageEdit.move = null;
  imageEdit.selected = -1;
  imageEdit.zoom = 1;
  imageEdit.showOriginal = false;
  $("image-edit-compare").setAttribute("aria-pressed", "false");
  const canvas = imageEditCanvas();
  const naturalWidth = image.naturalWidth || 1;
  const naturalHeight = image.naturalHeight || 1;
  // A very large photo is scaled once on open, so drawing stays responsive and
  // the edited copy still fits the attachment size limit.
  const scale = Math.min(
    1,
    IMAGE_EDIT_MAX_SIDE / Math.max(naturalWidth, naturalHeight),
  );
  canvas.width = Math.max(1, Math.round(naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(naturalHeight * scale));
  $("image-edit-text").value = "";
  $("image-edit-caption").value = "";
  imageEditApplyZoom();
  imageEditUpdateSize();
  setImageEditTool(imageEdit.tool);
  imageEditRedraw();
  $("image-edit-modal").classList.add("open");
  imageEdit.open = true;
  $("image-edit-modal").querySelector("[data-image-tool]").focus();
}
// PNG keeps text crisp; JPEG keeps a large screenshot under the size limit.
function imageEditExport(canvas, asPng) {
  const dataUrl = asPng
    ? canvas.toDataURL("image/png")
    : canvas.toDataURL("image/jpeg", 0.92);
  const encoded = dataUrl.split(",")[1] || "";
  return { dataUrl, encoded, size: Math.round((encoded.length * 3) / 4) };
}
async function applyImageEdit() {
  const attachment = imageEdit.attachment;
  const source = imageEdit.source;
  if (!attachment || (source === "pending" && attachment !== pendingAttachment)) {
    closeImageEditor();
    return;
  }
  const canvas = imageEditCanvas();
  const preferPng = /png/i.test(attachment.mime_type || "");
  let output = imageEditExport(canvas, preferPng);
  if (preferPng && output.size > ATTACHMENT_MAX_BYTES) {
    output = imageEditExport(canvas, false);
  }
  if (!output.encoded || output.size > ATTACHMENT_MAX_BYTES) {
    showNotice(t("attachment.tooLarge", { size: ATTACHMENT_MAX_MB }), true);
    return;
  }
  const caption = $("image-edit-caption").value.trim();
  const edited = {
    name: attachment.name,
    mime_type: output.dataUrl.startsWith("data:image/png")
      ? "image/png"
      : "image/jpeg",
    data: output.encoded,
    size: output.size,
    thumbnail: await imageThumbnail(output.dataUrl),
  };
  if (source === "pending") {
    attachment.data = edited.data;
    attachment.size = edited.size;
    attachment.mime_type = edited.mime_type;
    if (edited.thumbnail) attachment.thumbnail = edited.thumbnail;
  } else {
    // A picture that was already sent comes back as a new attachment, so the
    // saved conversation keeps the version the model answered.
    pendingAttachment = edited;
    attachmentNoticeKey = "";
    attachmentNoticeParams = null;
  }
  closeImageEditor();
  updateAttachmentChip();
  if (caption) {
    const input = $("input");
    const text = input.value.trim();
    input.value = text ? `${text} ${caption}` : caption;
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }
  $("input").focus();
}
$("attachment-thumb").addEventListener("click", () => void openImageEditor());
$("attachment-thumb").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" && event.key !== " ") return;
  event.preventDefault();
  void openImageEditor();
});
function imageEditAddText(x, y) {
  const input = $("image-edit-text");
  const text = input.value.trim();
  // With an empty box a click on the picture only asks for the words.
  if (!text) {
    input.focus();
    return;
  }
  imageEdit.shapes.push({
    tool: "text",
    color: imageEdit.color,
    width: imageEdit.width,
    x0: x,
    y0: y,
    text,
  });
  imageEdit.undone = [];
  imageEditRedraw();
}
function imageEditStartMove(index, point) {
  const shape = imageEdit.shapes[index];
  imageEdit.move = {
    index,
    from: point,
    x0: shape.x0,
    y0: shape.y0,
    x1: shape.x1,
    y1: shape.y1,
    points: shape.points ? shape.points.map((item) => ({ ...item })) : null,
  };
}
function imageEditDragMove(point) {
  const move = imageEdit.move;
  const shape = imageEdit.shapes[move.index];
  const dx = point.x - move.from.x;
  const dy = point.y - move.from.y;
  shape.x0 = move.x0 + dx;
  shape.y0 = move.y0 + dy;
  shape.x1 = move.x1 + dx;
  shape.y1 = move.y1 + dy;
  if (shape.points && move.points) {
    shape.points = move.points.map((item) => ({
      x: item.x + dx,
      y: item.y + dy,
    }));
  }
  imageEditRedraw();
}
function imageEditAddNumber(point) {
  const context = imageEditCanvas().getContext("2d");
  const scale = context ? imageEditScale(context) : 1;
  const n =
    imageEdit.shapes.reduce(
      (max, shape) => (shape.tool === "number" ? Math.max(max, shape.n) : max),
      0,
    ) + 1;
  imageEdit.shapes.push({
    tool: "number",
    color: imageEdit.color,
    width: imageEdit.width,
    n,
    radius: Math.max(12, Math.round(14 * scale)),
    x0: point.x,
    y0: point.y,
    x1: point.x,
    y1: point.y,
  });
  imageEdit.undone = [];
  imageEditRedraw();
}
imageEditCanvas().addEventListener("pointerdown", (event) => {
  if (!imageEdit.open || !imageEdit.image || imageEdit.showOriginal) return;
  event.preventDefault();
  const point = imageEditPoint(event);
  if (imageEdit.tool === "select") {
    const index = imageEditHitTest(point);
    imageEdit.selected = index;
    imageEdit.move = null;
    if (index >= 0) imageEditStartMove(index, point);
    imageEditCanvas().setPointerCapture?.(event.pointerId);
    imageEditRedraw();
    return;
  }
  if (imageEdit.tool === "text") {
    imageEditAddText(point.x, point.y);
    return;
  }
  if (imageEdit.tool === "number") {
    imageEditAddNumber(point);
    return;
  }
  imageEdit.draft = {
    tool: imageEdit.tool,
    color: imageEdit.color,
    width: imageEdit.width,
    x0: point.x,
    y0: point.y,
    x1: point.x,
    y1: point.y,
    points: [point],
  };
  imageEditCanvas().setPointerCapture?.(event.pointerId);
  imageEditRedraw();
});
imageEditCanvas().addEventListener("pointermove", (event) => {
  const point = imageEditPoint(event);
  if (imageEdit.move) {
    imageEditDragMove(point);
    return;
  }
  if (!imageEdit.draft) return;
  imageEdit.draft.x1 = point.x;
  imageEdit.draft.y1 = point.y;
  imageEdit.draft.points.push(point);
  imageEditRedraw();
});
function finishImageEditStroke(event) {
  if (imageEditCanvas().hasPointerCapture?.(event.pointerId)) {
    imageEditCanvas().releasePointerCapture(event.pointerId);
  }
  if (imageEdit.move) {
    imageEdit.move = null;
    return;
  }
  const shape = imageEdit.draft;
  if (!shape) return;
  imageEdit.draft = null;
  // A tap that never moved is not a mark; a pen stroke needs a few points.
  const moved =
    Math.abs(shape.x1 - shape.x0) >= 4 || Math.abs(shape.y1 - shape.y0) >= 4;
  if (shape.tool === "crop") {
    if (moved) void imageEditCrop(shape);
    else imageEditRedraw();
    return;
  }
  const drew = shape.tool === "pen" ? shape.points.length > 2 : moved;
  if (drew) imageEdit.shapes.push(shape);
  imageEdit.undone = [];
  imageEditRedraw();
}
imageEditCanvas().addEventListener("pointerup", finishImageEditStroke);
imageEditCanvas().addEventListener("pointercancel", finishImageEditStroke);
document.querySelectorAll("[data-image-tool]").forEach((button) => {
  button.addEventListener("click", () =>
    setImageEditTool(button.dataset.imageTool),
  );
});
document.querySelectorAll("[data-image-color]").forEach((button) => {
  button.addEventListener("click", () =>
    setImageEditColor(button.dataset.imageColor),
  );
});
document.querySelectorAll("[data-image-width]").forEach((button) => {
  button.addEventListener("click", () =>
    setImageEditWidth(Number(button.dataset.imageWidth)),
  );
});
$("image-edit-undo").addEventListener("click", undoImageEdit);
$("image-edit-redo").addEventListener("click", redoImageEdit);
$("image-edit-clear").addEventListener("click", () => {
  imageEdit.shapes = [];
  imageEdit.undone = [];
  imageEdit.selected = -1;
  imageEditRedraw();
});
$("image-edit-zoom-out").addEventListener("click", () => imageEditStepZoom(-1));
$("image-edit-zoom-in").addEventListener("click", () => imageEditStepZoom(1));
$("image-edit-compare").addEventListener("click", () => {
  imageEdit.showOriginal = !imageEdit.showOriginal;
  $("image-edit-compare").setAttribute(
    "aria-pressed",
    String(imageEdit.showOriginal),
  );
  imageEditRedraw();
});
$("image-edit-download").addEventListener("click", imageEditDownload);
$("image-edit-apply").addEventListener("click", () => void applyImageEdit());
$("image-edit-cancel").addEventListener("click", closeImageEditor);
$("image-edit-modal").addEventListener("click", (event) => {
  if (event.target === $("image-edit-modal")) closeImageEditor();
});
// Shortcut keys act only while the editor is open, and never while the user
// types in the text or caption box.
document.addEventListener("keydown", (event) => {
  if (!imageEdit.open) return;
  const target = event.target;
  if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA")) {
    return;
  }
  const key = event.key.toLowerCase();
  const tools = {
    v: "select",
    p: "pen",
    c: "circle",
    r: "rect",
    a: "arrow",
    h: "highlight",
    t: "text",
    n: "number",
    b: "blur",
    x: "crop",
  };
  if (!event.ctrlKey && !event.metaKey && tools[key]) {
    event.preventDefault();
    setImageEditTool(tools[key]);
    return;
  }
  if ((event.ctrlKey || event.metaKey) && key === "z") {
    event.preventDefault();
    if (event.shiftKey) redoImageEdit();
    else undoImageEdit();
    return;
  }
  if ((event.ctrlKey || event.metaKey) && key === "y") {
    event.preventDefault();
    redoImageEdit();
    return;
  }
  if ((event.key === "Delete" || event.key === "Backspace") && imageEdit.selected >= 0) {
    event.preventDefault();
    imageEditDeleteSelected();
    return;
  }
  if (event.key.startsWith("Arrow") && imageEdit.selected >= 0) {
    event.preventDefault();
    const step = event.shiftKey ? 10 : 1;
    const dx =
      event.key === "ArrowLeft" ? -step : event.key === "ArrowRight" ? step : 0;
    const dy =
      event.key === "ArrowUp" ? -step : event.key === "ArrowDown" ? step : 0;
    imageEditMoveShape(imageEdit.shapes[imageEdit.selected], dx, dy);
    imageEditRedraw();
  }
});
// Escape closes the editor before any page-level shortcut sees the key.
document.addEventListener(
  "keydown",
  (event) => {
    if (event.key !== "Escape" || !imageEdit.open) return;
    event.preventDefault();
    event.stopPropagation();
    closeImageEditor();
  },
  true,
);
function imageThumbnail(dataUrl, maxSide = 320) {
  // A small JPEG keeps the chat light and fits in the conversation history,
  // unlike the full base64 image which is never written to disk.
  return new Promise((resolve) => {
    const image = new Image();
    image.onload = () => {
      try {
        const width = image.naturalWidth || 1;
        const height = image.naturalHeight || 1;
        const scale = Math.min(1, maxSide / Math.max(width, height));
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(width * scale));
        canvas.height = Math.max(1, Math.round(height * scale));
        const context = canvas.getContext("2d");
        if (!context) return resolve("");
        context.drawImage(image, 0, 0, canvas.width, canvas.height);
        resolve(canvas.toDataURL("image/jpeg", 0.72));
      } catch (error) {
        resolve("");
      }
    };
    image.onerror = () => resolve("");
    image.src = dataUrl;
  });
}
$("attachment-cancel").addEventListener("click", clearAttachment);
$("skill-chip").addEventListener("click", () => clearPendingSkill());
$("attach-button").addEventListener("click", () => $("file-input").click());
function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(reader.error || new Error("read failed"));
    reader.readAsDataURL(file);
  });
}
// Browsers do not always report a MIME type, so a known extension supplies one
// and an unknown type is rejected instead of being decoded as text.
const BINARY_EXTENSION_TYPES = {
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".gif": "image/gif",
  ".webp": "image/webp",
  ".heic": "image/heic",
  ".mp3": "audio/mpeg",
  ".m4a": "audio/mp4",
  ".wav": "audio/wav",
  ".ogg": "audio/ogg",
  ".mp4": "video/mp4",
  ".webm": "video/webm",
  ".mov": "video/quicktime",
  ".pdf": "application/pdf",
};
const TEXT_EXTENSION_TYPES = {
  ".txt": "text/plain",
  ".md": "text/plain",
  ".log": "text/plain",
  ".json": "application/json",
  ".csv": "text/plain",
  ".yaml": "text/plain",
  ".yml": "text/plain",
  ".xml": "text/plain",
  ".html": "text/plain",
  ".css": "text/plain",
  ".js": "text/plain",
  ".py": "text/plain",
  ".ts": "text/plain",
};
function fileMimeType(file) {
  const reported = (file.type || "").toLowerCase();
  if (reported) return reported;
  const name = String(file.name || "").toLowerCase();
  const dot = name.lastIndexOf(".");
  if (dot === -1) return "";
  const extension = name.slice(dot);
  return BINARY_EXTENSION_TYPES[extension] || TEXT_EXTENSION_TYPES[extension] || "";
}
// One limit for every file, matching the browser and the server.
const ATTACHMENT_MAX_BYTES = 10 * 1024 * 1024;
const ATTACHMENT_MAX_MB = Math.round(ATTACHMENT_MAX_BYTES / (1024 * 1024));
// Text is embedded in the prompt, so only a context-sized slice is sent. The
// full file stays on the machine and the user is told what was trimmed.
const TEXT_ATTACHMENT_MAX_CHARS = 20000;
// Text detection: valid UTF-8 without NUL bytes. Anything else is binary.
async function readFileText(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  if (bytes.includes(0)) return null;
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch (error) {
    return null;
  }
}
function trimTextAttachment(text) {
  if (text.length <= TEXT_ATTACHMENT_MAX_CHARS) {
    return { content: text, truncated: false };
  }
  const shown = TEXT_ATTACHMENT_MAX_CHARS;
  return {
    content: `${text.slice(0, shown)}\n\n[Content truncated: showing ${shown} of ${text.length} characters.]`,
    truncated: true,
    shown_chars: shown,
    total_chars: text.length,
  };
}
function binaryMetaNote(file, type) {
  // No provider accepts arbitrary binary inline, so the model still learns
  // that a file was attached and what it is.
  return [
    `[Attached file: ${file.name} — ${type || "unknown type"}, ${file.size} bytes]`,
    "This format is not sent to the model; only the file name, type and size are available.",
  ].join("\n");
}
async function attachFile(file) {
  if (!file) return;
  attachmentRequestToken += 1;
  const requestToken = attachmentRequestToken;
  const type = fileMimeType(file);
  // Images, audio, video and PDFs travel inline as multimodal parts; every
  // other file is read as text when it is text and kept as metadata otherwise.
  const isBinary =
    type.startsWith("image/") ||
    type.startsWith("audio/") ||
    type.startsWith("video/") ||
    type === "application/pdf";
  if (file.size > ATTACHMENT_MAX_BYTES) {
    attachmentNotice("attachment.tooLarge", { size: ATTACHMENT_MAX_MB });
    return;
  }
  attachmentPreparing = true;
  try {
    if (isBinary) {
      const dataUrl = await readFileAsDataUrl(file);
      if (requestToken !== attachmentRequestToken) return;
      const thumbnail = type.startsWith("image/")
        ? await imageThumbnail(dataUrl)
        : "";
      if (requestToken !== attachmentRequestToken) return;
      pendingAttachment = {
        name: file.name,
        mime_type: type,
        data: dataUrl.split(",")[1] || "",
        size: file.size,
      };
      if (thumbnail) pendingAttachment.thumbnail = thumbnail;
    } else {
      const text = await readFileText(file);
      if (requestToken !== attachmentRequestToken) return;
      pendingAttachment =
        text === null
          ? {
              name: file.name,
              mime_type: type || "application/octet-stream",
              content: binaryMetaNote(file, type),
              metadata_only: true,
              size: file.size,
            }
          : {
              name: file.name,
              mime_type: type || "text/plain",
              ...trimTextAttachment(text),
              size: file.size,
            };
    }
    attachmentNoticeKey = "";
    attachmentNoticeParams = null;
    attachmentPreparing = false;
    updateAttachmentChip();
  } catch (error) {
    if (requestToken !== attachmentRequestToken) return;
    attachmentNotice("attachment.readFailed");
    attachmentPreparing = false;
  }
}
$("file-input").addEventListener("change", (event) => {
  const file = event.target.files?.[0];
  // Clear the input so picking the same file again fires a new change event.
  event.target.value = "";
  attachFile(file);
});
// Files can also arrive by dragging them anywhere onto the chat or by pasting
// an image, so both feed the same attachFile path as the picker.
const chatView = $("chat-view");
function setDropActive(active) {
  $("chat-form").classList.toggle("drop-active", active);
}
function droppedFiles(event) {
  return Array.from(event.dataTransfer?.files || []);
}
function isChatViewActive() {
  return chatView.classList.contains("active");
}
["dragenter", "dragover"].forEach((type) => {
  chatView.addEventListener(type, (event) => {
    if (!isChatViewActive()) return;
    const types = Array.from(event.dataTransfer?.types || []);
    if (!types.includes("Files")) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    setDropActive(true);
  });
});
chatView.addEventListener("dragleave", (event) => {
  if (!chatView.contains(event.relatedTarget)) setDropActive(false);
});
document.addEventListener("drop", (event) => {
  const files = droppedFiles(event);
  setDropActive(false);
  if (!files.length) return;
  // Never let a dropped file navigate the page away from the app; outside the
  // chat it is simply ignored.
  event.preventDefault();
  if (!isChatViewActive()) return;
  attachFile(files[0]);
});
document.addEventListener("paste", (event) => {
  if (!isChatViewActive()) return;
  const items = Array.from(event.clipboardData?.items || []);
  const imageItem = items.find(
    (item) => item.kind === "file" && item.type.startsWith("image/"),
  );
  const file = imageItem?.getAsFile();
  if (!file) return;
  // Do not paste the same picture again as text or a file name.
  event.preventDefault();
  attachFile(file);
});
function newMessageId() {
  try {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return crypto.randomUUID();
    }
  } catch (error) {
    /* fall back to a timestamp-based id */
  }
  return `msg-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}
async function appendMessagesToHistory(id, newMessages, generation) {
  if (!id || !newMessages.length) return { ok: true };
  try {
    const response = await fetch(
      `/api/history/${encodeURIComponent(id)}/messages`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          messages: newMessages.map(historyMessagePayload),
          generation,
        }),
      },
    );
    if (response.status === 404) return { ok: false, missing: true };
    if (response.status === 409) {
      console.warn(t("chat.saveWarning"), "append conflict, generation mismatch");
      return { ok: false, conflict: true };
    }
    if (!response.ok) throw new Error(t("chat.saveWarning"));
    return { ok: true, record: await response.json() };
  } catch (error) {
    console.warn(t("chat.saveWarning"), error);
    return { ok: false, error };
  }
}
function queuePendingAppend(id, newMessages, generation = null) {
  if (!id || !newMessages.length) return;
  const entry = pendingHistoryAppends.get(id);
  const queued = entry?.messages ? entry.messages : [];
  const queuedIds = new Set(
    queued.map((message) => message.message_id).filter(Boolean),
  );
  for (const message of newMessages) {
    if (message.message_id && queuedIds.has(message.message_id)) continue;
    queued.push(message);
    if (message.message_id) queuedIds.add(message.message_id);
  }
  // Keep the generation captured for this conversation record so retries
  // keep validating against it even after the active chat changes.
  const targetGeneration =
    entry?.generation ||
    generation ||
    newMessages[0]?.generation ||
    (conversationId === id ? conversationGeneration : null);
  pendingHistoryAppends.set(id, {
    generation: targetGeneration,
    messages: queued,
  });
  if (conversationId === id) showNotice(t("chat.saveWarning"), true);
}
async function flushPendingAppends(id = null) {
  while (pendingAppendFlush) await pendingAppendFlush;
  const targetIds = id ? [id] : [...pendingHistoryAppends.keys()];
  if (!targetIds.some((target) => pendingHistoryAppends.has(target))) return;
  pendingAppendFlush = (async () => {
    for (const targetId of targetIds) {
      const entry = pendingHistoryAppends.get(targetId);
      if (!entry?.messages?.length) {
        pendingHistoryAppends.delete(targetId);
        continue;
      }
      const queued = entry.messages;
      // Slice an immutable batch now; newly queued messages after this
      // point stay in the entry for the next flush.
      const batch = queued.splice(0, queued.length);
      const result = await appendMessagesToHistory(
        targetId,
        batch,
        entry.generation,
      );
      if (result.ok || result.missing) {
        // Remove only the batch we just sent.
        // Re-store the remainder if anything was left (shouldn't happen often,
        // but protects against partial sends / network glitches).
        pendingHistoryAppends.set(targetId, entry);
        if (result.missing) {
          pendingHistoryAppends.delete(targetId);
        }
      } else {
        // Conflict/error – restore the batch ahead of anything queued
        // while the request was in flight so the retry resends it first.
        entry.messages.unshift(...batch);
        pendingHistoryAppends.set(targetId, entry);
      }
    }
  })();
  try {
    await pendingAppendFlush;
  } finally {
    pendingAppendFlush = null;
  }
}
const {
  requestGeneratedTitle,
  applyGeneratedTitle,
  refreshTitleAfterPromptEdit,
} = createHistoryTitleActions({
  fetcher: (...args) => fetch(...args),
  model: () => $("chat-model-select")?.value || "",
  language: () => currentLanguage,
  conversationId: () => conversationId,
  conversationTitle: () => conversationTitle,
  setConversationTitle,
  loadHistoryList,
  t,
});
async function saveConversation(sessionToken = null, { skipTitle = false } = {}) {
  if (!messages.length) return null;
  if (temporaryChat) {
    // No record to write: a truthy stand-in lets the turn continue, and its
    // missing id makes the append paths skip the API.
    return {};
  }
  const targetConversationId = conversationId;
  const isCurrent = () =>
    sessionToken === null || sessionToken === chatSessionToken;
  const firstUser = messages.find((message) => message.role === "user");
  const title = firstUser?.content || t("chat.newConversationTitle");
  // A generated title summarises the answer, so it is only asked for once the
  // turn has produced one: a turn the user stops first never spends that call,
  // and the question itself stays the title.
  const hasAnswer = messages.some(
    (message) =>
      message.role === "assistant" && String(message.content || "").trim(),
  );
  const titleIsPrompt =
    normalizeConversationTitle(conversationTitle) ===
    normalizeConversationTitle(title);
  const generatedTitle =
    !skipTitle && hasAnswer && firstUser?.content && (targetConversationId ? titleIsPrompt : true)
      ? requestGeneratedTitle(firstUser.content)
      : null;
  if (!targetConversationId) {
    const snapshot = messages.slice();
    try {
      const response = await fetch("/api/history", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title,
          // A conversation keeps the mode it was created in, so the sidebar
          // lists chat and work conversations separately.
          kind: historyKind(),
          messages: snapshot.map(historyMessagePayload),
          generation: conversationGeneration,
        }),
      });
      if (!response.ok) throw new Error(t("chat.saveWarning"));
      const saved = await response.json();
      if (isCurrent()) {
        setConversationTitle(title);
        conversationId = saved.id;
        conversationCreatedAt = saved.created_at;
        conversationGeneration = saved.generation || conversationGeneration;
        persistedMessageCount = snapshot.length;
        // The first save creates the record, so a reload now has something to
        // reopen (and a still-running turn has a conversation to attach to).
        rememberOpenConversation(saved.id);
        // Tasks queued during the first save need the new record id before
        // they can be stored for this conversation.
        persistTaskQueue();
        await loadHistoryList();
      }
      if (generatedTitle) {
        applyGeneratedTitle(generatedTitle, saved.id, title).catch(() => {});
      }
      return saved;
    } catch (error) {
      console.warn(t("chat.saveWarning"), error);
      return null;
    }
  }
  const pending = messages.slice(persistedMessageCount);
  if (!pending.length) {
    return {
      id: targetConversationId,
      created_at: conversationCreatedAt,
      title: conversationTitle,
    };
  }
  const result = await appendMessagesToHistory(
    targetConversationId,
    pending,
    conversationGeneration,
  );
  if (!result.ok) return null;
  if (isCurrent()) {
    conversationCreatedAt =
      result.record?.created_at || conversationCreatedAt;
    conversationGeneration = result.record?.generation || conversationGeneration;
    persistedMessageCount = Math.min(
      persistedMessageCount + pending.length,
      messages.length,
    );
    if (generatedTitle) {
      // The first answer is in the record now, so the summary can name it.
      applyGeneratedTitle(generatedTitle, targetConversationId, title).catch(
        () => {},
      );
    }
    await loadHistoryList();
  }
  return result.record || { id: targetConversationId };
}
async function appendAssistantToHistory(
  id,
  assistantMessage,
  generation = null,
) {
  if (!id) return false;
  const result = await appendMessagesToHistory(
    id,
    [assistantMessage],
    generation,
  );
  if (result.ok) {
    await loadHistoryList();
    return true;
  }
  if (result.missing) return false;
  queuePendingAppend(id, [assistantMessage], generation);
  return false;
}
const CONTEXT_AUTO_COMPACT_PERCENT = 90;
const CONTEXT_KEEP_RECENT = 6;
// The briefing replaces older turns on the wire only; the page still shows the
// full transcript. Fixed English wording keeps the provider prompt stable when
// the interface language changes mid-conversation.
const CONTEXT_SUMMARY_PREFIX =
  "Briefing of the earlier conversation, compressed to save context. Continue from it and do not repeat it:";
const CONTEXT_SUMMARY_ACK =
  "Understood. I will continue from that briefing.";
function formatTokenCount(value) {
  const number = Number(value) || 0;
  if (number >= 1_000_000) return `${(number / 1_000_000).toFixed(1)}M`;
  if (number >= 100_000) return `${Math.round(number / 1000)}k`;
  if (number >= 1000) return `${(number / 1000).toFixed(1)}k`;
  return String(Math.round(number));
}
function activeContextMessages() {
  const boundary = Number(contextCompaction?.through);
  const through =
    Number.isInteger(boundary) && boundary > 0
      ? Math.min(boundary, messages.length)
      : 0;
  const turns = !contextCompaction?.summary || !through
    ? messages
    : [
        {
          role: "user",
          content: `${CONTEXT_SUMMARY_PREFIX}\n\n${contextCompaction.summary}`,
        },
        { role: "assistant", content: CONTEXT_SUMMARY_ACK },
        ...messages.slice(through),
      ];
  // Transcript dividers are page furniture; a provider never sees them.
  return turns.filter((message) => message.role !== "divider");
}
function contextMeterProvider() {
  return connectionState.provider || $("provider")?.value || "openai";
}
function contextPercent() {
  const limit = Number(contextReport.limit) || 0;
  const used = Number(contextReport.used) || 0;
  return limit ? Math.min(100, (used / limit) * 100) : 0;
}
function contextWindows() {
  const limit = Number(contextReport.limit) || 0;
  const used = Number(contextReport.used) || 0;
  return limit ? used / limit : 0;
}
function renderContextMeter() {
  const meter = $("context-meter");
  if (!meter) return;
  const limit = Number(contextReport.limit) || 0;
  const used = Number(contextReport.used) || 0;
  const percent = contextPercent();
  const windows = contextWindows();
  const title = limit
    ? t("context.meterTitle", {
        used: formatTokenCount(used),
        limit: formatTokenCount(limit),
        percent: percent.toFixed(1),
        windows: windows.toFixed(2),
      })
    : t("context.empty");
  meter.hidden = !limit;
  meter.title = title;
  meter.setAttribute("aria-label", title);
  meter.classList.toggle(
    "warn",
    percent >= 75 && percent < CONTEXT_AUTO_COMPACT_PERCENT,
  );
  meter.classList.toggle("danger", percent >= CONTEXT_AUTO_COMPACT_PERCENT);
  $("context-meter-value").textContent = limit
    ? `${Math.round(percent)}%`
    : "0%";
  $("context-meter-windows").textContent = `${windows.toFixed(
    windows >= 10 ? 0 : 1,
  )}×`;
  $("context-meter-fill").style.width = `${
    limit ? Math.max(percent, used ? 2 : 0) : 0
  }%`;
}
function contextDetailsText() {
  const limit = Number(contextReport.limit) || 0;
  const used = Number(contextReport.used) || 0;
  const percent = contextPercent();
  const lines = [t("context.detailTitle")];
  if (!limit) {
    lines.push(t("context.empty"));
    return lines.join("\n");
  }
  lines.push(
    t("context.detailUsed", {
      used: formatTokenCount(used),
      limit: formatTokenCount(limit),
      percent: percent.toFixed(1),
    }),
  );
  lines.push(
    t("context.detailRemaining", {
      remaining: formatTokenCount(Math.max(limit - used, 0)),
    }),
  );
  lines.push(
    t("context.detailWindows", { windows: contextWindows().toFixed(2) }),
  );
  lines.push(
    t("context.detailThreshold", { percent: CONTEXT_AUTO_COMPACT_PERCENT }),
  );
  if (compactionCount) {
    lines.push(t("context.detailCompactions", { count: compactionCount }));
  }
  if (contextCompaction) {
    lines.push(
      t("context.detailSummarized", { count: contextCompaction.through }),
    );
  }
  return lines.join("\n");
}
function compactionCard(compaction) {
  const card = document.createElement("div");
  card.className = "context-compaction";
  const details = document.createElement("details");
  const summary = document.createElement("summary");
  summary.textContent = t("context.compactedCard", {
    count: compaction.through,
  });
  const hint = document.createElement("span");
  hint.className = "context-compaction-hint";
  hint.textContent = t("context.compactedCardHint");
  summary.appendChild(hint);
  const body = document.createElement("div");
  body.className = "context-compaction-text";
  body.textContent = compaction.summary;
  details.append(summary, body);
  card.appendChild(details);
  return card;
}
async function refreshContextReport() {
  const generation = ++contextRequestGeneration;
  const context = activeContextMessages();
  try {
    const response = await fetch("/api/context", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        messages: context.map((message) => ({
          role: message.role,
          content: message.content,
          attachment: message.attachment
            ? {
                name: message.attachment.name,
                mime_type: message.attachment.mime_type,
              }
            : undefined,
        })),
        provider: contextMeterProvider(),
        model: $("chat-model-select")?.value || "",
        lang: currentLanguage,
      }),
    });
    const data = await response.json();
    if (generation !== contextRequestGeneration) return;
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    contextReport = data;
  } catch (error) {
    // The meter is an indicator: a failed refresh keeps the last reading
    // instead of interrupting the conversation.
    console.warn(error);
  }
  renderContextMeter();
}
async function persistCompaction() {
  if (!conversationId || temporaryChat) return;
  try {
    await updateHistory(conversationId, {
      compaction: contextCompaction,
      compaction_count: compactionCount,
    });
  } catch (error) {
    console.warn(t("chat.saveWarning"), error);
    showNotice(t("chat.saveWarning"), true);
  }
}
async function compactContext({ automatic = false, turnId = null, signal = null } = {}) {
  if (!messages.length) {
    if (!automatic) addCommandResult(t("context.empty"), true);
    return false;
  }
  const start = Number(contextCompaction?.through) || 0;
  const targetConversationId = conversationId;
  const targetCompactionCount = compactionCount;
  const requestSession = chatSessionToken;
  const pending = messages.slice(start);
  if (pending.length <= CONTEXT_KEEP_RECENT) {
    if (!automatic) addCommandResult(t("context.nothingToCompact"), true);
    return false;
  }
  const beforeTokens = Number(contextReport.used) || 0;
  if (!automatic) addCommandResult(t("context.compacting"));
  try {
    const response = await fetch("/api/chat/compact", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        messages: pending.map((message) => ({
          role: message.role,
          content: message.content,
          attachment: message.attachment
            ? {
                name: message.attachment.name,
                mime_type: message.attachment.mime_type,
              }
            : undefined,
        })),
        previous_summary: contextCompaction?.summary || "",
        keep_recent: CONTEXT_KEEP_RECENT,
        model: $("chat-model-select")?.value || "",
        lang: currentLanguage,
        turn_id: turnId || undefined,
      }),
      signal: signal || undefined,
    });
    const data = await response.json();
    if (response.status === 409 && data.cancelled) {
      // The turn was stopped while this request was in flight: end the send the
      // way an aborted request does, so its catch draws the divider instead of
      // reporting that the compaction broke.
      const stopped = new Error("cancelled");
      stopped.name = "AbortError";
      throw stopped;
    }
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    if (!data.covered) {
      if (!automatic) addCommandResult(t("context.nothingToCompact"), true);
      return false;
    }
    const compaction = {
      summary: data.summary,
      through: start + data.covered,
      covered: data.covered,
      before: beforeTokens,
      at: new Date().toISOString(),
    };
    if (conversationId !== targetConversationId || chatSessionToken !== requestSession) {
      if (targetConversationId) {
        await updateHistory(targetConversationId, {
          compaction,
          compaction_count: targetCompactionCount + 1,
        });
      }
      return true;
    }
    contextCompaction = compaction;
    compactionCount += 1;
    await persistCompaction();
    await refreshContextReport();
    const summaryVars = {
      covered: data.covered,
      before: formatTokenCount(beforeTokens),
      after: formatTokenCount(contextReport.used),
    };
    renderMessages(true);
    if (automatic) {
      showNotice(t("context.compacted", summaryVars));
    } else {
      addCommandResult(t("context.compacted", summaryVars));
    }
    return true;
  } catch (error) {
    // Stop aborted the request: the send's own catch draws the divider, and a
    // failure notice here would say the compaction broke.
    if (error.name === "AbortError") throw error;
    if (automatic) {
      showNotice(t("context.compactFailed", { error: error.message }), true);
    } else {
      addCommandResult(
        t("context.compactFailed", { error: error.message }),
        true,
      );
    }
    return false;
  }
}
async function maybeAutoCompactContext({ turnId = null, signal = null } = {}) {
  if (contextPercent() < CONTEXT_AUTO_COMPACT_PERCENT) return false;
  showNotice(t("context.autoCompacting"));
  return compactContext({ automatic: true, turnId, signal });
}
function attachmentProviderUnsupported(attachment = pendingAttachment) {
  // An OpenAI-compatible payload only carries images, so a turn holding audio,
  // video or a PDF would be saved and then rejected on every later turn. Text
  // and code files travel as prompt text, and a metadata-only file is only a
  // note, so every provider accepts those.
  if (!attachment?.mime_type) return null;
  const provider = $("provider").value || activeProvider;
  if (provider === "gemini" || provider === "anthropic") return null;
  if (attachment.metadata_only) return null;
  const kind = attachmentKind(attachment);
  if (kind === "image" || kind === "text" || kind === "code") return null;
  return attachment;
}
// The running turn: the id the server cancels and the request to drop, so Stop
// takes effect at once instead of waiting for the server's next checkpoint.
let activeTurn = null;

// The card ticks a wall clock instead of counting its own frames: a reload
// resumes the same turn and shows the time it has already spent working.
function formatAgentElapsed(totalSeconds) {
  const seconds = Math.max(0, Math.floor(Number(totalSeconds) || 0));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const rest = String(seconds % 60).padStart(2, "0");
  return hours > 0
    ? `${hours}:${String(minutes).padStart(2, "0")}:${rest}`
    : `${minutes}:${rest}`;
}

function stopAgentProgressClock(progress) {
  if (progress?.ticker) {
    clearInterval(progress.ticker);
    progress.ticker = null;
  }
  if (progress?.elapsed) {
    const started = Number(progress.started) || Date.now();
    progress.elapsed.textContent = formatAgentElapsed(
      (Date.now() - started) / 1000,
    );
  }
}

function createAgentProgressCard(startedAt = null) {
  // Tool results arrive while the turn runs; this card is the live record the
  // page keeps while the answer is still being built.
  removeTypingIndicator();
  const card = document.createElement("div");
  card.className = "message assistant agent-progress";
  card.setAttribute("role", "status");
  card.setAttribute("aria-live", "polite");
  const head = document.createElement("div");
  head.className = "agent-progress-head";
  const spinner = document.createElement("span");
  spinner.className = "agent-progress-spinner";
  spinner.setAttribute("aria-hidden", "true");
  const title = document.createElement("span");
  title.className = "agent-progress-title";
  title.textContent = t("agent.running");
  // The elapsed clock is visual only: aria-live would otherwise announce a new
  // number every second. The title already says the agent is working.
  const elapsed = document.createElement("span");
  elapsed.className = "agent-progress-elapsed";
  elapsed.setAttribute("aria-hidden", "true");
  // One row per tool call: the tool name, what it works on and its time, so the
  // user can follow the work instead of a bare spinner.
  const list = document.createElement("div");
  list.className = "agent-progress-list";
  head.append(spinner, title, elapsed);
  card.append(head, list);
  $("messages").appendChild(card);
  $("messages").scrollTop = $("messages").scrollHeight;

  // Wall-clock time, not performance.now(): the stored start survives a reload.
  const started = Number(startedAt) || Date.now();
  card.dataset.startedAt = String(started);
  const progress = {
    card,
    title,
    elapsed,
    list,
    steps: new Map(),
    started,
    ticker: null,
  };
  const update = () => {
    elapsed.textContent = formatAgentElapsed((Date.now() - started) / 1000);
    progress.steps.forEach((step) => {
      if (step.running) {
        step.row.time.textContent = formatAgentStepSeconds(
          Date.now() - step.started,
        );
      }
    });
  };
  update();
  progress.ticker = setInterval(update, 1000);
  return progress;
}

function appendAgentToolStart(progress, event) {
  if (!progress || !event) return null;
  const key = agentStepKey(event);
  const existing = progress.steps.get(key);
  if (existing) return existing;
  // The record keeps the raw tool id: the label is translated when it is drawn.
  const toolName = String(event.tool || "");
  const detailText = String(event.detail || "").trim();
  const row = agentStepRow({
    tool: toolLabel(toolName, t),
    detail: detailText,
    durationMs: 0,
  });
  progress.list.appendChild(row.line);
  // The record holds the plain values: it is what the answer keeps once the
  // card is gone.
  const step = {
    row,
    started: Date.now(),
    running: true,
    record: { tool: toolName, detail: detailText, duration_ms: null, ok: true },
  };
  progress.steps.set(key, step);
  $("messages").scrollTop = $("messages").scrollHeight;
  return step;
}

// The model's own time is a row too, so a slow turn shows whether the wait is
// the model or a tool. It is live only: the answer keeps the tool rows.
function appendAgentThinking(progress, event) {
  if (!progress || !event) return;
  const row = agentStepRow({
    tool: t("agent.thinking"),
    detail: "",
    durationMs: event.duration_ms,
  });
  progress.list.appendChild(row.line);
  $("messages").scrollTop = $("messages").scrollHeight;
}

function appendAgentToolResult(progress, event) {
  if (!progress || !event) return;
  // A resumed page can receive a result whose start it never stored, so the
  // result can create its own row.
  const step = appendAgentToolStart(progress, event);
  if (!step) return;
  step.running = false;
  step.record.duration_ms = Math.max(0, Math.round(Number(event.duration_ms) || 0));
  step.record.ok = Boolean(event.ok);
  step.record.output = stepOutputText(event.result);
  step.row.time.textContent = formatAgentStepSeconds(step.record.duration_ms);
  const detail = String(event.detail || "").trim();
  if (detail && !step.row.detail.textContent) {
    step.row.detail.textContent = detail;
    step.row.detail.hidden = false;
    step.record.detail = detail;
  }
  if (!event.ok) {
    step.row.line.classList.add("failed");
    const reason = String(event.result?.error || "").trim();
    if (reason) {
      step.row.line.title = reason;
      step.record.error = reason.slice(0, 300);
    }
  }
  $("messages").scrollTop = $("messages").scrollHeight;
}



// The progress card is a live status line, not part of the transcript: once the
// turn ends the answer carries the result, so the card fades out and is gone.
function finishAgentProgress(progress, status) {
  if (!progress || progress.done) return;
  progress.done = true;
  stopAgentProgressClock(progress);
  // A stopped turn leaves no card at all: the stop divider already says what
  // happened, and a card left behind read like the agent was still working.
  if (!(status >= 200 && status < 300)) {
    progress.card.remove();
    return;
  }
  progress.title.textContent = t("agent.finished");
  progress.card.classList.add("finished", "leaving");
  setTimeout(() => progress.card.remove(), 200);
}
// A failed request must not leave the working card behind either; the error
// message below it already explains what happened.
function discardAgentProgress(progress) {
  if (!progress || progress.done) return;
  progress.done = true;
  stopAgentProgressClock(progress);
  progress.card.remove();
}

async function readAgentEventStream(response, onEvent) {
  // Minimal SSE reader: events carry one JSON payload each, and the final event
  // repeats the payload a non-streaming response would return.
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let final = null;
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const chunk = buffer.slice(0, boundary).replace(/\r/g, "");
      buffer = buffer.slice(boundary + 2);
      let name = "message";
      let data = "";
      chunk.split("\n").forEach((line) => {
        if (line.startsWith("event:")) name = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trimStart();
      });
      if (data) {
        let parsed = null;
        try {
          parsed = JSON.parse(data);
        } catch (error) {
          parsed = null;
        }
        if (parsed) {
          if (name === "final") final = parsed;
          else onEvent?.(name, parsed);
        }
      }
      boundary = buffer.indexOf("\n\n");
    }
  }
  return final;
}

async function requestAgentTurn(url, payload, onEvent, signal) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...payload, stream: true }),
    signal,
  });
  const contentType = response.headers.get("content-type") || "";
  if (response.body && contentType.includes("text/event-stream")) {
    const final = await readAgentEventStream(response, onEvent);
    if (final) return { status: final.status, data: final.payload };
    return { status: response.status, data: { error: t("chat.error") } };
  }
  const data = await response.json();
  return { status: response.status, data };
}

// The metadata a finished turn carries into the transcript. Both a live reply
// and one collected after a reload build the message the same way, so whichever
// page saves it writes the same record.
function assistantMessageFrom(data) {
  const assistantMessage = {
    role: "assistant",
    content: data.answer,
    message_id: newMessageId(),
    duration_ms: data.duration_ms,
    usage: data.usage,
    reasoning: data.reasoning,
    model: data.model,
    work_offer: Boolean(data.work_offer),
    work_offer_until: data.work_offer
      ? Date.now() + WORK_OFFER_SECONDS * 1000
      : 0,
    tool_request: data.tool_request,
    // The card shows this masked copy; the raw request above is what the
    // approve button sends back to run the tool.
    tool_request_display: data.tool_request_display,
    question_request: data.question_request,
    approval_id: data.approval_id,
    approval_expires_at: data.approval_expires_at,
    fallback_used: data.fallback_used,
  };
  stampApprovalDeadline(assistantMessage, data.server_time);
  return assistantMessage;
}

function cancelActiveTurn() {
  if (!activeTurn) return;
  const turn = activeTurn;
  // Remember which turn the user stopped so it becomes a chat divider instead
  // of a generic error bubble.
  userStopTurnId = turn.id;
  // Tell the server first: that flag kills a running command, stops the next
  // tool round and closes a provider request still waiting for the model. It
  // is not awaited, so the stop is instant on screen.
  fetch("/api/agent/cancel", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ turn_id: turn.id, lang: currentLanguage }),
  }).catch(() => {
    // The abort below ends the request, which cancels the turn as well.
  });
  // Drop the request instead of waiting for the reply: the page stops showing
  // work (and frees the composer) the moment the user asks. This covers a
  // normal chat turn as well as an agent one.
  turn.abort.abort();
}

// A divider in the transcript records a user-initiated stop. It is stored with
// the conversation as a "divider" message (content names the kind) so the
// transcript reads the same after a reload.
const USER_STOP_DIVIDER = "user_stop";

function userStopDivider() {
  const divider = document.createElement("div");
  divider.className = "session-divider user-stop-divider";
  const span = document.createElement("span");
  span.textContent = t("chat.stoppedByUser");
  divider.appendChild(span);
  return divider;
}

function addUserStopDivider() {
  $("messages").appendChild(userStopDivider());
  $("messages").scrollTop = $("messages").scrollHeight;
}
// The turn the user asked to stop; a 409 for this turn draws the divider.
let userStopTurnId = null;

// Stop cancels the running turn without dropping the tasks still waiting.
// For a server-queued task it asks the worker to stop that task only.
$("stop").addEventListener("click", (event) => {
  if (chatBusy) {
    event.preventDefault();
    cancelActiveTurn();
    return;
  }
  if (taskQueueRunning && conversationId) {
    event.preventDefault();
    void stopRunningQueuedTask("stop");
  }
});
$("task-queue-pause")?.addEventListener("click", toggleTaskQueuePause);

// Show why the queue is not kept when the browser refuses storage. Saved
// conversations use the server queue; this warning covers a temporary chat.
function renderTaskQueueWarning() {
  const warning = $("task-queue-warning");
  if (!warning) return;
  const key =
    taskQueueSaveError === "save"
      ? "queue.saveFailed"
      : taskQueueSaveError === "clear"
        ? "queue.clearFailed"
        : "";
  warning.textContent = key ? t(key) : "";
  warning.hidden = !key;
}

// Mirror one server queue payload on screen. Keep the server string ids so
// edit, move, retry and remove buttons target the same task.
function applyTaskQueueState(state) {
  taskQueueLoadToken++;
  const items = Array.isArray(state?.items) ? state.items : [];
  const running =
    state?.running && typeof state.running === "object" ? state.running : null;
  taskQueueRunning = running;
  taskQueueSaveError = "";
  taskQueuePaused = Boolean(state?.paused && (items.length || running));
  editingTaskId = null;
  taskQueue.replace(items, { keepIds: true });
  renderTaskQueue();
  updateSendState();
}

// Call one queue endpoint of a saved conversation. A failed mutation shows
// the server message (already bilingual) and returns null so the UI keeps its
// previous state until the next live refresh.
async function queueApiRequest(id, path = "", { method = "GET", body = null } = {}) {
  let response;
  try {
    response = await fetch(
      `/api/history/${encodeURIComponent(id)}/queue${path}`,
      {
        method,
        headers: body === null ? undefined : { "Content-Type": "application/json" },
        body: body === null ? undefined : JSON.stringify(body),
      },
    );
  } catch (error) {
    if (method !== "GET") showNotice(t("queue.saveFailed"), true);
    return null;
  }
  let data = null;
  try {
    data = await response.json();
  } catch (error) {
    data = null;
  }
  if (!response.ok) {
    if (method !== "GET") {
      showNotice(data?.error || t("queue.saveFailed"), true);
    }
    return null;
  }
  return data;
}

// Fetch the queue of the open saved conversation. A reply for a conversation
// that is no longer open is ignored so switching tabs cannot cross queues.
async function loadTaskQueueForConversation(id) {
  const token = ++taskQueueLoadToken;
  if (!id) {
    taskQueueSaveError = "";
    taskQueuePaused = false;
    taskQueueRunning = null;
    editingTaskId = null;
    taskQueue.replace([]);
    renderTaskQueue();
    updateSendState();
    return;
  }
  const state = await queueApiRequest(id);
  if (conversationId !== id || token !== taskQueueLoadToken) return;
  if (state && typeof state === "object") {
    applyTaskQueueState(state);
  } else {
    taskQueueRunning = null;
    taskQueue.replace([], { keepIds: true });
    renderTaskQueue();
    updateSendState();
  }
}

// Save the waiting tasks of the open conversation on the server so a reload,
// another device or the background worker can run them. Used only when a new
// conversation is saved for the first time while its page queue has tasks.
let taskQueueSyncToken = 0;
function persistTaskQueue() {
  if (!conversationId) return;
  const id = conversationId;
  const token = ++taskQueueSyncToken;
  const items = taskQueue.list();
  void queueApiRequest(id, "", {
    method: "PUT",
    body: { items, paused: taskQueuePaused },
  }).then((state) => {
    if (!state || token !== taskQueueSyncToken || conversationId !== id) return;
    applyTaskQueueState(state);
  });
}

// Drop the in-memory queue when the page leaves a conversation; the saved
// queue stays on the server.
function discardTaskQueue() {
  taskQueueLoadToken++;
  if (!taskQueue.size && !taskQueueRunning && !taskQueuePaused) return;
  taskQueue.clear();
  taskQueueSaveError = "";
  taskQueuePaused = false;
  taskQueueRunning = null;
  editingTaskId = null;
  renderTaskQueue();
  updateSendState();
}

// Drop the waiting tasks of the open conversation. A running task is not
// cleared here; use Stop or Skip for it.
async function clearTaskQueue() {
  if (!conversationId) {
    if (!taskQueue.size) return;
    taskQueue.clear();
    taskQueuePaused = false;
    editingTaskId = null;
    renderTaskQueue();
    return;
  }
  const state = await queueApiRequest(conversationId, "", { method: "DELETE" });
  if (state) applyTaskQueueState(state);
}

async function stopRunningQueuedTask(action) {
  if (!conversationId || !taskQueueRunning) return;
  const id = conversationId;
  const state = await queueApiRequest(id, `/running/${action}`, { method: "POST" });
  if (state && conversationId === id) applyTaskQueueState(state);
}

function queueActionButton(text, label, onAction, className = "task-queue-action", disabled = false) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.textContent = text;
  button.title = label;
  button.setAttribute("aria-label", label);
  button.disabled = disabled;
  button.addEventListener("click", onAction);
  return button;
}

function startTaskQueueEdit(id) {
  editingTaskId = id;
  renderTaskQueue();
  const input = $("task-queue-list")?.querySelector(".task-queue-edit-input");
  if (input) {
    input.focus();
    input.select();
  }
}

function cancelTaskQueueEdit() {
  editingTaskId = null;
  renderTaskQueue();
}

async function saveTaskQueueEdit(id, input) {
  const text = input.value.trim();
  if (!text) {
    showNotice(t("queue.editEmpty"), true);
    input.focus();
    return;
  }
  if (conversationId) {
    const target = conversationId;
    const state = await queueApiRequest(target, `/items/${encodeURIComponent(id)}/edit`, {
      method: "POST",
      body: { text },
    });
    if (state && conversationId === target) applyTaskQueueState(state);
    return;
  }
  if (!taskQueue.edit(id, text)) {
    showNotice(t("queue.editEmpty"), true);
    input.focus();
    return;
  }
  editingTaskId = null;
  renderTaskQueue();
}

function removeQueuedTask(id) {
  if (conversationId) {
    const target = conversationId;
    void queueApiRequest(target, `/items/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }).then((state) => {
      if (state && conversationId === target) applyTaskQueueState(state);
    });
    return;
  }
  if (!taskQueue.remove(id)) return;
  if (editingTaskId === id) editingTaskId = null;
  if (!taskQueue.size) taskQueuePaused = false;
  renderTaskQueue();
  runNextQueuedTask();
}

function moveQueuedTask(id, offset) {
  if (conversationId) {
    const target = conversationId;
    void queueApiRequest(target, `/items/${encodeURIComponent(id)}/move`, {
      method: "POST",
      body: { offset },
    }).then((state) => {
      if (state && conversationId === target) applyTaskQueueState(state);
    });
    return;
  }
  if (!taskQueue.move(id, offset)) return;
  renderTaskQueue();
}

function retryQueuedTask(id) {
  if (conversationId) {
    const target = conversationId;
    void queueApiRequest(target, `/items/${encodeURIComponent(id)}/retry`, {
      method: "POST",
    }).then((state) => {
      if (state && conversationId === target) applyTaskQueueState(state);
    });
    return;
  }
  if (!taskQueue.retry(id)) return;
  editingTaskId = null;
  renderTaskQueue();
  runNextQueuedTask();
}

function toggleTaskQueuePause() {
  if (conversationId) {
    const target = conversationId;
    void queueApiRequest(target, "", {
      method: "PATCH",
      body: { paused: !taskQueuePaused },
    }).then((state) => {
      if (state && conversationId === target) applyTaskQueueState(state);
    });
    return;
  }
  taskQueuePaused = !taskQueuePaused;
  renderTaskQueue();
  if (!taskQueuePaused) runNextQueuedTask();
}

// Put a queued task that could not finish back at the front and mark it failed,
// so it waits for Retry or Skip instead of being lost. This is only used by a
// temporary chat; saved conversations let the server worker mark failures.
function restoreFailedQueuedTask(task) {
  if (!task || task.failedRestored) return;
  task.failedRestored = true;
  if (!taskQueue.restoreFailed(task)) {
    showNotice(t("queue.full", { limit: TASK_QUEUE_LIMIT }), true);
  }
  renderTaskQueue();
}

// Undo the saved copy of a failed queued attempt. Returns false when the
// PATCH fails so the caller can tell the user that the saved history may
// still hold the failed attempt; the local rollback still keeps Retry clean.
async function rollbackQueuedAttempt(attempt) {
  if (!attempt?.conversationId) return true;
  pendingHistoryAppends.delete(attempt.conversationId);
  try {
    await updateHistory(attempt.conversationId, {
      messages: attempt.prefix.map(historyMessagePayload),
      compaction: attempt.compaction,
      compaction_count: attempt.compactionCount,
    });
    return true;
  } catch (rollbackError) {
    return false;
  }
}

function removeQueuedAttemptMessageFromOpenChat(messageId, targetId) {
  if (!messageId || conversationId !== targetId) return;
  const index = messages.findIndex(
    (message) => message.message_id === messageId,
  );
  if (index < 0) return;
  messages.splice(index, 1);
  persistedMessageCount = Math.min(persistedMessageCount, messages.length);
  renderMessages();
  refreshContextReport();
}

function restoreQueuedFailureAfterSwitch(targetId, task, messageId) {
  if (!targetId || !task) return;
  if (conversationId === targetId) {
    // The same conversation was reopened while its queued task failed.
    void loadTaskQueueForConversation(targetId);
    removeQueuedAttemptMessageFromOpenChat(messageId, targetId);
  }
}

// Show the waiting tasks above the composer, oldest first, with controls to
// pause, reorder, edit, retry, skip or drop them before their turn starts.
function renderTaskQueue() {
  renderTaskQueueWarning();
  const panel = $("task-queue");
  const list = $("task-queue-list");
  const count = $("task-queue-count");
  if (!panel || !list) return;
  const items = taskQueue.list();
  const running = taskQueueRunning;
  panel.hidden = items.length === 0 && !running;
  if (count) count.textContent = items.length ? String(items.length) : "";
  const pauseButton = $("task-queue-pause");
  if (pauseButton) {
    pauseButton.textContent = t(taskQueuePaused ? "queue.resume" : "queue.pause");
    pauseButton.setAttribute("aria-pressed", taskQueuePaused ? "true" : "false");
    pauseButton.classList.toggle("paused", taskQueuePaused);
  }
  if (editingTaskId != null && !items.some((item) => item.id === editingTaskId)) {
    editingTaskId = null;
  }
  list.replaceChildren();
  if (running) {
    const row = document.createElement("li");
    row.className = "task-queue-item running";
    const order = document.createElement("span");
    order.className = "task-queue-order";
    order.textContent = "▶";
    const badge = document.createElement("span");
    badge.className = "task-queue-failed task-queue-running-badge";
    badge.textContent = t("queue.running");
    const text = document.createElement("span");
    text.className = "task-queue-text";
    const runningText = String(running.text || t("chat.defaultAttachmentPrompt"));
    const preview = running.attachment?.name
      ? `${runningText} · ${running.attachment.name}`
      : runningText;
    text.textContent = preview;
    text.title = preview;
    const actions = document.createElement("span");
    actions.className = "task-queue-actions";
    actions.append(
      queueActionButton(t("queue.stopRunning"), t("queue.stopRunning"), () => void stopRunningQueuedTask("stop"), "task-queue-action task-queue-text-action"),
      queueActionButton(t("queue.skipRunning"), t("queue.skipRunning"), () => void stopRunningQueuedTask("skip"), "task-queue-action task-queue-text-action"),
    );
    row.append(order, badge, text, actions);
    list.appendChild(row);
  }
  items.forEach((item, index) => {
    const row = document.createElement("li");
    row.className = item.failed
      ? "task-queue-item failed"
      : "task-queue-item";
    const order = document.createElement("span");
    order.className = "task-queue-order";
    order.textContent = String(index + 1);
    const preview = item.attachment?.name
      ? `${item.text} · ${item.attachment.name}`
      : item.text;
    const actions = document.createElement("span");
    actions.className = "task-queue-actions";
    if (editingTaskId === item.id) {
      actions.classList.add("editing");
      const input = document.createElement("input");
      input.type = "text";
      input.className = "task-queue-edit-input";
      input.value = item.text;
      input.setAttribute("aria-label", t("queue.edit"));
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          saveTaskQueueEdit(item.id, input);
        } else if (event.key === "Escape") {
          event.preventDefault();
          cancelTaskQueueEdit();
        }
      });
      actions.append(
        input,
        queueActionButton("✓", t("queue.saveEdit"), () => saveTaskQueueEdit(item.id, input)),
        queueActionButton("×", t("common.cancel"), cancelTaskQueueEdit),
      );
      row.append(order, actions);
      list.appendChild(row);
      return;
    }
    const text = document.createElement("span");
    text.className = "task-queue-text";
    text.textContent = preview;
    text.title = preview;
    if (item.failed) {
      const badge = document.createElement("span");
      badge.className = "task-queue-failed";
      badge.textContent = t("queue.failed");
      actions.append(
        queueActionButton("✎", t("queue.edit"), () => startTaskQueueEdit(item.id)),
        queueActionButton(t("queue.retry"), t("queue.retry"), () => retryQueuedTask(item.id), "task-queue-action task-queue-text-action"),
        queueActionButton(t("queue.skip"), t("queue.skip"), () => removeQueuedTask(item.id), "task-queue-action task-queue-text-action"),
      );
      row.append(order, badge, text, actions);
      list.appendChild(row);
      return;
    }
    actions.append(
      queueActionButton("↑", t("queue.moveUp"), () => moveQueuedTask(item.id, -1), "task-queue-action", index === 0),
      queueActionButton("↓", t("queue.moveDown"), () => moveQueuedTask(item.id, 1), "task-queue-action", index === items.length - 1),
      queueActionButton("✎", t("queue.edit"), () => startTaskQueueEdit(item.id)),
      queueActionButton("×", t("queue.remove"), () => removeQueuedTask(item.id)),
    );
    row.append(order, text, actions);
    list.appendChild(row);
  });
}

// Move the typed message into the queue and clear the composer for the next
// one. The attachment and skill chip travel with the task that claimed them.
function queueChatMessage(content) {
  const task = {
    text: content || t("chat.defaultAttachmentPrompt"),
    attachment: pendingAttachment,
    skills: pendingSkill ? [pendingSkill] : null,
  };
  if (!conversationId) {
    const queued = taskQueue.enqueue(task);
    if (!queued) {
      showNotice(t("queue.full", { limit: TASK_QUEUE_LIMIT }), true);
      return false;
    }
    $("input").value = "";
    clearAttachment();
    clearPendingSkill();
    resizeInput();
    updateSendState();
    renderTaskQueue();
    return true;
  }
  if (taskQueue.size >= TASK_QUEUE_LIMIT) {
    showNotice(t("queue.full", { limit: TASK_QUEUE_LIMIT }), true);
    return false;
  }
  // Saved conversations send the task to the server queue, where the worker
  // runs it even after this page closes. Clear the composer now; on a failed
  // save put the text back when the user has not typed something else.
  const target = conversationId;
  $("input").value = "";
  clearAttachment();
  clearPendingSkill();
  resizeInput();
  updateSendState();
  void queueApiRequest(target, "/items", { method: "POST", body: task }).then(
    (state) => {
      if (state && conversationId === target) {
        applyTaskQueueState(state);
        return;
      }
      if (conversationId === target && !$("input").value.trim()) {
        $("input").value = task.text;
        resizeInput();
        updateSendState();
      }
    },
  );
  return true;
}

// A turn just settled: drop this conversation from the live work list, since
// a stale entry can block the queue when a hidden tab misses the push event,
// then start the next waiting task if the conversation is idle.
function resumeQueueAfterTurn(id) {
  if (id) {
    const turns = liveWorkState.turns.filter(
      (turn) => turn.conversation_id !== id,
    );
    if (turns.length !== liveWorkState.turns.length) {
      liveWorkState = { ...liveWorkState, turns };
      renderLiveIndicators();
    }
    if (id === conversationId) void loadTaskQueueForConversation(id);
  }
  runNextQueuedTask();
}

// Whether the open conversation waits for the user to answer a tool approval.
// The earlier task is not finished until it is approved (or the prompt
// expires), so the queue holds and new messages join it instead of starting a
// turn that runs a later command.
function awaitingToolApproval() {
  return (
    Boolean(pendingApprovalPrompt(messages)) ||
    pendingApprovals(liveWorkState.approvals).some(
      (approval) => approval.conversation_id === conversationId,
    )
  );
}

// Start the oldest waiting task once the conversation is idle again. A page
// calls this when its turn settles, and the live work list calls it when
// another device's turn ends.
function runNextQueuedTask() {
  // Saved conversations run their queue in the server worker, not here. Only
  // a temporary chat (no conversation id) still runs its queue in this page.
  if (conversationId) return;
  // A reload aborts the running request; the page that is leaving must not
  // start the next task, or that task is lost before the new page loads it.
  if (pageUnloading) return;
  if (chatBusy || attachmentPreparing || !taskQueue.size) return;
  if (taskQueuePaused) return;
  // On load the saved queue waits for the first live read, so a turn on
  // another device is seen before a restored task starts.
  if (!liveStateLoaded) return;
  if (runningTurnFor(liveWorkState.turns, conversationId)) return;
  // A previous approval prompt that still waits for an answer holds the queue.
  if (awaitingToolApproval()) return;
  const head = taskQueue.head();
  // A failed task waits for the user to retry or skip it.
  if (!head || head.failed) return;
  const item = taskQueue.next();
  if (!item) return;
  renderTaskQueue();
  // The task that started is no longer waiting: keep the rest safe if the
  // page reloads while this turn runs.
  persistTaskQueue();
  // Not awaited: chatBusy is set synchronously by sendChatMessage, so this
  // call cannot start a second task, and the queued chain drains the next one.
  // The task brings its own attachment and skills, so a draft the user is
  // typing in the composer stays untouched.
  void sendChatMessage(item.text, item.skills, null, {
    queued: true,
    attachment: item.attachment || null,
    queuedTask: item,
  })
    .catch(() => restoreFailedQueuedTask(item))
    .finally(() => runNextQueuedTask());
}

async function sendChatMessage(
  content,
  requestedSkills = null,
  historyEntry = null,
  { hidden = false, queued = false, attachment = null, queuedTask = null } = {},
) {
  const toolResult = pendingToolResult;
  pendingToolResult = null;
  const questionAnswer = pendingQuestionAnswer;
  pendingQuestionAnswer = false;
  // A queued task brings its own attachment and skills, so the composer state
  // (a draft the user is typing while the queue runs) stays untouched.
  const turnAttachment = queued ? attachment : pendingAttachment;
  const blockedAttachment = attachmentProviderUnsupported(turnAttachment);
  if (blockedAttachment) {
    showNotice(
      t("attachment.providerUnsupported", {
        name: blockedAttachment.name,
        mime: blockedAttachment.mime_type,
      }),
      true,
    );
    if (queued && queuedTask) restoreFailedQueuedTask(queuedTask);
    return;
  }
  const sessionToken = chatSessionToken;
  userStopTurnId = null;
  // A new turn starts from the configured model; the previous answer's fallback
  // label no longer describes what will answer.
  setChatModelFallback("");
  // A previous send recorded its message but could not persist it. Retry that
  // save first, reusing the recorded message_id, so this submission does not add
  // a duplicate of it.
  if (failedSend && failedSend.sessionToken === sessionToken) {
    // Hold the composer while the retry save is in flight so a second submit
    // cannot start from the same unsaved message.
    chatBusy = true;
    updateSendState();
    const retried = await saveConversation(sessionToken);
    if (sessionToken !== chatSessionToken) {
      // invalidateChatSession() already reset the busy state for the new
      // session; leave it (and the Send button) to the newer send.
      return;
    }
    chatBusy = false;
    if (retried) {
      // Clear the flag only once the message is really persisted.
      failedSend = null;
      const staleWarning = document.querySelector(
        "#messages .message.assistant:last-child",
      );
      if (staleWarning?.textContent.includes(t("chat.saveWarning"))) {
        staleWarning.remove();
      }
    }
  }
  const userMessage = {
    role: "user",
    content: content || t("chat.defaultAttachmentPrompt"),
    message_id: newMessageId(),
  };
  if (turnAttachment) userMessage.attachment = turnAttachment;
  const appliedSkill =
    requestedSkills?.[requestedSkills.length - 1] ?? (queued ? null : pendingSkill);
  const skills = requestedSkills?.length
    ? requestedSkills
    : !queued && pendingSkill
      ? [pendingSkill]
      : null;
  if (appliedSkill) userMessage.skill = appliedSkill;
  if (toolResult) {
    userMessage.tool_result = true;
    userMessage.tool_name = toolResult.name || "";
  }
  if (questionAnswer) userMessage.question_answer = true;
  if (hidden) userMessage.hidden = true;
  const messageStart = messages.length;
  // Keep what this attempt adds so a failure can undo it even after another
  // conversation is opened while the request or its rollback is in flight.
  const queuedAttempt =
    queued && queuedTask
      ? {
          prefix: messages.slice(0, messageStart),
          compaction: contextCompaction,
          compactionCount,
          messageId: userMessage.message_id,
          conversationId: null,
        }
      : null;
  messages.push(userMessage);
  addMessage("user", userMessage.content, userMessage, messages.length - 1);
  addTypingIndicator();
  const turnStartedAt = Date.now();
  const busyOwner = ++sendSequence;
  chatBusyOwner = busyOwner;
  chatBusy = true;
  resetLiveTokens();
  // The same button is the Stop control now, so it stays enabled and switches
  // its icon/label until the turn ends.
  updateSendState();
  let targetConversationId = null;
  // Generation of the record these messages belong to, captured before
  // the session can change.
  let targetGeneration = null;
  // The agent card is removed in the finally block when a request throws
  // before the turn can finish normally.
  let agentProgress = null;
  // Kept outside the try so the catch knows which turn was stopped.
  let runningTurnId = null;
  // A turn whose answer reached this page is settled: the stored marker can go.
  // A request that failed before any answer keeps the marker so a reload can
  // collect the result the server may still be producing.
  let turnSettled = false;
  // Set when a queued task fails, so finally puts it back in the queue.
  let queuedFailed = false;
  try {
    const savedConversation = await saveConversation(sessionToken);
    if (sessionToken !== chatSessionToken) return;
    if (!savedConversation) {
      if (queued && queuedTask) {
        // Nothing reached the server: take the user message back off the
        // transcript and let the failed queue row handle the retry.
        messages.splice(messageStart);
        removeTypingIndicator();
        renderMessages();
        queuedFailed = true;
        return;
      }
      // Initial save failed: keep the user message in messages but
      // do NOT send the AI request. Record the failure so a retry
      // can reuse the exact same message (same message_id).
      failedSend = { message: userMessage, skills, sessionToken };
      addMessage(
        "assistant",
        t("chat.errorPrefix", { message: t("chat.saveWarning") }),
      );
      return;
    }
    targetConversationId = savedConversation.id;
    targetGeneration =
      savedConversation.generation || conversationGeneration || null;
    if (queuedAttempt) queuedAttempt.conversationId = targetConversationId;
    // Recorded only once the turn is saved, so a failed send is not recalled.
    // An automatic turn is not a prompt the user chose, so it stays out of the
    // recall list.
    if (!hidden) rememberPrompt(historyEntry ?? content);
    // A queued task leaves the composer alone: the user may already be typing
    // the next task or holding a new attachment there.
    if (!queued) {
      $("input").value = "";
      clearAttachment();
      resizeInput();
    }
    // The turn exists before the context work, so Stop reaches the compaction
    // too: it summarises the whole older transcript, the largest request of a
    // send, and a dead Stop button used to leave it running to completion.
    const turnId = newMessageId();
    runningTurnId = turnId;
    const turn = { id: turnId, abort: new AbortController() };
    activeTurn = turn;
    // Measure the turn that was just added, then compress the older part of
    // the conversation when the active context is about to overflow.
    await refreshContextReport();
    if (sessionToken !== chatSessionToken) return;
    await maybeAutoCompactContext({ turnId, signal: turn.abort.signal });
    if (sessionToken !== chatSessionToken) return;
    const payload = {
      messages: activeContextMessages(),
      thinking_level: $("chat-thinking-level").value,
      command_mode: $("chat-command-mode").value,
      model: $("chat-model-select").value,
      lang: currentLanguage,
    };
    if (skills?.length) payload.skills = skills;
    // The chosen mode decides whether this turn runs the agent loop.
    const agentMode = isWorkMode();
    payload.turn_id = turnId;
    payload.agent_mode = agentMode;
    // A temporary chat hides the handoff, so the server must not offer it.
    payload.temporary = !agentMode && temporaryChat;
    // Both modes stream, so the server can keep the turn running and a reload
    // can replay its events; the conversation id lets the restored page find
    // the turn it owns.
    payload.conversation_id = targetConversationId;
    rememberRunningTurn({
      turn_id: turnId,
      conversation_id: targetConversationId,
      kind: agentMode ? "agent" : "chat",
      started_at: turnStartedAt,
    });
    let data;
    let responseStatus;
    if (agentMode) agentProgress = createAgentProgressCard(turnStartedAt);
    const result = await requestAgentTurn(
      "/api/chat",
      payload,
      (name, event) => {
        if (name === "usage") {
          addLiveTokens(event);
          return;
        }
        if (!agentMode || !agentProgress) return;
        if (name === "tool_start") appendAgentToolStart(agentProgress, event);
        else if (name === "tool_result")
          appendAgentToolResult(agentProgress, event);
        else if (name === "thinking") appendAgentThinking(agentProgress, event);
      },
      turn.abort.signal,
    );
    turnSettled = true;
    responseStatus = result.status;
    data = result.data;
    if (agentProgress) finishAgentProgress(agentProgress, responseStatus);
    if (responseStatus < 200 || responseStatus >= 300)
      throw new Error(data.error || t("chat.error"));
    const assistantMessage = assistantMessageFrom(data);
    // Keep the tool rows that the card showed: they belong to this answer. The
    // server's copy covers a turn whose events this page never read.
    const turnSteps =
      stepsFromPayload(data.steps) || stepsFromProgress(agentProgress);
    if (turnSteps) assistantMessage.steps = turnSteps;
    if (sessionToken !== chatSessionToken) {
      // The page may have attached to this same turn again, such as when the
      // user opened the conversation after starting a new chat. That copy
      // already showed and saved the answer, so this request must not write it
      // a second time. Its marker is gone by then, and a marker still present
      // means nothing collected this turn yet: the answer is new even when an
      // earlier reply said the same words.
      if (
        !savedActiveTurns().some((item) => item.turn_id === turnId) &&
        targetConversationId &&
        conversationId === targetConversationId &&
        isSavedAnswer(messages, data.answer)
      ) {
        return;
      }
      if (targetConversationId && conversationId === targetConversationId) {
        messages.push(assistantMessage);
        removeTypingIndicator();
        addMessage("assistant", data.answer, assistantMessage, messages.length - 1);
      }
      await appendAssistantToHistory(
        targetConversationId,
        assistantMessage,
        targetGeneration,
      );
      return;
    }
    messages.push(assistantMessage);
    removeTypingIndicator();
    addMessage("assistant", data.answer, assistantMessage, messages.length - 1);
    // Show the model that really answered when the primary one was retried on
    // the configured fallback.
    setChatModelFallback(data.fallback_used || "");
    const saved = await saveConversation(sessionToken);
    if (!saved) {
      queuePendingAppend(
        targetConversationId,
        [assistantMessage],
        targetGeneration,
      );
      showNotice(t("chat.saveWarning"), true);
    }
  } catch (e) {
    // A reload aborts the request but the turn keeps running on the server.
    // Leave its marker in place so the reloaded page collects the real answer.
    if (pageUnloading) return;
    // The user pressed Stop and the server confirmed the cancellation: show a
    // divider instead of an error bubble (the turn did what was asked).
    if (userStopTurnId && userStopTurnId === runningTurnId) {
      userStopTurnId = null;
      turnSettled = true;
      addUserStopDivider();
      messages.push({
        role: "divider",
        content: USER_STOP_DIVIDER,
        message_id: newMessageId(),
      });
      // A stopped first turn is still a conversation: save it (and create the
      // record when it does not exist yet) with the question as its title, so
      // no model call is spent naming a turn that never answered.
      const saved = await saveConversation(sessionToken, { skipTitle: true });
      if (!saved) {
        if (targetConversationId) {
          queuePendingAppend(
            targetConversationId,
            [messages[messages.length - 1]],
            targetGeneration,
          );
        }
        showNotice(t("chat.saveWarning"), true);
      }
      return;
    }
    // Unexpected error after a successful save – just render the error. An
    // earlier unsaved message is retried before the next submission instead.
    const errorMessage = {
      role: "assistant",
      content: t("chat.errorPrefix", { message: e.message }),
      message_id: newMessageId(),
    };
    if (sessionToken !== chatSessionToken) {
      if (queued && queuedTask) {
        // The user opened another conversation while this queued task ran:
        // undo the old record and keep the failed task in its saved queue.
        const rolledBack = await rollbackQueuedAttempt(queuedAttempt);
        restoreQueuedFailureAfterSwitch(
          targetConversationId,
          queuedTask,
          queuedAttempt?.messageId,
        );
        if (!rolledBack) showNotice(t("queue.rollbackFailed"));
        return;
      }
      if (targetConversationId && conversationId === targetConversationId) {
        messages.push(errorMessage);
        addMessage("assistant", errorMessage.content, null, messages.length - 1);
      }
      if (targetConversationId) {
        await appendAssistantToHistory(
          targetConversationId,
          errorMessage,
          targetGeneration,
        );
      }
      return;
    }
    if (queued && queuedTask) {
      queuedFailed = true;
      // Remove the failed attempt from the transcript and the saved history so
      // Retry starts clean instead of adding a second copy of the prompt.
      const rolledBack = await rollbackQueuedAttempt(queuedAttempt);
      const prefix = queuedAttempt?.prefix ?? messages.slice(0, messageStart);
      if (
        sessionToken === chatSessionToken &&
        targetConversationId === conversationId
      ) {
        messages.splice(0, messages.length, ...prefix);
        if (queuedAttempt) {
          contextCompaction = queuedAttempt.compaction;
          compactionCount = queuedAttempt.compactionCount;
        }
        if (targetConversationId) persistedMessageCount = prefix.length;
        removeTypingIndicator();
        renderMessages();
        refreshContextReport();
        const errorText = t("chat.errorPrefix", { message: e.message });
        showNotice(
          rolledBack
            ? errorText
            : `${errorText} ${t("queue.rollbackFailed")}`,
          true,
        );
      } else {
        queuedFailed = false;
        restoreQueuedFailureAfterSwitch(
          targetConversationId,
          queuedTask,
          queuedAttempt?.messageId,
        );
        if (!rolledBack) showNotice(t("queue.rollbackFailed"));
      }
      return;
    }
    messages.push(errorMessage);
    addMessage("assistant", errorMessage.content, null, messages.length - 1);
    const saved = targetConversationId
      ? await saveConversation(sessionToken)
      : null;
    if (!saved && targetConversationId) {
      queuePendingAppend(
        targetConversationId,
        [errorMessage],
        targetGeneration,
      );
      showNotice(t("chat.saveWarning"), true);
    }
    await refreshConnectionState();
  } finally {
    if (turnSettled) forgetRunningTurn(runningTurnId);
    discardAgentProgress(agentProgress);
    if (chatBusyOwner === busyOwner) {
      // Only the turn that owns the composer may release it, whichever session
      // it ran in; a newer send keeps its own busy state.
      removeTypingIndicator();
      activeTurn = null;
      chatBusy = false;
      chatBusyOwner = 0;
      resetLiveTokens();
      if (!queued) {
        pendingSkill = null;
        updateSkillChip();
      }
      updateSendState();
      $("input").focus();
      // The answer changed the conversation size, so the meter follows it.
      refreshContextReport();
      if (queuedFailed && queuedTask && !(userStopTurnId && userStopTurnId === runningTurnId)) {
        restoreFailedQueuedTask(queuedTask);
      } else {
        resumeQueueAfterTurn(conversationId);
      }
    }
  }
}

// A page that reloads while a turn runs attaches to the same turn instead of
// starting over: the indicator stays (with the elapsed time from the original
// send) and the answer is saved when the server finishes.
async function resumeActiveTurn() {
  if (chatBusy) return;
  const entry = resumeCandidate(savedActiveTurns(), conversationId);
  if (!entry) return;
  const sessionToken = chatSessionToken;
  const targetConversationId = conversationId;
  const targetGeneration = conversationGeneration;
  const busyOwner = ++sendSequence;
  chatBusyOwner = busyOwner;
  chatBusy = true;
  resetLiveTokens();
  const turn = { id: entry.turn_id, abort: new AbortController() };
  activeTurn = turn;
  addTypingIndicator(entry.started_at);
  updateSendState();
  const agentMode = entry.kind === "agent";
  let agentProgress = agentMode
    ? createAgentProgressCard(entry.started_at)
    : null;
  let settled = false;
  try {
    const turnUrl = `/api/chat/turn/${encodeURIComponent(entry.turn_id)}`;
    const openTurn = () =>
      fetch(turnUrl, {
        headers: { Accept: "text/event-stream" },
        signal: turn.abort.signal,
      });
    let response = await openTurn();
    if (response.status === 404) {
      // A reload can beat the request that registers the turn by a moment.
      // Retry once before deciding the server never had it.
      await new Promise((resolve) => setTimeout(resolve, 800));
      if (pageUnloading) return;
      response = await openTurn();
    }
    if (response.status === 404) {
      // The server no longer holds the turn (a restart, or it aged out):
      // nothing left to collect.
      settled = true;
      return;
    }
    const contentType = response.headers.get("content-type") || "";
    if (!contentType.includes("text/event-stream")) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.error || t("chat.error"));
    }
    const final = await readAgentEventStream(response, (name, event) => {
      if (name === "usage") {
        addLiveTokens(event);
        return;
      }
      if (!agentMode || !agentProgress) return;
      if (name === "tool_start") appendAgentToolStart(agentProgress, event);
      else if (name === "tool_result")
        appendAgentToolResult(agentProgress, event);
      else if (name === "thinking") appendAgentThinking(agentProgress, event);
    });
    if (!final) throw new Error(t("chat.error"));
    settled = true;
    const status = Number(final.status) || 0;
    if (agentProgress) finishAgentProgress(agentProgress, status);
    const data = final.payload || {};
    // The turn may have been cancelled (Stop, or another page): the divider is
    // the whole result, so no error bubble is added for it.
    if (data.cancelled) {
      if (sessionToken !== chatSessionToken) {
        await appendAssistantToHistory(
          targetConversationId,
          {
            role: "divider",
            content: USER_STOP_DIVIDER,
            message_id: newMessageId(),
          },
          targetGeneration,
        );
      } else if (!messages.some((message) => message.content === USER_STOP_DIVIDER)) {
        addUserStopDivider();
        messages.push({
          role: "divider",
          content: USER_STOP_DIVIDER,
          message_id: newMessageId(),
        });
        await saveConversation(sessionToken, { skipTitle: true });
      }
      return;
    }
    if (status < 200 || status >= 300)
      throw new Error(data.error || t("chat.error"));
    const assistantMessage = assistantMessageFrom(data);
    // A resumed page keeps the rows it replayed from the turn's events.
    const resumedSteps =
      stepsFromPayload(data.steps) || stepsFromProgress(agentProgress);
    if (resumedSteps) assistantMessage.steps = resumedSteps;
    // A page that already saved this answer before the reload must not show it
    // twice. Only the end of the transcript can be that answer, so an earlier
    // reply with the same text is still a new turn.
    if (isSavedAnswer(messages, data.answer)) return;
    if (sessionToken !== chatSessionToken) {
      await appendAssistantToHistory(
        targetConversationId,
        assistantMessage,
        targetGeneration,
      );
      return;
    }
    // Queue worker messages carry queued: true. If this turn ran while the
    // page was closed, the worker finished later queued tasks before the page
    // came back to save this answer; put the answer before that first queued
    // message so the transcript keeps the order the turns really ran in.
    const firstQueued = messages.findIndex(
      (message) => message?.queued === true,
    );
    if (firstQueued >= 0) {
      messages.splice(firstQueued, 0, assistantMessage);
      removeTypingIndicator();
      setChatModelFallback(data.fallback_used || "");
      renderMessages();
      try {
        const response = await fetch(
          `/api/history/${encodeURIComponent(targetConversationId)}`,
          {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              messages: messages.map(historyMessagePayload),
              compaction: contextCompaction,
              compaction_count: compactionCount,
            }),
          },
        );
        if (!response.ok) throw new Error(t("chat.saveWarning"));
        const record = await response.json();
        conversationGeneration = record.generation || conversationGeneration;
        persistedMessageCount = messages.length;
        await loadHistoryList();
      } catch (error) {
        queuePendingAppend(
          targetConversationId,
          [assistantMessage],
          targetGeneration,
        );
        showNotice(t("chat.saveWarning"), true);
      }
    } else {
      messages.push(assistantMessage);
      removeTypingIndicator();
      addMessage("assistant", data.answer, assistantMessage, messages.length - 1);
      setChatModelFallback(data.fallback_used || "");
      const saved = await saveConversation(sessionToken);
      if (!saved) {
        queuePendingAppend(
          targetConversationId,
          [assistantMessage],
          targetGeneration,
        );
        showNotice(t("chat.saveWarning"), true);
      }
    }
  } catch (e) {
    // The page is leaving again: keep the marker for the next reload instead of
    // writing an error for a turn that may still be running.
    if (pageUnloading) return;
    if (userStopTurnId && userStopTurnId === entry.turn_id) {
      userStopTurnId = null;
      settled = true;
      addUserStopDivider();
      messages.push({
        role: "divider",
        content: USER_STOP_DIVIDER,
        message_id: newMessageId(),
      });
      await saveConversation(sessionToken, { skipTitle: true });
      return;
    }
    if (!settled) {
      // The server may still be working, and the marker stays for the next
      // reload; say so instead of leaving the page silent about the error.
      showNotice(t("chat.stillRunning"), true);
      return;
    }
    const errorMessage = {
      role: "assistant",
      content: t("chat.errorPrefix", { message: e.message }),
      message_id: newMessageId(),
    };
    if (sessionToken !== chatSessionToken) {
      await appendAssistantToHistory(
        targetConversationId,
        errorMessage,
        targetGeneration,
      );
      return;
    }
    messages.push(errorMessage);
    addMessage("assistant", errorMessage.content, null, messages.length - 1);
    const saved = targetConversationId
      ? await saveConversation(sessionToken)
      : null;
    if (!saved && targetConversationId) {
      queuePendingAppend(
        targetConversationId,
        [errorMessage],
        targetGeneration,
      );
      showNotice(t("chat.saveWarning"), true);
    }
  } finally {
    if (settled) forgetRunningTurn(entry.turn_id);
    discardAgentProgress(agentProgress);
    if (chatBusyOwner === busyOwner) {
      removeTypingIndicator();
      activeTurn = null;
      chatBusy = false;
      chatBusyOwner = 0;
      resetLiveTokens();
      updateSendState();
      $("input").focus();
      refreshContextReport();
      resumeQueueAfterTurn(conversationId);
    }
  }
}
function scheduleStatusText(value) {
  const status = String(value || "").trim();
  if (!status) return t("schedule.neverRun");
  // Jobs saved before the upgrade kept the Thai status values on disk.
  if (status === "success" || status === "สำเร็จ")
    return t("schedule.success");
  if (status === "failed" || status === "ล้มเหลว")
    return t("schedule.failed");
  return status;
}
function renderSchedules(items) {
  const list = $("schedule-list");
  if (!items.length) {
    list.innerHTML = `<p class="hint">${escapeHtml(t("schedule.empty"))}</p>`;
    return;
  }
  list.innerHTML = items
    .map(
      (job) => `
    <div class="schedule-item" data-schedule-id="${escapeHtml(job.id)}">
      <strong>${escapeHtml(job.name)}</strong>${job.running ? ` <span class="schedule-running">${escapeHtml(t("schedule.running"))}</span>` : ""}
      <small>${escapeHtml(job.schedule)} · ${job.provider ? `${escapeHtml(PROVIDER_LABELS_WEB[job.provider] || job.provider)} · ` : ""}${job.model ? `${escapeHtml(t("schedule.modelLabel", { model: job.model }))} · ` : ""}${job.enabled ? t("schedule.enabled") : t("schedule.disabled")} · ${escapeHtml(scheduleStatusText(job.last_status))}${scheduleRetryText(job, t) ? ` · ${escapeHtml(scheduleRetryText(job, t))}` : ""}</small>
      <small>${escapeHtml(job.prompt)}</small>
      ${job.discord_channel_id ? `<small>${escapeHtml(t("schedule.discordChannel", { id: job.discord_channel_id }))}</small>` : ""}
      <div class="schedule-item-actions">
        <button type="button" data-schedule-action="run">${t("schedule.runNow")}</button>
        <button type="button" data-schedule-action="edit">${t("schedule.edit")}</button>
        <button type="button" data-schedule-action="toggle" data-enabled="${job.enabled ? "true" : "false"}">${job.enabled ? t("schedule.toggleDisable") : t("schedule.toggleEnable")}</button>
        <button type="button" class="danger" data-schedule-action="delete">${t("common.delete")}</button>
      </div>
    </div>`,
    )
    .join("");
}
async function loadSchedules(options = {}) {
  // A background refresh must not stack requests or scold the user with a
  // notice every time the server is busy; the button and page loads still do.
  const quiet = Boolean(options.quiet);
  if (scheduleLoadInFlight) return;
  scheduleLoadInFlight = true;
  try {
    const response = await fetch("/api/schedules");
    // A 401 answers with HTML, so the failure must be reported instead of
    // leaving the old list on screen as if it were current.
    if (!response.ok) throw new Error(`${response.status}`);
    const data = await response.json();
    currentSchedules = data.items || [];
    currentScheduleTimezone =
      data.timezone || t("schedule.timezoneFallback");
    $("schedule-timezone").textContent = currentScheduleTimezone;
    const signature = schedulesSignature(currentSchedules);
    if (signature !== scheduleListSignature) {
      scheduleListSignature = signature;
      renderSchedules(currentSchedules);
    }
  } catch (error) {
    if (!quiet)
      showNotice(t("schedule.loadFailed", { error: error.message }), true);
  } finally {
    scheduleLoadInFlight = false;
  }
}
const scheduleRefresh = createViewRefresh({
  view: "schedule",
  refresh: () => loadSchedules({ quiet: true }),
  activeView,
  isHidden: () => document.hidden,
});
function stopScheduleRefresh() { scheduleRefresh.stop(); }
function startScheduleRefresh() { scheduleRefresh.start(); }
document.addEventListener("visibilitychange", scheduleRefresh.onVisibilityChange);
// The connector cards show what a running turn did, so they read the state
// again while their view is open.
const connectorRefresh = createViewRefresh({
  view: "connectors",
  refresh: refreshConnectorStates,
  activeView,
  isHidden: () => document.hidden,
  intervalMs: 10000,
});
document.addEventListener(
  "visibilitychange",
  connectorRefresh.onVisibilityChange,
);
// Another device or a background job can change what a view shows. A visible
// page holds one change stream and refreshes the open view at once; the timed
// refreshes above stay as a fallback for a network that cannot keep a stream.
const LIVE_VIEW_LOADERS = {
  usage: () => loadUsage(),
  schedule: () => loadSchedules({ quiet: true }),
  connectors: () => refreshConnectorStates(),
  memory: () => loadMemory(),
};
function refreshOpenView() {
  loadHistoryList();
  refreshLiveState();
  const loader = LIVE_VIEW_LOADERS[activeView()];
  if (loader) loader();
}
$("live-settings-reload")?.addEventListener("click", () =>
  window.location.reload(),
);
// The Settings view reloads its form on arrival, so the "changed elsewhere"
// notice has done its job once the user gets there.
function hideSettingsBanner() {
  const banner = $("live-settings-banner");
  if (banner) banner.hidden = true;
}
// The tokens the running turn has spent so far, summed from the per-round
// usage events the agent loop sends while it works.
let liveTurnTokens = 0;
function renderLiveTokens() {
  const element = $("live-tokens");
  if (!element) return;
  const show = liveTurnTokens > 0 && chatBusy;
  element.hidden = !show;
  element.textContent = show
    ? t("live.tokensTurn", { count: liveTurnTokens.toLocaleString() })
    : "";
}
function resetLiveTokens() {
  liveTurnTokens = 0;
  renderLiveTokens();
}
function addLiveTokens(event) {
  const usage = event && event.usage ? event.usage : event;
  const total = Number(
    usage?.total_tokens ??
      Number(usage?.input_tokens || 0) + Number(usage?.output_tokens || 0),
  );
  if (!Number.isFinite(total) || total <= 0) return;
  liveTurnTokens += total;
  renderLiveTokens();
}
// Pull a saved conversation's messages again when the server worker finishes a
// queued task in the background. Skip when this page is busy or has local
// messages that are not saved yet.
async function refreshOpenConversationMessages(id) {
  let response;
  try {
    response = await fetch(`/api/history/${encodeURIComponent(id)}`);
    if (!response.ok) return;
  } catch (error) {
    return;
  }
  let record;
  try {
    record = await response.json();
  } catch (error) {
    return;
  }
  if (conversationId !== id || chatBusy || temporaryChat) return;
  if (messages.length !== persistedMessageCount) return;
  const recordMessages = Array.isArray(record.messages) ? record.messages : [];
  messages.splice(0, messages.length, ...recordMessages);
  contextCompaction =
    record.compaction && typeof record.compaction === "object"
      ? record.compaction
      : null;
  compactionCount = Number(record.compaction_count) || 0;
  recordMessages.forEach((message) =>
    stampApprovalDeadline(message, record.server_time),
  );
  persistedMessageCount = recordMessages.length;
  seedPromptHistory(recordMessages);
  renderMessages();
  refreshContextReport();
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden || !conversationId) return;
  const id = conversationId;
  void loadTaskQueueForConversation(id);
  if (!chatBusy && messages.length === persistedMessageCount) {
    void refreshOpenConversationMessages(id);
  }
});

function applyLiveChange(change) {
  const topics = Array.isArray(change.topics) ? change.topics : [];
  // An empty topic list means the page cannot name what changed, so the open
  // view refreshes instead of staying stale.
  const everything = !topics.length;
  if (document.hidden) {
    // A hidden tab could only keep the stream for its notifications, so it
    // refreshes just the work state and leaves every view alone.
    if (everything || topics.includes("turns") || topics.includes("approvals")) {
      refreshLiveState();
    }
    return;
  }
  if (everything || topics.includes("history")) loadHistoryList();
  if ((everything || topics.includes("queue")) && conversationId) {
    void loadTaskQueueForConversation(conversationId);
  }
  if (
    (everything || topics.includes("history")) &&
    conversationId &&
    !chatBusy &&
    messages.length === persistedMessageCount
  ) {
    void refreshOpenConversationMessages(conversationId);
  }
  if (everything || topics.includes("presence")) loadAuthSessions();
  if (
    (everything || topics.includes("logs")) &&
    activeView() === "logs" &&
    logsLoaded
  ) {
    loadLogs();
  }
  // The settings page itself saves and reloads; a banner there would be noise.
  if (!everything && topics.includes("settings") && activeView() !== "settings") {
    const banner = $("live-settings-banner");
    if (banner) banner.hidden = false;
  }
  const view = activeView();
  const loader = LIVE_VIEW_LOADERS[view];
  if (loader && (everything || topics.includes(view))) loader();
  if (
    everything ||
    topics.includes("turns") ||
    topics.includes("approvals")
  ) {
    refreshLiveState();
  }
}
// The log list grows with every server event, so a change stream would refetch
// a whole list for each line. A slow refresh while the view is open is enough.
const logsRefresh = createViewRefresh({
  view: "logs",
  refresh: loadLogs,
  activeView,
  isHidden: () => document.hidden,
  intervalMs: 15000,
});
document.addEventListener("visibilitychange", logsRefresh.onVisibilityChange);
const liveUpdates = createLiveUpdates({
  connect: () => new EventSource("/api/live"),
  onChange: applyLiveChange,
});
// A hidden tab closes the stream: it must not hold a browser connection and a
// server thread for data nobody sees. It refreshes when it is shown again.
// A hidden tab closes the stream: it must not hold a browser connection and a
// server thread for data nobody sees. A tab that is allowed to raise system
// notifications is the exception: it keeps the stream, because a waiting
// approval or a finished turn is exactly what it must announce while hidden.
function setLiveUpdatesActive() {
  if (document.hidden && !canNotify()) liveUpdates.stop();
  else liveUpdates.start();
}
document.addEventListener("visibilitychange", () => {
  setLiveUpdatesActive();
  if (!document.hidden) refreshOpenView();
});
setLiveUpdatesActive();

// Work another device started, and tool approvals that wait for an answer, are
// read from one small endpoint. The change events above refresh it, so a page
// that is open shows the same waiting work without a reload.
// Named apart from the Gemini Live session state above: a second top-level
// `liveState` stops the whole page script with a duplicate declaration.
let liveWorkState = { turns: [], approvals: [] };
let liveWorkRequest = 0;
// A restored queue waits for the first live read before it starts a task.
let liveStateLoaded = false;
function canNotify() {
  return "Notification" in window && Notification.permission === "granted";
}
function notify(title, body) {
  // Only a hidden tab needs a system notification; a visible page shows the
  // banner instead.
  if (!document.hidden || !canNotify()) return;
  try {
    new Notification(title, { body, tag: "ai-web-live" });
  } catch (error) {
    /* A browser that refuses the notification must not break the page. */
  }
}
async function requestNotificationPermission() {
  // A browser only asks from a user gesture, so the first send does it.
  if (!("Notification" in window) || Notification.permission !== "default") {
    return;
  }
  try {
    await Notification.requestPermission();
  } catch (error) {
    /* Denied or unsupported; the banners still work. */
  }
}
function updateAttentionTitle() {
  const base = document.title.replace(/^● /, "");
  const waiting = liveWorkState.approvals.length > 0 && document.hidden;
  document.title = waiting ? `● ${base}` : base;
}
function announceLiveChanges(change) {
  if (!document.hidden) return;
  if (change.approvals > 0) {
    notify(
      t("live.approvalsTitle"),
      t("live.approvals", { count: change.approvals }),
    );
  } else if (change.finished.length) {
    notify(t("live.doneTitle"), t("live.doneBody"));
  }
}
function renderLiveIndicators() {
  const approvals = $("live-approvals-banner");
  if (approvals) {
    approvals.hidden = !liveWorkState.approvals.length;
    $("live-approvals-text").textContent = liveWorkState.approvals.length
      ? t("live.approvals", { count: liveWorkState.approvals.length })
      : "";
  }
  const turn = runningTurnFor(liveWorkState.turns, conversationId);
  const turnBanner = $("live-turn-banner");
  if (turnBanner) {
    // Our own turn already shows its waiting state in the transcript.
    turnBanner.hidden = !turn || chatBusy;
    $("live-turn-text").textContent = turnBanner.hidden
      ? ""
      : t("live.turnRunning");
  }
  updateAttentionTitle();
}
async function refreshLiveState() {
  const request = ++liveWorkRequest;
  try {
    const response = await fetch("/api/live/state", { cache: "no-store" });
    if (!response.ok) return;
    const data = await response.json();
    if (request !== liveWorkRequest) return;
    const next = {
      turns: Array.isArray(data.turns) ? data.turns : [],
      approvals: pendingApprovals(data.approvals),
    };
    const change = liveTransition(liveWorkState, next);
    liveWorkState = next;
    renderLiveIndicators();
    announceLiveChanges(change);
  } catch (error) {
    // A failed read keeps the last state; the next event tries again.
  } finally {
    liveStateLoaded = true;
    runNextQueuedTask();
  }
}
$("live-approvals-open")?.addEventListener("click", () => {
  const first = liveWorkState.approvals[0];
  if (first) void openConversation(first.conversation_id);
});
document.addEventListener("visibilitychange", updateAttentionTitle);
refreshLiveState();
let memoryStatusCache = null;
let memoryEntriesCache = { items: [], dreams: "" };
// Two loads can finish out of order; only the newest may update the caches.
let memoryLoadGeneration = 0;
let memoryLoaded = false;
function renderMemory() {
  if (memoryStatusCache) renderMemoryStatus(memoryStatusCache);
  renderMemoryEntries(memoryEntriesCache.items);
  $("memory-dreams").textContent =
    memoryEntriesCache.dreams || t("memory.noDreams");
}
function numberValue(id, fallback) {
  const raw = $(id).value.trim();
  if (!raw) return fallback;
  const value = Number(raw);
  return Number.isFinite(value) ? value : fallback;
}
function memoryPhaseLabel(phase) {
  if (phase === "light") return t("memory.phaseLight");
  if (phase === "rem") return t("memory.phaseRem");
  if (phase === "deep") return t("memory.phaseDeep");
  return phase;
}
function memoryStatusLabel(value) {
  if (value === "ok") return t("memory.statusOk");
  if (value === "degraded") return t("memory.statusDegraded");
  if (value === "failed") return t("memory.statusFailed");
  return value || "—";
}
function renderMemoryStatus(data) {
  const caps = data.capabilities || {};
  const stats = data.last_stats || {};
  const cells = [
    [t("memory.schedule"), data.schedule || "—"],
    [t("memory.threshold"), Number(data.threshold ?? 0).toFixed(2)],
    [
      t("memory.idle"),
      t("memory.idleMinutes", { minutes: data.idle_minutes ?? 0 }),
    ],
    [t("memory.messages"), String(data.messages ?? 0)],
    [t("memory.conversations"), String(data.conversations ?? 0)],
    [t("memory.promoted"), String(data.promoted_entries ?? 0)],
    [
      t("memory.index"),
      `${caps.vector || "?"} · FTS5 ${caps.fts5 ? "✓" : "✗"}`,
    ],
  ];
  $("memory-status").innerHTML = cells
    .map(
      ([label, value]) =>
        `<div class="memory-stat"><small>${escapeHtml(label)}</small><strong>${escapeHtml(String(value))}</strong></div>`,
    )
    .join("");
  const last = data.last_run_at
    ? t("memory.lastRunLine", {
        time: data.last_run_at,
        status: memoryStatusLabel(data.last_run_status),
      })
    : t("memory.neverRun");
  // A run names the phase it works on now, so a long pass shows progress.
  const phase = data.progress && data.progress.phase ? String(data.progress.phase) : "";
  const runningText = phase
    ? t("memory.runningPhase", { phase: memoryPhaseLabel(phase) })
    : data.running
      ? t("memory.running")
      : "";
  const extra = `${last}${runningText ? ` · ${runningText}` : ""}${
    stats.promoted !== undefined
      ? ` · ${t("memory.lastRunPromoted", { count: stats.promoted })}`
      : ""
  }`;
  $("memory-last-run").textContent = extra;
  $("memory-capability").textContent = t("memory.capability", {
    version: caps.sqlite_version || "?",
    fts: caps.fts5 ? "✓" : "✗",
    vector: caps.vector || "?",
    embedding: caps.embedding || "?",
  });
  const paths = data.paths || {};
  $("memory-paths").textContent = t("memory.paths", {
    memory: paths.memory_file || "?",
    dreams: paths.dreams_file || "?",
    db: paths.database || "?",
  });
}
// Memory text often carries **emphasis** and `inline code` from the nightly
// summary. Escape first, then turn just those two markers into markup so a
// path or a stray angle bracket can never become HTML.
function memoryTextHtml(text) {
  return escapeHtml(text)
    .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`\n]+)`/g, "<code>$1</code>");
}
function renderMemoryEntries(items) {
  const list = $("memory-entries");
  if (!items.length) {
    list.innerHTML = `<p class="hint">${escapeHtml(t("memory.empty"))}</p>`;
    return;
  }
  list.innerHTML = items
    .map(
      (item) => `
    <div class="memory-entry">
      <div class="memory-entry-text">${memoryTextHtml(item.text || "")}</div>
      <div class="memory-entry-meta">
        <span class="memory-score">${escapeHtml(t("memory.score"))} ${Number(item.score || 0).toFixed(2)}</span>
        <span class="memory-date">${escapeHtml(item.date || "")}</span>
        ${item.pinned ? `<span class="memory-pinned">${escapeHtml(t("memory.pinned"))}</span>` : ""}
        <div class="memory-entry-actions">
          <button type="button" class="memory-pin" data-memory-pin="${escapeHtml(item.id)}" data-pinned="${item.pinned ? "1" : "0"}">${escapeHtml(t(item.pinned ? "memory.unpin" : "memory.pin"))}</button>
          <button type="button" class="danger" data-memory-id="${escapeHtml(item.id)}">${escapeHtml(t("memory.forget"))}</button>
        </div>
      </div>
    </div>`,
    )
    .join("");
}
async function loadMemory() {
  const generation = ++memoryLoadGeneration;
  // A live refresh keeps the entries on screen instead of flashing the
  // placeholder every time another device runs the engine.
  if (!memoryLoaded) {
    $("memory-entries").innerHTML = `<p class="hint">${escapeHtml(t("memory.loading"))}</p>`;
  }
  try {
    const [statusResponse, entriesResponse] = await Promise.all([
      fetch("/api/memory/status"),
      fetch("/api/memory/entries"),
    ]);
    if (!statusResponse.ok) throw new Error(`HTTP ${statusResponse.status}`);
    // A failed read is not an empty collection: report it instead of showing
    // "nothing has passed the threshold".
    if (!entriesResponse.ok) throw new Error(`HTTP ${entriesResponse.status}`);
    const status = await statusResponse.json();
    const entries = await entriesResponse.json();
    // A slower, older refresh must not restore the entries it saw first.
    if (generation !== memoryLoadGeneration) return;
    memoryStatusCache = status;
    memoryEntriesCache = { items: entries.items || [], dreams: entries.dreams || "" };
    memoryLoaded = true;
    renderMemory();
  } catch (error) {
    if (generation !== memoryLoadGeneration) return;
    // Keep the last good view (or say what failed) instead of leaving the
    // loading placeholder on screen.
    if (memoryLoaded) {
      renderMemory();
    } else {
      $("memory-entries").innerHTML = `<p class="hint">${escapeHtml(t("memory.error", { error: error.message }))}</p>`;
    }
    showNotice(t("memory.error", { error: error.message }), true);
  }
}
async function runMemory(dryRun) {
  const button = dryRun ? $("memory-dry-run") : $("memory-run");
  const original = button.textContent;
  button.disabled = true;
  button.textContent = t("memory.running");
  try {
    const response = await fetch("/api/memory/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dry_run: dryRun }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    const stats = data.stats || {};
    showNotice(
      dryRun
        ? t("memory.dryRunDone", { count: stats.promoted ?? 0 })
        : t("memory.runDone", {
            count: stats.promoted ?? 0,
            messages: stats.messages ?? 0,
          }),
    );
    await loadMemory();
  } catch (error) {
    showNotice(t("memory.error", { error: error.message }), true);
  } finally {
    button.disabled = false;
    button.textContent = original;
  }
}
async function reindexMemory() {
  const button = $("memory-reindex");
  const original = button.textContent;
  button.disabled = true;
  button.textContent = t("memory.running");
  try {
    const response = await fetch("/api/memory/reindex", { method: "POST" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    showNotice(t("memory.reindexed"));
    await loadMemory();
  } catch (error) {
    showNotice(t("memory.error", { error: error.message }), true);
  } finally {
    button.disabled = false;
    button.textContent = original;
  }
}
$("memory-run").addEventListener("click", () => runMemory(false));
$("memory-dry-run").addEventListener("click", () => runMemory(true));
$("memory-reindex").addEventListener("click", reindexMemory);
$("memory-entries").addEventListener("click", async (event) => {
  const pinButton = event.target.closest("button[data-memory-pin]");
  if (pinButton) {
    const memoryId = pinButton.dataset.memoryPin;
    const pinned = pinButton.dataset.pinned !== "1";
    pinButton.disabled = true;
    try {
      const response = await fetch(
        `/api/memory/entries/${encodeURIComponent(memoryId)}/pin`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pinned }),
        },
      );
      const data = await response.json();
      if (!response.ok)
        throw new Error(data.error || `HTTP ${response.status}`);
      await loadMemory();
    } catch (error) {
      showNotice(t("memory.error", { error: error.message }), true);
      pinButton.disabled = false;
    }
    return;
  }
  const button = event.target.closest("button[data-memory-id]");
  if (!button) return;
  if (button.dataset.confirm !== "1") {
    button.dataset.confirm = "1";
    button.textContent = t("memory.forgetConfirm");
    return;
  }
  const memoryId = button.dataset.memoryId;
  button.disabled = true;
  try {
    const response = await fetch(
      `/api/memory/entries/${encodeURIComponent(memoryId)}`,
      { method: "DELETE" },
    );
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    await loadMemory();
  } catch (error) {
    showNotice(t("memory.error", { error: error.message }), true);
    button.disabled = false;
  }
});
$("schedule-preset").addEventListener("change", () => {
  if ($("schedule-preset").value)
    $("schedule-expression").value = $("schedule-preset").value;
});
function updateScheduleFormMode() {
  const editing = Boolean(currentScheduleEditingId);
  $("schedule-submit").textContent = t(
    editing ? "schedule.saveEdit" : "schedule.add",
  );
  $("schedule-cancel").hidden = !editing;
}
function resetScheduleForm() {
  currentScheduleEditingId = "";
  $("schedule-form").reset();
  updateScheduleFormMode();
}
$("schedule-form").addEventListener("reset", () => {
  currentScheduleSelected = "";
  currentScheduleProvider = "";
  currentScheduleEditingId = "";
  updateScheduleFormMode();
  void refreshScheduleModels("", "");
});
$("schedule-cancel").addEventListener("click", () => {
  resetScheduleForm();
  showNotice(t("schedule.editCancelled"));
});
function updateScheduleProviderOptions(selected = currentScheduleProvider) {
  const select = $("schedule-provider");
  if (!select) return;
  // Every supported provider belongs here: the per-job choice is independent
  // of the providers shown in the Connection picker.
  const ids = Object.keys(PROVIDER_LABELS_WEB);
  if (selected && !ids.includes(selected)) ids.unshift(selected);
  select.innerHTML =
    `<option value="">${escapeHtml(t("schedule.useMainProvider"))}</option>` +
    ids
      .map(
        (provider) =>
          `<option value="${escapeHtml(provider)}">${escapeHtml(PROVIDER_LABELS_WEB[provider] || provider)}</option>`,
      )
      .join("");
  select.value = selected && ids.includes(selected) ? selected : "";
  currentScheduleProvider = select.value;
}
function updateScheduleModelOptions(
  models,
  selected = "",
  provider = currentScheduleProvider,
) {
  const select = $("schedule-model");
  const choices = models || [];
  const blank = provider
    ? `<option value="" disabled>${escapeHtml(t("schedule.selectProviderModel"))}</option>`
    : `<option value="">${escapeHtml(t("schedule.useMainModel"))}</option>`;
  select.innerHTML =
    blank +
    choices
      .map(
        (model) =>
          `<option value="${escapeHtml(model.id || model)}">${escapeHtml(model.name || model.id || model)}</option>`,
      )
      .join("");
  if (
    selected &&
    !choices.some((model) => (model.id || model) === selected)
  ) {
    // Keep a stored model selectable even when the provider list changed.
    select.insertAdjacentHTML(
      "beforeend",
      `<option value="${escapeHtml(selected)}">${escapeHtml(selected)}</option>`,
    );
  }
  select.value = selected || "";
  select.setAttribute("aria-required", provider ? "true" : "false");
  currentScheduleModels = choices;
  currentScheduleSelected = select.value;
}
async function refreshMemoryModelOptions(provider) {
  const generation = ++memoryModelsRequest;
  let models = [];
  if (!provider) {
    models = currentChatModelsAll;
  } else {
    try {
      const response = await fetch(
        `/api/models?provider=${encodeURIComponent(provider)}`,
      );
      const data = await response.json().catch(() => ({}));
      models = Array.isArray(data.models) ? data.models : [];
    } catch (error) {
      models = [];
    }
  }
  if (generation !== memoryModelsRequest) return;
  const list = $("memory_model_options");
  if (!list) return;
  list.innerHTML = models
    .map((model) => {
      const id = model.id || model;
      const label = model.name || id;
      return `<option value="${escapeHtml(id)}">${escapeHtml(label)}</option>`;
    })
    .join("");
}
async function refreshScheduleModels(provider, selected = "") {
  const generation = ++scheduleModelsRequest;
  if (!provider) {
    updateScheduleModelOptions(currentChatModelsAll, selected, "");
    return;
  }
  try {
    const response = await fetch(
      `/api/models?provider=${encodeURIComponent(provider)}`,
    );
    const data = await response.json().catch(() => ({}));
    if (generation !== scheduleModelsRequest) return;
    const models =
      Array.isArray(data.models) && data.models.length
        ? data.models
        : (MODEL_OPTIONS[provider]?.models || []).map((id) => ({ id }));
    updateScheduleModelOptions(models, selected, provider);
  } catch (error) {
    if (generation !== scheduleModelsRequest) return;
    updateScheduleModelOptions(
      (MODEL_OPTIONS[provider]?.models || []).map((id) => ({ id })),
      selected,
      provider,
    );
  }
}
$("schedule-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const submitButton = $("schedule-submit");
  if (submitButton.disabled) return;
  const editing = Boolean(currentScheduleEditingId);
  const provider = $("schedule-provider").value;
  const model = $("schedule-model").value;
  if (provider && !model) {
    return showNotice(t("schedule.modelRequired"), true);
  }
  submitButton.disabled = true;
  try {
  const response = await fetch(editing ? `/api/schedules/${currentScheduleEditingId}` : "/api/schedules", {
    method: editing ? "PATCH" : "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: $("schedule-name").value.trim(),
      schedule: $("schedule-expression").value.trim(),
      provider,
      model,
      discord_channel_id: $("schedule-discord-channel").value.trim(),
      key_names: $("schedule-key-names").value
        .split(",")
        .map((item) => item.trim())
        .filter((item) => item.length > 0),
      prompt: $("schedule-prompt").value.trim(),
      enabled: $("schedule-enabled").checked,
    }),
  });
  const data = await response.json();
  if (!response.ok)
    return showNotice(data.error || t("schedule.addFailed"), true);
  resetScheduleForm();
  await loadSchedules();
  showNotice(t(editing ? "schedule.updated" : "schedule.added"));
  } catch (error) {
    showNotice(t("schedule.addFailed"), true);
  } finally {
    submitButton.disabled = false;
  }
});
$("schedule-list").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-schedule-action]");
  if (!button) return;
  const id = button.closest("[data-schedule-id]").dataset.scheduleId;
  if (button.dataset.scheduleAction === "edit") {
    const job = currentSchedules.find((item) => item.id === id);
    if (!job) return;
    currentScheduleEditingId = id;
    $("schedule-name").value = job.name || "";
    $("schedule-expression").value = job.schedule || "";
    $("schedule-provider").value = job.provider || "";
    currentScheduleProvider = $("schedule-provider").value;
    await refreshScheduleModels(job.provider || "", job.model || "");
    $("schedule-discord-channel").value = job.discord_channel_id || "";
    $("schedule-key-names").value = (job.key_names || []).join(", ");
    $("schedule-prompt").value = job.prompt || "";
    $("schedule-enabled").checked = job.enabled !== false;
    updateScheduleFormMode();
    $("schedule-name").focus();
    showNotice(t("schedule.editing"));
    return;
  }
  if (button.dataset.scheduleAction === "run") {
    if (button.disabled) return;
    button.disabled = true;
    try {
    const response = await fetch(`/api/schedules/${id}/run`, { method: "POST" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || t("schedule.addFailed"));
    showNotice(data.error || t("schedule.started"), !response.ok);
    await loadSchedules();
    } catch (error) {
      showNotice(error.message || t("schedule.addFailed"), true);
    } finally {
      button.disabled = false;
    }
    return;
  }
  if (button.disabled) return;
  button.disabled = true;
  try {
  if (button.dataset.scheduleAction === "delete") {
    const response = await fetch(`/api/schedules/${id}`, { method: "DELETE" });
    if (!response.ok) throw new Error(t("schedule.addFailed"));
  } else {
    const response = await fetch(`/api/schedules/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        enabled: button.dataset.enabled !== "true",
      }),
    });
    if (!response.ok) throw new Error(t("schedule.addFailed"));
  }
  await loadSchedules();
  } catch (error) {
    showNotice(error.message || t("schedule.addFailed"), true);
  } finally {
    button.disabled = false;
  }
});
function showNotice(text, error = false) {
  if (error) {
    showErrorDialog(text);
    return;
  }
  const n = $("notice");
  n.textContent = text;
  n.className = "notice";
  n.style.display = "block";
  setTimeout(() => (n.style.display = "none"), 4000);
}
function showErrorDialog(text) {
  const existing = $("app-error-dialog-backdrop");
  if (existing) {
    $("app-error-dialog-message").textContent = String(text);
    return;
  }
  const backdrop = document.createElement("div");
  backdrop.id = "app-error-dialog-backdrop";
  backdrop.className = "modal-backdrop open";
  const modal = document.createElement("div");
  modal.className = "modal";
  modal.setAttribute("role", "alertdialog");
  modal.setAttribute("aria-modal", "true");
  modal.setAttribute("aria-labelledby", "app-error-dialog-title");
  modal.setAttribute("aria-describedby", "app-error-dialog-message");
  const heading = document.createElement("h3");
  heading.id = "app-error-dialog-title";
  heading.textContent = t("notice.errorTitle");
  const message = document.createElement("p");
  message.id = "app-error-dialog-message";
  message.textContent = String(text);
  const actions = document.createElement("div");
  actions.className = "modal-actions";
  const closeButton = document.createElement("button");
  closeButton.type = "button";
  closeButton.className = "modal-cancel";
  closeButton.textContent = t("common.close");
  actions.append(closeButton);
  modal.append(heading, message, actions);
  backdrop.append(modal);
  document.body.append(backdrop);

  const trigger = document.activeElement;
  const close = () => {
    document.removeEventListener("keydown", onKeyDown);
    backdrop.remove();
    if (trigger && typeof trigger.focus === "function" && document.contains(trigger)) {
      trigger.focus();
    }
  };
  const onKeyDown = (event) => {
    if (event.key === "Escape") {
      close();
      return;
    }
    if (event.key === "Tab") {
      event.preventDefault();
      closeButton.focus();
    }
  };
  closeButton.addEventListener("click", close);
  backdrop.addEventListener("click", (event) => {
    if (event.target === backdrop) close();
  });
  document.addEventListener("keydown", onKeyDown);
  closeButton.focus();
}
const MODEL_OPTIONS = {
  openai: {
    label: "OpenAI / OpenAI-compatible",
    models: [
      "gpt-4.1-mini",
      "gpt-4.1",
      "gpt-4o-mini",
      "gpt-4o",
      "o4-mini",
      "o3",
    ],
  },
  gemini: {
    label: "Google Gemini",
    models: [
      "gemini-2.5-flash",
      "gemini-2.5-pro",
      "gemini-2.0-flash",
      "gemini-1.5-pro",
    ],
  },
  anthropic: {
    label: "Anthropic Claude",
    models: [
      "claude-sonnet-4-5",
      "claude-opus-4-1",
      "claude-3-7-sonnet-latest",
      "claude-3-5-haiku-latest",
    ],
  },
};
const PROVIDER_BASE_URLS = {
  openai: "https://api.openai.com/v1",
  gemini: "https://generativelanguage.googleapis.com/v1beta",
  anthropic: "https://api.anthropic.com/v1",
  hf: "https://router.huggingface.co/v1",
  or: "https://openrouter.ai/api/v1",
  groq: "https://api.groq.com/openai/v1",
  deepseek: "https://api.deepseek.com/v1",
  xai: "https://api.x.ai/v1",
  mistral: "https://api.mistral.ai/v1",
  together: "https://api.together.xyz/v1",
  ollama: "http://127.0.0.1:11434/v1",
  lmstudio: "http://127.0.0.1:1234/v1",
  custom: "",
};
// The server owns the provider catalog (core/provider_catalog.py), so the page
// renders its selectors and Base URL defaults from that one list instead of
// keeping a second copy that drifts.
function rememberProviderCatalog(providers) {
  if (!Array.isArray(providers)) return;
  providers.forEach((item) => {
    if (!item || !item.id) return;
    PROVIDER_LABELS_WEB[item.id] = item.label || item.id;
    // An empty catalog URL marks an endpoint the user must supply; keeping it
    // empty is what stops another provider's host being used by default.
    PROVIDER_BASE_URLS[item.id] = item.base_url || "";
  });
}
function applyProviderCatalog(providers) {
  if (!Array.isArray(providers) || !providers.length) return;
  const options = providers
    .filter((item) => item && item.id)
    .map(
      (item) =>
        `<option value="${escapeHtml(item.id)}">${escapeHtml(item.label || item.id)}</option>`,
    )
    .join("");
  rememberProviderCatalog(providers);
  $("provider").innerHTML = options;
  $("fallback_provider_select").innerHTML = options;
  $("visible_models_provider").innerHTML = options;
  $("memory_provider").innerHTML =
    `<option value="">${escapeHtml(t("memory.providerInherit"))}</option>` +
    options;
  updateScheduleProviderOptions(currentScheduleProvider);
}
// Rebuild the Connection provider selects from the full catalog, keeping only
// the providers the user chose to show. The active choice is kept even when it
// is hidden, so unticking a provider never silently changes the chat provider
// behind the user's back.
function applyProviderVisibility() {
  const full = Array.from($("visible_models_provider").options);
  if (!full.length) return;
  const ids = full.map((option) => option.value);
  const allowed = new Set(visibleProviders.length ? visibleProviders : ids);
  ["provider", "fallback_provider_select"].forEach((id) => {
    const select = $(id);
    if (!select) return;
    const current = select.value;
    const visible = full.filter((option) => allowed.has(option.value));
    if (current && !allowed.has(current)) {
      const active = full.find((option) => option.value === current);
      if (active) visible.unshift(active);
    }
    select.innerHTML = visible
      .map(
        (option) =>
          `<option value="${escapeHtml(option.value)}">${escapeHtml(option.textContent)}</option>`,
      )
      .join("");
    select.value =
      current && Array.from(select.options).some((option) => option.value === current)
        ? current
        : visible[0]?.value || "";
  });
}
function updateModelOptions(provider, selected = "", models = null) {
  const select = $("model_select");
  const choices = models?.length
    ? models
    : MODEL_OPTIONS[provider]?.models || [];
  select.innerHTML =
    choices
      .map(
        (model) =>
          `<option value="${escapeHtml(model.id || model)}">${escapeHtml(model.name || model.id || model)}</option>`,
      )
      .join("") +
    `<option value="__custom__">${escapeHtml(t("model.custom"))}</option>`;
  if (choices.some((model) => (model.id || model) === selected)) {
    select.value = selected;
    $("model_custom").style.display = "none";
  } else if (selected) {
    select.value = "__custom__";
    $("model_custom").value = selected;
    $("model_custom").style.display = "block";
  } else {
    select.value = choices[0]
      ? choices[0].id || choices[0]
      : "__custom__";
    $("model_custom").style.display = choices.length ? "none" : "block";
  }
  rememberSelectedModel(provider);
}
let modelsRequestGeneration = 0;
async function fetchModels(provider, selected = "", apiKey = "") {
  const generation = ++modelsRequestGeneration;
  chatModelsProvider = provider;
  $("model_status").textContent = t("model.fetching");
  try {
    const r = apiKey
      ? await fetch("/api/models", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            provider,
            api_key: apiKey,
            base_url: $("base_url").value.trim(),
          }),
        })
      : await fetch(
          `/api/models?provider=${encodeURIComponent(provider)}`,
        );
    const data = await r.json();
    // A newer request (for example another key edit) owns the UI now.
    if (generation !== modelsRequestGeneration) return;
    if (!r.ok) {
      if (Array.isArray(data.models) && data.models.length) {
        currentChatModelsAll = data.models;
        updateModelOptions(provider, selected, data.models);
        updateChatModelOptions(data.models, selected);
        if (!currentScheduleProvider)
          updateScheduleModelOptions(data.models, "", "");
      }
      throw new Error(data.error || t("model.fetchError"));
    }
    // The fallback list is owned by fetchFallbackModels and the provider chosen
    // in fallback_provider_select; a primary lookup must not overwrite it.
    currentChatModelsAll = data.models;
    updateModelOptions(provider, selected, data.models);
    updateChatModelOptions(data.models, selected);
    if (!currentScheduleProvider)
      updateScheduleModelOptions(data.models, "", "");
    setModelStatus("model.fetched", { count: data.models.length });
  } catch (e) {
    if (generation !== modelsRequestGeneration) return;
    currentChatModelsAll = MODEL_OPTIONS[provider]?.models || [];
    updateModelOptions(provider, selected);
    updateChatModelOptions(currentChatModelsAll, selected);
    if (!currentScheduleProvider)
      updateScheduleModelOptions(currentChatModelsAll, "", "");
    setModelStatus("model.fallback", {}, e.message);
  }
}
function updateFallbackModelOptions(models, selected = "") {
  const select = $("fallback_model_select");
  const choices = models?.length ? models : [];
  select.innerHTML =
    `<option value="">${escapeHtml(t("settings.fallbackNone"))}</option>` +
    choices
      .map(
        (model) =>
          `<option value="${escapeHtml(model.id || model)}">${escapeHtml(model.name || model.id || model)}</option>`,
      )
      .join("");
  if (
    selected &&
    !choices.some((model) => (model.id || model) === selected)
  ) {
    select.insertAdjacentHTML(
      "beforeend",
      `<option value="${escapeHtml(selected)}">${escapeHtml(selected)}</option>`,
    );
  }
  select.value = selected || "";
  currentFallbackModels = choices;
  currentFallbackSelected = select.value;
}
async function fetchFallbackModels(provider, selected = "") {
  const generation = ++fallbackModelsRequestGeneration;
  try {
    const r = await fetch(`/api/models?provider=${encodeURIComponent(provider)}`);
    const data = await r.json();
    if (generation !== fallbackModelsRequestGeneration) return;
    updateFallbackModelOptions(
      r.ok && Array.isArray(data.models) ? data.models : MODEL_OPTIONS[provider]?.models || [],
      selected,
    );
  } catch (e) {
    if (generation !== fallbackModelsRequestGeneration) return;
    updateFallbackModelOptions(MODEL_OPTIONS[provider]?.models || [], selected);
  }
}
function currentModel() {
  return $("model_select").value === "__custom__"
    ? $("model_custom").value.trim()
    : $("model_select").value;
}
function confirmDialog({ title, text, confirmLabel }) {
  return new Promise((resolve) => {
    const backdrop = document.createElement("div");
    backdrop.className = "modal-backdrop open";
    const modal = document.createElement("div");
    modal.className = "modal";
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");
    const heading = document.createElement("h3");
    heading.textContent = title;
    const body = document.createElement("p");
    body.textContent = text;
    const actions = document.createElement("div");
    actions.className = "modal-actions";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "modal-cancel";
    cancel.textContent = t("common.cancel");
    const accept = document.createElement("button");
    accept.type = "button";
    accept.className = "modal-danger";
    accept.textContent = confirmLabel;
    actions.append(cancel, accept);
    modal.append(heading, body, actions);
    backdrop.append(modal);
    const trigger = document.activeElement;
    const close = (result) => {
      document.removeEventListener("keydown", onKey);
      backdrop.remove();
      // Focus goes back to whatever opened the dialog.
      if (
        trigger &&
        typeof trigger.focus === "function" &&
        document.contains(trigger)
      ) {
        trigger.focus();
      }
      resolve(result);
    };
    const onKey = (event) => {
      if (event.key === "Escape") {
        close(false);
        return;
      }
      if (event.key !== "Tab") return;
      // Keep Tab inside the dialog while it is open.
      const focusable = [cancel, accept].filter((element) => !element.disabled);
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    cancel.addEventListener("click", () => close(false));
    accept.addEventListener("click", () => close(true));
    backdrop.addEventListener("click", (event) => {
      if (event.target === backdrop) close(false);
    });
    document.addEventListener("keydown", onKey);
    document.body.append(backdrop);
    accept.focus();
  });
}

$("provider").addEventListener("change", () => {
  const provider = $("provider").value;
  // Save the model that belongs to the provider being left behind.
  rememberSelectedModel(activeProvider);
  const previousDefault = (PROVIDER_BASE_URLS[activeProvider] ?? "").replace(
    /\/+$/,
    "",
  );
  const currentBase = $("base_url").value.trim().replace(/\/+$/, "");
  if (currentBase && currentBase !== previousDefault) {
    customBaseUrls[activeProvider] = currentBase;
  } else {
    delete customBaseUrls[activeProvider];
  }
  $("base_url").value = customBaseUrls[provider] ?? PROVIDER_BASE_URLS[provider] ?? "";
  activeProvider = provider;
  $("api_key").value = "";
  updateApiKeyHint(provider);
  updateGeminiToolsVisibility();
  // Come back to the model this provider had before, not its first one.
  fetchModels(provider, selectedModels[provider] ?? "");
});
let apiKeyFetchTimer = null;
$("api_key").addEventListener("input", () => {
  // Any edit (including clearing the key) makes in-flight and debounced
  // responses stale, even before a new request is started.
  modelsRequestGeneration += 1;
  clearTimeout(apiKeyFetchTimer);
  const key = $("api_key").value.trim();
  if (key.length < 8) return;
  // Fetch with the key that was just typed, before it is saved, so the
  // model selector fills in as soon as the user finishes entering it.
  const keyProvider = $("provider").value;
  apiKeyFetchTimer = setTimeout(() => {
    if ($("provider").value !== keyProvider) return;
    fetchModels(keyProvider, currentModel(), key);
  }, 700);
});
$("fallback_provider_select").addEventListener("change", (event) => {
  fetchFallbackModels(event.target.value, "");
});
$("model_select").addEventListener("change", () => {
  $("model_custom").style.display =
    $("model_select").value === "__custom__" ? "block" : "none";
  if ($("model_select").value === "__custom__") $("model_custom").focus();
});
$("chat-model-select").addEventListener("change", (event) => {
  currentChatSelected = event.target.value;
  setChatModelFallback("");
  event.target.title = event.target.value
    ? `${t("chat.modelTitle")}: ${event.target.value}`
    : t("chat.modelTitle");
  refreshContextReport();
});
$("context-meter").addEventListener("click", async () => {
  await refreshContextReport();
  addCommandResult(contextDetailsText());
});
// The composer shows one button that opens a menu holding the model list and
// the thinking level, instead of two side-by-side selects. The native selects
// stay in the page (hidden) as the source of truth the rest of the app reads.
// When a turn had to retry on the fallback model, the composer shows the model
// that actually answered until the user picks one again.
let chatModelFallbackLabel = "";
function chatModelDisplayName() {
  if (chatModelFallbackLabel) return chatModelFallbackLabel;
  const select = $("chat-model-select");
  const option = select.options[select.selectedIndex];
  return (option?.textContent || select.value || t("model.none")).trim();
}
function setChatModelFallback(name) {
  const next = String(name || "").trim();
  if (next === chatModelFallbackLabel) return;
  chatModelFallbackLabel = next;
  updateChatModelButton();
}
function chatThinkingDisplayName() {
  const select = $("chat-thinking-level");
  const option = select.options[select.selectedIndex];
  return option ? option.textContent.trim() : "";
}
function updateChatModelButton() {
  const button = $("chat-model-button");
  if (!button) return;
  const name = chatModelDisplayName();
  button.disabled = $("chat-model-select").disabled;
  const usingFallback = Boolean(chatModelFallbackLabel);
  button.classList.toggle("fallback", usingFallback);
  button.title = usingFallback
    ? t("chat.modelFallbackTitle", { model: name })
    : `${t("chat.modelTitle")}: ${name}`;
  $("chat-model-button-label").textContent = name;
  $("chat-thinking-current").textContent = chatThinkingDisplayName();
}
function modelMenuItem(label, checked, onSelect, extraClass = "") {
  const item = document.createElement("button");
  item.type = "button";
  item.className = `model-menu-item${extraClass ? ` ${extraClass}` : ""}`;
  item.setAttribute("role", "menuitemradio");
  item.setAttribute("aria-checked", String(checked));
  const check = document.createElement("span");
  check.className = "model-menu-check";
  check.setAttribute("aria-hidden", "true");
  check.textContent = checked ? "✓" : "";
  const text = document.createElement("span");
  text.className = "model-menu-item-label";
  text.textContent = label;
  item.append(check, text);
  item.addEventListener("click", onSelect);
  return item;
}
function rebuildChatModelMenu() {
  const list = $("chat-model-menu-list");
  const select = $("chat-model-select");
  list.textContent = "";
  Array.from(select.options).forEach((option) => {
    list.appendChild(
      modelMenuItem(option.textContent.trim(), option.value === select.value, () =>
        chooseChatModel(option.value),
      ),
    );
  });
  const thinking = $("chat-thinking-menu");
  const thinkingSelect = $("chat-thinking-level");
  thinking.textContent = "";
  Array.from(thinkingSelect.options).forEach((option) => {
    thinking.appendChild(
      modelMenuItem(
        option.textContent.trim(),
        option.value === thinkingSelect.value,
        () => chooseChatThinking(option.value),
        "thinking-option",
      ),
    );
  });
  updateChatModelButton();
}
function chooseChatModel(value) {
  setChatModelFallback("");
  const select = $("chat-model-select");
  if (select.value !== value) {
    select.value = value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
  }
  updateChatModelButton();
  closeChatModelMenu();
}
function chooseChatThinking(value) {
  const select = $("chat-thinking-level");
  if (select.value !== value) {
    select.value = value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
  }
  updateChatModelButton();
  closeChatModelMenu();
}
function closeChatModelMenu() {
  const menu = $("chat-model-menu");
  if (menu.hidden) return;
  // Choosing or dismissing a row with the keyboard must not drop focus on the
  // body; a pointer user already has it on the trigger.
  const focusWasInside = menu.contains(document.activeElement);
  menu.hidden = true;
  $("chat-thinking-menu").hidden = true;
  $("chat-model-button").setAttribute("aria-expanded", "false");
  $("chat-thinking-button").setAttribute("aria-expanded", "false");
  if (focusWasInside) $("chat-model-button").focus({ preventScroll: true });
}
function openChatModelMenu() {
  // Focus deliberately stays on the trigger: the menu must not paint a focus
  // ring on the selected row the moment it opens. Tab moves into the rows.
  rebuildChatModelMenu();
  $("chat-thinking-menu").hidden = true;
  $("chat-thinking-button").setAttribute("aria-expanded", "false");
  $("chat-model-menu").hidden = false;
  $("chat-model-button").setAttribute("aria-expanded", "true");
}
$("chat-model-button").addEventListener("click", (event) => {
  event.stopPropagation();
  if ($("chat-model-menu").hidden) openChatModelMenu();
  else closeChatModelMenu();
});
$("chat-thinking-button").addEventListener("click", (event) => {
  event.stopPropagation();
  const list = $("chat-thinking-menu");
  list.hidden = !list.hidden;
  $("chat-thinking-button").setAttribute("aria-expanded", String(!list.hidden));
});
document.addEventListener("click", (event) => {
  if ($("chat-model-menu").hidden) return;
  if (event.target.closest(".model-pill")) return;
  closeChatModelMenu();
});
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || $("chat-model-menu").hidden) return;
  closeChatModelMenu();
});
updateChatModelButton();
$("memory_provider").addEventListener("change", (event) => {
  void refreshMemoryModelOptions(event.target.value);
});
$("schedule-provider").addEventListener("change", (event) => {
  currentScheduleProvider = event.target.value;
  currentScheduleSelected = "";
  void refreshScheduleModels(currentScheduleProvider, "");
});
$("schedule-model").addEventListener("change", (event) => {
  currentScheduleSelected = event.target.value;
});
$("fallback_model_select").addEventListener("change", (event) => {
  currentFallbackSelected = event.target.value;
});
function visibleModelIds(provider) {
  // An empty array is a real restriction ("hide every model"); only a missing
  // entry (undefined) means the provider is unrestricted.
  const ids = visibleModels[provider];
  return Array.isArray(ids) ? ids : null;
}
function filterChatModels(provider, models) {
  const listed = models || [];
  const allowedIds = visibleModelIds(provider);
  if (!allowedIds) return listed;
  const allowed = new Set(allowedIds.map(String));
  return listed.filter((model) => allowed.has(String(model.id || model)));
}
function visibleModelStateLabel(checked) {
  return checked ? t("settings.models.shown") : t("settings.models.hidden");
}
function visibleModelsStatus(provider, total, chosen) {
  const badge = $("visible-models-status");
  const restricted = Boolean(visibleModelIds(provider));
  badge.textContent = restricted
    ? t("settings.models.selectedCount", { count: chosen, total })
    : t("settings.models.allSelected", { count: total });
  badge.classList.toggle("restricted", restricted);
}
function modelRowMarkup(entry, checked) {
  // The friendly name is only worth a second line when the provider has one
  // that differs from the id the API expects.
  const name =
    entry.name && entry.name !== entry.id
      ? `<span class="visible-model-name">${escapeHtml(entry.name)}</span>`
      : "";
  return (
    `<label class="visible-model-row${checked ? "" : " hidden-model"}" data-search="${escapeHtml(
      `${entry.id} ${entry.name}`.toLowerCase(),
    )}">` +
    `<input type="checkbox" value="${escapeHtml(entry.id)}"${checked ? " checked" : ""} />` +
    `<span class="visible-model-text">${name}<span class="visible-model-id">${escapeHtml(entry.id)}</span></span>` +
    `<span class="visible-model-state">${escapeHtml(visibleModelStateLabel(checked))}</span>` +
    `</label>`
  );
}
// The provider picker searches the supported providers and shows the chosen
// one; its rows set the hidden select the model list already reads. The
// checkbox in each row decides whether the Connection page lists that
// provider, mirroring how the model rows decide the chat picker.
function providerIsShown(provider) {
  return !visibleProviders.length || visibleProviders.includes(provider);
}
function providerCatalogIds() {
  return Array.from($("visible_models_provider").options)
    .map((option) => option.value)
    .filter(Boolean);
}
function providerStateLabel(shown) {
  return shown ? t("settings.models.shown") : t("settings.models.hidden");
}
function providerRowMarkup(option) {
  const id = option.value;
  const label = option.textContent.trim();
  const shown = providerIsShown(id);
  // The slug is only worth a second line when it says more than the name.
  const idLine =
    label.toLowerCase() === id.toLowerCase()
      ? ""
      : `<span class="provider-id">${escapeHtml(id)}</span>`;
  return (
    `<div class="provider-row${shown ? "" : " hidden-provider"}" data-search="${escapeHtml(`${label} ${id}`.toLowerCase())}">` +
    `<input type="checkbox" class="provider-show" value="${escapeHtml(id)}"${shown ? " checked" : ""} aria-label="${escapeHtml(t("settings.models.providerShowAria", { name: label }))}" />` +
    `<button type="button" class="provider-option" data-provider="${escapeHtml(id)}" aria-label="${escapeHtml(t("settings.models.providerManageAria", { name: label }))}">` +
    `<span class="provider-text">` +
    `<span class="provider-name">${escapeHtml(label)}</span>` +
    idLine +
    `</span>` +
    `</button>` +
    `<span class="provider-state">${escapeHtml(providerStateLabel(shown))}</span>` +
    `</div>`
  );
}
function renderVisibleProviders() {
  const list = $("visible-provider-list");
  if (!list) return;
  list.innerHTML = Array.from($("visible_models_provider").options)
    .map(providerRowMarkup)
    .join("");
  syncVisibleProviders();
  applyVisibleProvidersFilter();
}
// One place owns the pressed state and the selected chip, so rendering and
// clicking cannot drift apart.
function syncVisibleProviders() {
  const select = $("visible_models_provider");
  $("visible-provider-list")
    .querySelectorAll(".provider-option")
    .forEach((button) => {
      const pressed = button.dataset.provider === select.value;
      button.setAttribute("aria-pressed", String(pressed));
      button.closest(".provider-row")?.classList.toggle("selected", pressed);
    });
  $("visible-provider-selected").textContent =
    select.selectedOptions[0]?.textContent || "";
}
function updateProviderRowState(box) {
  const row = box.closest(".provider-row");
  if (!row) return;
  row.classList.toggle("hidden-provider", !box.checked);
  const state = row.querySelector(".provider-state");
  if (state) state.textContent = providerStateLabel(box.checked);
}
function applyVisibleProvidersFilter() {
  const term = $("visible-models-provider-search").value.trim().toLowerCase();
  const items = $("visible-provider-list").querySelectorAll(".provider-row");
  let shown = 0;
  items.forEach((item) => {
    const match = !term || (item.dataset.search || "").includes(term);
    item.hidden = !match;
    if (match) shown += 1;
  });
  // An empty catalog is not a search miss; the model list reports that state.
  $("visible-provider-empty").hidden = !items.length || shown > 0;
}
$("visible-provider-list").addEventListener("click", (event) => {
  const button = event.target.closest("[data-provider]");
  const select = $("visible_models_provider");
  if (!button || select.value === button.dataset.provider) return;
  select.value = button.dataset.provider;
  // Update in place so the clicked button keeps keyboard focus.
  syncVisibleProviders();
  // The change handler clears the model search and loads this provider's list.
  select.dispatchEvent(new Event("change"));
});
// Ticking a provider adds it to the Connection picker; unticking removes it.
// The last visible provider stays ticked, because hiding every provider would
// leave the chat with no provider to choose at all.
$("visible-provider-list").addEventListener("change", (event) => {
  const box = event.target.closest(".provider-show");
  if (!box) return;
  const ids = providerCatalogIds();
  const shown = ids.filter((provider) => providerIsShown(provider));
  const provider = box.value;
  if (box.checked) {
    if (!shown.includes(provider)) shown.push(provider);
  } else {
    const remaining = shown.filter((item) => item !== provider);
    if (!remaining.length) {
      box.checked = true;
      showNotice(t("settings.models.providerMinimum"));
      return;
    }
    shown.length = 0;
    shown.push(...remaining);
  }
  // Every provider shown is stored as the empty default, so the value stays
  // canonical when the checkbox is ticked back on.
  visibleProviders =
    shown.length === ids.length
      ? []
      : ids.filter((item) => shown.includes(item));
  updateProviderRowState(box);
  applyProviderVisibility();
});
$("visible-models-provider-search").addEventListener(
  "input",
  applyVisibleProvidersFilter,
);
function applyVisibleModelsFilter() {
  const rows = Array.from(
    $("visible-models-list").querySelectorAll(".visible-model-row"),
  );
  const term = $("visible-models-search").value.trim().toLowerCase();
  let shown = 0;
  rows.forEach((row) => {
    const match = !term || (row.dataset.search || "").includes(term);
    row.hidden = !match;
    if (match) shown += 1;
  });
  const noMatch = $("visible-models-list").querySelector(".models-no-match");
  if (noMatch) noMatch.hidden = shown > 0;
}
function renderVisibleModels(provider, models) {
  const list = $("visible-models-list");
  const entries = (models || [])
    .map((model) => {
      const id = String(model.id || model);
      return { id, name: String(model.name || id) };
    })
    .filter((entry) => entry.id);
  visibleModelsList = entries;
  visibleModelsRenderedProvider = provider;
  if (!entries.length) {
    const message = visibleModelsError || t("settings.models.empty");
    list.innerHTML = `<p class="hint models-empty">${escapeHtml(message)}</p>`;
    $("visible-models-status").textContent = "";
    $("visible-models-status").classList.remove("restricted");
    return;
  }
  const allowedIds = visibleModelIds(provider);
  // Count only saved ids the provider still lists, so a stale id that the API
  // no longer returns is not reported as "shown" when no row is actually ticked.
  const listedIds = new Set(entries.map((entry) => entry.id));
  const chosen = new Set(
    allowedIds
      ? allowedIds.filter((id) => listedIds.has(id))
      : entries.map((entry) => entry.id),
  );
  list.innerHTML =
    entries.map((entry) => modelRowMarkup(entry, chosen.has(entry.id))).join("") +
    `<p class="hint models-empty models-no-match" hidden>${escapeHtml(t("settings.models.noMatch"))}</p>`;
  visibleModelsStatus(provider, entries.length, chosen.size);
  if ($("visible-models-search").value.trim()) applyVisibleModelsFilter();
}
function storeVisibleModels() {
  const boxes = Array.from(
    $("visible-models-list").querySelectorAll('input[type="checkbox"]'),
  );
  if (!boxes.length) return;
  // Save against the provider the checkboxes were rendered for: a list that
  // arrived for another provider must never be stored as this one's shortlist.
  const provider = visibleModelsRenderedProvider;
  if (!provider || provider !== $("visible_models_provider").value) return;
  boxes.forEach((box) => {
    const row = box.closest(".visible-model-row");
    if (!row) return;
    row.classList.toggle("hidden-model", !box.checked);
    const state = row.querySelector(".visible-model-state");
    if (state) state.textContent = visibleModelStateLabel(box.checked);
  });
  const chosen = boxes.filter((box) => box.checked).map((box) => box.value);
  // Every model checked is stored as "no restriction" so a model the provider
  // adds later shows up without editing this list again.
  if (chosen.length === boxes.length) delete visibleModels[provider];
  else visibleModels[provider] = chosen;
  visibleModelsStatus(provider, boxes.length, chosen.length);
}
async function loadVisibleModels() {
  const provider = $("visible_models_provider").value;
  const generation = ++visibleModelsRequest;
  $("visible-models-status").textContent = t("model.fetching");
  try {
    const response = await fetch(
      `/api/models?provider=${encodeURIComponent(provider)}`,
    );
    const data = await response.json().catch(() => ({}));
    // Another provider is selected by now (a settings reload or the user), so
    // this answer is stale: rendering it would save ids under the wrong one.
    if (generation !== visibleModelsRequest) return;
    if ($("visible_models_provider").value !== provider) return;
    if (!response.ok && !Array.isArray(data.models)) {
      throw new Error(data.error || t("settings.models.loadFailed"));
    }
    visibleModelsError = "";
    renderVisibleModels(provider, data.models || []);
  } catch (error) {
    if (generation !== visibleModelsRequest) return;
    visibleModelsError = error.message || t("settings.models.loadFailed");
    $("visible-models-list").innerHTML = `<p class="hint models-empty">${escapeHtml(visibleModelsError)}</p>`;
    $("visible-models-status").textContent = "";
    $("visible-models-status").classList.remove("restricted");
    visibleModelsList = [];
    visibleModelsRenderedProvider = "";
  }
}
// The status badge, row chips and empty/error text are built from t(), so a
// language switch must rebuild them without discarding ticks the user has not
// saved.
function refreshVisibleModelsLanguage() {
  const list = $("visible-models-list");
  const boxes = Array.from(list.querySelectorAll('input[type="checkbox"]'));
  boxes.forEach((box) => {
    const state = box
      .closest(".visible-model-row")
      ?.querySelector(".visible-model-state");
    if (state) state.textContent = visibleModelStateLabel(box.checked);
  });
  if (boxes.length && visibleModelsRenderedProvider) {
    visibleModelsStatus(
      visibleModelsRenderedProvider,
      boxes.length,
      boxes.filter((box) => box.checked).length,
    );
    const noMatch = list.querySelector(".models-no-match");
    if (noMatch) noMatch.textContent = t("settings.models.noMatch");
    return;
  }
  const hint = list.querySelector("p.hint.models-empty:not(.models-no-match)");
  if (hint) hint.textContent = visibleModelsError || t("settings.models.empty");
}
$("visible_models_provider").addEventListener("change", () => {
  // The search belongs to the previous provider's list.
  $("visible-models-search").value = "";
  loadVisibleModels();
});
$("visible-models-reload").addEventListener("click", loadVisibleModels);
$("visible-models-search").addEventListener("input", applyVisibleModelsFilter);
$("visible-models-all").addEventListener("click", () => {
  const provider = visibleModelsRenderedProvider;
  if (!provider) return;
  delete visibleModels[provider];
  renderVisibleModels(provider, visibleModelsList);
});
$("visible-models-none").addEventListener("click", () => {
  const provider = visibleModelsRenderedProvider;
  if (!provider || !visibleModelsList.length) return;
  // An empty list is a real restriction (show no model), not "no restriction".
  visibleModels[provider] = [];
  renderVisibleModels(provider, visibleModelsList);
});
$("visible-models-list").addEventListener("change", storeVisibleModels);
function updateChatModelOptions(models, selected = "") {
  const select = $("chat-model-select");
  // Remember every id/name we are shown (even ones the shortlist hides) so a
  // chat divider can still show the friendly name of a hidden model.
  (models || []).forEach((model) => {
    const id = model && model.id ? model.id : model;
    if (id) chatModelNameById.set(String(id), String((model && model.name) || id));
  });
  const listed = filterChatModels(chatModelsProvider, models);
  const choices = listed?.length ? listed : [];
  if (!choices.length) {
    select.innerHTML = `<option value="${escapeHtml(selected)}">${escapeHtml(selected || t("model.none"))}</option>`;
    select.value = selected;
    currentChatModels = [];
    currentChatSelected = selected;
    refreshModelDividers();
    updateChatModelButton();
    if (!$("chat-model-menu").hidden) rebuildChatModelMenu();
    return;
  }
  select.innerHTML = choices
    .map(
      (model) =>
        `<option value="${escapeHtml(model.id || model)}">${escapeHtml(model.name || model.id || model)}</option>`,
    )
    .join("");
  const selectedIsListed =
    selected && choices.some((model) => (model.id || model) === selected);
  if (selected && !selectedIsListed) {
    // Keep the configured model selectable even when the provider's list
    // does not include it, so sending never silently switches models.
    select.insertAdjacentHTML(
      "beforeend",
      `<option value="${escapeHtml(selected)}">${escapeHtml(selected)}</option>`,
    );
  }
  if (selected) select.value = selected;
  currentChatModels = choices;
  currentChatSelected = select.value;
  refreshModelDividers();
  updateChatModelButton();
  if (!$("chat-model-menu").hidden) rebuildChatModelMenu();
}
function updateSendState() {
  const value = $("input").value.trim();
  const isCommand = value.startsWith("/");
  const hasContent = Boolean(value) || Boolean(pendingAttachment);
  const send = $("send");
  const stop = $("stop");
  // While a turn runs or a tool approval waits, Stop cancels the turn and
  // Send adds the typed task to the queue; an empty composer has nothing to
  // queue, so Send is off.
  const queueing =
    chatBusy || awaitingToolApproval() || Boolean(taskQueueRunning);
  if (stop) stop.hidden = !chatBusy && !(taskQueueRunning && conversationId);
  send.classList.remove("stop-round");
  send.disabled = queueing
    ? !hasContent
    : !connectionState.connected && !isCommand;
  send.textContent = "↑";
  const label = queueing ? t("chat.queueSend") : t("chat.send");
  send.title = label;
  send.setAttribute("aria-label", label);
}
function updateGeminiToolsVisibility() {
  // Gemini Live, Decisions and managed agents only work with the Gemini
  // provider, and they are tools, so their entry points need the work mode too.
  const composerShow =
    connectionState.provider === "gemini" && isWorkMode();
  const composerButton = $("gemini-tools-button");
  if (composerButton) composerButton.hidden = !composerShow;
  // The Settings button reflects the currently selected (possibly unsaved)
  // provider, so it updates as the selection changes; the composer stays tied
  // to the active connection until the selection is saved.
  const selectedProvider =
    ($("provider") && $("provider").value) || connectionState.provider;
  const settingsShow = selectedProvider === "gemini";
  const settingsButton = $("gemini-open-tools");
  if (settingsButton) settingsButton.hidden = !settingsShow;
}
function updateConnectionUi() {
  const status = document.querySelector(".status");
  const modelName = connectionState.model || t("model.none");
  if (status) {
    status.textContent = connectionState.connected
      ? t("status.ready")
      : t("status.notReady");
    status.classList.toggle("offline", !connectionState.connected);
    status.title = connectionState.connected
      ? t("status.connectedTitle", { model: modelName })
      : connectionState.reason || t("status.notConnectedReason");
  }
  $("input").disabled = false;
  $("input").placeholder = connectionState.connected
    ? t("chat.placeholder")
    : connectionState.reason || t("status.inputDisabled");
  updateSendState();
  $("chat-model-select").disabled = !connectionState.connected;
  updateChatModelButton();
  updateGeminiToolsVisibility();
}
function setConnectionState(
  connected,
  model = "",
  reason = "",
  provider = "",
) {
  connectionState = {
    connected: !!connected,
    model,
    reason,
    provider: provider || connectionState.provider || "",
    known: true,
  };
  updateConnectionUi();
}
async function refreshConnectionState() {
  try {
    const r = await fetch(
      `/api/status?lang=${encodeURIComponent(currentLanguage)}`,
    );
    const data = await r.json();
    setConnectionState(
      !!data.ready,
      data.model || "",
      data.reason || "",
      data.provider || "",
    );
    return data;
  } catch (e) {
    setConnectionState(false, "", t("status.checkFailed"));
    return null;
  }
}
function applyChatMeta(settings) {
  if ("thinking_level" in settings) {
    $("chat-thinking-level").value = settings.thinking_level ?? "off";
    updateChatModelButton();
  }
  if (Array.isArray(settings.available_skills)) {
    availableSkills = settings.available_skills.map((item) => item.name);
  }
  if (Array.isArray(settings.skills)) {
    defaultSkills = settings.skills.map(String);
  }
  if (pendingSkill && !availableSkills.includes(pendingSkill)) {
    clearPendingSkill();
  }
  if (settings.provider) {
    connectionState.provider = settings.provider;
    chatModelsProvider = settings.provider;
  }
  updateGeminiToolsVisibility();
  if (settings.visible_models && typeof settings.visible_models === "object") {
    visibleModels = { ...settings.visible_models };
  }
  updateChatModelOptions([], settings.model ?? "");
}
async function loadChatMeta() {
  try {
    const r = await fetch("/api/settings");
    const s = await r.json();
    // The scheduled jobs form is usable before Settings is opened, so its
    // provider list must not wait for that visit to learn the full catalog.
    rememberProviderCatalog(s.providers);
    updateScheduleProviderOptions(currentScheduleProvider);
    applyChatMeta(s);
    await fetchModels(s.provider ?? "openai", s.model ?? "");
    await refreshConnectionState();
    refreshContextReport();
  } catch (e) {
    updateChatModelOptions([], t("chatModel.notConnected"));
    setConnectionState(
      false,
      t("chatModel.notConnected"),
      t("status.settingsLoadFailed"),
    );
  }
}
let currentAuthStatus = { enabled: null, authenticated: false };
let currentAuthSessions = [];
let currentAuthConfirmed = false;
let currentAuthOffline = "";
let authLoadSequence = 0;
function formatAuthTime(value) {
  if (!value) return t("auth.unknownTime");
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime())
    ? t("auth.unknownTime")
    : parsed.toLocaleString();
}
function renderAuthSessions(status = null, items = null, offlineKey = "") {
  const fromLoad =
    Boolean(status) || Array.isArray(items) || Boolean(offlineKey);
  if (status) {
    currentAuthStatus = status;
    currentAuthConfirmed = typeof status.enabled === "boolean";
  }
  if (Array.isArray(items)) currentAuthSessions = items;
  if (fromLoad) currentAuthOffline = offlineKey;
  const container = $("auth-sessions");
  const keyButton = $("auth-generate-key");
  container.innerHTML = "";
  if (currentAuthOffline) {
    const failure = document.createElement("p");
    failure.className = "hint";
    failure.textContent = t(currentAuthOffline);
    container.appendChild(failure);
  }
  if (currentAuthConfirmed && currentAuthStatus.enabled === false) {
    keyButton.disabled = true;
    const note = document.createElement("p");
    note.className = "hint";
    note.textContent = t("auth.disabled");
    container.appendChild(note);
    return;
  }
  keyButton.disabled = !currentAuthConfirmed || Boolean(currentAuthOffline);
  if (!currentAuthSessions.length) {
    if (currentAuthConfirmed && !currentAuthOffline) {
      const empty = document.createElement("p");
      empty.className = "hint";
      empty.textContent = t("auth.empty");
      container.appendChild(empty);
    }
    return;
  }
  currentAuthSessions.forEach((item) => {
    const row = document.createElement("div");
    row.className = "auth-session-row";
    const info = document.createElement("div");
    info.className = "auth-session-info";
    const label = document.createElement("strong");
    label.textContent = item.label || t("auth.deviceFallback");
    const meta = document.createElement("small");
    const prefix = item.current ? `${t("auth.thisDevice")} · ` : "";
    meta.textContent = `${prefix}${t("auth.lastSeen", {
      time: formatAuthTime(item.last_seen_at),
    })}`;
    if (item.online === true) {
      // The device holds an open page right now.
      const dot = document.createElement("span");
      dot.className = "auth-online-dot";
      dot.title = t("auth.online");
      dot.setAttribute("role", "img");
      dot.setAttribute("aria-label", t("auth.online"));
      meta.append(" · ", dot, ` ${t("auth.online")}`);
    }
    info.append(label, meta);
    const action = document.createElement("button");
    action.type = "button";
    action.className = item.current ? "danger" : "secondary";
    action.textContent = item.current
      ? t("auth.logout")
      : t("auth.revoke");
    action.addEventListener("click", () =>
      item.current ? authLogout() : revokeAuthSession(item.id),
    );
    row.append(info, action);
    container.appendChild(row);
  });
}
async function loadAuthSessions() {
  const loadId = ++authLoadSequence;
  try {
    const [statusResponse, sessionsResponse] = await Promise.all([
      fetch("/api/auth/status"),
      fetch("/api/auth/sessions"),
    ]);
    if (!statusResponse.ok || !sessionsResponse.ok) {
      throw new Error("auth.offline");
    }
    const [status, data] = await Promise.all([
      statusResponse.json(),
      sessionsResponse.json(),
    ]);
    if (
      typeof status.enabled !== "boolean" ||
      !Array.isArray(data.items)
    ) {
      throw new Error("auth.offline");
    }
    if (loadId !== authLoadSequence) return;
    renderAuthSessions(status, data.items);
  } catch (error) {
    if (loadId !== authLoadSequence) return;
    renderAuthSessions(null, null, "auth.offline");
  }
}
async function createPairingKey() {
  $("auth-generate-key").disabled = true;
  try {
    const response = await fetch("/api/auth/pairing-keys", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || t("auth.keyFailed"));
    $("auth-key-output").hidden = false;
    $("auth-key-value").textContent = data.key;
    $("auth-key-expiry").textContent = t("auth.keyExpiry", {
      time: formatAuthTime(data.expires_at),
      minutes: data.ttl_minutes ?? "",
    });
    showNotice(t("auth.keyCreated"));
  } catch (error) {
    showNotice(error.message || t("auth.keyFailed"), true);
  } finally {
    $("auth-generate-key").disabled = false;
  }
}
async function revokeAuthSession(sessionId) {
  try {
    const response = await fetch(
      `/api/auth/sessions/${encodeURIComponent(sessionId)}`,
      { method: "DELETE" },
    );
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || t("auth.revokeFailed"));
    }
    showNotice(t("auth.revoked"));
    await loadAuthSessions();
  } catch (error) {
    showNotice(error.message || t("auth.revokeFailed"), true);
  }
}
async function authLogout() {
  try {
    const response = await fetch("/api/auth/logout", { method: "POST" });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || t("auth.logoutFailed"));
    }
    window.location.href = data.redirect || "/pair";
  } catch (error) {
    showNotice(error.message || t("auth.logoutFailed"), true);
  }
}
$("auth-generate-key").addEventListener("click", createPairingKey);
$("auth-logout").addEventListener("click", authLogout);
let customApiKeys = [];
function renderCustomApiKeys() {
  const container = $("custom-keys");
  if (!container) return;
  container.innerHTML = "";
  if (!customApiKeys.length) {
    const empty = document.createElement("p");
    empty.className = "hint custom-key-empty";
    empty.textContent = t("settings.customKeysEmpty");
    container.appendChild(empty);
    return;
  }
  customApiKeys.forEach((item) => {
    const row = document.createElement("div");
    row.className = "custom-key-row";
    const info = document.createElement("div");
    info.className = "auth-session-info";
    const name = document.createElement("strong");
    name.textContent = item.name;
    const meta = document.createElement("small");
    meta.textContent = t("settings.customKeySaved");
    info.append(name, meta);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "danger";
    remove.textContent = t("settings.customKeyDelete");
    remove.setAttribute(
      "aria-label",
      t("settings.customKeyDeleteAria", { name: item.name }),
    );
    remove.addEventListener("click", () => deleteCustomApiKey(item.name));
    row.append(info, remove);
    container.appendChild(row);
  });
}
async function refreshCustomApiKeys() {
  try {
    const response = await fetch("/api/settings");
    if (!response.ok) return;
    const settings = await response.json();
    customApiKeys = Array.isArray(settings.custom_api_keys)
      ? settings.custom_api_keys
      : [];
    renderCustomApiKeys();
  } catch (error) {
    // Keep the list that is already shown when the refresh fails.
    console.warn(t("settings.customKeyAddFailed"), error);
  }
}
async function saveCustomApiKey() {
  const name = $("custom-key-name").value.trim();
  const value = $("custom-key-value").value.trim();
  if (!name || !value) {
    showNotice(t("settings.customKeyNameRequired"), true);
    return;
  }
  try {
    const response = await fetch("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ custom_api_key: { name, value } }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || t("settings.customKeyAddFailed"));
    }
    $("custom-key-name").value = "";
    $("custom-key-value").value = "";
    await refreshCustomApiKeys();
    showNotice(t("settings.customKeyAdded"));
  } catch (error) {
    showNotice(error.message || t("settings.customKeyAddFailed"), true);
  }
}
async function deleteCustomApiKey(name) {
  try {
    const response = await fetch("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ delete_custom_api_key: name }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || t("settings.customKeyAddFailed"));
    }
    await refreshCustomApiKeys();
    showNotice(t("settings.customKeyDeleted"));
  } catch (error) {
    showNotice(error.message || t("settings.customKeyAddFailed"), true);
  }
}
let connectorItems = [];
const expandedConnectors = new Set();
// The colours come from connector-card.js: green while the Agent may use the
// token, orange when the user turned it off, red after a failed Agent call.
function applyConnectorState(card, item) {
  const state = connectorCardState(item);
  card.classList.toggle("connected", state.connected);
  card.classList.toggle("enabled", state.enabled);
  card.classList.toggle("failed", state.failed);
  const status = card.querySelector(".connector-status");
  if (!status) return;
  status.classList.toggle("connected", state.status === "connected");
  status.classList.toggle("disabled", state.status === "disabled");
  status.classList.toggle("failed", state.status === "failed");
  status.textContent = t(state.statusKey);
}
function connectorCardElement(item) {
  const card = document.createElement("div");
  card.className = "connector-card";
  card.dataset.connector = item.id;
  const open = expandedConnectors.has(item.id);
  card.classList.toggle("open", open);

  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "connector-toggle";
  toggle.setAttribute("aria-expanded", String(open));
  toggle.setAttribute("aria-controls", `connector-body-${item.id}`);
  toggle.title = t("connectors.toggle");

  const title = document.createElement("strong");
  title.className = "connector-name";
  title.textContent = item.label;

  const status = document.createElement("span");
  status.className = "connector-status";

  const chevron = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  chevron.setAttribute("viewBox", "0 0 24 24");
  chevron.setAttribute("aria-hidden", "true");
  chevron.classList.add("connector-chevron");
  const chevronPath = document.createElementNS(
    "http://www.w3.org/2000/svg",
    "path",
  );
  chevronPath.setAttribute("d", "M6 9l6 6 6-6");
  chevron.appendChild(chevronPath);

  toggle.append(title, status, chevron);

  const body = document.createElement("div");
  body.className = "connector-body";
  body.id = `connector-body-${item.id}`;
  body.hidden = !open;

  const desc = document.createElement("p");
  desc.className = "hint connector-desc";
  desc.textContent = t(`connectors.desc.${item.id}`);
  body.appendChild(desc);
  if (item.docs_url) {
    const docs = document.createElement("a");
    docs.className = "connector-docs";
    docs.href = item.docs_url;
    docs.target = "_blank";
    docs.rel = "noopener noreferrer";
    docs.textContent = t("connectors.docs");
    body.appendChild(docs);
  }

  const form = document.createElement("div");
  form.className = "connector-form";
  const tokenLabel = document.createElement("label");
  const tokenTitle = document.createElement("span");
  tokenTitle.textContent = t("connectors.tokenLabel");
  const tokenInput = document.createElement("input");
  tokenInput.type = "password";
  tokenInput.autocomplete = "off";
  tokenInput.dataset.connectorToken = item.id;
  tokenInput.placeholder = item.connected
    ? t("connectors.tokenKeepPlaceholder")
    : t("connectors.tokenPlaceholder");
  tokenLabel.append(tokenTitle, tokenInput);

  const enableLabel = document.createElement("label");
  enableLabel.className = "toggle";
  const enableInput = document.createElement("input");
  enableInput.type = "checkbox";
  enableInput.checked = Boolean(item.enabled);
  enableInput.dataset.connectorEnabled = item.id;
  const enableText = document.createElement("span");
  enableText.textContent = t("connectors.enable");
  enableLabel.append(enableInput, enableText);

  const envHint = document.createElement("small");
  envHint.className = "hint";
  envHint.textContent = t("connectors.envHint", { name: item.env_key });

  const actions = document.createElement("div");
  actions.className = "actions";
  const saveButton = document.createElement("button");
  saveButton.type = "button";
  saveButton.textContent = t("connectors.save");
  saveButton.addEventListener("click", () => saveConnector(item.id));
  actions.appendChild(saveButton);
  if (item.connected) {
    const removeButton = document.createElement("button");
    removeButton.type = "button";
    removeButton.className = "danger";
    removeButton.textContent = t("connectors.disconnect");
    removeButton.addEventListener("click", () => disconnectConnector(item.id));
    actions.appendChild(removeButton);
  }

  form.append(tokenLabel, enableLabel, envHint, actions);
  body.appendChild(form);

  toggle.addEventListener("click", () => {
    const next = !card.classList.contains("open");
    card.classList.toggle("open", next);
    body.hidden = !next;
    toggle.setAttribute("aria-expanded", String(next));
    if (next) expandedConnectors.add(item.id);
    else expandedConnectors.delete(item.id);
  });

  card.append(toggle, body);
  applyConnectorState(card, item);
  return card;
}
function renderConnectors() {
  const grid = $("connector-grid");
  if (!grid) return;
  grid.innerHTML = "";
  connectorItems.forEach((item) => grid.appendChild(connectorCardElement(item)));
}
async function fetchConnectorItems() {
  const response = await fetch("/api/connectors");
  if (!response.ok) throw new Error(t("connectors.loadFailed"));
  const data = await response.json();
  return Array.isArray(data.items) ? data.items : [];
}
async function loadConnectors() {
  try {
    connectorItems = await fetchConnectorItems();
    renderConnectors();
  } catch (error) {
    showNotice(error.message || t("connectors.loadFailed"), true);
  }
}
// A failed Agent call can happen in another tab or during a chat turn, so the
// open view reads the state again. Only the colours change: rebuilding the
// cards would drop a token the user is typing.
async function refreshConnectorStates() {
  const grid = $("connector-grid");
  if (!grid) return;
  try {
    const items = await fetchConnectorItems();
    connectorItems = items;
    const cards = Array.from(grid.querySelectorAll("[data-connector]"));
    // A connector added or removed elsewhere needs a full render.
    if (cards.length !== items.length) {
      renderConnectors();
      return;
    }
    items.forEach((item) => {
      const card = grid.querySelector(`[data-connector="${item.id}"]`);
      if (card) applyConnectorState(card, item);
    });
  } catch (error) {
    // Keep the state that is already shown when the refresh fails.
  }
}
async function saveConnector(id) {
  const card = document.querySelector(`[data-connector="${id}"]`);
  if (!card) return;
  const tokenInput = card.querySelector(`[data-connector-token="${id}"]`);
  const enableInput = card.querySelector(`[data-connector-enabled="${id}"]`);
  const item = connectorItems.find((entry) => entry.id === id);
  const token = tokenInput ? tokenInput.value.trim() : "";
  if (!token && !(item && item.connected)) {
    showNotice(t("connectors.tokenRequired"), true);
    return;
  }
  try {
    const response = await fetch(`/api/connectors/${encodeURIComponent(id)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        token,
        enabled: Boolean(enableInput && enableInput.checked),
      }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || t("connectors.failed"));
    const index = connectorItems.findIndex((entry) => entry.id === id);
    if (index >= 0 && data.item) connectorItems[index] = data.item;
    renderConnectors();
    showNotice(t("connectors.saved"));
  } catch (error) {
    showNotice(error.message || t("connectors.failed"), true);
  }
}
async function disconnectConnector(id) {
  try {
    const response = await fetch(`/api/connectors/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || t("connectors.failed"));
    await loadConnectors();
    showNotice(t("connectors.removed"));
  } catch (error) {
    showNotice(error.message || t("connectors.failed"), true);
  }
}
function updateApiKeyHint(provider) {
  const label = PROVIDER_LABELS_WEB[provider] || provider;
  const has = keyProviders.includes(provider);
  $("api_key").placeholder = has
    ? t("apiKey.hasPlaceholder", { provider: label })
    : t("apiKey.missingPlaceholder", { provider: label });
  $("api_key_hint").textContent = has
    ? t("apiKey.hasHint", { provider: label })
    : t("apiKey.missingHint", { provider: label });
}
function updateDiscordTokenHint() {
  $("discord_token_hint").textContent = hasDiscordToken
    ? t("settings.discordTokenHintHas")
    : t("settings.discordTokenHintMissing");
}
let settingsLoadGeneration = 0;
async function loadSettings() {
  const generation = ++settingsLoadGeneration;
  // Invalidate option fetches started by an older settings load before they
  // can repaint a picker while this response is pending.
  modelsRequestGeneration += 1;
  memoryModelsRequest += 1;
  fallbackModelsRequestGeneration += 1;
  let s;
  try {
    const r = await fetch("/api/settings");
    // An expired session answers with HTML, which json() would fail on; report
    // the status instead of an unhandled rejection.
    if (!r.ok) throw new Error(`${r.status}`);
    s = await r.json();
    if (generation !== settingsLoadGeneration) return;
  } catch (error) {
    showNotice(t("settings.loadFailed", { error: error.message }), true);
    return;
  }
  // The provider selectors and Base URL defaults come from the catalog, so
  // they must be in place before the saved provider is selected below.
  applyProviderCatalog(s.providers);
  availableSkills = (s.available_skills || []).map((skill) => skill.name);
  defaultSkills = Array.isArray(s.skills) ? s.skills.map(String) : [];
  connectionState.provider = s.provider ?? connectionState.provider;
  updateGeminiToolsVisibility();
  if (pendingSkill && !availableSkills.includes(pendingSkill)) {
    clearPendingSkill();
  }
  $("agent_name").value = s.agent_name ?? "Mux";
  $("agent_role").value = s.agent_role ?? "A versatile AI assistant";
  $("response_language").value = s.response_language ?? "auto";
  $("response_style").value = s.response_style ?? "Friendly, concise, and clear";
  $("use_markdown").checked = s.use_markdown !== false;
  $("ask_clarifying_questions").checked = s.ask_clarifying_questions !== false;
  if ($("agent_tool_timeout"))
    $("agent_tool_timeout").value = s.agent_tool_timeout ?? 120;
  // The rows come from the registry-backed endpoint, so a newly registered tool
  // appears here without a second list to maintain; a failed fetch only costs
  // this card, not the rest of the form.
  try {
    await renderToolApprovalPolicies(s.tool_approval_policies);
    if (generation !== settingsLoadGeneration) return;
  } catch (error) {
    if (generation !== settingsLoadGeneration) return;
    showNotice(
      t("settings.toolApprovalsLoadFailed", { error: error.message }),
      true,
    );
  }
  if (generation !== settingsLoadGeneration) return;
  visibleModels =
    s.visible_models && typeof s.visible_models === "object"
      ? { ...s.visible_models }
      : {};
  visibleProviders = Array.isArray(s.visible_providers)
    ? s.visible_providers.map(String)
    : [];
  const modelsPanelProvider = resolveSettingsProvider(s.provider);
  const modelsPanelChanged =
    $("visible_models_provider").value !== modelsPanelProvider;
  $("visible_models_provider").value = modelsPanelProvider;
  renderVisibleProviders();
  if (modelsPanelChanged) {
    // The rendered list belongs to the previous provider, so drop it instead
    // of showing (or saving) those ids for this one.
    visibleModelsList = [];
    visibleModelsRenderedProvider = "";
    $("visible-models-list").innerHTML = "";
    $("visible-models-status").textContent = "";
    if (activeSettingsSection === "models") loadVisibleModels();
  } else if (visibleModelsList.length) {
    renderVisibleModels(modelsPanelProvider, visibleModelsList);
  }
  keyProviders = Array.isArray(s.key_providers) ? s.key_providers : [];
  customApiKeys = Array.isArray(s.custom_api_keys) ? s.custom_api_keys : [];
  renderCustomApiKeys();
  $("provider").value = resolveSettingsProvider(s.provider);
  // A custom provider has no default endpoint: leave the field empty so the
  // user fills in its Base URL instead of silently showing the OpenAI host.
  $("base_url").value = resolveSettingsBaseUrl(s, PROVIDER_BASE_URLS);
  activeProvider = $("provider").value;
  const loadedBase = $("base_url").value.trim().replace(/\/+$/, "");
  // A masked Base URL still carries credentials on the server; remembering it
  // as this provider's URL would send the mask back on the next provider switch.
  if (
    loadedBase &&
    !loadedBase.includes("••") &&
    loadedBase !== (PROVIDER_BASE_URLS[activeProvider] ?? "")
  ) {
    customBaseUrls[activeProvider] = loadedBase;
  }
  $("system_prompt").value = s.system_prompt ?? "";
  const skillsSelect = $("skills");
  skillsSelect.innerHTML = "";
  (s.available_skills || []).forEach((skill) => {
    const option = document.createElement("option");
    option.value = skill.name;
    option.textContent = skill.name;
    option.selected = Array.isArray(s.skills) && s.skills.includes(skill.name);
    skillsSelect.appendChild(option);
  });
  $("temperature").value = s.temperature ?? 0.7;
  $("max_tokens").value = s.max_tokens ?? 2048;
  $("top_p").value = s.top_p ?? 1;
  $("thinking_level").value = s.thinking_level ?? "off";
  $("chat-thinking-level").value = s.thinking_level ?? "off";
  $("stream").checked = !!s.stream;
  $("fallback_enabled").checked = !!s.fallback_enabled;
  $("fallback_provider_select").value = s.fallback_provider ?? "openai";
  // Filter both Connection provider selects now that their saved values are in
  // place; the filter keeps the active value even when it was hidden.
  applyProviderVisibility();
  geminiSettings.liveModel = s.gemini_live_model || "";
  geminiSettings.agent = s.gemini_agent || "";
  geminiSettings.decisionModel = s.gemini_decision_model || "";
  $("gemini-agent").value = geminiSettings.agent;
  $("gemini-agent-id").value =
    geminiSettings.agent || "antigravity-preview-09-2026";
  $("gemini-decision-model").value = geminiSettings.decisionModel;
  renderGeminiLiveModels([]);
  if ((s.provider ?? "openai") === "gemini") loadGeminiCapabilities();
  else renderGeminiCapabilities(geminiCapabilityReport);
  $("discord_enabled").checked = !!s.discord_enabled;
  $("machine_access").checked = s.machine_access !== false;
  $("discord_prefix").value = s.discord_prefix ?? "!ai";
  $("discord_allowed_channels").value = Array.isArray(
    s.discord_allowed_channels,
  )
    ? s.discord_allowed_channels.join(", ")
    : s.discord_allowed_channels || "";
  $("discord_allowed_users").value = Array.isArray(s.discord_allowed_users)
    ? s.discord_allowed_users.join(", ")
    : s.discord_allowed_users || "";
  const memory = s.memory || {};
  $("memory_enabled").checked = memory.enabled !== false;
  $("memory_schedule").value = memory.schedule || "0 3 * * *";
  $("memory_window_end").value = memory.window_end || "06:00";
  $("memory_lookback").value = memory.lookback_days ?? 7;
  $("memory_threshold").value = memory.threshold ?? 0.65;
  $("memory_idle").value = memory.idle_minutes ?? 15;
  $("memory_max_items").value = memory.max_items ?? 25;
  $("memory_max_entries").value = memory.max_entries ?? 200;
  $("memory_retrieval").checked = memory.retrieval !== false;
  $("memory_retrieval_items").value = memory.retrieval_items ?? 4;
  $("memory_retrieval_chars").value = memory.retrieval_chars ?? 800;
  $("memory_include_locked").checked = !!memory.include_locked;
  $("memory_llm").checked = memory.llm !== false;
  $("memory_provider").value = memory.provider || "";
  $("memory_model").value = memory.model || "";
  $("memory_fallback_model").value = memory.fallback_model || "";
  $("memory_base_url").value = memory.base_url || "";
  const update = s.update || {};
  $("update_auto_check").checked = update.auto_check !== false;
  $("update_idle_minutes").value = update.idle_minutes ?? 30;
  $("update_idle_minutes").disabled = !$("update_auto_check").checked;
  // The Memory panel shows the detected capabilities and paths; a status read
  // fills them without waiting for the user to open the Memory page.
  fetch("/api/memory/status")
    .then((response) => (response.ok ? response.json() : null))
    .then((status) => {
      if (status) renderMemoryStatus(status);
    })
    .catch(() => {});
  $("discord_token").value = "";
  hasDiscordToken = !!s.has_discord_token;
  updateDiscordTokenHint();
  updateFallbackModelOptions([], s.fallback_model ?? "");
  $("api_key").value = "";
  updateApiKeyHint($("provider").value);
  await fetchModels($("provider").value, s.model ?? "");
  if (generation !== settingsLoadGeneration) return;
  await refreshMemoryModelOptions($("memory_provider").value);
  if (generation !== settingsLoadGeneration) return;
  await fetchFallbackModels(
    $("fallback_provider_select").value,
    s.fallback_model ?? "",
  );
  if (generation !== settingsLoadGeneration) return;
  updateRanges();
}
function updateRanges() {
  $("temp-label").textContent = $("temperature").value;
  $("temperature-value").textContent = $("temperature").value;
  $("top-label").textContent = $("top_p").value;
  $("top_p-value").textContent = $("top_p").value;
}
$("temperature").addEventListener("input", updateRanges);
$("top_p").addEventListener("input", updateRanges);
const USAGE_RANGE_STORAGE_KEY = "ai-web-usage-days";
const USAGE_RANGES = [1, 7, 14, 30];
let usageDays = (() => {
  const saved = Number(localStorage.getItem(USAGE_RANGE_STORAGE_KEY));
  return USAGE_RANGES.includes(saved) ? saved : 7;
})();
let usageReport = null;
let usageLoaded = false;
let usageRequestId = 0;

function formatUsageTokenCount(value) {
  const count = Number(value) || 0;
  return count.toLocaleString(currentLanguage === "th" ? "th-TH" : "en-US");
}

function setUsageRangeButtons() {
  document.querySelectorAll("[data-usage-days]").forEach((button) => {
    const active = Number(button.dataset.usageDays) === usageDays;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

async function loadUsage() {
  const requestId = ++usageRequestId;
  try {
    const response = await fetch(`/api/usage?days=${usageDays}`);
    if (!response.ok) throw new Error(`${response.status}`);
    const data = await response.json();
    // A slower answer for an older range must not replace the range the user
    // picked afterwards.
    if (requestId !== usageRequestId) return;
    usageReport = data;
    usageLoaded = true;
    renderUsage();
  } catch (error) {
    if (requestId !== usageRequestId) return;
    usageLoaded = false;
    usageReport = null;
    renderUsage();
    showNotice(t("usage.loadFailed", { error: error.message }), true);
  }
}

function usageShortDate(date) {
  const parsed = new Date(`${date}T00:00:00`);
  if (Number.isNaN(parsed.getTime())) return date.slice(5);
  return parsed.toLocaleDateString(
    currentLanguage === "th" ? "th-TH" : "en-US",
    { month: "numeric", day: "numeric" },
  );
}

// The chart legend doubles as the tooltip key: one colour, one label.
const USAGE_LEGEND = [
  ["usage.input", "usage-swatch-input"],
  ["usage.output", "usage-swatch-output"],
  ["usage.reasoning", "usage-swatch-reasoning"],
];

function renderUsageLegend(includeOther = false) {
  const legend = $("usage-legend");
  if (!legend) return;
  legend.innerHTML = "";
  // The grey slice only exists when a provider counted tokens the three named
  // kinds do not explain, so the legend follows the data.
  const items = includeOther
    ? [...USAGE_LEGEND, ["usage.other", "usage-swatch-total"]]
    : USAGE_LEGEND;
  items.forEach(([key, swatch]) => {
    const item = document.createElement("span");
    item.className = "usage-legend-item";
    const dot = document.createElement("i");
    dot.className = `usage-swatch ${swatch}`;
    const label = document.createElement("span");
    label.textContent = t(key);
    item.append(dot, label);
    legend.appendChild(item);
  });
}

function usageSegmentValues(day) {
  const input = Math.max(0, Number(day.input_tokens) || 0);
  const output = Math.max(0, Number(day.output_tokens) || 0);
  const reasoning = Math.max(0, Number(day.reasoning_tokens) || 0);
  const total = Math.max(0, Number(day.total_tokens) || 0);
  // Some providers already count reasoning inside their output tokens, so the
  // violet part is carved out of the green one instead of being added again.
  const insideOutput = Math.min(
    Math.max(0, Number(day.reasoning_in_output_tokens) || 0),
    output,
  );
  const counted = input + output + reasoning - insideOutput;
  // The bar is as tall as the token count the provider reported: scale the
  // parts down when they add up to more, and leave the remainder grey when the
  // provider counted tokens the three fields do not explain.
  const scale = total > 0 && counted > total ? total / counted : 1;
  return {
    input: input * scale,
    output: (output - insideOutput) * scale,
    reasoning: reasoning * scale,
    other: total > counted ? total - counted : 0,
    base: total || counted,
  };
}

// One shared tooltip: the bars are a few pixels wide, and the chart scrolls, so
// a fixed layer above the page is the only place a bubble is not clipped.
let usageTooltipEl = null;

function usageTooltip() {
  if (usageTooltipEl && usageTooltipEl.isConnected) return usageTooltipEl;
  usageTooltipEl = document.createElement("div");
  usageTooltipEl.className = "usage-tooltip";
  usageTooltipEl.setAttribute("role", "tooltip");
  document.body.appendChild(usageTooltipEl);
  // A scroll would leave the bubble pointing at the wrong bar.
  document.addEventListener("scroll", hideUsageTooltip, true);
  return usageTooltipEl;
}

function hideUsageTooltip() {
  if (usageTooltipEl) usageTooltipEl.classList.remove("show");
}

function usageTooltipRow(name, value, swatch) {
  const row = document.createElement("div");
  row.className = "usage-tooltip-row";
  const label = document.createElement("span");
  if (swatch) {
    const dot = document.createElement("i");
    dot.className = `usage-swatch ${swatch}`;
    label.appendChild(dot);
  }
  label.appendChild(document.createTextNode(name));
  const amount = document.createElement("b");
  amount.textContent = formatUsageTokenCount(value);
  row.append(label, amount);
  return row;
}

function showUsageTooltip(day, anchor) {
  const tip = usageTooltip();
  tip.textContent = "";
  const title = document.createElement("strong");
  title.className = "usage-tooltip-title";
  title.textContent = t("usage.dayLabel", {
    date: day.label,
    tokens: formatUsageTokenCount(day.total_tokens),
  });
  tip.appendChild(title);
  tip.appendChild(
    usageTooltipRow(t("usage.input"), day.input_tokens, "usage-swatch-input"),
  );
  tip.appendChild(
    usageTooltipRow(
      t("usage.output"),
      day.output_tokens,
      "usage-swatch-output",
    ),
  );
  tip.appendChild(
    usageTooltipRow(
      t("usage.reasoning"),
      day.reasoning_tokens,
      "usage-swatch-reasoning",
    ),
  );
  tip.appendChild(usageTooltipRow(t("usage.requests"), day.requests));
  tip.classList.add("show");
  const rect = anchor.getBoundingClientRect();
  const width = tip.offsetWidth;
  const height = tip.offsetHeight;
  const left = Math.max(
    8,
    Math.min(rect.left + rect.width / 2 - width / 2, window.innerWidth - width - 8),
  );
  const above = rect.top - height - 10;
  const top = above < 8 ? rect.bottom + 10 : above;
  tip.style.left = `${Math.round(left)}px`;
  tip.style.top = `${Math.round(top)}px`;
}

function usageHourLabel(hour) {
  const start = String(hour).padStart(2, "0");
  const end = String(hour + 1).padStart(2, "0");
  return `${start}:00–${end}:00`;
}

// A one-day window is read hour by hour: one bar per day would collapse the
// whole window into a single column.
function usageChartBuckets(report) {
  const hours =
    report && Number(report.days) === 1 && Array.isArray(report.by_hour)
      ? report.by_hour
      : null;
  if (hours && hours.length) {
    return {
      hourly: true,
      rows: hours.map((row) => ({
        ...row,
        label: usageHourLabel(row.hour),
        tick: String(row.hour).padStart(2, "0"),
      })),
    };
  }
  const days = report && Array.isArray(report.by_day) ? report.by_day : [];
  return {
    hourly: false,
    rows: days.map((row) => ({
      ...row,
      label: usageShortDate(row.date),
      tick: usageShortDate(row.date),
    })),
  };
}

function renderUsageChart(report) {
  const chart = $("usage-chart");
  if (!chart) return;
  chart.innerHTML = "";
  hideUsageTooltip();
  renderUsageLegend();
  const { hourly, rows } = usageChartBuckets(report);
  if (!rows.length) return;
  chart.onscroll = hideUsageTooltip;
  const series = rows.map(usageSegmentValues);
  if (series.some((values) => values.other > 0)) renderUsageLegend(true);
  const max = Math.max(
    1,
    ...rows.map(
      (row, index) => series[index].base || Number(row.total_tokens) || 0,
    ),
  );
  // Hourly bars label every third hour so 24 columns stay readable.
  const showEvery = hourly ? 3 : rows.length <= 14 ? 1 : 5;
  rows.forEach((row, index) => {
    const values = series[index];
    const total = Number(row.total_tokens) || 0;
    const height = values.base || total;
    const column = document.createElement("div");
    column.className = "usage-bar";
    column.tabIndex = 0;
    column.setAttribute(
      "aria-label",
      t("usage.dayLabel", {
        date: row.label,
        tokens: formatUsageTokenCount(total),
      }),
    );
    const stack = document.createElement("div");
    stack.className = "usage-bar-stack";
    stack.style.height = height ? `${Math.max(3, (height / max) * 100)}%` : "0";
    const segments = values.base
      ? [
          ["usage-swatch-input", values.input],
          ["usage-swatch-output", values.output],
          ["usage-swatch-reasoning", values.reasoning],
          ["usage-swatch-total", values.other],
        ]
      : [["usage-swatch-total", 1]];
    for (const [swatch, value] of segments) {
      if (value <= 0) continue;
      const segment = document.createElement("i");
      segment.className = `usage-seg ${swatch}`;
      segment.style.flexGrow = String(value);
      stack.appendChild(segment);
    }
    const label = document.createElement("span");
    label.className = "usage-bar-date";
    label.textContent = row.tick;
    const showLabel = hourly
      ? index % showEvery === 0
      : showEvery === 1 ||
        index === 0 ||
        index === rows.length - 1 ||
        index % showEvery === 0;
    label.hidden = !showLabel;
    column.appendChild(stack);
    column.appendChild(label);
    column.addEventListener("pointerenter", () =>
      showUsageTooltip(row, column),
    );
    column.addEventListener("focus", () => showUsageTooltip(row, column));
    column.addEventListener("pointerleave", hideUsageTooltip);
    column.addEventListener("blur", hideUsageTooltip);
    chart.appendChild(column);
  });
}

function usageDetail(label, value) {
  const item = document.createElement("span");
  const name = document.createElement("b");
  name.textContent = label;
  item.appendChild(name);
  item.appendChild(document.createTextNode(` ${value}`));
  return item;
}

function renderUsageProviders(report) {
  const grid = $("usage-providers");
  if (!grid) return;
  grid.innerHTML = "";
  const rows =
    report && Array.isArray(report.by_provider) ? report.by_provider : [];
  rows.forEach((row) => {
    const card = document.createElement("div");
    card.className = "usage-provider-card";
    const head = document.createElement("div");
    head.className = "usage-provider-head";
    const name = document.createElement("span");
    name.className = "usage-provider-name";
    name.textContent = row.provider_label || t("usage.unknownProvider");
    const total = document.createElement("strong");
    total.className = "usage-provider-total";
    total.textContent = formatUsageTokenCount(row.total_tokens);
    head.append(name, total);
    const detail = document.createElement("div");
    detail.className = "usage-provider-detail";
    detail.append(
      usageDetail(t("usage.input"), formatUsageTokenCount(row.input_tokens)),
      usageDetail(t("usage.output"), formatUsageTokenCount(row.output_tokens)),
      usageDetail(
        t("usage.reasoning"),
        formatUsageTokenCount(row.reasoning_tokens),
      ),
      usageDetail(t("usage.requests"), formatUsageTokenCount(row.requests)),
    );
    card.append(head, detail);
    grid.appendChild(card);
  });
}

function usageTableCell(text, label, className = "") {
  const cell = document.createElement("td");
  cell.textContent = text;
  cell.dataset.label = label;
  if (className) cell.className = className;
  return cell;
}

function renderUsageModels(report) {
  const body = $("usage-models");
  if (!body) return;
  body.innerHTML = "";
  const rows =
    report && Array.isArray(report.by_model) ? report.by_model : [];
  rows.forEach((row) => {
    const tr = document.createElement("tr");
    tr.appendChild(
      usageTableCell(
        row.provider_label || t("usage.unknownProvider"),
        t("usage.provider"),
        "usage-provider-cell",
      ),
    );
    tr.appendChild(
      usageTableCell(
        row.model || t("usage.unknownModel"),
        t("usage.model"),
        "usage-model-cell",
      ),
    );
    tr.appendChild(
      usageTableCell(
        formatUsageTokenCount(row.input_tokens),
        t("usage.input"),
        "usage-number",
      ),
    );
    tr.appendChild(
      usageTableCell(
        formatUsageTokenCount(row.output_tokens),
        t("usage.output"),
        "usage-number",
      ),
    );
    tr.appendChild(
      usageTableCell(
        formatUsageTokenCount(row.reasoning_tokens),
        t("usage.reasoning"),
        "usage-number",
      ),
    );
    tr.appendChild(
      usageTableCell(
        formatUsageTokenCount(row.total_tokens),
        t("usage.totalColumn"),
        "usage-number usage-total-cell",
      ),
    );
    tr.appendChild(
      usageTableCell(
        formatUsageTokenCount(row.requests),
        t("usage.requests"),
        "usage-number",
      ),
    );
    body.appendChild(tr);
  });
}

// Tool activity comes from the log records the server already writes, so the
// dashboard shows which tools run, how often they fail and how slow they are.
function renderUsageTools(report) {
  const body = $("usage-tools");
  if (!body) return;
  body.innerHTML = "";
  const rows = report && Array.isArray(report.tools) ? report.tools : [];
  rows.forEach((row) => {
    const tr = document.createElement("tr");
    const name = document.createElement("td");
    name.textContent = toolLabel(row.tool, t);
    name.title = row.tool;
    const calls = document.createElement("td");
    calls.className = "usage-number";
    calls.textContent = formatUsageTokenCount(row.calls);
    const failures = document.createElement("td");
    failures.className = "usage-number";
    failures.textContent = formatUsageTokenCount(row.failures);
    const average = document.createElement("td");
    average.className = "usage-number";
    average.textContent = formatAgentStepSeconds(row.avg_ms);
    const slowest = document.createElement("td");
    slowest.className = "usage-number";
    slowest.textContent = formatAgentStepSeconds(row.max_ms);
    tr.append(name, calls, failures, average, slowest);
    body.appendChild(tr);
  });
  $("usage-tools-title").hidden = !rows.length;
  $("usage-tools-wrap").hidden = !rows.length;
}

function renderUsage() {
  const totals = (usageReport && usageReport.totals) || {};
  $("usage-total").textContent = usageReport
    ? formatUsageTokenCount(totals.total_tokens)
    : "–";
  $("usage-input").textContent = usageReport
    ? formatUsageTokenCount(totals.input_tokens)
    : "–";
  $("usage-output").textContent = usageReport
    ? formatUsageTokenCount(totals.output_tokens)
    : "–";
  $("usage-reasoning").textContent = usageReport
    ? formatUsageTokenCount(totals.reasoning_tokens)
    : "–";
  $("usage-requests").textContent = usageReport
    ? t("usage.requestSummary", {
        count: formatUsageTokenCount(totals.requests),
      })
    : "";
  renderUsageChart(usageReport);
  renderUsageProviders(usageReport);
  renderUsageModels(usageReport);
  renderUsageTools(usageReport);
  const hasRows = Boolean(
    usageReport &&
      Array.isArray(usageReport.by_model) &&
      usageReport.by_model.length,
  );
  $("usage-models-title").hidden = !hasRows;
  $("usage-models-wrap").hidden = !hasRows;
  $("usage-providers").hidden = !hasRows;
  $("usage-empty").hidden = hasRows;
}

document.querySelectorAll("[data-usage-days]").forEach((button) => {
  button.addEventListener("click", () => {
    const days = Number(button.dataset.usageDays);
    if (!USAGE_RANGES.includes(days) || days === usageDays) return;
    usageDays = days;
    localStorage.setItem(USAGE_RANGE_STORAGE_KEY, String(days));
    setUsageRangeButtons();
    loadUsage();
  });
});
setUsageRangeButtons();

// Tool approval policies: the Settings page is the only place a user can set
// them, because the agent itself is not allowed to change its own gates.
let toolDefinitions = [];

async function renderToolApprovalPolicies(policies) {
  const list = $("tool-approvals-list");
  if (!list) return;
  if (!toolDefinitions.length) {
    const response = await fetch("/api/tools");
    if (!response.ok) throw new Error(`${response.status}`);
    const data = await response.json();
    // An alias answers for its canonical tool and ask_user only pauses the
    // chat, so a policy for either would never be consulted.
    toolDefinitions = (data.tools || []).filter(
      (tool) => tool && tool.name && !tool.alias_for && tool.name !== "ask_user",
    );
  }
  list.innerHTML = "";
  toolDefinitions.forEach((tool) => {
    const label = document.createElement("label");
    const caption = document.createElement("span");
    caption.textContent = tool.name;
    const select = document.createElement("select");
    select.dataset.toolPolicy = tool.name;
    [
      ["default", "settings.toolPolicyDefault"],
      ["always", "settings.toolPolicyAlways"],
      ["never", "settings.toolPolicyNever"],
    ].forEach(([value, key]) => {
      const option = document.createElement("option");
      option.value = value;
      // Tagged so a language switch relabels the options without rebuilding the
      // rows, which would discard a choice the user has not saved yet.
      option.dataset.i18n = key;
      option.textContent = t(key);
      select.appendChild(option);
    });
    const saved = (policies || {})[tool.name];
    select.value = saved === "always" || saved === "never" ? saved : "default";
    // One row per tool: name and policy. The deadline is set once for every
    // tool by the field above, so the list stays even and easy to scan.
    label.append(caption, select);
    list.appendChild(label);
  });
}

function collectToolApprovalPolicies() {
  const policies = {};
  $("tool-approvals-list")
    .querySelectorAll("select[data-tool-policy]")
    .forEach((select) => {
      // "default" is the absence of a policy, so it is not written back and the
      // stored map stays limited to the tools the user actually changed.
      if (select.value !== "default") {
        policies[select.dataset.toolPolicy] = select.value;
      }
    });
  return policies;
}

function collectSettingsBody() {
  return {
    agent_name: $("agent_name").value,
    agent_role: $("agent_role").value,
    response_language: $("response_language").value,
    response_style: $("response_style").value,
    use_markdown: $("use_markdown").checked,
    ask_clarifying_questions: $("ask_clarifying_questions").checked,
    provider: $("provider").value,
    model: currentModel(),
    visible_models: visibleModels,
    visible_providers: visibleProviders,
    base_url: $("base_url").value,
    system_prompt: $("system_prompt").value,
    skills: Array.from($("skills").selectedOptions).map((option) => option.value),
    api_key: $("api_key").value,
    temperature: Number($("temperature").value),
    top_p: Number($("top_p").value),
    max_tokens: Number($("max_tokens").value),
    thinking_level: $("thinking_level").value,
    stream: $("stream").checked,
    fallback_enabled: $("fallback_enabled").checked,
    fallback_provider: $("fallback_provider_select").value,
    fallback_model: $("fallback_model_select").value,
    gemini_live_model: $("gemini-live-model").value,
    gemini_agent: $("gemini-agent").value,
    gemini_decision_model: $("gemini-decision-model").value,
    discord_enabled: $("discord_enabled").checked,
    discord_token: $("discord_token").value,
    discord_prefix: $("discord_prefix").value,
    discord_allowed_channels: $("discord_allowed_channels").value,
    discord_allowed_users: $("discord_allowed_users").value,
    machine_access: $("machine_access").checked,
    tool_approval_policies: collectToolApprovalPolicies(),
    // The per-tool deadlines are not editable from the page any more, so the
    // key is left out of the payload: saving settings keeps whatever the server
    // already has instead of overwriting it with an empty map.
    agent_tool_timeout: numberValue("agent_tool_timeout", 120),
    update: {
      auto_check: $("update_auto_check").checked,
      idle_minutes: numberValue("update_idle_minutes", 30),
    },
    memory: {
      enabled: $("memory_enabled").checked,
      schedule: $("memory_schedule").value.trim(),
      window_end: $("memory_window_end").value.trim() || "06:00",
      lookback_days: numberValue("memory_lookback", 7),
      threshold: numberValue("memory_threshold", 0.65),
      idle_minutes: numberValue("memory_idle", 15),
      max_items: numberValue("memory_max_items", 25),
      max_entries: numberValue("memory_max_entries", 200),
      retrieval: $("memory_retrieval").checked,
      retrieval_items: numberValue("memory_retrieval_items", 4),
      retrieval_chars: numberValue("memory_retrieval_chars", 800),
      include_locked: $("memory_include_locked").checked,
      llm: $("memory_llm").checked,
      provider: $("memory_provider").value,
      model: $("memory_model").value.trim(),
      fallback_model: $("memory_fallback_model").value.trim(),
      base_url: $("memory_base_url").value.trim(),
    },
  };
}
$("add-custom-key").addEventListener("click", saveCustomApiKey);
$("custom-key-value").addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    saveCustomApiKey();
  }
});
$("save").addEventListener("click", async () => {
  if ($("save").disabled) return;
  const body = collectSettingsBody();
  const apiKey = body.api_key.trim();
  // Snapshot the shortlist so the chat picker is only refetched (a network
  // call) when this save actually changed it.
  const shortlistBefore = JSON.stringify(body.visible_models || {});
  const restoreSaveButton = () => {
    $("save").disabled = false;
    $("save").textContent = t("settings.save");
  };
  $("save").disabled = true;
  try {
    if (apiKey && apiKey !== "••••••••") {
      $("save").textContent = t("notice.testing");
      const testResponse = await fetch("/api/settings/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const testData = await testResponse.json();
      if (!testResponse.ok || !testData.ok) {
        showNotice(
          t("notice.testFailed", {
            error: testData.error || t("notice.settingsSaveFailed"),
          }),
          true,
        );
        return;
      }
    }
    const r = await fetch("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    let result = {};
    try {
      result = await r.json();
    } catch (_error) {
      result = {};
    }
    // The server explains why a save was rejected (invalid cron, bad Discord
    // IDs); showing "Could not save" alone hides the fixable detail.
    showNotice(
      r.ok
        ? t("notice.settingsSaved")
        : result.error || t("notice.settingsSaveFailed"),
      !r.ok,
    );
    if (r.ok) {
      await loadSettings();
      // The auto-check state line is built from /api/update, so it must pick up
      // a changed idle time right after the save.
      await loadUpdateState({ quiet: true });
      applyChatMeta({
        thinking_level: $("thinking_level").value,
        model: $("model_select").value === "__custom__"
          ? $("model_custom").value.trim()
          : $("model_select").value,
      });
      // applyChatMeta just cleared the picker, so restore it. Only hit the
      // network when this save changed the shortlist; otherwise re-render from
      // the cached full list (the provider-change handler already fetched it).
      if (shortlistBefore !== JSON.stringify(visibleModels)) {
        await fetchModels($("provider").value, currentModel());
      } else {
        updateChatModelOptions(currentChatModelsAll, currentModel());
      }
      await refreshConnectionState();
    }
  } catch (error) {
    showNotice(t("notice.settingsSaveFailed"), true);
  } finally {
    restoreSaveButton();
  }
});
// Update section: runs the project's update.sh through the server API.
const UPDATE_POLL_MS = 2000;
const UPDATE_POLL_ATTEMPTS = 90;
// A background refresh must never keep the server from noticing that nobody is
// using the app, so it only runs on real interaction or when the tab returns.
const UPDATE_ACTIVITY_REFRESH_MS = 120000;
function emptyUpdateJob(mode = "") {
  return {
    mode,
    started_at: "",
    finished_at: "",
    ok: null,
    exit_code: null,
    trigger: "",
  };
}
const updateState = {
  loaded: false,
  running: false,
  pending: false,
  restarting: false,
  error: "",
  job: emptyUpdateJob(),
  check: {
    finished_at: "",
    changed: null,
    available: null,
    source: "",
    target: "",
  },
  auto: {
    enabled: true,
    idle_minutes: 30,
    idle_seconds: 0,
    last_auto_check_at: "",
  },
  log: "",
  logTruncated: false,
  appUpdatedAt: "",
  scriptAvailable: false,
};
let updatePollTimer = null;
let updateLastLoadedAt = 0;
let updateNotifiedAt = "";
function updateJobFinished() {
  return Boolean(updateState.job.finished_at);
}
function updateChangedCount() {
  return Number.isFinite(updateState.check.changed) ? updateState.check.changed : 0;
}
function updateAvailable() {
  return updateState.check.available === true;
}
// The page can install the latest release, one release tag, or a branch. The
// names are validated like update.sh validates them, so an invalid value never
// leaves the page.
const UPDATE_TAG_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._+-]{0,99}$/;
const UPDATE_BRANCH_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._\/-]{0,99}$/;
function selectedUpdateTarget() {
  const source = $("update-source").value;
  if (source === "branch") {
    const value = $("update-branch").value.trim();
    return { source, value: value || "main" };
  }
  if (source === "tag")
    return { source, value: $("update-tag").value.trim() };
  return { source: "latest", value: "" };
}
function updateTargetValid(target = selectedUpdateTarget()) {
  if (target.source === "tag") return UPDATE_TAG_PATTERN.test(target.value);
  if (target.source === "branch")
    return (
      UPDATE_BRANCH_PATTERN.test(target.value) &&
      !target.value.includes("..") &&
      !target.value.endsWith("/")
    );
  return target.source === "latest";
}
// A check records the source it compared against, so the banner describes
// that run; an empty source falls back to the page default, branch main.
function updateTargetLabel(source, value) {
  if (source === "tag") return t("settings.updateTargetNameTag", { name: value });
  if (source === "latest") return t("settings.updateTargetNameLatest");
  return t("settings.updateTargetNameBranch", { name: value || "main" });
}
function updateMinutes(value) {
  const minutes = Math.round(Number(value));
  return Number.isFinite(minutes) ? Math.max(0, minutes) : 0;
}
function updateBannerState(state, title, detail = "") {
  return { state, title, detail };
}
function updateBanner() {
  const check = updateState.check;
  if (updateState.restarting)
    return updateBannerState(
      "running",
      t("settings.updateRestarting"),
      t("settings.updateRestartingDetail"),
    );
  if (updateState.error)
    return updateBannerState(
      "error",
      t("settings.updateBannerErrorTitle"),
      updateState.error,
    );
  if (!updateState.loaded)
    return updateBannerState("idle", t("settings.updateLoading"));
  if (updateState.running || updateState.pending)
    return updateBannerState(
      "running",
      t("settings.updateBannerRunningTitle", {
        mode: t(
          updateState.job.mode === "check"
            ? "settings.updateModeCheck"
            : "settings.updateModeApply",
        ),
      }),
      t("settings.updateBannerRunningDetail"),
    );
  if (updateJobFinished() && updateState.job.ok === false)
    return updateBannerState(
      "error",
      t("settings.updateBannerErrorTitle"),
      t("settings.updateError", { code: updateState.job.exit_code ?? "?" }),
    );
  if (updateAvailable())
    return updateBannerState(
      "available",
      t("settings.updateBannerAvailableTitle"),
      t("settings.updateBannerAvailableDetail", {
        count: updateChangedCount(),
        target: updateTargetLabel(check.source, check.target),
      }),
    );
  if (check.available === false)
    return updateBannerState(
      "current",
      t("settings.updateBannerCurrentTitle"),
      t("settings.updateBannerCurrentDetail", {
        time: check.finished_at,
        target: updateTargetLabel(check.source, check.target),
      }),
    );
  if (updateJobFinished())
    return updateBannerState(
      "current",
      t(
        updateState.job.mode === "check"
          ? "settings.updateCheckDone"
          : "settings.updateDone",
        { time: updateState.job.finished_at },
      ),
    );
  return updateBannerState(
    "idle",
    t("settings.updateBannerIdleTitle"),
    t("settings.updateBannerIdleDetail"),
  );
}
function updateAutoStateText() {
  if (!updateState.auto.enabled) return t("settings.updateAutoStateOff");
  return t("settings.updateAutoState", {
    minutes: updateMinutes(updateState.auto.idle_minutes),
    idle: Math.round(updateMinutes(updateState.auto.idle_seconds) / 60),
  });
}
function updateChangesText() {
  if (updateAvailable())
    return t("settings.updateChangeCount", { count: updateChangedCount() });
  return updateState.check.available === false
    ? t("settings.updateNoChanges")
    : t("settings.updateUnknown");
}
function updateFinishedNotice() {
  const job = updateState.job;
  if (job.ok === null)
    return { text: t("settings.updateFinishedUnknown"), failed: false };
  if (job.ok === false)
    return {
      text: t("settings.updateError", { code: job.exit_code ?? "?" }),
      failed: true,
    };
  if (job.mode === "check")
    return {
      text: updateAvailable()
        ? t("settings.updateCheckFound", { count: updateChangedCount() })
        : t("settings.updateUpToDateNotice"),
      failed: false,
    };
  return {
    text: t("settings.updateDone", { time: job.finished_at }),
    failed: false,
  };
}
function renderUpdatePanel() {
  if (!$("update-log")) return;
  $("update-app-updated").textContent =
    updateState.appUpdatedAt || t("settings.updateUnknown");
  $("update-script-state").textContent = updateState.scriptAvailable
    ? t("settings.updateScriptReady")
    : t("settings.updateScriptMissing");
  $("update-script-state").classList.toggle(
    "is-missing",
    updateState.loaded && !updateState.scriptAvailable,
  );
  $("update-last-check").textContent =
    updateState.check.finished_at || t("settings.updateLastCheckNever");
  $("update-changes").textContent = updateChangesText();
  $("update-auto-last").textContent =
    updateState.auto.last_auto_check_at || t("settings.updateAutoNever");
  $("update-auto-state").textContent = updateAutoStateText();
  const banner = updateBanner();
  $("update-banner").dataset.state = banner.state;
  $("update-banner-title").textContent = banner.title;
  $("update-banner-detail").textContent = banner.detail;
  renderUpdateTargetFields();
  // The rail button gets a dot so a new version is visible without opening
  // the Update panel.
  $("settings-tab-update").classList.toggle("has-update", updateAvailable());
  const busy = updateState.running || updateState.pending;
  // The chip and the action buttons share one validity check: an incomplete
  // tag or branch disables both actions, so the page never sends a target the
  // server would reject.
  const target = selectedUpdateTarget();
  const targetValid = updateTargetValid(target);
  $("update-target-summary").textContent = targetValid
    ? updateTargetLabel(target.source, target.value)
    : "";
  $("update-check").disabled = busy || !targetValid;
  $("update-run").disabled =
    busy ||
    (updateState.loaded && !updateState.scriptAvailable) ||
    !targetValid;
  const log = $("update-log");
  log.classList.toggle("is-empty", !updateState.log);
  log.textContent = updateState.log
    ? updateState.logTruncated
      ? `${t("settings.updateLogTruncated")}\n\n${updateState.log}`
      : updateState.log
    : t("settings.updateLogEmpty");
}
// The idle check finishes while nobody watches the page, so its result is
// announced once when the page learns about it.
function notifyUpdateAvailable() {
  const checkedAt = updateState.check.finished_at;
  if (
    updateState.job.trigger !== "auto" ||
    !updateAvailable() ||
    !checkedAt ||
    checkedAt === updateNotifiedAt
  )
    return;
  updateNotifiedAt = checkedAt;
  showNotice(
    t("settings.updateAvailableNotice", { count: updateChangedCount() }),
  );
}
function renderUpdateTargetFields() {
  if (!$("update-source")) return;
  const source = $("update-source").value;
  $("update-tag-field").hidden = source !== "tag";
  $("update-branch-field").hidden = source !== "branch";
  // The segmented buttons are the visible picker; the hidden select keeps the
  // value the rest of the panel already reads.
  document.querySelectorAll("[data-update-source]").forEach((button) => {
    button.setAttribute(
      "aria-pressed",
      String(button.dataset.updateSource === source),
    );
  });
}
async function loadUpdateState(options = {}) {
  try {
    const response = await fetch("/api/update");
    if (!response.ok) throw new Error(t("settings.updateLoadFailed"));
    const data = await response.json();
    updateState.loaded = true;
    updateState.error = "";
    updateState.restarting = false;
    updateState.running = Boolean(data.running);
    updateState.job = data.job || updateState.job;
    updateState.check = data.check || updateState.check;
    updateState.auto = data.auto || updateState.auto;
    updateState.log = data.log || "";
    updateState.logTruncated = Boolean(data.log_truncated);
    updateState.appUpdatedAt = data.app_updated_at || "";
    const savedSource = (data.check && data.check.source) || (data.job && data.job.source) || "";
    const savedTarget = (data.check && data.check.target) || (data.job && data.job.target) || "";
    if (savedSource === "tag" && savedTarget) {
      $("update-source").value = "tag";
      $("update-tag").value = savedTarget;
    } else if (savedSource === "branch" && savedTarget) {
      $("update-source").value = "branch";
      $("update-branch").value = savedTarget;
    } else if (savedSource === "latest") {
      $("update-source").value = "latest";
      $("update-tag").value = "";
      $("update-branch").value = "";
    } else {
      $("update-source").value = "branch";
      $("update-branch").value = "main";
    }
    updateState.scriptAvailable = Boolean(data.script_available);
  } catch (error) {
    if (updateState.pending) {
      // The updater restarts the server, so a failed request is expected here.
      updateState.restarting = true;
      updateState.error = "";
    } else if (!options.quiet) {
      // A background refresh stays silent: the panel keeps its last result.
      updateState.error = error.message || t("settings.updateLoadFailed");
    }
  }
  updateLastLoadedAt = Date.now();
  renderUpdatePanel();
  notifyUpdateAvailable();
}
function pollUpdateState(attempt = 0) {
  clearTimeout(updatePollTimer);
  updatePollTimer = setTimeout(async () => {
    await loadUpdateState();
    if (updateState.restarting || updateState.error) {
      // The server is restarting; keep retrying for a while.
      if (attempt < UPDATE_POLL_ATTEMPTS) pollUpdateState(attempt + 1);
      else {
        // Out of retries: drop the stale busy/restarting state so the section
        // shows an error and its buttons (the retry action) stay usable.
        updateState.pending = false;
        updateState.running = false;
        updateState.restarting = false;
        updateState.error = t("settings.updateLoadFailed");
        renderUpdatePanel();
      }
      return;
    }
    if (updateState.running) {
      pollUpdateState(attempt);
      return;
    }
    if (updateJobFinished()) {
      // The updater may still be writing its final line after the restart.
      if (updateState.job.ok === null && attempt < 5) {
        pollUpdateState(attempt + 1);
        return;
      }
      updateState.pending = false;
      renderUpdatePanel();
      const notice = updateFinishedNotice();
      showNotice(notice.text, notice.failed);
      return;
    }
    if (attempt < 3) pollUpdateState(attempt + 1);
    else {
      updateState.pending = false;
      renderUpdatePanel();
    }
  }, UPDATE_POLL_MS);
}
async function startUpdate(mode) {
  const target = selectedUpdateTarget();
  if (
    mode === "apply" &&
    !(await confirmDialog({
      title: t("common.confirmTitle"),
      text: t("settings.updateConfirm", {
        target: updateTargetLabel(target.source, target.value),
      }),
      confirmLabel: t("common.confirm"),
    }))
  )
    return;
  updateState.error = "";
  updateState.restarting = false;
  updateState.running = true;
  updateState.pending = true;
  updateState.job = { ...emptyUpdateJob(mode), trigger: "web" };
  renderUpdatePanel();
  try {
    const response = await fetch("/api/update/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode,
        source: target.source,
        value: target.value,
      }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok)
      throw new Error(data.error || t("settings.updateFailed"));
    showNotice(
      mode === "check"
        ? t("settings.updateCheckStarted")
        : t("settings.updateRunStarted"),
    );
    pollUpdateState();
  } catch (error) {
    updateState.running = false;
    updateState.pending = false;
    updateState.error = error.message || t("settings.updateFailed");
    renderUpdatePanel();
    showNotice(updateState.error, true);
  }
}
$("update-source").addEventListener("change", renderUpdatePanel);
document.querySelectorAll("[data-update-source]").forEach((button) => {
  button.addEventListener("click", () => {
    if ($("update-source").value === button.dataset.updateSource) return;
    $("update-source").value = button.dataset.updateSource;
    renderUpdatePanel();
  });
});
["update-tag", "update-branch"].forEach((id) =>
  $(id).addEventListener("input", () => renderUpdatePanel()),
);
$("update-check").addEventListener("click", () => startUpdate("check"));
$("update-run").addEventListener("click", () => startUpdate("apply"));
// The idle check fields belong to the settings form, so the main Save button
// stores them; this only keeps the number field enabled with the switch.
$("update_auto_check").addEventListener("change", () => {
  $("update_idle_minutes").disabled = !$("update_auto_check").checked;
});
function refreshUpdateIfStale() {
  if (Date.now() - updateLastLoadedAt < UPDATE_ACTIVITY_REFRESH_MS) return;
  loadUpdateState({ quiet: true });
}
["pointerdown", "keydown"].forEach((name) =>
  document.addEventListener(name, refreshUpdateIfStale, { passive: true }),
);
document.addEventListener("visibilitychange", () => {
  // Coming back is when the result of the idle check matters most.
  if (!document.hidden) loadUpdateState({ quiet: true });
});
// Keep the panel live if the page opened while an update (or its restart) runs.
loadUpdateState().then(() => {
  if (updateState.running) pollUpdateState();
});
$("create-skill").addEventListener("click", async () => {
  const button = $("create-skill");
  if (button.disabled) return;
  const name = $("new-skill-name").value.trim();
  const description = $("new-skill-description").value.trim();
  const content = $("new-skill-content").value.trim();
  if (!name || !content) return;
  if (!description) {
    showNotice(t("settings.newSkillDescriptionRequired"), true);
    $("new-skill-description").focus();
    return;
  }
  button.disabled = true;
  try {
  const r = await fetch("/api/skills", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, description, content }),
  });
  if (!r.ok) {
    const data = await r.json();
    showNotice(data.error || t("settings.createSkillFailed"), true);
    return;
  }
  $("new-skill-name").value = "";
  $("new-skill-description").value = "";
  $("new-skill-content").value = "";
  await loadSettings();
  showNotice(t("settings.createSkillDone"));
  } catch (error) {
    showNotice(t("settings.createSkillFailed"), true);
  } finally {
    button.disabled = false;
  }
});
$("skills").addEventListener("change", async () => {
  const name = $("skills").value;
  if (!name) return;
  const response = await fetch(`/api/skills/${encodeURIComponent(name)}`);
  if (!response.ok) return;
  const data = await response.json();
  if ($("skills").value !== name) return;
  $("new-skill-name").value = data.name;
  $("new-skill-description").value = data.description || "";
  $("new-skill-content").value = data.content;
});
$("update-skill").addEventListener("click", async () => {
  const button = $("update-skill");
  if (button.disabled) return;
  const name = $("skills").value;
  if (!name) return;
  button.disabled = true;
  try {
  const response = await fetch(`/api/skills/${encodeURIComponent(name)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      description: $("new-skill-description").value,
      content: $("new-skill-content").value,
    }),
  });
  if (!response.ok) throw new Error("skill update failed");
  showNotice(t("settings.skillSaved"));
  } catch (error) {
    showNotice(t("settings.createSkillFailed"), true);
  } finally {
    button.disabled = false;
  }
});
$("delete-skill").addEventListener("click", async () => {
  const button = $("delete-skill");
  if (button.disabled) return;
  const name = $("skills").value;
  if (!name) return;
  if (
    !(await confirmDialog({
      title: t("common.confirmTitle"),
      text: t("settings.deleteSkillConfirm"),
      confirmLabel: t("common.confirm"),
    }))
  )
    return;
  button.disabled = true;
  try {
  const response = await fetch(`/api/skills/${encodeURIComponent(name)}`, { method: "DELETE" });
  if (response.ok) {
    await loadSettings();
    $("new-skill-name").value = "";
    $("new-skill-description").value = "";
    $("new-skill-content").value = "";
    showNotice(t("settings.skillDeleted"));
  } else {
    throw new Error("skill delete failed");
  }
  } catch (error) {
    showNotice(t("settings.createSkillFailed"), true);
  } finally {
    button.disabled = false;
  }
});
$("test").addEventListener("click", async () => {
  $("test").disabled = true;
  $("test").textContent = t("notice.testing");
  try {
    // Send the form values so an API key that is typed but not saved yet
    // can still be tested.
    const r = await fetch("/api/settings/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(collectSettingsBody()),
    });
    const data = await r.json();
    showNotice(
      data.ok
        ? t("notice.testSuccess", { answer: data.answer })
        : t("notice.testFailed", { error: data.error }),
      !data.ok,
    );
    await refreshConnectionState();
  } catch (error) {
    showNotice(t("notice.testFailed", { error: error.message }), true);
  } finally {
    $("test").disabled = false;
    $("test").textContent = t("settings.test");
  }
});
function escapeHtml(value) {
  return String(value).replace(
    /[&<>'"]/g,
    (character) =>
      ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        "'": "&#39;",
        '\"': "&quot;",
      })[character],
  );
}
const HISTORY_ITEM_ICON =
  '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" /></svg>';
// Pinned conversations carry a red pushpin, so the state still reads in the
// icon-only rail where the "Pinned" heading is hidden.
const HISTORY_PIN_ICON =
  '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M16 9V4h1c.55 0 1-.45 1-1s-.45-1-1-1H7c-.55 0-1 .45-1 1s.45 1 1 1h1v5c0 1.66-1.34 3-3 3v2h5.97v7l1 1 1-1v-7H19v-2c-1.66 0-3-1.34-3-3z" /></svg>';
function historyRows(items, unread = new Set()) {
  return items
    .map((item) => {
      const title = escapeHtml(item.title || t("history.untitled"));
      const isUnread = unread.has(item.id);
      const unreadText = escapeHtml(t("history.unread"));
      const ariaLabel = `${isUnread ? `${unreadText} · ` : ""}${title}${item.pinned ? ` · ${escapeHtml(t("history.pinned"))}` : ""}`;
      const unreadDot = isUnread
        ? `<span class="history-unread" title="${unreadText}"></span>`
        : "";
      const classes = [
        "history-row",
        item.id === conversationId ? "active" : "",
        item.pinned ? "is-pinned" : "",
      ]
        .filter(Boolean)
        .join(" ");
      const pin = item.pinned
        ? `<span class="history-pin">${HISTORY_PIN_ICON}</span>`
        : "";
      const lockedBadge = item.locked
        ? `<span class="history-lock">${ICONS.lock}</span>`
        : "";
      const renameLabel = escapeHtml(t("history.rename"));
      const pinLabel = escapeHtml(
        item.pinned ? t("history.unpin") : t("history.pin"),
      );
      const lockLabel = escapeHtml(
        item.locked ? t("history.unlock") : t("history.lock"),
      );
      const deleteLabel = escapeHtml(t("history.delete"));
      return `<div class="${classes}" data-history-row="${escapeHtml(item.id)}"><button class="history-item" data-history-id="${escapeHtml(item.id)}" title="${title}" aria-label="${ariaLabel}"><span class="history-icon">${HISTORY_ITEM_ICON}</span><span class="history-label">${unreadDot}${pin}${lockedBadge}${title}</span></button><div class="history-actions"><button class="history-action" data-history-action="rename" data-history-id="${escapeHtml(item.id)}" title="${renameLabel}" aria-label="${renameLabel}">${ICONS.edit}</button><button class="history-action" data-history-action="${item.pinned ? "unpin" : "pin"}" data-history-id="${escapeHtml(item.id)}" title="${pinLabel}" aria-label="${pinLabel}">${item.pinned ? ICONS.pinFilled : ICONS.pin}</button><button class="history-action" data-history-action="${item.locked ? "unlock" : "lock"}" data-history-id="${escapeHtml(item.id)}" title="${lockLabel}" aria-label="${lockLabel}">${item.locked ? ICONS.unlock : ICONS.lock}</button><button class="history-action" data-history-action="delete" data-history-id="${escapeHtml(item.id)}" title="${deleteLabel}" aria-label="${deleteLabel}">${ICONS.trash}</button></div></div>`;
    })
    .join("");
}
let historySeen = parseSeen(readHistorySeenRaw());
function readHistorySeenRaw() {
  try {
    return localStorage.getItem(HISTORY_SEEN_KEY);
  } catch (error) {
    return null;
  }
}
function rememberHistorySeen(next) {
  historySeen = next;
  try {
    localStorage.setItem(HISTORY_SEEN_KEY, JSON.stringify(next));
  } catch (error) {
    // Storage blocked: the dots still work for this page.
  }
}
function renderHistoryList(items) {
  currentHistoryItems = items;
  const seeded = seedSeen(historySeen, items);
  if (seeded !== historySeen) rememberHistorySeen(seeded);
  // The open conversation counts as read up to its current version.
  const activeItem = items.find((item) => item.id === conversationId);
  if (activeItem) {
    const marked = markSeen(historySeen, activeItem.id, activeItem.updated_at);
    if (marked !== historySeen) rememberHistorySeen(marked);
  }
  const unread = unreadIds(historySeen, items, conversationId);
  const pinned = items.filter((item) => item.pinned);
  const grouped = {};
  items
    .filter((item) => !item.pinned)
    .forEach((item) => {
      const day =
        (item.updated_at || "").slice(0, 10) || t("history.unknownDate");
      (grouped[day] ||= []).push(item);
    });
  const pinnedHtml = pinned.length
    ? `<div class="history-day"><span class="history-pin">${HISTORY_PIN_ICON}</span>${escapeHtml(t("history.pinned"))}</div>${historyRows(pinned, unread)}`
    : "";
  const daysHtml = Object.entries(grouped)
    .map(
      ([day, dayItems]) =>
        `<div class="history-day">${escapeHtml(day)}</div>${historyRows(dayItems, unread)}`,
    )
    .join("");
  $("history-list").innerHTML =
    pinnedHtml + daysHtml ||
    `<div class="history-day">${escapeHtml(t("history.empty"))}</div>`;
}
let historyListRequest = 0;
async function loadHistoryList() {
  // A mode switch and a new conversation can ask concurrently; only the newest
  // answer may replace the sidebar.
  const request = ++historyListRequest;
  try {
    const response = await fetch(`/api/history?kind=${historyViewKind}`);
    if (!response.ok) throw new Error(`${response.status}`);
    const items = (await response.json()).items || [];
    if (request !== historyListRequest) return;
    renderHistoryList(items);
    if (pendingHistoryAppends.size) flushPendingAppends();
  } catch (error) {
    showNotice(t("history.loadFailed", { error: error.message }), true);
  }
}
// The chat record names the work conversation it moved to. Only a record that
// still exists counts as a move; any other answer keeps the mark rather than
// asking the question again.
async function handoffWorkExists(workId) {
  try {
    const response = await fetch(`/api/history/${encodeURIComponent(workId)}`);
    return response.ok;
  } catch (error) {
    return true;
  }
}
async function openConversation(id) {
  let loadToken = ++historyLoadToken;
  if (pendingHistoryAppends.has(id)) await flushPendingAppends(id);
  if (loadToken !== historyLoadToken) return false;
  let response;
  try {
    response = await fetch(`/api/history/${id}`);
  } catch (error) {
    // Keep the current transcript; a failed reload must not empty the pane.
    showNotice(t("history.loadFailed", { error: error.message }), true);
    return false;
  }
  if (!response.ok) {
    if (response.status === 404) forgetOpenConversation();
    return false;
  }
  const record = await response.json();
  if (loadToken !== historyLoadToken) return;
  // The record says whether this chat was already carried into work mode, on
  // any device, so the question is not asked a second time here. A mark that
  // points at a deleted work record did not move anything, so that chat can
  // still be carried and its question comes back.
  const handoffWorkId =
    typeof record.handoff?.work_id === "string" ? record.handoff.work_id : "";
  const existingHandoff = handoffWorkId
    ? await handoffWorkExists(handoffWorkId)
    : false;
  if (loadToken !== historyLoadToken) return false;
  invalidateChatSession();
  // invalidateChatSession() advances historyLoadToken itself; this open now
  // owns the new value, and a newer open or New chat click changes it again.
  loadToken = historyLoadToken;
  temporaryChat = false;
  updateTemporaryIndicator();
  conversationId = record.id;
  conversationCreatedAt = record.created_at;
  conversationGeneration = record.generation || record.created_at;
  conversationHandoffId = existingHandoff ? handoffWorkId : "";
  if (handoffWorkId && !conversationHandoffId) {
    forgetOfferAnswered(localStorage, record.id);
  }
  setConversationTitle(
    record.title ||
      record.messages?.find((message) => message.role === "user")
        ?.content,
  );
  const recordMessages = Array.isArray(record.messages)
    ? record.messages
    : [];
  messages.splice(0, messages.length, ...recordMessages);
  // A stored briefing belongs to the conversation, not to this browser: opening
  // the chat elsewhere must send the same compressed context.
  contextCompaction =
    record.compaction && typeof record.compaction === "object"
      ? record.compaction
      : null;
  compactionCount = Number(record.compaction_count) || 0;
  // Deadlines are rebuilt from the server clock that came with this record, so
  // a browser clock that is off cannot hide an approval the server accepts.
  recordMessages.forEach((message) =>
    stampApprovalDeadline(message, record.server_time),
  );
  persistedMessageCount = recordMessages.length;
  seedPromptHistory(recordMessages);
  const pending = pendingHistoryAppends.get(id)?.messages || [];
  if (pending.length) {
    const savedIds = new Set(
      recordMessages.map((message) => message.message_id).filter(Boolean),
    );
    const recovered = pending.filter(
      (message) =>
        !message.message_id || !savedIds.has(message.message_id),
    );
    if (recovered.length) {
      messages.push(...recovered);
      showNotice(t("chat.saveWarning"), true);
    } else {
      pendingHistoryAppends.delete(id);
    }
  }
  emptyConversationMode = "new";
  // A stored conversation carries the mode it was created in.
  applyPageMode(record.kind === "agent" ? "agent" : "chat", {
    reloadHistory: false,
  });
  renderMessages();
  refreshContextReport();
  // Re-render the list so the opened conversation is marked active.
  rememberOpenConversation(conversationId);
  await loadHistoryList();
  // A newer click on history or New chat owns the page now; loading its id
  // here would put the wrong saved queue on screen.
  if (loadToken !== historyLoadToken) return false;
  openChatSurface();
  // Tasks this browser queued for the conversation come back before a running
  // turn reattaches, so the saved queue waits for that turn to settle.
  loadTaskQueueForConversation(id);
  // A turn that is still running on the server belongs to this conversation,
  // so browsing to a new chat and back attaches to it again: the waiting
  // animation comes back and the answer is still collected here.
  void resumeActiveTurn().catch((error) =>
    showNotice(error.message || t("chat.error"), true),
  );
  runNextQueuedTask();
  return true;
}
async function restoreOpenConversation() {
  // A reload starts with a fresh chat, so the last open record is reopened
  // instead: an agent turn and its stored approval stay on screen.
  const id = savedOpenConversation();
  if (!id) return;
  await openConversation(id);
}
async function updateHistory(id, body) {
  const response = await fetch(`/api/history/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok)
    throw new Error(data.error || t("history.renameFailed"));
  await loadHistoryList();
  return data;
}
async function deleteHistory(id) {
  const response = await fetch(`/api/history/${id}`, {
    method: "DELETE",
  });
  const data = await response.json();
  if (!response.ok)
    throw new Error(data.error || t("history.deleteFailed"));
  pendingHistoryAppends.delete(id);
  // The server delete clears the conversation queue too.
  if (id === conversationId) {
    taskQueueSyncToken++;
    discardTaskQueue();
    invalidateChatSession();
    forgetOpenConversation();
    conversationId = null;
    conversationCreatedAt = null;
    conversationGeneration = null;
    conversationHandoffId = "";
    persistedMessageCount = 0;
    contextCompaction = null;
    compactionCount = 0;
    messages.splice(0, messages.length);
    emptyConversationMode = "deleted";
    // The deleted conversation must not keep naming the page header.
    setConversationTitle(null);
    renderMessages();
    refreshContextReport();
  }
  await loadHistoryList();
  await refreshLiveState();
}
let historyModalAction = null;
let historyModalTrigger = null;
let historyModalId = null;
function refreshHistoryModalText() {
  $("history-modal-title").textContent =
    historyModalAction === "rename"
      ? t("history.renameTitle")
      : t("history.deleteTitle");
  $("history-modal-text").textContent =
    historyModalAction === "rename"
      ? t("history.renameDescription")
      : t("history.deleteConfirm");
  $("history-modal-confirm").textContent =
    historyModalAction === "rename" ? t("common.save") : t("common.delete");
  $("history-modal-confirm").className =
    historyModalAction === "rename" ? "" : "modal-danger";
  if (historyModalAction === "rename") $("history-modal-input").focus();
}
function openHistoryModal(action, id, title = "") {
  historyModalAction = action;
  historyModalId = id;
  // Remember what opened the dialog so focus can go back there on close.
  historyModalTrigger = document.activeElement;
  $("history-modal").classList.add("open");
  $("history-modal-input").style.display =
    action === "rename" ? "block" : "none";
  $("history-modal-confirm").style.display =
    action === "error" ? "none" : "block";
  $("history-modal-input").value = title;
  refreshHistoryModalText();
  // Move focus into the dialog: the name field for rename, otherwise the
  // action the user is about to confirm.
  if (action === "rename") {
    $("history-modal-input").focus();
  } else {
    const confirmButton = $("history-modal-confirm");
    (confirmButton.style.display === "none"
      ? $("history-modal-cancel")
      : confirmButton
    ).focus();
  }
}
function closeHistoryModal() {
  $("history-modal").classList.remove("open");
  historyModalAction = null;
  historyModalId = null;
  const trigger = historyModalTrigger;
  historyModalTrigger = null;
  if (
    trigger &&
    typeof trigger.focus === "function" &&
    document.contains(trigger)
  ) {
    trigger.focus();
  }
}
$("history-modal-cancel").addEventListener("click", closeHistoryModal);
$("history-modal").addEventListener("click", (event) => {
  if (event.target === $("history-modal")) closeHistoryModal();
});
$("history-modal-confirm").addEventListener("click", async () => {
  try {
    if (historyModalAction === "rename") {
      const name = $("history-modal-input").value.trim();
      if (!name) return;
      await updateHistory(historyModalId, { title: name });
    } else if (historyModalAction === "delete")
      await deleteHistory(historyModalId);
    closeHistoryModal();
  } catch (error) {
    $("history-modal-text").textContent = error.message;
  }
});
$("history-list").addEventListener("click", async (event) => {
  const action = event.target.closest("[data-history-action]");
  if (action) {
    event.stopPropagation();
    const id = action.dataset.historyId;
    if (action.dataset.historyAction === "rename") {
      const row = action.closest("[data-history-row]");
      openHistoryModal(
        "rename",
        id,
        row
          .querySelector(".history-item")
          .textContent.replace(/^🔒\s*/, ""),
      );
    } else if (action.dataset.historyAction === "delete")
      openHistoryModal("delete", id);
    else {
      try {
        await updateHistory(
          id,
          action.dataset.historyAction === "pin" ||
            action.dataset.historyAction === "unpin"
            ? { pinned: action.dataset.historyAction === "pin" }
            : { locked: action.dataset.historyAction === "lock" },
        );
      } catch (error) {
        openHistoryModal("error", id);
        $("history-modal-title").textContent = t("history.actionFailed");
        $("history-modal-text").textContent = error.message;
        $("history-modal-input").style.display = "none";
        $("history-modal-confirm").style.display = "none";
      }
    }
    return;
  }
  const item = event.target.closest("[data-history-id]");
  if (item) openConversation(item.dataset.historyId);
});
$("new-chat").addEventListener("click", () => startNewChat("new"));
// The history filter only changes which conversations the sidebar lists; the
// open conversation and its locked mode stay untouched.
document.querySelectorAll("[data-history-kind]").forEach((button) =>
  button.addEventListener("click", () => {
    const kind = button.dataset.historyKind === "agent" ? "agent" : "chat";
    if (kind === historyViewKind) return;
    historyViewKind = kind;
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
  startNewChat("new", !temporaryChat),
);
window.addEventListener("online", () => {
  if (pendingHistoryAppends.size) flushPendingAppends();
});
$("reset").addEventListener("click", async () => {
  if (
    !(await confirmDialog({
      title: t("common.confirmTitle"),
      text: t("notice.resetConfirm"),
      confirmLabel: t("common.confirm"),
    }))
  )
    return;
  await fetch("/api/settings/reset", { method: "POST" });
  await loadSettings();
  showNotice(t("notice.resetDone"));
});
// Server control (Settings) and HTTP/HTTPS selection (Network page).
const serverState = {
  known: false,
  failed: false,
  running: false,
  pid: null,
  scheme: "",
  port: 5000,
  url: "",
  uptime: 0,
  scriptAvailable: false,
  tls: {
    mode: "http",
    kind: "none",
    cert_exists: false,
    key_exists: false,
    pair_available: false,
    adhoc: false,
  },
};
let activeServerAction = "";
// Address the next restart will answer on when the protocol changes. It is
// kept in sessionStorage so reloading the page before the restart still points
// at the new address instead of polling the old origin until it times out.
const PENDING_SCHEME_KEY = "ai-web-pending-scheme";
let pendingSchemeUrl = "";
try {
  pendingSchemeUrl = sessionStorage.getItem(PENDING_SCHEME_KEY) || "";
} catch (error) {
  // Storage is blocked; the restart address is kept in memory only.
}
function setPendingSchemeUrl(url) {
  pendingSchemeUrl = url || "";
  try {
    if (pendingSchemeUrl) {
      sessionStorage.setItem(PENDING_SCHEME_KEY, pendingSchemeUrl);
    } else {
      sessionStorage.removeItem(PENDING_SCHEME_KEY);
    }
  } catch (error) {
    // Storage is blocked; the in-memory value still drives this page.
  }
}
function applyServerStatus(data) {
  serverState.known = true;
  serverState.failed = false;
  serverState.running = Boolean(data.running);
  serverState.pid = data.pid ?? null;
  serverState.scheme = data.scheme || "";
  serverState.port = Number(data.port) || 5000;
  serverState.url = data.url || "";
  serverState.uptime = Number(data.uptime_seconds) || 0;
  serverState.tls = data.tls || serverState.tls;
  serverState.scriptAvailable = Boolean(data.script_available);
  // Rebuild the pending address when the server already reports another
  // protocol; a saved address is dropped once this page runs on it.
  const currentMode = location.protocol.slice(0, -1); // "http" or "https"
  if (serverState.scheme && currentMode !== serverState.scheme) {
    const port = serverState.port || Number(location.port) || 5000;
    setPendingSchemeUrl(`${serverState.scheme}://${location.hostname}:${port}/`);
  } else if (pendingSchemeUrl) {
    const pendingMode = pendingSchemeUrl.startsWith("https://") ? "https" : "http";
    const savedMode = serverState.tls?.mode || "";
    // Drop the saved address once this page already runs on it, or when the
    // mode saved in Settings no longer matches it: storage is per origin, so
    // HTTP -> HTTPS -> HTTP would otherwise keep the first switch's address.
    if (
      pendingSchemeUrl.startsWith(location.origin) ||
      (savedMode && pendingMode !== savedMode)
    ) {
      setPendingSchemeUrl("");
    }
  }
}
function serverUptimeText(seconds) {
  const totalMinutes = Math.max(0, Math.floor(Number(seconds) / 60));
  if (totalMinutes < 60) {
    return t("server.uptimeMinutes", { minutes: totalMinutes });
  }
  return t("server.uptimeValue", {
    hours: Math.floor(totalMinutes / 60),
    minutes: totalMinutes % 60,
  });
}
function renderServerStatus() {
  const state = $("server-state");
  if (!state) return;
  if (!serverState.known) {
    state.textContent = serverState.failed ? t("server.loadFailed") : "—";
    $("server-pid").textContent = "—";
    $("server-uptime").textContent = "—";
    $("server-mode").textContent = "—";
    return;
  }
  state.textContent = serverState.running
    ? t("server.running")
    : t("server.stopped");
  $("server-pid").textContent =
    serverState.running && serverState.pid ? String(serverState.pid) : "—";
  $("server-uptime").textContent = serverState.running
    ? serverUptimeText(serverState.uptime)
    : "—";
  $("server-mode").textContent = serverState.scheme
    ? serverState.scheme.toUpperCase()
    : "—";
}
function renderNetworkState() {
  const tls = serverState.tls || {};
  // Keep the option the user is about to save when the language changes.
  const selected =
    document.querySelector('input[name="tls-mode"]:checked')?.value ||
    (tls.mode === "https"
      ? tls.kind === "adhoc"
        ? "https-adhoc"
        : "https-cert"
      : "http");
  document.querySelectorAll('input[name="tls-mode"]').forEach((input) => {
    input.checked = input.value === selected;
  });
  $("network-scheme").textContent = serverState.known
    ? serverState.scheme?.toUpperCase() || "—"
    : "—";
  $("network-url").textContent =
    serverState.known && serverState.url ? serverState.url : "—";
  if (!serverState.known) {
    $("network-cert").textContent = serverState.failed
      ? t("network.loadFailed")
      : "—";
    return;
  }
  if (tls.kind === "cert") {
    $("network-cert").textContent = tls.pair_available
      ? t("network.certReady")
      : t("network.certMissing");
  } else if (tls.kind === "adhoc") {
    $("network-cert").textContent = t("network.adhocOn");
  } else {
    $("network-cert").textContent = t("network.certOff");
  }
}
async function loadServerStatus() {
  try {
    const response = await fetch("/api/server/status", { cache: "no-store" });
    if (!response.ok) throw new Error("status failed");
    applyServerStatus(await response.json());
  } catch (error) {
    serverState.known = false;
    serverState.failed = true;
  }
  renderServerStatus();
  renderNetworkState();
}
function setServerStatusText(text, isError) {
  const el = $("server-status-text");
  el.textContent = text;
  el.classList.toggle("error", Boolean(isError));
  el.classList.toggle("restarting", !isError && Boolean(activeServerAction));
  // The network view has its own copy of the same state, so a restart or a
  // failed start is visible from the page that triggered it.
  const networkEl = $("network-status-text");
  if (networkEl) {
    networkEl.textContent = text;
    networkEl.classList.toggle("error", Boolean(isError));
  }
}
async function pollServerRestart(attempt = 0) {
  if (attempt > 40) {
    activeServerAction = "";
    setServerStatusText(t("server.restartSlow"), true);
    return;
  }
  await new Promise((resolve) =>
    setTimeout(resolve, attempt === 0 ? 3000 : 1000),
  );
  try {
    const response = await fetch("/api/server/status", { cache: "no-store" });
    if (!response.ok) throw new Error("down");
    const data = await response.json();
    if (!data.running) throw new Error("down");
    applyServerStatus(data);
    setPendingSchemeUrl("");
    renderServerStatus();
    renderNetworkState();
    activeServerAction = "";
    setServerStatusText(t("server.restartDone"), false);
  } catch (error) {
    pollServerRestart(attempt + 1);
  }
}
async function runServerAction(action) {
  if (action === "stop" || action === "restart") {
    const confirmed = await confirmDialog({
      title: t(
        action === "stop"
          ? "server.stopConfirmTitle"
          : "server.restartConfirmTitle",
      ),
      text: t(action === "stop" ? "server.confirmStop" : "server.confirmRestart"),
      confirmLabel: t(action === "stop" ? "server.stop" : "server.restart"),
    });
    if (!confirmed) return;
  }
  activeServerAction = action;
  setServerStatusText(
    t("server.actionPending", { action: t(`server.${action}`) }),
    false,
  );
  try {
    const response = await fetch("/api/server/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, lang: currentLanguage }),
    });
    const data = await response.json();
    if (!response.ok || !data.ok) {
      throw new Error(data.error || t("server.unknown"));
    }
  } catch (error) {
    activeServerAction = "";
    setServerStatusText(t("server.actionFailed", { error: error.message }), true);
    return;
  }
  if (action === "stop") {
    serverState.running = false;
    setServerStatusText(t("server.stoppedNow"), false);
    renderServerStatus();
    return;
  }
  setServerStatusText(t("server.restarting"), false);
  if (pendingSchemeUrl) {
    // This page cannot follow a restart that changes the protocol: the old
    // address stops answering, so polling would only time out. Point at the
    // new address instead.
    setServerStatusText(t("server.restartNewScheme", { url: pendingSchemeUrl }), false);
    activeServerAction = "";
    return;
  }
  pollServerRestart(0);
}
$("server-refresh").addEventListener("click", loadServerStatus);
$("server-start").addEventListener("click", () => runServerAction("start"));
$("server-restart").addEventListener("click", () => runServerAction("restart"));
$("server-stop").addEventListener("click", () => runServerAction("stop"));
$("network-refresh").addEventListener("click", loadServerStatus);
$("network-restart").addEventListener("click", () => runServerAction("restart"));
$("network-save").addEventListener("click", async () => {
  const selected =
    document.querySelector('input[name="tls-mode"]:checked')?.value || "http";
  const [mode, kind] = selected.split("-");
  const button = $("network-save");
  button.disabled = true;
  $("network-status-text").textContent = "";
  try {
    const response = await fetch("/api/server/tls", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode,
        https_kind: kind || "cert",
        lang: currentLanguage,
      }),
    });
    const data = await response.json();
    if (!response.ok || !data.ok) {
      throw new Error(data.error || t("network.saveFailed"));
    }
    await loadServerStatus();
    const port = serverState.port || Number(location.port) || 5000;
    const targetUrl = `${mode}://${location.hostname}:${port}/`;
    // Remember the address the restart will answer on, but only when the
    // protocol actually changes; otherwise the page can just poll as usual.
    setPendingSchemeUrl(mode === location.protocol.slice(0, -1) ? "" : targetUrl);
    $("network-status-text").textContent = t("network.needRestart", {
      url: targetUrl,
    });
    showNotice(t("network.saved"));
  } catch (error) {
    $("network-status-text").textContent = error.message;
    showNotice(t("network.saveFailed"), true);
  } finally {
    button.disabled = false;
  }
});
function renderMessages(keepTyping = false) {
  // A live "AI is thinking" indicator must survive re-renders such as a
  // language switch, so keep the same node and its running elapsed timer
  // instead of tearing it down and rebuilding it.
  const indicator = keepTyping ? typingIndicator : null;
  if (indicator) {
    indicator.remove();
  } else {
    removeTypingIndicator();
  }
  const container = $("messages");
  container.innerHTML = "";
  lastRenderedModel = null;
  const restoreIndicator = () => {
    if (!indicator) return;
    const label = indicator.querySelector(".typing-label");
    const key = label?.dataset.key || "chat.typingThinking";
    if (label) label.textContent = t(key);
    indicator.setAttribute("aria-label", t(key));
    const elapsed = indicator.querySelector(".typing-elapsed");
    const startedAt = Number(indicator.dataset.startedAt || 0);
    if (elapsed && startedAt) {
      const seconds = Math.max(
        0,
        Math.round((Date.now() - startedAt) / 1000),
      );
      elapsed.textContent =
        seconds >= 2 ? t("chat.typingElapsed", { seconds }) : "";
    }
    container.appendChild(indicator);
    container.scrollTop = container.scrollHeight;
  };
  if (!messages.length) {
    if (emptyConversationMode === "deleted") {
      const el = document.createElement("div");
      el.className = "message assistant";
      const text = document.createElement("div");
      text.textContent = t("history.emptyHint");
      el.appendChild(text);
      container.appendChild(el);
    } else {
      const divider = document.createElement("div");
      divider.className = "session-divider";
      const span = document.createElement("span");
      span.textContent = t(
        temporaryChat ? "chat.temporaryStarted" : "history.startedNew",
      );
      divider.appendChild(span);
      container.appendChild(divider);
    }
    restoreIndicator();
    return;
  }
  messages.forEach((message, index) => {
    if (
      contextCompaction &&
      Number(contextCompaction.through) === index
    ) {
      $("messages").appendChild(compactionCard(contextCompaction));
    }
    addMessage(message.role, message.content, message, index);
  });
  if (
    contextCompaction &&
    Number(contextCompaction.through) >= messages.length
  ) {
    $("messages").appendChild(compactionCard(contextCompaction));
  }
  restoreIndicator();
}
function applyStaticTranslations() {
  document.documentElement.lang = currentLanguage;
  document.title = t("app.title");
  document.querySelectorAll("[data-i18n]").forEach((element) => {
    element.textContent = t(element.dataset.i18n);
  });
  document
    .querySelectorAll("[data-i18n-placeholder]")
    .forEach((element) => {
      element.setAttribute(
        "placeholder",
        t(element.dataset.i18nPlaceholder),
      );
    });
  document.querySelectorAll("[data-i18n-title]").forEach((element) => {
    element.setAttribute("title", t(element.dataset.i18nTitle));
  });
  document
    .querySelectorAll("[data-i18n-aria-label]")
    .forEach((element) => {
      element.setAttribute(
        "aria-label",
        t(element.dataset.i18nAriaLabel),
      );
    });
  // The mode changes the sidebar heading, so a conditional data-i18n value is
  // set here instead (a missing key would fail the i18n check).
  applyHistoryHeading();
  updateHistoryFilter();
  updateModeSwitch();
  updatePageTitle();
  syncLanguageChoices();
}
function syncLanguageChoices() {
  document.querySelectorAll("[data-language-choice]").forEach((button) => {
    const active = button.dataset.languageChoice === currentLanguage;
    button.classList.toggle("active", active);
    button.setAttribute("aria-checked", String(active));
  });
}
function renderGeminiLiveModels(models = [], defaultModel = "") {
  const select = $("gemini-live-model");
  if (!select) return;
  const current = select.value || geminiSettings.liveModel || "";
  select.innerHTML = "";
  const automatic = document.createElement("option");
  automatic.value = "";
  automatic.textContent = t("gemini.defaultModel");
  select.appendChild(automatic);
  const names = liveModelChoices(models, defaultModel, current);
  for (const name of names) {
    if (!name) continue;
    const option = document.createElement("option");
    option.value = name;
    option.textContent = name;
    select.appendChild(option);
  }
  // A blank saved model keeps Automatic selected; the server resolves the
  // discovered default when a session starts instead of reusing a stale saved
  // model.
  select.value = current && names.includes(current) ? current : "";
}
function renderGeminiCapabilities(report = geminiCapabilityReport) {
  const host = $("gemini-capabilities");
  if (!host) return;
  host.innerHTML = "";
  const message = document.createElement("p");
  message.className = "hint";
  if (!report) {
    message.textContent = t("gemini.notChecked");
    host.appendChild(message);
    return;
  }
  if (report.error) {
    message.textContent = report.error;
    host.appendChild(message);
    return;
  }
  for (const groupKey of [
    "multimodal",
    "live",
    "decisions",
    "agents",
    "other",
  ]) {
    const group = report.groups?.[groupKey];
    if (!group) continue;
    const row = document.createElement("div");
    row.className = "gemini-group";
    const label = document.createElement("span");
    label.className = "gemini-group-label";
    label.textContent = t(`gemini.group.${groupKey}`);
    const state = document.createElement("span");
    // Preset agent ids are suggestions until discovery proves the key can
    // reach them, so they are not shown as available on their own. A group
    // whose calls were rate limited or timed out is "unverified", not missing.
    const unverified = groupKey === "agents" && !group.verified;
    const pending = (group.unverified_count || 0) > 0;
    state.className = `gemini-status ${
      unverified || (!group.ready && pending)
        ? "unknown"
        : group.ready
          ? "ready"
          : "missing"
    }`;
    state.textContent =
      unverified || (!group.ready && pending)
        ? t("gemini.unverified")
        : group.ready
          ? t("gemini.ready")
          : t("gemini.unavailable");
    const detail = document.createElement("small");
    const listed = (group.models || []).slice(0, 4);
    detail.textContent = (
      listed.length ? listed : (group.unverified || []).slice(0, 4)
    ).join(", ");
    row.append(label, state, detail);
    host.appendChild(row);
  }
  renderGeminiLiveModels(
    report.groups?.live?.models || [],
    report.live_default || "",
  );
}
async function loadGeminiCapabilities(force = false) {
  // A newer request supersedes a pending one, so a probe started for the
  // previous key can never render its result against the saved settings.
  const request = ++geminiCapabilityRequest;
  geminiCapabilityLoading = true;
  const host = $("gemini-capabilities");
  if (host) {
    host.innerHTML = "";
    const message = document.createElement("p");
    message.className = "hint";
    message.textContent = t("gemini.checking");
    host.appendChild(message);
  }
  try {
    const response = await fetch(
      `/api/gemini/capabilities?lang=${currentLanguage}${force ? "&refresh=1" : ""}`,
    );
    const report = await response.json();
    if (request !== geminiCapabilityRequest) return;
    geminiCapabilityReport = report;
  } catch (error) {
    if (request !== geminiCapabilityRequest) return;
    geminiCapabilityReport = { error: t("gemini.loadFailed") };
  } finally {
    if (request === geminiCapabilityRequest) {
      geminiCapabilityLoading = false;
      renderGeminiCapabilities(geminiCapabilityReport);
    }
  }
}
let geminiToolsReturnFocus = null;
function geminiToolsFocusable() {
  const modal = $("gemini-modal");
  return Array.from(
    modal.querySelectorAll(
      'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((element) => element.offsetParent !== null);
}
function trapGeminiToolsFocus(event) {
  const modal = $("gemini-modal");
  if (!modal.classList.contains("open")) return;
  if (event.key === "Escape") {
    event.preventDefault();
    closeGeminiTools();
    return;
  }
  if (event.key !== "Tab") return;
  const items = geminiToolsFocusable();
  if (!items.length) return;
  const first = items[0];
  const last = items[items.length - 1];
  if (!modal.contains(document.activeElement)) {
    event.preventDefault();
    (event.shiftKey ? last : first).focus();
  } else if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}
function openGeminiTools() {
  const modal = $("gemini-modal");
  geminiToolsReturnFocus =
    document.activeElement instanceof HTMLElement
      ? document.activeElement
      : $("gemini-tools-button");
  modal.classList.add("open");
  document.addEventListener("keydown", trapGeminiToolsFocus);
  const title = $("gemini-modal-title");
  if (title) {
    title.tabIndex = -1;
    title.focus();
  }
  if (!$("gemini-agent-id").value) {
    $("gemini-agent-id").value = "antigravity-preview-09-2026";
  }
  if (!$("gemini-decision-questions").value) {
    $("gemini-decision-questions").value = JSON.stringify(
      {
        route: {
          type: "choice",
          instructions: "Route the request to the most appropriate team.",
          criteria: {
            billing: "Payments, charges, refunds, or plan changes.",
            technical: "Bugs, errors, or product functionality.",
            other: "None of these teams.",
          },
        },
        urgent: {
          type: "noul",
          instructions: "Determine whether this needs immediate attention.",
        },
      },
      null,
      2,
    );
  }
  if (!geminiCapabilityReport) loadGeminiCapabilities();
}
function closeGeminiTools() {
  const modal = $("gemini-modal");
  if (!modal.classList.contains("open")) return;
  // The dialog holds the only Stop control, so closing it must not leave the
  // microphone capturing audio.
  stopGeminiLive(true);
  liveSetStatus("");
  modal.classList.remove("open");
  document.removeEventListener("keydown", trapGeminiToolsFocus);
  const target = geminiToolsReturnFocus || $("gemini-tools-button");
  geminiToolsReturnFocus = null;
  if (target && typeof target.focus === "function") target.focus();
}
async function runGeminiDecisions() {
  const button = $("gemini-decision-run");
  const output = $("gemini-decision-result");
  let questions;
  try {
    questions = JSON.parse($("gemini-decision-questions").value);
  } catch (error) {
    output.hidden = false;
    output.textContent = t("gemini.badQuestions");
    return;
  }
  button.disabled = true;
  output.hidden = false;
  output.textContent = t("gemini.running");
  try {
    const response = await fetch("/api/gemini/decisions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        input: $("gemini-decision-input").value,
        questions,
        lang: currentLanguage,
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || t("gemini.loadFailed"));
    output.textContent = JSON.stringify(data.answers ?? data, null, 2);
  } catch (error) {
    output.textContent = error.message || t("gemini.loadFailed");
  } finally {
    button.disabled = false;
  }
}
async function runGeminiAgent() {
  const button = $("gemini-agent-run");
  const output = $("gemini-agent-result");
  button.disabled = true;
  output.hidden = false;
  output.textContent = t("gemini.running");
  try {
    const response = await fetch("/api/gemini/agents", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        agent: $("gemini-agent-id").value,
        input: $("gemini-agent-prompt").value,
        lang: currentLanguage,
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || t("gemini.loadFailed"));
    const meta = t("gemini.agentIds", {
      interaction: data.interaction_id || "-",
      environment: data.environment_id || "-",
    });
    output.textContent = `${data.answer || t("gemini.noResult")}\n\n${meta}`;
  } catch (error) {
    output.textContent = error.message || t("gemini.loadFailed");
  } finally {
    button.disabled = false;
  }
}
function base64FromBytes(bytes) {
  let binary = "";
  const chunkSize = 0x8000;
  for (let index = 0; index < bytes.length; index += chunkSize) {
    binary += String.fromCharCode.apply(
      null,
      bytes.subarray(index, index + chunkSize),
    );
  }
  return btoa(binary);
}
function liveSetStatus(text) {
  const status = $("gemini-live-status");
  if (status) status.textContent = text;
}
function liveSetPhase(phase) {
  // Keep the phase itself translatable so a language switch never shows
  // Listening while the microphone permission is still pending.
  liveState.phase = phase;
  const toggle = $("gemini-live-toggle");
  const status = $("gemini-live-status");
  if (phase === "listening") {
    if (toggle) toggle.textContent = t("gemini.liveStop");
    if (status) status.textContent = t("gemini.liveListening");
  } else if (phase === "starting") {
    if (toggle) toggle.textContent = t("gemini.liveStarting");
    if (status) status.textContent = t("gemini.liveStarting");
  } else if (toggle) {
    toggle.textContent = t("gemini.liveStart");
  }
}
function liveAttemptActive(attempt) {
  return Boolean(attempt) && liveState.attempt === attempt && !attempt.cancelled;
}
function stopLivePlayback() {
  for (const source of liveState.sources.splice(0)) {
    try {
      source.stop();
    } catch (error) {
      /* already stopped */
    }
  }
  liveState.playAt = 0;
}
function liveTranscriptLine(which) {
  const box = $("gemini-live-transcript");
  box.hidden = false;
  const key = which === "input" ? "inputLine" : "outputLine";
  if (!liveState[key]) {
    const line = document.createElement("p");
    const label = document.createElement("strong");
    label.textContent = `${
      which === "input" ? t("gemini.liveYou") : t("gemini.liveAgent")
    }: `;
    const text = document.createElement("span");
    line.append(label, text);
    box.appendChild(line);
    liveState[key] = text;
  }
  return liveState[key];
}
function playLiveAudio(encoded, mimeType) {
  try {
    const match = /rate=(\d+)/.exec(mimeType || "");
    const rate = match ? Number(match[1]) : 24000;
    const bytes = Uint8Array.from(atob(encoded), (char) =>
      char.charCodeAt(0),
    );
    const samples = new Int16Array(bytes.buffer);
    const AudioCtor = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtor) return;
    if (!liveState.outCtx) liveState.outCtx = new AudioCtor();
    const context = liveState.outCtx;
    if (context.state === "suspended") {
      // Playback starts after the click that opened the dialog, so the context
      // can still be suspended; resume it rather than dropping the audio.
      context.resume().catch(() => {});
    }
    const buffer = context.createBuffer(1, samples.length, rate || 24000);
    const channel = buffer.getChannelData(0);
    for (let index = 0; index < samples.length; index += 1) {
      channel[index] = samples[index] / 32768;
    }
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(context.destination);
    source.onended = () => {
      const index = liveState.sources.indexOf(source);
      if (index !== -1) liveState.sources.splice(index, 1);
    };
    const startAt = Math.max(context.currentTime + 0.02, liveState.playAt);
    source.start(startAt);
    liveState.sources.push(source);
    liveState.playAt = startAt + buffer.duration;
  } catch (error) {
    console.warn("live audio", error);
  }
}
function waitForLiveSetup(attempt) {
  // The Live protocol requires waiting for setupComplete before any input.
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      reject(new Error(t("gemini.liveError")));
    }, 15000);
    attempt.resolveSetup = () => {
      clearTimeout(timer);
      resolve();
    };
    attempt.rejectSetup = (error) => {
      clearTimeout(timer);
      reject(error);
    };
  });
}
function handleLiveMessage(data, attempt) {
  if (data?.setupComplete) {
    attempt.setupComplete = true;
    attempt.resolveSetup?.();
  }
  const content = data?.serverContent;
  if (!content) return;
  if (content.interrupted) {
    // The user interrupted the reply, so queued audio must not keep playing
    // behind the new turn.
    stopLivePlayback();
  }
  if (content.inputTranscription?.text) {
    liveTranscriptLine("input").textContent += content.inputTranscription.text;
  }
  if (content.outputTranscription?.text) {
    liveTranscriptLine("output").textContent +=
      content.outputTranscription.text;
  }
  for (const part of content.modelTurn?.parts || []) {
    if (part.inlineData?.data) {
      playLiveAudio(part.inlineData.data, part.inlineData.mimeType);
    }
    if (part.text) liveTranscriptLine("output").textContent += part.text;
  }
  if (content.turnComplete) {
    liveState.inputLine = null;
    liveState.outputLine = null;
  }
}
// A backlog this large means the link cannot keep up with live audio, so new
// frames are dropped instead of queueing stale speech.
const LIVE_MAX_BUFFERED_BYTES = 1024 * 1024;
const LIVE_OPEN_TIMEOUT_MS = 15000;
async function startLiveMicrophone(attempt) {
  const mic = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
  });
  if (!liveAttemptActive(attempt)) {
    // Stop was pressed while the permission prompt was open, so this stream
    // belongs to a finished session and must not hold the microphone open.
    mic.getTracks().forEach((track) => track.stop());
    return;
  }
  attempt.mic = mic;
  liveState.mic = mic;
  const AudioCtor = window.AudioContext || window.webkitAudioContext;
  let context;
  try {
    context = new AudioCtor({ sampleRate: 16000 });
  } catch (error) {
    context = new AudioCtor();
  }
  attempt.micCtx = context;
  liveState.micCtx = context;
  if (context.state === "suspended") {
    // The context is created after the click and after the permission prompt,
    // so it can start suspended and would deliver no microphone audio.
    try {
      await context.resume();
    } catch (error) {
      /* the active check below still reports the session */
    }
  }
  const socket = attempt.ws;
  if (!liveAttemptActive(attempt) || !socket) {
    mic.getTracks().forEach((track) => track.stop());
    return;
  }
  const source = context.createMediaStreamSource(mic);
  const node = context.createScriptProcessor(4096, 1, 1);
  const rate = Math.round(context.sampleRate || 16000);
  node.onaudioprocess = (event) => {
    if (!liveAttemptActive(attempt) || !attempt.setupComplete) return;
    if (socket.readyState !== WebSocket.OPEN) return;
    if (socket.bufferedAmount > LIVE_MAX_BUFFERED_BYTES) return;
    const input = event.inputBuffer.getChannelData(0);
    const pcm = new Int16Array(input.length);
    for (let index = 0; index < input.length; index += 1) {
      const value = Math.max(-1, Math.min(1, input[index]));
      pcm[index] = value < 0 ? value * 0x8000 : value * 0x7fff;
    }
    socket.send(
      JSON.stringify({
        realtimeInput: {
          audio: {
            data: base64FromBytes(new Uint8Array(pcm.buffer)),
            mimeType: `audio/pcm;rate=${rate}`,
          },
        },
      }),
    );
  };
  source.connect(node);
  node.connect(context.destination);
  attempt.node = node;
  liveState.node = node;
}
function stopGeminiLive(silent = false) {
  const attempt = liveState.attempt;
  liveState.attempt = null;
  if (attempt) {
    attempt.cancelled = true;
    // Settle a pending setup wait so the start flow unwinds instead of
    // leaving a half-open session behind.
    attempt.rejectSetup?.(new Error("stopped"));
    // Settle a socket that is still CONNECTING too; teardown clears its
    // handlers, so the open wait needs its own cancellation.
    attempt.rejectOpen?.(new Error("stopped"));
  }
  const ws = liveState.ws;
  liveState.ws = null;
  if (ws) {
    ws.onclose = null;
    ws.onmessage = null;
    ws.onerror = null;
    try {
      ws.close();
    } catch (error) {
      /* already closed */
    }
  }
  liveState.node?.disconnect();
  liveState.node = null;
  liveState.mic?.getTracks().forEach((track) => track.stop());
  liveState.mic = null;
  liveState.micCtx?.close();
  liveState.micCtx = null;
  stopLivePlayback();
  liveState.outCtx?.close();
  liveState.outCtx = null;
  liveState.inputLine = null;
  liveState.outputLine = null;
  liveState.phase = "idle";
  const toggle = $("gemini-live-toggle");
  if (toggle) toggle.textContent = t("gemini.liveStart");
  if (!silent) liveSetStatus(t("gemini.liveStopped"));
}
async function openLiveSocket(token, attempt) {
  const ws = new WebSocket(
    `${token.ws_url}?access_token=${encodeURIComponent(token.token)}`,
  );
  attempt.ws = ws;
  liveState.ws = ws;
  await new Promise((resolve, reject) => {
    // Stop can run while the socket is CONNECTING and clears the handlers, so
    // this wait owns a cancellation callback and a deadline of its own.
    let timer = null;
    const finish = (error) => {
      if (timer === null) return; // already settled
      clearTimeout(timer);
      timer = null;
      attempt.rejectOpen = null;
      if (error) reject(error);
      else resolve();
    };
    timer = setTimeout(
      () => finish(new Error(t("gemini.liveError"))),
      LIVE_OPEN_TIMEOUT_MS,
    );
    attempt.rejectOpen = (error) => finish(error);
    ws.onopen = () => finish();
    ws.onerror = () => finish(new Error(t("gemini.liveError")));
  });
  if (!liveAttemptActive(attempt)) {
    try {
      ws.close();
    } catch (error) {
      /* already closed */
    }
    return;
  }
  // Attach the handlers before sending setup so an early server message or a
  // close during setup still reaches the transcript and stops the microphone.
  ws.onmessage = async (event) => {
    const text =
      typeof event.data === "string" ? event.data : await event.data.text();
    let data;
    try {
      data = JSON.parse(text);
    } catch (error) {
      return; // ignore non-JSON frames
    }
    // Stop may have run while a binary frame was being decoded, so drop any
    // transcript or audio this stopped attempt would still produce.
    if (!liveAttemptActive(attempt)) return;
    handleLiveMessage(data, attempt);
  };
  ws.onclose = () => {
    if (liveAttemptActive(attempt)) stopGeminiLive();
  };
  ws.onerror = () => {
    if (!liveAttemptActive(attempt)) return;
    liveSetStatus(t("gemini.liveError"));
    stopGeminiLive(true);
  };
  const ready = waitForLiveSetup(attempt);
  ws.send(
    JSON.stringify({
      setup: {
        model: `models/${token.model}`,
        responseModalities: ["AUDIO"],
        inputAudioTranscription: {},
        outputAudioTranscription: {},
        systemInstruction: {
          parts: [
            {
              text:
                $("system_prompt").value || "You are a helpful assistant.",
            },
          ],
        },
      },
    }),
  );
  // Audio must not start before Gemini acknowledges the setup message.
  await ready;
  if (!liveAttemptActive(attempt)) return;
  await startLiveMicrophone(attempt);
  if (!liveAttemptActive(attempt)) return;
  liveSetPhase("listening");
}
async function startGeminiLive() {
  if (liveState.attempt) {
    stopGeminiLive();
    return;
  }
  if (!navigator.mediaDevices?.getUserMedia || typeof WebSocket === "undefined") {
    liveSetStatus(t("gemini.liveUnsupported"));
    return;
  }
  // Reserve the attempt before the first await: a second click during the
  // token request would otherwise open a second socket, and Stop would have
  // nothing to cancel while the permission prompt is open.
  const attempt = { cancelled: false, ws: null, setupComplete: false };
  liveState.attempt = attempt;
  liveSetPhase("starting");
  try {
    const response = await fetch("/api/gemini/live-token", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        lang: currentLanguage,
        model: $("gemini-live-model").value,
      }),
    });
    const token = await response.json();
    if (!liveAttemptActive(attempt)) return;
    if (!response.ok) throw new Error(token.error || t("gemini.liveError"));
    await openLiveSocket(token, attempt);
  } catch (error) {
    if (!liveAttemptActive(attempt)) return;
    liveSetStatus(error.message || t("gemini.liveError"));
    stopGeminiLive(true);
  }
}
$("gemini-refresh").addEventListener("click", () =>
  loadGeminiCapabilities(true),
);
$("gemini-open-tools").addEventListener("click", openGeminiTools);
$("gemini-tools-button").addEventListener("click", openGeminiTools);
$("gemini-modal-close").addEventListener("click", closeGeminiTools);
$("gemini-modal").addEventListener("click", (event) => {
  if (event.target === $("gemini-modal")) closeGeminiTools();
});
$("gemini-live-toggle").addEventListener("click", startGeminiLive);
$("gemini-decision-run").addEventListener("click", runGeminiDecisions);
$("gemini-agent-run").addEventListener("click", runGeminiAgent);
$("gemini-live-model").addEventListener("change", () => {
  geminiSettings.liveModel = $("gemini-live-model").value;
});
function applyTranslations() {
  applyStaticTranslations();
  // The send button's label follows its current mode (Send vs Stop), so the
  // static translation has to be refreshed by the state-driven one.
  updateSendState();
  updateTemporaryIndicator();
  // Refresh a visible rail tooltip so it shows the new language right away.
  if (railTooltipSource) showRailTooltip(railTooltipSource);
  updatePageTitle();
  setModelStatus(modelStatus.key, modelStatus.vars, modelStatus.title);
  const customModelOption = $("model_select").querySelector(
    'option[value="__custom__"]',
  );
  if (customModelOption)
    customModelOption.textContent = t("model.custom");
  updateChatModelOptions(currentChatModels, currentChatSelected);
  updateScheduleProviderOptions(currentScheduleProvider);
  updateScheduleModelOptions(
    currentScheduleModels,
    currentScheduleSelected,
    currentScheduleProvider,
  );
  updateFallbackModelOptions(
    currentFallbackModels,
    currentFallbackSelected,
  );
  updateApiKeyHint($("provider").value);
  updateDiscordTokenHint();
  renderVisibleProviders();
  refreshVisibleModelsLanguage();
  renderCustomApiKeys();
  renderGeminiCapabilities(geminiCapabilityReport);
  if (liveState.phase === "starting" || liveState.phase === "listening") {
    liveSetPhase(liveState.phase);
  }
  if (connectionState.known) updateConnectionUi();
  updateAttachmentChip();
  renderTaskQueue();
  renderMessages(true);
  renderContextMeter();
  renderHistoryList(currentHistoryItems);
  renderSchedules(currentSchedules);
  updateScheduleFormMode();
  renderAuthSessions();
  renderUpdatePanel();
  renderServerStatus();
  renderNetworkState();
  renderLogs();
  // Status cells and entry labels are built from API data, so they have to be
  // rebuilt on a language switch as well.
  if (memoryLoaded) renderMemory();
  if (usageLoaded) renderUsage();
  $("schedule-timezone").textContent =
    currentScheduleTimezone || t("schedule.loading");
  if (
    $("history-modal").classList.contains("open") &&
    historyModalAction &&
    historyModalAction !== "error"
  ) {
    refreshHistoryModalText();
  }
}
function setLanguage(language) {
  setCurrentLanguage(language);
  applyTranslations();
  if (connectionState.known) refreshConnectionState();
}
document.querySelectorAll("[data-language-choice]").forEach((button) => {
  button.addEventListener("click", () =>
    setLanguage(button.dataset.languageChoice),
  );
});
// The shortcut follows the conversation, not a single code path: rendering a
// history record or a fresh chat replaces the message list, so watch it here
// instead of calling the update from each of those places.
new MutationObserver(updateTemporaryIndicator).observe($("messages"), {
  childList: true,
});
applyTranslations();
loadChatMeta();
loadHistoryList();
// The transcript is back before a still-running turn is attached again, so the
// indicator sits under the message that started it.
restoreOpenConversation()
  .catch(() => {})
  .finally(() => {
    void resumeActiveTurn().catch((error) =>
      showNotice(error.message || t("chat.error"), true),
    );
  });
loadSchedules();
loadAuthSessions();
