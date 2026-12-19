// @ts-nocheck
// Shared mutable page state, browser storage helpers and command-mode preference.
export function installRuntimeState(dependencies) {
  const {
    $,
    normalizeConversationTitle,
    normalizeActiveTurns,
    rememberActiveTurn,
    forgetActiveTurn,
    onConversationTitleChange,
  } = dependencies;
  // Set right before submitting an approved tool result, so the saved turn can be
  // marked as machine output instead of guessing from its first words.
  let pendingToolResult = null;
  // Set right before submitting a picked ask_user choice, so the turn the model
  // reads is the answer to its question rather than a new request.
  let pendingQuestionAnswer = false;
  let chatBusy = false;
  // One handoff at a time: a second accept while the record is being written would
  // create a duplicate work conversation for the same transcript.
  let chatHandoffInFlight = false;
  // Which send owns the busy state. A finishing turn only clears the composer
  // when it still owns it, so a newer send (or a reset session) is never undone
  // by an older request, and a turn can never leave the Stop button behind.
  let chatBusyOwner = 0;
  let sendSequence = 0;
  let chatSessionToken = 0;
  let conversationId = null;
  // The open conversation is remembered so a page reload does not throw the
  // transcript away while an agent turn is still running.
  const OPEN_CONVERSATION_STORAGE_KEY = "ai-control-center-open-conversation";
  // Turns run on the server even when the page goes away. The ids of the turns
  // still waiting for an answer are kept here so a reload can attach again.
  const ACTIVE_TURNS_STORAGE_KEY = "ai-control-center-active-turns";
  function savedActiveTurns() {
    try {
      return normalizeActiveTurns(
        JSON.parse(localStorage.getItem(ACTIVE_TURNS_STORAGE_KEY) || "[]"),
      );
    } catch (error) {
      return [];
    }
  }
  function storeActiveTurns(entries) {
    try {
      if (entries.length) {
        localStorage.setItem(ACTIVE_TURNS_STORAGE_KEY, JSON.stringify(entries));
      } else {
        localStorage.removeItem(ACTIVE_TURNS_STORAGE_KEY);
      }
    } catch (error) {
      /* Private mode can refuse storage; the live turn still works. */
    }
  }
  function rememberRunningTurn(entry) {
    storeActiveTurns(rememberActiveTurn(savedActiveTurns(), entry));
  }
  function forgetRunningTurn(turnId) {
    if (!turnId) return;
    storeActiveTurns(forgetActiveTurn(savedActiveTurns(), turnId));
  }
  // A fetch aborted by a reload is not a failed answer. Remember that the page is
  // going away so the handler leaves the stored turn for the next page instead of
  // saving an error into the conversation.
  let pageUnloading = false;
  window.addEventListener("pagehide", () => {
    pageUnloading = true;
  });
  window.addEventListener("beforeunload", () => {
    pageUnloading = true;
  });
  window.addEventListener("pageshow", () => {
    pageUnloading = false;
  });
  let conversationCreatedAt = null;
  // Set when the opened chat record says it already moved to work mode. The mark
  // lives on the server, so every device sees it, not only the browser that
  // accepted the question.
  let conversationHandoffId = "";
  let conversationTitle = null;
  let persistedMessageCount = 0;
  // Context-window meter. The briefing produced by a compaction sits beside the
  // transcript, so the full conversation stays readable while the provider only
  // receives the compressed view.
  let conversationGeneration = null;
  let failedSend = null; // { message, skills }
  // A temporary chat answers normally but never writes a history record.
  let temporaryChat = false;
  let pendingAttachment = null;
  let connectionState = {
    connected: false,
    model: "",
    reason: "",
    known: false,
  };
  let emptyConversationMode = "ready";
  function setConversationTitle(title) {
    conversationTitle = normalizeConversationTitle(title);
    onConversationTitleChange();
  }
  function rememberOpenConversation(id) {
    try {
      if (id) localStorage.setItem(OPEN_CONVERSATION_STORAGE_KEY, id);
      else localStorage.removeItem(OPEN_CONVERSATION_STORAGE_KEY);
    } catch (error) {
      /* The reload hint is optional; a private mode can refuse storage. */
    }
  }
  function forgetOpenConversation() {
    rememberOpenConversation(null);
  }
  function savedOpenConversation() {
    try {
      return localStorage.getItem(OPEN_CONVERSATION_STORAGE_KEY) || "";
    } catch (error) {
      return "";
    }
  }
  // Command execution mode is a browser preference, not a per-conversation
  // choice: keep the last pick so a reload or a new chat starts with it.
  const COMMAND_MODE_STORAGE_KEY = "ai-control-center-command-mode";
  function loadCommandMode() {
    try {
      return localStorage.getItem(COMMAND_MODE_STORAGE_KEY) === "auto"
        ? "auto"
        : "manual";
    } catch (error) {
      return "manual";
    }
  }
  function rememberCommandMode(value) {
    try {
      localStorage.setItem(
        COMMAND_MODE_STORAGE_KEY,
        value === "auto" ? "auto" : "manual",
      );
    } catch (error) {
      /* Private mode can refuse storage; the select still holds the value. */
    }
  }
  const commandModeSelect = $("chat-command-mode");
  commandModeSelect.value = loadCommandMode();
  commandModeSelect.addEventListener("change", () => {
    rememberCommandMode(commandModeSelect.value);
  });
  const messages = [];
  return {
    get messages() {
      return messages;
    },
    get pendingToolResult() {
      return pendingToolResult;
    },
    set pendingToolResult(value) {
      pendingToolResult = value;
    },
    get pendingQuestionAnswer() {
      return pendingQuestionAnswer;
    },
    set pendingQuestionAnswer(value) {
      pendingQuestionAnswer = value;
    },
    get chatBusy() {
      return chatBusy;
    },
    set chatBusy(value) {
      chatBusy = value;
    },
    get chatHandoffInFlight() {
      return chatHandoffInFlight;
    },
    set chatHandoffInFlight(value) {
      chatHandoffInFlight = value;
    },
    get chatBusyOwner() {
      return chatBusyOwner;
    },
    set chatBusyOwner(value) {
      chatBusyOwner = value;
    },
    get sendSequence() {
      return sendSequence;
    },
    set sendSequence(value) {
      sendSequence = value;
    },
    get chatSessionToken() {
      return chatSessionToken;
    },
    set chatSessionToken(value) {
      chatSessionToken = value;
    },
    get conversationId() {
      return conversationId;
    },
    set conversationId(value) {
      conversationId = value;
    },
    get pageUnloading() {
      return pageUnloading;
    },
    get conversationCreatedAt() {
      return conversationCreatedAt;
    },
    set conversationCreatedAt(value) {
      conversationCreatedAt = value;
    },
    get conversationHandoffId() {
      return conversationHandoffId;
    },
    set conversationHandoffId(value) {
      conversationHandoffId = value;
    },
    get conversationTitle() {
      return conversationTitle;
    },
    set conversationTitle(value) {
      conversationTitle = value;
    },
    get persistedMessageCount() {
      return persistedMessageCount;
    },
    set persistedMessageCount(value) {
      persistedMessageCount = value;
    },
    get conversationGeneration() {
      return conversationGeneration;
    },
    set conversationGeneration(value) {
      conversationGeneration = value;
    },
    get failedSend() {
      return failedSend;
    },
    set failedSend(value) {
      failedSend = value;
    },
    get temporaryChat() {
      return temporaryChat;
    },
    set temporaryChat(value) {
      temporaryChat = value;
    },
    get pendingAttachment() {
      return pendingAttachment;
    },
    set pendingAttachment(value) {
      pendingAttachment = value;
    },
    get connectionState() {
      return connectionState;
    },
    set connectionState(value) {
      connectionState = value;
    },
    get emptyConversationMode() {
      return emptyConversationMode;
    },
    set emptyConversationMode(value) {
      emptyConversationMode = value;
    },
    savedActiveTurns,
    rememberRunningTurn,
    forgetRunningTurn,
    setConversationTitle,
    rememberOpenConversation,
    forgetOpenConversation,
    savedOpenConversation,
    loadCommandMode,
    rememberCommandMode,
  };
}
