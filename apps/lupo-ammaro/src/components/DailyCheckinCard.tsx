import { useEffect, useState } from "react";
import type { DailyCheckin } from "../types";
import "../styles/coach-today.css";

const SCALES: { key: keyof Pick<DailyCheckin, "sleep" | "fatigue" | "soreness" | "stress" | "motivation">; label: string; low: string; high: string }[] = [
  { key: "sleep", label: "Sonno", low: "pessimo", high: "ottimo" },
  { key: "fatigue", label: "Fatica", low: "fresco", high: "distrutto" },
  { key: "soreness", label: "Dolori muscolari", low: "nessuno", high: "forti" },
  { key: "stress", label: "Stress", low: "nullo", high: "alto" },
  { key: "motivation", label: "Motivazione", low: "zero", high: "altissima" },
];

interface Props {
  date: string;
  initial: DailyCheckin | null;
  readiness: number | null;
  onSave: (checkin: DailyCheckin) => void;
}

export function DailyCheckinCard({ date, initial, readiness, onSave }: Props) {
  const [c, setC] = useState<DailyCheckin>(
    initial ?? { date, sleep: 3, fatigue: 3, soreness: 2, stress: 3, motivation: 3 },
  );
  const [dirty, setDirty] = useState(!initial);

  useEffect(() => {
    if (initial) {
      setC(initial);
      setDirty(false);
    }
  }, [initial]);

  const level = readiness == null ? "" : readiness < 35 ? "low" : readiness < 55 ? "mid" : "high";

  return (
    <div className="card checkin">
      <div className="card__head">
        <h3>Check-in di oggi</h3>
        {readiness != null && (
          <p className={`checkin__readiness checkin__readiness--${level}`}>
            <strong className="num">{readiness}</strong>
            <span>prontezza /100</span>
          </p>
        )}
      </div>
      <div className="checkin__scales">
        {SCALES.map((s) => (
          <div key={s.key} role="group" aria-label={`${s.label}: 1 ${s.low}, 5 ${s.high}`}>
            <p className="checkin__label">
              <span>{s.label}</span>
              <small>
                {s.low} → {s.high}
              </small>
            </p>
            <div className="scale-row">
              {[1, 2, 3, 4, 5].map((v) => (
                <button
                  key={v}
                  type="button"
                  className={c[s.key] === v ? "is-on" : ""}
                  aria-pressed={c[s.key] === v}
                  onClick={() => {
                    setC({ ...c, [s.key]: v });
                    setDirty(true);
                  }}
                >
                  {v}
                </button>
              ))}
            </div>
          </div>
        ))}
        <label className="checkin__hr">
          <span className="checkin__label">FC a riposo</span>
          <input
            type="number"
            inputMode="numeric"
            min={30}
            max={110}
            value={c.restingHr ?? ""}
            onChange={(e) => {
              setC({ ...c, restingHr: e.target.value ? Number(e.target.value) : undefined });
              setDirty(true);
            }}
          />
        </label>
      </div>
      <div className="checkin-note">
        <textarea
          rows={1}
          aria-label="Note"
          placeholder="Note: viaggio, raffreddore…"
          value={c.note ?? ""}
          onChange={(e) => {
            setC({ ...c, note: e.target.value || undefined });
            setDirty(true);
          }}
        />
        <button type="button" className="btn btn--tonal btn--block" disabled={!dirty} onClick={() => onSave({ ...c, date })}>
          {initial && !dirty ? "Salvato" : "Salva check-in"}
        </button>
      </div>
    </div>
  );
}
