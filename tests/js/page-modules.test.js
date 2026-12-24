import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import { ACTIVE_TURN_FUTURE_TOLERANCE_MS, ACTIVE_TURN_TTL_MS, forgetActiveTurn, normalizeActiveTurns, rememberActiveTurn, resumeCandidate } from "../../templates/index/modules/active-turn.js";
import { installLanguageAwareFetch } from "../../templates/index/modules/api.js";
import { attachmentExtension, attachmentKind, attachmentSize } from "../../templates/index/modules/chat.js";
import { createHistoryTitleActions, historyMessagePayload, isAutomaticUserPrompt, isSavedAnswer, normalizeConversationTitle, workHandoffPayload } from "../../templates/index/modules/history.js";
import { I18N, setCurrentLanguage, t } from "../../templates/index/modules/i18n.js";
import { liveModelChoices, resolveSettingsBaseUrl, resolveSettingsProvider, visibleChatProviders } from "../../templates/index/modules/settings.js";
import { scheduleRetryText, schedulesSignature } from "../../templates/index/modules/schedules.js";
import { createViewRefresh } from "../../templates/index/modules/view-refresh.js";
import { createLiveUpdates } from "../../templates/index/modules/live.js";
import { liveTransition, pendingApprovalPrompt, pendingApprovals, runningTurnFor } from "../../templates/index/modules/live-state.js";
import { createPromptHistory } from "../../templates/index/modules/prompt-history.js";
import {
  markSeen,
  parseSeen,
  seedSeen,
  unreadIds,
} from "../../templates/index/modules/history-seen.js";

test("a running turn is stored so a reload can attach to it", () => {
  const now = 1_000_000;
  let turns = rememberActiveTurn([], { turn_id: "first", conversation_id: "chat-a", kind: "agent", started_at: now - 5000 }, now);
  turns = rememberActiveTurn(turns, { turn_id: "second", conversation_id: "chat-b", kind: "chat", started_at: now - 1000 }, now);
  // Each conversation only resumes its own turn, newest first when several exist.
  assert.deepEqual(resumeCandidate(turns, "chat-a", now), { turn_id: "first", conversation_id: "chat-a", kind: "agent", started_at: now - 5000 });
  assert.equal(resumeCandidate(turns, "chat-c", now), null);
  assert.equal(resumeCandidate(turns, null, now), null);
  assert.deepEqual(forgetActiveTurn(turns, "first", now).map((turn) => turn.turn_id), ["second"]);
  // A finished turn is forgotten; an entry without a turn id is not trusted.
  assert.deepEqual(normalizeActiveTurns([{ conversation_id: "chat-a" }, { turn_id: "kept", started_at: now }], now), [
    { turn_id: "kept", conversation_id: null, kind: "chat", started_at: now },
  ]);
  // Entries expire so a server restart cannot leave the page waiting forever.
  assert.deepEqual(normalizeActiveTurns(turns, now + ACTIVE_TURN_TTL_MS + 1), []);
  // A marker stamped in the future would never expire, so it is dropped.
  assert.deepEqual(normalizeActiveTurns([{ turn_id: "ahead", started_at: now + ACTIVE_TURN_FUTURE_TOLERANCE_MS + 1 }], now), []);
  // A little clock skew is still trusted.
  assert.equal(normalizeActiveTurns([{ turn_id: "skew", started_at: now + 1000 }], now).length, 1);
  // Remembering the same turn again replaces it instead of duplicating it.
  assert.equal(rememberActiveTurn(turns, { turn_id: "first", conversation_id: "chat-a", kind: "agent", started_at: now }, now).length, 2);
});

test("a late duplicate answer is not added to a reopened conversation", () => {
  const saved = [
    { role: "user", content: "summarise this" },
    { role: "assistant", content: "A short summary." },
  ];
  // The reopened page already saved this answer, so the original request stops.
  assert.equal(isSavedAnswer(saved, "A short summary."), true);
  assert.equal(isSavedAnswer(saved, "A different answer."), false);
  // Only a finished assistant reply counts, and an empty transcript has none.
  assert.equal(isSavedAnswer([{ role: "user", content: "A short summary." }], "A short summary."), false);
  assert.equal(isSavedAnswer([], "A short summary."), false);
});

test("opening a conversation reattaches its running turn", async () => {
  // openConversation() owns the DOM, so this guards the call that made the
  // waiting animation come back; the rest of the page code is not testable here.
  const source = await readFile(
    new URL("../../templates/index/modules/history.js", import.meta.url),
    "utf8",
  );
  const start = source.indexOf("async function openConversation(");
  const body = source.slice(start, source.indexOf("\nasync function ", start + 1));
  assert.ok(body.includes("resumeActiveTurn()"), "openConversation must call resumeActiveTurn()");
});

test("shift-delete removes a history row without the confirmation dialog", async () => {
  const source = await readFile(
    new URL("../../templates/index/modules/history.js", import.meta.url),
    "utf8",
  );
  assert.ok(source.includes('aria-keyshortcuts="Shift+Delete"'));
  assert.ok(source.includes("void deleteHistoryImmediately(id)"));
  assert.ok(source.includes("void deleteHistoryImmediately(row.dataset.historyRow)"));
});

test("shift-delete refuses a second request while one deletion is in flight", async () => {
  const source = await readFile(
    new URL("../../templates/index/modules/history.js", import.meta.url),
    "utf8",
  );
  // Both the Shift-click and the keyboard handler call deleteHistoryImmediately,
  // so one guard covers both callers. The ID is held while the request runs and
  // released in a finally so a failed deletion stays retryable.
  const start = source.indexOf("async function deleteHistoryImmediately(");
  assert.ok(start >= 0, "deleteHistoryImmediately must exist");
  const body = source.slice(
    start,
    source.indexOf("\nasync function ", start + 1),
  );
  assert.ok(body.includes("pendingHistoryDeletions.has(id)"), "must guard pending ID");
  assert.ok(body.includes("pendingHistoryDeletions.add(id)"), "must track pending ID");
  assert.ok(body.includes("finally"), "must release the ID in a finally block");
  assert.ok(body.includes("pendingHistoryDeletions.delete(id)"), "must release the ID");
  assert.ok(body.includes("await deleteHistory(id)"), "must still perform the delete");
});

test("translations switch language and interpolate values", () => {
  const storage = { value: "", getItem() { return this.value; }, setItem(_key, value) { this.value = value; } };
  assert.equal(setCurrentLanguage("th", storage), "th");
  assert.equal(t("chat.typingElapsed", { seconds: 4 }), "· 4 วิ");
  assert.equal(setCurrentLanguage("xx", storage), "en");
  assert.ok(I18N.en["chat.typingElapsed"]);
});

test("API fetch adds language only to API requests", async () => {
  setCurrentLanguage("th", { setItem() {} });
  const calls = [];
  const host = { fetch: async (...args) => { calls.push(args); return "ok"; }, Request };
  installLanguageAwareFetch(host);
  await host.fetch("/api/settings");
  await host.fetch("/static/file.js");
  assert.equal(new Headers(calls[0][1].headers).get("X-Interface-Language"), "th");
  assert.equal(calls[1][1], undefined);
});

test("chat attachment metadata is classified without a DOM", () => {
  assert.equal(attachmentExtension("folder/Example.PY"), "py");
  assert.equal(attachmentKind({ mime_type: "image/png" }), "image");
  assert.equal(attachmentKind({ content: "print(1)", name: "run.py" }), "code");
  assert.equal(attachmentSize({ content: "hé" }), 3);
});

test("history title and payload helpers preserve durable fields and image bytes", () => {
  assert.equal(normalizeConversationTitle("  hello\n world  "), "hello world");
  assert.equal(normalizeConversationTitle(" "), null);
  assert.deepEqual(historyMessagePayload({ role: "user", attachment: { name: "x.png", data: "bytes" }, approval_deadline: 12 }), { role: "user", attachment: { name: "x.png", data: "bytes" } });
  assert.deepEqual(historyMessagePayload({ role: "user", attachment: { name: "x.pdf", mime_type: "application/pdf", data: "bytes" } }), { role: "user", attachment: { name: "x.pdf", mime_type: "application/pdf" } });
  // An automatic continuation turn keeps its hidden marker so a reload does
  // not put it back in the transcript.
  assert.deepEqual(historyMessagePayload({ role: "user", content: "continue", hidden: true }), { role: "user", content: "continue", hidden: true });
});

test("a chat handoff becomes an agent record with a durable copy of the context", () => {
  const messages = [
    { role: "user", content: "plan this", attachment: { name: "x.png", data: "bytes" } },
    { role: "assistant", content: "here is a plan", approval_deadline: 12 },
  ];
  const payload = workHandoffPayload({ title: "  Plan\n the work  ", messages });
  assert.equal(payload.kind, "agent");
  assert.equal(payload.title, "Plan the work");
  assert.deepEqual(payload.messages, [
    { role: "user", content: "plan this", attachment: { name: "x.png", data: "bytes" } },
    { role: "assistant", content: "here is a plan" },
  ]);
  // The open chat keeps its own messages untouched.
  assert.equal(messages[0].attachment.data, "bytes");
  // The handoff is a snapshot: later turns in the old chat cannot leak into it.
  messages.push({ role: "user", content: "later turn" });
  assert.equal(payload.messages.length, 2);
  assert.deepEqual(workHandoffPayload(), { kind: "agent", title: null, messages: [] });
  // The source chat is named so the server can mark it as moved, and a payload
  // without a source carries no field at all.
  const moved = workHandoffPayload({ title: "Plan", messages, sourceId: "chat-1" });
  assert.equal(moved.source_id, "chat-1");
  assert.equal("source_id" in workHandoffPayload({ title: "Plan", messages }), false);
  assert.equal("source_id" in workHandoffPayload({ title: "Plan", messages, sourceId: "" }), false);
});

test("old page-written continuation prompts stay hidden", () => {
  assert.equal(
    isAutomaticUserPrompt(I18N.en["chat.handoffContinue"], I18N),
    true,
  );
  assert.equal(
    isAutomaticUserPrompt(I18N.th["chat.workOfferContinue"], I18N),
    true,
  );
  assert.equal(isAutomaticUserPrompt("Please write a test.", I18N), false);
  assert.equal(isAutomaticUserPrompt("", I18N), false);
});

test("history title actions keep user changes and fall back to the prompt", async () => {
  const requests = [];
  let id = "chat-1", title = "first prompt", loaded = 0;
  const actions = createHistoryTitleActions({
    fetcher: async (url, options) => { requests.push({ url, options }); return url === "/api/history/title" ? { ok: false } : { ok: true }; },
    model: () => "model", language: () => "th", conversationId: () => id,
    conversationTitle: () => title, setConversationTitle: (value) => { title = value; },
    loadHistoryList: async () => { loaded += 1; },
  });
  await actions.refreshTitleAfterPromptEdit(id, "edited prompt", "first prompt");
  assert.equal(title, "edited prompt");
  assert.equal(requests.length, 2);
  assert.equal(JSON.parse(requests[0].options.body).lang, "th");
  assert.equal(loaded, 1);
});

test("the chat model picker lists ticked providers and keyed defaults", () => {
  const catalog = ["openai", "gemini", "anthropic", "ollama"];
  // Ticked providers are listed in catalog order after the active one, even
  // before a model list request succeeds for them.
  assert.deepEqual(
    visibleChatProviders({
      activeProvider: "openai",
      visibleProviders: ["gemini", "anthropic"],
      keyProviders: ["openai", "gemini", "anthropic"],
      catalog,
    }),
    ["openai", "gemini", "anthropic"],
  );
  // With no explicit tick, only providers with a key are asked for models,
  // so the picker never queries the whole catalog.
  assert.deepEqual(
    visibleChatProviders({
      activeProvider: "openai",
      visibleProviders: [],
      keyProviders: ["openai", "gemini"],
      catalog,
    }),
    ["openai", "gemini", "ollama"],
  );
  // A ticked local server is listed even without an API key.
  assert.deepEqual(
    visibleChatProviders({
      activeProvider: "openai",
      visibleProviders: ["ollama"],
      keyProviders: ["openai"],
      catalog,
    }),
    ["openai", "ollama"],
  );
});

test("the model and thinking picker is a centered dialog outside the composer", async () => {
  const index = await readFile(
    new URL("../../templates/index/index.html", import.meta.url),
    "utf8",
  );
  const chat = await readFile(
    new URL("../../templates/index/partials/chat.html", import.meta.url),
    "utf8",
  );
  const css = await readFile(
    new URL("../../templates/index/index.css", import.meta.url),
    "utf8",
  );
  // The dialog sits at body level so the composer's backdrop-filter cannot
  // become its containing block and pull it away from the screen center.
  assert.ok(!chat.includes('id="chat-model-menu"'));
  assert.ok(index.includes('id="chat-model-menu"'));
  assert.ok(index.includes('aria-labelledby="chat-model-dialog-title"'));
  assert.ok(index.includes('id="chat-thinking-menu"'));
  assert.ok(css.includes(".model-dialog-backdrop[hidden]"));
  assert.ok(css.includes(".model-dialog {"));
});

test("settings normalizers select safe defaults and keep custom URLs empty", () => {
  const urls = { openai: "https://api.example", gemini: "https://gemini.example" };
  assert.equal(resolveSettingsProvider(null), "openai");
  assert.equal(resolveSettingsBaseUrl({ provider: "custom" }, urls), "");
  assert.equal(resolveSettingsBaseUrl({ provider: "gemini" }, urls), urls.gemini);
  assert.deepEqual(liveModelChoices(["gemini-live", "gemini-transcribe"], "", "gemini-old"), ["gemini-live"]);
  assert.deepEqual(liveModelChoices([], "", "gemini-old"), ["gemini-old"]);
});

test("a view refresh polls only on its own visible view", () => {
  let callback, clears = 0, calls = 0, view = "chat", hidden = false;
  const refresh = createViewRefresh({
    view: "schedule",
    refresh: () => { calls += 1; }, activeView: () => view, isHidden: () => hidden,
    setIntervalFn: (fn) => { callback = fn; return 7; }, clearIntervalFn: (id) => { assert.equal(id, 7); clears += 1; },
  });
  refresh.start(); callback(); assert.equal(calls, 0);
  view = "schedule"; callback(); assert.equal(calls, 1);
  hidden = true; callback(); assert.equal(calls, 1);
  hidden = false; refresh.onVisibilityChange(); assert.equal(calls, 2);
  refresh.stop(); assert.equal(clears, 1);
  assert.equal(schedulesSignature([{ id: "a", last_run_at: "old" }]), schedulesSignature([{ id: "a", last_run_at: "new" }]));
});

test("prompt history recalls per conversation and restores the draft", () => {
  let conversationId = null;
  let sessionToken = 1;
  const input = {
    value: "draft",
    selectionStart: 5,
    selectionEnd: 5,
    setSelectionRange(start, end) {
      this.selectionStart = start;
      this.selectionEnd = end;
    },
  };
  const history = createPromptHistory({
    getInput: () => input,
    getConversationId: () => conversationId,
    getSessionToken: () => sessionToken,
    resizeInput: () => {},
    updateSendState: () => {},
  });
  history.remember("first");
  history.remember("second");
  assert.equal(history.recall(1), true);
  assert.equal(input.value, "second");
  assert.equal(history.recall(1), true);
  assert.equal(input.value, "first");
  assert.equal(history.recall(-1), true);
  assert.equal(input.value, "second");
  assert.equal(history.recall(-1), true);
  assert.equal(input.value, "draft");
  conversationId = "chat-1";
  history.seed([{ role: "user", content: "saved" }, { role: "assistant", content: "answer" }]);
  input.value = "new";
  input.selectionStart = 3;
  input.selectionEnd = 3;
  assert.equal(history.recall(1), true);
  assert.equal(input.value, "saved");
  sessionToken += 1;
  conversationId = null;
  input.value = "fresh";
  assert.equal(history.recall(1), false);
});

test("live changes merge into one refresh and a dropped stream reconnects", () => {
  const listeners = {};
  const changes = [];
  const timers = [];
  let opens = 0;
  let closes = 0;
  const source = {
    addEventListener(type, fn) { listeners[type] = fn; },
    close() { closes += 1; },
    onerror: null,
  };
  const updates = createLiveUpdates({
    connect: () => { opens += 1; return source; },
    onChange: (change) => changes.push(change),
    setTimeoutFn: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
    clearTimeoutFn: () => {},
    reconnectMs: 4000,
    debounceMs: 250,
  });
  updates.start();
  updates.start();
  assert.equal(opens, 1);
  // Two changes from one turn cause one refresh with both views.
  listeners.change({ data: JSON.stringify({ revision: 3, topics: ["usage"] }) });
  listeners.change({ data: JSON.stringify({ revision: 4, topics: ["history"] }) });
  assert.equal(changes.length, 0);
  timers.find((timer) => timer.ms === 250).fn();
  assert.deepEqual(changes.at(-1), { revision: 4, topics: ["usage", "history"] });
  // A damaged event still means "something changed", so the open view refreshes.
  listeners.change({ data: "not json" });
  timers.filter((timer) => timer.ms === 250).at(-1).fn();
  assert.deepEqual(changes.at(-1), { revision: 0, topics: [] });
  // A dropped stream closes and opens again after the delay.
  source.onerror();
  assert.equal(closes, 1);
  timers.filter((timer) => timer.ms === 4000).at(-1).fn();
  assert.equal(opens, 2);
  // A change made while the stream was down is not replayed, so a page that
  // reconnects reads its open view again once the stream is back.
  source.onopen();
  timers.filter((timer) => timer.ms === 250).at(-1).fn();
  assert.deepEqual(changes.at(-1), { revision: 0, topics: [] });
  updates.stop();
  assert.equal(closes, 2);
});

test("live state finds running work and only unexpired approvals", () => {
  const now = 1_700_000_000_000;
  const turns = [{ conversation_id: "chat-1", kind: "agent", started_at: 1 }];
  assert.equal(runningTurnFor(turns, "chat-1")?.kind, "agent");
  assert.equal(runningTurnFor(turns, "chat-2"), null);
  assert.equal(runningTurnFor(turns, null), null);
  const approvals = pendingApprovals(
    [
      { conversation_id: "chat-1", tool: "run_command", expires_at: now / 1000 + 60 },
      { conversation_id: "chat-2", tool: "write_file", expires_at: now / 1000 - 60 },
      { tool: "no-id" },
    ],
    now,
  );
  assert.deepEqual(approvals.map((item) => item.conversation_id), ["chat-1"]);
  // A turn that ran before and is gone now counts as finished, once.
  const change = liveTransition(
    { turns, approvals: [] },
    { turns: [], approvals: [{ conversation_id: "chat-1", tool: "run_command" }] },
  );
  assert.deepEqual(change.finished, ["chat-1"]);
  assert.equal(change.approvals, 1);
  // Nothing moved: no notice.
  const quiet = liveTransition({ turns, approvals: [] }, { turns, approvals: [] });
  assert.deepEqual(quiet.finished, []);
  assert.equal(quiet.approvals, 0);
});

test("a waiting approval prompt holds the queue until answered or expired", () => {
  const now = 1_700_000_000_000;
  const prompt = {
    role: "assistant",
    tool_request: { name: "run_command", arguments: { command: "git status" } },
    approval_id: "approval-1",
    approval_deadline: now + 60_000,
  };
  // Every prompt still waiting counts, not only the last message.
  const older = { ...prompt, approval_id: "approval-old", approval_deadline: now + 30_000 };
  assert.deepEqual(
    pendingApprovalPrompt([older, { role: "user", content: "ls" }, { role: "assistant", content: "done" }], now),
    { approvalId: "approval-old" },
  );
  assert.deepEqual(pendingApprovalPrompt([prompt], now), { approvalId: "approval-1" });
  // The newest waiting prompt is the one reported.
  const newer = { ...prompt, approval_id: "approval-new" };
  assert.deepEqual(pendingApprovalPrompt([older, newer], now), { approvalId: "approval-new" });
  // An answered prompt cleared its token; an expired one is no longer waiting.
  assert.equal(pendingApprovalPrompt([{ ...prompt, approval_id: "" }], now), null);
  assert.equal(pendingApprovalPrompt([{ ...prompt, approval_deadline: now - 1 }], now), null);
  // Without a stored deadline the prompt is still offered.
  assert.deepEqual(pendingApprovalPrompt([{ ...prompt, approval_deadline: undefined }], now), {
    approvalId: "approval-1",
  });
  assert.equal(pendingApprovalPrompt([], now), null);
  assert.equal(pendingApprovalPrompt(null, now), null);
});

test("history seen marks only conversations that changed on another device", () => {
  // A damaged stored value starts over instead of throwing.
  assert.deepEqual(parseSeen("{oops"), { ready: false, items: {} });
  const items = [
    { id: "a", updated_at: "2026-01-01T10:00:00" },
    { id: "b", updated_at: "2026-01-01T09:00:00" },
  ];
  // An empty list does not become the baseline, or every later conversation
  // would show as unread.
  assert.deepEqual(seedSeen({ ready: false, items: {} }, []), {
    ready: false,
    items: {},
  });
  const first = seedSeen({ ready: false, items: {} }, items);
  assert.equal(first.ready, true);
  // The first load leaves no conversation unread.
  assert.deepEqual([...unreadIds(first, items, null)], []);
  // Another device updates "b"; "a" stays read.
  const later = items.map((item) =>
    item.id === "b" ? { ...item, updated_at: "2026-01-01T11:00:00" } : item,
  );
  assert.deepEqual([...unreadIds(first, later, "a")], ["b"]);
  // The open conversation is never marked unread.
  assert.deepEqual([...unreadIds(first, later, "b")], []);
  // Marking read returns the same object when nothing changed.
  const marked = markSeen(first, "b", "2026-01-01T11:00:00");
  assert.notEqual(marked, first);
  assert.equal(markSeen(marked, "b", "2026-01-01T11:00:00"), marked);
  assert.deepEqual([...unreadIds(marked, later, "a")], []);
  // A conversation created after the first visit is unread.
  const fresh = [...later, { id: "c", updated_at: "2026-01-01T12:00:00" }];
  assert.deepEqual([...unreadIds(marked, fresh, "a")], ["c"]);
  // Round trip through storage keeps the same state.
  assert.deepEqual(parseSeen(JSON.stringify(marked)), marked);
});

test("retry labels use the pending local run time and hide expired jobs", () => {
  process.env.TZ = "Asia/Bangkok";
  const now = Date.parse("2026-11-25T23:02:00Z");
  const translate = (key, vars) => key === "schedule.retryAt" ? `Retry at ${vars.time}` : key;
  assert.equal(scheduleRetryText({ retry_at: "2026-11-26T06:07:00+07:00" }, translate, now), "Retry at 06:07");
  assert.equal(scheduleRetryText({ retry_at: "2026-11-26T06:07:00+07:00" }, translate, now + 10 * 60_000), "");
  assert.equal(scheduleRetryText({ retry_at: "yesterday" }, translate, now), "");
  assert.equal(scheduleRetryText({ retry_at: " " }, translate, now), "");
});

test("the unset thinking level reads as Auto in both languages", () => {
  assert.equal(I18N.en["chat.thinkingOff"], "Auto");
  assert.equal(I18N.en["settings.thinkingOff"], "Auto");
  assert.equal(I18N.th["chat.thinkingOff"], "อัตโนมัติ");
  assert.equal(I18N.th["settings.thinkingOff"], "อัตโนมัติ");
});
