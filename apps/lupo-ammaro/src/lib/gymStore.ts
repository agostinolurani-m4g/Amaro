// Schede palestra: documento "gym_workouts" (locale + sync server come gymWorkouts).
// Sul calendario una sessione di palestra è una voce con sport "strength" e workoutId = id della scheda.
import { getDoc, saveCalendarEntry, saveDoc } from "../hooks/useStorage";
import { GYM_PRESETS, guessFigure } from "./gymLibrary";
import type { CalendarEntry, GymExercise, GymWorkout, GymWorkoutDraft } from "../types";

const DOC = "gym_workouts";
export const GYM_SPORT = "strength";

async function stored(): Promise<GymWorkout[]> {
  const list = await getDoc<GymWorkout[]>(DOC).catch(() => null);
  return Array.isArray(list) ? list.filter((w) => w && w.id && Array.isArray(w.exercises)) : [];
}

/** Schede visibili: quelle dell'atleta più le schede pronte non modificate. */
export async function listGymWorkouts(): Promise<GymWorkout[]> {
  const mine = await stored();
  const known = new Set(mine.map((w) => w.id));
  const all = [...mine.filter((w) => !w.deleted), ...GYM_PRESETS.filter((p) => !known.has(p.id))];
  return all.sort((a, b) => Number(Boolean(a.presetId)) - Number(Boolean(b.presetId)) || a.name.localeCompare(b.name));
}

export async function getGymWorkout(id: string): Promise<GymWorkout | null> {
  return (await listGymWorkouts()).find((w) => w.id === id) ?? null;
}

export async function saveGymWorkout(workout: GymWorkout): Promise<GymWorkout> {
  const now = new Date().toISOString();
  const saved: GymWorkout = {
    ...workout,
    id: workout.id || crypto.randomUUID(),
    createdAt: workout.createdAt || now,
    updatedAt: now,
    deleted: undefined,
  };
  const list = await stored();
  const idx = list.findIndex((w) => w.id === saved.id);
  if (idx >= 0) list[idx] = saved;
  else list.push(saved);
  await saveDoc(DOC, list);
  return saved;
}

export async function deleteGymWorkout(workout: GymWorkout): Promise<void> {
  const list = await stored();
  const tomb: GymWorkout = { ...workout, exercises: [], deleted: true, updatedAt: new Date().toISOString() };
  const idx = list.findIndex((w) => w.id === workout.id);
  if (idx >= 0) list[idx] = tomb;
  else list.push(tomb);
  await saveDoc(DOC, list);
}

export function newGymWorkout(): GymWorkout {
  const now = new Date().toISOString();
  return { id: "", name: "", exercises: [], source: "manual", createdAt: now, updatedAt: now };
}

function clampInt(value: unknown, min: number, max: number, fallback: number): number {
  const n = Math.round(Number(value));
  return Number.isFinite(n) ? Math.min(max, Math.max(min, n)) : fallback;
}

/** Ripulisce un esercizio arrivato dal coach o dall'editor. */
export function cleanExercise(raw: Partial<GymExercise>): GymExercise {
  const name = String(raw.name ?? "Esercizio").trim().slice(0, 80) || "Esercizio";
  const timed = Number(raw.durationSecs) > 0 && !(Number(raw.reps) > 0);
  const load = Number(raw.loadKg);
  const url = String(raw.videoUrl ?? "").trim();
  return {
    id: raw.id || crypto.randomUUID(),
    name,
    description: raw.description ? String(raw.description).trim().slice(0, 600) : undefined,
    figure: raw.figure ?? guessFigure(name),
    videoUrl: /^https?:\/\//i.test(url) ? url.slice(0, 300) : undefined,
    sets: clampInt(raw.sets, 1, 12, 3),
    reps: timed ? undefined : clampInt(raw.reps, 1, 100, 10),
    durationSecs: timed ? clampInt(raw.durationSecs, 5, 900, 30) : undefined,
    perSide: raw.perSide ? true : undefined,
    loadKg: Number.isFinite(load) && load > 0 ? Math.round(load * 2) / 2 : undefined,
    loadNote: raw.loadNote ? String(raw.loadNote).trim().slice(0, 60) : undefined,
    restSecs: clampInt(raw.restSecs, 0, 600, 60),
  };
}

export function gymWorkoutFromDraft(draft: GymWorkoutDraft): GymWorkout {
  return {
    ...newGymWorkout(),
    source: "coach",
    name: String(draft.name ?? "Palestra").slice(0, 80),
    description: draft.description ? String(draft.description).slice(0, 300) : undefined,
    exercises: (draft.exercises ?? []).map((e) => cleanExercise(e)),
  };
}

/** Salva la scheda del coach; se esiste già una scheda con lo stesso nome la aggiorna. */
export async function saveGymDraft(draft: GymWorkoutDraft): Promise<GymWorkout> {
  const next = gymWorkoutFromDraft(draft);
  const same = (await stored()).find((w) => !w.deleted && !w.presetId && w.name.toLowerCase() === next.name.toLowerCase());
  return saveGymWorkout(same ? { ...next, id: same.id, createdAt: same.createdAt } : next);
}

const REP_SECS = 4;

/** Secondi di lavoro di una serie (stima per le ripetizioni). */
export function setWorkSecs(e: GymExercise): number {
  const sides = e.perSide ? 2 : 1;
  return (e.durationSecs ?? (e.reps ?? 10) * REP_SECS) * sides;
}

/** Durata stimata della scheda, cambi di attrezzo compresi. */
export function gymDurationSecs(w: Pick<GymWorkout, "exercises">): number {
  let total = 0;
  for (const e of w.exercises) total += e.sets * setWorkSecs(e) + Math.max(0, e.sets - 1) * e.restSecs + 60;
  return Math.round(total / 60) * 60;
}

export function gymSetCount(w: Pick<GymWorkout, "exercises">): number {
  return w.exercises.reduce((n, e) => n + e.sets, 0);
}

/** "4×6 · 60 kg", "3×45″ per lato" */
export function exerciseDose(e: Pick<GymExercise, "sets" | "reps" | "durationSecs" | "perSide" | "loadKg" | "loadNote">): string {
  const amount = e.durationSecs ? `${e.durationSecs}″` : `${e.reps ?? 10}`;
  const load = e.loadKg ? ` · ${e.loadKg} kg` : e.loadNote ? ` · ${e.loadNote}` : "";
  return `${e.sets}×${amount}${e.perSide ? " per lato" : ""}${load}`;
}

/** Falso per gli esercizi a corpo libero: il disegnino non mostra il peso. */
export function hasLoad(e: Pick<GymExercise, "loadKg" | "loadNote">): boolean {
  return Boolean(e.loadKg) || !/corpo libero|senza (peso|carico)/i.test(e.loadNote ?? "");
}

export function isGymEntry(entry: Pick<CalendarEntry, "sport">): boolean {
  return entry.sport === GYM_SPORT;
}

/** TSS indicativo di una seduta di forza (circa 35 l'ora). */
export function gymPlannedTss(durationSecs: number): number {
  return Math.round((durationSecs / 3600) * 35);
}

/** Mette la scheda sul calendario come sessione pianificata. */
export async function planGymWorkout(workout: GymWorkout, date: string, opts: { coach?: boolean } = {}): Promise<CalendarEntry> {
  const durationSecs = gymDurationSecs(workout);
  return saveCalendarEntry({
    id: "",
    date,
    entryType: "planned",
    title: workout.name,
    workoutId: workout.id,
    sport: GYM_SPORT,
    durationSecs,
    plannedTss: gymPlannedTss(durationSecs),
    notes: workout.exercises.map((e) => `${e.name} ${exerciseDose(e)}`).join(" · ").slice(0, 400),
    coachPlan: opts.coach ? true : undefined,
  });
}
