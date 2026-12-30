import { useEffect, useState } from "react";
import { Card, Switch } from "../components/ui";
import { formatClock } from "../lib/workoutEngine";
import { JERSEYS } from "../lib/worldProgress";
import { deleteTimes, fetchTimes, type OnlineMember, type TimeEntry } from "../lib/worldTogether";
import type { WorldRoute } from "../world/data";
import { css } from "../world/pack";
import type { WorldChoice } from "./WorldPage";

interface WorldTogetherProps {
  on: boolean;
  onChange: (on: boolean) => void;
  route: WorldRoute;
}

const day = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString("it-IT");
};

/** Più vicino di così all'arrivo non vale la pena raggiungerlo. */
const TOO_LATE_M = 300;
const n1 = (v: number) => v.toFixed(1).replace(".", ",");

interface WorldOnRoadProps {
  on: boolean;
  connected: boolean;
  members: OnlineMember[] | null;
  routeOf: (road: string) => WorldRoute | undefined;
  lengthOf: (route: WorldRoute) => number;
  onConnect: () => void;
  onRide: (route: WorldRoute, join: WorldChoice["join"]) => void;
}

/** Chi sta pedalando adesso, con la scelta fra partire dall'inizio e raggiungerlo. */
export function WorldOnRoad({ on, connected, members, routeOf, lengthOf, onConnect, onRide }: WorldOnRoadProps) {
  const rows = (members ?? []).flatMap((m) => {
    const route = routeOf(m.road);
    return route ? [{ m, route, length: lengthOf(route) }] : [];
  });
  const toSwitch = () => document.getElementById("pedalare-insieme")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  return (
    <div className="world-onroad">
      {!on && (
        <p>
          Chi sta pedalando adesso?{" "}
          <button type="button" className="btn btn--ghost btn--small" onClick={toSwitch}>
            Fatti vedere
          </button>
        </p>
      )}
      {on && !members && <p>Cerco gli altri soci…</p>}
      {on && members && !rows.length && <p>Nessun socio in strada.</p>}
      {on && rows.length > 0 && (
        <Card title="In strada adesso">
          <ul className="list">
            {rows.map(({ m, route, length }) => (
              <li key={m.id} className="list__item">
                <i style={{ background: css((JERSEYS.find((j) => j.id === m.jersey) ?? JERSEYS[0]).color) }} />
                <div className="list__main">
                  <strong>{m.name}</strong>
                  <span className="list__sub num">
                    {route.name} · km {n1(m.positionM / 1000)}
                    {length > 0 && ` di ${n1(length / 1000)}`} · {m.speedMs < 0.3 ? "in pausa" : `${n1(m.speedMs * 3.6)} km/h`}
                  </span>
                </div>
                <div className="list__side">
                  {connected ? (
                    <>
                      <button type="button" className="btn btn--ghost btn--small" onClick={() => onRide(route, null)}>
                        Parti dall'inizio
                      </button>
                      <button
                        type="button"
                        className="btn btn--tonal btn--small"
                        disabled={!length || length - m.positionM < TOO_LATE_M}
                        title="Parti da dove sta pedalando adesso"
                        onClick={() => onRide(route, { id: m.id, name: m.name, positionM: m.positionM })}
                      >
                        {length > 0 && length - m.positionM < TOO_LATE_M ? "Sta arrivando" : "Raggiungi"}
                      </button>
                    </>
                  ) : (
                    <button type="button" className="btn btn--small" onClick={onConnect}>
                      Collega il rullo per unirti
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}

/** Scelta "Fatti vedere dagli altri soci" e classifica dei tempi del percorso scelto. */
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
    <div className="card world-together" id="pedalare-insieme">
      <Switch
        checked={on}
        onChange={onChange}
        label="Fatti vedere dagli altri soci"
        hint="Vedono nome, iniziale del cognome, strada, posizione, velocità, maglia e tempi, e possono raggiungerti. Mai watt, battito o peso. Spento, non si manda niente."
      />
      {on && (
        <>
          <h3>Classifica · {route.name}</h3>
          {times === null && <p>Carico i tempi…</p>}
          {times === "error" && <p>Server non raggiungibile: la classifica torna con la rete.</p>}
          {Array.isArray(times) && !times.length && <p>Ancora nessun tempo: il primo può essere il tuo.</p>}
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
      <div className="world-together__actions">
        {asking ? (
          <>
            <span>Togliere dalla classifica tutti i tuoi tempi?</span>
            <button type="button" className="btn btn--danger btn--small" onClick={() => void remove()}>
              Sì, togli
            </button>
            <button type="button" className="btn btn--small" onClick={() => setAsking(false)}>
              Annulla
            </button>
          </>
        ) : (
          <button type="button" className="btn btn--ghost btn--small" onClick={() => (setAsking(true), setMessage(null))}>
            Togli i miei tempi
          </button>
        )}
      </div>
      {message && <p role="status">{message}</p>}
    </div>
  );
}
