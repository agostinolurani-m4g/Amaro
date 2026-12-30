import * as THREE from "three";
import { approachSpeed, cornerSpeed, stepSpeed } from "../../shared/engine/worldPhysics.mjs";
import { draftSaving, PACERS, pacerWatts } from "../../shared/engine/worldPack.mjs";
import { ghostDistance, type WorldRecord } from "../lib/worldProgress";
import { Rider } from "./rider";
import type { RoadPath } from "./roadGraph";

/** Dove pedala il ciclista: metri a destra della mezzeria. */
export const SIDE_M = 1.5;
/** Corsie libere per chi ci affianca, dalla preferita in giù. Tutte nella metà destra. */
const LANES = [SIDE_M, 2.35, 0.65, 3.0];
/** Più lontani di così non si disegnano. */
const DRAW_M = 400;
const LABEL_M = 130;
/** Il branco rallenta oltre questo distacco e riparte sotto il secondo. */
const WAIT_FROM_M = 150;
const WAIT_UNTIL_M = 110;

export function css(color: number): string {
  return `#${color.toString(16).padStart(6, "0")}`;
}

/** Limite di velocità per le curve davanti, se ce ne sono. */
export function cornerLimit(path: RoadPath, distance: number): number {
  let limit = Infinity;
  for (let i = path.indexAt(distance); i < path.d.length && path.d[i] < distance + 90; i += 1) {
    if (path.radius[i] < 200) {
      limit = Math.min(limit, approachSpeed(cornerSpeed(path.radius[i]), path.d[i] - distance));
    }
  }
  return limit;
}

/** Mette un ciclista sulla strada, con la piega in curva. */
export function placeRider(rider: Rider, path: RoadPath, distance: number, lane: number, speed: number, dt: number, cadence: number) {
  const s = path.sample(distance);
  const ahead = path.sample(distance + 14);
  const turn = Math.atan2(s.dx * ahead.dz - s.dz * ahead.dx, s.dx * ahead.dx + s.dz * ahead.dz) / 14;
  const lean = Math.max(-0.5, Math.min(0.5, Math.atan((speed * speed * turn) / 9.81)));
  rider.group.position.set(s.x - s.dz * lane, s.y, s.z + s.dx * lane);
  rider.group.rotation.set(-Math.atan(s.gradePercent / 100), Math.atan2(s.dx, s.dz), 0, "YXZ");
  rider.update(dt, speed, cadence, lean);
}

/** Etichetta a grandezza fissa sullo schermo, sempre leggibile. */
function nameTag(name: string, detail: string, color: string): THREE.Sprite {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 104;
  const g = c.getContext("2d")!;
  g.fillStyle = "rgba(40,6,30,0.82)";
  g.beginPath();
  g.roundRect(4, 4, 248, 96, 18);
  g.fill();
  g.fillStyle = color;
  g.fillRect(20, 88, 216, 8);
  g.fillStyle = "#ffffff";
  g.textAlign = "center";
  g.textBaseline = "middle";
  g.font = '700 40px "Space Grotesk", sans-serif';
  g.fillText(name, 128, 34, 232);
  g.font = '500 30px "Space Grotesk", sans-serif';
  g.fillText(detail, 128, 68, 232);
  const map = new THREE.CanvasTexture(c);
  map.colorSpace = THREE.SRGBColorSpace;
  const sprite = new THREE.Sprite(
    new THREE.SpriteMaterial({ map, sizeAttenuation: false, fog: false, depthTest: false, depthWrite: false, transparent: true }),
  );
  sprite.scale.set(0.135, 0.055, 1);
  sprite.renderOrder = 5;
  return sprite;
}

interface Companion {
  rider: Rider;
  tag: THREE.Sprite;
  distance: number;
  speed: number;
  lane: number;
  target: number;
  cadence: number;
  waiting: boolean;
}

interface Pacer extends Companion {
  spec: (typeof PACERS)[number];
}

export interface PackOptions {
  pacers: boolean;
  ghost: WorldRecord | null;
}

/** Il branco e il fantasma del record: stanno sulla stessa strada del ciclista. */
export class Companions {
  readonly group = new THREE.Group();
  private readonly pacers: Pacer[] = [];
  private readonly ghost: (Companion & { record: WorldRecord }) | null = null;
  private readonly tmp = new THREE.Vector3();

  constructor(
    private readonly path: RoadPath,
    private readonly startM: number,
    { pacers, ghost }: PackOptions,
  ) {
    if (pacers) {
      for (const spec of PACERS) {
        const c = this.companion(
          new Rider({ jersey: css(spec.color), accent: "#ffffff" }),
          nameTag(spec.name, `${spec.wkg.toFixed(1).replace(".", ",")} W/kg`, css(spec.color)),
        );
        this.pacers.push({ ...c, spec });
      }
    }
    if (ghost) {
      const c = this.companion(new Rider({ ghost: true }), nameTag("Il tuo record", "fantasma", "#dcefff"));
      this.ghost = { ...c, record: ghost };
    }
    this.reset(startM + 2);
  }

  private companion(rider: Rider, tag: THREE.Sprite): Companion {
    this.group.add(rider.group, tag);
    return { rider, tag, distance: 0, speed: 0, lane: SIDE_M, target: SIDE_M, cadence: 0, waiting: false };
  }

  /** Il branco riparte poco davanti al ciclista, affiancato. */
  reset(playerM: number) {
    for (const [i, p] of this.pacers.entries()) {
      p.distance = Math.min(this.stopM(i), playerM + 6);
      p.speed = 0;
      p.waiting = false;
      p.lane = p.target = LANES[i];
    }
    if (this.ghost) this.ghost.distance = playerM;
  }

  /** All'arrivo si fermano in fila, senza montarsi addosso. */
  private stopM(i: number): number {
    return this.path.length - 1 - i * 2.5;
  }

  get waiting(): boolean {
    return this.pacers.some((p) => p.waiting);
  }

  /** Quanta aria risparmia il ciclista stando a ruota di qualcuno del branco. */
  draft(playerM: number, speedMs: number): number {
    let best = 0;
    for (const p of this.pacers) best = Math.max(best, draftSaving(p.distance - playerM, speedMs));
    return best;
  }

  step(h: number, playerM: number, playerSpeed: number, riderKg: number) {
    for (const [i, p] of this.pacers.entries()) {
      const s = this.path.sample(p.distance);
      const gap = p.distance - playerM;
      p.waiting = gap > (p.waiting ? WAIT_UNTIL_M : WAIT_FROM_M);
      const limit = Math.min(cornerLimit(this.path, p.distance), p.waiting ? playerSpeed * 0.7 : Infinity);
      // mentre aspettano spingono solo quanto spinge chi sta arrivando
      const ease = p.waiting ? Math.min(1, playerSpeed / 3) : 1;
      p.speed = stepSpeed(
        p.speed,
        {
          watts: pacerWatts(p.spec, s.gradePercent, riderKg) * ease,
          gradePercent: s.gradePercent,
          riderKg,
          elevationM: s.y,
          limitMs: Number.isFinite(limit) ? limit : undefined,
        },
        h,
      );
      p.distance = Math.min(this.stopM(i), p.distance + p.speed * h);
      p.cadence = p.speed < 0.3 || p.distance >= this.stopM(i) ? 0 : s.gradePercent > 7 ? 74 : 86;
    }
  }

  /** Posizione del fantasma al tempo dato. */
  haunt(seconds: number, dt: number) {
    const g = this.ghost;
    if (!g) return;
    const next = this.startM + Math.max(2, ghostDistance(g.record, seconds));
    if (dt > 0) {
      g.speed = Math.max(0, Math.min(25, (next - g.distance) / dt));
      g.cadence = g.speed > 0.3 ? 84 : 0;
    }
    g.distance = next;
  }

  /** Sposta ognuno nella prima corsia libera, senza salti. */
  private keepApart(playerM: number, dt: number) {
    const taken = [{ distance: playerM, lane: SIDE_M }];
    const all: Companion[] = this.ghost ? [...this.pacers, this.ghost] : this.pacers;
    for (const c of all) {
      const free = (lane: number, margin: number) =>
        taken.every((o) => Math.abs(o.distance - c.distance) > margin || Math.abs(o.lane - lane) > 0.6);
      if (free(SIDE_M, 5)) c.target = SIDE_M;
      else if (!free(c.target, 3.5)) c.target = LANES.find((l) => free(l, 3.5)) ?? c.target;
      const move = c.target - c.lane;
      c.lane += Math.sign(move) * Math.min(Math.abs(move), dt * 1.4);
      taken.push({ distance: c.distance, lane: c.target });
    }
  }

  draw(dt: number, playerM: number, moving: boolean, camera: THREE.PerspectiveCamera, width: number, height: number) {
    this.keepApart(playerM, dt);
    const all: Companion[] = this.ghost ? [...this.pacers, this.ghost] : this.pacers;
    const tags: { c: Companion; x: number; y: number; far: number }[] = [];
    camera.updateMatrixWorld();
    const px = height / (2 * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)));
    for (const c of all) {
      const near = Math.abs(c.distance - playerM) < DRAW_M;
      c.rider.group.visible = near;
      c.tag.visible = false;
      if (!near) continue;
      placeRider(c.rider, this.path, c.distance, c.lane, moving ? c.speed : 0, moving ? dt : 0, moving ? c.cadence : 0);
      c.tag.position.copy(c.rider.group.position);
      c.tag.position.y += 2.05;
      const far = c.tag.position.distanceTo(camera.position);
      // il fantasma addosso al ciclista non serve nominarlo
      if (far > LABEL_M || this.path.sample(c.distance).tunnel || (c === this.ghost && Math.abs(c.distance - playerM) < 4)) continue;
      this.tmp.copy(c.tag.position).project(camera);
      if (this.tmp.z > 1 || this.tmp.z < 0 || Math.abs(this.tmp.x) > 1.2) continue;
      tags.push({ c, far, x: ((this.tmp.x + 1) / 2) * width, y: ((1 - this.tmp.y) / 2) * height });
    }
    // le etichette che si toccherebbero si impilano, la più vicina resta al suo posto
    tags.sort((a, b) => a.far - b.far);
    const placed: { x: number; bottom: number }[] = [];
    for (const t of tags) {
      const w = t.c.tag.scale.x * px;
      const h = t.c.tag.scale.y * px;
      let bottom = t.y;
      for (let again = true; again; ) {
        again = false;
        for (const p of placed) {
          if (Math.abs(p.x - t.x) < w + 2 && bottom > p.bottom - h - 2 && bottom - h - 2 < p.bottom) {
            bottom = p.bottom - h - 3;
            again = true;
          }
        }
      }
      placed.push({ x: t.x, bottom });
      t.c.tag.center.set(0.5, (bottom - t.y) / h);
      t.c.tag.visible = true;
    }
  }
}
