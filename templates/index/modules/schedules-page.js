export function installSchedules({
  $,
  t,
  escapeHtml,
  showNotice,
  activeView,
  createViewRefresh,
  PROVIDER_LABELS_WEB,
  scheduleRetryText,
  schedulesSignature,
}) {
  const state = { currentSchedules: [], currentScheduleTimezone: "", scheduleListSignature: "", scheduleLoadInFlight: false };
function scheduleStatusText(value) {
  const status = String(value || "").trim();
  if (!status) return t("schedule.neverRun");
  // Jobs saved before the upgrade kept the Thai status values on disk.
  if (status === "success" || status === "สำเร็จ")
    return t("schedule.success");
  if (status === "failed" || status === "ล้มเหลว")
    return t("schedule.failed");
  return status;
}
function renderSchedules(items) {
  const list = $("schedule-list");
  if (!items.length) {
    list.innerHTML = `<p class="hint">${escapeHtml(t("schedule.empty"))}</p>`;
    return;
  }
  list.innerHTML = items
    .map(
      (job) => `
    <div class="schedule-item" data-schedule-id="${escapeHtml(job.id)}">
      <strong>${escapeHtml(job.name)}</strong>${job.running ? ` <span class="schedule-running">${escapeHtml(t("schedule.running"))}</span>` : ""}
      <small>${escapeHtml(job.schedule)} · ${job.provider ? `${escapeHtml(PROVIDER_LABELS_WEB[job.provider] || job.provider)} · ` : ""}${job.model ? `${escapeHtml(t("schedule.modelLabel", { model: job.model }))} · ` : ""}${job.enabled ? t("schedule.enabled") : t("schedule.disabled")} · ${escapeHtml(scheduleStatusText(job.last_status))}${scheduleRetryText(job, t) ? ` · ${escapeHtml(scheduleRetryText(job, t))}` : ""}</small>
      <small>${escapeHtml(job.prompt)}</small>
      ${job.discord_channel_id ? `<small>${escapeHtml(t("schedule.discordChannel", { id: job.discord_channel_id }))}</small>` : ""}
      <div class="schedule-item-actions">
        <button type="button" data-schedule-action="run">${t("schedule.runNow")}</button>
        <button type="button" data-schedule-action="edit">${t("schedule.edit")}</button>
        <button type="button" data-schedule-action="toggle" data-enabled="${job.enabled ? "true" : "false"}">${job.enabled ? t("schedule.toggleDisable") : t("schedule.toggleEnable")}</button>
        <button type="button" class="danger" data-schedule-action="delete">${t("common.delete")}</button>
      </div>
    </div>`,
    )
    .join("");
}
async function loadSchedules(options = {}) {
  // A background refresh must not stack requests or scold the user with a
  // notice every time the server is busy; the button and page loads still do.
  const quiet = Boolean(options.quiet);
  if (state.scheduleLoadInFlight) return;
  state.scheduleLoadInFlight = true;
  try {
    const response = await fetch("/api/schedules");
    // A 401 answers with HTML, so the failure must be reported instead of
    // leaving the old list on screen as if it were current.
    if (!response.ok) throw new Error(`${response.status}`);
    const data = await response.json();
    state.currentSchedules = data.items || [];
    state.currentScheduleTimezone =
      data.timezone || t("schedule.timezoneFallback");
    $("schedule-timezone").textContent = state.currentScheduleTimezone;
    const signature = schedulesSignature(state.currentSchedules);
    if (signature !== state.scheduleListSignature) {
      state.scheduleListSignature = signature;
      renderSchedules(state.currentSchedules);
    }
  } catch (error) {
    if (!quiet)
      showNotice(t("schedule.loadFailed", { error: error.message }), true);
  } finally {
    state.scheduleLoadInFlight = false;
  }
}
const scheduleRefresh = createViewRefresh({
  view: "schedule",
  refresh: () => loadSchedules({ quiet: true }),
  activeView,
  isHidden: () => document.hidden,
});
function stopScheduleRefresh() { scheduleRefresh.stop(); }
function startScheduleRefresh() { scheduleRefresh.start(); }
document.addEventListener("visibilitychange", scheduleRefresh.onVisibilityChange);
  return {
    render: renderSchedules,
    load: loadSchedules,
    start: startScheduleRefresh,
    stop: stopScheduleRefresh,
    items: () => state.currentSchedules,
    timezone: () => state.currentScheduleTimezone,
  };
}
