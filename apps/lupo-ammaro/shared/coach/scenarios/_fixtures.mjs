// Generatori di dati sintetici per gli scenari del coach: attività, serie di potenza, check-in, impostazioni.
// Tutto è deterministico (niente Math.random, niente Date.now): `TODAY` è fisso.
import { addDaysIso, weekdayIndex, WEEKDAYS } from "../../engine/dates.mjs";
import { MMP_WINDOWS } from "../../engine/load.mjs";

/** Mercoledì fisso: i risultati non dipendono dal giorno in cui si lancia la batteria. */
export const TODAY = "2026-03-11";

/** Data relativa a TODAY (offset in giorni, negativo = passato). */
export const day = (offset) => addDaysIso(TODAY, offset);

let seq = 0;
const nextId = (tag) => `${tag}-${++seq}`;

// ---------------------------------------------------------------------------
// Curva di potenza (MMP) sintetica
// ---------------------------------------------------------------------------

/**
 * MMP sulle finestre standard (`MMP_WINDOWS`) da un modello CP/W' più un picco di sprint.
 * Sopra i 30' la potenza cala leggermente (la CP non si regge per ore).
 */
export function mmpFromModel({ cp, wPrime = 18000, pmax = 1000 }) {
  return MMP_WINDOWS.map((t) => {
    let p = cp + wPrime / t;
    if (t < 120) p = Math.min(p, pmax * Math.exp(-t / 180));
    if (t > 1800) p *= 1 - 0.02 * Math.log2(t / 1800) - 0.01;
    else if (t === 1800) p *= 0.99;
    return Math.round(p);
  });
}

const scaleMmp = (mmp, k) => mmp.map((w) => Math.round(w * k));

// ---------------------------------------------------------------------------
// Attività
// ---------------------------------------------------------------------------

/**
 * Uscita svolta. `tss` e `ifactor` determinano la durata; NP = IF × FTP.
 * @param {{daysAgo:number, tss:number, ifactor?:number, ftp:number, sport?:string, title?:string, mmp?:number[], lthr?:number, decoupling?:number, rpe?:number, compliance?:number, plannedTss?:number, sessionType?:string, notes?:string, id?:string, hasSeries?:boolean}} o
 */
export function ride(o) {
  const ifactor = o.ifactor ?? (o.tss >= 90 ? 0.8 : o.tss >= 60 ? 0.74 : 0.65);
  const hours = o.tss / (ifactor * ifactor * 100);
  const np = Math.round(ifactor * o.ftp);
  const durationSecs = Math.max(900, Math.round((hours * 3600) / 60) * 60);
  const a = {
    id: o.id ?? nextId("act"),
    date: day(-o.daysAgo),
    title: o.title ?? (o.tss >= 90 ? "Uscita lunga" : o.tss >= 60 ? "Uscita media" : "Uscita facile"),
    entryType: "completed",
    sport: o.sport ?? "ride",
    durationSecs,
    np,
    avgPower: Math.round(np * 0.93),
    maxPower: Math.round(np * 2.2),
    ifactor: Math.round(ifactor * 100) / 100,
    tss: Math.round(o.tss),
    kj: Math.round((np * 0.93 * durationSecs) / 1000),
    decoupling: o.decoupling ?? 3,
    compliance: o.compliance ?? 95,
  };
  if (o.lthr) a.avgHr = Math.round(o.lthr * (0.62 + ifactor * 0.3));
  if (o.mmp) a.mmp = o.mmp;
  if (o.rpe != null) a.rpe = o.rpe;
  if (o.plannedTss != null) a.plannedTss = o.plannedTss;
  if (o.sessionType) a.sessionType = o.sessionType;
  if (o.notes) a.notes = o.notes;
  if (o.hasSeries) a.hasSeries = true;
  return a;
}

/**
 * Storico regolare: `pattern` = TSS per giorno della settimana (lun..dom), oppure una funzione
 * `(settimaneFa) => pattern`. Una uscita su 7 porta l'MMP "pieno", le altre l'82%.
 * `stopLast` = giorni di stop prima di oggi (rientro).
 */
export function history({ ftp, weeks, pattern, stopLast = 0, mmp, lthr, includeToday = false, sport = "ride" }) {
  const out = [];
  const start = -(weeks * 7);
  const end = includeToday ? 0 : -1;
  let n = 0;
  for (let d = start; d <= end - stopLast; d++) {
    const date = day(d);
    const weeksAgo = Math.floor(-d / 7);
    const pat = typeof pattern === "function" ? pattern(weeksAgo) : pattern;
    const tss = pat[weekdayIndex(date)] ?? 0;
    if (!tss) continue;
    n++;
    out.push(
      ride({
        daysAgo: -d,
        tss,
        ftp,
        lthr,
        sport,
        mmp: mmp ? scaleMmp(mmp, n % 7 === 3 ? 1 : 0.82) : undefined,
        sessionType: tss >= 90 ? "z2" : tss >= 60 ? "tempo" : "recovery",
      }),
    );
  }
  return out;
}

/** Seduta pianificata (entryType "planned"). */
export function planned({ offset, title, min, tss, sessionType, notes, id }) {
  return {
    id: id ?? nextId("plan"),
    date: day(offset),
    title,
    entryType: "planned",
    durationSecs: min * 60,
    plannedTss: tss,
    sessionType,
    notes: notes ?? `${title} pianificato`,
  };
}

// ---------------------------------------------------------------------------
// Serie di potenza (punti ogni `step` secondi, come i sessionSeries dell'app)
// ---------------------------------------------------------------------------

/** 10' Z1-2, 5 × (5' a 110% + 3' a 50%), 5' di defaticamento: lo stesso workout dei test del motore. */
export const BLOCKS_5X5 = [
  { type: "step", label: "Scaldamento", kind: "warmup", durationSecs: 600, targetPctFtp: 55 },
  {
    type: "repeat",
    count: 5,
    steps: [
      { label: "Lavoro", kind: "interval", durationSecs: 300, targetPctFtp: 110 },
      { label: "Recupero", kind: "recovery", durationSecs: 180, targetPctFtp: 50 },
    ],
  },
  { type: "step", label: "Defaticamento", kind: "cooldown", durationSecs: 300, targetPctFtp: 45 },
];
const PLAN_SECS = 600 + 5 * 480 + 300;

/**
 * Serie di un 5×5' al 110% FTP. `mult(i)` scala la potenza del lavoro i-esimo (1 = perfetto);
 * `drift` = aumento di FC (bpm) lungo la seduta.
 */
export function intervalSeries({ ftp, mult = () => 1, step = 5, drift = 0 }) {
  const pts = [];
  for (let t = 0; t < PLAN_SECS; t += step) {
    let w;
    let target;
    if (t < 600) w = target = 0.55 * ftp;
    else if (t >= PLAN_SECS - 300) w = target = 0.45 * ftp;
    else {
      const r = t - 600;
      const idx = Math.floor(r / 480);
      const inWork = r % 480 < 300;
      target = (inWork ? 1.1 : 0.5) * ftp;
      w = inWork ? target * mult(idx) : target;
    }
    w += 2 * Math.sin(t / 3);
    pts.push({
      t,
      power: Math.max(0, Math.round(w)),
      hr: 118 + Math.round(w / 8) + Math.round((drift * t) / PLAN_SECS),
      cadence: 90,
      target: Math.round(target),
    });
  }
  return pts;
}

/**
 * Uscita libera lunga (senza workout): potenza di fondo ~`pct` × FTP con un po' di variabilità
 * e FC che sale di `hrDrift` bpm tra inizio e fine.
 */
export function freeRideSeries({ ftp, hours = 3, pct = 0.62, hrStart = 122, hrDrift = 30, step = 5 }) {
  const pts = [];
  const total = Math.round(hours * 3600);
  for (let t = 0; t < total; t += step) {
    const w = ftp * pct * (1 + 0.06 * Math.sin(t / 240) + 0.03 * Math.sin(t / 37));
    pts.push({ t, power: Math.round(w), hr: Math.round(hrStart + (hrDrift * t) / total), cadence: 88 });
  }
  return pts;
}

// ---------------------------------------------------------------------------
// Check-in, impostazioni, contesto
// ---------------------------------------------------------------------------

export function checkin(offset, o = {}) {
  return { date: day(offset), sleep: 4, fatigue: 2, soreness: 2, stress: 2, motivation: 4, ...o };
}

export const AVAIL_DEFAULT = { mon: 60, tue: 60, wed: 90, thu: 60, fri: 0, sat: 180, sun: 150 };

/** Impostazioni atleta complete (tutti i campi di AthletePlanSettings). */
export function settings(o = {}) {
  return {
    goal: "Stare in forma",
    events: [],
    availability: { ...AVAIL_DEFAULT },
    outdoorDays: [],
    maxHoursWeek: 8,
    experience: "intermedio",
    likes: [],
    avoid: [],
    constraints: [],
    onboarded: true,
    ...o,
    ...(o.availability ? { availability: { ...AVAIL_DEFAULT, ...o.availability } } : {}),
  };
}

export function event(o) {
  return { id: nextId("ev"), name: "Evento", type: "granfondo", priority: "A", ...o };
}

export function pain(o) {
  return { id: nextId("pain"), severity: 2, status: "active", updatedAt: `${TODAY}T08:00:00.000Z`, ...o, since: o.since ?? TODAY };
}

export function note(text, daysAgo = 5) {
  return { id: nextId("note"), text, date: day(-daysAgo), source: "coach", updatedAt: `${day(-daysAgo)}T08:00:00.000Z` };
}

export function emptyRecords() {
  return { bests: {}, maxDurationSecs: 0, maxDistanceM: 0, maxWorkKj: 0 };
}

/** Contesto atleta nella forma di `CoachContext` (src/types.ts). */
export function context(o = {}) {
  return {
    profile: { name: "Atleta Prova", heightCm: 178, weightKg: 72, ftpWatts: 220, sex: "m", birthYear: 1988, hrMax: 188, lthr: 168, ...o.profile },
    goal: o.goal,
    activities: o.activities ?? [],
    planned: o.planned ?? [],
    workouts: [],
    records: emptyRecords(),
    sessionSeries: o.sessionSeries,
    sessionBlocks: o.sessionBlocks ?? {},
    settings: o.settings ?? settings(),
    checkins: o.checkins ?? [],
    lifeBlocks: o.lifeBlocks ?? [],
    today: TODAY,
    memory: { pains: o.pains ?? [], notes: o.notes ?? [] },
  };
}

export { WEEKDAYS };
