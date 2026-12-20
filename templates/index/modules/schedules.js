/** @param {Array<Record<string, string|number|boolean|null>>|null|undefined} items */
export function schedulesSignature(items) {
  return JSON.stringify((items || []).map((job) => [
    job.id, job.name, job.schedule, job.model, job.enabled, job.last_status,
    job.retry_at, job.prompt, job.discord_channel_id, Boolean(job.running),
    job.discord_delivered, job.discord_error,
  ]));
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
