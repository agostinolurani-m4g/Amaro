import { decodeEdge, type RoadsFile } from "./ground";

export interface RoadSample {
  x: number;
  y: number;
  z: number;
  /** Direzione di marcia, normalizzata. */
  dx: number;
  dz: number;
  gradePercent: number;
  tunnel: boolean;
}

/** Una strada da percorrere dall'inizio alla fine, unione dei tratti del grafo. */
export class RoadPath {
  readonly x: number[] = [];
  readonly y: number[] = [];
  readonly z: number[] = [];
  /** Distanza dall'inizio di ogni punto. */
  readonly d: number[] = [];
  readonly tunnel: boolean[] = [];
  /** Raggio di curva in metri, Infinity in rettilineo. */
  readonly radius: number[] = [];
  readonly length: number;

  constructor(file: RoadsFile, legs: [number, number][]) {
    for (const [index, reversed] of legs) {
      const raw = file.edges[index];
      const e = decodeEdge(raw);
      const n = e.x.length;
      const inTunnel = (i: number) => raw.tunnels.some(([a, b]) => i >= a && i <= b);
      for (let k = 0; k < n; k += 1) {
        const i = reversed ? n - 1 - k : k;
        if (k === 0 && this.x.length > 0) continue;
        this.x.push(e.x[i]);
        this.y.push(e.h[i]);
        this.z.push(e.z[i]);
        this.tunnel.push(inTunnel(i));
      }
    }
    let acc = 0;
    this.d.push(0);
    for (let i = 1; i < this.x.length; i += 1) {
      acc += Math.hypot(this.x[i] - this.x[i - 1], this.z[i] - this.z[i - 1]);
      this.d.push(acc);
    }
    this.length = acc;
    for (let i = 0; i < this.x.length; i += 1) {
      const a = Math.max(0, i - 2);
      const b = Math.min(this.x.length - 1, i + 2);
      const ax = this.x[i] - this.x[a];
      const az = this.z[i] - this.z[a];
      const bx = this.x[b] - this.x[i];
      const bz = this.z[b] - this.z[i];
      const turn = Math.abs(Math.atan2(ax * bz - az * bx, ax * bx + az * bz));
      const arc = (this.d[b] - this.d[a]) / 2;
      this.radius.push(turn > 0.02 && arc > 0 ? arc / turn : Infinity);
    }
  }

  indexAt(distance: number): number {
    let lo = 0;
    let hi = this.d.length - 2;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (this.d[mid] <= distance) lo = mid;
      else hi = mid - 1;
    }
    return lo;
  }

  private point(distance: number): [number, number, number, number] {
    const dist = Math.min(this.length, Math.max(0, distance));
    const i = this.indexAt(dist);
    const t = (dist - this.d[i]) / (this.d[i + 1] - this.d[i] || 1);
    return [
      this.x[i] + (this.x[i + 1] - this.x[i]) * t,
      this.y[i] + (this.y[i + 1] - this.y[i]) * t,
      this.z[i] + (this.z[i + 1] - this.z[i]) * t,
      i,
    ];
  }

  sample(distance: number): RoadSample {
    const [x, y, z, i] = this.point(distance);
    const from = Math.max(0, distance - 4);
    const to = Math.min(this.length, distance + 4);
    const a = this.point(from);
    const b = this.point(to);
    const dx = b[0] - a[0];
    const dz = b[2] - a[2];
    const l = Math.hypot(dx, dz) || 1;
    const g0 = Math.max(0, distance - 10);
    const g1 = Math.min(this.length, distance + 10);
    return {
      x,
      y,
      z,
      dx: dx / l,
      dz: dz / l,
      gradePercent: ((this.point(g1)[1] - this.point(g0)[1]) / (g1 - g0 || 1)) * 100,
      tunnel: this.tunnel[i],
    };
  }

  /** Metri di salita fra due distanze. */
  climbBetween(from: number, to: number): number {
    let up = 0;
    for (let i = this.indexAt(from) + 1; i < this.d.length && this.d[i] <= to; i += 1) {
      up += Math.max(0, this.y[i] - this.y[i - 1]);
    }
    return up;
  }

  /** Profilo leggero per i disegni: [distanza, quota]. */
  profile(from: number, to: number, count = 160): [number, number][] {
    return Array.from({ length: count + 1 }, (_, i) => {
      const d = from + ((to - from) * i) / count;
      return [d, this.point(d)[1]];
    });
  }
}
