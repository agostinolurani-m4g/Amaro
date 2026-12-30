import { useMemo, useState } from "react";
import { CoachChart } from "./CoachChart";
import { WorkoutProfileChart } from "./WorkoutProfileChart";
import { flattenWorkout, formatDuration } from "../lib/workoutEngine";
import { workoutFromCoachDraft } from "../lib/coachWorkouts";
import { feasibilityLabel } from "../lib/coachLabels";
import { ExerciseFigure } from "./ExerciseFigure";
import { exerciseDose, hasLoad, gymDurationSecs, gymWorkoutFromDraft, planGymWorkout, saveGymDraft } from "../lib/gymStore";
import { RoadSheet, ZwiftButton } from "./ZwiftButton";
import "../styles/gym.css";
import "../styles/coach.css";
import type {
  CoachArtifact,
  CoachPlanSession,
  CoachWorkoutDraft,
  Workout,
} from "../types";

const DAYS = ["Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom"];

interface CoachArtifactCanvasProps {
  artifacts: CoachArtifact[];
  profileFtp: number;
  savedWorkoutNames: Set<string>;
  savedWorkouts: Map<string, Workout>;
  applied?: boolean;
  onSaveWorkout: (draft: CoachWorkoutDraft) => Promise<Workout>;
  onStartWorkout?: (workout: Workout) => void;
  onSavePlan: (sessions: CoachPlanSession[], linkedWorkouts: Workout[]) => Promise<void>;
}

function mondayOf(dateStr: string): Date {
  const d = new Date(`${dateStr}T12:00:00`);
  const dow = (d.getDay() + 6) % 7;
  d.setDate(d.getDate() - dow);
  d.setHours(0, 0, 0, 0);
  return d;
}

function isoDate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function addDays(d: Date, n: number): Date {
  const next = new Date(d);
  next.setDate(next.getDate() + n);
  return next;
}

function PlanArtifact({
  artifact,
  savedWorkouts,
  applied,
  onSave,
}: {
  artifact: Extract<CoachArtifact, { type: "plan" }>;
  savedWorkouts: Workout[];
  applied?: boolean;
  onSave: () => Promise<void>;
}) {
  const [weekOffset, setWeekOffset] = useState(0);
  const [saving, setSaving] = useState(false);

  const sessions = artifact.sessions;
  const firstDate = sessions[0]?.date ?? isoDate(new Date());
  const baseMonday = useMemo(() => mondayOf(firstDate), [firstDate]);
  const weekStart = useMemo(
    () => addDays(baseMonday, weekOffset * 7),
    [baseMonday, weekOffset],
  );
  const weekDays = useMemo(
    () => Array.from({ length: 7 }, (_, i) => addDays(weekStart, i)),
    [weekStart],
  );
  const totalWeeks = artifact.weeks ?? Math.max(1, Math.ceil(sessions.length / 4));

  return (
    <div className="card coach-art">
      <div className="coach-art__head">
        <h3>Piano allenamento</h3>
        <p className="coach-art__meta">
          {sessions.length} sessioni
          {totalWeeks > 1 ? ` · ${totalWeeks} settimane` : ""}
        </p>
      </div>

      <div className="coach-week-nav">
        <button type="button" className="btn btn--ghost btn--small" aria-label="Settimana precedente" onClick={() => setWeekOffset((n) => n - 1)}>
          ‹
        </button>
        <span className="num">
          {weekStart.toLocaleDateString("it-IT", { day: "numeric", month: "short" })}{" "}
          –{" "}
          {addDays(weekStart, 6).toLocaleDateString("it-IT", {
            day: "numeric",
            month: "short",
          })}
        </span>
        <button type="button" className="btn btn--ghost btn--small" aria-label="Settimana successiva" onClick={() => setWeekOffset((n) => n + 1)}>
          ›
        </button>
      </div>

      <ul className="coach-week">
        {weekDays.map((day, i) => {
          const key = isoDate(day);
          const session = sessions.find((p) => p.date === key);
          return (
            <li key={key} className={session ? "coach-week__day coach-week__day--on" : "coach-week__day"}>
              <span className="coach-week__date num">
                {DAYS[i]} {day.getDate()}
              </span>
              {session ? (
                <span className="coach-week__body">
                  <strong>{session.name}</strong>
                  <span className="coach-week__desc" title={session.description}>
                    {formatDuration(Math.round(session.durationMin * 60))}
                    {session.description ? ` · ${session.description}` : ""}
                  </span>
                </span>
              ) : (
                <span className="coach-week__body">
                  <span>Riposo</span>
                </span>
              )}
            </li>
          );
        })}
      </ul>

      {applied ? (
        <p className="coach-art__meta">Piano già scritto sul calendario (28 giorni).</p>
      ) : (
        <button
          type="button"
          className="btn btn--tonal"
          disabled={saving || sessions.length === 0}
          onClick={() => {
            setSaving(true);
            void onSave().finally(() => setSaving(false));
          }}
        >
          Salva piano sul calendario
        </button>
      )}
      {savedWorkouts.length > 0 && (
        <details className="coach-more">
          <summary>Workout salvati · {savedWorkouts.length}</summary>
          <p className="coach-art__meta">{savedWorkouts.map((w) => w.name).join(", ")}</p>
        </details>
      )}
    </div>
  );
}

function WorkoutArtifact({
  artifact,
  profileFtp,
  saved,
  savedWorkout,
  onSave,
  onStart,
}: {
  artifact: Extract<CoachArtifact, { type: "workout" }>;
  profileFtp: number;
  saved: boolean;
  savedWorkout?: Workout;
  onSave: () => Promise<Workout>;
  onStart?: (workout: Workout) => void;
}) {
  const [workout, setWorkout] = useState<Workout | null>(savedWorkout ?? null);
  const [saving, setSaving] = useState(false);

  const preview = useMemo(() => workoutFromCoachDraft(artifact.draft), [artifact.draft]);
  const timeline = useMemo(
    () => flattenWorkout(preview, profileFtp || 200),
    [preview, profileFtp],
  );

  async function handleSave() {
    setSaving(true);
    try {
      const savedW = await onSave();
      setWorkout(savedW);
    } finally {
      setSaving(false);
    }
  }

  const active = workout ?? savedWorkout;

  const prediction = artifact.draft.prediction;

  return (
    <div className="card coach-art">
      <div className="coach-art__head">
        <h3>{artifact.draft.name}</h3>
        {artifact.draft.description && <p className="coach-art__meta">{artifact.draft.description}</p>}
      </div>
      <WorkoutProfileChart timeline={timeline} ftp={profileFtp || undefined} height={150} />
      {prediction && (
        <>
          <p className={`coach-art__meta num coach-art__feas--${prediction.feasibility}`}>
            {Math.round(prediction.durationSecs / 60)}′ · TSS {prediction.tss} · {feasibilityLabel(prediction.feasibility)}
          </p>
          <details className="coach-more">
            <summary>Previsione</summary>
            <p className="num">
              IF {prediction.ifactor} · {prediction.kj} kJ · CHO ~{prediction.choG} g · W′bal min {prediction.wbalMinPct}%
            </p>
          </details>
        </>
      )}
      {artifact.draft.roadSheet && <RoadSheet text={artifact.draft.roadSheet} />}
      <div className="coach-actions">
        <button type="button" className="btn btn--tonal" disabled={saving || saved} onClick={() => void handleSave()}>
          {saved ? "Salvato" : "Salva in Allenamenti"}
        </button>
        {onStart && active && (
          <button type="button" className="btn" onClick={() => onStart(active)}>
            Avvia
          </button>
        )}
        <ZwiftButton workout={active ?? artifact.draft} />
      </div>
    </div>
  );
}

export function GymArtifact({ artifact }: { artifact: Extract<CoachArtifact, { type: "gym" }> }) {
  const preview = useMemo(() => gymWorkoutFromDraft(artifact.draft), [artifact.draft]);
  const [state, setState] = useState<"idle" | "saving" | "saved" | "planned">("idle");

  async function save(plan: boolean) {
    setState("saving");
    try {
      const saved = await saveGymDraft(artifact.draft);
      if (plan && artifact.date) await planGymWorkout(saved, artifact.date);
      setState(plan ? "planned" : "saved");
    } catch {
      setState("idle");
    }
  }

  const day = artifact.date ? `${artifact.date.slice(8)}/${artifact.date.slice(5, 7)}` : "";

  return (
    <div className="card coach-art">
      <div className="coach-art__head">
        <h3>{preview.name}</h3>
        <p className="coach-art__meta">
          Palestra · {preview.exercises.length} esercizi · ~{Math.round(gymDurationSecs(preview) / 60)} min
          {preview.description ? ` · ${preview.description}` : ""}
        </p>
      </div>
      <ol className="gym-exlist">
        {preview.exercises.map((e) => (
          <li key={e.id}>
            <ExerciseFigure figure={e.figure} loaded={hasLoad(e)} size={64} still />
            <div>
              <strong>{e.name}</strong>
              <span className="gym-exlist__dose">
                {exerciseDose(e)} · recupero {e.restSecs}″
              </span>
              {e.description && <p>{e.description}</p>}
            </div>
          </li>
        ))}
      </ol>
      {state === "saved" || state === "planned" ? (
        <p className="coach-art__meta">
          {state === "planned" ? `Salvata e messa in calendario il ${day}.` : "Salvata."} La trovi in Palestra: premi Avvia per la sessione guidata.
        </p>
      ) : (
        <div className="coach-actions">
          {artifact.date && (
            <button type="button" className="btn btn--tonal" disabled={state === "saving"} onClick={() => void save(true)}>
              Salva e metti in calendario il {day}
            </button>
          )}
          <button type="button" className={`btn ${artifact.date ? "btn--ghost" : "btn--tonal"}`} disabled={state === "saving"} onClick={() => void save(false)}>
            Salva in Palestra
          </button>
        </div>
      )}
    </div>
  );
}

export function CoachArtifactCanvas({
  artifacts,
  profileFtp,
  savedWorkoutNames,
  savedWorkouts,
  applied,
  onSaveWorkout,
  onStartWorkout,
  onSavePlan,
}: CoachArtifactCanvasProps) {
  const savedList = useMemo(() => [...savedWorkouts.values()], [savedWorkouts]);

  if (artifacts.length === 0) return null;

  // In ordine di arrivo: le chiavi restano stabili quando ne nasce una nuova (come in una chat).
  return (
    <div className="coach-arts">
      {artifacts.map((artifact, index) => {
        const key = `${artifact.type}-${index}`;

        if (artifact.type === "workout") {
          return (
            <WorkoutArtifact
              key={key}
              artifact={artifact}
              profileFtp={profileFtp}
              saved={savedWorkoutNames.has(artifact.draft.name.toLowerCase())}
              savedWorkout={savedWorkouts.get(artifact.draft.name.toLowerCase())}
              onSave={() => onSaveWorkout(artifact.draft)}
              onStart={onStartWorkout}
            />
          );
        }

        if (artifact.type === "plan") {
          return (
            <PlanArtifact
              key={key}
              artifact={artifact}
              savedWorkouts={savedList}
              applied={applied}
              onSave={() => onSavePlan(artifact.sessions, savedList)}
            />
          );
        }

        if (artifact.type === "gym") {
          return <GymArtifact key={key} artifact={artifact} />;
        }

        if (artifact.type === "chart") {
          return (
            <div key={key} className="card coach-art">
              <CoachChart chart={artifact.chart} />
            </div>
          );
        }

        if (artifact.type === "sources") {
          return (
            <details key={key} className="card coach-art coach-more">
              <summary>Fonti dal web · {artifact.results.length}</summary>
              <p className="coach-art__meta">{artifact.query}</p>
              <ul className="coach-sources">
                {artifact.results.map((result) => (
                  <li key={result.url}>
                    <a href={result.url} target="_blank" rel="noreferrer">
                      {result.title}
                    </a>
                    {result.snippet && <p>{result.snippet}</p>}
                  </li>
                ))}
              </ul>
            </details>
          );
        }

        return null;
      })}
    </div>
  );
}
