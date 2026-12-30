import { useEffect, useMemo, useRef, useState } from "react";
import { exportFit, getLastSessionSamples } from "../hooks/useBle";
import { getStravaStatus, uploadLastSessionToStrava } from "../hooks/useStrava";
import { downsampleSamples, formatDuration } from "../lib/workoutEngine";
import {
  formatHours,
  formatKm,
  isPowerRecord,
} from "../lib/sessionStats";
import { SessionSeriesChart } from "../components/SessionSeriesChart";
import type {
  CalendarEntry,
  PersonalRecordHit,
  SessionEvaluation,
  SessionSeriesPoint,
  SessionStats,
  SessionSummary,
} from "../types";
import { ZoneBars } from "../components/ZoneBars";
import { RichText } from "../components/RichText";
import { Alert, Card, PageHeader } from "../components/ui";
import { Metric } from "../components/Metric";
import "../styles/calendar.css";

interface SessionEndPageProps {
  summary: SessionSummary;
  stats: SessionStats | null;
  records: PersonalRecordHit[];
  evaluation?: SessionEvaluation | null;
  coachComment?: string | null;
  coachCommentPending?: boolean;
  savedEntry?: CalendarEntry | null;
  onSaveFeedback?: (rpe: number, feel: string) => Promise<void>;
  onDone: () => void;
  onOpenLeaderboard?: () => void;
}

const RPE_LABELS: Record<number, string> = {
  1: "Molto facile",
  3: "Facile",
  5: "Moderato",
  7: "Duro",
  9: "Molto duro",
  10: "Massimale",
};

const FEELS = ["Gambe ottime", "Normale", "Gambe pesanti", "Stanco", "Dolori"];

type StravaUploadState =
  | { kind: "idle" }
  | { kind: "uploading" }
  | { kind: "success"; activityId: number }
  | { kind: "error"; message: string };

export function SessionEndPage({
  summary,
  stats,
  records,
  evaluation,
  coachComment,
  coachCommentPending,
  savedEntry,
  onSaveFeedback,
  onDone,
  onOpenLeaderboard,
}: SessionEndPageProps) {
  const [rpe, setRpe] = useState<number | null>(null);
  const [feel, setFeel] = useState("");
  const [feedbackSaved, setFeedbackSaved] = useState(false);
  const [savedPath, setSavedPath] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [series, setSeries] = useState<SessionSeriesPoint[]>([]);
  const [stravaConnected, setStravaConnected] = useState(false);
  const [stravaAutoUpload, setStravaAutoUpload] = useState(false);
  const [stravaState, setStravaState] = useState<StravaUploadState>({ kind: "idle" });
  const autoUploadStarted = useRef(false);

  useEffect(() => {
    void getLastSessionSamples()
      .then((samples) => setSeries(downsampleSamples(samples)))
      .catch(() => setSeries([]));
  }, []);

  useEffect(() => {
    void getStravaStatus()
      .then((status) => {
        setStravaConnected(status.connected);
        setStravaAutoUpload(status.autoUpload);
      })
      .catch(() => {
        setStravaConnected(false);
        setStravaAutoUpload(false);
      });
  }, []);

  useEffect(() => {
    if (!stravaConnected || !stravaAutoUpload || autoUploadStarted.current) return;
    if (coachCommentPending) return;

    autoUploadStarted.current = true;
    setStravaState({ kind: "uploading" });
    void uploadLastSessionToStrava({
      description: coachComment ?? evaluation?.summary,
    })
      .then((result) => {
        setStravaState({ kind: "success", activityId: result.activityId });
      })
      .catch((e) => {
        setStravaState({ kind: "error", message: String(e) });
      });
  }, [
    stravaConnected,
    stravaAutoUpload,
    coachCommentPending,
    coachComment,
    evaluation?.summary,
  ]);

  async function handleExport() {
    setError(null);
    setBusy(true);
    try {
      const path = await exportFit();
      if (path) setSavedPath(path);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  async function handleStravaUpload() {
    setStravaState({ kind: "uploading" });
    try {
      const result = await uploadLastSessionToStrava({
        description: coachComment ?? evaluation?.summary,
      });
      setStravaState({ kind: "success", activityId: result.activityId });
    } catch (e) {
      setStravaState({ kind: "error", message: String(e) });
    }
  }

  const durationLabel = stats
    ? formatHours(stats.durationSecs)
    : formatDuration(summary.durationSecs);

  const bests = useMemo(() => stats?.bests ?? [], [stats]);

  return (
    <section className="page summary-page">
      <PageHeader title="Riepilogo" sub={savedEntry?.title} />

      <div className="sum-actions">
        <button type="button" className="btn btn--primary" disabled={busy} onClick={() => void handleExport()}>
          Salva .fit
        </button>
        {stravaConnected && !stravaAutoUpload && stravaState.kind !== "success" && (
          <button
            type="button"
            className="btn"
            disabled={stravaState.kind === "uploading"}
            onClick={() => void handleStravaUpload()}
          >
            Invia a Strava
          </button>
        )}
        {onOpenLeaderboard && (
          <button type="button" className="btn btn--ghost" onClick={onOpenLeaderboard}>
            Classifica Amaro
          </button>
        )}
        <button type="button" className="btn btn--ghost" onClick={onDone}>
          Nuova sessione
        </button>
      </div>

      <div className="sum-status" aria-live="polite">
        {stravaState.kind === "uploading" && <Alert tone="info">Caricamento su Strava in corso…</Alert>}
        {stravaState.kind === "success" && <Alert tone="ok">Caricato su Strava (attività #{stravaState.activityId})</Alert>}
        {stravaState.kind === "error" && <Alert>{stravaState.message}</Alert>}
        {savedPath && <Alert tone="ok">Salvato: {savedPath}</Alert>}
        {error && <Alert>{error}</Alert>}
      </div>

      {records.length > 0 && (
        <Card title="Nuovi record personali" tone="brand">
          <ul className="sum-records">
            {records.map((hit) => (
              <li key={`${hit.kind}-${hit.label}`}>
                <span>{hit.label}</span>
                <strong className="num">{hit.value}</strong>
                {hit.previous && <span className="num">prima {hit.previous}</span>}
              </li>
            ))}
          </ul>
        </Card>
      )}

      <div className="metrics-grid sum-metrics">
        <Metric label="Durata" value={durationLabel} />
        <Metric label="Tempo in sella" value={stats ? formatHours(stats.movingSecs) : "—"} />
        <Metric label="Distanza" value={stats ? formatKm(stats.distanceM) : "—"} />
        <Metric label="Lavoro" value={stats ? stats.workKj.toFixed(0) : "—"} unit="kJ" />
        <Metric label="Potenza media" value={String(summary.avgPower ?? "—")} unit="W" accent />
        <Metric label="Potenza max" value={String(summary.maxPower ?? "—")} unit="W" />
        {stats?.avgHeartRate != null && <Metric label="FC media" value={String(stats.avgHeartRate)} unit="bpm" />}
      </div>

      {bests.length > 0 && (
        <Card title="Migliori sforzi">
          <ul className="sum-bests">
            {bests.map((best) => {
              const record = isPowerRecord(records, best.windowSecs);
              return (
                <li key={best.windowSecs} className={record ? "sum-bests--record" : ""}>
                  <span>
                    {best.label}
                    {record ? " · record" : ""}
                  </span>
                  <strong className="num">{best.watts} W</strong>
                </li>
              );
            })}
          </ul>
        </Card>
      )}

      {series.length > 0 && (
        <Card title="Andamento">
          <SessionSeriesChart series={series} />
        </Card>
      )}

      {onSaveFeedback && savedEntry && (
        <Card title="Come è andata?">
          <div className="sum-rpe" role="group" aria-label="Fatica percepita da 1 a 10">
            {Array.from({ length: 10 }, (_, i) => i + 1).map((n) => (
              <button
                key={n}
                type="button"
                aria-pressed={rpe === n}
                title={RPE_LABELS[n]}
                onClick={() => {
                  setRpe(n);
                  setFeedbackSaved(false);
                }}
              >
                {n}
              </button>
            ))}
          </div>
          <p className="muted-copy num sum-rpe__hint">
            {rpe != null
              ? `${RPE_LABELS[rpe] ?? RPE_LABELS[rpe - 1] ?? ""} · sRPE ${Math.round((rpe * (savedEntry.durationSecs ?? summary.durationSecs)) / 60)} UA`
              : "Fatica da 1 a 10"}
          </p>
          <div className="chip-row">
            {FEELS.map((f) => (
              <button
                key={f}
                type="button"
                className={`chip-toggle${feel === f ? " chip-toggle--on" : ""}`}
                aria-pressed={feel === f}
                onClick={() => {
                  setFeel(feel === f ? "" : f);
                  setFeedbackSaved(false);
                }}
              >
                {f}
              </button>
            ))}
          </div>
          <button
            type="button"
            className="btn btn--tonal sum-save"
            disabled={rpe == null || feedbackSaved}
            onClick={() => {
              if (rpe == null) return;
              void onSaveFeedback(rpe, feel)
                .then(() => setFeedbackSaved(true))
                .catch((e) => setError(String(e)));
            }}
          >
            {feedbackSaved ? "Salvato ✓" : "Salva feedback"}
          </button>
        </Card>
      )}

      {(evaluation || coachCommentPending || coachComment) && (
        <Card title="Il coach">
          {coachCommentPending && !coachComment && (
            <p className="muted-copy" role="status">
              Commento in arrivo…
            </p>
          )}
          {coachComment && <RichText text={coachComment} className="coach-comment rich-text--prose" />}
          {evaluation && (
            <>
              <h4 className="sum-verdict num">
                IF {evaluation.intensityFactor.toFixed(2)} · TSS {evaluation.tss} · {evaluation.verdict}
              </h4>
              <RichText text={evaluation.summary} className="rich-text--prose" />
              <ul className="eval-recs">
                {evaluation.notes.map((n) => (
                  <li key={n}>{n}</li>
                ))}
              </ul>
              <div className="zone-grid">
                <ZoneBars title="Zone potenza (Coggan %FTP)" zones={evaluation.powerZones} />
                <ZoneBars title="Zone cardiache (%FCmax stimata)" zones={evaluation.hrZones} />
              </div>
              {evaluation.docs.length > 0 && (
                <details className="sum-docs">
                  <summary>Approfondimenti</summary>
                  {evaluation.docs.slice(0, 2).map((doc) => (
                    <article key={doc.id}>
                      <h4>{doc.title}</h4>
                      <p className="list__sub">{doc.source}</p>
                      <RichText text={doc.body} className="rich-text--prose" />
                    </article>
                  ))}
                </details>
              )}
            </>
          )}
        </Card>
      )}
    </section>
  );
}
