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
  assert.ok(!css.includes(".app:has(#temporary-chat:not([hidden])) .workspace-open-button"));
  assert.ok(js.includes('appRoot.classList.toggle(\n      "workspace-chat-active",'));
  assert.ok(js.includes("new MutationObserver(syncChatVisibility)"));
});

test("temporary chat button shows labelled on and off states in the top-right row", async () => {
  const chatHtml = await readFile(
    new URL("../../templates/index/partials/chat.html", import.meta.url),
    "utf8",
  );
  const workspaceHtml = await readFile(
    new URL("../../templates/index/partials/workspace.html", import.meta.url),
    "utf8",
  );
  const chatCss = await readFile(
    new URL("../../templates/index/styles/chat.css", import.meta.url),
    "utf8",
  );
  const workspaceCss = await readFile(
    new URL("../../templates/index/styles/workspace.css", import.meta.url),
    "utf8",
  );
  const navigationJs = await readFile(
    new URL("../../templates/index/modules/navigation-page.js", import.meta.url),
    "utf8",
  );
  const dictionary = await readFile(
    new URL("../../templates/index/modules/i18n-dictionary.js", import.meta.url),
    "utf8",
  );

  const tempBlock = chatCss.slice(
    chatCss.indexOf(".temp-chat {"),
    chatCss.indexOf("}", chatCss.indexOf(".temp-chat {")) + 1,
  );
  assert.ok(tempBlock.includes("position: fixed;"));
  assert.ok(tempBlock.includes("right: 52px;"));
  assert.ok(tempBlock.includes("display: inline-flex;"));
  assert.ok(tempBlock.includes("border: 1px solid var(--line);"));
  assert.ok(tempBlock.includes("border-radius: 999px;"));
  assert.ok(tempBlock.includes("background: var(--field-bg);"));
  assert.ok(chatCss.includes(".temp-chat-label"));
  assert.ok(chatCss.includes(".temp-chat-icon svg"));
  assert.ok(chatCss.includes("right: 58px;"));
  assert.ok(
    chatCss.includes(
      "right: calc(var(--workspace-panel-width) + 12px);",
    ),
  );
  assert.ok(!chatCss.includes("temporary-chat-slash"));
  assert.ok(!tempBlock.includes("dashed"));
  assert.ok(
    chatCss.includes(
      ".temp-chat:hover:not(:disabled),\n.temp-chat:focus-visible {\n  color: var(--text);\n  background: var(--hover-bg);\n  border-color: var(--text);",
    ),
  );
  assert.ok(
    chatCss.includes(
      "#temporary-chat[aria-pressed=\"true\"] {\n  border-color: var(--text);\n  background: var(--text);\n  color: #0a0a0a;",
    ),
  );
  assert.ok(
    chatCss.includes(
      "body.light-theme #temporary-chat[aria-pressed=\"true\"] {\n  border-color: #101010;\n  background: #101010;\n  color: #ffffff;",
    ),
  );

  const openBlock = workspaceCss.slice(
    workspaceCss.indexOf(".workspace-open-button {"),
    workspaceCss.indexOf("}", workspaceCss.indexOf(".workspace-open-button {")) + 1,
  );
  assert.ok(openBlock.includes("right: 12px;"));
  assert.ok(openBlock.includes("border: 0;"));
  assert.ok(openBlock.includes("background: transparent;"));
  assert.ok(
    workspaceCss.includes(
      ".workspace-open-button:hover:not(:disabled),\n.workspace-open-button:focus-visible {\n  background: transparent;",
    ),
  );

  const tempStart = chatHtml.indexOf('id="temporary-chat"');
  const tempMarkup = chatHtml.slice(
    tempStart,
    chatHtml.indexOf("</button>", tempStart),
  );
  assert.ok(tempStart < chatHtml.indexOf('id="chat-view"'));
  assert.ok(tempMarkup.includes("<circle"));
  assert.ok(tempMarkup.includes("temp-chat-label"));
  assert.ok(tempMarkup.includes('data-i18n="chat.tempLabel"'));
  assert.ok(!tempMarkup.includes("temporary-chat-slash"));
  assert.ok(chatCss.includes(".app:not(.workspace-chat-active) #temporary-chat") || chatCss.includes(".app:not(.workspace-chat-active) #temporary-chat {"));
  assert.ok(workspaceHtml.includes('id="workspace-open"'));
  assert.ok(navigationJs.includes('.querySelector(".temp-chat-label")'));
  assert.ok(navigationJs.includes('active ? "chat.tempOn" : "chat.tempLabel"'));
  assert.ok(navigationJs.includes("visibleLabel.textContent = t(visibleLabel.dataset.i18n)"));
  assert.ok(dictionary.includes('"chat.tempLabel": "ชั่วคราว"'));
  assert.ok(dictionary.includes('"chat.tempOn": "ชั่วคราว · เปิด"'));
  assert.ok(dictionary.includes('"chat.tempLabel": "Temporary"'));
  assert.ok(dictionary.includes('"chat.tempOn": "Temporary · on"'));
  assert.ok(chatCss.includes("#temporary-chat {\n    position: fixed;\n    top: 8px;\n    right: 58px;\n    min-width: 40px;"));
});

test("Git changed files list has a vertical resize handle", async () => {
  const html = await readFile(
    new URL("../../templates/index/partials/workspace.html", import.meta.url),
    "utf8",
  );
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

  assert.ok(html.includes('id="workspace-git-resizer"'));
  assert.ok(html.includes('role="separator"'));
  assert.ok(html.includes('aria-orientation="horizontal"'));
  assert.ok(css.includes("#workspace-git-list {"));
  assert.ok(css.includes(".workspace-git-resizer {"));
  assert.ok(css.includes("cursor: row-resize;"));
  assert.ok(js.includes("function applyGitListHeight"));
  assert.ok(js.includes("git-resizer") || js.includes("gitResizer"));
  assert.ok(js.includes('addEventListener("pointerdown"'));
  assert.ok(js.includes('addEventListener("dblclick"'));
  assert.ok(js.includes('event.key === "ArrowDown"'));
});

test("file names keep enough line height to show underscores", async () => {
  const css = await readFile(
    new URL("../../templates/index/styles/workspace.css", import.meta.url),
    "utf8",
  );

  for (const selector of [
    ".workspace-row-name {",
    ".workspace-file-path {",
    ".workspace-path {",
    ".workspace-branch {",
  ]) {
    const start = css.indexOf(selector);
    assert.ok(start >= 0, `${selector} exists`);
    const block = css.slice(start, css.indexOf("}", start));
    assert.ok(block.includes("line-height: 1.4;"), `${selector} keeps underscores visible`);
  }
});

test("Git staged and unstaged files are split into separate sections", async () => {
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

  assert.ok(js.includes("workspace.stagedSection"));
  assert.ok(js.includes("workspace.unstagedSection"));
  assert.ok(js.includes("workspace.stagedEmpty"));
  assert.ok(js.includes("workspace.unstagedEmpty"));
  assert.ok(js.includes("files.filter((file) => file.staged)"));
  assert.ok(js.includes("files.filter((file) => file.unstaged)"));
  assert.ok(js.includes("workspace-git-section-head"));
  assert.ok(js.includes('data-git-staged="${sectionStaged ? "1" : "0"}"'));
  assert.ok(js.includes("selectedStaged"));
  assert.ok(css.includes(".workspace-git-section-head {"));
  assert.ok(css.includes(".workspace-git-section + .workspace-git-section {"));
  assert.ok(css.includes(".workspace-git-section-count {"));
});

test("Git stage and unstage controls use icon buttons", async () => {
  const html = await readFile(
    new URL("../../templates/index/partials/workspace.html", import.meta.url),
    "utf8",
  );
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

  for (const id of ["workspace-stage-all", "workspace-unstage-all"]) {
    const start = html.indexOf(`id="${id}"`);
    assert.ok(start >= 0, `#${id} exists`);
    const block = html.slice(start, html.indexOf("</button>", start));
    assert.ok(block.includes("<svg"), `#${id} draws an SVG icon`);
    assert.ok(block.includes("aria-label="), `#${id} keeps its label`);
    assert.ok(block.includes("data-i18n-aria-label="), `#${id} is localized`);
  }
  assert.ok(js.includes("const stageIcon ="));
  assert.ok(js.includes("const unstageIcon ="));
  assert.ok(js.includes("workspace.stageFile"));
  assert.ok(js.includes("workspace.unstageFile"));
  assert.ok(js.includes("workspace-stage-action"));
  assert.ok(css.includes(".workspace-mini-button svg"));
  assert.ok(css.includes(".workspace-git-row .workspace-mini-button"));
});

test("mobile workspace sidebar is a drawer with backdrop and touch controls", async () => {
  const html = await readFile(
    new URL("../../templates/index/partials/workspace.html", import.meta.url),
    "utf8",
  );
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

  assert.ok(html.includes('id="workspace-backdrop"'));
  assert.ok(html.includes('aria-hidden="true"'));
  assert.ok(css.includes(".workspace-backdrop"));
  assert.ok(css.includes("@keyframes workspace-drawer-in"));
  assert.ok(css.includes("env(safe-area-inset-bottom)"));
  assert.ok(css.includes("@media (max-width: 700px)"));
  assert.ok(css.includes("min-height: 48px;"));
  assert.ok(css.includes("font-size: 1rem;"));
  assert.ok(js.includes('$("workspace-backdrop")'));
  assert.ok(js.includes("workspaceBackdrop.addEventListener(\"click\""));
  assert.ok(js.includes('event.key === "Escape"'));
});

test("mobile Git sections keep headings and touch controls clear", async () => {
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

  assert.ok(css.includes("width: min(90vw, 380px);"));
  assert.ok(css.includes("min-height: 32px;"));
  assert.ok(css.includes("gap: 10px;"));
  assert.ok(css.includes("text-overflow: ellipsis;"));
  assert.ok(css.includes(".workspace-tab {\n    width: 44px;\n    height: 44px;"));
  assert.ok(css.includes(".workspace-icon-button {\n    flex-basis: 44px;\n    width: 44px;\n    height: 44px;"));
  assert.ok(css.includes(".workspace-git-open {\n    min-height: 48px;"));
  assert.ok(css.includes("flex: 0 0 44px;\n    width: 44px;\n    min-height: 44px;\n    height: 44px;"));
  assert.ok(css.includes(".workspace-branch-select {\n    flex: 1 1 100%;"));
  assert.ok(css.includes("min-height: 44px;"));
  assert.ok(js.includes("compactDefaultHeight: 360"));
  assert.ok(js.includes("compactDefaultHeight: 220"));
  assert.ok(js.includes("compactReserve: 300"));
  assert.ok(js.includes("function defaultForViewport()"));
  assert.ok(js.includes("function reserveForViewport()"));
});

test("workspace navigation uses icon buttons with accessible labels", async () => {
  const html = await readFile(
    new URL("../../templates/index/partials/workspace.html", import.meta.url),
    "utf8",
  );
  const css = await readFile(
    new URL("../../templates/index/styles/workspace.css", import.meta.url),
    "utf8",
  );

  assert.equal((html.match(/class="workspace-tab-icon"/g) || []).length, 3);
  for (const id of [
    "workspace-tab-files",
    "workspace-tab-changes",
    "workspace-tab-git",
  ]) {
    const start = html.indexOf(`id="${id}"`);
    assert.ok(start >= 0, `#${id} exists`);
    const block = html.slice(start, html.indexOf("</button>", start));
    assert.ok(block.includes("<svg"), `#${id} draws an SVG icon`);
    assert.ok(block.includes("data-i18n-aria-label="), `#${id} keeps its label`);
  }
  for (const id of [
    "workspace-refresh",
    "workspace-close",
    "workspace-up",
    "workspace-file-back",
    "workspace-open",
  ]) {
    const start = html.indexOf(`id="${id}"`);
    assert.ok(start >= 0, `#${id} exists`);
    const block = html.slice(start, html.indexOf("</button>", start));
    assert.ok(block.includes("<svg"), `#${id} draws an SVG icon`);
  }
  for (const glyph of ["↻", "›", "↑", "‹"]) {
    assert.ok(!html.includes(glyph), `workspace navigation has no ${glyph} glyph`);
  }
  assert.ok(css.includes(".workspace-tab-icon svg"));
  assert.ok(css.includes(".workspace-icon-button svg"));
});

test("Changes list and diff have a vertical resize handle", async () => {
  const html = await readFile(
    new URL("../../templates/index/partials/workspace.html", import.meta.url),
    "utf8",
  );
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

  assert.ok(html.includes('id="workspace-changes-resizer"'));
  assert.ok(html.includes('data-i18n-aria-label="workspace.changesResize"'));
  assert.ok(css.includes(".workspace-changes-resizer {"));
  assert.ok(css.includes("#workspace-changes-list {"));
  assert.ok(css.includes("body.changes-list-resizing"));
  assert.ok(js.includes("function applyChangesListHeight"));
  assert.ok(js.includes('$("workspace-changes-resizer")'));
  assert.ok(js.includes('resizingClass: "changes-list-resizing"'));
});

test("Changes keeps a read-only file list and Git tab owns commit controls", async () => {
  const html = await readFile(
    new URL("../../templates/index/partials/workspace.html", import.meta.url),
    "utf8",
  );
  const js = await readFile(
    new URL(
      "../../templates/index/modules/workspace-panel.js",
      import.meta.url,
    ),
    "utf8",
  );

  const changesStart = html.indexOf('id="workspace-changes-pane"');
  const gitStart = html.indexOf('id="workspace-git-pane"');
  assert.ok(changesStart >= 0 && gitStart > changesStart);
  const changesBlock = html.slice(changesStart, gitStart);
  const gitBlock = html.slice(gitStart);
  assert.ok(changesBlock.includes('id="workspace-changes-list"'));
  assert.ok(changesBlock.includes('id="workspace-changes-diff"'));
  assert.ok(!changesBlock.includes('id="workspace-commit"'));
  assert.ok(!changesBlock.includes('id="workspace-stage-all"'));
  assert.ok(gitBlock.includes('id="workspace-commit"'));
  assert.ok(gitBlock.includes('id="workspace-git-branch"'));
  assert.ok(gitBlock.includes('id="workspace-stage-all"'));
  assert.match(
    html,
    /id="workspace-tab-git"[\s\S]*?data-workspace-tab="git"\s+hidden/,
  );
  assert.ok(js.includes("function renderChangesPane"));
  assert.ok(js.includes("function renderGitPane"));
  assert.ok(js.includes("function updateGitTabVisibility"));
  assert.ok(js.includes("$('workspace-tab-git')") || js.includes('$("workspace-tab-git")'));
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
