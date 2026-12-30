// @ts-nocheck
// Slash commands, slash menu and the skill chip state.
export function installSlashCommands(dependencies) {
  const {
    $,
    t,
    startNewChat,
    compactContext,
    getCurrentLanguage,
    resizeInput,
    updateSendState,
    hasConversationStarted = () => true,
    isWorkMode = () => false,
    isTemporaryChat = () => false,
    moveToWork = async () => ({ ok: false, reason: "unavailable" }),
  } = dependencies;
const SLASH_COMMANDS = [
  {
    name: "clear",
    usage: "/clear",
    descKey: "slash.clearDesc",
    requiresConversation: true,
  },
  {
    name: "compact",
    usage: "/compact",
    descKey: "slash.compactDesc",
    requiresConversation: true,
  },
  { name: "ping", usage: "/ping", descKey: "slash.pingDesc" },
  {
    name: "skill",
    usage: "/skill <name> [prompt]",
    descKey: "slash.skillDesc",
  },
  { name: "skills", usage: "/skills", descKey: "slash.skillsDesc" },
  // Switching to work mode is only meaningful from a saved chat conversation.
  {
    name: "work",
    usage: "/work",
    descKey: "slash.workDesc",
    chatOnly: true,
    hideInTemporary: true,
  },
];
let defaultSkills = [];
let availableSkills = [];
let skillDescriptions = Object.create(null);
let skillRefreshPromise = null;
let pendingSkill = null;
let slashMatches = [];
let slashIndex = 0;
let slashMenuGeneration = 0;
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
  const started = Boolean(hasConversationStarted());
  return SLASH_COMMANDS.filter(
    (item) =>
      (!item.requiresConversation || started) &&
      (!item.chatOnly || !isWorkMode()) &&
      (!item.hideInTemporary || !isTemporaryChat()),
  );
}
function hideSlashMenu() {
  slashMenuGeneration += 1;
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
    description.textContent = item.description || t(item.descKey);
    button.append(code, description);
    menu.appendChild(button);
  });
  menu.hidden = false;
}
function setSkillCatalog(details) {
  const names = [];
  const descriptions = Object.create(null);
  for (const item of Array.isArray(details) ? details : []) {
    if (typeof item === "string") {
      if (item) names.push(item);
      continue;
    }
    if (!item || !item.name) continue;
    const name = String(item.name);
    names.push(name);
    if (item.description) descriptions[name] = String(item.description);
  }
  availableSkills = names;
  skillDescriptions = descriptions;
}
function shortSkillDescription(text, limit = 120) {
  const clean = String(text || "").replace(/\s+/g, " ").trim();
  if (!clean) return "";
  const sentence = clean.match(/^(.+?[.!?])(?:\s|$)/)?.[1] || clean;
  return sentence.length > limit
    ? `${sentence.slice(0, limit - 1).trimEnd()}…`
    : sentence;
}
function skillMenuQuery(value) {
  const match = value.match(/^\/skill[ \t]+(\S*)$/i);
  return match ? match[1].toLowerCase() : null;
}
function skillMenuItems(query) {
  const names = [...new Set(availableSkills.map(String))];
  const starts = [];
  const contains = [];
  for (const name of names) {
    const lower = name.toLowerCase();
    if (!query || lower.startsWith(query)) starts.push(name);
    else if (lower.includes(query)) contains.push(name);
  }
  return [...starts, ...contains].slice(0, 12).map((name) => ({
    kind: "skill",
    name,
    usage: `/skill ${name}`,
    description: shortSkillDescription(skillDescriptions[name]),
    descKey: "slash.skillDesc",
  }));
}
async function updateSlashMenu() {
  const value = $("input").value;
  const skillQuery = skillMenuQuery(value);
  if (skillQuery !== null) {
    // Do not leave a previous command row actionable while the skill catalog
    // is loading; Enter must never apply a stale suggestion.
    hideSlashMenu();
    const generation = slashMenuGeneration;
    if (!availableSkills.length) await refreshAvailableSkills();
    if (generation !== slashMenuGeneration || $("input").value !== value) return;
    slashMatches = skillMenuItems(skillQuery);
    if (!slashMatches.length) {
      hideSlashMenu();
      return;
    }
    if (slashIndex >= slashMatches.length) slashIndex = 0;
    renderSlashMenu();
    return;
  }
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
  if (item.kind === "skill") {
    $("input").value = `/skill ${item.name} `;
    resizeInput();
    hideSlashMenu();
    updateSendState();
    $("input").focus();
    return;
  }
  $("input").value = `/${item.name} `;
  resizeInput();
  updateSendState();
  $("input").focus();
  if (item.name === "skill") {
    slashIndex = 0;
    void updateSlashMenu();
  } else {
    hideSlashMenu();
  }
}
function moveSlashSelection(delta) {
  if (!slashMatches.length) return;
  slashIndex =
    (slashIndex + delta + slashMatches.length) % slashMatches.length;
  renderSlashMenu();
}
function handleSlashKeydown(event) {
  if (event.key === "Escape" && skillRefreshPromise) {
    event.preventDefault();
    hideSlashMenu();
    return true;
  }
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
    const trimmed = $("input").value.trim();
    const exact =
      selected?.kind === "skill"
        ? trimmed.toLowerCase() === `/skill ${selected.name}`.toLowerCase()
        : selected?.name
          ? trimmed === `/${selected.name}`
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
function resolveSkillName(name) {
  const wanted = String(name || "").trim();
  if (!wanted) return "";
  return (
    availableSkills.find((item) => item === wanted) ||
    availableSkills.find((item) => item.toLowerCase() === wanted.toLowerCase()) ||
    ""
  );
}
async function refreshAvailableSkills() {
  if (skillRefreshPromise) return skillRefreshPromise;
  skillRefreshPromise = (async () => {
    try {
      const response = await fetch("/api/settings");
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const settings = await response.json();
      setSkillCatalog(settings.available_skills || []);
      defaultSkills = Array.isArray(settings.skills)
        ? settings.skills.map(String)
        : defaultSkills;
    } catch (error) {
      /* keep the cached list */
    } finally {
      skillRefreshPromise = null;
    }
  })();
  return skillRefreshPromise;
}
async function applySkillCommand(name, prompt) {
  if (!resolveSkillName(name)) await refreshAvailableSkills();
  const resolved = resolveSkillName(name);
  if (!resolved) {
    addCommandResult(t("slash.skillMissing", { name }), true);
    return { handled: true };
  }
  if (prompt) {
    return {
      send: true,
      prompt,
      skills: activeSkills(resolved),
      skill: resolved,
    };
  }
  setPendingSkill(resolved);
  addCommandResult(t("slash.skillActivated", { name: resolved }));
  return { handled: true };
}
async function runSlashCommand(raw) {
  const body = raw.trim().slice(1).trim();
  const match = body.match(/^(\S+)(?:\s+([\s\S]*))?$/);
  const name = (match?.[1] || "").toLowerCase();
  const rest = (match?.[2] || "").trim();
  if (!name) {
    return { handled: true, keepInput: true };
  }
  switch (name) {
    case "clear":
      startNewChat("new");
      addCommandResult(t("slash.clearDone"));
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
    case "skill": {
      const parts = rest.split(/\s+/).filter(Boolean);
      const skillName = parts.shift() || "";
      if (!skillName) {
        addCommandResult(t("slash.skillUsage"), true);
        return { handled: true };
      }
      return applySkillCommand(skillName, parts.join(" "));
    }
    case "skills": {
      await refreshAvailableSkills();
      addCommandResult(
        availableSkills.length
          ? `${t("slash.skillsTitle")}\n${availableSkills
              .map((skillName) => `• /skill ${skillName}`)
              .join("\n")}`
          : t("slash.skillsEmpty"),
      );
      return { handled: true };
    }
    case "work": {
      if (isWorkMode()) {
        addCommandResult(t("slash.workChatOnly"), true);
        return { handled: true };
      }
      if (isTemporaryChat()) {
        addCommandResult(t("slash.workTemporary"), true);
        return { handled: true };
      }
      const result = await moveToWork();
      if (result?.ok) return { handled: true };
      // A handoff that already reported its failure on the notice line does
      // not need a second message in the transcript.
      if (result?.reason === "reported") return { handled: true };
      const reasonKey = {
        "chat-only": "slash.workChatOnly",
        temporary: "slash.workTemporary",
        busy: "slash.workBusy",
        "already-moved": "slash.workAlreadyMoved",
      }[result?.reason];
      addCommandResult(t(reasonKey || "chat.handoffFailed"), true);
      return { handled: true };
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
      setSkillCatalog(value);
    },
    setDefaultSkills(value) {
      defaultSkills = value;
    },
  };
}
