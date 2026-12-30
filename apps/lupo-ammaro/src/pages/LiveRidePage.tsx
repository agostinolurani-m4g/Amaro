import { useEffect, useMemo, useRef, useState } from "react";
import {
  endSession,
  pauseSession,
  resumeSession,
  setControlMode,
  setTargetPower,
  startSession,
} from "../hooks/useBle";
import { ClimbProfileChart } from "../components/ClimbProfileChart";
import { PowerChart } from "../components/PowerChart";
import { Alert, Card, Metric, PageHeader } from "../components/ui";
import { WorkoutProfileChart } from "../components/WorkoutProfileChart";
import { WorkoutTimeline } from "../components/WorkoutTimeline";
import { isClimbWorkout, isSimWorkout, pctFtpToGrade } from "../lib/climbModel";
import { wattsForClimb } from "../lib/climbPhysics";
import {
  getClimbProfile,
  sampleAtDistance,
} from "../lib/climbProfiles";
import {
  flattenWorkout,
  formatClock,
  getTimelineStepAt,
  MIN_TARGET_WATTS,
  shiftTimelineWatts,
} from "../lib/workoutEngine";
import { getPersonalRecords, listCalendar, todayIso } from "../hooks/useStorage";
import { athleteModel, lactateAfter, substrateAt } from "../../shared/engine/physiology.mjs";
import type {
  CalendarEntry,
  ConnectionState,
  ControlMode,
  SessionSummary,
  Telemetry,
  UserProfile,
  Workout,
} from "../types";
import "../styles/live.css";

const WATT_STEP = 5;
const MAX_TARGET_WATTS = 2000;

interface LiveRidePageProps {
  connection: ConnectionState;
  telemetry: Telemetry | null;
  profile: UserProfile;
  activeWorkout: Workout | null;
  onClearWorkout: () => void;
  onSessionEnd: (summary: SessionSummary) => void;
  onBack: () => void;
}

export function LiveRidePage({
  connection,
  telemetry,
  profile,
  activeWorkout,
  onClearWorkout,
  onSessionEnd,
  onBack,
}: LiveRidePageProps) {
  const [mode, setMode] = useState<ControlMode>("erg");
  const [targetPower, setTargetPowerState] = useState(profile.ftpWatts);
  const [resistance, setResistance] = useState(50);
  const [grade, setGrade] = useState(0);
  const [wind, setWind] = useState(0);
  const [sessionState, setSessionState] = useState<"idle" | "active" | "paused">("idle");
  const [error, setError] = useState<string | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [sessionStart, setSessionStart] = useState<number | null>(null);
  const [wattOffset, setWattOffset] = useState(0);
  const [skippedSecs, setSkippedSecs] = useState(0);
  const [confirmSkip, setConfirmSkip] = useState(false);
  const lastStepKey = useRef<string | null>(null);
  const lastTelemetryMs = useRef<number | null>(null);
  const lastSentGrade = useRef<number | null>(null);
  const [climbDistanceM, setClimbDistanceM] = useState(0);
  const [entries, setEntries] = useState<CalendarEntry[] | null>(null);
  const [records, setRecords] = useState<Awaited<ReturnType<typeof getPersonalRecords>> | null>(null);
  const [physio, setPhysio] = useState<{ wbal: number; lactate: number; choGh: number; choG: number } | null>(null);
  const physioRef = useRef({ wbal: 0, lastMs: null as number | null, window: [] as { t: number; p: number }[], choG: 0 });

  useEffect(() => {
    void listCalendar()
      .then(setEntries)
      .catch(() => setEntries([]));
    void getPersonalRecords()
      .then(setRecords)
      .catch(() => setRecords(null));
  }, []);

  const model = useMemo(
    () => (entries ? athleteModel(profile, entries, { records, today: todayIso() }) : null),
    [profile, entries, records],
  );

  useEffect(() => {
    if (!model || sessionState !== "active" || !telemetry) return;
    const st = physioRef.current;
    const now = telemetry.timestampMs;
    const power = Math.max(0, telemetry.power ?? 0);
    if (st.lastMs == null) {
      st.lastMs = now;
      return;
    }
    const dt = Math.min(3, Math.max(0, (now - st.lastMs) / 1000));
    st.lastMs = now;
    if (dt === 0) return;
    const { cp, wPrime } = model;
    if (power > cp) st.wbal -= (power - cp) * dt;
    else st.wbal += ((cp - power) * (wPrime - st.wbal) * dt) / wPrime;
    st.wbal = Math.min(wPrime, Math.max(0, st.wbal));
    st.window.push({ t: now, p: power });
    while (st.window.length && now - st.window[0].t > 180_000) st.window.shift();
    const avg = st.window.reduce((s, x) => s + x.p, 0) / st.window.length;
    const span = Math.max(30, (now - st.window[0].t) / 1000);
    const sub = power > 0 ? substrateAt(power, model.params) : { choGh: 0 };
    st.choG += (sub.choGh * dt) / 3600;
    setPhysio({
      wbal: st.wbal,
      lactate: avg > 0 ? lactateAfter(avg, span, model.params) : 1,
      choGh: sub.choGh,
      choG: st.choG,
    });
  }, [model, sessionState, telemetry]);

  const climbProfile = activeWorkout
    ? getClimbProfile(activeWorkout.climbProfileId)
    : undefined;
  const climbWorkout = Boolean(activeWorkout && isClimbWorkout(activeWorkout) && climbProfile);

  const timeline = useMemo(
    () =>
      activeWorkout
        ? shiftTimelineWatts(
            flattenWorkout(activeWorkout, profile.ftpWatts),
            wattOffset,
            profile.ftpWatts,
          )
        : [],
    [activeWorkout, profile.ftpWatts, wattOffset],
  );

  // Posizione nell'allenamento: tempo pedalato più i blocchi saltati.
  const workoutElapsed = elapsed + skippedSecs;
  const workoutDone =
    timeline.length > 0 && workoutElapsed >= timeline[timeline.length - 1].blockEndSecs;

  const { current, next, progress } = useMemo(
    () => getTimelineStepAt(timeline, workoutElapsed),
    [timeline, workoutElapsed],
  );

  useEffect(() => {
    if (!confirmSkip) return;
    const id = window.setTimeout(() => setConfirmSkip(false), 4000);
    return () => window.clearTimeout(id);
  }, [confirmSkip]);

  useEffect(() => {
    if (connection.status === "disconnected" && sessionState !== "idle") {
      setError("Connessione persa con il rullo");
      setSessionState("paused");
    }
  }, [connection.status, sessionState]);

  useEffect(() => {
    if (sessionState !== "active" || sessionStart === null) return;
    const id = window.setInterval(() => {
      setElapsed(Math.floor((Date.now() - sessionStart) / 1000));
    }, 1000);
    return () => window.clearInterval(id);
  }, [sessionState, sessionStart]);

  const simWorkout = activeWorkout ? isSimWorkout(activeWorkout) : false;

  const climbSample = useMemo(() => {
    if (!climbProfile) return null;
    return sampleAtDistance(climbProfile, climbDistanceM);
  }, [climbProfile, climbDistanceM]);

  const climbWatts = climbSample
    ? wattsForClimb(profile.weightKg, climbSample.gradePercent)
    : 0;

  const currentGrade = useMemo(() => {
    if (climbSample) return climbSample.gradePercent;
    if (!current) return 0;
    if (current.gradePercent != null) return current.gradePercent;
    return pctFtpToGrade(current.targetPctFtp);
  }, [current, climbSample]);

  const climbingNow = currentGrade > 0.5;

  useEffect(() => {
    if (!climbWorkout || sessionState !== "active" || !telemetry) return;
    const now = telemetry.timestampMs;
    if (lastTelemetryMs.current != null) {
      const dt = Math.min(2, (now - lastTelemetryMs.current) / 1000);
      const speed = telemetry.speedKmh ?? 0;
      if (dt > 0 && speed > 1) {
        setClimbDistanceM((d) =>
          Math.min(climbProfile!.lengthM, d + (speed / 3.6) * dt),
        );
      }
    }
    lastTelemetryMs.current = now;
  }, [climbWorkout, sessionState, telemetry, climbProfile]);

  useEffect(() => {
    if (!climbWorkout || sessionState !== "active" || !climbSample) return;
    const nextGrade = climbSample.gradePercent;
    if (lastSentGrade.current != null && Math.abs(nextGrade - lastSentGrade.current) < 0.1) {
      return;
    }
    lastSentGrade.current = nextGrade;
    setGrade(nextGrade);
    setMode("sim");
    void setControlMode("sim", {
      simulation: { gradePercent: nextGrade, windSpeedMs: 0 },
    }).catch((e) => setError(String(e)));
  }, [climbWorkout, sessionState, climbSample]);

  useEffect(() => {
    if (climbWorkout) return;
    if (!activeWorkout || sessionState !== "active" || !current) return;
    const key = `${current.startOffsetSecs}-${current.label}-${current.targetWatts}`;
    if (lastStepKey.current === key) return;
    lastStepKey.current = key;

    if (simWorkout) {
      const nextGrade = currentGrade;
      setGrade(nextGrade);
      setMode("sim");
      void setControlMode("sim", {
        simulation: { gradePercent: nextGrade, windSpeedMs: 0 },
      }).catch((e) => setError(String(e)));
      return;
    }

    setTargetPowerState(current.targetWatts);
    setMode("erg");
    void setControlMode("erg", { targetPower: current.targetWatts }).catch((e) =>
      setError(String(e)),
    );
  }, [activeWorkout, sessionState, current, simWorkout, currentGrade, climbWorkout]);

  async function applyMode(nextMode: ControlMode) {
    setMode(nextMode);
    try {
      await setControlMode(nextMode, {
        targetPower,
        resistance,
        simulation: { gradePercent: grade, windSpeedMs: wind },
      });
    } catch (e) {
      setError(String(e));
    }
  }

  async function handleTargetChange(watts: number) {
    setTargetPowerState(watts);
    if (mode === "erg" && !activeWorkout) {
      try {
        await setTargetPower(watts);
      } catch (e) {
        setError(String(e));
      }
    }
  }

  const shownTarget = activeWorkout && current ? current.targetWatts : targetPower;
  const ergTarget = activeWorkout ? !climbWorkout && !simWorkout : mode === "erg";

  function nudgeWatts(delta: number) {
    // Con un allenamento lo scarto vale per tutti i blocchi che restano: l'invio al rullo lo fa l'effetto sul passo.
    if (activeWorkout) setWattOffset((w) => w + delta);
    else
      void handleTargetChange(
        Math.min(MAX_TARGET_WATTS, Math.max(MIN_TARGET_WATTS, targetPower + delta)),
      );
  }

  function handleSkipBlock() {
    if (!current || workoutDone) return;
    setSkippedSecs(current.blockEndSecs - elapsed);
  }

  /** Lascia l'allenamento e continua la stessa sessione in modalità libera. */
  function handleSkipWorkout() {
    if (!confirmSkip) {
      setConfirmSkip(true);
      return;
    }
    setConfirmSkip(false);
    setWattOffset(0);
    setSkippedSecs(0);
    onClearWorkout();
  }

  async function handleStart() {
    setError(null);
    setSkippedSecs(0);
    lastStepKey.current = null;
    try {
      await startSession();
      physioRef.current = { wbal: model?.wPrime ?? 0, lastMs: null, window: [], choG: 0 };
      setPhysio(null);
      lastTelemetryMs.current = null;
      lastSentGrade.current = null;
      setClimbDistanceM(0);
      if (climbWorkout && climbProfile) {
        const start = sampleAtDistance(climbProfile, 0);
        lastSentGrade.current = start.gradePercent;
        setGrade(start.gradePercent);
        setMode("sim");
        await setControlMode("sim", {
          simulation: { gradePercent: start.gradePercent, windSpeedMs: 0 },
        });
      } else if (activeWorkout && simWorkout && timeline[0]) {
        const startGrade =
          timeline[0].gradePercent ?? pctFtpToGrade(timeline[0].targetPctFtp);
        setGrade(startGrade);
        setMode("sim");
        await setControlMode("sim", {
          simulation: { gradePercent: startGrade, windSpeedMs: 0 },
        });
      } else {
        const startWatts =
          activeWorkout && timeline[0] ? timeline[0].targetWatts : targetPower;
        setTargetPowerState(startWatts);
        setMode("erg");
        await setControlMode("erg", { targetPower: startWatts });
      }
      setSessionState("active");
      setSessionStart(Date.now());
      setElapsed(0);
    } catch (e) {
      setError(String(e));
    }
  }

  async function handlePauseResume() {
    setError(null);
    try {
      if (sessionState === "active") {
        await pauseSession();
        setSessionState("paused");
      } else if (sessionState === "paused") {
        await resumeSession();
        // La pausa non deve far avanzare né il cronometro né l'allenamento.
        setSessionStart(Date.now() - elapsed * 1000);
        setSessionState("active");
      }
    } catch (e) {
      setError(String(e));
    }
  }

  async function handleEnd() {
    setError(null);
    try {
      const summary = await endSession();
      onSessionEnd(summary);
    } catch (e) {
      setError(String(e));
    }
  }

  // Solo aspetto: cosa mostrare grande accanto ai watt.
  const climbLeftKm = climbProfile ? Math.max(0, climbProfile.lengthM - climbDistanceM) / 1000 : 0;
  const blockLeft = current
    ? Math.max(0, current.durationSecs - Math.round(progress * current.durationSecs))
    : 0;
  const showGradeTarget =
    climbWorkout || (simWorkout && Boolean(activeWorkout)) || (!activeWorkout && mode === "sim");
  const goal = showGradeTarget
    ? { label: "Pendenza", value: (activeWorkout ? currentGrade : grade).toFixed(1), unit: "%" }
    : !activeWorkout && mode === "resistance"
      ? { label: "Resistenza", value: String(resistance), unit: "%" }
      : { label: "Obiettivo", value: String(shownTarget), unit: "W" };
  const remaining = climbWorkout
    ? { label: "Mancano", value: climbLeftKm.toFixed(2), unit: "km" }
    : activeWorkout
      ? { label: "Fine blocco", value: current ? formatClock(blockLeft) : "—", unit: "" }
      : { label: "Tempo", value: formatClock(elapsed), unit: "" };
  const nextText =
    !climbWorkout && activeWorkout && next
      ? `Poi ${simWorkout && next.gradePercent != null ? `${next.gradePercent.toFixed(1)}%` : `${next.targetWatts} W`} · ${next.label}`
      : null;
  const power = telemetry?.power;

  return (
    <section className="page live-page">
      <PageHeader
        title={climbWorkout && climbProfile ? climbProfile.name : (activeWorkout?.name ?? "Pedalata libera")}
        sub={connection.deviceName ?? "Rullo"}
        actions={
          <button type="button" className="btn btn--ghost btn--small" onClick={onBack}>
            ← Indietro
          </button>
        }
      />

      {error && <Alert>{error}</Alert>}

      <div className="card live-hero">
        <div className="live-hero__cell live-hero__cell--power">
          <span className="live-label">Potenza</span>
          <strong>
            {power ?? "—"}
            <small>W</small>
          </strong>
        </div>
        <div className="live-hero__cell">
          <span className="live-label">
            {goal.label}
            {current && activeWorkout && !climbWorkout ? ` · ${current.label}` : ""}
          </span>
          <strong>
            {goal.value}
            <small>{goal.unit}</small>
          </strong>
          {!showGradeTarget && activeWorkout && current && (
            <span className="live-label">{current.targetPctFtp}% FTP</span>
          )}
        </div>
        <div className="live-hero__cell">
          <span className="live-label">{remaining.label}</span>
          <strong>
            {remaining.value}
            <small>{remaining.unit}</small>
          </strong>
          {nextText && <span className="live-label">{nextText}</span>}
        </div>
        {!climbWorkout && activeWorkout && current && (
          <div className="live-hero__bar">
            <div style={{ width: `${progress * 100}%` }} />
          </div>
        )}
      </div>

      <div className="live-secondary">
        <Metric label="Cadenza" value={telemetry?.cadence?.toFixed(0) ?? "—"} unit="rpm" />
        <Metric label="Battito" value={telemetry?.heartRate?.toString() ?? "—"} unit="bpm" />
        <Metric
          label="W/kg"
          value={power != null ? (power / Math.max(35, profile.weightKg)).toFixed(1) : "—"}
          unit=""
        />
        <Metric label="Velocità" value={telemetry?.speedKmh?.toFixed(1) ?? "—"} unit="km/h" />
        {climbWorkout && (
          <Metric label="Stima per salire" value={climbingNow ? String(climbWatts) : "—"} unit={climbingNow ? "W" : ""} />
        )}
        {activeWorkout && <Metric label="Tempo" value={formatClock(elapsed)} unit="" />}
      </div>

      <div className="live-bar">
        {ergTarget && (
          <div className="live-stepper">
            <button
              type="button"
              className="btn live-stepper__btn"
              aria-label={`Abbassa di ${WATT_STEP} watt`}
              disabled={shownTarget <= MIN_TARGET_WATTS}
              onClick={() => nudgeWatts(-WATT_STEP)}
            >
              −{WATT_STEP}
            </button>
            <div className="live-stepper__value" aria-live="polite">
              <strong>{shownTarget} W</strong>
              {activeWorkout && wattOffset !== 0 ? (
                <button type="button" onClick={() => setWattOffset(0)}>
                  {wattOffset > 0 ? "+" : "−"}
                  {Math.abs(wattOffset)} W · azzera
                </button>
              ) : (
                <small>obiettivo</small>
              )}
            </div>
            <button
              type="button"
              className="btn live-stepper__btn"
              aria-label={`Alza di ${WATT_STEP} watt`}
              disabled={shownTarget >= MAX_TARGET_WATTS}
              onClick={() => nudgeWatts(WATT_STEP)}
            >
              +{WATT_STEP}
            </button>
          </div>
        )}
        {activeWorkout && sessionState !== "idle" && (
          <div className="live-bar__group">
            {!climbWorkout && (
              <button type="button" className="btn btn--ghost btn--large" disabled={workoutDone} onClick={handleSkipBlock}>
                Salta blocco
              </button>
            )}
            <button
              type="button"
              className={`btn btn--large ${confirmSkip ? "btn--danger" : "btn--ghost"}`}
              onClick={handleSkipWorkout}
            >
              {confirmSkip ? "Tocca ancora per saltarlo" : "Salta allenamento"}
            </button>
          </div>
        )}
        <div className="live-bar__group live-bar__session">
          {activeWorkout && sessionState === "idle" && (
            <button type="button" className="btn btn--ghost btn--large" onClick={onClearWorkout}>
              Rimuovi allenamento
            </button>
          )}
          {sessionState === "idle" ? (
            <button type="button" className="btn btn--primary btn--large" onClick={() => void handleStart()}>
              Avvia sessione
            </button>
          ) : (
            <>
              <button
                type="button"
                className={`btn btn--large ${sessionState === "paused" ? "btn--primary" : ""}`}
                onClick={() => void handlePauseResume()}
              >
                {sessionState === "active" ? "Pausa" : "Riprendi"}
              </button>
              <button type="button" className="btn btn--danger btn--large" onClick={() => void handleEnd()}>
                Termina
              </button>
            </>
          )}
        </div>
      </div>

      {!activeWorkout && (
        <Card className="live-mode">
          <div className="seg live-mode__seg" role="group" aria-label="Modalità del rullo">
            {(["erg", "resistance", "sim"] as ControlMode[]).map((m) => (
              <button key={m} type="button" aria-pressed={mode === m} onClick={() => void applyMode(m)}>
                {m === "erg" ? "ERG" : m === "resistance" ? "Resistenza" : "Sim"}
              </button>
            ))}
          </div>

          {mode === "erg" && (
            <label className="live-slider">
              <span>Potenza</span>
              <input
                type="range"
                min={50}
                max={500}
                step={5}
                value={targetPower}
                onChange={(e) => void handleTargetChange(Number(e.target.value))}
              />
              <strong>{targetPower} W</strong>
            </label>
          )}

          {mode === "resistance" && (
            <label className="live-slider">
              <span>Resistenza</span>
              <input
                type="range"
                min={0}
                max={100}
                step={1}
                value={resistance}
                onChange={(e) => setResistance(Number(e.target.value))}
                onMouseUp={() => void applyMode("resistance")}
                onTouchEnd={() => void applyMode("resistance")}
              />
              <strong>{resistance}%</strong>
            </label>
          )}

          {mode === "sim" && (
            <>
              <label className="live-slider">
                <span>Pendenza</span>
                <input
                  type="range"
                  min={-10}
                  max={20}
                  step={0.5}
                  value={grade}
                  onChange={(e) => setGrade(Number(e.target.value))}
                  onMouseUp={() => void applyMode("sim")}
                  onTouchEnd={() => void applyMode("sim")}
                />
                <strong>{grade.toFixed(1)}%</strong>
              </label>
              <label className="live-slider">
                <span>Vento</span>
                <input
                  type="range"
                  min={0}
                  max={15}
                  step={0.5}
                  value={wind}
                  onChange={(e) => setWind(Number(e.target.value))}
                  onMouseUp={() => void applyMode("sim")}
                  onTouchEnd={() => void applyMode("sim")}
                />
                <strong>{wind.toFixed(1)} m/s</strong>
              </label>
            </>
          )}
        </Card>
      )}

      {climbWorkout && climbProfile ? (
        <Card
          title="Salita"
          actions={
            <span className="muted-copy num">
              {(climbDistanceM / 1000).toFixed(2)} / {(climbProfile.lengthM / 1000).toFixed(1)} km ·{" "}
              {climbSample?.elevationM.toFixed(0)} m
            </span>
          }
        >
          <ClimbProfileChart
            profile={climbProfile}
            riderKg={profile.weightKg}
            height={160}
            distanceM={climbDistanceM}
          />
        </Card>
      ) : (
        activeWorkout && (
          <Card className="live-workout">
            <WorkoutTimeline
              workoutName={activeWorkout.name}
              timeline={timeline}
              elapsedSecs={workoutElapsed}
              current={current}
              next={next}
              stepProgress={progress}
              simMode={simWorkout}
            />
            {timeline.length > 0 && (
              <WorkoutProfileChart
                timeline={timeline}
                ftp={profile.ftpWatts}
                height={110}
                elapsedSecs={workoutElapsed}
                showCursor
                showGrade={simWorkout}
              />
            )}
          </Card>
        )
      )}

      <PowerChart
        telemetry={telemetry}
        targetPower={climbWorkout ? (climbingNow ? climbWatts : undefined) : shownTarget}
      />

      {model && (
        <dl className="live-physio">
          <div>
            <dt>W' residuo</dt>
            <dd>
              {physio ? `${(physio.wbal / 1000).toFixed(1)} / ${(model.wPrime / 1000).toFixed(1)} kJ` : `${(model.wPrime / 1000).toFixed(1)} kJ`}
            </dd>
            <div className="wbal-bar">
              <div
                className="wbal-bar__fill"
                style={{ width: `${physio ? Math.round((physio.wbal / model.wPrime) * 100) : 100}%` }}
              />
            </div>
          </div>
          <div>
            <dt>Lattato stimato (3')</dt>
            <dd>{physio ? `${physio.lactate.toFixed(1)} mmol/l` : "—"}</dd>
          </div>
          <div>
            <dt>Carboidrati ora · totali</dt>
            <dd>{physio ? `${physio.choGh} g/h · ${Math.round(physio.choG)} g` : "—"}</dd>
          </div>
          <div>
            <dt>CP · LT1 · LT2</dt>
            <dd>
              {model.cp} · {model.lt1} · {model.lt2} W
            </dd>
          </div>
        </dl>
      )}
    </section>
  );
}
