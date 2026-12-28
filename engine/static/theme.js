(() => {
  const THEME_KEY = "paper_reckoner_theme";

  const ICON_MOON =
    '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>';
  const ICON_SUN =
    '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><line x1="12" y1="2" x2="12" y2="5"/><line x1="12" y1="19" x2="12" y2="22"/><line x1="4.93" y1="4.93" x2="7.05" y2="7.05"/><line x1="16.95" y1="16.95" x2="19.07" y2="19.07"/><line x1="2" y1="12" x2="5" y2="12"/><line x1="19" y1="12" x2="22" y2="12"/><line x1="4.93" y1="19.07" x2="7.05" y2="16.95"/><line x1="16.95" y1="7.05" x2="19.07" y2="4.93"/></svg>';

  function getTheme() {
    try {
      const saved = localStorage.getItem(THEME_KEY);
      if (saved === "dark" || saved === "light") return saved;
    } catch (_) {}
    return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
  }

  function applyTheme(theme) {
    const t = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", t);
    const btn = document.getElementById("btn-theme-toggle");
    if (btn) {
      btn.innerHTML = t === "dark" ? ICON_SUN : ICON_MOON;
      const lbl = t === "dark" ? "Switch to Light Mode" : "Switch to Dark Mode";
      btn.title = lbl;
      btn.setAttribute("aria-label", lbl);
      btn.setAttribute("aria-pressed", t === "dark" ? "true" : "false");
    }
  }

  function toggleTheme() {
    const next = getTheme() === "dark" ? "light" : "dark";
    try {
      localStorage.setItem(THEME_KEY, next);
    } catch (_) {}
    applyTheme(next);
  }

  function initThemeToggle() {
    applyTheme(getTheme());
    const btn = document.getElementById("btn-theme-toggle");
    if (btn && !btn.dataset.themeBound) {
      btn.dataset.themeBound = "1";
      btn.addEventListener("click", toggleTheme);
    }
  }

  // Sync theme immediately across open /, /practice, and /present windows
  window.addEventListener("storage", (e) => {
    if (e.key === THEME_KEY) {
      applyTheme(e.newValue === "dark" ? "dark" : "light");
    }
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initThemeToggle);
  } else {
    initThemeToggle();
  }

  window.PRTheme = { getTheme, applyTheme, toggleTheme };
})();
