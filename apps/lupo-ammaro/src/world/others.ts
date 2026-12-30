import { draftSaving } from "../../shared/engine/worldPack.mjs";
import { nearest, stepRoster, syncRoster } from "../../shared/engine/worldTogether.mjs";
import type { MemberPresence } from "../lib/worldTogether";
import { JERSEYS } from "../lib/worldProgress";
import { css, disposeTag, nameTag, SIDE_M, type Companion } from "./pack";
import { Rider } from "./rider";

export interface NearbyMember {
  id: string;
  name: string;
  /** Positivo = davanti. */
  gapM: number;
}

/** Costruire un ciclista costa qualche decina di ms: se arrivano in tanti entrano uno alla volta. */
const BUILD_EVERY_S = 0.3;

interface Guest extends Companion {
  /** Quando è entrato in scena: la dissolvenza parte da qui. */
  born: number;
  jersey: string;
  name: string;
}

const now = () => performance.now() / 1000;
const jerseyOf = (id: string) => JERSEYS.find((j) => j.id === id) ?? JERSEYS[0];

/** Gli altri soci sulla stessa strada. I ciclisti si riusano; al massimo se ne disegnano 12. */
export class Members {
  private readonly roster: Parameters<typeof stepRoster>[0] = new Map();
  private readonly drawn = new Map<string, Guest>();
  private spare: { jersey: string; rider: Rider }[] = [];
  private builtAt = -Infinity;

  update(list: MemberPresence[]) {
    syncRoster(this.roster, list, now());
  }

  /** Scelta spenta o uscita: via tutti. */
  clear() {
    this.roster.clear();
  }

  step(dt: number) {
    stepRoster(this.roster, now(), dt);
  }

  draft(playerM: number, speedMs: number): number {
    let best = 0;
    for (const m of this.roster.values()) {
      if (m.opacity > 0.5) best = Math.max(best, draftSaving(m.track.pos - playerM, speedMs));
    }
    return best;
  }

  list(playerM: number, max = 4): NearbyMember[] {
    return nearest(this.roster, playerM, max, Infinity)
      .filter((m) => !m.gone)
      .map((m) => ({ id: m.id, name: m.name, gapM: m.track.pos - playerM }));
  }

  /** I ciclisti da disegnare adesso, aggiornati. */
  guests(playerM: number, endM: number): Companion[] {
    const near = nearest(this.roster, playerM);
    const keep = new Set(near.map((m) => m.id));
    for (const [id, g] of this.drawn) {
      const m = this.roster.get(id);
      if (!keep.has(id) || !m || m.jersey !== g.jersey || m.name !== g.name) this.release(id, g);
    }
    const time = now();
    // `near` va dal più vicino: è anche l'ordine d'ingresso
    return near.flatMap((m) => {
      let g = this.drawn.get(m.id);
      if (!g) {
        if (time - this.builtAt < BUILD_EVERY_S) return [];
        this.builtAt = time;
        const jersey = jerseyOf(m.jersey);
        const at = this.spare.findIndex((s) => s.jersey === m.jersey);
        const rider = at >= 0 ? this.spare.splice(at, 1)[0].rider : new Rider({ jersey: css(jersey.color), accent: css(jersey.accent) });
        g = {
          rider,
          tag: nameTag(m.name, "socio Amaro", css(jersey.color)),
          distance: 0,
          speed: 0,
          lane: SIDE_M,
          target: SIDE_M,
          back: 0,
          shift: 0,
          cadence: 0,
          waiting: false,
          live: true,
          fresh: true,
          opacity: 0,
          born: time,
          jersey: m.jersey,
          name: m.name,
        };
        this.drawn.set(m.id, g);
      }
      g.distance = Math.min(m.track.pos, endM);
      g.speed = m.track.pos < endM ? m.track.speed : 0;
      g.cadence = g.speed > 0.4 ? 82 : 0;
      g.opacity = Math.min(m.opacity, time - g.born);
      return [g];
    });
  }

  private release(id: string, g: Guest) {
    g.rider.group.removeFromParent();
    g.tag.removeFromParent();
    disposeTag(g.tag);
    if (this.spare.length < 12) this.spare.push({ jersey: g.jersey, rider: g.rider });
    else g.rider.dispose();
    this.drawn.delete(id);
  }

  dispose() {
    for (const [id, g] of this.drawn) this.release(id, g);
    for (const s of this.spare) s.rider.dispose();
    this.spare = [];
    this.roster.clear();
  }
}
