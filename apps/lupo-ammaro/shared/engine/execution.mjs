import { COGGAN_ZONES, decoupling, normalizedPower, resample1Hz, zoneSeconds } from "./load.mjs";
import { wPrimeBalance } from "./physiology.mjs";
import { expandBlocks } from "./predictor.mjs";

/**
 * Analisi dell'ESECUZIONE di un allenamento (intervallo per intervallo), deterministica.
 * Nessuna rete, nessun LLM, nessuno stato globale: gira in browser (Vite) e in Node.
 */

// ---------------------------------------------------------------------------
// Soglie (tutte qui, in cima)
// ---------------------------------------------------------------------------

/** Ricerca dello sfasamento globale piano/serie (±s). */
export const MAX_OFFSET_SECS = 120;
/** Penalità per secondo di sfasamento (W) a parità di scarto: a pari merito vince lo sfasamento minore. */
const OFFSET_PENALTY_W = 0.02;
/** Frazione minima dei secondi di lavoro del piano che deve cadere dentro la serie per accettare uno sfasamento. */
const MIN_COVERAGE = 0.3;
/** Un intervallo è "fatto" se almeno questa frazione della sua durata è coperta dalla serie. */
const DONE_COVERAGE = 0.8;
/** Durata minima (s) per calcolare il calo (fade) dentro un intervallo. */
const FADE_MIN_SECS = 60;
/** Dal fade si escludono i primi secondi (assestamento) negli intervalli lunghi. */
const FADE_SKIP_SECS = 8;

/** Un segmento senza `kind` esplicito conta come lavoro se >= questa % FTP. */
const WORK_MIN_PCT = 88;
/** Seduta di fondo: nessun lavoro e target massimo <= questa % FTP. */
const FONDO_MAX_PCT = 78;

/** Scarto medio dal target (%) oltre cui è sopra/sotto target. */
const OFF_TARGET_PCT = 4;
/** Sopra target: da qui la severità sale a warn. */
const OVER_TARGET_WARN_PCT = 8;
/** Partenza forte: primi intervalli >= +X% e ultimi <= -Y% dal target. */
const START_OVER_PCT = 3;
const START_UNDER_PCT = 3;
const START_MIN_INTERVALS = 4;
/** Calo finale: potenza dei lavori finali sotto quella dei primi di almeno X%. */
const FINAL_DROP_PCT = 5;
const FINAL_MIN_INTERVALS = 3;
/** Recuperi: scarto medio dal target >= X% (recuperi di almeno 30 s). */
const RECOVERY_HIGH_PCT = 20;
const RECOVERY_MIN_SECS = 30;
/** Esecuzione precisa: nessun intervallo oltre ±X%, media entro ±Y%. */
const PRECISE_MAX_DELTA_PCT = 3;
const PRECISE_MEAN_DELTA_PCT = 2;
const PRECISE_MIN_INTERVALS = 3;
/** Fondo troppo alto: quota di tempo (pedalato) oltre LT1*margine. */
const Z2_SHARE_PCT = 25;
const Z2_LT1_MARGIN = 1.05;
const Z2_DEFAULT_LT1_PCT = 75;
const FONDO_FREE_MIN_SECS = 45 * 60;
/** Deriva FC (disaccoppiamento %): sopra X è un rilievo, sopra Y diventa warn. */
const DRIFT_PCT = 5;
const DRIFT_WARN_PCT = 8;
/** Pacing su uscite lunghe (solo mode free): seconda metà vs prima. */
const PACING_MIN_SECS = 90 * 60;
const PACING_NEGATIVE_PCT = 3;
const PACING_DECLINE_PCT = 10;
const PACING_DECLINE_WARN_PCT = 20;
/** W'bal minimo sotto questa % = a fondo. */
const WBAL_LOW_PCT = 10;
/** Variabilità alta in seduta che doveva essere regolare. */
const VI_HIGH = 1.15;
/** Cadenza media di lavoro sotto X rpm (servono almeno N campioni). */
const CADENCE_LOW_RPM = 75;
const CADENCE_MIN_SAMPLES = 30;

/** Sforzi (mode free). */
const EFFORT_MA_SECS = 30;
const EFFORT_MERGE_GAP_SECS = 20;
const EFFORT_MIN_SECS = 20;
const EFFORT_MAX = 12;
/** Gli estremi di uno sforzo si accorciano finché la potenza istantanea è >= questa frazione della soglia. */
const EFFORT_TRIM_FRAC = 0.85;

const NONWORK_KINDS = new Set(["warmup", "cooldown", "recovery", "rest", "ramp"]);
const WORK_KINDS = new Set(["interval", "work"]);
const REST_KINDS = new Set(["warmup", "cooldown", "recovery", "rest"]);

/** Ordine di importanza dei rilievi a parità di severità. */
const PRIORITY = [
  "intervalli_mancati",
  "partenza_forte",
  "calo_finale",
  "sotto_target",
  "sopra_target",
  "z2_troppo_alta",
  "recuperi_alti",
  "wbal_a_fondo",
  "deriva_fc",
  "pacing_calante",
  "variabilita_alta",
  "cadenza_bassa",
  "pacing_negativo",
  "esecuzione_precisa",
];
const SEVERITY_ORDER = { warn: 0, info: 1, good: 2 };
const MAX_FINDINGS = 4;

// ---------------------------------------------------------------------------
// Utilità
// ---------------------------------------------------------------------------

const r1 = (x) => Math.round(x * 10) / 10;
const r2 = (x) => Math.round(x * 100) / 100;
const signed = (x) => (x > 0 ? `+${x}` : `${x}`);

function meanRange(a, lo, hi) {
  if (hi <= lo) return 0;
  let s = 0;
  for (let i = lo; i < hi; i++) s += a[i];
  return s / (hi - lo);
}

/** Media dei soli valori > 0 (FC, cadenza); null se non ce ne sono. */
function meanPositive(a, lo, hi) {
  let s = 0;
  let n = 0;
  for (let i = lo; i < hi; i++) {
    if (a[i] > 0) {
      s += a[i];
      n++;
    }
  }
  return n > 0 ? s / n : null;
}

function mean(list) {
  return list.length ? list.reduce((a, b) => a + b, 0) / list.length : 0;
}

/** Serie target a 1 Hz (0 dove assente), allineata a resample1Hz. */
function targetSeries1Hz(points) {
  const pts = points.filter((p) => p && Number.isFinite(p.t)).sort((a, b) => a.t - b.t);
  if (!pts.length) return [];
  const t0 = pts[0].t;
  const n = Math.max(1, Math.round(pts[pts.length - 1].t - t0) + 1);
  const out = new Array(n).fill(0);
  let j = 0;
  for (let s = 0; s < n; s++) {
    const target = t0 + s;
    while (j + 1 < pts.length && pts[j + 1].t <= target) j++;
    const p = pts[j];
    if (target - p.t > 10) continue;
    out[s] = Math.max(0, Number(p.target) || 0);
  }
  return out;
}

function zoneLabel(pctFtp) {
  let idx = COGGAN_ZONES.findIndex((z) => pctFtp >= z.minPct && pctFtp < z.maxPct);
  if (idx < 0) idx = COGGAN_ZONES.length - 1;
  return `Z${idx + 1}`;
}

// ---------------------------------------------------------------------------
// Piano (mode structured)
// ---------------------------------------------------------------------------

function isWorkSegment(seg) {
  const kind = seg.kind ?? "";
  if (NONWORK_KINDS.has(kind)) return false;
  if (WORK_KINDS.has(kind)) return true;
  return (seg.pct ?? 0) >= WORK_MIN_PCT;
}

/** Espande i blocchi in segmenti con tempi di piano e target in watt. */
function buildPlan(blocks, ftp) {
  let cursor = 0;
  const segs = [];
  for (const s of expandBlocks(blocks)) {
    const secs = Math.round(Number(s.secs));
    const pct = Number(s.pct);
    if (!(secs > 0) || !Number.isFinite(pct)) continue;
    const endPct = Number.isFinite(Number(s.endPct)) && s.endPct != null ? Number(s.endPct) : null;
    const seg = {
      label: s.label || s.kind || "Step",
      kind: s.kind || "step",
      pct,
      endPct,
      secs,
      planStart: cursor,
      targetW: Math.round((ftp * (endPct != null ? (pct + endPct) / 2 : pct)) / 100),
    };
    seg.work = isWorkSegment(seg);
    segs.push(seg);
    cursor += secs;
  }
  return segs;
}

/** Target (W) di un segmento al secondo `i` dal suo inizio. */
function segTargetAt(seg, i, ftp) {
  const pct = seg.endPct != null ? seg.pct + ((seg.endPct - seg.pct) * i) / Math.max(1, seg.secs - 1) : seg.pct;
  return (ftp * pct) / 100;
}

/**
 * Cerca lo sfasamento (s) tra piano e serie: la serie registrata al secondo k+off corrisponde al secondo k del piano.
 * Con una serie `target` registrata (ERG) il confronto è piano vs target registrato, altrimenti piano vs potenza
 * sui soli step di lavoro (o di tutti quelli non di riposo se non c'è lavoro).
 */
function findOffset(segs, ftp, power, refTarget) {
  const n = power.length;
  let use = segs.filter((s) => s.work);
  if (!use.length) use = segs.filter((s) => !REST_KINDS.has(s.kind));
  if (!use.length) use = segs;
  if (refTarget) use = segs;
  const samples = [];
  for (const seg of use) {
    for (let i = 0; i < seg.secs; i += 2) samples.push([seg.planStart + i, segTargetAt(seg, i, ftp)]);
  }
  if (!samples.length) return 0;
  const ref = refTarget ?? power;
  let best = 0;
  let bestCost = Infinity;
  for (let off = -MAX_OFFSET_SECS; off <= MAX_OFFSET_SECS; off++) {
    let sum = 0;
    let cnt = 0;
    for (const [k, w] of samples) {
      const j = k + off;
      if (j < 0 || j >= n) continue;
      if (refTarget && !(ref[j] > 0)) continue;
      sum += Math.abs(ref[j] - w);
      cnt++;
    }
    if (cnt < 10 || cnt < samples.length * MIN_COVERAGE) continue;
    const cost = sum / cnt + OFFSET_PENALTY_W * Math.abs(off);
    if (cost < bestCost) {
      bestCost = cost;
      best = off;
    }
  }
  return best;
}

function analyzeSegments(segs, off, ftp, { power, hr, cadence }) {
  const n = power.length;
  return segs.map((seg, idx) => {
    const start = seg.planStart + off;
    const lo = Math.max(0, start);
    const hi = Math.min(n, start + seg.secs);
    const overlap = Math.max(0, hi - lo);
    const done = overlap >= seg.secs * DONE_COVERAGE;
    const out = {
      index: idx + 1,
      label: seg.label,
      kind: seg.kind,
      startSec: Math.max(0, start),
      durationSecs: seg.secs,
      targetW: seg.targetW,
      avgW: null,
      deltaPct: null,
      avgHr: null,
      avgCadence: null,
      fadePct: null,
      done,
      work: seg.work,
    };
    if (overlap <= 0) return out;
    const avgW = meanRange(power, lo, hi);
    out.avgW = Math.round(avgW);
    if (seg.targetW > 0) out.deltaPct = r1(((avgW - seg.targetW) / seg.targetW) * 100);
    const h = meanPositive(hr, lo, hi);
    const c = meanPositive(cadence, lo, hi);
    out.avgHr = h != null ? Math.round(h) : null;
    out.avgCadence = c != null ? Math.round(c) : null;
    if (done && seg.secs >= FADE_MIN_SECS && seg.kind !== "ramp" && seg.endPct == null) {
      const skip = seg.secs >= 120 ? FADE_SKIP_SECS : 0;
      const third = Math.floor((seg.secs - skip) / 3);
      const a0 = lo + skip;
      const first = meanRange(power, a0, Math.min(n, a0 + third));
      const last = meanRange(power, Math.max(lo, hi - third), hi);
      if (first > 0) out.fadePct = r1(((first - last) / first) * 100);
    }
    return out;
  });
}

// ---------------------------------------------------------------------------
// Sforzi (sempre)
// ---------------------------------------------------------------------------

function detectEfforts(power, hr, cadence, ftp, model) {
  const n = power.length;
  if (!n || !(ftp > 0)) return { efforts: [], cadenceAvg: null, cadenceSamples: 0, mask: new Array(n).fill(false) };
  const thr = Number(model?.lt2) > 0 ? Number(model.lt2) : ftp;
  const prefix = new Float64Array(n + 1);
  for (let i = 0; i < n; i++) prefix[i + 1] = prefix[i] + power[i];
  const half = Math.floor(EFFORT_MA_SECS / 2);
  const above = new Array(n);
  for (let i = 0; i < n; i++) {
    const lo = Math.max(0, i - half);
    const hi = Math.min(n, i + half);
    above[i] = (prefix[hi] - prefix[lo]) / (hi - lo) >= thr;
  }
  // tratti consecutivi, uniti se vicini
  let regions = [];
  for (let i = 0; i < n; ) {
    if (!above[i]) {
      i++;
      continue;
    }
    let j = i;
    while (j < n && above[j]) j++;
    const last = regions[regions.length - 1];
    if (last && i - last[1] <= EFFORT_MERGE_GAP_SECS) last[1] = j;
    else regions.push([i, j]);
    i = j;
  }
  // gli estremi seguono la potenza istantanea, non la media mobile
  regions = regions
    .map(([a, b]) => {
      while (a < b && power[a] < thr * EFFORT_TRIM_FRAC) a++;
      while (b > a && power[b - 1] < thr * EFFORT_TRIM_FRAC) b--;
      return [a, b];
    })
    .filter(([a, b]) => b - a >= EFFORT_MIN_SECS);
  if (regions.length > EFFORT_MAX) {
    regions = regions
      .map((r) => ({ r, score: (r[1] - r[0]) * meanRange(power, r[0], r[1]) }))
      .sort((x, y) => y.score - x.score)
      .slice(0, EFFORT_MAX)
      .map((x) => x.r)
      .sort((x, y) => x[0] - y[0]);
  }
  const mask = new Array(n).fill(false);
  let cadSum = 0;
  let cadN = 0;
  const efforts = regions.map(([a, b]) => {
    for (let i = a; i < b; i++) {
      mask[i] = true;
      if (cadence[i] > 0) {
        cadSum += cadence[i];
        cadN++;
      }
    }
    const avgW = meanRange(power, a, b);
    const h = meanPositive(hr, a, b);
    const pctFtp = r1((avgW / ftp) * 100);
    return {
      startSec: a,
      durationSecs: b - a,
      avgW: Math.round(avgW),
      pctFtp,
      zone: zoneLabel(pctFtp),
      avgHr: h != null ? Math.round(h) : null,
    };
  });
  return { efforts, cadenceAvg: cadN ? cadSum / cadN : null, cadenceSamples: cadN, mask };
}

// ---------------------------------------------------------------------------
// Riepilogo
// ---------------------------------------------------------------------------

function buildSummary(power, hr, ftp, model, extra) {
  const n = power.length;
  const avg = n ? meanRange(power, 0, n) : 0;
  const np = normalizedPower(power);
  const halfIdx = Math.floor(n / 2);
  const zs = zoneSeconds(power, ftp);
  const zTot = zs.reduce((a, b) => a + b, 0);
  const zonePct = {};
  zs.forEach((s, i) => {
    zonePct[`Z${i + 1}`] = zTot ? r1((s / zTot) * 100) : 0;
  });
  let wbalMinPct = null;
  const cp = Number(model?.cp);
  const wPrime = Number(model?.wPrime);
  if (n && cp > 0 && wPrime > 0) wbalMinPct = wPrimeBalance(power, cp, wPrime).minPct;
  const dec = n ? decoupling(power, hr) : null;
  return {
    np,
    avgW: Math.round(avg),
    if: ftp > 0 ? r2(np / ftp) : 0,
    variabilityIndex: avg > 0 ? r2(np / avg) : 0,
    decouplingPct: dec,
    wbalMinPct,
    zonePct,
    firstHalfW: Math.round(meanRange(power, 0, halfIdx)),
    secondHalfW: Math.round(meanRange(power, halfIdx, n)),
    workIntervalsDone: extra.workDone,
    workIntervalsPlanned: extra.workPlanned,
    qualityAvgDeltaPct: extra.qualityDelta,
    kj: r1(power.reduce((a, b) => a + b, 0) / 1000),
  };
}

function emptySummary(extra = {}) {
  const zonePct = {};
  for (let i = 1; i <= COGGAN_ZONES.length; i++) zonePct[`Z${i}`] = 0;
  return {
    np: 0,
    avgW: 0,
    if: 0,
    variabilityIndex: 0,
    decouplingPct: null,
    wbalMinPct: null,
    zonePct,
    firstHalfW: 0,
    secondHalfW: 0,
    workIntervalsDone: 0,
    workIntervalsPlanned: extra.workPlanned ?? 0,
    qualityAvgDeltaPct: null,
    kj: 0,
  };
}

// ---------------------------------------------------------------------------
// Rilievi
// ---------------------------------------------------------------------------

function pickFindings(list) {
  return list
    .sort(
      (a, b) =>
        SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity] || PRIORITY.indexOf(a.code) - PRIORITY.indexOf(b.code),
    )
    .slice(0, MAX_FINDINGS);
}

/** Rilievi sugli intervalli (solo structured). */
function intervalFindings(intervals, ctx) {
  const out = [];
  const add = (code, severity, text, data) => out.push({ code, severity, text, data });
  const works = intervals.filter((i) => i.work);
  const worksDone = works.filter((i) => i.done);
  const evals = ctx.evalIdx.map((k) => intervals[k]).filter((i) => i.done && i.deltaPct != null);

  if (ctx.workPlanned > 0 && worksDone.length < ctx.workPlanned) {
    add(
      "intervalli_mancati",
      "warn",
      `Completati ${worksDone.length} intervalli di lavoro su ${ctx.workPlanned}.`,
      { done: worksDone.length, planned: ctx.workPlanned },
    );
  }

  const wd = worksDone.filter((i) => i.deltaPct != null);
  let startFired = false;
  let dropFired = false;
  if (wd.length >= START_MIN_INTERVALS) {
    const k = Math.max(2, Math.floor(wd.length / 3));
    const first = mean(wd.slice(0, k).map((i) => i.deltaPct));
    const last = mean(wd.slice(-k).map((i) => i.deltaPct));
    if (first >= START_OVER_PCT && last <= -START_UNDER_PCT) {
      startFired = true;
      add(
        "partenza_forte",
        "warn",
        `Partenza troppo forte: primi ${k} intervalli ${signed(r1(first))}% sul target, ultimi ${k} ${signed(r1(last))}%.`,
        { firstDeltaPct: r1(first), lastDeltaPct: r1(last), count: k },
      );
    }
  }
  if (wd.length >= FINAL_MIN_INTERVALS) {
    const k = Math.max(1, Math.floor(wd.length / 3));
    const firstW = mean(wd.slice(0, k).map((i) => i.avgW));
    const lastW = mean(wd.slice(-k).map((i) => i.avgW));
    const drop = firstW > 0 ? ((firstW - lastW) / firstW) * 100 : 0;
    if (drop >= FINAL_DROP_PCT) {
      dropFired = true;
      add(
        "calo_finale",
        "warn",
        `Calo finale: ultimi intervalli a ${Math.round(lastW)} W contro ${Math.round(firstW)} W dei primi (-${r1(drop)}%).`,
        { firstW: Math.round(firstW), lastW: Math.round(lastW), dropPct: r1(drop) },
      );
    }
  }

  if (evals.length) {
    const m = r1(mean(evals.map((i) => i.deltaPct)));
    if (m >= OFF_TARGET_PCT && !startFired) {
      add("sopra_target", m >= OVER_TARGET_WARN_PCT ? "warn" : "info", `Lavoro sopra target in media del ${signed(m)}%.`, {
        meanDeltaPct: m,
      });
    } else if (m <= -OFF_TARGET_PCT && !dropFired) {
      add("sotto_target", "warn", `Lavoro sotto target in media del ${m}%.`, { meanDeltaPct: m });
    }
  }

  const recs = intervals.filter((i) => i.kind === "recovery" && i.durationSecs >= RECOVERY_MIN_SECS && i.done && i.deltaPct != null);
  if (recs.length) {
    const m = r1(mean(recs.map((i) => i.deltaPct)));
    if (m >= RECOVERY_HIGH_PCT) {
      add("recuperi_alti", "warn", `Recuperi troppo alti: ${signed(m)}% sul target (${Math.round(mean(recs.map((i) => i.avgW)))} W).`, {
        meanDeltaPct: m,
      });
    }
  }

  if (wd.length >= PRECISE_MIN_INTERVALS && wd.length === ctx.workPlanned) {
    const maxAbs = Math.max(...wd.map((i) => Math.abs(i.deltaPct)));
    const m = mean(wd.map((i) => i.deltaPct));
    if (maxAbs <= PRECISE_MAX_DELTA_PCT && Math.abs(m) <= PRECISE_MEAN_DELTA_PCT) {
      add("esecuzione_precisa", "good", `Esecuzione precisa: ${wd.length} intervalli entro ±${PRECISE_MAX_DELTA_PCT}% dal target.`, {
        maxAbsDeltaPct: r1(maxAbs),
      });
    }
  }
  return out;
}

/** Rilievi sull'insieme della seduta (entrambe le modalità). */
function sessionFindings(ctx) {
  const { summary, power, hr, ftp, model, mode, durationSecs, fondo, efforts, cadence } = ctx;
  const out = [];
  const add = (code, severity, text, data) => out.push({ code, severity, text, data });

  if (fondo && durationSecs > 0) {
    const lt1 = Number(model?.lt1) > 0 ? Number(model.lt1) : (ftp * Z2_DEFAULT_LT1_PCT) / 100;
    const limit = lt1 * Z2_LT1_MARGIN;
    let moving = 0;
    let over = 0;
    for (const w of power) {
      if (w > 0) {
        moving++;
        if (w > limit) over++;
      }
    }
    const share = moving ? (over / moving) * 100 : 0;
    if (moving >= 600 && share >= Z2_SHARE_PCT) {
      add(
        "z2_troppo_alta",
        "warn",
        `Fondo troppo alto: ${r1(share)}% del tempo sopra LT1 (${Math.round(lt1)} W), media ${summary.avgW} W.`,
        { shareAboveLt1Pct: r1(share), lt1: Math.round(lt1) },
      );
    }
    if (summary.variabilityIndex > VI_HIGH) {
      add("variabilita_alta", "info", `Uscita regolare molto variabile: VI ${summary.variabilityIndex} (NP ${summary.np} W, media ${summary.avgW} W).`, {
        vi: summary.variabilityIndex,
      });
    }
  }

  // deriva FC su tratti stabili: fondo strutturato o uscita libera senza gli sforzi
  if (ctx.hasHr && (mode === "free" || fondo)) {
    const stable = power.map((w, i) => (ctx.effortMask[i] ? 0 : w));
    const dec = decoupling(stable, hr);
    if (dec != null && dec > DRIFT_PCT) {
      add("deriva_fc", dec > DRIFT_WARN_PCT ? "warn" : "info", `Deriva cardiaca: disaccoppiamento ${dec}% sui tratti stabili.`, {
        decouplingPct: dec,
      });
    }
  }

  if (mode === "free" && durationSecs >= PACING_MIN_SECS && summary.firstHalfW > 0) {
    const diff = ((summary.secondHalfW - summary.firstHalfW) / summary.firstHalfW) * 100;
    if (diff >= PACING_NEGATIVE_PCT) {
      add("pacing_negativo", "good", `Pacing negativo: seconda metà a ${summary.secondHalfW} W contro ${summary.firstHalfW} W (${signed(r1(diff))}%).`, {
        diffPct: r1(diff),
      });
    } else if (diff <= -PACING_DECLINE_PCT) {
      add("pacing_calante", diff <= -PACING_DECLINE_WARN_PCT ? "warn" : "info", `Pacing calante: seconda metà a ${summary.secondHalfW} W contro ${summary.firstHalfW} W (${r1(diff)}%).`, {
        diffPct: r1(diff),
      });
    }
  }

  if (summary.wbalMinPct != null && summary.wbalMinPct < WBAL_LOW_PCT) {
    add("wbal_a_fondo", "warn", `W'bal arrivato al ${summary.wbalMinPct}%: serbatoio anaerobico quasi vuoto.`, {
      wbalMinPct: summary.wbalMinPct,
    });
  }

  if (cadence && cadence.samples >= CADENCE_MIN_SAMPLES && cadence.avg < CADENCE_LOW_RPM) {
    add("cadenza_bassa", "info", `Cadenza di lavoro bassa: ${Math.round(cadence.avg)} rpm.`, { avgCadence: Math.round(cadence.avg) });
  }
  void efforts;
  return out;
}

// ---------------------------------------------------------------------------
// API
// ---------------------------------------------------------------------------

/**
 * Analizza come è stato eseguito un allenamento.
 * @param {{ points: any[], blocks?: any[] | null, ftp: number, model?: any, lthr?: number, outdoor?: boolean }} input
 */
export function analyzeExecution(input) {
  const points = Array.isArray(input?.points) ? input.points : [];
  const ftp = Number(input?.ftp) > 0 ? Number(input.ftp) : 0;
  const model = input?.model ?? null;
  const planBlocks = Array.isArray(input?.blocks) && input.blocks.length ? input.blocks : null;
  const segs = planBlocks && ftp > 0 ? buildPlan(planBlocks, ftp) : [];
  const mode = planBlocks ? "structured" : "free";
  const workPlanned = segs.filter((s) => s.work).length;

  const series = resample1Hz(points);
  const { power, hr, cadence } = series;
  const durationSecs = power.length;
  const hasPower = power.some((w) => w > 0);

  const stripWork = (iv) => {
    const { work, ...rest } = iv;
    void work;
    return rest;
  };

  if (!hasPower || !(ftp > 0)) {
    const intervals =
      mode === "structured" && ftp > 0
        ? analyzeSegments(segs, 0, ftp, series).map((iv) => stripWork({ ...iv, done: false, avgW: null, deltaPct: null }))
        : [];
    return {
      mode,
      durationSecs,
      intervals,
      efforts: [],
      summary: emptySummary({ workPlanned }),
      findings: [],
    };
  }

  const eff = detectEfforts(power, hr, cadence, ftp, model);
  const hasHr = hr.filter((v) => v > 60).length >= 600;
  let intervals = [];
  let fondo = false;
  const findings = [];
  let workDone = 0;
  let qualityDelta = null;
  let cadenceInfo = null;
  let effortMask = eff.mask;

  if (mode === "structured" && segs.length) {
    let refTarget = null;
    if (points.filter((p) => p && p.target > 0).length >= points.length * 0.3) {
      const ts = targetSeries1Hz(points);
      if (ts.some((v) => v > 0)) refTarget = ts;
    }
    const off = findOffset(segs, ftp, power, refTarget);
    const all = analyzeSegments(segs, off, ftp, series);

    // segmenti valutati: il lavoro, o in assenza di lavoro tutto tranne scaldamento/recupero/defaticamento
    let evalIdx = all.map((iv, k) => (iv.work ? k : -1)).filter((k) => k >= 0);
    if (!evalIdx.length) evalIdx = all.map((iv, k) => (REST_KINDS.has(iv.kind) ? -1 : k)).filter((k) => k >= 0);
    fondo = workPlanned === 0 && evalIdx.length > 0 && Math.max(...evalIdx.map((k) => segs[k].pct)) <= FONDO_MAX_PCT;

    workDone = all.filter((iv) => iv.work && iv.done).length;
    const deltas = all.filter((iv) => iv.work && iv.done && iv.deltaPct != null).map((iv) => iv.deltaPct);
    qualityDelta = deltas.length ? r1(mean(deltas)) : null;

    const cadVals = evalIdx.map((k) => all[k]).filter((iv) => iv.done && iv.avgCadence != null);
    if (cadVals.length) {
      let sum = 0;
      let cnt = 0;
      for (const iv of cadVals) {
        const lo = iv.startSec;
        const hi = Math.min(durationSecs, iv.startSec + iv.durationSecs);
        for (let i = lo; i < hi; i++) {
          if (cadence[i] > 0) {
            sum += cadence[i];
            cnt++;
          }
        }
      }
      if (cnt) cadenceInfo = { avg: sum / cnt, samples: cnt };
    }

    findings.push(...intervalFindings(all, { workPlanned, evalIdx }));
    intervals = all.map(stripWork);
    const stable = fondo || segs.every((s) => !s.work || s.kind === "steady");
    effortMask = stable ? eff.mask : new Array(durationSecs).fill(true);
  } else {
    fondo = eff.efforts.length === 0 && durationSecs >= FONDO_FREE_MIN_SECS;
    if (eff.cadenceSamples) cadenceInfo = { avg: eff.cadenceAvg, samples: eff.cadenceSamples };
  }

  const summary = buildSummary(power, hr, ftp, model, { workDone, workPlanned, qualityDelta });
  findings.push(
    ...sessionFindings({
      summary,
      power,
      hr,
      ftp,
      model,
      mode,
      durationSecs,
      fondo,
      efforts: eff.efforts,
      cadence: cadenceInfo,
      hasHr,
      effortMask,
    }),
  );

  // "esecuzione precisa" non convive con rilievi critici
  const hasIssue = findings.some((f) => f.severity !== "good" && f.code !== "pacing_negativo");
  const finalList = findings.filter((f) => f.code !== "esecuzione_precisa" || !hasIssue);

  return {
    mode,
    durationSecs,
    intervals,
    efforts: eff.efforts,
    summary,
    findings: pickFindings(finalList),
  };
}

/**
 * Descrizione compatta in italiano (max ~900 caratteri) da dare a un modello linguistico:
 * una riga per i rilievi, una per gli intervalli/sforzi chiave, una per il riepilogo.
 */
export function describeExecution(result) {
  const MAX = 900;
  if (!result) return "";
  const { summary: s } = result;
  const findings = result.findings?.length ? result.findings.map((f) => f.text).join(" ") : "Nessun rilievo particolare.";
  const line1 = `Rilievi: ${findings}`;

  let line2;
  if (result.mode === "structured") {
    const works = (result.intervals ?? []).filter((i) => i.kind === "interval" || i.kind === "work" || i.durationSecs >= 120);
    const key = works.filter((i) => i.kind !== "warmup" && i.kind !== "cooldown" && i.kind !== "recovery").slice(0, 8);
    const parts = key.map((i) =>
      i.done && i.avgW != null
        ? `#${i.index} ${i.targetW}->${i.avgW} W (${signed(i.deltaPct ?? 0)}%${i.fadePct != null && Math.abs(i.fadePct) >= 3 ? `, calo ${i.fadePct}%` : ""})`
        : `#${i.index} ${i.targetW} W non fatto`,
    );
    line2 = `Intervalli (target->reale): ${parts.length ? parts.join("; ") : "nessuno"}.`;
  } else {
    const parts = (result.efforts ?? []).slice(0, 6).map(
      (e) => `${Math.round(e.startSec / 60)}' ${Math.round(e.durationSecs / 60) || "<1"} min a ${e.avgW} W (${e.pctFtp}% FTP, ${e.zone})`,
    );
    line2 = `Sforzi: ${parts.length ? parts.join("; ") : "nessuno sopra soglia"}.`;
  }

  const bits = [
    `${Math.round((result.durationSecs ?? 0) / 60)} min`,
    `NP ${s.np} W`,
    `media ${s.avgW} W`,
    `IF ${s.if}`,
    `VI ${s.variabilityIndex}`,
    `${s.kj} kJ`,
  ];
  if (s.decouplingPct != null) bits.push(`disacc. ${s.decouplingPct}%`);
  if (s.wbalMinPct != null) bits.push(`W'bal min ${s.wbalMinPct}%`);
  if (s.workIntervalsPlanned) bits.push(`lavori ${s.workIntervalsDone}/${s.workIntervalsPlanned}`);
  const line3 = `Riepilogo: ${bits.join(", ")}.`;

  const text = [line1, line2, line3].join("\n");
  return text.length <= MAX ? text : `${text.slice(0, MAX - 1)}…`;
}
