import * as THREE from "three";
import type { Ground } from "./ground";
import type { RoadSample } from "./roadGraph";

export type CameraMode = "chase" | "front" | "drone";
export const CAMERA_MODES: CameraMode[] = ["chase", "front", "drone"];

/** Insegue il ciclista con un po' di ritardo; non va mai sotto terra né sopra il tetto delle gallerie. */
export class ChaseCamera {
  readonly camera = new THREE.PerspectiveCamera(58, 1, 0.3, 60000);
  mode: CameraMode = "chase";
  private readonly eye = new THREE.Vector3();
  private readonly look = new THREE.Vector3();
  private started = false;
  private time = 0;

  constructor(private readonly ground: Ground) {}

  reset() {
    this.started = false;
  }

  update(dt: number, s: RoadSample, ahead: RoadSample, speedMs: number) {
    this.time += dt;
    const eye = new THREE.Vector3();
    const look = new THREE.Vector3();
    const mode = s.tunnel && this.mode === "drone" ? "chase" : this.mode;
    if (mode === "chase") {
      const back = 5.2 + Math.min(2, speedMs * 0.09);
      eye.set(s.x - s.dx * back, s.y + 2.3, s.z - s.dz * back);
      look.set((s.x + ahead.x) / 2, (s.y + ahead.y) / 2 + 0.95, (s.z + ahead.z) / 2);
    } else if (mode === "front") {
      eye.set(s.x + s.dx * 5 - s.dz * 2.4, s.y + 1.5, s.z + s.dz * 5 + s.dx * 2.4);
      look.set(s.x, s.y + 1.05, s.z);
    } else {
      const a = this.time * 0.06;
      eye.set(s.x + Math.cos(a) * 42, s.y + 26, s.z + Math.sin(a) * 42);
      look.set(s.x, s.y + 2, s.z);
    }
    if (!s.tunnel) eye.y = Math.max(eye.y, this.ground.height(eye.x, eye.z, 7.7) + 1.2);
    if (!this.started) {
      this.eye.copy(eye);
      this.look.copy(look);
      this.started = true;
    } else {
      // da fermi l'attesa è morbida, in discesa la camera resta agganciata
      const k = 1 - Math.exp(-dt * (mode === "drone" ? 2 : 3.5 + speedMs * 0.35));
      this.eye.lerp(eye, k);
      this.look.lerp(look, 1 - Math.exp(-dt * (4 + speedMs * 0.35)));
    }
    this.camera.position.copy(this.eye);
    this.camera.lookAt(this.look);
  }
}
