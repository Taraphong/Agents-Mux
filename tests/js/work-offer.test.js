import assert from "node:assert/strict";
import test from "node:test";

import { WORK_OFFER_SECONDS, createWorkOffer } from "../../templates/index/work-offer.js";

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

test("the countdown reports the seconds left", () => {
  const { offer, events, advance } = offerHarness();

  advance(9000);
  assert.equal(offer.remainingSeconds(), 21);
  assert.equal(events[events.length - 1], "tick:21");
});
