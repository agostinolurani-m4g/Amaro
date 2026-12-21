// Il coach si muove da solo: commenta le uscite nuove e scrive la riga del mattino.
// Economico e idempotente: al massimo un giro ogni 10 minuti, mai due in parallelo,
// ogni errore (offline, 429, 503...) viene ingoiato.
import { buildCoachContext, fetchCoachComment, fetchCoachMorning } from "../hooks/useCoach";
import { listCalendar, saveCalendarEntry, todayIso } from "../hooks/useStorage";
import { addDaysIso } from "../../shared/engine/dates.mjs";
import { getMorning, getSessionAnalysis, saveMorning, saveSessionAnalysis } from "./coachMemory";
import { sessionExecution } from "../../shared/coach/tools.mjs";
import { loadAthleteProfile, loadCoachGoal } from "./coachStore";
import type { CalendarEntry, CoachActivity } from "../types";

export interface CoachCycleResult {
  commented: string[];
  morning: string | null;
}

export const COACH_CYCLE_EVENT = "lupo:coach-cycle";

const LAST_RUN_KEY = "lupo:coach-cycle:last";
const MORNING_FAIL_KEY = "lupo:coach-cycle:morning-fail";
const MIN_GAP_MS = 10 * 60 * 1000;
const MORNING_RETRY_MS = 30 * 60 * 1000;
const MAX_COMMENTS = 3;
const RECENT_DAYS = 7;

let running = false;

export function isCoachCycleRunning(): boolean {
  return running;
}

function readNumber(key: string): number {
  try {
    const n = Number(window.localStorage.getItem(key));
    return Number.isFinite(n) ? n : 0;
  } catch {
    return 0;
  }
}

function writeNumber(key: string, value: number): void {
  try {
    window.localStorage.setItem(key, String(value));
  } catch {
    // niente storage: pazienza
  }
}

function emit(detail: { phase: "start" | "end" | "analysis"; commented?: string[]; morning?: string | null }): void {
  try {
    window.dispatchEvent(new CustomEvent(COACH_CYCLE_EVENT, { detail }));
  } catch {
    // ambiente senza window
  }
}

function toActivity(e: CalendarEntry): CoachActivity {
  return {
    id: e.id,
    date: e.date,
    title: e.title,
    entryType: e.entryType,
    durationSecs: e.durationSecs,
    avgPower: e.avgPower,
    maxPower: e.maxPower,
    hasSeries: !!e.series?.length,
    np: e.np,
    tss: e.tss,
    ifactor: e.ifactor,
    kj: e.kj,
    avgHr: e.avgHr,
    decoupling: e.decoupling,
    plannedTss: e.plannedTss,
    compliance: e.compliance,
    sessionType: e.sessionType,
    sport: e.sport,
    workoutId: e.workoutId,
    notes: e.notes?.slice(0, 200),
  };
}

/** Uscite recenti senza commento del coach, le più recenti per prime. */
export function entriesNeedingComment(calendar: CalendarEntry[], today: string): CalendarEntry[] {
  const from = addDaysIso(today, -RECENT_DAYS);
  return calendar
    .filter(
      (e) =>
        (e.entryType === "completed" || e.entryType === "imported") &&
        e.date >= from &&
        e.date <= today &&
        !e.coachComment?.trim() &&
        e.sport !== "strength" &&
        (e.durationSecs ?? 0) >= 300,
    )
    .sort((a, b) => b.date.localeCompare(a.date) || (b.updatedAt ?? "").localeCompare(a.updatedAt ?? ""))
    .slice(0, MAX_COMMENTS);
}

async function commentOne(entry: CalendarEntry, calendar: CalendarEntry[]): Promise<string | null> {
  const planned =
    (entry.plannedEntryId ? calendar.find((p) => p.id === entry.plannedEntryId) : undefined) ??
    calendar.find((p) => p.entryType === "planned" && p.date === entry.date && p.sport !== "strength");
  const context = await buildCoachContext(loadCoachGoal());
  // I rilievi li calcola il motore: si salvano subito, così si vedono anche se il coach non risponde.
  try {
    if (!(await getSessionAnalysis(entry.id))) {
      const exec = sessionExecution(context, { id: entry.id, sport: entry.sport }) as
        | { findings: { code: string; severity: "good" | "info" | "warn"; text: string }[]; summary?: Record<string, unknown> }
        | null;
      if (exec?.findings?.length) {
        await saveSessionAnalysis({
          entryId: entry.id,
          analyzedAt: new Date().toISOString(),
          findings: exec.findings.map((f) => ({ code: f.code, severity: f.severity, text: f.text })),
          summary: exec.summary,
        });
        emit({ phase: "analysis" });
      }
    }
  } catch {
    // analisi non disponibile: si prosegue col solo commento
  }
  const { comment } = await fetchCoachComment({
    context,
    session: {
      id: entry.id,
      date: entry.date,
      title: entry.title,
      durationSecs: entry.durationSecs,
      avgPower: entry.avgPower,
      maxPower: entry.maxPower,
      np: entry.np,
      tss: entry.tss,
      ifactor: entry.ifactor,
      kj: entry.kj,
      avgHr: entry.avgHr,
      decoupling: entry.decoupling,
      compliance: entry.compliance,
    },
    planned: planned ? toActivity(planned) : null,
    evaluation: null,
    athleteProfile: loadAthleteProfile(),
  });
  const text = comment?.trim();
  if (!text) return null;
  const latest = (await listCalendar().catch(() => [] as CalendarEntry[])).find((e) => e.id === entry.id);
  await saveCalendarEntry({ ...(latest ?? entry), coachComment: text });
  return text;
}

export async function runCoachCycle(opts?: { force?: boolean }): Promise<CoachCycleResult> {
  const result: CoachCycleResult = { commented: [], morning: null };
  if (running) return result;
  if (!opts?.force && Date.now() - readNumber(LAST_RUN_KEY) < MIN_GAP_MS) return result;
  running = true;
  writeNumber(LAST_RUN_KEY, Date.now());
  emit({ phase: "start" });
  try {
    const today = todayIso();

    // 1) Commento alle uscite nuove, una alla volta; al primo errore ci si ferma.
    try {
      const calendar = await listCalendar().catch(() => [] as CalendarEntry[]);
      for (const entry of entriesNeedingComment(calendar, today)) {
        const text = await commentOne(entry, calendar);
        if (!text) break;
        result.commented.push(entry.id);
      }
    } catch {
      // coach non raggiungibile: riprova al prossimo giro
    }

    // 2) Riga del mattino: una al giorno, se fallisce aspetta 30 minuti.
    try {
      const existing = await getMorning(today);
      if (!existing?.trim() && Date.now() - readNumber(MORNING_FAIL_KEY) >= MORNING_RETRY_MS) {
        try {
          const context = await buildCoachContext(loadCoachGoal());
          const { text } = await fetchCoachMorning(context);
          const clean = text?.trim();
          if (clean) {
            await saveMorning(today, clean);
            result.morning = clean;
          } else {
            writeNumber(MORNING_FAIL_KEY, Date.now());
          }
        } catch {
          writeNumber(MORNING_FAIL_KEY, Date.now());
        }
      }
    } catch {
      // memoria non leggibile: niente riga del mattino
    }
  } finally {
    running = false;
    emit({ phase: "end", commented: result.commented, morning: result.morning });
  }
  return result;
}
