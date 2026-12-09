// The work question asks whether to carry a chat into work mode. Its lifecycle
// (how long it stays open, which answer closes it, and the move it triggers) is
// kept free of the DOM so it can be tested without a page; index.js draws the
// card and supplies the callbacks.
export const WORK_OFFER_SECONDS = 30;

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
