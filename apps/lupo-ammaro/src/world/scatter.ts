import * as THREE from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";
import type { PlacesFile } from "./data";
import { flatFor, type Ground } from "./ground";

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

const WALLS = [0xe9dcc4, 0xf2ebdd, 0xd9c3a0, 0xe4cdb4, 0xcdbfa9];
const ROOFS = [0x8d6552, 0x9a6350, 0x7d6a64, 0xa4735f];

/** Facciata con una finestra ogni 3,2 m di larghezza e una per piano, qualunque sia la misura della casa. */
function facade(): THREE.MeshLambertMaterial {
  const c = document.createElement("canvas");
  c.width = c.height = 128;
  const g = c.getContext("2d")!;
  g.fillStyle = "#ffffff";
  g.fillRect(0, 0, 128, 128);
  g.fillStyle = "#8a5f48";
  g.fillRect(30, 34, 14, 58);
  g.fillRect(84, 34, 14, 58);
  g.fillStyle = "#4a4a58";
  g.fillRect(46, 36, 36, 54);
  g.fillStyle = "#e8e0d8";
  g.fillRect(62, 36, 4, 54);
  const map = new THREE.CanvasTexture(c);
  map.wrapS = map.wrapT = THREE.RepeatWrapping;
  map.colorSpace = THREE.SRGBColorSpace;
  map.anisotropy = 4;
  const material = new THREE.MeshLambertMaterial({ map });
  material.onBeforeCompile = (shader) => {
    shader.vertexShader = shader.vertexShader.replace(
      "#include <uv_vertex>",
      `#include <uv_vertex>
      vec3 size = vec3(length(instanceMatrix[0].xyz), length(instanceMatrix[1].xyz), length(instanceMatrix[2].xyz));
      float wide = abs(normal.x) > 0.5 ? size.z : size.x;
      vMapUv = abs(normal.y) > 0.5 ? vec2(0.0) : vec2(uv.x * max(1.0, floor(wide / 3.2)), (uv.y * size.y - 5.6) / 2.8);`,
    );
  };
  return material;
}

/** Edifici veri (da OpenStreetMap) come scatole con il tetto a due falde. */
export function buildVillage(places: PlacesFile, ground: Ground): THREE.Group {
  const group = new THREE.Group();
  const b = places.buildings;
  const count = b.length / 6;
  const box = new THREE.BoxGeometry(1, 1, 1).translate(0, 0.5, 0);
  const roof = new THREE.BufferGeometry();
  // prisma: colmo lungo x
  const v = [-0.5, 0, -0.5, 0.5, 0, -0.5, 0.5, 0, 0.5, -0.5, 0, 0.5, -0.5, 1, 0, 0.5, 1, 0];
  const f = [3, 2, 5, 3, 5, 4, 1, 0, 4, 1, 4, 5, 0, 3, 4, 2, 1, 5];
  roof.setAttribute("position", new THREE.Float32BufferAttribute(f.flatMap((i) => v.slice(i * 3, i * 3 + 3)), 3));
  roof.computeVertexNormals();
  const walls = new THREE.InstancedMesh(box, facade(), count);
  const roofs = new THREE.InstancedMesh(roof, new THREE.MeshLambertMaterial({ flatShading: true }), count);
  const m = new THREE.Matrix4();
  const q = new THREE.Quaternion();
  const up = new THREE.Vector3(0, 1, 0);
  const color = new THREE.Color();
  for (let i = 0; i < count; i += 1) {
    const o = i * 6;
    const x = b[o] / 10;
    const z = b[o + 1] / 10;
    const w = b[o + 2] / 10;
    const d = b[o + 3] / 10;
    const h = b[o + 5] / 10;
    q.setFromAxisAngle(up, -b[o + 4] / 100);
    const y = ground.height(x, z, flatFor(3));
    const deep = 5;
    m.compose(new THREE.Vector3(x, y - deep, z), q, new THREE.Vector3(w, h + deep, d));
    walls.setMatrixAt(i, m);
    walls.setColorAt(i, color.setHex(WALLS[(b[o] & 0xffff) % WALLS.length]));
    m.compose(new THREE.Vector3(x, y + h, z), q, new THREE.Vector3(w + 1.2, Math.min(4.5, d * 0.32), d + 1.4));
    roofs.setMatrixAt(i, m);
    roofs.setColorAt(i, color.setHex(ROOFS[(b[o + 1] & 0xffff) % ROOFS.length]));
  }
  for (const mesh of [walls, roofs]) {
    mesh.receiveShadow = true;
    mesh.frustumCulled = false;
    group.add(mesh);
  }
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
