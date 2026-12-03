import { getCurrentLanguage } from "./i18n.js";

const installedHosts = new WeakSet();

/** Add the active interface language to API requests made by this page. */
export function installLanguageAwareFetch(host = window) {
  if (installedHosts.has(host)) return;
  const nativeFetch = host.fetch.bind(host);
  host.fetch = (input, init) => {
    const RequestType = host.Request || globalThis.Request;
    const isRequest = typeof RequestType === "function" && input instanceof RequestType;
    const url = typeof input === "string" ? input : isRequest ? input.url : "";
    if (!url.includes("/api/")) return nativeFetch(input, init);
    const options = { ...(init || {}) };
    const headers = new Headers(options.headers || (isRequest ? input.headers : {}));
    headers.set("X-Interface-Language", getCurrentLanguage());
    options.headers = headers;
    return nativeFetch(input, options);
  };
  installedHosts.add(host);
}
