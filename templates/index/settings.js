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
