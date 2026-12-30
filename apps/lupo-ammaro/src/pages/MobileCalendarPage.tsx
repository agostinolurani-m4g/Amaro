import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import "../styles/gym-calendar.css";
import "../styles/calendar.css";
import { Card, PageHeader } from "../components/ui";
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
    stripRef.current?.querySelector('[aria-pressed="true"]')?.scrollIntoView({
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

  // Una sola azione primaria: la palestra da avviare; altrimenti nessuna.
  const primaryGymId = plannedAll.find((e) => isGymEntry(e) && e.workoutId && gymById.has(e.workoutId) && onStartGym)?.id;
  const month = new Date(`${selected}T12:00:00`).toLocaleDateString("it-IT", { month: "long", year: "numeric" });

  return (
    <section className="page mobile-page calendar-mobile">
      <PageHeader title="Calendario" sub={month.charAt(0).toUpperCase() + month.slice(1)} />

      <div className="cal-strip" ref={stripRef}>
        {days.map((d) => {
          const hasPlan = entries.some((e) => e.entryType === "planned" && e.date === d);
          const parts = dayParts(d);
          return (
            <button
              key={d}
              type="button"
              className={`cal-strip__day${d === today ? " cal-strip__day--today" : ""}`}
              aria-pressed={d === selected}
              aria-label={`${parts.title}${hasPlan ? ", con seduta in programma" : ""}`}
              onClick={() => {
                setSelected(d);
                setProposal(null);
                setComment("");
              }}
            >
              <span className="cal-strip__wd">{parts.weekday}</span>
              <span className="cal-strip__num num">{parts.day}</span>
              <span className={`cal-strip__dot${hasPlan ? " cal-strip__dot--on" : ""}`} aria-hidden />
            </button>
          );
        })}
      </div>

      <Card
        className="cal-dayview"
        title={<span className="cal-dayview__title">{selected === today ? "Oggi" : dayParts(selected).title}</span>}
      >
        {life.length > 0 && (
          <ul className="chip-row cal-life">
            {life.map((b) => (
              <li key={b.id} className="chip">
                {b.label}
              </li>
            ))}
          </ul>
        )}
        {plannedAll.map((entry) => {
          const gym = isGymEntry(entry) && entry.workoutId ? gymById.get(entry.workoutId) : undefined;
          const notes = entry.notes?.replace(/^Coach WattLab ·\s*/, "");
          const type = entry.sessionType
            ? (SESSION_TYPE_META[entry.sessionType as keyof typeof SESSION_TYPE_META]?.label ?? entry.sessionType)
            : "";
          const meta = [
            "In programma",
            entry.sport ? sportLabel(entry.sport) : "",
            type,
            entry.durationSecs ? `${Math.round(entry.durationSecs / 60)} min` : "",
          ]
            .filter(Boolean)
            .join(" · ");
          return (
            <div key={entry.id} className="cal-session">
              <strong>{entry.title}</strong>
              <p className="list__sub num">{meta}</p>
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
              <div className="cal-row">
                {!gym && entry.sport !== "strength" && entry.workoutId && (
                  <ZwiftButton workout={workouts.find((w) => w.id === entry.workoutId)} />
                )}
                {gym && onStartGym && (
                  <button type="button" className={entry.id === primaryGymId ? "btn btn--primary" : "btn"} onClick={() => onStartGym(gym, entry)}>
                    Avvia palestra
                  </button>
                )}
                <button type="button" className="btn btn--ghost" onClick={() => void removeEntry(entry)}>
                  Elimina
                </button>
              </div>
            </div>
          );
        })}
        {done.map((e) => (
          <div key={e.id} className="cal-session">
            <strong>{e.title}</strong>
            <p className="list__sub num">
              {e.entryType === "completed" ? "Svolto" : "Importato"}
              {e.tss != null ? ` · ${e.tss} TSS` : ""}
            </p>
          </div>
        ))}
        {plannedAll.length === 0 && done.length === 0 && <p className="muted-copy cal-nothing">Giornata libera.</p>}
      </Card>

      {proposal && (
        <CoachProposalCard
          proposal={proposal}
          busy={busy}
          onApply={() => void applyProposal()}
          onDismiss={() => setProposal(null)}
        />
      )}

      <Card className="cal-coach">
        <label className="field">
          <span>Scrivi al coach su questa giornata</span>
          <input
            type="text"
            value={comment}
            placeholder="Es. sposta a domani"
            onChange={(e) => setComment(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void submitComment();
            }}
          />
        </label>
        <button type="button" className="btn btn--tonal" disabled={busy || !comment.trim()} onClick={() => void submitComment()}>
          Invia
        </button>
      </Card>

      <details className="card cal-add">
        <summary>Aggiungi seduta</summary>
        <h4>Palestra</h4>
        {gymWorkouts.length > 0 ? (
          <>
            <label className="field">
              <span>Scheda</span>
              <select value={gymPlanId} onChange={(e) => setGymPlanId(e.target.value)}>
                {gymWorkouts.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.name} · {w.exercises.length} esercizi · ~{Math.round(gymDurationSecs(w) / 60)} min
                  </option>
                ))}
              </select>
            </label>
          </>
        ) : (
          <p className="muted-copy">Nessuna scheda disponibile.</p>
        )}
        <div className="cal-row">
          {gymWorkouts.length > 0 && (
            <button type="button" className="btn" onClick={() => void planGym()}>
              Programma palestra
            </button>
          )}
          {onOpenGym && (
            <button type="button" className="btn btn--ghost" onClick={onOpenGym}>
              Crea o modifica schede
            </button>
          )}
        </div>
        <h4>Strada</h4>
        <div className="cal-form">
          <label className="field cal-form__wide">
            <span>Titolo</span>
            <input type="text" value={roadTitle} onChange={(e) => setRoadTitle(e.target.value)} />
          </label>
          <label className="field">
            <span>Minuti</span>
            <input type="number" min={10} step={5} value={roadMin} onChange={(e) => setRoadMin(e.target.value)} />
          </label>
          <label className="field cal-form__wide">
            <span>Note</span>
            <input type="text" value={roadNotes} placeholder="Es. 3×10' a soglia" onChange={(e) => setRoadNotes(e.target.value)} />
          </label>
          <button type="button" className="btn cal-form__wide" onClick={() => void planRoad()}>
            Programma uscita
          </button>
        </div>
      </details>
    </section>
  );
}
