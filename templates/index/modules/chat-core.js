import { renderMessageSteps, stepsCopyText } from "./agent-steps.js?v=1";
import { historyMessagePayload, isAutomaticUserPrompt } from "./history.js?v=4";
import { I18N } from "./i18n-dictionary.js";
import {
  createMarkdownSwitch,
  loadMarkdownDisplay,
  looksLikeMarkdown,
  renderMarkdownInto,
  saveMarkdownDisplay,
} from "./markdown.js?v=1";

export { installChatSend } from "./chat-send.js?v=1";

// A conversation counts as started for the page layout once it has a real
// message or a visible slash-command result, which lives only in the DOM.
export function hasConversationContent(messages, container) {
  const hasMessage = Array.isArray(messages)
    ? messages.some((message) => message && message.role !== "divider")
    : false;
  return (
    hasMessage || Boolean(container?.querySelector?.(".command-result"))
  );
}

// Chat surface: message rendering, inline prompt editing and typing state.
export function installChatCore(dependencies) {
  const {
    $,
    t,
    I18N,
    ICONS,
    showNotice,
    renderMessageAttachment,
    renderQuestionCard,
    renderWorkOfferCard,
    isApprovalExpired,
    scheduleApprovalExpiry,
    approveToolRequest,
    formatUsage,
    userStopDivider,
    addModelDivider,
    getMessages,
    isChatBusy,
    getConversationId,
    getConversationTitle,
    getContext,
    getPendingHistoryAppends,
    setPersistedMessageCount,
    clearFailedSend,
    updateHistory,
    refreshTitleAfterPromptEdit,
    sendChatMessage,
  } = dependencies;
  // Model of the last reply shown in the open chat. It resets on every full
  // re-render so the divider is rebuilt from the saved messages in order.
  let lastRenderedModel = null;
  // The latest visible user turn, kept so a saved conversation that predates
  // the user-turn model can still place a switch divider above its prompt.
  let lastUserTurnAnchor = null;
  let lastUserTurnHasDivider = false;
  let lastUserTurnModel = null;
  let typingIndicator = null;
  let typingTicker = null;
  let composerMotion = null;
  // Toggle the centered empty-chat composer. When the first message leaves
  // the empty state, slide the composer stack from its centered spot down to
  // the bottom of the transcript unless reduced motion is requested.
  function syncEmptyChatLayout({ animate = false } = {}) {
    const view = $("chat-view");
    if (!view) return;
    const empty = !hasConversationContent(getMessages(), $("messages"));
    const wasEmpty = view.classList.contains("chat-empty");
    if (empty === wasEmpty) return;
    const stack = view.querySelector(".composer-stack");
    const target = stack?.querySelector("#chat-form") || stack;
    const reduceMotion =
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const canAnimate =
      animate &&
      !empty &&
      wasEmpty &&
      !reduceMotion &&
      stack &&
      target &&
      typeof stack.animate === "function";
    const before = canAnimate ? target.getBoundingClientRect() : null;
    view.classList.toggle("chat-empty", empty);
    if (!canAnimate || !stack || !target || !before) return;
    const after = target.getBoundingClientRect();
    if (!before.height || !after.height) return;
    const offsetY = before.top - after.top;
    if (Math.abs(offsetY) < 1) return;
    if (composerMotion) composerMotion.cancel();
    composerMotion = stack.animate(
      [
        { transform: `translateY(${offsetY}px)` },
        { transform: "translateY(0)" },
      ],
      {
        duration: 460,
        easing: "cubic-bezier(0.22, 0.61, 0.36, 1)",
      },
    );
    composerMotion.addEventListener("finish", () => {
      composerMotion = null;
    });
    composerMotion.addEventListener("cancel", () => {
      composerMotion = null;
    });
  }
function messageDisplayText(role, content) {
  // The approval marker is stored exactly as the server wrote it, because the
  // server compares that text to tell which turns must never be replayed to the
  // model. The page shows it in the reader's language instead of the raw
  // English marker, so a Thai chat does not switch language mid-bubble.
  const marker = String(
    (document.body && document.body.dataset.approvalPlaceholder) || "",
  ).trim();
  const value = String(content ?? "");
  if (role !== "assistant" || !marker || value.trim() !== marker) return value;
  return t("tool.approvalPlaceholder");
}
function addMessage(role, content, meta = null, messageIndex = null) {
  syncEmptyChatLayout({ animate: true });
  // An automatic turn (such as the continuation after the work offer) is
  // context for the model, not something the user typed: it is sent and
  // stored but never drawn in the transcript.
  if (
    role === "user" &&
    (meta?.hidden || isAutomaticUserPrompt(content, I18N))
  ) {
    return;
  }
  // A tool result is context for the model, not a prompt the user typed. The
  // live status line already reports the work, so it never enters the
  // transcript.
  if (role === "user" && meta?.tool_result) {
    return;
  }
  // A stored stop marker draws the same divider the live cancel path shows.
  if (role === "divider") {
    $("messages").appendChild(userStopDivider());
    return;
  }
  // A new model is a boundary in the conversation. A sent prompt carries the
  // model it was addressed to, so the divider appears at once above that
  // prompt; an answer can still add one for saved turns without that field.
  // An approval prompt is page text, not a reply, so it opens no section.
  const approvalPrompt = Boolean(meta?.approval_id && meta?.tool_request);
  const userTurnModel =
    role === "user" && meta?.model ? String(meta.model) : "";
  if (role === "user") {
    lastUserTurnAnchor = null;
    lastUserTurnHasDivider = false;
    lastUserTurnModel = userTurnModel || null;
    if (userTurnModel) {
      if (lastRenderedModel && userTurnModel !== lastRenderedModel) {
        // Appended before the prompt and its attachment card are added below.
        addModelDivider(userTurnModel);
        lastUserTurnHasDivider = true;
      }
      lastRenderedModel = userTurnModel;
    }
  }
  if (role === "assistant" && meta?.model && !approvalPrompt) {
    const model = String(meta.model);
    if (lastRenderedModel && model !== lastRenderedModel) {
      if (
        lastUserTurnAnchor &&
        !lastUserTurnHasDivider &&
        !lastUserTurnModel
      ) {
        // Older saved prompts did not store the requested model, so infer the
        // switch from the reply and move the divider above the prompt that was
        // sent to it instead of leaving it under the user's command.
        addModelDivider(model, lastUserTurnAnchor);
        lastUserTurnHasDivider = true;
      } else if (!lastUserTurnHasDivider) {
        addModelDivider(model);
      }
    }
    lastRenderedModel = model;
  }
  const hideDefaultAttachmentPrompt =
    role === "user" &&
    Boolean(meta?.attachment?.name) &&
    Object.values(I18N).some(
      (language) =>
        String(language?.["chat.defaultAttachmentPrompt"] || "").trim() ===
        String(content ?? "").trim(),
    );
  const el = document.createElement("div");
  el.className = `message ${role}`;
  // A reply drawn here is the answer itself, so it gets no bubble. The helper
  // cards (command result, typing indicator, live status) are built elsewhere.
  if (role === "assistant") el.classList.add("answer");
  // Tool rows a saved answer kept sit above its text, where the live card was.
  if (role === "assistant" && Array.isArray(meta?.steps) && meta.steps.length) {
    el.appendChild(renderMessageSteps(meta.steps, t));
  }
  const displayText = messageDisplayText(role, content);
  const text = document.createElement("div");
  text.className = "message-text";
  const markdownDetected =
    (role === "assistant" || role === "user") &&
    !approvalPrompt &&
    looksLikeMarkdown(displayText);
  let markdownControl = null;
  if (markdownDetected) {
    let view = loadMarkdownDisplay();
    markdownControl = createMarkdownSwitch({
      view,
      t,
      onChange: (next) => {
        view = saveMarkdownDisplay(next);
        renderMarkdownInto(text, displayText, view);
      },
    });
    renderMarkdownInto(text, displayText, view);
  } else {
    text.textContent = displayText;
  }
  if (!hideDefaultAttachmentPrompt) el.appendChild(text);
  if (role === "assistant" && String(meta?.reasoning || "").trim()) {
    // A thinking model can return its reasoning. Keep it above the answer in a
    // collapsed block, so the reply is still the first thing the eye finds.
    const thinking = document.createElement("details");
    thinking.className = "message-reasoning";
    const summary = document.createElement("summary");
    summary.textContent = t("chat.reasoningTitle");
    const reasoning = document.createElement("div");
    reasoning.className = "message-reasoning-text";
    reasoning.textContent = String(meta.reasoning).trim();
    thinking.append(summary, reasoning);
    el.insertBefore(thinking, text);
  }
  if (markdownControl) {
    el.insertBefore(markdownControl.element, text);
  }
  // A sent file is its own block above the bubble, so the text bubble holds
  // only the words and the file (picture, player or card) keeps its own size.
  let attachmentCard = null;
  if (role === "user" && meta?.attachment?.name) {
    attachmentCard = renderMessageAttachment(meta.attachment);
    attachmentCard.classList.add("message-attachment-standalone");
  }
  if (role === "user" && meta?.skill) {
    const skill = document.createElement("small");
    skill.className = "message-attachment";
    skill.textContent = `🧩 ${meta.skill}`;
    el.appendChild(skill);
  }
  if (role === "assistant" && meta?.question_request) {
    el.appendChild(renderQuestionCard(meta));
  }
  if (role === "assistant" && meta?.work_offer) {
    const offer = renderWorkOfferCard(meta);
    if (offer) el.appendChild(offer);
  }
  const approvalRunning = Boolean(meta?.approval_running);
  if (
    role === "assistant" &&
    meta?.tool_request &&
    meta?.approval_id &&
    !isApprovalExpired(meta)
  ) {
    const approval = document.createElement("button");
    approval.type = "button";
    approval.className = "tool-approval";
    approval.textContent = approvalRunning
      ? t("tool.working")
      : t("tool.approve", {
          name: meta.tool_request.name,
        });
    approval.disabled = approvalRunning;
    approval.toolRequest = meta.tool_request;
    approval.approvalId = meta.approval_id;
    approval.messageMeta = meta;
    if (meta.message_id) approval.dataset.messageId = meta.message_id;
    approval.addEventListener("click", approveToolRequest);
    if (!approvalRunning) scheduleApprovalExpiry(meta, approval);
    el.appendChild(approval);
    // The card shows the redacted copy; the raw request is what the approve
    // button sends back, so it must stay untouched.
    const args = (meta.tool_request_display || meta.tool_request).arguments || {};
    const summary = args.command || args.path || "";
    // A settings change carries neither a command nor a path, so the approval
    // card lists the keys and their new values instead of an empty detail.
    const settingsArg =
      args.settings && typeof args.settings === "object" ? args.settings : null;
    const settingsPreview = settingsArg
      ? `${t("tool.settingsChangeLabel")}\n${Object.entries(settingsArg)
          .map(([key, value]) =>
            `${key}: ${
              typeof value === "string" ? value : JSON.stringify(value)
            }`.slice(0, 300),
          )
          .join("\n")}`
      : "";
    if (summary || args.content || settingsPreview) {
      const detail = document.createElement("small");
      detail.className = "tool-approval-detail";
      const content = String(args.content || "");
      const preview = content
        ? `${t("tool.contentLabel")}\n${content.slice(0, 500)}${content.length > 500 ? "…" : ""}`
        : "";
      detail.textContent = [summary, settingsPreview, preview]
        .filter(Boolean)
        .join("\n");
      el.appendChild(detail);
    }
  }
  if (role === "assistant" && meta) {
    const details = document.createElement("small");
    details.className = "message-meta";
    details.textContent = `${formatUsage(meta.duration_ms, meta.usage, meta.model, meta.steps)}${meta.fallback_used ? t("chat.fallbackUsed", { model: meta.fallback_used }) : ""}`;
    el.appendChild(details);
  }
  if (!hideDefaultAttachmentPrompt && (role === "user" || role === "assistant")) {
    const actions = document.createElement("div");
    actions.className = "message-actions";
    const copyButton = document.createElement("button");
    copyButton.type = "button";
    copyButton.className = "message-action";
    const copyLabel = t(
      role === "user" ? "message.copyPrompt" : "message.copyAnswer",
    );
    copyButton.setAttribute("aria-label", copyLabel);
    copyButton.title = copyLabel;
    copyButton.innerHTML = ICONS.copy;
    copyButton.addEventListener("click", () =>
      copyMessageText(
        role === "assistant" && Array.isArray(meta?.steps) && meta.steps.length
          ? `${stepsCopyText(meta.steps, t)}\n\n${content}`
          : content,
      ),
    );
    actions.appendChild(copyButton);
    if (role === "user" && Number.isInteger(messageIndex)) {
      const editButton = document.createElement("button");
      editButton.type = "button";
      editButton.className = "message-action";
      const editLabel = t("message.editPrompt");
      editButton.setAttribute("aria-label", editLabel);
      editButton.title = editLabel;
      editButton.innerHTML = ICONS.edit;
      editButton.addEventListener("click", () =>
        openMessageEditor(messageIndex),
      );
      actions.appendChild(editButton);
    }
    el.appendChild(actions);
  }
  const list = $("messages");
  if (attachmentCard) list.appendChild(attachmentCard);
  if (!hideDefaultAttachmentPrompt || el.childElementCount) list.appendChild(el);
  if (role === "user") lastUserTurnAnchor = attachmentCard || el;
  list.scrollTop = list.scrollHeight;
}
async function copyMessageText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
    } else {
      // Plain HTTP on the LAN is not a secure context, so use the legacy path.
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      const copied = document.execCommand("copy");
      area.remove();
      if (!copied) throw new Error("copy failed");
    }
    showNotice(t("message.copied"));
  } catch (error) {
    showNotice(t("message.copyFailed"), true);
  }
}
let editingMessageIndex = null;
function openMessageEditor(index) {
  const message = getMessages()[index];
  if (!message || message.role !== "user") return;
  editingMessageIndex = index;
  $("message-modal-input").value = message.content || "";
  $("message-modal").classList.add("open");
  $("message-modal-input").focus();
  $("message-modal-input").select();
}
function closeMessageEditor() {
  $("message-modal").classList.remove("open");
  editingMessageIndex = null;
}
async function saveMessageEdit() {
  const confirmButton = $("message-modal-confirm");
  if (editingMessageIndex === null || confirmButton.disabled) return;
  const nextText = $("message-modal-input").value.trim();
  if (!nextText) {
    showNotice(t("message.editEmpty"), true);
    return;
  }
  if (isChatBusy()) {
    showNotice(t("message.editBusy"), true);
    return;
  }
  confirmButton.disabled = true;
  try {
  const index = editingMessageIndex;
  const ctx = getContext();
  const prefix = getMessages().slice(0, index);
  const targetConversationId = getConversationId();
  // Editing a prompt that is already covered by the briefing makes the summary
  // wrong, so the compressed context starts over from the edit.
  if (ctx.compaction && index < Number(ctx.compaction.through)) {
    ctx.compaction = null;
  }
  // The chat is named after its first question, so editing that question must
  // rename the conversation too.
  const editsFirstQuestion = !prefix.some(
    (message) => message.role === "user",
  );
  const previousTitle = getConversationTitle();
  if (targetConversationId) {
    // Drop queued retries first so loadHistoryList() inside updateHistory()
    // cannot write the removed answers back.
    getPendingHistoryAppends().delete(targetConversationId);
    try {
      await updateHistory(targetConversationId, {
        messages: prefix.map(historyMessagePayload),
        compaction: ctx.compaction,
        compaction_count: ctx.compactionCount,
      });
    } catch (error) {
      showNotice(t("message.editFailed"), true);
      return;
    }
  }
  getMessages().splice(0, getMessages().length, ...prefix);
  setPersistedMessageCount(prefix.length);
  clearFailedSend();
  closeMessageEditor();
  renderMessages();
  ctx.refresh();
  if (targetConversationId && editsFirstQuestion) {
    // Runs beside the new answer, so the summary does not delay the reply.
    const renamed = refreshTitleAfterPromptEdit(
      targetConversationId,
      nextText,
      previousTitle,
    );
    if (renamed) renamed.catch(() => {});
  }
  // The old answer went away with the edited prompt, so ask the AI again
  // right away instead of only putting the text back in the composer.
  await sendChatMessage(nextText, null, nextText);
  } finally {
    confirmButton.disabled = false;
  }
}
$("message-modal-cancel").addEventListener("click", closeMessageEditor);
$("message-modal-confirm").addEventListener("click", saveMessageEdit);
$("message-modal").addEventListener("click", (event) => {
  if (event.target === $("message-modal")) closeMessageEditor();
});
function addTypingIndicator(startedAt = null) {
  removeTypingIndicator();
  const el = document.createElement("div");
  el.className = "message assistant typing-indicator";
  el.setAttribute("role", "status");
  el.setAttribute("aria-live", "polite");
  el.setAttribute("aria-label", t("chat.typingThinking"));

  const avatar = document.createElement("span");
  avatar.className = "typing-avatar";
  avatar.setAttribute("aria-hidden", "true");
  avatar.textContent = "✦";

  const dots = document.createElement("span");
  dots.className = "typing-dots";
  dots.setAttribute("aria-hidden", "true");
  for (let i = 0; i < 3; i += 1) {
    dots.appendChild(document.createElement("span"));
  }

  const label = document.createElement("span");
  label.className = "typing-label";
  label.textContent = t("chat.typingThinking");

  const elapsed = document.createElement("span");
  elapsed.className = "typing-elapsed";
  elapsed.setAttribute("aria-hidden", "true");

  el.append(avatar, dots, label, elapsed);
  $("messages").appendChild(el);
  $("messages").scrollTop = $("messages").scrollHeight;
  $("messages").setAttribute("aria-busy", "true");
  $("send").classList.add("is-loading");

  // Wall-clock time, not performance.now(): a reload restores the same turn
  // and its elapsed time from the stored start.
  const started = Number(startedAt) || Date.now();
  el.dataset.startedAt = String(started);
  const update = () => {
    const seconds = Math.max(0, Math.round((Date.now() - started) / 1000));
    const key =
      seconds >= 25
        ? "chat.typingStillWorking"
        : seconds >= 7
          ? "chat.typingWorking"
          : "chat.typingThinking";
    if (label.dataset.key !== key) {
      label.dataset.key = key;
      label.textContent = t(key);
      el.setAttribute("aria-label", t(key));
    }
    elapsed.textContent =
      seconds >= 2 ? t("chat.typingElapsed", { seconds }) : "";
  };
  update();
  typingTicker = setInterval(update, 1000);
  typingIndicator = el;
  return el;
}
function removeTypingIndicator() {
  if (typingTicker) {
    clearInterval(typingTicker);
    typingTicker = null;
  }
  if (typingIndicator) {
    typingIndicator.remove();
    typingIndicator = null;
  }
  $("messages").removeAttribute("aria-busy");
  $("send").classList.remove("is-loading");
}
function renderMessages(keepTyping = false) {
  // A live "AI is thinking" indicator must survive re-renders such as a
  // language switch, so keep the same node and its running elapsed timer
  // instead of tearing it down and rebuilding it.
  const indicator = keepTyping ? typingIndicator : null;
  if (indicator) {
    indicator.remove();
  } else {
    removeTypingIndicator();
  }
  const container = $("messages");
  container.innerHTML = "";
  lastRenderedModel = null;
  lastUserTurnAnchor = null;
  lastUserTurnHasDivider = false;
  lastUserTurnModel = null;
  syncEmptyChatLayout();
  const ctx = getContext();
  const restoreIndicator = () => {
    if (!indicator) return;
    const label = indicator.querySelector(".typing-label");
    const key = label?.dataset.key || "chat.typingThinking";
    if (label) label.textContent = t(key);
    indicator.setAttribute("aria-label", t(key));
    const elapsed = indicator.querySelector(".typing-elapsed");
    const startedAt = Number(indicator.dataset.startedAt || 0);
    if (elapsed && startedAt) {
      const seconds = Math.max(
        0,
        Math.round((Date.now() - startedAt) / 1000),
      );
      elapsed.textContent =
        seconds >= 2 ? t("chat.typingElapsed", { seconds }) : "";
    }
    container.appendChild(indicator);
    container.scrollTop = container.scrollHeight;
  };
  if (!getMessages().length) {
    restoreIndicator();
    return;
  }
  getMessages().forEach((message, index) => {
    if (
      ctx.compaction &&
      Number(ctx.compaction.through) === index
    ) {
      $("messages").appendChild(ctx.compactionCard(ctx.compaction));
    }
    addMessage(message.role, message.content, message, index);
  });
  if (
    ctx.compaction &&
    Number(ctx.compaction.through) >= getMessages().length
  ) {
    $("messages").appendChild(ctx.compactionCard(ctx.compaction));
  }
  restoreIndicator();
}
  return {
    renderMessages,
    addMessage,
    addTypingIndicator,
    removeTypingIndicator,
    syncEmptyChatLayout,
  };
}
