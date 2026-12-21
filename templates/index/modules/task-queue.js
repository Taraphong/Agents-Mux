// Tasks the user leaves in the composer while a turn is still running. They
// run one at a time, in the order they were added, when the current turn ends.
// The queue is plain data so its order and limit are testable without a DOM.
export const TASK_QUEUE_LIMIT = 20;
// One browser keeps the waiting tasks of each conversation, so a reload or
// coming back to a conversation can run them again. Only the newest
// conversations are kept; an old conversation simply has no saved queue.
export const TASK_QUEUES_STORAGE_KEY = "ai-control-center-task-queues";
export const SAVED_TASK_QUEUE_LIMIT = 50;

/**
 * @typedef {Object} SavedTask
 * @property {string} text
 * @property {object|null} attachment
 * @property {string[]|null} skills
 * @property {boolean} [failed]
 */

/**
 * Keep only the durable fields of one task. A task without text and without an
 * attachment cannot be sent, so it is dropped.
 * @param {unknown} task
 * @returns {SavedTask|null}
 */
function cleanTask(task) {
  const source = /** @type {Record<string, unknown>} */ (
    task && typeof task === "object" ? task : {}
  );
  const text = String(source.text ?? "");
  const rawAttachment = source.attachment;
  const attachment =
    rawAttachment &&
    typeof rawAttachment === "object" &&
    !Array.isArray(rawAttachment)
      ? rawAttachment
      : null;
  const skills = Array.isArray(source.skills)
    ? [...new Set(source.skills.map(String).filter(Boolean))]
    : [];
  if (!text.trim() && !attachment) return null;
  /** @type {SavedTask} */
  const kept = {
    text,
    attachment,
    skills: skills.length ? skills : null,
  };
  if (source.failed === true) kept.failed = true;
  return kept;
}

/**
 * @typedef {Object} QueuedTask
 * @property {number|string} id
 * @property {string} text
 * @property {object|null} attachment
 * @property {string[]|null} skills
 * @property {boolean} [failed]
 */

/**
 * @param {{limit?: number}} [options]
 */
export function createTaskQueue({ limit = TASK_QUEUE_LIMIT } = {}) {
  /** @type {QueuedTask[]} */
  const items = [];
  let nextId = 1;

  /** @param {unknown} task */
  const makeItem = (task) => {
    const clean = cleanTask(task);
    return clean ? { id: nextId++, ...clean } : null;
  };

  return {
    /**
     * Add one task at the end. Returns null when the queue is full.
     * @param {{text?: unknown, attachment?: unknown, skills?: unknown}} task
     * @returns {QueuedTask|null}
     */
    enqueue(task) {
      if (items.length >= limit) return null;
      const entry = makeItem(task);
      if (!entry) return null;
      items.push(entry);
      return entry;
    },
    /** Take the oldest task, or null when the queue is empty. */
    next() {
      return items.shift() ?? null;
    },
    /** Look at the oldest task without removing it. */
    head() {
      return items[0] ? { ...items[0] } : null;
    },
    /**
     * Put a failed task back at the front with a fresh id and mark it failed,
     * so it waits for the user to retry or skip it.
     * @param {unknown} task
     * @returns {QueuedTask|null}
     */
    restoreFailed(task) {
      if (items.length >= limit) return null;
      const clean = cleanTask(task);
      if (!clean) return null;
      clean.failed = true;
      const entry = makeItem(clean);
      if (!entry) return null;
      items.unshift(entry);
      return entry;
    },
    /**
     * Remove one waiting task by id; returns whether it was there.
     * @param {number|string} id
     */
    remove(id) {
      const index = items.findIndex((item) => item.id === id);
      if (index < 0) return false;
      items.splice(index, 1);
      return true;
    },
    /**
     * Replace the text of one waiting task. Empty text is refused.
     * @param {number|string} id
     * @param {unknown} text
     */
    edit(id, text) {
      const trimmed = String(text ?? "").trim();
      if (!trimmed) return false;
      const item = items.find((entry) => entry.id === id);
      if (!item) return false;
      item.text = trimmed;
      return true;
    },
    /**
     * Whether moving one waiting task by an offset would change the order,
     * without changing it. Callers that mirror the server use this before a
     * request so an edge move is skipped without mutating the local queue.
     * @param {number|string} id
     * @param {number} offset
     */
    canMove(id, offset) {
      const index = items.findIndex((item) => item.id === id);
      const target = index + offset;
      return index >= 0 && target >= 0 && target < items.length;
    },
    /**
     * Move one waiting task up (-1) or down (1) by one place.
     * @param {number|string} id
     * @param {number} offset
     */
    move(id, offset) {
      const index = items.findIndex((item) => item.id === id);
      const target = index + offset;
      if (index < 0 || target < 0 || target >= items.length) return false;
      [items[index], items[target]] = [items[target], items[index]];
      return true;
    },
    /**
     * Move one waiting task to a zero-based position in the queue.
     * @param {number|string} id
     * @param {number} index
     */
    reorder(id, index) {
      const from = items.findIndex((item) => item.id === id);
      if (
        from < 0 ||
        !Number.isInteger(index) ||
        index < 0 ||
        index >= items.length
      ) {
        return false;
      }
      if (from === index) return false;
      const [item] = items.splice(from, 1);
      items.splice(index, 0, item);
      return true;
    },
    /**
     * Move a failed task to the front and clear its failed mark so it runs
     * again. Only failed tasks can be retried this way.
     * @param {number|string} id
     */
    retry(id) {
      const index = items.findIndex((item) => item.id === id);
      if (index < 0 || !items[index].failed) return false;
      const [item] = items.splice(index, 1);
      delete item.failed;
      items.unshift(item);
      return true;
    },
    clear() {
      items.length = 0;
    },
    /**
     * Replace the waiting tasks with another list, oldest first. By default
     * each restored task gets a fresh id so a button from an old list cannot
     * remove a different task. Server-backed queues pass `keepIds` so their
     * stable string ids stay valid for actions.
     * @param {unknown} tasks
     * @param {{keepIds?: boolean}} [options]
     * @returns {number}
     */
    replace(tasks, { keepIds = false } = {}) {
      items.length = 0;
      for (const task of Array.isArray(tasks) ? tasks : []) {
        if (items.length >= limit) break;
        const clean = cleanTask(task);
        if (!clean) continue;
        const source = /** @type {Record<string, unknown>} */ (
          task && typeof task === "object" ? task : {}
        );
        const sourceId = source.id;
        const id =
          keepIds &&
          (typeof sourceId === "string" || typeof sourceId === "number") &&
          String(sourceId)
            ? sourceId
            : nextId++;
        items.push({ id, ...clean });
      }
      return items.length;
    },
    /** A copy of the waiting tasks, oldest first. */
    list() {
      return items.map((item) => ({ ...item }));
    },
    get size() {
      return items.length;
    },
  };
}

/**
 * Read the whole saved queue map, dropping entries that lost their shape.
 * @param {Storage} storage
 * @returns {Record<string, {items: SavedTask[], saved_at: number, paused: boolean}>}
 */
function readSavedQueues(storage) {
  /** @type {Record<string, {items: SavedTask[], saved_at: number, paused: boolean}>} */
  const kept = {};
  try {
    const raw = JSON.parse(storage.getItem(TASK_QUEUES_STORAGE_KEY) || "{}");
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return kept;
    for (const [conversationId, entry] of Object.entries(raw)) {
      if (!conversationId || !entry || typeof entry !== "object") continue;
      const items = (Array.isArray(entry.items) ? entry.items : [])
        .map(cleanTask)
        .filter(Boolean);
      if (!items.length) continue;
      const savedAt = Number(entry.saved_at);
      kept[conversationId] = {
        items,
        saved_at: Number.isFinite(savedAt) ? savedAt : 0,
        paused: entry.paused === true,
      };
    }
  } catch (error) {
    return {};
  }
  return kept;
}

/**
 * Return the saved tasks and paused flag of one conversation.
 * @param {Storage} storage
 * @param {string|null|undefined} conversationId
 */
export function loadSavedTaskQueueState(storage, conversationId) {
  if (!conversationId) return { items: [], paused: false };
  const entry = readSavedQueues(storage)[conversationId];
  if (!entry) return { items: [], paused: false };
  return {
    items: entry.items.map((item) => ({ ...item })),
    paused: Boolean(entry.paused),
  };
}

/**
 * Return the saved tasks of one conversation, oldest first.
 * @param {Storage} storage
 * @param {string|null|undefined} conversationId
 */
export function loadSavedTaskQueue(storage, conversationId) {
  return loadSavedTaskQueueState(storage, conversationId).items;
}

/**
 * Save the waiting tasks of one conversation. An empty list removes the saved
 * queue of that conversation. Returns false when storage refuses the write
 * (private mode, quota, or a task too large for the browser store); the queue
 * then still works for this page but is not kept across a reload.
 * @param {Storage} storage
 * @param {string|null|undefined} conversationId
 * @param {unknown} tasks
 * @param {number} [now]
 * @param {boolean} [paused]
 */
export function saveSavedTaskQueue(
  storage,
  conversationId,
  tasks,
  now = Date.now(),
  paused = false,
) {
  if (!conversationId) return false;
  const queues = readSavedQueues(storage);
  const items = (Array.isArray(tasks) ? tasks : [])
    .map(cleanTask)
    .filter(Boolean)
    .slice(0, TASK_QUEUE_LIMIT);
  /** @type {Record<string, {items: SavedTask[], saved_at: number, paused: boolean}>} */
  let nextQueues = queues;
  if (items.length) {
    queues[conversationId] = {
      items,
      saved_at: Number.isFinite(now) ? now : 0,
      paused: Boolean(paused),
    };
    const newest = Object.keys(queues)
      .sort((a, b) => queues[b].saved_at - queues[a].saved_at)
      .slice(0, SAVED_TASK_QUEUE_LIMIT);
    nextQueues = {};
    for (const id of newest) nextQueues[id] = queues[id];
  } else {
    delete queues[conversationId];
  }
  try {
    storage.setItem(TASK_QUEUES_STORAGE_KEY, JSON.stringify(nextQueues));
    return true;
  } catch (error) {
    return false;
  }
}
export { installTaskQueue } from "./task-queue-page.js";
