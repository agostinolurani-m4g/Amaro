import { useCallback, useEffect, useState } from "react";
import { listActivePains, listNotes, removeNote, updatePain } from "../lib/coachMemory";
import { PAIN_ZONES } from "../../shared/engine/painRules.mjs";
import type { CoachNote, PainEntry } from "../types";
import "../styles/coach-extra.css";

const ZONES = PAIN_ZONES as { id: string; label: string }[];

function since(iso: string): string {
  return iso ? `dal ${iso.slice(8, 10)}/${iso.slice(5, 7)}` : "";
}

/** "Cosa sa di te il coach": dolori aperti e note ricordate. Vuoto = non si mostra. */
export function CoachMemoryCard() {
  const [pains, setPains] = useState<PainEntry[]>([]);
  const [notes, setNotes] = useState<CoachNote[]>([]);

  const reload = useCallback(async () => {
    const [p, n] = await Promise.all([listActivePains().catch(() => []), listNotes().catch(() => [])]);
    setPains(p);
    setNotes(n);
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  if (!pains.length && !notes.length) return null;

  return (
    <div className="panel memory-card">
      <h3>Cosa sa di te il coach</h3>
      {pains.length > 0 && (
        <ul className="memory-list">
          {pains.map((p) => (
            <li key={p.id}>
              <span>
                <strong>{ZONES.find((z) => z.id === p.zone)?.label ?? p.zone}</strong> · {p.severity}/5 {since(p.since)}
                {p.status === "improving" ? " · in miglioramento" : ""}
              </span>
              <span className="memory-list__actions">
                {p.status !== "improving" && (
                  <button type="button" className="btn btn--ghost btn--small" onClick={() => void updatePain(p.id, { status: "improving" }).then(reload)}>
                    Va meglio
                  </button>
                )}
                <button type="button" className="btn btn--ghost btn--small" onClick={() => void updatePain(p.id, { status: "resolved" }).then(reload)}>
                  Passato
                </button>
              </span>
            </li>
          ))}
        </ul>
      )}
      {notes.length > 0 && (
        <ul className="memory-list">
          {notes.map((n) => (
            <li key={n.id}>
              <span>{n.text}</span>
              <button
                type="button"
                className="btn btn--ghost btn--small"
                aria-label={`Togli la nota: ${n.text}`}
                onClick={() => void removeNote(n.id).then(reload)}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
