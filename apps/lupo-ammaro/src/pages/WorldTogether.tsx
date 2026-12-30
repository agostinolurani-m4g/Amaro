import { useEffect, useState } from "react";
import { formatClock } from "../lib/workoutEngine";
import { deleteTimes, fetchTimes, type TimeEntry } from "../lib/worldTogether";
import type { WorldRoute } from "../world/data";

interface WorldTogetherProps {
  on: boolean;
  onChange: (on: boolean) => void;
  route: WorldRoute;
}

const day = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString("it-IT");
};

/** Scelta "Fatti vedere dal branco" e classifica dei tempi del percorso scelto. */
export function WorldTogether({ on, onChange, route }: WorldTogetherProps) {
  /** null = sto caricando, "error" = server non raggiungibile. */
  const [times, setTimes] = useState<TimeEntry[] | "error" | null>(null);
  const [asking, setAsking] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    if (!on) return;
    let alive = true;
    setTimes(null);
    void fetchTimes(route.id)
      .then((list) => alive && setTimes(list))
      .catch(() => alive && setTimes("error"));
    return () => {
      alive = false;
    };
  }, [on, route.id, version]);

  async function remove() {
    setAsking(false);
    setMessage("Tolgo i tempi…");
    try {
      await deleteTimes();
      setMessage("I tuoi tempi sono stati tolti dalla classifica.");
      setVersion((v) => v + 1);
    } catch {
      setMessage("Il server non risponde: i tempi non sono stati tolti. Riprova più tardi.");
    }
  }

  const rows = Array.isArray(times) ? times.map((t, i) => ({ ...t, place: i + 1 })) : [];
  // i primi 10; se si è più giù, anche la propria riga
  const shown = rows.filter((t) => t.place <= 10 || t.me);

  return (
    <div className="world-together">
      <h2 className="world-routes__title">Pedalare insieme</h2>
      <label className="world-check">
        <input type="checkbox" checked={on} onChange={(e) => onChange(e.target.checked)} />
        <span>Fatti vedere dal branco</span>
      </label>
      <p className="muted-copy">
        Gli altri soci che l'hanno acceso vedono il tuo nome con l'iniziale del cognome, dove sei sulla strada, a che
        velocità vai, la tua maglia e i tuoi tempi migliori; tu vedi i loro. Watt, battito e peso non escono mai. Spento,
        non si manda niente.
      </p>
      <div className="world-together__actions">
        {asking ? (
          <>
            <span>Togliere dalla classifica tutti i tuoi tempi?</span>
            <button type="button" className="btn btn--small" onClick={() => void remove()}>
              Sì, togli
            </button>
            <button type="button" className="btn btn--small" onClick={() => setAsking(false)}>
              Annulla
            </button>
          </>
        ) : (
          <button type="button" className="btn btn--small" onClick={() => (setAsking(true), setMessage(null))}>
            Togli i miei tempi
          </button>
        )}
      </div>
      {message && (
        <p className="muted-copy" role="status">
          {message}
        </p>
      )}
      {on && (
        <>
          <h3>Classifica · {route.name}</h3>
          {times === null && <p className="muted-copy">Carico i tempi…</p>}
          {times === "error" && <p className="muted-copy">Branco non raggiungibile: la classifica torna con la rete.</p>}
          {Array.isArray(times) && !times.length && <p className="muted-copy">Ancora nessun tempo: il primo può essere il tuo.</p>}
          {shown.length > 0 && (
            <ol className="world-times">
              {shown.map((t) => (
                <li key={`${t.place}-${t.name}`} className={t.me ? "world-times__me" : undefined}>
                  <span>{t.place}°</span>
                  <span>{t.name}</span>
                  <span>{formatClock(Math.floor(t.seconds))}</span>
                  <span>{day(t.date)}</span>
                </li>
              ))}
            </ol>
          )}
        </>
      )}
    </div>
  );
}
