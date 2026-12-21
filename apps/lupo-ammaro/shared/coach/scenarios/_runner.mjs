// Esegue il livello 1 su uno scenario: controlli generici + specifici.
import { SESSION_TYPES } from "../../engine/workoutGen.mjs";
import { athleteSnapshot, engineFor, painFor } from "../tools.mjs";
import { dirtyInputChecks, planChecks, run, snapshotChecks } from "./_checks.mjs";

/**
 * Difetti del motore/strumenti già individuati ("atteso: bug"): i controlli restano, falliscono e non sono toccati.
 * Chiave = id del controllo (prefisso se finisce con *).
 */
export const KNOWN_BUGS = {
  // Difetti noti del motore: "nome controllo": "spiegazione". Vuoto = ogni controllo fallito è un errore.
};

/** @returns {Promise<{id:string, ok:boolean, msg:string, bug?:string}[]>} */
export async function runScenario(s) {
  const results = [];
  const push = (id, ok, msg) => results.push({ id, ok: Boolean(ok), msg: ok ? "" : String(msg) });
  const guard = async (label, fn) => {
    try {
      await fn();
    } catch (error) {
      push(`${label}.eccezione`, false, `eccezione: ${error?.stack?.split("\n").slice(0, 2).join(" | ") ?? error}`);
    }
  };

  // 1. piano (base) e, se non c'è già un dolore, piano dopo segna_dolore ginocchio 3/5
  await guard("piano", async () => results.push(...(await planChecks(s, s.build()))));
  await guard("piano+dolore", async () => {
    const ctx = s.build();
    if ((ctx.memory?.pains ?? []).length) return;
    await run("segna_dolore", { zona: "ginocchio", intensita: 3 }, ctx);
    results.push(...(await planChecks(s, ctx, "[dopo ginocchio 3/5]")));
  });

  // 2. adatta_oggi
  await guard("adatta", async () => {
    const ctx = s.build();
    const e = engineFor(ctx);
    const today = (ctx.planned ?? []).find((p) => String(p.date).slice(0, 10) === ctx.today);
    const { out, state } = await run("adatta_oggi", {}, ctx);
    const upd = state.planUpdate;
    if (s.adatta === "nessuna" || (!s.adatta && !today)) {
      push("adatta.nessunaSeduta", !upd && /Nessuna sessione pianificata oggi/.test(out), `atteso nessun cambio: ${out.slice(0, 100)}`);
    } else if (s.adatta === "sostituisce") {
      push("adatta.sostituisce", Boolean(upd?.length), `atteso una sostituzione più leggera, ottenuto: ${out.slice(0, 140)}`);
      if (upd?.length && today) {
        push("adatta.piuLeggera", (upd[0].plannedTss ?? 0) <= (today.plannedTss ?? 1e9), `TSS proposto ${upd[0].plannedTss} > pianificato ${today.plannedTss}`);
        const pain = painFor(ctx);
        push("adatta.noVietati", !pain.avoidTypes.includes(upd[0].sessionType), `tipo vietato ${upd[0].sessionType}`);
        if (pain.stopQuality) push("adatta.noDuriConDolore", !SESSION_TYPES[upd[0].sessionType]?.hard, `seduta dura ${upd[0].sessionType} con dolore ≥3`);
      }
    } else if (s.adatta === "conferma") {
      push("adatta.conferma", !upd, `atteso conferma, proposta sostituzione: ${out.slice(0, 140)}`);
    }
    void e;
  });

  // 3. analisi_sessione
  if (s.analisi) {
    await guard("analisi", async () => {
      const ctx = s.build();
      const { out, state } = await run("analisi_sessione", s.analisi.id ? { id: s.analisi.id } : {}, ctx);
      const parsed = JSON.parse(out);
      const codes = (parsed.rilievi ?? []).map((r) => r.codice);
      for (const c of s.analisi.atteso ?? []) push(`analisi.rilievo.${c}`, codes.includes(c), `rilievo ${c} assente (trovati: ${codes.join(", ") || "nessuno"})`);
      for (const c of s.analisi.vietati ?? []) push(`analisi.noRilievo.${c}`, !codes.includes(c), `rilievo ${c} non atteso`);
      push("analisi.salvata", state.analyses.length === 1, "state.analyses non popolato");
    });
  }

  // 4. segna_dolore → genera_allenamento di un tipo vietato viene sostituito
  await guard("dolore", async () => {
    const cases = [
      { zona: "ginocchio", intensita: 3, tipo: "lowcadence", okTypes: null },
      { zona: "ginocchio", intensita: 3, tipo: "vo2", okTypes: null },
      { zona: "lombare", intensita: 4, tipo: "threshold", okTypes: ["recovery", "z2"] },
      { zona: "lombare", intensita: 3, tipo: "vo2", okTypes: null },
      { zona: "collo_spalle", intensita: 3, tipo: "vo2_30_30", okTypes: null },
    ];
    for (const c of cases) {
      const ctx = s.build();
      await run("segna_dolore", { zona: c.zona, intensita: c.intensita }, ctx);
      const { out, state } = await run("genera_allenamento", { tipo: c.tipo, durataMin: 60 }, ctx);
      const w = state.workouts[0];
      const avoid = painFor(ctx).avoidTypes;
      const ok = w && w.sessionType !== c.tipo && !avoid.includes(w.sessionType) && (!c.okTypes || c.okTypes.includes(w.sessionType));
      push(`dolore.${c.zona}${c.intensita}.${c.tipo}`, ok, `${c.tipo} non sostituito (ottenuto ${w?.sessionType}): ${out.slice(0, 100)}`);
    }
  });

  // 5. istantanea
  await guard("snap", async () => results.push(...snapshotChecks(s.build())));

  // 6. controlli specifici
  if (s.custom) {
    await guard("custom", async () => {
      const h = {
        ctx: () => s.build(),
        run: (name, args, ctx) => run(name, args, ctx ?? s.build()),
        check: push,
      };
      await s.custom(h);
    });
  }

  // 7. annota i difetti noti (globali e dello scenario)
  const known = { ...KNOWN_BUGS, ...(s.knownBugs ?? {}) };
  for (const r of results) {
    const key = Object.keys(known).find((k) => r.id === k || (k.endsWith("*") && r.id.startsWith(k.slice(0, -1))));
    if (!r.ok && key) r.bug = known[key];
  }
  for (const [id, why] of Object.entries(s.knownBugs ?? {})) {
    const r = results.find((x) => x.id === id);
    if (r?.ok) r.msg = `atteso: bug ma il controllo passa (${why})`;
  }
  void athleteSnapshot;
  return results;
}

/** Input sporchi: una volta sola su tre contesti diversi. */
export async function runDirtyInputs(scenarios) {
  const out = [];
  for (const s of scenarios) {
    const r = await dirtyInputChecks(() => s.build());
    out.push({ scenario: s.id, ...r });
  }
  const empty = await dirtyInputChecks(() => ({}));
  out.push({ scenario: "(contesto vuoto)", ...empty });
  return out;
}
