// @ts-nocheck
// Composer wiring: input sizing, prompt history, submit, keyboard and send state.
import { createPromptHistory } from "./prompt-history.js?v=1";

export function installComposer(dependencies) {
  const {
    $,
    t,
    showNotice,
    attachments,
    getPendingAttachment,
    getConversationId,
    getSessionToken,
    getChatBusy,
    isTaskQueueRunning,
    hasRunningTurn,
    awaitingToolApproval,
    getConnectionState,
    attachmentProviderUnsupported,
    hideSlashMenu,
    updateSlashMenu,
    handleSlashKeydown,
    applySlashSuggestion,
    clearPendingSkill,
    runSlashCommand,
    addCommandResult,
    sendChatMessage,
    queueChatMessage,
    requestNotificationPermission,
  } = dependencies;
function resizeInput() {
  const el = $("input");
  el.style.height = "auto";
  el.style.height = `${Math.min(el.scrollHeight, 140)}px`;
  el.style.overflowY = "auto";
}
function updateSendState() {
  const value = $("input").value.trim();
  const isCommand = value.startsWith("/");
  const hasContent = Boolean(value) || Boolean(getPendingAttachment());
  const send = $("send");
  const stop = $("stop");
  // While a turn runs or a tool approval waits, Stop cancels the turn and
  // Send adds the typed task to the queue; an empty composer has nothing to
  // queue, so Send is off.
  const chatBusy = getChatBusy();
  const queueRunning = isTaskQueueRunning();
  const queueing = chatBusy || awaitingToolApproval() || queueRunning;
  if (stop) {
    stop.hidden = !chatBusy && !(queueRunning && getConversationId());
  }
  send.classList.remove("stop-round");
  send.disabled = queueing
    ? !hasContent
    : !getConnectionState().connected && !isCommand;
  const label = queueing ? t("chat.queueSend") : t("chat.send");
  send.title = label;
  send.setAttribute("aria-label", label);
}
const promptHistory = createPromptHistory({
  getInput: () => $("input"),
  getConversationId: () => getConversationId(),
  getSessionToken: () => getSessionToken(),
  resizeInput,
  updateSendState,
});
$("chat-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const content = $("input").value.trim();
  if ((!content && !getPendingAttachment()) || attachments.isPreparing()) return;
  // This page's turn or another device's turn in the open conversation: one
  // turn at a time keeps the saved transcript in one order, so a new task
  // waits in the queue and starts when the running turn settles. A waiting
  // tool approval is unfinished work too.
  const busy =
    getChatBusy() ||
    isTaskQueueRunning() ||
    hasRunningTurn() ||
    awaitingToolApproval();
  if (busy) {
    // Slash commands change settings at once, so they cannot wait in a queue.
    if (content.startsWith("/") && !getPendingAttachment()) {
      hideSlashMenu();
      showNotice(t("queue.commandBusy"), true);
      return;
    }
    const blockedAttachment = attachmentProviderUnsupported();
    if (blockedAttachment) {
      showNotice(
        t("attachment.providerUnsupported", {
          name: blockedAttachment.name,
          mime: blockedAttachment.mime_type,
        }),
        true,
      );
      return;
    }
    if (queueChatMessage(content)) {
      hideSlashMenu();
      void requestNotificationPermission();
    }
    return;
  }
  hideSlashMenu();
  void requestNotificationPermission();
  if (content.startsWith("/") && !getPendingAttachment()) {
    const submittedInput = $("input").value;
    const clearSubmittedInput = () => {
      if ($("input").value !== submittedInput) return false;
      $("input").value = "";
      resizeInput();
      updateSendState();
      return true;
    };
    try {
      const result = await runSlashCommand(content);
      if (result?.send) {
        const connection = getConnectionState();
        if (!connection.connected) {
          addCommandResult(
            t("slash.statusOff", {
              reason:
                connection.reason || t("status.notConnectedReason"),
            }),
            true,
          );
          return;
        }
        await sendChatMessage(result.prompt, result.skills, submittedInput);
      } else if (clearSubmittedInput()) {
        $("input").focus();
      }
    } catch (error) {
      addCommandResult(
        t("slash.switchFailed", { error: error.message }),
        true,
      );
      clearSubmittedInput();
    }
    return;
  }
  await sendChatMessage(content);
});
$("input").addEventListener("input", () => {
  promptHistory.reset();
  resizeInput();
  updateSlashMenu();
  updateSendState();
});
$("input").addEventListener("keydown", (event) => {
  if (handleSlashKeydown(event)) return;
  if (
    !event.isComposing &&
    !event.altKey &&
    !event.ctrlKey &&
    !event.metaKey &&
    !event.shiftKey
  ) {
    if (event.key === "ArrowUp" && promptHistory.recall(1)) {
      event.preventDefault();
      return;
    }
    if (event.key === "ArrowDown" && promptHistory.recall(-1)) {
      event.preventDefault();
      return;
    }
  }
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    $("chat-form").requestSubmit();
  } else if (event.key === "Escape") {
    clearPendingSkill();
  }
});
function chooseSlashSuggestion(event) {
  const item = event.target.closest("[data-slash-index]");
  if (!item) return;
  // Keep focus in the composer for pointer clicks. Keyboard and assistive
  // activation arrive as click without mousedown, so both events pick a row.
  if (event.type === "mousedown") event.preventDefault();
  applySlashSuggestion(Number(item.dataset.slashIndex));
}
$("slash-menu").addEventListener("mousedown", chooseSlashSuggestion);
$("slash-menu").addEventListener("click", chooseSlashSuggestion);
  return { resizeInput, updateSendState, promptHistory };
}
