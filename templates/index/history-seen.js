// The browser remembers which conversation it has read, and up to which
// version, so the history list can mark a conversation that changed on another
// device. The stored shape is `{ready, items: {conversationId: updated_at}}`.
export const HISTORY_SEEN_KEY = "ai-web-history-seen";

/**
 * @typedef {{ready: boolean, items: Record<string, string>}} SeenState
 */

/** @returns {SeenState} */
export function emptySeen() {
  return { ready: false, items: {} };
}

/**
 * Read the stored value; a damaged value starts over without an error.
 * @param {unknown} raw
 * @returns {SeenState}
 */
export function parseSeen(raw) {
  /** @type {unknown} */
  let value = raw;
  if (typeof raw === "string") {
    try {
      value = JSON.parse(raw);
    } catch (error) {
      return emptySeen();
    }
  }
  if (!value || typeof value !== "object") return emptySeen();
  const record = /** @type {{ready?: unknown, items?: unknown}} */ (value);
  /** @type {Record<string, string>} */
  const items = {};
  const stored = record.items;
  if (stored && typeof stored === "object") {
    for (const [id, stamp] of Object.entries(stored)) {
      if (typeof id === "string" && id && typeof stamp === "string") {
        items[id] = stamp;
      }
    }
  }
  return { ready: record.ready === true, items };
}

/**
 * On the first list load, every conversation that already exists counts as
 * read. Without this the first visit would mark the whole list unread.
 * @param {SeenState} state
 * @param {unknown} items
 * @returns {SeenState}
 */
export function seedSeen(state, items) {
  if (state.ready) return state;
  // An empty list is not a baseline: waiting for the first real list keeps a
  // conversation that appears later from being marked unread.
  if (!Array.isArray(items) || !items.length) return state;
  /** @type {Record<string, string>} */
  const next = { ...state.items };
  for (const item of Array.isArray(items) ? items : []) {
    if (item && typeof item === "object" && "id" in item) {
      const id = item.id;
      const stamp = "updated_at" in item ? item.updated_at : "";
      if (typeof id === "string" && id && !(id in next)) {
        next[id] = String(stamp || "");
      }
    }
  }
  return { ready: true, items: next };
}

/**
 * The conversations that changed since they were last read, except the open one.
 * @param {SeenState} state
 * @param {unknown} items
 * @param {string|null|undefined} activeId
 * @returns {Set<string>}
 */
export function unreadIds(state, items, activeId) {
  /** @type {Set<string>} */
  const result = new Set();
  if (!state.ready) return result;
  for (const item of Array.isArray(items) ? items : []) {
    if (!item || typeof item !== "object" || !("id" in item)) continue;
    const id = item.id;
    const stamp = "updated_at" in item ? String(item.updated_at || "") : "";
    if (typeof id !== "string" || !id) continue;
    if (id === activeId) continue;
    const seen = state.items[id];
    if (seen === undefined || stamp > seen) {
      result.add(id);
    }
  }
  return result;
}

/**
 * Mark one conversation as read up to its current version. Returns the same
 * object when nothing changed, so the caller can skip a save.
 * @param {SeenState} state
 * @param {string|null|undefined} id
 * @param {string|null|undefined} updatedAt
 * @returns {SeenState}
 */
export function markSeen(state, id, updatedAt) {
  if (!id) return state;
  const stamp = String(updatedAt || "");
  if (state.items[id] === stamp) return state;
  return { ready: state.ready, items: { ...state.items, [id]: stamp } };
}
