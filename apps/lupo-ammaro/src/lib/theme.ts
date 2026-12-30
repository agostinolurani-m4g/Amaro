/**
 * Tema chiaro / scuro / automatico, salvato in locale. Scuro è il predefinito.
 * Va importato per primo (main.tsx): applica il tema prima del primo disegno di React.
 */
import { useSyncExternalStore } from "react";

export type ThemePref = "dark" | "light" | "auto";
export type Theme = "dark" | "light";

const KEY = "wattlab.theme";
const listeners = new Set<() => void>();
const lightQuery = typeof window !== "undefined" ? window.matchMedia("(prefers-color-scheme: light)") : null;

function load(): ThemePref {
  try {
    const v = window.localStorage.getItem(KEY);
    return v === "light" || v === "auto" ? v : "dark";
  } catch {
    return "dark";
  }
}

let pref: ThemePref = typeof window !== "undefined" ? load() : "dark";

export function resolvedTheme(): Theme {
  if (pref === "auto") return lightQuery?.matches ? "light" : "dark";
  return pref;
}

function apply(): void {
  if (typeof document === "undefined") return;
  const theme = resolvedTheme();
  document.documentElement.dataset.theme = theme;
  document
    .querySelector('meta[name="theme-color"]')
    ?.setAttribute("content", getComputedStyle(document.documentElement).getPropertyValue("--surface").trim() || (theme === "light" ? "#f1eee9" : "#191d21"));
  listeners.forEach((l) => l());
}

export function setThemePref(next: ThemePref): void {
  pref = next;
  try {
    window.localStorage.setItem(KEY, next);
  } catch {
    // niente storage
  }
  apply();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Preferenza scelta dal socio. */
export function useThemePref(): ThemePref {
  return useSyncExternalStore(subscribe, () => pref);
}

/** Tema effettivo: da mettere nelle dipendenze di chi disegna su canvas (grafici). */
export function useTheme(): Theme {
  return useSyncExternalStore(subscribe, resolvedTheme);
}

lightQuery?.addEventListener("change", apply);
apply();
