/* Apply the saved theme before first paint to avoid a flash. */
(function () {
  var root = document.documentElement;
  try {
    var theme = localStorage.getItem("ai-control-center-theme");
    if (theme === "light") {
      root.classList.add("light-theme");
    }
  } catch (error) {
    /* ignore unavailable storage */
  }
  /* Motion tier, using the same rules as the main page (index.js): decided
     before paint so the drifting background never starts on a device that
     asked for reduced motion or cannot afford the blur. */
  try {
    var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    var cores = navigator.hardwareConcurrency || 2;
    /* deviceMemory is undefined outside a secure context (the app normally runs
       over plain HTTP on the tailnet), so only distrust a known small value. */
    var memory = navigator.deviceMemory;
    root.classList.add(
      reduced || cores < 4 || (memory != null && memory < 4)
        ? "lg-reduced"
        : "lg-capable",
    );
  } catch (error) {
    root.classList.add("lg-reduced");
  }
})();
