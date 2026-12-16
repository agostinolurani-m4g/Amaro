import { useCallback, useEffect, useState } from "react";
import { DailyCheckinCard } from "../components/DailyCheckinCard";
import { CoachProposalCard } from "../components/CoachProposalCard";
import { listCalendar, todayIso } from "../hooks/useStorage";
import { saveCheckin, todayCheckin } from "../lib/athleteStore";
import { applyPlanPatch } from "../lib/coachBriefing";
import { computeCoachProposals } from "../lib/coachProposals";
import { loadSnapshotFromContext } from "../lib/sessionEvaluation";
import { buildCoachContext } from "../hooks/useCoach";
import { lifeBlocksForDate, listLifeBlocks } from "../lib/lifeBlockStore";
import type { CalendarEntry, CoachProposal, DailyCheckin, GymWorkout, LifeBlock } from "../types";
import "../styles/gym-calendar.css";
import { gymDurationSecs, isGymEntry, listGymWorkouts } from "../lib/gymStore";
import { SESSION_TYPE_META } from "../lib/sessionTypes";
import { readinessScore } from "../../shared/engine/planner.mjs";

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

  const refresh = useCallback(async () => {
    const [cal, blocks, cin] = await Promise.all([
      listCalendar().catch(() => []),
      listLifeBlocks(),
      todayCheckin(),
    ]);
    setEntries(cal);
    setGymWorkouts(await listGymWorkouts().catch(() => [] as GymWorkout[]));
    setLifeBlocks(blocks);
    setCheckin(cin);
    const ctx = await buildCoachContext().catch(() => null);
    const load = ctx ? loadSnapshotFromContext(ctx) : null;
    setReadiness(load ? readinessScore(cin, load.tsb) : null);
    const props = computeCoachProposals({
      calendar: cal,
      lifeBlocks: blocks,
      checkin: cin,
      load,
      today,
    });
    setProposal(props[0] ?? null);
  }, [today]);

  useEffect(() => {
    void refresh();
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

      {proposal && (
        <CoachProposalCard
          proposal={proposal}
          busy={busy}
          onApply={() => void applyProposal()}
          onDismiss={() => setProposal(null)}
        />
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

      <DailyCheckinCard
        date={today}
        initial={checkin}
        readiness={readiness}
        onSave={(c) => void handleCheckin(c)}
      />
    </section>
  );
}
