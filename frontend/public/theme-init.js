// Applies the color mode before first paint (external file: CSP forbids inline scripts). The person's choice
// wins, then the workspace default from /api/branding/theme.css, then the system setting. Mirrors src/lib/theme.ts.
(function () {
  var root = document.documentElement;
  var mode = "system";
  try {
    var css = getComputedStyle(root);
    mode = css.getPropertyValue("--sqp-default-mode").trim() || "system";
    if (css.getPropertyValue("--sqp-mode-switch").trim() !== "off") mode = localStorage.getItem("sqp-theme") || mode;
  } catch (e) {
    /* storage may be unavailable */
  }
  if (mode !== "light" && mode !== "dark") mode = window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  root.dataset.theme = mode;
})();
