// Work that another device started, and the tool approvals that wait for an
// answer, arrive as small data objects. These helpers stay pure so the rules
// are testable without a DOM or a server.
//
// The server sends `expires_at` in seconds; a browser clock that is off only
// decides whether an old approval is still offered, so the page uses its own
// clock and the server prunes the list it sends.

/**
 * Drop approvals whose token has already expired.
 * @param {unknown} items
 * @param {number} [now]
 * @returns {Array<{conversation_id: string, title?: string, tool?: string, expires_at?: number}>}
 */
export function pendingApprovals(items, now = Date.now()) {
  const list = Array.isArray(items) ? items : [];
  return list.filter((item) => {
    if (!item || typeof item !== "object") return false;
    const id = item.conversation_id;
    if (typeof id !== "string" || !id) return false;
    const expiresAt = Number(item.expires_at) * 1000;
    return !Number.isFinite(expiresAt) || expiresAt > now;
  });
}

/**
 * The newest tool approval prompt in the transcript that still waits for an
 * answer, or null when none is left. The local prompt time lets the page tell
 * a fresh prompt apart from one a later live read already saw answered on
 * another device.
 * @param {unknown} messages
 * @param {number} [now]
 * @returns {{approvalId: string, promptedAt: number}|null}
 */
export function pendingApprovalPrompt(messages, now = Date.now()) {
  const list = Array.isArray(messages) ? messages : [];
  for (let index = list.length - 1; index >= 0; index -= 1) {
    const message = list[index];
    if (!message || typeof message !== "object") continue;
    if (!message.tool_request || !message.approval_id) continue;
    const deadline = Number(message.approval_deadline || 0);
    if (deadline > 0 && deadline <= now) continue;
    return {
      approvalId: String(message.approval_id),
      promptedAt: Number(message.approval_prompt_at || 0),
    };
  }
  return null;
}

/**
 * The running turn for one conversation, or null when nobody works in it.
 * @param {unknown} turns
 * @param {string|null|undefined} conversationId
 * @returns {{conversation_id: string, kind?: string, started_at?: number}|null}
 */
export function runningTurnFor(turns, conversationId) {
  if (!conversationId) return null;
  const list = Array.isArray(turns) ? turns : [];
  return (
    list.find(
      (turn) =>
        turn && typeof turn === "object" && turn.conversation_id === conversationId,
    ) || null
  );
}

/**
 * What changed between two live states, so the page can tell the user about a
 * finished turn or a new approval only once.
 * @param {{turns?: unknown, approvals?: unknown}} before
 * @param {{turns?: unknown, approvals?: unknown}} after
 * @returns {{finished: string[], approvals: number}}
 */
export function liveTransition(before, after) {
  /** @param {unknown} value */
  const turnIds = (value) =>
    new Set(
      (Array.isArray(value) ? value : [])
        .map((turn) => (turn && typeof turn === "object" ? turn.conversation_id : ""))
        .filter(Boolean),
    );
  /** @param {unknown} value */
  const approvalKeys = (value) =>
    new Set(
      (Array.isArray(value) ? value : [])
        .map((item) =>
          item && typeof item === "object"
            ? `${item.conversation_id}:${item.tool || ""}`
            : "",
        )
        .filter(Boolean),
    );
  const beforeTurns = turnIds(before?.turns);
  const afterApprovals = approvalKeys(after?.approvals);
  const beforeApprovals = approvalKeys(before?.approvals);
  let added = 0;
  for (const key of afterApprovals) {
    if (!beforeApprovals.has(key)) added += 1;
  }
  return {
    finished: [...turnIds(after?.turns)].length
      ? [...beforeTurns].filter((id) => !turnIds(after?.turns).has(id))
      : [...beforeTurns],
    approvals: added,
  };
}
