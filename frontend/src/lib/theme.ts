export type Theme = "dark" | "light";

const KEY = "radguard.theme";

export function getStoredTheme(): Theme {
  try {
    const stored = localStorage.getItem(KEY);
    if (stored === "dark" || stored === "light") return stored;
    if (window.matchMedia?.("(prefers-color-scheme: light)").matches) return "light";
  } catch {
    /* storage may be unavailable */
  }
  return "dark";
}

export function applyTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) {
    meta.setAttribute("content", theme === "dark" ? "#0e1116" : "#f5f7fa");
  }
  try {
    localStorage.setItem(KEY, theme);
  } catch {
    /* ignore */
  }
}
