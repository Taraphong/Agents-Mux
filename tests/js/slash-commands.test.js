import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import { installSlashCommands } from "../../templates/index/modules/slash-commands.js";

class FakeElement {
  constructor() {
    this.children = [];
    this.hidden = true;
    this.textContent = "";
    this.value = "";
    this.className = "";
    this.dataset = {};
    this.attributes = {};
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this._innerHTML = "";
  }

  set innerHTML(value) {
    this._innerHTML = value;
    if (!value) this.children = [];
  }

  get innerHTML() {
    return this._innerHTML;
  }

  append(...children) {
    this.children.push(...children);
  }

  appendChild(child) {
    this.children.push(child);
  }

  setAttribute(name, value) {
    this.attributes[name] = value;
  }

  focus() {}

  requestSubmit() {}
}

function makePanel() {
  const elements = {
    input: new FakeElement(),
    "slash-menu": new FakeElement(),
    messages: new FakeElement(),
    "skill-chip": new FakeElement(),
    "chat-form": new FakeElement(),
  };
  globalThis.document = {
    createElement: () => new FakeElement(),
  };
  const calls = {
    newChat: [],
    compact: 0,
    resize: 0,
    sendState: 0,
    moveToWork: 0,
  };
  let conversationStarted = false;
  let workMode = false;
  let temporaryChat = false;
  let moveResult = { ok: true };
  const panel = installSlashCommands({
    $: (id) => elements[id],
    t: (key, vars) =>
      vars && Object.keys(vars).length
        ? `${key}:${JSON.stringify(vars)}`
        : key,
    startNewChat: (mode) => calls.newChat.push(mode),
    compactContext: async () => {
      calls.compact += 1;
      return true;
    },
    getCurrentLanguage: () => "en",
    resizeInput: () => {
      calls.resize += 1;
    },
    updateSendState: () => {
      calls.sendState += 1;
    },
    hasConversationStarted: () => conversationStarted,
    isWorkMode: () => workMode,
    isTemporaryChat: () => temporaryChat,
    moveToWork: async () => {
      calls.moveToWork += 1;
      return moveResult;
    },
  });
  return {
    panel,
    elements,
    calls,
    setConversationStarted: (value) => {
      conversationStarted = value;
    },
    setWorkMode: (value) => {
      workMode = Boolean(value);
    },
    setTemporaryChat: (value) => {
      temporaryChat = Boolean(value);
    },
    setMoveResult: (value) => {
      moveResult = value;
    },
  };
}

function resultTexts(elements) {
  return elements.messages.children.map(
    (message) => message.children[1]?.textContent || "",
  );
}

function slashUsages(elements) {
  return elements["slash-menu"].children.map(
    (item) => item.children[0].textContent,
  );
}

test("a fresh chat offers the supported commands without /clear or /compact", () => {
  const { panel, elements } = makePanel();

  elements.input.value = "/";
  panel.updateSlashMenu();

  assert.equal(elements["slash-menu"].hidden, false);
  assert.deepEqual(slashUsages(elements), [
    "/ping",
    "/skill <name> [prompt]",
    "/skills",
    "/work",
  ]);
});

test("the slash menu adds /clear and /compact once the chat has started", () => {
  const { panel, elements, setConversationStarted } = makePanel();

  setConversationStarted(true);
  elements.input.value = "/";
  panel.updateSlashMenu();

  assert.deepEqual(slashUsages(elements), [
    "/clear",
    "/compact",
    "/ping",
    "/skill <name> [prompt]",
    "/skills",
    "/work",
  ]);
});

test("/work is offered only in chat mode", () => {
  const { panel, elements, setWorkMode } = makePanel();

  setWorkMode(true);
  elements.input.value = "/";
  panel.updateSlashMenu();

  assert.deepEqual(slashUsages(elements), [
    "/ping",
    "/skill <name> [prompt]",
    "/skills",
  ]);

  elements.input.value = "/wo";
  panel.updateSlashMenu();
  assert.equal(elements["slash-menu"].hidden, true);

  setWorkMode(false);
  elements.input.value = "/wo";
  panel.updateSlashMenu();
  assert.deepEqual(slashUsages(elements), ["/work"]);
});

test("/work is hidden and refused in a temporary chat", async () => {
  const { panel, elements, calls, setTemporaryChat } = makePanel();

  setTemporaryChat(true);
  elements.input.value = "/";
  panel.updateSlashMenu();
  assert.deepEqual(slashUsages(elements), [
    "/ping",
    "/skill <name> [prompt]",
    "/skills",
  ]);
  elements.input.value = "/work";
  panel.updateSlashMenu();
  assert.equal(elements["slash-menu"].hidden, true);

  const result = await panel.runSlashCommand("/work");
  assert.equal(result.handled, true);
  assert.equal(calls.moveToWork, 0);
  assert.deepEqual(resultTexts(elements), ["slash.workTemporary"]);
});

test("/work moves to work mode from chat and does not add a command result", async () => {
  const { panel, elements, calls } = makePanel();

  const result = await panel.runSlashCommand("/work");

  assert.equal(result.handled, true);
  assert.equal(calls.moveToWork, 1);
  assert.deepEqual(resultTexts(elements), []);
});

test("/work reports why it cannot move and stays out of work mode", async () => {
  const { panel, elements, calls, setMoveResult, setWorkMode } = makePanel();

  for (const [reason, key] of [
    ["temporary", "slash.workTemporary"],
    ["busy", "slash.workBusy"],
    ["already-moved", "slash.workAlreadyMoved"],
    ["failed", "chat.handoffFailed"],
  ]) {
    setMoveResult({ ok: false, reason });
    elements.messages.children = [];
    const result = await panel.runSlashCommand("/work");

    assert.equal(result.handled, true);
    assert.deepEqual(resultTexts(elements), [key]);
  }

  setMoveResult({ ok: false, reason: "reported" });
  elements.messages.children = [];
  await panel.runSlashCommand("/work");
  assert.deepEqual(resultTexts(elements), []);

  setWorkMode(true);
  const before = calls.moveToWork;
  const blocked = await panel.runSlashCommand("/work");
  assert.equal(blocked.handled, true);
  assert.equal(calls.moveToWork, before);
  assert.deepEqual(resultTexts(elements), ["slash.workChatOnly"]);
});

test("removed slash commands are rejected as unknown commands", async () => {
  const { panel, elements } = makePanel();

  for (const command of [
    "/help",
    "/new",
    "/temp",
    "/model gpt-x",
    "/models",
    "/status",
    "/fallback gpt-x",
    "/context",
    "/code-review",
  ]) {
    const result = await panel.runSlashCommand(command);
    assert.equal(result.handled, true);
    assert.equal(result.keepInput, true);
  }
  const texts = resultTexts(elements);
  assert.equal(texts.length, 9);
  assert.ok(texts.every((text) => text.startsWith("slash.unknown:")));
});

test("clear starts a new chat and reports the result", async () => {
  const { panel, elements, calls } = makePanel();

  const result = await panel.runSlashCommand("/clear");

  assert.equal(result.handled, true);
  assert.deepEqual(calls.newChat, ["new"]);
  assert.deepEqual(resultTexts(elements), ["slash.clearDone"]);
});

test("compact delegates to the context compaction helper", async () => {
  const { panel, calls } = makePanel();

  const result = await panel.runSlashCommand("/compact");

  assert.equal(result.handled, true);
  assert.equal(calls.compact, 1);
});

test("ping measures the status endpoint", async () => {
  const { panel, elements } = makePanel();
  const originalFetch = globalThis.fetch;
  const requests = [];
  globalThis.fetch = async (url) => {
    requests.push(String(url));
    return { ok: true, json: async () => ({ ready: true }) };
  };
  try {
    const result = await panel.runSlashCommand("/ping");

    assert.equal(result.handled, true);
    assert.deepEqual(requests, ["/api/status?lang=en"]);
    assert.ok(resultTexts(elements)[0].startsWith("slash.pingResult:"));
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("skills command lists the available skills", async () => {
  const { panel, elements } = makePanel();
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => ({
    ok: true,
    json: async () => ({
      available_skills: [{ name: "tester" }, { name: "reviewer" }],
      skills: [],
    }),
  });
  try {
    const result = await panel.runSlashCommand("/skills");

    assert.equal(result.handled, true);
    const text = resultTexts(elements)[0];
    assert.ok(text.includes("slash.skillsTitle"));
    assert.ok(text.includes("/skill tester"));
    assert.ok(text.includes("/skill reviewer"));
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("skill applies to the next message until the turn consumes it", async () => {
  const { panel, elements } = makePanel();
  panel.availableSkills = ["tester", "reviewer"];
  panel.setDefaultSkills([]);

  const missing = await panel.runSlashCommand("/skill missing");
  assert.equal(missing.handled, true);
  assert.ok(resultTexts(elements)[0].startsWith("slash.skillMissing:"));

  const pending = await panel.runSlashCommand("/skill reviewer");
  assert.equal(pending.handled, true);
  assert.equal(panel.pendingSkill, "reviewer");
  assert.equal(elements["skill-chip"].hidden, false);
  assert.equal(elements["skill-chip"].textContent, "🧩 reviewer ×");

  panel.clearPendingSkill();
  assert.equal(panel.pendingSkill, null);
  assert.equal(elements["skill-chip"].hidden, true);
});

test("typing /skill suggests matching skills with their descriptions", async () => {
  const { panel, elements } = makePanel();
  const originalFetch = globalThis.fetch;
  const requests = [];
  globalThis.fetch = async (url) => {
    requests.push(String(url));
    return {
      ok: true,
      json: async () => ({
        available_skills: [
          { name: "tester", description: "Runs the test suite" },
          { name: "reviewer", description: "Reviews a change" },
        ],
        skills: [],
      }),
    };
  };
  try {
    elements.input.value = "/skill ";
    await panel.updateSlashMenu();

    assert.equal(elements["slash-menu"].hidden, false);
    assert.deepEqual(
      elements["slash-menu"].children.map((item) => item.children[0].textContent),
      ["/skill tester", "/skill reviewer"],
    );
    assert.equal(
      elements["slash-menu"].children[0].children[1].textContent,
      "Runs the test suite",
    );

    elements.input.value = "/skill rev";
    await panel.updateSlashMenu();

    assert.deepEqual(
      elements["slash-menu"].children.map((item) => item.children[0].textContent),
      ["/skill reviewer"],
    );
    assert.deepEqual(requests, ["/api/settings"]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("dismissing a pending skill refresh does not reopen the slash menu", async () => {
  const { panel, elements } = makePanel();
  const originalFetch = globalThis.fetch;
  let release;
  globalThis.fetch = async () => {
    await new Promise((resolve) => {
      release = resolve;
    });
    return {
      ok: true,
      json: async () => ({
        available_skills: [{ name: "tester", description: "Runs tests" }],
        skills: [],
      }),
    };
  };
  try {
    elements.input.value = "/skill ";
    const pending = panel.updateSlashMenu();
    await new Promise((resolve) => setImmediate(resolve));
    panel.handleSlashKeydown({
      key: "Escape",
      preventDefault() {},
    });
    release();
    await pending;
    assert.equal(elements["slash-menu"].hidden, true);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("settings-loaded skills keep short descriptions in the /skill menu", async () => {
  const { panel, elements } = makePanel();
  const longText =
    "This description keeps going and going without a period ".repeat(4).trim();

  panel.availableSkills = [
    { name: "tester", description: "Runs the test suite. Use before merging." },
    { name: "long-skill", description: longText },
  ];
  elements.input.value = "/skill ";
  await panel.updateSlashMenu();

  const descriptions = elements["slash-menu"].children.map(
    (item) => item.children[1].textContent,
  );
  assert.deepEqual(descriptions[0], "Runs the test suite.");
  assert.ok(descriptions[1].endsWith("…"));
  assert.ok(descriptions[1].length <= 120);
  assert.deepEqual(panel.availableSkills, ["tester", "long-skill"]);
});

test("selecting /skill and a skill suggestion fills the input", async () => {
  const { panel, elements } = makePanel();
  panel.availableSkills = ["tester", "reviewer"];

  elements.input.value = "/skill";
  await panel.updateSlashMenu();
  const skillIndex = elements["slash-menu"].children.findIndex(
    (item) => item.children[0].textContent === "/skill <name> [prompt]",
  );
  panel.applySlashSuggestion(skillIndex);
  await Promise.resolve();

  assert.equal(elements.input.value, "/skill ");
  assert.deepEqual(
    elements["slash-menu"].children.map((item) => item.children[0].textContent),
    ["/skill tester", "/skill reviewer"],
  );

  elements.input.value = "/skill rev";
  await panel.updateSlashMenu();
  panel.applySlashSuggestion(0);

  assert.equal(elements.input.value, "/skill reviewer ");
  assert.equal(elements["slash-menu"].hidden, true);
});

test("an exact skill suggestion submits with Enter instead of adding a space", async () => {
  const { panel, elements } = makePanel();
  panel.availableSkills = ["tester", "reviewer"];
  let submitted = 0;
  elements["chat-form"].requestSubmit = () => {
    submitted += 1;
  };

  elements.input.value = "/skill reviewer";
  await panel.updateSlashMenu();
  let prevented = false;
  const handled = panel.handleSlashKeydown({
    key: "Enter",
    shiftKey: false,
    preventDefault: () => {
      prevented = true;
    },
  });

  assert.equal(handled, true);
  assert.equal(prevented, true);
  assert.equal(submitted, 1);
  assert.equal(elements["slash-menu"].hidden, true);
});

test("skill with a prompt sends that skill for one turn", async () => {
  const { panel, elements } = makePanel();
  panel.availableSkills = ["tester", "reviewer"];
  panel.setDefaultSkills([]);

  const result = await panel.runSlashCommand("/skill TESTER hello world");

  assert.deepEqual(result, {
    send: true,
    prompt: "hello world",
    skills: ["tester"],
    skill: "tester",
  });
  assert.equal(panel.pendingSkill, null);
  assert.equal(resultTexts(elements).length, 0);

  const usage = await panel.runSlashCommand("/skill");
  assert.equal(usage.handled, true);
  assert.deepEqual(resultTexts(elements), ["slash.skillUsage"]);
});

test("slash menu rows handle pointer and keyboard clicks", async () => {
  const composer = await readFile(
    new URL("../../templates/index/modules/composer-page.js", import.meta.url),
    "utf8",
  );
  assert.ok(composer.includes('addEventListener("mousedown", chooseSlashSuggestion)'));
  assert.ok(composer.includes('addEventListener("click", chooseSlashSuggestion)'));
  assert.ok(composer.includes('if (event.type === "mousedown") event.preventDefault()'));
});
