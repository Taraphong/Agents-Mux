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

/** @param {Record<string, any>} [message] @returns {Record<string, any>} */
export function historyMessagePayload(message = {}) {
  let payload = message;
  if (payload?.attachment?.data) {
    const { data: _data, ...meta } = payload.attachment;
    payload = { ...payload, attachment: meta };
  }
  if (!payload || !("approval_deadline" in payload || "approval_prompt_at" in payload))
    return payload;
  // The deadline and prompt time are local readings of the server record; a
  // reload rebuilds both from the server clock it sends with the record.
  const {
    approval_deadline: _deadline,
    approval_prompt_at: _promptedAt,
    ...rest
  } = payload;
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
