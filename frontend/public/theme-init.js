// Applies the saved or system theme before first paint (external file: CSP forbids inline scripts).
(function () {
  try {
    var saved = localStorage.getItem("sqp-theme");
    var dark = saved ? saved === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
    document.documentElement.dataset.theme = dark ? "dark" : "light";
  } catch (e) {
    document.documentElement.dataset.theme = "light";
  }
})();
