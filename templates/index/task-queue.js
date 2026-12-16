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
  return {
    text,
    attachment,
    skills: skills.length ? skills : null,
  };
}

/**
 * @typedef {Object} QueuedTask
 * @property {number} id
 * @property {string} text
 * @property {object|null} attachment
 * @property {string[]|null} skills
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
    /**
     * Remove one waiting task by id; returns whether it was there.
     * @param {number} id
     */
    remove(id) {
      const index = items.findIndex((item) => item.id === id);
      if (index < 0) return false;
      items.splice(index, 1);
      return true;
    },
    clear() {
      items.length = 0;
    },
    /**
     * Replace the waiting tasks with saved ones, oldest first. Each restored
     * task gets a fresh id so a button from the saved list cannot remove a
     * different task.
     * @param {unknown} tasks
     * @returns {number}
     */
    replace(tasks) {
      items.length = 0;
      for (const task of Array.isArray(tasks) ? tasks : []) {
        if (items.length >= limit) break;
        const entry = makeItem(task);
        if (entry) items.push(entry);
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
 * @returns {Record<string, {items: SavedTask[], saved_at: number}>}
 */
function readSavedQueues(storage) {
  /** @type {Record<string, {items: SavedTask[], saved_at: number}>} */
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
      };
    }
  } catch (error) {
    return {};
  }
  return kept;
}

/**
 * Return the saved tasks of one conversation, oldest first.
 * @param {Storage} storage
 * @param {string|null|undefined} conversationId
 */
export function loadSavedTaskQueue(storage, conversationId) {
  if (!conversationId) return [];
  const entry = readSavedQueues(storage)[conversationId];
  return entry ? entry.items.map((item) => ({ ...item })) : [];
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
 */
export function saveSavedTaskQueue(
  storage,
  conversationId,
  tasks,
  now = Date.now(),
) {
  if (!conversationId) return false;
  const queues = readSavedQueues(storage);
  const items = (Array.isArray(tasks) ? tasks : [])
    .map(cleanTask)
    .filter(Boolean)
    .slice(0, TASK_QUEUE_LIMIT);
  if (items.length) {
    queues[conversationId] = {
      items,
      saved_at: Number.isFinite(now) ? now : 0,
    };
    const newest = Object.keys(queues)
      .sort((a, b) => queues[b].saved_at - queues[a].saved_at)
      .slice(0, SAVED_TASK_QUEUE_LIMIT);
    /** @type {Record<string, {items: SavedTask[], saved_at: number}>} */
    const keptQueues = {};
    for (const id of newest) keptQueues[id] = queues[id];
    try {
      storage.setItem(TASK_QUEUES_STORAGE_KEY, JSON.stringify(keptQueues));
      return true;
    } catch (error) {
      return false;
    }
  }
  delete queues[conversationId];
  try {
    storage.setItem(TASK_QUEUES_STORAGE_KEY, JSON.stringify(queues));
    return true;
  } catch (error) {
    return false;
  }
}
