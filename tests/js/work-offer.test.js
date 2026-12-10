import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import {
  WORK_OFFER_ANSWERED_TTL_MS,
  WORK_OFFER_SECONDS,
  createWorkOffer,
  forgetOfferAnswered,
  rememberOfferAnswered,
  wasChatHandedOff,
  wasOfferAnswered,
} from "../../templates/index/work-offer.js";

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
  rememberOfferAnswered(storage, "chat-a", "", now);
  // Opening the same chat again, even after a reload, finds the answer.
  assert.equal(wasOfferAnswered(storage, "chat-a", now + 2000), true);
  // Another conversation keeps its own question.
  assert.equal(wasOfferAnswered(storage, "chat-b", now + 2000), false);
  // The record expires, so nothing blocks later work on that chat forever.
  assert.equal(
    wasOfferAnswered(storage, "chat-a", now + WORK_OFFER_ANSWERED_TTL_MS + 1),
    false,
  );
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
  rememberOfferAnswered(broken, "chat-a", "work-1", now);
  assert.equal(wasChatHandedOff(broken, "chat-a", now), false);
});

test("a chat that already moved to work is not carried over twice", () => {
  const storage = memoryStorage();
  const now = 6_000_000;

  rememberOfferAnswered(storage, "chat-a", "work-1", now);
  assert.equal(wasChatHandedOff(storage, "chat-a", now + 1000), true);
  assert.equal(wasChatHandedOff(storage, "chat-b", now + 1000), false);
  // A declined or timed-out offer is answered but never moved, so it may not
  // block a later accept.
  rememberOfferAnswered(storage, "chat-c", "", now);
  assert.equal(wasOfferAnswered(storage, "chat-c", now + 1000), true);
  assert.equal(wasChatHandedOff(storage, "chat-c", now + 1000), false);
  assert.equal(wasChatHandedOff(storage, null, now), false);
});

test("a failed move to work mode lets the user accept again", () => {
  const storage = memoryStorage();
  const now = 7_000_000;

  rememberOfferAnswered(storage, "chat-a", "", now);
  assert.equal(wasOfferAnswered(storage, "chat-a", now), true);
  forgetOfferAnswered(storage, "chat-a", now + 1000);
  assert.equal(wasOfferAnswered(storage, "chat-a", now + 1000), false);
  assert.equal(wasChatHandedOff(storage, "chat-a", now + 1000), false);
  // Clearing one chat leaves the others alone, and an unknown chat or a
  // storage that refuses writes never throws.
  rememberOfferAnswered(storage, "chat-b", "work-1", now);
  forgetOfferAnswered(storage, "chat-a", now + 2000);
  assert.equal(wasChatHandedOff(storage, "chat-b", now + 2000), true);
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
    new URL("../../templates/index/index.js", import.meta.url),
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
