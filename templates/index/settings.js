/** Normalize provider settings at the boundary before they reach form controls. */
export function resolveSettingsProvider(provider) {
  return typeof provider === "string" && provider ? provider : "openai";
}

export function resolveSettingsBaseUrl(settings, providerBaseUrls) {
  if (settings.base_url) return settings.base_url;
  const provider = resolveSettingsProvider(settings.provider);
  if (provider === "custom") return "";
  return providerBaseUrls[provider] || providerBaseUrls.openai || "";
}

export function isConversationalLiveModel(name) {
  return Boolean(name) && !/transcribe|translate/i.test(name);
}

export function liveModelChoices(models, defaultModel = "", current = "") {
  const catalog = (Array.isArray(models) ? models : []).filter(isConversationalLiveModel);
  const names = [...catalog];
  if (isConversationalLiveModel(defaultModel) && !names.includes(defaultModel)) names.unshift(defaultModel);
  if (current && !names.includes(current) && catalog.length === 0 && isConversationalLiveModel(current)) names.unshift(current);
  return names;
}
