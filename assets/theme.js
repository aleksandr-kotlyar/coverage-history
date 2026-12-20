(function () {
  const key = "coverage-history.theme";
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  const root = document.documentElement;
  const report = document.currentScript.dataset.coverageReport;
  const palette = document.getElementById("coverage-history-palette");
  const sourceDark = report === "gcovr" && root.matches(".theme-dark-blue, .theme-dark-green");
  const darkRules = [];
  let preference;

  // Keep the generator's own colors, including a manual choice opposite to the OS.
  if (["coveragepy", "llvm", "reportgenerator"].includes(report)) {
    for (const sheet of document.styleSheets) {
      try {
        for (const rule of sheet.cssRules) {
          if (rule.media?.mediaText === "(prefers-color-scheme: dark)") darkRules.push(rule.media);
        }
      } catch {} // Cross-origin stylesheets are not readable.
    }
  }

  function applyReport(theme) {
    const screen = "screen and (forced-colors: none)";
    const dark = theme === "dark";
    if (palette) palette.media = dark || sourceDark ? screen : "not all";
    for (const rule of darkRules) rule.mediaText = dark ? screen : "not all";
    if (report === "gcovr") {
      const accent = root.matches(".theme-blue, .theme-dark-blue") ? "blue" : "green";
      root.classList.remove("theme-" + accent, "theme-dark-" + accent);
      root.classList.add((dark ? "theme-dark-" : "theme-") + accent);
      root.dataset.colorMode = theme;
      root.dataset.darkTheme = "dark";
      root.dataset.lightTheme = "light";
    }
  }

  function apply() {
    const theme = preference || (system.matches ? "dark" : "light");
    root.dataset.coverageTheme = theme;
    if (report) return applyReport(theme);
    document.querySelectorAll(".theme-picker button[data-theme]").forEach(button => {
      button.setAttribute("aria-pressed", button.dataset.theme === theme);
    });
  }

  function restore() {
    try {
      const saved = localStorage.getItem(key);
      preference = saved === "light" || saved === "dark" ? saved : null;
    } catch {} // Storage can be disabled for local files or private browsing.
    apply();
  }

  restore();
  system.addEventListener("change", apply);
  window.addEventListener("pageshow", restore);
  window.addEventListener("storage", event => {
    if (event.key === key || event.key === null) restore();
  });

  if (report) return;
  document.addEventListener("DOMContentLoaded", () => {
    const picker = document.querySelector(".theme-picker");
    if (!picker) return;
    apply();
    picker.hidden = false;
    picker.addEventListener("click", event => {
      const button = event.target.closest("button[data-theme]");
      if (!button) return;
      preference = button.dataset.theme;
      apply();
      try { localStorage.setItem(key, preference); } catch {}
    });
  });
})();
