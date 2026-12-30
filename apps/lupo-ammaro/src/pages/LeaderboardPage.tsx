import { useEffect, useMemo, useState } from "react";
import { Alert, Card, EmptyState, PageHeader, Skeleton } from "../components/ui";
import { fetchLeaderboard } from "../hooks/useLeaderboard";
import { formatHours, formatKm } from "../lib/sessionStats";
import type { AmaroMember, LeaderboardEntry, LeaderboardPeriod } from "../types";
import "../styles/progress.css";

interface LeaderboardPageProps {
  member: AmaroMember;
}

const PERIODS: { id: LeaderboardPeriod; label: string }[] = [
  { id: "week", label: "Settimana" },
  { id: "month", label: "Mese" },
  { id: "all", label: "Tutto" },
];

type SortKey = "distanceM" | "durationSecs" | "sessions" | "workKj" | "best20min";

const COLUMNS: { key: SortKey; label: string; format: (row: LeaderboardEntry) => string }[] = [
  { key: "distanceM", label: "Km", format: (r) => formatKm(r.distanceM) },
  { key: "durationSecs", label: "Ore", format: (r) => formatHours(r.durationSecs) },
  { key: "sessions", label: "Sessioni", format: (r) => String(r.sessions) },
  { key: "workKj", label: "kJ", format: (r) => String(Math.round(r.workKj)) },
  { key: "best20min", label: "Best 20 min", format: (r) => (r.best20min != null ? `${r.best20min} W` : "—") },
];

function sortEntries(entries: LeaderboardEntry[], key: SortKey): LeaderboardEntry[] {
  return [...entries].sort((a, b) => {
    const av = a[key] ?? 0;
    const bv = b[key] ?? 0;
    return bv - av;
  });
}

export function LeaderboardPage({ member }: LeaderboardPageProps) {
  const [period, setPeriod] = useState<LeaderboardPeriod>("month");
  const [sortKey, setSortKey] = useState<SortKey>("distanceM");
  const [entries, setEntries] = useState<LeaderboardEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    void fetchLeaderboard(period)
      .then((res) => {
        if (!cancelled) {
          setEntries(res.entries);
          setError(null);
        }
      })
      .catch((e) => {
        if (!cancelled) setError(String(e));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [period]);

  const ranked = useMemo(() => sortEntries(entries, sortKey), [entries, sortKey]);

  const sorted = COLUMNS.find((c) => c.key === sortKey) ?? COLUMNS[0];

  return (
    <section className="page leaderboard-page">
      <PageHeader
        title="Classifica"
        sub="Sessioni indoor completate dei tesserati"
        actions={
          <div className="seg" role="group" aria-label="Periodo">
            {PERIODS.map((item) => (
              <button key={item.id} type="button" aria-pressed={period === item.id} onClick={() => setPeriod(item.id)}>
                {item.label}
              </button>
            ))}
          </div>
        }
      />

      {loading && <Skeleton rows={4} />}
      {error && <Alert>{error}</Alert>}

      {!loading && !error && ranked.length === 0 && (
        <Card>
          <EmptyState title="Ancora nessuna sessione in classifica" />
        </Card>
      )}

      {ranked.length > 0 && (
        <>
          <Card className="lb-wide">
            <table className="lb-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Tesserato</th>
                  {COLUMNS.map((c) => (
                    <th key={c.key} aria-sort={sortKey === c.key ? "descending" : undefined}>
                      <button type="button" onClick={() => setSortKey(c.key)}>
                        {c.label} {sortKey === c.key ? "▾" : ""}
                      </button>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {ranked.map((row, index) => {
                  const mine = row.memberId === member.id;
                  return (
                    <tr key={row.memberId} className={mine ? "lb-me" : undefined}>
                      <td className={index === 0 ? "lb-rank lb-rank--first" : "lb-rank"}>{index + 1}</td>
                      <td>
                        {row.firstName} {row.lastName}
                        {mine ? " (tu)" : ""}
                      </td>
                      {COLUMNS.map((c) => (
                        <td key={c.key}>{c.format(row)}</td>
                      ))}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </Card>

          {/* telefono: una metrica alla volta, scelta qui */}
          <div className="lb-narrow">
            <div className="chip-row lb-sort" role="group" aria-label="Ordina per">
              {COLUMNS.map((c) => (
                <button
                  key={c.key}
                  type="button"
                  className={sortKey === c.key ? "chip-toggle chip-toggle--on" : "chip-toggle"}
                  aria-pressed={sortKey === c.key}
                  onClick={() => setSortKey(c.key)}
                >
                  {c.label}
                </button>
              ))}
            </div>
            <Card>
              <ol className="lb-list">
                {ranked.map((row, index) => {
                  const mine = row.memberId === member.id;
                  return (
                    <li key={row.memberId} className={mine ? "lb-me" : undefined}>
                      <span className={index === 0 ? "lb-rank lb-rank--first num" : "lb-rank num"}>{index + 1}</span>
                      <span className="lb-name">
                        <strong>
                          {row.firstName} {row.lastName}
                          {mine ? " (tu)" : ""}
                        </strong>
                        <small className="num">
                          {COLUMNS.filter((c) => c.key !== sortKey)
                            .map((c) => (c.key === "sessions" ? `${row.sessions} sess.` : c.key === "workKj" ? `${c.format(row)} kJ` : c.key === "best20min" ? `20′ ${c.format(row)}` : c.format(row)))
                            .join(" · ")}
                        </small>
                      </span>
                      <strong className="lb-value num">{sorted.format(row)}</strong>
                    </li>
                  );
                })}
              </ol>
            </Card>
          </div>
        </>
      )}
    </section>
  );
}
