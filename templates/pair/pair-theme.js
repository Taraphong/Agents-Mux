/* Apply the saved theme before first paint to avoid a flash. */
(function () {
  var root = document.documentElement;
  try {
    var theme = localStorage.getItem("ai-control-center-theme");
    // "auto" follows the device preference; anything else other than "light"
    // stays on the dark default.
    var light =
      theme === "light" ||
      (theme === "auto" &&
        window.matchMedia &&
        !window.matchMedia("(prefers-color-scheme: dark)").matches);
    if (light) {
      root.classList.add("light-theme");
    } else {
      root.classList.remove("light-theme");
    }
  } catch (error) {
    /* ignore unavailable storage */
  }
})();
