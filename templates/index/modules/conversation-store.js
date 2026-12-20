// @ts-nocheck
// Conversation persistence: message ids, pending appends, save and title actions.
import {
  createHistoryTitleActions,
  historyMessagePayload,
  normalizeConversationTitle,
} from "./history.js?v=2";

export function installConversationStore(dependencies) {
  const {
    $,
    t,
    showNotice,
    messages,
    historyKind,
    getConversationId,
    setConversationId,
    getConversationGeneration,
    setConversationGeneration,
    getConversationCreatedAt,
    setConversationCreatedAt,
    getPersistedMessageCount,
    setPersistedMessageCount,
    getChatSessionToken,
    getConversationTitle,
    setConversationTitle,
    isTemporaryChat,
    rememberOpenConversation,
    persistTaskQueue,
    loadHistoryList,
    getCurrentLanguage,
  } = dependencies;
const pendingHistoryAppends = new Map();
const pendingHistoryDeletions = new Set();
let pendingAppendFlush = null;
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
    (getConversationId() === id ? getConversationGeneration() : null);
  pendingHistoryAppends.set(id, {
    generation: targetGeneration,
    messages: queued,
  });
  if (getConversationId() === id) showNotice(t("chat.saveWarning"), true);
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
  language: () => getCurrentLanguage(),
  conversationId: () => getConversationId(),
  conversationTitle: () => getConversationTitle(),
  setConversationTitle,
  loadHistoryList: (...args) => loadHistoryList(...args),
});
async function saveConversation(sessionToken = null, { skipTitle = false } = {}) {
  if (!messages.length) return null;
  if (isTemporaryChat()) {
    // No record to write: a truthy stand-in lets the turn continue, and its
    // missing id makes the append paths skip the API.
    return {};
  }
  const targetConversationId = getConversationId();
  const isCurrent = () =>
    sessionToken === null || sessionToken === getChatSessionToken();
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
    normalizeConversationTitle(getConversationTitle()) ===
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
          generation: getConversationGeneration(),
        }),
      });
      if (!response.ok) throw new Error(t("chat.saveWarning"));
      const saved = await response.json();
      if (isCurrent()) {
        setConversationTitle(title);
        setConversationId(saved.id);
        setConversationCreatedAt(saved.created_at);
        setConversationGeneration(
          saved.generation || getConversationGeneration(),
        );
        setPersistedMessageCount(snapshot.length);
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
  const pending = messages.slice(getPersistedMessageCount());
  if (!pending.length) {
    return {
      id: targetConversationId,
      created_at: getConversationCreatedAt(),
      title: getConversationTitle(),
    };
  }
  const result = await appendMessagesToHistory(
    targetConversationId,
    pending,
    getConversationGeneration(),
  );
  if (!result.ok) return null;
  if (isCurrent()) {
    setConversationCreatedAt(
      result.record?.created_at || getConversationCreatedAt(),
    );
    setConversationGeneration(
      result.record?.generation || getConversationGeneration(),
    );
    setPersistedMessageCount(
      Math.min(
        getPersistedMessageCount() + pending.length,
        messages.length,
      ),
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
  return {
    get pendingHistoryAppends() {
      return pendingHistoryAppends;
    },
    get pendingHistoryDeletions() {
      return pendingHistoryDeletions;
    },
    newMessageId,
    appendMessagesToHistory,
    queuePendingAppend,
    flushPendingAppends,
    saveConversation,
    appendAssistantToHistory,
    requestGeneratedTitle,
    applyGeneratedTitle,
    refreshTitleAfterPromptEdit,
  };
}
