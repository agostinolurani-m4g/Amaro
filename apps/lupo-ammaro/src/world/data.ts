import { RoadPath } from "./roadGraph";
import type { RoadsFile } from "./ground";

export interface Place {
  type: "peak" | "town";
  name: string;
  x: number;
  z: number;
  ele: number | null;
}

export interface PlacesFile {
  places: Place[];
  lakes: { name: string; h: number; ring: number[] }[];
  buildings: number[];
}

export interface WorldData {
  roads: RoadsFile;
  places: PlacesFile;
  terrain: Uint16Array;
  cover: Uint8Array;
}

async function get(url: string): Promise<Response> {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`Mappa non trovata (${res.status})`);
  return res;
}

/** Una cartella per zona, generata da scripts/bake-world.mjs. */
const FILES = import.meta.glob<string>("./data/*/*.{bin,json}", { query: "?url", import: "default", eager: true });

function open(region: string, file: string): Promise<Response> {
  const url = FILES[`./data/${region}/${file}`];
  return url ? get(url) : Promise.reject(new Error(`Mappa non trovata: ${region}`));
}

/** Una zona si offre solo se la sua mappa è completa. */
export function hasMap(region: string): boolean {
  return ["roads.json", "places.json", "terrain.bin", "cover.bin"].every((f) => `./data/${region}/${f}` in FILES);
}

const roadsCache = new Map<string, Promise<RoadsFile>>();

export function loadRoads(region: string): Promise<RoadsFile> {
  let roads = roadsCache.get(region);
  if (!roads) {
    roads = open(region, "roads.json").then((r) => r.json() as Promise<RoadsFile>);
    roads.catch(() => roadsCache.delete(region));
    roadsCache.set(region, roads);
  }
  return roads;
}

export async function loadWorld(region: string): Promise<WorldData> {
  const [roads, places, terrain, cover] = await Promise.all([
    loadRoads(region),
    open(region, "places.json").then((r) => r.json() as Promise<PlacesFile>),
    open(region, "terrain.bin").then((r) => r.arrayBuffer()),
    open(region, "cover.bin").then((r) => r.arrayBuffer()),
  ]);
  return { roads, places, terrain: new Uint16Array(terrain), cover: new Uint8Array(cover) };
}

export interface WorldRoute {
  id: string;
  /** Cartella della mappa in data/. */
  region: string;
  /** Percorso in roads.json. */
  path: string;
  name: string;
  note: string;
  /** Parte a questa distanza dall'arrivo; assente = dall'inizio. */
  lastM?: number;
  finish: string;
}

export const VALTELLINA = "alta-valtellina";
const climb = (id: string, name: string, finish: string, note: string): WorldRoute => ({ id, region: id, path: id, name, finish, note });
const bormio = (id: string, name: string, finish: string, note: string, extra: Partial<WorldRoute> = {}): WorldRoute => ({
  id, region: VALTELLINA, path: id, name, finish, note, ...extra,
});

export const ROUTE_GROUPS: { title: string; routes: WorldRoute[] }[] = [
  {
    title: "Attorno a Bormio",
    routes: [
      bormio("stelvio-bormio", "Stelvio da Bormio", "Passo dello Stelvio", "Dal centro di Bormio al passo: gallerie del Braulio, tornanti e l'ultimo tratto sopra i 2.700 metri."),
      bormio("stelvio-10", "Stelvio, ultimi 10 km", "Passo dello Stelvio", "Dai tornanti del Braulio al passo, per chi ha un'ora.", { path: "stelvio-bormio", lastM: 10_000 }),
      bormio("stelvio-5", "Stelvio, ultimi 5 km", "Passo dello Stelvio", "Solo il finale, il pezzo più duro sopra i 2.300 metri.", { path: "stelvio-bormio", lastM: 5_000 }),
      bormio("gavia-bormio", "Gavia da Bormio", "Passo Gavia", "La lunga: Valfurva, Santa Caterina e poi su fino al passo."),
      bormio("cancano", "Laghi di Cancano", "Cancano", "I tornanti delle Torri di Fraele, tutti da guardare."),
      bormio("bormio-2000", "Bormio 2000", "Bormio 2000", "Nel bosco, senza mai respirare."),
      bormio("piana", "Piana di Valdidentro", "Isolaccia", "Corta e ondulata, per sciogliere le gambe."),
    ],
  },
  {
    title: "Salite Amaro",
    routes: [
      bormio("stelvio-prato", "Stelvio da Prato", "Passo dello Stelvio", "I 48 tornanti sotto l'Ortles."),
      climb("gavia", "Gavia da Ponte di Legno", "Passo Gavia", "Strada stretta, bosco, galleria e poi il passo."),
      climb("alpe-huez", "Alpe d'Huez", "Alpe d'Huez", "I 21 tornanti da Bourg-d'Oisans."),
      climb("finestre", "Colle delle Finestre", "Colle delle Finestre", "Da Susa: una raffica di tornanti nel bosco, poi i pascoli fino al colle."),
      climb("nivolet", "Colle del Nivolet", "Colle del Nivolet", "Da Ceresole ai laghi, nel Gran Paradiso."),
      climb("giau", "Passo Giau", "Passo Giau", "Da Selva di Cadore, dritti dentro le Dolomiti."),
      climb("lesima", "Monte Lesima", "Monte Lesima", "La vetta con il radar, sopra la val Trebbia."),
      climb("pentema", "Passo Pentema", "Passo Pentema", "Da Torriglia, Appennino ligure."),
      climb("kwaremont", "Oude Kwaremont", "Oude Kwaremont", "Il muro delle Fiandre, quello lungo."),
      climb("paterberg", "Paterberg", "Paterberg", "Pochi metri, ma in piedi."),
      climb("robecchino", "Robecchino", "Robecchino", "Il giro del club, quasi tutto in piano."),
      climb("zibidino", "Zibidino", "Zibidino", "Il giro del club, quasi tutto in piano."),
    ],
  },
];

export const WORLD_ROUTES: WorldRoute[] = ROUTE_GROUPS.flatMap((g) => g.routes);

export function pathFor(roads: RoadsFile, route: WorldRoute): { path: RoadPath; startM: number } {
  const path = new RoadPath(roads, roads.routes[route.path]);
  return { path, startM: route.lastM ? Math.max(0, path.length - route.lastM) : 0 };
}

/** Altezza del grafico in metri: un giro in pianura deve sembrare piatto, non una catena di monti. */
export function profileSpan(low: number, high: number, lengthM: number): number {
  return Math.max(high - low, Math.min(200, lengthM * 0.02), 1);
}
