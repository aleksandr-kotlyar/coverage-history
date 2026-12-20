(function () {
  const key = "coverage-history.theme";
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  const root = document.documentElement;
  const report = document.currentScript.hasAttribute("data-coverage-report");
  let preference;

  function apply() {
    const theme = preference || (system.matches ? "dark" : "light");
    root.dataset.coverageTheme = theme;
    if (report) return;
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
