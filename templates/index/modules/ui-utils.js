// Shared page UI: notices, error and confirm dialogs, sidebar rail tooltip and
// the composer model/thinking menu.
export function installUiUtils(dependencies) {
  const { $, t } = dependencies;
  const appRoot = document.querySelector(".app");
  // The collapsed sidebar only shows icons, so label the control under the
  // pointer (or keyboard focus) instead of relying on the delayed native title.
  const RAIL_ITEM_SELECTOR = ".brand-toggle, .new-chat, nav button, .history-item";
  const railTooltip = $("rail-tooltip");
  let railTooltipSource = null;
  let railTooltipTitle = null;
  let railTooltipHideTimer = 0;
function cancelRailTooltipHide() {
  if (railTooltipHideTimer) {
    clearTimeout(railTooltipHideTimer);
    railTooltipHideTimer = 0;
  }
}
function scheduleRailTooltipHide() {
  cancelRailTooltipHide();
  // A short delay lets the pointer travel from the icon onto the tooltip
  // across the gap without the tooltip disappearing on the way.
  railTooltipHideTimer = window.setTimeout(hideRailTooltip, 160);
}
function railModeActive() {
  return (
    appRoot.classList.contains("sidebar-collapsed") &&
    window.matchMedia("(min-width: 701px)").matches
  );
}
function showRailTooltip(target) {
  if (!railTooltip || !railModeActive()) return;
  cancelRailTooltipHide();
  const label =
    target.getAttribute("aria-label") || target.getAttribute("title");
  if (!label) return;
  if (railTooltipSource !== target) {
    hideRailTooltip();
    railTooltipSource = target;
    railTooltipTitle = target.getAttribute("title");
  }
  // Keep the native title off the element while the custom tooltip shows, and
  // refresh the cached copy so a language switch restores the newest text.
  const titleAttr = target.getAttribute("title");
  if (titleAttr) {
    railTooltipTitle = titleAttr;
    target.removeAttribute("title");
  }
  railTooltip.textContent = label;
  railTooltip.hidden = false;
  const rect = target.getBoundingClientRect();
  const tip = railTooltip.getBoundingClientRect();
  const top = rect.top + rect.height / 2 - tip.height / 2;
  railTooltip.style.left = `${Math.round(rect.right + 10)}px`;
  railTooltip.style.top = `${Math.round(
    Math.max(8, Math.min(window.innerHeight - tip.height - 8, top)),
  )}px`;
}
function hideRailTooltip() {
  cancelRailTooltipHide();
  // Only restore the cached title when no newer one was set in the meantime:
  // a language switch writes the translated title onto the element first, and
  // restoring the old value would leave the stale language behind.
  if (
    railTooltipSource &&
    railTooltipTitle &&
    !railTooltipSource.hasAttribute("title")
  ) {
    railTooltipSource.setAttribute("title", railTooltipTitle);
  }
  railTooltipSource = null;
  railTooltipTitle = null;
  if (railTooltip) railTooltip.hidden = true;
}
function railItemFrom(node) {
  const item = node?.closest?.(RAIL_ITEM_SELECTOR);
  return item && !item.closest(".history-actions") ? item : null;
}
function refreshRailTooltip() {
  if (railTooltipSource) showRailTooltip(railTooltipSource);
}
document.querySelector("aside").addEventListener("pointerover", (event) => {
  const item = railItemFrom(event.target);
  if (item) showRailTooltip(item);
});
document.querySelector("aside").addEventListener("pointerout", (event) => {
  const item = railItemFrom(event.target);
  if (!item) return;
  if (event.relatedTarget && item.contains(event.relatedTarget)) return;
  scheduleRailTooltipHide();
});
document.querySelector("aside").addEventListener("focusin", (event) => {
  const item = railItemFrom(event.target);
  if (item) showRailTooltip(item);
});
document.querySelector("aside").addEventListener("focusout", hideRailTooltip);
document
  .querySelector("aside")
  .addEventListener("pointerleave", scheduleRailTooltipHide);
if (railTooltip) {
  railTooltip.addEventListener("pointerenter", cancelRailTooltipHide);
  railTooltip.addEventListener("pointerleave", scheduleRailTooltipHide);
}
// The whole sidebar is the scroll container (the history list grows with it),
// so a tooltip has to be dismissed when the bar scrolls, not just the list.
document.querySelector("aside").addEventListener("scroll", hideRailTooltip);
window.addEventListener("resize", hideRailTooltip);
$("sidebar-toggle").addEventListener("click", hideRailTooltip);
// Escape dismisses the tooltip without moving focus or the pointer.
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") hideRailTooltip();
});
function showNotice(text, error = false) {
  if (error) {
    showErrorDialog(text);
    return;
  }
  const n = $("notice");
  n.textContent = text;
  n.className = "notice";
  n.style.display = "block";
  setTimeout(() => (n.style.display = "none"), 4000);
}
function showErrorDialog(text) {
  const existing = $("app-error-dialog-backdrop");
  if (existing) {
    $("app-error-dialog-message").textContent = String(text);
    return;
  }
  const backdrop = document.createElement("div");
  backdrop.id = "app-error-dialog-backdrop";
  backdrop.className = "modal-backdrop open";
  const modal = document.createElement("div");
  modal.className = "modal";
  modal.setAttribute("role", "alertdialog");
  modal.setAttribute("aria-modal", "true");
  modal.setAttribute("aria-labelledby", "app-error-dialog-title");
  modal.setAttribute("aria-describedby", "app-error-dialog-message");
  const heading = document.createElement("h3");
  heading.id = "app-error-dialog-title";
  heading.textContent = t("notice.errorTitle");
  const message = document.createElement("p");
  message.id = "app-error-dialog-message";
  message.textContent = String(text);
  const actions = document.createElement("div");
  actions.className = "modal-actions";
  const closeButton = document.createElement("button");
  closeButton.type = "button";
  closeButton.className = "modal-cancel";
  closeButton.textContent = t("common.close");
  actions.append(closeButton);
  modal.append(heading, message, actions);
  backdrop.append(modal);
  document.body.append(backdrop);

  const trigger = document.activeElement;
  const close = () => {
    document.removeEventListener("keydown", onKeyDown);
    backdrop.remove();
    if (trigger && typeof trigger.focus === "function" && document.contains(trigger)) {
      trigger.focus();
    }
  };
  const onKeyDown = (event) => {
    if (event.key === "Escape") {
      close();
      return;
    }
    if (event.key === "Tab") {
      event.preventDefault();
      closeButton.focus();
    }
  };
  closeButton.addEventListener("click", close);
  backdrop.addEventListener("click", (event) => {
    if (event.target === backdrop) close();
  });
  document.addEventListener("keydown", onKeyDown);
  closeButton.focus();
}
function confirmDialog({ title, text, confirmLabel }) {
  return new Promise((resolve) => {
    const backdrop = document.createElement("div");
    backdrop.className = "modal-backdrop open";
    const modal = document.createElement("div");
    modal.className = "modal";
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");
    const heading = document.createElement("h3");
    heading.textContent = title;
    const body = document.createElement("p");
    body.textContent = text;
    const actions = document.createElement("div");
    actions.className = "modal-actions";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "modal-cancel";
    cancel.textContent = t("common.cancel");
    const accept = document.createElement("button");
    accept.type = "button";
    accept.className = "modal-danger";
    accept.textContent = confirmLabel;
    actions.append(cancel, accept);
    modal.append(heading, body, actions);
    backdrop.append(modal);
    const trigger = document.activeElement;
    const close = (result) => {
      document.removeEventListener("keydown", onKey);
      backdrop.remove();
      // Focus goes back to whatever opened the dialog.
      if (
        trigger &&
        typeof trigger.focus === "function" &&
        document.contains(trigger)
      ) {
        trigger.focus();
      }
      resolve(result);
    };
    const onKey = (event) => {
      if (event.key === "Escape") {
        close(false);
        return;
      }
      if (event.key !== "Tab") return;
      // Keep Tab inside the dialog while it is open.
      const focusable = [cancel, accept].filter((element) => !element.disabled);
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    cancel.addEventListener("click", () => close(false));
    accept.addEventListener("click", () => close(true));
    backdrop.addEventListener("click", (event) => {
      if (event.target === backdrop) close(false);
    });
    document.addEventListener("keydown", onKey);
    document.body.append(backdrop);
    accept.focus();
  });
}
// The composer shows one button that opens a centered dialog holding the
// model list for every ticked provider and the thinking level, instead of two
// side-by-side selects. The native selects stay in the page (hidden) as the
// source of truth the rest of the app reads. When a turn had to retry on the
// fallback model, the composer shows the model that actually answered until
// the user picks one again.
let chatModelFallbackLabel = "";
let chatModelDialogGeneration = 0;
let chatModelChoiceGeneration = 0;
let chatModelChoicePending = false;
function chatModelDisplayName() {
  if (chatModelFallbackLabel) return chatModelFallbackLabel;
  const select = $("chat-model-select");
  const option = select.options[select.selectedIndex];
  return (option?.textContent || select.value || t("model.none")).trim();
}
function setChatModelFallback(name) {
  const next = String(name || "").trim();
  if (next === chatModelFallbackLabel) return;
  chatModelFallbackLabel = next;
  updateChatModelButton();
}
function chatThinkingDisplayName() {
  const select = $("chat-thinking-level");
  const option = select.options[select.selectedIndex];
  return option ? option.textContent.trim() : "";
}
function updateChatModelButton() {
  const button = $("chat-model-button");
  if (!button) return;
  const name = chatModelDisplayName();
  button.disabled = $("chat-model-select").disabled;
  const usingFallback = Boolean(chatModelFallbackLabel);
  button.classList.toggle("fallback", usingFallback);
  button.title = usingFallback
    ? t("chat.modelFallbackTitle", { model: name })
    : `${t("chat.modelTitle")}: ${name}`;
  $("chat-model-button-label").textContent = name;
  const thinkingLabel = $("chat-thinking-current");
  if (thinkingLabel) thinkingLabel.textContent = chatThinkingDisplayName();
}
function modelMenuItem(label, checked, onSelect, extraClass = "") {
  const item = document.createElement("button");
  item.type = "button";
  item.className = `model-menu-item${extraClass ? ` ${extraClass}` : ""}`;
  item.setAttribute("role", "menuitemradio");
  item.setAttribute("aria-checked", String(checked));
  const check = document.createElement("span");
  check.className = "model-menu-check";
  check.setAttribute("aria-hidden", "true");
  check.textContent = checked ? "✓" : "";
  const text = document.createElement("span");
  text.className = "model-menu-item-label";
  text.textContent = label;
  item.append(check, text);
  item.addEventListener("click", onSelect);
  return item;
}
function chatSelection() {
  const selection = dependencies.getChatSelection?.();
  if (selection) return selection;
  return {
    provider: "",
    model: $("chat-model-select")?.value || "",
  };
}
function chatModelGroups() {
  const groups = dependencies.getChatModelGroups?.() || [];
  if (groups.length) return groups;
  // Before the grouped provider list arrives, the current provider's models
  // still open the dialog with a usable list.
  const select = $("chat-model-select");
  const models = Array.from(select?.options || [])
    .filter((option) => option.value)
    .map((option) => ({ id: option.value, name: option.textContent.trim() }));
  if (!models.length) return [];
  const selection = chatSelection();
  const provider = selection.provider || "openai";
  return [{ provider, label: provider, models }];
}
function rebuildChatModelMenu() {
  const thinking = $("chat-thinking-menu");
  const thinkingSelect = $("chat-thinking-level");
  if (thinking && thinkingSelect) {
    thinking.textContent = "";
    Array.from(thinkingSelect.options).forEach((option) => {
      const item = document.createElement("button");
      item.type = "button";
      item.className = "thinking-option";
      item.setAttribute("role", "radio");
      item.setAttribute("aria-checked", String(option.value === thinkingSelect.value));
      item.dataset.thinkingValue = option.value;
      item.textContent = option.textContent.trim();
      item.addEventListener("click", () => chooseChatThinking(option.value));
      thinking.appendChild(item);
    });
  }
  const list = $("chat-model-menu-list");
  if (!list) return;
  list.textContent = "";
  const selection = chatSelection();
  const groups = chatModelGroups();
  if (!groups.length) {
    const empty = document.createElement("p");
    empty.className = "model-menu-empty";
    empty.textContent = t("chat.modelLoading");
    list.appendChild(empty);
  }
  groups.forEach((group) => {
    const section = document.createElement("div");
    section.className = "model-group";
    const heading = document.createElement("div");
    heading.className = "model-group-label";
    heading.textContent = group.label || group.provider || "";
    section.appendChild(heading);
    (group.models || []).forEach((model) => {
      const checked =
        group.provider === selection.provider && model.id === selection.model;
      const item = modelMenuItem(
        model.name || model.id,
        checked,
        () => {
          void chooseChatModel(group.provider, model.id, item);
        },
        "model-option",
      );
      item.disabled = chatModelChoicePending;
      item.dataset.provider = group.provider;
      item.dataset.model = model.id;
      section.appendChild(item);
    });
    list.appendChild(section);
  });
  updateChatModelButton();
}
async function chooseChatModel(provider, modelId, item) {
  const dialogGeneration = chatModelDialogGeneration;
  const choiceGeneration = ++chatModelChoiceGeneration;
  chatModelChoicePending = true;
  const modelOptions = Array.from(
    $("chat-model-menu")?.querySelectorAll(".model-option") || [],
  );
  modelOptions.forEach((option) => {
    option.disabled = true;
  });
  if (!dependencies.onChooseChatModel) {
    chatModelChoicePending = false;
    setChatModelFallback("");
    const select = $("chat-model-select");
    if (select.value !== modelId) {
      select.value = modelId;
      select.dispatchEvent(new Event("change", { bubbles: true }));
    }
    updateChatModelButton();
    closeChatModelMenu();
    return;
  }
  let accepted = false;
  try {
    accepted = await dependencies.onChooseChatModel(provider, modelId);
  } catch (error) {
    accepted = false;
  }
  if (!accepted) {
    if (choiceGeneration === chatModelChoiceGeneration) {
      chatModelChoicePending = false;
      modelOptions.forEach((option) => {
        option.disabled = false;
      });
    }
    return;
  }
  if (choiceGeneration !== chatModelChoiceGeneration) return;
  chatModelChoicePending = false;
  setChatModelFallback("");
  updateChatModelButton();
  if (dialogGeneration === chatModelDialogGeneration) closeChatModelMenu();
}
function chooseChatThinking(value) {
  const select = $("chat-thinking-level");
  const focusedValue = document.activeElement?.dataset?.thinkingValue || "";
  if (select.value !== value) {
    select.value = value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
  }
  rebuildChatModelMenu();
  if (focusedValue) {
    const target = Array.from(
      $("chat-thinking-menu")?.querySelectorAll(".thinking-option") || [],
    ).find((item) => item.dataset.thinkingValue === focusedValue);
    target?.focus({ preventScroll: true });
  }
  updateChatModelButton();
}
function closeChatModelMenu() {
  const menu = $("chat-model-menu");
  if (!menu || menu.hidden) return;
  chatModelDialogGeneration += 1;
  // Choosing or dismissing a row with the keyboard must not drop focus on the
  // body; a pointer user already has it on the trigger.
  const focusWasInside = menu.contains(document.activeElement);
  menu.hidden = true;
  menu.classList.remove("open");
  $("chat-model-button").setAttribute("aria-expanded", "false");
  if (focusWasInside) $("chat-model-button").focus({ preventScroll: true });
}
function dialogFocusable(menu) {
  return Array.from(menu.querySelectorAll("button:not(:disabled)")).filter(
    (element) => !element.hidden,
  );
}
function openChatModelMenu() {
  chatModelDialogGeneration += 1;
  rebuildChatModelMenu();
  const menu = $("chat-model-menu");
  menu.hidden = false;
  menu.classList.add("open");
  $("chat-model-button").setAttribute("aria-expanded", "true");
  const target =
    menu.querySelector('.model-option[aria-checked="true"]') ||
    $("chat-model-close") ||
    menu;
  if (target && typeof target.focus === "function") {
    target.focus({ preventScroll: true });
  }
}
$("chat-model-button").addEventListener("click", (event) => {
  event.stopPropagation();
  if ($("chat-model-menu").hidden) openChatModelMenu();
  else closeChatModelMenu();
});
$("chat-model-close")?.addEventListener("click", closeChatModelMenu);
$("chat-model-menu")?.addEventListener("click", (event) => {
  if (event.target === $("chat-model-menu")) closeChatModelMenu();
});
document.addEventListener("keydown", (event) => {
  const menu = $("chat-model-menu");
  if (!menu || menu.hidden) return;
  if (event.key === "Escape") {
    event.preventDefault();
    closeChatModelMenu();
    return;
  }
  if (event.key !== "Tab") return;
  const focusable = dialogFocusable(menu);
  if (!focusable.length) return;
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  if (!menu.contains(document.activeElement)) {
    event.preventDefault();
    first.focus();
  } else if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
});
updateChatModelButton();
  return {
    showNotice,
    showErrorDialog,
    confirmDialog,
    refreshRailTooltip,
    showRailTooltip,
    hideRailTooltip,
    setChatModelFallback,
    updateChatModelButton,
    rebuildChatModelMenu,
    closeChatModelMenu,
  };
}
