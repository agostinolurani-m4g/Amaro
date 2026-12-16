import type { GymExercise, GymFigure, GymWorkout } from "../types";

/** Esercizio di catalogo: base per l'editor e per le schede pronte. */
export interface CatalogExercise {
  key: string;
  name: string;
  group: "Gambe" | "Core" | "Parte alta" | "Mobilità";
  figure: GymFigure;
  description: string;
  sets: number;
  reps?: number;
  durationSecs?: number;
  perSide?: boolean;
  loadNote?: string;
  restSecs: number;
}

export const GYM_CATALOG: CatalogExercise[] = [
  {
    key: "squat",
    name: "Squat con bilanciere",
    group: "Gambe",
    figure: "squat",
    description:
      "Piedi alla larghezza delle spalle, punte appena aperte. Scendi portando indietro il bacino fino ad avere le cosce parallele al pavimento, schiena neutra e ginocchia in linea con i piedi. Risali spingendo con tutto il piede.",
    sets: 4,
    reps: 6,
    restSecs: 150,
  },
  {
    key: "goblet",
    name: "Goblet squat",
    group: "Gambe",
    figure: "squat",
    description:
      "Tieni un manubrio o kettlebell al petto. Scendi tra le ginocchia con busto alto e talloni a terra, poi risali. Ottimo per imparare lo squat.",
    sets: 3,
    reps: 10,
    restSecs: 90,
  },
  {
    key: "squat_bw",
    name: "Squat a corpo libero",
    group: "Gambe",
    figure: "squat",
    description:
      "Braccia avanti per equilibrio. Scendi lento (3 secondi) fino alle cosce parallele, risali deciso senza bloccare le ginocchia.",
    sets: 3,
    reps: 15,
    loadNote: "corpo libero",
    restSecs: 60,
  },
  {
    key: "deadlift",
    name: "Stacco da terra",
    group: "Gambe",
    figure: "deadlift",
    description:
      "Bilanciere sopra metà piede, schiena piatta e petto in fuori. Spingi il pavimento con le gambe e porta il bacino in avanti fino a stare dritto. Il bilanciere resta vicino alle gambe. Scendi controllando.",
    sets: 3,
    reps: 5,
    restSecs: 180,
  },
  {
    key: "rdl",
    name: "Stacco rumeno",
    group: "Gambe",
    figure: "deadlift",
    description:
      "Ginocchia appena piegate, porta indietro il bacino facendo scorrere il peso lungo le cosce fino a metà tibia. Senti i femorali allungarsi, poi torna su stringendo i glutei. Schiena sempre neutra.",
    sets: 3,
    reps: 8,
    restSecs: 120,
  },
  {
    key: "lunge",
    name: "Affondi",
    group: "Gambe",
    figure: "lunge",
    description:
      "Passo lungo in avanti, scendi finché il ginocchio dietro sfiora il pavimento. Busto dritto, ginocchio davanti sopra la caviglia. Spingi sul tallone davanti per tornare su.",
    sets: 3,
    reps: 10,
    perSide: true,
    restSecs: 90,
  },
  {
    key: "bulgarian",
    name: "Squat bulgaro",
    group: "Gambe",
    figure: "lunge",
    description:
      "Collo del piede dietro appoggiato su una panca. Scendi in verticale sulla gamba davanti fino alla coscia parallela, poi risali. Forza su una gamba sola, come in pedalata.",
    sets: 3,
    reps: 8,
    perSide: true,
    restSecs: 90,
  },
  {
    key: "stepup",
    name: "Step-up su panca",
    group: "Gambe",
    figure: "stepup",
    description:
      "Un piede sulla panca. Sali spingendo solo con la gamba sopra, senza darti la spinta con quella a terra. Scendi lento e controllato.",
    sets: 3,
    reps: 10,
    perSide: true,
    restSecs: 75,
  },
  {
    key: "legpress",
    name: "Leg press",
    group: "Gambe",
    figure: "legpress",
    description:
      "Piedi alla larghezza delle spalle sulla pedana. Scendi fino a circa 90° di ginocchio tenendo il bacino appoggiato allo schienale, poi spingi senza bloccare le ginocchia in alto.",
    sets: 4,
    reps: 8,
    restSecs: 120,
  },
  {
    key: "hipthrust",
    name: "Hip thrust",
    group: "Gambe",
    figure: "bridge",
    description:
      "Scapole su una panca, bilanciere sul bacino. Spingi i fianchi verso l'alto fino ad allineare spalle, bacino e ginocchia. Stringi i glutei un secondo in alto, poi scendi.",
    sets: 3,
    reps: 10,
    restSecs: 90,
  },
  {
    key: "bridge",
    name: "Ponte glutei",
    group: "Gambe",
    figure: "bridge",
    description:
      "Sdraiato, piedi a terra vicino ai glutei. Solleva il bacino stringendo i glutei, tieni un secondo e scendi senza appoggiarti del tutto.",
    sets: 3,
    reps: 15,
    loadNote: "corpo libero",
    restSecs: 45,
  },
  {
    key: "calf",
    name: "Calf raise",
    group: "Gambe",
    figure: "calf",
    description:
      "Avampiedi su un gradino. Sali sulle punte più in alto che puoi, ferma un secondo, poi scendi lento sotto il livello del gradino.",
    sets: 3,
    reps: 15,
    restSecs: 60,
  },
  {
    key: "wallsit",
    name: "Sedia al muro",
    group: "Gambe",
    figure: "squat",
    description: "Schiena al muro, cosce parallele al pavimento, ginocchia a 90°. Resta fermo respirando.",
    sets: 3,
    durationSecs: 45,
    loadNote: "corpo libero",
    restSecs: 60,
  },
  {
    key: "plank",
    name: "Plank",
    group: "Core",
    figure: "plank",
    description:
      "Gomiti sotto le spalle, corpo in linea dalla testa ai talloni. Addome e glutei contratti, non far cadere il bacino. Respira.",
    sets: 3,
    durationSecs: 45,
    loadNote: "corpo libero",
    restSecs: 45,
  },
  {
    key: "sideplank",
    name: "Plank laterale",
    group: "Core",
    figure: "sideplank",
    description:
      "Sul fianco, gomito sotto la spalla. Solleva il bacino fino ad avere il corpo in linea e tieni la posizione.",
    sets: 2,
    durationSecs: 30,
    perSide: true,
    loadNote: "corpo libero",
    restSecs: 30,
  },
  {
    key: "crunch",
    name: "Crunch",
    group: "Core",
    figure: "crunch",
    description:
      "Sdraiato, ginocchia piegate. Stacca le scapole da terra avvicinando le costole al bacino, senza tirare il collo. Scendi lento.",
    sets: 3,
    reps: 15,
    loadNote: "corpo libero",
    restSecs: 45,
  },
  {
    key: "superman",
    name: "Superman",
    group: "Core",
    figure: "superman",
    description:
      "A pancia in giù, braccia avanti. Solleva insieme braccia, petto e gambe, tieni due secondi e torna giù. Rinforza la bassa schiena.",
    sets: 3,
    reps: 12,
    loadNote: "corpo libero",
    restSecs: 45,
  },
  {
    key: "pushup",
    name: "Piegamenti",
    group: "Parte alta",
    figure: "pushup",
    description:
      "Mani poco più larghe delle spalle, corpo in linea. Scendi con il petto vicino a terra, gomiti a 45° dal busto, poi spingi.",
    sets: 3,
    reps: 12,
    loadNote: "corpo libero",
    restSecs: 60,
  },
  {
    key: "row",
    name: "Rematore con manubrio",
    group: "Parte alta",
    figure: "row",
    description:
      "Busto inclinato in avanti, schiena piatta, una mano in appoggio. Tira il manubrio verso l'anca stringendo la scapola, poi scendi controllando.",
    sets: 3,
    reps: 10,
    perSide: true,
    restSecs: 60,
  },
  {
    key: "press",
    name: "Lento avanti",
    group: "Parte alta",
    figure: "press",
    description:
      "In piedi, manubri o bilanciere all'altezza delle spalle. Spingi sopra la testa fino a braccia tese senza inarcare la schiena, poi scendi.",
    sets: 3,
    reps: 8,
    restSecs: 90,
  },
  {
    key: "pullup",
    name: "Trazioni alla sbarra",
    group: "Parte alta",
    figure: "pullup",
    description:
      "Presa poco più larga delle spalle. Parti a braccia tese, tira fino a portare il mento sopra la sbarra, scendi lento. Con l'elastico se servono aiuti.",
    sets: 3,
    reps: 6,
    loadNote: "corpo libero",
    restSecs: 120,
  },
  {
    key: "stretch_hip",
    name: "Allungamento flessori dell'anca",
    group: "Mobilità",
    figure: "stretch",
    description:
      "In affondo con il ginocchio dietro a terra. Spingi il bacino in avanti tenendo il busto dritto finché senti tirare davanti all'anca. Respira e rilassa.",
    sets: 2,
    durationSecs: 40,
    perSide: true,
    loadNote: "corpo libero",
    restSecs: 10,
  },
];

const BY_KEY = new Map(GYM_CATALOG.map((c) => [c.key, c]));

/** Link di ricerca video per un esercizio senza video proprio. */
export function videoSearchUrl(name: string): string {
  return `https://www.youtube.com/results?search_query=${encodeURIComponent(`${name} esecuzione corretta tecnica`)}`;
}

export function exerciseFromCatalog(key: string, overrides: Partial<GymExercise> = {}): GymExercise {
  const c = BY_KEY.get(key);
  if (!c) throw new Error(`Esercizio sconosciuto: ${key}`);
  return {
    id: crypto.randomUUID(),
    name: c.name,
    description: c.description,
    figure: c.figure,
    sets: c.sets,
    reps: c.reps,
    durationSecs: c.durationSecs,
    perSide: c.perSide,
    loadNote: c.loadNote,
    restSecs: c.restSecs,
    ...overrides,
  };
}

const FIGURE_HINTS: [RegExp, GymFigure][] = [
  [/plank lateral|side plank/, "sideplank"],
  [/plank|hollow|mountain/, "plank"],
  [/rumen|stacc|deadlift|good morning|swing/, "deadlift"],
  [/affond|lunge|bulgar|split/, "lunge"],
  [/step/, "stepup"],
  [/leg press|pressa/, "legpress"],
  [/hip thrust|ponte|bridge|glute/, "bridge"],
  [/calf|polpacc/, "calf"],
  [/squat|sedia|wall sit|accosciat/, "squat"],
  [/piegament|push.?up|flession|panca|bench|dip/, "pushup"],
  [/remator|row|pulley/, "row"],
  [/trazion|pull.?up|chin|lat machine/, "pullup"],
  [/lento|military|press|spall|alzate/, "press"],
  [/crunch|addom|sit.?up|russian|leg raise/, "crunch"],
  [/superman|lombar|iperestens|bird/, "superman"],
  [/stretch|allung|mobilit/, "stretch"],
];

/** Sceglie il disegnino più vicino dal nome dell'esercizio. */
export function guessFigure(name: string): GymFigure | undefined {
  const n = name.toLowerCase();
  return FIGURE_HINTS.find(([re]) => re.test(n))?.[1];
}

function preset(presetId: string, name: string, description: string, items: [string, Partial<GymExercise>?][]): GymWorkout {
  return {
    id: `gympreset-${presetId}`,
    presetId,
    source: "preset",
    name,
    description,
    exercises: items.map(([key, over], i) => exerciseFromCatalog(key, { ...over, id: `${presetId}-${i}` })),
    createdAt: "2026-01-01T00:00:00.000Z",
    updatedAt: "2026-01-01T00:00:00.000Z",
  };
}

/** Schede pronte, pensate per chi va in bici. */
export const GYM_PRESETS: GymWorkout[] = [
  preset("forza-gambe", "Forza gambe (bilanciere)", "Forza massima per la pedalata: pochi colpi, carico alto, recuperi lunghi. Inverno e preparazione.", [
    ["goblet", { sets: 2, reps: 10, restSecs: 60, name: "Goblet squat (riscaldamento)" }],
    ["squat"],
    ["rdl"],
    ["bulgarian"],
    ["calf"],
    ["plank"],
  ]),
  preset("casa-corpo-libero", "A casa, corpo libero", "Mezz'ora senza attrezzi: gambe, core e parte alta.", [
    ["squat_bw"],
    ["lunge", { loadNote: "corpo libero" }],
    ["bridge"],
    ["pushup"],
    ["plank"],
    ["sideplank"],
    ["superman"],
  ]),
  preset("core-15", "Core 15 minuti", "Stabilità del busto per stare meglio in sella: da fare anche dopo i rulli.", [
    ["plank"],
    ["sideplank"],
    ["crunch", { sets: 2 }],
    ["superman", { sets: 2 }],
    ["bridge", { sets: 2 }],
  ]),
  preset("mantenimento", "Mantenimento in stagione", "Seduta breve per non perdere forza durante la stagione, senza appesantire le gambe.", [
    ["squat", { sets: 2, reps: 5 }],
    ["rdl", { sets: 2, reps: 6 }],
    ["stepup", { sets: 2 }],
    ["row", { sets: 2 }],
    ["plank", { sets: 2 }],
    ["stretch_hip"],
  ]),
];
