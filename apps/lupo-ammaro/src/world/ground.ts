/**
 * Terreno e strade di Amaralta, senza Three.js: lo usano sia la scena sia il worker (e i controlli in Node).
 * Coordinate locali in metri: x verso est, y quota, z verso sud.
 */

export interface RawEdge {
  a: number;
  b: number;
  len: number;
  name: string;
  x: number[];
  z: number[];
  h: number[];
  tunnels: [number, number][];
  bridges: [number, number][];
  /** Tratti di sterrato e di pavé, come `tunnels`: indici dei punti inclusi. */
  gravel?: [number, number][];
  cobbles?: [number, number][];
}

export interface RoadsFile {
  cell: number;
  x0: number;
  z0: number;
  cols: number;
  rows: number;
  nodes: [number, number][];
  edges: RawEdge[];
  routes: Record<string, [number, number][]>;
}

export interface EdgePoints {
  x: Float32Array;
  z: Float32Array;
  h: Float32Array;
}

export const ROAD_HALF = 3.25;
export const COVER = { open: 0, forest: 1, glacier: 2, water: 3, urban: 4 } as const;
const ROAD_REACH = 48;
const INDEX_CELL = 48;
/** Il terreno sta appena sotto l'asfalto. */
const ROAD_SINK = 0.15;

export function undelta(values: number[], scale: number): Float32Array {
  const out = new Float32Array(values.length);
  let acc = 0;
  for (let i = 0; i < values.length; i += 1) {
    acc += values[i];
    out[i] = acc * scale;
  }
  return out;
}

export function decodeEdge(e: RawEdge): EdgePoints {
  return { x: undelta(e.x, 0.1), z: undelta(e.z, 0.1), h: undelta(e.h, 0.01) };
}

function hash(x: number, z: number): number {
  let h = Math.imul(x | 0, 374761393) + Math.imul(z | 0, 668265263);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}

/** Rumore a valori, 0–1. */
export function noise(x: number, z: number): number {
  const i = Math.floor(x);
  const j = Math.floor(z);
  const u = x - i;
  const v = z - j;
  const su = u * u * (3 - 2 * u);
  const sv = v * v * (3 - 2 * v);
  const a = hash(i, j) * (1 - su) + hash(i + 1, j) * su;
  const b = hash(i, j + 1) * (1 - su) + hash(i + 1, j + 1) * su;
  return a * (1 - sv) + b * sv;
}

const smooth = (t: number) => {
  const c = Math.min(1, Math.max(0, t));
  return c * c * (3 - 2 * c);
};

const lin = (hex: number): [number, number, number] =>
  [(hex >> 16) & 255, (hex >> 8) & 255, hex & 255].map((v) => Math.pow(v / 255, 2.2)) as [number, number, number];

const C = {
  meadow: lin(0x7f9a4a),
  pasture: lin(0xa39a57),
  tundra: lin(0x8a7f5e),
  forest: lin(0x3c5a38),
  larch: lin(0xa8823c),
  rock: lin(0x857d7a),
  scree: lin(0x9c938c),
  snow: lin(0xf3f1f6),
  ice: lin(0xcfe2ee),
  water: lin(0x3d7f8c),
  urban: lin(0x9a9276),
  verge: lin(0x8f8768),
};

const mix = (a: number[], b: number[], t: number): [number, number, number] => [
  a[0] + (b[0] - a[0]) * t,
  a[1] + (b[1] - a[1]) * t,
  a[2] + (b[2] - a[2]) * t,
];

export class Ground {
  readonly cell: number;
  readonly x0: number;
  readonly z0: number;
  readonly cols: number;
  readonly rows: number;
  readonly terrain: Uint16Array;
  readonly cover: Uint8Array;
  private readonly seg: Float32Array;
  private readonly index = new Map<number, number[]>();
  /** Risultato dell'ultima `nearestRoad`: evita un oggetto per ogni vertice. */
  roadD = Infinity;
  roadH = 0;
  private readonly nearH: number[] = [];

  constructor(file: RoadsFile, terrain: Uint16Array, cover: Uint8Array) {
    this.cell = file.cell;
    this.x0 = file.x0;
    this.z0 = file.z0;
    this.cols = file.cols;
    this.rows = file.rows;
    this.terrain = terrain;
    this.cover = cover;
    const seg: number[] = [];
    for (const raw of file.edges) {
      const e = decodeEdge(raw);
      for (let i = 1; i < e.x.length; i += 1) {
        const id = seg.length / 6;
        seg.push(e.x[i - 1], e.z[i - 1], e.h[i - 1], e.x[i], e.z[i], e.h[i]);
        const k = this.key((e.x[i - 1] + e.x[i]) / 2, (e.z[i - 1] + e.z[i]) / 2);
        const list = this.index.get(k);
        if (list) list.push(id);
        else this.index.set(k, [id]);
      }
    }
    this.seg = Float32Array.from(seg);
  }

  private key(x: number, z: number): number {
    return Math.floor((x - this.x0) / INDEX_CELL) * 4096 + Math.floor((z - this.z0) / INDEX_CELL);
  }

  /** Quota del terreno naturale. */
  raw(x: number, z: number): number {
    const fx = Math.min(this.cols - 1.001, Math.max(0, (x - this.x0) / this.cell));
    const fz = Math.min(this.rows - 1.001, Math.max(0, (z - this.z0) / this.cell));
    const c = Math.floor(fx);
    const r = Math.floor(fz);
    const u = fx - c;
    const v = fz - r;
    const k = r * this.cols + c;
    const t = this.terrain;
    return (
      ((t[k] * (1 - u) + t[k + 1] * u) * (1 - v) + (t[k + this.cols] * (1 - u) + t[k + this.cols + 1] * u) * v) / 10
    );
  }

  coverAt(x: number, z: number): number {
    const c = Math.round((x - this.x0) / this.cell);
    const r = Math.round((z - this.z0) / this.cell);
    if (c < 0 || r < 0 || c >= this.cols || r >= this.rows) return 0;
    return this.cover[r * this.cols + c];
  }

  nearestRoad(x: number, z: number, flat = 0): boolean {
    const nearH = this.nearH;
    nearH.length = 0;
    let best = ROAD_REACH * ROAD_REACH;
    let h = 0;
    for (let a = -1; a <= 1; a += 1) {
      for (let b = -1; b <= 1; b += 1) {
        const list = this.index.get(this.key(x + a * INDEX_CELL, z + b * INDEX_CELL));
        if (!list) continue;
        for (const id of list) {
          const o = id * 6;
          const s = this.seg;
          const dx = s[o + 3] - s[o];
          const dz = s[o + 4] - s[o + 1];
          const t = Math.min(1, Math.max(0, ((x - s[o]) * dx + (z - s[o + 1]) * dz) / (dx * dx + dz * dz || 1)));
          const ex = s[o] + dx * t - x;
          const ez = s[o + 1] + dz * t - z;
          const d = ex * ex + ez * ez;
          const hs = s[o + 2] + (s[o + 5] - s[o + 2]) * t;
          if (d <= flat * flat) nearH.push(hs);
          if (d < best) {
            best = d;
            h = hs;
          }
        }
      }
    }
    this.roadD = best < ROAD_REACH * ROAD_REACH ? Math.sqrt(best) : Infinity;
    // Due rami dello stesso tornante, uno sopra l'altro: il terreno segue quello basso e l'altro poggia sul muro.
    const nearest = h;
    for (const other of nearH) if (other < nearest - 1.2 && other < h) h = other;
    this.roadH = h;
    return this.roadD < Infinity;
  }

  /**
   * Quota con la strada scavata nella montagna. `flat` è la mezza larghezza spianata:
   * deve coprire l'asfalto più la diagonale di una maglia, altrimenti un triangolo lo buca.
   */
  height(x: number, z: number, flat: number, detail = 0): number {
    const natural = this.raw(x, z);
    const near = this.nearestRoad(x, z, flat);
    let h = natural;
    if (detail > 0) h += (noise(x / 14, z / 14) - 0.5) * 2.2 * detail + (noise(x / 5, z / 5) - 0.5) * 0.7 * detail;
    if (!near) return h;
    const base = this.roadH - ROAD_SINK;
    if (this.roadD <= flat) return base;
    const width = Math.min(ROAD_REACH - flat, Math.max(7, Math.abs(base - natural) * 1.3));
    return base + (h - base) * smooth((this.roadD - flat) / width);
  }

  /** Colore lineare del suolo. `slope` = dislivello su distanza. Va chiamata dopo `height`, di cui usa la strada più vicina. */
  color(x: number, z: number, h: number, slope: number, out: Float32Array, o: number): void {
    const n = noise(x / 90, z / 90);
    const f = noise(x / 11, z / 11);
    const cover = this.coverAt(x, z);
    const line = h + (n - 0.5) * 260;
    let c = mix(C.meadow, C.pasture, smooth((line - 1450) / 600));
    c = mix(c, C.tundra, smooth((line - 2150) / 350));
    if (cover === COVER.forest) c = mix(C.forest, C.larch, smooth((line - 1650) / 450) * 0.75);
    if (cover === COVER.urban) c = mix(c, C.urban, 0.5);
    const rocky = Math.max(smooth((slope - 0.75) / 0.45), smooth((line - 2550) / 350) * 0.85);
    c = mix(c, f > 0.5 ? C.rock : C.scree, cover === COVER.forest ? rocky * 0.5 : rocky);
    const snow = smooth((line - 2780) / 260) * (1 - smooth((slope - 1.0) / 0.6));
    c = mix(c, C.snow, snow);
    if (cover === COVER.glacier) c = mix(C.ice, C.snow, n);
    if (cover === COVER.water) c = C.water;
    if (this.roadD < 7) c = mix(C.verge, c, smooth((this.roadD - 4) / 3));
    const shade = 0.9 + f * 0.2;
    out[o] = c[0] * shade;
    out[o + 1] = c[1] * shade;
    out[o + 2] = c[2] * shade;
  }
}

export interface Patch {
  cx: number;
  cz: number;
  half: number;
  position: Float32Array;
  color: Float32Array;
}

/** Mezza larghezza spianata per una maglia di passo dato. */
export const flatFor = (step: number) => ROAD_HALF + step * Math.SQRT2 + 0.2;

/** Zona fitta attorno al ciclista. Il centro va su un nodo della griglia, così i bordi combaciano con il terreno lontano. */
export function buildPatch(g: Ground, cx: number, cz: number, half: number, step: number): Patch {
  const n = Math.round((half * 2) / step) + 1;
  const position = new Float32Array(n * n * 3);
  const color = new Float32Array(n * n * 3);
  const flat = flatFor(step);
  const roadD = new Float32Array(n * n);
  for (let r = 0; r < n; r += 1) {
    for (let c = 0; c < n; c += 1) {
      const k = r * n + c;
      const x = cx - half + c * step;
      const z = cz - half + r * step;
      const edge = Math.min(c, r, n - 1 - c, n - 1 - r) * step;
      position[k * 3] = x;
      position[k * 3 + 1] = g.height(x, z, flat, Math.min(1, edge / 40));
      position[k * 3 + 2] = z;
      roadD[k] = g.roadD;
    }
  }
  for (let r = 0; r < n; r += 1) {
    for (let c = 0; c < n; c += 1) {
      const k = r * n + c;
      const right = c < n - 1 ? k + 1 : k - 1;
      const down = r < n - 1 ? k + n : k - n;
      const y = position[k * 3 + 1];
      const slope = Math.hypot(position[right * 3 + 1] - y, position[down * 3 + 1] - y) / step;
      g.roadD = roadD[k];
      g.color(position[k * 3], position[k * 3 + 2], y, slope, color, k * 3);
    }
  }
  return { cx, cz, half, position, color };
}

/** Alberi attorno al centro: per ogni albero x, y, z, altezza, rotazione. Sempre gli stessi nello stesso punto. */
export function buildTrees(g: Ground, cx: number, cz: number, radius: number, spacing: number): { spruce: Float32Array; larch: Float32Array } {
  const spruce: number[] = [];
  const larch: number[] = [];
  const i0 = Math.floor((cx - radius) / spacing);
  const i1 = Math.ceil((cx + radius) / spacing);
  const j0 = Math.floor((cz - radius) / spacing);
  const j1 = Math.ceil((cz + radius) / spacing);
  for (let i = i0; i <= i1; i += 1) {
    for (let j = j0; j <= j1; j += 1) {
      const r1 = hash(i, j);
      const r2 = hash(i + 7919, j - 104729);
      const r3 = hash(i - 1299709, j + 15485863);
      const x = (i + r1 * 0.9) * spacing;
      const z = (j + r2 * 0.9) * spacing;
      const cover = g.coverAt(x, z);
      if (cover === COVER.water || cover === COVER.glacier) continue;
      const wild = cover === COVER.forest ? 0.92 : 0.035;
      if (r3 > wild) continue;
      const natural = g.raw(x, z);
      if (natural > 2280) continue;
      const y = g.height(x, z, flatFor(3));
      if (g.roadD < 8.5) continue;
      const tall = (cover === COVER.forest ? 9 : 7) + r1 * 8 - Math.max(0, natural - 1900) * 0.012;
      const isLarch = r2 < 0.12 + smooth((natural - 1450) / 550) * 0.7;
      (isLarch ? larch : spruce).push(x, y - 0.4, z, Math.max(3, tall), r3 * 40);
    }
  }
  return { spruce: Float32Array.from(spruce), larch: Float32Array.from(larch) };
}
