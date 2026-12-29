import assert from "node:assert/strict";
import { readdir, readFile } from "node:fs/promises";
import test from "node:test";

const root = new URL("../../templates/index/", import.meta.url);
const read = (path) => readFile(new URL(path, root), "utf8");

test("localized accessible labels exist in the static markup", async () => {
  const partials = (await readdir(new URL("partials/", root))).filter((name) =>
    name.endsWith(".html"),
  );
  const files = ["index.html", ...partials.map((name) => `partials/${name}`)];
  for (const path of files) {
    const html = await read(path);
    for (const match of html.matchAll(/<[^>]*data-i18n-aria-label="[^"]+"[^>]*>/gs)) {
      const tag = match[0];
      assert.match(
        tag,
        /\saria-label="[^"]+"/,
        `${path} has a data-i18n-aria-label element without a static aria-label: ${tag.slice(0, 120)}`,
      );
    }
  }
});

test("language bootstrap hides English page markup until translations apply", async () => {
  const [html, css, langInit, startup, dictionary] = await Promise.all([
    read("index.html"),
    read("index.css"),
    read("lang-init.js"),
    read("modules/startup-page.js"),
    read("modules/i18n.js"),
  ]);
  assert.ok(html.includes('<html lang="th">'));
  assert.ok(html.includes("asset_url('index', 'lang-init.js')"));
  assert.ok(langInit.includes('root.classList.add("i18n-pending")'));
  assert.ok(langInit.includes("}, 8000);"));
  assert.ok(css.includes("html.i18n-pending body {\n  visibility: hidden;\n}"));
  assert.ok(startup.includes('document.documentElement.classList.remove("i18n-pending")'));
  assert.ok(dictionary.includes('? saved : "th"'));
});

test("the main landmark contains the resizers and page content", async () => {
  const [html, workspace] = await Promise.all([
    read("index.html"),
    read("partials/workspace.html"),
  ]);
  const mainStart = html.indexOf('<main class="layout">');
  const mainEnd = html.indexOf("</main>");
  assert.ok(mainStart >= 0 && mainEnd > mainStart);
  const main = html.slice(mainStart, mainEnd);
  assert.ok(main.includes('id="sidebar-resizer"'));
  assert.ok(main.includes('id="workspace-resizer"'));
  assert.ok(main.includes('id="page-title"'));
  assert.ok(!workspace.includes('id="workspace-resizer"'));
});

test("usage tables and connector grids respond to their own width", async () => {
  const [css, settingsCss, connectorsHtml] = await Promise.all([
    read("index.css"),
    read("styles/settings.css"),
    read("partials/connectors.html"),
  ]);
  assert.ok(settingsCss.includes("container-type: inline-size;"));
  assert.ok(settingsCss.includes("container-name: usage-table;"));
  assert.ok(css.includes("@container usage-table (max-width: 980px)"));
  assert.ok(!css.includes("@media (max-width: 700px) {\n  .usage-table"));
  assert.ok(connectorsHtml.includes('class="card connectors-card"'));
  assert.ok(css.includes("@container connectors (min-width: 560px)"));
  assert.ok(css.includes("@container connectors (min-width: 950px)"));
});

test("memory metrics fill their rows and provider controls keep touch targets", async () => {
  const [settingsCss, settingsJs, settingsHtml] = await Promise.all([
    read("styles/settings.css"),
    read("modules/settings-page.js"),
    read("partials/settings.html"),
  ]);
  assert.ok(settingsCss.includes(".memory-stat:last-child {\n  grid-column: span 2;"));
  assert.ok(settingsCss.includes("@media (min-width: 1024px) {\n  .memory-grid {\n    grid-template-columns: repeat(4, minmax(0, 1fr));"));
  assert.ok(settingsCss.includes(".provider-show {\n  flex: 0 0 auto;\n  width: 24px;\n  height: 24px;"));
  assert.ok(settingsCss.includes("height: 32px;\n  }\n  .provider-picker .provider-option {\n    min-height: 44px;"));
  assert.ok(settingsHtml.includes('id="model_select" title="โมเดล"'));
  assert.ok(settingsJs.includes("function syncModelSelectTitle(select)"));
});

test("scrollable memory and log regions are keyboard focusable with labels", async () => {
  const [memory, logs, dictionary] = await Promise.all([
    read("partials/memory.html"),
    read("partials/logs.html"),
    read("modules/i18n-dictionary.js"),
  ]);
  for (const [html, id] of [
    [memory, "memory-dreams"],
    [logs, "logs-list"],
  ]) {
    const start = html.indexOf(`id="${id}"`);
    assert.ok(start >= 0, `#${id} exists`);
    const tag = html.slice(html.lastIndexOf("<", start), html.indexOf(">", start));
    assert.ok(tag.includes('tabindex="0"'));
    assert.ok(tag.includes('role="region"'));
    assert.ok(tag.includes('data-i18n-aria-label='));
  }
  assert.ok(dictionary.includes('"logs.listAria": "รายการ Log"'));
  assert.ok(dictionary.includes('"logs.listAria": "Log entries"'));
  assert.ok(dictionary.includes('"memory.dreamsAria": "Nightly summary"'));
});

test("small labels and touch controls meet minimum sizes", async () => {
  const [indexCss, settingsCss, logsCss, historyCss, evalCss, chatCss] =
    await Promise.all([
      read("index.css"),
      read("styles/settings.css"),
      read("styles/logs.css"),
      read("styles/history.css"),
      read("styles/eval.css"),
      read("styles/chat.css"),
    ]);
  assert.ok(indexCss.includes(".chat-form .send-round {\n  flex: 0 0 34px;\n  width: 34px;\n  height: 34px;"));
  assert.ok(indexCss.includes(".chat-tools .attach-button {\n  flex: 0 0 32px;\n  width: 32px;\n  height: 32px;"));
  assert.ok(settingsCss.includes(".usage-stat span {\n  color: var(--muted, #94a3b8);\n  font-size: 0.78rem;"));
  assert.ok(settingsCss.includes(".usage-bar-date {\n  position: absolute;\n  bottom: -20px;\n  color: var(--muted, #94a3b8);\n  font-size: 0.75rem;"));
  assert.ok(settingsCss.includes(".memory-entry-meta button {\n  min-height: 34px;"));
  assert.ok(logsCss.includes(".logs-actions button {\n  min-height: 34px;"));
  assert.ok(historyCss.includes(".history-action {\n  display: inline-grid;\n  place-items: center;\n  width: 30px;\n  height: 30px;"));
  assert.ok(evalCss.includes(".eval-case summary {\n  display: flex;\n  align-items: center;\n  gap: 8px;\n  flex-wrap: wrap;\n  min-height: 32px;"));
  assert.ok(evalCss.includes(".eval-suite-copy {\n    flex: 0 0 auto;\n  }"));
  assert.ok(chatCss.includes("grid-template-columns: minmax(0, 1fr);"));
  assert.ok(chatCss.includes(".message-step > summary {\n  max-width: 100%;\n  min-width: 0;"));
});

test("sidebar usage label matches the page title in both languages", async () => {
  const dictionary = await read("modules/i18n-dictionary.js");
  const pairs = [
    ['"nav.usage": "การใช้ Token"', '"page.usage": "การใช้ Token"'],
    ['"nav.usage": "Token usage"', '"page.usage": "Token usage"'],
  ];
  for (const [nav, page] of pairs) {
    assert.ok(dictionary.includes(nav));
    assert.ok(dictionary.includes(page));
  }
});

test("the mobile workspace drawer and global scrollbars stay usable", async () => {
  const [workspaceCss, indexCss] = await Promise.all([
    read("styles/workspace.css"),
    read("index.css"),
  ]);
  assert.ok(workspaceCss.includes("width: 100vw;"));
  assert.ok(workspaceCss.includes("right: -3px;"));
  assert.ok(
    workspaceCss.includes(
      ".workspace-row-meta {\n  flex: 0 0 auto;\n  color: var(--muted);\n  font-size: 0.72rem;",
    ),
  );
  assert.ok(indexCss.includes("scrollbar-width: thin;"));
  assert.ok(indexCss.includes("*::-webkit-scrollbar {\n  width: 8px;\n  height: 8px;\n}"));
  assert.ok(!/scrollbar-width:\s*none/.test(indexCss));
});
