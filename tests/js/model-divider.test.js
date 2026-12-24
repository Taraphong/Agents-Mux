import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import { historyMessagePayload } from "../../templates/index/modules/history.js";
import { installChatCore } from "../../templates/index/modules/chat-core.js";
import { installMessageRendering } from "../../templates/index/modules/message-rendering-page.js";

function fakeElement(tag) {
  const classes = new Set();
  const element = {
    tagName: String(tag).toUpperCase(),
    children: [],
    parentNode: null,
    get className() {
      return [...classes].join(" ");
    },
    set className(value) {
      classes.clear();
      String(value ?? "")
        .split(/\s+/)
        .filter(Boolean)
        .forEach((name) => classes.add(name));
    },
    dataset: {},
    style: {},
    scrollTop: 0,
    scrollHeight: 0,
    _textContent: "",
    _innerHTML: "",
    classList: {
      add(...names) {
        names.forEach((name) => classes.add(name));
      },
      remove(...names) {
        names.forEach((name) => classes.delete(name));
      },
      toggle(name, active) {
        if (active) classes.add(name);
        else classes.delete(name);
      },
      contains(name) {
        return classes.has(name);
      },
    },
    get textContent() {
      return (
        this._textContent +
        this.children.map((child) => child.textContent).join("")
      );
    },
    set textContent(value) {
      this._textContent = String(value ?? "");
      this.children = [];
    },
    get innerHTML() {
      return this._innerHTML;
    },
    set innerHTML(value) {
      this._innerHTML = String(value ?? "");
      if (!this._innerHTML) {
        this.children = [];
        this._textContent = "";
      }
    },
    appendChild(child) {
      if (child.parentNode) child.remove();
      child.parentNode = this;
      this.children.push(child);
      return child;
    },
    insertBefore(child, reference) {
      if (!reference) return this.appendChild(child);
      if (child.parentNode) child.remove();
      const index = this.children.indexOf(reference);
      if (index === -1) return this.appendChild(child);
      child.parentNode = this;
      this.children.splice(index, 0, child);
      return child;
    },
    remove() {
      if (!this.parentNode) return;
      const index = this.parentNode.children.indexOf(this);
      if (index >= 0) this.parentNode.children.splice(index, 1);
      this.parentNode = null;
    },
    addEventListener() {},
    setAttribute() {},
    removeAttribute() {},
    querySelector() {
      return null;
    },
    querySelectorAll() {
      return [];
    },
  };
  return element;
}

function createChatHarness() {
  const messages = fakeElement("div");
  const elements = new Map([["messages", messages]]);
  const $ = (id) => {
    if (id === "chat-view") return null;
    if (!elements.has(id)) elements.set(id, fakeElement("div"));
    return elements.get(id);
  };
  const t = (key, vars = {}) => {
    if (key === "chat.modelChanged") {
      return `Model switched to ${vars.model}`;
    }
    return key;
  };
  const messagePanel = installMessageRendering({
    $,
    t,
    ICONS: { copy: "", edit: "" },
    showNotice() {},
    openImageEditor() {},
    getModelLabel: (id) => id,
    getConversationId: () => null,
    getChatSessionToken: () => 1,
    getChatBusy: () => false,
    setPendingToolResult() {},
    setPendingQuestionAnswer() {},
    awaitingToolApproval: () => false,
    sendChatMessage() {},
    resizeInput() {},
    updateSendState() {},
    runNextQueuedTask() {},
  });
  const context = { compaction: null, compactionCount: 0 };
  const chatCore = installChatCore({
    $,
    t,
    I18N: { en: {}, th: {} },
    ICONS: { copy: "", edit: "" },
    showNotice() {},
    renderMessageAttachment() {},
    renderQuestionCard() {},
    renderWorkOfferCard() {},
    isApprovalExpired: () => false,
    scheduleApprovalExpiry() {},
    approveToolRequest() {},
    formatUsage: () => "usage",
    userStopDivider: () => fakeElement("div"),
    addModelDivider: messagePanel.addModelDivider,
    getMessages: () => currentMessages,
    isChatBusy: () => false,
    getConversationId: () => null,
    getConversationTitle: () => null,
    getContext: () => context,
    getPendingHistoryAppends: () => new Map(),
    setPersistedMessageCount() {},
    clearFailedSend() {},
    updateHistory() {},
    refreshTitleAfterPromptEdit() {},
    sendChatMessage() {},
  });
  let currentMessages = [];
  return {
    container: messages,
    render(list) {
      currentMessages = list;
      chatCore.renderMessages();
      return messages.children.map((child) => ({
        className: child.className,
        model: child.dataset.model || null,
        text: child.textContent,
      }));
    },
  };
}

test("model switch dividers appear above the prompt sent to the new model", () => {
  const previousDocument = globalThis.document;
  globalThis.document = {
    body: { dataset: {} },
    createElement: (tag) => fakeElement(tag),
  };
  try {
    const harness = createChatHarness();
    const rendered = harness.render([
      { role: "user", content: "first", model: "model-a" },
      { role: "assistant", content: "answer one", model: "model-a" },
      { role: "user", content: "second", model: "model-b" },
      { role: "assistant", content: "answer two", model: "model-b" },
    ]);
    const classes = rendered.map((item) => item.className);
    const dividerIndex = classes.indexOf("session-divider model-divider");
    assert.ok(dividerIndex > 0);
    assert.equal(rendered[dividerIndex].model, "model-b");
    assert.equal(
      rendered[dividerIndex].text,
      "Model switched to model-b",
    );
    // The divider leads the new user command, not the assistant reply.
    assert.equal(classes[dividerIndex + 1], "message user");
    assert.equal(rendered[dividerIndex + 1].text, "second");
    // A model switch on the first reply does not add a divider.
    assert.equal(
      rendered.filter((item) => item.model === "model-a").length,
      0,
    );
  } finally {
    globalThis.document = previousDocument;
  }
});

test("saved conversations without user models place the divider above the prompt", () => {
  const previousDocument = globalThis.document;
  globalThis.document = {
    body: { dataset: {} },
    createElement: (tag) => fakeElement(tag),
  };
  try {
    const harness = createChatHarness();
    const rendered = harness.render([
      { role: "user", content: "first" },
      { role: "assistant", content: "answer one", model: "model-a" },
      { role: "user", content: "second" },
      { role: "assistant", content: "answer two", model: "model-b" },
      { role: "user", content: "third" },
      { role: "assistant", content: "answer three", model: "model-b" },
    ]);
    const classes = rendered.map((item) => item.className);
    assert.deepEqual(classes, [
      "message user",
      "message assistant answer",
      "session-divider model-divider",
      "message user",
      "message assistant answer",
      "message user",
      "message assistant answer",
    ]);
    assert.equal(rendered[2].model, "model-b");
    assert.equal(rendered[3].text, "second");
  } finally {
    globalThis.document = previousDocument;
  }
});

test("sending records the chosen model on the prompt before rendering it", async () => {
  const source = await readFile(
    new URL("../../templates/index/modules/chat-send.js", import.meta.url),
    "utf8",
  );
  const selectedIndex = source.indexOf(
    'const selectedModel = String($("chat-model-select").value || "");',
  );
  const assignIndex = source.indexOf(
    "if (selectedModel) userMessage.model = selectedModel;",
  );
  const pushIndex = source.indexOf("messages.push(userMessage);");
  const renderIndex = source.indexOf(
    'addMessage("user", userMessage.content, userMessage, messages.length - 1);',
  );
  assert.ok(selectedIndex >= 0);
  assert.ok(assignIndex > selectedIndex && assignIndex < pushIndex);
  assert.ok(pushIndex < renderIndex);
  assert.ok(source.includes("model: selectedModel,"));
  assert.equal(
    historyMessagePayload({ role: "user", content: "hi", model: "model-b" })
      .model,
    "model-b",
  );
});
