/**
 * Colori dei grafici uPlot, letti dai token CSS del tema attivo (styles/global.css).
 * Il canvas non capisce `var(--…)`: passare sempre da `resolveColor`.
 * I grafici vanno ricostruiti quando cambia il tema (`useTheme` nelle dipendenze).
 */

/** Colori fissi salvati nei grafici del coach prima del tema: si traducono nei token. */
const LEGACY: Record<string, string> = {
  "#ff0a54": "var(--accent)",
  "#4ade80": "var(--c-green)",
  "#86efac": "var(--c-lime)",
  "#60a5fa": "var(--c-blue)",
  "#93c5fd": "var(--c-sky)",
  "#facc15": "var(--c-yellow)",
  "#8a93a8": "var(--c-grey)",
  "#ffffff": "var(--text)",
};

export function resolveColor(color: string): string {
  const value = LEGACY[color.toLowerCase()] ?? color;
  const match = /^var\((--[\w-]+)\)$/.exec(value);
  if (!match || typeof document === "undefined") return value;
  return getComputedStyle(document.documentElement).getPropertyValue(match[1]).trim() || "#888888";
}

/** Stesso colore con trasparenza (solo per i token esadecimali a 6 cifre). */
export function withAlpha(color: string, alpha: number): string {
  const hex = /^#([0-9a-f]{6})$/i.exec(resolveColor(color));
  if (!hex) return resolveColor(color);
  const n = parseInt(hex[1], 16);
  return `rgba(${n >> 16}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
}

export const chartTheme = {
  get power() {
    return resolveColor("var(--accent)");
  },
  get powerFill() {
    return withAlpha("var(--accent)", 0.18);
  },
  get target() {
    return resolveColor("var(--muted)");
  },
  get hr() {
    return resolveColor("var(--c-red)");
  },
  get cadence() {
    return resolveColor("var(--accent-2)");
  },
  get elevation() {
    return resolveColor("var(--c-stone)");
  },
  get elevationFill() {
    return withAlpha("var(--c-stone)", 0.18);
  },
  get cursor() {
    return resolveColor("var(--text)");
  },
  get axis() {
    return resolveColor("var(--muted)");
  },
  get grid() {
    return withAlpha("var(--muted)", 0.14);
  },
  width: {
    main: 2,
    secondary: 1.5,
  },
};
