import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import "../styles/gym-calendar.css";
import { CoachProposalCard } from "../components/CoachProposalCard";
import { RoadSheet, ZwiftButton, isRoadSheetNote } from "../components/ZwiftButton";
import { deleteCalendarEntry, listCalendar, listWorkouts, saveCalendarEntry, todayIso } from "../hooks/useStorage";
import { exerciseDose, gymDurationSecs, isGymEntry, listGymWorkouts, planGymWorkout } from "../lib/gymStore";
import { sportLabel } from "../lib/sportTypes";
import { applyPlanPatch } from "../lib/coachBriefing";
import { proposalFromDayComment } from "../lib/coachProposals";
import { lifeBlocksForDate, listLifeBlocks, upsertLifeBlockFromMessage } from "../lib/lifeBlockStore";
import { addDaysIso } from "../../shared/engine/dates.mjs";
import type { CalendarEntry, CoachProposal, GymWorkout, LifeBlock, Workout } from "../types";
import { SESSION_TYPE_META } from "../lib/sessionTypes";

function dayParts(iso: string) {
  const date = new Date(`${iso}T12:00:00`);
  return {
    weekday: date.toLocaleDateString("it-IT", { weekday: "short" }).replace(".", ""),
    day: date.toLocaleDateString("it-IT", { day: "numeric" }),
    title: date.toLocaleDateString("it-IT", { weekday: "long", day: "numeric", month: "long" }),
  };
}

interface Props {
  onStartGym?: (workout: GymWorkout, plannedEntry?: CalendarEntry) => void;
  onOpenGym?: () => void;
}

export function MobileCalendarPage({ onStartGym, onOpenGym }: Props) {
  const today = todayIso();
  const [entries, setEntries] = useState<CalendarEntry[]>([]);
  const [lifeBlocks, setLifeBlocks] = useState<LifeBlock[]>([]);
  const [selected, setSelected] = useState(today);
  const [comment, setComment] = useState("");
  const [proposal, setProposal] = useState<CoachProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [gymWorkouts, setGymWorkouts] = useState<GymWorkout[]>([]);
  const [workouts, setWorkouts] = useState<Workout[]>([]);
  const [gymPlanId, setGymPlanId] = useState("");
  const [roadTitle, setRoadTitle] = useState("Uscita su strada");
  const [roadMin, setRoadMin] = useState("90");
  const [roadNotes, setRoadNotes] = useState("");
  const stripRef = useRef<HTMLDivElement>(null);

  const days = useMemo(() => {
    const out: string[] = [];
    for (let i = -3; i <= 10; i += 1) {
      out.push(addDaysIso(today, i));
    }
    return out;
  }, [today]);

  const refresh = useCallback(async () => {
    const [cal, blocks] = await Promise.all([listCalendar().catch(() => []), listLifeBlocks()]);
    setEntries(cal);
    setLifeBlocks(blocks);
    const gyms = await listGymWorkouts().catch(() => [] as GymWorkout[]);
    setGymWorkouts(gyms);
    setWorkouts(await listWorkouts().catch(() => [] as Workout[]));
    setGymPlanId((prev) => (gyms.some((g) => g.id === prev) ? prev : (gyms[0]?.id ?? "")));
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    stripRef.current?.querySelector(".mobile-day-chip--active")?.scrollIntoView({
      inline: "center",
      block: "nearest",
    });
  }, [selected, days]);

  const dayEntries = entries.filter((e) => e.date === selected);
  const gymById = useMemo(() => new Map(gymWorkouts.map((w) => [w.id, w])), [gymWorkouts]);
  const plannedAll = dayEntries.filter((e) => e.entryType === "planned");
  const done = dayEntries.filter((e) => e.entryType !== "planned");
  const life = lifeBlocksForDate(lifeBlocks, selected);

  async function submitComment() {
    const text = comment.trim();
    if (!text) return;
    setBusy(true);
    try {
      await upsertLifeBlockFromMessage(text, { date: selected, source: "day_comment" });
      const prop =
        proposalFromDayComment(text, selected, entries, lifeBlocks) ??
        proposalFromDayComment(text, selected, await listCalendar(), await listLifeBlocks());
      setProposal(prop);
      setComment("");
      await refresh();
    } finally {
      setBusy(false);
    }
  }

  async function planGym() {
    const workout = gymById.get(gymPlanId);
    if (!workout) return;
    await planGymWorkout(workout, selected);
    await refresh();
  }

  async function planRoad() {
    const minutes = Math.max(10, Math.round(Number(roadMin) || 90));
    const notes = roadNotes.trim();
    await saveCalendarEntry({
      id: "",
      date: selected,
      entryType: "planned",
      title: roadTitle.trim() || "Uscita su strada",
      sport: "ride",
      durationSecs: minutes * 60,
      plannedTss: Math.round((minutes / 60) * 50),
      notes: notes || undefined,
    });
    setRoadNotes("");
    await refresh();
  }

  async function removeEntry(entry: CalendarEntry) {
    await deleteCalendarEntry(entry.id);
    await refresh();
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
        <h1>Calendario</h1>
      </header>

      <div className="mobile-day-strip" ref={stripRef}>
        {days.map((d) => {
          const hasPlan = entries.some((e) => e.entryType === "planned" && e.date === d);
          const parts = dayParts(d);
          return (
            <button
              key={d}
              type="button"
              className={`mobile-day-chip${d === selected ? " mobile-day-chip--active" : ""}${d === today ? " mobile-day-chip--today" : ""}`}
              onClick={() => {
                setSelected(d);
                setProposal(null);
                setComment("");
              }}
            >
              <span className="mobile-day-chip__wd">{parts.weekday}</span>
              <span>{parts.day}</span>
              {hasPlan && <span className="mobile-day-chip__dot" />}
            </button>
          );
        })}
      </div>

      <div className="panel mobile-day-detail">
        <h2>{selected === today ? "Oggi" : dayParts(selected).title}</h2>
        {life.length > 0 && (
          <div className="life-block-list">
            {life.map((b) => (
              <p key={b.id} className="life-block-pill">
                {b.label}
              </p>
            ))}
          </div>
        )}
        {plannedAll.map((entry) => {
          const gym = isGymEntry(entry) && entry.workoutId ? gymById.get(entry.workoutId) : undefined;
          const notes = entry.notes?.replace(/^Coach WattLab ·\s*/, "");
          return (
            <div key={entry.id} className="mobile-session-card">
              <p className="eyebrow">Pianificato{entry.sport ? ` · ${sportLabel(entry.sport)}` : ""}</p>
              <strong>{entry.title}</strong>
              {entry.sessionType && (
                <p className="muted-copy">
                  {SESSION_TYPE_META[entry.sessionType as keyof typeof SESSION_TYPE_META]?.label ?? entry.sessionType}
                </p>
              )}
              {entry.durationSecs ? <p className="muted-copy">{Math.round(entry.durationSecs / 60)} min</p> : null}
              {notes && !gym && (isRoadSheetNote(notes) ? <RoadSheet text={notes} /> : <p className="muted-copy">{notes}</p>)}
              {gym && (
                <ul className="gym-cal-exlist">
                  {gym.exercises.map((e) => (
                    <li key={e.id}>
                      <span>{e.name}</span>
                      <small>{exerciseDose(e)}</small>
                    </li>
                  ))}
                </ul>
              )}
              <div className="gym-session-actions">
                {!gym && entry.sport !== "strength" && entry.workoutId && (
                  <ZwiftButton workout={workouts.find((w) => w.id === entry.workoutId)} />
                )}
                {gym && onStartGym && (
                  <button type="button" className="btn btn--primary btn--small" onClick={() => onStartGym(gym, entry)}>
                    Avvia sessione guidata
                  </button>
                )}
                <button type="button" className="btn btn--ghost btn--small" onClick={() => void removeEntry(entry)}>
                  Elimina
                </button>
              </div>
            </div>
          );
        })}
        {done.map((e) => (
          <div key={e.id} className="mobile-session-card mobile-session-card--done">
            <p className="eyebrow">{e.entryType === "completed" ? "Svolto" : "Importato"}</p>
            <strong>{e.title}</strong>
            {e.tss != null && <p className="muted-copy">TSS {e.tss}</p>}
          </div>
        ))}
        {plannedAll.length === 0 && done.length === 0 && <p className="muted-copy">Giornata libera.</p>}

        <details className="gym-newsession">
          <summary>Aggiungi sessione</summary>
          <p className="eyebrow">Palestra</p>
          {gymWorkouts.length > 0 ? (
            <div className="plan-row">
              <select value={gymPlanId} onChange={(e) => setGymPlanId(e.target.value)}>
                {gymWorkouts.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.name} · {w.exercises.length} esercizi · ~{Math.round(gymDurationSecs(w) / 60)} min
                  </option>
                ))}
              </select>
              <button type="button" className="btn btn--primary btn--small" onClick={() => void planGym()}>
                Programma
              </button>
            </div>
          ) : (
            <p className="muted-copy">Nessuna scheda disponibile.</p>
          )}
          {onOpenGym && (
            <button type="button" className="btn btn--ghost btn--small" onClick={onOpenGym}>
              Crea o modifica schede
            </button>
          )}
          <p className="eyebrow">Strada</p>
          <div className="gym-form">
            <label className="gym-form__wide">
              <span>Titolo</span>
              <input type="text" value={roadTitle} onChange={(e) => setRoadTitle(e.target.value)} />
            </label>
            <label>
              <span>Minuti</span>
              <input type="number" min={10} step={5} value={roadMin} onChange={(e) => setRoadMin(e.target.value)} />
            </label>
            <label className="gym-form__wide">
              <span>Note</span>
              <input type="text" value={roadNotes} placeholder="Es. 3×10' in salita a soglia" onChange={(e) => setRoadNotes(e.target.value)} />
            </label>
            <button type="button" className="btn btn--primary btn--small" onClick={() => void planRoad()}>
              Programma
            </button>
          </div>
        </details>

        <label className="form-row">
          <span>Commento rapido</span>
          <input
            type="text"
            value={comment}
            placeholder="Es. sposta a domani · solo 45 min"
            onChange={(e) => setComment(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void submitComment();
            }}
          />
        </label>
        <button type="button" className="btn btn--primary btn--small" disabled={busy || !comment.trim()} onClick={() => void submitComment()}>
          Invia
        </button>

        {proposal && (
          <CoachProposalCard
            proposal={proposal}
            busy={busy}
            onApply={() => void applyProposal()}
            onDismiss={() => setProposal(null)}
          />
        )}
      </div>
    </section>
  );
}
