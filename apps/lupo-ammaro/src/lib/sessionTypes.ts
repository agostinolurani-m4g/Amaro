import type { CalendarEntry, SessionType } from "../types";

export const SESSION_TYPE_META: Record<SessionType, { label: string; short: string; color: string }> = {
  recovery: { label: "Recupero attivo", short: "REC", color: "var(--c-grey)" },
  z2: { label: "Endurance Z2", short: "Z2", color: "var(--c-blue)" },
  tempo: { label: "Tempo", short: "TEMPO", color: "var(--c-green)" },
  sst: { label: "Sweet spot", short: "SST", color: "var(--c-lime)" },
  threshold: { label: "Soglia", short: "SOGLIA", color: "var(--c-yellow)" },
  overunder: { label: "Over-under", short: "O/U", color: "var(--c-amber)" },
  vo2: { label: "VO2max", short: "VO2", color: "var(--c-orange)" },
  vo2_30_30: { label: "VO2 30/30", short: "30/30", color: "var(--c-orange)" },
  anaerobic: { label: "Capacità anaerobica", short: "ANA", color: "var(--c-red)" },
  lowcadence: { label: "Forza (bassa cadenza)", short: "FORZA", color: "var(--c-pink)" },
  durability: { label: "Lungo + durabilità", short: "LUNGO", color: "var(--c-sky)" },
  ftp_test: { label: "Test FTP", short: "TEST", color: "var(--c-purple)" },
  openers: { label: "Attivazione pre-gara", short: "OPEN", color: "var(--c-pink)" },
};

export const SESSION_TYPE_KEYS = Object.keys(SESSION_TYPE_META) as SessionType[];

/** Tipo di sessione dichiarato o dedotto dall'IF per le sessioni svolte. */
export function entrySessionType(entry: Pick<CalendarEntry, "sessionType" | "ifactor">): SessionType | null {
  if (entry.sessionType && entry.sessionType in SESSION_TYPE_META) return entry.sessionType as SessionType;
  const ifv = entry.ifactor;
  if (!ifv) return null;
  if (ifv < 0.62) return "recovery";
  if (ifv < 0.76) return "z2";
  if (ifv < 0.85) return "tempo";
  if (ifv < 0.92) return "sst";
  if (ifv < 1.02) return "threshold";
  return "vo2";
}

export function sessionColor(entry: Pick<CalendarEntry, "sessionType" | "ifactor">): string {
  const t = entrySessionType(entry);
  return t ? SESSION_TYPE_META[t].color : "var(--c-stone)";
}

export type ComplianceLevel = "good" | "warn" | "bad";

export function complianceLevel(value: number | undefined | null): ComplianceLevel | null {
  if (value == null) return null;
  if (value >= 80 && value <= 120) return "good";
  if (value >= 50 && value <= 140) return "warn";
  return "bad";
}
