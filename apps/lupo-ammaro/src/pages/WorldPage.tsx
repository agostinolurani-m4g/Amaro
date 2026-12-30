import "../lib/worldFont";
import { useEffect, useState } from "react";
import { Alert, Card, Metric, PageHeader, Switch } from "../components/ui";
import { WorldOnRoad, WorldTogether } from "./WorldTogether";
import { PACERS } from "../../shared/engine/worldPack.mjs";
import { steadySpeed } from "../../shared/engine/worldPhysics.mjs";
import { isClimbWorkout, isSimWorkout } from "../lib/climbModel";
import { flattenWorkout, formatClock } from "../lib/workoutEngine";
import { JERSEYS, loadWorldProgress, selectJersey, type WorldProgress } from "../lib/worldProgress";
import { fetchOnline, leavePresence, loadTogether, saveTogether, type OnlineMember } from "../lib/worldTogether";
import { hasMap, loadRoads, pathFor, profileSpan, ROUTE_GROUPS, WORLD_ROUTES, type WorldRoute } from "../world/data";
import { css } from "../world/pack";
import type { Light } from "../world/scene";
import type { Workout } from "../types";
import "../styles/world.css";

export interface WorldChoice {
  route: WorldRoute;
  light: Light;
  /** Quanto della pendenza vera si sente sul rullo, 0–1. */
  realism: number;
  demo: boolean;
  /** I compagni di pedalata. */
  pack: boolean;
  /** Farsi vedere dagli altri soci e vederli. */
  together: boolean;
  /** Il socio da raggiungere: si parte da dove sta pedalando lui. */
  join: { id: string; name: string; positionM: number } | null;
  /** Allenamento a watt da seguire in ERG; null = salita libera. */
  workout: Workout | null;
}

interface WorldPageProps {
  connected: boolean;
  riderKg: number;
  /** L'allenamento selezionato nell'app, se c'è. */
  workout?: Workout | null;
  onConnect: () => void;
  onStart: (choice: WorldChoice) => void;
}

interface RouteInfo {
  km: number;
  up: number;
  top: number;
  grade: number;
  minutes: number;
  shape: string;
}

const PREFS = "lupo_world_prefs";

function loadPrefs(): { light: Light; realism: number; pack: boolean } {
  try {
    const raw = JSON.parse(localStorage.getItem(PREFS) ?? "{}") as { light?: string; realism?: number; pack?: boolean };
    return {
      light: raw.light === "giorno" ? "giorno" : "enrosadira",
      realism: typeof raw.realism === "number" && raw.realism >= 0 && raw.realism <= 1 ? raw.realism : 0.5,
      pack: raw.pack !== false,
    };
  } catch {
    return { light: "enrosadira", realism: 0.5, pack: true };
  }
}

const n1 = (v: number) => v.toFixed(1).replace(".", ",");

function duration(minutes: number): string {
  const m = Math.round(minutes / 5) * 5;
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")}`;
}

export function WorldPage({ connected, riderKg, workout, onConnect, onStart }: WorldPageProps) {
  const [prefs, setPrefs] = useState(loadPrefs);
  const [progress, setProgress] = useState<WorldProgress | null>(null);
  const [follow, setFollow] = useState(true);
  const [together, setTogether] = useState(loadTogether);
  /** Chi sta pedalando adesso; null = non si sa (sto chiedendo o manca la rete). */
  const [online, setOnline] = useState<OnlineMember[] | null>(null);

  // con la scelta spenta non si chiede niente a nessuno
  useEffect(() => {
    if (!together) return;
    let alive = true;
    const load = () =>
      void fetchOnline()
        .then((list) => alive && setOnline(list))
        .catch(() => alive && setOnline(null));
    load();
    const id = window.setInterval(load, 10_000);
    return () => {
      alive = false;
      window.clearInterval(id);
      setOnline(null);
    };
  }, [together]);

  function toggleTogether(on: boolean) {
    setTogether(on);
    saveTogether(on);
    if (!on) void leavePresence();
  }
  // nel mondo si seguono solo gli allenamenti a blocchi di watt
  const erg =
    workout && !isClimbWorkout(workout) && !isSimWorkout(workout) && flattenWorkout(workout, 200).length > 0 ? workout : null;

  useEffect(() => {
    let alive = true;
    void loadWorldProgress()
      .then((p) => alive && setProgress(p))
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);
  const [selected, setSelected] = useState(WORLD_ROUTES[0].id);
  const [info, setInfo] = useState<Record<string, RouteInfo> | null>(null);
  /** Percorsi la cui mappa non si apre: si nascondono, gli altri restano. */
  const [broken, setBroken] = useState<string[]>([]);
  const [credits, setCredits] = useState(false);

  useEffect(() => {
    try {
      localStorage.setItem(PREFS, JSON.stringify(prefs));
    } catch {
      // le preferenze sono un di più
    }
  }, [prefs]);

  useEffect(() => {
    let alive = true;
    const regions = [...new Set(WORLD_ROUTES.map((r) => r.region))].filter(hasMap);
    void Promise.allSettled(regions.map(async (id) => [id, await loadRoads(id)] as const)).then((list) => {
      if (!alive) return;
      const roads = Object.fromEntries(list.flatMap((r) => (r.status === "fulfilled" ? [r.value] : [])));
      const out: Record<string, RouteInfo> = {};
      const bad: string[] = [];
      for (const route of WORLD_ROUTES) {
        try {
          const { path, startM } = pathFor(roads[route.region], route);
          const profile = path.profile(startM, path.length);
          const low = Math.min(...profile.map((p) => p[1]));
          const top = Math.max(...profile.map((p) => p[1]));
          const len = path.length - startM;
          const up = path.climbBetween(startM, path.length);
          const grade = (up / len) * 100;
          const speed = steadySpeed({ watts: riderKg * 2.5, gradePercent: grade, riderKg, elevationM: (low + top) / 2 });
          out[route.id] = {
            km: len / 1000,
            up,
            top: profile[profile.length - 1][1],
            grade,
            minutes: len / speed / 60,
            shape: profile
              .map(([d, h]) => `${(((d - startM) / len) * 100).toFixed(2)},${(38 - ((h - low) / profileSpan(low, top, len)) * 34).toFixed(2)}`)
              .join(" "),
          };
        } catch (e) {
          if (hasMap(route.region)) console.warn(`Percorsi: ${route.id} non disponibile`, e);
          bad.push(route.id);
        }
      }
      setInfo(out);
      setBroken(bad);
    });
    return () => {
      alive = false;
    };
  }, [riderKg]);

  const groups = ROUTE_GROUPS.map((g) => ({
    ...g,
    routes: g.routes.filter((r) => hasMap(r.region) && !broken.includes(r.id)),
  })).filter((g) => g.routes.length > 0);
  const visible = groups.flatMap((g) => g.routes);
  const route = visible.find((r) => r.id === selected) ?? visible[0];
  const start = (demo: boolean, on: WorldRoute | undefined = route, join: WorldChoice["join"] = null) =>
    on &&
    onStart({ route: on, join, light: prefs.light, realism: prefs.realism, demo, pack: prefs.pack, together, workout: follow ? erg : null });

  const shown = route ? info?.[route.id] : undefined;
  const record = route ? progress?.records[route.id] : undefined;
  const jersey = JERSEYS.find((j) => j.id === (progress?.jersey ?? JERSEYS[0].id)) ?? JERSEYS[0];
  // le opzioni restano chiuse: il riepilogo dice com'è impostata la pedalata
  const summary = [
    erg ? (follow ? erg.name : "Salita libera") : null,
    `Pendenza ${Math.round(prefs.realism * 100)}%`,
    prefs.light === "enrosadira" ? "Enrosadira" : "Giorno",
    jersey.name,
    prefs.pack ? "Compagni" : "Da solo",
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <section className="page world-page">
      <PageHeader title="Percorsi" sub={`${visible.length} strade vere in scala reale`} />

      {!route && <Alert>Le mappe non si sono aperte: chiudi e riapri Percorsi.</Alert>}

      {route && (
        <WorldOnRoad
          on={together}
          connected={connected}
          members={online}
          // sulla strada intera, così ci si incontra anche con chi fa solo il finale
          routeOf={(road) => visible.find((r) => r.path === road && !r.lastM)}
          lengthOf={(r) => (info?.[r.id]?.km ?? 0) * 1000}
          onConnect={onConnect}
          onRide={(r, join) => start(false, r, join)}
        />
      )}

      <div className="world-layout">
        <div className="world-list">
          {groups.map((group) => (
            <div key={group.title}>
              <h2 className="world-routes__title">{group.title}</h2>
              <div className="world-routes" role="radiogroup" aria-label={group.title}>
                {group.routes.map((r) => {
                  const i = info?.[r.id];
                  const here = online?.filter((m) => m.road === r.path).length ?? 0;
                  return (
                    <button
                      key={r.id}
                      type="button"
                      role="radio"
                      aria-checked={r.id === route?.id}
                      className={`world-route${r.id === route?.id ? " world-route--on" : ""}`}
                      onClick={() => setSelected(r.id)}
                    >
                      <svg viewBox="0 0 100 40" preserveAspectRatio="none" aria-hidden>
                        {i && <polygon points={`0,40 ${i.shape} 100,40`} />}
                      </svg>
                      <strong>{r.name}</strong>
                      <span className="world-route__data">
                        {i ? `${n1(i.km)} km · ${Math.round(i.up)} m D+` : "…"}
                      </span>
                      {here > 0 && (
                        <span className="world-route__online">{here === 1 ? "1 socio in strada" : `${here} soci in strada`}</span>
                      )}
                      {progress?.records[r.id] && (
                        <span className="world-route__record">
                          Record {formatClock(Math.floor(progress.records[r.id].seconds))}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </div>

        <aside className="world-side">
          {route && (
            <Card title={route.name} className="world-picked">
              <svg className="world-picked__shape" viewBox="0 0 100 40" preserveAspectRatio="none" aria-hidden>
                {shown && <polygon points={`0,40 ${shown.shape} 100,40`} />}
              </svg>
              <p className="world-picked__note">{route.note}</p>
              <div className="world-picked__data">
                <Metric label="Lunghezza" value={shown ? n1(shown.km) : "—"} unit="km" />
                <Metric label="Salita" value={shown ? String(Math.round(shown.up)) : "—"} unit="m" />
                <Metric label="Pendenza" value={shown ? n1(shown.grade) : "—"} unit="%" />
              </div>
              <p className="world-picked__time num">
                {shown && `Circa ${duration(shown.minutes)} a 2,5 W/kg`}
                {record && (
                  <span className="chip chip--brand">Tuo record {formatClock(Math.floor(record.seconds))}</span>
                )}
              </p>
              <div className="world-actions">
                {connected ? (
                  <button type="button" className="btn btn--primary btn--large btn--block" onClick={() => start(false)}>
                    Parti
                  </button>
                ) : (
                  <button type="button" className="btn btn--primary btn--large btn--block" onClick={onConnect}>
                    Collega il rullo
                  </button>
                )}
                <button type="button" className="btn btn--ghost btn--block" onClick={() => start(true)}>
                  Prova senza rullo
                </button>
              </div>
            </Card>
          )}

          <details className="card world-options">
            <summary>
              <strong>Opzioni</strong>
              <span>{summary}</span>
            </summary>
            {erg && (
              <div className="world-option">
                <span className="world-option__label">Cosa fai</span>
                <div className="seg" role="group" aria-label="Cosa fai">
                  {[true, false].map((v) => (
                    <button key={String(v)} type="button" aria-pressed={follow === v} onClick={() => setFollow(v)}>
                      {v ? `Allenamento: ${erg.name}` : "Salita libera"}
                    </button>
                  ))}
                </div>
                {follow && <span className="world-option__hint">Il rullo tiene i watt dei blocchi (ERG).</span>}
              </div>
            )}
            <label className="world-option">
              <span className="world-option__label">Pendenza sentita sul rullo</span>
              <span className="world-option__range">
                <input
                  type="range"
                  min={0}
                  max={100}
                  step={5}
                  value={Math.round(prefs.realism * 100)}
                  onChange={(e) => setPrefs((p) => ({ ...p, realism: Number(e.target.value) / 100 }))}
                />
                <strong className="num">{Math.round(prefs.realism * 100)}%</strong>
              </span>
              <span className="world-option__hint">A parità di watt, velocità e tempo non cambiano.</span>
            </label>
            <div className="world-option">
              <span className="world-option__label">Luce</span>
              <div className="seg" role="group" aria-label="Luce">
                {(["enrosadira", "giorno"] as Light[]).map((l) => (
                  <button
                    key={l}
                    type="button"
                    aria-pressed={prefs.light === l}
                    onClick={() => setPrefs((p) => ({ ...p, light: l }))}
                  >
                    {l === "enrosadira" ? "Enrosadira" : "Giorno"}
                  </button>
                ))}
              </div>
            </div>
            <Switch
              checked={prefs.pack}
              onChange={(pack) => setPrefs((p) => ({ ...p, pack }))}
              label="Compagni di pedalata"
              hint={`${PACERS.map((p) => `${p.name} ${n1(p.wkg)}`).join(", ")} W/kg · a ruota risparmi`}
            />
            <div className="world-option">
              <span className="world-option__label">La tua maglia</span>
              <div className="world-jerseys" role="radiogroup" aria-label="La tua maglia">
                {JERSEYS.map((j) => {
                  const open = Boolean(progress?.unlocked[j.id]) || j.id === JERSEYS[0].id;
                  const on = jersey.id === j.id;
                  return (
                    <button
                      key={j.id}
                      type="button"
                      role="radio"
                      aria-checked={on}
                      disabled={!open}
                      className={`world-jersey${on ? " world-jersey--on" : ""}`}
                      onClick={() => void selectJersey(j.id).then(setProgress).catch(() => undefined)}
                    >
                      <svg viewBox="0 0 40 36" aria-hidden>
                        <path d="M12 2 2 8l4 9 5-2v19h18V15l5 2 4-9-10-6c-2 4-14 4-16 0z" fill={css(j.color)} />
                        <rect x="11" y="18" width="18" height="6" fill={css(j.accent)} />
                      </svg>
                      <strong>{j.name}</strong>
                      <span>{open ? j.rule : `Bloccata · ${j.rule}`}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          </details>

          {route && <WorldTogether on={together} onChange={toggleTogether} route={route} />}
        </aside>
      </div>

      <footer className="world-credits">
        <button type="button" className="btn btn--ghost btn--small" aria-expanded={credits} onClick={() => setCredits((c) => !c)}>
          Crediti
        </button>
        {credits && (
          <p>
            Strade, boschi, laghi ed edifici: © OpenStreetMap contributors, licenza ODbL. Quote: Mapzen Terrain
            Tiles. Produced using Copernicus data and information funded by the European Union - EU-DEM layers. SRTM data
            courtesy of the U.S. Geological Survey.
          </p>
        )}
      </footer>
    </section>
  );
}
