import { adaptSession, readinessScore } from "../../shared/engine/planner.mjs";
import { addDaysIso } from "../../shared/engine/dates.mjs";
import { PAIN_ZONES, painRestrictions } from "../../shared/engine/painRules.mjs";
import { SESSION_TYPES, generateWorkout, substituteType } from "../../shared/engine/workoutGen.mjs";
import { runTool } from "../../shared/coach/tools.mjs";
import type {
  CalendarEntry,
  CoachContext,
  CoachPlanSession,
  CoachProposal,
  CoachWorkoutDraft,
  DailyCheckin,
  LifeBlock,
  LoadSnapshot,
  PainEntry,
} from "../types";
import { modelFromContext } from "./coachBriefing";
import {
  isDateFullyBusy,
  lifeBlocksForDate,
  nextFreeTrainingDate,
} from "./lifeBlockStore";
import { calendarToPlanSessions } from "./coachPlanAdjust";
import { newId, todayIso } from "../hooks/useStorage";

export interface ProposalInput {
  calendar: CalendarEntry[];
  lifeBlocks: LifeBlock[];
  checkin: DailyCheckin | null;
  load: LoadSnapshot | null;
  today: string;
  /** Dolori non risolti (memoria del coach). */
  pains?: PainEntry[];
  /** Contesto del coach: serve per le sostituzioni (modello atleta, strumenti). */
  context?: CoachContext | null;
  /** Id stabili delle proposte già scartate oggi. */
  dismissed?: string[];
}

function plannedSession(entry: CalendarEntry): CoachPlanSession {
  return {
    date: entry.date,
    name: entry.title,
    durationMin: Math.max(1, Math.round((entry.durationSecs ?? 3600) / 60)),
    description: entry.notes,
    plannedTss: entry.plannedTss,
    sessionType: entry.sessionType as CoachPlanSession["sessionType"],
    workoutId: entry.workoutId,
  };
}

function typeLabel(type: string | undefined): string {
  return (SESSION_TYPES as Record<string, { label: string }>)[type ?? ""]?.label ?? "la seduta";
}

function isHardType(type: string | undefined): boolean {
  return !!(SESSION_TYPES as Record<string, { hard: boolean }>)[type ?? ""]?.hard;
}

function isRoadPlanned(e: CalendarEntry): boolean {
  return e.entryType === "planned" && e.sport !== "strength";
}

function zoneName(zone: string): string {
  return PAIN_ZONES.find((z) => z.id === zone)?.label ?? zone;
}

function painSummary(pains: PainEntry[]): string {
  return pains
    .filter((p) => p.status !== "resolved")
    .slice(0, 2)
    .map((p) => `${zoneName(p.zone)} ${p.severity}/5`)
    .join(", ");
}

function safeModel(context: CoachContext | null | undefined): ReturnType<typeof modelFromContext> | null {
  if (!context) return null;
  try {
    return modelFromContext(context);
  } catch {
    return null;
  }
}

/** Dolore attivo che vieta il tipo della seduta di oggi o di domani. */
function painProposals(input: ProposalInput): CoachProposal[] {
  const { calendar, today, context } = input;
  const pains = (input.pains ?? []).filter((p) => p.status !== "resolved");
  if (!pains.length) return [];
  const restrictions = painRestrictions(pains, today) as {
    avoidTypes: string[];
    maxIntensity: string | null;
    stopQuality: boolean;
  };
  const out: CoachProposal[] = [];
  const summary = painSummary(pains);

  const todayEntry = calendar.find((e) => isRoadPlanned(e) && e.date === today);
  const tomorrow = addDaysIso(today, 1);
  const tomorrowEntry = calendar.find((e) => isRoadPlanned(e) && e.date === tomorrow);

  if (todayEntry && restrictions.avoidTypes.includes(todayEntry.sessionType ?? "z2") && context) {
    try {
      const ctx = { ...context, today, memory: { ...(context.memory ?? { notes: [] }), pains } };
      const state: { workouts: unknown[]; artifacts: unknown[]; toolsUsed: string[]; planUpdate?: CoachPlanSession[] } = {
        workouts: [],
        artifacts: [],
        toolsUsed: [],
      };
      runTool("adatta_oggi", {}, ctx, state);
      const patch = state.planUpdate;
      if (patch?.length) {
        const next = patch[0];
        out.push({
          id: `pain-today:${today}`,
          kind: "lighten",
          title: `Oggi: sostituisci "${todayEntry.title}" con ${next.name}`,
          reason: `${summary}: ${typeLabel(todayEntry.sessionType)} non va bene oggi, ${next.durationMin} min più leggeri.`,
          planPatch: patch,
          workouts: state.workouts as CoachWorkoutDraft[],
          createdAt: new Date().toISOString(),
        });
      }
    } catch {
      // strumento non disponibile: nessuna proposta
    }
  }

  if (tomorrowEntry && restrictions.avoidTypes.includes(tomorrowEntry.sessionType ?? "z2")) {
    const model = safeModel(context);
    const type = tomorrowEntry.sessionType ?? "z2";
    const next = restrictions.maxIntensity === "lt1" || restrictions.stopQuality ? "z2" : substituteType(type, restrictions.avoidTypes);
    if (model && next !== type) {
      try {
        const session = plannedSession(tomorrowEntry);
        const draft = generateWorkout({ type: next, durationMin: Math.min(session.durationMin, 60), level: 1, model });
        out.push({
          id: `pain-tomorrow:${tomorrow}`,
          kind: "lighten",
          title: `Domani: sostituisci "${tomorrowEntry.title}" con ${typeLabel(next)}`,
          reason: `${summary}: ${typeLabel(type)} domani non va bene, meglio ${typeLabel(next)} corto.`,
          planPatch: [
            {
              ...session,
              name: `${typeLabel(next)} (adattato)`,
              durationMin: Math.round(draft.prediction.durationSecs / 60),
              description: `Adattato al dolore (${summary}). ${draft.description}`.slice(0, 400),
              workoutName: draft.name,
              plannedTss: draft.prediction.tss,
              sessionType: next,
              workoutId: undefined,
              fromDate: session.date,
            },
          ],
          workouts: [draft as CoachWorkoutDraft],
          createdAt: new Date().toISOString(),
        });
      } catch {
        // generatore non disponibile
      }
    }
  }
  return out;
}

/** Pianificata ieri, di qualità, non svolta: spostala o lasciala perdere. */
function missedProposal(input: ProposalInput): CoachProposal | null {
  const { calendar, lifeBlocks, today } = input;
  const yesterday = addDaysIso(today, -1);
  const missed = calendar.find(
    (e) => isRoadPlanned(e) && e.date === yesterday && isHardType(e.sessionType),
  );
  if (!missed) return null;
  const done = calendar.some(
    (e) => e.entryType !== "planned" && (e.plannedEntryId === missed.id || (e.date === yesterday && e.sport !== "strength")),
  );
  if (done) return null;

  const planned = calendar.filter((e) => isRoadPlanned(e) && e.date >= today && e.id !== missed.id);
  const occupied = new Set(planned.map((e) => e.date));
  const hardDays = new Set(planned.filter((e) => isHardType(e.sessionType)).map((e) => e.date));
  for (let i = 0; i <= 6; i += 1) {
    const d = addDaysIso(today, i);
    if (occupied.has(d) || isDateFullyBusy(lifeBlocks, d)) continue;
    if (hardDays.has(addDaysIso(d, -1)) || hardDays.has(addDaysIso(d, 1))) continue;
    return {
      id: `missed:${missed.id}`,
      kind: "move",
      title: `Sposta "${missed.title}" al ${formatShort(d)}`,
      reason: `Ieri non l'hai fatta: il ${formatShort(d)} è libero e non crea due giorni duri di fila.`,
      planPatch: [{ ...plannedSession(missed), date: d, fromDate: missed.date }],
      createdAt: new Date().toISOString(),
    };
  }
  return {
    id: `missed:${missed.id}`,
    kind: "lighten",
    title: `Lascia perdere "${missed.title}"`,
    reason: "Ieri non l'hai fatta e nei prossimi 7 giorni ogni spazio libero darebbe due giorni duri di fila.",
    planPatch: [],
    createdAt: new Date().toISOString(),
  };
}

export async function computeCoachProposals(input: ProposalInput): Promise<CoachProposal[]> {
  const { calendar, lifeBlocks, checkin, load, today, context } = input;
  const planned = calendar.filter((e) => e.entryType === "planned" && e.date >= today);
  const occupied = new Set(planned.map((p) => p.date));
  const model = safeModel(context);

  // Priorità: dolore > prontezza > carico > saltata > impegni > settimana leggera.
  const pain = painProposals(input);
  const readinessList: CoachProposal[] = [];
  const loadList: CoachProposal[] = [];
  const impegni: CoachProposal[] = [];
  const settimana: CoachProposal[] = [];

  const todayEntry = planned.find((e) => e.date === today && e.sport !== "strength");
  if (todayEntry && load) {
    const readiness = readinessScore(checkin, load.tsb);
    const session = plannedSession(todayEntry);
    try {
      const res = adaptSession(session, { readiness, model });
      if (res.changed) {
        readinessList.push({
          id: `readiness:${today}`,
          kind: "lighten",
          title: `Oggi: ${res.session.name}`,
          reason: res.reason,
          planPatch: [{ ...res.session, fromDate: session.date }],
          workouts: res.draft ? [res.draft as CoachWorkoutDraft] : undefined,
          createdAt: new Date().toISOString(),
        });
      }
    } catch {
      // senza modello atleta non si può generare la sostituzione
    }
  }

  if (load && load.tsb < -30 && model) {
    const hard = planned
      .filter((e) => e.sport !== "strength" && isHardType(e.sessionType) && !pain.some((p) => p.planPatch[0]?.fromDate === e.date))
      .sort((a, b) => a.date.localeCompare(b.date))[0];
    if (hard) {
      try {
        const session = plannedSession(hard);
        const res = adaptSession(session, { readiness: 45, model });
        if (res.changed) {
          loadList.push({
            id: `load:${hard.id}`,
            kind: "lighten",
            title: `${hard.date === today ? "Oggi" : formatShort(hard.date)}: alleggerisci "${hard.title}"`,
            reason: `Carico alto (TSB ${Math.round(load.tsb)}): ${res.session.name}, ${res.session.durationMin} min.`,
            planPatch: [{ ...res.session, fromDate: session.date }],
            workouts: res.draft ? [res.draft as CoachWorkoutDraft] : undefined,
            createdAt: new Date().toISOString(),
          });
        }
      } catch {
        // niente proposta di carico
      }
    }
  }

  const missed = missedProposal(input);

  for (const entry of planned) {
    const blocks = lifeBlocksForDate(lifeBlocks, entry.date);
    const busy = blocks.some((b) => b.kind === "busy");
    if (!busy) continue;
    const target = nextFreeTrainingDate(entry.date, occupied, lifeBlocks);
    impegni.push({
      id: `busy:${entry.id}:${target}`,
      kind: "move",
      title: `Sposta "${entry.title}" al ${formatShort(target)}`,
      reason: blocks.map((b) => b.label).slice(0, 1)[0] ?? "Hai un impegno quel giorno.",
      planPatch: [{ ...plannedSession(entry), date: target, fromDate: entry.date }],
      createdAt: new Date().toISOString(),
    });
    break;
  }

  const weekEnd = addDaysIso(today, 6);
  const weekPlanned = planned.filter((e) => e.date <= weekEnd);
  const weekTss = weekPlanned.reduce((a, e) => a + (e.plannedTss ?? 0), 0);
  if (weekTss < 180 && weekPlanned.length < 3) {
    for (let i = 0; i <= 6; i += 1) {
      const d = addDaysIso(today, i);
      if (occupied.has(d) || isDateFullyBusy(lifeBlocks, d)) continue;
      settimana.push({
        id: `insert:${d}`,
        kind: "insert",
        title: `Inserisci endurance Z2 il ${formatShort(d)}`,
        reason: `Settimana leggera (${weekTss} TSS, ${weekPlanned.length} uscite): un'ora in Z2 recupera il carico senza stress.`,
        planPatch: [
          {
            date: d,
            name: "Endurance Z2",
            durationMin: 60,
            description: "Proposta automatica per bilanciare la settimana",
            sessionType: "z2",
            plannedTss: 45,
          },
        ],
        createdAt: new Date().toISOString(),
      });
      break;
    }
  }

  const dismissed = new Set(input.dismissed ?? []);
  const all = [...pain, ...readinessList, ...loadList, ...(missed ? [missed] : []), ...impegni, ...settimana];
  return all.filter((p) => !dismissed.has(p.id)).slice(0, 1);
}

export function proposalFromDayComment(
  comment: string,
  date: string,
  calendar: CalendarEntry[],
  lifeBlocks: LifeBlock[],
): CoachProposal | null {
  const lower = comment.toLowerCase();
  const from = todayIso();
  const sessions = calendarToPlanSessions(calendar, from);
  const onDay = sessions.find((s) => s.date === date);
  if (/spost|domani|posticip|anticip/.test(lower) && onDay) {
    const occupied = new Set(sessions.map((s) => s.date));
    const target = /domani/.test(lower)
      ? addDaysIso(date, 1)
      : nextFreeTrainingDate(date, occupied, lifeBlocks);
    return {
      id: newId(),
      kind: "move",
      title: `Sposta "${onDay.name}" al ${formatShort(target)}`,
      reason: comment.trim(),
      planPatch: [{ ...onDay, date: target, fromDate: date }],
      createdAt: new Date().toISOString(),
    };
  }
  if (/stanc|legger|45|poco tempo|allegger/.test(lower) && onDay) {
    return {
      id: newId(),
      kind: "lighten",
      title: "Alleggerisci la sessione",
      reason: comment.trim(),
      planPatch: [
        {
          ...onDay,
          name: "Recupero attivo",
          durationMin: /45/.test(lower) ? 45 : 40,
          description: "Adattato dal commento sul giorno",
          workoutName: undefined,
        },
      ],
      createdAt: new Date().toISOString(),
    };
  }
  return null;
}

function formatShort(iso: string): string {
  const [, m, d] = iso.split("-");
  return `${d}/${m}`;
}
