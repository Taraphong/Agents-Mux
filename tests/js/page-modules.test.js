import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import { ACTIVE_TURN_TTL_MS, forgetActiveTurn, normalizeActiveTurns, openTurnCandidate, rememberActiveTurn, resumeCandidate } from "../../templates/index/active-turn.js";
import { installLanguageAwareFetch } from "../../templates/index/api.js";
import { attachmentExtension, attachmentKind, attachmentSize } from "../../templates/index/chat.js";
import { createHistoryTitleActions, historyMessagePayload, isAutomaticUserPrompt, isSavedAnswer, normalizeConversationTitle, workHandoffPayload } from "../../templates/index/history.js";
import { I18N, setCurrentLanguage, t } from "../../templates/index/i18n.js";
import { liveModelChoices, resolveSettingsBaseUrl, resolveSettingsProvider } from "../../templates/index/settings.js";
import { createScheduleRefresh, scheduleRetryText, schedulesSignature } from "../../templates/index/schedules.js";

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
  // Remembering the same turn again replaces it instead of duplicating it.
  assert.equal(rememberActiveTurn(turns, { turn_id: "first", conversation_id: "chat-a", kind: "agent", started_at: now }, now).length, 2);
});

test("opening a conversation attaches to the turn it still has on the server", () => {
  const now = 2_000_000;
  const turns = rememberActiveTurn(
    rememberActiveTurn([], { turn_id: "agent-run", conversation_id: "work-a", kind: "agent", started_at: now - 4000 }, now),
    { turn_id: "chat-run", conversation_id: "chat-b", kind: "chat", started_at: now - 2000 },
    now,
  );
  // Opening the running conversation gives the page its turn back.
  assert.equal(openTurnCandidate({ entries: turns, conversationId: "work-a", now })?.turn_id, "agent-run");
  // A page that already owns a turn must not start a second reader.
  assert.equal(openTurnCandidate({ entries: turns, conversationId: "work-a", busy: true, now }), null);
  // A conversation without a running turn, or none on screen, attaches to nothing.
  assert.equal(openTurnCandidate({ entries: turns, conversationId: "chat-c", now }), null);
  assert.equal(openTurnCandidate({ entries: turns, conversationId: null, now }), null);
  assert.equal(openTurnCandidate({ entries: [], conversationId: "work-a", now }), null);
});

test("a late duplicate answer is not added to a reopened conversation", () => {
  const saved = [
    { role: "user", content: "summarise this" },
    { role: "assistant", content: "A short summary." },
  ];
  // The reopened page already saved this answer, so the original request stops.
  assert.equal(isSavedAnswer(saved, "A short summary."), true);
  assert.equal(isSavedAnswer(saved, "A different answer."), false);
  // Only a finished assistant reply can be the saved answer.
  assert.equal(isSavedAnswer([{ role: "user", content: "A short summary." }], "A short summary."), false);
  assert.equal(isSavedAnswer([], "A short summary."), false);
  assert.equal(isSavedAnswer(saved, undefined), false);
  assert.equal(isSavedAnswer(null, "A short summary."), false);
});

test("opening a conversation reattaches its running turn", async () => {
  // openConversation() owns the DOM, so this guards the call that makes an
  // opened conversation attach again; the decision it takes is covered above.
  const source = await readFile(
    new URL("../../templates/index/index.js", import.meta.url),
    "utf8",
  );
  const body = source.slice(
    source.indexOf("async function openConversation("),
    source.indexOf("async function restoreOpenConversation("),
  );
  assert.ok(body.includes("resumeActiveTurn()"), "openConversation must call resumeActiveTurn()");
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

test("history title and payload helpers preserve only durable fields", () => {
  assert.equal(normalizeConversationTitle("  hello\n world  "), "hello world");
  assert.equal(normalizeConversationTitle(" "), null);
  assert.deepEqual(historyMessagePayload({ role: "user", attachment: { name: "x.png", data: "bytes" }, approval_deadline: 12 }), { role: "user", attachment: { name: "x.png" } });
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
    { role: "user", content: "plan this", attachment: { name: "x.png" } },
    { role: "assistant", content: "here is a plan" },
  ]);
  // The open chat keeps its own messages untouched.
  assert.equal(messages[0].attachment.data, "bytes");
  // The handoff is a snapshot: later turns in the old chat cannot leak into it.
  messages.push({ role: "user", content: "later turn" });
  assert.equal(payload.messages.length, 2);
  assert.deepEqual(workHandoffPayload(), { kind: "agent", title: null, messages: [] });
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

test("settings normalizers select safe defaults and keep custom URLs empty", () => {
  const urls = { openai: "https://api.example", gemini: "https://gemini.example" };
  assert.equal(resolveSettingsProvider(null), "openai");
  assert.equal(resolveSettingsBaseUrl({ provider: "custom" }, urls), "");
  assert.equal(resolveSettingsBaseUrl({ provider: "gemini" }, urls), urls.gemini);
  assert.deepEqual(liveModelChoices(["gemini-live", "gemini-transcribe"], "", "gemini-old"), ["gemini-live"]);
  assert.deepEqual(liveModelChoices([], "", "gemini-old"), ["gemini-old"]);
});

test("schedule refresh polls only on the visible schedule view", () => {
  let callback, clears = 0, calls = 0, view = "chat", hidden = false;
  const refresh = createScheduleRefresh({
    loadSchedules: () => { calls += 1; }, activeView: () => view, isHidden: () => hidden,
    setIntervalFn: (fn) => { callback = fn; return 7; }, clearIntervalFn: (id) => { assert.equal(id, 7); clears += 1; },
  });
  refresh.start(); callback(); assert.equal(calls, 0);
  view = "schedule"; callback(); assert.equal(calls, 1);
  hidden = true; callback(); assert.equal(calls, 1);
  hidden = false; refresh.onVisibilityChange(); assert.equal(calls, 2);
  refresh.stop(); assert.equal(clears, 1);
  assert.equal(schedulesSignature([{ id: "a", last_run_at: "old" }]), schedulesSignature([{ id: "a", last_run_at: "new" }]));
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
