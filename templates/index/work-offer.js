// The work question asks whether to carry a chat into work mode. Its lifecycle
// (how long it stays open, which answer closes it, and the move it triggers) is
// kept free of the DOM so it can be tested without a page; index.js draws the
// card and supplies the callbacks.
export const WORK_OFFER_SECONDS = 30;
// The answer to the offer must outlive one render: the saved message carries
// only the deadline, so opening the chat again used to ask a second time and a
// second accept carried the same chat into work mode twice. The answer is kept
// per chat conversation in this browser for the life of the offer.
export const WORK_OFFER_ANSWERED_STORAGE_KEY = "ai-control-center-answered-work-offers";
export const WORK_OFFER_ANSWERED_TTL_MS = 5 * 60 * 1000;
const WORK_OFFER_ANSWERED_LIMIT = 50;

/**
 * Read the stored answers, dropping entries that expired or lost their shape.
 * @param {Storage} storage
 * @param {number} [now]
 * @returns {Record<string, {work_id: string, at: number}>}
 */
function readAnsweredOffers(storage, now = Date.now()) {
  const kept = {};
  try {
    const raw = JSON.parse(storage.getItem(WORK_OFFER_ANSWERED_STORAGE_KEY) || "{}");
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return kept;
    for (const [conversationId, item] of Object.entries(raw)) {
      const at = Number(item?.at);
      if (!conversationId || !Number.isFinite(at) || now - at > WORK_OFFER_ANSWERED_TTL_MS) continue;
      kept[conversationId] = {
        work_id: typeof item.work_id === "string" ? item.work_id : "",
        at,
      };
    }
  } catch (error) {
    return {};
  }
  return kept;
}

/**
 * @param {Storage} storage
 * @param {string|null} conversationId
 * @param {number} [now]
 * @returns {boolean}
 */
export function wasOfferAnswered(storage, conversationId, now = Date.now()) {
  if (!conversationId) return false;
  return Boolean(readAnsweredOffers(storage, now)[conversationId]);
}

/**
 * @param {Storage} storage
 * @param {string|null} conversationId
 * @param {number} [now]
 * @returns {boolean}
 */
export function wasChatHandedOff(storage, conversationId, now = Date.now()) {
  if (!conversationId) return false;
  return Boolean(readAnsweredOffers(storage, now)[conversationId]?.work_id);
}

/**
 * Write the answers back, keeping only the newest few.
 * @param {Storage} storage
 * @param {Record<string, {work_id: string, at: number}>} kept
 */
function writeAnsweredOffers(storage, kept) {
  const newest = Object.keys(kept)
    .sort((a, b) => kept[b].at - kept[a].at)
    .slice(0, WORK_OFFER_ANSWERED_LIMIT);
  const next = {};
  newest.forEach((id) => {
    next[id] = kept[id];
  });
  try {
    storage.setItem(WORK_OFFER_ANSWERED_STORAGE_KEY, JSON.stringify(next));
  } catch (error) {
    /* Private mode can refuse storage; this page still hides the card. */
  }
}

/**
 * Remember that the offer was answered, with the work record it moved to.
 * @param {Storage} storage
 * @param {string|null} conversationId
 * @param {string} [workId]
 * @param {number} [now]
 */
export function rememberOfferAnswered(
  storage,
  conversationId,
  workId = "",
  now = Date.now(),
) {
  if (!conversationId) return;
  const kept = readAnsweredOffers(storage, now);
  kept[conversationId] = { work_id: String(workId || ""), at: now };
  writeAnsweredOffers(storage, kept);
}

/**
 * Drop the answer again. A move to work mode that failed did not answer the
 * question, so the user has to be able to accept once more.
 * @param {Storage} storage
 * @param {string|null} conversationId
 * @param {number} [now]
 */
export function forgetOfferAnswered(storage, conversationId, now = Date.now()) {
  if (!conversationId) return;
  const kept = readAnsweredOffers(storage, now);
  if (!kept[conversationId]) return;
  delete kept[conversationId];
  writeAnsweredOffers(storage, kept);
}

/**
 * @typedef {Object} WorkOfferOptions
 * @property {number} [seconds]
 * @property {() => number} [now]
 * @property {(fn: () => void, ms: number) => number} [schedule]
 * @property {(id: number) => void} [cancel]
 * @property {() => void} [onAccept]
 * @property {() => void} [onDecline]
 * @property {() => void} [onExpire]
 * @property {(seconds: number) => void} [onTick]
 */

/**
 * @param {WorkOfferOptions} [options]
 */
export function createWorkOffer({
  seconds = WORK_OFFER_SECONDS,
  now = () => Date.now(),
  schedule = (fn, ms) => setInterval(fn, ms),
  cancel = (id) => clearInterval(id),
  onAccept = () => {},
  onDecline = () => {},
  onExpire = () => {},
  onTick = () => {},
} = {}) {
  const until = now() + seconds * 1000;
  let state = "open";
  /** @type {number | null} */
  let timer = null;

  const remainingSeconds = () => Math.max(0, Math.ceil((until - now()) / 1000));
  const stopTicking = () => {
    if (timer === null) return;
    cancel(timer);
    timer = null;
  };
  // Only the first answer counts: a click that arrives after the timeout (or
  // after the other button) must not move the conversation.
  /** @param {"accepted" | "declined" | "expired"} next */
  const settle = (next) => {
    if (state !== "open") return false;
    state = next;
    stopTicking();
    return true;
  };

  const offer = {
    until,
    get state() {
      return state;
    },
    remainingSeconds,
    isOpen: () => state === "open" && remainingSeconds() > 0,
    accept: () => {
      if (settle("accepted")) onAccept();
    },
    decline: () => {
      if (settle("declined")) onDecline();
    },
    check: () => {
      if (state !== "open") return;
      const left = remainingSeconds();
      if (left <= 0) {
        if (settle("expired")) onExpire();
        return;
      }
      onTick(left);
    },
    stop: stopTicking,
  };
  timer = schedule(() => offer.check(), 1000);
  return offer;
}
