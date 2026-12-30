// @ts-nocheck
// Page bootstrap: installs every feature module, wires shared state and
// binds the remaining page listeners. index.js only calls bootPage().
import { I18N, currentLanguage, setCurrentLanguage, t } from "./i18n.js?v=2";
import { installLanguageAwareFetch } from "./api.js?v=1";
import { attachmentKind } from "./chat.js?v=1";
import { forgetActiveTurn, normalizeActiveTurns, rememberActiveTurn } from "./active-turn.js?v=1";
import { historyMessagePayload, normalizeConversationTitle, workHandoffPayload } from "./history.js?v=4";
import { createWorkOffer, forgetOfferAnswered, rememberOfferAnswered, wasOfferAnswered } from "./work-offer.js?v=1";
import { createSelectedModels, installSettings, resolveSettingsProvider, resolveSettingsBaseUrl, visibleChatProviders } from "./settings.js?v=5";
import { scheduleRetryText, schedulesSignature } from "./schedules.js?v=1";
import { createViewRefresh } from "./view-refresh.js?v=1";
import { createLiveUpdates, installLiveUpdates } from "./live.js?v=3";
import { liveTransition, pendingApprovalPrompt, pendingApprovals, runningTurnFor } from "./live-state.js?v=1";
import { TASK_QUEUE_LIMIT, createTaskQueue, installTaskQueue } from "./task-queue.js?v=5";
import { formatAgentStepSeconds, toolLabel } from "./agent-steps.js?v=1";
import { installAttachmentHandlers } from "./attachments.js?v=9";
import { installLogs } from "./logs.js?v=2";
import { installSchedules } from "./schedules-page.js?v=1";
import { installEval } from "./eval-page.js?v=1";
import { $, escapeHtml } from "./dom.js?v=1";
import { createTheme } from "./theme.js?v=1";
import { createState } from "./state.js?v=1";
import { installMemory } from "./memory.js?v=1";
import { installUsage } from "./usage.js?v=1";
import { installConnectors } from "./connectors.js?v=1";
import { installMcpServers } from "./mcp-servers.js?v=1";
import { installAuth } from "./auth.js?v=1";
import { installServer } from "./server.js?v=1";
import { installUpdate } from "./update.js?v=1";
import { installGeminiLive } from "./gemini-live.js?v=1";
import { installContext } from "./context.js?v=2";
import { installAgentProgress } from "./agent-progress.js?v=1";
import { hasConversationContent, installChatCore, installChatSend } from "./chat-core.js?v=8";
import { installHistory } from "./history.js?v=4";
import { installUiUtils } from "./ui-utils.js?v=2";
import { installSlashCommands } from "./slash-commands.js?v=5";
import { installConversationStore } from "./conversation-store.js?v=1";
import { installMessageRendering } from "./message-rendering-page.js?v=5";
import { installComposer } from "./composer-page.js?v=2";
import { installNavigation } from "./navigation-page.js?v=7";
import { installRuntimeState } from "./runtime-state.js?v=2";
import { installStartup } from "./startup-page.js?v=3";
import { installWorkOffer } from "./work-offer-page.js?v=4";
import { installConnection } from "./connection-page.js?v=1";
import { installWorkspacePanel } from "./workspace-panel.js?v=20";

export function bootPage() {
// The chat surface runs in one of two modes: chat only talks and attaches
// files, while work runs the full agent loop with tool progress and approvals.
// A fresh conversation chooses its mode; once the conversation starts, the
// mode is locked for that history record.
const state = createState();
// The sidebar can browse the other mode's conversations without touching the
// open conversation; the mode stays locked to what is on screen.
const isWorkMode = () => state.pageMode === "agent";
function historyKind() {
  return isWorkMode() ? "agent" : "chat";
}

installLanguageAwareFetch();
const uiPanel = installUiUtils({
  $,
  t,
  getChatModelGroups: () => settingsPanel?.chatModelGroups() || [],
  getChatSelection: () => settingsPanel?.chatSelection() || null,
  onChooseChatModel: (provider, model) =>
    settingsPanel ? settingsPanel.chooseChatModel(provider, model) : false,
});
const {
  showNotice,
  confirmDialog,
  refreshRailTooltip,
  setChatModelFallback,
  updateChatModelButton,
  rebuildChatModelMenu,
} = uiPanel;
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
const theme = createTheme();
theme.initialize();
const runtime = installRuntimeState({
  $,
  normalizeConversationTitle,
  normalizeActiveTurns,
  rememberActiveTurn,
  forgetActiveTurn,
  onConversationTitleChange: () => updatePageTitle(),
});
const {
  savedActiveTurns,
  rememberRunningTurn,
  forgetRunningTurn,
  rememberOpenConversation,
  forgetOpenConversation,
  savedOpenConversation,
  setConversationTitle,
} = runtime;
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
// One limit for every file, matching the browser and the server.
const ATTACHMENT_MAX_BYTES = 10 * 1024 * 1024;
const ATTACHMENT_MAX_MB = Math.round(ATTACHMENT_MAX_BYTES / (1024 * 1024));

const slashPanel = installSlashCommands({
  $,
  t,
  startNewChat: (...args) => navigationPanel.startNewChat(...args),
  compactContext: () => context.compact(),
  getCurrentLanguage: () => currentLanguage,
  resizeInput: (...args) => composerPanel.resizeInput(...args),
  updateSendState: () => composerPanel.updateSendState(),
  hasConversationStarted: () =>
    hasConversationContent(runtime.messages, $("messages")),
  isWorkMode: () => isWorkMode(),
  isTemporaryChat: () => runtime.temporaryChat,
  moveToWork: (...args) => workOfferPanel.moveToWork(...args),
});
const {
  addCommandResult,
  hideSlashMenu,
  updateSlashMenu,
  applySlashSuggestion,
  handleSlashKeydown,
  runSlashCommand,
  clearPendingSkill,
  updateSkillChip,
} = slashPanel;
const conversationStore = installConversationStore({
  $,
  t,
  showNotice,
  messages: runtime.messages,
  historyKind,
  getConversationId: () => runtime.conversationId,
  setConversationId: (value) => {
    runtime.conversationId = value;
  },
  getConversationGeneration: () => runtime.conversationGeneration,
  setConversationGeneration: (value) => {
    runtime.conversationGeneration = value;
  },
  getConversationCreatedAt: () => runtime.conversationCreatedAt,
  setConversationCreatedAt: (value) => {
    runtime.conversationCreatedAt = value;
  },
  getPersistedMessageCount: () => runtime.persistedMessageCount,
  setPersistedMessageCount: (value) => {
    runtime.persistedMessageCount = value;
  },
  getChatSessionToken: () => runtime.chatSessionToken,
  getConversationTitle: () => runtime.conversationTitle,
  setConversationTitle,
  isTemporaryChat: () => runtime.temporaryChat,
  rememberOpenConversation,
  persistTaskQueue: () => persistTaskQueue(),
  loadHistoryList: (...args) => historyPanel.loadList(...args),
  getCurrentLanguage: () => currentLanguage,
});
const {
  pendingHistoryAppends,
  pendingHistoryDeletions,
  newMessageId,
  queuePendingAppend,
  flushPendingAppends,
  saveConversation,
  appendAssistantToHistory,
  refreshTitleAfterPromptEdit,
} = conversationStore;
const messagePanel = installMessageRendering({
  $,
  t,
  ICONS,
  showNotice,
  openImageEditor: (...args) => attachments.openImageEditor(...args),
  getModelLabel: (id) => settingsPanel.modelLabel(id),
  getConversationId: () => runtime.conversationId,
  getChatSessionToken: () => runtime.chatSessionToken,
  getChatBusy: () => runtime.chatBusy,
  setPendingToolResult: (value) => {
    runtime.pendingToolResult = value;
  },
  setPendingQuestionAnswer: (value) => {
    runtime.pendingQuestionAnswer = value;
  },
  awaitingToolApproval,
  sendChatMessage: (...args) => chatSendPanel.sendChatMessage(...args),
  resizeInput: (...args) => composerPanel.resizeInput(...args),
  updateSendState: () => composerPanel.updateSendState(),
  runNextQueuedTask: (...args) => runNextQueuedTask(...args),
});
const {
  formatUsage,
  stampApprovalDeadline,
  isApprovalExpired,
  scheduleApprovalExpiry,
  addModelDivider,
  refreshModelDividers,
  attachmentKindLabel,
  renderMessageAttachment,
  approveToolRequest,
  renderQuestionCard,
} = messagePanel;
const chatCore = installChatCore({
  $,
  t,
  I18N,
  ICONS,
  showNotice,
  renderMessageAttachment,
  renderQuestionCard,
  renderWorkOfferCard: (...args) => workOfferPanel.renderWorkOfferCard(...args),
  isApprovalExpired,
  scheduleApprovalExpiry,
  approveToolRequest,
  formatUsage,
  userStopDivider: () => chatSendPanel.userStopDivider(),
  addModelDivider,
  getMessages: () => runtime.messages,
  isChatBusy: () => runtime.chatBusy,
  getConversationId: () => runtime.conversationId,
  getConversationTitle: () => runtime.conversationTitle,
  getContext: () => context,
  getPendingHistoryAppends: () => pendingHistoryAppends,
  setPersistedMessageCount: (value) => {
    runtime.persistedMessageCount = value;
  },
  clearFailedSend: () => {
    runtime.failedSend = null;
  },
  updateHistory: (...args) => historyPanel.update(...args),
  refreshTitleAfterPromptEdit: (...args) =>
    refreshTitleAfterPromptEdit(...args),
  sendChatMessage: (...args) => chatSendPanel.sendChatMessage(...args),
});
const {
  renderMessages,
  addMessage,
  addTypingIndicator,
  removeTypingIndicator,
  syncEmptyChatLayout,
} = chatCore;
// The two tabs are exclusive: anything an agent did (chat turn, tool call,
// provider request, scheduled run, Discord reply) belongs to the agent log and
// never appears in the system log.
const logs = installLogs({
  $,
  t,
  escapeHtml,
  confirmDialog,
});
const attachments = installAttachmentHandlers({
  $,
  attachmentKind,
  attachmentKindLabel,
  t,
  clearPendingSkill,
  showNotice,
  getPendingAttachment: () => runtime.pendingAttachment,
  setPendingAttachment: (value) => { runtime.pendingAttachment = value; },
  attachmentMaxBytes: ATTACHMENT_MAX_BYTES,
  attachmentMaxMb: ATTACHMENT_MAX_MB,
});
const { updateAttachmentChip, clearAttachment } = attachments;
const composerPanel = installComposer({
  $,
  t,
  showNotice,
  attachments,
  getPendingAttachment: () => runtime.pendingAttachment,
  getConversationId: () => runtime.conversationId,
  getSessionToken: () => runtime.chatSessionToken,
  getChatBusy: () => runtime.chatBusy,
  isTaskQueueRunning: () => Boolean(taskQueuePanel.running),
  hasRunningTurn: () =>
    Boolean(runningTurnFor(livePanel.workState.turns, runtime.conversationId)),
  awaitingToolApproval,
  getConnectionState: () => runtime.connectionState,
  attachmentProviderUnsupported,
  hideSlashMenu,
  updateSlashMenu,
  handleSlashKeydown,
  applySlashSuggestion,
  clearPendingSkill,
  runSlashCommand,
  addCommandResult,
  sendChatMessage: (...args) => chatSendPanel.sendChatMessage(...args),
  queueChatMessage: (...args) => taskQueuePanel.queueChatMessage(...args),
  requestNotificationPermission: (...args) =>
    livePanel.requestNotificationPermission(...args),
});
const { resizeInput, updateSendState, promptHistory } = composerPanel;
const context = installContext({
  $,
  t,
  showNotice,
  addCommandResult,
  renderMessages,
  updateHistory: (...args) => historyPanel.update(...args),
  getMessages: () => runtime.messages,
  getConversationId: () => runtime.conversationId,
  isTemporaryChat: () => runtime.temporaryChat,
  getChatSessionToken: () => runtime.chatSessionToken,
  getLanguage: () => currentLanguage,
  getConnectionProvider: () => runtime.connectionState.provider,
});
const connectionPanel = installConnection({
  $,
  t,
  runtime,
  isWorkMode,
  getCurrentLanguage: () => currentLanguage,
  updateSendState,
  updateChatModelButton,
  pendingHistoryAppends,
  flushPendingAppends,
});
const {
  updateGeminiToolsVisibility,
  updateConnectionUi,
  setConnectionState,
  refreshConnectionState,
} = connectionPanel;
const navigationPanel = installNavigation({
  $,
  t,
  state,
  messages: runtime.messages,
  isWorkMode,
  getConversationTitle: () => runtime.conversationTitle,
  getTemporaryChat: () => runtime.temporaryChat,
  loadHistoryList: (...args) => historyPanel.loadList(...args),
  updateGeminiToolsVisibility,
  openSettingsView: () => {
    settingsPanel.loadSettings();
    authPanel.loadSessions();
    serverControl.load();
  },
  startConnectorsView: () => {
    connectorsPanel.load();
    connectorsPanel.start();
  },
  stopConnectorsView: () => connectorsPanel.stop(),
  startScheduleView: () => {
    schedules.load();
    schedules.start();
  },
  stopScheduleView: () => schedules.stop(),
  loadEvalView: () => evalPanel.load(),
  loadMemoryView: () => memoryPanel.load(),
  loadUsageView: () => usagePanel.load(),
  startLogsView: () => {
    logs.load();
    logsRefresh.start();
  },
  stopLogsView: () => logsRefresh.stop(),
  updateLogsScrollPosition: () => logs.updateScrollTopVisibility(),
  loadServerStatus: () => serverControl.load(),
  loadUpdatePanel: () => updatePanel.load({ quiet: true }),
  loadVisibleModels: () => settingsPanel.loadVisibleModels(),
  clearPendingSkill,
  hideSlashMenu,
  renderMessages,
  forgetOpenConversation,
  clearConversationTitle: () => {
    runtime.conversationTitle = null;
  },
  setConversationId: (value) => {
    runtime.conversationId = value;
  },
  setConversationCreatedAt: (value) => {
    runtime.conversationCreatedAt = value;
  },
  setConversationHandoffId: (value) => {
    runtime.conversationHandoffId = value;
  },
  setPersistedMessageCount: (value) => {
    runtime.persistedMessageCount = value;
  },
  clearFailedSend: () => {
    runtime.failedSend = null;
  },
  setTemporaryChat: (value) => {
    runtime.temporaryChat = value;
  },
  nextChatSessionToken: () => {
    runtime.chatSessionToken += 1;
  },
  bumpHistoryLoadToken: () => historyPanel.bumpLoadToken(),
  setChatBusy: (value) => {
    runtime.chatBusy = value;
  },
  setChatBusyOwner: (value) => {
    runtime.chatBusyOwner = value;
  },
  resetActiveTurn: () => chatSendPanel.resetActiveTurn(),
  discardTaskQueue: () => taskQueuePanel.discardTaskQueue(),
  removeTypingIndicator,
  updateSendState,
  resetContext: () => context.reset(),
  refreshContext: () => context.refresh(),
});
const {
  activeView,
  updatePageTitle,
  updateModeSwitch,
  applyPageMode,
  updateTemporaryIndicator,
  invalidateChatSession,
  openChatSurface,
  getActiveSettingsSection,
} = navigationPanel;
function attachmentProviderUnsupported(attachment = runtime.pendingAttachment) {
  // An OpenAI-compatible payload only carries images, so a turn holding audio,
  // video or a PDF would be saved and then rejected on every later turn. Text
  // and code files travel as prompt text, and a metadata-only file is only a
  // note, so every provider accepts those.
  if (!attachment?.mime_type) return null;
  const provider = $("provider").value || settingsPanel.currentProvider();
  if (provider === "gemini" || provider === "anthropic") return null;
  if (attachment.metadata_only) return null;
  const kind = attachmentKind(attachment);
  if (kind === "image" || kind === "text" || kind === "code") return null;
  return attachment;
}
const agentProgress = installAgentProgress({ $, t, removeTypingIndicator });

// Stop cancels the running turn without dropping the tasks still waiting.
// For a server-queued task it asks the worker to stop that task only.
$("stop").addEventListener("click", (event) => {
  if (runtime.chatBusy) {
    event.preventDefault();
    cancelActiveTurn();
    return;
  }
  if (taskQueuePanel.running && runtime.conversationId) {
    event.preventDefault();
    void stopRunningQueuedTask("stop");
  }
});
// Another device or a background job can change what a view shows. A visible
// page holds one change stream and refreshes the open view at once; the timed
// refreshes above stay as a fallback for a network that cannot keep a stream.
// Install before the queue so its callbacks always see a ready live panel; the
// queue call itself is deferred until the page is already running.
const livePanel = installLiveUpdates({
  $,
  t,
  createViewRefresh,
  createLiveUpdates,
  activeView,
  messages: runtime.messages,
  context,
  promptHistory,
  renderMessages,
  stampApprovalDeadline,
  runningTurnFor,
  pendingApprovals,
  liveTransition,
  loadTaskQueueForConversation: (...args) =>
    taskQueuePanel.loadTaskQueueForConversation(...args),
  runNextQueuedTask: () => taskQueuePanel.runNextQueuedTask(),
  loadHistoryList: () => historyPanel.loadList(),
  openConversation: (id) => historyPanel.openConversation(id),
  loadAuthSessions: () => authPanel.loadSessions(),
  loadLogs: () => logs.load(),
  isLogsLoaded: () => logs.isLoaded(),
  loadUsage: () => usagePanel.load(),
  loadSchedules: () => schedules.load({ quiet: true }),
  loadConnectors: () => connectorsPanel.refresh(),
  loadMemory: () => memoryPanel.load(),
  getConversationId: () => runtime.conversationId,
  isChatBusy: () => runtime.chatBusy,
  isTemporaryChat: () => runtime.temporaryChat,
  getPersistedMessageCount: () => runtime.persistedMessageCount,
  setPersistedMessageCount: (value) => {
    runtime.persistedMessageCount = value;
  },
});
const { logsRefresh, refreshLiveState } = livePanel;
const taskQueuePanel = installTaskQueue({
  $,
  t,
  showNotice,
  createTaskQueue,
  TASK_QUEUE_LIMIT,
  messages: runtime.messages,
  pendingHistoryAppends,
  historyMessagePayload,
  updateHistory: (...args) => historyPanel.update(...args),
  context,
  renderMessages,
  clearAttachment,
  clearPendingSkill,
  resizeInput,
  updateSendState,
  sendChatMessage: (...args) => chatSendPanel.sendChatMessage(...args),
  renderLiveIndicators: () => livePanel.renderLiveIndicators(),
  awaitingToolApproval,
  runningTurnFor,
  attachments,
  getConversationId: () => runtime.conversationId,
  getPendingAttachment: () => runtime.pendingAttachment,
  getPendingSkill: () => slashPanel.pendingSkill,
  getPersistedMessageCount: () => runtime.persistedMessageCount,
  setPersistedMessageCount: (value) => {
    runtime.persistedMessageCount = value;
  },
  getLiveWorkState: () => livePanel.workState,
  setLiveWorkState: (value) => {
    livePanel.workState = value;
  },
  isPageUnloading: () => runtime.pageUnloading,
  isChatBusy: () => runtime.chatBusy,
  isLiveStateLoaded: () => livePanel.stateLoaded,
});
const {
  loadTaskQueueForConversation,
  persistTaskQueue,
  discardTaskQueue,
  stopRunningQueuedTask,
  toggleTaskQueuePause,
  restoreFailedQueuedTask,
  rollbackQueuedAttempt,
  restoreQueuedFailureAfterSwitch,
  renderTaskQueue,
  resumeQueueAfterTurn,
  runNextQueuedTask,
} = taskQueuePanel;
$("task-queue-pause")?.addEventListener("click", toggleTaskQueuePause);


// Whether the open conversation waits for the user to answer a tool approval.
// The earlier task is not finished until it is approved (or the prompt
// expires), so the queue holds and new messages join it instead of starting a
// turn that runs a later command.
function awaitingToolApproval() {
  return (
    Boolean(pendingApprovalPrompt(runtime.messages)) ||
    pendingApprovals(livePanel.workState.approvals).some(
      (approval) => approval.conversation_id === runtime.conversationId,
    )
  );
}


const chatSendPanel = installChatSend({
  $,
  t,
  showNotice,
  messages: runtime.messages,
  getPendingToolResult: () => runtime.pendingToolResult,
  setPendingToolResult: (value) => {
    runtime.pendingToolResult = value;
  },
  getPendingQuestionAnswer: () => runtime.pendingQuestionAnswer,
  setPendingQuestionAnswer: (value) => {
    runtime.pendingQuestionAnswer = value;
  },
  getPendingAttachment: () => runtime.pendingAttachment,
  setPendingAttachment: (value) => {
    runtime.pendingAttachment = value;
  },
  getPendingSkill: () => slashPanel.pendingSkill,
  setPendingSkill: (value) => slashPanel.setPendingSkill(value),
  getChatSessionToken: () => runtime.chatSessionToken,
  getChatBusy: () => runtime.chatBusy,
  setChatBusy: (value) => {
    runtime.chatBusy = value;
  },
  getChatBusyOwner: () => runtime.chatBusyOwner,
  setChatBusyOwner: (value) => {
    runtime.chatBusyOwner = value;
  },
  nextSendSequence: () => ++runtime.sendSequence,
  getConversationId: () => runtime.conversationId,
  getConversationGeneration: () => runtime.conversationGeneration,
  setConversationGeneration: (value) => {
    runtime.conversationGeneration = value;
  },
  setPersistedMessageCount: (value) => {
    runtime.persistedMessageCount = value;
  },
  isTemporaryChat: () => runtime.temporaryChat,
  isPageUnloading: () => runtime.pageUnloading,
  getFailedSend: () => runtime.failedSend,
  setFailedSend: (value) => {
    runtime.failedSend = value;
  },
  isWorkMode,
  getCurrentLanguage: () => currentLanguage,
  newMessageId,
  stampApprovalDeadline,
  saveConversation,
  appendAssistantToHistory,
  queuePendingAppend,
  attachmentProviderUnsupported,
  context,
  promptHistory,
  renderMessages,
  addMessage,
  addTypingIndicator,
  removeTypingIndicator,
  clearAttachment,
  updateAttachmentChip,
  resizeInput,
  updateSendState,
  updateSkillChip,
  setChatModelFallback,
  rememberRunningTurn,
  forgetRunningTurn,
  savedActiveTurns,
  refreshConnectionState,
  loadHistoryList: (...args) => historyPanel.loadList(...args),
  agentProgress,
  restoreFailedQueuedTask,
  rollbackQueuedAttempt,
  restoreQueuedFailureAfterSwitch,
  resumeQueueAfterTurn,
});
const { sendChatMessage, resumeActiveTurn, cancelActiveTurn } = chatSendPanel;
const schedules = installSchedules({
  $,
  t,
  escapeHtml,
  showNotice,
  activeView,
  createViewRefresh,
  PROVIDER_LABELS_WEB,
  scheduleRetryText,
  schedulesSignature,
  getChatModels: () => settingsPanel.chatModelsAll(),
  getModelOptions: (provider) => settingsPanel.modelOptions(provider),
});
const evalPanel = installEval({
  $,
  t,
  escapeHtml,
  showNotice,
});
const memoryPanel = installMemory({
  $,
  t,
  escapeHtml,
  showNotice,
  getChatModels: () => settingsPanel.chatModelsAll(),
});
$("chat-model-select").addEventListener("change", (event) => {
  settingsPanel.setChatSelected(event.target.value);
  setChatModelFallback("");
  event.target.title = event.target.value
    ? `${t("chat.modelTitle")}: ${event.target.value}`
    : t("chat.modelTitle");
  context.refresh();
});
$("context-meter").addEventListener("click", async () => {
  await context.refresh();
  addCommandResult(context.detailsText());
});
$("memory_provider").addEventListener("change", (event) => {
  void memoryPanel.refreshModelOptions(event.target.value);
});
const authPanel = installAuth({ $, t, showNotice });
const connectorsPanel = installConnectors({ $, t, showNotice, activeView });
const mcpPanel = installMcpServers({
  $,
  t,
  showNotice,
  confirmDialog,
  onSaved: () => settingsPanel.loadSettings(),
});
const usagePanel = installUsage({
  $,
  t,
  showNotice,
  toolLabel,
  formatAgentStepSeconds,
});

const updatePanel = installUpdate({ $, t, showNotice, confirmDialog });
const historyPanel = installHistory({
  $,
  t,
  escapeHtml,
  ICONS,
  showNotice,
  messages: runtime.messages,
  pendingHistoryAppends,
  pendingHistoryDeletions,
  context,
  promptHistory,
  renderMessages,
  refreshLiveState,
  flushPendingAppends,
  forgetOpenConversation,
  rememberOpenConversation,
  savedOpenConversation,
  invalidateChatSession,
  updateTemporaryIndicator,
  setConversationTitle,
  stampApprovalDeadline,
  applyPageMode,
  loadTaskQueueForConversation,
  resumeActiveTurn,
  runNextQueuedTask,
  openChatSurface,
  discardTaskQueue,
  forgetOfferAnswered,
  getConversationId: () => runtime.conversationId,
  setConversationId: (value) => {
    runtime.conversationId = value;
  },
  getConversationHandoffId: () => runtime.conversationHandoffId,
  setConversationHandoffId: (value) => {
    runtime.conversationHandoffId = value;
  },
  setConversationCreatedAt: (value) => {
    runtime.conversationCreatedAt = value;
  },
  setConversationGeneration: (value) => {
    runtime.conversationGeneration = value;
  },
  setPersistedMessageCount: (value) => {
    runtime.persistedMessageCount = value;
  },
  setTemporaryChat: (value) => {
    runtime.temporaryChat = value;
  },
  bumpTaskQueueSyncToken: () => taskQueuePanel.bumpSyncToken(),
});
const {
  loadList: loadHistoryList,
  restoreOpenConversation,
} = historyPanel;
const workOfferPanel = installWorkOffer({
  $,
  t,
  I18N,
  state,
  runtime,
  showNotice,
  workHandoffPayload,
  createWorkOffer,
  forgetOfferAnswered,
  rememberOfferAnswered,
  wasOfferAnswered,
  pendingHistoryAppends,
  flushPendingAppends,
  invalidateChatSession,
  rememberOpenConversation,
  setConversationTitle,
  context,
  applyPageMode,
  updateTemporaryIndicator,
  renderMessages,
  loadHistoryList,
  sendChatMessage,
});
const serverControl = installServer({
  $,
  t,
  showNotice,
  confirmDialog,
  getLanguage: () => currentLanguage,
});
const geminiLive = installGeminiLive({ $, t });
const workspacePanel = installWorkspacePanel({
  $,
  t,
  escapeHtml,
  showNotice,
});
const settingsPanel = installSettings({
  $,
  t,
  escapeHtml,
  PROVIDER_LABELS_WEB,
  showNotice,
  confirmDialog,
  authPanel,
  memoryPanel,
  mcpPanel,
  geminiLive,
  updatePanel,
  context,
  updateGeminiToolsVisibility,
  refreshConnectionState,
  setConnectionState,
  updateChatModelButton,
  refreshModelDividers,
  rebuildChatModelMenu,
  clearPendingSkill,
  updateScheduleProviderOptions: schedules.updateScheduleProviderOptions,
  updateScheduleModelOptions: schedules.updateScheduleModelOptions,
  resolveSettingsProvider,
  resolveSettingsBaseUrl,
  createSelectedModels,
  visibleChatProviders,
  getActiveSettingsSection,
  getAvailableSkills: () => slashPanel.availableSkills,
  setAvailableSkills: (value) => {
    slashPanel.availableSkills = value;
  },
  setDefaultSkills: (value) => {
    slashPanel.setDefaultSkills(value);
  },
  getPendingSkill: () => slashPanel.pendingSkill,
  getConnectionState: () => runtime.connectionState,
  getCurrentScheduleProvider: () => schedules.currentProvider,
});
const startupPanel = installStartup({
  $,
  t,
  getCurrentLanguage: () => currentLanguage,
  setCurrentLanguage,
  updateModeSwitch,
  updatePageTitle,
  updateSendState,
  updateTemporaryIndicator,
  refreshRailTooltip,
  settingsPanel,
  schedules,
  authPanel,
  geminiLive,
  isConnectionKnown: () => runtime.connectionState.known,
  updateConnectionUi,
  refreshConnectionState,
  updateAttachmentChip,
  renderTaskQueue,
  renderMessages,
  syncEmptyChatLayout,
  context,
  historyPanel,
  updatePanel,
  serverControl,
  logs,
  memoryPanel,
  usagePanel,
  loadHistoryList,
  restoreOpenConversation,
  resumeActiveTurn,
  showNotice,
});
startupPanel.start();
}
