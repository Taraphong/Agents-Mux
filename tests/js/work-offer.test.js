import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import {
  WORK_OFFER_ANSWERED_TTL_MS,
  WORK_OFFER_SECONDS,
  createWorkOffer,
  forgetOfferAnswered,
  rememberOfferAnswered,
  wasOfferAnswered,
} from "../../templates/index/modules/work-offer.js";
import { installWorkOffer } from "../../templates/index/modules/work-offer-page.js";

function memoryStorage() {
  let value = "";
  return {
    getItem: () => value,
    setItem: (_key, next) => {
      value = next;
    },
  };
}

function offerHarness(overrides = {}) {
  let time = 1000;
  const events = [];
  let tick = null;
  const offer = createWorkOffer({
    now: () => time,
    schedule: (fn) => {
      tick = fn;
      return 1;
    },
    cancel: () => {
      tick = null;
    },
    onAccept: () => events.push("accept"),
    onDecline: () => events.push("decline"),
    onExpire: () => events.push("expire"),
    onTick: (seconds) => events.push(`tick:${seconds}`),
    ...overrides,
  });
  return {
    offer,
    events,
    advance(ms) {
      time += ms;
      if (tick) tick();
    },
    get scheduled() {
      return tick;
    },
  };
}

test("declining closes the card and a later accept does nothing", () => {
  const { offer, events } = offerHarness();

  assert.equal(offer.isOpen(), true);
  offer.decline();

  assert.equal(offer.state, "declined");
  assert.equal(offer.isOpen(), false);
  // Accepting after the answer does nothing: the card is already closed. The
  // page itself may continue the chat in chat mode; that is index.js, not the
  // offer lifecycle.
  offer.accept();
  assert.deepEqual(events, ["decline"]);
});

test("an unanswered card expires at 30 seconds and closes itself", () => {
  const { offer, events, advance } = offerHarness();

  advance(WORK_OFFER_SECONDS * 1000 - 1000);
  assert.equal(offer.state, "open");
  assert.equal(offer.remainingSeconds(), 1);

  advance(1000);
  assert.equal(offer.state, "expired");
  assert.equal(offer.isOpen(), false);
  // One expiry, and no repeat once the countdown has stopped.
  advance(5000);
  assert.deepEqual(events, ["tick:1", "expire"]);
});

test("the card stays open while the countdown has time left", () => {
  const { offer, events, advance } = offerHarness();

  advance(10000);
  assert.equal(offer.state, "open");
  assert.equal(offer.isOpen(), true);
  assert.deepEqual(events, ["tick:20"]);
});

test("accepting runs the move once and the timeout can no longer fire", () => {
  const { offer, events, advance } = offerHarness();

  offer.accept();
  assert.equal(offer.state, "accepted");
  assert.equal(offer.isOpen(), false);
  offer.accept();
  advance(WORK_OFFER_SECONDS * 1000 + 5000);
  assert.deepEqual(events, ["accept"]);
});

test("an answered offer stays closed when the chat is opened again", () => {
  const storage = memoryStorage();
  const now = 5_000_000;

  assert.equal(wasOfferAnswered(storage, "chat-a", now), false);
  rememberOfferAnswered(storage, "chat-a", now);
  // Opening the same chat again, even after a reload, finds the answer.
  assert.equal(wasOfferAnswered(storage, "chat-a", now + 2000), true);
  // Another conversation keeps its own question.
  assert.equal(wasOfferAnswered(storage, "chat-b", now + 2000), false);
  // The record expires, so nothing blocks later work on that chat forever.
  assert.equal(
    wasOfferAnswered(storage, "chat-a", now + WORK_OFFER_ANSWERED_TTL_MS + 1),
    false,
  );
  // An answer stamped in the future would never expire, so it is dropped.
  const future = memoryStorage();
  rememberOfferAnswered(future, "chat-a", now);
  assert.equal(wasOfferAnswered(future, "chat-a", now - 2 * 60 * 1000), false);
  // A little clock skew is still trusted.
  assert.equal(wasOfferAnswered(future, "chat-a", now - 1000), true);
  // No conversation, and a storage that refuses writes, ask again or fail safely.
  assert.equal(wasOfferAnswered(storage, null, now), false);
  const broken = {
    getItem() {
      throw new Error("blocked");
    },
    setItem() {
      throw new Error("blocked");
    },
  };
  assert.equal(wasOfferAnswered(broken, "chat-a", now), false);
  rememberOfferAnswered(broken, "chat-a", now);
  assert.equal(wasOfferAnswered(broken, "chat-a", now), false);
});

test("a failed move to work mode lets the user accept again", () => {
  const storage = memoryStorage();
  const now = 7_000_000;

  rememberOfferAnswered(storage, "chat-a", now);
  assert.equal(wasOfferAnswered(storage, "chat-a", now), true);
  forgetOfferAnswered(storage, "chat-a", now + 1000);
  assert.equal(wasOfferAnswered(storage, "chat-a", now + 1000), false);
  // Clearing one chat leaves the others alone, and an unknown chat or a
  // storage that refuses writes never throws.
  rememberOfferAnswered(storage, "chat-b", now);
  forgetOfferAnswered(storage, "chat-a", now + 2000);
  assert.equal(wasOfferAnswered(storage, "chat-b", now + 2000), true);
  forgetOfferAnswered(storage, "chat-missing", now + 2000);
  forgetOfferAnswered(storage, null, now);
  const broken = {
    getItem() {
      throw new Error("blocked");
    },
    setItem() {
      throw new Error("blocked");
    },
  };
  forgetOfferAnswered(broken, "chat-a", now);
});

test("the page clears the answer when the move fails", async () => {
  // performChatHandoff() owns the DOM, so this guards the step that releases a
  // chat whose move failed; without it the chat stayed closed for good.
  const source = await readFile(
    new URL("../../templates/index/modules/work-offer-page.js", import.meta.url),
    "utf8",
  );
  const start = source.indexOf("async function performChatHandoff(");
  const body = source.slice(start, source.indexOf("\nasync function ", start + 1));
  const failure = body.slice(
    body.indexOf("} catch (error) {"),
    body.indexOf("} finally {"),
  );
  assert.ok(
    failure.includes("forgetOfferAnswered("),
    "a failed handoff must clear the answer",
  );
});

test("the countdown reports the seconds left", () => {
  const { offer, events, advance } = offerHarness();

  advance(9000);
  assert.equal(offer.remainingSeconds(), 21);
  assert.equal(events[events.length - 1], "tick:21");
});

function workOfferPageHarness(runtimeOverrides = {}, stateOverrides = {}) {
  const calls = {
    pageMode: [],
    notices: [],
    sent: [],
    invalidated: 0,
    rendered: 0,
  };
  const state = { pageMode: "chat", ...stateOverrides };
  const runtime = {
    messages: [],
    temporaryChat: false,
    chatBusy: false,
    chatHandoffInFlight: false,
    conversationHandoffId: "",
    conversationId: "chat-1",
    conversationTitle: "Chat",
    conversationGeneration: null,
    persistedMessageCount: 0,
    ...runtimeOverrides,
  };
  const panel = installWorkOffer({
    $: () => ({ value: "", focus() {} }),
    t: (key) => key,
    I18N: {},
    state,
    runtime,
    showNotice: (...args) => calls.notices.push(args),
    workHandoffPayload: ({ title, messages, sourceId }) => ({
      title,
      messages,
      source_id: sourceId,
    }),
    createWorkOffer: () => ({}),
    forgetOfferAnswered: () => {},
    rememberOfferAnswered: () => {},
    wasOfferAnswered: () => false,
    pendingHistoryAppends: new Map(),
    flushPendingAppends: async () => {},
    invalidateChatSession: () => {
      calls.invalidated += 1;
    },
    rememberOpenConversation: () => {},
    setConversationTitle: () => {},
    context: {
      reset() {},
      invalidateReport() {},
      refresh() {},
    },
    applyPageMode: (mode) => {
      calls.pageMode.push(mode);
      state.pageMode = mode;
    },
    updateTemporaryIndicator: () => {},
    renderMessages: () => {
      calls.rendered += 1;
    },
    loadHistoryList: async () => {},
    sendChatMessage: async (...args) => {
      calls.sent.push(args);
    },
  });
  return { panel, state, runtime, calls };
}

test("/work opens work mode directly for a fresh chat", async () => {
  const { panel, state, calls } = workOfferPageHarness();

  const result = await panel.moveToWork();

  assert.deepEqual(result, { ok: true });
  assert.deepEqual(calls.pageMode, ["agent"]);
  assert.equal(state.pageMode, "agent");
  assert.equal(calls.sent.length, 0);
});

test("/work refuses a temporary or already moved chat without switching", async () => {
  for (const messages of [[], [{ role: "user", content: "hi" }]]) {
    const temporary = workOfferPageHarness({ messages, temporaryChat: true });
    assert.deepEqual(await temporary.panel.moveToWork(), {
      ok: false,
      reason: "temporary",
    });
    assert.deepEqual(temporary.calls.pageMode, []);
  }
  const freshTemporary = workOfferPageHarness({ temporaryChat: true });
  assert.deepEqual(await freshTemporary.panel.performChatHandoff(), {
    ok: false,
    reason: "temporary",
  });

  const moved = workOfferPageHarness({
    messages: [{ role: "user", content: "hi" }],
    conversationHandoffId: "work-1",
  });
  assert.deepEqual(await moved.panel.moveToWork(), {
    ok: false,
    reason: "already-moved",
  });
  assert.deepEqual(moved.calls.pageMode, []);

  const busy = workOfferPageHarness({
    messages: [{ role: "user", content: "hi" }],
    chatBusy: true,
  });
  assert.deepEqual(await busy.panel.moveToWork(), {
    ok: false,
    reason: "busy",
  });
  assert.deepEqual(busy.calls.pageMode, []);
});

test("the mode switch and applyPageMode refuse work mode for temporary chats", async () => {
  const navigation = await readFile(
    new URL("../../templates/index/modules/navigation-page.js", import.meta.url),
    "utf8",
  );
  assert.ok(
    navigation.includes(
      'view !== "chat" || hasChatContent() || getTemporaryChat()',
    ),
  );
  assert.ok(
    navigation.includes('getTemporaryChat() ? "chat" : mode === "agent" ? "agent" : "chat"'),
  );
  assert.ok(navigation.includes("if (hasChatContent() || getTemporaryChat()) return;"));
});

test("/work carries a started chat into work mode and continues it", async () => {
  const originalFetch = globalThis.fetch;
  const requests = [];
  globalThis.fetch = async (url, options) => {
    requests.push([url, options]);
    return {
      status: 200,
      ok: true,
      json: async () => ({
        id: "work-1",
        created_at: "2026-01-01T00:00:00Z",
        title: "Work",
        generation: "gen-1",
      }),
    };
  };
  const { panel, state, runtime, calls } = workOfferPageHarness({
    messages: [
      { role: "user", content: "fix the bug" },
      { role: "assistant", content: "I can explain it" },
    ],
  });
  try {
    const result = await panel.moveToWork();
    assert.deepEqual(result, { ok: true });
  } finally {
    globalThis.fetch = originalFetch;
  }

  assert.equal(requests.length, 1);
  assert.equal(requests[0][0], "/api/history");
  assert.equal(requests[0][1].method, "POST");
  assert.equal(state.pageMode, "agent");
  assert.deepEqual(calls.pageMode, ["agent"]);
  assert.equal(runtime.conversationId, "work-1");
  assert.equal(runtime.temporaryChat, false);
  assert.deepEqual(calls.sent, [
    ["chat.handoffContinue", null, null, { hidden: true }],
  ]);
  assert.deepEqual(calls.notices, [["chat.handoffDone"]]);
});
