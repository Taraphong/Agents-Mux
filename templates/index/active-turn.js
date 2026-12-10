// A turn keeps running on the server after the page that started it goes away.
// The page stores which turn it is waiting for, so a reload can show the waiting
// state and collect the answer instead of losing it. These helpers are pure data
// operations so the storage rules are testable without a DOM.
export const ACTIVE_TURN_TTL_MS = 60 * 60 * 1000;

/**
 * @typedef {Object} ActiveTurn
 * @property {string} turn_id
 * @property {string|null} conversation_id
 * @property {"chat"|"agent"} kind
 * @property {number} started_at
 */

/**
 * Keep only the fields a resume needs, and drop an entry too old to matter.
 * @param {unknown} entry
 * @param {number} [now]
 * @returns {ActiveTurn|null}
 */
function cleanTurn(entry, now = Date.now()) {
  if (!entry || typeof entry !== "object") return null;
  const turnId =
    typeof entry.turn_id === "string" ? entry.turn_id.trim() : "";
  if (!turnId) return null;
  const startedAt = Number(entry.started_at);
  if (!Number.isFinite(startedAt) || now - startedAt > ACTIVE_TURN_TTL_MS) {
    return null;
  }
  return {
    turn_id: turnId,
    conversation_id:
      typeof entry.conversation_id === "string" && entry.conversation_id
        ? entry.conversation_id
        : null,
    kind: entry.kind === "agent" ? "agent" : "chat",
    started_at: startedAt,
  };
}

/**
 * @param {unknown} value
 * @param {number} [now]
 * @returns {ActiveTurn[]}
 */
export function normalizeActiveTurns(value, now = Date.now()) {
  const entries = [];
  const seen = new Set();
  for (const item of Array.isArray(value) ? value : []) {
    const cleaned = cleanTurn(item, now);
    if (!cleaned || seen.has(cleaned.turn_id)) continue;
    seen.add(cleaned.turn_id);
    entries.push(cleaned);
  }
  return entries;
}

/**
 * Add or replace one turn in the stored list.
 * @param {unknown} entries
 * @param {Record<string, unknown>} entry
 * @param {number} [now]
 * @returns {ActiveTurn[]}
 */
export function rememberActiveTurn(entries, entry, now = Date.now()) {
  const cleaned = cleanTurn(entry, now);
  const kept = normalizeActiveTurns(entries, now).filter(
    (item) => item.turn_id !== cleaned?.turn_id,
  );
  if (cleaned) kept.push(cleaned);
  return kept;
}

/**
 * @param {unknown} entries
 * @param {string} turnId
 * @param {number} [now]
 * @returns {ActiveTurn[]}
 */
export function forgetActiveTurn(entries, turnId, now = Date.now()) {
  return normalizeActiveTurns(entries, now).filter(
    (item) => item.turn_id !== turnId,
  );
}

/**
 * The newest turn that belongs to the conversation now on screen.
 * @param {unknown} entries
 * @param {string|null} conversationId
 * @param {number} [now]
 * @returns {ActiveTurn|null}
 */
export function resumeCandidate(entries, conversationId, now = Date.now()) {
  if (!conversationId) return null;
  const candidates = normalizeActiveTurns(entries, now)
    .filter((item) => item.conversation_id === conversationId)
    .sort((a, b) => a.started_at - b.started_at);
  return candidates[candidates.length - 1] || null;
}

/**
 * The turn an opened conversation must attach to, if any.
 *
 * Opening a conversation from the history keeps the turn running on the server,
 * exactly like a reload does, so the page has to attach to it again. A page
 * that already owns a turn (busy) must not start a second reader.
 * @param {{entries: unknown, conversationId: string|null, busy?: boolean, now?: number}} input
 * @returns {ActiveTurn|null}
 */
export function openTurnCandidate({
  entries,
  conversationId,
  busy = false,
  now = Date.now(),
}) {
  if (busy) return null;
  return resumeCandidate(entries, conversationId, now);
}
