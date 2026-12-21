import { useCallback, useEffect, useState } from "react";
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
}

export function TodayPage({ onStartGym, onOpenGym }: Props) {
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

  return (
    <section className="page mobile-page">
      <header className="mobile-page__header">
        <h1>Oggi</h1>
        <p className="muted-copy">
          {new Date(`${today}T12:00:00`).toLocaleDateString("it-IT", {
            weekday: "long",
            day: "numeric",
            month: "long",
          })}
        </p>
      </header>

      {morning && (
        <p className="coach-morning" aria-label="Il coach dice">
          {morning}
        </p>
      )}

      <div className="panel">
        <h3>Allenamento</h3>
        {gymToday.map((entry) => {
          const gym = entry.workoutId ? gymById.get(entry.workoutId) : undefined;
          const doneGym = entries.some((e) => e.entryType !== "planned" && e.plannedEntryId === entry.id);
          return (
            <div key={entry.id}>
              <p>
                <strong>{entry.title}</strong> · Palestra
              </p>
              {gym && (
                <p className="muted-copy gym-today-meta">
                  {gym.exercises.length} esercizi · ~{Math.round(gymDurationSecs(gym) / 60)} min
                </p>
              )}
              {doneGym ? (
                <p className="gym-done">Fatta ✓</p>
              ) : (
                gym &&
                onStartGym && (
                  <button type="button" className="btn btn--primary btn--small" onClick={() => onStartGym(gym, entry)}>
                    Avvia palestra
                  </button>
                )
              )}
            </div>
          );
        })}
        {planned ? (
          <>
            <p>
              <strong>{planned.title}</strong>
              {planned.sessionType && SESSION_TYPE_META[planned.sessionType as keyof typeof SESSION_TYPE_META]
                ? ` · ${SESSION_TYPE_META[planned.sessionType as keyof typeof SESSION_TYPE_META].label}`
                : ""}
            </p>
            {planned.plannedTss != null && <p className="muted-copy">TSS previsto {planned.plannedTss}</p>}
            {plannedWorkout && <ZwiftButton workout={plannedWorkout} />}
            {isRoadSheetNote(planned.notes) && <RoadSheet text={planned.notes ?? ""} />}
          </>
        ) : gymToday.length === 0 ? (
          <p className="muted-copy">Nessuna sessione pianificata. Chiedi al coach o controlla il calendario.</p>
        ) : null}
        {onOpenGym && gymToday.length === 0 && (
          <button type="button" className="btn btn--ghost btn--small" onClick={onOpenGym}>
            Palestra
          </button>
        )}
      </div>

      {todayLife.length > 0 && (
        <div className="panel">
          <h3>Impegni</h3>
          <ul className="life-block-list">
            {todayLife.map((b) => (
              <li key={b.id}>
                {b.label}
                {b.kind === "window" ? " (fascia libera)" : ""}
              </li>
            ))}
          </ul>
        </div>
      )}

      {lastOuting && (
        <div className="panel coach-last">
          <h3>Ultima uscita</h3>
          <p>
            <strong>{lastOuting.title}</strong> · {shortDate(lastOuting.date)}
          </p>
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
        </div>
      )}

      {proposal && (
        <CoachProposalCard
          proposal={proposal}
          busy={busy}
          onApply={() => void applyProposal()}
          onDismiss={dismissProposal}
        />
      )}

      <div className="panel coach-pain">
        <button type="button" className="btn btn--ghost btn--small" onClick={() => setPainOpen(true)}>
          Ho male
        </button>
        {pains.length > 0 && (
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

      <DailyCheckinCard
        date={today}
        initial={checkin}
        readiness={readiness}
        onSave={(c) => void handleCheckin(c)}
      />
    </section>
  );
}
