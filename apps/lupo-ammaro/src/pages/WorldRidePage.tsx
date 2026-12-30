import "../lib/worldFont";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Alert, Metric } from "../components/ui";
import { applyRide } from "../../shared/engine/worldPackProgress.mjs";
import { trainerGrade } from "../../shared/engine/worldPhysics.mjs";
import { formatGap } from "../../shared/engine/worldTogether.mjs";
import {
  connectTrainer,
  endSession,
  pauseSession,
  resumeSession,
  setControlMode,
  setVirtualState,
  startSession,
} from "../hooks/useBle";
import { useWBalance } from "../hooks/useLivePhysio";
import { FINISH_CHEER, pickCheer, RECORD_CHEER } from "../lib/worldCheers";
import { flattenWorkout, formatClock, getTimelineStepAt, MIN_TARGET_WATTS, shiftTimelineWatts } from "../lib/workoutEngine";
import { JERSEYS, loadWorldProgress, saveWorldRide } from "../lib/worldProgress";
import { fetchOnline, fetchTimes, startPresence, submitTime } from "../lib/worldTogether";
import { profileSpan } from "../world/data";
import { css } from "../world/pack";
import { WorldScene, type RideState } from "../world/scene";
import type { WorldChoice } from "./WorldPage";
import type { ConnectionState, SessionSummary, Telemetry, UserProfile, Workout } from "../types";
import "../styles/world.css";

export interface WorldRideResult {
  title: string;
  distanceM: number;
  climbedM: number;
  /** Allenamento seguito in ERG, se c'era: la voce di calendario resta collegata. */
  workout: Workout | null;
}

interface WorldRidePageProps {
  choice: WorldChoice;
  connection: ConnectionState;
  telemetry: Telemetry | null;
  profile: UserProfile;
  onExit: () => void;
  onSessionEnd: (summary: SessionSummary, result: WorldRideResult) => void;
}

type Phase = "loading" | "ready" | "riding" | "paused" | "ending";

/** Chi raggiunge un altro parte poco dietro, già quasi a ruota. */
const BEHIND_M = 12;

type Command = { mode: "erg" | "sim"; value: number };
type SaveResult = Awaited<ReturnType<typeof saveWorldRide>>;

const WATT_STEP = 5;
const MAX_TARGET_WATTS = 2000;

const n1 = (v: number) => v.toFixed(1).replace(".", ",");
/** Dopo tanto silenzio del rullo i watt valgono zero: niente pedalate fantasma. */
const STALE_MS = 3000;
/** Oltre questo il rullo è caduto: Rust non sempre se ne accorge, quindi lo si capisce dal silenzio. */
const LOST_MS = 8000;

/** "+12 s", "−1:05": positivo = più lento del record. */
function delta(seconds: number): string {
  const s = Math.round(Math.abs(seconds));
  return `${seconds < 0 && s > 0 ? "−" : "+"}${s < 60 ? `${s} s` : formatClock(s)}`;
}

export function WorldRidePage({ choice, connection, telemetry, profile, onExit, onSessionEnd }: WorldRidePageProps) {
  const host = useRef<HTMLDivElement>(null);
  const world = useRef<WorldScene | null>(null);
  const [phase, setPhase] = useState<Phase>("loading");
  const [ride, setRide] = useState<RideState | null>(null);
  /** Secondi pedalati, per i blocchi dell'allenamento: in pausa non avanzano. */
  const [trainingSecs, setTrainingSecs] = useState(0);
  const [wattOffset, setWattOffset] = useState(0);
  const [skippedSecs, setSkippedSecs] = useState(0);
  const [result, setResult] = useState<SaveResult | null>(null);
  const saved = useRef(false);
  const jerseyId = useRef(JERSEYS[0].id);
  /** Mai in "Prova senza rullo". */
  const together = choice.together && !choice.demo;
  const [reachable, setReachable] = useState(true);
  /** Posizione nella classifica del club dopo l'arrivo. */
  const [rank, setRank] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [fatal, setFatal] = useState(false);
  const [hud, setHud] = useState(true);
  const [demoWatts, setDemoWatts] = useState(() => Math.round((profile.weightKg * 3) / 5) * 5);
  const [shape, setShape] = useState<[number, number][]>([]);
  const lastSent = useRef<Command | null>(null);
  /** Cambia quando si azzera `lastSent`: un invio partito prima non lo riempie più. */
  const generation = useRef(0);
  const sending = useRef(false);
  const lastSeen = useRef(0);
  const starting = useRef(false);
  const deviceId = useRef(connection.deviceId);
  const [lost, setLost] = useState(false);
  const [reconnecting, setReconnecting] = useState(false);
  const [reaching, setReaching] = useState(false);
  const [cheer, setCheer] = useState<string | null>(null);
  const lastCheer = useRef<string | null>(null);
  /** secondi di pedalata prima del prossimo incitamento */
  const cheerIn = useRef(4);

  const timeline = useMemo(
    () =>
      choice.workout
        ? shiftTimelineWatts(flattenWorkout(choice.workout, profile.ftpWatts), wattOffset, profile.ftpWatts)
        : [],
    [choice.workout, profile.ftpWatts, wattOffset],
  );
  const workoutElapsed = trainingSecs + skippedSecs;
  const workoutDone = timeline.length > 0 && workoutElapsed >= timeline[timeline.length - 1].blockEndSecs;
  const step = getTimelineStepAt(timeline, workoutElapsed);
  /** Con un blocco in corso il rullo segue i watt, altrimenti la pendenza. */
  const current = workoutDone ? null : step.current;
  const erg = useRef<number | null>(null);
  erg.current = current?.targetWatts ?? null;

  const watts = choice.demo ? (current?.targetWatts ?? demoWatts) : (telemetry?.power ?? 0);
  const cadence = choice.demo ? (watts > 0 ? 84 : 0) : (telemetry?.cadence ?? (watts > 0 ? 80 : 0));
  const riding = phase === "riding";
  const wbal = useWBalance(profile, telemetry, riding && !choice.demo);

  useEffect(() => {
    let alive = true;
    let scene: WorldScene | null = null;
    void loadWorldProgress()
      .catch(() => null)
      .then((progress) => {
        if (!alive) return null;
        const jersey = JERSEYS.find((j) => j.id === progress?.jersey) ?? JERSEYS[0];
        jerseyId.current = jersey.id;
        return WorldScene.create(host.current!, choice.route, choice.light, {
          look: { jersey: css(jersey.color), accent: css(jersey.accent) },
          pacers: choice.pack,
          // chi si unisce a metà strada non corre contro il proprio record
          ghost: choice.join ? null : (progress?.records[choice.route.id] ?? null),
          joinM: choice.join ? choice.join.positionM - BEHIND_M : null,
        });
      })
      .then((s) => {
        if (!s) return;
        if (!alive) {
          s.dispose();
          return;
        }
        scene = s;
        world.current = s;
        // il salto nel percorso solo senza rullo (o col rullo finto del banco di prova)
        const dev = window as unknown as { __world?: WorldScene; __rulloFinto?: boolean };
        if (import.meta.env.DEV && (choice.demo || dev.__rulloFinto)) dev.__world = s;
        setShape(s.path.profile(s.startM, s.path.length, 200));
        setRide(s.state);
        setPhase("ready");
      })
      .catch((e) => {
        if (!alive) return;
        console.error(e);
        setFatal(true);
        setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      alive = false;
      world.current = null;
      scene?.dispose();
    };
  }, [choice]);

  // all'uscita il registratore torna ai dati del rullo
  useEffect(() => {
    if (choice.demo) return;
    return () => void setVirtualState(null).catch(() => undefined);
  }, [choice.demo]);

  // presenti sulla strada dalla partenza (in pausa fermi) fino a Termina o all'uscita
  const onRoad = together && (phase === "riding" || phase === "paused");
  useEffect(() => {
    const s = world.current;
    if (!onRoad || !s) return;
    const stop = startPresence({
      read: () => {
        const state = s.state;
        return {
          road: choice.route.path,
          positionM: Math.round(state.positionM * 10) / 10,
          speedMs: Math.round(state.speedMs * 100) / 100,
          jersey: jerseyId.current,
        };
      },
      onRiders: (riders) => s.members.update(riders),
      onReach: setReachable,
    });
    return () => {
      stop();
      s.members.clear();
      setReachable(true);
    };
  }, [onRoad, choice]);

  useEffect(() => {
    if (telemetry) lastSeen.current = Date.now();
  }, [telemetry]);

  useEffect(() => {
    if (connection.deviceId) deviceId.current = connection.deviceId;
  }, [connection.deviceId]);

  useEffect(() => {
    const s = world.current;
    if (!s) return;
    s.input = { watts, cadence, riderKg: profile.weightKg };
    s.running = riding;
  }, [watts, cadence, riding, profile.weightKg, phase]);

  /** Manda al rullo il comando del momento: i watt del blocco oppure la pendenza. */
  const sendCommand = useCallback(async () => {
    const state = world.current?.state;
    if (choice.demo || sending.current || !state) return;
    const next: Command =
      erg.current != null
        ? { mode: "erg", value: erg.current }
        : { mode: "sim", value: trainerGrade(state.finished ? 0 : state.gradePercent, choice.realism) };
    const last = lastSent.current;
    if (last && last.mode === next.mode && Math.abs(next.value - last.value) < (next.mode === "sim" ? 0.2 : 0.5)) return;
    sending.current = true;
    const sent = generation.current;
    try {
      if (next.mode === "erg") await setControlMode("erg", { targetPower: next.value });
      else await setControlMode("sim", { simulation: { gradePercent: next.value, windSpeedMs: 0 } });
      if (sent === generation.current) lastSent.current = next;
    } catch (e) {
      setError(String(e));
    } finally {
      sending.current = false;
    }
  }, [choice]);

  /** Alla partenza, alla ripresa e dopo una riconnessione il comando va rimandato subito. */
  const resend = useCallback(() => {
    generation.current += 1;
    lastSent.current = null;
    void sendCommand();
  }, [sendCommand]);

  const sendVirtual = useCallback(() => {
    const s = world.current?.state;
    if (choice.demo || !s) return;
    // se non riesce, la pedalata va avanti lo stesso
    void setVirtualState({ speedKmh: s.speedMs * 3.6, distanceM: s.riddenM, elevationM: s.elevationM }).catch((e) =>
      console.warn("Percorsi: stato del mondo non salvato", e),
    );
  }, [choice.demo]);

  /** Record e totali: una sola volta per uscita, all'arrivo o quando si termina prima. */
  const saveRide = useCallback(async () => {
    const s = world.current;
    if (choice.demo || saved.current || !s) return;
    const state = s.state;
    if (state.timeS <= 0) return;
    saved.current = true;
    // unendosi a metà strada si sommano km e dislivello, ma il percorso non conta come finito
    const splits: [number, number][] = choice.join ? [] : [...s.splits];
    if (!state.finished && !choice.join) splits.push([state.distanceM, state.timeS]);
    const done = {
      routeId: choice.route.id,
      seconds: state.timeS,
      distanceM: state.riddenM,
      climbedM: state.climbedM,
      finished: state.finished && !choice.join,
      splits,
    };
    try {
      setResult(await saveWorldRide(done));
    } catch (e) {
      saved.current = false;
      setError(`Progressi non salvati: ${String(e)}`);
      return;
    }
    // il tempo va in classifica solo se il percorso è stato finito dall'inizio (su progressi vuoti è un record)
    if (together && applyRide(null, done, "-", "").newRecord) {
      void submitTime(done.routeId, Math.round(done.seconds * 10) / 10)
        .then(() => fetchTimes(done.routeId))
        .then((list) => {
          const at = list.findIndex((t) => t.me);
          if (at >= 0) setRank(at + 1);
        })
        // senza rete il record resta comunque salvato qui
        .catch(() => undefined);
    }
  }, [choice, together]);

  const pause = useCallback(async () => {
    setPhase("paused");
    if (!choice.demo) await pauseSession().catch((e) => setError(String(e)));
  }, [choice.demo]);

  const trainerLost = useCallback(() => {
    setLost(true);
    setError("Il rullo non risponde. Sei in pausa e la tua posizione è salva.");
    void pause();
  }, [pause]);

  // schermo e allenamento 4 volte al secondo; pendenza e registratore una volta
  useEffect(() => {
    if (!riding) return;
    let last = performance.now();
    let sinceGrade = 1;
    let sinceVirtual = 0;
    let arrived = false;
    const id = window.setInterval(() => {
      const s = world.current;
      if (!s) return;
      const now = performance.now();
      const dt = (now - last) / 1000;
      last = now;
      if (!choice.demo && Date.now() - lastSeen.current > STALE_MS) s.input = { ...s.input, watts: 0, cadence: 0 };
      if (!choice.demo && Date.now() - lastSeen.current > LOST_MS) {
        trainerLost();
        return;
      }
      const state = s.state;
      setRide(state);
      setTrainingSecs((t) => t + dt);
      if (state.finished && !arrived) {
        arrived = true;
        void saveRide();
      }
      cheerIn.current -= dt;
      if (cheerIn.current <= 0 && !state.finished && s.input.watts > 0) {
        const effort = s.input.watts / Math.max(80, profile.ftpWatts);
        const text = pickCheer(
          {
            gradePercent: state.gradePercent,
            leftM: state.leftM,
            effort,
            drafting: state.draft >= 0.05,
            chasingRecord: state.recordDeltaS != null && state.recordDeltaS < 0,
          },
          lastCheer.current,
        );
        lastCheer.current = text;
        setCheer(text);
        cheerIn.current = 40 + Math.random() * 35;
      }
      sinceGrade += dt;
      // i watt cambiano di blocco in blocco e vanno subito; la pendenza basta una volta al secondo
      if (erg.current != null || sinceGrade >= 1) {
        sinceGrade = 0;
        void sendCommand();
      }
      sinceVirtual += dt;
      if (sinceVirtual >= 1) {
        sinceVirtual -= 1;
        sendVirtual();
      }
    }, 250);
    return () => window.clearInterval(id);
  }, [riding, choice.demo, sendCommand, sendVirtual, saveRide, trainerLost, profile.ftpWatts]);

  useEffect(() => {
    if (!cheer) return;
    const id = window.setTimeout(() => setCheer(null), 4500);
    return () => window.clearTimeout(id);
  }, [cheer]);

  useEffect(() => {
    if (choice.demo || connection.status === "connected" || !riding) return;
    trainerLost();
  }, [connection.status, riding, choice.demo, trainerLost]);

  async function reconnect() {
    if (!deviceId.current) return;
    setReconnecting(true);
    setError(null);
    try {
      await connectTrainer(deviceId.current);
      setLost(false);
      resend();
    } catch (e) {
      setError(String(e));
    } finally {
      setReconnecting(false);
    }
  }

  /** Il socio da raggiungere intanto si è mosso: si riparte da dove è adesso. */
  async function reach() {
    const friend = choice.join;
    if (!friend) return;
    setReaching(true);
    try {
      const now = (await fetchOnline()).find((r) => r.id === friend.id && r.road === choice.route.path);
      if (now) world.current?.joinAt(now.positionM + now.speedMs * now.ageS - BEHIND_M);
      setCheer(now ? `Sei con ${friend.name}!` : `${friend.name} non è più in strada: parti tu!`);
    } catch {
      // senza rete si parte da dove era quando lo si è scelto
    } finally {
      setReaching(false);
    }
  }

  async function go() {
    if (starting.current) return;
    starting.current = true;
    setError(null);
    try {
      if (phase === "ready") await reach();
      if (!choice.demo) {
        if (phase === "paused") await resumeSession();
        else await startSession();
        lastSeen.current = Date.now();
        resend();
        sendVirtual();
      }
      setPhase("riding");
    } catch (e) {
      setError(String(e));
    } finally {
      starting.current = false;
    }
  }

  async function finish() {
    const state = world.current?.state;
    if (choice.demo || phase === "ready" || phase === "loading") {
      onExit();
      return;
    }
    setPhase("ending");
    try {
      await saveRide();
      const summary = await endSession();
      await setVirtualState(null).catch(() => undefined);
      // il rullo non deve restare in salita
      await setControlMode("sim", { simulation: { gradePercent: 0, windSpeedMs: 0 } }).catch(() => undefined);
      const route = `Percorso · ${choice.route.name}`;
      onSessionEnd(summary, {
        title: choice.workout ? `${choice.workout.name} · ${route}` : route,
        distanceM: state?.riddenM ?? 0,
        climbedM: state?.climbedM ?? 0,
        workout: choice.workout,
      });
    } catch (e) {
      setError(String(e));
      setPhase("paused");
    }
  }

  function skipBlock() {
    if (current) setSkippedSecs(current.blockEndSecs - trainingSecs);
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === "h" || e.key === "H") setHud((v) => !v);
      if (e.key === "c" || e.key === "C") world.current?.nextCamera();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const chart = useMemo(() => {
    if (!shape.length) return null;
    const x0 = shape[0][0];
    const x1 = shape[shape.length - 1][0];
    const hs = shape.map((p) => p[1]);
    const low = Math.min(...hs);
    const high = Math.max(...hs);
    const xy = shape.map(([d, h]) => [((d - x0) / (x1 - x0)) * 1000, 92 - ((h - low) / profileSpan(low, high, x1 - x0)) * 80]);
    return { points: xy.map((p) => p.map((v) => v.toFixed(1)).join(",")).join(" "), xy, total: x1 - x0 };
  }, [shape]);

  const done = ride && chart ? Math.min(1, ride.distanceM / chart.total) : 0;
  const markerY = chart ? chart.xy[Math.round(done * (chart.xy.length - 1))][1] : 0;

  return (
    <div className="world">
      <div className="world__view" ref={host} />

      {phase === "loading" && (
        <div className="world__center">
          {fatal ? (
            <>
              <h2>Il mondo non si è aperto</h2>
              <p>{error}</p>
              <p>Serve una scheda grafica con WebGL 2 attivo.</p>
              <button type="button" className="btn btn--primary btn--large" onClick={onExit}>
                Torna ai percorsi
              </button>
            </>
          ) : (
            <>
              <h2>{choice.route.name}</h2>
              <p>Sto alzando le montagne…</p>
            </>
          )}
        </div>
      )}

      {hud && ride && phase !== "loading" && (
        <>
          <div className="world-hud world-hud--effort">
            <strong>
              {Math.round(watts)}
              <small>W</small>
            </strong>
            <div className="world-hud__grid">
              <span>
                <b>{n1(watts / Math.max(35, profile.weightKg))}</b> W/kg
              </span>
              <span>
                <b>{Math.round(cadence)}</b> rpm
              </span>
              <span>
                <b>{telemetry?.heartRate && !choice.demo ? telemetry.heartRate : "—"}</b> bpm
              </span>
            </div>
            {wbal != null && (
              <div className="wbal-bar" title="Riserva sopra soglia (W')">
                <div className="wbal-bar__fill" style={{ width: `${Math.round(wbal * 100)}%` }} />
              </div>
            )}
          </div>

          <div className="world-side-hud">
            <div className="world-hud world-hud--road">
              <strong>
                {n1(ride.gradePercent)}
                <small>%</small>
              </strong>
              <div className="world-hud__grid">
                <span>
                  <b>{n1(ride.speedMs * 3.6)}</b> km/h
                </span>
                <span>
                  <b>{Math.round(ride.elevationM)}</b> m
                </span>
                <span>
                  <b>{formatClock(Math.floor(ride.timeS))}</b>
                </span>
              </div>
              {ride.draft >= 0.03 && !ride.finished && (
                <span className="world-hud__draft">a ruota −{Math.round(ride.draft * 100)}%</span>
              )}
              {ride.recordDeltaS != null && !ride.finished && (
                <span className={ride.recordDeltaS <= 0 ? "world-hud__ahead" : "world-hud__behind"}>
                  {delta(ride.recordDeltaS)} sul tuo record
                </span>
              )}
            </div>

            {together && (ride.members.length > 0 || !reachable) && (
              <div className="world-hud world-hud--members">
                <span className="world-members__title">Sulla strada</span>
                {ride.members.map((m) => (
                  <span className="world-members__row" key={m.id}>
                    <span>{m.name}</span>
                    <b>{formatGap(m.gapM)}</b>
                  </span>
                ))}
                {!reachable && <span className="world-members__off">altri soci non raggiungibili</span>}
              </div>
            )}
          </div>

          {current && (
            <div className="world-hud world-hud--workout">
              <span className="world-workout__name">{choice.workout?.name}</span>
              <span className="world-workout__label">
                {current.label} · {formatClock(Math.ceil(Math.max(0, current.startOffsetSecs + current.durationSecs - workoutElapsed)))}
              </span>
              <div className="world-workout__target">
                <button
                  type="button"
                  className="btn btn--small"
                  aria-label={`Abbassa di ${WATT_STEP} watt`}
                  disabled={current.targetWatts <= MIN_TARGET_WATTS}
                  onClick={() => setWattOffset((w) => w - WATT_STEP)}
                >
                  ▼
                </button>
                <strong>
                  {current.targetWatts}
                  <small>W</small>
                </strong>
                <button
                  type="button"
                  className="btn btn--small"
                  aria-label={`Alza di ${WATT_STEP} watt`}
                  disabled={current.targetWatts >= MAX_TARGET_WATTS}
                  onClick={() => setWattOffset((w) => w + WATT_STEP)}
                >
                  ▲
                </button>
              </div>
              {step.next && <span className="world-workout__next">Poi: {step.next.label} · {step.next.targetWatts} W</span>}
              <div className="world-workout__row">
                <button type="button" className="btn btn--small" onClick={skipBlock}>
                  Salta blocco
                </button>
                {wattOffset !== 0 && (
                  <button type="button" className="btn btn--small" onClick={() => setWattOffset(0)}>
                    {wattOffset > 0 ? "+" : "−"}
                    {Math.abs(wattOffset)} W · azzera
                  </button>
                )}
              </div>
            </div>
          )}

          {chart && (
            <div className="world-hud world-hud--profile">
              <div className="world-profile__text">
                <span>{n1(ride.distanceM / 1000)} km</span>
                <span>{Math.round(ride.climbedM)} m saliti</span>
                <span>{n1(ride.leftM / 1000)} km all'arrivo</span>
              </div>
              <svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden>
                <polygon className="world-profile__all" points={`0,100 ${chart.points} 1000,100`} />
                <clipPath id="world-done">
                  <rect x="0" y="0" width={done * 1000} height="100" />
                </clipPath>
                <polygon className="world-profile__done" clipPath="url(#world-done)" points={`0,100 ${chart.points} 1000,100`} />
              </svg>
              <i style={{ left: `calc(16px + (100% - 32px) * ${done})`, bottom: `${10 + (100 - markerY) * 0.4}px` }} />
            </div>
          )}
        </>
      )}

      {hud && cheer && riding && !ride?.finished && (
        <p className="world-cheer" key={cheer}>
          {cheer}
        </p>
      )}

      {hud && workoutDone && riding && !ride?.finished && workoutElapsed - timeline[timeline.length - 1].blockEndSecs < 8 && (
        <p className="world-note">Allenamento finito: ora salita libera.</p>
      )}

      {hud && ride?.waiting && riding && !ride.finished && <p className="world-note">Ti aspettano!</p>}

      {ride?.finished && phase !== "loading" && (
        <div className="world__center world__center--finish">
          <h2>{FINISH_CHEER}</h2>
          <p className="world-finish__place">{choice.route.finish}</p>
          <div className="world-finish__data">
            <Metric label="Tempo" value={formatClock(Math.floor(ride.timeS))} unit="" />
            <Metric label="Distanza" value={n1(ride.riddenM / 1000)} unit="km" />
            <Metric label="Salita" value={String(Math.round(ride.climbedM))} unit="m" />
          </div>
          {result?.newRecord && (
            <p className="world-finish__record">
              {result.previousSecs == null
                ? "Primo record su questa salita!"
                : `${RECORD_CHEER} ${delta(ride.timeS - result.previousSecs)}`}
            </p>
          )}
          {choice.join && <p>Ti sei unito a metà strada: per record e classifica si parte dall'inizio.</p>}
          {result && !choice.join && !result.newRecord && result.previousSecs != null && (
            <p>
              Il tuo record resta {formatClock(Math.floor(result.previousSecs))} ({delta(ride.timeS - result.previousSecs)})
            </p>
          )}
          {result?.unlocked.map((j) => (
            <p className="world-finish__jersey" key={j.id}>
              <i style={{ background: css(j.color), borderColor: css(j.accent) }} />
              Maglia sbloccata: <strong>{j.name}</strong>
            </p>
          ))}
          {rank != null && <p>Sei {rank}° nella classifica del club.</p>}
          {choice.demo && <p>Prova senza rullo: non si salva niente.</p>}
        </div>
      )}

      {phase !== "loading" && (
        <div className="world-controls">
          {error && <Alert>{error}</Alert>}
          {choice.demo && !current && (
            <label className="world-demo">
              <span>Prova: {demoWatts} W</span>
              <input
                type="range"
                min={0}
                max={600}
                step={5}
                value={demoWatts}
                onChange={(e) => setDemoWatts(Number(e.target.value))}
              />
            </label>
          )}
          <div className="world-controls__row">
            {lost && phase === "paused" ? (
              <button type="button" className="btn btn--primary" disabled={reconnecting} onClick={() => void reconnect()}>
                {reconnecting ? "Ricollego…" : "Ricollega il rullo"}
              </button>
            ) : phase === "riding" ? (
              !ride?.finished && (
                <button type="button" className="btn btn--small" onClick={() => void pause()}>
                  Pausa
                </button>
              )
            ) : (
              <button
                type="button"
                className="btn btn--primary"
                disabled={phase === "ending" || reaching || (!choice.demo && connection.status !== "connected")}
                onClick={() => void go()}
              >
                {phase === "paused" ? "Riprendi" : reaching ? "Un attimo…" : choice.join ? `Raggiungi ${choice.join.name}` : "Parti"}
              </button>
            )}
            <button type="button" className="btn btn--small" title="Tasto C" onClick={() => world.current?.nextCamera()}>
              Camera
            </button>
            <button type="button" className="btn btn--small" title="Tasto H" onClick={() => setHud((v) => !v)}>
              {hud ? "Nascondi dati" : "Mostra dati"}
            </button>
            <button type="button" className="btn btn--small" disabled={phase === "ending"} onClick={() => void finish()}>
              {choice.demo || phase === "ready" ? "Esci" : "Termina"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
