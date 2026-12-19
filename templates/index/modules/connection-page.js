// @ts-nocheck
// Connection status UI, Gemini tools visibility and online retry listener.
export function installConnection(dependencies) {
  const {
    $,
    t,
    runtime,
    isWorkMode,
    getCurrentLanguage,
    updateSendState,
    updateChatModelButton,
    pendingHistoryAppends,
    flushPendingAppends,
  } = dependencies;
  function updateGeminiToolsVisibility() {
    // Gemini Live, Decisions and managed agents only work with the Gemini
    // provider, and they are tools, so their entry points need the work mode too.
    const composerShow =
      runtime.connectionState.provider === "gemini" && isWorkMode();
    const composerButton = $("gemini-tools-button");
    if (composerButton) composerButton.hidden = !composerShow;
    // The Settings button reflects the currently selected (possibly unsaved)
    // provider, so it updates as the selection changes; the composer stays tied
    // to the active connection until the selection is saved.
    const selectedProvider =
      ($("provider") && $("provider").value) || runtime.connectionState.provider;
    const settingsShow = selectedProvider === "gemini";
    const settingsButton = $("gemini-open-tools");
    if (settingsButton) settingsButton.hidden = !settingsShow;
  }
  function updateConnectionUi() {
    const status = document.querySelector(".status");
    const modelName = runtime.connectionState.model || t("model.none");
    if (status) {
      status.textContent = runtime.connectionState.connected
        ? t("status.ready")
        : t("status.notReady");
      status.classList.toggle("offline", !runtime.connectionState.connected);
      status.title = runtime.connectionState.connected
        ? t("status.connectedTitle", { model: modelName })
        : runtime.connectionState.reason || t("status.notConnectedReason");
    }
    $("input").disabled = false;
    $("input").placeholder = runtime.connectionState.connected
      ? t("chat.placeholder")
      : runtime.connectionState.reason || t("status.inputDisabled");
    updateSendState();
    $("chat-model-select").disabled = !runtime.connectionState.connected;
    updateChatModelButton();
    updateGeminiToolsVisibility();
  }
  function setConnectionState(
    connected,
    model = "",
    reason = "",
    provider = "",
  ) {
    runtime.connectionState = {
      connected: !!connected,
      model,
      reason,
      provider: provider || runtime.connectionState.provider || "",
      known: true,
    };
    updateConnectionUi();
  }
  async function refreshConnectionState() {
    try {
      const r = await fetch(
        `/api/status?lang=${encodeURIComponent(getCurrentLanguage())}`,
      );
      const data = await r.json();
      setConnectionState(
        !!data.ready,
        data.model || "",
        data.reason || "",
        data.provider || "",
      );
      return data;
    } catch (e) {
      setConnectionState(false, "", t("status.checkFailed"));
      return null;
    }
  }
  window.addEventListener("online", () => {
    if (pendingHistoryAppends.size) flushPendingAppends();
  });
  return {
    updateGeminiToolsVisibility,
    updateConnectionUi,
    setConnectionState,
    refreshConnectionState,
  };
}
