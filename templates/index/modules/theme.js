const THEME_STORAGE_KEY = "ai-control-center-theme";
const THEMES = ["light", "dark", "auto"];

export function createTheme({ host = globalThis.window, doc = globalThis.document } = {}) {
  function resolveTheme(value) {
    if (value === "auto") {
      const prefersDark = !host.matchMedia || !host.matchMedia("(prefers-color-scheme: light)").matches;
      return prefersDark ? "dark" : "light";
    }
    return value === "light" ? "light" : "dark";
  }

  function currentTheme() {
    return doc.body.classList.contains("light-theme") ? "light" : "dark";
  }

  function applyTheme(value) {
    const preference = THEMES.includes(value) ? value : "dark";
    const theme = resolveTheme(preference);
    doc.body.classList.toggle("light-theme", theme === "light");
    doc.body.dataset.themePreference = preference;
    try {
      host.localStorage.setItem(THEME_STORAGE_KEY, preference);
    } catch (error) {
      // Private mode can refuse storage; the theme still applies to this page.
    }
    doc.querySelectorAll("[data-theme-choice]").forEach((button) => {
      const active = button.dataset.themeChoice === preference;
      button.classList.toggle("active", active);
      button.setAttribute("aria-checked", String(active));
    });
    return theme;
  }

  function initialize() {
    // "Auto" follows the device scheme while the page stays open.
    if (host.matchMedia) {
      const schemeQuery = host.matchMedia("(prefers-color-scheme: dark)");
      const onSchemeChange = () => {
        if (doc.body.dataset.themePreference === "auto") applyTheme("auto");
      };
      if (schemeQuery.addEventListener) schemeQuery.addEventListener("change", onSchemeChange);
      else if (schemeQuery.addListener) schemeQuery.addListener(onSchemeChange);
    }

    let storedTheme = "dark";
    try {
      storedTheme = host.localStorage.getItem(THEME_STORAGE_KEY) || "dark";
    } catch (error) {
      // The default theme applies when storage is unavailable.
    }
    applyTheme(storedTheme);
    doc.querySelectorAll("[data-theme-choice]").forEach((button) => {
      button.addEventListener("click", () => applyTheme(button.dataset.themeChoice));
    });
  }

  return { applyTheme, currentTheme, initialize };
}
