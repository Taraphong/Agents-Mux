/* Synchronous language bootstrap: the static page markup is Thai, so a saved
   English choice must hide the body until the module translations run. */
(function () {
  var root = document.documentElement;
  var language = "th";
  try {
    var saved = localStorage.getItem("ai-control-center-language");
    if (saved === "th" || saved === "en") language = saved;
  } catch (error) {
    /* ignore unavailable storage */
  }
  root.lang = language;
  if (language === "th") return;
  root.classList.add("i18n-pending");
  // If the module graph fails to load, never leave the page hidden. The
  // modules can take a few seconds on a slow link, so leave them enough time
  // to apply the saved language before the fallback reveals the markup.
  window.setTimeout(function () {
    root.classList.remove("i18n-pending");
  }, 8000);
})();
