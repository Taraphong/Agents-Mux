import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import { connectorCardState } from "../../templates/index/modules/connector-card.js";

async function rules() {
  const css = await readFile(
    new URL("../../templates/index/index.css", import.meta.url),
    "utf8",
  );
  const rule = (selector) => {
    const start = css.indexOf(`${selector} {`);
    assert.ok(start >= 0, `missing rule ${selector}`);
    return css.slice(start, css.indexOf("}", start));
  };
  return { css, rule };
}

test("a connected service the Agent may use has the connected status", () => {
  const state = connectorCardState({ connected: true, enabled: true });

  assert.equal(state.connected, true);
  assert.equal(state.enabled, true);
  assert.equal(state.failed, false);
  assert.equal(state.status, "connected");
  assert.equal(state.statusKey, "connectors.connected");
});

test("a connected service the user turned off has the disabled status", () => {
  const state = connectorCardState({
    connected: true,
    enabled: false,
    failed: true,
  });

  assert.equal(state.enabled, false);
  // A disabled card stays disabled: the failure belongs to the last live call,
  // and the Agent cannot use the token now.
  assert.equal(state.failed, false);
  assert.equal(state.status, "disabled");
  assert.equal(state.statusKey, "connectors.disabled");
});

test("a failed Agent call has the failed status while the service is on", () => {
  const state = connectorCardState({
    connected: true,
    enabled: true,
    failed: true,
  });

  assert.equal(state.failed, true);
  assert.equal(state.status, "failed");
  assert.equal(state.statusKey, "connectors.callFailed");
});

test("a service with no token has no frame state", () => {
  const state = connectorCardState({});

  assert.equal(state.connected, false);
  assert.equal(state.status, "notConnected");
  assert.equal(state.statusKey, "connectors.notConnected");
  assert.equal(connectorCardState().status, "notConnected");
});

test("the stylesheet paints connector frames with theme tokens", async () => {
  const { rule, css } = await rules();

  // A disabled or failed card must also leave the enabled rule alone, which
  // is why the enabled rule excludes both states.
  assert.ok(
    rule(".connector-card.connected.enabled:not(.failed)").includes(
      "border: 2px solid var(--text)",
    ),
    "an enabled connector must use the strong theme frame",
  );
  assert.ok(
    rule(".connector-card.connected:not(.enabled)").includes(
      "border: 2px solid var(--muted)",
    ),
    "a disabled connector must use the muted theme frame",
  );
  assert.ok(
    rule(".connector-card.connected.failed").includes(
      "border: 2px dashed var(--text)",
    ),
    "a failed connector must use a dashed theme frame",
  );
  assert.ok(
    rule(".connector-status.failed").includes("color: var(--text)"),
    "a failed status label must use the theme text colour",
  );
  assert.ok(
    css.includes(".connector-status.failed") && css.includes(".connector-status.disabled"),
  );
  // The old fixed colour frames must not come back in either theme.
  for (const colour of ["#22c55e", "#f59e0b", "#ef4444", "#15803d", "#b45309", "#b91c1c"]) {
    assert.equal(css.includes(colour), false, `fixed connector colour ${colour} is gone`);
  }
});

test("the logs stylesheet uses theme tokens only", async () => {
  const css = await readFile(
    new URL("../../templates/index/styles/logs.css", import.meta.url),
    "utf8",
  );

  assert.match(css, /background:\s*var\(--panel\)/);
  assert.match(css, /color:\s*var\(--muted\)/);
  assert.doesNotMatch(css, /#[0-9a-fA-F]{3,8}\b|rgba?\(/);
});
