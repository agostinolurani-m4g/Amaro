import { useCallback, useEffect, useState } from "react";
import { Card, EmptyState, PageHeader } from "../components/ui";
import { DailyCheckinCard } from "../components/DailyCheckinCard";
import { CoachProposalCard } from "../components/CoachProposalCard";
import { PainDialog } from "../components/PainDialog";
import { RoadSheet, ZwiftButton, isRoadSheetNote } from "../components/ZwiftButton";
import { listCalendar, listWorkouts, todayIso } from "../hooks/useStorage";
import { COACH_CYCLE_EVENT } from "../lib/coachCycle";
import { getMorning, getSessionAnalysis, listActivePains, updatePain } from "../lib/coachMemory";
import { PAIN_ZONES, painRestrictions } from "../../shared/engine/painRules.mjs";
import { saveCheckin, todayCheckin } from "../lib/athleteStore";
import { applyPlanPatch } from "../lib/coachBriefing";
import { computeCoachProposals } from "../lib/coachProposals";
import { loadSnapshotFromContext } from "../lib/sessionEvaluation";
import { buildCoachContext } from "../hooks/useCoach";
import { lifeBlocksForDate, listLifeBlocks } from "../lib/lifeBlockStore";
import type {
  CalendarEntry,
  CoachProposal,
  DailyCheckin,
  GymWorkout,
  LifeBlock,
  PainEntry,
  SessionAnalysisRecord,
  Workout,
} from "../types";
import "../styles/gym-calendar.css";
import "../styles/coach-today.css";
import { gymDurationSecs, isGymEntry, listGymWorkouts } from "../lib/gymStore";
import { SESSION_TYPE_META } from "../lib/sessionTypes";
import { readinessScore } from "../../shared/engine/planner.mjs";

const DISMISS_PREFIX = "lupo:coach-dismissed:";

function loadDismissed(day: string): string[] {
  try {
    const raw = JSON.parse(window.localStorage.getItem(DISMISS_PREFIX + day) ?? "[]");
    return Array.isArray(raw) ? raw.filter((x) => typeof x === "string") : [];
  } catch {
    return [];
  }
}

function saveDismissed(day: string, ids: string[]): void {
  try {
    window.localStorage.setItem(DISMISS_PREFIX + day, JSON.stringify(ids.slice(-20)));
  } catch {
    // niente storage
  }
}

function shortDate(iso: string): string {
  const [, m, d] = iso.split("-");
  return `${d}/${m}`;
}

function zoneLabel(zone: string): string {
  return (PAIN_ZONES as { id: string; label: string }[]).find((z) => z.id === zone)?.label ?? zone;
}

interface Props {
  onStartGym?: (workout: GymWorkout, plannedEntry?: CalendarEntry) => void;
  onOpenGym?: () => void;
  /** Assente sul telefono, dove non c'è il rullo. */
  onStartWorkout?: (workout: Workout) => void;
}

export function TodayPage({ onStartGym, onOpenGym, onStartWorkout }: Props) {
  const today = todayIso();
  const [entries, setEntries] = useState<CalendarEntry[]>([]);
  const [lifeBlocks, setLifeBlocks] = useState<LifeBlock[]>([]);
  const [checkin, setCheckin] = useState<DailyCheckin | null>(null);
  const [proposal, setProposal] = useState<CoachProposal | null>(null);
  const [gymWorkouts, setGymWorkouts] = useState<GymWorkout[]>([]);
  const [busy, setBusy] = useState(false);
  const [readiness, setReadiness] = useState<number | null>(null);
  const [morning, setMorning] = useState<string | null>(null);
  const [pains, setPains] = useState<PainEntry[]>([]);
  const [workouts, setWorkouts] = useState<Workout[]>([]);
  const [analysis, setAnalysis] = useState<SessionAnalysisRecord | null>(null);
  const [cycleRunning, setCycleRunning] = useState(false);
  const [painOpen, setPainOpen] = useState(false);

  const refresh = useCallback(async () => {
    const [cal, blocks, cin] = await Promise.all([
      listCalendar().catch(() => []),
      listLifeBlocks(),
      todayCheckin(),
    ]);
    setEntries(cal);
    setWorkouts(await listWorkouts().catch(() => [] as Workout[]));
    setMorning(await getMorning(today).catch(() => null));
    const activePains = await listActivePains().catch(() => [] as PainEntry[]);
    setPains(activePains);
    const lastOuting = cal
      .filter((e) => e.entryType !== "planned" && e.sport !== "strength" && e.date <= today)
      .sort((a, b) => b.date.localeCompare(a.date))[0];
    setAnalysis(lastOuting ? await getSessionAnalysis(lastOuting.id).catch(() => null) : null);
    setGymWorkouts(await listGymWorkouts().catch(() => [] as GymWorkout[]));
    setLifeBlocks(blocks);
    setCheckin(cin);
    const ctx = await buildCoachContext().catch(() => null);
    const load = ctx ? loadSnapshotFromContext(ctx) : null;
    setReadiness(load ? readinessScore(cin, load.tsb) : null);
    const props = await computeCoachProposals({
      calendar: cal,
      lifeBlocks: blocks,
      checkin: cin,
      load,
      today,
      pains: activePains,
      context: ctx,
      dismissed: loadDismissed(today),
    }).catch(() => [] as CoachProposal[]);
    setProposal(props[0] ?? null);
  }, [today]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // Il ciclo del coach (commenti, riga del mattino) ricarica la pagina.
  useEffect(() => {
    const onCycle = (ev: Event) => {
      const phase = (ev as CustomEvent<{ phase?: string }>).detail?.phase;
      setCycleRunning(phase === "start");
      void refresh();
    };
    window.addEventListener(COACH_CYCLE_EVENT, onCycle);
    return () => window.removeEventListener(COACH_CYCLE_EVENT, onCycle);
  }, [refresh]);

  const plannedToday = entries.filter((e) => e.entryType === "planned" && e.date === today);
  const planned = plannedToday.find((e) => !isGymEntry(e));
  const gymToday = plannedToday.filter((e) => isGymEntry(e));
  const gymById = new Map(gymWorkouts.map((w) => [w.id, w]));
  const todayLife = lifeBlocksForDate(lifeBlocks, today);

  async function handleCheckin(next: DailyCheckin) {
    await saveCheckin(next);
    setCheckin(next);
    void refresh();
  }

  async function applyProposal() {
    if (!proposal) return;
    setBusy(true);
    try {
      await applyPlanPatch(proposal.planPatch, proposal.workouts ?? []);
      setProposal(null);
      await refresh();
    } finally {
      setBusy(false);
    }
  }

  function dismissProposal() {
    if (!proposal) return;
    saveDismissed(today, [...loadDismissed(today), proposal.id]);
    setProposal(null);
    void refresh();
  }

  async function setPainStatus(id: string, status: PainEntry["status"]) {
    await updatePain(id, { status }).catch(() => undefined);
    await refresh();
  }

  const lastOuting = entries
    .filter((e) => e.entryType !== "planned" && e.sport !== "strength" && e.date <= today)
    .sort((a, b) => b.date.localeCompare(a.date))[0];
  const plannedWorkout = planned?.workoutId ? workouts.find((w) => w.id === planned.workoutId) : undefined;
  const seeDoctor = !!(painRestrictions(pains, today) as { seeDoctor: boolean }).seeDoctor;

  const gymDone = (id: string) => entries.some((e) => e.entryType !== "planned" && e.plannedEntryId === id);
  // Una sola azione principale: il rullo se c'è un allenamento in programma, altrimenti la palestra.
  const rideIsPrimary = !!(plannedWorkout && onStartWorkout);
  const primaryGymId = rideIsPrimary ? undefined : gymToday.find((e) => !gymDone(e.id))?.id;
  const sessionLabel = planned?.sessionType
    ? SESSION_TYPE_META[planned.sessionType as keyof typeof SESSION_TYPE_META]?.label
    : undefined;
  const plannedMeta = [
    sessionLabel,
    planned?.durationSecs ? `${Math.round(planned.durationSecs / 60)} min` : "",
    planned?.plannedTss != null ? `TSS previsto ${planned.plannedTss}` : "",
  ]
    .filter(Boolean)
    .join(" · ");
  const dateLabel = new Date(`${today}T12:00:00`).toLocaleDateString("it-IT", {
    weekday: "long",
    day: "numeric",
    month: "long",
  });

  return (
    <section className="page mobile-page">
      <PageHeader title="Oggi" sub={dateLabel.charAt(0).toUpperCase() + dateLabel.slice(1)} />

      {morning && (
        <p className="coach-morning" aria-label="Il coach dice">
          {morning}
        </p>
      )}

      <div className="today-grid">
        <div>
          <Card
            title="Allenamento"
            tone={planned || gymToday.length ? "accent" : undefined}
            actions={
              onOpenGym &&
              gymToday.length === 0 && (
                <button type="button" className="btn btn--ghost btn--small" onClick={onOpenGym}>
                  Palestra
                </button>
              )
            }
          >
            {planned && (
              <div className="today-plan__item">
                <p className="today-plan__title">{planned.title}</p>
                {plannedMeta && <p className="today-plan__meta">{plannedMeta}</p>}
                {plannedWorkout && (
                  <div className="today-plan__actions">
                    {onStartWorkout && (
                      <button
                        type="button"
                        className="btn btn--primary btn--large"
                        onClick={() => onStartWorkout(plannedWorkout)}
                      >
                        Inizia sul rullo
                      </button>
                    )}
                    <ZwiftButton workout={plannedWorkout} />
                  </div>
                )}
                {isRoadSheetNote(planned.notes) && <RoadSheet text={planned.notes ?? ""} />}
              </div>
            )}
            {gymToday.map((entry) => {
              const gym = entry.workoutId ? gymById.get(entry.workoutId) : undefined;
              const doneGym = gymDone(entry.id);
              return (
                <div key={entry.id} className="today-plan__item">
                  <p className="today-plan__title">{entry.title}</p>
                  <p className="today-plan__meta">
                    Palestra
                    {gym && ` · ${gym.exercises.length} esercizi · ~${Math.round(gymDurationSecs(gym) / 60)} min`}
                  </p>
                  {doneGym ? (
                    <div className="today-plan__actions">
                      <span className="chip chip--ok">Fatta ✓</span>
                    </div>
                  ) : (
                    gym &&
                    onStartGym && (
                      <div className="today-plan__actions">
                        <button
                          type="button"
                          className={entry.id === primaryGymId ? "btn btn--primary btn--large" : "btn"}
                          onClick={() => onStartGym(gym, entry)}
                        >
                          Avvia palestra
                        </button>
                      </div>
                    )
                  )}
                </div>
              );
            })}
            {!planned && gymToday.length === 0 && (
              <EmptyState title="Niente in programma" text="Chiedi al coach o controlla il calendario." />
            )}
          </Card>

          {proposal && (
            <CoachProposalCard
              proposal={proposal}
              busy={busy}
              onApply={() => void applyProposal()}
              onDismiss={dismissProposal}
            />
          )}

          {lastOuting && (
            <Card
              title="Ultima uscita"
              className="coach-last"
              actions={<span className="muted-copy num">{shortDate(lastOuting.date)}</span>}
            >
              <strong>{lastOuting.title}</strong>
              {lastOuting.coachComment ? (
                <p className="coach-last__comment">{lastOuting.coachComment}</p>
              ) : cycleRunning ? (
                <p className="muted-copy" role="status">
                  Il coach sta guardando l'uscita…
                </p>
              ) : null}
              {analysis && analysis.findings.length > 0 && (
                <ul className="coach-findings" aria-label="Rilievi del coach">
                  {analysis.findings.map((f) => (
                    <li key={f.code} className={`coach-finding coach-finding--${f.severity}`}>
                      {f.text}
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          )}
        </div>

        <div>
          <DailyCheckinCard date={today} initial={checkin} readiness={readiness} onSave={(c) => void handleCheckin(c)} />

          {todayLife.length > 0 && (
            <Card title="Impegni">
              <ul className="chip-row life-block-list" style={{ listStyle: "none", margin: 0, padding: 0 }}>
                {todayLife.map((b) => (
                  <li key={b.id} className="chip">
                    {b.label}
                    {b.kind === "window" ? " (fascia libera)" : ""}
                  </li>
                ))}
              </ul>
            </Card>
          )}

          <Card
            title="Dolori"
            className="coach-pain"
            actions={
              <button type="button" className="btn btn--small" onClick={() => setPainOpen(true)}>
                Ho male
              </button>
            }
          >
            {pains.length === 0 ? (
              <p className="muted-copy" style={{ margin: 0 }}>
                Nessuno segnalato.
              </p>
            ) : (
              <ul className="coach-pain__list">
                {pains.map((p) => (
                  <li key={p.id}>
                    <span className="coach-pain__text">
                      {zoneLabel(p.zone)} · {p.severity}/5 · dal {shortDate(p.since)}
                      {p.status === "improving" ? " · va meglio" : ""}
                    </span>
                    <span className="coach-pain__actions">
                      {p.status !== "improving" && (
                        <button
                          type="button"
                          className="btn btn--ghost btn--small"
                          aria-label={`${zoneLabel(p.zone)}: va meglio`}
                          onClick={() => void setPainStatus(p.id, "improving")}
                        >
                          Va meglio
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn btn--ghost btn--small"
                        aria-label={`${zoneLabel(p.zone)}: passato`}
                        onClick={() => void setPainStatus(p.id, "resolved")}
                      >
                        Passato
                      </button>
                    </span>
                  </li>
                ))}
              </ul>
            )}
            {seeDoctor && (
              <p className="coach-pain__doctor" role="note">
                Parlane con un medico o un fisioterapista.
              </p>
            )}
          </Card>
        </div>
      </div>

      {painOpen && (
        <PainDialog
          onClose={() => setPainOpen(false)}
          onSaved={() => {
            setPainOpen(false);
            void refresh();
          }}
        />
      )}
    </section>
  );
}
