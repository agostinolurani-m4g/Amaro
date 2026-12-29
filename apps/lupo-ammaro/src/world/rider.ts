import * as THREE from "three";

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

/** Ciclista con le gambe che girano davvero alla cadenza data. Avanti = +z, origine a terra. */
export class Rider {
  readonly group = new THREE.Group();
  private readonly body = new THREE.Group();
  private readonly wheels: THREE.Group[] = [];
  private readonly legs: { thigh: THREE.Mesh; shin: THREE.Mesh; shoe: THREE.Mesh; crank: THREE.Mesh; side: number }[] = [];
  private angle = 0;

  constructor(jersey = 0xff0a54, bike = 0x3a0a2a) {
    const mat = (color: number) => new THREE.MeshLambertMaterial({ color });
    const kit = mat(jersey);
    const dark = mat(0x201820);
    const skin = mat(0xc98f70);
    const frame = mat(bike);
    const metal = mat(0xb9b4b8);
    const white = mat(0xf6f1ee);
    this.group.add(this.body);

    for (const z of [-0.41, 0.59]) {
      const wheel = new THREE.Group();
      const tyre = new THREE.Mesh(new THREE.TorusGeometry(WHEEL - 0.015, 0.017, 6, 28).rotateY(Math.PI / 2), dark);
      const rim = new THREE.Mesh(new THREE.TorusGeometry(WHEEL - 0.05, 0.018, 5, 28).rotateY(Math.PI / 2), kit);
      tyre.castShadow = true;
      wheel.add(tyre, rim);
      for (let i = 0; i < 8; i += 1) {
        const spoke = new THREE.Mesh(new THREE.BoxGeometry(0.006, (WHEEL - 0.05) * 2, 0.006), metal);
        spoke.rotation.x = (i * Math.PI) / 8;
        wheel.add(spoke);
      }
      wheel.position.set(0, WHEEL, z);
      this.wheels.push(wheel);
      this.body.add(wheel);
    }

    const tube = (a: THREE.Vector3, b: THREE.Vector3, r: number, m: THREE.Material = frame) => {
      const mesh = limb(r, m);
      span(mesh, a, b);
      this.body.add(mesh);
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
    this.body.add(saddle);
    tube(V(-0.21, 0.92, 0.47), V(0.21, 0.92, 0.47), 0.014, dark);

    const chest = V(0, 1.36, 0.2);
    const torso = new THREE.Mesh(new THREE.CapsuleGeometry(0.15, 0.36, 4, 10), kit);
    torso.castShadow = true;
    torso.position.copy(HIP).add(chest).multiplyScalar(0.5).add(V(0, 0.03, 0));
    torso.quaternion.setFromUnitVectors(UP, chest.clone().sub(HIP).normalize());
    torso.scale.set(1.12, 1, 0.82);
    this.body.add(torso);
    const hips = new THREE.Mesh(new THREE.SphereGeometry(0.16, 10, 8), dark);
    hips.position.copy(HIP).add(V(0, 0.03, 0));
    this.body.add(hips);
    for (const s of [-1, 1]) {
      const shoulder = V(s * 0.18, 1.4, 0.2);
      const elbow = V(s * 0.24, 1.14, 0.32);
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
    this.body.add(face, helmet);
    // orecchie da lupo sul casco: è pur sempre Lupo Ammaro
    for (const s of [-1, 1]) {
      const ear = new THREE.Mesh(new THREE.ConeGeometry(0.035, 0.09, 4), kit);
      ear.position.set(s * 0.07, 1.765, 0.27);
      ear.rotation.z = -s * 0.25;
      this.body.add(ear);
    }

    for (const side of [-1, 1]) {
      const leg = { thigh: limb(0.075, dark), shin: limb(0.052, skin), shoe: new THREE.Mesh(new THREE.BoxGeometry(0.08, 0.07, 0.25), white), crank: limb(0.014, metal), side };
      leg.shoe.castShadow = true;
      this.body.add(leg.thigh, leg.shin, leg.shoe, leg.crank);
      this.legs.push(leg);
    }
    this.pose();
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
    this.body.rotation.z += (lean - this.body.rotation.z) * Math.min(1, dt * 4);
    if (cadenceRpm > 0) this.pose();
  }
}
