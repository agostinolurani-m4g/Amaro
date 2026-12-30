import * as THREE from "three";
import { decodeEdge, ROAD_HALF, type RawEdge, type RoadsFile } from "./ground";
import { ROAD_PAINT } from "../lib/worldCheers";
import type { RoadPath } from "./roadGraph";

function asphalt(): THREE.CanvasTexture {
  const c = document.createElement("canvas");
  c.width = 128;
  c.height = 256;
  const g = c.getContext("2d")!;
  g.fillStyle = "#5b565c";
  g.fillRect(0, 0, 128, 256);
  for (let i = 0; i < 2600; i += 1) {
    const v = 70 + Math.random() * 45;
    g.fillStyle = `rgba(${v},${v - 4},${v + 2},0.5)`;
    g.fillRect(Math.random() * 128, Math.random() * 256, 2, 2);
  }
  g.fillStyle = "#e9e4e2";
  g.fillRect(5, 0, 3, 256);
  g.fillRect(120, 0, 3, 256);
  g.fillRect(62, 0, 3, 96);
  const t = new THREE.CanvasTexture(c);
  t.wrapT = THREE.RepeatWrapping;
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 8;
  return t;
}

type Surface = "asphalt" | "gravel" | "cobbles";

/** Fondo del tratto fra il punto i e il successivo. */
function surfaceAt(raw: RawEdge, i: number): Surface {
  const within = (list?: [number, number][]) => !!list?.some(([a, b]) => i >= a && i < b);
  return within(raw.cobbles) ? "cobbles" : within(raw.gravel) ? "gravel" : "asphalt";
}

/** Disegno sempre uguale a ogni avvio. */
function seeded(seed: number): () => number {
  return () => {
    seed = (seed * 16807) % 2147483647;
    return seed / 2147483647;
  };
}

function repeated(c: HTMLCanvasElement): THREE.CanvasTexture {
  const t = new THREE.CanvasTexture(c);
  t.wrapT = THREE.RepeatWrapping;
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 8;
  return t;
}

/** Sterrato: ghiaia chiara, due tracce battute dalle ruote, niente strisce. 6,5 x 12 m. */
function gravel(): THREE.CanvasTexture {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 512;
  const g = c.getContext("2d")!;
  const random = seeded(11);
  g.fillStyle = "#b3a28a";
  g.fillRect(0, 0, 256, 512);
  for (const x of [72, 184]) {
    const track = g.createLinearGradient(x - 30, 0, x + 30, 0);
    track.addColorStop(0, "rgba(206,192,168,0)");
    track.addColorStop(0.5, "rgba(212,198,174,0.95)");
    track.addColorStop(1, "rgba(206,192,168,0)");
    g.fillStyle = track;
    g.fillRect(x - 30, 0, 60, 512);
  }
  const tones = ["#d8cbb2", "#8d7d68", "#c4b399", "#766856", "#e4d9c2"];
  for (let i = 0; i < 5200; i += 1) {
    const x = random() * 256;
    const inTrack = Math.abs(x - 72) < 20 || Math.abs(x - 184) < 20;
    const size = inTrack ? 1.5 + random() : 2 + random() * 3;
    g.fillStyle = tones[Math.floor(random() * tones.length)];
    g.globalAlpha = inTrack ? 0.45 : 0.8;
    g.fillRect(x, random() * 512, size, size);
  }
  g.globalAlpha = 1;
  return repeated(c);
}

/** Pavé: file di pietre sfalsate con le fughe scure, senza strisce. */
function cobbles(): THREE.CanvasTexture {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 512;
  const g = c.getContext("2d")!;
  const random = seeded(23);
  g.fillStyle = "#4c4440";
  g.fillRect(0, 0, 256, 512);
  const tones = ["#8c817c", "#9b908a", "#7b716e", "#a2948a", "#857a7c"];
  const rows = 64;
  for (let r = 0; r < rows; r += 1) {
    let x = -random() * 10;
    while (x < 256) {
      const w = 9 + random() * 5;
      g.fillStyle = tones[Math.floor(random() * tones.length)];
      g.beginPath();
      g.roundRect(x + 1, r * 8 + 1 + random(), w - 2, 6, 2.5);
      g.fill();
      g.fillStyle = "rgba(225,212,204,0.35)";
      g.fillRect(x + 2.5, r * 8 + 2, w - 5, 1.5);
      x += w;
    }
  }
  return repeated(c);
}

/** Nastro lungo una linea: per ogni sezione, coppie (scostamento laterale, quota relativa). */
function sweep(
  x: ArrayLike<number>,
  y: ArrayLike<number>,
  z: ArrayLike<number>,
  from: number,
  to: number,
  section: [number, number][],
): THREE.BufferGeometry {
  const n = to - from + 1;
  const m = section.length;
  const pos = new Float32Array(n * m * 3);
  const uv = new Float32Array(n * m * 2);
  const index: number[] = [];
  let run = 0;
  for (let k = 0; k < n; k += 1) {
    const i = from + k;
    const a = Math.max(0, i - 1);
    const b = Math.min(x.length - 1, i + 1);
    const dx = x[b] - x[a];
    const dz = z[b] - z[a];
    const l = Math.hypot(dx, dz) || 1;
    if (k > 0) run += Math.hypot(x[i] - x[i - 1], z[i] - z[i - 1]);
    section.forEach(([side, up], s) => {
      const o = k * m + s;
      pos[o * 3] = x[i] - (dz / l) * side;
      pos[o * 3 + 1] = y[i] + up;
      pos[o * 3 + 2] = z[i] + (dx / l) * side;
      uv[o * 2] = m > 1 ? s / (m - 1) : 0;
      uv[o * 2 + 1] = run / 12;
      if (k > 0 && s > 0) index.push(o - 1 - m, o - m, o - 1, o - 1, o - m, o);
    });
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  g.setAttribute("uv", new THREE.BufferAttribute(uv, 2));
  g.setIndex(index);
  g.computeVertexNormals();
  return g;
}

/** Asfalto, fianchi di pietra e gallerie di tutte le strade. */
export function buildRoads(file: RoadsFile): THREE.Group {
  const group = new THREE.Group();
  const paved = (map: THREE.Texture) =>
    new THREE.MeshLambertMaterial({ map, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 });
  // le texture dei fondi non asfaltati si creano solo se la zona ne ha
  const materials = new Map<Surface, THREE.MeshLambertMaterial>();
  const surface = (kind: Surface) => {
    let material = materials.get(kind);
    if (!material) materials.set(kind, (material = paved(kind === "gravel" ? gravel() : kind === "cobbles" ? cobbles() : asphalt())));
    return material;
  };
  const stone = new THREE.MeshLambertMaterial({ color: 0x9a918c, side: THREE.DoubleSide, flatShading: true });
  const concrete = new THREE.MeshLambertMaterial({ color: 0xa79f9a, side: THREE.DoubleSide, flatShading: true });
  const turf = new THREE.MeshLambertMaterial({ color: 0x8f8a5a, side: THREE.DoubleSide, flatShading: true });
  const PART = 400;
  for (const raw of file.edges) {
    const e = decodeEdge(raw);
    const last = e.x.length - 1;
    // a pezzi, così ciò che è fuori vista non si disegna
    for (let from = 0; from < last; from += PART) {
      const to = Math.min(last, from + PART);
      // un nastro per ogni fondo: i tratti vicini hanno in comune il punto, quindi niente buchi
      for (let i = from; i < to; ) {
        const kind = surfaceAt(raw, i);
        let j = i + 1;
        while (j < to && surfaceAt(raw, j) === kind) j += 1;
        const road = new THREE.Mesh(sweep(e.x, e.h, e.z, i, j, [[-ROAD_HALF, 0], [ROAD_HALF, 0]]), surface(kind));
        road.receiveShadow = true;
        group.add(road);
        i = j;
      }
      for (const s of [-1, 1]) {
        group.add(new THREE.Mesh(sweep(e.x, e.h, e.z, from, to, [[s * ROAD_HALF, 0], [s * (ROAD_HALF + 0.35), -0.05], [s * (ROAD_HALF + 0.6), -5]]), stone));
      }
    }
    for (const [a, b] of raw.tunnels) {
      if (b - a < 2) continue;
      const w = ROAD_HALF + 0.9;
      const tube: [number, number][] = [[-w, -0.3], [-w, 4.6], [-w + 1.2, 5.5], [w - 1.2, 5.5], [w, 4.6], [w, -0.3]];
      // terrapieno: chiude fino a terra la trincea scavata sopra la galleria
      const bank: [number, number][] = [[-13, -1], [-w - 1, 5.6], [-w + 1, 6.3], [w - 1, 6.3], [w + 1, 5.6], [13, -1]];
      group.add(new THREE.Mesh(sweep(e.x, e.h, e.z, a, b, tube), concrete));
      group.add(new THREE.Mesh(sweep(e.x, e.h, e.z, a, b, bank), turf));
      const front = new THREE.Shape(bank.map((p) => new THREE.Vector2(...p)));
      front.holes.push(new THREE.Path(tube.map((p) => new THREE.Vector2(...p))));
      const portal = new THREE.ShapeGeometry(front);
      for (const [i, j] of [[a, a + 1], [b, b - 1]]) {
        const mesh = new THREE.Mesh(portal, concrete);
        mesh.position.set(e.x[i], e.h[i], e.z[i]);
        mesh.rotation.y = Math.atan2(e.x[j] - e.x[i], e.z[j] - e.z[i]);
        group.add(mesh);
      }
    }
  }
  return group;
}

function board(lines: { text: string; size: number }[], w: number, h: number, bg: string, fg = "#ffffff"): THREE.CanvasTexture {
  const c = document.createElement("canvas");
  c.width = 512;
  c.height = Math.round((512 * h) / w);
  const g = c.getContext("2d")!;
  g.fillStyle = bg;
  g.fillRect(0, 0, c.width, c.height);
  g.strokeStyle = fg;
  g.lineWidth = 8;
  g.strokeRect(10, 10, c.width - 20, c.height - 20);
  g.fillStyle = fg;
  g.textAlign = "center";
  g.textBaseline = "middle";
  const total = lines.reduce((s, l) => s + l.size * 1.15, 0);
  let y = (c.height - total) / 2;
  for (const line of lines) {
    g.font = `700 ${line.size}px "Space Grotesk", sans-serif`;
    g.fillText(line.text, 256, y + line.size * 0.6, 470);
    y += line.size * 1.15;
  }
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

function placeAt(object: THREE.Object3D, path: RoadPath, distance: number, side: number) {
  const s = path.sample(distance);
  object.position.set(s.x - s.dz * side, s.y, s.z + s.dx * side);
  object.rotation.y = Math.atan2(-s.dx, -s.dz);
}

/** Dove il percorso non è asfaltato: lì niente paracarri né scritte. */
function unpavedAlong(path: RoadPath, roads: RoadsFile): (distance: number) => boolean {
  const points = new Set<string>();
  for (const raw of roads.edges) {
    const ranges = [...(raw.gravel ?? []), ...(raw.cobbles ?? [])];
    if (!ranges.length) continue;
    const e = decodeEdge(raw);
    for (const [a, b] of ranges) for (let i = a; i <= b && i < e.x.length; i += 1) points.add(`${e.x[i]},${e.z[i]}`);
  }
  const has = (i: number) => points.has(`${path.x[i]},${path.z[i]}`);
  return (distance) => {
    if (!points.size) return false;
    const i = path.indexAt(distance);
    return has(i) && has(i + 1);
  };
}

/** Scritte dei tifosi in vernice bianca, come sulle salite vere: una ogni 600 m circa. */
function buildPaint(path: RoadPath, startM: number, unpaved: (distance: number) => boolean): THREE.Group {
  const group = new THREE.Group();
  const LONG = 11;
  const materials = ROAD_PAINT.map((text) => {
    const c = document.createElement("canvas");
    c.width = 512;
    c.height = 1024;
    const g = c.getContext("2d")!;
    g.fillStyle = "#fff7f2";
    g.textAlign = "center";
    g.textBaseline = "middle";
    const lines = text.split("\n");
    const tall = 1024 / lines.length;
    lines.forEach((line, i) => {
      g.save();
      // lettere allungate: di scorcio tornano leggibili
      g.translate(256, tall * (i + 0.5));
      g.font = '700 100px "Space Grotesk", sans-serif';
      g.scale(470 / g.measureText(line).width, (tall / 100) * 0.95);
      g.fillText(line, 0, 4);
      g.restore();
    });
    // vernice consumata dalle ruote
    g.globalCompositeOperation = "destination-out";
    for (let i = 0; i < 2600; i += 1) g.fillRect(Math.random() * 512, Math.random() * 1024, 3, 7);
    const map = new THREE.CanvasTexture(c);
    map.colorSpace = THREE.SRGBColorSpace;
    map.anisotropy = 8;
    return new THREE.MeshLambertMaterial({ map, transparent: true, opacity: 0.88, depthWrite: false, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -4 });
  });
  let k = 0;
  for (let d = startM + 45; d < path.length - 40; d += 600) {
    // si cerca un pezzo dritto e all'aperto
    let at = d;
    const rough = (from: number) => [0, 0.5, 1].some((t) => unpaved(from + LONG * t));
    while (at < d + 300 && (path.sample(at).tunnel || path.sample(at + LONG).tunnel || path.radius[path.indexAt(at)] < 60 || rough(at))) at += 10;
    if (at >= d + 300 || at + LONG > path.length - 20) continue;
    const pts = Array.from({ length: LONG + 1 }, (_, i) => path.sample(at + i));
    const g = sweep(pts.map((p) => p.x), pts.map((p) => p.y), pts.map((p) => p.z), 0, LONG, [[-ROAD_HALF + 0.5, 0.03], [ROAD_HALF - 0.5, 0.03]]);
    const uv = g.attributes.uv;
    for (let i = 0; i < uv.count; i += 1) uv.setY(i, Math.floor(i / 2) / LONG);
    const mesh = new THREE.Mesh(g, materials[k % materials.length]);
    mesh.receiveShadow = true;
    mesh.renderOrder = 1;
    group.add(mesh);
    k += 1;
  }
  return group;
}

/** Cartelli dei chilometri, paracarri e arrivo lungo il percorso scelto. */
export function buildRouteDecor(path: RoadPath, startM: number, finish: string, roads: RoadsFile): THREE.Group {
  const group = new THREE.Group();
  const unpaved = unpavedAlong(path, roads);
  group.add(buildPaint(path, startM, unpaved));
  const post = new THREE.MeshLambertMaterial({ color: 0x6b6468 });
  const postGeo = new THREE.CylinderGeometry(0.05, 0.05, 2.4, 6).translate(0, 1.2, 0);
  for (let left = 1; left * 1000 < path.length - startM; left += 1) {
    const d = path.length - left * 1000;
    const s = path.sample(d);
    const next = path.sample(Math.min(path.length, d + 1000));
    const grade = (next.y - s.y) / 10;
    const sign = new THREE.Group();
    sign.add(new THREE.Mesh(postGeo, post));
    const plate = new THREE.Mesh(
      new THREE.PlaneGeometry(1.7, 1.15),
      new THREE.MeshLambertMaterial({
        map: board(
          [
            { text: `${left} km`, size: 130 },
            { text: `${Math.round(s.y)} m · ${grade.toFixed(1).replace(".", ",")}%`, size: 62 },
          ],
          1.7,
          1.15,
          "#5c1244",
        ),
        side: THREE.DoubleSide,
      }),
    );
    plate.position.set(0, 2.1, 0.07);
    sign.add(plate);
    placeAt(sign, path, d, ROAD_HALF + 1);
    group.add(sign);
  }

  // paracarri bianchi e rossi, fitti nelle curve
  const at: number[] = [];
  let next = startM + 20;
  for (let i = 0; i < path.d.length; i += 1) {
    if (path.d[i] < next || path.tunnel[i] || unpaved(path.d[i])) continue;
    at.push(path.d[i]);
    next = path.d[i] + (path.radius[i] < 60 ? 5 : 30);
  }
  const stones = new THREE.InstancedMesh(
    new THREE.CylinderGeometry(0.13, 0.17, 0.95, 6).translate(0, 0.4, 0),
    new THREE.MeshLambertMaterial(),
    at.length * 2,
  );
  const dummy = new THREE.Object3D();
  const color = new THREE.Color();
  at.forEach((d, i) => {
    [-1, 1].forEach((s, j) => {
      placeAt(dummy, path, d, s * (ROAD_HALF + 0.32));
      dummy.updateMatrix();
      stones.setMatrixAt(i * 2 + j, dummy.matrix);
      stones.setColorAt(i * 2 + j, color.setHex(i % 2 ? 0xf0ebe8 : 0xff0a54));
    });
  });
  stones.frustumCulled = false;
  group.add(stones);

  const arch = new THREE.Group();
  const pillar = new THREE.MeshLambertMaterial({ color: 0xff0a54 });
  for (const s of [-1, 1]) {
    const leg = new THREE.Mesh(new THREE.BoxGeometry(0.7, 6.2, 0.7), pillar);
    leg.position.set(s * (ROAD_HALF + 0.9), 3.1, 0);
    arch.add(leg);
  }
  const width = ROAD_HALF * 2 + 2.5;
  const banner = new THREE.Mesh(
    new THREE.BoxGeometry(width, 1.9, 0.5),
    new THREE.MeshLambertMaterial({
      map: board(
        [
          { text: finish.toUpperCase(), size: 44 },
          { text: `AMARO · ${Math.round(path.y[path.y.length - 1])} m`, size: 32 },
        ],
        width,
        1.9,
        "#ff0a54",
      ),
    }),
  );
  banner.position.y = 6.2;
  arch.add(banner);
  placeAt(arch, path, path.length - 6, 0);
  group.add(arch);
  return group;
}
