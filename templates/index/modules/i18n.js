import { I18N } from "./i18n-dictionary.js";
export { I18N } from "./i18n-dictionary.js";
const LANGUAGE_STORAGE_KEY = "ai-control-center-language";
export const SUPPORTED_LANGUAGES = ["th", "en"];
function getSavedLanguage(storage = globalThis.localStorage) {
  try { const saved = storage?.getItem(LANGUAGE_STORAGE_KEY); return SUPPORTED_LANGUAGES.includes(saved) ? saved : "en"; } catch (error) { return "en"; }
}
export let currentLanguage = getSavedLanguage();
/** @param {string} language */
export function setCurrentLanguage(language, storage = globalThis.localStorage) {
  currentLanguage = SUPPORTED_LANGUAGES.includes(language) ? language : "en";
  try { storage?.setItem(LANGUAGE_STORAGE_KEY, currentLanguage); } catch (error) { /* storage is optional */ }
  return currentLanguage;
}
export function getCurrentLanguage() { return currentLanguage; }
/** @param {string} key @param {Record<string, unknown>} vars */
export function t(key, vars = {}) {
  const dictionary = I18N[currentLanguage] || I18N.en;
  const template = dictionary[key] ?? I18N.en[key] ?? key;
  return String(template).replace(/\{(\w+)\}/g, (match, name) =>
    vars[name] === undefined || vars[name] === null
      ? match
      : String(vars[name]),
  );
}
