import * as THREE from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";
import type { PlacesFile } from "./data";
import { flatFor, ROAD_HALF, type Ground } from "./ground";
import type { RoadPath } from "./roadGraph";

function painted(geometry: THREE.BufferGeometry, hex: number): THREE.BufferGeometry {
  const g = geometry.index ? geometry.toNonIndexed() : geometry;
  const color = new THREE.Color(hex);
  const n = g.attributes.position.count;
  const data = new Float32Array(n * 3);
  for (let i = 0; i < n; i += 1) color.toArray(data, i * 3);
  g.setAttribute("color", new THREE.BufferAttribute(data, 3));
  g.deleteAttribute("uv");
  return g;
}

/** Albero alto 1, base a zero. */
function treeGeometry(kind: "spruce" | "larch"): THREE.BufferGeometry {
  const spruce = kind === "spruce";
  const tones = spruce ? [0x24452f, 0x2d5438, 0x376342] : [0xa8742c, 0xc08a35, 0xd6a244];
  const w = spruce ? 0.17 : 0.2;
  const parts = [painted(new THREE.CylinderGeometry(0.018, 0.028, 0.22, 4, 1, true).translate(0, 0.11, 0), 0x4a372c)];
  tones.forEach((tone, i) => {
    const h = 0.44;
    parts.push(
      painted(new THREE.ConeGeometry(w * (1 - i * 0.27), h, 6, 1, true).rotateY(i).translate(0, 0.36 + i * 0.22, 0), tone),
    );
  });
  return mergeGeometries(parts);
}

export class Forest {
  readonly group = new THREE.Group();
  private readonly material = new THREE.MeshLambertMaterial({ vertexColors: true, flatShading: true });
  private readonly kinds = {
    spruce: { geometry: treeGeometry("spruce"), mesh: null as THREE.InstancedMesh | null },
    larch: { geometry: treeGeometry("larch"), mesh: null as THREE.InstancedMesh | null },
  };

  update(trees: { spruce: Float32Array; larch: Float32Array }) {
    const m = new THREE.Matrix4();
    const q = new THREE.Quaternion();
    const up = new THREE.Vector3(0, 1, 0);
    const p = new THREE.Vector3();
    const s = new THREE.Vector3();
    for (const kind of ["spruce", "larch"] as const) {
      const data = trees[kind];
      const count = data.length / 5;
      const slot = this.kinds[kind];
      if (!slot.mesh || slot.mesh.instanceMatrix.count < count) {
        if (slot.mesh) {
          this.group.remove(slot.mesh);
          slot.mesh.dispose();
        }
        slot.mesh = new THREE.InstancedMesh(slot.geometry, this.material, Math.max(64, Math.ceil(count * 1.4)));
        slot.mesh.frustumCulled = false;
        this.group.add(slot.mesh);
      }
      for (let i = 0; i < count; i += 1) {
        const o = i * 5;
        const h = data[o + 3];
        p.set(data[o], data[o + 1], data[o + 2]);
        s.set(h, h, h);
        slot.mesh.setMatrixAt(i, m.compose(p, q.setFromAxisAngle(up, data[o + 4]), s));
      }
      slot.mesh.count = count;
      slot.mesh.instanceMatrix.needsUpdate = true;
    }
  }

  dispose() {
    for (const slot of Object.values(this.kinds)) {
      slot.geometry.dispose();
      slot.mesh?.dispose();
    }
    this.material.dispose();
  }
}

/** Toni di intonaco, legno e tetti: la scelta dipende dalla posizione, quindi è la stessa a ogni avvio. */
const PLASTER = [0xefdfc0, 0xf3eee2, 0xdcb98a, 0xe7bfa6, 0xcdbda6, 0xc9d0c4, 0xe9cf8e];
const WOOD = [0x9a6b47, 0x84583a, 0xab7c52, 0x74503c];
const BIG_WALLS = [0xeee6d6, 0xe6d2b4, 0xdcd8d0, 0xe8c9ae];
const ROOFS = [0x8d5848, 0x9a634a, 0x6f6062, 0x595560, 0xa46f54];

/** Misure di una campata sulla facciata: una finestra ogni 3 m, un piano ogni 2,9 m circa. */
const BAY = 3;
const FLOOR = 2.9;
const DEEP = 5;
const CELL = 128;

type Style = "chalet" | "shutters" | "shop" | "narrow" | "hotel";

/** Dove sta il vetro nel piano tipo (da sinistra, da destra, dal basso, dall'alto): lì si accende la luce. */
const GLASS: Record<Style, [number, number, number, number]> = {
  chalet: [0.33, 0.67, 0.3, 0.67],
  shutters: [0.36, 0.64, 0.26, 0.73],
  shop: [0.36, 0.64, 0.14, 0.77],
  narrow: [0.22, 0.83, 0.27, 0.73],
  hotel: [0.2, 0.86, 0.06, 0.74],
};

/**
 * Due campate (128 px l'una) per due righe: sopra il piano tipo, sotto il pianterreno.
 * L'alfa dice cosa prende il colore della casa (1) e cosa resta com'è (0,5).
 * I primi 16 px di ogni campata sono muro liscio: servono per i margini.
 */
function facadeTexture(style: Style): THREE.CanvasTexture {
  const c = document.createElement("canvas");
  c.width = c.height = CELL * 2;
  const g = c.getContext("2d")!;
  const rect = (x: number, y: number, w: number, h: number, color: string, alpha = 0.5) => {
    g.clearRect(x, y, w, h);
    g.globalAlpha = alpha;
    g.fillStyle = color;
    g.fillRect(x, y, w, h);
    g.globalAlpha = 1;
  };
  const wall = (x: number, y: number, w: number, h: number, color: string) => rect(x, y, w, h, color, 1);
  const glass = (x: number, y: number, w: number, h: number, frame = "#ded6ca") => {
    rect(x - 4, y - 4, w + 8, h + 8, frame);
    rect(x, y, w, h, "#474a60");
    rect(x, y, w, Math.round(h * 0.3), "#5f6280");
    rect(x + w / 2 - 2, y, 4, h, frame);
    rect(x, y + Math.round(h * 0.42), w, 3, frame);
  };
  const shutters = (x: number, y: number, w: number, h: number, color: string) => {
    for (const sx of [x - 24, x + w + 6]) {
      rect(sx, y - 2, 18, h + 4, color);
      for (let k = y + 4; k < y + h - 2; k += 9) rect(sx + 3, k, 12, 3, "#2c2a30");
    }
  };
  const stones = (x0: number, y0: number, w: number, h: number) => {
    rect(x0, y0, w, h, "#706963");
    const tones = ["#968d84", "#a39a8f", "#847c76", "#9d9288"];
    for (let row = 0, y = y0; y < y0 + h; row += 1, y += 16) {
      for (let x = x0 - (row % 2) * 14, k = row; x < x0 + w; x += 29, k += 1) {
        const l = Math.max(x0, x + 2);
        const r = Math.min(x0 + w, x + 28);
        if (r > l) rect(l, y + 2, r - l, Math.min(13, y0 + h - y - 2), tones[(k * 7 + row) % 4]);
      }
    }
  };

  // fondo: muro e zoccolo
  if (style === "chalet") {
    for (let y = 0; y < CELL; y += 16) {
      wall(0, y, CELL * 2, 16, y % 32 ? "#e2ddd8" : "#f4f0ea");
      wall(0, y + 14, CELL * 2, 2, "#9a928c");
    }
    stones(0, CELL, CELL * 2, CELL);
    wall(0, CELL, CELL * 2, 9, "#8a8078");
  } else {
    wall(0, 0, CELL * 2, CELL * 2, "#ffffff");
    stones(0, CELL * 2 - 16, CELL * 2, 16);
  }

  for (let bay = 0; bay < 2; bay += 1) {
    const x = bay * CELL;
    const low = CELL;
    if (style === "chalet") {
      glass(x + 42, 42, 44, 48, "#cfc4b4");
      shutters(x + 42, 42, 44, 48, "#5a3a2a");
      rect(x + 36, 94, 56, 8, "#4a3024");
      if (bay) for (let k = 0; k < 6; k += 1) rect(x + 39 + k * 9, 86 + (k % 2) * 3, 7, 8, k % 3 ? "#c8324a" : "#4c7440");
      if (bay) glass(x + 46, low + 48, 36, 36, "#cfc4b4");
      else {
        rect(x + 40, low + 32, 48, 96, "#cfc4b4");
        rect(x + 45, low + 37, 38, 91, "#5a3826");
        for (let k = 0; k < 3; k += 1) rect(x + 54 + k * 9, low + 37, 2, 91, "#3c2418");
      }
    } else if (style === "shutters") {
      glass(x + 46, 36, 36, 58);
      shutters(x + 46, 36, 36, 58, "#3f6b52");
      rect(x + 38, 99, 52, 6, "#bdb3a8");
      if (bay) {
        glass(x + 46, low + 36, 36, 54);
        shutters(x + 46, low + 36, 36, 54, "#3f6b52");
      } else {
        g.clearRect(x + 36, low + 26, 56, 102);
        g.fillStyle = "rgba(189,179,168,0.5)";
        g.beginPath();
        g.arc(x + 64, low + 52, 28, Math.PI, 0);
        g.lineTo(x + 92, low + 128);
        g.lineTo(x + 36, low + 128);
        g.fill();
        g.fillStyle = "rgba(96,62,44,0.5)";
        g.beginPath();
        g.arc(x + 64, low + 52, 22, Math.PI, 0);
        g.lineTo(x + 86, low + 128);
        g.lineTo(x + 42, low + 128);
        g.fill();
        rect(x + 63, low + 32, 3, 96, "#3c2418");
      }
    } else if (style === "shop") {
      glass(x + 46, 34, 36, 74, "#e8e2da");
      shutters(x + 46, 34, 36, 74, "#8a3b2e");
      wall(x, 0, CELL, 8, "#b4aca4");
      rect(x + 40, 92, 48, 4, "#343036");
      for (let k = 0; k < 6; k += 1) rect(x + 42 + k * 8, 92, 3, 20, "#343036");
      if (bay) {
        rect(x + 40, low + 34, 48, 94, "#bdb3a8");
        rect(x + 45, low + 39, 38, 89, "#4d5a48");
        rect(x + 52, low + 50, 24, 30, "#474a60");
      } else {
        rect(x + 20, low + 40, 92, 76, "#4a2c2a");
        rect(x + 26, low + 46, 80, 64, "#5c6078");
        rect(x + 64, low + 46, 4, 64, "#4a2c2a");
        for (let k = 0; k < 8; k += 1) rect(x + 18 + k * 12, low + 22, 12, 18, k % 2 ? "#efe6da" : "#a8323e");
      }
    } else if (style === "narrow") {
      for (const wx of [x + 28, x + 80]) {
        glass(wx, 36, 26, 56, "#f0ece6");
        rect(wx - 6, 98, 38, 5, "#a89e94");
        rect(wx - 6, 26, 38, 6, "#a89e94");
      }
      if (bay) {
        rect(x + 24, low + 30, 80, 98, "#a89e94");
        rect(x + 30, low + 36, 68, 92, "#6e4a30");
        for (let k = 0; k < 5; k += 1) rect(x + 40 + k * 12, low + 36, 3, 92, "#4a3020");
      } else {
        for (const wx of [x + 28, x + 80]) {
          glass(wx, low + 42, 26, 40, "#a89e94");
          for (let k = 0; k < 4; k += 1) rect(wx + 3 + k * 7, low + 42, 2, 40, "#2c2a30");
        }
      }
    } else {
      glass(x + 26, 33, 34, 87, "#e8e4de");
      glass(x + 76, 33, 34, 87, "#e8e4de");
      rect(x + 18, 24, 100, 5, bay ? "#a8404a" : "#c4bab0");
      rect(x + 20, low + 28, 98, 100, "#5a5458");
      for (let k = 0; k < 3; k += 1) rect(x + 24 + k * 32, low + 36, 28, 92, bay && k === 1 ? "#8a6a50" : "#565a74");
      rect(x + 16, low + 16, 106, 12, "#8a4048");
    }
  }
  const t = new THREE.CanvasTexture(c);
  t.wrapS = THREE.RepeatWrapping;
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  return t;
}

/**
 * La facciata si calcola in metri dalla misura della casa: campate intere centrate (mai stirate),
 * piani che finiscono giusti sotto il tetto, zoccolo sotto terra. `lit` accende qualche finestra.
 */
function facade(style: Style, lit: number): THREE.MeshLambertMaterial {
  const material = new THREE.MeshLambertMaterial({ map: facadeTexture(style) });
  material.onBeforeCompile = (shader) => {
    shader.uniforms.uLit = { value: lit };
    shader.uniforms.uGlass = { value: new THREE.Vector4(...GLASS[style]) };
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nvarying vec2 vBay;\nflat varying vec2 vHouse;")
      .replace(
        "#include <uv_vertex>",
        `#include <uv_vertex>
      {
        vec3 size = vec3(length(instanceMatrix[0].xyz), length(instanceMatrix[1].xyz), length(instanceMatrix[2].xyz));
        float wide = abs(normal.x) > 0.5 ? size.z : size.x;
        float bays = max(1.0, floor((wide - 0.4) / ${BAY.toFixed(1)}));
        float tall = size.y - ${DEEP.toFixed(1)};
        float floors = max(1.0, floor(tall / ${FLOOR.toFixed(1)} + 0.5));
        vBay = vec2((uv.x - 0.5) * wide / ${BAY.toFixed(1)} + bays * 0.5, (uv.y * size.y - ${DEEP.toFixed(1)}) / (tall / floors));
        float seed = fract(sin(dot(instanceMatrix[3].xz, vec2(12.9898, 78.233))) * 43758.5453);
        vHouse = vec2(abs(normal.y) > 0.5 ? 0.0 : bays, fract(seed + normal.x * 0.31 + normal.z * 0.17));
      }`,
      );
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", "#include <common>\nvarying vec2 vBay;\nflat varying vec2 vHouse;\nuniform float uLit;\nuniform vec4 uGlass;")
      .replace(
        "#include <map_fragment>",
        `float tint = 1.0;
      vec3 lamp = vec3(0.0);
      {
        bool inside = vHouse.x > 0.5 && vBay.x > 0.0 && vBay.x < vHouse.x;
        float bay = floor(vBay.x);
        float cx = inside ? fract(vBay.x) : fract(vBay.x * 8.0) * 0.11;
        float cy = vBay.y < 0.0 ? 0.03 : clamp(fract(vBay.y), 0.004, 0.996);
        float upper = step(1.0, vBay.y);
        float pick = inside ? mod(bay + floor(vHouse.y * 7.0), 2.0) : 0.0;
        if (vHouse.x < 0.5) { cx = 0.05; cy = 0.5; }
        vec4 t = textureGrad(map, vec2((cx + pick) * 0.5, (upper + cy) * 0.5), dFdx(vBay) * 0.5, dFdy(vBay) * 0.5);
        tint = clamp((t.a - 0.5) * 2.0, 0.0, 1.0);
        diffuseColor.rgb *= t.rgb;
        float chance = fract(sin(dot(vec2(bay, floor(vBay.y)) + vHouse.y * 31.0, vec2(41.3, 289.1))) * 43758.5453);
        if (inside && upper > 0.5 && chance < 0.12 && cx > uGlass.x && cx < uGlass.y && cy > uGlass.z && cy < uGlass.w) {
          lamp = vec3(1.0, 0.52, 0.18) * uLit * (t.r < 0.3 ? 1.0 : 0.35);
        }
      }`,
      )
      .replace("#include <color_fragment>", "diffuseColor.rgb *= mix(vec3(1.0), vColor.rgb, tint);")
      .replace("#include <emissivemap_fragment>", "#include <emissivemap_fragment>\ntotalEmissiveRadiance += lamp;");
  };
  return material;
}

/** La pianta semplificata a rettangolo può finire sull'asfalto: quelle case non si disegnano. */
function onRoad(ground: Ground, x: number, z: number, w: number, d: number, angle: number): boolean {
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  const nx = Math.ceil(w / 3);
  const nz = Math.ceil(d / 3);
  for (let i = 0; i <= nx; i += 1) {
    for (let j = 0; j <= nz; j += 1) {
      const u = (i / nx - 0.5) * w;
      const v = (j / nz - 0.5) * d;
      ground.nearestRoad(x + u * cos + v * sin, z - u * sin + v * cos);
      if (ground.roadD < ROAD_HALF + 0.6) return true;
    }
  }
  return false;
}

type Point = [number, number, number];

/** Triangoli colorati: il colore del vertice si moltiplica per quello della casa. */
function solid(faces: { points: Point[]; tone: number }[]): THREE.BufferGeometry {
  const position: number[] = [];
  const colors: number[] = [];
  const color = new THREE.Color();
  for (const face of faces) {
    color.setScalar(face.tone);
    for (let i = 2; i < face.points.length; i += 1) {
      for (const p of [face.points[0], face.points[i - 1], face.points[i]]) {
        position.push(...p);
        colors.push(color.r, color.g, color.b);
      }
    }
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(position, 3));
  g.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
  g.computeVertexNormals();
  return g;
}

/**
 * Tetto unitario con spessore e sporgenza: gronda a quota 0, colmo a quota 1 lungo x.
 * `hip` = quanto il colmo rientra dalle testate (0 = due falde, >0 = padiglione).
 */
function roofGeometry(hip: number): THREE.BufferGeometry {
  const t = 0.08;
  const faces: { points: Point[]; tone: number }[] = [];
  const e = 0.5 - hip;
  for (const s of [-0.5, 0.5]) {
    faces.push({ points: [[-0.5, 0, s], [0.5, 0, s], [e, 1, 0], [-e, 1, 0]], tone: 1 });
    faces.push({ points: [[-0.5, -t, s], [0.5, -t, s], [e, 1 - t, 0], [-e, 1 - t, 0]], tone: 0.3 });
    faces.push({ points: [[-0.5, -t, s], [0.5, -t, s], [0.5, 0, s], [-0.5, 0, s]], tone: 0.55 });
  }
  for (const s of [-1, 1]) {
    const x = s * 0.5;
    if (hip) {
      faces.push({ points: [[x, 0, -0.5], [x, 0, 0.5], [s * e, 1, 0]], tone: 0.88 });
      faces.push({ points: [[x, -t, -0.5], [x, -t, 0.5], [x, 0, 0.5], [x, 0, -0.5]], tone: 0.55 });
    } else {
      for (const z of [-0.5, 0.5]) faces.push({ points: [[x, -t, z], [x, 0, z], [x, 1, 0], [x, 1 - t, 0]], tone: 0.55 });
    }
  }
  return solid(faces);
}

/** Timpani: i due triangoli di muro sotto le falde. */
function gableGeometry(): THREE.BufferGeometry {
  return solid([-0.5, 0.5].map((x) => ({ points: [[x, 0, -0.5], [x, 0, 0.5], [x, 1, 0]] as Point[], tone: 1 })));
}

function block(sx: number, sy: number, sz: number, x: number, y: number, z: number, tone: number): THREE.BufferGeometry {
  // indicizzata (24 vertici invece di 36): di questi pezzi se ne disegnano migliaia
  const g = new THREE.BoxGeometry(sx, sy, sz).translate(x, y, z);
  g.setAttribute("color", new THREE.BufferAttribute(new Float32Array(g.attributes.position.count * 3).fill(tone), 3));
  g.deleteAttribute("uv");
  return g;
}

/** Tetto piano con il bordo rialzato. */
function flatRoofGeometry(): THREE.BufferGeometry {
  return mergeGeometries([
    block(0.99, 0.34, 0.99, 0, 0.17, 0, 0.3),
    block(1, 1, 0.025, 0, 0.5, -0.4875, 1),
    block(1, 1, 0.025, 0, 0.5, 0.4875, 1),
    block(0.014, 1, 0.95, -0.493, 0.5, 0, 0.85),
    block(0.014, 1, 0.95, 0.493, 0.5, 0, 0.85),
  ]);
}

function chimneyGeometry(): THREE.BufferGeometry {
  return mergeGeometries([block(1, 0.86, 1, 0, 0.43, 0, 0.7), block(1.3, 0.1, 1.3, 0, 0.93, 0, 0.18)]);
}

/** Balcone di legno: assito, corrimano e montanti; il muro è a z = 0, lunghezza 1 lungo x. */
function balconyGeometry(): THREE.BufferGeometry {
  const parts = [
    block(1, 0.12, 1.03, 0, 0.06, 0.485, 0.75),
    block(1, 0.1, 0.1, 0, 1, 0.95, 1),
    block(0.012, 0.08, 0.95, -0.494, 1, 0.48, 1),
    block(0.012, 0.08, 0.95, 0.494, 1, 0.48, 1),
  ];
  for (let i = 0; i <= 8; i += 1) parts.push(block(0.03, 0.9, 0.05, (i / 8) * 0.97 - 0.485, 0.55, 0.95, i % 2 ? 0.7 : 0.9));
  return mergeGeometries(parts);
}

/** Fascia di balconi degli alberghi: soletta chiara e parapetto. */
function galleryGeometry(): THREE.BufferGeometry {
  return mergeGeometries([
    block(1, 0.16, 1.03, 0, 0.08, 0.485, 1),
    block(0.996, 0.62, 0.05, 0, 0.55, 0.95, 0.42),
    block(1, 0.09, 0.1, 0, 0.99, 0.95, 0.95),
  ]);
}

/** Tutti gli oggetti uguali di un tipo, disegnati in una sola chiamata. */
class Batch {
  private readonly items: { m: THREE.Matrix4; c: number }[] = [];

  constructor(
    private readonly geometry: THREE.BufferGeometry,
    private readonly material: THREE.Material,
  ) {}

  add(m: THREE.Matrix4, c: number) {
    this.items.push({ m: m.clone(), c });
  }

  into(group: THREE.Group) {
    if (!this.items.length) {
      this.geometry.dispose();
      (this.material as THREE.MeshLambertMaterial).map?.dispose();
      this.material.dispose();
      return;
    }
    const mesh = new THREE.InstancedMesh(this.geometry, this.material, this.items.length);
    const color = new THREE.Color();
    this.items.forEach((item, i) => {
      mesh.setMatrixAt(i, item.m);
      mesh.setColorAt(i, color.setHex(item.c));
    });
    mesh.receiveShadow = true;
    mesh.frustumCulled = false;
    group.add(mesh);
  }
}

/** Numero 0–1 stabile per edificio: dipende solo da dove sta. */
function chance(x: number, z: number, salt: number): number {
  let h = Math.imul(x | 0, 374761393) + Math.imul(z | 0, 668265263) + Math.imul(salt, 1274126177);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}

/**
 * Edifici veri (da OpenStreetMap): baite, case di paese e alberghi, con la pianta e il posto reali.
 * `lit` è la luce delle finestre accese (0 di giorno).
 */
export function buildVillage(places: PlacesFile, ground: Ground, lit = 0): THREE.Group {
  const group = new THREE.Group();
  const b = places.buildings;
  const box = new THREE.BoxGeometry(1, 1, 1).translate(0, 0.5, 0);
  const paint = () => new THREE.MeshLambertMaterial({ vertexColors: true, flatShading: true, side: THREE.DoubleSide });
  const walls = {
    chalet: new Batch(box, facade("chalet", lit)),
    shutters: new Batch(box, facade("shutters", lit)),
    shop: new Batch(box, facade("shop", lit)),
    narrow: new Batch(box, facade("narrow", lit)),
    hotel: new Batch(box, facade("hotel", lit)),
  };
  const gableRoofs = new Batch(roofGeometry(0), paint());
  const hipRoofs = new Batch(roofGeometry(0.16), paint());
  const flatRoofs = new Batch(flatRoofGeometry(), paint());
  const gables = new Batch(gableGeometry(), paint());
  const chimneys = new Batch(chimneyGeometry(), paint());
  const balconies = new Batch(balconyGeometry(), paint());
  const galleries = new Batch(galleryGeometry(), paint());

  const house = new THREE.Matrix4();
  const local = new THREE.Matrix4();
  const m = new THREE.Matrix4();
  const q = new THREE.Quaternion();
  const turned = new THREE.Quaternion();
  const still = new THREE.Quaternion();
  const up = new THREE.Vector3(0, 1, 0);
  const at = new THREE.Vector3();
  const one = new THREE.Vector3(1, 1, 1);
  const size = new THREE.Vector3();
  /** Aggiunge un pezzo nelle coordinate della casa (x lungo il lato lungo, y da terra). */
  const put = (batch: Batch, color: number, x: number, y: number, z: number, sx: number, sy: number, sz: number, back = false) => {
    local.compose(at.set(x, y, z), back ? turned : still, size.set(sx, sy, sz));
    batch.add(m.multiplyMatrices(house, local), color);
  };
  turned.setFromAxisAngle(up, Math.PI);

  for (let o = 0; o < b.length; o += 6) {
    const x = b[o] / 10;
    const z = b[o + 1] / 10;
    let long = b[o + 2] / 10;
    let short = b[o + 3] / 10;
    let angle = -b[o + 4] / 100;
    const h = b[o + 5] / 10;
    if (onRoad(ground, x, z, long, short, angle)) continue;
    // il colmo segue sempre il lato lungo
    if (short > long) {
      [long, short] = [short, long];
      angle += Math.PI / 2;
    }
    const y = ground.height(x, z, flatFor(3));
    const r = (salt: number) => chance(b[o], b[o + 1], salt);
    const pickFrom = (list: number[], salt: number) => list[Math.floor(r(salt) * list.length)];
    house.compose(at.set(x, y, z), q.setFromAxisAngle(up, angle), one);
    const floors = Math.max(1, Math.round(h / FLOOR));
    const floor = h / floors;
    const roof = pickFrom(ROOFS, 2);

    if (long * short > 400 || h >= 11) {
      const wall = pickFrom(BIG_WALLS, 1);
      put(walls.hotel, wall, 0, -DEEP, 0, long, h + DEEP, short);
      for (let k = 1; k < floors; k += 1) {
        for (const s of [-1, 1]) put(galleries, wall, 0, k * floor - 0.08, (s * short) / 2, long * 0.93, 1.05, 1.05, s < 0);
      }
      if (short <= 17) {
        const rise = Math.min(2.4, short * 0.16);
        put(hipRoofs, roof, 0, h - 0.1, 0, long + 1.4, rise, short + 1.6);
        for (const s of [-1, 1]) put(chimneys, wall, s * long * 0.2, h, short * 0.12, 0.9, rise + 0.7, 0.9);
      } else {
        put(flatRoofs, wall, 0, h - 0.1, 0, long + 0.5, 1, short + 0.5);
        // vani di servizio sul tetto
        put(chimneys, wall, -long * 0.18, h, 0, Math.min(6, long * 0.14), 2.4, Math.min(5, short * 0.24));
        put(chimneys, wall, long * 0.24, h, short * 0.14, 2.2, 1.6, 2.2);
      }
      continue;
    }

    const chalet = long * short <= 190 && r(3) < (y > 1700 ? 0.85 : 0.6);
    const wall = chalet ? pickFrom(WOOD, 1) : pickFrom(PLASTER, 1);
    const styles = [walls.shutters, walls.shop, walls.narrow];
    put(chalet ? walls.chalet : styles[Math.floor(r(4) * 3)], wall, 0, -DEEP, 0, long, h + DEEP, short);
    const rise = Math.min(chalet ? 3 : 3.8, short * (chalet ? 0.27 : 0.33));
    const over = chalet ? 0.95 : 0.55;
    // la falda passa 10 cm sopra il filo del muro e scende oltre: lì sporge
    const drop = (rise * over) / (short / 2);
    put(gableRoofs, roof, 0, h - drop + 0.1, 0, long + over * 1.5, rise + drop, short + over * 2);
    put(gables, wall, 0, h, 0, long, rise, short);
    const flue = (r(5) < 0.5 ? -1 : 1) * long * 0.26;
    const off = short * (r(6) < 0.5 ? -0.16 : 0.16);
    const base = h + rise * (1 - Math.abs(off) / (short / 2)) - 0.3;
    put(chimneys, pickFrom(PLASTER, 7), flue, base, off, 0.6, h + rise + 0.75 - base, 0.6);
    if (chalet && floors > 1 && r(8) < 0.6) {
      // il balcone guarda a valle
      const sin = Math.sin(angle) * (short / 2 + 3);
      const cos = Math.cos(angle) * (short / 2 + 3);
      const s = ground.raw(x + sin, z + cos) <= ground.raw(x - sin, z - cos) ? 1 : -1;
      put(balconies, wall, 0, floor * (floors - 1) - 0.06, (s * short) / 2, long * 0.9, 1, 0.95, s < 0);
    }
  }
  ground.roadD = Infinity;
  for (const batch of [...Object.values(walls), gableRoofs, hipRoofs, flatRoofs, gables, chimneys, balconies, galleries]) batch.into(group);
  return group;
}

export function buildLakes(places: PlacesFile): THREE.Group {
  const group = new THREE.Group();
  const material = new THREE.MeshPhongMaterial({ color: 0x3f8f9e, shininess: 90, specular: 0xffc2b0 });
  for (const lake of places.lakes) {
    const pts: THREE.Vector2[] = [];
    for (let i = 0; i < lake.ring.length; i += 2) pts.push(new THREE.Vector2(lake.ring[i], -lake.ring[i + 1]));
    const mesh = new THREE.Mesh(new THREE.ShapeGeometry(new THREE.Shape(pts)).rotateX(-Math.PI / 2), material);
    mesh.position.y = lake.h + 1.2;
    group.add(mesh);
  }
  return group;
}

/** Ciuffi d'erba e sassi a bordo strada, a tratti di 400 m così si disegna solo ciò che è in vista. */
export function buildVerge(path: RoadPath, startM: number, ground: Ground): THREE.Group {
  const group = new THREE.Group();
  const blades: THREE.BufferGeometry[] = [];
  for (let i = 0; i < 7; i += 1) {
    const a = i * 2.4;
    blades.push(
      new THREE.ConeGeometry(0.035, 0.42 + (i % 3) * 0.12, 3, 1, true)
        .translate(0, 0.2, 0)
        .rotateX(0.32)
        .rotateY(a)
        .translate(Math.sin(a) * 0.13, 0, Math.cos(a) * 0.13),
    );
  }
  const grassGeo = mergeGeometries(blades);
  // illuminata come il prato sotto, non come un cono
  const up = grassGeo.attributes.normal;
  for (let i = 0; i < up.count; i += 1) up.setXYZ(i, 0, 1, 0);
  const rockGeo = new THREE.IcosahedronGeometry(0.4, 0).scale(1.2, 0.7, 1);
  const grassMat = new THREE.MeshLambertMaterial({ side: THREE.DoubleSide });
  const rockMat = new THREE.MeshLambertMaterial({ flatShading: true });
  // stesso posto a ogni avvio
  let seed = 7;
  const random = () => {
    seed = (seed * 16807) % 2147483647;
    return seed / 2147483647;
  };
  const dummy = new THREE.Object3D();
  const color = new THREE.Color();
  for (let from = startM; from < path.length; from += 400) {
    const grass: { m: THREE.Matrix4; c: number }[] = [];
    const rocks: { m: THREE.Matrix4; c: number }[] = [];
    for (let d = from; d < Math.min(path.length, from + 400); d += 0.8) {
      const s = path.sample(d);
      if (s.tunnel) continue;
      const side = (random() < 0.5 ? -1 : 1) * (ROAD_HALF + 1.3 + random() ** 2 * 11);
      const x = s.x - s.dz * side;
      const z = s.z + s.dx * side;
      ground.roadD = Infinity;
      const y = ground.height(x, z, flatFor(3));
      const clear = ground.roadD > ROAD_HALF + 1;
      ground.roadD = Infinity;
      const rock = random() < (s.y > 2300 ? 0.3 : 0.08);
      if (!clear || Math.abs(y - s.y) > 9) continue;
      const size = rock ? 0.35 + random() * 1.1 : 0.7 + random() * 0.8;
      dummy.position.set(x, y - 0.04, z);
      dummy.rotation.set(rock ? random() : 0, random() * 6.28, 0);
      dummy.scale.setScalar(size);
      dummy.updateMatrix();
      const tones = rock ? [0x8f8782, 0xa39a92, 0x7a7470] : s.y > 2200 ? [0x9a8a4a, 0x86804a, 0xa8965a] : [0x5f8a3c, 0x74963f, 0x8c9a48];
      (rock ? rocks : grass).push({ m: dummy.matrix.clone(), c: tones[Math.floor(random() * 3)] });
    }
    for (const [list, geometry, material] of [[grass, grassGeo, grassMat], [rocks, rockGeo, rockMat]] as const) {
      if (!list.length) continue;
      const mesh = new THREE.InstancedMesh(geometry, material, list.length);
      list.forEach((item, i) => {
        mesh.setMatrixAt(i, item.m);
        mesh.setColorAt(i, color.setHex(item.c));
      });
      mesh.computeBoundingSphere();
      mesh.receiveShadow = true;
      mesh.userData.verge = true;
      group.add(mesh);
    }
  }
  return group;
}
