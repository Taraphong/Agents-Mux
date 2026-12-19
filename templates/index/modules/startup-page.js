// @ts-nocheck
// Page startup, static/dynamic translation refresh and language switching.
export function installStartup(dependencies) {
  const {
    $,
    t,
    getCurrentLanguage,
    setCurrentLanguage,
    applyHistoryHeading,
    updateHistoryFilter,
    updateModeSwitch,
    updatePageTitle,
    updateSendState,
    updateTemporaryIndicator,
    refreshRailTooltip,
    settingsPanel,
    schedules,
    authPanel,
    geminiLive,
    isConnectionKnown,
    updateConnectionUi,
    refreshConnectionState,
    updateAttachmentChip,
    renderTaskQueue,
    renderMessages,
    context,
    historyPanel,
    updatePanel,
    serverControl,
    logs,
    memoryPanel,
    usagePanel,
    loadHistoryList,
    restoreOpenConversation,
    resumeActiveTurn,
    showNotice,
  } = dependencies;
  function syncLanguageChoices() {
    const current = getCurrentLanguage();
    document.querySelectorAll("[data-language-choice]").forEach((button) => {
      const active = button.dataset.languageChoice === current;
      button.classList.toggle("active", active);
      button.setAttribute("aria-checked", String(active));
    });
  }
  function applyStaticTranslations() {
    const current = getCurrentLanguage();
    document.documentElement.lang = current;
    document.title = t("app.title");
    document.querySelectorAll("[data-i18n]").forEach((element) => {
      element.textContent = t(element.dataset.i18n);
    });
    document
      .querySelectorAll("[data-i18n-placeholder]")
      .forEach((element) => {
        element.setAttribute(
          "placeholder",
          t(element.dataset.i18nPlaceholder),
        );
      });
    document.querySelectorAll("[data-i18n-title]").forEach((element) => {
      element.setAttribute("title", t(element.dataset.i18nTitle));
    });
    document
      .querySelectorAll("[data-i18n-aria-label]")
      .forEach((element) => {
        element.setAttribute(
          "aria-label",
          t(element.dataset.i18nAriaLabel),
        );
      });
    // The mode changes the sidebar heading, so a conditional data-i18n value is
    // set here instead (a missing key would fail the i18n check).
    applyHistoryHeading();
    updateHistoryFilter();
    updateModeSwitch();
    updatePageTitle();
    syncLanguageChoices();
  }
  function applyTranslations() {
    applyStaticTranslations();
    // The send button's label follows its current mode (Send vs Stop), so the
    // static translation has to be refreshed by the state-driven one.
    updateSendState();
    updateTemporaryIndicator();
    // Refresh a visible rail tooltip so it shows the new language right away.
    refreshRailTooltip();
    updatePageTitle();
    settingsPanel.refreshModelStatus();
    const customModelOption = $("model_select").querySelector(
      'option[value="__custom__"]',
    );
    if (customModelOption)
      customModelOption.textContent = t("model.custom");
    settingsPanel.refreshChatModelOptions();
    schedules.updateScheduleProviderOptions(schedules.currentProvider);
    schedules.updateScheduleModelOptions(
      schedules.currentModels,
      schedules.currentSelected,
      schedules.currentProvider,
    );
    settingsPanel.refreshFallbackModelOptions();
    settingsPanel.updateApiKeyHint($("provider").value);
    settingsPanel.updateDiscordTokenHint();
    settingsPanel.renderVisibleProviders();
    settingsPanel.refreshVisibleModelsLanguage();
    authPanel.renderCustomKeys();
    geminiLive.renderCapabilities();
    geminiLive.refreshLivePhase();
    if (isConnectionKnown()) updateConnectionUi();
    updateAttachmentChip();
    renderTaskQueue();
    renderMessages(true);
    context.renderMeter();
    historyPanel.render();
    schedules.render(schedules.items());
    schedules.updateScheduleFormMode();
    authPanel.renderSessions();
    updatePanel.render();
    serverControl.renderStatus();
    serverControl.renderNetwork();
    logs.render();
    // Status cells and entry labels are built from API data, so they have to be
    // rebuilt on a language switch as well.
    memoryPanel.render();
    usagePanel.render();
    $("schedule-timezone").textContent =
      schedules.timezone() || t("schedule.loading");
    if (
      $("history-modal").classList.contains("open") &&
      historyPanel.modalAction &&
      historyPanel.modalAction !== "error"
    ) {
      historyPanel.refreshModalText();
    }
  }
  function setLanguage(language) {
    setCurrentLanguage(language);
    applyTranslations();
    if (isConnectionKnown()) refreshConnectionState();
  }
  document.querySelectorAll("[data-language-choice]").forEach((button) => {
    button.addEventListener("click", () =>
      setLanguage(button.dataset.languageChoice),
    );
  });
  // The shortcut follows the conversation, not a single code path: rendering a
  // history record or a fresh chat replaces the message list, so watch it here
  // instead of calling the update from each of those places.
  new MutationObserver(updateTemporaryIndicator).observe($("messages"), {
    childList: true,
  });
  function start() {
    applyTranslations();
    settingsPanel.loadChatMeta();
    loadHistoryList();
    // The transcript is back before a still-running turn is attached again, so
    // the indicator sits under the message that started it.
    restoreOpenConversation()
      .catch(() => {})
      .finally(() => {
        void resumeActiveTurn().catch((error) =>
          showNotice(error.message || t("chat.error"), true),
        );
      });
    schedules.load();
    authPanel.loadSessions();
  }
  return { applyStaticTranslations, syncLanguageChoices, applyTranslations, setLanguage, start };
}
