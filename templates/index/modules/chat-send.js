// @ts-nocheck
// Chat turn execution: send, resume after reload, stop and stream helpers.
import { WORK_OFFER_SECONDS } from "./work-offer.js?v=1";
import { resumeCandidate } from "./active-turn.js?v=1";
import { historyMessagePayload, isSavedAnswer } from "./history.js?v=4";
import { stepsFromPayload, stepsFromProgress } from "./agent-steps.js?v=1";

export function installChatSend(dependencies) {
  const {
    $,
    t,
    showNotice,
    messages,
    getPendingToolResult,
    setPendingToolResult,
    getPendingQuestionAnswer,
    setPendingQuestionAnswer,
    getPendingAttachment,
    setPendingAttachment,
    getPendingSkill,
    setPendingSkill,
    getChatSessionToken,
    getChatBusy,
    setChatBusy,
    getChatBusyOwner,
    setChatBusyOwner,
    nextSendSequence,
    getConversationId,
    getConversationGeneration,
    setConversationGeneration,
    setPersistedMessageCount,
    isTemporaryChat,
    isPageUnloading,
    getFailedSend,
    setFailedSend,
    isWorkMode,
    getCurrentLanguage,
    newMessageId,
    stampApprovalDeadline,
    saveConversation,
    appendAssistantToHistory,
    queuePendingAppend,
    attachmentProviderUnsupported,
    context,
    promptHistory,
    renderMessages,
    addMessage,
    addTypingIndicator,
    removeTypingIndicator,
    clearAttachment,
    updateAttachmentChip,
    resizeInput,
    updateSendState,
    updateSkillChip,
    setChatModelFallback,
    rememberRunningTurn,
    forgetRunningTurn,
    savedActiveTurns,
    refreshConnectionState,
    loadHistoryList,
    agentProgress,
    restoreFailedQueuedTask,
    rollbackQueuedAttempt,
    restoreQueuedFailureAfterSwitch,
    resumeQueueAfterTurn,
  } = dependencies;
// The running turn: the id the server cancels and the request to drop, so Stop
// takes effect at once instead of waiting for the server's next checkpoint.
let activeTurn = null;
// The turn the user asked to stop; a 409 for this turn draws the divider.
let userStopTurnId = null;
// A divider in the transcript records a user-initiated stop. It is stored with
// the conversation as a "divider" message (content names the kind) so the
// transcript reads the same after a reload.
const USER_STOP_DIVIDER = "user_stop";

async function readAgentEventStream(response, onEvent) {
  // Minimal SSE reader: events carry one JSON payload each, and the final event
  // repeats the payload a non-streaming response would return.
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let final = null;
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const chunk = buffer.slice(0, boundary).replace(/\r/g, "");
      buffer = buffer.slice(boundary + 2);
      let name = "message";
      let data = "";
      chunk.split("\n").forEach((line) => {
        if (line.startsWith("event:")) name = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trimStart();
      });
      if (data) {
        let parsed = null;
        try {
          parsed = JSON.parse(data);
        } catch (error) {
          parsed = null;
        }
        if (parsed) {
          if (name === "final") final = parsed;
          else onEvent?.(name, parsed);
        }
      }
      boundary = buffer.indexOf("\n\n");
    }
  }
  return final;
}

async function requestAgentTurn(url, payload, onEvent, signal) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...payload, stream: true }),
    signal,
  });
  const contentType = response.headers.get("content-type") || "";
  if (response.body && contentType.includes("text/event-stream")) {
    const final = await readAgentEventStream(response, onEvent);
    if (final) return { status: final.status, data: final.payload };
    return { status: response.status, data: { error: t("chat.error") } };
  }
  const data = await response.json();
  return { status: response.status, data };
}

// The metadata a finished turn carries into the transcript. Both a live reply
// and one collected after a reload build the message the same way, so whichever
// page saves it writes the same record.
function assistantMessageFrom(data) {
  const assistantMessage = {
    role: "assistant",
    content: data.answer,
    message_id: newMessageId(),
    duration_ms: data.duration_ms,
    usage: data.usage,
    reasoning: data.reasoning,
    model: data.model,
    work_offer: Boolean(data.work_offer),
    work_offer_until: data.work_offer
      ? Date.now() + WORK_OFFER_SECONDS * 1000
      : 0,
    tool_request: data.tool_request,
    // The card shows this masked copy; the raw request above is what the
    // approve button sends back to run the tool.
    tool_request_display: data.tool_request_display,
    question_request: data.question_request,
    approval_id: data.approval_id,
    approval_expires_at: data.approval_expires_at,
    fallback_used: data.fallback_used,
  };
  stampApprovalDeadline(assistantMessage, data.server_time);
  return assistantMessage;
}

function cancelActiveTurn() {
  if (!activeTurn) return;
  const turn = activeTurn;
  // Remember which turn the user stopped so it becomes a chat divider instead
  // of a generic error bubble.
  userStopTurnId = turn.id;
  // Tell the server first: that flag kills a running command, stops the next
  // tool round and closes a provider request still waiting for the model. It
  // is not awaited, so the stop is instant on screen.
  fetch("/api/agent/cancel", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ turn_id: turn.id, lang: getCurrentLanguage() }),
  }).catch(() => {
    // The abort below ends the request, which cancels the turn as well.
  });
  // Drop the request instead of waiting for the reply: the page stops showing
  // work (and frees the composer) the moment the user asks. This covers a
  // normal chat turn as well as an agent one.
  turn.abort.abort();
}

function resetActiveTurn() {
  activeTurn = null;
  userStopTurnId = null;
}

function userStopDivider() {
  const divider = document.createElement("div");
  divider.className = "session-divider user-stop-divider";
  const span = document.createElement("span");
  span.textContent = t("chat.stoppedByUser");
  divider.appendChild(span);
  return divider;
}

function addUserStopDivider() {
  $("messages").appendChild(userStopDivider());
  $("messages").scrollTop = $("messages").scrollHeight;
}

async function sendChatMessage(
  content,
  requestedSkills = null,
  historyEntry = null,
  { hidden = false, queued = false, attachment = null, queuedTask = null } = {},
) {
  const toolResult = getPendingToolResult();
  setPendingToolResult(null);
  const questionAnswer = getPendingQuestionAnswer();
  setPendingQuestionAnswer(false);
  // A queued task brings its own attachment and skills, so the composer state
  // (a draft the user is typing while the queue runs) stays untouched.
  const turnAttachment = queued ? attachment : getPendingAttachment();
  const blockedAttachment = attachmentProviderUnsupported(turnAttachment);
  if (blockedAttachment) {
    showNotice(
      t("attachment.providerUnsupported", {
        name: blockedAttachment.name,
        mime: blockedAttachment.mime_type,
      }),
      true,
    );
    if (queued && queuedTask) restoreFailedQueuedTask(queuedTask);
    return;
  }
  // Freeze the model chosen for this turn so the divider shown above the
  // prompt always names the model the request is actually sent to.
  const selectedModel = String($("chat-model-select").value || "");
  const sessionToken = getChatSessionToken();
  userStopTurnId = null;
  // A new turn starts from the configured model; the previous answer's fallback
  // label no longer describes what will answer.
  setChatModelFallback("");
  // A previous send recorded its message but could not persist it. Retry that
  // save first, reusing the recorded message_id, so this submission does not add
  // a duplicate of it.
  const failedSend = getFailedSend();
  if (failedSend && failedSend.sessionToken === sessionToken) {
    // Hold the composer while the retry save is in flight so a second submit
    // cannot start from the same unsaved message.
    setChatBusy(true);
    updateSendState();
    const retried = await saveConversation(sessionToken);
    if (sessionToken !== getChatSessionToken()) {
      // invalidateChatSession() already reset the busy state for the new
      // session; leave it (and the Send button) to the newer send.
      return;
    }
    setChatBusy(false);
    if (retried) {
      // Clear the flag only once the message is really persisted.
      setFailedSend(null);
      const staleWarning = document.querySelector(
        "#messages .message.assistant:last-child",
      );
      if (staleWarning?.textContent.includes(t("chat.saveWarning"))) {
        staleWarning.remove();
      }
    }
  }
  const userMessage = {
    role: "user",
    content: content || t("chat.defaultAttachmentPrompt"),
    message_id: newMessageId(),
  };
  // Kept on the prompt so a reload can place the model-switch divider above it
  // without waiting for the reply.
  if (selectedModel) userMessage.model = selectedModel;
  if (turnAttachment) userMessage.attachment = turnAttachment;
  const currentPendingSkill = queued ? null : getPendingSkill();
  const appliedSkill =
    requestedSkills?.[requestedSkills.length - 1] ?? currentPendingSkill;
  const skills = requestedSkills?.length
    ? requestedSkills
    : !queued && currentPendingSkill
      ? [currentPendingSkill]
      : null;
  if (appliedSkill) userMessage.skill = appliedSkill;
  if (toolResult) {
    userMessage.tool_result = true;
    userMessage.tool_name = toolResult.name || "";
  }
  if (questionAnswer) userMessage.question_answer = true;
  if (hidden) userMessage.hidden = true;
  // Clear the composer as soon as the submission is accepted so a slow
  // history save cannot make the already-sent prompt look unsent. Keep a
  // snapshot for the save-failure path, where the user still needs a way to
  // retry the prompt.
  const submittedComposerText = $("input").value;
  const submittedComposerAttachment = getPendingAttachment();
  if (!queued) {
    $("input").value = "";
    clearAttachment();
    resizeInput();
    updateSendState();
  }
  const messageStart = messages.length;
  // Keep what this attempt adds so a failure can undo it even after another
  // conversation is opened while the request or its rollback is in flight.
  const queuedAttempt =
    queued && queuedTask
      ? {
          prefix: messages.slice(0, messageStart),
          compaction: context.compaction,
          compactionCount: context.compactionCount,
          messageId: userMessage.message_id,
          conversationId: null,
        }
      : null;
  messages.push(userMessage);
  addMessage("user", userMessage.content, userMessage, messages.length - 1);
  addTypingIndicator();
  const turnStartedAt = Date.now();
  const busyOwner = nextSendSequence();
  setChatBusyOwner(busyOwner);
  setChatBusy(true);
  // The same button is the Stop control now, so it stays enabled and switches
  // its icon/label until the turn ends.
  updateSendState();
  let targetConversationId = null;
  // Generation of the record these messages belong to, captured before
  // the session can change.
  let targetGeneration = null;
  // The agent card is removed in the finally block when a request throws
  // before the turn can finish normally.
  let agentProgressCard = null;
  // Kept outside the try so the catch knows which turn was stopped.
  let runningTurnId = null;
  // A turn whose answer reached this page is settled: the stored marker can go.
  // A request that failed before any answer keeps the marker so a reload can
  // collect the result the server may still be producing.
  let turnSettled = false;
  // Set when a queued task fails, so finally puts it back in the queue.
  let queuedFailed = false;
  try {
    const savedConversation = await saveConversation(sessionToken);
    if (sessionToken !== getChatSessionToken()) return;
    if (!savedConversation) {
      if (queued && queuedTask) {
        // Nothing reached the server: take the user message back off the
        // transcript and let the failed queue row handle the retry.
        messages.splice(messageStart);
        removeTypingIndicator();
        renderMessages();
        queuedFailed = true;
        return;
      }
      // Initial save failed: keep the user message in messages but
      // do NOT send the AI request. Record the failure so a retry
      // can reuse the exact same message (same message_id).
      setFailedSend({ message: userMessage, skills, sessionToken });
      if (
        !queued &&
        !$("input").value.trim() &&
        !getPendingAttachment()
      ) {
        $("input").value = submittedComposerText;
        if (submittedComposerAttachment) {
          setPendingAttachment(submittedComposerAttachment);
          updateAttachmentChip();
        }
        resizeInput();
        updateSendState();
      }
      addMessage(
        "assistant",
        t("chat.errorPrefix", { message: t("chat.saveWarning") }),
      );
      return;
    }
    targetConversationId = savedConversation.id;
    targetGeneration =
      savedConversation.generation || getConversationGeneration() || null;
    if (queuedAttempt) queuedAttempt.conversationId = targetConversationId;
    // Recorded only once the turn is saved, so a failed send is not recalled.
    // An automatic turn is not a prompt the user chose, so it stays out of the
    // recall list.
    if (!hidden) promptHistory.remember(historyEntry ?? content);
    // The turn exists before the context work, so Stop reaches the compaction
    // too: it summarises the whole older transcript, the largest request of a
    // send, and a dead Stop button used to leave it running to completion.
    const turnId = newMessageId();
    runningTurnId = turnId;
    const turn = { id: turnId, abort: new AbortController() };
    activeTurn = turn;
    // Measure the turn that was just added, then compress the older part of
    // the conversation when the active context is about to overflow.
    await context.refresh();
    if (sessionToken !== getChatSessionToken()) return;
    await context.maybeAutoCompact({ turnId, signal: turn.abort.signal });
    if (sessionToken !== getChatSessionToken()) return;
    const payload = {
      messages: context.activeMessages(),
      thinking_level: $("chat-thinking-level").value,
      command_mode: $("chat-command-mode").value,
      model: selectedModel,
      lang: getCurrentLanguage(),
    };
    if (skills?.length) payload.skills = skills;
    // The chosen mode decides whether this turn runs the agent loop.
    const agentMode = isWorkMode();
    payload.turn_id = turnId;
    payload.agent_mode = agentMode;
    // A temporary chat hides the handoff, so the server must not offer it.
    payload.temporary = !agentMode && isTemporaryChat();
    // Both modes stream, so the server can keep the turn running and a reload
    // can replay its events; the conversation id lets the restored page find
    // the turn it owns.
    payload.conversation_id = targetConversationId;
    rememberRunningTurn({
      turn_id: turnId,
      conversation_id: targetConversationId,
      kind: agentMode ? "agent" : "chat",
      started_at: turnStartedAt,
    });
    let data;
    let responseStatus;
    if (agentMode) agentProgressCard = agentProgress.createCard(turnStartedAt);
    const result = await requestAgentTurn(
      "/api/chat",
      payload,
      (name, event) => {
        if (!agentMode || !agentProgressCard) return;
        if (name === "tool_start")
          agentProgress.toolStart(agentProgressCard, event);
        else if (name === "tool_result")
          agentProgress.toolResult(agentProgressCard, event);
        else if (name === "thinking")
          agentProgress.thinking(agentProgressCard, event);
      },
      turn.abort.signal,
    );
    turnSettled = true;
    responseStatus = result.status;
    data = result.data;
    if (agentProgressCard)
      agentProgress.finish(agentProgressCard, responseStatus);
    if (responseStatus < 200 || responseStatus >= 300)
      throw new Error(data.error || t("chat.error"));
    const assistantMessage = assistantMessageFrom(data);
    // Keep the tool rows that the card showed: they belong to this answer. The
    // server's copy covers a turn whose events this page never read.
    const turnSteps =
      stepsFromPayload(data.steps) || stepsFromProgress(agentProgressCard);
    if (turnSteps) assistantMessage.steps = turnSteps;
    if (sessionToken !== getChatSessionToken()) {
      // The page may have attached to this same turn again, such as when the
      // user opened the conversation after starting a new chat. That copy
      // already showed and saved the answer, so this request must not write it
      // a second time. Its marker is gone by then, and a marker still present
      // means nothing collected this turn yet: the answer is new even when an
      // earlier reply said the same words.
      if (
        !savedActiveTurns().some((item) => item.turn_id === turnId) &&
        targetConversationId &&
        getConversationId() === targetConversationId &&
        isSavedAnswer(messages, data.answer)
      ) {
        return;
      }
      if (targetConversationId && getConversationId() === targetConversationId) {
        messages.push(assistantMessage);
        removeTypingIndicator();
        addMessage(
          "assistant",
          data.answer,
          assistantMessage,
          messages.length - 1,
        );
      }
      await appendAssistantToHistory(
        targetConversationId,
        assistantMessage,
        targetGeneration,
      );
      return;
    }
    messages.push(assistantMessage);
    removeTypingIndicator();
    addMessage("assistant", data.answer, assistantMessage, messages.length - 1);
    // Show the model that really answered when the primary one was retried on
    // the configured fallback.
    setChatModelFallback(data.fallback_used || "");
    const saved = await saveConversation(sessionToken);
    if (!saved) {
      queuePendingAppend(
        targetConversationId,
        [assistantMessage],
        targetGeneration,
      );
      showNotice(t("chat.saveWarning"), true);
    }
  } catch (e) {
    // A reload aborts the request but the turn keeps running on the server.
    // Leave its marker in place so the reloaded page collects the real answer.
    if (isPageUnloading()) return;
    // The user pressed Stop and the server confirmed the cancellation: show a
    // divider instead of an error bubble (the turn did what was asked).
    if (userStopTurnId && userStopTurnId === runningTurnId) {
      userStopTurnId = null;
      turnSettled = true;
      addUserStopDivider();
      messages.push({
        role: "divider",
        content: USER_STOP_DIVIDER,
        message_id: newMessageId(),
      });
      // A stopped first turn is still a conversation: save it (and create the
      // record when it does not exist yet) with the question as its title, so
      // no model call is spent naming a turn that never answered.
      const saved = await saveConversation(sessionToken, { skipTitle: true });
      if (!saved) {
        if (targetConversationId) {
          queuePendingAppend(
            targetConversationId,
            [messages[messages.length - 1]],
            targetGeneration,
          );
        }
        showNotice(t("chat.saveWarning"), true);
      }
      return;
    }
    // Unexpected error after a successful save – just render the error. An
    // earlier unsaved message is retried before the next submission instead.
    const errorMessage = {
      role: "assistant",
      content: t("chat.errorPrefix", { message: e.message }),
      message_id: newMessageId(),
    };
    if (sessionToken !== getChatSessionToken()) {
      if (queued && queuedTask) {
        // The user opened another conversation while this queued task ran:
        // undo the old record and keep the failed task in its saved queue.
        const rolledBack = await rollbackQueuedAttempt(queuedAttempt);
        restoreQueuedFailureAfterSwitch(
          targetConversationId,
          queuedTask,
          queuedAttempt?.messageId,
        );
        if (!rolledBack) showNotice(t("queue.rollbackFailed"));
        return;
      }
      if (
        targetConversationId &&
        getConversationId() === targetConversationId
      ) {
        messages.push(errorMessage);
        addMessage(
          "assistant",
          errorMessage.content,
          null,
          messages.length - 1,
        );
      }
      if (targetConversationId) {
        await appendAssistantToHistory(
          targetConversationId,
          errorMessage,
          targetGeneration,
        );
      }
      return;
    }
    if (queued && queuedTask) {
      queuedFailed = true;
      // Remove the failed attempt from the transcript and the saved history so
      // Retry starts clean instead of adding a second copy of the prompt.
      const rolledBack = await rollbackQueuedAttempt(queuedAttempt);
      const prefix = queuedAttempt?.prefix ?? messages.slice(0, messageStart);
      if (
        sessionToken === getChatSessionToken() &&
        targetConversationId === getConversationId()
      ) {
        messages.splice(0, messages.length, ...prefix);
        if (queuedAttempt) {
          context.compaction = queuedAttempt.compaction;
          context.compactionCount = queuedAttempt.compactionCount;
        }
        if (targetConversationId)
          setPersistedMessageCount(prefix.length);
        removeTypingIndicator();
        renderMessages();
        context.refresh();
        const errorText = t("chat.errorPrefix", { message: e.message });
        showNotice(
          rolledBack
            ? errorText
            : `${errorText} ${t("queue.rollbackFailed")}`,
          true,
        );
      } else {
        queuedFailed = false;
        restoreQueuedFailureAfterSwitch(
          targetConversationId,
          queuedTask,
          queuedAttempt?.messageId,
        );
        if (!rolledBack) showNotice(t("queue.rollbackFailed"));
      }
      return;
    }
    messages.push(errorMessage);
    addMessage("assistant", errorMessage.content, null, messages.length - 1);
    const saved = targetConversationId
      ? await saveConversation(sessionToken)
      : null;
    if (!saved && targetConversationId) {
      queuePendingAppend(
        targetConversationId,
        [errorMessage],
        targetGeneration,
      );
      showNotice(t("chat.saveWarning"), true);
    }
    await refreshConnectionState();
  } finally {
    if (turnSettled) forgetRunningTurn(runningTurnId);
    agentProgress.discard(agentProgressCard);
    if (getChatBusyOwner() === busyOwner) {
      // Only the turn that owns the composer may release it, whichever session
      // it ran in; a newer send keeps its own busy state.
      removeTypingIndicator();
      activeTurn = null;
      setChatBusy(false);
      setChatBusyOwner(0);
      if (!queued) {
        setPendingSkill(null);
        updateSkillChip();
      }
      updateSendState();
      $("input").focus();
      // The answer changed the conversation size, so the meter follows it.
      context.refresh();
      if (
        queuedFailed &&
        queuedTask &&
        !(userStopTurnId && userStopTurnId === runningTurnId)
      ) {
        restoreFailedQueuedTask(queuedTask);
      } else {
        resumeQueueAfterTurn(getConversationId());
      }
    }
  }
}

// A page that reloads while a turn runs attaches to the same turn instead of
// starting over: the indicator stays (with the elapsed time from the original
// send) and the answer is saved when the server finishes.
async function resumeActiveTurn() {
  if (getChatBusy()) return;
  const entry = resumeCandidate(savedActiveTurns(), getConversationId());
  if (!entry) return;
  const sessionToken = getChatSessionToken();
  const targetConversationId = getConversationId();
  const targetGeneration = getConversationGeneration();
  const busyOwner = nextSendSequence();
  setChatBusyOwner(busyOwner);
  setChatBusy(true);
  const turn = { id: entry.turn_id, abort: new AbortController() };
  activeTurn = turn;
  addTypingIndicator(entry.started_at);
  updateSendState();
  const agentMode = entry.kind === "agent";
  let agentProgressCard = agentMode
    ? agentProgress.createCard(entry.started_at)
    : null;
  let settled = false;
  try {
    const turnUrl = `/api/chat/turn/${encodeURIComponent(entry.turn_id)}`;
    const openTurn = () =>
      fetch(turnUrl, {
        headers: { Accept: "text/event-stream" },
        signal: turn.abort.signal,
      });
    let response = await openTurn();
    if (response.status === 404) {
      // A reload can beat the request that registers the turn by a moment.
      // Retry once before deciding the server never had it.
      await new Promise((resolve) => setTimeout(resolve, 800));
      if (isPageUnloading()) return;
      response = await openTurn();
    }
    if (response.status === 404) {
      // The server no longer holds the turn (a restart, or it aged out):
      // nothing left to collect.
      settled = true;
      return;
    }
    const contentType = response.headers.get("content-type") || "";
    if (!contentType.includes("text/event-stream")) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.error || t("chat.error"));
    }
    const final = await readAgentEventStream(response, (name, event) => {
      if (!agentMode || !agentProgressCard) return;
      if (name === "tool_start")
        agentProgress.toolStart(agentProgressCard, event);
      else if (name === "tool_result")
        agentProgress.toolResult(agentProgressCard, event);
      else if (name === "thinking")
        agentProgress.thinking(agentProgressCard, event);
    });
    if (!final) throw new Error(t("chat.error"));
    settled = true;
    const status = Number(final.status) || 0;
    if (agentProgressCard) agentProgress.finish(agentProgressCard, status);
    const data = final.payload || {};
    // The turn may have been cancelled (Stop, or another page): the divider is
    // the whole result, so no error bubble is added for it.
    if (data.cancelled) {
      if (sessionToken !== getChatSessionToken()) {
        await appendAssistantToHistory(
          targetConversationId,
          {
            role: "divider",
            content: USER_STOP_DIVIDER,
            message_id: newMessageId(),
          },
          targetGeneration,
        );
      } else if (
        !messages.some((message) => message.content === USER_STOP_DIVIDER)
      ) {
        addUserStopDivider();
        messages.push({
          role: "divider",
          content: USER_STOP_DIVIDER,
          message_id: newMessageId(),
        });
        await saveConversation(sessionToken, { skipTitle: true });
      }
      return;
    }
    if (status < 200 || status >= 300)
      throw new Error(data.error || t("chat.error"));
    const assistantMessage = assistantMessageFrom(data);
    // A resumed page keeps the rows it replayed from the turn's events.
    const resumedSteps =
      stepsFromPayload(data.steps) || stepsFromProgress(agentProgressCard);
    if (resumedSteps) assistantMessage.steps = resumedSteps;
    // A page that already saved this answer before the reload must not show it
    // twice. Only the end of the transcript can be that answer, so an earlier
    // reply with the same text is still a new turn.
    if (isSavedAnswer(messages, data.answer)) return;
    if (sessionToken !== getChatSessionToken()) {
      await appendAssistantToHistory(
        targetConversationId,
        assistantMessage,
        targetGeneration,
      );
      return;
    }
    // Queue worker messages carry queued: true. If this turn ran while the
    // page was closed, the worker finished later queued tasks before the page
    // came back to save this answer; put the answer before that first queued
    // message so the transcript keeps the order the turns really ran in.
    const firstQueued = messages.findIndex(
      (message) => message?.queued === true,
    );
    if (firstQueued >= 0) {
      messages.splice(firstQueued, 0, assistantMessage);
      removeTypingIndicator();
      setChatModelFallback(data.fallback_used || "");
      renderMessages();
      try {
        const response = await fetch(
          `/api/history/${encodeURIComponent(targetConversationId)}`,
          {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              messages: messages.map(historyMessagePayload),
              compaction: context.compaction,
              compaction_count: context.compactionCount,
            }),
          },
        );
        if (!response.ok) throw new Error(t("chat.saveWarning"));
        const record = await response.json();
        setConversationGeneration(
          record.generation || getConversationGeneration(),
        );
        setPersistedMessageCount(messages.length);
        await loadHistoryList();
      } catch (error) {
        queuePendingAppend(
          targetConversationId,
          [assistantMessage],
          targetGeneration,
        );
        showNotice(t("chat.saveWarning"), true);
      }
    } else {
      messages.push(assistantMessage);
      removeTypingIndicator();
      addMessage(
        "assistant",
        data.answer,
        assistantMessage,
        messages.length - 1,
      );
      setChatModelFallback(data.fallback_used || "");
      const saved = await saveConversation(sessionToken);
      if (!saved) {
        queuePendingAppend(
          targetConversationId,
          [assistantMessage],
          targetGeneration,
        );
        showNotice(t("chat.saveWarning"), true);
      }
    }
  } catch (e) {
    // The page is leaving again: keep the marker for the next reload instead of
    // writing an error for a turn that may still be running.
    if (isPageUnloading()) return;
    if (userStopTurnId && userStopTurnId === entry.turn_id) {
      userStopTurnId = null;
      settled = true;
      addUserStopDivider();
      messages.push({
        role: "divider",
        content: USER_STOP_DIVIDER,
        message_id: newMessageId(),
      });
      await saveConversation(sessionToken, { skipTitle: true });
      return;
    }
    if (!settled) {
      // The server may still be working, and the marker stays for the next
      // reload; say so instead of leaving the page silent about the error.
      showNotice(t("chat.stillRunning"), true);
      return;
    }
    const errorMessage = {
      role: "assistant",
      content: t("chat.errorPrefix", { message: e.message }),
      message_id: newMessageId(),
    };
    if (sessionToken !== getChatSessionToken()) {
      await appendAssistantToHistory(
        targetConversationId,
        errorMessage,
        targetGeneration,
      );
      return;
    }
    messages.push(errorMessage);
    addMessage("assistant", errorMessage.content, null, messages.length - 1);
    const saved = targetConversationId
      ? await saveConversation(sessionToken)
      : null;
    if (!saved && targetConversationId) {
      queuePendingAppend(
        targetConversationId,
        [errorMessage],
        targetGeneration,
      );
      showNotice(t("chat.saveWarning"), true);
    }
  } finally {
    if (settled) forgetRunningTurn(entry.turn_id);
    agentProgress.discard(agentProgressCard);
    if (getChatBusyOwner() === busyOwner) {
      removeTypingIndicator();
      activeTurn = null;
      setChatBusy(false);
      setChatBusyOwner(0);
      updateSendState();
      $("input").focus();
      context.refresh();
      resumeQueueAfterTurn(getConversationId());
    }
  }
}
  return {
    sendChatMessage,
    resumeActiveTurn,
    cancelActiveTurn,
    resetActiveTurn,
    userStopDivider,
  };
}
