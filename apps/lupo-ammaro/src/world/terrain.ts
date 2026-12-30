import * as THREE from "three";
import type { WorldData } from "./data";
import { flatFor, type Ground, type Patch } from "./ground";
import { Forest } from "./scatter";

const CHUNK = 64;
const INNER = { half: 180, step: 3, move: 50 };
const OUTER = { half: 720, step: 6, move: 210 };
const SKIRT = 60;

type Trees = { spruce: Float32Array; larch: Float32Array };

/** Grana di erba e terra: solo vicino, lontano sfuma nel colore della mappa. */
const GRAIN = `
float gHash(vec2 p) { p = fract(p * vec2(0.1031, 0.1137)); p += dot(p, p.yx + 33.33); return fract((p.x + p.y) * p.x); }
float gNoise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(gHash(i), gHash(i + vec2(1, 0)), f.x), mix(gHash(i + vec2(0, 1)), gHash(i + vec2(1, 1)), f.x), f.y);
}`;

/** Materiale del suolo con un "buco" rettangolare dove subentra una zona più fitta. */
function groundMaterial(flatShading = true): { material: THREE.MeshLambertMaterial; hole: THREE.Vector4 } {
  const hole = new THREE.Vector4(1, 1, -1, -1);
  const material = new THREE.MeshLambertMaterial({ vertexColors: true, flatShading });
  material.onBeforeCompile = (shader) => {
    shader.uniforms.uHole = { value: hole };
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nvarying vec2 vGround;")
      .replace("#include <begin_vertex>", "#include <begin_vertex>\nvGround = position.xz;");
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", "#include <common>\nvarying vec2 vGround;\nuniform vec4 uHole;" + GRAIN)
      .replace(
        "#include <color_fragment>",
        `#include <color_fragment>
        float gFar = length(vViewPosition);
        float gBig = gNoise(vGround * 0.045) * 0.6 + gNoise(vGround * 0.17) * 0.4;
        diffuseColor.rgb *= mix(1.0, 0.78 + 0.44 * gBig, 1.0 - smoothstep(500.0, 2500.0, gFar));
        if (gFar < 160.0) {
          float gFine = gNoise(vGround * 1.6) * 0.55 + gNoise(vGround * 6.5) * 0.45;
          diffuseColor.rgb *= mix(1.0, 0.66 + 0.68 * gFine, 1.0 - smoothstep(30.0, 160.0, gFar));
        }`,
      )
      .replace(
        "#include <clipping_planes_fragment>",
        "#include <clipping_planes_fragment>\nif (vGround.x > uHole.x && vGround.y > uHole.y && vGround.x < uHole.z && vGround.y < uHole.w) discard;",
      );
  };
  return { material, hole };
}

/** Indici di una griglia n×n più la gonna tutt'attorno, che nasconde le fessure fra livelli diversi. */
function gridIndex(n: number): Uint32Array {
  const out: number[] = [];
  for (let r = 0; r < n - 1; r += 1) {
    for (let c = 0; c < n - 1; c += 1) {
      const a = r * n + c;
      out.push(a, a + n, a + 1, a + 1, a + n, a + n + 1);
    }
  }
  const ring = ringIndices(n);
  const base = n * n;
  for (let i = 0; i < ring.length; i += 1) {
    const j = (i + 1) % ring.length;
    out.push(ring[i], ring[j], base + i, ring[j], base + j, base + i);
  }
  return Uint32Array.from(out);
}

function ringIndices(n: number): number[] {
  const ring: number[] = [];
  for (let c = 0; c < n - 1; c += 1) ring.push(c);
  for (let r = 0; r < n - 1; r += 1) ring.push(r * n + n - 1);
  for (let c = n - 1; c > 0; c -= 1) ring.push((n - 1) * n + c);
  for (let r = n - 1; r > 0; r -= 1) ring.push(r * n);
  return ring;
}

function withSkirt(position: Float32Array, color: Float32Array, ring: number[], n: number, depth: number) {
  const p = new Float32Array((n * n + ring.length) * 3);
  const c = new Float32Array(p.length);
  p.set(position);
  c.set(color);
  ring.forEach((k, i) => {
    const o = (n * n + i) * 3;
    p[o] = position[k * 3];
    p[o + 1] = position[k * 3 + 1] - depth;
    p[o + 2] = position[k * 3 + 2];
    c.set(color.subarray(k * 3, k * 3 + 3), o);
  });
  return { p, c };
}

class PatchMesh {
  readonly mesh: THREE.Mesh;
  readonly hole: THREE.Vector4;
  private readonly n: number;
  private readonly ring: number[];
  private readonly index: THREE.BufferAttribute;
  constructor(half: number, private readonly step: number) {
    this.n = Math.round((half * 2) / step) + 1;
    this.ring = ringIndices(this.n);
    this.index = new THREE.BufferAttribute(gridIndex(this.n), 1);
    const { material, hole } = groundMaterial(false);
    material.side = THREE.DoubleSide;
    this.hole = hole;
    this.mesh = new THREE.Mesh(new THREE.BufferGeometry(), material);
    this.mesh.frustumCulled = false;
    this.mesh.receiveShadow = true;
    this.mesh.visible = false;
  }
  update(patch: Patch) {
    const { p, c } = withSkirt(patch.position, patch.color, this.ring, this.n, 6);
    this.mesh.geometry.dispose();
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(p, 3));
    g.setAttribute("color", new THREE.BufferAttribute(c, 3));
    g.setAttribute("normal", new THREE.BufferAttribute(this.normals(patch.position), 3));
    g.setIndex(this.index);
    this.mesh.geometry = g;
    this.mesh.visible = true;
  }
  /** Normali morbide dalla griglia: da vicino i triangoli non si devono vedere. */
  private normals(position: Float32Array): Float32Array {
    const { n, step, ring } = this;
    const out = new Float32Array((n * n + ring.length) * 3);
    const h = (r: number, c: number) => position[(r * n + c) * 3 + 1];
    for (let r = 0; r < n; r += 1) {
      for (let c = 0; c < n; c += 1) {
        const c0 = Math.max(0, c - 1), c1 = Math.min(n - 1, c + 1);
        const r0 = Math.max(0, r - 1), r1 = Math.min(n - 1, r + 1);
        const x = (h(r, c0) - h(r, c1)) / ((c1 - c0) * step);
        const z = (h(r0, c) - h(r1, c)) / ((r1 - r0) * step);
        const l = Math.hypot(x, 1, z);
        out.set([x / l, 1 / l, z / l], (r * n + c) * 3);
      }
    }
    ring.forEach((k, i) => out.copyWithin((n * n + i) * 3, k * 3, k * 3 + 3));
    return out;
  }
}

interface Chunk {
  row: number;
  col: number;
  x: number;
  z: number;
  level: number;
  mesh: THREE.Mesh | null;
}

/** Tutta la valle a blocchi con dettaglio che cala con la distanza, più due zone fitte attorno al ciclista. */
export class Terrain {
  readonly group = new THREE.Group();
  readonly forest: Forest;
  private readonly far = groundMaterial();
  private readonly chunks: Chunk[] = [];
  private readonly inner = new PatchMesh(INNER.half, INNER.step);
  private readonly outer = new PatchMesh(OUTER.half, OUTER.step);
  private readonly worker: Worker;
  private readonly centers: Record<string, { x: number; z: number } | null> = { inner: null, outer: null };
  private readonly busy: Record<string, boolean> = { inner: false, outer: false };
  private readonly indexes = new Map<number, THREE.BufferAttribute>();
  private treeSpacing: number;
  private onReady: (() => void) | null = null;
  readonly ready: Promise<void>;

  constructor(
    private readonly ground: Ground,
    data: WorldData,
    treeSpacing: number,
    onError: (message: string) => void,
  ) {
    this.treeSpacing = treeSpacing;
    this.forest = new Forest();
    this.far.material.side = THREE.DoubleSide;
    this.group.add(this.inner.mesh, this.outer.mesh, this.forest.group);
    for (let row = 0; row < ground.rows - 1; row += CHUNK) {
      for (let col = 0; col < ground.cols - 1; col += CHUNK) {
        this.chunks.push({
          row,
          col,
          x: ground.x0 + (col + CHUNK / 2) * ground.cell,
          z: ground.z0 + (row + CHUNK / 2) * ground.cell,
          level: 0,
          mesh: null,
        });
      }
    }
    this.ready = new Promise((resolve) => {
      this.onReady = resolve;
    });
    this.worker = new Worker(new URL("./terrain.worker.ts", import.meta.url), { type: "module" });
    this.worker.onerror = (e) => onError(e.message || "Il terreno non si carica");
    this.worker.onmessage = (event: MessageEvent<{ id: "inner" | "outer"; patch: Patch; trees?: Trees }>) => {
      const { id, patch, trees } = event.data;
      this.busy[id] = false;
      this[id].update(patch);
      const box: [number, number, number, number] = [
        patch.cx - patch.half,
        patch.cz - patch.half,
        patch.cx + patch.half,
        patch.cz + patch.half,
      ];
      if (id === "inner") this.outer.hole.set(...box);
      else this.far.hole.set(...box);
      if (trees) this.forest.update(trees);
      if (this.inner.mesh.visible && this.outer.mesh.visible) {
        this.onReady?.();
        this.onReady = null;
      }
    };
    this.worker.postMessage({ type: "init", roads: data.roads, terrain: data.terrain, cover: data.cover });
  }

  setTreeSpacing(spacing: number) {
    if (spacing === this.treeSpacing) return;
    this.treeSpacing = spacing;
    this.centers.outer = null;
  }

  private request(id: "inner" | "outer", x: number, z: number) {
    const cfg = id === "inner" ? INNER : OUTER;
    const at = this.centers[id];
    if (this.busy[id] || (at && Math.hypot(at.x - x, at.z - z) < cfg.move)) return;
    const g = this.ground;
    const cx = g.x0 + Math.round((x - g.x0) / g.cell) * g.cell;
    const cz = g.z0 + Math.round((z - g.z0) / g.cell) * g.cell;
    this.busy[id] = true;
    this.centers[id] = { x: cx, z: cz };
    this.worker.postMessage({
      type: "patch",
      id,
      cx,
      cz,
      half: cfg.half,
      step: cfg.step,
      trees: id === "outer" ? { radius: OUTER.half, spacing: this.treeSpacing } : undefined,
    });
  }

  /** `ahead`: punto un po' avanti sulla strada, dove il dettaglio serve di più. */
  update(x: number, z: number, ahead: { x: number; z: number }, budget = 3) {
    this.request("inner", (x + ahead.x) / 2, (z + ahead.z) / 2);
    this.request("outer", ahead.x, ahead.z);
    let left = budget;
    for (const chunk of this.chunks) {
      const d = Math.hypot(chunk.x - x, chunk.z - z);
      const level = d < 3200 ? 1 : d < 8000 ? 2 : d < 16000 ? 4 : 8;
      if (chunk.level === level) continue;
      // chi è già disegnato può aspettare; un buco no
      if (left <= 0) continue;
      left -= 1;
      this.buildChunk(chunk, level);
    }
  }

  private buildChunk(chunk: Chunk, stride: number) {
    const g = this.ground;
    const n = CHUNK / stride + 1;
    const position = new Float32Array(n * n * 3);
    const color = new Float32Array(n * n * 3);
    // Lontano le maglie sono larghe: la strada si allarga e affonda di più, così il nastro resta visibile.
    const flat = Math.min(26, flatFor(g.cell * 0.5));
    for (let r = 0; r < n; r += 1) {
      for (let c = 0; c < n; c += 1) {
        const k = (r * n + c) * 3;
        const x = g.x0 + Math.min(g.cols - 1, chunk.col + c * stride) * g.cell;
        const z = g.z0 + Math.min(g.rows - 1, chunk.row + r * stride) * g.cell;
        const h = g.height(x, z, stride <= 2 ? flat : 0);
        const slope =
          Math.hypot(g.raw(x + g.cell, z) - g.raw(x - g.cell, z), g.raw(x, z + g.cell) - g.raw(x, z - g.cell)) /
          (2 * g.cell);
        const sink = g.roadD < flat ? 1.5 : 0;
        g.roadD = Infinity;
        position[k] = x;
        position[k + 1] = h - sink;
        position[k + 2] = z;
        g.color(x, z, h, slope, color, k);
      }
    }
    const { p, c } = withSkirt(position, color, ringIndices(n), n, SKIRT);
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.BufferAttribute(p, 3));
    geometry.setAttribute("color", new THREE.BufferAttribute(c, 3));
    let index = this.indexes.get(n);
    if (!index) {
      index = new THREE.BufferAttribute(gridIndex(n), 1);
      this.indexes.set(n, index);
    }
    geometry.setIndex(index);
    if (chunk.mesh) {
      chunk.mesh.geometry.dispose();
      chunk.mesh.geometry = geometry;
    } else {
      chunk.mesh = new THREE.Mesh(geometry, this.far.material);
      this.group.add(chunk.mesh);
    }
    chunk.level = stride;
  }

  dispose() {
    this.worker.terminate();
    for (const chunk of this.chunks) chunk.mesh?.geometry.dispose();
    this.far.material.dispose();
    for (const p of [this.inner, this.outer]) {
      p.mesh.geometry.dispose();
      (p.mesh.material as THREE.Material).dispose();
    }
    this.forest.dispose();
  }
}
