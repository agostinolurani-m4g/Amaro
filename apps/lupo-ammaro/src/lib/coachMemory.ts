// Memoria del coach: documento "coach_memory" (locale + sync server come coachMemory).
// Contiene dolori, note, profilo atleta, briefing, vincoli, analisi sedute e messaggio del mattino.
import { getDoc, saveDoc } from "../hooks/useStorage";
import {
  hydrateCoachStoreFromMemory,
  loadAthleteProfile,
  loadBriefing,
  loadConstraints,
} from "./coachStore";
import type {
  AthletePlanSettings,
  CoachMemory,
  CoachNote,
  PainEntry,
  SessionAnalysisRecord,
} from "../types";

const DOC = "coach_memory";
const MAX_LIVE_NOTES = 30;
const MAX_ANALYSES = 60;

let cache: CoachMemory | null = null;
let queue: Promise<unknown> = Promise.resolve();

function nowIso(): string {
  return new Date().toISOString();
}

function today(): string {
  return nowIso().slice(0, 10);
}

function emptyMemory(): CoachMemory {
  return { pains: [], notes: [], updatedAt: "" };
}

function normalize(raw: unknown): CoachMemory {
  const m = (raw && typeof raw === "object" ? raw : {}) as Partial<CoachMemory>;
  return {
    ...m,
    pains: Array.isArray(m.pains) ? m.pains.filter((p) => p && p.id) : [],
    notes: Array.isArray(m.notes) ? m.notes.filter((n) => n && n.id) : [],
    updatedAt: typeof m.updatedAt === "string" ? m.updatedAt : "",
  };
}

/** Prima apertura: importa quanto stava in localStorage e nelle impostazioni atleta. */
async function migrate(): Promise<CoachMemory> {
  const mem = emptyMemory();
  const briefing = loadBriefing();
  const profile = loadAthleteProfile();
  const constraints = loadConstraints();
  if (briefing) mem.briefing = briefing;
  if (profile) mem.athleteProfile = profile;
  if (constraints.length) mem.constraints = constraints;
  const settings = await getDoc<AthletePlanSettings>("athlete_settings").catch(() => null);
  const injuries = settings?.injuries?.trim();
  if (injuries) {
    const now = nowIso();
    mem.notes.push({
      id: crypto.randomUUID(),
      text: `Infortuni dichiarati: ${injuries}`,
      date: today(),
      source: "athlete",
      updatedAt: now,
    });
  }
  mem.updatedAt = nowIso();
  return mem;
}

async function readRaw(): Promise<CoachMemory> {
  if (cache) return cache;
  const stored = await getDoc<CoachMemory>(DOC).catch(() => null);
  let mem: CoachMemory;
  if (stored && typeof stored === "object" && (stored as CoachMemory).updatedAt) {
    mem = normalize(stored);
  } else {
    mem = await migrate();
    await saveDoc(DOC, mem).catch(() => undefined);
  }
  cache = mem;
  return mem;
}

/** Applica una modifica in coda (niente corse tra scritture) e salva. */
function mutate<T>(fn: (mem: CoachMemory) => T): Promise<T> {
  const run = queue.then(async () => {
    const mem = await readRaw();
    const result = fn(mem);
    mem.updatedAt = nowIso();
    cache = mem;
    await saveDoc(DOC, mem);
    return result;
  });
  queue = run.catch(() => undefined);
  return run;
}

/** Carica la memoria dal documento (può essere stata aggiornata dal sync) e allinea localStorage. */
export async function loadCoachMemory(): Promise<CoachMemory> {
  await queue;
  cache = null;
  const mem = await readRaw();
  hydrateCoachStoreFromMemory(mem);
  return mem;
}

export async function saveCoachMemory(mem: CoachMemory): Promise<void> {
  await mutate((cur) => {
    Object.assign(cur, normalize(mem));
  });
}

/** Usata da coachStore.ts per scrivere in background briefing/profilo/vincoli. */
export function mirrorCoachField(patch: Partial<Pick<CoachMemory, "briefing" | "athleteProfile" | "constraints">>): void {
  void mutate((mem) => {
    Object.assign(mem, patch);
  }).catch(() => undefined);
}

export async function addPain(
  input: Omit<PainEntry, "id" | "updatedAt" | "since" | "status"> & Partial<Pick<PainEntry, "since" | "status">>,
): Promise<PainEntry> {
  return mutate((mem) => {
    const pain: PainEntry = {
      ...input,
      zone: input.zone.trim().slice(0, 80),
      id: crypto.randomUUID(),
      since: input.since ?? today(),
      status: input.status ?? "active",
      updatedAt: nowIso(),
    };
    mem.pains.push(pain);
    return pain;
  });
}

export async function updatePain(id: string, patch: Partial<Omit<PainEntry, "id">>): Promise<PainEntry | null> {
  return mutate((mem) => {
    const idx = mem.pains.findIndex((p) => p.id === id);
    if (idx < 0) return null;
    const next: PainEntry = { ...mem.pains[idx], ...patch, id, updatedAt: nowIso() };
    mem.pains[idx] = next;
    return next;
  });
}

export async function listActivePains(): Promise<PainEntry[]> {
  const mem = await readRaw();
  return mem.pains.filter((p) => p.status !== "resolved");
}

export async function addNote(text: string, source: CoachNote["source"]): Promise<CoachNote | null> {
  const clean = text.trim().slice(0, 600);
  if (!clean) return null;
  return mutate((mem) => {
    const now = nowIso();
    const note: CoachNote = { id: crypto.randomUUID(), text: clean, date: today(), source, updatedAt: now };
    mem.notes.push(note);
    const live = mem.notes.filter((n) => !n.deleted).sort((a, b) => a.date.localeCompare(b.date) || a.updatedAt.localeCompare(b.updatedAt));
    const excess = live.length - MAX_LIVE_NOTES;
    for (const old of live.slice(0, Math.max(0, excess))) {
      old.deleted = true;
      old.text = "";
      old.updatedAt = now;
    }
    return note;
  });
}

export async function removeNote(id: string): Promise<void> {
  await mutate((mem) => {
    const note = mem.notes.find((n) => n.id === id);
    if (!note) return;
    note.deleted = true;
    note.text = "";
    note.updatedAt = nowIso();
  });
}

export async function listNotes(): Promise<CoachNote[]> {
  const mem = await readRaw();
  return mem.notes.filter((n) => !n.deleted);
}

export async function saveSessionAnalysis(record: SessionAnalysisRecord): Promise<void> {
  await mutate((mem) => {
    const all = { ...(mem.analyses ?? {}), [record.entryId]: record };
    const keep = Object.values(all)
      .sort((a, b) => b.analyzedAt.localeCompare(a.analyzedAt))
      .slice(0, MAX_ANALYSES);
    mem.analyses = Object.fromEntries(keep.map((r) => [r.entryId, r]));
  });
}

export async function getSessionAnalysis(entryId: string): Promise<SessionAnalysisRecord | null> {
  const mem = await readRaw();
  return mem.analyses?.[entryId] ?? null;
}

export async function saveMorning(date: string, text: string): Promise<void> {
  await mutate((mem) => {
    mem.morning = { date, text };
  });
}

export async function getMorning(date: string): Promise<string | null> {
  const mem = await readRaw();
  return mem.morning && mem.morning.date === date ? mem.morning.text : null;
}
