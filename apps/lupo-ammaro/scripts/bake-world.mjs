/**
 * Prepara le mappe dei Percorsi in src/world/data/<zona>/: l'Alta Valtellina e le "Salite Amaro".
 * Scarica una volta sola in .world-cache/ e poi lavora sempre da lì:
 *   node scripts/bake-world.mjs [zona …]     (senza nomi: tutte)
 * I giri del club (`giro`) partono da un tracciato registrato, da copiare in .world-cache/<zona>/track.gpx:
 * resta solo sul computer di chi prepara la mappa e non va mai committato.
 * Quote: Terrain Tiles (Mapzen/AWS). Strade, boschi, edifici, luoghi: OpenStreetMap (ODbL).
 */
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import zlib from "node:zlib";
import crypto from "node:crypto";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const BORMIO = [10.3705, 46.4677];
/** Punti di passaggio delle Salite Amaro: gli stessi di fetch-climb-profiles.mjs. */
const climb = (id, via, extra = {}) => {
  const lon = via.map((p) => p[0]), lat = via.map((p) => p[1]);
  const box = (km) => {
    const dLat = km / 111.2, dLon = dLat / Math.cos((lat[0] * Math.PI) / 180);
    const f = (v, up) => (up ? Math.ceil : Math.floor)(v * 1000) / 1000;
    return { south: f(Math.min(...lat) - dLat), west: f(Math.min(...lon) - dLon), north: f(Math.max(...lat) + dLat, 1), east: f(Math.max(...lon) + dLon, 1) };
  };
  return { bbox: box(7), near: box(3.5), routes: [{ id, via }], ...extra };
};
/** Un giro registrato: riquadro e punti di passaggio si ricavano dal tracciato quando si prepara la zona. */
function giro(id) {
  return { giro: true, routes: [{ id }], maxGrade: 0.03, lambda: 2e6, outlier: 2 };
}
const REGIONS = {
  "alta-valtellina": {
    bbox: { south: 46.33, west: 10.2, north: 46.64, east: 10.62 },
    routes: [
      { id: "stelvio-bormio", via: [BORMIO, [10.45308, 46.52863]] },
      { id: "gavia-bormio", via: [BORMIO, [10.48733, 46.34348]] },
      { id: "stelvio-prato", via: [[10.5912, 46.6194], [10.45308, 46.52863]] },
      { id: "cancano", via: [BORMIO, [10.3098, 46.5023], [10.3192, 46.5163]] },
      { id: "bormio-2000", via: [BORMIO, [10.3885, 46.4443]] },
      { id: "piana", via: [BORMIO, [10.3529, 46.4849], [10.2951, 46.4891]] },
    ],
    peaks: /Ortles$|Gran Zebrù|^Monte Cevedale|^Monte Zebrù$|Cima de' Piazzi|Punta San Matteo|Pizzo Tresero|^Monte Cristallo|^Monte Confinale|Cima di Solda|Monte Pasquale/,
    towns: /^(Bormio|Premadio|Isolaccia|Pedenosso|Cepina|Piatta|Prato|Santa Caterina|Prad am|Stilfs|Trafoi|Gomagoi|Molina|Valdidentro)/,
  },
  gavia: climb("gavia", [[10.50866, 46.2586], [10.48733, 46.34348]]),
  "alpe-huez": climb("alpe-huez", [[6.0385, 45.0545], [6.0678, 45.0902]]),
  giau: climb("giau", [[12.0345, 46.4514], [12.0535, 46.4828]]),
  finestre: climb("finestre", [[7.0505, 45.138], [7.05334, 45.07203]]),
  nivolet: climb("nivolet", [[7.2324, 45.43248], [7.14232, 45.47921]]),
  lesima: climb("lesima", [[9.272, 44.712], [9.2565, 44.6785]]),
  pentema: climb("pentema", [[9.15835, 44.5194], [9.14592, 44.54732]]),
  // Nodi OSM delle strade in pavé (Broektestraat, Kwaremontplein, Schilderstraat; Paterbergstraat):
  // i punti di fetch-climb-profiles.mjs portavano sulla Ronse Baan e sulla Lamontstraat.
  kwaremont: climb("kwaremont", [[3.5252033, 50.7844066], [3.5254166, 50.7767168], [3.5261181, 50.7751896], [3.5307124, 50.7687181]], { flanders: true }),
  // muro di 360 m: lisciatura corta, per non spianare la parte ripida
  paterberg: climb("paterberg", [[3.5439863, 50.7826535], [3.5490232, 50.7820663]], { maxGrade: 0.21, lambda: 3000, flanders: true }),
  // Quasi in piano: quote molto lisciate, il modello a 30 m vede tetti e alberi come gobbe.
  robecchino: giro("robecchino"),
  zibidino: giro("zibidino"),
};

const ID = process.argv[2] ?? "";
const REGION = REGIONS[ID] ?? REGIONS["alta-valtellina"];
const CACHE = path.join(ROOT, ".world-cache", ID === "alta-valtellina" ? "" : ID);
const OUT = path.join(ROOT, "src/world/data", ID);

/* ---------- giri registrati ---------- */

const metres = (a, b) => {
  const k = (Math.PI / 180) * 6371000;
  return Math.hypot((a[0] - b[0]) * k * Math.cos((a[1] * Math.PI) / 180), (a[1] - b[1]) * k);
};

/**
 * Il repository è pubblico: dal tracciato si tolgono partenza e arrivo. Almeno 500 m di strada e, oltre,
 * finché non si è fuori da un cerchio attorno a entrambi gli estremi originali. Il raggio (600–1100 m)
 * viene dall'impronta del file, diverso ai due capi: così dai tagli non si risale al punto di partenza.
 */
function readTrack() {
  const file = path.join(CACHE, "track.gpx");
  if (!fs.existsSync(file))
    throw new Error(`Manca il tracciato di ${ID}: copia il GPX del giro in .world-cache/${ID}/track.gpx (non va committato).`);
  const text = fs.readFileSync(file, "utf8");
  const all = [...text.matchAll(/<trkpt\b[^>]*>/g)].map(([tag]) => [
    Number(/\blon="([^"]+)"/.exec(tag)[1]),
    Number(/\blat="([^"]+)"/.exec(tag)[1]),
  ]);
  if (all.length < 100) throw new Error(`Tracciato di ${ID} vuoto o illeggibile`);
  const d = [0];
  for (let i = 1; i < all.length; i += 1) d.push(d[i - 1] + metres(all[i - 1], all[i]));
  const hash = crypto.createHash("sha256").update(text).digest();
  const radius = [600 + (hash.readUInt16BE(0) % 500), 600 + (hash.readUInt16BE(2) % 500)];
  const ends = [all[0], all[all.length - 1]];
  const out = (p) => metres(p, ends[0]) > radius[0] && metres(p, ends[1]) > radius[1];
  let i0 = 0, i1 = all.length - 1;
  while (i0 < all.length && (d[i0] < 500 || !out(all[i0]))) i0 += 1;
  while (i1 > i0 && (d[all.length - 1] - d[i1] < 500 || !out(all[i1]))) i1 -= 1;
  const points = all.slice(i0, i1 + 1);
  let near = 0;
  for (let i = i0 + 1; i <= i1; i += 1) if (ends.some((e) => metres(all[i], e) <= 500)) near += d[i] - d[i - 1];
  if (near > 0) console.warn(`  ATTENZIONE: a metà giro si ripassa entro 500 m da partenza o arrivo per ${Math.round(near)} m`);
  console.log(`Tracciato: ${(d[d.length - 1] / 1000).toFixed(2)} km registrati, ${((d[i1] - d[i0]) / 1000).toFixed(2)} km dopo il taglio`);
  return { points, ends, radius, length: d[i1] - d[i0] };
}

/** Riquadro attorno al tracciato tagliato, con margine; mai centrato sulla partenza. */
function giroBoxes(track) {
  const lon = track.points.map((p) => p[0]), lat = track.points.map((p) => p[1]);
  const bounds = { south: Math.min(...lat), north: Math.max(...lat), west: Math.min(...lon), east: Math.max(...lon) };
  const grow = (km, more = 0) => {
    const dLat = km / 111.2, dLon = dLat / Math.cos((bounds.south * Math.PI) / 180);
    const f = (v, up) => (up ? Math.ceil(v * 100) : Math.floor(v * 100)) / 100;
    return { south: f(bounds.south - dLat), west: f(bounds.west - dLon), north: f(bounds.north + dLat + more / 111.2, 1), east: f(bounds.east + dLon + more / 78, 1) };
  };
  let bbox = grow(5);
  const centre = [(bbox.west + bbox.east) / 2, (bbox.south + bbox.north) / 2];
  if (metres(centre, track.ends[0]) < 1500) bbox = grow(5, 2);
  return { bbox, near: grow(0.3) };
}

const TRACK = REGION.giro && process.argv.length === 3 && REGIONS[ID] ? readTrack() : null;
if (TRACK) Object.assign(REGION, giroBoxes(TRACK));

const BBOX = REGION.bbox ?? REGIONS["alta-valtellina"].bbox;
const LON0 = (BBOX.west + BBOX.east) / 2;
const LAT0 = (BBOX.south + BBOX.north) / 2;
const M_PER_DEG = (Math.PI / 180) * 6371000;
const KX = M_PER_DEG * Math.cos((LAT0 * Math.PI) / 180);
const CELL = 30;
const STEP = 5;
const ZOOM = 13;
const MAX_GRADE = REGION.maxGrade ?? 0.15;

/** x verso est, z verso sud (come Three.js con il nord a -z). */
const toLocal = (lon, lat) => [(lon - LON0) * KX, -(lat - LAT0) * M_PER_DEG];
const toLonLat = (x, z) => [x / KX + LON0, -z / M_PER_DEG + LAT0];

const ROUTES = REGION.routes;

const NEAR = REGION.near ?? BBOX;
const B = `${BBOX.south},${BBOX.west},${BBOX.north},${BBOX.east}`;
const R = `${NEAR.south},${NEAR.west},${NEAR.north},${NEAR.east}`;
const QUERIES = {
  roads: `[out:json][timeout:120];(way(${R})[highway~"^(primary|secondary|tertiary|unclassified|residential|living_street|primary_link|secondary_link)$"];way(${R})[highway~"^(service|track)$"][surface~"^(asphalt|paved|concrete|compacted|fine_gravel|gravel)$"];);out body geom;`,
  cover: `[out:json][timeout:200];(way(${B})[natural~"^(wood|glacier|water)$"];way(${B})[landuse~"^(forest|residential|reservoir)$"];relation(${B})[natural~"^(wood|glacier|water)$"];relation(${B})[landuse~"^(forest|reservoir)$"];);out geom;`,
  places: `[out:json][timeout:100];(node(${B})[place~"^(town|village|hamlet)$"];node(${B})[mountain_pass=yes];node(${B})[natural=saddle][name];node(${B})[natural=peak][name][ele];nwr(${B})[man_made=tower][name];nwr(${B})[historic][name~"Torr|Fraele"];nwr(${B})[tourism=alpine_hut][name];nwr(${B})[name~"Bormio 2000|Torri di Fraele|Cancano"];);out center tags;`,
  buildings: `[out:json][timeout:200];way(${R})[building];out geom tags;`,
};
if (REGION.giro) {
  // anche strade minori, ciclabili e sterrati percorsi
  QUERIES.roads = `[out:json][timeout:180];way(${R})[highway~"^(primary|secondary|tertiary|unclassified|residential|living_street|primary_link|secondary_link|tertiary_link|service|track|cycleway|path|pedestrian|footway|bridleway)$"];out body geom;`;
}

async function osm(name) {
  const file = path.join(CACHE, `${name}.json`);
  if (!fs.existsSync(file)) {
    console.log(`Scarico ${name}...`);
    const data = `data=${encodeURIComponent(QUERIES[name])}`;
    // le richieste lunghe (elenchi di strade) non stanno nell'indirizzo
    const long = data.length > 4000;
    const url = `https://overpass-api.de/api/interpreter${long ? "" : `?${data}`}`;
    let res;
    for (let attempt = 1; ; attempt += 1) {
      res = await fetch(url, {
        headers: { "User-Agent": "world-bake/1.0", ...(long && { "Content-Type": "application/x-www-form-urlencoded" }) },
        ...(long && { method: "POST", body: data }),
      });
      if (![429, 504].includes(res.status) || attempt === 5) break;
      console.log(`  server occupato (${res.status}), riprovo fra ${attempt * 20} s`);
      await new Promise((resolve) => setTimeout(resolve, attempt * 20000));
    }
    if (!res.ok) throw new Error(`Overpass ${res.status}`);
    const text = await res.text();
    const { remark } = JSON.parse(text);
    if (remark) throw new Error(`Overpass: ${remark}`);
    fs.writeFileSync(file, text);
    // il server è gratuito e condiviso: una richiesta alla volta, con calma
    await new Promise((resolve) => setTimeout(resolve, 12000));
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
  const dir = path.join(ROOT, ".world-cache", `terrarium-${ZOOM}`);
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

/**
 * In pianura il modello a 30 m vede tetti e alberi come colline: la strada finirebbe in trincea.
 * Prima si tolgono le gobbe isolate (minimo poi massimo su ~100 m per lato), poi si sfuma.
 */
function flatten(dem) {
  const [xw, zn] = toLocal(BBOX.west, BBOX.north), [xe, zs] = toLocal(BBOX.east, BBOX.south);
  const x0 = Math.floor(xw) - 2 * CELL, z0 = Math.floor(zn) - 2 * CELL;
  const cols = Math.ceil((xe - xw) / CELL) + 5, rows = Math.ceil((zs - zn) / CELL) + 5;
  let grid = new Float32Array(cols * rows);
  for (let r = 0; r < rows; r += 1) for (let c = 0; c < cols; c += 1) grid[r * cols + c] = dem(x0 + c * CELL, z0 + r * CELL);
  const sweep = (reach, pick) => {
    for (const [dc, dr] of [[1, 0], [0, 1]]) {
      const out = new Float32Array(grid.length), values = [];
      for (let r = 0; r < rows; r += 1)
        for (let c = 0; c < cols; c += 1) {
          values.length = 0;
          for (let k = -reach; k <= reach; k += 1)
            values.push(grid[Math.min(rows - 1, Math.max(0, r + k * dr)) * cols + Math.min(cols - 1, Math.max(0, c + k * dc))]);
          out[r * cols + c] = pick(values);
        }
      grid = out;
    }
  };
  const mean = (v) => v.reduce((a, b) => a + b, 0) / v.length;
  sweep(3, (v) => Math.min(...v));
  sweep(3, (v) => Math.max(...v));
  sweep(5, mean);
  sweep(5, mean);
  return (x, z) => {
    const fx = Math.min(cols - 1.001, Math.max(0, (x - x0) / CELL)), fz = Math.min(rows - 1.001, Math.max(0, (z - z0) / CELL));
    const c = Math.floor(fx), r = Math.floor(fz), u = fx - c, v = fz - r, k = r * cols + c;
    return (grid[k] * (1 - u) + grid[k + 1] * u) * (1 - v) + (grid[k + cols] * (1 - u) + grid[k + cols + 1] * u) * v;
  };
}

/* ---------- strade ---------- */

/** Fondo diverso dall'asfalto: "g" sterrato, "c" pavé (le lastre contano solo nelle Fiandre). */
function floorOf(surface) {
  if (/^(gravel|fine_gravel|compacted|unpaved|dirt|ground|pebblestone)$/.test(surface)) return "g";
  if (/^(sett|cobblestone|unhewn_cobblestone)$/.test(surface) || (REGION.flanders && surface === "paving_stones")) return "c";
  return "";
}

/** Intervalli di punti con quel fondo: uniti se distano meno di 30 m, scartati se lunghi meno di 30 m. */
function stretches(floors, code, spacing) {
  const out = [];
  floors.forEach((f, i) => {
    if (f !== code) return;
    const last = out[out.length - 1];
    if (last && (i - last[1] === 1 || (i - last[1]) * spacing < 30)) last[1] = i;
    else out.push([i, i]);
  });
  return out.filter(([a, b]) => (b - a) * spacing >= 30);
}

function buildOsmGraph(ways) {
  const nodes = new Map();
  for (const way of ways) {
    const factor = /primary|secondary/.test(way.tags.highway) ? 1 : way.tags.highway === "tertiary" ? 1.15 : way.tags.highway === "unclassified" ? 1.3 : 2;
    const tunnel = REGION.giro ? way.tags.tunnel === "yes" : way.tags.tunnel || way.tags.covered;
    const kind = tunnel ? "t" : way.tags.bridge ? "b" : "";
    way.nodes.forEach((id, i) => {
      const g = way.geometry[i];
      if (!nodes.has(id)) nodes.set(id, { p: toLocal(g.lon, g.lat), links: [] });
      if (i === 0) return;
      const prev = way.nodes[i - 1];
      const a = nodes.get(prev), b = nodes.get(id);
      const d = Math.hypot(a.p[0] - b.p[0], a.p[1] - b.p[1]);
      const name = way.tags.name ?? way.tags.ref ?? "";
      const floor = floorOf(way.tags.surface);
      const join = (from, to, len) => {
        const info = { d: len, cost: len * factor, kind, floor, name, way: way.id };
        nodes.get(from).links.push({ to, ...info });
        nodes.get(to).links.push({ to: from, ...info });
      };
      // nei giri un punto ogni ~12 m: il tracciato si aggancia alla strada e non al bivio più vicino
      const steps = REGION.giro ? Math.max(1, Math.ceil(d / 12)) : 1;
      let last = prev;
      for (let k = 1; k < steps; k += 1) {
        const mid = `${way.id}.${i}.${k}`;
        nodes.set(mid, { p: [a.p[0] + ((b.p[0] - a.p[0]) * k) / steps, a.p[1] + ((b.p[1] - a.p[1]) * k) / steps], links: [] });
        join(last, mid, d / steps);
        last = mid;
      }
      join(last, id, d / steps);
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

/* ---------- tracciato registrato → strade ---------- */

function cells(size) {
  const map = new Map();
  return {
    add: (x, z, value) => {
      const k = `${Math.floor(x / size)},${Math.floor(z / size)}`;
      (map.get(k) ?? map.set(k, []).get(k)).push(value);
    },
    around: (x, z, reach = 1) => {
      const out = [], cx = Math.floor(x / size), cz = Math.floor(z / size);
      for (let a = -reach; a <= reach; a += 1)
        for (let b = -reach; b <= reach; b += 1) out.push(...(map.get(`${cx + a},${cz + b}`) ?? []));
      return out;
    },
  };
}

/** Distanza da una spezzata (in metri locali), fino a `size`; oltre vale `size`. */
function distanceTo(line, size = 100) {
  const index = cells(size);
  for (let i = 1; i < line.length; i += 1) {
    const [ax, az] = line[i - 1], [bx, bz] = line[i];
    const n = Math.max(1, Math.ceil(Math.hypot(bx - ax, bz - az) / (size / 2)));
    for (let k = 0; k < n; k += 1)
      index.add(ax + ((bx - ax) * (k + 0.5)) / n, az + ((bz - az) * (k + 0.5)) / n, [ax + ((bx - ax) * k) / n, az + ((bz - az) * k) / n, (bx - ax) / n, (bz - az) / n]);
  }
  return (x, z) => {
    let best = size;
    for (const [ax, az, dx, dz] of index.around(x, z)) {
      const t = Math.min(1, Math.max(0, ((x - ax) * dx + (z - az) * dz) / (dx * dx + dz * dz || 1)));
      best = Math.min(best, Math.hypot(ax + dx * t - x, az + dz * t - z));
    }
    return best;
  };
}

/** Punti equidistanti lungo una spezzata. */
function every(line, step) {
  const out = [line[0]];
  let left = step;
  for (let i = 1; i < line.length; i += 1) {
    const [ax, az] = line[i - 1], [bx, bz] = line[i];
    const l = Math.hypot(bx - ax, bz - az);
    let at = left;
    for (; at <= l; at += step) out.push([ax + ((bx - ax) * at) / l, az + ((bz - az) * at) / l]);
    left = at - l;
  }
  out.push(line[line.length - 1]);
  return out;
}

/**
 * Il percorso di strade che meglio segue il tracciato (Viterbi): per ogni punto ogni 30 m si tengono
 * le strade vicine e si sceglie la sequenza in cui la strada fatta fra due punti è lunga quanto il
 * tracciato e gli resta accanto. Un punto agganciato alla strada sbagliata costa un'andata e ritorno,
 * quindi non viene scelto.
 */
function match(nodes, track) {
  const line = track.points.map((p) => toLocal(...p));
  const off = distanceTo(line);
  const grid = cells(30);
  for (const [id, n] of nodes) if (n.links.length) grid.add(n.p[0], n.p[1], id);
  const offCache = new Map();
  const offAt = (id) => offCache.get(id) ?? offCache.set(id, off(...nodes.get(id).p)).get(id);

  const candidates = ([x, z]) => {
    for (const reach of [30, 60]) {
      const byWay = new Map();
      for (const id of grid.around(x, z, Math.ceil(reach / 30))) {
        const n = nodes.get(id), d = Math.hypot(n.p[0] - x, n.p[1] - z);
        if (d > reach) continue;
        for (const l of n.links) if (!(byWay.get(l.way)?.d <= d)) byWay.set(l.way, { id, d });
      }
      const seen = new Set();
      const best = [...byWay.values()].sort((a, b) => a.d - b.d).filter((c) => !seen.has(c.id) && seen.add(c.id));
      if (best.length) return best.slice(0, 8);
    }
    return [];
  };

  /** Dijkstra breve: si ferma oltre `limit` metri di strada o quando ha trovato tutti i bersagli. */
  const reach = (from, targets, limit) => {
    const best = new Map([[from, { cost: 0, len: 0, prev: null }]]), done = new Set(), open = [from], wanted = new Set(targets);
    while (open.length && wanted.size) {
      let k = 0;
      for (let i = 1; i < open.length; i += 1) if (best.get(open[i]).cost < best.get(open[k]).cost) k = i;
      const id = open[k];
      open[k] = open[open.length - 1];
      open.pop();
      if (done.has(id)) continue;
      done.add(id);
      wanted.delete(id);
      const here = best.get(id);
      for (const l of nodes.get(id).links) {
        const len = here.len + l.d;
        if (len > limit) continue;
        const cost = here.cost + l.d * (1 + (offAt(l.to) / 12) ** 2);
        if (cost < (best.get(l.to)?.cost ?? Infinity)) {
          best.set(l.to, { cost, len, prev: id });
          open.push(l.to);
        }
      }
    }
    return best;
  };

  const samples = every(line, 30);
  let states = null, at = null, skipped = 0, breaks = 0;
  const unwind = (state) => {
    const parts = [];
    for (let s = state; s; s = s.from) parts.push(s.path);
    return parts.reverse().flat();
  };
  const done = [];
  for (const point of samples) {
    const found = candidates(point);
    if (!found.length) {
      skipped += 1;
      continue;
    }
    if (!states) {
      states = found.map((c) => ({ id: c.id, score: (c.d / 10) ** 2, path: [c.id], from: null }));
      at = point;
      continue;
    }
    const gap = Math.hypot(point[0] - at[0], point[1] - at[1]);
    let next = [];
    for (const limit of [gap * 2 + 120, gap * 4 + 800]) {
      const top = new Map();
      for (const s of states) {
        const tree = reach(s.id, found.map((c) => c.id), limit);
        for (const c of found) {
          const hit = tree.get(c.id);
          if (!hit) continue;
          const score = s.score + (c.d / 10) ** 2 / 2 + Math.abs(hit.len - gap) / 8 + (hit.cost - hit.len) / 30;
          if (score >= (top.get(c.id)?.score ?? Infinity)) continue;
          const steps = [];
          for (let id = c.id; id !== s.id; id = tree.get(id).prev) steps.push(id);
          top.set(c.id, { id: c.id, score, path: steps.reverse(), from: s });
        }
      }
      next = [...top.values()];
      if (next.length) break;
    }
    if (!next.length) {
      // strada interrotta nei dati: si riparte da capo e i due pezzi si uniscono dopo
      done.push(unwind(states.reduce((a, b) => (a.score <= b.score ? a : b))));
      states = found.map((c) => ({ id: c.id, score: (c.d / 10) ** 2, path: [c.id], from: null }));
      breaks += 1;
    } else states = next;
    at = point;
  }
  done.push(unwind(states.reduce((a, b) => (a.score <= b.score ? a : b))));

  let out = done[0];
  for (const piece of done.slice(1)) {
    const { dist, prev } = dijkstra(nodes, out[out.length - 1]);
    if (!dist.has(piece[0])) throw new Error("Percorso spezzato: mancano strade fra due pezzi del tracciato");
    const leg = [];
    for (let id = piece[0]; id !== out[out.length - 1]; id = prev.get(id)) leg.push(id);
    out = out.concat(leg.reverse(), piece.slice(1));
  }

  // via le punte: andata e ritorno di pochi metri sulla stessa strada
  const clean = [];
  for (const id of out) {
    if (clean[clean.length - 1] === id) continue;
    let back = -1, len = 0;
    for (let i = clean.length - 1; i > 0 && len < 150; i -= 1) {
      len += Math.hypot(...nodes.get(clean[i]).p.map((v, c) => v - nodes.get(clean[i - 1]).p[c]));
      if (clean[i - 1] === id && len < 150) back = i - 1;
    }
    if (back >= 0) clean.length = back + 1;
    else clean.push(id);
  }
  // anche agganciato alle strade, il percorso non deve rientrare vicino a partenza e arrivo
  const ends = track.ends.map((p) => toLocal(...p));
  const inside = (id) => ends.some((e, i) => Math.hypot(nodes.get(id).p[0] - e[0], nodes.get(id).p[1] - e[1]) <= track.radius[i]);
  while (clean.length && inside(clean[0])) clean.shift();
  while (clean.length && inside(clean[clean.length - 1])) clean.pop();
  console.log(`Aggancio: ${samples.length} punti, ${skipped} senza strada vicina, ${breaks} interruzioni`);
  return clean;
}

/** Quanto il percorso preparato somiglia al tracciato tagliato. */
function report(edges, legs, track) {
  const road = legs.flatMap(([e, rev]) => (rev ? [...edges[e].pts].reverse() : edges[e].pts));
  const line = track.points.map((p) => toLocal(...p));
  const share = (from, to) => {
    const off = distanceTo(to), pts = every(from, 5).map((p) => off(...p));
    return { within: (100 * pts.filter((d) => d <= 25).length) / pts.length, worst: Math.max(...pts) };
  };
  const length = legs.reduce((s, [e]) => s + edges[e].len, 0);
  const a = share(road, line), b = share(line, road);
  console.log(
    `Aderenza: ${a.within.toFixed(1)}% del percorso entro 25 m dal tracciato (massimo ${a.worst.toFixed(0)} m), ` +
      `${b.within.toFixed(1)}% del tracciato entro 25 m dal percorso (massimo ${b.worst.toFixed(0)} m), ` +
      `lunghezza ${(length / 1000).toFixed(2)} km contro ${(track.length / 1000).toFixed(2)} km (${((length / track.length - 1) * 100).toFixed(1)}%)`,
  );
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
  const src = [], kinds = [], floors = [], names = [];
  let total = 0;
  chain.forEach((id, i) => {
    if (i > 0) {
      const l = nodes.get(chain[i - 1]).links.find((k) => k.to === id);
      total += l.d;
      kinds.push(l.kind);
      floors.push(l.floor);
      names.push(l.name);
    }
    src.push([...nodes.get(id).p, total]);
  });
  const n = Math.max(2, Math.round(total / STEP));
  const pts = [], kind = [], floor = [], name = [];
  let k = 0;
  for (let i = 0; i <= n; i += 1) {
    const d = (total * i) / n;
    while (k < src.length - 2 && src[k + 1][2] < d) k += 1;
    const t = Math.min(1, Math.max(0, (d - src[k][2]) / Math.max(1e-6, src[k + 1][2] - src[k][2])));
    pts.push([src[k][0] + (src[k + 1][0] - src[k][0]) * t, src[k][1] + (src[k + 1][1] - src[k][1]) * t]);
    kind.push(kinds[k]);
    floor.push(floors[k]);
    name.push(names[k]);
  }
  for (let pass = 0; pass < 3; pass += 1) {
    const old = pts.map((p) => [...p]);
    for (let i = 1; i < pts.length - 1; i += 1)
      for (const c of [0, 1]) pts[i][c] = (old[i - 1][c] + 2 * old[i][c] + old[i + 1][c]) / 4;
  }
  return { pts, kind, floor, name };
}

/**
 * Quota della strada: curva più liscia possibile che segue il terreno (Whittaker).
 * `fixed`: quote già decise dove il percorso passa su un tratto comune, così ai bivi non ci sono scalini.
 * In galleria il terreno sopra non conta; i punti molto lontani dalla curva pesano sempre meno.
 */
function roadHeights(terrain, kind, fixed, lambda = REGION.lambda ?? 60000) {
  const n = terrain.length;
  const raw = terrain.map((v, i) => fixed[i] ?? v);
  const base = kind.map((k) => (k === "t" ? 0 : k === "b" ? 0.05 : 1));
  // vicino agli imbocchi la griglia delle quote vede ancora la montagna
  const w0 = base.map((v, i) => {
    for (let j = Math.max(0, i - 4); j <= Math.min(n - 1, i + 4); j += 1) if (base[j] === 0) return 0;
    return v;
  });
  w0[0] = w0[n - 1] = REGION.giro ? 1 : 1000;
  fixed.forEach((v, i) => {
    if (v != null) w0[i] = 1e7;
  });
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
    w = w0.map((v, i) => (v >= 1000 ? v : v / (1 + ((raw[i] - h[i]) / (REGION.outlier ?? 5)) ** 2)));
  }
  const max = MAX_GRADE * STEP;
  for (let pass = 0; pass < 4000; pass += 1) {
    let worst = 0;
    for (let i = 1; i < n; i += 1) {
      const over = Math.abs(h[i] - h[i - 1]) - max;
      if (over <= 1e-3) continue;
      worst = Math.max(worst, over);
      const s = Math.sign(h[i] - h[i - 1]) * over;
      const stuckA = fixed[i - 1] != null, stuckB = fixed[i] != null;
      if (stuckA && stuckB) continue;
      if (stuckA) h[i] -= s;
      else if (stuckB) h[i - 1] += s;
      else { h[i - 1] += s / 2; h[i] -= s / 2; }
    }
    if (worst < 0.01) break;
  }
  // il taglio delle pendenze lascia spigoli: sul rullo sarebbero strappi
  for (let pass = 0; pass < 40; pass += 1) {
    const old = [...h];
    for (let i = 1; i < n - 1; i += 1) if (fixed[i] == null) h[i] = (old[i - 1] + 2 * old[i] + old[i + 1]) / 4;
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

function places(elements) {
  const out = [], seen = new Set();
  for (const e of elements) {
    const t = e.tags, c = e.center ?? e;
    if (!t.name || !c.lon) continue;
    const type = t.natural === "peak" ? "peak" : t.place && t.place !== "hamlet" ? "town" : null;
    if (!type || seen.has(t.name)) continue;
    if (type === "peak" ? REGION.peaks && !REGION.peaks.test(t.name) : REGION.towns && !REGION.towns.test(t.name)) continue;
    seen.add(t.name);
    const [x, z] = toLocal(c.lon, c.lat);
    out.push({ type, name: t.name.split(" - ").pop(), x: Math.round(x), z: Math.round(z), ele: Number(t.ele) || null });
  }
  if (REGION.peaks) return out;
  // senza elenco a mano: le cime più alte, ben distanziate, così i nomi non si coprono
  const peaks = [];
  for (const p of out.filter((q) => q.type === "peak" && q.ele).sort((q, w) => w.ele - q.ele)) {
    if (peaks.length < 12 && peaks.every((q) => Math.hypot(q.x - p.x, q.z - p.z) > 1800)) peaks.push(p);
  }
  return [...out.filter((p) => p.type === "town"), ...peaks];
}

/* ---------- main ---------- */

async function main() {
  fs.mkdirSync(CACHE, { recursive: true });
  fs.mkdirSync(OUT, { recursive: true });
  const rawDem = await loadDem();
  const dem = REGION.giro ? flatten(rawDem) : rawDem;
  const nodes = buildOsmGraph(await osm("roads"));
  const paths = ROUTES.map((r) => (TRACK ? match(nodes, TRACK) : route(nodes, r.via)));
  const graph = contract(nodes, paths);

  const edges = graph.edges.map((chain) => {
    const { pts, kind, floor, name } = resample(nodes, chain);
    let len = 0;
    for (let i = 1; i < pts.length; i += 1) len += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
    const spacing = len / (pts.length - 1);
    const gravel = stretches(floor, "g", spacing), cobbles = stretches(floor, "c", spacing);
    return { pts, kind, gravel, cobbles, spacing, h: new Array(pts.length).fill(null), len, name, a: graph.junctions.indexOf(chain[0]), b: graph.junctions.indexOf(chain[chain.length - 1]) };
  });
  // Un percorso intero alla volta: i tratti già fatti restano fissi e gli altri vi si raccordano.
  const nodeH = new Map();
  for (const legs of graph.routes) {
    const spots = [];
    for (const [ei, rev] of legs) {
      const n = edges[ei].pts.length;
      for (let k = 0; k < n; k += 1) spots.push([ei, rev ? n - 1 - k : k, k === 0 && spots.length > 0]);
    }
    const line = spots.filter((p) => !p[2]);
    const nodeOf = ([ei, i]) => (i === 0 ? edges[ei].a : i === edges[ei].pts.length - 1 ? edges[ei].b : null);
    const fixed = line.map((p) => edges[p[0]].h[p[1]] ?? nodeH.get(nodeOf(p)) ?? null);
    const ground = line.map(([ei, i]) => dem(...edges[ei].pts[i]));
    const kinds = line.map(([ei, i]) => edges[ei].kind[i]);
    let h = roadHeights(ground, kinds, fixed);
    if (REGION.giro) {
      // strade ripercorse: al secondo passaggio la quota è quella del primo, il resto vi si raccorda
      const first = new Map();
      const again = line.map(([ei, i], k) => {
        const key = `${ei}:${i}`;
        if (first.has(key)) return h[first.get(key)];
        first.set(key, k);
        return null;
      });
      if (again.some((v) => v != null)) h = roadHeights(ground, kinds, fixed.map((v, k) => v ?? again[k]));
    }
    line.forEach((p, k) => {
      const node = nodeOf(p);
      if (node != null && !nodeH.has(node)) nodeH.set(node, h[k]);
      edges[p[0]].h[p[1]] ??= h[k];
    });
    for (const [ei] of legs) {
      const e = edges[ei];
      e.h[0] = nodeH.get(e.a);
      e.h[e.h.length - 1] = nodeH.get(e.b);
    }
  }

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
        ...(e.gravel.length && { gravel: e.gravel }), ...(e.cobbles.length && { cobbles: e.cobbles }),
      })),
      routes: Object.fromEntries(ROUTES.map((r, i) => [r.id, graph.routes[i]])),
    }),
  );
  if (REGION.giro) {
    // edifici solo lungo le strade della mappa, chiesti per numero di strada: niente coordinate nella richiesta
    const used = new Set();
    for (const chain of graph.edges)
      for (let i = 1; i < chain.length; i += 1) used.add(nodes.get(chain[i - 1]).links.find((l) => l.to === chain[i]).way);
    QUERIES.buildings = `[out:json][timeout:200];way(id:${[...used].join(",")})->.r;way(around.r:100)[building];out geom tags;`;
  }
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
  ROUTES.forEach((r, i) => {
    const km = (field) => graph.routes[i].reduce((s, [e]) => s + edges[e][field].reduce((t, [a, b]) => t + (b - a) * edges[e].spacing, 0), 0) / 1000;
    console.log(`fondo ${r.id}: sterrato ${km("gravel").toFixed(2)} km, pavé ${km("cobbles").toFixed(2)} km`);
  });
  if (TRACK) report(edges, graph.routes[0], TRACK);
  const known = path.join(ROOT, "src/data/climbs", `${ID === "alta-valtellina" ? "stelvio" : ID}.json`);
  if (fs.existsSync(known)) {
    const c = JSON.parse(fs.readFileSync(known, "utf8"));
    console.log(`profilo in app: ${(c.lengthM / 1000).toFixed(2)} km  ${Math.round(c.startElevationM)} → ${Math.round(c.summitElevationM)} m`);
  }
  for (const f of fs.readdirSync(OUT)) console.log(`  ${f} ${(fs.statSync(path.join(OUT, f)).size / 1024).toFixed(0)} kB`);
}

if (REGIONS[ID] && process.argv.length === 3) {
  main().catch((e) => {
    console.error(e);
    process.exit(1);
  });
} else {
  const list = process.argv.slice(2);
  const unknown = list.filter((id) => !REGIONS[id]);
  if (unknown.length) throw new Error(`Zone sconosciute: ${unknown.join(", ")}`);
  for (const id of list.length ? list : Object.keys(REGIONS)) {
    console.log(`\n== ${id}`);
    if (spawnSync(process.execPath, [fileURLToPath(import.meta.url), id], { stdio: "inherit" }).status) process.exitCode = 1;
  }
}
