import * as THREE from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";

const UP = new THREE.Vector3(0, 1, 0);
const CRANK = 0.17;
const THIGH = 0.44;
const SHIN = 0.45;
const WHEEL = 0.34;
const HIP = new THREE.Vector3(0, 0.96, -0.2);
const BB = new THREE.Vector3(0, 0.28, 0);

const V = (x: number, y: number, z: number) => new THREE.Vector3(x, y, z);

function limb(radius: number, material: THREE.Material): THREE.Mesh {
  const mesh = new THREE.Mesh(new THREE.CylinderGeometry(radius * 0.8, radius, 1, 8).translate(0, 0.5, 0), material);
  mesh.castShadow = true;
  return mesh;
}

function span(mesh: THREE.Mesh, a: THREE.Vector3, b: THREE.Vector3) {
  const dir = b.clone().sub(a);
  const l = dir.length();
  mesh.position.copy(a);
  mesh.scale.set(1, l, 1);
  mesh.quaternion.setFromUnitVectors(UP, dir.divideScalar(l || 1));
}

/** Scritta sulla schiena: è il lato che si guarda per tutta la salita. */
function backPrint(accent: string): THREE.CanvasTexture {
  const c = document.createElement("canvas");
  c.width = 512;
  c.height = 384;
  const g = c.getContext("2d")!;
  // la banda è del colore d'accento; la scritta resta leggibile, chiara o scura secondo il fondo
  const band = new THREE.Color(accent);
  const light = band.getHSL({ h: 0, s: 0, l: 0 }).l > 0.6;
  g.fillStyle = light ? "#f6f1ee" : accent;
  g.fillRect(0, 96, 512, 150);
  g.fillStyle = light ? "#5c1244" : "#ffffff";
  g.fillRect(0, 84, 512, 12);
  g.fillRect(0, 246, 512, 12);
  g.font = '700 112px "Space Grotesk", sans-serif';
  g.textAlign = "center";
  g.textBaseline = "middle";
  g.fillText("AMARO", 256, 176, 400);
  // tasche
  g.fillRect(150, 300, 6, 84);
  g.fillRect(356, 300, 6, 84);
  g.fillRect(0, 296, 512, 6);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  return t;
}

/** Unisce le parti ferme che hanno lo stesso materiale: con cinque ciclisti in strada contano le chiamate di disegno. */
function merge(parts: THREE.Group, into: THREE.Group) {
  parts.updateMatrixWorld(true);
  const byMaterial = new Map<THREE.Material, { list: THREE.BufferGeometry[]; shadow: boolean }>();
  const geometries = new Set<THREE.BufferGeometry>();
  parts.traverse((o) => {
    const mesh = o as THREE.Mesh;
    if (!mesh.isMesh) return;
    const material = mesh.material as THREE.Material;
    const entry = byMaterial.get(material) ?? { list: [], shadow: false };
    entry.list.push(mesh.geometry.clone().applyMatrix4(mesh.matrixWorld));
    entry.shadow ||= mesh.castShadow;
    byMaterial.set(material, entry);
    geometries.add(mesh.geometry);
  });
  for (const [material, { list, shadow }] of byMaterial) {
    const mesh = new THREE.Mesh(mergeGeometries(list), material);
    mesh.castShadow = shadow;
    into.add(mesh);
    for (const g of list) g.dispose();
  }
  for (const g of geometries) g.dispose();
}

export interface RiderLook {
  jersey?: string;
  /** Scritta e righe della banda AMARO. */
  accent?: string;
  bike?: string;
  /** Il fantasma del record: chiaro e trasparente, senza ombra. */
  ghost?: boolean;
}

/** Ciclista con le gambe che girano davvero alla cadenza data. Avanti = +z, origine a terra. */
export class Rider {
  readonly group = new THREE.Group();
  private readonly body = new THREE.Group();
  private readonly wheels: THREE.Group[] = [];
  private readonly legs: { thigh: THREE.Mesh; shin: THREE.Mesh; shoe: THREE.Mesh; crank: THREE.Mesh; side: number }[] = [];
  private angle = 0;
  private lean = 0;
  private sway = 0;
  private opacity = 1;

  constructor({ jersey = "#ff0a54", accent = "#5c1244", bike = "#3a0a2a", ghost = false }: RiderLook = {}) {
    const mat = (color: THREE.ColorRepresentation) => new THREE.MeshLambertMaterial({ color });
    const kit = mat(jersey);
    const dark = mat(0x201820);
    const skin = mat(0xc98f70);
    const frame = new THREE.MeshPhongMaterial({ color: bike, shininess: 70, specular: 0x886070 });
    const metal = new THREE.MeshPhongMaterial({ color: 0xb9b4b8, shininess: 90, specular: 0xffffff });
    const white = new THREE.MeshPhongMaterial({ color: 0xf6f1ee, shininess: 50, specular: 0x555555 });
    this.group.add(this.body);
    const still = new THREE.Group();

    for (const z of [-0.41, 0.59]) {
      const wheel = new THREE.Group();
      const parts = new THREE.Group();
      const tyre = new THREE.Mesh(new THREE.TorusGeometry(WHEEL - 0.015, 0.017, 6, 28).rotateY(Math.PI / 2), dark);
      const rim = new THREE.Mesh(new THREE.TorusGeometry(WHEEL - 0.05, 0.018, 5, 28).rotateY(Math.PI / 2), kit);
      tyre.castShadow = true;
      parts.add(tyre, rim);
      for (let i = 0; i < 8; i += 1) {
        const spoke = new THREE.Mesh(new THREE.BoxGeometry(0.006, (WHEEL - 0.05) * 2, 0.006), metal);
        spoke.rotation.x = (i * Math.PI) / 8;
        parts.add(spoke);
      }
      merge(parts, wheel);
      wheel.position.set(0, WHEEL, z);
      this.wheels.push(wheel);
      this.body.add(wheel);
    }

    const tube = (a: THREE.Vector3, b: THREE.Vector3, r: number, m: THREE.Material = frame) => {
      const mesh = limb(r, m);
      span(mesh, a, b);
      still.add(mesh);
    };
    const seat = V(0, 0.8, -0.17);
    const head = V(0, 0.82, 0.42);
    const rear = V(0, WHEEL, -0.41);
    const front = V(0, WHEEL, 0.59);
    tube(BB, seat, 0.02);
    tube(seat, head, 0.02);
    tube(BB, V(0, 0.7, 0.45), 0.026);
    tube(seat, rear, 0.012);
    tube(BB, rear, 0.014);
    tube(head, front, 0.018);
    tube(seat, V(0, 0.93, -0.2), 0.014, metal);
    const saddle = new THREE.Mesh(new THREE.BoxGeometry(0.13, 0.04, 0.27), dark);
    saddle.position.set(0, 0.94, -0.18);
    still.add(saddle);
    tube(V(-0.21, 0.92, 0.47), V(0.21, 0.92, 0.47), 0.014, dark);
    tube(head, V(0, 0.92, 0.47), 0.02, dark);
    // piega da corsa, borracce e guarnitura
    for (const s of [-1, 1]) {
      const drop = new THREE.Mesh(new THREE.TorusGeometry(0.075, 0.014, 6, 12, Math.PI).rotateY(-Math.PI / 2), dark);
      drop.position.set(s * 0.21, 0.845, 0.5);
      drop.rotation.x = Math.PI / 2;
      still.add(drop);
    }
    tube(V(0, 0.42, 0.13), V(0, 0.58, 0.29), 0.036, white);
    tube(V(0, 0.4, -0.02), V(0, 0.6, -0.08), 0.036, kit);
    const ring = new THREE.Mesh(new THREE.TorusGeometry(0.09, 0.008, 5, 24).rotateY(Math.PI / 2), metal);
    ring.position.copy(BB).add(V(0.045, 0, 0));
    still.add(ring);

    const chest = V(0, 1.36, 0.2);
    const torso = new THREE.Mesh(new THREE.CapsuleGeometry(0.15, 0.36, 8, 20), kit);
    torso.castShadow = true;
    torso.position.copy(HIP).add(chest).multiplyScalar(0.5).add(V(0, 0.03, 0));
    torso.quaternion.setFromUnitVectors(UP, chest.clone().sub(HIP).normalize());
    torso.scale.set(1.12, 1, 0.82);
    still.add(torso);
    const print = new THREE.Mesh(
      new THREE.CylinderGeometry(0.153, 0.153, 0.34, 20, 1, true, Math.PI * 0.62, Math.PI * 0.76),
      new THREE.MeshLambertMaterial({ map: backPrint(accent), color: 0xffffff, transparent: true }),
    );
    torso.add(print);
    const hips = new THREE.Mesh(new THREE.SphereGeometry(0.16, 16, 12), dark);
    hips.position.copy(HIP).add(V(0, 0.03, 0));
    still.add(hips);
    for (const s of [-1, 1]) {
      const shoulder = V(s * 0.18, 1.4, 0.2);
      const elbow = V(s * 0.24, 1.14, 0.32);
      const cap = new THREE.Mesh(new THREE.SphereGeometry(0.062, 12, 10), kit);
      cap.position.copy(shoulder);
      const joint = new THREE.Mesh(new THREE.SphereGeometry(0.038, 10, 8), skin);
      joint.position.copy(elbow);
      const glove = new THREE.Mesh(new THREE.SphereGeometry(0.043, 10, 8), white);
      glove.position.set(s * 0.2, 0.97, 0.52);
      glove.scale.set(0.85, 0.8, 1.3);
      still.add(cap, joint, glove);
      tube(shoulder, elbow, 0.05, kit);
      tube(elbow, V(s * 0.2, 0.97, 0.52), 0.036, skin);
    }
    tube(chest, V(0, 1.55, 0.3), 0.055, skin);
    const face = new THREE.Mesh(new THREE.SphereGeometry(0.105, 12, 10), skin);
    face.position.set(0, 1.6, 0.33);
    const helmet = new THREE.Mesh(new THREE.SphereGeometry(0.135, 14, 10, 0, Math.PI * 2, 0, Math.PI * 0.55), white);
    helmet.position.set(0, 1.62, 0.31);
    helmet.scale.set(0.92, 0.95, 1.25);
    helmet.rotation.x = 0.15;
    helmet.castShadow = true;
    still.add(face, helmet);
    // fascia sul casco e occhiali
    const band = new THREE.Mesh(new THREE.TorusGeometry(0.126, 0.012, 6, 24).rotateX(Math.PI / 2), kit);
    band.position.set(0, 1.635, 0.31);
    band.scale.set(0.93, 1, 1.25);
    band.rotation.x = 0.15;
    const glasses = new THREE.Mesh(
      new THREE.CylinderGeometry(0.11, 0.104, 0.05, 14, 1, true, -1.15, 2.3),
      new THREE.MeshPhongMaterial({ color: 0x2a1030, shininess: 120, specular: 0xffa0b8, side: THREE.DoubleSide }),
    );
    glasses.position.set(0, 1.605, 0.335);
    still.add(band, glasses);

    for (const side of [-1, 1]) {
      const leg = { thigh: limb(0.078, dark), shin: limb(0.054, skin), shoe: new THREE.Mesh(new THREE.BoxGeometry(0.08, 0.07, 0.25), white), crank: limb(0.014, metal), side };
      leg.shoe.castShadow = true;
      this.body.add(leg.thigh, leg.shin, leg.shoe, leg.crank);
      this.legs.push(leg);
    }
    merge(still, this.body);
    this.pose();
    if (ghost) this.fade();
  }

  /** Dissolvenza di chi arriva o sparisce. */
  setOpacity(opacity: number) {
    if (opacity === this.opacity) return;
    this.opacity = opacity;
    this.group.traverse((o) => {
      const mesh = o as THREE.Mesh;
      if (!mesh.isMesh) return;
      const m = mesh.material as THREE.MeshLambertMaterial;
      m.userData.clear ??= m.transparent;
      const transparent = Boolean(m.userData.clear) || opacity < 1;
      if (m.transparent !== transparent) {
        m.transparent = transparent;
        m.needsUpdate = true;
      }
      m.opacity = opacity;
    });
  }

  dispose() {
    this.group.traverse((o) => {
      const mesh = o as THREE.Mesh;
      if (!mesh.isMesh) return;
      mesh.geometry.dispose();
      const m = mesh.material as THREE.MeshLambertMaterial;
      m.map?.dispose();
      m.dispose();
    });
  }

  private fade() {
    this.group.traverse((o) => {
      const mesh = o as THREE.Mesh;
      if (!mesh.isMesh) return;
      mesh.castShadow = false;
      const m = mesh.material as THREE.MeshLambertMaterial;
      m.transparent = true;
      m.opacity = 0.4;
      m.color.set(0xdcefff);
      m.emissive.set(0x35507a);
      if (m.map) m.map.dispose();
      m.map = null;
    });
  }

  private pose() {
    for (const leg of this.legs) {
      const a = this.angle + (leg.side > 0 ? Math.PI : 0);
      const x = leg.side * 0.1;
      const foot = V(x, BB.y + Math.cos(a) * CRANK, BB.z + Math.sin(a) * CRANK);
      const hip = V(x * 0.9, HIP.y, HIP.z);
      const ankle = foot.clone().add(V(0, 0.07, -0.05));
      const d = Math.min(THIGH + SHIN - 0.002, hip.distanceTo(ankle));
      const along = (THIGH * THIGH - SHIN * SHIN + d * d) / (2 * d);
      const out = Math.sqrt(Math.max(0, THIGH * THIGH - along * along));
      const dir = ankle.clone().sub(hip).normalize();
      // il ginocchio va sempre in avanti
      const knee = hip.clone().addScaledVector(dir, along).add(V(0, dir.z * out, -dir.y * out));
      span(leg.thigh, hip, knee);
      span(leg.shin, knee, ankle);
      leg.shoe.position.copy(foot).add(V(0, 0.03, 0.03));
      span(leg.crank, V(leg.side * 0.05, BB.y, BB.z), V(leg.side * 0.05, foot.y, foot.z));
    }
  }

  update(dt: number, speedMs: number, cadenceRpm: number, lean: number) {
    for (const w of this.wheels) w.rotation.x += (speedMs / WHEEL) * dt;
    this.angle += ((cadenceRpm * Math.PI * 2) / 60) * dt;
    this.lean += (lean - this.lean) * Math.min(1, dt * 4);
    // piccolo dondolio a ogni pedalata, più ampio quando si va piano in salita
    const effort = cadenceRpm > 0 ? Math.max(0, 1 - speedMs / 12) : 0;
    this.sway += (effort - this.sway) * Math.min(1, dt * 2);
    this.body.rotation.z = this.lean + Math.sin(this.angle) * 0.045 * this.sway;
    if (cadenceRpm > 0) this.pose();
  }
}
