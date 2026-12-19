/** Normalize provider settings at the boundary before they reach form controls. */
/** @param {unknown} provider */
export function resolveSettingsProvider(provider) {
  return typeof provider === "string" && provider ? provider : "openai";
}

/** @param {{base_url?: string|null, provider?: unknown}} settings @param {Record<string, string>} providerBaseUrls */
export function resolveSettingsBaseUrl(settings, providerBaseUrls) {
  if (settings.base_url) return settings.base_url;
  const provider = resolveSettingsProvider(settings.provider);
  // A provider with no catalog endpoint (custom, Azure, Vertex AI, Cloudflare,
  // a RunPod endpoint...) gets an empty field: the user supplies the URL
  // instead of inheriting another provider's host.
  return providerBaseUrls[provider] ?? "";
}

/** @param {unknown} name @returns {name is string} */
export function isConversationalLiveModel(name) {
  return typeof name === "string" && Boolean(name) && !/transcribe|translate/i.test(name);
}

/** @param {unknown} models @param {string} [defaultModel] @param {string} [current] */
export function liveModelChoices(models, defaultModel = "", current = "") {
  const catalog = (Array.isArray(models) ? models : []).filter(isConversationalLiveModel);
  const names = [...catalog];
  if (isConversationalLiveModel(defaultModel) && !names.includes(defaultModel)) names.unshift(defaultModel);
  if (current && !names.includes(current) && catalog.length === 0 && isConversationalLiveModel(current)) names.unshift(current);
  return names;
}

const SELECTED_MODELS_STORAGE_KEY = "ai-control-center-selected-models";

/** Keep a browser-local model choice for each provider. */
/** @param {{getCurrentModel?: () => string, storage?: Pick<Storage, "getItem" | "setItem"> | null}} [options] */
export function createSelectedModels({ getCurrentModel, storage = null } = {}) {
  /** @returns {Record<string, string>} */
  function load() {
    try {
      const savedStorage = storage || globalThis.localStorage;
      const raw = JSON.parse(savedStorage.getItem(SELECTED_MODELS_STORAGE_KEY) || "{}");
      if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
      /** @type {Record<string, string>} */
      const saved = {};
      Object.entries(raw).forEach(([provider, model]) => {
        if (typeof model === "string" && model.trim()) saved[provider] = model.trim();
      });
      return saved;
    } catch (error) {
      return {};
    }
  }

  const selectedModels = load();

  /** @param {string} provider */
  function rememberSelectedModel(provider) {
    const model = getCurrentModel?.();
    if (!provider || !model || model === "__custom__") return;
    if (selectedModels[provider] === model) return;
    selectedModels[provider] = model;
    try {
      const savedStorage = storage || globalThis.localStorage;
      savedStorage.setItem(SELECTED_MODELS_STORAGE_KEY, JSON.stringify(selectedModels));
    } catch (error) {
      // Private mode can refuse storage; the page still remembers the model.
    }
  }

  return { selectedModels, rememberSelectedModel };
}
export { installSettings } from "./settings-page.js";
