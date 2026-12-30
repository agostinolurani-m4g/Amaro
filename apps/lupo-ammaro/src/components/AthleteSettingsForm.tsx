import { useState } from "react";
import type { AthleteEvent, AthletePlanSettings, Experience, SessionType, Weekday } from "../types";
import { WEEKDAY_NAMES, WEEKDAY_ORDER } from "../lib/athleteStore";
import { SESSION_TYPE_KEYS, SESSION_TYPE_META } from "../lib/sessionTypes";
import "../styles/coach.css";

interface Props {
  initial: AthletePlanSettings;
  busy?: boolean;
  onSave: (settings: AthletePlanSettings) => void;
  onCancel?: () => void;
}

const EXPERIENCES: { id: Experience; label: string }[] = [
  { id: "principiante", label: "Principiante (< 1 anno strutturato)" },
  { id: "intermedio", label: "Intermedio" },
  { id: "avanzato", label: "Avanzato / agonista" },
  { id: "elite", label: "Élite" },
];

const EVENT_TYPES: AthleteEvent["type"][] = ["granfondo", "crono", "salita", "criterium", "gara", "altro"];

function toggle<T>(list: T[], value: T): T[] {
  return list.includes(value) ? list.filter((v) => v !== value) : [...list, value];
}

export function AthleteSettingsForm({ initial, busy, onSave, onCancel }: Props) {
  const [s, setS] = useState<AthletePlanSettings>(initial);
  const [ev, setEv] = useState<Omit<AthleteEvent, "id">>({ name: "", date: "", type: "granfondo", priority: "A", durationH: undefined });

  const weekMinutes = WEEKDAY_ORDER.reduce((sum, d) => sum + (s.availability[d] ?? 0), 0);

  function setAvail(day: Weekday, value: number) {
    setS({ ...s, availability: { ...s.availability, [day]: Math.max(0, Math.min(600, value)) } });
  }

  function addEvent() {
    if (!ev.name.trim() || !ev.date) return;
    setS({
      ...s,
      events: [...s.events, { ...ev, name: ev.name.trim(), id: `${ev.date}-${Date.now()}` }].sort((a, b) => a.date.localeCompare(b.date)),
    });
    setEv({ name: "", date: "", type: "granfondo", priority: "A", durationH: undefined });
  }

  const preferences = s.likes.length + s.avoid.length + s.constraints.length + (s.injuries ? 1 : 0);

  return (
    <form
      className="coach-form"
      onSubmit={(e) => {
        e.preventDefault();
        onSave({ ...s, onboarded: true });
      }}
    >
      <div className="card">
        <label className="field">
          <span>Cosa vuoi ottenere</span>
          <textarea
            rows={2}
            value={s.goal}
            maxLength={240}
            placeholder="Es. finire la granfondo di giugno sotto le 5 ore"
            onChange={(e) => setS({ ...s, goal: e.target.value })}
          />
        </label>
        <div className="coach-form__grid">
          <label className="field">
            <span>Esperienza</span>
            <select value={s.experience} onChange={(e) => setS({ ...s, experience: e.target.value as Experience })}>
              {EXPERIENCES.map((x) => (
                <option key={x.id} value={x.id}>
                  {x.label}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>Ore max a settimana</span>
            <input type="number" min={2} max={30} step={0.5} value={s.maxHoursWeek} onChange={(e) => setS({ ...s, maxHoursWeek: Number(e.target.value) || 0 })} />
          </label>
          <label className="field">
            <span>Settimana di scarico</span>
            <select
              value={s.recoveryWeekEvery ?? ""}
              onChange={(e) => setS({ ...s, recoveryWeekEvery: e.target.value ? (Number(e.target.value) as 3 | 4) : undefined })}
            >
              <option value="">Automatica</option>
              <option value="3">Ogni 3 settimane (2:1)</option>
              <option value="4">Ogni 4 settimane (3:1)</option>
            </select>
          </label>
        </div>
      </div>

      <div className="card">
        <div className="card__head">
          <h3>Quando puoi</h3>
          <span className="chip num">{Math.round(weekMinutes / 6) / 10} h a settimana</span>
        </div>
        <span className="coach-form__label">Minuti al giorno (0 = riposo)</span>
        <div className="coach-form__week">
          {WEEKDAY_ORDER.map((d) => (
            <label key={d}>
              {WEEKDAY_NAMES[d].slice(0, 3)}
              <input type="number" inputMode="numeric" min={0} max={600} step={15} value={s.availability[d] ?? 0} onChange={(e) => setAvail(d, Number(e.target.value) || 0)} />
            </label>
          ))}
        </div>
        <span className="coach-form__label">Giorni su strada</span>
        <div className="coach-form__week">
          {WEEKDAY_ORDER.map((d) => (
            <button
              key={d}
              type="button"
              className={`chip-toggle${s.outdoorDays.includes(d) ? " chip-toggle--on" : ""}`}
              aria-pressed={s.outdoorDays.includes(d)}
              onClick={() => setS({ ...s, outdoorDays: toggle(s.outdoorDays, d) })}
            >
              {WEEKDAY_NAMES[d].slice(0, 3)}
            </button>
          ))}
        </div>
        <label className="field">
          <span>Giorno del lungo</span>
          <select value={s.preferredLongDay ?? ""} onChange={(e) => setS({ ...s, preferredLongDay: (e.target.value || undefined) as Weekday | undefined })}>
            <option value="">Automatico</option>
            {WEEKDAY_ORDER.map((d) => (
              <option key={d} value={d}>
                {WEEKDAY_NAMES[d]}
              </option>
            ))}
          </select>
        </label>
      </div>

      <details className="card">
        <summary>Eventi{s.events.length ? ` · ${s.events.length}` : ""}</summary>
        {s.events.length > 0 && (
          <ul className="list">
            {s.events.map((x) => (
              <li key={x.id} className="list__item">
                <div className="list__main">
                  <strong>{x.name}</strong>
                  <span className="list__sub num">
                    {x.date} · {x.type} · priorità {x.priority}
                    {x.durationH ? ` · ${x.durationH} h` : ""}
                  </span>
                </div>
                <button type="button" className="btn btn--ghost btn--small" aria-label={`Togli l'evento ${x.name}`} onClick={() => setS({ ...s, events: s.events.filter((e) => e.id !== x.id) })}>
                  ✕
                </button>
              </li>
            ))}
          </ul>
        )}
        <div className="coach-form__grid">
          <label className="field">
            <span>Nome</span>
            <input value={ev.name} onChange={(e) => setEv({ ...ev, name: e.target.value })} placeholder="GF Nove Colli" />
          </label>
          <label className="field">
            <span>Data</span>
            <input type="date" value={ev.date} onChange={(e) => setEv({ ...ev, date: e.target.value })} />
          </label>
          <label className="field">
            <span>Tipo</span>
            <select value={ev.type} onChange={(e) => setEv({ ...ev, type: e.target.value as AthleteEvent["type"] })}>
              {EVENT_TYPES.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>Priorità</span>
            <select value={ev.priority} onChange={(e) => setEv({ ...ev, priority: e.target.value as AthleteEvent["priority"] })}>
              <option value="A">A (obiettivo)</option>
              <option value="B">B</option>
              <option value="C">C (allenamento)</option>
            </select>
          </label>
          <label className="field">
            <span>Durata (h)</span>
            <input type="number" min={0.5} max={14} step={0.5} value={ev.durationH ?? ""} onChange={(e) => setEv({ ...ev, durationH: e.target.value ? Number(e.target.value) : undefined })} />
          </label>
          <button type="button" className="btn" onClick={addEvent}>
            Aggiungi evento
          </button>
        </div>
      </details>

      <details className="card">
        <summary>Preferenze e limitazioni{preferences ? ` · ${preferences}` : ""}</summary>
        <span className="coach-form__label">Allenamenti che ami</span>
        <div className="chip-row coach-form__chips">
          {SESSION_TYPE_KEYS.filter((t) => t !== "recovery").map((t) => (
            <button key={t} type="button" className={`chip-toggle${s.likes.includes(t) ? " chip-toggle--on" : ""}`} aria-pressed={s.likes.includes(t)} onClick={() => setS({ ...s, likes: toggle<SessionType>(s.likes, t), avoid: s.avoid.filter((a) => a !== t) })}>
              {SESSION_TYPE_META[t].label}
            </button>
          ))}
        </div>
        <span className="coach-form__label">Da evitare</span>
        <div className="chip-row coach-form__chips">
          {SESSION_TYPE_KEYS.filter((t) => t !== "recovery" && t !== "z2").map((t) => (
            <button
              key={t}
              type="button"
              className={`chip-toggle chip-toggle--avoid${s.avoid.includes(t) ? " chip-toggle--on" : ""}`}
              aria-pressed={s.avoid.includes(t)}
              onClick={() => setS({ ...s, avoid: toggle<SessionType>(s.avoid, t), likes: s.likes.filter((l) => l !== t) })}
            >
              {SESSION_TYPE_META[t].label}
            </button>
          ))}
        </div>
        <label className="field">
          <span>Infortuni / limitazioni</span>
          <input value={s.injuries ?? ""} onChange={(e) => setS({ ...s, injuries: e.target.value || undefined })} placeholder="Es. ginocchio destro: niente bassa cadenza" />
        </label>
        {s.constraints.length > 0 && (
          <div className="chip-row">
            {s.constraints.map((c) => (
              <button key={c} type="button" className="chip-toggle chip-toggle--on" title="Rimuovi vincolo" onClick={() => setS({ ...s, constraints: s.constraints.filter((x) => x !== c) })}>
                {c} ✕
              </button>
            ))}
          </div>
        )}
      </details>

      <div className="coach-form__bar">
        <button type="submit" className="btn btn--primary" disabled={busy || !s.goal.trim()}>
          {busy ? "Genero il piano…" : "Salva e genera il piano"}
        </button>
        {onCancel && (
          <button type="button" className="btn btn--ghost" onClick={onCancel}>
            Annulla
          </button>
        )}
      </div>
    </form>
  );
}
