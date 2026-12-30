/**
 * Progressi dei Percorsi: parte pura (validazione, fusione fra dispositivi, record, maglie).
 * La usano l'app (`src/lib/worldProgress.ts`, `syncMerge.ts`) e il server Node; la fusione ha
 * un gemello in `apps/web/app/wattlab_sync.py`: se cambia qui, cambia anche lì.
 *
 * I totali stanno in contatori per dispositivo che crescono soltanto: fondendo si tiene il
 * massimo di ciascuno e si somma fra dispositivi, così risincronizzare non raddoppia nulla.
 */

/** @typedef {import("../../src/lib/worldProgress").WorldProgress} WorldProgress */
/** @typedef {import("../../src/lib/worldProgress").WorldRecord} WorldRecord */

export const DEFAULT_JERSEY = "amaro";
const ALWAYS = "2026-01-01T00:00:00.000Z";
export const EVEREST_M = 8848;
export const COSTANZA_RIDES = 20;
/** Sotto questa distanza un'uscita non finita non conta fra le 20. */
const MIN_RIDE_M = 500;
/** Il primo parziale deve stare entro questa distanza dalla partenza. */
const START_TOLERANCE_M = 300;
const MAX_SPLITS = 200;

/** Le salite del gruppo "Salite Amaro" di src/world/data.ts (il test controlla che coincidano). */
export const SALITE_AMARO = Object.freeze([
  "stelvio-prato", "gavia", "alpe-huez", "finestre", "nivolet", "giau",
  "lesima", "pentema", "kwaremont", "paterberg", "robecchino", "zibidino",
]);

const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const num = (v) => (typeof v === "number" && Number.isFinite(v) && v > 0 ? v : 0);
const text = (v) => (typeof v === "string" ? v : "");
const entries = (v) => (isObject(v) ? Object.entries(v).filter(([k]) => k && k !== "__proto__") : []);

/**
 * Assottiglia i parziali [metri, secondi] a 200 punti al massimo, tenendo primo e ultimo.
 * @param {unknown} points
 * @returns {[number, number][]}
 */
export function routeSplits(points) {
  if (!Array.isArray(points)) return [];
  const clean = points.filter(
    (p) => Array.isArray(p) && Number.isFinite(p[0]) && Number.isFinite(p[1]) && p[0] >= 0 && p[1] >= 0,
  );
  const n = clean.length;
  const size = Math.min(n, MAX_SPLITS);
  return Array.from({ length: size }, (_, i) => {
    const p = clean[n <= MAX_SPLITS ? i : Math.round((i * (n - 1)) / (size - 1))];
    return /** @type {[number, number]} */ ([p[0], p[1]]);
  });
}

/**
 * Metri percorsi dal fantasma dopo `seconds` secondi, interpolati; fermo all'arrivo.
 * @param {WorldRecord} record
 * @param {number} seconds
 */
export function ghostDistance(record, seconds) {
  const splits = record?.splits ?? [];
  if (!splits.length || !(seconds > 0)) return 0;
  let prevM = 0;
  let prevS = 0;
  for (const [m, s] of splits) {
    if (seconds <= s) return s > prevS ? prevM + ((m - prevM) * (seconds - prevS)) / (s - prevS) : m;
    prevM = m;
    prevS = s;
  }
  return prevM;
}

function cleanRecord(raw) {
  if (!isObject(raw) || !num(raw.seconds)) return null;
  return { seconds: raw.seconds, date: text(raw.date), splits: routeSplits(raw.splits) };
}

function cleanTally(raw) {
  const finished = {};
  for (const [route, n] of entries(raw?.finished)) if (num(n)) finished[route] = Math.floor(n);
  return {
    rides: Math.floor(num(raw?.rides)),
    climbM: num(raw?.climbM),
    distanceM: num(raw?.distanceM),
    finished,
  };
}

/** Negativo se `a` è il record migliore; a parità di tempo decide in modo stabile. */
function compareRecords(a, b) {
  if (a.seconds !== b.seconds) return a.seconds - b.seconds;
  if (a.date !== b.date) return a.date < b.date ? -1 : 1;
  const x = JSON.stringify(a.splits);
  const y = JSON.stringify(b.splits);
  return x < y ? -1 : x > y ? 1 : 0;
}

function earned(p) {
  const done = (id) => (p.finished[id] ?? 0) > 0;
  return [
    ["amaro", true],
    ["stelvio", done("stelvio-bormio") || done("stelvio-prato")],
    ["gavia", done("gavia-bormio") || done("gavia")],
    ["fiandre", done("kwaremont") && done("paterberg")],
    ["salite", SALITE_AMARO.every(done)],
    ["everest", p.totalClimbM >= EVEREST_M],
    ["costanza", p.rides >= COSTANZA_RIDES],
  ].filter(([, ok]) => ok).map(([id]) => /** @type {string} */ (id));
}

/** Ricalcola i totali dai contatori e sblocca le maglie meritate (non ne toglie mai). */
function settle(p) {
  p.rides = 0;
  p.totalClimbM = 0;
  p.totalDistanceM = 0;
  p.finished = {};
  for (const id of Object.keys(p.devices).sort()) {
    const t = p.devices[id];
    p.rides += t.rides;
    p.totalClimbM += t.climbM;
    p.totalDistanceM += t.distanceM;
    for (const [route, n] of Object.entries(t.finished)) p.finished[route] = (p.finished[route] ?? 0) + n;
  }
  for (const id of earned(p)) p.unlocked[id] ||= id === DEFAULT_JERSEY ? ALWAYS : p.updatedAt || ALWAYS;
  return p;
}

/**
 * Legge con diffidenza un documento salvato o arrivato dal sync.
 * @param {unknown} raw
 * @returns {WorldProgress}
 */
export function normalizeProgress(raw) {
  const src = isObject(raw) ? raw : {};
  const records = {};
  for (const [route, rec] of entries(src.records)) {
    const clean = cleanRecord(rec);
    if (clean) records[route] = clean;
  }
  const devices = {};
  for (const [id, tally] of entries(src.devices)) devices[id] = cleanTally(tally);
  const unlocked = {};
  for (const [id, date] of entries(src.unlocked)) if (text(date)) unlocked[id] = date;
  return settle({
    records,
    totalClimbM: 0,
    totalDistanceM: 0,
    rides: 0,
    finished: {},
    jersey: text(src.jersey) || DEFAULT_JERSEY,
    jerseyAt: text(src.jerseyAt),
    unlocked,
    devices,
    updatedAt: text(src.updatedAt),
  });
}

/**
 * Fusione fra due copie: commutativa e ripetibile senza effetti.
 * @param {unknown} a
 * @param {unknown} b
 * @returns {WorldProgress | null}
 */
export function mergeWorldProgress(a, b) {
  if (!isObject(a) && !isObject(b)) return null;
  const x = normalizeProgress(a);
  const y = normalizeProgress(b);
  for (const [route, rec] of Object.entries(y.records)) {
    if (!x.records[route] || compareRecords(rec, x.records[route]) < 0) x.records[route] = rec;
  }
  for (const [id, t] of Object.entries(y.devices)) {
    const prev = x.devices[id] ?? cleanTally(null);
    const finished = { ...prev.finished };
    for (const [route, n] of Object.entries(t.finished)) finished[route] = Math.max(finished[route] ?? 0, n);
    x.devices[id] = {
      rides: Math.max(prev.rides, t.rides),
      climbM: Math.max(prev.climbM, t.climbM),
      distanceM: Math.max(prev.distanceM, t.distanceM),
      finished,
    };
  }
  for (const [id, date] of Object.entries(y.unlocked)) {
    if (!x.unlocked[id] || date < x.unlocked[id]) x.unlocked[id] = date;
  }
  if (y.jerseyAt > x.jerseyAt || (y.jerseyAt === x.jerseyAt && y.jersey > x.jersey)) {
    x.jersey = y.jersey;
    x.jerseyAt = y.jerseyAt;
  }
  if (y.updatedAt > x.updatedAt) x.updatedAt = y.updatedAt;
  return settle(x);
}

/**
 * Registra un'uscita sul contatore di questo dispositivo.
 * @param {unknown} progress
 * @param {{ routeId: string, seconds: number, distanceM: number, climbedM: number, finished: boolean, splits: [number, number][] }} ride
 * @param {string} deviceId
 * @param {string} now data ISO
 */
export function applyRide(progress, ride, deviceId, now) {
  const next = normalizeProgress(progress);
  const before = new Set(Object.keys(next.unlocked));
  const splits = routeSplits(ride.splits);
  const fromStart = !splits.length || splits[0][0] <= START_TOLERANCE_M;
  const completed = Boolean(ride.finished && ride.routeId && fromStart);
  const previousSecs = next.records[ride.routeId]?.seconds ?? null;
  const newRecord = completed && num(ride.seconds) > 0 && (previousSecs === null || ride.seconds < previousSecs);
  if (newRecord) next.records[ride.routeId] = { seconds: ride.seconds, date: now, splits };

  const tally = next.devices[deviceId] ?? cleanTally(null);
  if (completed || num(ride.distanceM) >= MIN_RIDE_M) tally.rides += 1;
  tally.climbM += num(ride.climbedM);
  tally.distanceM += num(ride.distanceM);
  if (completed) tally.finished[ride.routeId] = (tally.finished[ride.routeId] ?? 0) + 1;
  next.devices[deviceId] = tally;
  next.updatedAt = now;
  settle(next);
  const unlockedIds = Object.keys(next.unlocked).filter((id) => !before.has(id));
  return { progress: next, newRecord, previousSecs, unlockedIds };
}

/**
 * Cambia maglia, solo fra quelle sbloccate.
 * @param {unknown} progress
 * @param {string} id
 * @param {string} now data ISO
 */
export function chooseJersey(progress, id, now) {
  const next = normalizeProgress(progress);
  if (!Object.hasOwn(next.unlocked, id)) return next;
  return { ...next, jersey: id, jerseyAt: now, updatedAt: now };
}
