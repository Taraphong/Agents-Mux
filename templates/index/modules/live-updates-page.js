// @ts-nocheck
// Live server stream, cross-tab refresh, work indicators and notifications.
// The reconnect/debounce logic lives in live.js.
export function installLiveUpdates(dependencies) {
  const {
    $,
    t,
    createViewRefresh,
    createLiveUpdates,
    activeView,
    messages,
    context,
    promptHistory,
    renderMessages,
    stampApprovalDeadline,
    runningTurnFor,
    pendingApprovals,
    liveTransition,
    loadTaskQueueForConversation,
    runNextQueuedTask,
    loadHistoryList,
    openConversation,
    loadAuthSessions,
    loadLogs,
    isLogsLoaded,
    loadUsage,
    loadSchedules,
    loadConnectors,
    loadMemory,
    getConversationId,
    isChatBusy,
    isTemporaryChat,
    getPersistedMessageCount,
    setPersistedMessageCount,
  } = dependencies;
let liveWorkState = { turns: [], approvals: [] };
let liveWorkRequest = 0;
// A restored queue waits for the first live read before it starts a task.
let liveStateLoaded = false;
let liveTurnTokens = 0;
// Another device or a background job can change what a view shows. A visible
// page holds one change stream and refreshes the open view at once; the timed
// refreshes above stay as a fallback for a network that cannot keep a stream.
const LIVE_VIEW_LOADERS = {
  usage: () => loadUsage(),
  schedule: () => loadSchedules(),
  connectors: () => loadConnectors(),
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
function renderLiveTokens() {
  const element = $("live-tokens");
  if (!element) return;
  const show = liveTurnTokens > 0 && isChatBusy();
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
  if (getConversationId() !== id || isChatBusy() || isTemporaryChat()) return;
  if (messages.length !== getPersistedMessageCount()) return;
  const recordMessages = Array.isArray(record.messages) ? record.messages : [];
  messages.splice(0, messages.length, ...recordMessages);
  context.compaction =
    record.compaction && typeof record.compaction === "object"
      ? record.compaction
      : null;
  context.compactionCount = Number(record.compaction_count) || 0;
  recordMessages.forEach((message) =>
    stampApprovalDeadline(message, record.server_time),
  );
  setPersistedMessageCount(recordMessages.length);
  promptHistory.seed(recordMessages);
  renderMessages();
  context.refresh();
}

document.addEventListener("visibilitychange", () => {
  const id = getConversationId();
  if (document.hidden || !id) return;
  void loadTaskQueueForConversation(id);
  if (!isChatBusy() && messages.length === getPersistedMessageCount()) {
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
  const conversationId = getConversationId();
  if (everything || topics.includes("history")) loadHistoryList();
  if ((everything || topics.includes("queue")) && conversationId) {
    void loadTaskQueueForConversation(conversationId);
  }
  if (
    (everything || topics.includes("history")) &&
    conversationId &&
    !isChatBusy() &&
    messages.length === getPersistedMessageCount()
  ) {
    void refreshOpenConversationMessages(conversationId);
  }
  if (everything || topics.includes("presence")) loadAuthSessions();
  if (
    (everything || topics.includes("logs")) &&
    activeView() === "logs" &&
    isLogsLoaded()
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
// A tab that is allowed to raise system notifications is the exception: it
// keeps the stream, because a waiting approval or a finished turn is exactly
// what it must announce while hidden.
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
// Named apart from the Gemini Live session state: a second top-level
// `liveState` stops the whole page script with a duplicate declaration.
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
  const turn = runningTurnFor(liveWorkState.turns, getConversationId());
  const turnBanner = $("live-turn-banner");
  if (turnBanner) {
    // Our own turn already shows its waiting state in the transcript.
    turnBanner.hidden = !turn || isChatBusy();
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
  return {
    get workState() {
      return liveWorkState;
    },
    set workState(value) {
      liveWorkState = value;
    },
    get stateLoaded() {
      return liveStateLoaded;
    },
    refreshLiveState,
    renderLiveIndicators,
    hideSettingsBanner,
    requestNotificationPermission,
    resetLiveTokens,
    addLiveTokens,
    logsRefresh,
    liveUpdates,
  };
}
