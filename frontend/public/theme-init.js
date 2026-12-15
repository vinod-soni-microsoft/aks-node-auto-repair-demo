// Applies the saved/preferred theme before first paint (kept external so CSP can forbid inline scripts).
(function () {
  try {
    var t = localStorage.getItem("theme");
    if (!t) t = window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    document.documentElement.classList.toggle("dark", t === "dark");
    document.documentElement.setAttribute("data-theme", t);
  } catch (e) {
    /* storage unavailable: keep default light theme */
  }
})();
