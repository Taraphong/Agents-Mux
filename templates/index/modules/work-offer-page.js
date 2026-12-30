// @ts-nocheck
// Chat-to-work handoff and work-offer card glue.
export function installWorkOffer(dependencies) {
  const {
    $,
    t,
    I18N,
    state,
    runtime,
    showNotice,
    workHandoffPayload,
    createWorkOffer,
    forgetOfferAnswered,
    rememberOfferAnswered,
    wasOfferAnswered,
    pendingHistoryAppends,
    flushPendingAppends,
    invalidateChatSession,
    rememberOpenConversation,
    setConversationTitle,
    context,
    applyPageMode,
    updateTemporaryIndicator,
    renderMessages,
    loadHistoryList,
    sendChatMessage,
  } = dependencies;
  // A chat that already has turns holds work the work mode could continue, so
  // the handoff is offered from then on. A temporary chat promises never to write
  // a record, so it stays out of the handoff even though it has turns.
  function chatWorkCanMove() {
    return state.pageMode === "chat" && runtime.messages.length > 0 && !runtime.temporaryChat;
  }
  // Carry the open chat into work mode as a new agent conversation. The offer
  // card and the /work command both go through this one move, so accepting
  // either is the confirmation and a declined or failed move leaves the chat
  // exactly as it was.
  async function performChatHandoff() {
    if (state.pageMode !== "chat") return { ok: false, reason: "chat-only" };
    if (runtime.temporaryChat) return { ok: false, reason: "temporary" };
    if (!runtime.messages.length) return { ok: false, reason: "unchanged" };
    if (runtime.chatBusy || runtime.chatHandoffInFlight) {
      return { ok: false, reason: "busy" };
    }
    const chatConversationId = runtime.conversationId;
    // The chat record says it already moved, so no second copy is made. The
    // server refuses a duplicate as well, which covers another device.
    if (runtime.conversationHandoffId) {
      return { ok: false, reason: "already-moved" };
    }
    const firstUser = runtime.messages.find((message) => message.role === "user");
    // One snapshot of the open chat only: older records in the sidebar are never
    // merged into the new work conversation.
    const carried = workHandoffPayload({
      title: runtime.conversationTitle || firstUser?.content || "",
      messages: runtime.messages.slice(),
      sourceId: chatConversationId,
    });
    let saved;
    runtime.chatHandoffInFlight = true;
    try {
      if (chatConversationId && pendingHistoryAppends.has(chatConversationId)) {
        // The carried transcript must include every turn already written.
        await flushPendingAppends(chatConversationId);
      }
      const response = await fetch("/api/history", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(carried),
      });
      if (response.status === 409) {
        // Another device already carried this chat. The server sends the work
        // record it made, so this page can point there instead of copying again.
        const conflict = await response.json().catch(() => ({}));
        runtime.conversationHandoffId = conflict.work_id || "";
        showNotice(t("chat.handoffExists"), true);
        return { ok: false, reason: "reported" };
      }
      if (!response.ok) throw new Error(t("chat.handoffFailed"));
      saved = await response.json();
    } catch (error) {
      // The chat did not move, so the answer did not count: clear it and let the
      // card come back instead of blocking the user from trying again.
      forgetOfferAnswered(localStorage, chatConversationId);
      showNotice(error.message || t("chat.handoffFailed"), true);
      if (chatConversationId === runtime.conversationId) {
        runtime.messages.forEach((message) => {
          if (message.work_offer) message.work_offer_closed = false;
        });
        renderMessages();
      }
      return { ok: false, reason: "reported" };
    } finally {
      runtime.chatHandoffInFlight = false;
    }
    if (!chatWorkCanMove()) return { ok: false, reason: "unchanged" };
    invalidateChatSession();
    // The work conversation now owns the transcript; the chat record keeps its
    // place in the chat list as the conversation this work started from.
    runtime.conversationId = saved.id;
    runtime.conversationCreatedAt = saved.created_at;
    runtime.conversationGeneration = saved.generation || null;
    // The work record is a new conversation; the source mark belongs to the chat.
    runtime.conversationHandoffId = "";
    runtime.persistedMessageCount = carried.messages.length;
    runtime.temporaryChat = false;
    rememberOpenConversation(saved.id);
    context.reset();
    // Drop any context reading that still belongs to the old chat.
    context.invalidateReport();
    setConversationTitle(saved.title || carried.title);
    applyPageMode("agent", { reloadHistory: false });
    updateTemporaryIndicator();
    renderMessages();
    context.refresh();
    await loadHistoryList();
    showNotice(t("chat.handoffDone"));
    // Accepting the offer promises to continue the work, not only to move the
    // transcript, so the carried request starts its agent turn right away
    // instead of leaving the user in an empty work-mode composer.
    // The continuation is written by the app, not typed by the user: send and
    // store it with the hidden marker so the transcript stays clean.
    await sendChatMessage(t("chat.handoffContinue"), null, null, { hidden: true });
    return { ok: true };
  }
  // /work entry point. A fresh chat has nothing to carry, so it switches to
  // work mode in place like the mode switch; a chat with turns moves its
  // transcript and continues in work mode through the handoff above.
  async function moveToWork() {
    if (state.pageMode !== "chat") return { ok: false, reason: "chat-only" };
    if (runtime.temporaryChat) return { ok: false, reason: "temporary" };
    if (!runtime.messages.length) {
      applyPageMode("agent");
      return { ok: true };
    }
    return performChatHandoff();
  }
  // The offer prompt follows the conversation, not the interface language: a Thai
  // chat in an English interface still expects a Thai answer.
  function conversationLanguage() {
    const lastUser = [...runtime.messages].reverse().find(
      (message) =>
        message.role === "user" &&
        !message.tool_result &&
        !message.question_answer &&
        typeof message.content === "string" &&
        message.content.trim(),
    );
    return /[\u0E00-\u0E7F]/.test(lastUser?.content || "") ? "th" : "en";
  }
  function workOfferContinueText() {
    const language = conversationLanguage();
    return (
      I18N[language]?.["chat.workOfferContinue"] || t("chat.workOfferContinue")
    );
  }
  // Declining or ignoring the offer keeps the chat: the AI continues the topic in
  // chat mode instead of leaving the conversation silent.
  function continueChatAfterWorkOffer() {
    const input = $("input");
    // A message the user already started typing is theirs to send: do not
    // replace it with an automatic turn.
    if (runtime.chatBusy || input.value.trim()) {
      input.focus();
      return;
    }
    void (async () => {
      if (runtime.conversationId && pendingHistoryAppends.has(runtime.conversationId)) {
        await flushPendingAppends(runtime.conversationId);
      }
      // The automatic turn is context for the model, not a prompt the user
      // typed, so it is sent and stored but kept out of the transcript.
      await sendChatMessage(workOfferContinueText(), null, null, { hidden: true });
    })();
  }
  // The page asks whether to carry the chat into work mode, under the answer
  // that suggested it. No answer within the window continues the chat in chat
  // mode. The lifecycle lives in work-offer.js; this only draws it and wires the
  // page.
  function renderWorkOfferCard(meta) {
    const available = Number(meta.work_offer_until || 0) - Date.now();
    // A re-render must not bring the question back after its answer or timeout,
    // and the saved answer outlives the page: opening the chat again in this
    // browser must not ask a second time.
    if (
      meta.work_offer_closed ||
      available <= 0 ||
      runtime.conversationHandoffId ||
      wasOfferAnswered(localStorage, runtime.conversationId)
    ) {
      return null;
    }
    const card = document.createElement("div");
    card.className = "work-offer";
    card.setAttribute("role", "group");
    card.setAttribute("aria-label", t("chat.workOfferQuestion"));
    const question = document.createElement("p");
    question.className = "work-offer-question";
    question.textContent = t("chat.workOfferQuestion");
    const note = document.createElement("small");
    note.className = "work-offer-timeout";
    const actions = document.createElement("div");
    actions.className = "work-offer-actions";
    const accept = document.createElement("button");
    accept.type = "button";
    accept.className = "work-offer-accept";
    accept.textContent = t("chat.workOfferYes");
    const decline = document.createElement("button");
    decline.type = "button";
    decline.className = "work-offer-decline";
    decline.textContent = t("chat.workOfferNo");
    actions.append(accept, decline);
    card.append(question, note, actions);
    // Held so a timer that fires after a conversation switch cannot mark the
    // conversation now on screen as answered.
    const offerConversationId = runtime.conversationId;
    let offer = null;
    // Declared before the offer so its callbacks can close the same card.
    function close() {
      meta.work_offer_closed = true;
      // Every answer counts, including a decline or the timeout, so the card
      // never comes back for this conversation.
      rememberOfferAnswered(localStorage, offerConversationId);
      if (offer) offer.stop();
      card.remove();
    }
    offer = createWorkOffer({
      seconds: Math.ceil(available / 1000),
      onAccept: () => {
        close();
        performChatHandoff();
      },
      onDecline: () => {
        close();
        continueChatAfterWorkOffer();
      },
      onExpire: () => {
        // A re-render or a conversation switch removes the card; its timer must
        // not continue the new conversation.
        const stillHere = card.isConnected;
        close();
        if (stillHere) continueChatAfterWorkOffer();
      },
      onTick: (seconds) => {
        note.textContent = t("chat.workOfferTimeout", { seconds });
      },
    });
    note.textContent = t("chat.workOfferTimeout", {
      seconds: offer.remainingSeconds(),
    });
    accept.addEventListener("click", () => offer.accept());
    decline.addEventListener("click", () => offer.decline());
    return card;
  }
  return { chatWorkCanMove, performChatHandoff, moveToWork, renderWorkOfferCard };
}
