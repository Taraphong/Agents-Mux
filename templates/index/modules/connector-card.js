// A connector card shows one of four states: not connected, connected and on,
// connected and off, or connected with a failed Agent call. The rules stay
// away from the DOM, so the page and the tests agree on the frames.
//
//   not connected            line frame
//   connected and enabled    strong text-colour frame
//   connected and disabled   muted frame
//   connected, failed        dashed text-colour frame

/** @typedef {{connected?: boolean, enabled?: boolean, failed?: boolean}} ConnectorItem */

/**
 * @typedef {object} ConnectorCardState
 * @property {boolean} connected
 * @property {boolean} enabled The Agent may use this token.
 * @property {boolean} failed The last Agent call that used the token failed.
 * @property {"notConnected" | "connected" | "disabled" | "failed"} status
 * @property {string} statusKey I18n key for the status label.
 */

/**
 * Return the state of one connector card.
 * @param {ConnectorItem} [item]
 * @returns {ConnectorCardState}
 */
export function connectorCardState(item = {}) {
  const connected = Boolean(item.connected);
  // The frame shows only what the Agent can really use, so a disabled service
  // never counts as enabled and a failure only counts while it is on.
  const enabled = connected && Boolean(item.enabled);
  const failed = enabled && Boolean(item.failed);
  /** @type {ConnectorCardState["status"]} */
  let status = "notConnected";
  if (failed) status = "failed";
  else if (enabled) status = "connected";
  else if (connected) status = "disabled";
  return {
    connected,
    enabled,
    failed,
    status,
    // The label goes through t(), so one key per state keeps both languages
    // in the dictionary.
    statusKey: `connectors.${status === "failed" ? "callFailed" : status}`,
  };
}
