import { limitersFor } from "../../shared/coach/tools.mjs";
import { SESSION_TYPES } from "../../shared/engine/workoutGen.mjs";
import type { CoachContext } from "../types";
import "../styles/coach-extra.css";

interface ProfileRow {
  /** Durata in secondi (5, 60, 300, 1200, 3600). */
  window: number | string;
  label: string;
  watts?: number;
  wkg?: number;
  level?: string;
  score?: number;
}
interface LimiterRes {
  profile: ProfileRow[];
  phenotype?: string;
  strengths: { code: string; title: string; numbers?: string }[];
  limiters: { code: string; title: string; why: string; numbers?: string; sessionTypes?: string[] }[];
  confidence: "alta" | "media" | "bassa";
  notes: string[];
}

const SESSION_META = SESSION_TYPES as Record<string, { label: string }>;
const WANTED = ["5s", "1min", "5min", "20min", "60min"];
const WANTED_LABEL: Record<string, string> = { "5s": "5 s", "1min": "1 min", "5min": "5 min", "20min": "20 min", "60min": "60 min" };

const WANTED_SECS: Record<string, number> = { "5s": 5, "1min": 60, "5min": 300, "20min": 1200, "60min": 3600 };

interface Props {
  context: CoachContext | null;
  onAsk: (message: string) => void;
  disabled?: boolean;
}

/** "Dove lavorare": profilo di potenza, limitatori e punti forti dal motore. */
export function LimitersCard({ context, onAsk, disabled }: Props) {
  if (!context) return null;
  let res: LimiterRes;
  try {
    res = limitersFor(context) as LimiterRes;
  } catch {
    return null;
  }
  if (!res || (!res.profile?.length && !res.limiters?.length)) return null;

  const rows = WANTED.map((k) => {
    const hit = res.profile.find((p) => Number(p.window) === WANTED_SECS[k]);
    return { key: k, row: hit };
  });
  const low = res.confidence === "bassa";
  const top = res.limiters.slice(0, 2);
  const main = top[0]?.title;

  return (
    <div className="card limiters-card">
      <div className="card__head">
        <h3>Dove lavorare</h3>
        {low && <span className="chip chip--warn">Ipotesi</span>}
      </div>
      {low && (
        <p className="limiters-card__warn" role="note">
          {res.notes[0] ?? "Dati ancora pochi: servono più uscite o un test. È un'ipotesi."}
        </p>
      )}
      {rows.some((r) => r.row) && <ul className="limiters-profile">
        {rows.map(({ key, row }) => {
          const score = Math.max(0, Math.min(100, Math.round(row?.score ?? 0)));
          return (
            <li key={key}>
              <span className="limiters-profile__win">{WANTED_LABEL[key]}</span>
              <span className="limiters-profile__bar" aria-hidden="true">
                <i style={{ width: `${score}%` }} />
              </span>
              <span className="limiters-profile__val">
                {row ? (
                  <>
                    <strong>{Math.round(row.watts ?? 0)} W</strong>
                    {row.wkg != null ? ` · ${Number(row.wkg).toFixed(1)} W/kg` : ""}
                    {row.level ? ` · ${row.level}` : ""}
                  </>
                ) : (
                  "–"
                )}
              </span>
            </li>
          );
        })}
      </ul>}
      {res.phenotype && <p className="muted-copy">{res.phenotype}</p>}

      {top.length > 0 && (
        <div className="limiters-list" aria-label={low ? "Ipotesi da verificare" : "Limitatori"}>
          {top.map((l) => (
            <details key={l.code} className="limiters-item">
              <summary>{l.title}</summary>
              <p>{l.why}</p>
              {l.sessionTypes?.length ? (
                <p className="muted-copy">Lo alleni con: {l.sessionTypes.map((t) => SESSION_META[t]?.label ?? t).join(", ")}</p>
              ) : null}
            </details>
          ))}
        </div>
      )}

      {res.strengths.length > 0 && (
        <p className="limiters-strengths">
          <strong>Punti forti:</strong> {res.strengths.map((s) => s.title).join(" · ")}
        </p>
      )}

      <button
        type="button"
        className="btn btn--tonal btn--small"
        disabled={disabled}
        onClick={() =>
          onAsk(
            main
              ? `Fammi un piano per lavorare su: ${top.map((l) => l.title).join(" e ")}.`
              : "Fammi un piano per capire dove devo lavorare: che test o uscite mi servono?",
          )
        }
      >
        Chiedi un piano su questo
      </button>
    </div>
  );
}
