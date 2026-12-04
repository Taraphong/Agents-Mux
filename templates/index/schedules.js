/** @param {Array<Record<string, string|number|boolean|null>>|null|undefined} items */
export function schedulesSignature(items) {
  return JSON.stringify((items || []).map((job) => [
    job.id, job.name, job.schedule, job.model, job.enabled, job.last_status,
    job.retry_at, job.prompt, job.discord_channel_id,
  ]));
}

/**
 * @param {{loadSchedules: (options: {quiet: boolean}) => unknown,
 *   activeView: () => string, isHidden: () => boolean,
 *   setIntervalFn?: (callback: () => void, delay: number) => number,
 *   clearIntervalFn?: (timer: number) => void, intervalMs?: number}} dependencies
 */
export function createScheduleRefresh({
  loadSchedules, activeView, isHidden,
  setIntervalFn = globalThis.setInterval, clearIntervalFn = globalThis.clearInterval,
  intervalMs = 20000,
}) {
  /** @type {number|null} */
  let timer = null;
  function stop() {
    if (timer === null) return;
    clearIntervalFn(timer);
    timer = null;
  }
  function start() {
    stop();
    timer = setIntervalFn(() => {
      if (!isHidden() && activeView() === "schedule") loadSchedules({ quiet: true });
    }, intervalMs);
  }
  function onVisibilityChange() {
    if (!isHidden() && activeView() === "schedule") loadSchedules({ quiet: true });
  }
  return { start, stop, onVisibilityChange };
}

/**
 * @param {{retry_at?: string|null}|null|undefined} job
 * @param {(key: string, values: {time: string}) => string} t
 * @param {number} [now]
 * @param {DateConstructor} [DateType]
 */
export function scheduleRetryText(job, t, now = Date.now(), DateType = Date) {
  const raw = String((job && job.retry_at) || "").trim();
  if (!raw) return "";
  const moment = new DateType(raw);
  if (Number.isNaN(moment.getTime()) || moment.getTime() <= now) return "";
  const time = `${String(moment.getHours()).padStart(2, "0")}:${String(moment.getMinutes()).padStart(2, "0")}`;
  return t("schedule.retryAt", { time });
}
