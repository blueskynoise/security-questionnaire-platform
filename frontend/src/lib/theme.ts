import { useSyncExternalStore } from "react";

export type Theme = "light" | "dark";
export type ThemeChoice = Theme | "system";

const KEY = "sqp-theme";
const root = () => document.documentElement;
const systemDark = () => window.matchMedia?.("(prefers-color-scheme: dark)");

/** The mode on screen. */
export function currentTheme(): Theme {
  return root().dataset.theme === "dark" ? "dark" : "light";
}

/** What this person picked, or the workspace default if they haven't. Mirrors public/theme-init.js. */
export function themeChoice(): ThemeChoice {
  const css = getComputedStyle(root());
  const fallback = css.getPropertyValue("--sqp-default-mode").trim();
  let saved: string | null = null;
  try {
    if (css.getPropertyValue("--sqp-mode-switch").trim() !== "off") saved = localStorage.getItem(KEY);
  } catch {
    /* storage may be unavailable */
  }
  const choice = saved ?? fallback;
  return choice === "light" || choice === "dark" ? choice : "system";
}

function apply(choice: ThemeChoice) {
  root().dataset.theme = choice === "system" ? (systemDark()?.matches ? "dark" : "light") : choice;
}

export function setTheme(choice: ThemeChoice): void {
  try {
    localStorage.setItem(KEY, choice);
  } catch {
    /* storage may be unavailable; the theme still applies for this page */
  }
  apply(choice);
}

/** Follow the operating system while the choice is "system". */
export function watchSystemTheme(): void {
  systemDark()?.addEventListener("change", () => {
    if (themeChoice() === "system") apply("system");
  });
}

/** Load the saved branding into the open page, without a reload. */
export function reloadBranding(): Promise<void> {
  const version = Date.now();
  document.querySelector<HTMLLinkElement>('link[rel="icon"]')?.setAttribute("href", `/api/branding/icon?v=${version}`);
  const old = document.querySelector<HTMLLinkElement>("#brand-theme");
  if (!old) return Promise.resolve();
  const next = old.cloneNode() as HTMLLinkElement;
  next.href = `/api/branding/theme.css?v=${version}`;
  return new Promise((resolve) => {
    // The old sheet stays until the new one is ready, so there is no unstyled moment.
    next.onload = () => {
      old.remove();
      apply(themeChoice());
      resolve();
    };
    next.onerror = () => {
      next.remove();
      resolve();
    };
    old.after(next);
  });
}

function subscribe(onChange: () => void) {
  const observer = new MutationObserver(onChange);
  observer.observe(root(), { attributes: true, attributeFilter: ["data-theme"] });
  return () => observer.disconnect();
}

export const useTheme = (): Theme => useSyncExternalStore(subscribe, currentTheme);
