// Memory dashboard: status, entries, manual runs and the model picker that
// belongs to the Memory settings panel.
export function installMemory({ $, t, escapeHtml, showNotice, getChatModels }) {
  let memoryModelsRequest = 0;
let memoryStatusCache = null;
let memoryEntriesCache = { items: [], dreams: "" };
// Two loads can finish out of order; only the newest may update the caches.
let memoryLoadGeneration = 0;
let memoryLoaded = false;
function renderMemory() {
  if (memoryStatusCache) renderMemoryStatus(memoryStatusCache);
  renderMemoryEntries(memoryEntriesCache.items);
  $("memory-dreams").textContent =
    memoryEntriesCache.dreams || t("memory.noDreams");
}
function memoryPhaseLabel(phase) {
  if (phase === "light") return t("memory.phaseLight");
  if (phase === "rem") return t("memory.phaseRem");
  if (phase === "deep") return t("memory.phaseDeep");
  return phase;
}
function memoryStatusLabel(value) {
  if (value === "ok") return t("memory.statusOk");
  if (value === "degraded") return t("memory.statusDegraded");
  if (value === "failed") return t("memory.statusFailed");
  return value || "—";
}
function renderMemoryStatus(data) {
  const caps = data.capabilities || {};
  const stats = data.last_stats || {};
  const cells = [
    [t("memory.schedule"), data.schedule || "—"],
    [t("memory.threshold"), Number(data.threshold ?? 0).toFixed(2)],
    [
      t("memory.idle"),
      t("memory.idleMinutes", { minutes: data.idle_minutes ?? 0 }),
    ],
    [t("memory.messages"), String(data.messages ?? 0)],
    [t("memory.conversations"), String(data.conversations ?? 0)],
    [t("memory.promoted"), String(data.promoted_entries ?? 0)],
    [
      t("memory.index"),
      `${caps.vector || "?"} · FTS5 ${caps.fts5 ? "✓" : "✗"}`,
    ],
  ];
  $("memory-status").innerHTML = cells
    .map(
      ([label, value]) =>
        `<div class="memory-stat"><small>${escapeHtml(label)}</small><strong>${escapeHtml(String(value))}</strong></div>`,
    )
    .join("");
  const last = data.last_run_at
    ? t("memory.lastRunLine", {
        time: data.last_run_at,
        status: memoryStatusLabel(data.last_run_status),
      })
    : t("memory.neverRun");
  // A run names the phase it works on now, so a long pass shows progress.
  const phase = data.progress && data.progress.phase ? String(data.progress.phase) : "";
  const runningText = phase
    ? t("memory.runningPhase", { phase: memoryPhaseLabel(phase) })
    : data.running
      ? t("memory.running")
      : "";
  const extra = `${last}${runningText ? ` · ${runningText}` : ""}${
    stats.promoted !== undefined
      ? ` · ${t("memory.lastRunPromoted", { count: stats.promoted })}`
      : ""
  }`;
  $("memory-last-run").textContent = extra;
  $("memory-capability").textContent = t("memory.capability", {
    version: caps.sqlite_version || "?",
    fts: caps.fts5 ? "✓" : "✗",
    vector: caps.vector || "?",
    embedding: caps.embedding || "?",
  });
  const paths = data.paths || {};
  $("memory-paths").textContent = t("memory.paths", {
    memory: paths.memory_file || "?",
    dreams: paths.dreams_file || "?",
    db: paths.database || "?",
  });
}
// Memory text often carries **emphasis** and `inline code` from the nightly
// summary. Escape first, then turn just those two markers into markup so a
// path or a stray angle bracket can never become HTML.
function memoryTextHtml(text) {
  return escapeHtml(text)
    .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`\n]+)`/g, "<code>$1</code>");
}
function renderMemoryEntries(items) {
  const list = $("memory-entries");
  if (!items.length) {
    list.innerHTML = `<p class="hint">${escapeHtml(t("memory.empty"))}</p>`;
    return;
  }
  list.innerHTML = items
    .map(
      (item) => `
    <div class="memory-entry">
      <div class="memory-entry-text">${memoryTextHtml(item.text || "")}</div>
      <div class="memory-entry-meta">
        <span class="memory-score">${escapeHtml(t("memory.score"))} ${Number(item.score || 0).toFixed(2)}</span>
        <span class="memory-date">${escapeHtml(item.date || "")}</span>
        ${item.pinned ? `<span class="memory-pinned">${escapeHtml(t("memory.pinned"))}</span>` : ""}
        <div class="memory-entry-actions">
          <button type="button" class="memory-pin" data-memory-pin="${escapeHtml(item.id)}" data-pinned="${item.pinned ? "1" : "0"}">${escapeHtml(t(item.pinned ? "memory.unpin" : "memory.pin"))}</button>
          <button type="button" class="danger" data-memory-id="${escapeHtml(item.id)}">${escapeHtml(t("memory.forget"))}</button>
        </div>
      </div>
    </div>`,
    )
    .join("");
}
async function loadMemory() {
  const generation = ++memoryLoadGeneration;
  // A live refresh keeps the entries on screen instead of flashing the
  // placeholder every time another device runs the engine.
  if (!memoryLoaded) {
    $("memory-entries").innerHTML = `<p class="hint">${escapeHtml(t("memory.loading"))}</p>`;
  }
  try {
    const [statusResponse, entriesResponse] = await Promise.all([
      fetch("/api/memory/status"),
      fetch("/api/memory/entries"),
    ]);
    if (!statusResponse.ok) throw new Error(`HTTP ${statusResponse.status}`);
    // A failed read is not an empty collection: report it instead of showing
    // "nothing has passed the threshold".
    if (!entriesResponse.ok) throw new Error(`HTTP ${entriesResponse.status}`);
    const status = await statusResponse.json();
    const entries = await entriesResponse.json();
    // A slower, older refresh must not restore the entries it saw first.
    if (generation !== memoryLoadGeneration) return;
    memoryStatusCache = status;
    memoryEntriesCache = { items: entries.items || [], dreams: entries.dreams || "" };
    memoryLoaded = true;
    renderMemory();
  } catch (error) {
    if (generation !== memoryLoadGeneration) return;
    // Keep the last good view (or say what failed) instead of leaving the
    // loading placeholder on screen.
    if (memoryLoaded) {
      renderMemory();
    } else {
      $("memory-entries").innerHTML = `<p class="hint">${escapeHtml(t("memory.error", { error: error.message }))}</p>`;
    }
    showNotice(t("memory.error", { error: error.message }), true);
  }
}
async function runMemory(dryRun) {
  const button = dryRun ? $("memory-dry-run") : $("memory-run");
  const original = button.textContent;
  button.disabled = true;
  button.textContent = t("memory.running");
  try {
    const response = await fetch("/api/memory/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dry_run: dryRun }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    const stats = data.stats || {};
    showNotice(
      dryRun
        ? t("memory.dryRunDone", { count: stats.promoted ?? 0 })
        : t("memory.runDone", {
            count: stats.promoted ?? 0,
            messages: stats.messages ?? 0,
          }),
    );
    await loadMemory();
  } catch (error) {
    showNotice(t("memory.error", { error: error.message }), true);
  } finally {
    button.disabled = false;
    button.textContent = original;
  }
}
async function reindexMemory() {
  const button = $("memory-reindex");
  const original = button.textContent;
  button.disabled = true;
  button.textContent = t("memory.running");
  try {
    const response = await fetch("/api/memory/reindex", { method: "POST" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    showNotice(t("memory.reindexed"));
    await loadMemory();
  } catch (error) {
    showNotice(t("memory.error", { error: error.message }), true);
  } finally {
    button.disabled = false;
    button.textContent = original;
  }
}
$("memory-run").addEventListener("click", () => runMemory(false));
$("memory-dry-run").addEventListener("click", () => runMemory(true));
$("memory-reindex").addEventListener("click", reindexMemory);
$("memory-entries").addEventListener("click", async (event) => {
  const pinButton = event.target.closest("button[data-memory-pin]");
  if (pinButton) {
    const memoryId = pinButton.dataset.memoryPin;
    const pinned = pinButton.dataset.pinned !== "1";
    pinButton.disabled = true;
    try {
      const response = await fetch(
        `/api/memory/entries/${encodeURIComponent(memoryId)}/pin`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pinned }),
        },
      );
      const data = await response.json();
      if (!response.ok)
        throw new Error(data.error || `HTTP ${response.status}`);
      await loadMemory();
    } catch (error) {
      showNotice(t("memory.error", { error: error.message }), true);
      pinButton.disabled = false;
    }
    return;
  }
  const button = event.target.closest("button[data-memory-id]");
  if (!button) return;
  if (button.dataset.confirm !== "1") {
    button.dataset.confirm = "1";
    button.textContent = t("memory.forgetConfirm");
    return;
  }
  const memoryId = button.dataset.memoryId;
  button.disabled = true;
  try {
    const response = await fetch(
      `/api/memory/entries/${encodeURIComponent(memoryId)}`,
      { method: "DELETE" },
    );
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    await loadMemory();
  } catch (error) {
    showNotice(t("memory.error", { error: error.message }), true);
    button.disabled = false;
  }
});
async function refreshMemoryModelOptions(provider) {
  const generation = ++memoryModelsRequest;
  let models = [];
  if (!provider) {
    models = getChatModels();
  } else {
    try {
      const response = await fetch(
        `/api/models?provider=${encodeURIComponent(provider)}`,
      );
      const data = await response.json().catch(() => ({}));
      models = Array.isArray(data.models) ? data.models : [];
    } catch (error) {
      models = [];
    }
  }
  if (generation !== memoryModelsRequest) return;
  const list = $("memory_model_options");
  if (!list) return;
  list.innerHTML = models
    .map((model) => {
      const id = model.id || model;
      const label = model.name || id;
      return `<option value="${escapeHtml(id)}">${escapeHtml(label)}</option>`;
    })
    .join("");
}
  return {
    load: loadMemory,
    render() {
      if (memoryLoaded) renderMemory();
    },
    renderStatus: renderMemoryStatus,
    refreshModelOptions: refreshMemoryModelOptions,
    cancelModelRefresh() {
      memoryModelsRequest += 1;
    },
  };
}
