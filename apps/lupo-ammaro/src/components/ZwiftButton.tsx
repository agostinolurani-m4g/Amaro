import { useEffect, useRef, useState } from "react";
import { downloadZwo } from "../lib/zwoExport";
import type { CoachWorkoutDraft, Workout } from "../types";
import "../styles/coach-extra.css";

type ZwiftWorkout = Workout | CoachWorkoutDraft;

/** Vero se il workout è a blocchi con target in %FTP (no salita/pendenza). */
export function canExportZwo(workout: ZwiftWorkout | null | undefined): boolean {
  if (!workout) return false;
  const mode = (workout as Workout).executionMode;
  if (mode === "sim" || mode === "climb") return false;
  return Array.isArray(workout.blocks) && workout.blocks.length > 0;
}

interface ZwiftButtonProps {
  workout: ZwiftWorkout | null | undefined;
  className?: string;
}

/** Bottone "Zwift": esporta l'allenamento in .zwo e mostra l'esito per qualche secondo. */
export function ZwiftButton({ workout, className }: ZwiftButtonProps) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ text: string; error?: boolean } | null>(null);
  const timer = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (timer.current) window.clearTimeout(timer.current);
    },
    [],
  );

  if (!workout || !canExportZwo(workout)) return null;

  function show(text: string, error?: boolean) {
    setMsg({ text, error });
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setMsg(null), 9000);
  }

  async function onClick(e: React.MouseEvent) {
    e.stopPropagation();
    if (!workout || busy) return;
    setBusy(true);
    try {
      const res = await downloadZwo(workout);
      if (res === null) return;
      if (res === "download") {
        show("Scaricato. Mettilo in Documenti/Zwift/Workouts/<il tuo id> e lo trovi tra gli allenamenti personalizzati.");
      } else {
        show(`Salvato: ${res}`);
      }
    } catch (err) {
      show(`Export non riuscito${err instanceof Error && err.message ? `: ${err.message}` : ""}`, true);
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className={`zwift-btn${className ? ` ${className}` : ""}`}>
      <button
        type="button"
        className="btn btn--ghost btn--small"
        disabled={busy}
        onPointerDown={(e) => e.stopPropagation()}
        onClick={(e) => void onClick(e)}
        title="Esporta per Zwift (.zwo)"
      >
        {busy ? "Zwift…" : "Zwift"}
      </button>
      {msg && (
        <small className={`zwift-btn__msg${msg.error ? " zwift-btn__msg--error" : ""}`} role="status">
          {msg.text}
        </small>
      )}
    </span>
  );
}

/** Scheda strada / note lunghe: righe a capo rispettate. */
export function RoadSheet({ text, title = "Scheda strada" }: { text: string; title?: string }) {
  const lines = text.split(/\r?\n/);
  return (
    <div className="road-sheet">
      <p className="eyebrow">{title}</p>
      <div className="road-sheet__body">
        {lines.map((l, i) => (l.trim() ? <p key={i}>{l}</p> : <br key={i} />))}
      </div>
    </div>
  );
}

/** Le note di una voce che iniziano con "SCHEDA STRADA" sono una scheda leggibile. */
export function isRoadSheetNote(notes?: string | null): boolean {
  return !!notes && /^\s*SCHEDA STRADA/i.test(notes);
}
