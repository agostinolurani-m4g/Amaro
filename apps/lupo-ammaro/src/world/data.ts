import roadsUrl from "./data/roads.json?url";
import placesUrl from "./data/places.json?url";
import terrainUrl from "./data/terrain.bin?url";
import coverUrl from "./data/cover.bin?url";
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

let roadsPromise: Promise<RoadsFile> | null = null;

export function loadRoads(): Promise<RoadsFile> {
  roadsPromise ??= get(roadsUrl)
    .then((r) => r.json() as Promise<RoadsFile>)
    .catch((e) => {
      roadsPromise = null;
      throw e;
    });
  return roadsPromise;
}

export async function loadWorld(): Promise<WorldData> {
  const [roads, places, terrain, cover] = await Promise.all([
    loadRoads(),
    get(placesUrl).then((r) => r.json() as Promise<PlacesFile>),
    get(terrainUrl).then((r) => r.arrayBuffer()),
    get(coverUrl).then((r) => r.arrayBuffer()),
  ]);
  return { roads, places, terrain: new Uint16Array(terrain), cover: new Uint8Array(cover) };
}

export interface WorldRoute {
  id: string;
  /** Percorso in roads.json. */
  path: string;
  name: string;
  note: string;
  /** Parte a questa distanza dall'arrivo; assente = dall'inizio. */
  lastM?: number;
  finish: string;
}

export const WORLD_ROUTES: WorldRoute[] = [
  {
    id: "stelvio-bormio",
    path: "stelvio-bormio",
    name: "Stelvio da Bormio",
    note: "Dal centro di Bormio al passo: gallerie del Braulio, tornanti e l'ultimo tratto sopra i 2.700 metri.",
    finish: "Passo dello Stelvio",
  },
  {
    id: "stelvio-10",
    path: "stelvio-bormio",
    lastM: 10_000,
    name: "Stelvio, ultimi 10 km",
    note: "Dai tornanti del Braulio al passo, per chi ha un'ora.",
    finish: "Passo dello Stelvio",
  },
  {
    id: "stelvio-5",
    path: "stelvio-bormio",
    lastM: 5_000,
    name: "Stelvio, ultimi 5 km",
    note: "Solo il finale, il pezzo più duro sopra i 2.300 metri.",
    finish: "Passo dello Stelvio",
  },
];

export function pathFor(roads: RoadsFile, route: WorldRoute): { path: RoadPath; startM: number } {
  const path = new RoadPath(roads, roads.routes[route.path]);
  return { path, startM: route.lastM ? Math.max(0, path.length - route.lastM) : 0 };
}
