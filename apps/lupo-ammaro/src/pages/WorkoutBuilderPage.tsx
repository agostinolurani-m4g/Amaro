import { useEffect, useMemo, useState } from "react";
import { ZwiftButton } from "../components/ZwiftButton";
import {
  createRampBlock,
  createRepeatBlock,
  createStepBlock,
  duplicateWorkout,
  flattenWorkout,
  formatDuration,
  normalizeWorkout,
  workoutTotalDuration,
} from "../lib/workoutEngine";
import {
  deleteWorkout,
  ensurePresetWorkouts,
  getProfile,
  newId,
  saveWorkout,
} from "../hooks/useStorage";
import { getClimbProfile } from "../lib/climbProfiles";
import { wattsForClimb } from "../lib/climbPhysics";
import { isClimbWorkout, isSimWorkout } from "../lib/climbModel";
import { ClimbProfileChart } from "../components/ClimbProfileChart";
import { WorkoutProfileChart } from "../components/WorkoutProfileChart";
import type {
  UserProfile,
  Workout,
  WorkoutBlock,
  WorkoutRampBlock,
  WorkoutRepeatBlock,
  WorkoutStepBlock,
  WorkoutStepKind,
} from "../types";
import { STEP_KIND_LABELS } from "../types";
import { Alert, Card, EmptyState, PageHeader, Tabs } from "../components/ui";
import { NavIcon } from "../components/NavIcon";
import "../styles/workouts.css";

const STEP_KINDS: WorkoutStepKind[] = [
  "warmup",
  "steady",
  "interval",
  "recovery",
  "cooldown",
];

type BuilderTab = "mine" | "classic" | "climb";

const LIST_TABS = [
  { id: "mine", label: "I miei" },
  { id: "classic", label: "Classici" },
  { id: "climb", label: "Salite Amaro" },
] as const;

function wattsLabel(pct: number, ftp: number): string {
  return `${Math.round((ftp * pct) / 100)} W`;
}

function BlockActions({
  onRemove,
  onMoveUp,
  onMoveDown,
  canMoveUp,
  canMoveDown,
}: {
  onRemove: () => void;
  onMoveUp?: () => void;
  onMoveDown?: () => void;
  canMoveUp?: boolean;
  canMoveDown?: boolean;
}) {
  return (
    <div className="wk-block__actions">
      {onMoveUp && (
        <button type="button" className="icon-btn" aria-label="Sposta su" title="Sposta su" disabled={!canMoveUp} onClick={onMoveUp}>
          ↑
        </button>
      )}
      {onMoveDown && (
        <button type="button" className="icon-btn" aria-label="Sposta giù" title="Sposta giù" disabled={!canMoveDown} onClick={onMoveDown}>
          ↓
        </button>
      )}
      <button type="button" className="icon-btn" aria-label="Rimuovi" title="Rimuovi" onClick={onRemove}>
        ✕
      </button>
    </div>
  );
}

interface MoveProps {
  onRemove: () => void;
  onMoveUp: () => void;
  onMoveDown: () => void;
  canMoveUp: boolean;
  canMoveDown: boolean;
}

function StepEditor({
  step,
  ftp,
  onChange,
  ...move
}: {
  step: WorkoutStepBlock;
  ftp: number;
  onChange: (step: WorkoutStepBlock) => void;
} & MoveProps) {
  return (
    <div className="wk-block">
      <div className="wk-block__head">
        <strong>{step.label ?? STEP_KIND_LABELS[step.kind]}</strong>
        <span className="wk-block__watts num">{wattsLabel(step.targetPctFtp, ftp)}</span>
        <BlockActions {...move} />
      </div>
      <div className="wk-block__grid">
        <label className="field wk-wide">
          <span>Etichetta</span>
          <input
            type="text"
            value={step.label ?? ""}
            placeholder={STEP_KIND_LABELS[step.kind]}
            onChange={(e) => onChange({ ...step, label: e.target.value || undefined })}
          />
        </label>
        <label className="field">
          <span>Minuti</span>
          <input
            type="number"
            min={1}
            value={Math.round(step.durationSecs / 60) || ""}
            onChange={(e) =>
              onChange({
                ...step,
                durationSecs: Math.max(60, Number(e.target.value) * 60),
              })
            }
          />
        </label>
        <label className="field">
          <span>Secondi</span>
          <input
            type="number"
            min={10}
            value={step.durationSecs}
            onChange={(e) =>
              onChange({
                ...step,
                durationSecs: Math.max(10, Number(e.target.value)),
              })
            }
          />
        </label>
        <label className="field">
          <span>% FTP</span>
          <input
            type="number"
            min={30}
            max={200}
            value={step.targetPctFtp}
            onChange={(e) =>
              onChange({ ...step, targetPctFtp: Number(e.target.value) })
            }
          />
        </label>
      </div>
    </div>
  );
}

function RampEditor({
  block,
  ftp,
  onChange,
  ...move
}: {
  block: WorkoutRampBlock;
  ftp: number;
  onChange: (block: WorkoutRampBlock) => void;
} & MoveProps) {
  return (
    <div className="wk-block">
      <div className="wk-block__head">
        <strong>{block.label ?? "Rampa"}</strong>
        <span className="wk-block__watts num">
          {wattsLabel(block.targetPctFtp, ftp)} → {wattsLabel(block.targetEndPctFtp, ftp)}
        </span>
        <BlockActions {...move} />
      </div>
      <div className="wk-block__grid">
        <label className="field wk-wide">
          <span>Etichetta</span>
          <input
            type="text"
            value={block.label ?? ""}
            placeholder="Rampa"
            onChange={(e) => onChange({ ...block, label: e.target.value || undefined })}
          />
        </label>
        <label className="field">
          <span>Minuti</span>
          <input
            type="number"
            min={1}
            value={Math.round(block.durationSecs / 60) || ""}
            onChange={(e) =>
              onChange({
                ...block,
                durationSecs: Math.max(60, Number(e.target.value) * 60),
              })
            }
          />
        </label>
        <label className="field">
          <span>Inizio % FTP</span>
          <input
            type="number"
            min={30}
            max={200}
            value={block.targetPctFtp}
            onChange={(e) =>
              onChange({ ...block, targetPctFtp: Number(e.target.value) })
            }
          />
        </label>
        <label className="field">
          <span>Fine % FTP</span>
          <input
            type="number"
            min={30}
            max={200}
            value={block.targetEndPctFtp}
            onChange={(e) =>
              onChange({ ...block, targetEndPctFtp: Number(e.target.value) })
            }
          />
        </label>
      </div>
    </div>
  );
}

function RepeatEditor({
  repeat,
  ftp,
  onChange,
  ...move
}: {
  repeat: WorkoutRepeatBlock;
  ftp: number;
  onChange: (repeat: WorkoutRepeatBlock) => void;
} & MoveProps) {
  return (
    <div className="wk-block">
      <div className="wk-block__head">
        <strong>Ripetizioni</strong>
        <BlockActions {...move} />
      </div>
      <div className="wk-block__grid">
        <label className="field">
          <span>Volte</span>
          <input
            type="number"
            min={1}
            max={50}
            value={repeat.count}
            onChange={(e) => onChange({ ...repeat, count: Number(e.target.value) })}
          />
        </label>
      </div>
      {repeat.steps.map((step, idx) => (
        <div key={step.id} className="wk-block wk-block--nested">
          <div className="wk-block__head">
            <strong>{step.label ?? STEP_KIND_LABELS[step.kind]}</strong>
            <span className="wk-block__watts num">{wattsLabel(step.targetPctFtp, ftp)}</span>
            <BlockActions
              onRemove={() =>
                onChange({
                  ...repeat,
                  steps: repeat.steps.filter((s) => s.id !== step.id),
                })
              }
            />
          </div>
          <div className="wk-block__grid">
            <label className="field">
              <span>Secondi</span>
              <input
                type="number"
                min={10}
                value={step.durationSecs}
                onChange={(e) => {
                  const steps = [...repeat.steps];
                  steps[idx] = { ...step, durationSecs: Number(e.target.value) };
                  onChange({ ...repeat, steps });
                }}
              />
            </label>
            <label className="field">
              <span>% FTP</span>
              <input
                type="number"
                min={30}
                max={200}
                value={step.targetPctFtp}
                onChange={(e) => {
                  const steps = [...repeat.steps];
                  steps[idx] = { ...step, targetPctFtp: Number(e.target.value) };
                  onChange({ ...repeat, steps });
                }}
              />
            </label>
          </div>
        </div>
      ))}
      <div className="wk-add">
        {(["interval", "recovery", "steady"] as WorkoutStepKind[]).map((kind) => (
          <button
            key={kind}
            type="button"
            className="btn btn--ghost btn--small"
            onClick={() => {
              const step = createStepBlock(kind, newId());
              onChange({
                ...repeat,
                steps: [
                  ...repeat.steps,
                  {
                    id: step.id,
                    kind: step.kind,
                    durationSecs: step.durationSecs,
                    targetPctFtp: step.targetPctFtp,
                  },
                ],
              });
            }}
          >
            + {STEP_KIND_LABELS[kind]}
          </button>
        ))}
      </div>
    </div>
  );
}

function BlockEditor({
  block,
  ftp,
  index,
  total,
  onChange,
  onRemove,
  onMoveUp,
  onMoveDown,
}: {
  block: WorkoutBlock;
  ftp: number;
  index: number;
  total: number;
  onChange: (block: WorkoutBlock) => void;
  onRemove: () => void;
  onMoveUp: () => void;
  onMoveDown: () => void;
}) {
  const props = {
    ftp,
    onRemove,
    onMoveUp,
    onMoveDown,
    canMoveUp: index > 0,
    canMoveDown: index < total - 1,
  };

  if (block.type === "step") {
    return <StepEditor step={block} onChange={onChange} {...props} />;
  }
  if (block.type === "ramp") {
    return <RampEditor block={block} onChange={onChange} {...props} />;
  }
  return <RepeatEditor repeat={block} onChange={onChange} {...props} />;
}

export function WorkoutBuilderPage({
  onStartWorkout,
}: {
  onStartWorkout?: (workout: Workout) => void;
}) {
  const [workouts, setWorkouts] = useState<Workout[]>([]);
  const [profile, setProfile] = useState<UserProfile>({
    name: "",
    heightCm: 175,
    weightKg: 70,
    ftpWatts: 200,
  });
  const [tab, setTab] = useState<BuilderTab>("mine");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [draft, setDraft] = useState<Workout | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void Promise.all([ensurePresetWorkouts(), getProfile()])
      .then(([wos, prof]) => {
        setWorkouts(wos);
        setProfile(prof);
      })
      .catch((e) => setError(String(e)));
  }, []);

  const mineWorkouts = useMemo(
    () => workouts.filter((w) => !w.presetId),
    [workouts],
  );

  const listForTab = useMemo(() => {
    if (tab === "mine") return mineWorkouts;
    const prefix = tab === "classic" ? "classic-" : "climb-";
    const seen = new Set<string>();
    return workouts.filter((w) => {
      if (!w.presetId?.startsWith(prefix)) return false;
      const key = w.climbProfileId || w.presetId;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  }, [tab, workouts, mineWorkouts]);

  const total = useMemo(
    () => (draft ? workoutTotalDuration(draft) : 0),
    [draft],
  );

  const timeline = useMemo(
    () => (draft ? flattenWorkout(draft, profile.ftpWatts) : []),
    [draft, profile.ftpWatts],
  );

  function newWorkout() {
    const now = new Date().toISOString();
    const w: Workout = {
      id: "",
      name: "Nuovo allenamento",
      description: "",
      blocks: [createStepBlock("warmup", newId()), createStepBlock("cooldown", newId())],
      category: "custom",
      createdAt: now,
      updatedAt: now,
    };
    setDraft(w);
    setSelectedId(null);
    setTab("mine");
  }

  function editWorkout(w: Workout) {
    setDraft(normalizeWorkout({ ...w, blocks: structuredClone(normalizeWorkout(w).blocks) }));
    setSelectedId(w.id);
  }

  function moveBlock(index: number, direction: -1 | 1) {
    if (!draft) return;
    const next = [...draft.blocks];
    const target = index + direction;
    if (target < 0 || target >= next.length) return;
    [next[index], next[target]] = [next[target], next[index]];
    setDraft({ ...draft, blocks: next });
  }

  async function handleSave() {
    if (!draft) return null;
    setError(null);
    try {
      const saved = await saveWorkout(draft);
      setWorkouts((prev) => {
        const next = prev.filter((w) => w.id !== saved.id);
        return [...next, saved].sort((a, b) => a.name.localeCompare(b.name));
      });
      setDraft(saved);
      setSelectedId(saved.id);
      return saved;
    } catch (e) {
      setError(String(e));
      return null;
    }
  }

  async function handleDelete(id: string) {
    await deleteWorkout(id);
    setWorkouts((prev) => prev.filter((w) => w.id !== id));
    if (selectedId === id) {
      setDraft(null);
      setSelectedId(null);
    }
  }

  async function handleDuplicatePreset(preset: Workout) {
    const copy = duplicateWorkout(preset);
    const saved = await saveWorkout(copy);
    setWorkouts((prev) => [...prev, saved]);
    editWorkout(saved);
    setTab("mine");
  }

  const isPresetDraft = Boolean(draft?.presetId);

  function closeDraft() {
    setDraft(null);
    setSelectedId(null);
  }

  // Telefono: l'editor prende il posto dell'elenco, si riparte dall'alto.
  const draftKey = draft ? selectedId ?? "nuovo" : null;
  useEffect(() => {
    if (draftKey && window.matchMedia("(max-width: 960px)").matches) window.scrollTo(0, 0);
  }, [draftKey]);

  const climbProfile = draft && isClimbWorkout(draft) ? getClimbProfile(draft.climbProfileId) : undefined;

  function addBlock(block: WorkoutBlock) {
    if (draft) setDraft({ ...draft, blocks: [...draft.blocks, block] });
  }

  return (
    <section className={`page wk-page${draft ? " wk-page--open" : ""}`}>
      <PageHeader
        title="Allenamenti"
        actions={
          <button type="button" className={draft ? "btn" : "btn btn--primary"} onClick={newWorkout}>
            + Nuovo
          </button>
        }
      />

      {error && <Alert>{error}</Alert>}

      <div className="wk-layout">
        <aside className="card wk-list">
          <Tabs label="Elenco allenamenti" items={LIST_TABS} value={tab} onChange={setTab} />
          {listForTab.length === 0 ? (
            <p className="muted-copy wk-list__empty">Niente qui, per ora.</p>
          ) : (
            <ul>
              {listForTab.map((w) => (
                <li key={w.id || w.presetId}>
                  <button
                    type="button"
                    className="wk-item"
                    aria-current={selectedId === w.id ? "true" : undefined}
                    onClick={() => editWorkout(w)}
                  >
                    <strong>{w.name}</strong>
                    <span className="num">{formatDuration(workoutTotalDuration(w))}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </aside>

        <div className="wk-editor">
          {!draft ? (
            <div className="card wk-empty">
              <EmptyState
                icon={<NavIcon id="workouts" />}
                title="Scegli un allenamento"
                text="Aprilo dall'elenco o creane uno."
              >
                {tab !== "classic" && (
                  <button type="button" className="btn" onClick={() => setTab("classic")}>
                    Guarda i classici
                  </button>
                )}
              </EmptyState>
            </div>
          ) : (
            <>
              <button type="button" className="btn btn--ghost wk-back" onClick={closeDraft}>
                ← Elenco
              </button>

              <Card>
                {isPresetDraft ? (
                  <h2 className="wk-title">{draft.name}</h2>
                ) : (
                  <label className="field">
                    <span>Nome</span>
                    <input
                      type="text"
                      value={draft.name}
                      onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                    />
                  </label>
                )}
                {draft.description && <p className="muted-copy wk-note">{draft.description}</p>}
                <p className="wk-meta num">
                  {formatDuration(total)}
                  {isClimbWorkout(draft) ? ` · ${profile.weightKg} kg` : ` · FTP ${profile.ftpWatts} W`}
                </p>

                {climbProfile ? (
                  <ClimbProfileChart profile={climbProfile} riderKg={profile.weightKg} />
                ) : (
                  <WorkoutProfileChart timeline={timeline} ftp={profile.ftpWatts} showGrade={isSimWorkout(draft)} />
                )}
                {isClimbWorkout(draft) && (
                  <p className="muted-copy wk-note">
                    Il rullo segue la pendenza. All'8% servono circa {wattsForClimb(profile.weightKg, 8)} W.
                  </p>
                )}

                <div className="wk-actions">
                  {!isPresetDraft && (
                    <button type="button" className="btn btn--primary" onClick={() => void handleSave()}>
                      Salva
                    </button>
                  )}
                  {onStartWorkout && (
                    <button
                      type="button"
                      className={isPresetDraft ? "btn btn--primary" : "btn"}
                      onClick={() => {
                        if (isPresetDraft || draft.id) onStartWorkout(draft);
                        else
                          void handleSave().then((saved) => {
                            if (saved) onStartWorkout(saved);
                          });
                      }}
                    >
                      {isPresetDraft || draft.id ? "Pedala" : "Salva e pedala"}
                    </button>
                  )}
                  {isPresetDraft && (
                    <button
                      type="button"
                      className={onStartWorkout ? "btn" : "btn btn--primary"}
                      onClick={() => void handleDuplicatePreset(draft)}
                    >
                      Aggiungi ai miei
                    </button>
                  )}
                  {(isPresetDraft || draft.id) && <ZwiftButton workout={draft} />}
                  {selectedId && !isPresetDraft && (
                    <button type="button" className="btn btn--danger wk-actions__end" onClick={() => void handleDelete(selectedId)}>
                      Elimina
                    </button>
                  )}
                </div>
              </Card>

              {!isPresetDraft && (
                <>
                  {draft.blocks.map((block, idx) => (
                    <BlockEditor
                      key={block.id}
                      block={block}
                      ftp={profile.ftpWatts}
                      index={idx}
                      total={draft.blocks.length}
                      onChange={(updated) => {
                        const blocks = [...draft.blocks];
                        blocks[idx] = updated;
                        setDraft({ ...draft, blocks });
                      }}
                      onRemove={() =>
                        setDraft({
                          ...draft,
                          blocks: draft.blocks.filter((b) => b.id !== block.id),
                        })
                      }
                      onMoveUp={() => moveBlock(idx, -1)}
                      onMoveDown={() => moveBlock(idx, 1)}
                    />
                  ))}

                  <div className="wk-add" role="group" aria-label="Aggiungi un blocco">
                    {STEP_KINDS.map((kind) => (
                      <button
                        key={kind}
                        type="button"
                        className="btn btn--small"
                        onClick={() => addBlock(createStepBlock(kind, newId()))}
                      >
                        + {STEP_KIND_LABELS[kind]}
                      </button>
                    ))}
                    <button type="button" className="btn btn--small" onClick={() => addBlock(createRampBlock(newId()))}>
                      + Rampa
                    </button>
                    <button type="button" className="btn btn--small" onClick={() => addBlock(createRepeatBlock(newId()))}>
                      + Ripetizioni
                    </button>
                  </div>
                </>
              )}
            </>
          )}
        </div>
      </div>
    </section>
  );
}
