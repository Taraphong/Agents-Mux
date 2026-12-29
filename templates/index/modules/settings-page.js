// @ts-nocheck
// Settings form, provider catalog, model pickers and visible-model controls.
// Pure settings helpers live in settings.js; index.js installs this factory.
export function installSettings(dependencies) {
  const {
    $,
    t,
    escapeHtml,
    PROVIDER_LABELS_WEB,
    showNotice,
    confirmDialog,
    authPanel,
    memoryPanel,
    mcpPanel,
    geminiLive,
    updatePanel,
    context,
    updateGeminiToolsVisibility,
    refreshConnectionState,
    setConnectionState,
    updateChatModelButton,
    refreshModelDividers,
    rebuildChatModelMenu,
    clearPendingSkill,
    updateScheduleProviderOptions,
    updateScheduleModelOptions,
    resolveSettingsProvider,
    resolveSettingsBaseUrl,
    createSelectedModels,
    visibleChatProviders,
    getActiveSettingsSection,
    getAvailableSkills,
    setAvailableSkills,
    setDefaultSkills,
    getPendingSkill,
    getConnectionState,
    getCurrentScheduleProvider,
  } = dependencies;
  // Provider whose default base URL may still be replaced when the user switches.
  let activeProvider = "openai";
  // A custom OpenAI-compatible endpoint is remembered per provider so switching
  // away and back does not silently discard it.
  const customBaseUrls = {};
  let modelStatus = { key: "settings.modelNotFetched", vars: {}, title: "" };
  let currentChatModels = [];
  // The last full (unfiltered) model list for the chat picker, so a save can
  // re-apply the shortlist without another network round-trip.
  let currentChatModelsAll = [];
  // id -> friendly name cache. The picker only holds the filtered list, so a
  // hidden model would otherwise lose its readable name in the chat dividers.
  const chatModelNameById = new Map();
  let currentChatSelected = "";
  // Models the user allowed in the chat picker, per provider. A provider without
  // an entry is unrestricted, so a fresh install still lists every model.
  let visibleModels = {};
  let visibleProviders = [];
  let visibleModelsList = [];
  let visibleModelsRenderedProvider = "";
  let visibleModelsRequest = 0;
  let visibleModelsError = "";
  let chatModelsProvider = "";
  let chatSelectedProvider = "";
  let chatModelGroupsCache = [];
  let chatModelGroupsRequest = 0;
  let currentFallbackModels = [];
  let currentFallbackSelected = "";
  let fallbackModelsRequestGeneration = 0;
  let keyProviders = [];
  let hasDiscordToken = false;
  function setModelStatus(key, vars = {}, title = "") {
    modelStatus = { key, vars, title };
    $("model_status").textContent = t(key, vars);
    $("model_status").title = title;
  }
  // Each provider keeps its last picked model in this browser.
  const { selectedModels, rememberSelectedModel } = createSelectedModels({
    getCurrentModel: currentModel,
  });
const MODEL_OPTIONS = {
  openai: {
    label: "OpenAI / OpenAI-compatible",
    models: [
      "gpt-4.1-mini",
      "gpt-4.1",
      "gpt-4o-mini",
      "gpt-4o",
      "o4-mini",
      "o3",
    ],
  },
  gemini: {
    label: "Google Gemini",
    models: [
      "gemini-2.5-flash",
      "gemini-2.5-pro",
      "gemini-2.0-flash",
      "gemini-1.5-pro",
    ],
  },
  anthropic: {
    label: "Anthropic Claude",
    models: [
      "claude-sonnet-4-5",
      "claude-opus-4-1",
      "claude-3-7-sonnet-latest",
      "claude-3-5-haiku-latest",
    ],
  },
};
const PROVIDER_BASE_URLS = {
  openai: "https://api.openai.com/v1",
  gemini: "https://generativelanguage.googleapis.com/v1beta",
  anthropic: "https://api.anthropic.com/v1",
  hf: "https://router.huggingface.co/v1",
  or: "https://openrouter.ai/api/v1",
  groq: "https://api.groq.com/openai/v1",
  deepseek: "https://api.deepseek.com/v1",
  xai: "https://api.x.ai/v1",
  mistral: "https://api.mistral.ai/v1",
  together: "https://api.together.xyz/v1",
  ollama: "http://127.0.0.1:11434/v1",
  lmstudio: "http://127.0.0.1:1234/v1",
  custom: "",
};
// The server owns the provider catalog (core/provider_catalog.py), so the page
// renders its selectors and Base URL defaults from that one list instead of
// keeping a second copy that drifts.
function rememberProviderCatalog(providers) {
  if (!Array.isArray(providers)) return;
  providers.forEach((item) => {
    if (!item || !item.id) return;
    PROVIDER_LABELS_WEB[item.id] = item.label || item.id;
    // An empty catalog URL marks an endpoint the user must supply; keeping it
    // empty is what stops another provider's host being used by default.
    PROVIDER_BASE_URLS[item.id] = item.base_url || "";
  });
}
function applyProviderCatalog(providers) {
  if (!Array.isArray(providers) || !providers.length) return;
  const options = providers
    .filter((item) => item && item.id)
    .map(
      (item) =>
        `<option value="${escapeHtml(item.id)}">${escapeHtml(item.label || item.id)}</option>`,
    )
    .join("");
  rememberProviderCatalog(providers);
  $("provider").innerHTML = options;
  $("fallback_provider_select").innerHTML = options;
  $("visible_models_provider").innerHTML = options;
  $("memory_provider").innerHTML =
    `<option value="">${escapeHtml(t("memory.providerInherit"))}</option>` +
    options;
  updateScheduleProviderOptions(getCurrentScheduleProvider());
}
// Rebuild the Connection provider selects from the full catalog, keeping only
// the providers the user chose to show. The active choice is kept even when it
// is hidden, so unticking a provider never silently changes the chat provider
// behind the user's back.
function applyProviderVisibility() {
  const full = Array.from($("visible_models_provider").options);
  if (!full.length) return;
  const ids = full.map((option) => option.value);
  const allowed = new Set(visibleProviders.length ? visibleProviders : ids);
  ["provider", "fallback_provider_select"].forEach((id) => {
    const select = $(id);
    if (!select) return;
    const current = select.value;
    const visible = full.filter((option) => allowed.has(option.value));
    if (current && !allowed.has(current)) {
      const active = full.find((option) => option.value === current);
      if (active) visible.unshift(active);
    }
    select.innerHTML = visible
      .map(
        (option) =>
          `<option value="${escapeHtml(option.value)}">${escapeHtml(option.textContent)}</option>`,
      )
      .join("");
    select.value =
      current && Array.from(select.options).some((option) => option.value === current)
        ? current
        : visible[0]?.value || "";
  });
}
function updateModelOptions(provider, selected = "", models = null) {
  const select = $("model_select");
  const choices = models?.length
    ? models
    : MODEL_OPTIONS[provider]?.models || [];
  select.innerHTML =
    choices
      .map(
        (model) =>
          `<option value="${escapeHtml(model.id || model)}">${escapeHtml(model.name || model.id || model)}</option>`,
      )
      .join("") +
    `<option value="__custom__">${escapeHtml(t("model.custom"))}</option>`;
  if (choices.some((model) => (model.id || model) === selected)) {
    select.value = selected;
    $("model_custom").style.display = "none";
  } else if (selected) {
    select.value = "__custom__";
    $("model_custom").value = selected;
    $("model_custom").style.display = "block";
  } else {
    select.value = choices[0]
      ? choices[0].id || choices[0]
      : "__custom__";
    $("model_custom").style.display = choices.length ? "none" : "block";
  }
  syncModelSelectTitle(select);
  rememberSelectedModel(provider);
}
// A long model id is clipped by the native select; the title shows it in full.
function syncModelSelectTitle(select) {
  const option = select?.options?.[select.selectedIndex];
  if (select) select.title = (option?.textContent || select.value || "").trim();
}
let modelsRequestGeneration = 0;
async function fetchModels(provider, selected = "", apiKey = "") {
  const generation = ++modelsRequestGeneration;
  chatModelsProvider = provider;
  $("model_status").textContent = t("model.fetching");
  try {
    const r = apiKey
      ? await fetch("/api/models", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            provider,
            api_key: apiKey,
            base_url: $("base_url").value.trim(),
          }),
        })
      : await fetch(
          `/api/models?provider=${encodeURIComponent(provider)}`,
        );
    const data = await r.json();
    // A newer request (for example another key edit) owns the UI now.
    if (generation !== modelsRequestGeneration) return;
    if (!r.ok) {
      if (Array.isArray(data.models) && data.models.length) {
        currentChatModelsAll = data.models;
        updateModelOptions(provider, selected, data.models);
        updateChatModelOptions(data.models, selected);
        if (!getCurrentScheduleProvider())
          updateScheduleModelOptions(data.models, "", "");
      }
      throw new Error(data.error || t("model.fetchError"));
    }
    // The fallback list is owned by fetchFallbackModels and the provider chosen
    // in fallback_provider_select; a primary lookup must not overwrite it.
    currentChatModelsAll = data.models;
    updateModelOptions(provider, selected, data.models);
    updateChatModelOptions(data.models, selected);
    if (!getCurrentScheduleProvider())
      updateScheduleModelOptions(data.models, "", "");
    setModelStatus("model.fetched", { count: data.models.length });
  } catch (e) {
    if (generation !== modelsRequestGeneration) return;
    currentChatModelsAll = MODEL_OPTIONS[provider]?.models || [];
    updateModelOptions(provider, selected);
    updateChatModelOptions(currentChatModelsAll, selected);
    if (!getCurrentScheduleProvider())
      updateScheduleModelOptions(currentChatModelsAll, "", "");
    setModelStatus("model.fallback", {}, e.message);
  }
}
function updateFallbackModelOptions(models, selected = "") {
  const select = $("fallback_model_select");
  const choices = models?.length ? models : [];
  select.innerHTML =
    `<option value="">${escapeHtml(t("settings.fallbackNone"))}</option>` +
    choices
      .map(
        (model) =>
          `<option value="${escapeHtml(model.id || model)}">${escapeHtml(model.name || model.id || model)}</option>`,
      )
      .join("");
  if (
    selected &&
    !choices.some((model) => (model.id || model) === selected)
  ) {
    select.insertAdjacentHTML(
      "beforeend",
      `<option value="${escapeHtml(selected)}">${escapeHtml(selected)}</option>`,
    );
  }
  select.value = selected || "";
  syncModelSelectTitle(select);
  currentFallbackModels = choices;
  currentFallbackSelected = select.value;
}
async function fetchFallbackModels(provider, selected = "") {
  const generation = ++fallbackModelsRequestGeneration;
  try {
    const r = await fetch(`/api/models?provider=${encodeURIComponent(provider)}`);
    const data = await r.json();
    if (generation !== fallbackModelsRequestGeneration) return;
    updateFallbackModelOptions(
      r.ok && Array.isArray(data.models) ? data.models : MODEL_OPTIONS[provider]?.models || [],
      selected,
    );
  } catch (e) {
    if (generation !== fallbackModelsRequestGeneration) return;
    updateFallbackModelOptions(MODEL_OPTIONS[provider]?.models || [], selected);
  }
}
function currentModel() {
  return $("model_select").value === "__custom__"
    ? $("model_custom").value.trim()
    : $("model_select").value;
}
$("provider").addEventListener("change", () => {
  const provider = $("provider").value;
  // Save the model that belongs to the provider being left behind.
  rememberSelectedModel(activeProvider);
  const previousDefault = (PROVIDER_BASE_URLS[activeProvider] ?? "").replace(
    /\/+$/,
    "",
  );
  const currentBase = $("base_url").value.trim().replace(/\/+$/, "");
  if (currentBase && currentBase !== previousDefault) {
    customBaseUrls[activeProvider] = currentBase;
  } else {
    delete customBaseUrls[activeProvider];
  }
  $("base_url").value = customBaseUrls[provider] ?? PROVIDER_BASE_URLS[provider] ?? "";
  activeProvider = provider;
  $("api_key").value = "";
  updateApiKeyHint(provider);
  updateGeminiToolsVisibility();
  // Come back to the model this provider had before, not its first one.
  fetchModels(provider, selectedModels[provider] ?? "");
});
let apiKeyFetchTimer = null;
$("api_key").addEventListener("input", () => {
  // Any edit (including clearing the key) makes in-flight and debounced
  // responses stale, even before a new request is started.
  modelsRequestGeneration += 1;
  clearTimeout(apiKeyFetchTimer);
  const key = $("api_key").value.trim();
  if (key.length < 8) return;
  // Fetch with the key that was just typed, before it is saved, so the
  // model selector fills in as soon as the user finishes entering it.
  const keyProvider = $("provider").value;
  apiKeyFetchTimer = setTimeout(() => {
    if ($("provider").value !== keyProvider) return;
    fetchModels(keyProvider, currentModel(), key);
  }, 700);
});
$("fallback_provider_select").addEventListener("change", (event) => {
  fetchFallbackModels(event.target.value, "");
});
$("model_select").addEventListener("change", () => {
  $("model_custom").style.display =
    $("model_select").value === "__custom__" ? "block" : "none";
  syncModelSelectTitle($("model_select"));
  if ($("model_select").value === "__custom__") $("model_custom").focus();
});
$("fallback_model_select").addEventListener("change", (event) => {
  currentFallbackSelected = event.target.value;
  syncModelSelectTitle(event.target);
});
function visibleModelIds(provider) {
  // An empty array is a real restriction ("hide every model"); only a missing
  // entry (undefined) means the provider is unrestricted.
  const ids = visibleModels[provider];
  return Array.isArray(ids) ? ids : null;
}
function filterChatModels(provider, models) {
  const listed = models || [];
  const allowedIds = visibleModelIds(provider);
  if (!allowedIds) return listed;
  const allowed = new Set(allowedIds.map(String));
  return listed.filter((model) => allowed.has(String(model.id || model)));
}
function visibleModelStateLabel(checked) {
  return checked ? t("settings.models.shown") : t("settings.models.hidden");
}
function visibleModelsStatus(provider, total, chosen) {
  const badge = $("visible-models-status");
  const restricted = Boolean(visibleModelIds(provider));
  badge.textContent = restricted
    ? t("settings.models.selectedCount", { count: chosen, total })
    : t("settings.models.allSelected", { count: total });
  badge.classList.toggle("restricted", restricted);
}
function modelRowMarkup(entry, checked) {
  // The friendly name is only worth a second line when the provider has one
  // that differs from the id the API expects.
  const name =
    entry.name && entry.name !== entry.id
      ? `<span class="visible-model-name">${escapeHtml(entry.name)}</span>`
      : "";
  return (
    `<label class="visible-model-row${checked ? "" : " hidden-model"}" data-search="${escapeHtml(
      `${entry.id} ${entry.name}`.toLowerCase(),
    )}">` +
    `<input type="checkbox" value="${escapeHtml(entry.id)}"${checked ? " checked" : ""} />` +
    `<span class="visible-model-text">${name}<span class="visible-model-id">${escapeHtml(entry.id)}</span></span>` +
    `<span class="visible-model-state">${escapeHtml(visibleModelStateLabel(checked))}</span>` +
    `</label>`
  );
}
// The provider picker searches the supported providers and shows the chosen
// one; its rows set the hidden select the model list already reads. The
// checkbox in each row decides whether the Connection page lists that
// provider, mirroring how the model rows decide the chat picker.
function providerIsShown(provider) {
  return !visibleProviders.length || visibleProviders.includes(provider);
}
function providerCatalogIds() {
  return Array.from($("visible_models_provider").options)
    .map((option) => option.value)
    .filter(Boolean);
}
function providerStateLabel(shown) {
  return shown ? t("settings.models.shown") : t("settings.models.hidden");
}
function providerRowMarkup(option) {
  const id = option.value;
  const label = option.textContent.trim();
  const shown = providerIsShown(id);
  // The slug is only worth a second line when it says more than the name.
  const idLine =
    label.toLowerCase() === id.toLowerCase()
      ? ""
      : `<span class="provider-id">${escapeHtml(id)}</span>`;
  return (
    `<div class="provider-row${shown ? "" : " hidden-provider"}" data-search="${escapeHtml(`${label} ${id}`.toLowerCase())}">` +
    `<input type="checkbox" class="provider-show" value="${escapeHtml(id)}"${shown ? " checked" : ""} aria-label="${escapeHtml(t("settings.models.providerShowAria", { name: label }))}" />` +
    `<button type="button" class="provider-option" data-provider="${escapeHtml(id)}" aria-label="${escapeHtml(t("settings.models.providerManageAria", { name: label }))}">` +
    `<span class="provider-text">` +
    `<span class="provider-name">${escapeHtml(label)}</span>` +
    idLine +
    `</span>` +
    `</button>` +
    `<span class="provider-state">${escapeHtml(providerStateLabel(shown))}</span>` +
    `</div>`
  );
}
function renderVisibleProviders() {
  const list = $("visible-provider-list");
  if (!list) return;
  list.innerHTML = Array.from($("visible_models_provider").options)
    .map(providerRowMarkup)
    .join("");
  syncVisibleProviders();
  applyVisibleProvidersFilter();
}
// One place owns the pressed state and the selected chip, so rendering and
// clicking cannot drift apart.
function syncVisibleProviders() {
  const select = $("visible_models_provider");
  $("visible-provider-list")
    .querySelectorAll(".provider-option")
    .forEach((button) => {
      const pressed = button.dataset.provider === select.value;
      button.setAttribute("aria-pressed", String(pressed));
      button.closest(".provider-row")?.classList.toggle("selected", pressed);
    });
  $("visible-provider-selected").textContent =
    select.selectedOptions[0]?.textContent || "";
}
function updateProviderRowState(box) {
  const row = box.closest(".provider-row");
  if (!row) return;
  row.classList.toggle("hidden-provider", !box.checked);
  const state = row.querySelector(".provider-state");
  if (state) state.textContent = providerStateLabel(box.checked);
}
function applyVisibleProvidersFilter() {
  const term = $("visible-models-provider-search").value.trim().toLowerCase();
  const items = $("visible-provider-list").querySelectorAll(".provider-row");
  let shown = 0;
  items.forEach((item) => {
    const match = !term || (item.dataset.search || "").includes(term);
    item.hidden = !match;
    if (match) shown += 1;
  });
  // An empty catalog is not a search miss; the model list reports that state.
  $("visible-provider-empty").hidden = !items.length || shown > 0;
}
$("visible-provider-list").addEventListener("click", (event) => {
  const button = event.target.closest("[data-provider]");
  const select = $("visible_models_provider");
  if (!button || select.value === button.dataset.provider) return;
  select.value = button.dataset.provider;
  // Update in place so the clicked button keeps keyboard focus.
  syncVisibleProviders();
  // The change handler clears the model search and loads this provider's list.
  select.dispatchEvent(new Event("change"));
});
// Ticking a provider adds it to the Connection picker; unticking removes it.
// The last visible provider stays ticked, because hiding every provider would
// leave the chat with no provider to choose at all.
$("visible-provider-list").addEventListener("change", (event) => {
  const box = event.target.closest(".provider-show");
  if (!box) return;
  const ids = providerCatalogIds();
  const shown = ids.filter((provider) => providerIsShown(provider));
  const provider = box.value;
  if (box.checked) {
    if (!shown.includes(provider)) shown.push(provider);
  } else {
    const remaining = shown.filter((item) => item !== provider);
    if (!remaining.length) {
      box.checked = true;
      showNotice(t("settings.models.providerMinimum"));
      return;
    }
    shown.length = 0;
    shown.push(...remaining);
  }
  // Every provider shown is stored as the empty default, so the value stays
  // canonical when the checkbox is ticked back on.
  visibleProviders =
    shown.length === ids.length
      ? []
      : ids.filter((item) => shown.includes(item));
  updateProviderRowState(box);
  applyProviderVisibility();
});
$("visible-models-provider-search").addEventListener(
  "input",
  applyVisibleProvidersFilter,
);
function applyVisibleModelsFilter() {
  const rows = Array.from(
    $("visible-models-list").querySelectorAll(".visible-model-row"),
  );
  const term = $("visible-models-search").value.trim().toLowerCase();
  let shown = 0;
  rows.forEach((row) => {
    const match = !term || (row.dataset.search || "").includes(term);
    row.hidden = !match;
    if (match) shown += 1;
  });
  const noMatch = $("visible-models-list").querySelector(".models-no-match");
  if (noMatch) noMatch.hidden = shown > 0;
}
function renderVisibleModels(provider, models) {
  const list = $("visible-models-list");
  const entries = (models || [])
    .map((model) => {
      const id = String(model.id || model);
      return { id, name: String(model.name || id) };
    })
    .filter((entry) => entry.id);
  visibleModelsList = entries;
  visibleModelsRenderedProvider = provider;
  if (!entries.length) {
    const message = visibleModelsError || t("settings.models.empty");
    list.innerHTML = `<p class="hint models-empty">${escapeHtml(message)}</p>`;
    $("visible-models-status").textContent = "";
    $("visible-models-status").classList.remove("restricted");
    return;
  }
  const allowedIds = visibleModelIds(provider);
  // Count only saved ids the provider still lists, so a stale id that the API
  // no longer returns is not reported as "shown" when no row is actually ticked.
  const listedIds = new Set(entries.map((entry) => entry.id));
  const chosen = new Set(
    allowedIds
      ? allowedIds.filter((id) => listedIds.has(id))
      : entries.map((entry) => entry.id),
  );
  list.innerHTML =
    entries.map((entry) => modelRowMarkup(entry, chosen.has(entry.id))).join("") +
    `<p class="hint models-empty models-no-match" hidden>${escapeHtml(t("settings.models.noMatch"))}</p>`;
  visibleModelsStatus(provider, entries.length, chosen.size);
  if ($("visible-models-search").value.trim()) applyVisibleModelsFilter();
}
function storeVisibleModels() {
  const boxes = Array.from(
    $("visible-models-list").querySelectorAll('input[type="checkbox"]'),
  );
  if (!boxes.length) return;
  // Save against the provider the checkboxes were rendered for: a list that
  // arrived for another provider must never be stored as this one's shortlist.
  const provider = visibleModelsRenderedProvider;
  if (!provider || provider !== $("visible_models_provider").value) return;
  boxes.forEach((box) => {
    const row = box.closest(".visible-model-row");
    if (!row) return;
    row.classList.toggle("hidden-model", !box.checked);
    const state = row.querySelector(".visible-model-state");
    if (state) state.textContent = visibleModelStateLabel(box.checked);
  });
  const chosen = boxes.filter((box) => box.checked).map((box) => box.value);
  // Every model checked is stored as "no restriction" so a model the provider
  // adds later shows up without editing this list again.
  if (chosen.length === boxes.length) delete visibleModels[provider];
  else visibleModels[provider] = chosen;
  visibleModelsStatus(provider, boxes.length, chosen.length);
}
async function loadVisibleModels() {
  const provider = $("visible_models_provider").value;
  const generation = ++visibleModelsRequest;
  $("visible-models-status").textContent = t("model.fetching");
  try {
    const response = await fetch(
      `/api/models?provider=${encodeURIComponent(provider)}`,
    );
    const data = await response.json().catch(() => ({}));
    // Another provider is selected by now (a settings reload or the user), so
    // this answer is stale: rendering it would save ids under the wrong one.
    if (generation !== visibleModelsRequest) return;
    if ($("visible_models_provider").value !== provider) return;
    if (!response.ok && !Array.isArray(data.models)) {
      throw new Error(data.error || t("settings.models.loadFailed"));
    }
    visibleModelsError = "";
    renderVisibleModels(provider, data.models || []);
  } catch (error) {
    if (generation !== visibleModelsRequest) return;
    visibleModelsError = error.message || t("settings.models.loadFailed");
    $("visible-models-list").innerHTML = `<p class="hint models-empty">${escapeHtml(visibleModelsError)}</p>`;
    $("visible-models-status").textContent = "";
    $("visible-models-status").classList.remove("restricted");
    visibleModelsList = [];
    visibleModelsRenderedProvider = "";
  }
}
// The status badge, row chips and empty/error text are built from t(), so a
// language switch must rebuild them without discarding ticks the user has not
// saved.
function refreshVisibleModelsLanguage() {
  const list = $("visible-models-list");
  const boxes = Array.from(list.querySelectorAll('input[type="checkbox"]'));
  boxes.forEach((box) => {
    const state = box
      .closest(".visible-model-row")
      ?.querySelector(".visible-model-state");
    if (state) state.textContent = visibleModelStateLabel(box.checked);
  });
  if (boxes.length && visibleModelsRenderedProvider) {
    visibleModelsStatus(
      visibleModelsRenderedProvider,
      boxes.length,
      boxes.filter((box) => box.checked).length,
    );
    const noMatch = list.querySelector(".models-no-match");
    if (noMatch) noMatch.textContent = t("settings.models.noMatch");
    return;
  }
  const hint = list.querySelector("p.hint.models-empty:not(.models-no-match)");
  if (hint) hint.textContent = visibleModelsError || t("settings.models.empty");
}
$("visible_models_provider").addEventListener("change", () => {
  // The search belongs to the previous provider's list.
  $("visible-models-search").value = "";
  loadVisibleModels();
});
$("visible-models-reload").addEventListener("click", loadVisibleModels);
$("visible-models-search").addEventListener("input", applyVisibleModelsFilter);
$("visible-models-all").addEventListener("click", () => {
  const provider = visibleModelsRenderedProvider;
  if (!provider) return;
  delete visibleModels[provider];
  renderVisibleModels(provider, visibleModelsList);
});
$("visible-models-none").addEventListener("click", () => {
  const provider = visibleModelsRenderedProvider;
  if (!provider || !visibleModelsList.length) return;
  // An empty list is a real restriction (show no model), not "no restriction".
  visibleModels[provider] = [];
  renderVisibleModels(provider, visibleModelsList);
});
$("visible-models-list").addEventListener("change", storeVisibleModels);
function updateChatModelOptions(models, selected = "") {
  const select = $("chat-model-select");
  chatSelectedProvider = chatModelsProvider;
  // Remember every id/name we are shown (even ones the shortlist hides) so a
  // chat divider can still show the friendly name of a hidden model.
  (models || []).forEach((model) => {
    const id = model && model.id ? model.id : model;
    if (id) chatModelNameById.set(String(id), String((model && model.name) || id));
  });
  const listed = filterChatModels(chatModelsProvider, models);
  const choices = listed?.length ? listed : [];
  if (!choices.length) {
    select.innerHTML = `<option value="${escapeHtml(selected)}">${escapeHtml(selected || t("model.none"))}</option>`;
    select.value = selected;
    currentChatModels = [];
    currentChatSelected = selected;
    refreshModelDividers();
    updateChatModelButton();
    if (!$("chat-model-menu").hidden) rebuildChatModelMenu();
    return;
  }
  select.innerHTML = choices
    .map(
      (model) =>
        `<option value="${escapeHtml(model.id || model)}">${escapeHtml(model.name || model.id || model)}</option>`,
    )
    .join("");
  const selectedIsListed =
    selected && choices.some((model) => (model.id || model) === selected);
  if (selected && !selectedIsListed) {
    // Keep the configured model selectable even when the provider's list
    // does not include it, so sending never silently switches models.
    select.insertAdjacentHTML(
      "beforeend",
      `<option value="${escapeHtml(selected)}">${escapeHtml(selected)}</option>`,
    );
  }
  if (selected) select.value = selected;
  currentChatModels = choices;
  currentChatSelected = select.value;
  refreshModelDividers();
  updateChatModelButton();
  if (!$("chat-model-menu").hidden) rebuildChatModelMenu();
}
async function refreshChatModelGroups() {
  const generation = ++chatModelGroupsRequest;
  const active = chatModelsProvider || $("provider").value || "openai";
  const catalog = Object.keys(PROVIDER_LABELS_WEB);
  const candidates = visibleChatProviders({
    activeProvider: active,
    visibleProviders,
    keyProviders,
    catalog,
  });
  const groups = await Promise.all(
    candidates.map(async (provider) => {
      let models = null;
      if (provider === chatModelsProvider && currentChatModelsAll.length) {
        models = currentChatModelsAll;
      } else {
        try {
          const response = await fetch(
            `/api/models?provider=${encodeURIComponent(provider)}`,
          );
          const data = await response.json().catch(() => ({}));
          if (Array.isArray(data.models)) models = data.models;
        } catch (_error) {
          models = null;
        }
      }
      if (!Array.isArray(models)) return null;
      const listed = filterChatModels(provider, models)
        .map((model) => {
          const id = String(model?.id || model || "");
          return { id, name: String(model?.name || id) };
        })
        .filter((entry) => entry.id);
      if (provider === chatSelectedProvider) {
        const selected = $("chat-model-select")?.value || currentChatSelected;
        if (selected && !listed.some((entry) => entry.id === selected)) {
          listed.unshift({ id: selected, name: selected });
        }
      }
      if (!listed.length) return null;
      return {
        provider,
        label: PROVIDER_LABELS_WEB[provider] || provider,
        models: listed,
        rawModels: models,
      };
    }),
  );
  if (generation !== chatModelGroupsRequest) return;
  chatModelGroupsCache = groups.filter(Boolean);
  if ($("chat-model-menu") && !$("chat-model-menu").hidden) {
    rebuildChatModelMenu();
  }
}
async function chooseChatModel(provider, modelId) {
  const model = String(modelId || "");
  if (!model) return false;
  const select = $("chat-model-select");
  const currentProvider = chatSelectedProvider || chatModelsProvider;
  if (!provider || provider === currentProvider) {
    if (
      !Array.from(select.options).some((option) => option.value === model)
    ) {
      select.insertAdjacentHTML(
        "beforeend",
        `<option value="${escapeHtml(model)}">${escapeHtml(model)}</option>`,
      );
    }
    if (select.value !== model) {
      select.value = model;
      select.dispatchEvent(new Event("change", { bubbles: true }));
    }
    updateChatModelButton();
    return true;
  }
  try {
    const response = await fetch("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider, model }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      showNotice(data.error || t("notice.settingsSaveFailed"), true);
      return false;
    }
  } catch (error) {
    showNotice(t("notice.settingsSaveFailed"), true);
    return false;
  }
  const group = chatModelGroupsCache.find((item) => item.provider === provider);
  // A request started for the previous provider may still be in flight. The
  // cached-group path does not call fetchModels(), so invalidate it here.
  modelsRequestGeneration += 1;
  chatModelsProvider = provider;
  chatSelectedProvider = provider;
  if (
    $("provider") &&
    Array.from($("provider").options).some((option) => option.value === provider)
  ) {
    $("provider").value = provider;
  }
  activeProvider = provider;
  getConnectionState().provider = provider;
  if (group?.rawModels?.length) {
    currentChatModelsAll = group.rawModels;
    updateChatModelOptions(currentChatModelsAll, model);
  } else {
    await fetchModels(provider, model);
  }
  select.dispatchEvent(new Event("change", { bubbles: true }));
  updateChatModelButton();
  await refreshConnectionState();
  return true;
}
function applyChatMeta(settings) {
  if ("thinking_level" in settings) {
    $("chat-thinking-level").value = settings.thinking_level ?? "off";
    updateChatModelButton();
  }
  if (Array.isArray(settings.available_skills)) {
    setAvailableSkills(settings.available_skills);
  }
  if (Array.isArray(settings.skills)) {
    setDefaultSkills(settings.skills.map(String));
  }
  if (getPendingSkill() && !getAvailableSkills().includes(getPendingSkill())) {
    clearPendingSkill();
  }
  if (settings.provider) {
    getConnectionState().provider = settings.provider;
    chatModelsProvider = settings.provider;
  }
  updateGeminiToolsVisibility();
  if (settings.visible_models && typeof settings.visible_models === "object") {
    visibleModels = { ...settings.visible_models };
  }
  if (Array.isArray(settings.visible_providers)) {
    visibleProviders = settings.visible_providers.map(String);
  }
  if (Array.isArray(settings.key_providers)) {
    keyProviders = settings.key_providers.map(String);
  }
  updateChatModelOptions([], settings.model ?? "");
}
async function loadChatMeta() {
  try {
    const r = await fetch("/api/settings");
    const s = await r.json();
    // The scheduled jobs form is usable before Settings is opened, so its
    // provider list must not wait for that visit to learn the full catalog.
    rememberProviderCatalog(s.providers);
    updateScheduleProviderOptions(getCurrentScheduleProvider());
    applyChatMeta(s);
    await fetchModels(s.provider ?? "openai", s.model ?? "");
    void refreshChatModelGroups();
    await refreshConnectionState();
    context.refresh();
  } catch (e) {
    updateChatModelOptions([], t("chatModel.notConnected"));
    setConnectionState(
      false,
      t("chatModel.notConnected"),
      t("status.settingsLoadFailed"),
    );
  }
}
function updateApiKeyHint(provider) {
  const label = PROVIDER_LABELS_WEB[provider] || provider;
  const has = keyProviders.includes(provider);
  $("api_key").placeholder = has
    ? t("apiKey.hasPlaceholder", { provider: label })
    : t("apiKey.missingPlaceholder", { provider: label });
  $("api_key_hint").textContent = has
    ? t("apiKey.hasHint", { provider: label })
    : t("apiKey.missingHint", { provider: label });
}
function updateDiscordTokenHint() {
  $("discord_token_hint").textContent = hasDiscordToken
    ? t("settings.discordTokenHintHas")
    : t("settings.discordTokenHintMissing");
}
let settingsLoadGeneration = 0;
let agentsMdLoadGeneration = 0;
async function loadAgentsMd() {
  const content = $("agents_md_content");
  if (!content) return;
  const generation = ++agentsMdLoadGeneration;
  try {
    const response = await fetch("/api/agents-md");
    if (!response.ok) throw new Error(`${response.status}`);
    const data = await response.json();
    if (generation !== agentsMdLoadGeneration) return;
    content.value = typeof data.content === "string" ? data.content : "";
  } catch (error) {
    if (generation !== agentsMdLoadGeneration) return;
    content.value = "";
  }
}
async function loadSettings() {
  const generation = ++settingsLoadGeneration;
  // Invalidate option fetches started by an older settings load before they
  // can repaint a picker while this response is pending.
  modelsRequestGeneration += 1;
  memoryPanel.cancelModelRefresh();
  fallbackModelsRequestGeneration += 1;
  let s;
  try {
    const r = await fetch("/api/settings");
    // An expired session answers with HTML, which json() would fail on; report
    // the status instead of an unhandled rejection.
    if (!r.ok) throw new Error(`${r.status}`);
    s = await r.json();
    if (generation !== settingsLoadGeneration) return;
  } catch (error) {
    showNotice(t("settings.loadFailed", { error: error.message }), true);
    return;
  }
  // The provider selectors and Base URL defaults come from the catalog, so
  // they must be in place before the saved provider is selected below.
  applyProviderCatalog(s.providers);
  setAvailableSkills(s.available_skills || []);
  setDefaultSkills(Array.isArray(s.skills) ? s.skills.map(String) : []);
  const connection = getConnectionState();
  connection.provider = s.provider ?? connection.provider;
  updateGeminiToolsVisibility();
  if (getPendingSkill() && !getAvailableSkills().includes(getPendingSkill())) {
    clearPendingSkill();
  }
  $("agent_name").value = s.agent_name ?? "Mux";
  $("agent_role").value = s.agent_role ?? "A versatile AI assistant";
  $("response_language").value = s.response_language ?? "auto";
  $("response_style").value = s.response_style ?? "Friendly, concise, and clear";
  $("use_markdown").checked = s.use_markdown !== false;
  $("ask_clarifying_questions").checked = s.ask_clarifying_questions !== false;
  $("agents_md_enabled").checked = s.agents_md_enabled !== false;
  void loadAgentsMd();
  if (mcpPanel) void mcpPanel.load(s.mcp_servers || {});
  if ($("agent_tool_timeout"))
    $("agent_tool_timeout").value = s.agent_tool_timeout ?? 120;
  // The rows come from the registry-backed endpoint, so a newly registered tool
  // appears here without a second list to maintain; a failed fetch only costs
  // this card, not the rest of the form.
  try {
    await renderToolApprovalPolicies(s.tool_approval_policies);
    if (generation !== settingsLoadGeneration) return;
  } catch (error) {
    if (generation !== settingsLoadGeneration) return;
    showNotice(
      t("settings.toolApprovalsLoadFailed", { error: error.message }),
      true,
    );
  }
  if (generation !== settingsLoadGeneration) return;
  visibleModels =
    s.visible_models && typeof s.visible_models === "object"
      ? { ...s.visible_models }
      : {};
  visibleProviders = Array.isArray(s.visible_providers)
    ? s.visible_providers.map(String)
    : [];
  const modelsPanelProvider = resolveSettingsProvider(s.provider);
  const modelsPanelChanged =
    $("visible_models_provider").value !== modelsPanelProvider;
  $("visible_models_provider").value = modelsPanelProvider;
  renderVisibleProviders();
  if (modelsPanelChanged) {
    // The rendered list belongs to the previous provider, so drop it instead
    // of showing (or saving) those ids for this one.
    visibleModelsList = [];
    visibleModelsRenderedProvider = "";
    $("visible-models-list").innerHTML = "";
    $("visible-models-status").textContent = "";
    if (getActiveSettingsSection() === "models") loadVisibleModels();
  } else if (visibleModelsList.length) {
    renderVisibleModels(modelsPanelProvider, visibleModelsList);
  }
  keyProviders = Array.isArray(s.key_providers) ? s.key_providers : [];
  authPanel.setCustomKeys(s.custom_api_keys);
  $("provider").value = resolveSettingsProvider(s.provider);
  // A custom provider has no default endpoint: leave the field empty so the
  // user fills in its Base URL instead of silently showing the OpenAI host.
  $("base_url").value = resolveSettingsBaseUrl(s, PROVIDER_BASE_URLS);
  activeProvider = $("provider").value;
  const loadedBase = $("base_url").value.trim().replace(/\/+$/, "");
  // A masked Base URL still carries credentials on the server; remembering it
  // as this provider's URL would send the mask back on the next provider switch.
  if (
    loadedBase &&
    !loadedBase.includes("••") &&
    loadedBase !== (PROVIDER_BASE_URLS[activeProvider] ?? "")
  ) {
    customBaseUrls[activeProvider] = loadedBase;
  }
  $("system_prompt").value = s.system_prompt ?? "";
  const skillsSelect = $("skills");
  skillsSelect.innerHTML = "";
  (s.available_skills || []).forEach((skill) => {
    const option = document.createElement("option");
    option.value = skill.name;
    option.textContent = skill.name;
    option.selected = Array.isArray(s.skills) && s.skills.includes(skill.name);
    skillsSelect.appendChild(option);
  });
  $("temperature").value = s.temperature ?? 0.7;
  $("max_tokens").value = s.max_tokens ?? 2048;
  $("top_p").value = s.top_p ?? 1;
  $("thinking_level").value = s.thinking_level ?? "off";
  $("chat-thinking-level").value = s.thinking_level ?? "off";
  $("stream").checked = !!s.stream;
  $("fallback_enabled").checked = !!s.fallback_enabled;
  $("fallback_provider_select").value = s.fallback_provider ?? "openai";
  // Filter both Connection provider selects now that their saved values are in
  // place; the filter keeps the active value even when it was hidden.
  applyProviderVisibility();
  geminiLive.applyMeta(s);
  $("discord_enabled").checked = !!s.discord_enabled;
  $("machine_access").checked = s.machine_access !== false;
  $("discord_prefix").value = s.discord_prefix ?? "!ai";
  $("discord_allowed_channels").value = Array.isArray(
    s.discord_allowed_channels,
  )
    ? s.discord_allowed_channels.join(", ")
    : s.discord_allowed_channels || "";
  $("discord_allowed_users").value = Array.isArray(s.discord_allowed_users)
    ? s.discord_allowed_users.join(", ")
    : s.discord_allowed_users || "";
  const memory = s.memory || {};
  $("memory_enabled").checked = memory.enabled !== false;
  $("memory_schedule").value = memory.schedule || "0 3 * * *";
  $("memory_window_end").value = memory.window_end || "06:00";
  $("memory_lookback").value = memory.lookback_days ?? 7;
  $("memory_threshold").value = memory.threshold ?? 0.65;
  $("memory_idle").value = memory.idle_minutes ?? 15;
  $("memory_max_items").value = memory.max_items ?? 25;
  $("memory_max_entries").value = memory.max_entries ?? 200;
  $("memory_retrieval").checked = memory.retrieval !== false;
  $("memory_retrieval_items").value = memory.retrieval_items ?? 4;
  $("memory_retrieval_chars").value = memory.retrieval_chars ?? 800;
  $("memory_include_locked").checked = !!memory.include_locked;
  $("memory_llm").checked = memory.llm !== false;
  $("memory_provider").value = memory.provider || "";
  $("memory_model").value = memory.model || "";
  $("memory_fallback_model").value = memory.fallback_model || "";
  $("memory_base_url").value = memory.base_url || "";
  const update = s.update || {};
  $("update_auto_check").checked = update.auto_check !== false;
  $("update_idle_minutes").value = update.idle_minutes ?? 30;
  $("update_idle_minutes").disabled = !$("update_auto_check").checked;
  // The Memory panel shows the detected capabilities and paths; a status read
  // fills them without waiting for the user to open the Memory page.
  fetch("/api/memory/status")
    .then((response) => (response.ok ? response.json() : null))
    .then((status) => {
      if (status) memoryPanel.renderStatus(status);
    })
    .catch(() => {});
  $("discord_token").value = "";
  hasDiscordToken = !!s.has_discord_token;
  updateDiscordTokenHint();
  updateFallbackModelOptions([], s.fallback_model ?? "");
  $("api_key").value = "";
  updateApiKeyHint($("provider").value);
  await fetchModels($("provider").value, s.model ?? "");
  if (generation !== settingsLoadGeneration) return;
  await memoryPanel.refreshModelOptions($("memory_provider").value);
  if (generation !== settingsLoadGeneration) return;
  await fetchFallbackModels(
    $("fallback_provider_select").value,
    s.fallback_model ?? "",
  );
  if (generation !== settingsLoadGeneration) return;
  updateRanges();
}
function updateRanges() {
  $("temp-label").textContent = $("temperature").value;
  $("temperature-value").textContent = $("temperature").value;
  $("top-label").textContent = $("top_p").value;
  $("top_p-value").textContent = $("top_p").value;
}
$("temperature").addEventListener("input", updateRanges);
$("top_p").addEventListener("input", updateRanges);

// Tool approval policies: the Settings page is the only place a user can set
// them, because the agent itself is not allowed to change its own gates.
let toolDefinitions = [];

async function renderToolApprovalPolicies(policies) {
  const list = $("tool-approvals-list");
  if (!list) return;
  if (!toolDefinitions.length) {
    const response = await fetch("/api/tools");
    if (!response.ok) throw new Error(`${response.status}`);
    const data = await response.json();
    // An alias answers for its canonical tool and ask_user only pauses the
    // chat, so a policy for either would never be consulted.
    toolDefinitions = (data.tools || []).filter(
      (tool) => tool && tool.name && !tool.alias_for && tool.name !== "ask_user",
    );
  }
  list.innerHTML = "";
  toolDefinitions.forEach((tool) => {
    const label = document.createElement("label");
    const caption = document.createElement("span");
    caption.textContent = tool.name;
    const select = document.createElement("select");
    select.dataset.toolPolicy = tool.name;
    [
      ["default", "settings.toolPolicyDefault"],
      ["always", "settings.toolPolicyAlways"],
      ["never", "settings.toolPolicyNever"],
    ].forEach(([value, key]) => {
      const option = document.createElement("option");
      option.value = value;
      // Tagged so a language switch relabels the options without rebuilding the
      // rows, which would discard a choice the user has not saved yet.
      option.dataset.i18n = key;
      option.textContent = t(key);
      select.appendChild(option);
    });
    const saved = (policies || {})[tool.name];
    select.value = saved === "always" || saved === "never" ? saved : "default";
    // One row per tool: name and policy. The deadline is set once for every
    // tool by the field above, so the list stays even and easy to scan.
    label.append(caption, select);
    list.appendChild(label);
  });
}

function collectToolApprovalPolicies() {
  const policies = {};
  $("tool-approvals-list")
    .querySelectorAll("select[data-tool-policy]")
    .forEach((select) => {
      // "default" is the absence of a policy, so it is not written back and the
      // stored map stays limited to the tools the user actually changed.
      if (select.value !== "default") {
        policies[select.dataset.toolPolicy] = select.value;
      }
    });
  return policies;
}

function numberValue(id, fallback) {
  const raw = $(id).value.trim();
  if (!raw) return fallback;
  const value = Number(raw);
  return Number.isFinite(value) ? value : fallback;
}
function collectSettingsBody() {
  return {
    agent_name: $("agent_name").value,
    agent_role: $("agent_role").value,
    response_language: $("response_language").value,
    response_style: $("response_style").value,
    use_markdown: $("use_markdown").checked,
    ask_clarifying_questions: $("ask_clarifying_questions").checked,
    agents_md_enabled: $("agents_md_enabled").checked,
    provider: $("provider").value,
    model: currentModel(),
    visible_models: visibleModels,
    visible_providers: visibleProviders,
    base_url: $("base_url").value,
    system_prompt: $("system_prompt").value,
    skills: Array.from($("skills").selectedOptions).map((option) => option.value),
    api_key: $("api_key").value,
    temperature: Number($("temperature").value),
    top_p: Number($("top_p").value),
    max_tokens: Number($("max_tokens").value),
    thinking_level: $("thinking_level").value,
    stream: $("stream").checked,
    fallback_enabled: $("fallback_enabled").checked,
    fallback_provider: $("fallback_provider_select").value,
    fallback_model: $("fallback_model_select").value,
    gemini_live_model: $("gemini-live-model").value,
    gemini_agent: $("gemini-agent").value,
    gemini_decision_model: $("gemini-decision-model").value,
    discord_enabled: $("discord_enabled").checked,
    discord_token: $("discord_token").value,
    discord_prefix: $("discord_prefix").value,
    discord_allowed_channels: $("discord_allowed_channels").value,
    discord_allowed_users: $("discord_allowed_users").value,
    machine_access: $("machine_access").checked,
    tool_approval_policies: collectToolApprovalPolicies(),
    // The per-tool deadlines are not editable from the page any more, so the
    // key is left out of the payload: saving settings keeps whatever the server
    // already has instead of overwriting it with an empty map.
    agent_tool_timeout: numberValue("agent_tool_timeout", 120),
    update: {
      auto_check: $("update_auto_check").checked,
      idle_minutes: numberValue("update_idle_minutes", 30),
    },
    memory: {
      enabled: $("memory_enabled").checked,
      schedule: $("memory_schedule").value.trim(),
      window_end: $("memory_window_end").value.trim() || "06:00",
      lookback_days: numberValue("memory_lookback", 7),
      threshold: numberValue("memory_threshold", 0.65),
      idle_minutes: numberValue("memory_idle", 15),
      max_items: numberValue("memory_max_items", 25),
      max_entries: numberValue("memory_max_entries", 200),
      retrieval: $("memory_retrieval").checked,
      retrieval_items: numberValue("memory_retrieval_items", 4),
      retrieval_chars: numberValue("memory_retrieval_chars", 800),
      include_locked: $("memory_include_locked").checked,
      llm: $("memory_llm").checked,
      provider: $("memory_provider").value,
      model: $("memory_model").value.trim(),
      fallback_model: $("memory_fallback_model").value.trim(),
      base_url: $("memory_base_url").value.trim(),
    },
  };
}
$("save").addEventListener("click", async () => {
  if ($("save").disabled) return;
  const body = collectSettingsBody();
  const apiKey = body.api_key.trim();
  // Snapshot the shortlist so the chat picker is only refetched (a network
  // call) when this save actually changed it.
  const shortlistBefore = JSON.stringify(body.visible_models || {});
  const restoreSaveButton = () => {
    $("save").disabled = false;
    $("save").textContent = t("settings.save");
  };
  $("save").disabled = true;
  try {
    if (apiKey && apiKey !== "••••••••") {
      $("save").textContent = t("notice.testing");
      const testResponse = await fetch("/api/settings/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const testData = await testResponse.json();
      if (!testResponse.ok || !testData.ok) {
        showNotice(
          t("notice.testFailed", {
            error: testData.error || t("notice.settingsSaveFailed"),
          }),
          true,
        );
        return;
      }
    }
    const r = await fetch("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    let result = {};
    try {
      result = await r.json();
    } catch (_error) {
      result = {};
    }
    // The server explains why a save was rejected (invalid cron, bad Discord
    // IDs); showing "Could not save" alone hides the fixable detail.
    showNotice(
      r.ok
        ? t("notice.settingsSaved")
        : result.error || t("notice.settingsSaveFailed"),
      !r.ok,
    );
    if (r.ok) {
      await loadSettings();
      // The auto-check state line is built from /api/update, so it must pick up
      // a changed idle time right after the save.
      await updatePanel.load({ quiet: true });
      applyChatMeta({
        thinking_level: $("thinking_level").value,
        model: $("model_select").value === "__custom__"
          ? $("model_custom").value.trim()
          : $("model_select").value,
      });
      // applyChatMeta just cleared the picker, so restore it. Only hit the
      // network when this save changed the shortlist; otherwise re-render from
      // the cached full list (the provider-change handler already fetched it).
      if (shortlistBefore !== JSON.stringify(visibleModels)) {
        await fetchModels($("provider").value, currentModel());
      } else {
        updateChatModelOptions(currentChatModelsAll, currentModel());
      }
      await refreshChatModelGroups();
      await refreshConnectionState();
    }
  } catch (error) {
    showNotice(t("notice.settingsSaveFailed"), true);
  } finally {
    restoreSaveButton();
  }
});
$("test").addEventListener("click", async () => {
  $("test").disabled = true;
  $("test").textContent = t("notice.testing");
  try {
    // Send the form values so an API key that is typed but not saved yet
    // can still be tested.
    const r = await fetch("/api/settings/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(collectSettingsBody()),
    });
    const data = await r.json();
    showNotice(
      data.ok
        ? t("notice.testSuccess", { answer: data.answer })
        : t("notice.testFailed", { error: data.error }),
      !data.ok,
    );
    await refreshConnectionState();
  } catch (error) {
    showNotice(t("notice.testFailed", { error: error.message }), true);
  } finally {
    $("test").disabled = false;
    $("test").textContent = t("settings.test");
  }
});
$("reset").addEventListener("click", async () => {
  if (
    !(await confirmDialog({
      title: t("common.confirmTitle"),
      text: t("notice.resetConfirm"),
      confirmLabel: t("common.confirm"),
    }))
  )
    return;
  await fetch("/api/settings/reset", { method: "POST" });
  await loadSettings();
  void refreshChatModelGroups();
  showNotice(t("notice.resetDone"));
});
// Host AGENTS.md editor: content is saved on its own so a main settings
// save never writes back a stale copy over an edit the agent made.
$("save-agents-md").addEventListener("click", async () => {
  const button = $("save-agents-md");
  if (button.disabled) return;
  button.disabled = true;
  try {
    const response = await fetch("/api/agents-md", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content: $("agents_md_content").value }),
    });
    let data = {};
    try {
      data = await response.json();
    } catch (_error) {
      data = {};
    }
    if (!response.ok) {
      showNotice(data.error || t("settings.agentsMdSaveFailed"), true);
      return;
    }
    showNotice(t("settings.agentsMdSaved"));
  } catch (error) {
    showNotice(t("settings.agentsMdSaveFailed"), true);
  } finally {
    button.disabled = false;
  }
});
  // Skills CRUD: create, edit/load, update and delete custom skills.
  $("create-skill").addEventListener("click", async () => {
    const button = $("create-skill");
    if (button.disabled) return;
    const name = $("new-skill-name").value.trim();
    const description = $("new-skill-description").value.trim();
    const content = $("new-skill-content").value.trim();
    if (!name || !content) return;
    if (!description) {
      showNotice(t("settings.newSkillDescriptionRequired"), true);
      $("new-skill-description").focus();
      return;
    }
    button.disabled = true;
    try {
      const r = await fetch("/api/skills", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, description, content }),
      });
      if (!r.ok) {
        const data = await r.json();
        showNotice(data.error || t("settings.createSkillFailed"), true);
        return;
      }
      $("new-skill-name").value = "";
      $("new-skill-description").value = "";
      $("new-skill-content").value = "";
      await loadSettings();
      showNotice(t("settings.createSkillDone"));
    } catch (error) {
      showNotice(t("settings.createSkillFailed"), true);
    } finally {
      button.disabled = false;
    }
  });
  $("skills").addEventListener("change", async () => {
    const name = $("skills").value;
    if (!name) return;
    const response = await fetch(`/api/skills/${encodeURIComponent(name)}`);
    if (!response.ok) return;
    const data = await response.json();
    if ($("skills").value !== name) return;
    $("new-skill-name").value = data.name;
    $("new-skill-description").value = data.description || "";
    $("new-skill-content").value = data.content;
  });
  $("update-skill").addEventListener("click", async () => {
    const button = $("update-skill");
    if (button.disabled) return;
    const name = $("skills").value;
    if (!name) return;
    button.disabled = true;
    try {
      const response = await fetch(`/api/skills/${encodeURIComponent(name)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          description: $("new-skill-description").value,
          content: $("new-skill-content").value,
        }),
      });
      if (!response.ok) throw new Error("skill update failed");
      showNotice(t("settings.skillSaved"));
    } catch (error) {
      showNotice(t("settings.createSkillFailed"), true);
    } finally {
      button.disabled = false;
    }
  });
  $("delete-skill").addEventListener("click", async () => {
    const button = $("delete-skill");
    if (button.disabled) return;
    const name = $("skills").value;
    if (!name) return;
    if (
      !(await confirmDialog({
        title: t("common.confirmTitle"),
        text: t("settings.deleteSkillConfirm"),
        confirmLabel: t("common.confirm"),
      }))
    )
      return;
    button.disabled = true;
    try {
      const response = await fetch(`/api/skills/${encodeURIComponent(name)}`, { method: "DELETE" });
      if (response.ok) {
        await loadSettings();
        $("new-skill-name").value = "";
        $("new-skill-description").value = "";
        $("new-skill-content").value = "";
        showNotice(t("settings.skillDeleted"));
      } else {
        throw new Error("skill delete failed");
      }
    } catch (error) {
      showNotice(t("settings.createSkillFailed"), true);
    } finally {
      button.disabled = false;
    }
  });
  function modelLabel(id) {
    const value = String(id || "");
    if (!value) return "";
    const cached = chatModelNameById.get(value);
    if (cached) return cached;
    const match = currentChatModels.find(
      (model) => (model.id || model) === value,
    );
    return match ? String(match.name || match.id || match) : value;
  }
  return {
    loadSettings,
    loadChatMeta,
    applyChatMeta,
    collectSettingsBody,
    fetchModels,
    updateChatModelOptions,
    updateFallbackModelOptions,
    visibleModelIds,
    loadVisibleModels,
    renderVisibleProviders,
    refreshVisibleModelsLanguage,
    updateApiKeyHint,
    updateDiscordTokenHint,
    refreshModelStatus() {
      setModelStatus(modelStatus.key, modelStatus.vars, modelStatus.title);
    },
    refreshChatModelOptions() {
      updateChatModelOptions(currentChatModels, currentChatSelected);
    },
    refreshFallbackModelOptions() {
      updateFallbackModelOptions(currentFallbackModels, currentFallbackSelected);
    },
    modelLabel,
    chatModelGroups() {
      return chatModelGroupsCache;
    },
    chatSelection() {
      return {
        provider: chatSelectedProvider || chatModelsProvider,
        model: $("chat-model-select")?.value || "",
      };
    },
    chooseChatModel,
    setChatSelected(value) {
      currentChatSelected = value;
    },
    currentProvider() {
      return activeProvider;
    },
    chatModelsAll() {
      return currentChatModelsAll;
    },
    modelOptions(provider) {
      return MODEL_OPTIONS[provider]?.models || [];
    },
  };
}
