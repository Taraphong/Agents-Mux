// Update panel: release check, target picker and apply flow.
export function installUpdate({ $, t, showNotice, confirmDialog }) {
// Update section: runs the project's update.sh through the server API.
const UPDATE_POLL_MS = 2000;
const UPDATE_POLL_ATTEMPTS = 90;
// A background refresh must never keep the server from noticing that nobody is
// using the app, so it only runs on real interaction or when the tab returns.
const UPDATE_ACTIVITY_REFRESH_MS = 120000;
function emptyUpdateJob(mode = "") {
  return {
    mode,
    started_at: "",
    finished_at: "",
    ok: null,
    exit_code: null,
    trigger: "",
  };
}
const updateState = {
  loaded: false,
  running: false,
  pending: false,
  restarting: false,
  error: "",
  job: emptyUpdateJob(),
  check: {
    finished_at: "",
    changed: null,
    available: null,
    source: "",
    target: "",
  },
  auto: {
    enabled: true,
    idle_minutes: 30,
    idle_seconds: 0,
    last_auto_check_at: "",
  },
  log: "",
  logTruncated: false,
  appUpdatedAt: "",
  scriptAvailable: false,
};
let updatePollTimer = null;
let updateLastLoadedAt = 0;
let updateNotifiedAt = "";
function updateJobFinished() {
  return Boolean(updateState.job.finished_at);
}
function updateChangedCount() {
  return Number.isFinite(updateState.check.changed) ? updateState.check.changed : 0;
}
function updateAvailable() {
  return updateState.check.available === true;
}
// The page can install the latest release, one release tag, or a branch. The
// names are validated like update.sh validates them, so an invalid value never
// leaves the page.
const UPDATE_TAG_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._+-]{0,99}$/;
const UPDATE_BRANCH_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._\/-]{0,99}$/;
function selectedUpdateTarget() {
  const source = $("update-source").value;
  if (source === "branch") {
    const value = $("update-branch").value.trim();
    return { source, value: value || "main" };
  }
  if (source === "tag")
    return { source, value: $("update-tag").value.trim() };
  return { source: "latest", value: "" };
}
function updateTargetValid(target = selectedUpdateTarget()) {
  if (target.source === "tag") return UPDATE_TAG_PATTERN.test(target.value);
  if (target.source === "branch")
    return (
      UPDATE_BRANCH_PATTERN.test(target.value) &&
      !target.value.includes("..") &&
      !target.value.endsWith("/")
    );
  return target.source === "latest";
}
// A check records the source it compared against, so the banner describes
// that run; an empty source falls back to the page default, branch main.
function updateTargetLabel(source, value) {
  if (source === "tag") return t("settings.updateTargetNameTag", { name: value });
  if (source === "latest") return t("settings.updateTargetNameLatest");
  return t("settings.updateTargetNameBranch", { name: value || "main" });
}
function updateMinutes(value) {
  const minutes = Math.round(Number(value));
  return Number.isFinite(minutes) ? Math.max(0, minutes) : 0;
}
function updateBannerState(state, title, detail = "") {
  return { state, title, detail };
}
function updateBanner() {
  const check = updateState.check;
  if (updateState.restarting)
    return updateBannerState(
      "running",
      t("settings.updateRestarting"),
      t("settings.updateRestartingDetail"),
    );
  if (updateState.error)
    return updateBannerState(
      "error",
      t("settings.updateBannerErrorTitle"),
      updateState.error,
    );
  if (!updateState.loaded)
    return updateBannerState("idle", t("settings.updateLoading"));
  if (updateState.running || updateState.pending)
    return updateBannerState(
      "running",
      t("settings.updateBannerRunningTitle", {
        mode: t(
          updateState.job.mode === "check"
            ? "settings.updateModeCheck"
            : "settings.updateModeApply",
        ),
      }),
      t("settings.updateBannerRunningDetail"),
    );
  if (updateJobFinished() && updateState.job.ok === false)
    return updateBannerState(
      "error",
      t("settings.updateBannerErrorTitle"),
      t("settings.updateError", { code: updateState.job.exit_code ?? "?" }),
    );
  if (updateAvailable())
    return updateBannerState(
      "available",
      t("settings.updateBannerAvailableTitle"),
      t("settings.updateBannerAvailableDetail", {
        count: updateChangedCount(),
        target: updateTargetLabel(check.source, check.target),
      }),
    );
  if (check.available === false)
    return updateBannerState(
      "current",
      t("settings.updateBannerCurrentTitle"),
      t("settings.updateBannerCurrentDetail", {
        time: check.finished_at,
        target: updateTargetLabel(check.source, check.target),
      }),
    );
  if (updateJobFinished())
    return updateBannerState(
      "current",
      t(
        updateState.job.mode === "check"
          ? "settings.updateCheckDone"
          : "settings.updateDone",
        { time: updateState.job.finished_at },
      ),
    );
  return updateBannerState(
    "idle",
    t("settings.updateBannerIdleTitle"),
    t("settings.updateBannerIdleDetail"),
  );
}
function updateAutoStateText() {
  if (!updateState.auto.enabled) return t("settings.updateAutoStateOff");
  return t("settings.updateAutoState", {
    minutes: updateMinutes(updateState.auto.idle_minutes),
    idle: Math.round(updateMinutes(updateState.auto.idle_seconds) / 60),
  });
}
function updateChangesText() {
  if (updateAvailable())
    return t("settings.updateChangeCount", { count: updateChangedCount() });
  return updateState.check.available === false
    ? t("settings.updateNoChanges")
    : t("settings.updateUnknown");
}
function updateFinishedNotice() {
  const job = updateState.job;
  if (job.ok === null)
    return { text: t("settings.updateFinishedUnknown"), failed: false };
  if (job.ok === false)
    return {
      text: t("settings.updateError", { code: job.exit_code ?? "?" }),
      failed: true,
    };
  if (job.mode === "check")
    return {
      text: updateAvailable()
        ? t("settings.updateCheckFound", { count: updateChangedCount() })
        : t("settings.updateUpToDateNotice"),
      failed: false,
    };
  return {
    text: t("settings.updateDone", { time: job.finished_at }),
    failed: false,
  };
}
function renderUpdatePanel() {
  if (!$("update-log")) return;
  $("update-app-updated").textContent =
    updateState.appUpdatedAt || t("settings.updateUnknown");
  $("update-script-state").textContent = updateState.scriptAvailable
    ? t("settings.updateScriptReady")
    : t("settings.updateScriptMissing");
  $("update-script-state").classList.toggle(
    "is-missing",
    updateState.loaded && !updateState.scriptAvailable,
  );
  $("update-last-check").textContent =
    updateState.check.finished_at || t("settings.updateLastCheckNever");
  $("update-changes").textContent = updateChangesText();
  $("update-auto-last").textContent =
    updateState.auto.last_auto_check_at || t("settings.updateAutoNever");
  $("update-auto-state").textContent = updateAutoStateText();
  const banner = updateBanner();
  $("update-banner").dataset.state = banner.state;
  $("update-banner-title").textContent = banner.title;
  $("update-banner-detail").textContent = banner.detail;
  renderUpdateTargetFields();
  // The rail button gets a dot so a new version is visible without opening
  // the Update panel.
  $("settings-tab-update").classList.toggle("has-update", updateAvailable());
  const busy = updateState.running || updateState.pending;
  // The chip and the action buttons share one validity check: an incomplete
  // tag or branch disables both actions, so the page never sends a target the
  // server would reject.
  const target = selectedUpdateTarget();
  const targetValid = updateTargetValid(target);
  $("update-target-summary").textContent = targetValid
    ? updateTargetLabel(target.source, target.value)
    : "";
  $("update-check").disabled = busy || !targetValid;
  $("update-run").disabled =
    busy ||
    (updateState.loaded && !updateState.scriptAvailable) ||
    !targetValid;
  const log = $("update-log");
  log.classList.toggle("is-empty", !updateState.log);
  log.textContent = updateState.log
    ? updateState.logTruncated
      ? `${t("settings.updateLogTruncated")}\n\n${updateState.log}`
      : updateState.log
    : t("settings.updateLogEmpty");
}
// The idle check finishes while nobody watches the page, so its result is
// announced once when the page learns about it.
function notifyUpdateAvailable() {
  const checkedAt = updateState.check.finished_at;
  if (
    updateState.job.trigger !== "auto" ||
    !updateAvailable() ||
    !checkedAt ||
    checkedAt === updateNotifiedAt
  )
    return;
  updateNotifiedAt = checkedAt;
  showNotice(
    t("settings.updateAvailableNotice", { count: updateChangedCount() }),
  );
}
function renderUpdateTargetFields() {
  if (!$("update-source")) return;
  const source = $("update-source").value;
  $("update-tag-field").hidden = source !== "tag";
  $("update-branch-field").hidden = source !== "branch";
  // The segmented buttons are the visible picker; the hidden select keeps the
  // value the rest of the panel already reads.
  document.querySelectorAll("[data-update-source]").forEach((button) => {
    button.setAttribute(
      "aria-pressed",
      String(button.dataset.updateSource === source),
    );
  });
}
async function loadUpdateState(options = {}) {
  try {
    const response = await fetch("/api/update");
    if (!response.ok) throw new Error(t("settings.updateLoadFailed"));
    const data = await response.json();
    updateState.loaded = true;
    updateState.error = "";
    updateState.restarting = false;
    updateState.running = Boolean(data.running);
    updateState.job = data.job || updateState.job;
    updateState.check = data.check || updateState.check;
    updateState.auto = data.auto || updateState.auto;
    updateState.log = data.log || "";
    updateState.logTruncated = Boolean(data.log_truncated);
    updateState.appUpdatedAt = data.app_updated_at || "";
    const savedSource = (data.check && data.check.source) || (data.job && data.job.source) || "";
    const savedTarget = (data.check && data.check.target) || (data.job && data.job.target) || "";
    if (savedSource === "tag" && savedTarget) {
      $("update-source").value = "tag";
      $("update-tag").value = savedTarget;
    } else if (savedSource === "branch" && savedTarget) {
      $("update-source").value = "branch";
      $("update-branch").value = savedTarget;
    } else if (savedSource === "latest") {
      $("update-source").value = "latest";
      $("update-tag").value = "";
      $("update-branch").value = "";
    } else {
      $("update-source").value = "branch";
      $("update-branch").value = "main";
    }
    updateState.scriptAvailable = Boolean(data.script_available);
  } catch (error) {
    if (updateState.pending) {
      // The updater restarts the server, so a failed request is expected here.
      updateState.restarting = true;
      updateState.error = "";
    } else if (!options.quiet) {
      // A background refresh stays silent: the panel keeps its last result.
      updateState.error = error.message || t("settings.updateLoadFailed");
    }
  }
  updateLastLoadedAt = Date.now();
  renderUpdatePanel();
  notifyUpdateAvailable();
}
function pollUpdateState(attempt = 0) {
  clearTimeout(updatePollTimer);
  updatePollTimer = setTimeout(async () => {
    await loadUpdateState();
    if (updateState.restarting || updateState.error) {
      // The server is restarting; keep retrying for a while.
      if (attempt < UPDATE_POLL_ATTEMPTS) pollUpdateState(attempt + 1);
      else {
        // Out of retries: drop the stale busy/restarting state so the section
        // shows an error and its buttons (the retry action) stay usable.
        updateState.pending = false;
        updateState.running = false;
        updateState.restarting = false;
        updateState.error = t("settings.updateLoadFailed");
        renderUpdatePanel();
      }
      return;
    }
    if (updateState.running) {
      pollUpdateState(attempt);
      return;
    }
    if (updateJobFinished()) {
      // The updater may still be writing its final line after the restart.
      if (updateState.job.ok === null && attempt < 5) {
        pollUpdateState(attempt + 1);
        return;
      }
      updateState.pending = false;
      renderUpdatePanel();
      const notice = updateFinishedNotice();
      showNotice(notice.text, notice.failed);
      return;
    }
    if (attempt < 3) pollUpdateState(attempt + 1);
    else {
      updateState.pending = false;
      renderUpdatePanel();
    }
  }, UPDATE_POLL_MS);
}
async function startUpdate(mode) {
  const target = selectedUpdateTarget();
  if (
    mode === "apply" &&
    !(await confirmDialog({
      title: t("common.confirmTitle"),
      text: t("settings.updateConfirm", {
        target: updateTargetLabel(target.source, target.value),
      }),
      confirmLabel: t("common.confirm"),
    }))
  )
    return;
  updateState.error = "";
  updateState.restarting = false;
  updateState.running = true;
  updateState.pending = true;
  updateState.job = { ...emptyUpdateJob(mode), trigger: "web" };
  renderUpdatePanel();
  try {
    const response = await fetch("/api/update/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode,
        source: target.source,
        value: target.value,
      }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok)
      throw new Error(data.error || t("settings.updateFailed"));
    showNotice(
      mode === "check"
        ? t("settings.updateCheckStarted")
        : t("settings.updateRunStarted"),
    );
    pollUpdateState();
  } catch (error) {
    updateState.running = false;
    updateState.pending = false;
    updateState.error = error.message || t("settings.updateFailed");
    renderUpdatePanel();
    showNotice(updateState.error, true);
  }
}
$("update-source").addEventListener("change", renderUpdatePanel);
document.querySelectorAll("[data-update-source]").forEach((button) => {
  button.addEventListener("click", () => {
    if ($("update-source").value === button.dataset.updateSource) return;
    $("update-source").value = button.dataset.updateSource;
    renderUpdatePanel();
  });
});
["update-tag", "update-branch"].forEach((id) =>
  $(id).addEventListener("input", () => renderUpdatePanel()),
);
$("update-check").addEventListener("click", () => startUpdate("check"));
$("update-run").addEventListener("click", () => startUpdate("apply"));
// The idle check fields belong to the settings form, so the main Save button
// stores them; this only keeps the number field enabled with the switch.
$("update_auto_check").addEventListener("change", () => {
  $("update_idle_minutes").disabled = !$("update_auto_check").checked;
});
function refreshUpdateIfStale() {
  if (Date.now() - updateLastLoadedAt < UPDATE_ACTIVITY_REFRESH_MS) return;
  loadUpdateState({ quiet: true });
}
["pointerdown", "keydown"].forEach((name) =>
  document.addEventListener(name, refreshUpdateIfStale, { passive: true }),
);
document.addEventListener("visibilitychange", () => {
  // Coming back is when the result of the idle check matters most.
  if (!document.hidden) loadUpdateState({ quiet: true });
});
// Keep the panel live if the page opened while an update (or its restart) runs.
loadUpdateState().then(() => {
  if (updateState.running) pollUpdateState();
});
  return {
    load: loadUpdateState,
    render: renderUpdatePanel,
  };
}
