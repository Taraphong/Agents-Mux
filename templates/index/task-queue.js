// Tasks the user leaves in the composer while a turn is still running. They
// run one at a time, in the order they were added, when the current turn ends.
// The queue is plain data so its order and limit are testable without a DOM.
export const TASK_QUEUE_LIMIT = 20;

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

  return {
    /**
     * Add one task at the end. Returns null when the queue is already full.
     * @param {{text?: unknown, attachment?: unknown, skills?: unknown}} task
     * @returns {QueuedTask|null}
     */
    enqueue(task) {
      if (items.length >= limit) return null;
      const attachment =
        task?.attachment && typeof task.attachment === "object"
          ? task.attachment
          : null;
      const skills = Array.isArray(task?.skills)
        ? task.skills.map(String)
        : null;
      /** @type {QueuedTask} */
      const entry = {
        id: nextId++,
        text: String(task?.text ?? ""),
        attachment,
        skills: skills && skills.length ? skills : null,
      };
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
    /** A copy of the waiting tasks, oldest first. */
    list() {
      return items.map((item) => ({ ...item }));
    },
    get size() {
      return items.length;
    },
  };
}
