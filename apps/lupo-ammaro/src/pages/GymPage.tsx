import { useCallback, useEffect, useState } from "react";
import { ExerciseFigure } from "../components/ExerciseFigure";
import { Alert, Card, EmptyState, PageHeader, Skeleton } from "../components/ui";
import { GymPlayer, clearSavedGymSession, loadSavedGymSession, type SavedGymSession } from "../components/GymPlayer";
import { listCalendar, todayIso } from "../hooks/useStorage";
import { openExternalUrl } from "../lib/amaroAuth";
import { GYM_CATALOG, exerciseFromCatalog, videoSearchUrl } from "../lib/gymLibrary";
import {
  cleanExercise,
  deleteGymWorkout,
  exerciseDose,
  hasLoad,
  gymDurationSecs,
  listGymWorkouts,
  newGymWorkout,
  planGymWorkout,
  saveGymWorkout,
} from "../lib/gymStore";
import type { CalendarEntry, GymExercise, GymFigure, GymWorkout } from "../types";
import "../styles/gym.css";

const FIGURE_LABELS: Record<GymFigure, string> = {
  squat: "Squat",
  deadlift: "Stacco",
  lunge: "Affondo",
  stepup: "Step-up",
  bridge: "Ponte",
  calf: "Polpacci",
  legpress: "Leg press",
  plank: "Plank",
  sideplank: "Plank laterale",
  pushup: "Piegamenti",
  row: "Rematore",
  press: "Spinta sopra la testa",
  pullup: "Trazioni",
  crunch: "Crunch",
  superman: "Superman",
  stretch: "Allungamento",
};

const GROUPS = ["Gambe", "Core", "Parte alta", "Mobilità"] as const;

export interface GymStartRequest {
  workout: GymWorkout;
  entry?: CalendarEntry;
}

interface Props {
  /** Sessione da avviare subito (arriva dal calendario o da Oggi) */
  startRequest?: GymStartRequest | null;
  onStartHandled?: () => void;
}

function num(value: string, fallback: number): number {
  const n = Number(value.replace(",", "."));
  return Number.isFinite(n) ? n : fallback;
}

function ExerciseEditor({
  exercise,
  onChange,
  onRemove,
  onMove,
}: {
  exercise: GymExercise;
  onChange: (next: GymExercise) => void;
  onRemove: () => void;
  onMove: (delta: number) => void;
}) {
  const timed = exercise.durationSecs != null;
  const set = (patch: Partial<GymExercise>) => onChange({ ...exercise, ...patch });
  return (
    <div className="gym-edit-ex card">
      <div className="gym-edit-ex__head">
        <ExerciseFigure figure={exercise.figure} loaded={hasLoad(exercise)} size={64} still />
        <input
          className="gym-edit-ex__name"
          type="text"
          value={exercise.name}
          placeholder="Nome dell'esercizio"
          onChange={(e) => set({ name: e.target.value })}
        />
        <div className="gym-edit-ex__order">
          <button type="button" className="icon-btn" onClick={() => onMove(-1)} aria-label="Sposta su" title="Sposta su">↑</button>
          <button type="button" className="icon-btn" onClick={() => onMove(1)} aria-label="Sposta giù" title="Sposta giù">↓</button>
          <button type="button" className="icon-btn" onClick={onRemove} aria-label="Togli esercizio" title="Togli esercizio">✕</button>
        </div>
      </div>
      <div className="gym-edit-ex__grid">
        <label>
          <span>Serie</span>
          <input type="number" min={1} max={12} value={exercise.sets} onChange={(e) => set({ sets: num(e.target.value, 3) })} />
        </label>
        <label>
          <span>Tipo</span>
          <select
            value={timed ? "time" : "reps"}
            onChange={(e) =>
              e.target.value === "time"
                ? set({ durationSecs: exercise.durationSecs ?? 30, reps: undefined })
                : set({ reps: exercise.reps ?? 10, durationSecs: undefined })
            }
          >
            <option value="reps">Ripetizioni</option>
            <option value="time">A tempo</option>
          </select>
        </label>
        <label>
          <span>{timed ? "Secondi" : "Ripetizioni"}</span>
          <input
            type="number"
            min={1}
            value={timed ? exercise.durationSecs : exercise.reps ?? 10}
            onChange={(e) => (timed ? set({ durationSecs: num(e.target.value, 30) }) : set({ reps: num(e.target.value, 10) }))}
          />
        </label>
        <label>
          <span>Carico (kg)</span>
          <input
            type="number"
            min={0}
            step={0.5}
            value={exercise.loadKg ?? ""}
            placeholder="—"
            onChange={(e) => set({ loadKg: e.target.value ? num(e.target.value, 0) : undefined })}
          />
        </label>
        <label>
          <span>Recupero (s)</span>
          <input type="number" min={0} step={5} value={exercise.restSecs} onChange={(e) => set({ restSecs: num(e.target.value, 60) })} />
        </label>
        <label className="gym-edit-ex__check">
          <input type="checkbox" checked={Boolean(exercise.perSide)} onChange={(e) => set({ perSide: e.target.checked || undefined })} />
          <span>Per lato</span>
        </label>
      </div>
      <details className="gym-edit-ex__more">
        <summary>Descrizione, video e disegno</summary>
        <label>
          <span>Come si fa</span>
          <textarea rows={3} value={exercise.description ?? ""} onChange={(e) => set({ description: e.target.value })} />
        </label>
        <label>
          <span>Carico a parole (es. corpo libero, elastico medio)</span>
          <input type="text" value={exercise.loadNote ?? ""} onChange={(e) => set({ loadNote: e.target.value })} />
        </label>
        <label>
          <span>Link a un video</span>
          <input type="url" value={exercise.videoUrl ?? ""} placeholder="https://…" onChange={(e) => set({ videoUrl: e.target.value })} />
        </label>
        <label>
          <span>Disegno</span>
          <select value={exercise.figure ?? ""} onChange={(e) => set({ figure: (e.target.value || undefined) as GymFigure | undefined })}>
            <option value="">Nessuno</option>
            {(Object.keys(FIGURE_LABELS) as GymFigure[]).map((f) => (
              <option key={f} value={f}>
                {FIGURE_LABELS[f]}
              </option>
            ))}
          </select>
        </label>
      </details>
    </div>
  );
}

function WorkoutEditor({ initial, onSaved, onCancel }: { initial: GymWorkout; onSaved: () => void; onCancel: () => void }) {
  const [draft, setDraft] = useState<GymWorkout>(initial);
  const [pick, setPick] = useState("");
  const [busy, setBusy] = useState(false);

  function update(index: number, next: GymExercise) {
    setDraft((d) => ({ ...d, exercises: d.exercises.map((e, i) => (i === index ? next : e)) }));
  }

  function move(index: number, delta: number) {
    setDraft((d) => {
      const to = index + delta;
      if (to < 0 || to >= d.exercises.length) return d;
      const list = [...d.exercises];
      [list[index], list[to]] = [list[to], list[index]];
      return { ...d, exercises: list };
    });
  }

  function add(key: string) {
    const ex: GymExercise =
      key === "_blank" ? { id: crypto.randomUUID(), name: "", sets: 3, reps: 10, restSecs: 60 } : exerciseFromCatalog(key);
    setDraft((d) => ({ ...d, exercises: [...d.exercises, ex] }));
    setPick("");
  }

  async function save() {
    setBusy(true);
    try {
      await saveGymWorkout({
        ...draft,
        name: draft.name.trim() || "Scheda palestra",
        description: draft.description?.trim() || undefined,
        exercises: draft.exercises.filter((e) => e.name.trim()).map((e) => cleanExercise(e)),
      });
      onSaved();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="gym-editor">
      <label className="field">
        <span>Nome della scheda</span>
        <input type="text" value={draft.name} placeholder="Es. Forza gambe del martedì" onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
      </label>
      <label className="field">
        <span>Descrizione</span>
        <input type="text" value={draft.description ?? ""} onChange={(e) => setDraft({ ...draft, description: e.target.value })} />
      </label>

      {draft.exercises.map((e, i) => (
        <ExerciseEditor
          key={e.id}
          exercise={e}
          onChange={(next) => update(i, next)}
          onRemove={() => setDraft((d) => ({ ...d, exercises: d.exercises.filter((_, j) => j !== i) }))}
          onMove={(delta) => move(i, delta)}
        />
      ))}

      <div className="gym-editor__add">
        <select value={pick} onChange={(e) => e.target.value && add(e.target.value)}>
          <option value="">+ Aggiungi un esercizio…</option>
          <option value="_blank">Esercizio vuoto (lo scrivo io)</option>
          {GROUPS.map((g) => (
            <optgroup key={g} label={g}>
              {GYM_CATALOG.filter((c) => c.group === g).map((c) => (
                <option key={c.key} value={c.key}>
                  {c.name}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
      </div>

      <div className="gym-editor__actions">
        <button type="button" className="btn btn--primary" disabled={busy || draft.exercises.length === 0} onClick={() => void save()}>
          Salva scheda
        </button>
        <button type="button" className="btn btn--ghost" onClick={onCancel}>
          Annulla
        </button>
        <span className="muted-copy">~{Math.round(gymDurationSecs(draft) / 60)} min</span>
      </div>
    </div>
  );
}

export function GymPage({ startRequest, onStartHandled }: Props) {
  const today = todayIso();
  const [workouts, setWorkouts] = useState<GymWorkout[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const [editing, setEditing] = useState<GymWorkout | null>(null);
  const [active, setActive] = useState<{ workout: GymWorkout; entry?: CalendarEntry; resume?: SavedGymSession | null } | null>(null);
  const [saved, setSaved] = useState<SavedGymSession | null>(() => loadSavedGymSession());
  const [planDate, setPlanDate] = useState(today);
  const [flash, setFlash] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setWorkouts(await listGymWorkouts());
    setLoaded(true);
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    if (!startRequest) return;
    setActive({ workout: startRequest.workout, entry: startRequest.entry });
    setEditing(null);
    onStartHandled?.();
  }, [startRequest, onStartHandled]);

  const resumable = saved ? workouts.find((w) => w.id === saved.workoutId) : undefined;

  async function resume() {
    if (!saved || !resumable) return;
    const entry = saved.entryId ? (await listCalendar().catch(() => [])).find((e) => e.id === saved.entryId) : undefined;
    setActive({ workout: resumable, entry, resume: saved });
  }

  if (active) {
    return (
      <section className="page gym-page gym-page--player">
        <GymPlayer
          key={active.workout.id}
          workout={active.workout}
          plannedEntry={active.entry}
          resume={active.resume}
          onExit={() => {
            setActive(null);
            setSaved(loadSavedGymSession());
          }}
          onSaved={() => {
            setActive(null);
            setSaved(null);
            setFlash("Seduta salvata nel calendario.");
            void refresh();
          }}
        />
      </section>
    );
  }

  if (editing) {
    return (
      <section className="page page--narrow gym-page">
        <PageHeader title={editing.id ? "Modifica scheda" : "Nuova scheda"} />
        <WorkoutEditor
          initial={editing}
          onCancel={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            void refresh();
          }}
        />
      </section>
    );
  }

  return (
    <section className="page page--narrow gym-page">
      <PageHeader
        title="Palestra"
        actions={
          <button type="button" className="btn" onClick={() => setEditing(newGymWorkout())}>
            + Nuova scheda
          </button>
        }
      />

      {flash && (
        <div className="gym-flash" onClick={() => setFlash(null)}>
          <Alert tone="ok">{flash}</Alert>
        </div>
      )}

      {saved && resumable && (
        <Card tone="accent" className="gym-resume">
          <p>
            <strong>{resumable.name}</strong> è a metà.
          </p>
          <div className="gym-card__actions">
            {/* una sola primaria: se c'è una scheda aperta, è il suo Avvia */}
            <button type="button" className={openId ? "btn" : "btn btn--primary"} onClick={() => void resume()}>
              Riprendi
            </button>
            <button
              type="button"
              className="btn btn--ghost"
              onClick={() => {
                clearSavedGymSession();
                setSaved(null);
              }}
            >
              Scarta
            </button>
          </div>
        </Card>
      )}

      {!loaded && <Skeleton rows={4} />}
      {loaded && workouts.length === 0 && <EmptyState title="Nessuna scheda" text="Creane una o chiedila al coach." />}

      <div className="gym-list">
        {workouts.map((w) => {
          const open = openId === w.id;
          return (
            <Card key={w.id} className={`gym-card${open ? " gym-card--open" : ""}`}>
              <div className="gym-card__row">
                <button
                  type="button"
                  className="gym-card__head"
                  aria-expanded={open}
                  onClick={() => setOpenId(open ? null : w.id)}
                >
                  <ExerciseFigure figure={w.exercises[0]?.figure} loaded={w.exercises[0] ? hasLoad(w.exercises[0]) : false} size={56} still />
                  <span className="gym-card__title">
                    <strong>{w.name}</strong>
                    <small className="num">
                      {w.exercises.length} esercizi · ~{Math.round(gymDurationSecs(w) / 60)} min
                      {w.source === "coach" ? " · dal coach" : w.presetId ? " · scheda pronta" : ""}
                    </small>
                  </span>
                </button>
                <button
                  type="button"
                  className={open ? "btn btn--primary gym-card__start" : "btn gym-card__start"}
                  disabled={w.exercises.length === 0}
                  onClick={() => setActive({ workout: w })}
                >
                  Avvia
                </button>
              </div>

              {open && (
                <div className="gym-card__body">
                  {w.description && <p className="muted-copy">{w.description}</p>}
                  <div className="gym-card__actions">
                    <input
                      type="date"
                      aria-label="Giorno in calendario"
                      min={today}
                      value={planDate}
                      onChange={(e) => e.target.value && setPlanDate(e.target.value)}
                    />
                    <button
                      type="button"
                      className="btn"
                      onClick={() =>
                        void planGymWorkout(w, planDate).then(() =>
                          setFlash(`"${w.name}" messa in calendario il ${planDate.slice(8)}/${planDate.slice(5, 7)}.`),
                        )
                      }
                    >
                      Metti in calendario
                    </button>
                  </div>
                  <ol className="gym-exlist">
                    {w.exercises.map((e) => (
                      <li key={e.id}>
                        <ExerciseFigure figure={e.figure} loaded={hasLoad(e)} size={76} />
                        <div>
                          <strong>{e.name}</strong>
                          <span className="gym-exlist__dose num">
                            {exerciseDose(e)} · recupero {e.restSecs}″
                          </span>
                          {e.description && <p>{e.description}</p>}
                          <button
                            type="button"
                            className="btn btn--ghost btn--small gym-video"
                            onClick={() => void openExternalUrl(e.videoUrl ?? videoSearchUrl(e.name))}
                          >
                            {e.videoUrl ? "Guarda il video" : "Cerca un video"}
                          </button>
                        </div>
                      </li>
                    ))}
                  </ol>
                  <div className="gym-card__actions gym-card__manage">
                    <button type="button" className="btn btn--ghost" onClick={() => setEditing(w)}>
                      Modifica
                    </button>
                    <button
                      type="button"
                      className="btn btn--ghost"
                      onClick={() =>
                        setEditing({
                          ...newGymWorkout(),
                          name: `${w.name} (copia)`,
                          description: w.description,
                          exercises: w.exercises.map((e) => ({ ...e, id: crypto.randomUUID() })),
                        })
                      }
                    >
                      Duplica
                    </button>
                    <button type="button" className="btn btn--danger" onClick={() => void deleteGymWorkout(w).then(refresh)}>
                      Elimina
                    </button>
                  </div>
                </div>
              )}
            </Card>
          );
        })}
      </div>
    </section>
  );
}
