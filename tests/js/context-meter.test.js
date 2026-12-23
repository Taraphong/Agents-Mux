import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import { installContext } from "../../templates/index/modules/context.js";

function makeElement() {
  const classes = new Set();
  return {
    hidden: false,
    title: "",
    attrs: {},
    classes,
    textContent: "",
    style: {},
    setAttribute(name, value) {
      this.attrs[name] = value;
    },
    classList: {
      toggle(name, force) {
        if (force) classes.add(name);
        else classes.delete(name);
      },
    },
  };
}

function installHarness(state) {
  const elements = {
    "context-meter": makeElement(),
    "context-meter-value": makeElement(),
    "context-meter-windows": makeElement(),
    "context-meter-fill": makeElement(),
    "chat-model-select": { value: "gpt-4o-mini" },
    provider: { value: "openai" },
  };
  const context = installContext({
    $: (id) => elements[id] || null,
    t: (key) => key,
    showNotice: () => {},
    addCommandResult: () => {},
    renderMessages: () => {},
    updateHistory: async () => {},
    getMessages: () => state.messages,
    getConversationId: () => null,
    isTemporaryChat: () => false,
    getChatSessionToken: () => 1,
    getLanguage: () => "en",
    getConnectionProvider: () => "openai",
  });
  return { context, elements };
}

async function withFakeContextFetch(run) {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, options) => {
    assert.equal(url, "/api/context");
    const body = JSON.parse(options.body);
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          limit: 128_000,
          used: body.messages.length * 1_000,
          remaining: 127_000,
          percent: 0.8,
          windows: 0.01,
          estimated: true,
        };
      },
    };
  };
  try {
    await run();
  } finally {
    globalThis.fetch = originalFetch;
  }
}

test("context meter hides until the conversation has its first message", async () => {
  const state = { messages: [] };
  const { context, elements } = installHarness(state);
  const meter = elements["context-meter"];
  await withFakeContextFetch(async () => {
    await context.refresh();
    assert.equal(meter.hidden, true);
    assert.equal(meter.attrs["aria-label"], "context.meterTitle");

    state.messages.push({ role: "user", content: "hello" });
    await context.refresh();
    assert.equal(meter.hidden, false);

    state.messages.splice(0, state.messages.length);
    await context.refresh();
    assert.equal(meter.hidden, true);
  });
});

test("a stopped-turn divider alone keeps the context meter hidden", async () => {
  const state = {
    messages: [
      { role: "divider", content: "stopped", message_id: "divider-1" },
    ],
  };
  const { context, elements } = installHarness(state);
  await withFakeContextFetch(async () => {
    await context.refresh();
    assert.equal(elements["context-meter"].hidden, true);
  });
});

test("the context meter starts hidden before scripts run", async () => {
  const source = await readFile(
    new URL("../../templates/index/partials/chat.html", import.meta.url),
    "utf8",
  );
  const id = source.indexOf('id="context-meter"');
  assert.ok(id >= 0, "context-meter button must exist");
  const tagStart = source.lastIndexOf("<button", id);
  const tagEnd = source.indexOf(">", id);
  assert.match(source.slice(tagStart, tagEnd), /\bhidden\b/);
});
