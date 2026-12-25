import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

test("right sidebar and Files button show only on the chat view", async () => {
  const css = await readFile(
    new URL("../../templates/index/styles/workspace.css", import.meta.url),
    "utf8",
  );
  const js = await readFile(
    new URL(
      "../../templates/index/modules/workspace-panel.js",
      import.meta.url,
    ),
    "utf8",
  );

  assert.ok(
    css.includes(".app:not(.workspace-chat-active) .workspace-panel"),
  );
  assert.ok(
    css.includes(".app:not(.workspace-chat-active) .workspace-resizer"),
  );
  assert.ok(
    css.includes(".app:not(.workspace-chat-active) .workspace-open-button"),
  );
  assert.ok(
    css.includes(
      ".app.workspace-panel-open:not(.workspace-chat-active)",
    ),
  );
  assert.ok(css.includes("grid-template-columns: var(--sidebar-width) minmax(0, 1fr);"));
  assert.ok(js.includes('appRoot.classList.toggle(\n      "workspace-chat-active",'));
  assert.ok(js.includes("new MutationObserver(syncChatVisibility)"));
});

test("Changes diff highlights additions green and deletions red", async () => {
  const css = await readFile(
    new URL("../../templates/index/styles/workspace.css", import.meta.url),
    "utf8",
  );
  const js = await readFile(
    new URL(
      "../../templates/index/modules/workspace-panel.js",
      import.meta.url,
    ),
    "utf8",
  );

  assert.ok(css.includes(".workspace-diff-add {"));
  assert.ok(css.includes(".workspace-diff-remove {"));
  assert.ok(css.includes("background: rgba(34, 197, 94, 0.22);"));
  assert.ok(css.includes("background: rgba(239, 68, 68, 0.22);"));
  assert.ok(css.includes("body.light-theme .workspace-diff-add"));
  assert.ok(css.includes("body.light-theme .workspace-diff-remove"));
  assert.ok(js.includes("function renderDiffMarkup"));
  assert.ok(js.includes("workspace-diff-add"));
  assert.ok(js.includes("workspace-diff-remove"));
  assert.ok(js.includes("diffEl.innerHTML = renderDiffMarkup"));
});
