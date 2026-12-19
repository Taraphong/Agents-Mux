// Security settings: pairing keys, device sessions and custom API keys.
export function installAuth({ $, t, showNotice }) {
let currentAuthStatus = { enabled: null, authenticated: false };
let currentAuthSessions = [];
let currentAuthConfirmed = false;
let currentAuthOffline = "";
let authLoadSequence = 0;
function formatAuthTime(value) {
  if (!value) return t("auth.unknownTime");
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime())
    ? t("auth.unknownTime")
    : parsed.toLocaleString();
}
function renderAuthSessions(status = null, items = null, offlineKey = "") {
  const fromLoad =
    Boolean(status) || Array.isArray(items) || Boolean(offlineKey);
  if (status) {
    currentAuthStatus = status;
    currentAuthConfirmed = typeof status.enabled === "boolean";
  }
  if (Array.isArray(items)) currentAuthSessions = items;
  if (fromLoad) currentAuthOffline = offlineKey;
  const container = $("auth-sessions");
  const keyButton = $("auth-generate-key");
  container.innerHTML = "";
  if (currentAuthOffline) {
    const failure = document.createElement("p");
    failure.className = "hint";
    failure.textContent = t(currentAuthOffline);
    container.appendChild(failure);
  }
  if (currentAuthConfirmed && currentAuthStatus.enabled === false) {
    keyButton.disabled = true;
    const note = document.createElement("p");
    note.className = "hint";
    note.textContent = t("auth.disabled");
    container.appendChild(note);
    return;
  }
  keyButton.disabled = !currentAuthConfirmed || Boolean(currentAuthOffline);
  if (!currentAuthSessions.length) {
    if (currentAuthConfirmed && !currentAuthOffline) {
      const empty = document.createElement("p");
      empty.className = "hint";
      empty.textContent = t("auth.empty");
      container.appendChild(empty);
    }
    return;
  }
  currentAuthSessions.forEach((item) => {
    const row = document.createElement("div");
    row.className = "auth-session-row";
    const info = document.createElement("div");
    info.className = "auth-session-info";
    const label = document.createElement("strong");
    label.textContent = item.label || t("auth.deviceFallback");
    const meta = document.createElement("small");
    const prefix = item.current ? `${t("auth.thisDevice")} · ` : "";
    meta.textContent = `${prefix}${t("auth.lastSeen", {
      time: formatAuthTime(item.last_seen_at),
    })}`;
    if (item.online === true) {
      // The device holds an open page right now.
      const dot = document.createElement("span");
      dot.className = "auth-online-dot";
      dot.title = t("auth.online");
      dot.setAttribute("role", "img");
      dot.setAttribute("aria-label", t("auth.online"));
      meta.append(" · ", dot, ` ${t("auth.online")}`);
    }
    info.append(label, meta);
    const action = document.createElement("button");
    action.type = "button";
    action.className = item.current ? "danger" : "secondary";
    action.textContent = item.current
      ? t("auth.logout")
      : t("auth.revoke");
    action.addEventListener("click", () =>
      item.current ? authLogout() : revokeAuthSession(item.id),
    );
    row.append(info, action);
    container.appendChild(row);
  });
}
async function loadAuthSessions() {
  const loadId = ++authLoadSequence;
  try {
    const [statusResponse, sessionsResponse] = await Promise.all([
      fetch("/api/auth/status"),
      fetch("/api/auth/sessions"),
    ]);
    if (!statusResponse.ok || !sessionsResponse.ok) {
      throw new Error("auth.offline");
    }
    const [status, data] = await Promise.all([
      statusResponse.json(),
      sessionsResponse.json(),
    ]);
    if (
      typeof status.enabled !== "boolean" ||
      !Array.isArray(data.items)
    ) {
      throw new Error("auth.offline");
    }
    if (loadId !== authLoadSequence) return;
    renderAuthSessions(status, data.items);
  } catch (error) {
    if (loadId !== authLoadSequence) return;
    renderAuthSessions(null, null, "auth.offline");
  }
}
async function createPairingKey() {
  $("auth-generate-key").disabled = true;
  try {
    const response = await fetch("/api/auth/pairing-keys", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || t("auth.keyFailed"));
    $("auth-key-output").hidden = false;
    $("auth-key-value").textContent = data.key;
    $("auth-key-expiry").textContent = t("auth.keyExpiry", {
      time: formatAuthTime(data.expires_at),
      minutes: data.ttl_minutes ?? "",
    });
    showNotice(t("auth.keyCreated"));
  } catch (error) {
    showNotice(error.message || t("auth.keyFailed"), true);
  } finally {
    $("auth-generate-key").disabled = false;
  }
}
async function revokeAuthSession(sessionId) {
  try {
    const response = await fetch(
      `/api/auth/sessions/${encodeURIComponent(sessionId)}`,
      { method: "DELETE" },
    );
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || t("auth.revokeFailed"));
    }
    showNotice(t("auth.revoked"));
    await loadAuthSessions();
  } catch (error) {
    showNotice(error.message || t("auth.revokeFailed"), true);
  }
}
async function authLogout() {
  try {
    const response = await fetch("/api/auth/logout", { method: "POST" });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || t("auth.logoutFailed"));
    }
    window.location.href = data.redirect || "/pair";
  } catch (error) {
    showNotice(error.message || t("auth.logoutFailed"), true);
  }
}
$("auth-generate-key").addEventListener("click", createPairingKey);
$("auth-logout").addEventListener("click", authLogout);
let customApiKeys = [];
function renderCustomApiKeys() {
  const container = $("custom-keys");
  if (!container) return;
  container.innerHTML = "";
  if (!customApiKeys.length) {
    const empty = document.createElement("p");
    empty.className = "hint custom-key-empty";
    empty.textContent = t("settings.customKeysEmpty");
    container.appendChild(empty);
    return;
  }
  customApiKeys.forEach((item) => {
    const row = document.createElement("div");
    row.className = "custom-key-row";
    const info = document.createElement("div");
    info.className = "auth-session-info";
    const name = document.createElement("strong");
    name.textContent = item.name;
    const meta = document.createElement("small");
    meta.textContent = t("settings.customKeySaved");
    info.append(name, meta);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "danger";
    remove.textContent = t("settings.customKeyDelete");
    remove.setAttribute(
      "aria-label",
      t("settings.customKeyDeleteAria", { name: item.name }),
    );
    remove.addEventListener("click", () => deleteCustomApiKey(item.name));
    row.append(info, remove);
    container.appendChild(row);
  });
}
async function refreshCustomApiKeys() {
  try {
    const response = await fetch("/api/settings");
    if (!response.ok) return;
    const settings = await response.json();
    customApiKeys = Array.isArray(settings.custom_api_keys)
      ? settings.custom_api_keys
      : [];
    renderCustomApiKeys();
  } catch (error) {
    // Keep the list that is already shown when the refresh fails.
    console.warn(t("settings.customKeyAddFailed"), error);
  }
}
async function saveCustomApiKey() {
  const name = $("custom-key-name").value.trim();
  const value = $("custom-key-value").value.trim();
  if (!name || !value) {
    showNotice(t("settings.customKeyNameRequired"), true);
    return;
  }
  try {
    const response = await fetch("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ custom_api_key: { name, value } }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || t("settings.customKeyAddFailed"));
    }
    $("custom-key-name").value = "";
    $("custom-key-value").value = "";
    await refreshCustomApiKeys();
    showNotice(t("settings.customKeyAdded"));
  } catch (error) {
    showNotice(error.message || t("settings.customKeyAddFailed"), true);
  }
}
async function deleteCustomApiKey(name) {
  try {
    const response = await fetch("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ delete_custom_api_key: name }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || t("settings.customKeyAddFailed"));
    }
    await refreshCustomApiKeys();
    showNotice(t("settings.customKeyDeleted"));
  } catch (error) {
    showNotice(error.message || t("settings.customKeyAddFailed"), true);
  }
}
$("add-custom-key").addEventListener("click", saveCustomApiKey);
$("custom-key-value").addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    saveCustomApiKey();
  }
});
  return {
    loadSessions: loadAuthSessions,
    renderSessions: renderAuthSessions,
    renderCustomKeys: renderCustomApiKeys,
    setCustomKeys(keys) {
      customApiKeys = Array.isArray(keys) ? keys : [];
      renderCustomApiKeys();
    },
  };
}
