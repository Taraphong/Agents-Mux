// Pages follow the server, not the clock: a change made anywhere (another
// device, a scheduled job, a Discord turn) arrives as a server-sent event, and
// the open view refreshes at once. The slower view poll stays as a fallback for
// a network that cannot keep a stream open.
//
// The page owns the fetch; this module owns only the connection and its retry.

/** Time to wait before opening a dropped stream again. */
export const LIVE_RECONNECT_MS = 5000;

/**
 * @typedef {object} LiveChange
 * @property {number} revision
 * @property {string[]} topics View ids that changed; empty when unknown.
 */

/**
 * @typedef {object} LiveSource
 * @property {(type: string, listener: (event: {data?: string}) => void) => void} addEventListener
 * @property {() => void} close
 * @property {((event: unknown) => void) | null} [onerror]
 */

/**
 * @param {object} options
 * @param {() => LiveSource} options.connect Opens one change stream.
 * @param {(change: LiveChange) => void} options.onChange Runs for every change.
 * @param {typeof setTimeout} [options.setTimeoutFn]
 * @param {typeof clearTimeout} [options.clearTimeoutFn]
 * @param {number} [options.reconnectMs]
 */
export function createLiveUpdates({
  connect,
  onChange,
  setTimeoutFn = globalThis.setTimeout,
  clearTimeoutFn = globalThis.clearTimeout,
  reconnectMs = LIVE_RECONNECT_MS,
}) {
  /** @type {LiveSource|null} */
  let source = null;
  /** @type {number|null} */
  let timer = null;
  let stopped = true;

  function close() {
    if (source) {
      source.close();
      source = null;
    }
    if (timer !== null) {
      clearTimeoutFn(timer);
      timer = null;
    }
  }

  function schedule() {
    close();
    if (stopped) return;
    timer = setTimeoutFn(open, reconnectMs);
  }

  function open() {
    timer = null;
    if (stopped) return;
    close();
    try {
      source = connect();
    } catch (error) {
      schedule();
      return;
    }
    source.addEventListener("change", (event) => {
      /** @type {LiveChange} */
      let change = { revision: 0, topics: [] };
      try {
        const parsed = JSON.parse((event && event.data) || "{}");
        if (parsed && typeof parsed === "object") {
          change = {
            revision: Number(parsed.revision) || 0,
            topics: Array.isArray(parsed.topics) ? parsed.topics : [],
          };
        }
      } catch (error) {
        // A damaged event still means "something changed", so the open view
        // refreshes instead of the page missing the change.
      }
      onChange(change);
    });
    source.onerror = () => schedule();
  }

  return {
    start() {
      if (!stopped) return;
      stopped = false;
      open();
    },
    stop() {
      stopped = true;
      close();
    },
  };
}
