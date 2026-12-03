export function normalizeConversationTitle(title) {
  return (String(title || "").replace(/\s+/g, " ").trim().slice(0, 80) || null);
}

export function historyMessagePayload(message = {}) {
  let payload = message;
  if (payload?.attachment?.data) {
    const { data: _data, ...meta } = payload.attachment;
    payload = { ...payload, attachment: meta };
  }
  if (!payload || !("approval_deadline" in payload)) return payload;
  const { approval_deadline: _deadline, ...rest } = payload;
  return rest;
}

/** Build title operations with page state supplied by the entry module. */
export function createHistoryTitleActions({
  fetcher, model, language, conversationId, conversationTitle,
  setConversationTitle, loadHistoryList,
}) {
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
  function refreshTitleAfterPromptEdit(id, prompt, previousTitle) {
    if (!id || !prompt) return null;
    const title = requestGeneratedTitle(prompt).then((generated) => generated || prompt);
    return applyGeneratedTitle(title, id, previousTitle);
  }
  return { requestGeneratedTitle, applyGeneratedTitle, refreshTitleAfterPromptEdit };
}
