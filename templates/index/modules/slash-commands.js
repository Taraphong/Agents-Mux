// @ts-nocheck
// Slash commands, slash menu and the skill chip state.
export function installSlashCommands(dependencies) {
  const {
    $,
    t,
    PROVIDER_LABELS_WEB,
    startNewChat,
    refreshConnectionState,
    loadChatMeta,
    visibleModelIds,
    refreshContext,
    contextDetails,
    compactContext,
    getConnectionState,
    getCurrentLanguage,
    resizeInput,
    updateSendState,
  } = dependencies;
const SLASH_COMMANDS = [
  { name: "help", usage: "/help", descKey: "slash.helpDesc" },
  { name: "new", usage: "/new", descKey: "slash.newDesc" },
  { name: "clear", usage: "/clear", descKey: "slash.clearDesc" },
  { name: "temp", usage: "/temp", descKey: "slash.tempDesc" },
  { name: "model", usage: "/model [model]", descKey: "slash.modelDesc" },
  {
    name: "models",
    usage: "/models [provider] [model]",
    descKey: "slash.modelsDesc",
  },
  { name: "status", usage: "/status", descKey: "slash.statusDesc" },
  { name: "context", usage: "/context", descKey: "slash.contextDesc" },
  { name: "compact", usage: "/compact", descKey: "slash.compactDesc" },
  { name: "ping", usage: "/ping", descKey: "slash.pingDesc" },
  {
    name: "fallback",
    usage: "/fallback [model|off]",
    descKey: "slash.fallbackDesc",
  },
  {
    name: "skill",
    usage: "/skill <name> [prompt]",
    descKey: "slash.skillDesc",
  },
  { name: "skills", usage: "/skills", descKey: "slash.skillsDesc" },
];
let defaultSkills = [];
let availableSkills = [];
let pendingSkill = null;
let slashMatches = [];
let slashIndex = 0;
function addCommandResult(text, error = false) {
  const el = document.createElement("div");
  el.className = `message assistant command-result${error ? " error" : ""}`;
  const label = document.createElement("span");
  label.className = "command-result-label";
  label.textContent = error ? t("slash.error") : t("slash.commandLabel");
  const body = document.createElement("div");
  body.textContent = text;
  el.append(label, body);
  $("messages").appendChild(el);
  $("messages").scrollTop = $("messages").scrollHeight;
}
function activeSkills(extra = null) {
  const list = [...defaultSkills];
  if (pendingSkill) list.push(pendingSkill);
  if (extra) list.push(extra);
  return [...new Set(list.filter(Boolean))];
}
function updateSkillChip() {
  const chip = $("skill-chip");
  chip.textContent = pendingSkill ? `🧩 ${pendingSkill} ×` : "";
  chip.hidden = !pendingSkill;
}
function setPendingSkill(name) {
  pendingSkill = name;
  updateSkillChip();
}
function clearPendingSkill() {
  pendingSkill = null;
  updateSkillChip();
}
function slashCatalog() {
  return SLASH_COMMANDS.concat(
    availableSkills.map((name) => ({
      name,
      usage: `/${name}`,
      descKey: "slash.skillItemDesc",
      isSkill: true,
    })),
  );
}
function hideSlashMenu() {
  $("slash-menu").hidden = true;
  $("slash-menu").innerHTML = "";
  slashMatches = [];
  slashIndex = 0;
}
function renderSlashMenu() {
  const menu = $("slash-menu");
  menu.innerHTML = "";
  slashMatches.forEach((item, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `slash-item${index === slashIndex ? " active" : ""}`;
    button.dataset.slashIndex = String(index);
    button.setAttribute("role", "option");
    button.setAttribute(
      "aria-selected",
      index === slashIndex ? "true" : "false",
    );
    const code = document.createElement("code");
    code.textContent = item.usage || `/${item.name}`;
    const description = document.createElement("small");
    description.textContent = t(item.descKey);
    button.append(code, description);
    menu.appendChild(button);
  });
  menu.hidden = false;
}
function updateSlashMenu() {
  const value = $("input").value;
  if (!value.startsWith("/") || /\s/.test(value.slice(1))) {
    hideSlashMenu();
    return;
  }
  const query = value.slice(1).toLowerCase();
  slashMatches = slashCatalog()
    .filter((item) => item.name.toLowerCase().startsWith(query))
    .slice(0, 8);
  if (!slashMatches.length) {
    hideSlashMenu();
    return;
  }
  if (slashIndex >= slashMatches.length) slashIndex = 0;
  renderSlashMenu();
}
function applySlashSuggestion(index = slashIndex) {
  const item = slashMatches[index];
  if (!item) return;
  $("input").value = `/${item.name} `;
  resizeInput();
  hideSlashMenu();
  updateSendState();
  $("input").focus();
}
function moveSlashSelection(delta) {
  if (!slashMatches.length) return;
  slashIndex =
    (slashIndex + delta + slashMatches.length) % slashMatches.length;
  renderSlashMenu();
}
function handleSlashKeydown(event) {
  if ($("slash-menu").hidden) return false;
  if (event.key === "ArrowDown") {
    event.preventDefault();
    moveSlashSelection(1);
    return true;
  }
  if (event.key === "ArrowUp") {
    event.preventDefault();
    moveSlashSelection(-1);
    return true;
  }
  if (event.key === "Escape") {
    event.preventDefault();
    hideSlashMenu();
    return true;
  }
  if (event.key === "Tab" || (event.key === "Enter" && !event.shiftKey)) {
    const selected = slashMatches[slashIndex];
    const exact = selected?.name
      ? $("input").value.trim() === `/${selected.name}`
      : false;
    event.preventDefault();
    if (exact) {
      hideSlashMenu();
      $("chat-form").requestSubmit();
    } else {
      applySlashSuggestion();
    }
    return true;
  }
  return false;
}
async function fetchSettings() {
  const response = await fetch("/api/settings");
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}
function showSlashHelp() {
  const lines = SLASH_COMMANDS.map(
    (item) => `${item.usage} — ${t(item.descKey)}`,
  );
  if (availableSkills.length) {
    lines.push(
      "",
      t("slash.skillsTitle"),
      ...availableSkills.map((name) => `  /${name}`),
    );
  }
  addCommandResult(
    `${t("slash.helpTitle")}\n${t("slash.helpHint")}\n\n${lines.join("\n")}`,
  );
}
function connectionStateText() {
  // setConnectionState() stores readiness as `connected`; reading `.ready`
  // would always report a working model as unavailable.
  const connectionState = getConnectionState();
  return connectionState.connected
    ? t("slash.statusOn")
    : t("slash.statusOff", {
        reason: connectionState.reason || t("status.notConnectedReason"),
      });
}
async function probeModelAvailability(provider, model) {
  // /api/status accepts a provider/model to probe without saving it, so a
  // command can say which model is actually usable (Discord's read-only
  // availability check).
  try {
    const params = new URLSearchParams({
      provider,
      model,
      lang: getCurrentLanguage(),
    });
    const response = await fetch(`/api/status?${params.toString()}`);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    return data.ready
      ? t("slash.statusOn")
      : t("slash.statusOff", {
          reason: data.reason || t("status.notConnectedReason"),
        });
  } catch (error) {
    return t("slash.statusOff", { reason: t("status.checkFailed") });
  }
}
async function applySkillCommand(name, prompt) {
  if (!availableSkills.includes(name)) {
    addCommandResult(t("slash.skillMissing", { name }), true);
    return { handled: true };
  }
  if (prompt) {
    return {
      send: true,
      prompt,
      skills: activeSkills(name),
      skill: name,
    };
  }
  setPendingSkill(name);
  addCommandResult(t("slash.skillActivated", { name }));
  return { handled: true };
}
async function runSlashCommand(raw) {
  const body = raw.trim().slice(1).trim();
  const match = body.match(/^(\S+)(?:\s+([\s\S]*))?$/);
  const name = (match?.[1] || "").toLowerCase();
  const rest = (match?.[2] || "").trim();
  if (!name) {
    showSlashHelp();
    return { handled: true };
  }
  let skillName = availableSkills.includes(name)
    ? name
    : availableSkills.find((s) => s.toLowerCase() === name);
  if (skillName) {
    return applySkillCommand(skillName, rest);
  }
  switch (name) {
    case "help":
      showSlashHelp();
      return { handled: true };
    case "new":
    case "clear":
      startNewChat("new");
      addCommandResult(
        t(name === "new" ? "slash.newDone" : "slash.clearDone"),
      );
      return { handled: true };
    case "temp":
      // Same as the header icon: a chat that never writes a history record.
      startNewChat("new", true);
      addCommandResult(t("slash.tempDone"));
      return { handled: true };
    case "model":
    case "status": {
      // "/model <name>" changes only the model, like Discord; "/status" stays
      // a plain check of what is saved.
      const connectionState = getConnectionState();
      if (name === "model" && rest) {
        try {
          const response = await fetch("/api/settings", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ model: rest }),
          });
          const data = await response.json();
          if (!response.ok)
            throw new Error(data.error || `HTTP ${response.status}`);
          await loadChatMeta();
          const provider =
            connectionState.provider || data.provider || "openai";
          addCommandResult(
            t("slash.modelSwitchedState", {
              provider: PROVIDER_LABELS_WEB[provider] || provider,
              model: rest,
              state: await probeModelAvailability(provider, rest),
            }),
          );
        } catch (error) {
          addCommandResult(
            t("slash.switchFailed", { error: error.message }),
            true,
          );
        }
        return { handled: true };
      }
      const data = await refreshConnectionState();
      if (!data) {
        addCommandResult(t("status.checkFailed"), true);
        return { handled: true };
      }
      // The saved-status answer only proves the key works; the explicit probe
      // also checks that the model is really in the provider's list.
      const state = data.model
        ? await probeModelAvailability(data.provider, data.model)
        : connectionStateText();
      addCommandResult(
        t("slash.modelInfo", {
          provider:
            PROVIDER_LABELS_WEB[data.provider] || data.provider || "-",
          model: data.model || t("model.none"),
          status: state,
        }),
      );
      return { handled: true };
    }
    case "models": {
      const connectionState = getConnectionState();
      let provider = connectionState.provider || "openai";
      const parts = rest.split(/\s+/).filter(Boolean);
      let model = "";
      if (parts.length) {
        const candidate = parts[0].toLowerCase();
        if (PROVIDER_LABELS_WEB[candidate]) {
          provider = candidate;
          model = parts.slice(1).join(" ");
        } else {
          model = parts.join(" ");
        }
      }
      if (model) {
        try {
          const body = { provider, model };
          if (
            connectionState.provider &&
            provider !== connectionState.provider
          ) {
            body.base_url = "";
          }
          const response = await fetch("/api/settings", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          });
          const data = await response.json();
          if (!response.ok)
            throw new Error(data.error || `HTTP ${response.status}`);
          await loadChatMeta();
          addCommandResult(
            t("slash.modelSwitchedState", {
              provider: PROVIDER_LABELS_WEB[provider] || provider,
              model,
              state: await probeModelAvailability(provider, model),
            }),
          );
        } catch (error) {
          addCommandResult(
            t("slash.switchFailed", { error: error.message }),
            true,
          );
        }
        return { handled: true };
      }
      try {
        const response = await fetch(
          `/api/models?provider=${encodeURIComponent(provider)}`,
        );
        const data = await response.json();
        const models = Array.isArray(data.models) ? data.models : [];
        const ids = models.map((item) => String(item.id || item));
        const currentConnection = getConnectionState();
        const current =
          provider === (currentConnection.provider || "")
            ? String(currentConnection.model || "")
            : "";
        // The chat model picker only offers the Settings shortlist, so the
        // command lists the same models (Discord's "ticked" rule).
        const ticked = visibleModelIds(provider);
        let shown = ids;
        let countLine = "";
        if (ticked) {
          const allowed = new Set(ticked.map(String));
          shown = ids.filter((id) => allowed.has(id));
          countLine = t("slash.modelsCount", {
            shown: shown.length,
            total: ids.length,
          });
        }
        // Keep the configured model listed even when the shortlist hides it,
        // exactly like the picker does.
        if (current && !shown.includes(current)) shown = [current, ...shown];
        const listing =
          shown
            .slice(0, 25)
            .map((id) =>
              id === current
                ? t("slash.modelsActive", { model: id })
                : `• ${id}`,
            )
            .join("\n") || t("slash.modelsEmpty");
        const moreNotice =
          shown.length > 25
            ? t("slash.modelsMore", { count: shown.length })
            : "";
        const fallbackNotice = response.ok
          ? ""
          : `${t("model.fallback")}: ${
              data.error || t("status.notConnectedReason")
            }`;
        let statusLine = "";
        if (current) {
          statusLine = t("slash.modelsStatus", {
            model: current,
            state: await probeModelAvailability(provider, current),
          });
        }
        addCommandResult(
          [
            t("slash.modelsTitle", {
              provider: PROVIDER_LABELS_WEB[provider] || provider,
            }),
            countLine,
            fallbackNotice,
            listing,
            moreNotice,
            statusLine,
          ]
            .filter(Boolean)
            .join("\n"),
        );
      } catch (error) {
        addCommandResult(
          t("slash.switchFailed", { error: error.message }),
          true,
        );
      }
      return { handled: true };
    }
    case "context":
      await refreshContext();
      addCommandResult(contextDetails());
      return { handled: true };
    case "compact":
      await compactContext();
      return { handled: true };
    case "ping": {
      const started = performance.now();
      try {
        const response = await fetch(
          `/api/status?lang=${encodeURIComponent(getCurrentLanguage())}`,
        );
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        await response.json();
        addCommandResult(
          t("slash.pingResult", {
            ms: Math.round(performance.now() - started),
          }),
        );
      } catch (error) {
        addCommandResult(
          t("slash.pingFailed", { error: error.message }),
          true,
        );
      }
      return { handled: true };
    }
    case "fallback": {
      try {
        const settings = await fetchSettings();
        const primaryProvider = settings.provider || "openai";
        const fallbackModel = String(settings.fallback_model || "").trim();
        const fallbackProvider = settings.fallback_provider || primaryProvider;
        if (!rest) {
          // A disabled fallback is never used, so it is reported as unset (the
          // same rule the Discord command applies) instead of showing a model
          // that would not answer.
          let state = t("slash.fallbackNone");
          if (settings.fallback_enabled && fallbackModel) {
            state = t("slash.fallbackState", {
              provider:
                PROVIDER_LABELS_WEB[fallbackProvider] || fallbackProvider,
              model: fallbackModel,
              state: await probeModelAvailability(
                fallbackProvider,
                fallbackModel,
              ),
            });
          }
          addCommandResult(
            t("slash.fallbackInfo", {
              state,
              provider:
                PROVIDER_LABELS_WEB[primaryProvider] || primaryProvider,
              model: settings.model || t("model.none"),
            }),
          );
          return { handled: true };
        }
        // "ปิด" is the Thai word for off and stays an alias so an existing
        // habit of typing it keeps disabling fallback instead of being saved
        // as a model ID.
        const disable = ["off", "none", "disabled", "ปิด"].includes(
          rest.toLowerCase(),
        );
        const response = await fetch("/api/settings", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(
            disable
              ? { fallback_enabled: false }
              : {
                  fallback_enabled: true,
                  fallback_provider: settings.provider,
                  fallback_model: rest,
                },
          ),
        });
        const data = await response.json();
        if (!response.ok)
          throw new Error(data.error || `HTTP ${response.status}`);
        if (disable) {
          addCommandResult(t("slash.fallbackOff"));
        } else {
          // The command saves the fallback on the primary provider, so the
          // probe runs against that provider like the retry would.
          addCommandResult(
            t("slash.fallbackSetState", {
              model: rest,
              state: await probeModelAvailability(primaryProvider, rest),
            }),
          );
        }
      } catch (error) {
        addCommandResult(
          t("slash.fallbackFailed", { error: error.message }),
          true,
        );
      }
      return { handled: true };
    }
    case "skills": {
      try {
        const settings = await fetchSettings();
        availableSkills = (settings.available_skills || []).map(
          (item) => item.name,
        );
        defaultSkills = Array.isArray(settings.skills)
          ? settings.skills.map(String)
          : defaultSkills;
      } catch (error) {
        /* keep the cached list */
      }
      addCommandResult(
        availableSkills.length
          ? `${t("slash.skillsTitle")}\n${availableSkills
              .map((skillName) => `• /${skillName}`)
              .join("\n")}`
          : t("slash.skillsEmpty"),
      );
      return { handled: true };
    }
    case "skill": {
      const parts = rest.split(/\s+/).filter(Boolean);
      const skillName = (parts.shift() || "").toLowerCase();
      if (!skillName) {
        addCommandResult(t("slash.skillUsage"), true);
        return { handled: true };
      }
      return applySkillCommand(skillName, parts.join(" "));
    }
    default:
      addCommandResult(t("slash.unknown", { command: name }), true);
      return { handled: true, keepInput: true };
  }
}
  return {
    addCommandResult,
    runSlashCommand,
    hideSlashMenu,
    updateSlashMenu,
    applySlashSuggestion,
    handleSlashKeydown,
    clearPendingSkill,
    updateSkillChip,
    setPendingSkill,
    get pendingSkill() {
      return pendingSkill;
    },
    get availableSkills() {
      return availableSkills;
    },
    set availableSkills(value) {
      availableSkills = value;
    },
    setDefaultSkills(value) {
      defaultSkills = value;
    },
  };
}
