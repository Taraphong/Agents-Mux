import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import {
  SAVED_TASK_QUEUE_LIMIT,
  TASK_QUEUE_LIMIT,
  TASK_QUEUES_STORAGE_KEY,
  createTaskQueue,
  loadSavedTaskQueue,
  loadSavedTaskQueueState,
  saveSavedTaskQueue,
} from "../../templates/index/modules/task-queue.js";

function memoryStorage() {
  const map = new Map();
  return {
    getItem(key) {
      return map.has(key) ? map.get(key) : null;
    },
    setItem(key, value) {
      map.set(key, String(value));
    },
  };
}

function functionBody(source, marker) {
  const start = source.indexOf(marker);
  if (start < 0) return "";
  const end = source.indexOf("\n}\n", start);
  return source.slice(start, end < 0 ? undefined : end + 3);
}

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
  // A task with neither text nor attachment cannot be sent.
  assert.equal(queue.enqueue({ text: "   " }), null);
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

test("restored tasks keep their order and get fresh ids", () => {
  const queue = createTaskQueue();
  queue.enqueue({ text: "old" });
  const restored = queue.replace([
    { id: 1, text: "saved first", skills: ["s1"] },
    { text: "  " },
    { id: 2, text: "saved second", attachment: { name: "b.png", data: "x" } },
  ]);
  assert.equal(restored, 2);
  assert.deepEqual(queue.list().map((item) => item.text), ["saved first", "saved second"]);
  assert.notEqual(queue.list()[0].id, 1);
  assert.deepEqual(queue.list()[0].skills, ["s1"]);
  assert.deepEqual(queue.list()[1].attachment, { name: "b.png", data: "x" });
  // Replacing again drops the old waiting tasks instead of appending.
  assert.equal(queue.replace([{ text: "only one" }]), 1);
  assert.deepEqual(queue.list().map((item) => item.text), ["only one"]);
});

test("saved queues stay apart per conversation", () => {
  const storage = memoryStorage();
  assert.equal(
    saveSavedTaskQueue(
      storage,
      "chat-a",
      [
        { text: "first", attachment: { name: "a.png", data: "bytes" }, skills: ["s"] },
        { text: "second" },
      ],
      100,
    ),
    true,
  );
  assert.equal(saveSavedTaskQueue(storage, "chat-b", [{ text: "other" }], 200), true);
  assert.deepEqual(
    loadSavedTaskQueue(storage, "chat-a").map((item) => item.text),
    ["first", "second"],
  );
  assert.deepEqual(
    loadSavedTaskQueue(storage, "chat-b").map((item) => item.text),
    ["other"],
  );
  assert.deepEqual(loadSavedTaskQueue(storage, "missing"), []);
  assert.deepEqual(loadSavedTaskQueue(storage, null), []);
  assert.deepEqual(
    loadSavedTaskQueue(storage, "chat-a")[0].attachment,
    { name: "a.png", data: "bytes" },
  );
  assert.deepEqual(loadSavedTaskQueue(storage, "chat-a")[0].skills, ["s"]);
  // Removing one conversation leaves the other one saved.
  assert.equal(saveSavedTaskQueue(storage, "chat-a", [], 300), true);
  assert.deepEqual(loadSavedTaskQueue(storage, "chat-a"), []);
  assert.deepEqual(
    loadSavedTaskQueue(storage, "chat-b").map((item) => item.text),
    ["other"],
  );
  // A conversation without an id (temporary chat, first save) is not stored.
  assert.equal(saveSavedTaskQueue(storage, "", [{ text: "x" }], 400), false);
  assert.equal(saveSavedTaskQueue(storage, null, [{ text: "x" }], 400), false);
});

test("storage limits and broken data are handled without throwing", () => {
  const storage = memoryStorage();
  for (let index = 0; index < SAVED_TASK_QUEUE_LIMIT + 3; index += 1) {
    saveSavedTaskQueue(storage, `chat-${index}`, [{ text: `task ${index}` }], index + 1);
  }
  // The oldest conversations are dropped; the newest ones stay.
  assert.deepEqual(loadSavedTaskQueue(storage, "chat-0"), []);
  assert.deepEqual(loadSavedTaskQueue(storage, `chat-${SAVED_TASK_QUEUE_LIMIT + 2}`).map((item) => item.text), [
    `task ${SAVED_TASK_QUEUE_LIMIT + 2}`,
  ]);
  storage.setItem(TASK_QUEUES_STORAGE_KEY, "{not json");
  assert.deepEqual(loadSavedTaskQueue(storage, "chat-1"), []);
  // A store that refuses writes reports false instead of breaking the page.
  const refusing = {
    getItem() {
      return null;
    },
    setItem() {
      throw new Error("quota");
    },
  };
  assert.equal(saveSavedTaskQueue(refusing, "chat-x", [{ text: "x" }], 1), false);
  // Removing a saved queue also reports a refused write.
  assert.equal(saveSavedTaskQueue(refusing, "chat-x", [], 2), false);
});

test("failed tasks return to the front, can be edited, moved and retried", () => {
  const queue = createTaskQueue();
  const first = queue.enqueue({ text: "first", skills: ["s"], attachment: { name: "a.png" } });
  const second = queue.enqueue({ text: "second" });
  assert.equal(queue.next().id, first.id);
  const failed = queue.restoreFailed({ ...first });
  assert.equal(failed.failed, true);
  assert.notEqual(failed.id, first.id);
  assert.deepEqual(queue.list().map((item) => item.text), ["first", "second"]);
  assert.equal(queue.head().id, failed.id);
  // The failed head keeps the next normal task waiting until the user acts.
  assert.equal(queue.move(failed.id, 1), true);
  assert.deepEqual(queue.list().map((item) => item.text), ["second", "first"]);
  assert.equal(queue.move(second.id, -1), false);
  assert.equal(queue.move(failed.id, -1), true);
  assert.equal(queue.move(failed.id, -1), false);
  assert.equal(queue.edit(failed.id, "  "), false);
  assert.equal(queue.edit(failed.id, "  fixed  "), true);
  assert.equal(queue.list()[0].text, "fixed");
  assert.equal(queue.list()[0].failed, true);
  assert.deepEqual(queue.list()[0].skills, ["s"]);
  assert.deepEqual(queue.list()[0].attachment, { name: "a.png" });
  // Only a failed task can use retry; it goes to the front and clears the mark.
  assert.equal(queue.retry(second.id), false);
  assert.equal(queue.move(failed.id, 1), true);
  assert.equal(queue.retry(failed.id), true);
  assert.equal(queue.head().text, "fixed");
  assert.equal(queue.head().failed, undefined);
});

test("saved queues keep the failed mark and paused flag", () => {
  const storage = memoryStorage();
  saveSavedTaskQueue(
    storage,
    "chat-a",
    [{ text: "retry me", skills: ["s"], failed: true }, { text: "next" }],
    100,
    true,
  );
  const state = loadSavedTaskQueueState(storage, "chat-a");
  assert.equal(state.paused, true);
  assert.equal(state.items[0].failed, true);
  assert.equal(state.items[1].failed, undefined);
  assert.equal(loadSavedTaskQueueState(storage, "missing").paused, false);
  // Saving as not paused updates the flag for the same conversation.
  saveSavedTaskQueue(storage, "chat-a", [{ text: "next" }], 200, false);
  assert.equal(loadSavedTaskQueueState(storage, "chat-a").paused, false);
});

test("a failed history rollback tells the user", async () => {
  const source = await readFile(
    new URL("../../templates/index/modules/bootstrap-page.js", import.meta.url),
    "utf8",
  );
  const queueSource = await readFile(
    new URL("../../templates/index/modules/task-queue-page.js", import.meta.url),
    "utf8",
  );
  const chatSendSource = await readFile(
    new URL("../../templates/index/modules/chat-send.js", import.meta.url),
    "utf8",
  );
  const rollback = functionBody(queueSource, "async function rollbackQueuedAttempt(");
  assert.ok(rollback.includes("if (!attempt?.conversationId) return true;"));
  assert.ok(rollback.includes("return true;"));
  assert.ok(rollback.includes("return false;"));
  const settle = functionBody(chatSendSource, "async function sendChatMessage(");
  assert.equal(
    settle.split("const rolledBack = await rollbackQueuedAttempt(queuedAttempt);").length - 1,
    2,
  );
  assert.equal(settle.split('t("queue.rollbackFailed")').length - 1, 3);
});

test("the page mirrors the server queue and stops only the running task", async () => {
  const source = await readFile(
    new URL("../../templates/index/modules/bootstrap-page.js", import.meta.url),
    "utf8",
  );
  const queueSource = await readFile(
    new URL("../../templates/index/modules/task-queue-page.js", import.meta.url),
    "utf8",
  );
  const chatSendSource = await readFile(
    new URL("../../templates/index/modules/chat-send.js", import.meta.url),
    "utf8",
  );
  const settle = functionBody(chatSendSource, "async function sendChatMessage(");
  const finallyBlock = settle.slice(settle.indexOf("} finally {"));
  assert.ok(finallyBlock.includes("resumeQueueAfterTurn(getConversationId());"));
  assert.ok(finallyBlock.includes("restoreFailedQueuedTask(queuedTask);"));
  // Saved conversations read and change the server queue, not browser storage.
  for (const pageSource of [source, queueSource]) {
    assert.equal(pageSource.includes("loadSavedTaskQueueState"), false);
    assert.equal(pageSource.includes("saveSavedTaskQueue"), false);
  }
  assert.ok(queueSource.includes("function queueApiRequest("));
  assert.ok(queueSource.includes("taskQueue.replace(items, { keepIds: true });"));
  assert.ok(queueSource.includes("function applyTaskQueueState("));
  assert.ok(queueSource.includes("async function loadTaskQueueForConversation("));
  assert.ok(queueSource.includes("function stopRunningQueuedTask("));
  assert.ok(chatSendSource.includes("message?.queued === true"));
  assert.ok(queueSource.includes("function toggleTaskQueuePause()"));
  assert.ok(queueSource.includes("function renderTaskQueue()"));
  const stopListener = source.slice(
    source.indexOf('$("stop").addEventListener("click"'),
    source.indexOf('$("task-queue-pause")?.addEventListener'),
  );
  assert.ok(stopListener.includes("cancelActiveTurn();"));
  assert.ok(stopListener.includes('stopRunningQueuedTask("stop")'));
  assert.equal(stopListener.includes("clearTaskQueue"), false);
  const liveSource = await readFile(
    new URL("../../templates/index/modules/live-updates-page.js", import.meta.url),
    "utf8",
  );
  const liveBody = functionBody(liveSource, "async function refreshLiveState(");
  assert.ok(liveBody.includes("runNextQueuedTask();"));
  assert.ok(queueSource.includes("async function clearTaskQueue()"));
  const navigationSource = await readFile(
    new URL("../../templates/index/modules/navigation-page.js", import.meta.url),
    "utf8",
  );
  assert.ok(navigationSource.includes("discardTaskQueue();"));
  assert.ok(queueSource.includes('stopRunningQueuedTask("skip")'));
  const historySource = await readFile(
    new URL("../../templates/index/modules/history.js", import.meta.url),
    "utf8",
  );
  const openBody = functionBody(historySource, "async function openConversation(");
  // A late open must stop before loading its queue over a newer conversation,
  // using the token that invalidateChatSession() leaves for this open.
  const invalidated = openBody.indexOf("invalidateChatSession();");
  const tokenReset = openBody.indexOf("loadToken = historyLoadToken;", invalidated);
  const listAwait = openBody.indexOf("await loadHistoryList();", tokenReset);
  const staleCheck = openBody.indexOf(
    "if (loadToken !== historyLoadToken) return false;",
    listAwait,
  );
  assert.ok(tokenReset > invalidated);
  assert.ok(listAwait > tokenReset);
  assert.ok(staleCheck > listAwait);
  assert.ok(openBody.indexOf("loadTaskQueueForConversation(id);") > staleCheck);
  const drainBody = functionBody(queueSource, "function runNextQueuedTask()");
  assert.ok(drainBody.includes("if (getConversationId()) return;"));
  assert.ok(drainBody.includes("if (isPageUnloading()) return;"));
  assert.ok(drainBody.includes("if (taskQueuePaused) return;"));
  assert.ok(drainBody.includes("if (!head || head.failed) return;"));
  assert.equal(
    chatSendSource.split("resumeQueueAfterTurn(getConversationId());").length - 1,
    2,
  );
  assert.ok(queueSource.includes("renderTaskQueueWarning();"));
  const html = await readFile(new URL("../../templates/index/partials/chat.html", import.meta.url), "utf8");
  assert.ok(html.includes('id="task-queue-warning"'));
  assert.ok(html.includes('id="task-queue-pause"'));
  // The queue waits outside the composer card, directly above the input box.
  const queueIndex = html.indexOf('id="task-queue"');
  const warningIndex = html.indexOf('id="task-queue-warning"');
  const formIndex = html.indexOf('id="chat-form"');
  assert.ok(queueIndex > 0 && queueIndex < formIndex);
  assert.ok(warningIndex > queueIndex && warningIndex < formIndex);
      const i18n = await readFile(new URL("../../templates/index/modules/i18n-dictionary.js", import.meta.url), "utf8");
  for (const key of [
    "queue.saveFailed",
    "queue.clearFailed",
    "queue.rollbackFailed",
    "queue.pause",
    "queue.resume",
    "queue.dragHandle",
    "queue.edit",
    "queue.saveEdit",
    "queue.retry",
    "queue.skip",
    "queue.failed",
    "queue.editEmpty",
    "queue.running",
    "queue.stopRunning",
    "queue.skipRunning",
  ]) {
    assert.equal(i18n.split(`"${key}"`).length - 1, 2, key);
  }
});

test("mirrored server tasks keep their string ids", () => {
  const queue = createTaskQueue();
  queue.replace(
    [
      { id: "server-a", text: "one" },
      { id: "server-b", text: "two", failed: true },
    ],
    { keepIds: true },
  );
  assert.equal(queue.head().id, "server-a");
  assert.equal(queue.list()[1].failed, true);
  assert.equal(queue.remove("server-b"), true);
  assert.deepEqual(queue.list().map((item) => item.id), ["server-a"]);
});

test("the queue guard rejects edge moves without changing the order", () => {
  const queue = createTaskQueue();
  const first = queue.enqueue({ text: "first" });
  const second = queue.enqueue({ text: "second" });
  const third = queue.enqueue({ text: "third" });
  assert.equal(queue.canMove(first.id, -1), false);
  assert.equal(queue.canMove(third.id, 1), false);
  assert.equal(queue.canMove("missing", 1), false);
  assert.equal(queue.canMove(first.id, 1), true);
  assert.equal(queue.canMove(second.id, -1), true);
  assert.equal(queue.canMove(second.id, 1), true);
  assert.deepEqual(
    queue.list().map((item) => item.id),
    [first.id, second.id, third.id],
  );
});

test("a waiting task can be reordered to any position", () => {
  const queue = createTaskQueue();
  const first = queue.enqueue({ text: "first" });
  const second = queue.enqueue({ text: "second" });
  const third = queue.enqueue({ text: "third" });
  assert.equal(queue.reorder(third.id, 0), true);
  assert.deepEqual(
    queue.list().map((item) => item.text),
    ["third", "first", "second"],
  );
  assert.equal(queue.reorder(first.id, 2), true);
  assert.deepEqual(
    queue.list().map((item) => item.text),
    ["third", "second", "first"],
  );
  assert.equal(queue.reorder(first.id, 2), false);
  assert.equal(queue.reorder(first.id, 3), false);
  assert.equal(queue.reorder(first.id, -1), false);
  assert.equal(queue.reorder(999, 0), false);
  assert.equal(queue.reorder("missing", 0), false);
  assert.deepEqual(
    queue.list().map((item) => item.id),
    [third.id, second.id, first.id],
  );
});

test("drag and drop reorders waiting tasks by their target index", async () => {
  const pageSource = await readFile(
    new URL("../../templates/index/modules/task-queue-page.js", import.meta.url),
    "utf8",
  );
  const queueSource = await readFile(
    new URL("../../templates/index/modules/task-queue.js", import.meta.url),
    "utf8",
  );
  const css = await readFile(
    new URL("../../templates/index/styles/chat.css", import.meta.url),
    "utf8",
  );
  const routes = await readFile(
    new URL("../../routes/index.py", import.meta.url),
    "utf8",
  );
  assert.ok(queueSource.includes("reorder(id, index)"));
  assert.ok(pageSource.includes("function taskQueueDragHandle("));
  assert.ok(pageSource.includes('handle.setAttribute("aria-label", label);'));
  assert.ok(pageSource.includes('t("queue.dragHandle")'));
  assert.ok(pageSource.includes("row.dataset.taskId = String(item.id);"));
  assert.ok(pageSource.includes("function startTaskQueueDrag("));
  assert.ok(pageSource.includes("function onTaskQueueDragMove("));
  assert.ok(pageSource.includes("event.clientY < rect.top + rect.height / 2"));
  assert.ok(pageSource.includes("function finishTaskQueueDrag("));
  assert.ok(pageSource.includes("function reorderQueuedTask("));
  assert.ok(pageSource.includes("body: { index }"));
  assert.ok(
    pageSource.includes("/items/${encodeURIComponent(String(id))}/move"),
  );
  assert.ok(
    pageSource.includes(
      'window.addEventListener("pointermove", onTaskQueueDragMove);',
    ),
  );
  assert.ok(
    pageSource.includes(
      'window.addEventListener("pointerup", onTaskQueueDragEnd);',
    ),
  );
  assert.ok(pageSource.includes("finishTaskQueueDrag(false)"));
  // The dragged task floats above the list as a fixed-position ghost and the
  // duplicate arrow buttons stay gone.
  assert.ok(pageSource.includes("function positionTaskQueueGhost("));
  assert.ok(pageSource.includes("row.cloneNode(true)"));
  assert.ok(pageSource.includes('ghost.classList.add("task-queue-drag-ghost")'));
  assert.ok(pageSource.includes('ghost.setAttribute("inert", "");'));
  assert.ok(pageSource.includes("document.body.appendChild(ghost);"));
  assert.ok(pageSource.includes("drag.ghost?.remove();"));
  // Keyboard reordering keeps focus on the moved task's drag handle.
  assert.ok(pageSource.includes("function focusTaskQueueDragHandle("));
  assert.ok(pageSource.includes("moveQueuedTask(id, -1, event.currentTarget);"));
  assert.ok(pageSource.includes("moveQueuedTask(id, 1, event.currentTarget);"));
  assert.ok(pageSource.includes("if (keepFocus) focusTaskQueueDragHandle(id);"));
  // A live refresh keeps focus on the drag handle, and a move at the edge
  // does not send a request that the server would reject.
  assert.ok(pageSource.includes("if (keepDragFocus) focusTaskQueueDragHandle(focusedDragId);"));
  assert.ok(pageSource.includes("event.currentTarget.focus?.();"));
  assert.ok(pageSource.includes("if (!taskQueue.canMove(id, offset)) return;"));
  assert.ok(pageSource.includes("if (!taskQueue.move(id, offset)) return;"));
  // The saved-conversation keyboard move validates first and applies only the
  // server response, so a failed request cannot leave a stale local swap.
  const moveBody = functionBody(pageSource, "function moveQueuedTask(");
  const moveGuard = moveBody.indexOf("if (!taskQueue.canMove(id, offset)) return;");
  const moveRequest = moveBody.indexOf("queueApiRequest(");
  assert.ok(moveGuard >= 0 && moveGuard < moveRequest);
  assert.ok(
    moveBody.indexOf("taskQueue.move(id, offset)", moveGuard + 1) >
      moveBody.indexOf("return;\n  }"),
  );
  assert.equal(pageSource.includes('queueActionButton("↑"'), false);
  assert.equal(pageSource.includes('queueActionButton("↓"'), false);
  const i18n = await readFile(
    new URL("../../templates/index/modules/i18n-dictionary.js", import.meta.url),
    "utf8",
  );
  assert.equal(i18n.includes('"queue.moveUp"'), false);
  assert.equal(i18n.includes('"queue.moveDown"'), false);
  assert.ok(css.includes(".task-queue-drag {"));
  assert.ok(css.includes("touch-action: none;"));
  assert.ok(css.includes(".task-queue-item.dragging {"));
  assert.ok(css.includes(".task-queue-item.drag-before {"));
  assert.ok(css.includes(".task-queue-item.drag-after {"));
  assert.ok(css.includes(".task-queue-drag-ghost {"));
  assert.ok(css.includes("position: fixed;"));
  assert.ok(css.includes("z-index: 1200;"));
  assert.ok(routes.includes("if \"index\" in body:"));
  assert.ok(routes.includes("move_task_queue_item_to_index"));
});
