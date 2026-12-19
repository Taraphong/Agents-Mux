const PROMPT_HISTORY_LIMIT = 100;

export function createPromptHistory({ getInput, getConversationId, getSessionToken, resizeInput, updateSendState }) {
  const histories = new Map();
  let currentKey = null;
  let offset = 0;
  let draft = "";

  function keyForCurrentChat() {
    const conversationId = getConversationId();
    return conversationId ? `chat:${conversationId}` : `session:${getSessionToken()}`;
  }
  function resetCursor() { offset = 0; draft = ""; }
  function trim(entries) {
    if (entries.length > PROMPT_HISTORY_LIMIT) entries.splice(0, entries.length - PROMPT_HISTORY_LIMIT);
    return entries;
  }
  function entriesForCurrentChat() {
    const key = keyForCurrentChat();
    if (key !== currentKey) {
      currentKey = key;
      resetCursor();
      if (!histories.has(key)) histories.set(key, []);
    }
    return histories.get(key);
  }
  function remember(text) {
    const value = String(text ?? "").trim();
    if (!value) return;
    const entries = entriesForCurrentChat();
    if (entries.at(-1) !== value) entries.push(value);
    trim(entries);
    resetCursor();
  }
  function seed(recordMessages) {
    const entries = trim((Array.isArray(recordMessages) ? recordMessages : [])
      .filter((message) => message.role === "user" && !message.tool_result && !message.hidden)
      .map((message) => String(message.content ?? "").trim()).filter(Boolean));
    currentKey = keyForCurrentChat();
    histories.set(currentKey, entries);
    resetCursor();
  }
  function recall(direction) {
    const input = getInput();
    const entries = entriesForCurrentChat();
    if (!entries.length) return false;
    const value = input.value;
    const caret = input.selectionStart ?? value.length;
    if (offset === 0) {
      if (direction < 0) return false;
      if (value.slice(0, caret).includes("\n")) return false;
      draft = value;
    } else if (direction < 0 && value.slice(input.selectionEnd ?? caret).includes("\n")) return false;
    const next = Math.min(Math.max(offset + direction, 0), entries.length);
    if (next === offset) return false;
    offset = next;
    input.value = next === 0 ? draft : entries[entries.length - next];
    const end = input.value.length;
    input.setSelectionRange(end, end);
    resizeInput();
    updateSendState();
    return true;
  }
  return { remember, seed, recall, reset: resetCursor };
}
