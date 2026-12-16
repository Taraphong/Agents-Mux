import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import { TASK_QUEUE_LIMIT, createTaskQueue } from "../../templates/index/task-queue.js";

test("queued tasks run in the order they were added", () => {
  const queue = createTaskQueue();
  const first = queue.enqueue({ text: "first", skills: ["skill-a"] });
  const second = queue.enqueue({ text: "second", attachment: { name: "a.png" } });
  assert.equal(queue.size, 2);
  assert.deepEqual(queue.list().map((item) => item.text), ["first", "second"]);
  // The listed copy cannot change the waiting task.
  queue.list()[0].text = "changed";
  assert.equal(queue.list()[0].text, "first");
  assert.equal(queue.next().id, first.id);
  assert.equal(queue.next().id, second.id);
  assert.equal(queue.next(), null);
  assert.equal(queue.size, 0);
  assert.deepEqual(first.skills, ["skill-a"]);
  assert.deepEqual(second.attachment, { name: "a.png" });
});

test("removing and clearing drop waiting tasks", () => {
  const queue = createTaskQueue();
  const first = queue.enqueue({ text: "first" });
  const second = queue.enqueue({ text: "second" });
  assert.equal(queue.remove(first.id), true);
  assert.equal(queue.remove(first.id), false);
  assert.deepEqual(queue.list().map((item) => item.id), [second.id]);
  queue.clear();
  assert.equal(queue.size, 0);
  assert.equal(queue.next(), null);
});

test("the queue refuses more than its limit", () => {
  const queue = createTaskQueue({ limit: 2 });
  assert.ok(queue.enqueue({ text: "one" }));
  assert.ok(queue.enqueue({ text: "two" }));
  assert.equal(queue.enqueue({ text: "three" }), null);
  assert.equal(queue.size, 2);
  assert.ok(TASK_QUEUE_LIMIT > 2);
});

test("the page drains the queue when a turn settles and when live work ends", async () => {
  const source = await readFile(
    new URL("../../templates/index/index.js", import.meta.url),
    "utf8",
  );
  const settle = source.slice(source.indexOf("async function sendChatMessage("));
  const finallyBlock = settle.slice(settle.indexOf("} finally {"));
  assert.ok(finallyBlock.includes("runNextQueuedTask();"));
  const live = source.slice(source.indexOf("async function refreshLiveState("));
  const liveBody = live.slice(0, live.indexOf("\n}", 0) + 2);
  assert.ok(liveBody.includes("runNextQueuedTask();"));
  assert.ok(source.includes("clearTaskQueue();"));
});
