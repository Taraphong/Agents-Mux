import { HISTORY_SEEN_KEY, markSeen, parseSeen, seedSeen, unreadIds } from "./history-seen.js";

/**
 * Tell whether a stored user turn was written by the page, not by the user.
 * Older records predate the hidden marker, so the exact page texts are matched.
 * @param {unknown} content
 * @param {Record<string, Record<string, string>>} translations
 * @returns {boolean}
 */
export function isAutomaticUserPrompt(content, translations) {
  const text = String(content ?? "").trim();
  if (!text) return false;
  return Object.values(translations || {}).some((language) =>
    ["chat.handoffContinue", "chat.workOfferContinue"].some(
      (key) =>
        typeof language?.[key] === "string" && language[key].trim() === text,
    ),
  );
}

/**
 * Tell whether the end of the transcript already holds this answer.
 *
 * A turn that was sent before the user browsed away can finish after the
 * reopened page attached to the same turn and saved the answer. That late copy
 * must not add or save the answer a second time.
 * @param {Record<string, any>[]} messages
 * @param {unknown} answer
 * @returns {boolean}
 */
export function isSavedAnswer(messages, answer) {
  const list = messages || [];
  const last = list[list.length - 1];
  return Boolean(last) && last.role === "assistant" && last.content === answer;
}

/** @param {string|null|undefined} title */
export function normalizeConversationTitle(title) {
  return (String(title || "").replace(/\s+/g, " ").trim().slice(0, 80) || null);
}

/**
 * Keep the attachment bytes so reopening a conversation can render the
 * original file instead of falling back to its reduced thumbnail.
 * @param {Record<string, any>} [message] @returns {Record<string, any>}
 */
export function historyMessagePayload(message = {}) {
  let payload = message;
  const attachment = payload?.attachment;
  const mimeType = String(attachment?.mime_type || "").toLowerCase();
  const isImage =
    mimeType.startsWith("image/") ||
    /\.(?:avif|bmp|gif|heic|jpe?g|png|svg|webp)$/i.test(
      String(attachment?.name || ""),
    );
  if (attachment?.data && !isImage) {
    const { data: _data, ...meta } = attachment;
    payload = { ...payload, attachment: meta };
  }
  if (!payload || !("approval_deadline" in payload)) return payload;
  const { approval_deadline: _deadline, ...rest } = payload;
  return rest;
}

/**
 * Build the record that carries a chat transcript into work mode.
 * The payload is a new agent conversation, so the original chat record keeps
 * its own kind and history; the messages are copied through the same durable
 * payload filter a normal save uses.
 * The source chat is named so the server can mark it as moved: that mark is
 * what stops a second device from carrying the same chat again.
 * @param {{title?: string|null, messages?: Record<string, any>[], sourceId?: string|null}} [conversation]
 * @returns {{kind: "agent", title: string|null, messages: Record<string, any>[], source_id?: string}}
 */
export function workHandoffPayload({ title = null, messages = [], sourceId = null } = {}) {
  /** @type {{kind: "agent", title: string|null, messages: Record<string, any>[], source_id?: string}} */
  const payload = {
    kind: "agent",
    title: normalizeConversationTitle(title),
    messages: (Array.isArray(messages) ? messages : []).map(historyMessagePayload),
    ...(typeof sourceId === "string" && sourceId ? { source_id: sourceId } : {}),
  };
  return payload;
}

/** Build title operations with page state supplied by the entry module. */
/**
 * @param {{fetcher: (url: string, options: RequestInit) => Promise<Response>,
 *   model: () => string, language: () => string,
 *   conversationId: () => string|null, conversationTitle: () => string|null,
 *   setConversationTitle: (title: string) => void,
 *   loadHistoryList: () => Promise<unknown>}} dependencies
 */
export function createHistoryTitleActions({
  fetcher, model, language, conversationId, conversationTitle,
  setConversationTitle, loadHistoryList,
}) {
  /** @param {string} question @returns {Promise<string|null>} */
  async function requestGeneratedTitle(question) {
    try {
      const response = await fetcher("/api/history/title", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, model: model(), lang: language() }),
      });
      if (!response.ok) return null;
      const data = await response.json();
      return typeof data.title === "string" && data.title.trim() ? data.title.trim() : null;
    } catch (error) { return null; }
  }
  /** @param {Promise<string|null>} promise @param {string} id @param {string|null} fallbackTitle */
  async function applyGeneratedTitle(promise, id, fallbackTitle) {
    const generated = await promise;
    if (!generated || conversationId() !== id || conversationTitle() !== normalizeConversationTitle(fallbackTitle)) return;
    try {
      const response = await fetcher(`/api/history/${encodeURIComponent(id)}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: generated, lang: language() }),
      });
      if (!response.ok) return;
    } catch (error) { return; }
    if (conversationId() !== id) return;
    setConversationTitle(generated);
    await loadHistoryList();
  }
  /** @param {string|null} id @param {string} prompt @param {string|null} previousTitle */
  function refreshTitleAfterPromptEdit(id, prompt, previousTitle) {
    if (!id || !prompt) return null;
    const title = requestGeneratedTitle(prompt).then((generated) => generated || prompt);
    return applyGeneratedTitle(title, id, previousTitle);
  }
  return { requestGeneratedTitle, applyGeneratedTitle, refreshTitleAfterPromptEdit };
}

/**
 * Sidebar history: listing, opening, renaming, pinning, locking and deleting.
 * @param {any} dependencies
 */
export function installHistory(dependencies) {
  const {
    $,
    t,
    escapeHtml,
    ICONS,
    showNotice,
    messages,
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
    getConversationId,
    setConversationId,
    getConversationHandoffId,
    setConversationHandoffId,
    setConversationCreatedAt,
    setConversationGeneration,
    setPersistedMessageCount,
    setTemporaryChat,
    bumpTaskQueueSyncToken,
  } = dependencies;
  let historyLoadToken = 0;
  /** @type {any[]} */
  let currentHistoryItems = [];
const HISTORY_ITEM_ICON =
  '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" /></svg>';
// Pinned conversations carry a red pushpin, so the state still reads in the
// icon-only rail where the "Pinned" heading is hidden.
const HISTORY_PIN_ICON =
  '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M16 9V4h1c.55 0 1-.45 1-1s-.45-1-1-1H7c-.55 0-1 .45-1 1s.45 1 1 1h1v5c0 1.66-1.34 3-3 3v2h5.97v7l1 1 1-1v-7H19v-2c-1.66 0-3-1.34-3-3z" /></svg>';
/**
 * @param {any[]} items
 * @param {Set<string>} [unread]
 */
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
        item.id === getConversationId() ? "active" : "",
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
      return `<div class="${classes}" data-history-row="${escapeHtml(item.id)}"><button class="history-item" data-history-id="${escapeHtml(item.id)}" title="${title}" aria-label="${ariaLabel}"><span class="history-icon">${HISTORY_ITEM_ICON}</span><span class="history-label">${unreadDot}${pin}${lockedBadge}${title}</span></button><div class="history-actions"><button class="history-action" data-history-action="rename" data-history-id="${escapeHtml(item.id)}" title="${renameLabel}" aria-label="${renameLabel}">${ICONS.edit}</button><button class="history-action" data-history-action="${item.pinned ? "unpin" : "pin"}" data-history-id="${escapeHtml(item.id)}" title="${pinLabel}" aria-label="${pinLabel}">${item.pinned ? ICONS.pinFilled : ICONS.pin}</button><button class="history-action" data-history-action="${item.locked ? "unlock" : "lock"}" data-history-id="${escapeHtml(item.id)}" title="${lockLabel}" aria-label="${lockLabel}">${item.locked ? ICONS.unlock : ICONS.lock}</button><button class="history-action" data-history-action="delete" data-history-id="${escapeHtml(item.id)}" title="${deleteLabel}" aria-label="${deleteLabel}" aria-keyshortcuts="Shift+Delete">${ICONS.trash}</button></div></div>`;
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
/** @param {any} next */
function rememberHistorySeen(next) {
  historySeen = next;
  try {
    localStorage.setItem(HISTORY_SEEN_KEY, JSON.stringify(next));
  } catch (error) {
    // Storage blocked: the dots still work for this page.
  }
}
/** @param {any[]} items */
function renderHistoryList(items) {
  currentHistoryItems = items;
  const seeded = seedSeen(historySeen, items);
  if (seeded !== historySeen) rememberHistorySeen(seeded);
  // The open conversation counts as read up to its current version.
  const activeItem = items.find((item) => item.id === getConversationId());
  if (activeItem) {
    const marked = markSeen(historySeen, activeItem.id, activeItem.updated_at);
    if (marked !== historySeen) rememberHistorySeen(marked);
  }
  const unread = unreadIds(historySeen, items, getConversationId());
  const pinned = items.filter((item) => item.pinned);
  /** @type {Record<string, any[]>} */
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
  // answer may replace the sidebar. The sidebar lists every conversation
  // together; each record keeps the mode it was created in.
  const request = ++historyListRequest;
  try {
    const response = await fetch("/api/history");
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
/** @param {string} workId */
async function handoffWorkExists(workId) {
  try {
    const response = await fetch(`/api/history/${encodeURIComponent(workId)}`);
    return response.ok;
  } catch (error) {
    return true;
  }
}
/** @param {string} id */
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
  setTemporaryChat(false);
  updateTemporaryIndicator();
  setConversationId(record.id);
  setConversationCreatedAt(record.created_at);
  setConversationGeneration(record.generation || record.created_at);
  setConversationHandoffId(existingHandoff ? handoffWorkId : "");
  if (handoffWorkId && !getConversationHandoffId()) {
    forgetOfferAnswered(localStorage, record.id);
  }
  /** @type {any[]} */
  const recordMessages = Array.isArray(record.messages)
    ? record.messages
    : [];
  setConversationTitle(
    record.title ||
      recordMessages.find((message) => message.role === "user")?.content,
  );
  messages.splice(0, messages.length, ...recordMessages);
  // A stored briefing belongs to the conversation, not to this browser: opening
  // the chat elsewhere must send the same compressed context.
  context.compaction =
    record.compaction && typeof record.compaction === "object"
      ? record.compaction
      : null;
  context.compactionCount = Number(record.compaction_count) || 0;
  // Deadlines are rebuilt from the server clock that came with this record, so
  // a browser clock that is off cannot hide an approval the server accepts.
  recordMessages.forEach((message) =>
    stampApprovalDeadline(message, record.server_time),
  );
  setPersistedMessageCount(recordMessages.length);
  promptHistory.seed(recordMessages);
  /** @type {any[]} */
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
  // A stored conversation carries the mode it was created in.
  applyPageMode(record.kind === "agent" ? "agent" : "chat", {
    reloadHistory: false,
  });
  renderMessages();
  context.refresh();
  // Re-render the list so the opened conversation is marked active.
  rememberOpenConversation(getConversationId());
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
  void resumeActiveTurn().catch(showResumeError);
  runNextQueuedTask();
  return true;
}
/** @param {any} error */
function showResumeError(error) {
  showNotice(error.message || t("chat.error"), true);
}
async function restoreOpenConversation() {
  // A reload starts with a fresh chat, so the last open record is reopened
  // instead: an agent turn and its stored approval stay on screen.
  const id = savedOpenConversation();
  if (!id) return;
  await openConversation(id);
}
/**
 * @param {string} id
 * @param {any} body
 */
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
/** @param {string} id */
async function deleteHistory(id) {
  const response = await fetch(`/api/history/${id}`, {
    method: "DELETE",
  });
  const data = await response.json();
  if (!response.ok)
    throw new Error(data.error || t("history.deleteFailed"));
  pendingHistoryAppends.delete(id);
  // The server delete clears the conversation queue too.
  if (id === getConversationId()) {
    bumpTaskQueueSyncToken();
    discardTaskQueue();
    invalidateChatSession();
    forgetOpenConversation();
    setConversationId(null);
    setConversationCreatedAt(null);
    setConversationGeneration(null);
    setConversationHandoffId("");
    setPersistedMessageCount(0);
    context.reset();
    messages.splice(0, messages.length);
    // The deleted conversation must not keep naming the page header.
    setConversationTitle(null);
    renderMessages();
    context.refresh();
  }
  await loadHistoryList();
  await refreshLiveState();
}
/** @param {string} id */
async function deleteHistoryImmediately(id) {
  // A deletion already in progress for this ID must not start another request,
  // whether it came from Shift-click or Shift+Delete on the keyboard.
  if (pendingHistoryDeletions.has(id)) return;
  pendingHistoryDeletions.add(id);
  try {
    await deleteHistory(id);
  } catch (error) {
    openHistoryModal("error", id);
    $("history-modal-title").textContent = t("history.actionFailed");
    $("history-modal-text").textContent = error.message;
    $("history-modal-input").style.display = "none";
    $("history-modal-confirm").style.display = "none";
  } finally {
    // Release the ID so a failed deletion stays retryable.
    pendingHistoryDeletions.delete(id);
  }
}
/** @type {string|null} */
let historyModalAction = null;
/** @type {any} */
let historyModalTrigger = null;
/** @type {string|null} */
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
/**
 * @param {string} action
 * @param {string} id
 * @param {string} [title]
 */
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
/** @param {any} event */
function closeHistoryModalOnBackdrop(event) {
  if (event.target === $("history-modal")) closeHistoryModal();
}
$("history-modal").addEventListener("click", closeHistoryModalOnBackdrop);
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
/** @param {any} event */
async function handleHistoryListClick(event) {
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
    } else if (action.dataset.historyAction === "delete") {
      if (event.shiftKey) {
        event.preventDefault();
        void deleteHistoryImmediately(id);
      } else {
        openHistoryModal("delete", id);
      }
    } else {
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
}
$("history-list").addEventListener("click", handleHistoryListClick);
/** @param {any} event */
function handleHistoryListKeydown(event) {
  // Shift+Delete on a focused history row removes it without the dialog.
  if (
    !event.shiftKey ||
    (event.key !== "Delete" && event.key !== "Backspace")
  ) {
    return;
  }
  const row = event.target.closest?.("[data-history-row]");
  if (!row) return;
  event.preventDefault();
  void deleteHistoryImmediately(row.dataset.historyRow);
}
$("history-list").addEventListener("keydown", handleHistoryListKeydown);
  return {
    loadList: loadHistoryList,
    openConversation,
    restoreOpenConversation,
    update: updateHistory,
    delete: deleteHistory,
    render() {
      renderHistoryList(currentHistoryItems);
    },
    refreshModalText: refreshHistoryModalText,
    get modalAction() {
      return historyModalAction;
    },
    bumpLoadToken() {
      historyLoadToken += 1;
    },
  };
}
