// @ts-nocheck
// Task queue UI and server-queue sync for the open conversation.
// The pure queue data structure lives in task-queue.js.
export function installTaskQueue(dependencies) {
  const {
    $,
    t,
    showNotice,
    createTaskQueue,
    TASK_QUEUE_LIMIT,
    messages,
    pendingHistoryAppends,
    historyMessagePayload,
    updateHistory,
    context,
    renderMessages,
    clearAttachment,
    clearPendingSkill,
    resizeInput,
    updateSendState,
    sendChatMessage,
    renderLiveIndicators,
    awaitingToolApproval,
    runningTurnFor,
    attachments,
    getConversationId,
    getPendingAttachment,
    getPendingSkill,
    getPersistedMessageCount,
    setPersistedMessageCount,
    getLiveWorkState,
    setLiveWorkState,
    isPageUnloading,
    isChatBusy,
    isLiveStateLoaded,
  } = dependencies;
  // Tasks typed while a turn runs wait here and run one at a time, in order.
  // Saved conversations mirror the server queue; only a temporary chat (no
  // conversation id) keeps its queue in this page.
  const taskQueue = createTaskQueue();
  // The task the server queue worker is running for the open conversation.
  let taskQueueRunning = null;
  // Guards against an older queue GET overwriting a newer state.
  let taskQueueLoadToken = 0;
  // Set when the browser refuses to store the queue so the inline warning can
  // tell the user that the queue will not survive a reload.
  let taskQueueSaveError = "";
  // Pausing stops new queued tasks; the turn already running continues.
  let taskQueuePaused = false;
  // The waiting task whose text is open in the inline editor, if any.
  let editingTaskId = null;
  // Pointer drag state while one waiting task is being reordered by dragging.
  let taskQueueDrag = null;
// Show why the queue is not kept when the browser refuses storage. Saved
// conversations use the server queue; this warning covers a temporary chat.
function renderTaskQueueWarning() {
  const warning = $("task-queue-warning");
  if (!warning) return;
  const key =
    taskQueueSaveError === "save"
      ? "queue.saveFailed"
      : taskQueueSaveError === "clear"
        ? "queue.clearFailed"
        : "";
  warning.textContent = key ? t(key) : "";
  warning.hidden = !key;
}

// Mirror one server queue payload on screen. Keep the server string ids so
// edit, move, retry and remove buttons target the same task.
function applyTaskQueueState(state) {
  taskQueueLoadToken++;
  const items = Array.isArray(state?.items) ? state.items : [];
  const running =
    state?.running && typeof state.running === "object" ? state.running : null;
  taskQueueRunning = running;
  taskQueueSaveError = "";
  taskQueuePaused = Boolean(state?.paused && (items.length || running));
  editingTaskId = null;
  taskQueue.replace(items, { keepIds: true });
  renderTaskQueue();
  updateSendState();
}

// Call one queue endpoint of a saved conversation. A failed mutation shows
// the server message (already bilingual) and returns null so the UI keeps its
// previous state until the next live refresh.
async function queueApiRequest(id, path = "", { method = "GET", body = null } = {}) {
  let response;
  try {
    response = await fetch(
      `/api/history/${encodeURIComponent(id)}/queue${path}`,
      {
        method,
        headers: body === null ? undefined : { "Content-Type": "application/json" },
        body: body === null ? undefined : JSON.stringify(body),
      },
    );
  } catch (error) {
    if (method !== "GET") showNotice(t("queue.saveFailed"), true);
    return null;
  }
  let data = null;
  try {
    data = await response.json();
  } catch (error) {
    data = null;
  }
  if (!response.ok) {
    if (method !== "GET") {
      showNotice(data?.error || t("queue.saveFailed"), true);
    }
    return null;
  }
  return data;
}

// Fetch the queue of the open saved conversation. A reply for a conversation
// that is no longer open is ignored so switching tabs cannot cross queues.
async function loadTaskQueueForConversation(id) {
  const token = ++taskQueueLoadToken;
  if (!id) {
    taskQueueSaveError = "";
    taskQueuePaused = false;
    taskQueueRunning = null;
    editingTaskId = null;
    taskQueue.replace([]);
    renderTaskQueue();
    updateSendState();
    return;
  }
  const state = await queueApiRequest(id);
  if (getConversationId() !== id || token !== taskQueueLoadToken) return;
  if (state && typeof state === "object") {
    applyTaskQueueState(state);
  } else {
    taskQueueRunning = null;
    taskQueue.replace([], { keepIds: true });
    renderTaskQueue();
    updateSendState();
  }
}

// Save the waiting tasks of the open conversation on the server so a reload,
// another device or the background worker can run them. Used only when a new
// conversation is saved for the first time while its page queue has tasks.
let taskQueueSyncToken = 0;
function persistTaskQueue() {
  if (!getConversationId()) return;
  const id = getConversationId();
  const token = ++taskQueueSyncToken;
  const items = taskQueue.list();
  void queueApiRequest(id, "", {
    method: "PUT",
    body: { items, paused: taskQueuePaused },
  }).then((state) => {
    if (!state || token !== taskQueueSyncToken || getConversationId() !== id) return;
    applyTaskQueueState(state);
  });
}

// Drop the in-memory queue when the page leaves a conversation; the saved
// queue stays on the server.
function discardTaskQueue() {
  taskQueueLoadToken++;
  if (!taskQueue.size && !taskQueueRunning && !taskQueuePaused) return;
  taskQueue.clear();
  taskQueueSaveError = "";
  taskQueuePaused = false;
  taskQueueRunning = null;
  editingTaskId = null;
  renderTaskQueue();
  updateSendState();
}

// Drop the waiting tasks of the open conversation. A running task is not
// cleared here; use Stop or Skip for it.
async function clearTaskQueue() {
  if (!getConversationId()) {
    if (!taskQueue.size) return;
    taskQueue.clear();
    taskQueuePaused = false;
    editingTaskId = null;
    renderTaskQueue();
    return;
  }
  const state = await queueApiRequest(getConversationId(), "", { method: "DELETE" });
  if (state) applyTaskQueueState(state);
}

async function stopRunningQueuedTask(action) {
  if (!getConversationId() || !taskQueueRunning) return;
  const id = getConversationId();
  const state = await queueApiRequest(id, `/running/${action}`, { method: "POST" });
  if (state && getConversationId() === id) applyTaskQueueState(state);
}

function queueActionButton(text, label, onAction, className = "task-queue-action", disabled = false) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.textContent = text;
  button.title = label;
  button.setAttribute("aria-label", label);
  button.disabled = disabled;
  button.addEventListener("click", onAction);
  return button;
}

const TASK_QUEUE_DRAG_ICON =
  '<svg viewBox="0 0 12 16" aria-hidden="true"><circle cx="3" cy="3" r="1.4" /><circle cx="9" cy="3" r="1.4" /><circle cx="3" cy="8" r="1.4" /><circle cx="9" cy="8" r="1.4" /><circle cx="3" cy="13" r="1.4" /><circle cx="9" cy="13" r="1.4" /></svg>';

function taskQueueDragHandle(row, id) {
  const handle = document.createElement("button");
  handle.type = "button";
  handle.className = "task-queue-drag";
  const label = t("queue.dragHandle");
  handle.title = label;
  handle.setAttribute("aria-label", label);
  handle.innerHTML = TASK_QUEUE_DRAG_ICON;
  handle.addEventListener("pointerdown", (event) =>
    startTaskQueueDrag(event, row, id),
  );
  handle.addEventListener("keydown", (event) => {
    if (event.key === "ArrowUp") {
      event.preventDefault();
      moveQueuedTask(id, -1, event.currentTarget);
    } else if (event.key === "ArrowDown") {
      event.preventDefault();
      moveQueuedTask(id, 1, event.currentTarget);
    }
  });
  return handle;
}

function focusTaskQueueDragHandle(id) {
  const rows = [
    ...($("task-queue-list")?.querySelectorAll(".task-queue-item[data-task-id]") ||
      []),
  ];
  const row = rows.find((item) => item.dataset.taskId === String(id));
  row?.querySelector(".task-queue-drag")?.focus();
}

function clearTaskQueueDropMarker(drag) {
  for (const row of drag.rows) {
    row.classList.remove("drag-before", "drag-after");
  }
}

function positionTaskQueueGhost(drag, clientX, clientY) {
  if (!drag.ghost) return;
  const x = Math.round(clientX - drag.offsetX);
  const y = Math.round(clientY - drag.offsetY);
  drag.ghost.style.transform = `translate(${x}px, ${y}px) scale(1.03)`;
}

function endTaskQueueDrag() {
  const drag = taskQueueDrag;
  if (!drag) return null;
  taskQueueDrag = null;
  window.removeEventListener("pointermove", onTaskQueueDragMove);
  window.removeEventListener("pointerup", onTaskQueueDragEnd);
  window.removeEventListener("pointercancel", onTaskQueueDragCancel);
  if (drag.handle?.hasPointerCapture?.(drag.pointerId)) {
    try {
      drag.handle.releasePointerCapture(drag.pointerId);
    } catch (error) {
      // The browser may have released the pointer already.
    }
  }
  drag.sourceRow?.classList.remove("dragging");
  drag.ghost?.remove();
  clearTaskQueueDropMarker(drag);
  $("task-queue")?.classList.remove("task-queue-dragging");
  return drag;
}

function onTaskQueueDragMove(event) {
  const drag = taskQueueDrag;
  if (!drag || event.pointerId !== drag.pointerId) return;
  positionTaskQueueGhost(drag, event.clientX, event.clientY);
  const others = drag.rows.filter((row) => row !== drag.sourceRow);
  let target = others.length;
  for (let index = 0; index < others.length; index++) {
    const rect = others[index].getBoundingClientRect();
    if (event.clientY < rect.top + rect.height / 2) {
      target = index;
      break;
    }
  }
  drag.targetIndex = target;
  clearTaskQueueDropMarker(drag);
  if (target < others.length) others[target].classList.add("drag-before");
  else if (others.length) others[others.length - 1].classList.add("drag-after");
  event.preventDefault();
}

function finishTaskQueueDrag(commit) {
  const drag = endTaskQueueDrag();
  if (!drag || !commit || drag.targetIndex == null) return;
  const itemId = String(drag.itemId);
  const ids = drag.rows.map((row) => row.dataset.taskId || "");
  const from = ids.indexOf(itemId);
  if (from < 0) return;
  const nextIds = ids.filter((id) => id !== itemId);
  const target = Math.max(0, Math.min(drag.targetIndex, nextIds.length));
  nextIds.splice(target, 0, itemId);
  if (nextIds.join("\n") === ids.join("\n")) return;
  void reorderQueuedTask(drag.itemId, target);
}

function onTaskQueueDragEnd(event) {
  if (!taskQueueDrag || event.pointerId !== taskQueueDrag.pointerId) return;
  finishTaskQueueDrag(true);
}

function onTaskQueueDragCancel(event) {
  if (!taskQueueDrag || event.pointerId !== taskQueueDrag.pointerId) return;
  finishTaskQueueDrag(false);
}

function startTaskQueueDrag(event, row, id) {
  if (event.button !== 0 || event.isPrimary === false || taskQueueDrag) return;
  const list = $("task-queue-list");
  if (!list) return;
  const rows = [...list.querySelectorAll(".task-queue-item[data-task-id]")];
  if (rows.length < 2 || !rows.includes(row)) return;
  event.preventDefault();
  // preventDefault keeps the pointer from moving focus by itself; focus the
  // handle so the arrow keys work right after a drag.
  event.currentTarget.focus?.();
  const rect = row.getBoundingClientRect();
  const ghost = row.cloneNode(true);
  ghost.classList.remove("dragging");
  ghost.classList.add("task-queue-drag-ghost");
  ghost.setAttribute("aria-hidden", "true");
  ghost.setAttribute("inert", "");
  ghost.style.width = `${rect.width}px`;
  document.body.appendChild(ghost);
  const drag = {
    pointerId: event.pointerId,
    itemId: id,
    sourceRow: row,
    rows,
    handle: event.currentTarget,
    targetIndex: null,
    ghost,
    offsetX: event.clientX - rect.left,
    offsetY: event.clientY - rect.top,
  };
  taskQueueDrag = drag;
  positionTaskQueueGhost(drag, event.clientX, event.clientY);
  row.classList.add("dragging");
  $("task-queue")?.classList.add("task-queue-dragging");
  try {
    event.currentTarget.setPointerCapture?.(event.pointerId);
  } catch (error) {
    // Synthetic pointers and older engines cannot capture; the window
    // listeners still follow the drag.
  }
  window.addEventListener("pointermove", onTaskQueueDragMove);
  window.addEventListener("pointerup", onTaskQueueDragEnd);
  window.addEventListener("pointercancel", onTaskQueueDragCancel);
}

function startTaskQueueEdit(id) {
  editingTaskId = id;
  renderTaskQueue();
  const input = $("task-queue-list")?.querySelector(".task-queue-edit-input");
  if (input) {
    input.focus();
    input.select();
  }
}

function cancelTaskQueueEdit() {
  editingTaskId = null;
  renderTaskQueue();
}

async function saveTaskQueueEdit(id, input) {
  const text = input.value.trim();
  if (!text) {
    showNotice(t("queue.editEmpty"), true);
    input.focus();
    return;
  }
  if (getConversationId()) {
    const target = getConversationId();
    const state = await queueApiRequest(target, `/items/${encodeURIComponent(id)}/edit`, {
      method: "POST",
      body: { text },
    });
    if (state && getConversationId() === target) applyTaskQueueState(state);
    return;
  }
  if (!taskQueue.edit(id, text)) {
    showNotice(t("queue.editEmpty"), true);
    input.focus();
    return;
  }
  editingTaskId = null;
  renderTaskQueue();
}

function removeQueuedTask(id) {
  if (getConversationId()) {
    const target = getConversationId();
    void queueApiRequest(target, `/items/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }).then((state) => {
      if (state && getConversationId() === target) applyTaskQueueState(state);
    });
    return;
  }
  if (!taskQueue.remove(id)) return;
  if (editingTaskId === id) editingTaskId = null;
  if (!taskQueue.size) taskQueuePaused = false;
  renderTaskQueue();
  runNextQueuedTask();
}

function moveQueuedTask(id, offset, handle = null) {
  // Skip a move past either end for both modes before touching the queue or
  // the server, so the keyboard handler gets the same quiet no-op as before.
  if (!taskQueue.canMove(id, offset)) return;
  if (getConversationId()) {
    const target = getConversationId();
    void queueApiRequest(target, `/items/${encodeURIComponent(id)}/move`, {
      method: "POST",
      body: { offset },
    }).then((state) => {
      const keepFocus = handle && document.activeElement === handle;
      if (state && getConversationId() === target) {
        applyTaskQueueState(state);
        if (keepFocus) focusTaskQueueDragHandle(id);
      }
    });
    return;
  }
  const keepFocus = handle && document.activeElement === handle;
  if (!taskQueue.move(id, offset)) return;
  renderTaskQueue();
  if (keepFocus) focusTaskQueueDragHandle(id);
}

async function reorderQueuedTask(id, index) {
  if (!taskQueue.reorder(id, index)) return;
  if (!getConversationId()) {
    renderTaskQueue();
    return;
  }
  const target = getConversationId();
  renderTaskQueue();
  const state = await queueApiRequest(
    target,
    `/items/${encodeURIComponent(String(id))}/move`,
    { method: "POST", body: { index } },
  );
  if (getConversationId() !== target) return;
  if (state) {
    applyTaskQueueState(state);
  } else {
    void loadTaskQueueForConversation(target);
  }
}

function retryQueuedTask(id) {
  if (getConversationId()) {
    const target = getConversationId();
    void queueApiRequest(target, `/items/${encodeURIComponent(id)}/retry`, {
      method: "POST",
    }).then((state) => {
      if (state && getConversationId() === target) applyTaskQueueState(state);
    });
    return;
  }
  if (!taskQueue.retry(id)) return;
  editingTaskId = null;
  renderTaskQueue();
  runNextQueuedTask();
}

function toggleTaskQueuePause() {
  if (getConversationId()) {
    const target = getConversationId();
    void queueApiRequest(target, "", {
      method: "PATCH",
      body: { paused: !taskQueuePaused },
    }).then((state) => {
      if (state && getConversationId() === target) applyTaskQueueState(state);
    });
    return;
  }
  taskQueuePaused = !taskQueuePaused;
  renderTaskQueue();
  if (!taskQueuePaused) runNextQueuedTask();
}

// Put a queued task that could not finish back at the front and mark it failed,
// so it waits for Retry or Skip instead of being lost. This is only used by a
// temporary chat; saved conversations let the server worker mark failures.
function restoreFailedQueuedTask(task) {
  if (!task || task.failedRestored) return;
  task.failedRestored = true;
  if (!taskQueue.restoreFailed(task)) {
    showNotice(t("queue.full", { limit: TASK_QUEUE_LIMIT }), true);
  }
  renderTaskQueue();
}

// Undo the saved copy of a failed queued attempt. Returns false when the
// PATCH fails so the caller can tell the user that the saved history may
// still hold the failed attempt; the local rollback still keeps Retry clean.
async function rollbackQueuedAttempt(attempt) {
  if (!attempt?.conversationId) return true;
  pendingHistoryAppends.delete(attempt.conversationId);
  try {
    await updateHistory(attempt.conversationId, {
      messages: attempt.prefix.map(historyMessagePayload),
      compaction: attempt.compaction,
      compaction_count: attempt.compactionCount,
    });
    return true;
  } catch (rollbackError) {
    return false;
  }
}

function removeQueuedAttemptMessageFromOpenChat(messageId, targetId) {
  if (!messageId || getConversationId() !== targetId) return;
  const index = messages.findIndex(
    (message) => message.message_id === messageId,
  );
  if (index < 0) return;
  messages.splice(index, 1);
  setPersistedMessageCount(Math.min(getPersistedMessageCount(), messages.length));
  renderMessages();
  context.refresh();
}

function restoreQueuedFailureAfterSwitch(targetId, task, messageId) {
  if (!targetId || !task) return;
  if (getConversationId() === targetId) {
    // The same conversation was reopened while its queued task failed.
    void loadTaskQueueForConversation(targetId);
    removeQueuedAttemptMessageFromOpenChat(messageId, targetId);
  }
}

// Show the waiting tasks above the composer, oldest first, with controls to
// pause, reorder, edit, retry, skip or drop them before their turn starts.
function renderTaskQueue() {
  if (taskQueueDrag) finishTaskQueueDrag(false);
  // A live refresh can rebuild the list while a keyboard user is on a drag
  // handle; keep that handle focused across the rebuild.
  const focusedDragId = document.activeElement?.closest?.(
    ".task-queue-item",
  )?.dataset?.taskId;
  const keepDragFocus = Boolean(
    focusedDragId && document.activeElement?.classList?.contains("task-queue-drag"),
  );
  renderTaskQueueWarning();
  const panel = $("task-queue");
  const list = $("task-queue-list");
  const count = $("task-queue-count");
  if (!panel || !list) return;
  const items = taskQueue.list();
  const running = taskQueueRunning;
  panel.hidden = items.length === 0 && !running;
  if (count) count.textContent = items.length ? String(items.length) : "";
  const pauseButton = $("task-queue-pause");
  if (pauseButton) {
    pauseButton.textContent = t(taskQueuePaused ? "queue.resume" : "queue.pause");
    pauseButton.setAttribute("aria-pressed", taskQueuePaused ? "true" : "false");
    pauseButton.classList.toggle("paused", taskQueuePaused);
  }
  if (editingTaskId != null && !items.some((item) => item.id === editingTaskId)) {
    editingTaskId = null;
  }
  list.replaceChildren();
  if (running) {
    const row = document.createElement("li");
    row.className = "task-queue-item running";
    const order = document.createElement("span");
    order.className = "task-queue-order";
    order.textContent = "▶";
    const badge = document.createElement("span");
    badge.className = "task-queue-failed task-queue-running-badge";
    badge.textContent = t("queue.running");
    const text = document.createElement("span");
    text.className = "task-queue-text";
    const runningText = String(running.text || t("chat.defaultAttachmentPrompt"));
    const preview = running.attachment?.name
      ? `${runningText} · ${running.attachment.name}`
      : runningText;
    text.textContent = preview;
    text.title = preview;
    const actions = document.createElement("span");
    actions.className = "task-queue-actions";
    actions.append(
      queueActionButton(t("queue.stopRunning"), t("queue.stopRunning"), () => void stopRunningQueuedTask("stop"), "task-queue-action task-queue-text-action"),
      queueActionButton(t("queue.skipRunning"), t("queue.skipRunning"), () => void stopRunningQueuedTask("skip"), "task-queue-action task-queue-text-action"),
    );
    row.append(order, badge, text, actions);
    list.appendChild(row);
  }
  items.forEach((item, index) => {
    const row = document.createElement("li");
    row.className = item.failed
      ? "task-queue-item failed"
      : "task-queue-item";
    row.dataset.taskId = String(item.id);
    const order = document.createElement("span");
    order.className = "task-queue-order";
    order.textContent = String(index + 1);
    const preview = item.attachment?.name
      ? `${item.text} · ${item.attachment.name}`
      : item.text;
    const actions = document.createElement("span");
    actions.className = "task-queue-actions";
    if (editingTaskId === item.id) {
      actions.classList.add("editing");
      const input = document.createElement("input");
      input.type = "text";
      input.className = "task-queue-edit-input";
      input.value = item.text;
      input.setAttribute("aria-label", t("queue.edit"));
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          saveTaskQueueEdit(item.id, input);
        } else if (event.key === "Escape") {
          event.preventDefault();
          cancelTaskQueueEdit();
        }
      });
      actions.append(
        input,
        queueActionButton("✓", t("queue.saveEdit"), () => saveTaskQueueEdit(item.id, input)),
        queueActionButton("×", t("common.cancel"), cancelTaskQueueEdit),
      );
      row.append(order, actions);
      list.appendChild(row);
      return;
    }
    const text = document.createElement("span");
    text.className = "task-queue-text";
    text.textContent = preview;
    text.title = preview;
    if (item.failed) {
      const badge = document.createElement("span");
      badge.className = "task-queue-failed";
      badge.textContent = t("queue.failed");
      actions.append(
        queueActionButton("✎", t("queue.edit"), () => startTaskQueueEdit(item.id)),
        queueActionButton(t("queue.retry"), t("queue.retry"), () => retryQueuedTask(item.id), "task-queue-action task-queue-text-action"),
        queueActionButton(t("queue.skip"), t("queue.skip"), () => removeQueuedTask(item.id), "task-queue-action task-queue-text-action"),
      );
      row.append(
        taskQueueDragHandle(row, item.id),
        order,
        badge,
        text,
        actions,
      );
      list.appendChild(row);
      return;
    }
    actions.append(
      queueActionButton("✎", t("queue.edit"), () => startTaskQueueEdit(item.id)),
      queueActionButton("×", t("queue.remove"), () => removeQueuedTask(item.id)),
    );
    row.append(taskQueueDragHandle(row, item.id), order, text, actions);
    list.appendChild(row);
  });
  if (keepDragFocus) focusTaskQueueDragHandle(focusedDragId);
}

// Move the typed message into the queue and clear the composer for the next
// one. The attachment and skill chip travel with the task that claimed them.
function queueChatMessage(content) {
  const task = {
    text: content || t("chat.defaultAttachmentPrompt"),
    attachment: getPendingAttachment(),
    skills: getPendingSkill() ? [getPendingSkill()] : null,
  };
  if (!getConversationId()) {
    const queued = taskQueue.enqueue(task);
    if (!queued) {
      showNotice(t("queue.full", { limit: TASK_QUEUE_LIMIT }), true);
      return false;
    }
    $("input").value = "";
    clearAttachment();
    clearPendingSkill();
    resizeInput();
    updateSendState();
    renderTaskQueue();
    return true;
  }
  if (taskQueue.size >= TASK_QUEUE_LIMIT) {
    showNotice(t("queue.full", { limit: TASK_QUEUE_LIMIT }), true);
    return false;
  }
  // Saved conversations send the task to the server queue, where the worker
  // runs it even after this page closes. Clear the composer now; on a failed
  // save put the text back when the user has not typed something else.
  const target = getConversationId();
  $("input").value = "";
  clearAttachment();
  clearPendingSkill();
  resizeInput();
  updateSendState();
  void queueApiRequest(target, "/items", { method: "POST", body: task }).then(
    (state) => {
      if (state && getConversationId() === target) {
        applyTaskQueueState(state);
        return;
      }
      if (getConversationId() === target && !$("input").value.trim()) {
        $("input").value = task.text;
        resizeInput();
        updateSendState();
      }
    },
  );
  return true;
}

// A turn just settled: drop this conversation from the live work list, since
// a stale entry can block the queue when a hidden tab misses the push event,
// then start the next waiting task if the conversation is idle.
function resumeQueueAfterTurn(id) {
  if (id) {
    const currentLiveWorkState = getLiveWorkState();
    const turns = currentLiveWorkState.turns.filter(
      (turn) => turn.conversation_id !== id,
    );
    if (turns.length !== currentLiveWorkState.turns.length) {
      setLiveWorkState({ ...currentLiveWorkState, turns });
      renderLiveIndicators();
    }
    if (id === getConversationId()) void loadTaskQueueForConversation(id);
  }
  runNextQueuedTask();
}
// Start the oldest waiting task once the conversation is idle again. A page
// calls this when its turn settles, and the live work list calls it when
// another device's turn ends.
function runNextQueuedTask() {
  // Saved conversations run their queue in the server worker, not here. Only
  // a temporary chat (no conversation id) still runs its queue in this page.
  if (getConversationId()) return;
  // A reload aborts the running request; the page that is leaving must not
  // start the next task, or that task is lost before the new page loads it.
  if (isPageUnloading()) return;
  if (isChatBusy() || attachments.isPreparing() || !taskQueue.size) return;
  if (taskQueuePaused) return;
  // On load the saved queue waits for the first live read, so a turn on
  // another device is seen before a restored task starts.
  if (!isLiveStateLoaded()) return;
  if (runningTurnFor(getLiveWorkState().turns, getConversationId())) return;
  // A previous approval prompt that still waits for an answer holds the queue.
  if (awaitingToolApproval()) return;
  const head = taskQueue.head();
  // A failed task waits for the user to retry or skip it.
  if (!head || head.failed) return;
  const item = taskQueue.next();
  if (!item) return;
  renderTaskQueue();
  // The task that started is no longer waiting: keep the rest safe if the
  // page reloads while this turn runs.
  persistTaskQueue();
  // Not awaited: chatBusy is set synchronously by sendChatMessage, so this
  // call cannot start a second task, and the queued chain drains the next one.
  // The task brings its own attachment and skills, so a draft the user is
  // typing in the composer stays untouched.
  void sendChatMessage(item.text, item.skills, null, {
    queued: true,
    attachment: item.attachment || null,
    queuedTask: item,
  })
    .catch(() => restoreFailedQueuedTask(item))
    .finally(() => runNextQueuedTask());
}
  return {
    get running() {
      return taskQueueRunning;
    },
    loadTaskQueueForConversation,
    persistTaskQueue,
    discardTaskQueue,
    clearTaskQueue,
    stopRunningQueuedTask,
    toggleTaskQueuePause,
    restoreFailedQueuedTask,
    rollbackQueuedAttempt,
    restoreQueuedFailureAfterSwitch,
    renderTaskQueue,
    queueChatMessage,
    resumeQueueAfterTurn,
    runNextQueuedTask,
    bumpSyncToken() {
      taskQueueSyncToken += 1;
    },
  };
}
