import { addDaysIso, todayLocal } from "./dates.mjs";
import { isCycling } from "./sports.mjs";
import { MMP_WINDOWS } from "./load.mjs";
import { SESSION_TYPES } from "./workoutGen.mjs";

/*
 * Limitatori: dove l'atleta deve potenziare, ricavato dal profilo di potenza
 * (stile Coggan), dal modello fisiologico e dal carico recente.
 * Funzioni pure e deterministiche.
 */

/**
 * Tabella di riferimento: soglie inferiori W/kg per livello, dal "power profile chart"
 * di Andy Coggan (Training and Racing with a Power Meter). Ogni array ha 8 valori, uno per
 * livello, dal più basso al più alto (LEVELS).
 * FONTE: riproduzione della tabella di Coggan (foglio Google "Andy Coggan Power Profile",
 * docs.google.com/spreadsheets/d/1Oc0pm7IuyeQuQvttsfQ5Kr0pEDpG4qe96MkGG3exA2o), riga di
 * inizio di ogni fascia. VERIFICATA il 2026-12-21. Nota: copie diverse in rete hanno
 * leggere differenze (alcune usano soglie intermedie); qui la riga di inizio fascia.
 * La colonna FTP vale sia per 20' (x0.95) sia per 60'.
 */
export const LEVELS = [
  "Non allenato",
  "Discreto",
  "Moderato",
  "Buono",
  "Molto buono",
  "Eccellente",
  "Eccezionale",
  "Classe mondiale",
];

export const POWER_PROFILE_REFERENCE = {
  M: {
    5: [11.26, 12.89, 14.52, 16.15, 18.06, 19.69, 21.32, 22.95],
    60: [6.1, 6.79, 7.48, 8.17, 8.97, 9.66, 10.35, 11.04],
    300: [2.74, 3.36, 3.98, 4.6, 5.33, 5.95, 6.57, 7.19],
    ftp: [2.22, 2.75, 3.29, 3.82, 4.44, 4.98, 5.51, 6.04],
  },
  F: {
    5: [9.29, 10.58, 11.88, 13.17, 14.68, 15.97, 17.26, 18.56],
    60: [5.03, 5.57, 6.12, 6.66, 7.3, 7.84, 8.38, 8.93],
    300: [2.26, 2.82, 3.37, 3.93, 4.57, 5.13, 5.68, 6.24],
    ftp: [1.83, 2.32, 2.82, 3.31, 3.88, 4.38, 4.87, 5.36],
  },
};

// Soglie delle regole (tutte qui).
export const THRESHOLDS = {
  minCtlBase: 35, // CTL sotto: base aerobica da costruire
  lt1OverLt2Min: 0.68, // LT1/LT2 sotto: base aerobica bassa rispetto alla soglia
  decouplingHigh: 5, // % mediana nelle uscite lunghe
  longRideSecs: 5400,
  minDecouplingRides: 3,
  gapSoglia: 8, // punti score sotto il 5'
  gapVo2: 8, // punti sotto la media di 1' e FTP
  gapAnaerobic: 10, // 1' sotto il 5'
  wPrimeJkgLow: 150, // W' per kg
  gapSprint: 12, // 5 s sotto la media del resto
  durabilityPctLow: 92, // % del valore fresco dopo N kJ
  sessionsPerWeekLow: 3,
  complianceLow: 70,
  vlamaxHigh: 0.55,
  minPriority: 0.25,
  strengthScore: 55,
  maxLimiters: 2,
};

const WINDOW_DEFS = [
  { window: 5, label: "5 s (sprint)", table: "5" },
  { window: 60, label: "1 min (anaerobico)", table: "60" },
  { window: 300, label: "5 min (VO2max)", table: "300" },
  { window: 1200, label: "20 min (FTP)", table: "ftp", factor: 0.95 },
  { window: 3600, label: "60 min (resistenza)", table: "ftp", factor: 1 },
];

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const round1 = (v) => Math.round(v * 10) / 10;

/** Normalizza la curva best (array di {watts} o {secs,watts}) in mappa secondi → watt. */
function bestMap(best) {
  const map = new Map();
  (best ?? []).forEach((b, i) => {
    const secs = b?.secs ?? MMP_WINDOWS[i];
    const w = Number(b?.watts ?? b) || 0;
    if (secs && w > 0) map.set(secs, w);
  });
  return map;
}

function levelAndScore(wkg, thresholds) {
  let idx = -1;
  for (let i = 0; i < thresholds.length; i++) if (wkg >= thresholds[i]) idx = i;
  const step = 100 / thresholds.length; // 12.5
  let score;
  if (idx < 0) score = (wkg / thresholds[0]) * step;
  else if (idx === thresholds.length - 1) score = 100;
  else {
    const frac = (wkg - thresholds[idx]) / (thresholds[idx + 1] - thresholds[idx]);
    score = (idx + 1 + frac) * step;
  }
  return { level: idx < 0 ? "Principiante" : LEVELS[idx], score: Math.round(clamp(score, 0, 100)) };
}

/**
 * Profilo di potenza: per ogni durata watt, W/kg, livello Coggan e score 0-100.
 * Le durate senza dato sono omesse. 20' usa 0.95 x MMP (stima FTP).
 * @returns {{window:number,label:string,watts:number,wkg:number,level:string,score:number}[]}
 */
export function powerProfile({ best, weightKg, sex = "M" }) {
  const w = Number(weightKg) > 0 ? Number(weightKg) : 70;
  const ref = POWER_PROFILE_REFERENCE[String(sex).toUpperCase().startsWith("F") ? "F" : "M"];
  const map = bestMap(best);
  const out = [];
  for (const d of WINDOW_DEFS) {
    const raw = map.get(d.window);
    if (!raw) continue;
    const watts = Math.round(raw * (d.factor ?? 1));
    const wkg = Math.round((watts / w) * 100) / 100;
    out.push({ window: d.window, label: d.label, watts, wkg, ...levelAndScore(wkg, ref[d.table]) });
  }
  return out;
}

/** Peso del limitatore in base all'obiettivo (1 = neutro). */
const RELEVANCE = {
  granfondo: { aerobico_base: 1.3, soglia: 1.2, vo2max: 0.8, anaerobico: 0.4, sprint: 0.15, durabilita: 1.3, costanza: 1.2, vlamax_alta: 1.1 },
  ftp: { aerobico_base: 1.1, soglia: 1.4, vo2max: 0.8, anaerobico: 0.3, sprint: 0.1, durabilita: 1.0, costanza: 1.2, vlamax_alta: 1.2 },
  climb: { aerobico_base: 1.1, soglia: 1.3, vo2max: 1.2, anaerobico: 0.5, sprint: 0.15, durabilita: 1.0, costanza: 1.2, vlamax_alta: 1.0 },
  vo2: { aerobico_base: 1.0, soglia: 1.0, vo2max: 1.3, anaerobico: 1.1, sprint: 0.8, durabilita: 0.8, costanza: 1.2, vlamax_alta: 0.4 },
  mixed: { aerobico_base: 1.1, soglia: 1.1, vo2max: 1.0, anaerobico: 0.9, sprint: 0.7, durabilita: 1.0, costanza: 1.2, vlamax_alta: 0.6 },
};
const EVENT_GOAL = { granfondo: "granfondo", crono: "ftp", salita: "climb", criterium: "vo2", gara: "mixed", altro: "mixed" };
const FOCUS_GOAL = { endurance: "granfondo", granfondo: "granfondo", ftp: "ftp", climb: "climb", vo2: "vo2", mixed: "mixed", recovery: "mixed" };

/** Tipo di obiettivo: evento A più vicino, poi focus, poi testo libero di goal. */
function goalKind(settings, today) {
  const ev = (settings?.events ?? [])
    .filter((e) => e?.date && e.date >= today)
    .sort((a, b) => (a.priority === b.priority ? a.date.localeCompare(b.date) : String(a.priority).localeCompare(String(b.priority))))[0];
  if (ev && EVENT_GOAL[ev.type]) return EVENT_GOAL[ev.type];
  if (settings?.focus && FOCUS_GOAL[settings.focus]) return FOCUS_GOAL[settings.focus];
  const g = String(settings?.goal ?? "").toLowerCase();
  if (/granfondo|gran fondo|fondo|endurance/.test(g)) return "granfondo";
  if (/crono|ftp|soglia/.test(g)) return "ftp";
  if (/salita|scal|montagn/.test(g)) return "climb";
  if (/criterium|sprint|vo2/.test(g)) return "vo2";
  return "mixed";
}

const SESSIONS = {
  aerobico_base: ["z2", "tempo", "durability"],
  soglia: ["sst", "threshold", "overunder"],
  vo2max: ["vo2", "vo2_30_30"],
  anaerobico: ["anaerobic", "vo2_30_30"],
  sprint: ["anaerobic"], // il generatore non ha una seduta di soli sprint: anaerobic è la più vicina
  durabilita: ["durability", "z2"],
  costanza: ["z2", "tempo"],
  vlamax_alta: ["z2", "sst", "durability"],
};

function median(arr) {
  const s = [...arr].sort((a, b) => a - b);
  if (!s.length) return null;
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

function doneEntries(activities, from, today) {
  return (activities ?? []).filter((e) => {
    if (e.entryType === "planned") return false;
    const day = String(e.date ?? "").slice(0, 10);
    return day >= from && day <= today;
  });
}

/**
 * Trova punti di forza e limitatori (1–2, per priorità).
 * @param {{model:any,best?:any[],activities?:any[],load?:any,settings?:any,sex?:string,today?:string}} p
 */
export function findLimiters({ model, best, activities = [], load = null, settings = null, sex = "M", today = todayLocal() }) {
  const T = THRESHOLDS;
  const bestCurve = best ?? model?.best ?? [];
  const weightKg = model?.weightKg || 70;
  const profile = powerProfile({ best: bestCurve, weightKg, sex });
  const by = Object.fromEntries(profile.map((p) => [p.window, p]));
  const sc = (w) => by[w]?.score;
  const sFtp = Math.max(sc(1200) ?? 0, sc(3600) ?? 0) || undefined;
  const goal = goalKind(settings, today);
  const rel = RELEVANCE[goal] ?? RELEVANCE.mixed;

  // Qualità dei dati
  const notes = [];
  const done28 = doneEntries(activities, addDaysIso(today, -28), today).filter((e) => isCycling(e.sport));
  const sessionsPerWeek = done28.length / 4;
  const keyWindows = [5, 60, 300, 1200].filter((w) => by[w]).length;
  let confidence = "alta";
  if (keyWindows < 3 || !sFtp) confidence = "bassa";
  else if (done28.length < 6 || model?.confidence?.cp === "bassa") confidence = "media";
  if (done28.length < 3) confidence = "bassa";
  if (confidence === "bassa") {
    notes.push("Dati scarsi: i limitatori sono ipotesi. Un test FTP 20' (seduta ftp_test) e uno sforzo di 5' a tutta darebbero una base più solida.");
  } else if (model?.warnings?.length) {
    notes.push(model.warnings[0]);
  }

  const cands = [];
  const add = (code, title, gap, why, numbers) => {
    if (!(gap > 0)) return;
    const priority = Math.round(clamp(gap, 0, 1.5) * (rel[code] ?? 1) * 100) / 100;
    cands.push({ code, title, priority, why, numbers });
  };

  // aerobico_base
  {
    const ctl = load?.ctl;
    const ltRatio = model?.lt1 && model?.lt2 ? model.lt1 / model.lt2 : null;
    const dec = median(
      doneEntries(activities, addDaysIso(today, -60), today)
        .filter((e) => isCycling(e.sport) && Number(e.durationSecs) >= T.longRideSecs && Number.isFinite(Number(e.decoupling)) && e.decoupling !== null)
        .map((e) => Number(e.decoupling)),
    );
    const decCount = doneEntries(activities, addDaysIso(today, -60), today).filter(
      (e) => isCycling(e.sport) && Number(e.durationSecs) >= T.longRideSecs && Number.isFinite(Number(e.decoupling)) && e.decoupling !== null,
    ).length;
    const parts = [];
    let gap = 0;
    const numbers = {};
    if (ctl != null && ctl < T.minCtlBase) {
      gap = Math.max(gap, (T.minCtlBase - ctl) / T.minCtlBase + 0.25);
      parts.push(`CTL ${Math.round(ctl)} (sotto ${T.minCtlBase})`);
      numbers.ctl = Math.round(ctl);
    }
    if (ltRatio != null && ltRatio < T.lt1OverLt2Min) {
      gap = Math.max(gap, (T.lt1OverLt2Min - ltRatio) / 0.1 + 0.25);
      parts.push(`LT1 ${model.lt1} W è solo il ${Math.round(ltRatio * 100)}% di LT2 ${model.lt2} W`);
      numbers.lt1 = model.lt1;
      numbers.lt2 = model.lt2;
    }
    if (dec != null && decCount >= T.minDecouplingRides && dec > T.decouplingHigh) {
      gap = Math.max(gap, (dec - T.decouplingHigh) / 5 + 0.25);
      parts.push(`disaccoppiamento potenza/FC ${round1(dec)}% nelle uscite lunghe`);
      numbers.decoupling = round1(dec);
    }
    if (parts.length) add("aerobico_base", "Base aerobica", gap, `Base aerobica da costruire: ${parts.join("; ")}.`, numbers);
  }

  // soglia: 20' e 60' deboli rispetto a 5'
  if (sc(300) != null && sFtp != null) {
    const diff = sc(300) - sFtp;
    if (diff >= T.gapSoglia) {
      add(
        "soglia",
        "Soglia / FTP",
        diff / 30 + 0.2,
        `Il tuo 5' vale ${by[300].wkg} W/kg (${by[300].level.toLowerCase()}) ma la soglia solo ${round1(Math.max(by[1200]?.wkg ?? 0, by[3600]?.wkg ?? 0))} W/kg: il motore tiene poco a lungo.`,
        { score5min: sc(300), scoreFtp: sFtp, wkg5min: by[300].wkg },
      );
    }
  }

  // vo2max: 5' debole rispetto a 1' e FTP
  if (sc(300) != null && sc(60) != null && sFtp != null) {
    const ref = (sc(60) + sFtp) / 2;
    const diff = ref - sc(300);
    if (diff >= T.gapVo2) {
      add(
        "vo2max",
        "VO2max / potenza aerobica massima",
        diff / 30 + 0.2,
        `Il 5' (${by[300].wkg} W/kg, ${by[300].level.toLowerCase()}) è più debole del resto della curva (1' ${by[60].wkg}, soglia ${round1(Math.max(by[1200]?.wkg ?? 0, by[3600]?.wkg ?? 0))} W/kg).`,
        { score5min: sc(300), scoreRef: Math.round(ref), vo2max: model?.vo2max },
      );
    }
  }

  // anaerobico: 1' o W' deboli
  {
    const wPrimeJkg = model?.wPrime ? model.wPrime / weightKg : null;
    const parts = [];
    let gap = 0;
    const numbers = {};
    if (sc(60) != null && sc(300) != null && sc(300) - sc(60) >= T.gapAnaerobic) {
      gap = Math.max(gap, (sc(300) - sc(60)) / 30 + 0.2);
      parts.push(`1' ${by[60].wkg} W/kg (${by[60].level.toLowerCase()}) contro 5' ${by[300].wkg} W/kg`);
      numbers.wkg1min = by[60].wkg;
    }
    if (wPrimeJkg != null && wPrimeJkg < T.wPrimeJkgLow) {
      gap = Math.max(gap, (T.wPrimeJkgLow - wPrimeJkg) / T.wPrimeJkgLow + 0.2);
      parts.push(`W' ${round1(model.wPrime / 1000)} kJ (${Math.round(wPrimeJkg)} J/kg)`);
      numbers.wPrimeKj = round1(model.wPrime / 1000);
    }
    if (parts.length) add("anaerobico", "Capacità anaerobica", gap, `Serbatoio anaerobico basso: ${parts.join("; ")}.`, numbers);
  }

  // sprint
  if (sc(5) != null) {
    const others = [sc(60), sc(300), sFtp].filter((v) => v != null);
    if (others.length >= 2) {
      const ref = others.reduce((a, b) => a + b, 0) / others.length;
      if (ref - sc(5) >= T.gapSprint) {
        add(
          "sprint",
          "Sprint / potenza di picco",
          (ref - sc(5)) / 35 + 0.2,
          `Lo sprint di 5 s (${by[5].wkg} W/kg, ${by[5].level.toLowerCase()}) è indietro rispetto al resto della curva.`,
          { score5s: sc(5), scoreRef: Math.round(ref), wkg5s: by[5].wkg },
        );
      }
    }
  }

  // durabilità
  {
    const d = model?.durability;
    if (d?.sessions > 0) {
      const pcts = [d.p5Pct, d.p20Pct].filter((v) => v != null);
      if (pcts.length) {
        const worst = Math.min(...pcts);
        if (worst < T.durabilityPctLow) {
          add(
            "durabilita",
            "Durabilità",
            (T.durabilityPctLow - worst) / 15 + 0.25,
            `Dopo ${d.kjThreshold} kJ di lavoro la potenza cala al ${worst}% del valore fresco (${d.p5Pct != null ? `5' ${d.p5Pct}%` : ""}${d.p5Pct != null && d.p20Pct != null ? ", " : ""}${d.p20Pct != null ? `20' ${d.p20Pct}%` : ""}).`,
            { p5Pct: d.p5Pct, p20Pct: d.p20Pct, kj: d.kjThreshold },
          );
        }
      }
    }
  }

  // costanza
  {
    const parts = [];
    let gap = 0;
    const numbers = {};
    if (done28.length > 0 || activities.length > 0) {
      if (sessionsPerWeek < T.sessionsPerWeekLow) {
        gap = Math.max(gap, (T.sessionsPerWeekLow - sessionsPerWeek) / T.sessionsPerWeekLow + 0.2);
        parts.push(`${round1(sessionsPerWeek)} uscite a settimana nell'ultimo mese`);
        numbers.sessionsPerWeek = round1(sessionsPerWeek);
      }
    }
    const compliance = load?.compliance ?? settings?.compliance;
    if (compliance != null && compliance < T.complianceLow) {
      gap = Math.max(gap, (T.complianceLow - compliance) / 50 + 0.2);
      parts.push(`compliance al piano ${Math.round(compliance)}%`);
      numbers.compliance = Math.round(compliance);
    }
    if (parts.length) add("costanza", "Costanza", gap, `La regolarità è il primo freno: ${parts.join("; ")}.`, numbers);
  }

  // vlamax alta con obiettivo di endurance
  if (model?.vlamax > T.vlamaxHigh && ["granfondo", "ftp", "climb"].includes(goal)) {
    add(
      "vlamax_alta",
      "Profilo glicolitico alto",
      (model.vlamax - T.vlamaxHigh) / 0.15 + 0.25,
      `VLamax stimata ${model.vlamax} mmol/l/s: consumi molti carboidrati e la soglia ne risente per un obiettivo di fondo. È una stima del modello, non una misura.`,
      { vlamax: model.vlamax, lt2: model.lt2 },
    );
  }

  cands.sort((a, b) => b.priority - a.priority);
  const avoid = settings?.avoid ?? [];
  const limiters = cands
    .filter((c) => c.priority >= T.minPriority)
    .slice(0, T.maxLimiters)
    .map(({ priority: _p, ...c }) => {
      let types = SESSIONS[c.code].filter((t) => t in SESSION_TYPES);
      const allowed = types.filter((t) => !avoid.includes(t));
      if (allowed.length) types = allowed;
      return { ...c, sessionTypes: types.slice(0, 3) };
    });

  // punti di forza
  const strengths = profile
    .filter((p) => p.score >= T.strengthScore)
    .sort((a, b) => b.score - a.score)
    .slice(0, 2)
    .map((p) => ({
      code: `forte_${p.window}`,
      title: `${p.label}: ${p.level.toLowerCase()}`,
      numbers: { watts: p.watts, wkg: p.wkg, score: p.score },
    }));

  return { profile, phenotype: phenotypeOf(by, sFtp), strengths, limiters, confidence, notes };
}

/** Fenotipo dal confronto tra score di sprint, 1', 5' e soglia. */
function phenotypeOf(by, sFtp) {
  const s5 = by[5]?.score;
  const s60 = by[60]?.score;
  const s300 = by[300]?.score;
  if (s300 == null || sFtp == null || (s5 == null && s60 == null)) return "non determinabile (servono più sforzi)";
  const short = [s5, s60].filter((v) => v != null);
  const shortAvg = short.reduce((a, b) => a + b, 0) / short.length;
  const spread = Math.max(shortAvg, s300, sFtp) - Math.min(shortAvg, s300, sFtp);
  if (spread < 10) return "completo";
  if (shortAvg - sFtp >= 12 && (s5 ?? 0) >= (s60 ?? 0) - 3) return "sprinter";
  if (shortAvg - sFtp >= 8) return "puncheur / passista veloce";
  if (sFtp - shortAvg >= 12) return "passista / scalatore (motore diesel)";
  if (s300 - sFtp >= 8) return "scalatore (forte sul VO2max)";
  return "completo";
}
