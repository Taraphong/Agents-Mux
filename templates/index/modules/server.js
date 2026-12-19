// Server control (Settings) and HTTP/HTTPS selection (Network page).
export function installServer({ $, t, showNotice, confirmDialog, getLanguage }) {
// Server control (Settings) and HTTP/HTTPS selection (Network page).
const serverState = {
  known: false,
  failed: false,
  running: false,
  pid: null,
  scheme: "",
  port: 5000,
  url: "",
  uptime: 0,
  scriptAvailable: false,
  tls: {
    mode: "http",
    kind: "none",
    cert_exists: false,
    key_exists: false,
    pair_available: false,
    adhoc: false,
  },
};
let activeServerAction = "";
// Address the next restart will answer on when the protocol changes. It is
// kept in sessionStorage so reloading the page before the restart still points
// at the new address instead of polling the old origin until it times out.
const PENDING_SCHEME_KEY = "ai-web-pending-scheme";
let pendingSchemeUrl = "";
try {
  pendingSchemeUrl = sessionStorage.getItem(PENDING_SCHEME_KEY) || "";
} catch (error) {
  // Storage is blocked; the restart address is kept in memory only.
}
function setPendingSchemeUrl(url) {
  pendingSchemeUrl = url || "";
  try {
    if (pendingSchemeUrl) {
      sessionStorage.setItem(PENDING_SCHEME_KEY, pendingSchemeUrl);
    } else {
      sessionStorage.removeItem(PENDING_SCHEME_KEY);
    }
  } catch (error) {
    // Storage is blocked; the in-memory value still drives this page.
  }
}
function applyServerStatus(data) {
  serverState.known = true;
  serverState.failed = false;
  serverState.running = Boolean(data.running);
  serverState.pid = data.pid ?? null;
  serverState.scheme = data.scheme || "";
  serverState.port = Number(data.port) || 5000;
  serverState.url = data.url || "";
  serverState.uptime = Number(data.uptime_seconds) || 0;
  serverState.tls = data.tls || serverState.tls;
  serverState.scriptAvailable = Boolean(data.script_available);
  // Rebuild the pending address when the server already reports another
  // protocol; a saved address is dropped once this page runs on it.
  const currentMode = location.protocol.slice(0, -1); // "http" or "https"
  if (serverState.scheme && currentMode !== serverState.scheme) {
    const port = serverState.port || Number(location.port) || 5000;
    setPendingSchemeUrl(`${serverState.scheme}://${location.hostname}:${port}/`);
  } else if (pendingSchemeUrl) {
    const pendingMode = pendingSchemeUrl.startsWith("https://") ? "https" : "http";
    const savedMode = serverState.tls?.mode || "";
    // Drop the saved address once this page already runs on it, or when the
    // mode saved in Settings no longer matches it: storage is per origin, so
    // HTTP -> HTTPS -> HTTP would otherwise keep the first switch's address.
    if (
      pendingSchemeUrl.startsWith(location.origin) ||
      (savedMode && pendingMode !== savedMode)
    ) {
      setPendingSchemeUrl("");
    }
  }
}
function serverUptimeText(seconds) {
  const totalMinutes = Math.max(0, Math.floor(Number(seconds) / 60));
  if (totalMinutes < 60) {
    return t("server.uptimeMinutes", { minutes: totalMinutes });
  }
  return t("server.uptimeValue", {
    hours: Math.floor(totalMinutes / 60),
    minutes: totalMinutes % 60,
  });
}
function renderServerStatus() {
  const state = $("server-state");
  if (!state) return;
  if (!serverState.known) {
    state.textContent = serverState.failed ? t("server.loadFailed") : "—";
    $("server-pid").textContent = "—";
    $("server-uptime").textContent = "—";
    $("server-mode").textContent = "—";
    return;
  }
  state.textContent = serverState.running
    ? t("server.running")
    : t("server.stopped");
  $("server-pid").textContent =
    serverState.running && serverState.pid ? String(serverState.pid) : "—";
  $("server-uptime").textContent = serverState.running
    ? serverUptimeText(serverState.uptime)
    : "—";
  $("server-mode").textContent = serverState.scheme
    ? serverState.scheme.toUpperCase()
    : "—";
}
function renderNetworkState() {
  const tls = serverState.tls || {};
  // Keep the option the user is about to save when the language changes.
  const selected =
    document.querySelector('input[name="tls-mode"]:checked')?.value ||
    (tls.mode === "https"
      ? tls.kind === "adhoc"
        ? "https-adhoc"
        : "https-cert"
      : "http");
  document.querySelectorAll('input[name="tls-mode"]').forEach((input) => {
    input.checked = input.value === selected;
  });
  $("network-scheme").textContent = serverState.known
    ? serverState.scheme?.toUpperCase() || "—"
    : "—";
  $("network-url").textContent =
    serverState.known && serverState.url ? serverState.url : "—";
  if (!serverState.known) {
    $("network-cert").textContent = serverState.failed
      ? t("network.loadFailed")
      : "—";
    return;
  }
  if (tls.kind === "cert") {
    $("network-cert").textContent = tls.pair_available
      ? t("network.certReady")
      : t("network.certMissing");
  } else if (tls.kind === "adhoc") {
    $("network-cert").textContent = t("network.adhocOn");
  } else {
    $("network-cert").textContent = t("network.certOff");
  }
}
async function loadServerStatus() {
  try {
    const response = await fetch("/api/server/status", { cache: "no-store" });
    if (!response.ok) throw new Error("status failed");
    applyServerStatus(await response.json());
  } catch (error) {
    serverState.known = false;
    serverState.failed = true;
  }
  renderServerStatus();
  renderNetworkState();
}
function setServerStatusText(text, isError) {
  const el = $("server-status-text");
  el.textContent = text;
  el.classList.toggle("error", Boolean(isError));
  el.classList.toggle("restarting", !isError && Boolean(activeServerAction));
  // The network view has its own copy of the same state, so a restart or a
  // failed start is visible from the page that triggered it.
  const networkEl = $("network-status-text");
  if (networkEl) {
    networkEl.textContent = text;
    networkEl.classList.toggle("error", Boolean(isError));
  }
}
async function pollServerRestart(attempt = 0) {
  if (attempt > 40) {
    activeServerAction = "";
    setServerStatusText(t("server.restartSlow"), true);
    return;
  }
  await new Promise((resolve) =>
    setTimeout(resolve, attempt === 0 ? 3000 : 1000),
  );
  try {
    const response = await fetch("/api/server/status", { cache: "no-store" });
    if (!response.ok) throw new Error("down");
    const data = await response.json();
    if (!data.running) throw new Error("down");
    applyServerStatus(data);
    setPendingSchemeUrl("");
    renderServerStatus();
    renderNetworkState();
    activeServerAction = "";
    setServerStatusText(t("server.restartDone"), false);
  } catch (error) {
    pollServerRestart(attempt + 1);
  }
}
async function runServerAction(action) {
  if (action === "stop" || action === "restart") {
    const confirmed = await confirmDialog({
      title: t(
        action === "stop"
          ? "server.stopConfirmTitle"
          : "server.restartConfirmTitle",
      ),
      text: t(action === "stop" ? "server.confirmStop" : "server.confirmRestart"),
      confirmLabel: t(action === "stop" ? "server.stop" : "server.restart"),
    });
    if (!confirmed) return;
  }
  activeServerAction = action;
  setServerStatusText(
    t("server.actionPending", { action: t(`server.${action}`) }),
    false,
  );
  try {
    const response = await fetch("/api/server/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, lang: getLanguage() }),
    });
    const data = await response.json();
    if (!response.ok || !data.ok) {
      throw new Error(data.error || t("server.unknown"));
    }
  } catch (error) {
    activeServerAction = "";
    setServerStatusText(t("server.actionFailed", { error: error.message }), true);
    return;
  }
  if (action === "stop") {
    serverState.running = false;
    setServerStatusText(t("server.stoppedNow"), false);
    renderServerStatus();
    return;
  }
  setServerStatusText(t("server.restarting"), false);
  if (pendingSchemeUrl) {
    // This page cannot follow a restart that changes the protocol: the old
    // address stops answering, so polling would only time out. Point at the
    // new address instead.
    setServerStatusText(t("server.restartNewScheme", { url: pendingSchemeUrl }), false);
    activeServerAction = "";
    return;
  }
  pollServerRestart(0);
}
$("server-refresh").addEventListener("click", loadServerStatus);
$("server-start").addEventListener("click", () => runServerAction("start"));
$("server-restart").addEventListener("click", () => runServerAction("restart"));
$("server-stop").addEventListener("click", () => runServerAction("stop"));
$("network-refresh").addEventListener("click", loadServerStatus);
$("network-restart").addEventListener("click", () => runServerAction("restart"));
$("network-save").addEventListener("click", async () => {
  const selected =
    document.querySelector('input[name="tls-mode"]:checked')?.value || "http";
  const [mode, kind] = selected.split("-");
  const button = $("network-save");
  button.disabled = true;
  $("network-status-text").textContent = "";
  try {
    const response = await fetch("/api/server/tls", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode,
        https_kind: kind || "cert",
        lang: getLanguage(),
      }),
    });
    const data = await response.json();
    if (!response.ok || !data.ok) {
      throw new Error(data.error || t("network.saveFailed"));
    }
    await loadServerStatus();
    const port = serverState.port || Number(location.port) || 5000;
    const targetUrl = `${mode}://${location.hostname}:${port}/`;
    // Remember the address the restart will answer on, but only when the
    // protocol actually changes; otherwise the page can just poll as usual.
    setPendingSchemeUrl(mode === location.protocol.slice(0, -1) ? "" : targetUrl);
    $("network-status-text").textContent = t("network.needRestart", {
      url: targetUrl,
    });
    showNotice(t("network.saved"));
  } catch (error) {
    $("network-status-text").textContent = error.message;
    showNotice(t("network.saveFailed"), true);
  } finally {
    button.disabled = false;
  }
});
  return {
    load: loadServerStatus,
    renderStatus: renderServerStatus,
    renderNetwork: renderNetworkState,
  };
}
