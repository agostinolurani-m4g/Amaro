import { setThemePref, useThemePref, type ThemePref } from "../../lib/theme";
import { NavIcon } from "../NavIcon";

export const THEME_OPTIONS: { id: ThemePref; label: string }[] = [
  { id: "dark", label: "Scuro" },
  { id: "light", label: "Chiaro" },
  { id: "auto", label: "Automatico" },
];

const ICON = { dark: "moon", light: "sun", auto: "auto" } as const;

/** Scelta del tema a tre segmenti (Profilo). */
export function ThemeSwitch() {
  const pref = useThemePref();
  return (
    <div className="seg" role="group" aria-label="Tema">
      {THEME_OPTIONS.map((o) => (
        <button key={o.id} type="button" aria-pressed={pref === o.id} onClick={() => setThemePref(o.id)}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** Pulsante a icona: scuro, chiaro, automatico a rotazione. */
export function ThemeButton({ className }: { className?: string }) {
  const pref = useThemePref();
  const index = THEME_OPTIONS.findIndex((o) => o.id === pref);
  const next = THEME_OPTIONS[(index + 1) % THEME_OPTIONS.length];
  const title = `Tema: ${THEME_OPTIONS[index].label.toLowerCase()}. Passa a ${next.label.toLowerCase()}`;
  return (
    <button
      type="button"
      className={className ? `icon-btn ${className}` : "icon-btn"}
      title={title}
      aria-label={title}
      onClick={() => setThemePref(next.id)}
    >
      <NavIcon id={ICON[pref]} />
    </button>
  );
}
