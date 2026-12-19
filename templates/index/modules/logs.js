export function installLogs({ $, t, escapeHtml, confirmDialog }) {
  const state = {
    currentLogs: [],
    logsFilter: "system",
    logsLoaded: false,
    logsLastSeq: null,
    logsError: "",
  };
  const AGENT_LOG_PREFIXES = ["chat.", "tool.", "provider.", "schedule.", "discord."];
  const LOG_WINDOW = 1000;
function isAgentLog(item) {
  const event = String((item && item.event) || "");
  return AGENT_LOG_PREFIXES.some((prefix) => event.startsWith(prefix));
}
function systemLogs() {
  return state.currentLogs.filter((item) => !isAgentLog(item));
}
function agentLogs() {
  return state.currentLogs.filter(isAgentLog);
}
function renderLogFilterState() {
  $("logs-system-count").textContent = String(systemLogs().length);
  $("logs-agent-count").textContent = String(agentLogs().length);
  document.querySelectorAll("[data-logs-filter]").forEach((button) => {
    const active = button.dataset.logsFilter === state.logsFilter;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", active ? "true" : "false");
  });
  $("logs-filter-hint").textContent = t(
    state.logsFilter === "agent" ? "logs.agentHint" : "logs.systemHint",
  );
}
// The log list scrolls inside the card on desktop, while on a phone the whole
// page container scrolls, so the jump-up button resets every scroller it can
// be inside of and shows itself only once the reader has scrolled down a bit.
const LOGS_SCROLL_TOP_THRESHOLD = 240;
function logsScrollContainers() {
  return [$("logs-list"), $("logs-view"), document.querySelector(".content")].filter(Boolean);
}
function updateLogsScrollTopVisibility() {
  const button = $("logs-scroll-top");
  if (!button) return;
  // The button lives outside the log card (a card that has a backdrop-filter
  // and a transform would become its containing block and push it off-screen),
  // so it has to hide itself when another view is open.
  const logsOpen = $("logs-view").classList.contains("active");
  const scrolled = logsScrollContainers().some(
    (element) => element.scrollTop > LOGS_SCROLL_TOP_THRESHOLD,
  );
  button.hidden = !(logsOpen && scrolled);
}
function scrollLogsToTop() {
  const smooth = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  logsScrollContainers().forEach((element) => {
    element.scrollTo({ top: 0, behavior: smooth ? "smooth" : "auto" });
  });
}
function renderLogs() {
  renderLogsContent();
  updateLogsScrollTopVisibility();
}
function renderLogsContent() {
  const list = $("logs-list");
  renderLogFilterState();
  if (state.logsError) {
    list.innerHTML = `<p class="hint">${escapeHtml(t("logs.loadError", { message: state.logsError }))}</p>`;
    return;
  }
  if (!state.logsLoaded) {
    list.innerHTML = `<p class="hint">${escapeHtml(t("logs.loading"))}</p>`;
    return;
  }
  const visibleLogs = state.logsFilter === "agent" ? agentLogs() : systemLogs();
  if (!visibleLogs.length) {
    list.innerHTML = `<p class="hint">${escapeHtml(t(state.logsFilter === "agent" ? "logs.agentEmpty" : "logs.systemEmpty"))}</p>`;
    return;
  }
  list.innerHTML = visibleLogs
    .slice()
    .reverse()
    .map((item) => {
      const details = Object.entries(item.details || {})
        .map(([key, value]) => `${key}: ${value}`)
        .join(" · ");
      const lineNumber = visibleLogs.length - visibleLogs.indexOf(item);
      return `<div class="log-row ${escapeHtml(item.event || "")}">
        <span class="log-number">${lineNumber}</span>
        <span class="log-command"><span class="log-prompt">$</span> <strong>${escapeHtml(item.event || "event")}</strong> <span class="log-time">${escapeHtml(item.time || "")}</span></span>
        <span class="log-message">${escapeHtml(item.message || "")}</span>
        ${details ? `<span class="log-details">${escapeHtml(details)}</span>` : ""}
      </div>`;
    })
    .join("");
}
document.querySelectorAll("[data-logs-filter]").forEach((button) => {
  button.addEventListener("click", () => {
    state.logsFilter = button.dataset.logsFilter;
    renderLogs();
  });
});
logsScrollContainers().forEach((element) => {
  element.addEventListener("scroll", updateLogsScrollTopVisibility, { passive: true });
});
$("logs-scroll-top").addEventListener("click", scrollLogsToTop);
let logsLoadInFlight = false;
let logsLoadGeneration = 0;
async function loadLogs() {
  if (logsLoadInFlight) return;
  logsLoadInFlight = true;
  const generation = logsLoadGeneration;
  state.logsError = "";
  if (!state.logsLoaded) renderLogs();
  try {
    let after = state.logsLastSeq;
    let response = await fetch(
      after === null ? "/api/logs" : `/api/logs?after=${after}`,
    );
    let data = await response.json();
    let newest = typeof data.last_seq === "number" ? data.last_seq : null;
    if (after !== null && (newest === null || newest < after)) {
      // The server restarted and its counter began again, so a tail would miss
      // the lines it wrote since. Read the whole list instead.
      after = null;
      response = await fetch("/api/logs");
      data = await response.json();
      newest = typeof data.last_seq === "number" ? data.last_seq : null;
    }
    if (generation !== logsLoadGeneration) return;
    const incoming = Array.isArray(data.items) ? data.items : [];
    if (after === null) {
      // First load, an older server, or a restarted server: replace the list.
      state.currentLogs = incoming;
    } else if (incoming.length) {
      // Append only the lines that arrived since the last load.
      state.currentLogs = state.currentLogs.concat(incoming);
    }
    if (newest !== null) state.logsLastSeq = newest;
    if (state.currentLogs.length > LOG_WINDOW) {
      state.currentLogs = state.currentLogs.slice(-LOG_WINDOW);
    }
    state.logsLoaded = true;
  } catch (error) {
    if (generation !== logsLoadGeneration) return;
    state.logsError = error.message;
  } finally {
    if (generation === logsLoadGeneration) logsLoadInFlight = false;
  }
  if (generation === logsLoadGeneration) renderLogs();
}
$("refresh-logs").addEventListener("click", loadLogs);
$("save-logs").addEventListener("click", async () => {
  try {
    const response = await fetch("/api/logs");
    const data = await response.json();
    const items = Array.isArray(data.items) ? data.items : state.currentLogs;
    const blob = new Blob([JSON.stringify(items, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `ai-web-log-${new Date().toISOString().replace(/[:.]/g, "-")}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  } catch (error) {
    const button = $("save-logs");
    button.textContent = t("logs.saveFailed");
    setTimeout(() => {
      button.textContent = t("logs.saveFile");
    }, 2500);
  }
});
$("delete-logs").addEventListener("click", async () => {
  if (
    !(await confirmDialog({
      title: t("common.confirmTitle"),
      text: t("logs.deleteConfirm"),
      confirmLabel: t("common.confirm"),
    }))
  )
    return;
  const button = $("delete-logs");
  button.disabled = true;
  try {
    logsLoadGeneration += 1;
    logsLoadInFlight = false;
    const response = await fetch("/api/logs", { method: "DELETE" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "delete failed");
    state.currentLogs = [];
    state.logsLastSeq = 0;
    state.logsLoaded = true;
    renderLogs();
  } catch (error) {
    button.textContent = t("logs.deleteFailed");
    setTimeout(() => {
      button.textContent = t("logs.delete");
    }, 2500);
  } finally {
    button.disabled = false;
  }
});
  return {
    render: renderLogs,
    load: loadLogs,
    isLoaded: () => state.logsLoaded,
    updateScrollTopVisibility: updateLogsScrollTopVisibility,
  };
}
