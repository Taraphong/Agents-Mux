// @ts-nocheck
// Message attachment, usage, approval and question rendering and actions.
import { attachmentKind, attachmentSize } from "./chat.js?v=1";
import {
  createMarkdownViewElement,
  isMarkdownAttachment,
  loadMarkdownDisplay,
} from "./markdown.js?v=1";

export function installMessageRendering(dependencies) {
  const {
    $,
    t,
    ICONS,
    showNotice,
    openImageEditor,
    getModelLabel,
    getConversationId,
    getChatSessionToken,
    getChatBusy,
    setPendingToolResult,
    setPendingQuestionAnswer,
    awaitingToolApproval,
    sendChatMessage,
    resizeInput,
    updateSendState,
    runNextQueuedTask,
  } = dependencies;
// The footer names the model that answered, so a fallback or a model switch is
// visible on the reply itself.
function formatUsage(durationMs, usage, model, steps) {
  const duration = Number.isFinite(Number(durationMs))
    ? t("usage.duration", {
        duration: (Number(durationMs) / 1000).toFixed(2),
      })
    : t("usage.unknownDuration");
  const tokens =
    usage?.total_tokens != null
      ? t("usage.tokens", {
          count: usage.total_tokens.toLocaleString(),
        })
      : t("usage.unknownTokens");
  const modelName = model ? modelDisplayName(model) : t("usage.unknownModel");
  const summary = t("usage.summary", { model: modelName, duration, tokens });
  // The tool time is part of the turn, so the footer says how much of it the
  // tools took instead of leaving the reader to guess.
  const toolMs = (Array.isArray(steps) ? steps : []).reduce(
    (total, step) => total + (Number(step.duration_ms) || 0),
    0,
  );
  if (toolMs <= 0) return summary;
  const toolDuration = t("usage.duration", {
    duration: (toolMs / 1000).toFixed(2),
  });
  return `${summary} · ${t("usage.toolsTime", { duration: toolDuration })}`;
}
// Approval tokens expire on the server's clock, so freshness is never measured
// against the browser clock. Every payload that carries an expiry also carries
// the server's own `server_time`; the client turns that pair into a local
// deadline once and compares against the deadline from then on.
function stampApprovalDeadline(meta, serverTimeSeconds) {
  if (!meta || typeof meta !== "object") return;
  const expiresAt = Number(meta.approval_expires_at || 0);
  const serverNow = Number(serverTimeSeconds || 0);
  if (!expiresAt || !serverNow) {
    delete meta.approval_deadline;
    return;
  }
  meta.approval_deadline =
    Date.now() + Math.max(0, (expiresAt - serverNow) * 1000);
}
function isApprovalExpired(meta) {
  const deadline = Number(meta?.approval_deadline || 0);
  return deadline > 0 && deadline <= Date.now();
}
function scheduleApprovalExpiry(meta, button) {
  const deadline = Number(meta?.approval_deadline || 0);
  const remaining = deadline - Date.now();
  if (!(remaining > 0)) return;
  // The chat can sit open past the deadline, so close the control then instead
  // of waiting for a click the server would reject.
  window.setTimeout(() => {
    // Skip when the approval was consumed or the button was replaced before
    // the timer fired.
    if (!meta.approval_id || !button.isConnected || button.messageMeta !== meta) {
      return;
    }
    button.disabled = true;
    button.textContent = t("tool.expired");
    // The conversation is idle again once the approval can no longer be
    // answered, so a waiting queued task may start now.
    updateSendState();
    runNextQueuedTask();
  }, remaining);
}
function renderedApprovalButton(meta) {
  const id = meta?.message_id;
  if (!id) return null;
  return (
    Array.from(document.querySelectorAll("#messages .tool-approval")).find(
      (candidate) => candidate.dataset.messageId === id,
    ) || null
  );
}
function clearApprovalState(meta, conversationIdForSave = null) {
  if (!meta) return;
  const messageId = meta.message_id;
  const hadApproval = Boolean(meta.approval_id || meta.tool_request);
  delete meta.approval_running;
  meta.approval_id = "";
  meta.tool_request = null;
  delete meta.approval_expires_at;
  delete meta.approval_deadline;
  if (hadApproval && conversationIdForSave && messageId) {
    clearStoredApproval(conversationIdForSave, messageId);
  }
}
async function clearStoredApproval(id, messageId) {
  try {
    await fetch(`/api/history/${encodeURIComponent(id)}/approvals/clear`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message_id: messageId }),
    });
  } catch (error) {
    // Best effort: the token is single-use on the server anyway, so a failed
    // cleanup only leaves a button that answers 403.
  }
}
function modelDisplayName(id) {
  return getModelLabel(id);
}
function addModelDivider(model, beforeNode = null) {
  const list = $("messages");
  const divider = document.createElement("div");
  divider.className = "session-divider model-divider";
  divider.dataset.model = model;
  const span = document.createElement("span");
  span.textContent = t("chat.modelChanged", {
    model: modelDisplayName(model),
  });
  divider.appendChild(span);
  if (beforeNode && beforeNode.parentNode === list) {
    list.insertBefore(divider, beforeNode);
  } else {
    list.appendChild(divider);
  }
}
function refreshModelDividers() {
  // The model list can arrive after the conversation is drawn (a reload, or a
  // slow provider): relabel the dividers instead of re-rendering the chat.
  document
    .querySelectorAll("#messages .model-divider[data-model]")
    .forEach((divider) => {
      const span = divider.querySelector("span");
      if (!span) return;
      span.textContent = t("chat.modelChanged", {
        model: modelDisplayName(divider.dataset.model),
      });
    });
}
function attachmentKindLabel(kind) {
  return t(`attachment.kind${kind.charAt(0).toUpperCase()}${kind.slice(1)}`);
}
function formatAttachmentSize(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return "";
  if (bytes < 1024) return t("attachment.bytes", { size: Math.round(bytes) });
  if (bytes < 1024 * 1024)
    return t("attachment.kb", {
      size: (bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0),
    });
  return t("attachment.mb", { size: (bytes / (1024 * 1024)).toFixed(1) });
}
function attachmentMetaParts(attachment, name, sizeBytes) {
  const badge = document.createElement("span");
  badge.className = "message-attachment-badge";
  badge.textContent = attachmentKindLabel(attachmentKind(attachment));
  const label = document.createElement("span");
  label.className = "message-attachment-name";
  label.textContent = name;
  const parts = [badge, label];
  const size = formatAttachmentSize(sizeBytes);
  if (size) {
    const sizeEl = document.createElement("span");
    sizeEl.className = "message-attachment-size";
    sizeEl.textContent = size;
    parts.push(sizeEl);
  }
  return parts;
}
function openAttachmentPreview(src, name, onEdit = null) {
  const opener = document.activeElement;
  const viewer = document.createElement("div");
  viewer.className = "attachment-viewer";
  viewer.setAttribute("role", "dialog");
  viewer.setAttribute("aria-modal", "true");
  viewer.setAttribute("aria-label", name);
  const image = document.createElement("img");
  image.src = src;
  image.alt = name;
  const actions = document.createElement("div");
  actions.className = "attachment-viewer-actions";
  const edit = document.createElement("button");
  edit.type = "button";
  edit.className = "attachment-viewer-edit";
  edit.setAttribute("aria-label", t("imageEdit.editSent"));
  edit.title = t("imageEdit.editSent");
  edit.innerHTML = `${ICONS.edit}<span></span>`;
  edit.querySelector("span").textContent = t("imageEdit.editSent");
  const close = document.createElement("button");
  close.type = "button";
  close.className = "attachment-viewer-close";
  close.textContent = "×";
  close.setAttribute("aria-label", t("common.close"));
  close.title = t("common.close");
  const controls = onEdit ? [edit, close] : [close];
  const dismiss = () => {
    viewer.remove();
    document.removeEventListener("keydown", onKey);
    if (opener?.focus) opener.focus();
  };
  const onKey = (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      dismiss();
    }
    if (event.key === "Tab") {
      // Keep Tab navigation inside the viewer's own buttons.
      event.preventDefault();
      const index = controls.indexOf(document.activeElement);
      const next = event.shiftKey
        ? index <= 0
          ? controls.length - 1
          : index - 1
        : (index + 1) % controls.length;
      controls[next].focus();
    }
  };
  const startEdit = () => {
    if (!onEdit) return;
    dismiss();
    onEdit();
  };
  edit.addEventListener("click", startEdit);
  close.addEventListener("click", dismiss);
  viewer.addEventListener("click", (event) => {
    if (event.target === viewer) dismiss();
  });
  document.addEventListener("keydown", onKey);
  if (onEdit) actions.appendChild(edit);
  actions.appendChild(close);
  viewer.append(image, actions);
  document.body.appendChild(viewer);
  close.focus();
}
function attachmentFallbackCard(attachment, name, sizeBytes) {
  // A format the browser cannot decode (HEIC is the common one) still needs a
  // readable card: type badge, file name and size instead of a broken image.
  const card = document.createElement("div");
  card.className = "message-attachment-card message-attachment-file";
  const head = document.createElement("div");
  head.className = "message-attachment-head";
  head.append(...attachmentMetaParts(attachment, name, sizeBytes));
  card.appendChild(head);
  return card;
}
function renderMessageAttachment(attachment) {
  const kind = attachmentKind(attachment);
  const name = String(attachment.name || t("attachment.kindFile"));
  const sizeBytes = attachmentSize(attachment);
  const mime = String(attachment.mime_type || "");
  const dataUrl = attachment.data
    ? `data:${mime};base64,${attachment.data}`
    : "";
  if (kind === "image") {
    // The picture is the message, so it carries no file name or size line.
    // Keep the original image for the sent message. The thumbnail is only for
    // the composer chip and for saved records where the original bytes are no
    // longer available in the browser.
    const preview = dataUrl || attachment.thumbnail;
    if (!preview) return attachmentFallbackCard(attachment, name, sizeBytes);
    const figure = document.createElement("figure");
    figure.className = "message-attachment-card message-attachment-image";
    const image = document.createElement("img");
    image.src = preview;
    image.alt = name;
    image.loading = "lazy";
    image.addEventListener("error", () => {
      // The browser cannot render this format, so fall back to a file card
      // with the name visible in both the composer and the sent message. It
      // keeps the picture's own block above the text bubble.
      const card = attachmentFallbackCard(attachment, name, sizeBytes);
      card.classList.add("message-attachment-standalone");
      figure.replaceWith(card);
    });
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("aria-label", name);
    const canEdit =
      Boolean(dataUrl) && typeof openImageEditor === "function";
    button.addEventListener("click", () =>
      openAttachmentPreview(
        dataUrl || preview,
        name,
        canEdit ? () => void openImageEditor(attachment, "composer") : null,
      ),
    );
    button.appendChild(image);
    figure.appendChild(button);
    return figure;
  }
  if (kind === "audio" || kind === "video") {
    const card = document.createElement("div");
    card.className = "message-attachment-card message-attachment-file";
    const head = document.createElement("div");
    head.className = "message-attachment-head";
    head.append(...attachmentMetaParts(attachment, name, sizeBytes));
    card.appendChild(head);
    if (dataUrl) {
      const media = document.createElement(kind);
      media.controls = true;
      media.preload = "metadata";
      media.src = dataUrl;
      if (kind === "video") media.playsInline = true;
      card.appendChild(media);
    }
    return card;
  }
  if (kind === "code" || kind === "text") {
    const details = document.createElement("details");
    details.className = "message-attachment-card message-attachment-file";
    const summary = document.createElement("summary");
    summary.append(...attachmentMetaParts(attachment, name, sizeBytes));
    const content = String(attachment.content ?? "");
    const lines = content ? content.split(/\r?\n/).length : 0;
    if (lines) {
      const linesEl = document.createElement("span");
      linesEl.className = "message-attachment-lines";
      linesEl.textContent = t("attachment.lines", { count: lines });
      summary.appendChild(linesEl);
    }
    details.appendChild(summary);
    if (content) {
      const limit = 8000;
      const preview = content.length > limit ? content.slice(0, limit) : content;
      if (isMarkdownAttachment(attachment)) {
        const view = createMarkdownViewElement({
          text: preview,
          view: loadMarkdownDisplay(),
          t,
          className: "message-attachment-markdown",
        });
        details.appendChild(view);
      } else {
        const code = document.createElement("pre");
        code.className = "message-attachment-code";
        code.textContent = preview;
        details.appendChild(code);
      }
      if (content.length > limit) {
        const note = document.createElement("span");
        note.className = "message-attachment-note";
        note.textContent = attachment.truncated
          ? t("attachment.truncatedNote", {
              shown: attachment.shown_chars,
              total: attachment.total_chars,
            })
          : t("attachment.previewTruncated");
        details.appendChild(note);
      }
    }
    return details;
  }
  const card = document.createElement("div");
  card.className = "message-attachment-card message-attachment-file";
  const head = document.createElement("div");
  head.className = "message-attachment-head";
  head.append(...attachmentMetaParts(attachment, name, sizeBytes));
  card.appendChild(head);
  if (attachment.metadata_only) {
    const note = document.createElement("span");
    note.className = "message-attachment-note";
    note.textContent = t("attachment.metadataOnly");
    card.appendChild(note);
  }
  return card;
}
async function approveToolRequest(event) {
  const button = event.currentTarget;
  const meta = button.messageMeta;
  const targetConversationId = getConversationId();
  if (isApprovalExpired(meta)) {
    // The deadline passed while the chat stayed open: never send a request the
    // server is going to reject.
    button.disabled = true;
    button.textContent = t("tool.expired");
    clearApprovalState(meta, targetConversationId);
    return;
  }
  button.disabled = true;
  button.textContent = t("tool.working");
  // Keep the in-flight state on the message: a language switch or a history
  // refresh rebuilds the button, and it must not come back enabled with a
  // token this request is already spending.
  if (meta) meta.approval_running = true;
  // The result belongs to the chat that was open when the tool finished, so
  // hold the session and conversation until then.
  const sessionToken = getChatSessionToken();
  try {
    const request = button.toolRequest;
    const response = await fetch("/api/tools/execute", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: request.name,
        arguments: request.arguments,
        approval_id: button.approvalId,
        conversation_id: targetConversationId,
      }),
    });
    const data = await response.json();
    if (!response.ok || !data.ok) {
      // The server reports the real failure in detail; the generic error text
      // alone never says why (a wrong job id, a rejected command).
      const error = new Error(data.detail || data.error || t("tool.error"));
      // 403 is a rejected or already used token. A 400 is fatal too when the
      // server reports that the token was consumed before the tool failed.
      error.consumed = Boolean(data.approval_consumed);
      error.fatal = response.status === 403 || error.consumed;
      throw error;
    }
    if (meta) delete meta.approval_running;
    // The token is single-use; drop it from the message and from the saved
    // record so a re-render or a reopened conversation cannot offer it again.
    clearApprovalState(meta, targetConversationId);
    const liveButton = renderedApprovalButton(meta) || button;
    liveButton.textContent = t("tool.done");
    liveButton.disabled = true;
    if (
      sessionToken !== getChatSessionToken() ||
      getConversationId() !== targetConversationId
    ) {
      // Another chat was opened while the tool ran: leave its composer alone.
      return;
    }
    const resultText =
      `${t("tool.resultPrefix")}\n${JSON.stringify(data.result, null, 2)}`;
    if (getChatBusy()) {
      // Another turn is still running: keep the result in the composer so it is
      // not lost, and remember that the next send carries it.
      $("input").value = resultText;
      resizeInput();
      updateSendState();
      setPendingToolResult({ name: request.name });
      return;
    }
    // Send the output directly instead of parking the raw JSON in the composer:
    // the turn becomes a compact tool card, and the server continues the task
    // from it instead of starting a new conversation.
    setPendingToolResult({ name: request.name });
    await sendChatMessage(resultText);
  } catch (error) {
    if (meta) delete meta.approval_running;
    button.disabled = Boolean(error.fatal);
    // A consumed approval whose tool then failed carries the real tool error;
    // show it and ask for a new approval instead of the expired label.
    button.textContent = error.consumed
      ? t("tool.failedAfterApproval", { message: error.message })
      : error.fatal
        ? t("tool.expired")
        : t("tool.retry", { message: error.message });
    if (error.fatal) clearApprovalState(meta, targetConversationId);
  }
}
function renderQuestionCard(meta) {
  const card = document.createElement("div");
  card.className = "question-card";
  (meta.question_request.options || []).forEach((option) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "question-option";
    button.textContent = option;
    button.addEventListener("click", () => answerQuestion(meta, card, String(option)));
    card.appendChild(button);
  });
  // The composer still works, so a choice the AI did not think of stays open.
  const hint = document.createElement("small");
  hint.className = "question-hint";
  hint.textContent = t("tool.questionHint");
  card.appendChild(hint);
  return card;
}
async function answerQuestion(meta, card, answer) {
  if (awaitingToolApproval()) {
    // The earlier approval must be answered before the answer starts a turn.
    showNotice(t("queue.approvalPending"), true);
    return;
  }
  // The answer bubble shows the pick, so the card goes as soon as one is made.
  card.remove();
  // A question is answered once: drop it from the message and the saved copy so
  // a reload or reopening the conversation cannot offer it again.
  meta.question_request = null;
  const sourceConversation = getConversationId();
  if (meta.message_id && sourceConversation) {
    await clearStoredApproval(sourceConversation, meta.message_id);
  }
  if (getChatBusy()) {
    // Another turn is still running: keep the answer in the composer so it is
    // not lost, and remember that the next send carries it.
    $("input").value = answer;
    resizeInput();
    updateSendState();
    setPendingQuestionAnswer(true);
    return;
  }
  // Another conversation was opened while the saved copy was cleared.
  if (sourceConversation !== getConversationId()) return;
  setPendingQuestionAnswer(true);
  await sendChatMessage(answer);
}
  return {
    formatUsage,
    stampApprovalDeadline,
    isApprovalExpired,
    scheduleApprovalExpiry,
    renderedApprovalButton,
    clearApprovalState,
    clearStoredApproval,
    modelDisplayName,
    addModelDivider,
    refreshModelDividers,
    attachmentKindLabel,
    formatAttachmentSize,
    attachmentMetaParts,
    openAttachmentPreview,
    attachmentFallbackCard,
    renderMessageAttachment,
    approveToolRequest,
    renderQuestionCard,
    answerQuestion,
  };
}
