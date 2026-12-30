import type { CalendarEntry, CoachMemory, CoachNote, GymWorkout, LifeBlock, PainEntry, SessionAnalysisRecord, Workout } from "../types";
import { mergeWorldProgress } from "../../shared/engine/worldPackProgress.mjs";
import type { WorldProgress } from "./worldProgress";

function stamp(entry: { updatedAt?: string; createdAt?: string; date?: string }): string {
  return entry.updatedAt ?? entry.createdAt ?? (entry.date ? `${entry.date}T00:00:00.000Z` : "");
}

export function mergeCalendarEntries(a: CalendarEntry[], b: CalendarEntry[]): CalendarEntry[] {
  const map = new Map<string, CalendarEntry>();
  for (const e of [...a, ...b]) {
    if (!e.id) continue;
    const prev = map.get(e.id);
    if (!prev || stamp(e) >= stamp(prev)) map.set(e.id, e);
  }
  return [...map.values()].sort((x, y) => x.date.localeCompare(y.date));
}

export function mergeLifeBlocks(a: LifeBlock[], b: LifeBlock[]): LifeBlock[] {
  const map = new Map<string, LifeBlock>();
  for (const e of [...a, ...b]) {
    if (!e.id) continue;
    const prev = map.get(e.id);
    if (!prev || stamp(e) >= stamp(prev)) map.set(e.id, e);
  }
  return [...map.values()].sort((x, y) => (x.date ?? x.weekday ?? "").localeCompare(y.date ?? y.weekday ?? ""));
}

export function mergeWorkouts(a: Workout[], b: Workout[]): Workout[] {
  const map = new Map<string, Workout>();
  for (const e of [...a, ...b]) {
    if (!e.id) continue;
    const prev = map.get(e.id);
    if (!prev || stamp(e) >= stamp(prev)) map.set(e.id, e);
  }
  return [...map.values()];
}

export function mergeGymWorkouts(a: GymWorkout[], b: GymWorkout[]): GymWorkout[] {
  const map = new Map<string, GymWorkout>();
  for (const e of [...a, ...b]) {
    if (!e.id) continue;
    const prev = map.get(e.id);
    if (!prev || stamp(e) >= stamp(prev)) map.set(e.id, e);
  }
  return [...map.values()];
}

function mergeByUpdatedAt<T extends { id: string; updatedAt: string }>(a: T[], b: T[]): T[] {
  const map = new Map<string, T>();
  for (const e of [...a, ...b]) {
    if (!e?.id) continue;
    const prev = map.get(e.id);
    if (!prev || (e.updatedAt ?? "") >= (prev.updatedAt ?? "")) map.set(e.id, e);
  }
  return [...map.values()];
}

/** Memoria coach: pains/notes per id, analyses per entryId, campi singoli dal lato più recente. */
export function mergeCoachMemory(a?: CoachMemory | null, b?: CoachMemory | null): CoachMemory | null {
  if (!a) return b ?? null;
  if (!b) return a;
  const newer = (b.updatedAt ?? "") >= (a.updatedAt ?? "") ? b : a;
  const analyses: Record<string, SessionAnalysisRecord> = {};
  for (const rec of [...Object.values(a.analyses ?? {}), ...Object.values(b.analyses ?? {})]) {
    if (!rec?.entryId) continue;
    const prev = analyses[rec.entryId];
    if (!prev || rec.analyzedAt >= prev.analyzedAt) analyses[rec.entryId] = rec;
  }
  const keep = Object.values(analyses)
    .sort((x, y) => y.analyzedAt.localeCompare(x.analyzedAt))
    .slice(0, 60);
  return {
    pains: mergeByUpdatedAt<PainEntry>(a.pains ?? [], b.pains ?? []),
    notes: mergeByUpdatedAt<CoachNote>(a.notes ?? [], b.notes ?? []),
    athleteProfile: newer.athleteProfile ?? null,
    briefing: newer.briefing ?? null,
    constraints: newer.constraints,
    analyses: Object.fromEntries(keep.map((r) => [r.entryId, r])),
    morning: newer.morning ?? null,
    updatedAt: newer.updatedAt,
  };
}

export function mergeCheckins<T extends { date: string }>(a: T[], b: T[]): T[] {
  const map = new Map<string, T>();
  for (const e of [...a, ...b]) {
    map.set(e.date, e);
  }
  return [...map.values()].sort((x, y) => x.date.localeCompare(y.date)).slice(-90);
}

export function mergeChatMessages<T>(a: T[], b: T[]): T[] {
  const list = [...a, ...b];
  return list.slice(-30);
}

export interface SyncBundle {
  calendar: CalendarEntry[];
  lifeBlocks: LifeBlock[];
  chat: unknown[];
  checkins: unknown[];
  athleteSettings: unknown | null;
  profile: unknown | null;
  workouts: Workout[];
  gymWorkouts?: GymWorkout[];
  coachMemory?: CoachMemory | null;
  worldProgress?: WorldProgress | null;
  serverTime?: string;
}

export function mergeSyncBundles(local: SyncBundle, remote: SyncBundle): SyncBundle {
  return {
    calendar: mergeCalendarEntries(local.calendar ?? [], remote.calendar ?? []),
    lifeBlocks: mergeLifeBlocks(local.lifeBlocks ?? [], remote.lifeBlocks ?? []),
    chat: mergeChatMessages(local.chat ?? [], remote.chat ?? []),
    checkins: mergeCheckins(
      (local.checkins ?? []) as { date: string }[],
      (remote.checkins ?? []) as { date: string }[],
    ),
    athleteSettings: pickNewer(local.athleteSettings, remote.athleteSettings),
    profile: pickNewer(local.profile, remote.profile),
    workouts: mergeWorkouts(local.workouts ?? [], remote.workouts ?? []),
    gymWorkouts: mergeGymWorkouts(local.gymWorkouts ?? [], remote.gymWorkouts ?? []),
    coachMemory: mergeCoachMemory(local.coachMemory, remote.coachMemory),
    worldProgress: mergeWorldProgress(local.worldProgress, remote.worldProgress),
    serverTime: remote.serverTime ?? local.serverTime,
  };
}

function pickNewer(a: unknown, b: unknown): unknown {
  if (!b) return a ?? null;
  if (!a) return b;
  const ta = (a as { updatedAt?: string }).updatedAt ?? "";
  const tb = (b as { updatedAt?: string }).updatedAt ?? "";
  return tb >= ta ? b : a;
}
