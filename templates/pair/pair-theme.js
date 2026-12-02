/* Apply the saved theme before first paint to avoid a flash. */
(function () {
  var root = document.documentElement;
  try {
    var theme = localStorage.getItem("ai-control-center-theme");
    if (theme === "light") {
      root.classList.add("light-theme");
    } else {
      root.classList.remove("light-theme");
    }
  } catch (error) {
    /* ignore unavailable storage */
  }
})();
