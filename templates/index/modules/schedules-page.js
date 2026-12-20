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
  getChatModels,
  getModelOptions,
}) {
  const state = { currentSchedules: [], currentScheduleTimezone: "", scheduleListSignature: "", scheduleLoadInFlight: false };
let currentScheduleModels = [];
let currentScheduleSelected = "";
let currentScheduleProvider = "";
let currentScheduleEditingId = "";
let scheduleModelsRequest = 0;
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
        ${job.discord_channel_id && job.last_status === "success" && !job.discord_delivered
          ? `<button type="button" class="danger" data-schedule-action="redeliver">${t("schedule.redeliver")}</button>`
          : ""}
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
$("schedule-preset").addEventListener("change", () => {
  if ($("schedule-preset").value)
    $("schedule-expression").value = $("schedule-preset").value;
});
function updateScheduleFormMode() {
  const editing = Boolean(currentScheduleEditingId);
  $("schedule-submit").textContent = t(
    editing ? "schedule.saveEdit" : "schedule.add",
  );
  $("schedule-cancel").hidden = !editing;
}
function resetScheduleForm() {
  currentScheduleEditingId = "";
  $("schedule-form").reset();
  updateScheduleFormMode();
}
$("schedule-form").addEventListener("reset", () => {
  currentScheduleSelected = "";
  currentScheduleProvider = "";
  currentScheduleEditingId = "";
  updateScheduleFormMode();
  void refreshScheduleModels("", "");
});
$("schedule-cancel").addEventListener("click", () => {
  resetScheduleForm();
  showNotice(t("schedule.editCancelled"));
});
function updateScheduleProviderOptions(selected = currentScheduleProvider) {
  const select = $("schedule-provider");
  if (!select) return;
  // Every supported provider belongs here: the per-job choice is independent
  // of the providers shown in the Connection picker.
  const ids = Object.keys(PROVIDER_LABELS_WEB);
  if (selected && !ids.includes(selected)) ids.unshift(selected);
  select.innerHTML =
    `<option value="">${escapeHtml(t("schedule.useMainProvider"))}</option>` +
    ids
      .map(
        (provider) =>
          `<option value="${escapeHtml(provider)}">${escapeHtml(PROVIDER_LABELS_WEB[provider] || provider)}</option>`,
      )
      .join("");
  select.value = selected && ids.includes(selected) ? selected : "";
  currentScheduleProvider = select.value;
}
function updateScheduleModelOptions(
  models,
  selected = "",
  provider = currentScheduleProvider,
) {
  const select = $("schedule-model");
  const choices = models || [];
  const blank = provider
    ? `<option value="" disabled>${escapeHtml(t("schedule.selectProviderModel"))}</option>`
    : `<option value="">${escapeHtml(t("schedule.useMainModel"))}</option>`;
  select.innerHTML =
    blank +
    choices
      .map(
        (model) =>
          `<option value="${escapeHtml(model.id || model)}">${escapeHtml(model.name || model.id || model)}</option>`,
      )
      .join("");
  if (
    selected &&
    !choices.some((model) => (model.id || model) === selected)
  ) {
    // Keep a stored model selectable even when the provider list changed.
    select.insertAdjacentHTML(
      "beforeend",
      `<option value="${escapeHtml(selected)}">${escapeHtml(selected)}</option>`,
    );
  }
  select.value = selected || "";
  select.setAttribute("aria-required", provider ? "true" : "false");
  currentScheduleModels = choices;
  currentScheduleSelected = select.value;
}
async function refreshScheduleModels(provider, selected = "") {
  const generation = ++scheduleModelsRequest;
  if (!provider) {
    updateScheduleModelOptions(getChatModels(), selected, "");
    return;
  }
  try {
    const response = await fetch(
      `/api/models?provider=${encodeURIComponent(provider)}`,
    );
    const data = await response.json().catch(() => ({}));
    if (generation !== scheduleModelsRequest) return;
    const models =
      Array.isArray(data.models) && data.models.length
        ? data.models
        : getModelOptions(provider).map((id) => ({ id }));
    updateScheduleModelOptions(models, selected, provider);
  } catch (error) {
    if (generation !== scheduleModelsRequest) return;
    updateScheduleModelOptions(
      getModelOptions(provider).map((id) => ({ id })),
      selected,
      provider,
    );
  }
}
$("schedule-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const submitButton = $("schedule-submit");
  if (submitButton.disabled) return;
  const editing = Boolean(currentScheduleEditingId);
  const provider = $("schedule-provider").value;
  const model = $("schedule-model").value;
  if (provider && !model) {
    return showNotice(t("schedule.modelRequired"), true);
  }
  submitButton.disabled = true;
  try {
  const response = await fetch(editing ? `/api/schedules/${currentScheduleEditingId}` : "/api/schedules", {
    method: editing ? "PATCH" : "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: $("schedule-name").value.trim(),
      schedule: $("schedule-expression").value.trim(),
      provider,
      model,
      discord_channel_id: $("schedule-discord-channel").value.trim(),
      key_names: $("schedule-key-names").value
        .split(",")
        .map((item) => item.trim())
        .filter((item) => item.length > 0),
      prompt: $("schedule-prompt").value.trim(),
      enabled: $("schedule-enabled").checked,
    }),
  });
  const data = await response.json();
  if (!response.ok)
    return showNotice(data.error || t("schedule.addFailed"), true);
  resetScheduleForm();
  await loadSchedules();
  showNotice(t(editing ? "schedule.updated" : "schedule.added"));
  } catch (error) {
    showNotice(t("schedule.addFailed"), true);
  } finally {
    submitButton.disabled = false;
  }
});
$("schedule-list").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-schedule-action]");
  if (!button) return;
  const id = button.closest("[data-schedule-id]").dataset.scheduleId;
  if (button.dataset.scheduleAction === "edit") {
    const job = state.currentSchedules.find((item) => item.id === id);
    if (!job) return;
    currentScheduleEditingId = id;
    $("schedule-name").value = job.name || "";
    $("schedule-expression").value = job.schedule || "";
    $("schedule-provider").value = job.provider || "";
    currentScheduleProvider = $("schedule-provider").value;
    await refreshScheduleModels(job.provider || "", job.model || "");
    $("schedule-discord-channel").value = job.discord_channel_id || "";
    $("schedule-key-names").value = (job.key_names || []).join(", ");
    $("schedule-prompt").value = job.prompt || "";
    $("schedule-enabled").checked = job.enabled !== false;
    updateScheduleFormMode();
    $("schedule-name").focus();
    showNotice(t("schedule.editing"));
    return;
  }
  if (button.dataset.scheduleAction === "run") {
    if (button.disabled) return;
    button.disabled = true;
    try {
    const response = await fetch(`/api/schedules/${id}/run`, { method: "POST" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || t("schedule.addFailed"));
    showNotice(data.error || t("schedule.started"), !response.ok);
    await loadSchedules();
    } catch (error) {
      showNotice(error.message || t("schedule.addFailed"), true);
    } finally {
      button.disabled = false;
    }
    return;
  }
  if (button.dataset.scheduleAction === "redeliver") {
    if (button.disabled) return;
    button.disabled = true;
    try {
      const response = await fetch(`/api/schedules/${id}/discord/redeliver`, {
        method: "POST",
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || t("schedule.addFailed"));
      showNotice(t("schedule.redelivered"));
      await loadSchedules();
    } catch (error) {
      showNotice(error.message || t("schedule.addFailed"), true);
    } finally {
      button.disabled = false;
    }
    return;
  }
  if (button.disabled) return;
  button.disabled = true;
  try {
  if (button.dataset.scheduleAction === "delete") {
    const response = await fetch(`/api/schedules/${id}`, { method: "DELETE" });
    if (!response.ok) throw new Error(t("schedule.addFailed"));
  } else {
    const response = await fetch(`/api/schedules/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        enabled: button.dataset.enabled !== "true",
      }),
    });
    if (!response.ok) throw new Error(t("schedule.addFailed"));
  }
  await loadSchedules();
  } catch (error) {
    showNotice(error.message || t("schedule.addFailed"), true);
  } finally {
    button.disabled = false;
  }
});
$("schedule-provider").addEventListener("change", (event) => {
  currentScheduleProvider = event.target.value;
  currentScheduleSelected = "";
  void refreshScheduleModels(currentScheduleProvider, "");
});
$("schedule-model").addEventListener("change", (event) => {
  currentScheduleSelected = event.target.value;
});
  return {
    render: renderSchedules,
    load: loadSchedules,
    start: startScheduleRefresh,
    stop: stopScheduleRefresh,
    items: () => state.currentSchedules,
    timezone: () => state.currentScheduleTimezone,
    get currentProvider() {
      return currentScheduleProvider;
    },
    get currentModels() {
      return currentScheduleModels;
    },
    get currentSelected() {
      return currentScheduleSelected;
    },
    updateScheduleProviderOptions,
    updateScheduleModelOptions,
    updateScheduleFormMode,
  };
}
