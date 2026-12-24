import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import { hasConversationContent } from "../../templates/index/modules/chat-core.js";

test("a fresh chat centers the composer and keeps the mode switch above it", async () => {
  const html = await readFile(
    new URL("../../templates/index/partials/chat.html", import.meta.url),
    "utf8",
  );
  const css = await readFile(
    new URL("../../templates/index/styles/chat.css", import.meta.url),
    "utf8",
  );
  // The old "Started a new conversation" divider is gone from the markup.
  assert.ok(!html.includes("session-divider"));
  assert.ok(!html.includes("history.startedNew"));
  // The mode switch lives in the composer stack, directly above the form,
  // with the site logo above the switch.
  const stackIndex = html.indexOf('class="composer-stack"');
  const logoIndex = html.indexOf('class="chat-brand"');
  const switchIndex = html.indexOf('id="chat-mode-switch"');
  const formIndex = html.indexOf('id="chat-form"');
  const warningIndex = html.indexOf('id="task-queue-warning"');
  assert.ok(stackIndex > 0);
  assert.ok(warningIndex > 0 && warningIndex < stackIndex);
  assert.ok(logoIndex > stackIndex && logoIndex < switchIndex);
  assert.ok(switchIndex > stackIndex && switchIndex < formIndex);
  // The empty-chat layout centers the stack at a bounded reading width.
  assert.ok(html.includes('class="view active chat-empty"'));
  assert.ok(css.includes("#chat-view.chat-empty .messages"));
  assert.ok(css.includes("#chat-view.chat-empty .composer-stack"));
  assert.ok(css.includes("width: min(720px, 100%)"));
  // The switch no longer floats over the transcript.
  assert.ok(!css.includes("#chat-view:has(.chat-mode-switch"));
  const switchRule = css.slice(
    css.indexOf(".chat-mode-switch {"),
    css.indexOf(".chat-mode-switch[hidden]"),
  );
  assert.ok(switchRule.includes("align-self: center"));
  assert.ok(!switchRule.includes("position: absolute"));
  assert.ok(!switchRule.includes("position: fixed"));
  assert.ok(css.includes(".chat-brand"));
  assert.ok(css.includes("#chat-view:not(.chat-empty) .chat-brand"));
  assert.ok(css.includes(".chat-brand:hover"));
  assert.ok(css.includes("chat-brand-spin"));
});

test("the running-turn token counter is gone from the page", async () => {
  const index = await readFile(
    new URL("../../templates/index/index.html", import.meta.url),
    "utf8",
  );
  const css = await readFile(
    new URL("../../templates/index/index.css", import.meta.url),
    "utf8",
  );
  const live = await readFile(
    new URL("../../templates/index/modules/live-updates-page.js", import.meta.url),
    "utf8",
  );
  const chatSend = await readFile(
    new URL("../../templates/index/modules/chat-send.js", import.meta.url),
    "utf8",
  );
  const dictionary = await readFile(
    new URL("../../templates/index/modules/i18n-dictionary.js", import.meta.url),
    "utf8",
  );
  assert.ok(!index.includes("live-tokens"));
  assert.ok(!css.includes(".live-tokens"));
  assert.ok(!live.includes("liveTurnTokens"));
  assert.ok(!live.includes("addLiveTokens"));
  assert.ok(!chatSend.includes("addLiveTokens"));
  assert.ok(!dictionary.includes('"live.tokensTurn"'));
});

test("sending the first message returns the composer to the bottom with motion", async () => {
  const source = await readFile(
    new URL("../../templates/index/modules/chat-core.js", import.meta.url),
    "utf8",
  );
  const dictionary = await readFile(
    new URL("../../templates/index/modules/i18n-dictionary.js", import.meta.url),
    "utf8",
  );
  assert.ok(!source.includes("session-divider"));
  assert.ok(!dictionary.includes('"history.startedNew"'));
  assert.ok(!dictionary.includes('"chat.temporaryStarted"'));
  assert.ok(source.includes('view.classList.toggle("chat-empty", empty)'));
  assert.ok(source.includes("syncEmptyChatLayout({ animate: true })"));
  assert.ok(source.includes("prefers-reduced-motion: reduce"));
  assert.ok(source.includes("stack.animate("));
});

test("a slash command result starts the conversation layout", async () => {
  const messages = [];
  assert.equal(hasConversationContent(messages, null), false);
  assert.equal(
    hasConversationContent([{ role: "divider" }], {
      querySelector: () => null,
    }),
    false,
  );
  assert.equal(hasConversationContent([{ role: "user" }], null), true);
  assert.equal(
    hasConversationContent(messages, {
      querySelector: (selector) =>
        selector === ".command-result" ? { className: "command-result" } : null,
    }),
    true,
  );
  const startup = await readFile(
    new URL("../../templates/index/modules/startup-page.js", import.meta.url),
    "utf8",
  );
  const navigation = await readFile(
    new URL("../../templates/index/modules/navigation-page.js", import.meta.url),
    "utf8",
  );
  // Command results are appended to #messages, so the observer must update
  // both the empty-chat layout and the fresh-chat controls.
  assert.ok(startup.includes("syncEmptyChatLayout({ animate: true })"));
  assert.ok(navigation.includes("hasChatContent()"));
  assert.ok(!navigation.includes("messages.length > 0"));
});

test("the settings-changed banner is gone from the page", async () => {
  const html = await readFile(
    new URL("../../templates/index/index.html", import.meta.url),
    "utf8",
  );
  const live = await readFile(
    new URL("../../templates/index/modules/live-updates-page.js", import.meta.url),
    "utf8",
  );
  const bootstrap = await readFile(
    new URL("../../templates/index/modules/bootstrap-page.js", import.meta.url),
    "utf8",
  );
  const dictionary = await readFile(
    new URL("../../templates/index/modules/i18n-dictionary.js", import.meta.url),
    "utf8",
  );
  assert.ok(!html.includes("live-settings-banner"));
  assert.ok(!html.includes("live-settings-reload"));
  assert.ok(!live.includes("hideSettingsBanner"));
  assert.ok(!live.includes("live-settings-banner"));
  assert.ok(!bootstrap.includes("hideSettingsBanner"));
  assert.ok(!dictionary.includes('"live.settingsChanged"'));
  assert.ok(!dictionary.includes('"live.reload"'));
});

test("deleting the open conversation leaves a clean empty chat", async () => {
  const chatCore = await readFile(
    new URL("../../templates/index/modules/chat-core.js", import.meta.url),
    "utf8",
  );
  const history = await readFile(
    new URL("../../templates/index/modules/history.js", import.meta.url),
    "utf8",
  );
  const dictionary = await readFile(
    new URL("../../templates/index/modules/i18n-dictionary.js", import.meta.url),
    "utf8",
  );
  assert.ok(!chatCore.includes("history.emptyHint"));
  assert.ok(!chatCore.includes("emptyConversationMode"));
  assert.ok(!history.includes("emptyConversationMode"));
  assert.ok(!dictionary.includes('"history.emptyHint"'));
});
