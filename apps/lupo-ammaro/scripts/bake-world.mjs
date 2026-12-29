/**
 * Prepara la mappa di Amaralta (Alta Valtellina) in src/world/data/.
 * Scarica una volta sola in .world-cache/ e poi lavora sempre da lì:
 *   node scripts/bake-world.mjs
 * Quote: Terrain Tiles (Mapzen/AWS). Strade, boschi, edifici, luoghi: OpenStreetMap (ODbL).
 */
import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const CACHE = path.join(ROOT, ".world-cache");
const OUT = path.join(ROOT, "src/world/data");

const BBOX = { south: 46.33, west: 10.2, north: 46.64, east: 10.62 };
const LON0 = (BBOX.west + BBOX.east) / 2;
const LAT0 = (BBOX.south + BBOX.north) / 2;
const M_PER_DEG = (Math.PI / 180) * 6371000;
const KX = M_PER_DEG * Math.cos((LAT0 * Math.PI) / 180);
const CELL = 30;
const STEP = 5;
const ZOOM = 13;
const MAX_GRADE = 0.15;

/** x verso est, z verso sud (come Three.js con il nord a -z). */
const toLocal = (lon, lat) => [(lon - LON0) * KX, -(lat - LAT0) * M_PER_DEG];
const toLonLat = (x, z) => [x / KX + LON0, -z / M_PER_DEG + LAT0];

const BORMIO = [10.3705, 46.4677];
const ROUTES = [
  { id: "stelvio-bormio", via: [BORMIO, [10.45308, 46.52863]] },
  { id: "gavia-bormio", via: [BORMIO, [10.48733, 46.34348]] },
  { id: "stelvio-prato", via: [[10.5912, 46.6194], [10.45308, 46.52863]] },
  { id: "cancano", via: [BORMIO, [10.3098, 46.5023], [10.3192, 46.5163]] },
  { id: "bormio-2000", via: [BORMIO, [10.3885, 46.4443]] },
  { id: "piana", via: [BORMIO, [10.3529, 46.4849], [10.2951, 46.4891]] },
];

const B = `${BBOX.south},${BBOX.west},${BBOX.north},${BBOX.east}`;
const QUERIES = {
  roads: `[out:json][timeout:120];(way(${B})[highway~"^(primary|secondary|tertiary|unclassified|residential|living_street|primary_link|secondary_link)$"];way(${B})[highway~"^(service|track)$"][surface~"^(asphalt|paved|concrete|compacted|fine_gravel|gravel)$"];);out body geom;`,
  cover: `[out:json][timeout:200];(way(${B})[natural~"^(wood|glacier|water)$"];way(${B})[landuse~"^(forest|residential|reservoir)$"];relation(${B})[natural~"^(wood|glacier|water)$"];relation(${B})[landuse~"^(forest|reservoir)$"];);out geom;`,
  places: `[out:json][timeout:100];(node(${B})[place~"^(town|village|hamlet)$"];node(${B})[mountain_pass=yes];node(${B})[natural=saddle][name];node(${B})[natural=peak][name][ele];nwr(${B})[man_made=tower][name];nwr(${B})[historic][name~"Torr|Fraele"];nwr(${B})[tourism=alpine_hut][name];nwr(${B})[name~"Bormio 2000|Torri di Fraele|Cancano"];);out center tags;`,
  buildings: `[out:json][timeout:200];way(${B})[building];out geom tags;`,
};

async function osm(name) {
  const file = path.join(CACHE, `${name}.json`);
  if (!fs.existsSync(file)) {
    console.log(`Scarico ${name}...`);
    const url = `https://overpass-api.de/api/interpreter?data=${encodeURIComponent(QUERIES[name])}`;
    const res = await fetch(url, { headers: { "User-Agent": "world-bake/1.0" } });
    if (!res.ok) throw new Error(`Overpass ${res.status}`);
    fs.writeFileSync(file, await res.text());
  }
  return JSON.parse(fs.readFileSync(file, "utf8")).elements;
}

/* ---------- quote ---------- */

/** Decodifica minima di un PNG 8 bit RGB/RGBA non interlacciato. */
function decodePng(buf) {
  let pos = 8;
  let w = 0, h = 0, channels = 0;
  const idat = [];
  while (pos < buf.length) {
    const len = buf.readUInt32BE(pos);
    const type = buf.toString("ascii", pos + 4, pos + 8);
    const data = buf.subarray(pos + 8, pos + 8 + len);
    if (type === "IHDR") {
      w = data.readUInt32BE(0);
      h = data.readUInt32BE(4);
      if (data[8] !== 8 || ![2, 6].includes(data[9]) || data[12] !== 0) throw new Error("PNG non gestito");
      channels = data[9] === 6 ? 4 : 3;
    } else if (type === "IDAT") idat.push(data);
    pos += 12 + len;
  }
  const raw = zlib.inflateSync(Buffer.concat(idat));
  const stride = w * channels;
  const out = Buffer.alloc(stride * h);
  for (let y = 0; y < h; y += 1) {
    const filter = raw[y * (stride + 1)];
    for (let i = 0; i < stride; i += 1) {
      const v = raw[y * (stride + 1) + 1 + i];
      const a = i >= channels ? out[y * stride + i - channels] : 0;
      const b = y > 0 ? out[(y - 1) * stride + i] : 0;
      const c = i >= channels && y > 0 ? out[(y - 1) * stride + i - channels] : 0;
      let p = 0;
      if (filter === 1) p = a;
      else if (filter === 2) p = b;
      else if (filter === 3) p = (a + b) >> 1;
      else if (filter === 4) {
        const q = a + b - c;
        const pa = Math.abs(q - a), pb = Math.abs(q - b), pc = Math.abs(q - c);
        p = pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
      }
      out[y * stride + i] = (v + p) & 255;
    }
  }
  return { w, h, channels, data: out };
}

const N = 2 ** ZOOM;
const pxX = (lon) => ((lon + 180) / 360) * N * 256;
const pxY = (lat) => {
  const r = (lat * Math.PI) / 180;
  return ((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * N * 256;
};

async function loadDem() {
  const dir = path.join(CACHE, `terrarium-${ZOOM}`);
  fs.mkdirSync(dir, { recursive: true });
  const x0 = Math.floor((pxX(BBOX.west) - 20) / 256), x1 = Math.floor((pxX(BBOX.east) + 20) / 256);
  const y0 = Math.floor((pxY(BBOX.north) - 20) / 256), y1 = Math.floor((pxY(BBOX.south) + 20) / 256);
  const w = (x1 - x0 + 1) * 256, h = (y1 - y0 + 1) * 256;
  const elev = new Float32Array(w * h);
  const jobs = [];
  for (let ty = y0; ty <= y1; ty += 1) for (let tx = x0; tx <= x1; tx += 1) jobs.push([tx, ty]);
  console.log(`Quote: ${jobs.length} riquadri`);
  await Promise.all(
    Array.from({ length: 8 }, async () => {
      for (let job = jobs.pop(); job; job = jobs.pop()) {
        const [tx, ty] = job;
        const file = path.join(dir, `${tx}-${ty}.png`);
        if (!fs.existsSync(file)) {
          const res = await fetch(`https://s3.amazonaws.com/elevation-tiles-prod/terrarium/${ZOOM}/${tx}/${ty}.png`);
          if (!res.ok) throw new Error(`Terrain ${res.status}`);
          fs.writeFileSync(file, Buffer.from(await res.arrayBuffer()));
        }
        const png = decodePng(fs.readFileSync(file));
        for (let j = 0; j < 256; j += 1)
          for (let i = 0; i < 256; i += 1) {
            const k = (j * 256 + i) * png.channels;
            elev[((ty - y0) * 256 + j) * w + (tx - x0) * 256 + i] =
              png.data[k] * 256 + png.data[k + 1] + png.data[k + 2] / 256 - 32768;
          }
      }
    }),
  );
  return (x, z) => {
    const [lon, lat] = toLonLat(x, z);
    const fx = pxX(lon) - x0 * 256 - 0.5, fy = pxY(lat) - y0 * 256 - 0.5;
    const i = Math.floor(fx), j = Math.floor(fy), u = fx - i, v = fy - j;
    const at = (a, b) => elev[b * w + a];
    return (at(i, j) * (1 - u) + at(i + 1, j) * u) * (1 - v) + (at(i, j + 1) * (1 - u) + at(i + 1, j + 1) * u) * v;
  };
}

/* ---------- strade ---------- */

function buildOsmGraph(ways) {
  const nodes = new Map();
  for (const way of ways) {
    const factor = /primary|secondary/.test(way.tags.highway) ? 1 : way.tags.highway === "tertiary" ? 1.15 : way.tags.highway === "unclassified" ? 1.3 : 2;
    const kind = way.tags.tunnel || way.tags.covered ? "t" : way.tags.bridge ? "b" : "";
    way.nodes.forEach((id, i) => {
      const g = way.geometry[i];
      if (!nodes.has(id)) nodes.set(id, { p: toLocal(g.lon, g.lat), links: [] });
      if (i === 0) return;
      const prev = way.nodes[i - 1];
      const a = nodes.get(prev), b = nodes.get(id);
      const d = Math.hypot(a.p[0] - b.p[0], a.p[1] - b.p[1]);
      const info = { d, cost: d * factor, kind, name: way.tags.name ?? way.tags.ref ?? "" };
      a.links.push({ to: id, ...info });
      b.links.push({ to: prev, ...info });
    });
  }
  return nodes;
}

function nearest(nodes, lonlat, reachable) {
  const [x, z] = toLocal(...lonlat);
  let best, bd = Infinity;
  for (const [id, n] of nodes) {
    if (reachable && !reachable.has(id)) continue;
    const d = Math.hypot(n.p[0] - x, n.p[1] - z);
    if (d < bd) [best, bd] = [id, d];
  }
  if (bd > 400) console.warn(`  punto ${lonlat} lontano ${Math.round(bd)} m dalla strada`);
  return best;
}

function dijkstra(nodes, from) {
  const dist = new Map([[from, 0]]), prev = new Map(), done = new Set();
  const heap = [[0, from]];
  const push = (item) => {
    let i = heap.push(item) - 1;
    while (i > 0) {
      const p = (i - 1) >> 1;
      if (heap[p][0] <= heap[i][0]) break;
      [heap[p], heap[i]] = [heap[i], heap[p]];
      i = p;
    }
  };
  const pop = () => {
    const top = heap[0], last = heap.pop();
    if (heap.length) {
      heap[0] = last;
      for (let i = 0; ; ) {
        let c = 2 * i + 1;
        if (c >= heap.length) break;
        if (c + 1 < heap.length && heap[c + 1][0] < heap[c][0]) c += 1;
        if (heap[i][0] <= heap[c][0]) break;
        [heap[c], heap[i]] = [heap[i], heap[c]];
        i = c;
      }
    }
    return top;
  };
  while (heap.length) {
    const [d, id] = pop();
    if (done.has(id)) continue;
    done.add(id);
    for (const l of nodes.get(id).links) {
      const nd = d + l.cost;
      if (nd < (dist.get(l.to) ?? Infinity)) {
        dist.set(l.to, nd);
        prev.set(l.to, id);
        push([nd, l.to]);
      }
    }
  }
  return { dist, prev };
}

/** Sequenza di nodi OSM che tocca tutti i punti di passaggio. */
function route(nodes, via) {
  let from = nearest(nodes, via[0]);
  const out = [from];
  for (const target of via.slice(1)) {
    const { dist, prev } = dijkstra(nodes, from);
    const to = nearest(nodes, target, dist);
    const leg = [];
    for (let id = to; id !== from; id = prev.get(id)) leg.push(id);
    out.push(...leg.reverse());
    from = to;
  }
  return out;
}

/** Unisce i percorsi in un grafo: un tratto per ogni pezzo di strada tra due bivi. */
function contract(nodes, paths) {
  const adj = new Map();
  const link = (a, b) => (adj.get(a) ?? adj.set(a, new Set()).get(a)).add(b);
  const ends = new Set();
  for (const p of paths) {
    ends.add(p[0]).add(p[p.length - 1]);
    for (let i = 1; i < p.length; i += 1) {
      link(p[i - 1], p[i]);
      link(p[i], p[i - 1]);
      if (p[i + 1] === p[i - 1]) ends.add(p[i]);
    }
  }
  for (const [id, set] of adj) if (set.size !== 2) ends.add(id);
  const edges = [], byKey = new Map();
  const routes = paths.map((p) => {
    const legs = [];
    let start = 0;
    for (let i = 1; i < p.length; i += 1) {
      if (!ends.has(p[i])) continue;
      const chain = p.slice(start, i + 1);
      const key = chain.join(), rev = [...chain].reverse().join();
      if (byKey.has(key)) legs.push([byKey.get(key), 0]);
      else if (byKey.has(rev)) legs.push([byKey.get(rev), 1]);
      else {
        byKey.set(key, edges.length);
        legs.push([edges.length, 0]);
        edges.push(chain);
      }
      start = i;
    }
    return legs;
  });
  return { edges, routes, junctions: [...ends] };
}

/** Punti ogni ~5 m, con gli spigoli appena arrotondati. */
function resample(nodes, chain) {
  const src = [], kinds = [], names = [];
  let total = 0;
  chain.forEach((id, i) => {
    if (i > 0) {
      const l = nodes.get(chain[i - 1]).links.find((k) => k.to === id);
      total += l.d;
      kinds.push(l.kind);
      names.push(l.name);
    }
    src.push([...nodes.get(id).p, total]);
  });
  const n = Math.max(2, Math.round(total / STEP));
  const pts = [], kind = [], name = [];
  let k = 0;
  for (let i = 0; i <= n; i += 1) {
    const d = (total * i) / n;
    while (k < src.length - 2 && src[k + 1][2] < d) k += 1;
    const t = Math.min(1, Math.max(0, (d - src[k][2]) / Math.max(1e-6, src[k + 1][2] - src[k][2])));
    pts.push([src[k][0] + (src[k + 1][0] - src[k][0]) * t, src[k][1] + (src[k + 1][1] - src[k][1]) * t]);
    kind.push(kinds[k]);
    name.push(names[k]);
  }
  for (let pass = 0; pass < 3; pass += 1) {
    const old = pts.map((p) => [...p]);
    for (let i = 1; i < pts.length - 1; i += 1)
      for (const c of [0, 1]) pts[i][c] = (old[i - 1][c] + 2 * old[i][c] + old[i + 1][c]) / 4;
  }
  return { pts, kind, name };
}

/**
 * Quota della strada: curva più liscia possibile che segue il terreno (Whittaker, estremi fissi).
 * In galleria il terreno sopra non conta; i punti molto lontani dalla curva pesano sempre meno.
 */
function roadHeights(raw, kind, lambda = 60000) {
  const n = raw.length;
  const base = kind.map((k) => (k === "t" ? 0 : k === "b" ? 0.05 : 1));
  // vicino agli imbocchi la griglia delle quote vede ancora la montagna
  const w0 = base.map((v, i) => {
    for (let j = Math.max(0, i - 4); j <= Math.min(n - 1, i + 4); j += 1) if (base[j] === 0) return 0;
    return v;
  });
  w0[0] = w0[n - 1] = 1e7;
  let w = [...w0], h = [...raw];
  for (let iter = 0; iter < 8; iter += 1) {
    // (W + λ D'D) h = W raw, matrice a 5 diagonali, fattorizzazione LDL'
    const a = new Float64Array(n), b = new Float64Array(n), c = new Float64Array(n), y = new Float64Array(n);
    for (let i = 0; i < n; i += 1) {
      a[i] = w[i] + 1e-6;
      y[i] = (w[i] + 1e-6) * raw[i];
    }
    for (let i = 0; i + 2 < n; i += 1) {
      a[i] += lambda; a[i + 1] += 4 * lambda; a[i + 2] += lambda;
      b[i] -= 2 * lambda; b[i + 1] -= 2 * lambda;
      c[i] += lambda;
    }
    const d = new Float64Array(n), l1 = new Float64Array(n), l2 = new Float64Array(n);
    for (let i = 0; i < n; i += 1) {
      d[i] = a[i] - (i > 0 ? l1[i - 1] ** 2 * d[i - 1] : 0) - (i > 1 ? l2[i - 2] ** 2 * d[i - 2] : 0);
      l1[i] = (b[i] - (i > 0 ? l1[i - 1] * l2[i - 1] * d[i - 1] : 0)) / d[i];
      l2[i] = c[i] / d[i];
    }
    for (let i = 0; i < n; i += 1) y[i] -= (i > 0 ? l1[i - 1] * y[i - 1] : 0) + (i > 1 ? l2[i - 2] * y[i - 2] : 0);
    for (let i = n - 1; i >= 0; i -= 1)
      y[i] = y[i] / d[i] - (i + 1 < n ? l1[i] * y[i + 1] : 0) - (i + 2 < n ? l2[i] * y[i + 2] : 0);
    h = Array.from(y);
    w = w0.map((v, i) => (v >= 1e6 ? v : v / (1 + ((raw[i] - h[i]) / 5) ** 2)));
  }
  const max = MAX_GRADE * STEP;
  for (let pass = 0; pass < 4000; pass += 1) {
    let worst = 0;
    for (let i = 1; i < n; i += 1) {
      const over = Math.abs(h[i] - h[i - 1]) - max;
      if (over <= 1e-3) continue;
      worst = Math.max(worst, over);
      const s = Math.sign(h[i] - h[i - 1]) * over;
      if (i === 1) h[i] -= s;
      else if (i === n - 1) h[i - 1] += s;
      else { h[i - 1] += s / 2; h[i] -= s / 2; }
    }
    if (worst < 0.01) break;
  }
  return h;
}

/* ---------- copertura del suolo, edifici, luoghi ---------- */

const COVER = { forest: 1, glacier: 2, water: 3, urban: 4 };
const coverOf = (t) =>
  t.natural === "glacier" ? COVER.glacier
  : t.natural === "water" || t.landuse === "reservoir" ? COVER.water
  : t.landuse === "residential" ? COVER.urban : COVER.forest;

function rasterCover(elements, grid) {
  const cover = new Uint8Array(grid.cols * grid.rows);
  const sorted = [...elements].sort((a, b) => {
    const rank = [0, 1, 2, 4, 3];
    return rank[coverOf(a.tags)] - rank[coverOf(b.tags)];
  });
  for (const e of sorted) {
    const lines = e.type === "way" ? [e.geometry] : (e.members ?? []).filter((m) => m.type === "way").map((m) => m.geometry);
    const segs = [];
    let zmin = Infinity, zmax = -Infinity;
    for (const line of lines) {
      if (!line) continue;
      const p = line.filter(Boolean).map((g) => toLocal(g.lon, g.lat));
      for (let i = 1; i < p.length; i += 1) {
        segs.push([p[i - 1], p[i]]);
        zmin = Math.min(zmin, p[i - 1][1], p[i][1]);
        zmax = Math.max(zmax, p[i - 1][1], p[i][1]);
      }
    }
    const value = coverOf(e.tags);
    const r0 = Math.max(0, Math.ceil((zmin - grid.z0) / CELL)), r1 = Math.min(grid.rows - 1, Math.floor((zmax - grid.z0) / CELL));
    for (let r = r0; r <= r1; r += 1) {
      const z = grid.z0 + r * CELL + 0.013;
      const xs = [];
      for (const [a, b] of segs)
        if (a[1] > z !== b[1] > z) xs.push(a[0] + ((z - a[1]) / (b[1] - a[1])) * (b[0] - a[0]));
      xs.sort((a, b) => a - b);
      for (let i = 0; i + 1 < xs.length; i += 2) {
        const c0 = Math.max(0, Math.ceil((xs[i] - grid.x0) / CELL)), c1 = Math.min(grid.cols - 1, Math.floor((xs[i + 1] - grid.x0) / CELL));
        for (let c = c0; c <= c1; c += 1) cover[r * grid.cols + c] = value;
      }
    }
  }
  return cover;
}

function lakes(elements, dem) {
  const out = [];
  for (const e of elements) {
    if (coverOf(e.tags) !== COVER.water || e.type !== "way" || !e.geometry) continue;
    const p = e.geometry.filter(Boolean).map((g) => toLocal(g.lon, g.lat));
    let area = 0;
    for (let i = 0; i < p.length; i += 1) {
      const q = p[(i + 1) % p.length];
      area += p[i][0] * q[1] - q[0] * p[i][1];
    }
    if (Math.abs(area) / 2 < 4000) continue;
    const hs = p.map((q) => dem(...q)).sort((a, b) => a - b);
    out.push({ name: e.tags.name ?? "", h: Math.round(hs[Math.floor(hs.length * 0.2)] * 10) / 10, ring: p.map((q) => q.map(Math.round)).flat() });
  }
  return out;
}

function roadIndex(edges, size = 100) {
  const cells = new Map();
  edges.forEach((e, ei) =>
    e.pts.forEach(([x, z], i) => {
      const k = `${Math.floor(x / size)},${Math.floor(z / size)}`;
      (cells.get(k) ?? cells.set(k, []).get(k)).push([ei, i]);
    }),
  );
  return (x, z) => {
    let best = Infinity;
    const cx = Math.floor(x / size), cz = Math.floor(z / size);
    for (let a = -1; a <= 1; a += 1)
      for (let b = -1; b <= 1; b += 1)
        for (const [ei, i] of cells.get(`${cx + a},${cz + b}`) ?? []) {
          const p = edges[ei].pts[i];
          best = Math.min(best, Math.hypot(p[0] - x, p[1] - z));
        }
    return best;
  };
}

/** Edifici veri vicino alle strade, ridotti a scatole: x, z, larghezza, profondità, angolo (centesimi di rad), altezza (dm). */
function boxes(elements, distance) {
  const out = [];
  for (const e of elements) {
    if (!e.geometry || e.geometry.length < 4) continue;
    const p = e.geometry.map((g) => toLocal(g.lon, g.lat));
    let ang = 0, longest = 0;
    for (let i = 1; i < p.length; i += 1) {
      const dx = p[i][0] - p[i - 1][0], dz = p[i][1] - p[i - 1][1], l = Math.hypot(dx, dz);
      if (l > longest) [longest, ang] = [l, Math.atan2(dz, dx)];
    }
    const c = Math.cos(ang), s = Math.sin(ang);
    const u = p.map((q) => q[0] * c + q[1] * s), v = p.map((q) => -q[0] * s + q[1] * c);
    const u0 = Math.min(...u), u1 = Math.max(...u), v0 = Math.min(...v), v1 = Math.max(...v);
    const w = u1 - u0, d = v1 - v0;
    if (w * d < 25) continue;
    const mu = (u0 + u1) / 2, mv = (v0 + v1) / 2;
    const x = mu * c - mv * s, z = mu * s + mv * c;
    const near = distance(x, z);
    if (near > 95 || near < Math.min(w, d) / 2 + 3.5) continue;
    const levels = Number(e.tags["building:levels"]) || (w * d > 90 ? 3 : 2);
    out.push(Math.round(x * 10), Math.round(z * 10), Math.round(w * 10), Math.round(d * 10), Math.round(ang * 100), Math.round(Math.min(levels, 7) * 28 + 6));
  }
  return out;
}

const MAIN_PEAKS = /Ortles$|Gran Zebrù|^Monte Cevedale|^Monte Zebrù$|Cima de' Piazzi|Punta San Matteo|Pizzo Tresero|^Monte Cristallo|^Monte Confinale|Cima di Solda|Monte Pasquale/;
const PLACES = /^(Bormio|Premadio|Isolaccia|Pedenosso|Cepina|Piatta|Prato|Santa Caterina|Prad am|Stilfs|Trafoi|Gomagoi|Molina|Valdidentro)/;

function places(elements) {
  const out = [], seen = new Set();
  for (const e of elements) {
    const t = e.tags, c = e.center ?? e;
    if (!t.name || !c.lon) continue;
    const type = t.natural === "peak" ? "peak" : t.place && t.place !== "hamlet" ? "town" : null;
    if (!type || seen.has(t.name)) continue;
    if (type === "peak" ? !MAIN_PEAKS.test(t.name) : !PLACES.test(t.name)) continue;
    seen.add(t.name);
    const [x, z] = toLocal(c.lon, c.lat);
    out.push({ type, name: t.name.split(" - ").pop(), x: Math.round(x), z: Math.round(z), ele: Number(t.ele) || null });
  }
  return out;
}

/* ---------- main ---------- */

async function main() {
  fs.mkdirSync(CACHE, { recursive: true });
  fs.mkdirSync(OUT, { recursive: true });
  const dem = await loadDem();
  const nodes = buildOsmGraph(await osm("roads"));
  const paths = ROUTES.map((r) => route(nodes, r.via));
  const graph = contract(nodes, paths);

  const nodeH = (id) => {
    const [x, z] = nodes.get(id).p;
    let s = 0;
    for (let a = -1; a <= 1; a += 1) for (let b = -1; b <= 1; b += 1) s += dem(x + a * 15, z + b * 15);
    return s / 9;
  };
  const edges = graph.edges.map((chain) => {
    const { pts, kind, name } = resample(nodes, chain);
    const raw = pts.map((p) => dem(...p));
    raw[0] = nodeH(chain[0]);
    raw[raw.length - 1] = nodeH(chain[chain.length - 1]);
    const h = roadHeights(raw, kind);
    let len = 0;
    for (let i = 1; i < pts.length; i += 1) len += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
    return { pts, kind, h, len, name, a: graph.junctions.indexOf(chain[0]), b: graph.junctions.indexOf(chain[chain.length - 1]) };
  });

  const [xw, zn] = toLocal(BBOX.west, BBOX.north), [xe, zs] = toLocal(BBOX.east, BBOX.south);
  const grid = { x0: Math.ceil(xw), z0: Math.ceil(zn), cols: Math.floor((xe - xw) / CELL), rows: Math.floor((zs - zn) / CELL) };
  const terrain = new Uint16Array(grid.cols * grid.rows);
  for (let r = 0; r < grid.rows; r += 1)
    for (let c = 0; c < grid.cols; c += 1) terrain[r * grid.cols + c] = Math.round(dem(grid.x0 + c * CELL, grid.z0 + r * CELL) * 10);
  fs.writeFileSync(path.join(OUT, "terrain.bin"), Buffer.from(terrain.buffer));

  const coverEls = await osm("cover");
  fs.writeFileSync(path.join(OUT, "cover.bin"), Buffer.from(rasterCover(coverEls, grid).buffer));

  const delta = (arr) => arr.map((v, i) => (i ? v - arr[i - 1] : v));
  const ranges = (kind, code) => {
    const out = [];
    kind.forEach((k, i) => {
      if (k !== code) return;
      if (out.length && out[out.length - 1][1] === i - 1) out[out.length - 1][1] = i;
      else out.push([i, i]);
    });
    return out;
  };
  fs.writeFileSync(
    path.join(OUT, "roads.json"),
    JSON.stringify({
      cell: CELL, ...grid,
      nodes: graph.junctions.map((id) => nodes.get(id).p.map((v) => Math.round(v * 10) / 10)),
      edges: edges.map((e) => ({
        a: e.a, b: e.b, len: Math.round(e.len * 10) / 10,
        name: Object.entries(e.name.reduce((m, n) => ((m[n] = (m[n] ?? 0) + 1), m), {})).sort((p, q) => q[1] - p[1])[0][0],
        // decimetri per la posizione, centimetri per la quota; ogni valore è la differenza dal precedente
        x: delta(e.pts.map((p) => Math.round(p[0] * 10))),
        z: delta(e.pts.map((p) => Math.round(p[1] * 10))),
        h: delta(e.h.map((v) => Math.round(v * 100))),
        tunnels: ranges(e.kind, "t"), bridges: ranges(e.kind, "b"),
      })),
      routes: Object.fromEntries(ROUTES.map((r, i) => [r.id, graph.routes[i]])),
    }),
  );
  const box = boxes(await osm("buildings"), roadIndex(edges));
  fs.writeFileSync(
    path.join(OUT, "places.json"),
    JSON.stringify({ places: places(await osm("places")), lakes: lakes(coverEls, dem), buildings: box }),
  );

  console.log(`${edges.length} tratti, ${graph.junctions.length} nodi, griglia ${grid.cols}x${grid.rows}, ${box.length / 6} edifici`);
  ROUTES.forEach((r, i) => {
    const h = graph.routes[i].flatMap(([e, rev]) => (rev ? [...edges[e].h].reverse() : edges[e].h));
    const len = graph.routes[i].reduce((s, [e]) => s + edges[e].len, 0);
    let up = 0, max = 0;
    for (let k = 1; k < h.length; k += 1) up += Math.max(0, h[k] - h[k - 1]);
    for (let k = 20; k < h.length; k += 1) max = Math.max(max, Math.abs(h[k] - h[k - 20]) / (20 * STEP));
    console.log(
      `${r.id.padEnd(16)} ${(len / 1000).toFixed(2)} km  ${Math.round(h[0])} → ${Math.round(h[h.length - 1])} m  +${Math.round(up)} m  max ${(max * 100).toFixed(1)}% su 100 m  tratti ${graph.routes[i].map((l) => l.join(":")).join(" ")}`,
    );
  });
  for (const f of fs.readdirSync(OUT)) console.log(`  ${f} ${(fs.statSync(path.join(OUT, f)).size / 1024).toFixed(0)} kB`);
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
