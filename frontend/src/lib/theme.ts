/* Light and dark mode. The active theme is the `data-theme` attribute on
   <html>; globals.css re-points the color tokens under
   `[data-theme="dark"]`. A choice made with the nav toggle is saved in
   localStorage; with nothing saved, the system setting decides. This module
   has no "use client", so the server layout can import the script. */

export type Theme = "light" | "dark";

export const THEME_KEY = "arturo-theme";

/** The canvas color of each theme, for the browser's own chrome
 *  (`<meta name="theme-color">`). Mirrors `--color-canvas` in globals.css. */
export const THEME_COLOR: Record<Theme, string> = { light: "#f2f2f3", dark: "#1e1f22" };

const DARK_QUERY = "(prefers-color-scheme: dark)";

/** Runs inline in <head>, before first paint, so a dark-mode reader never
 *  sees a light flash. It repeats resolveTheme() by hand because it can't
 *  import anything; change both together. */
export const themeScript = `(function(){var t=null;try{t=localStorage.getItem("${THEME_KEY}")}catch(e){}if(t!=="light"&&t!=="dark")t=matchMedia("${DARK_QUERY}").matches?"dark":"light";document.documentElement.setAttribute("data-theme",t)})()`;

/** The saved choice, or null when the reader has never used the toggle.
 *  Storage can throw (private mode, blocked cookies); that counts as unset. */
export function storedTheme(): Theme | null {
  try {
    const saved = localStorage.getItem(THEME_KEY);
    return saved === "light" || saved === "dark" ? saved : null;
  } catch {
    return null;
  }
}

export function systemTheme(): Theme {
  return window.matchMedia(DARK_QUERY).matches ? "dark" : "light";
}

export function resolveTheme(): Theme {
  return storedTheme() ?? systemTheme();
}

export function applyTheme(theme: Theme) {
  document.documentElement.setAttribute("data-theme", theme);
  // Both media-scoped tags get the same color, so whichever one the browser
  // picks matches the page even when the saved theme disagrees with the OS.
  for (const meta of document.querySelectorAll('meta[name="theme-color"]')) {
    meta.setAttribute("content", THEME_COLOR[theme]);
  }
}

/** Flips the theme and remembers the choice. */
export function toggleTheme() {
  const next: Theme = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
  applyTheme(next);
  try {
    localStorage.setItem(THEME_KEY, next);
  } catch {
    // Not saved: the choice still holds for this page view.
  }
}

/** Calls back when the system setting changes. Returns the unsubscribe. */
export function onSystemThemeChange(callback: () => void) {
  const query = window.matchMedia(DARK_QUERY);
  query.addEventListener("change", callback);
  return () => query.removeEventListener("change", callback);
}
