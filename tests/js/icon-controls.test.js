import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

function read(relativePath) {
  return readFile(new URL(relativePath, import.meta.url), "utf8");
}

function buttonMarkup(source, id) {
  const idIndex = source.indexOf(`id="${id}"`);
  assert.ok(idIndex >= 0, `button #${id} exists`);
  const open = source.lastIndexOf("<button", idIndex);
  const close = source.indexOf("</button>", idIndex);
  assert.ok(open >= 0 && close > idIndex, `button #${id} is well formed`);
  return source.slice(open, close + "</button>".length);
}

test("navigation controls draw SVG icons instead of font glyphs", async () => {
  const sidebar = await read("../../templates/index/partials/sidebar.html");
  const index = await read("../../templates/index/index.html");
  const navigation = await read(
    "../../templates/index/modules/navigation-page.js",
  );

  // Platform fonts draw these symbols at different weights and baselines.
  for (const glyph of ["☰", "◧", "▤"]) {
    assert.ok(!sidebar.includes(glyph), `sidebar must not use ${glyph}`);
    assert.ok(!index.includes(glyph), `index.html must not use ${glyph}`);
  }
  // Collapsing updates only the state attributes; it must not replace the SVG.
  assert.ok(!navigation.includes("button.textContent = collapsed"));
  const collapse = buttonMarkup(sidebar, "sidebar-toggle");
  assert.ok(collapse.includes("<svg"));
  assert.ok(collapse.includes('aria-hidden="true"'));
  assert.ok(collapse.includes('aria-expanded="true"'));
  // All nine sidebar destinations keep one 24px line icon.
  assert.equal((sidebar.match(/class="nav-icon"/g) || []).length, 9);
  assert.ok((sidebar.match(/<svg viewBox="0 0 24 24"/g) || []).length >= 10);
  const menu = buttonMarkup(index, "mobile-menu-toggle");
  assert.ok(menu.includes("<svg"));
  assert.ok(menu.includes('aria-hidden="true"'));
});

test("composer, model picker and log controls keep SVG icons across state updates", async () => {
  const chat = await read("../../templates/index/partials/chat.html");
  const index = await read("../../templates/index/index.html");
  const composer = await read("../../templates/index/modules/composer-page.js");
  const css = await read("../../templates/index/index.css");
  const logsCss = await read("../../templates/index/styles/logs.css");

  for (const id of ["attach-button", "send", "stop"]) {
    const markup = buttonMarkup(chat, id);
    assert.ok(markup.includes("<svg"), `#${id} renders an SVG icon`);
    assert.ok(markup.includes('aria-hidden="true"'), `#${id} hides the icon`);
  }
  // The send state update must not wipe the SVG with a text arrow.
  assert.ok(!composer.includes('send.textContent = "↑"'));
  assert.ok(!composer.includes("send.textContent ="));
  assert.ok(buttonMarkup(chat, "chat-model-button").includes("<svg"));
  assert.ok(index.includes('class="logs-scroll-top-icon"'));
  const scroll = buttonMarkup(index, "logs-scroll-top");
  assert.ok(scroll.includes("<svg"));
  // The shared icon rule covers the buttons and the collapsed rail flip.
  assert.ok(css.includes(".brand-toggle[aria-expanded=\"false\"] svg"));
  assert.ok(css.includes(".send-round svg"));
  assert.ok(css.includes(".stop-round svg"));
  assert.ok(logsCss.includes(".logs-scroll-top-icon svg") || css.includes(".logs-scroll-top-icon svg"));
});

test("Back to top keeps readable hover colours on both themes", async () => {
  const logsCss = await read("../../templates/index/styles/logs.css");
  const indexCss = await read("../../templates/index/index.css");
  const rule = logsCss.slice(
    logsCss.indexOf(".logs-scroll-top:hover:not(:disabled)"),
    logsCss.indexOf(".logs-scroll-top-icon {"),
  );
  // The app-wide button:hover paints the accent fill; this rule has higher
  // specificity and restores the translucent surface with theme text colour.
  assert.ok(rule.includes("background: var(--hover-bg)"));
  assert.ok(rule.includes("color: var(--text)"));
  assert.ok(rule.includes("filter: none"));
  assert.ok(rule.includes("transform: none"));
  assert.ok(rule.includes("box-shadow: none"));
  assert.ok(indexCss.includes("--hover-bg: rgba(255, 255, 255, 0.07)"));
  assert.ok(indexCss.includes("--hover-bg: rgba(0, 0, 0, 0.05)"));
});
