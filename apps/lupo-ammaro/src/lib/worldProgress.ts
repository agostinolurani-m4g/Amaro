// Progressi di Amaralta: documento "world_progress" (locale + sync server come worldProgress).
// La logica pura sta in shared/engine/worldPackProgress.mjs. Non importare src/world/ da qui:
// il sync lo usa anche la build web, che il mondo 3D non lo include.
import { getDoc, saveDoc } from "../hooks/useStorage";
import {
  applyRide,
  chooseJersey,
  ghostDistance as ghostDistanceCore,
  normalizeProgress,
  routeSplits as routeSplitsCore,
} from "../../shared/engine/worldPackProgress.mjs";

export interface WorldRecord {
  seconds: number;
  date: string;
  /** [metri dalla partenza, secondi] */
  splits: [number, number][];
}

/** Contatori di un solo dispositivo: crescono soltanto, così la fusione non raddoppia. */
export interface WorldDeviceTally {
  rides: number;
  climbM: number;
  distanceM: number;
  finished: Record<string, number>;
}

export interface WorldProgress {
  records: Record<string, WorldRecord>;
  totalClimbM: number;
  totalDistanceM: number;
  rides: number;
  finished: Record<string, number>;
  jersey: string;
  unlocked: Record<string, string>;
  updatedAt: string;
  /** Quando è stata scelta la maglia. */
  jerseyAt: string;
  devices: Record<string, WorldDeviceTally>;
}

export interface Jersey {
  id: string;
  name: string;
  rule: string;
  color: number;
  accent: number;
}

export const JERSEYS: Jersey[] = [
  { id: "amaro", name: "Maglia Amaro", rule: "Sempre disponibile.", color: 0xff0a54, accent: 0xffffff },
  { id: "stelvio", name: "Maglia dello Stelvio", rule: "Finisci lo Stelvio da Bormio o da Prato.", color: 0xf4f6f8, accent: 0x1d3557 },
  { id: "gavia", name: "Maglia del Gavia", rule: "Finisci il Gavia da Bormio o da Ponte di Legno.", color: 0x0f7c8c, accent: 0xe9f5f6 },
  { id: "fiandre", name: "Leone delle Fiandre", rule: "Finisci Oude Kwaremont e Paterberg.", color: 0xffd400, accent: 0x111111 },
  { id: "salite", name: "Tutte le Salite Amaro", rule: "Finisci tutte e 12 le Salite Amaro.", color: 0x5b2a86, accent: 0xf5b301 },
  { id: "everest", name: "Everesting a rate", rule: "Somma 8.848 m di dislivello.", color: 0x14213d, accent: 0x9ad1ff },
  { id: "costanza", name: "Costanza", rule: "Completa 20 uscite.", color: 0x2d6a4f, accent: 0xd8f3dc },
];

const DOC = "world_progress";
/** Identità di questo dispositivo: resta in locale, non entra nel sync. */
const DEVICE_DOC = "world_device";

async function deviceId(): Promise<string> {
  const stored = await getDoc<{ id?: string }>(DEVICE_DOC);
  if (stored?.id) return stored.id;
  const id = crypto.randomUUID();
  await saveDoc(DEVICE_DOC, { id });
  return id;
}

export async function loadWorldProgress(): Promise<WorldProgress> {
  return normalizeProgress(await getDoc<unknown>(DOC).catch(() => null));
}

export async function saveWorldRide(ride: {
  routeId: string;
  seconds: number;
  distanceM: number;
  climbedM: number;
  finished: boolean;
  splits: [number, number][];
}): Promise<{ progress: WorldProgress; newRecord: boolean; previousSecs: number | null; unlocked: Jersey[] }> {
  const device = await deviceId();
  // qui un errore di lettura deve fermare tutto: meglio non salvare che azzerare i progressi
  const current = await getDoc<unknown>(DOC);
  const { progress, newRecord, previousSecs, unlockedIds } = applyRide(current, ride, device, new Date().toISOString());
  await saveDoc(DOC, progress);
  return { progress, newRecord, previousSecs, unlocked: JERSEYS.filter((j) => unlockedIds.includes(j.id)) };
}

export async function selectJersey(id: string): Promise<WorldProgress> {
  const current = await getDoc<unknown>(DOC);
  const next = chooseJersey(current, id, new Date().toISOString());
  if (next.jersey === id) await saveDoc(DOC, next);
  return next;
}

export function ghostDistance(record: WorldRecord, seconds: number): number {
  return ghostDistanceCore(record, seconds);
}

export function routeSplits(points: [number, number][]): [number, number][] {
  return routeSplitsCore(points);
}
