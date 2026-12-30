import type { Screen } from "../types";
import { WORLD_ENABLED } from "../lib/worldFlag";
import { NavIcon, type NavIconId } from "./NavIcon";
import { BrandMark } from "./ui/BrandMark";
import { Tabs } from "./ui/Tabs";
import { ThemeButton } from "./ui/ThemeSwitch";

interface NavGroup {
  id: string;
  label: string;
  icon: NavIconId;
  /** Schermate del gruppo: la prima è quella che apre la voce, con più di una compaiono i tab. */
  screens: { id: Screen; label: string }[];
}

const TODAY: NavGroup = { id: "today", label: "Oggi", icon: "today", screens: [{ id: "today", label: "Oggi" }] };
const RIDE: NavGroup = {
  id: "ride",
  label: "Pedala",
  icon: "ride",
  screens: [
    { id: "connect", label: "Rullo" },
    ...(WORLD_ENABLED ? [{ id: "world" as const, label: "Percorsi" }] : []),
  ],
};
const WORKOUTS: NavGroup = {
  id: "workouts",
  label: "Allenamenti",
  icon: "workouts",
  screens: [
    { id: "workouts", label: "Bici" },
    { id: "gym", label: "Palestra" },
  ],
};
const CALENDAR: NavGroup = {
  id: "calendar",
  label: "Calendario",
  icon: "calendar",
  screens: [
    { id: "calendar", label: "Calendario" },
    { id: "history", label: "Storico" },
  ],
};
const COACH: NavGroup = { id: "coach", label: "Coach", icon: "coach", screens: [{ id: "coach", label: "Coach" }] };
const PROGRESS: NavGroup = {
  id: "progress",
  label: "Progressi",
  icon: "progress",
  screens: [
    { id: "lab", label: "Analisi" },
    { id: "leaderboard", label: "Classifica" },
  ],
};
const PROFILE: NavGroup = {
  id: "profile",
  label: "Profilo",
  icon: "profile",
  screens: [{ id: "profile", label: "Profilo" }],
};

const DESKTOP = [TODAY, RIDE, WORKOUTS, CALENDAR, COACH, PROGRESS];
/** Sul telefono Analisi e Classifica stanno sotto Profilo: la barra ha al massimo 5 voci. */
const MOBILE = [
  TODAY,
  CALENDAR,
  WORKOUTS,
  COACH,
  { ...PROFILE, screens: [...PROFILE.screens, ...PROGRESS.screens] },
];

function groupOf(screen: Screen, mobile?: boolean): NavGroup | undefined {
  const id = screen === "live" ? "connect" : screen;
  const groups = mobile ? MOBILE : [...DESKTOP, PROFILE];
  return groups.find((g) => g.screens.some((s) => s.id === id));
}

interface AppNavProps {
  current: Screen;
  onNavigate: (screen: Screen) => void;
  connected: boolean;
  mobile?: boolean;
}

export function AppNav({ current, onNavigate, connected, mobile }: AppNavProps) {
  const active = groupOf(current, mobile)?.id;
  const open = (group: NavGroup) => {
    const first = group.screens[0].id;
    onNavigate(first === "connect" && connected ? "live" : first);
  };
  const item = (group: NavGroup) => (
    <button
      key={group.id}
      type="button"
      className={`app-nav__item${active === group.id ? " app-nav__item--active" : ""}`}
      aria-current={active === group.id ? "page" : undefined}
      onClick={() => open(group)}
    >
      <span className="app-nav__icon">
        <NavIcon id={group.icon} />
        {group.id === "ride" && connected && <span className="app-nav__dot" title="Rullo collegato" />}
      </span>
      {group.label}
    </button>
  );

  if (mobile) {
    return (
      <nav className="app-nav app-nav--mobile" aria-label="Navigazione principale">
        {MOBILE.map(item)}
      </nav>
    );
  }

  return (
    <nav className="app-nav" aria-label="Navigazione principale">
      <BrandMark />
      {DESKTOP.map(item)}
      <div className="app-nav__bottom">
        {item(PROFILE)}
        <ThemeButton />
      </div>
    </nav>
  );
}

/** Riga di tab in cima al gruppo (Rullo | Percorsi, Bici | Palestra…). */
export function SectionTabs({ current, onNavigate, connected, mobile }: AppNavProps) {
  const group = groupOf(current, mobile);
  if (!group || group.screens.length < 2) return null;
  return (
    <Tabs
      className="section-tabs"
      label={group.label}
      items={group.screens}
      value={current === "live" ? "connect" : current}
      onChange={(id) => onNavigate(id === "connect" && connected ? "live" : id)}
    />
  );
}
