// Several views show data that another tab or a running turn can change. One
// timer type keeps that simple: it fetches only while its view is open and the
// page is visible, so a hidden tab never asks the server for data nobody sees.
//
// The page owns the fetch; this module owns only the timing.

/**
 * @typedef {object} ViewRefreshOptions
 * @property {string} view View id that must be active for a fetch.
 * @property {() => unknown} refresh Quiet load for that view.
 * @property {() => string} activeView
 * @property {() => boolean} isHidden
 * @property {(callback: () => void, delay: number) => number} [setIntervalFn]
 * @property {(timer: number) => void} [clearIntervalFn]
 * @property {number} [intervalMs]
 */

/**
 * @param {ViewRefreshOptions} options
 */
export function createViewRefresh({
  view,
  refresh,
  activeView,
  isHidden,
  setIntervalFn = globalThis.setInterval,
  clearIntervalFn = globalThis.clearInterval,
  intervalMs = 20000,
}) {
  /** @type {number|null} */
  let timer = null;

  function tick() {
    if (!isHidden() && activeView() === view) refresh();
  }

  function stop() {
    if (timer === null) return;
    clearIntervalFn(timer);
    timer = null;
  }

  function start() {
    stop();
    timer = setIntervalFn(tick, intervalMs);
  }

  // Coming back to the tab fetches at once instead of waiting for the tick.
  return { start, stop, onVisibilityChange: tick };
}
