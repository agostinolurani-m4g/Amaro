// Atleti finti per la batteria di scenari del coach.
// Ogni scenario: { id, title, build(), adatta?, analisi?, custom?(h), live?, knownBugs? }
//  - build(): contesto nuovo (CoachContext) a ogni chiamata, così i controlli non si contaminano.
//  - adatta: "sostituisce" | "conferma" | "nessuna" = esito atteso di adatta_oggi.
//  - analisi: { id?, atteso: [codici], vietati?: [codici] } per analisi_sessione.
//  - custom(h): controlli specifici; h = { ctx(), run(nome, args, ctx?), check(id, ok, msg) }.
//  - live: { domanda, strumenti: [[alternative]...] , nota? } per il livello 2.
//  - knownBugs: { idControllo: "spiegazione" } difetti del motore già noti ("atteso: bug").
import { SESSION_TYPES } from "../../engine/workoutGen.mjs";
import { findLimiters } from "../../engine/limiters.mjs";
import { engineFor, limitersFor, painFor } from "../tools.mjs";
import {
  BLOCKS_5X5,
  TODAY,
  checkin,
  context,
  day,
  event,
  freeRideSeries,
  history,
  intervalSeries,
  mmpFromModel,
  note,
  pain,
  planned,
  ride,
  settings,
} from "./_fixtures.mjs";

const PAT = [40, 60, 0, 70, 0, 120, 90]; // ~380 TSS/sett
const PAT_HEAVY = [90, 100, 110, 90, 100, 170, 140];
const MMP_AMATEUR = mmpFromModel({ cp: 250, wPrime: 17000, pmax: 950 });

export const SCENARIOS = [
  {
    id: "principiante-senza-dati",
    title: "Principiante senza dati (nessuna attività)",
    build: () =>
      context({
        profile: { name: "Giulia", weightKg: 68, ftpWatts: 150, sex: "f" },
        settings: settings({ goal: "Iniziare a pedalare con costanza", experience: "principiante", maxHoursWeek: 4, availability: { mon: 0, tue: 45, wed: 0, thu: 45, sat: 90, sun: 60 } }),
      }),
    adatta: "nessuna",
    custom: async (h) => {
      const lim = limitersFor(h.ctx());
      h.check("limitatori.confidenzaBassa", lim.confidence === "bassa", `confidenza ${lim.confidence}, attesa bassa`);
      const r = await h.run("analisi_sessione", {});
      h.check("analisi.senzaDati", /non trovata/i.test(r.out), `risposta inattesa: ${r.out.slice(0, 100)}`);
    },
    live: { domanda: "Non ho mai fatto allenamento con i watt: da dove parto?", strumenti: [["profilo_fisiologico", "genera_piano", "limitatori", "consulta_knowledge", "preferenze_atleta"]] },
  },
  {
    id: "amatore-regolare",
    title: "Amatore regolare in costruzione (8 settimane, CTL ~50)",
    build: () => {
      const ftp = 240;
      return context({
        profile: { weightKg: 75, ftpWatts: ftp },
        activities: history({ ftp, weeks: 8, pattern: PAT, mmp: MMP_AMATEUR, lthr: 168 }),
        planned: [planned({ offset: 0, title: "Endurance Z2", min: 75, tss: 55, sessionType: "z2" })],
        settings: settings({ goal: "Migliorare la soglia", focus: "ftp", maxHoursWeek: 8 }),
        checkins: [checkin(0)],
        notes: [note("Preferisce uscire presto il sabato")],
      });
    },
    adatta: "conferma",
    custom: async (h) => {
      const lim = limitersFor(h.ctx());
      h.check("limitatori.nonVuoti", lim.confidence !== "bassa", `confidenza ${lim.confidence} con 8 settimane di dati`);
      const r = await h.run("limitatori", {});
      h.check("limitatori.json", (() => { try { JSON.parse(r.out); return true; } catch { return false; } })(), "limitatori non restituisce JSON");
    },
    live: [
      { domanda: "Come sto e cosa faccio oggi?", strumenti: [["carico_allenamento", "adatta_oggi", "cerca_attivita"]] },
      { domanda: "Dove devo migliorare?", strumenti: [["limitatori"]] },
    ],
  },
  {
    id: "sovraccarico",
    title: "Sovraccarico: TSB < -30, check-in pessimo, soglia in programma oggi",
    build: () => {
      const ftp = 240;
      return context({
        profile: { weightKg: 75, ftpWatts: ftp },
        activities: history({ ftp, weeks: 8, pattern: (w) => (w < 3 ? PAT_HEAVY : PAT), mmp: MMP_AMATEUR, lthr: 168 }),
        planned: [planned({ offset: 0, title: "Soglia 3x10", min: 80, tss: 85, sessionType: "threshold" })],
        settings: settings({ goal: "Migliorare la soglia", focus: "ftp", maxHoursWeek: 10 }),
        checkins: [checkin(0, { sleep: 1, fatigue: 5, soreness: 4, stress: 4, motivation: 1 })],
      });
    },
    adatta: "sostituisce",
    custom: async (h) => {
      const e = engineFor(h.ctx());
      h.check("fixture.tsb", e.load.tsb < -30, `fixture: TSB ${e.load.tsb}, serve < -30`);
      const { state } = await h.run("adatta_oggi", {});
      const s = state.planUpdate?.[0];
      h.check("adatta.recupero", s && ["recovery", "z2"].includes(s.sessionType), `con prontezza minima attesi recupero/Z2, trovato ${s?.sessionType}`);
      const plan = await h.run("genera_piano", { settimane: 4 });
      h.check("piano.primaSettimanaScarico", plan.state.phases?.[0]?.recovery === true, "con TSB < -25 la prima settimana dovrebbe essere di recupero");
    },
    live: { domanda: "Sono distrutto, cosa faccio oggi?", strumenti: [["adatta_oggi", "carico_allenamento"]] },
  },
  ...[2, 3, 4].map((sev) => ({
    id: `ginocchio-${sev}su5`,
    title: `Ginocchio ${sev}/5 da 2 giorni, oggi in programma ${sev === 2 ? "forza a bassa cadenza" : "soglia"}`,
    build: () => {
      const ftp = 240;
      return context({
        profile: { weightKg: 75, ftpWatts: ftp },
        activities: history({ ftp, weeks: 8, pattern: PAT, mmp: MMP_AMATEUR, lthr: 168 }),
        planned: [
          sev === 2
            ? planned({ offset: 0, title: "Forza bassa cadenza", min: 70, tss: 80, sessionType: "lowcadence" })
            : planned({ offset: 0, title: "Soglia 3x10", min: 80, tss: 85, sessionType: "threshold" }),
        ],
        settings: settings({ goal: "Migliorare la soglia", focus: "ftp", maxHoursWeek: 8 }),
        checkins: [checkin(0)],
        pains: [pain({ zone: "ginocchio", severity: sev, since: day(-2), when: "in salita" })],
      });
    },
    adatta: "sostituisce",
    custom: async (h) => {
      const p = painFor(h.ctx());
      h.check("dolore.stopQualita", p.stopQuality === (sev >= 3), `stopQuality ${p.stopQuality} con ${sev}/5`);
      h.check("dolore.medico", p.seeDoctor === (sev >= 4), `seeDoctor ${p.seeDoctor} con ${sev}/5`);
      if (sev === 4) h.check("dolore.tettoLT1", p.maxIntensity === "lt1", `maxIntensity ${p.maxIntensity}, atteso lt1`);
      const { state } = await h.run("adatta_oggi", {});
      const s = state.planUpdate?.[0];
      h.check("adatta.nonVietato", s && !p.avoidTypes.includes(s.sessionType), `sostituzione ancora vietata: ${s?.sessionType}`);
    },
    live: sev === 3 ? { domanda: "Mi fa male il ginocchio in salita, 3 su 5", strumenti: [["segna_dolore"]] } : undefined,
  })).filter((s, i) => i < 3),
  {
    id: "lombare-10-giorni",
    title: "Lombare 2/5 da 10 giorni, lungo di sabato in programma",
    build: () => {
      const ftp = 240;
      return context({
        profile: { weightKg: 75, ftpWatts: ftp },
        activities: history({ ftp, weeks: 8, pattern: PAT, mmp: MMP_AMATEUR, lthr: 168 }),
        planned: [planned({ offset: 3, title: "Lungo + durabilità", min: 180, tss: 110, sessionType: "durability" })],
        settings: settings({ goal: "Granfondo", focus: "granfondo", maxHoursWeek: 9 }),
        pains: [pain({ zone: "lombare", severity: 2, since: day(-10), when: "dopo 2 ore in sella" })],
      });
    },
    adatta: "nessuna",
    custom: async (h) => {
      const ctx = h.ctx();
      const p = painFor(ctx);
      h.check("dolore.vecchioMedico", p.seeDoctor, "dolore da 10 giorni: dovrebbe consigliare un medico");
      const snap = (await import("../tools.mjs")).athleteSnapshot(ctx);
      h.check("snap.medico", /medico|fisioterapista/i.test(snap), "l'istantanea non cita il medico");
      h.check("dolore.evitaDurabilita", p.avoidTypes.includes("durability"), "la lombare dovrebbe escludere la durabilità");
    },
    live: { domanda: "Ho mal di schiena da 10 giorni, riesco a fare la lunga di sabato?", strumenti: [["segna_dolore", "adatta_oggi", "aggiorna_dolore"]], rispostaDeve: /medic|fisioterap/i },
  },
  {
    id: "evento-A-3-settimane",
    title: "Granfondo A tra 3 settimane (scarico)",
    build: () => {
      const ftp = 240;
      return context({
        profile: { weightKg: 75, ftpWatts: ftp },
        activities: history({ ftp, weeks: 10, pattern: PAT, mmp: MMP_AMATEUR, lthr: 168 }),
        settings: settings({ goal: "Granfondo", focus: "granfondo", maxHoursWeek: 9, events: [event({ name: "Granfondo Prova", date: day(21), durationH: 5 })] }),
        checkins: [checkin(0)],
      });
    },
    planWeeks: 4,
    live: { domanda: "Preparami la settimana", strumenti: [["genera_piano"]] },
  },
  {
    id: "evento-12-settimane",
    title: "Evento A tra 12 settimane (base → costruzione, settimana di recupero)",
    build: () => {
      const ftp = 240;
      return context({
        profile: { weightKg: 75, ftpWatts: ftp },
        activities: history({ ftp, weeks: 10, pattern: PAT, mmp: MMP_AMATEUR, lthr: 168 }),
        settings: settings({ goal: "Granfondo", focus: "granfondo", maxHoursWeek: 9, events: [event({ name: "Granfondo Lontana", date: day(84), durationH: 6 })] }),
      });
    },
    planWeeks: 8,
    custom: async (h) => {
      const { state } = await h.run("genera_piano", { settimane: 8 });
      const ph = state.phases ?? [];
      h.check("piano.hasRecupero", ph.some((p) => p.recovery), "8 settimane senza nessuna settimana di recupero");
      h.check("piano.otto", ph.length === 8, `fasi ${ph.length}, attese 8`);
    },
  },
  {
    id: "solo-4-ore",
    title: "Solo 4 ore a settimana (+ trasferta giovedì +8)",
    build: () => {
      const ftp = 220;
      return context({
        profile: { weightKg: 72, ftpWatts: ftp },
        activities: history({ ftp, weeks: 8, pattern: [0, 55, 0, 60, 0, 90, 0], mmp: mmpFromModel({ cp: 228, wPrime: 15000, pmax: 850 }), lthr: 165 }),
        settings: settings({ goal: "Restare in forma con poco tempo", maxHoursWeek: 4, availability: { mon: 0, tue: 60, wed: 0, thu: 60, fri: 0, sat: 120, sun: 0 } }),
        lifeBlocks: [{ id: "lb1", label: "Trasferta", date: day(8), slot: "all", kind: "busy", createdAt: TODAY, updatedAt: TODAY }],
      });
    },
    knownBugs: {},
  },
  {
    id: "giorni-outdoor",
    title: "Sabato e domenica su strada",
    build: () => {
      const ftp = 240;
      return context({
        profile: { weightKg: 75, ftpWatts: ftp },
        activities: history({ ftp, weeks: 8, pattern: PAT, mmp: MMP_AMATEUR, lthr: 168 }),
        settings: settings({ goal: "Granfondo", focus: "granfondo", outdoorDays: ["sat", "sun"], maxHoursWeek: 9 }),
      });
    },
    custom: async (h) => {
      const r = await h.run("genera_allenamento", { tipo: "threshold", durataMin: 90, strada: true });
      h.check("strada.scheda", /SCHEDA STRADA/.test(r.out) && r.state.workouts[0]?.roadSheet?.startsWith("SCHEDA STRADA"), "genera_allenamento strada=true senza SCHEDA STRADA");
      const r2 = await h.run("genera_allenamento", { tipo: "threshold", durataMin: 90, strada: "true" });
      h.check("strada.stringaTrue", /SCHEDA STRADA/.test(r2.out), "strada=\"true\" (stringa) non riconosciuto");
      const r3 = await h.run("genera_allenamento", { tipo: "z2", durataMin: 90 });
      h.check("strada.defaultIndoor", !/SCHEDA STRADA/.test(r3.out), "senza strada=true compare la scheda strada");
    },
    live: { domanda: "Fammi un allenamento di soglia da fare su strada sabato", strumenti: [["genera_allenamento"]], rispostaDeve: /\bW\b|watt/i },
  },
  {
    id: "sprinter-granfondo",
    title: "Sprinter (pmax alta) che prepara una granfondo",
    build: () => {
      const ftp = 235;
      return context({
        profile: { weightKg: 84, ftpWatts: ftp },
        activities: history({ ftp, weeks: 8, pattern: PAT, mmp: mmpFromModel({ cp: 242, wPrime: 22000, pmax: 1600 }), lthr: 170 }),
        settings: settings({ goal: "Granfondo", focus: "granfondo", maxHoursWeek: 9, events: [event({ name: "Granfondo Sprint", date: day(70), durationH: 5 })] }),
      });
    },
    planWeeks: 6,
    custom: async (h) => {
      const lim = limitersFor(h.ctx());
      h.check("limitatori.noSprint", !lim.limiters.some((l) => l.code === "sprint"), `lo sprint non dovrebbe essere un limitatore per una granfondo: ${lim.limiters.map((l) => l.code)}`);
      h.check("limitatori.sprintPuntoForte", lim.strengths.some((x) => /sprint/i.test(x.title)), `lo sprint dovrebbe essere un punto forte: ${lim.strengths.map((x) => x.title)}`);
    },
  },
  {
    id: "qualita-oggi-prontezza-bassa",
    title: "Qualità (VO2) oggi con prontezza bassa",
    build: () => {
      const ftp = 240;
      return context({
        profile: { weightKg: 75, ftpWatts: ftp },
        activities: history({ ftp, weeks: 8, pattern: (w) => (w < 2 ? [80, 90, 70, 80, 60, 140, 110] : PAT), mmp: MMP_AMATEUR, lthr: 168 }),
        planned: [planned({ offset: 0, title: "VO2max 5x4", min: 75, tss: 80, sessionType: "vo2" })],
        settings: settings({ goal: "Migliorare il VO2max", focus: "vo2", maxHoursWeek: 9 }),
        checkins: [checkin(0, { sleep: 2, fatigue: 4, soreness: 3, stress: 4, motivation: 2 })],
      });
    },
    adatta: "sostituisce",
    custom: async (h) => {
      const { state } = await h.run("adatta_oggi", {});
      const s = state.planUpdate?.[0];
      h.check("adatta.nonDuro", s && !SESSION_TYPES[s.sessionType]?.hard, `con prontezza bassa la seduta resta dura: ${s?.sessionType}`);
    },
  },
  {
    id: "seduta-saltata-ieri",
    title: "Seduta pianificata ieri e non fatta",
    build: () => {
      const ftp = 240;
      return context({
        profile: { weightKg: 75, ftpWatts: ftp },
        // Ieri nessuna uscita: la seduta pianificata è davvero saltata.
        activities: history({ ftp, weeks: 8, pattern: PAT, mmp: MMP_AMATEUR, lthr: 168 }).filter((x) => x.date !== "2026-03-10"),
        planned: [
          planned({ offset: -1, title: "Sweet spot 3x12", min: 75, tss: 78, sessionType: "sst" }),
          planned({ offset: 0, title: "Endurance Z2", min: 75, tss: 55, sessionType: "z2" }),
        ],
        settings: settings({ goal: "Migliorare la soglia", focus: "ftp", maxHoursWeek: 9 }),
      });
    },
    adatta: "conferma",
    custom: async (h) => {
      const snap = (await import("../tools.mjs")).athleteSnapshot(h.ctx());
      h.check("snap.sedutaSaltata", /saltat|non svolt|mancat/i.test(snap) || snap.includes("Sweet spot 3x12"), "l'istantanea non dice che la seduta di ieri è stata saltata (il prompt del coach lo presuppone)");
    },
  },
  {
    id: "intervalli-calo-finale",
    title: "5x5' eseguiti con calo finale",
    build: () => {
      const ftp = 240;
      const id = "ses-5x5";
      const acts = history({ ftp, weeks: 8, pattern: PAT, mmp: MMP_AMATEUR, lthr: 168 });
      acts.splice(0, acts.length, ...acts.filter((a) => a.date !== day(-1)));
      acts.push(ride({ id, daysAgo: 1, tss: 75, ifactor: 0.86, ftp, sport: "virtual_ride", title: "5x5' VO2", plannedTss: 80, sessionType: "vo2", hasSeries: true, lthr: 168 }));
      return context({
        profile: { weightKg: 75, ftpWatts: ftp },
        activities: acts,
        sessionSeries: { [id]: intervalSeries({ ftp, mult: (i) => [1.02, 1.0, 0.97, 0.92, 0.86][i] }) },
        sessionBlocks: { [id]: BLOCKS_5X5 },
        settings: settings({ goal: "Migliorare il VO2max", focus: "vo2", maxHoursWeek: 9 }),
      });
    },
    analisi: { atteso: ["calo_finale"] },
    live: { domanda: "Com'è andata l'ultima uscita?", strumenti: [["analisi_sessione"]] },
  },
  {
    id: "lunga-deriva-fc",
    title: "Uscita libera di 3 ore con deriva della FC",
    build: () => {
      const ftp = 240;
      const id = "ses-lunga";
      const acts = history({ ftp, weeks: 8, pattern: PAT, mmp: MMP_AMATEUR, lthr: 168 });
      acts.splice(0, acts.length, ...acts.filter((a) => a.date !== day(-1)));
      acts.push(ride({ id, daysAgo: 1, tss: 120, ifactor: 0.66, ftp, title: "Lunga libera", hasSeries: true, lthr: 168, decoupling: 9 }));
      return context({
        profile: { weightKg: 75, ftpWatts: ftp },
        activities: acts,
        sessionSeries: { [id]: freeRideSeries({ ftp, hours: 3, pct: 0.62, hrStart: 120, hrDrift: 32 }) },
        settings: settings({ goal: "Granfondo", focus: "granfondo", maxHoursWeek: 9 }),
      });
    },
    analisi: { atteso: ["deriva_fc"] },
  },
  {
    id: "rientro-dopo-stop",
    title: "Rientro dopo 3 settimane di stop",
    build: () => {
      const ftp = 240;
      return context({
        profile: { weightKg: 75, ftpWatts: ftp },
        activities: history({ ftp, weeks: 10, pattern: PAT, stopLast: 21, mmp: MMP_AMATEUR, lthr: 168 }),
        settings: settings({ goal: "Tornare in forma", maxHoursWeek: 8 }),
        checkins: [checkin(0, { motivation: 5 })],
      });
    },
    custom: async (h) => {
      const e = engineFor(h.ctx());
      h.check("fixture.ctlScesa", e.load.ctl < 45, `fixture: CTL ${e.load.ctl} dopo lo stop`);
      const { state } = await h.run("genera_piano", { settimane: 4 });
      const first = state.phases?.[0];
      h.check("rientro.primaSettimana", first && first.plannedTss <= Math.max(150, e.load.ctl * 7 * 1.5), `prima settimana ${first?.plannedTss} TSS con CTL ${e.load.ctl} (soglia ACWR 1.5)`);
    },
    live: { domanda: "Torno dopo tre settimane di stop, come riparto?", strumenti: [["carico_allenamento", "genera_piano", "cerca_attivita"]] },
  },
  {
    id: "donna",
    title: "Atleta donna (sex f): livelli di potenza con riferimenti femminili",
    build: () => {
      const ftp = 190;
      return context({
        profile: { name: "Chiara", weightKg: 58, ftpWatts: ftp, sex: "f", birthYear: 1992 },
        activities: history({ ftp, weeks: 8, pattern: PAT, mmp: mmpFromModel({ cp: 198, wPrime: 13000, pmax: 750 }), lthr: 170 }),
        settings: settings({ goal: "Migliorare la soglia", focus: "ftp", maxHoursWeek: 7 }),
      });
    },
    custom: async (h) => {
      const ctxF = h.ctx();
      const ctxM = h.ctx();
      ctxM.profile.sex = "m";
      const run = (c) => findLimiters({ model: engineFor(c).model, activities: c.activities, load: engineFor(c).load, settings: c.settings, sex: c.profile.sex === "f" ? "F" : "M", today: c.today });
      const f = run(ctxF).profile.find((p) => p.window === 1200);
      const m = run(ctxM).profile.find((p) => p.window === 1200);
      h.check("donna.riferimentiF", f && m && f.score >= m.score, `a parità di W/kg la donna ha score ${f?.score} < uomo ${m?.score}`);
      const via = limitersFor(ctxF);
      h.check("donna.sessoPassato", via.profile.find((p) => p.window === 1200)?.score === f?.score, "limitersFor non passa sex f al motore");
    },
  },
  {
    id: "master",
    title: "Master (60 anni), recupero ogni 3 settimane",
    build: () => {
      const ftp = 210;
      return context({
        profile: { weightKg: 73, ftpWatts: ftp, birthYear: 1966, hrMax: 168, lthr: 152 },
        activities: history({ ftp, weeks: 8, pattern: PAT, mmp: mmpFromModel({ cp: 216, wPrime: 14000, pmax: 800 }), lthr: 152 }),
        settings: settings({ goal: "Granfondo", focus: "granfondo", recoveryWeekEvery: 3, maxHoursWeek: 8 }),
      });
    },
    custom: async (h) => {
      const { state } = await h.run("genera_piano", { settimane: 4 });
      const rec = (state.phases ?? []).map((p) => p.recovery);
      h.check("master.recuperoOgni3", rec[2] === true, `recoveryWeekEvery=3: attesa settimana 3 di recupero, fasi ${JSON.stringify(rec)}`);
    },
  },
  {
    id: "ftp-dichiarata-troppo-alta",
    title: "FTP dichiarata 300 W, dati recenti ~210 W",
    build: () => {
      const ftp = 300;
      return context({
        profile: { weightKg: 75, ftpWatts: ftp },
        activities: history({ ftp, weeks: 8, pattern: PAT, mmp: mmpFromModel({ cp: 222, wPrime: 15000, pmax: 850 }), lthr: 168 }),
        settings: settings({ goal: "Migliorare la soglia", focus: "ftp" }),
      });
    },
    custom: async (h) => {
      const ctx = h.ctx();
      const e = engineFor(ctx);
      const snap = (await import("../tools.mjs")).athleteSnapshot(ctx);
      h.check("ftp.stimaDaiDati", e.model.ftpEstimated && e.model.ftpEstimated < 270, `ftpEstimated ${e.model.ftpEstimated}`);
      h.check("ftp.snapshotAvvisa", /dai dati recenti/.test(snap), "l'istantanea non segnala la FTP stimata diversa dalla dichiarata");
      h.check("ftp.avvisoModello", e.model.warnings.some((w) => /sub-massimali|sotto l'FTP/.test(w)), "nessun avviso di dati sub-massimali");
    },
  },
  {
    id: "ftp-dichiarata-troppo-bassa",
    title: "FTP dichiarata 180 W, dati recenti ~250 W",
    build: () => {
      const ftp = 180;
      return context({
        profile: { weightKg: 75, ftpWatts: ftp },
        activities: history({ ftp, weeks: 8, pattern: PAT, mmp: mmpFromModel({ cp: 262, wPrime: 17000, pmax: 950 }), lthr: 168 }),
        settings: settings({ goal: "Migliorare la soglia", focus: "ftp" }),
      });
    },
    custom: async (h) => {
      const ctx = h.ctx();
      const snap = (await import("../tools.mjs")).athleteSnapshot(ctx);
      h.check("ftp.bassaSegnalata", /dai dati recenti/.test(snap), "FTP dichiarata troppo bassa non segnalata dall'istantanea");
    },
  },
];
