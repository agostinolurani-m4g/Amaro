import { SESSION_TYPES } from "./workoutGen.mjs";
import { diffDays } from "./dates.mjs";

/*
 * Dolore → limiti all'allenamento.
 * Indicazioni prudenti di gestione del carico: NESSUNA diagnosi, NESSUNA terapia.
 */

export const PAIN_ZONES = [
  { id: "ginocchio", label: "Ginocchio" },
  { id: "lombare", label: "Schiena lombare" },
  { id: "collo_spalle", label: "Collo / spalle" },
  { id: "mani_polsi", label: "Mani / polsi" },
  { id: "anca", label: "Anca" },
  { id: "caviglia_achille", label: "Caviglia / tendine d'Achille" },
  { id: "piede", label: "Piede" },
  { id: "sella_perineo", label: "Sella / perineo" },
  { id: "polpaccio", label: "Polpaccio" },
  { id: "coscia_quadricipite", label: "Coscia / quadricipite" },
  { id: "ischiocrurali", label: "Ischiocrurali" },
  { id: "altro", label: "Altro" },
];

/**
 * Regole per zona. Ogni voce:
 *  - avoid: tipi di seduta da evitare (da qualsiasi severità attiva)
 *  - avoidFrom: { severità minima: [tipi] } ulteriori esclusioni
 *  - cap: { severità minima: "lt1" | "lt2" } tetto di intensità
 *  - gym: parole chiave di esercizi da evitare
 *  - notes: indicazioni pratiche
 */
export const ZONE_RULES = {
  ginocchio: {
    avoid: ["lowcadence", "anaerobic"],
    cap: { 2: "lt2", 3: "lt1" },
    gym: ["squat", "lunge", "affondo", "leg extension", "salto", "jump"],
    notes: ["Cadenza alta (almeno 85 rpm), niente sforzi a rapporti duri.", "Controlla l'altezza sella e la posizione dei tacchetti."],
  },
  lombare: {
    avoid: ["durability"],
    avoidFrom: { 3: ["overunder", "threshold"] },
    cap: { 3: "lt2" },
    gym: ["deadlift", "stacco", "good morning", "row", "remata"],
    notes: ["Evita uscite lunghe in presa bassa: alterna posizioni e fai pause.", "Core stabile con lavoro dolce; valuta la posizione in sella."],
  },
  collo_spalle: {
    avoid: [],
    avoidFrom: { 3: ["durability"] },
    cap: {},
    gym: ["overhead", "military press", "trazioni", "pull-up", "shrug"],
    notes: ["Alterna le posizioni delle mani, rilassa spalle e gomiti.", "Pause per muovere collo e spalle ogni 20-30 minuti."],
  },
  mani_polsi: {
    avoid: [],
    avoidFrom: { 3: ["durability"] },
    cap: {},
    gym: ["plank", "push-up", "flessioni", "burpee"],
    notes: ["Cambia presa spesso, guanti imbottiti, nastro manubrio in buono stato.", "Evita di caricare il peso sulle mani."],
  },
  anca: {
    avoid: ["lowcadence"],
    cap: { 3: "lt2" },
    gym: ["deep squat", "squat profondo", "lunge", "affondo", "hip thrust pesante"],
    notes: ["Cadenza fluida, evita posizioni molto compresse sul busto.", "Controlla l'altezza sella e l'arretramento."],
  },
  caviglia_achille: {
    avoid: ["lowcadence", "anaerobic"],
    cap: { 3: "lt2" },
    gym: ["calf raise", "salto", "jump", "skip", "corsa"],
    notes: ["Evita scatti e forza a bassa cadenza.", "Controlla la posizione dei tacchetti e l'altezza sella."],
  },
  piede: {
    avoid: [],
    avoidFrom: { 3: ["durability"] },
    cap: {},
    gym: ["salto", "jump", "calf raise"],
    notes: ["Controlla scarpe, solette e posizione dei tacchetti.", "Pause per muovere i piedi sulle uscite lunghe."],
  },
  sella_perineo: {
    avoid: [],
    avoidFrom: { 3: ["durability", "z2"] },
    cap: {},
    gym: [],
    notes: ["Controlla altezza e inclinazione della sella; valuta un pantaloncino adatto.", "Alterna sella e fuorisella, evita blocchi lunghi seduto."],
  },
  polpaccio: {
    avoid: ["anaerobic"],
    cap: { 3: "lt2" },
    gym: ["calf raise", "salto", "jump", "skip"],
    notes: ["Evita scatti e sforzi esplosivi.", "Riscaldamento lungo e progressivo."],
  },
  coscia_quadricipite: {
    avoid: ["lowcadence", "anaerobic"],
    cap: { 3: "lt2" },
    gym: ["squat", "leg extension", "lunge", "affondo", "leg press"],
    notes: ["Cadenza alta, rapporti agili.", "Riscaldamento progressivo prima di ogni seduta."],
  },
  ischiocrurali: {
    avoid: ["anaerobic"],
    avoidFrom: { 2: ["lowcadence"] },
    cap: { 3: "lt2" },
    gym: ["stacco", "deadlift", "leg curl", "good morning", "sprint"],
    notes: ["Evita scatti e sforzi esplosivi.", "Controlla l'altezza sella (non troppo alta)."],
  },
  altro: { avoid: [], cap: {}, gym: [], notes: ["Zona non specificata: riduci il carico e monitora come evolve."] },
};

const QUALITY_TYPES = Object.entries(SESSION_TYPES).filter(([, v]) => v.hard).map(([k]) => k);
const CAP_RANK = { lt1: 1, lt2: 2 };
const OLD_PAIN_DAYS = 7;

/**
 * @param {{id?:string,zone:string,severity:number,since:string,status:"active"|"improving"|"resolved"}[]} pains
 * @param {string} today YYYY-MM-DD
 */
export function painRestrictions(pains, today) {
  const out = { avoidTypes: [], maxIntensity: null, stopQuality: false, seeDoctor: false, gymAvoid: [], notes: [], active: [] };
  const avoid = new Set();
  const gym = new Set();
  const notes = new Set();

  for (const p of pains ?? []) {
    if (!p || p.status === "resolved") continue;
    const base = Math.max(1, Math.min(5, Math.round(Number(p.severity) || 1)));
    const sev = p.status === "improving" ? Math.max(1, base - 1) : base;
    const rule = ZONE_RULES[p.zone] ?? ZONE_RULES.altro;
    out.active.push(p);

    rule.avoid?.forEach((t) => avoid.add(t));
    for (const [min, types] of Object.entries(rule.avoidFrom ?? {})) if (sev >= Number(min)) types.forEach((t) => avoid.add(t));
    rule.gym?.forEach((g) => gym.add(g));
    rule.notes?.forEach((n) => notes.add(n));

    let cap = null;
    for (const [min, c] of Object.entries(rule.cap ?? {})) if (sev >= Number(min) && (!cap || CAP_RANK[c] < CAP_RANK[cap])) cap = c;
    if (sev >= 4) cap = "lt1";
    if (cap && (!out.maxIntensity || CAP_RANK[cap] < CAP_RANK[out.maxIntensity])) out.maxIntensity = cap;

    if (sev >= 3) out.stopQuality = true;
    if (sev >= 4) out.seeDoctor = true;
    if (p.since && today && diffDays(p.since, today) > OLD_PAIN_DAYS) out.seeDoctor = true;
  }

  if (out.stopQuality) QUALITY_TYPES.forEach((t) => avoid.add(t));
  out.avoidTypes = [...avoid].filter((t) => t in SESSION_TYPES);
  out.gymAvoid = [...gym];
  out.notes = [...notes];
  if (out.seeDoctor) out.notes.push("Parlane con un medico o un fisioterapista: il dolore è forte o dura da più di una settimana.");
  return out;
}

/** Descrizione breve per il prompt del coach. */
export function describeRestrictions(r) {
  if (!r?.active?.length) return "Nessun dolore attivo.";
  const zones = r.active.map((p) => `${PAIN_ZONES.find((z) => z.id === p.zone)?.label ?? p.zone} (${p.severity}/5)`).join(", ");
  const parts = [`Dolori attivi: ${zones}.`];
  if (r.stopQuality) parts.push("Niente sedute di qualità.");
  if (r.maxIntensity) parts.push(`Intensità massima ${r.maxIntensity === "lt1" ? "LT1 (Z2)" : "LT2 (soglia)"}.`);
  if (r.avoidTypes.length) parts.push(`Evita: ${r.avoidTypes.join(", ")}.`);
  if (r.gymAvoid.length) parts.push(`In palestra evita: ${r.gymAvoid.join(", ")}.`);
  if (r.seeDoctor) parts.push("Consiglia di sentire un medico/fisioterapista.");
  return parts.join(" ");
}
