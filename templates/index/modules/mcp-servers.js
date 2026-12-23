// MCP server settings card: add, edit, remove, test and refresh external MCP
// servers. Secrets are never shown: the server returns mask placeholders and
// keeps the stored value when a mask is sent back unchanged.

export const MCP_MASK = "••••••••";

/** @param {string} text @param {string} separator */
export function linesToMap(text, separator) {
  /** @type {Record<string, string>} */
  const result = {};
  String(text || "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .forEach((line) => {
      const at = line.indexOf(separator);
      if (at <= 0) return;
      const key = line.slice(0, at).trim();
      const value = line.slice(at + 1).trim();
      if (key && value) result[key] = value;
    });
  return result;
}

/** @param {unknown} map @param {string} separator */
export function mapToLines(map, separator) {
  if (!map || typeof map !== "object" || Array.isArray(map)) return "";
  return Object.entries(map)
    .map(([name, value]) => `${name}${separator === ":" ? ": " : "="}${String(value ?? "")}`)
    .join("\n");
}

/** @param {string} text */
export function splitList(text) {
  return String(text || "")
    .split(/[\n,]+/)
    .map((item) => item.trim())
    .filter(Boolean);
}

/**
 * @typedef {object} McpRow
 * @property {string} id
 * @property {string} label
 * @property {string} transport
 * @property {boolean} enabled
 * @property {string} command
 * @property {string} argsText
 * @property {string} url
 * @property {string} envText
 * @property {string} headersText
 * @property {string} allowlistText
 * @property {number} timeout
 * @property {HTMLElement} [statusNode]
 */

/**
 * Convert the editable rows into the settings payload shape.
 * @param {McpRow[]} rows
 * @returns {Record<string, object>}
 */
export function buildMcpServers(rows) {
  /** @type {Record<string, object>} */
  const servers = {};
  (Array.isArray(rows) ? rows : []).forEach((row) => {
    const id = String(row.id || "").trim();
    if (!id) return;
    const transport = row.transport === "http" ? "http" : "stdio";
    /** @type {Record<string, unknown>} */
    const server = {
      label: String(row.label || id).trim(),
      transport,
      enabled: Boolean(row.enabled),
      tool_allowlist: splitList(row.allowlistText),
      timeout_seconds: Number(row.timeout) || 30,
    };
    if (transport === "http") {
      server.url = String(row.url || "").trim();
      server.headers = linesToMap(row.headersText, ":");
      server.command = "";
      server.args = [];
      server.env = {};
    } else {
      server.command = String(row.command || "").trim();
      server.args = String(row.argsText || "")
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean);
      server.env = linesToMap(row.envText, "=");
      server.url = "";
      server.headers = {};
    }
    servers[id] = server;
  });
  return servers;
}

/**
 * Build editable rows from a masked settings payload.
 * @param {Record<string, any> | null | undefined} servers
 * @returns {McpRow[]}
 */
export function mcpRowsFromServers(servers) {
  if (!servers || typeof servers !== "object" || Array.isArray(servers)) return [];
  return Object.entries(servers).map(([id, raw]) => {
    const server = raw && typeof raw === "object" ? raw : {};
    return {
      id,
      label: String(server.label || id),
      transport: server.transport === "http" ? "http" : "stdio",
      enabled: server.enabled !== false,
      command: String(server.command || ""),
      argsText: Array.isArray(server.args) ? server.args.map(String).join("\n") : "",
      url: String(server.url || ""),
      envText: mapToLines(server.env, "="),
      headersText: mapToLines(server.headers, ":"),
      allowlistText: Array.isArray(server.tool_allowlist)
        ? server.tool_allowlist.map(String).join(", ")
        : "",
      timeout: Number(server.timeout_seconds) || 30,
    };
  });
}

/**
 * @param {{ $: (id: string) => any, t: (key: string, vars?: Record<string, unknown>) => string, showNotice: (text: string, error?: boolean) => void, confirmDialog: (options: { title: string; text: string; confirmLabel: string }) => Promise<boolean>, onSaved?: () => Promise<void> | void }} dependencies
 */
export function installMcpServers({ $, t, showNotice, confirmDialog, onSaved }) {
  /** @type {McpRow[]} */
  let rows = [];
  /** @type {Record<string, any>} */
  let statuses = {};

  /** @param {McpRow} row */
  function statusText(row) {
    const status = statuses[row.id];
    if (!row.enabled) return t("mcp.disabled");
    if (!status) return t("mcp.notTested");
    if (status.error) {
      const error = status.error;
      const detail = typeof error === "string"
        ? error
        : String(error.message || error.category || "");
      return detail ? `${t("mcp.callFailed")}: ${detail}` : t("mcp.callFailed");
    }
    if (status.connected) {
      const tools = Array.isArray(status.tools) ? status.tools : [];
      const names = tools.map(
        (/** @type {any} */ tool) => tool.public_name || tool.name,
      );
      const count = t("mcp.toolCount", { count: names.length });
      return names.length ? `${t("mcp.connected")} · ${count}: ${names.join(", ")}` : t("mcp.connected");
    }
    return t("mcp.notTested");
  }

  function renderStatuses() {
    rows.forEach((row) => {
      if (!row.statusNode) return;
      const status = statuses[row.id];
      row.statusNode.textContent = statusText(row);
      row.statusNode.classList.toggle("connected", Boolean(status && status.connected && !status.error));
      row.statusNode.classList.toggle("failed", Boolean(status && status.error));
    });
  }

  /** @param {string} labelText @param {HTMLElement} control */
  function field(labelText, control) {
    const label = document.createElement("label");
    const caption = document.createElement("span");
    caption.textContent = labelText;
    label.append(caption, control);
    return label;
  }

  /**
   * @param {McpRow} row
   * @param {number} index
   */
  function rowElement(row, index) {
    const card = document.createElement("div");
    card.className = "mcp-server";
    card.dataset.mcpServer = row.id;

    const head = document.createElement("div");
    head.className = "mcp-server-head";
    const title = document.createElement("strong");
    title.textContent = row.label || row.id || t("mcp.newServer");
    const enableLabel = document.createElement("label");
    enableLabel.className = "toggle";
    const enableInput = document.createElement("input");
    enableInput.type = "checkbox";
    enableInput.checked = row.enabled;
    enableInput.addEventListener("change", () => {
      row.enabled = enableInput.checked;
      renderStatuses();
    });
    const enableText = document.createElement("span");
    enableText.textContent = t("mcp.enabled");
    enableLabel.append(enableInput, enableText);
    head.append(title, enableLabel);

    const grid = document.createElement("div");
    grid.className = "mcp-grid";

    const idInput = document.createElement("input");
    idInput.value = row.id;
    idInput.placeholder = "github";
    idInput.autocomplete = "off";
    idInput.addEventListener("input", () => {
      row.id = idInput.value.trim();
      renderStatuses();
    });

    const labelInput = document.createElement("input");
    labelInput.value = row.label;
    labelInput.autocomplete = "off";
    labelInput.addEventListener("input", () => {
      row.label = labelInput.value;
      title.textContent = row.label || row.id || t("mcp.newServer");
    });

    const transportSelect = document.createElement("select");
    ["stdio", "http"].forEach((value) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = value === "stdio" ? t("mcp.transportStdio") : t("mcp.transportHttp");
      transportSelect.appendChild(option);
    });
    transportSelect.value = row.transport;

    const commandInput = document.createElement("input");
    commandInput.value = row.command;
    commandInput.placeholder = "npx";
    commandInput.autocomplete = "off";
    commandInput.addEventListener("input", () => {
      row.command = commandInput.value;
    });

    const argsInput = document.createElement("textarea");
    argsInput.rows = 2;
    argsInput.value = row.argsText;
    argsInput.placeholder = t("mcp.argsPlaceholder");
    argsInput.addEventListener("input", () => {
      row.argsText = argsInput.value;
    });

    const urlInput = document.createElement("input");
    urlInput.value = row.url;
    urlInput.placeholder = "https://example.org/mcp";
    urlInput.autocomplete = "off";
    urlInput.addEventListener("input", () => {
      row.url = urlInput.value;
    });

    const envInput = document.createElement("textarea");
    envInput.rows = 2;
    envInput.value = row.envText;
    envInput.placeholder = "GITHUB_TOKEN=••••••••";
    envInput.autocomplete = "off";
    envInput.addEventListener("input", () => {
      row.envText = envInput.value;
    });

    const headersInput = document.createElement("textarea");
    headersInput.rows = 2;
    headersInput.value = row.headersText;
    headersInput.placeholder = "Authorization: ••••••••";
    headersInput.autocomplete = "off";
    headersInput.addEventListener("input", () => {
      row.headersText = headersInput.value;
    });

    const allowlistInput = document.createElement("input");
    allowlistInput.value = row.allowlistText;
    allowlistInput.placeholder = t("mcp.allowlistPlaceholder");
    allowlistInput.autocomplete = "off";
    allowlistInput.addEventListener("input", () => {
      row.allowlistText = allowlistInput.value;
    });

    const timeoutInput = document.createElement("input");
    timeoutInput.type = "number";
    timeoutInput.min = "5";
    timeoutInput.max = "600";
    timeoutInput.value = String(row.timeout || 30);
    timeoutInput.addEventListener("input", () => {
      row.timeout = Number(timeoutInput.value) || 30;
    });

    const stdioFields = document.createElement("div");
    stdioFields.className = "mcp-fields";
    stdioFields.append(
      field(t("mcp.command"), commandInput),
      field(t("mcp.args"), argsInput),
      field(t("mcp.env"), envInput),
    );
    const httpFields = document.createElement("div");
    httpFields.className = "mcp-fields";
    httpFields.append(
      field(t("mcp.url"), urlInput),
      field(t("mcp.headers"), headersInput),
    );
    const syncTransport = () => {
      const isHttp = row.transport === "http";
      stdioFields.hidden = isHttp;
      httpFields.hidden = !isHttp;
    };
    transportSelect.addEventListener("change", () => {
      row.transport = transportSelect.value;
      syncTransport();
    });

    grid.append(
      field(t("mcp.id"), idInput),
      field(t("mcp.label"), labelInput),
      field(t("mcp.transport"), transportSelect),
      field(t("mcp.timeout"), timeoutInput),
      field(t("mcp.allowlist"), allowlistInput),
      stdioFields,
      httpFields,
    );

    const status = document.createElement("p");
    status.className = "hint mcp-status";
    row.statusNode = status;

    const actions = document.createElement("div");
    actions.className = "actions mcp-actions";
    const testButton = document.createElement("button");
    testButton.type = "button";
    testButton.textContent = t("mcp.test");
    testButton.addEventListener("click", () => runAction(row, "test"));
    const refreshButton = document.createElement("button");
    refreshButton.type = "button";
    refreshButton.textContent = t("mcp.refresh");
    refreshButton.addEventListener("click", () => runAction(row, "refresh"));
    const deleteButton = document.createElement("button");
    deleteButton.type = "button";
    deleteButton.className = "danger";
    deleteButton.textContent = t("mcp.remove");
    deleteButton.addEventListener("click", async () => {
      const confirmed = await confirmDialog({
        title: t("mcp.removeConfirmTitle"),
        text: t("mcp.removeConfirm", { server: row.label || row.id }),
        confirmLabel: t("mcp.remove"),
      });
      if (!confirmed) return;
      rows.splice(index, 1);
      render();
    });
    actions.append(testButton, refreshButton, deleteButton);

    card.append(head, grid, status, actions);
    syncTransport();
    return card;
  }

  function render() {
    const list = $("mcp-server-list");
    if (!list) return;
    list.innerHTML = "";
    rows.forEach((row, index) => {
      const card = rowElement(row, index);
      list.appendChild(card);
      const status = card.querySelector(".mcp-status");
      row.statusNode = status instanceof HTMLElement ? status : undefined;
    });
    renderStatuses();
  }

  async function refreshStatus() {
    try {
      const response = await fetch("/api/mcp/status");
      if (!response.ok) return;
      const data = await response.json();
      statuses = {};
      (Array.isArray(data.servers) ? data.servers : []).forEach((/** @type {any} */ item) => {
        if (item && item.id) statuses[item.id] = item;
      });
      renderStatuses();
    } catch (_error) {
      // Keep the state already shown when the status read fails.
    }
  }

  /** @param {McpRow} row @param {"test" | "refresh"} action */
  async function runAction(row, action) {
    if (!statuses[row.id]) {
      showNotice(t("mcp.saveFirst"), true);
      return;
    }
    try {
      const response = await fetch(`/api/mcp/${encodeURIComponent(row.id)}/${action}`, {
        method: "POST",
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) {
        if (data.server) statuses[row.id] = data.server;
        else statuses[row.id] = { id: row.id, error: { message: data.error || "" } };
        renderStatuses();
        showNotice(data.error || t("mcp.actionFailed"), true);
        return;
      }
      statuses[row.id] = data.server;
      renderStatuses();
      showNotice(t(action === "test" ? "mcp.testDone" : "mcp.refreshDone"));
    } catch (error) {
      showNotice((error && error.message) || t("mcp.actionFailed"), true);
    }
  }

  async function save() {
    const button = $("mcp-save");
    if (button && button.disabled) return;
    if (button) button.disabled = true;
    try {
      const response = await fetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mcp_servers: buildMcpServers(rows) }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        showNotice(data.error || t("mcp.saveFailed"), true);
        return;
      }
      showNotice(t("mcp.saved"));
      if (onSaved) await onSaved();
    } catch (_error) {
      showNotice(t("mcp.saveFailed"), true);
    } finally {
      if (button) button.disabled = false;
    }
  }

  const addButton = $("mcp-add");
  if (addButton) {
    addButton.addEventListener("click", () => {
      let number = rows.length + 1;
      let id = `server${number}`;
      while (rows.some((row) => row.id === id)) {
        number += 1;
        id = `server${number}`;
      }
      rows.push({
        id,
        label: "",
        transport: "stdio",
        enabled: true,
        command: "",
        argsText: "",
        url: "",
        envText: "",
        headersText: "",
        allowlistText: "",
        timeout: 30,
      });
      render();
    });
  }
  const saveButton = $("mcp-save");
  if (saveButton) saveButton.addEventListener("click", save);

  return {
    async load(/** @type {Record<string, any> | null | undefined} */ servers) {
      rows = mcpRowsFromServers(servers);
      render();
      await refreshStatus();
    },
    refreshStatus,
    save,
  };
}
