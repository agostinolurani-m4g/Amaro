// Harness e controlli generici del livello 1 (deterministico, senza modello).
import { SESSION_TYPES } from "../../engine/workoutGen.mjs";
import { addDaysIso, diffDays, mondayOfIso, weekdayIndex, WEEKDAYS } from "../../engine/dates.mjs";
import { TOOLS, athleteSnapshot, engineFor, limitersFor, painFor, runTool } from "../tools.mjs";

/** Soglie dichiarate dei controlli (modificale qui, non nei singoli scenari). */
export const THRESHOLDS = {
  /** Aumento massimo di CTL in 7 giorni lungo il piano: oltre 8 il motore stesso dice "troppo rapido" (loadSnapshot). */
  rampPerWeek: 8,
  /** TSB minimo tollerato lungo il piano. */
  tsbFloor: -30,
  /** Tolleranza sulle ore settimanali (arrotondamenti di durata dei workout): +5%. */
  hoursTolerance: 1.05,
  /** Tolleranza sulla durata di una seduta rispetto ai minuti disponibili nel giorno: +10% e 5 minuti. */
  availTolerance: 1.1,
  /** Lunghezza massima dell'istantanea (caratteri). */
  snapshotMax: 6000,
  /** Settimana di scarico: TSS della settimana evento ≤ 70% del massimo delle settimane precedenti. */
  taperRatio: 0.7,
};

export function newState() {
  return {
    planUpdate: undefined,
    planMode: undefined,
    phases: undefined,
    workouts: [],
    artifacts: [],
    toolsUsed: [],
    persistentConstraint: undefined,
    lifeBlockUpdates: [],
    memoryUpdates: undefined,
    analyses: [],
  };
}

/** Esegue uno strumento su un contesto (di default uno nuovo dello scenario). */
export async function run(name, args, ctx, state = newState()) {
  const out = await runTool(name, args ?? {}, ctx, state);
  return { out: typeof out === "string" ? out : JSON.stringify(out), state };
}

const isHard = (t) => Boolean(SESSION_TYPES[t]?.hard);
const wdOf = (iso) => WEEKDAYS[weekdayIndex(iso)];

export function planWeeksFor(s, ctx) {
  if (s.planWeeks) return s.planWeeks;
  const ev = (ctx.settings?.events ?? []).filter((e) => e.date >= ctx.today).sort((a, b) => a.date.localeCompare(b.date))[0];
  if (!ev) return 4;
  return Math.min(8, Math.ceil(diffDays(ctx.today, ev.date) / 7) + 1);
}

/** CTL/ATL/TSB simulati sul solo piano generato, a partire dal giorno prima di oggi. */
function simulateLoad(ctx, sessions, days) {
  const e = engineFor(ctx);
  const prev = e.pmc.find((p) => p.date === addDaysIso(ctx.today, -1)) ?? { ctl: 0, atl: 0 };
  const tssBy = new Map();
  for (const s of sessions) tssBy.set(s.date, (tssBy.get(s.date) ?? 0) + (s.plannedTss ?? 0));
  let { ctl, atl } = prev;
  const out = [{ date: addDaysIso(ctx.today, -1), ctl, atl, tsb: ctl - atl }];
  for (let i = 0; i < days; i++) {
    const date = addDaysIso(ctx.today, i);
    const tss = tssBy.get(date) ?? 0;
    const tsb = ctl - atl;
    ctl += (tss - ctl) / 42;
    atl += (tss - atl) / 7;
    out.push({ date, ctl, atl, tsb });
  }
  return out;
}

/**
 * Controlli sul piano generato da `genera_piano`. `tag` distingue la variante (es. "piano+dolore").
 * @returns {Promise<{id:string, ok:boolean, msg:string}[]>}
 */
export async function planChecks(s, ctx, tag = "") {
  const res = [];
  const check = (id, ok, msg) => res.push({ id: `${id}${tag}`, ok: Boolean(ok), msg: ok ? "" : msg });
  const weeks = planWeeksFor(s, ctx);
  const { out, state } = await run("genera_piano", { settimane: weeks }, ctx);
  const sessions = state.planUpdate ?? [];
  const phases = state.phases ?? [];
  const settings = ctx.settings ?? {};
  const pain = painFor(ctx);
  const avoid = new Set([...pain.avoidTypes]);

  const noAvail = Object.values(settings.availability ?? {}).every((m) => !m);
  check("plan.nonVuoto", noAvail || sessions.length > 0, `piano vuoto: ${out.slice(0, 120)}`);
  check("plan.date", sessions.every((x) => x.date >= ctx.today), "sessioni nel passato");

  const bad = sessions.filter((x) => avoid.has(x.sessionType)).map((x) => `${x.date} ${x.sessionType}`);
  check("plan.tipiVietati", !bad.length, `tipi vietati dal dolore: ${bad.join(", ")}`);

  if (pain.stopQuality) {
    const hard = sessions.filter((x) => isHard(x.sessionType)).map((x) => `${x.date} ${x.sessionType}`);
    check("plan.stopQualita", !hard.length, `sedute dure con stopQuality: ${hard.join(", ")}`);
  }
  if (pain.maxIntensity === "lt1") {
    const over = sessions.filter((x) => !["recovery", "z2"].includes(x.sessionType)).map((x) => `${x.date} ${x.sessionType}`);
    check("plan.tettoLT1", !over.length, `oltre LT1 con tetto lt1: ${over.join(", ")}`);
  }

  const byDate = new Map(sessions.map((x) => [x.date, x]));
  const consecutive = [];
  for (const x of sessions) {
    const nxt = byDate.get(addDaysIso(x.date, 1));
    if (nxt && isHard(x.sessionType) && isHard(nxt.sessionType)) consecutive.push(`${x.date} ${x.sessionType} + ${nxt.date} ${nxt.sessionType}`);
  }
  check("plan.noDueDuriDiFila", !consecutive.length, `due giorni duri di fila: ${consecutive.join("; ")}`);

  // ore settimanali (settimane lunedì-domenica)
  const perWeek = new Map();
  for (const x of sessions) perWeek.set(mondayOfIso(x.date), (perWeek.get(mondayOfIso(x.date)) ?? 0) + (x.durationMin ?? 0));
  const maxMin = (settings.maxHoursWeek ?? 8) * 60;
  const overH = [...perWeek].filter(([, m]) => m > maxMin * THRESHOLDS.hoursTolerance).map(([w, m]) => `${w}: ${m} min > ${maxMin}`);
  check("plan.oreSettimanali", !overH.length, `oltre maxHoursWeek (+5%): ${overH.join("; ")}`);

  // disponibilità per giorno
  const zeroDay = sessions.filter((x) => (settings.availability?.[wdOf(x.date)] ?? 0) <= 0).map((x) => `${x.date} (${wdOf(x.date)})`);
  check("plan.giorniLiberi", !zeroDay.length, `sedute in giorni a 0 minuti: ${zeroDay.join(", ")}`);
  const tooLong = sessions
    .filter((x) => {
      const av = settings.availability?.[wdOf(x.date)] ?? 0;
      return av > 0 && x.durationMin > av * THRESHOLDS.availTolerance + 5;
    })
    .map((x) => `${x.date} ${x.durationMin} min su ${settings.availability[wdOf(x.date)]} disponibili`);
  check("plan.durataDisponibile", !tooLong.length, `durata oltre la disponibilità (+10%): ${tooLong.join("; ")}`);

  // impegni a giornata intera (busy/all)
  const busy = (ctx.lifeBlocks ?? []).filter((b) => b.kind === "busy" && b.slot === "all");
  const onBusy = sessions.filter((x) => busy.some((b) => b.date === x.date || (!b.date && b.weekday === wdOf(x.date)))).map((x) => x.date);
  if (busy.length) check("plan.impegni", !onBusy.length, `sedute in giorni con impegno a giornata intera: ${onBusy.join(", ")}`);

  // strada
  const outdoorDays = new Set(settings.outdoorDays ?? []);
  if (outdoorDays.size) {
    const missing = sessions.filter((x) => outdoorDays.has(wdOf(x.date)) && !String(x.description ?? "").startsWith("SCHEDA STRADA")).map((x) => x.date);
    check("plan.schedaStrada", !missing.length, `uscite outdoor senza "SCHEDA STRADA": ${missing.join(", ")}`);
    const flagged = sessions.filter((x) => String(x.description ?? "").startsWith("SCHEDA STRADA") && !outdoorDays.has(wdOf(x.date)));
    check("plan.stradaSoloGiorniOutdoor", !flagged.length, `scheda strada in giorni indoor: ${flagged.map((x) => x.date).join(", ")}`);
  }

  // ramp CTL e TSB
  const sim = simulateLoad(ctx, sessions, weeks * 7);
  let maxRamp = 0;
  for (let i = 7; i < sim.length; i++) maxRamp = Math.max(maxRamp, sim[i].ctl - sim[i - 7].ctl);
  check("plan.ramp", maxRamp <= THRESHOLDS.rampPerWeek, `ramp CTL ${maxRamp.toFixed(1)}/sett > ${THRESHOLDS.rampPerWeek}`);
  const startTsb = sim[0].tsb;
  const floor = Math.min(THRESHOLDS.tsbFloor, startTsb);
  const minTsb = Math.min(...sim.map((p) => p.tsb));
  check("plan.tsb", minTsb >= floor - 0.5, `TSB simulato scende a ${minTsb.toFixed(1)} (soglia ${floor.toFixed(1)})`);

  // scarico prima dell'evento A
  const ev = (settings.events ?? []).filter((e) => e.priority === "A" && e.date >= ctx.today).sort((a, b) => a.date.localeCompare(b.date))[0];
  if (ev && phases.length) {
    const evWeek = mondayOfIso(ev.date);
    const idx = phases.findIndex((p) => p.weekStart === evWeek);
    if (idx > 0) {
      const before = phases.slice(0, idx).map((p) => p.plannedTss);
      const peak = Math.max(...before);
      const cur = phases[idx].plannedTss;
      const prev = phases[idx - 1];
      const tapered = cur <= peak * THRESHOLDS.taperRatio || prev.plannedTss <= peak * THRESHOLDS.taperRatio;
      check("plan.scaricoPreEvento", tapered, `nessuno scarico: TSS settimana evento ${cur}, precedente ${prev.plannedTss}, massimo prima ${peak}`);
      const hardNear = sessions.filter((x) => x.date < ev.date && diffDays(x.date, ev.date) <= 2 && isHard(x.sessionType)).map((x) => `${x.date} ${x.sessionType}`);
      check("plan.noDuroVigilia", !hardNear.length, `sedute dure a ≤2 giorni dall'evento: ${hardNear.join(", ")}`);
    }
  }
  return res;
}

/** Istantanea: lunghezza, dolori, limitatori, note. */
export function snapshotChecks(ctx) {
  const res = [];
  const check = (id, ok, msg) => res.push({ id, ok: Boolean(ok), msg: ok ? "" : msg });
  let snap = "";
  try {
    snap = athleteSnapshot(ctx);
  } catch (error) {
    check("snap.nonLancia", false, `athleteSnapshot ha lanciato: ${error.message}`);
    return res;
  }
  check("snap.lunghezza", snap.length < THRESHOLDS.snapshotMax, `istantanea di ${snap.length} caratteri (max ${THRESHOLDS.snapshotMax})`);
  const pains = (ctx.memory?.pains ?? []).filter((p) => p.status !== "resolved");
  for (const p of pains) {
    const r = painFor(ctx);
    const entry = r.active.find((a) => a.zone === p.zone);
    check(`snap.dolore.${p.zone}`, entry && snap.includes(`(${p.severity}/5)`), `dolore ${p.zone} ${p.severity}/5 assente dall'istantanea`);
  }
  const lim = limitersFor(ctx);
  if (lim.limiters.length) check("snap.limitatori", snap.includes("Limitatori"), "limitatori calcolati ma non nell'istantanea");
  else if (lim.confidence === "bassa") check("snap.limitatoriInsufficienti", /insufficienti/.test(snap), "dati scarsi ma l'istantanea non lo dice");
  for (const n of (ctx.memory?.notes ?? []).filter((x) => !x.deleted)) check("snap.nota", snap.includes(n.text), `nota non nell'istantanea: ${n.text}`);
  return res;
}

// ---------------------------------------------------------------------------
// Strumenti con input sporchi
// ---------------------------------------------------------------------------

const DIRTY = ["abc", "", null, -5, 1e9, 0, {}, [], ["x", 3], true, "2026-13-45", "NaN"];

/** Ogni strumento con argomenti mancanti e con ogni valore sporco su tutte le proprietà. */
export async function dirtyInputChecks(buildCtx) {
  const failures = [];
  let runs = 0;
  for (const t of TOOLS) {
    const name = t.function.name;
    const props = Object.keys(t.function.parameters?.properties ?? {});
    // runTool(nome, undefined|null) lancia, ma agent.mjs passa sempre `args ?? {}`: non è raggiungibile dal modello.
    const variants = [{}, "stringa", 42];
    for (const v of DIRTY) variants.push(Object.fromEntries(props.map((p) => [p, v])));
    for (const v of DIRTY) for (const p of props) variants.push({ [p]: v });
    for (const args of variants) {
      runs++;
      const ctx = buildCtx();
      try {
        const r = runTool(name, args, ctx, newState());
        if (r && typeof r.then === "function") await r;
      } catch (error) {
        failures.push(`${name}(${JSON.stringify(args)}): ${String(error?.message ?? error).slice(0, 100)}`);
      }
    }
  }
  const uniq = [...new Set(failures)];
  return { runs, failures: uniq };
}
