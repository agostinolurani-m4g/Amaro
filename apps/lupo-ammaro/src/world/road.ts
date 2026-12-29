import * as THREE from "three";
import { decodeEdge, ROAD_HALF, type RoadsFile } from "./ground";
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
  const surface = new THREE.MeshLambertMaterial({
    map: asphalt(),
    side: THREE.DoubleSide,
    polygonOffset: true,
    polygonOffsetFactor: -2,
    polygonOffsetUnits: -2,
  });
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
      const road = new THREE.Mesh(sweep(e.x, e.h, e.z, from, to, [[-ROAD_HALF, 0], [ROAD_HALF, 0]]), surface);
      road.receiveShadow = true;
      group.add(road);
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

/** Cartelli dei chilometri, paracarri e arrivo lungo il percorso scelto. */
export function buildRouteDecor(path: RoadPath, startM: number, finish: string): THREE.Group {
  const group = new THREE.Group();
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
    if (path.d[i] < next || path.tunnel[i]) continue;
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
