import * as THREE from "three";
import { stepSpeed } from "../../shared/engine/worldPhysics.mjs";
import { ghostDistance, type WorldRecord } from "../lib/worldProgress";
import { CAMERA_MODES, ChaseCamera, type CameraMode } from "./camera";
import { loadWorld, pathFor, VALTELLINA, type Place, type WorldRoute } from "./data";
import { Ground, type RoadsFile } from "./ground";
import { Members, type NearbyMember } from "./others";
import { Companions, cornerLimit, placeRider, SIDE_M, type PackOptions } from "./pack";
import { Rider, type RiderLook } from "./rider";
import { buildRoads, buildRouteDecor } from "./road";
import type { RoadPath } from "./roadGraph";
import { buildLakes, buildVerge, buildVillage } from "./scatter";
import { Terrain } from "./terrain";

export type Light = "enrosadira" | "giorno";

const LIGHTS = {
  enrosadira: { top: 0x3b3a78, mid: 0xe07a94, low: 0xffc79a, fog: 0xc98a9c, sun: 0xffa27a, sunPower: 3.1, sky: 0xbc98cc, earth: 0x8c646c, ambient: 2.15, fill: 0x9c8ce0, fillPower: 0.8, windows: 0.9, elevation: 14, azimuth: 235 },
  giorno: { top: 0x3f7fc4, mid: 0x9cc7e6, low: 0xe3eef2, fog: 0xb4cddd, sun: 0xfff0d8, sunPower: 3.2, sky: 0xcfe4f7, earth: 0x7d7a62, ambient: 1.8, fill: 0xbcd4f4, fillPower: 0.45, windows: 0, elevation: 48, azimuth: 160 },
} as const;

const QUALITY = [
  { pixelRatio: 1, trees: 17, shadows: false },
  { pixelRatio: 1.25, trees: 12, shadows: true },
  { pixelRatio: 2, trees: 9.5, shadows: true },
];

export interface RideInput {
  watts: number;
  cadence: number;
  riderKg: number;
}

export interface RideState {
  /** Metri dalla partenza del percorso, anche per chi si è unito a metà strada. */
  distanceM: number;
  /** Metri pedalati davvero. */
  riddenM: number;
  leftM: number;
  speedMs: number;
  gradePercent: number;
  elevationM: number;
  climbedM: number;
  finished: boolean;
  tunnel: boolean;
  fps: number;
  /** Secondi di pedalata nel mondo, dalla prima pedalata; fermi in pausa e all'arrivo. */
  timeS: number;
  /** Quota di aria risparmiata a ruota, 0–0,3. */
  draft: number;
  /** I compagni rallentano per aspettare. */
  waiting: boolean;
  /** Distacco dal record nello stesso punto: positivo = sei in ritardo. */
  recordDeltaS: number | null;
  /** Metri dall'inizio della strada (non del percorso): è la posizione che si manda agli altri soci. */
  positionM: number;
  /** I soci più vicini sulla stessa strada. */
  members: NearbyMember[];
}

export interface SceneOptions extends PackOptions {
  look: RiderLook;
  /** Metri dall'inizio della strada da cui partire, per raggiungere un altro socio. */
  joinM?: number | null;
}

export class WorldScene {
  readonly path: RoadPath;
  readonly startM: number;
  /** Letti a ogni fotogramma: la pagina li aggiorna quando arrivano i dati del rullo. */
  input: RideInput = { watts: 0, cadence: 0, riderKg: 70 };
  running = false;

  private readonly renderer: THREE.WebGLRenderer;
  private readonly scene = new THREE.Scene() as THREE.Scene & { fog: THREE.FogExp2 };
  private readonly chase: ChaseCamera;
  private readonly rider: Rider;
  private readonly companions: Companions;
  /** Gli altri soci: la pagina li aggiorna con le risposte del server. */
  readonly members = new Members();
  private readonly record: WorldRecord | null;
  /** Parziali [metri dalla partenza, secondi] della pedalata in corso. */
  readonly splits: [number, number][] = [];
  private clock = 0;
  private rolling = false;
  private draft = 0;
  private idle = 0;
  /** L'ultimo fotogramma disegnato: diverso da `last` quando la strada scorre senza disegnare. */
  private drawn = 0;
  private readonly terrain: Terrain;
  private readonly sun: THREE.DirectionalLight;
  private readonly labels: THREE.Sprite[] = [];
  private readonly resizer: ResizeObserver;
  private verge: THREE.Group | null = null;
  private distance: number;
  /** Strada non pedalata da chi si unisce a metà. */
  private skipped = 0;
  private speed = 0;
  private climbed = 0;
  private finished = false;
  private last = 0;
  private frame = 0;
  private quality = 2;
  private fps = 60;
  private slowFor = 0;
  private disposed = false;

  static async create(host: HTMLElement, route: WorldRoute, light: Light, options: SceneOptions): Promise<WorldScene> {
    const data = await loadWorld(route.region);
    const ground = new Ground(data.roads, data.terrain, data.cover);
    const { path, startM } = pathFor(data.roads, route);
    let fail: (reason: Error) => void = () => undefined;
    const failed = new Promise<never>((_, reject) => {
      fail = reject;
    });
    const terrain = new Terrain(ground, data, QUALITY[2].trees, (m) => fail(new Error(m)));
    let world: WorldScene;
    try {
      world = new WorldScene(host, route, light, ground, path, startM, terrain, data.roads, options);
    } catch (e) {
      terrain.dispose();
      throw e;
    }
    world.scene.add(buildRoads(data.roads), buildVillage(data.places, ground, LIGHTS[light].windows), buildLakes(data.places));
    world.verge = buildVerge(path, startM, ground);
    world.scene.add(world.verge);
    world.addLabels(data.places.places, ground);
    try {
      world.prepare();
      await Promise.race([terrain.ready, failed]);
    } catch (e) {
      world.dispose();
      throw e;
    }
    world.start();
    return world;
  }

  private constructor(
    private readonly host: HTMLElement,
    route: WorldRoute,
    light: Light,
    ground: Ground,
    path: RoadPath,
    startM: number,
    terrain: Terrain,
    roads: RoadsFile,
    options: SceneOptions,
  ) {
    this.rider = new Rider(options.look);
    this.companions = new Companions(path, startM, options);
    this.record = options.ghost;
    this.path = path;
    this.startM = startM;
    this.distance = startM + 2;
    if (options.joinM != null) this.place(options.joinM);
    this.terrain = terrain;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, reversedDepthBuffer: true, powerPreference: "high-performance" });
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.05;
    this.renderer.shadowMap.enabled = true;
    host.appendChild(this.renderer.domElement);
    this.chase = new ChaseCamera(ground);

    const l = LIGHTS[light];
    this.scene.fog = new THREE.FogExp2(l.fog, light === "giorno" ? 0.000045 : 0.00006);
    // le mappe delle singole salite finiscono a 7 km: la foschia ne nasconde il bordo
    if (route.region !== VALTELLINA) this.scene.fog.density = 0.00019;
    this.scene.add(new THREE.HemisphereLight(l.sky, l.earth, l.ambient));
    const dir = new THREE.Vector3().setFromSphericalCoords(
      1,
      THREE.MathUtils.degToRad(90 - l.elevation),
      THREE.MathUtils.degToRad(180 - l.azimuth),
    );
    // luce di riempimento opposta al sole: i versanti in ombra e il ciclista restano leggibili
    const fill = new THREE.DirectionalLight(l.fill, l.fillPower);
    fill.position.set(-dir.x, 0.55, -dir.z);
    this.scene.add(fill);
    this.sun = new THREE.DirectionalLight(l.sun, l.sunPower);
    this.sun.userData.dir = dir;
    this.sun.castShadow = true;
    this.sun.shadow.mapSize.set(1024, 1024);
    const cam = this.sun.shadow.camera;
    cam.left = cam.bottom = -14;
    cam.right = cam.top = 14;
    cam.near = 1;
    cam.far = 120;
    this.sun.shadow.normalBias = 0.05;
    this.scene.add(this.sun, this.sun.target, this.sky(l, dir), terrain.group, this.rider.group);
    this.scene.add(buildRouteDecor(path, startM, route.finish, roads), this.companions.group);

    this.resizer = new ResizeObserver(() => this.resize());
    this.resizer.observe(host);
    this.resize();
  }

  private sky(l: (typeof LIGHTS)[Light], sun: THREE.Vector3): THREE.Mesh {
    const mesh = new THREE.Mesh(
      new THREE.SphereGeometry(100, 32, 20),
      new THREE.ShaderMaterial({
        side: THREE.BackSide,
        depthTest: false,
        depthWrite: false,
        uniforms: {
          top: { value: new THREE.Color(l.top) },
          mid: { value: new THREE.Color(l.mid) },
          low: { value: new THREE.Color(l.low) },
          glow: { value: new THREE.Color(l.sun) },
          sun: { value: sun },
        },
        vertexShader:
          "varying vec3 vDir; void main(){ vDir = position; gl_Position = projectionMatrix * vec4(mat3(viewMatrix) * position, 1.0); }",
        fragmentShader: `varying vec3 vDir; uniform vec3 top, mid, low, glow, sun;
          float h2(vec2 p){ p = fract(p * vec2(0.1031, 0.1137)); p += dot(p, p.yx + 33.33); return fract((p.x + p.y) * p.x); }
          float n2(vec2 p){ vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
            return mix(mix(h2(i), h2(i + vec2(1, 0)), f.x), mix(h2(i + vec2(0, 1)), h2(i + vec2(1, 1)), f.x), f.y); }
          float clouds(vec2 p){ return n2(p) * 0.5 + n2(p * 2.1 + 7.0) * 0.27 + n2(p * 4.3 + 3.0) * 0.15 + n2(p * 9.0) * 0.08; }
          void main(){
            vec3 d = normalize(vDir);
            vec3 c = mix(low, mid, smoothstep(-0.02, 0.2, d.y));
            c = mix(c, top, smoothstep(0.15, 0.75, d.y));
            float s = max(0.0, dot(d, sun));
            c += glow * (pow(s, 12.0) * 0.25 + pow(s, 900.0) * 2.0);
            if (d.y > 0.02) {
              // velature alte, stirate dal vento e accese verso il sole
              vec2 p = d.xz / (d.y + 0.12) * vec2(1.1, 2.0) + 40.0;
              float k = smoothstep(0.5, 0.8, clouds(p)) * smoothstep(0.03, 0.22, d.y) * 0.62;
              c = mix(c, mix(mid, vec3(1.0), 0.55) + glow * (0.12 + 0.35 * pow(s, 4.0)), k);
            }
            gl_FragColor = vec4(c, 1.0);
            #include <tonemapping_fragment>
            #include <colorspace_fragment>
          }`,
      }),
    );
    mesh.renderOrder = -1;
    mesh.frustumCulled = false;
    return mesh;
  }

  /** Nomi delle cime vere, visibili solo se nulla le copre. */
  private addLabels(places: Place[], ground: Ground) {
    for (const p of places) {
      if (p.type !== "peak") continue;
      const c = document.createElement("canvas");
      c.width = 512;
      c.height = 112;
      const g = c.getContext("2d")!;
      g.textAlign = "center";
      g.fillStyle = "#ffffff";
      g.shadowColor = "rgba(58,10,42,0.9)";
      g.shadowBlur = 10;
      g.font = '600 40px "Space Grotesk", sans-serif';
      g.fillText(p.name, 256, 42, 500);
      g.font = '500 30px "Space Grotesk", sans-serif';
      g.fillText(p.ele ? `${Math.round(p.ele)} m` : "", 256, 82);
      const map = new THREE.CanvasTexture(c);
      map.colorSpace = THREE.SRGBColorSpace;
      const sprite = new THREE.Sprite(new THREE.SpriteMaterial({ map, sizeAttenuation: false, fog: false, depthWrite: false, transparent: true }));
      sprite.scale.set(0.34, 0.0744, 1);
      sprite.center.set(0.5, 0);
      sprite.position.set(p.x, Math.max(p.ele ?? 0, ground.raw(p.x, p.z)) + 60, p.z);
      this.labels.push(sprite);
      this.scene.add(sprite);
    }
  }

  private resize() {
    const w = Math.max(1, this.host.clientWidth);
    const h = Math.max(1, this.host.clientHeight);
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, QUALITY[this.quality].pixelRatio));
    this.renderer.setSize(w, h);
    this.chase.camera.aspect = w / h;
    this.chase.camera.updateProjectionMatrix();
  }

  private setQuality(level: number) {
    this.quality = level;
    const q = QUALITY[level];
    this.sun.castShadow = q.shadows;
    this.terrain.setTreeSpacing(q.trees);
    if (level === 0 && this.verge) this.verge.visible = false;
    this.resize();
  }

  /** Costruisce tutta la valle prima di mostrare il primo fotogramma. */
  private prepare() {
    const s = this.path.sample(this.distance);
    this.terrain.update(s.x, s.z, this.path.sample(this.distance + 120), Infinity);
  }

  private start() {
    this.last = this.drawn = performance.now();
    const loop = (now: number) => {
      if (this.disposed) return;
      this.frame = requestAnimationFrame(loop);
      const dt = Math.min(1.5, (now - this.last) / 1000);
      this.last = now;
      this.advance(dt);
      const sinceDraw = Math.min(1.5, (now - this.drawn) / 1000);
      this.drawn = now;
      this.draw(sinceDraw);
      this.watchSpeed(sinceDraw);
    };
    this.frame = requestAnimationFrame(loop);
    // a finestra nascosta i fotogrammi si fermano, ma la strada deve continuare a scorrere
    this.idle = window.setInterval(() => {
      const now = performance.now();
      if (now - this.last < 500) return;
      const dt = Math.min(1.5, (now - this.last) / 1000);
      this.last = now;
      this.advance(dt);
    }, 500);
  }

  /** Se la scheda grafica non regge, si scende di qualità; non si risale, per non oscillare. */
  private watchSpeed(dt: number) {
    if (dt <= 0 || dt > 0.5) return;
    this.fps += (1 / dt - this.fps) * 0.03;
    // sotto i 30: a batteria molti portatili si fermano a 30 per scelta, non per fatica
    this.slowFor = this.fps < 26 ? this.slowFor + dt : 0;
    if (this.slowFor > 4 && this.quality > 0) {
      this.slowFor = 0;
      this.fps = 60;
      this.setQuality(this.quality - 1);
    }
  }

  private advance(dt: number) {
    // gli altri soci pedalano anche se qui si è fermi
    this.members.step(dt);
    if (!this.running || this.finished) {
      this.speed = this.finished ? Math.max(0, this.speed - dt * 3) : 0;
      // chi è rimasto indietro finisce di salire e arriva
      if (this.running && this.finished && this.rolling) {
        for (let left = dt; left > 1e-6; left -= 0.1) {
          this.companions.step(Math.min(0.1, left), this.distance, 3, this.input.riderKg);
        }
      }
      return;
    }
    this.rolling ||= this.input.watts > 0;
    let left = dt;
    while (left > 1e-6) {
      const h = Math.min(0.1, left);
      left -= h;
      const s = this.path.sample(this.distance);
      const limit = cornerLimit(this.path, this.distance);
      // i compagni e il cronometro partono con la prima pedalata
      if (this.rolling) this.companions.step(h, this.distance, this.speed, this.input.riderKg);
      this.draft = Math.max(this.companions.draft(this.distance, this.speed), this.members.draft(this.distance, this.speed));
      this.speed = stepSpeed(
        this.speed,
        {
          watts: this.input.watts,
          gradePercent: s.gradePercent,
          riderKg: this.input.riderKg,
          elevationM: s.y,
          draft: this.draft,
          limitMs: Number.isFinite(limit) ? limit : undefined,
        },
        h,
      );
      const next = Math.min(this.path.length - 8, this.distance + this.speed * h);
      this.climbed += Math.max(0, this.path.sample(next).y - s.y);
      this.distance = next;
      if (this.rolling) this.clock += h;
      this.finished = next >= this.path.length - 8;
      const last = this.splits[this.splits.length - 1];
      if (this.rolling && (!last || this.clock - last[1] >= 5 || this.finished)) {
        this.splits.push([next - this.startM, this.clock]);
      }
      if (this.finished) break;
    }
  }

  private draw(dt: number) {
    const s = this.path.sample(this.distance);
    const ahead = this.path.sample(this.distance + 14);
    const far = this.path.sample(this.distance + 120);
    // si pedala sulla destra
    const side = SIDE_M;
    const pose = { ...s, x: s.x - s.dz * side, z: s.z + s.dx * side };
    placeRider(this.rider, this.path, this.distance, side, this.speed, dt, this.running ? this.input.cadence : 0);

    const dir = this.sun.userData.dir as THREE.Vector3;
    this.sun.target.position.set(pose.x, pose.y, pose.z);
    this.sun.position.copy(this.sun.target.position).addScaledVector(dir, 60);

    this.chase.update(dt, pose, { ...ahead, x: ahead.x - ahead.dz * side, z: ahead.z + ahead.dx * side }, this.speed);
    this.terrain.update(s.x, s.z, far);
    for (const label of this.labels) {
      const d = label.position.distanceTo(this.chase.camera.position);
      label.visible = !s.tunnel && d > 1500 && d < 24000;
    }
    // erba e sassi: oltre qualche centinaio di metri sono più piccoli di un pixel
    if (this.verge) {
      for (const o of this.verge.children) {
        const sphere = (o as THREE.InstancedMesh).boundingSphere!;
        o.visible = sphere.center.distanceTo(this.chase.camera.position) < sphere.radius + 260;
      }
    }
    this.companions.haunt(this.clock, this.running && !this.finished ? dt : 0);
    const guests = this.members.guests(this.distance, this.path.length - 1);
    this.companions.draw(dt, this.distance, this.running, this.chase.camera, this.host.clientWidth, this.host.clientHeight, guests);
    this.renderer.render(this.scene, this.chase.camera);
  }

  get state(): RideState {
    const s = this.path.sample(this.distance);
    return {
      distanceM: this.distance - this.startM,
      riddenM: this.distance - this.startM - this.skipped,
      leftM: Math.max(0, this.path.length - 8 - this.distance),
      speedMs: this.speed,
      gradePercent: s.gradePercent,
      elevationM: s.y,
      climbedM: this.climbed,
      finished: this.finished,
      tunnel: s.tunnel,
      fps: Math.round(this.fps),
      timeS: this.clock,
      draft: this.draft,
      waiting: this.companions.waiting,
      recordDeltaS: this.recordDelta(),
      positionM: this.distance,
      members: this.members.list(this.distance),
    };
  }

  /** Quanto prima o dopo del record si è arrivati qui. */
  private recordDelta(): number | null {
    const record = this.record;
    const meters = this.distance - this.startM;
    if (!record || !this.rolling || meters < 20) return null;
    let lo = 0;
    let hi = record.seconds;
    for (let i = 0; i < 24; i += 1) {
      const mid = (lo + hi) / 2;
      if (ghostDistance(record, mid) < meters) lo = mid;
      else hi = mid;
    }
    return this.clock - hi;
  }

  nextCamera(): CameraMode {
    this.chase.mode = CAMERA_MODES[(CAMERA_MODES.indexOf(this.chase.mode) + 1) % CAMERA_MODES.length];
    this.chase.reset();
    return this.chase.mode;
  }

  private place(positionM: number) {
    const from = this.startM + 2;
    this.distance = Math.max(from, Math.min(this.path.length - 60, positionM));
    this.skipped = this.distance - from;
    this.companions.reset(this.distance);
  }

  /** Prima di partire: si mette dove sta pedalando un altro socio. */
  joinAt(positionM: number) {
    if (this.rolling) return;
    this.place(positionM);
    this.chase.reset();
  }

  /** Solo per le prove in sviluppo: salta a un punto del percorso, volendo anche nel tempo. */
  jumpTo(distanceM: number, seconds?: number) {
    this.distance = Math.min(this.path.length - 10, this.startM + Math.max(2, distanceM));
    this.finished = false;
    if (seconds != null) {
      this.clock = seconds;
      this.rolling = true;
    }
    this.companions.reset(this.distance);
    this.companions.haunt(this.clock, 0);
    this.chase.reset();
  }

  dispose() {
    this.disposed = true;
    cancelAnimationFrame(this.frame);
    window.clearInterval(this.idle);
    this.resizer.disconnect();
    this.terrain.dispose();
    this.members.dispose();
    this.scene.traverse((o) => {
      const mesh = o as THREE.Mesh;
      mesh.geometry?.dispose();
      for (const m of [mesh.material].flat()) {
        if (!m) continue;
        (m as THREE.MeshLambertMaterial).map?.dispose();
        m.dispose();
      }
    });
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }
}
