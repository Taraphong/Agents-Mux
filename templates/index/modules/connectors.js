import { connectorCardState } from "./connector-card.js?v=1";
import { createViewRefresh } from "./view-refresh.js?v=1";

// Connector cards and the refresh that keeps their state current while open.
export function installConnectors({ $, t, showNotice, activeView }) {
let connectorItems = [];
const expandedConnectors = new Set();
// The frames come from connector-card.js and index.css: a strong frame while
// the Agent may use the token, a muted frame when the user turned it off, and
// a dashed frame after a failed Agent call.
function applyConnectorState(card, item) {
  const state = connectorCardState(item);
  card.classList.toggle("connected", state.connected);
  card.classList.toggle("enabled", state.enabled);
  card.classList.toggle("failed", state.failed);
  const status = card.querySelector(".connector-status");
  if (!status) return;
  status.classList.toggle("connected", state.status === "connected");
  status.classList.toggle("disabled", state.status === "disabled");
  status.classList.toggle("failed", state.status === "failed");
  status.textContent = t(state.statusKey);
}
function connectorCardElement(item) {
  const card = document.createElement("div");
  card.className = "connector-card";
  card.dataset.connector = item.id;
  const open = expandedConnectors.has(item.id);
  card.classList.toggle("open", open);

  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "connector-toggle";
  toggle.setAttribute("aria-expanded", String(open));
  toggle.setAttribute("aria-controls", `connector-body-${item.id}`);
  toggle.title = t("connectors.toggle");

  const title = document.createElement("strong");
  title.className = "connector-name";
  title.textContent = item.label;

  const status = document.createElement("span");
  status.className = "connector-status";

  const chevron = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  chevron.setAttribute("viewBox", "0 0 24 24");
  chevron.setAttribute("aria-hidden", "true");
  chevron.classList.add("connector-chevron");
  const chevronPath = document.createElementNS(
    "http://www.w3.org/2000/svg",
    "path",
  );
  chevronPath.setAttribute("d", "M6 9l6 6 6-6");
  chevron.appendChild(chevronPath);

  toggle.append(title, status, chevron);

  const body = document.createElement("div");
  body.className = "connector-body";
  body.id = `connector-body-${item.id}`;
  body.hidden = !open;

  const desc = document.createElement("p");
  desc.className = "hint connector-desc";
  desc.textContent = t(`connectors.desc.${item.id}`);
  body.appendChild(desc);
  if (item.docs_url) {
    const docs = document.createElement("a");
    docs.className = "connector-docs";
    docs.href = item.docs_url;
    docs.target = "_blank";
    docs.rel = "noopener noreferrer";
    docs.textContent = t("connectors.docs");
    body.appendChild(docs);
  }

  const form = document.createElement("div");
  form.className = "connector-form";
  const tokenLabel = document.createElement("label");
  const tokenTitle = document.createElement("span");
  tokenTitle.textContent = t("connectors.tokenLabel");
  const tokenInput = document.createElement("input");
  tokenInput.type = "password";
  tokenInput.autocomplete = "off";
  tokenInput.dataset.connectorToken = item.id;
  tokenInput.placeholder = item.connected
    ? t("connectors.tokenKeepPlaceholder")
    : t("connectors.tokenPlaceholder");
  tokenLabel.append(tokenTitle, tokenInput);

  const enableLabel = document.createElement("label");
  enableLabel.className = "toggle";
  const enableInput = document.createElement("input");
  enableInput.type = "checkbox";
  enableInput.checked = Boolean(item.enabled);
  enableInput.dataset.connectorEnabled = item.id;
  const enableText = document.createElement("span");
  enableText.textContent = t("connectors.enable");
  enableLabel.append(enableInput, enableText);

  const envHint = document.createElement("small");
  envHint.className = "hint";
  envHint.textContent = t("connectors.envHint", { name: item.env_key });

  const actions = document.createElement("div");
  actions.className = "actions";
  const saveButton = document.createElement("button");
  saveButton.type = "button";
  saveButton.textContent = t("connectors.save");
  saveButton.addEventListener("click", () => saveConnector(item.id));
  actions.appendChild(saveButton);
  if (item.connected) {
    const removeButton = document.createElement("button");
    removeButton.type = "button";
    removeButton.className = "danger";
    removeButton.textContent = t("connectors.disconnect");
    removeButton.addEventListener("click", () => disconnectConnector(item.id));
    actions.appendChild(removeButton);
  }

  form.append(tokenLabel, enableLabel, envHint, actions);
  body.appendChild(form);

  toggle.addEventListener("click", () => {
    const next = !card.classList.contains("open");
    card.classList.toggle("open", next);
    body.hidden = !next;
    toggle.setAttribute("aria-expanded", String(next));
    if (next) expandedConnectors.add(item.id);
    else expandedConnectors.delete(item.id);
  });

  card.append(toggle, body);
  applyConnectorState(card, item);
  return card;
}
function renderConnectors() {
  const grid = $("connector-grid");
  if (!grid) return;
  grid.innerHTML = "";
  connectorItems.forEach((item) => grid.appendChild(connectorCardElement(item)));
}
async function fetchConnectorItems() {
  const response = await fetch("/api/connectors");
  if (!response.ok) throw new Error(t("connectors.loadFailed"));
  const data = await response.json();
  return Array.isArray(data.items) ? data.items : [];
}
async function loadConnectors() {
  try {
    connectorItems = await fetchConnectorItems();
    renderConnectors();
  } catch (error) {
    showNotice(error.message || t("connectors.loadFailed"), true);
  }
}
// A failed Agent call can happen in another tab or during a chat turn, so the
// open view reads the state again. Only the colours change: rebuilding the
// cards would drop a token the user is typing.
async function refreshConnectorStates() {
  const grid = $("connector-grid");
  if (!grid) return;
  try {
    const items = await fetchConnectorItems();
    connectorItems = items;
    const cards = Array.from(grid.querySelectorAll("[data-connector]"));
    // A connector added or removed elsewhere needs a full render.
    if (cards.length !== items.length) {
      renderConnectors();
      return;
    }
    items.forEach((item) => {
      const card = grid.querySelector(`[data-connector="${item.id}"]`);
      if (card) applyConnectorState(card, item);
    });
  } catch (error) {
    // Keep the state that is already shown when the refresh fails.
  }
}
async function saveConnector(id) {
  const card = document.querySelector(`[data-connector="${id}"]`);
  if (!card) return;
  const tokenInput = card.querySelector(`[data-connector-token="${id}"]`);
  const enableInput = card.querySelector(`[data-connector-enabled="${id}"]`);
  const item = connectorItems.find((entry) => entry.id === id);
  const token = tokenInput ? tokenInput.value.trim() : "";
  if (!token && !(item && item.connected)) {
    showNotice(t("connectors.tokenRequired"), true);
    return;
  }
  try {
    const response = await fetch(`/api/connectors/${encodeURIComponent(id)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        token,
        enabled: Boolean(enableInput && enableInput.checked),
      }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || t("connectors.failed"));
    const index = connectorItems.findIndex((entry) => entry.id === id);
    if (index >= 0 && data.item) connectorItems[index] = data.item;
    renderConnectors();
    showNotice(t("connectors.saved"));
  } catch (error) {
    showNotice(error.message || t("connectors.failed"), true);
  }
}
async function disconnectConnector(id) {
  try {
    const response = await fetch(`/api/connectors/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || t("connectors.failed"));
    await loadConnectors();
    showNotice(t("connectors.removed"));
  } catch (error) {
    showNotice(error.message || t("connectors.failed"), true);
  }
}
  // The connector cards show what a running turn did, so they read the state
  // again while their view is open.
  const connectorRefresh = createViewRefresh({
    view: "connectors",
    refresh: refreshConnectorStates,
    activeView,
    isHidden: () => document.hidden,
    intervalMs: 10000,
  });
  document.addEventListener(
    "visibilitychange",
    connectorRefresh.onVisibilityChange,
  );
  return {
    load: loadConnectors,
    refresh: refreshConnectorStates,
    start() {
      connectorRefresh.start();
    },
    stop() {
      connectorRefresh.stop();
    },
  };
}
