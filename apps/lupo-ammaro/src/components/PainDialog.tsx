import { useEffect, useRef, useState } from "react";
import { PAIN_ZONES } from "../../shared/engine/painRules.mjs";
import { addPain } from "../lib/coachMemory";
import type { PainEntry } from "../types";
import "../styles/coach-today.css";

const INTENSITIES: { value: PainEntry["severity"]; label: string }[] = [
  { value: 1, label: "Fastidio" },
  { value: 2, label: "Lieve" },
  { value: 3, label: "Medio" },
  { value: 4, label: "Importante" },
  { value: 5, label: "Forte" },
];

interface Props {
  onClose: () => void;
  /** Chiamata dopo il salvataggio, con il dolore creato. */
  onSaved: (pain: PainEntry) => void;
}

export function PainDialog({ onClose, onSaved }: Props) {
  const [zone, setZone] = useState<string | null>(null);
  const [severity, setSeverity] = useState<PainEntry["severity"] | null>(null);
  const [when, setWhen] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    ref.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  async function save() {
    if (!zone || !severity || saving) return;
    setSaving(true);
    setError(null);
    try {
      const pain = await addPain({ zone, severity, when: when.trim() || undefined });
      onSaved(pain);
    } catch {
      setError("Non sono riuscito a salvare. Riprova.");
      setSaving(false);
    }
  }

  return (
    <div className="pain-dialog__backdrop" onClick={onClose}>
      <div
        ref={ref}
        className="pain-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="pain-dialog-title"
        tabIndex={-1}
        onClick={(e) => e.stopPropagation()}
      >
        <h2 id="pain-dialog-title">Dove hai male?</h2>

        <div className="pain-dialog__grid" role="group" aria-label="Zona del dolore">
          {PAIN_ZONES.map((z: { id: string; label: string }) => (
            <button
              key={z.id}
              type="button"
              className={`btn btn--small ${zone === z.id ? "btn--primary" : "btn--ghost"}`}
              aria-pressed={zone === z.id}
              onClick={() => setZone(z.id)}
            >
              {z.label}
            </button>
          ))}
        </div>

        <p className="pain-dialog__label">Quanto?</p>
        <div className="pain-dialog__scale" role="group" aria-label="Intensità da 1 a 5">
          {INTENSITIES.map((i) => (
            <button
              key={i.value}
              type="button"
              className={`btn btn--small ${severity === i.value ? "btn--primary" : "btn--ghost"}`}
              aria-pressed={severity === i.value}
              aria-label={`${i.value} su 5, ${i.label}`}
              onClick={() => setSeverity(i.value)}
            >
              <strong>{i.value}</strong>
              <span>{i.label}</span>
            </button>
          ))}
        </div>

        <label className="pain-dialog__label" htmlFor="pain-when">
          Quando compare? <span className="muted-copy">(facoltativo)</span>
        </label>
        <input
          id="pain-when"
          type="text"
          value={when}
          maxLength={120}
          placeholder="Es. dopo un'ora in sella, salendo"
          onChange={(e) => setWhen(e.target.value)}
        />

        {error && (
          <p className="pain-dialog__error" role="alert">
            {error}
          </p>
        )}

        <div className="pain-dialog__actions">
          <button type="button" className="btn btn--primary" disabled={!zone || !severity || saving} onClick={() => void save()}>
            {saving ? "Salvo…" : "Salva"}
          </button>
          <button type="button" className="btn btn--ghost" disabled={saving} onClick={onClose}>
            Annulla
          </button>
        </div>
      </div>
    </div>
  );
}
