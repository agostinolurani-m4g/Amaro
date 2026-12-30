import { useEffect, useMemo, useRef, useState } from "react";
import "../styles/calendar.css";
import { Card, EmptyState, PageHeader, Tabs } from "../components/ui";
import { Metric } from "../components/Metric";
import { ZoneBars } from "../components/ZoneBars";
import { useMobileShell } from "../hooks/useMobileShell";
import { getPersonalRecords, getProfile, listCalendar, todayIso } from "../hooks/useStorage";
import { CoachChart } from "../components/CoachChart";
import { SessionSeriesChart } from "../components/SessionSeriesChart";
import { FitButton } from "../components/FitButton";
import { EntryMetricsGrid } from "../components/EntryMetricsGrid";
import { RichText } from "../components/RichText";
import { formatDuration } from "../lib/workoutEngine";
import { emptyPersonalRecords } from "../lib/sessionStats";
import { complianceLevel, entrySessionType, SESSION_TYPE_KEYS, SESSION_TYPE_META, sessionColor } from "../lib/sessionTypes";
import { COGGAN_ZONES, MMP_WINDOWS, computePmc, loadSnapshot, resample1Hz, weeklySummary } from "../../shared/engine/load.mjs";
import { athleteModel, bestMmp, fitCriticalPower, lactateAfter, wPrimeBalance } from "../../shared/engine/physiology.mjs";
import { SPORT_META, sportColor, sportLabel } from "../lib/sportTypes";
import { activityTss, persistStravaLoad } from "../lib/activityLoad";
import { addDaysIso } from "../../shared/engine/dates.mjs";
import type { CalendarEntry, CoachChartData, PersonalRecords, SessionType, UserProfile } from "../types";

type Tab = "sessions" | "trend" | "curve";
type SortKey = "date" | "durationSecs" | "tss" | "ifactor" | "np" | "avgHr" | "rpe" | "compliance";

const PERIODS = [
  { id: "30", label: "30 giorni", days: 30 },
  { id: "90", label: "90 giorni", days: 90 },
  { id: "365", label: "12 mesi", days: 365 },
  { id: "all", label: "Tutto", days: 36500 },
];

const MMP_LABELS = MMP_WINDOWS.map((s) => (s < 60 ? `${s}s` : `${Math.round(s / 60)}m`));

function wbalChart(entry: CalendarEntry, cp: number, wPrime: number): CoachChartData | null {
  if (!entry.series?.length) return null;
  const { power } = resample1Hz(entry.series);
  if (!power.some((w) => w > 0)) return null;
  const wb = wPrimeBalance(power, cp, wPrime);
  const step = Math.max(1, Math.floor(power.length / 600));
  const x: number[] = [];
  const bal: number[] = [];
  for (let i = 0; i < power.length; i += step) {
    x.push(Math.round(i / 60));
    bal.push(Math.round(wb.series[i] / 100) / 10);
  }
  return {
    kind: "trend",
    title: `W' balance (min ${wb.minPct}% · CP ${cp} W · W' ${(wPrime / 1000).toFixed(1)} kJ)`,
    x,
    yLabel: "kJ (x = minuti)",
    series: [{ label: "W' bal kJ", data: bal, color: "var(--c-yellow)" }],
  };
}

function zoneShares(zoneSecs: number[]) {
  const total = zoneSecs.reduce((a, b) => a + b, 0) || 1;
  return COGGAN_ZONES.map((z, i) => ({
    id: z.id,
    label: z.label,
    range: "",
    color: z.color,
    seconds: zoneSecs[i] ?? 0,
    percent: ((zoneSecs[i] ?? 0) / total) * 100,
  }));
}

export function HistoryPage() {
  const today = todayIso();
  const [entries, setEntries] = useState<CalendarEntry[]>([]);
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [records, setRecords] = useState<PersonalRecords>(emptyPersonalRecords());
  const [tab, setTab] = useState<Tab>("sessions");
  const [period, setPeriod] = useState("90");
  const [source, setSource] = useState<"all" | "completed" | "imported">("all");
  const [typeFilter, setTypeFilter] = useState<SessionType | "all">("all");
  const [sportFilter, setSportFilter] = useState<string>("all");
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: "date", dir: -1 });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const phone = useMobileShell();
  const detailRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    void Promise.all([listCalendar().catch(() => []), getProfile(), getPersonalRecords().catch(() => emptyPersonalRecords())]).then(
      ([cal, prof, rec]) => {
        const withLoad = cal.map((entry) => {
          const tss = activityTss(entry, prof);
          return tss > 0 && !(entry.tss && entry.tss > 0) ? { ...entry, tss } : entry;
        });
        setEntries(withLoad);
        setProfile(prof);
        setRecords(rec);
        void persistStravaLoad(cal)
          .then(setEntries)
          .catch(() => undefined);
      },
    );
  }, []);

  const done = useMemo(() => entries.filter((e) => e.entryType !== "planned"), [entries]);
  const model = useMemo(() => (profile ? athleteModel(profile, done, { records, today }) : null), [profile, done, records, today]);
  const ftp = profile?.ftpWatts || model?.ftp || 0;
  const lthr = profile?.lthr ?? 0;

  const filtered = useMemo(() => {
    const days = PERIODS.find((p) => p.id === period)?.days ?? 90;
    const from = addDaysIso(today, -days);
    const q = query.trim().toLowerCase();
    const list = done.filter(
      (e) =>
        e.date >= from &&
        (source === "all" || e.entryType === source) &&
        (typeFilter === "all" || entrySessionType(e) === typeFilter) &&
        (sportFilter === "all" || (e.sport || "ride") === sportFilter) &&
        (!q || e.title.toLowerCase().includes(q)),
    );
    return list.sort((a, b) => {
      const va = a[sort.key] ?? 0;
      const vb = b[sort.key] ?? 0;
      if (va < vb) return -sort.dir;
      if (va > vb) return sort.dir;
      return 0;
    });
  }, [done, period, source, typeFilter, sportFilter, query, sort, today]);

  const totals = useMemo(
    () => ({
      sessions: filtered.length,
      secs: filtered.reduce((s, e) => s + (e.durationSecs ?? 0), 0),
      tss: Math.round(filtered.reduce((s, e) => s + activityTss(e, profile), 0)),
      kj: Math.round(filtered.reduce((s, e) => s + (e.kj ?? 0), 0)),
    }),
    [filtered, profile],
  );

  const selected = filtered.find((e) => e.id === selectedId) ?? null;

  const pmc = useMemo(() => computePmc(entries, { ftp, lthr, days: 180, futureDays: 28, today }), [entries, ftp, lthr, today]);
  const load = useMemo(() => loadSnapshot(pmc, today), [pmc, today]);

  const pmcChart: CoachChartData = useMemo(() => {
    const rows = pmc.filter((p) => p.date >= addDaysIso(today, -120));
    return {
      kind: "pmc",
      title: "Performance Manager (proiezione dal piano)",
      x: rows.map((p) => p.date),
      yLabel: "CTL / ATL / TSB",
      series: [
        { label: "CTL", data: rows.map((p) => (p.projected ? null : p.ctl)), color: "var(--c-green)" },
        { label: "ATL", data: rows.map((p) => (p.projected ? null : p.atl)), color: "var(--c-red)" },
        { label: "TSB", data: rows.map((p) => (p.projected ? null : p.tsb)), color: "var(--c-blue)" },
        { label: "CTL previsto", data: rows.map((p) => (p.projected || p.date === today ? p.ctl : null)), color: "var(--c-lime)" },
        { label: "TSB previsto", data: rows.map((p) => (p.projected || p.date === today ? p.tsb : null)), color: "var(--c-sky)" },
      ],
    };
  }, [pmc, today]);

  const weekly = useMemo(() => weeklySummary(entries, { ftp, lthr }).filter((w) => w.weekStart >= addDaysIso(today, -7 * 16)), [entries, ftp, lthr, today]);

  const weeklyChart: CoachChartData = useMemo(
    () => ({
      kind: "weekly_tss",
      title: "TSS settimanale: svolto vs pianificato",
      x: weekly.map((w) => w.weekStart),
      yLabel: "TSS",
      series: [
        { label: "Svolto", data: weekly.map((w) => w.doneTss), color: "var(--c-red)" },
        { label: "Pianificato", data: weekly.map((w) => w.plannedTss), color: "var(--c-grey)" },
      ],
    }),
    [weekly],
  );

  const zonesChart: CoachChartData = useMemo(() => {
    const rows = weekly.filter((w) => w.weekStart <= today);
    return {
      kind: "trend",
      title: "Ore per zona per settimana",
      x: rows.map((w) => w.weekStart),
      yLabel: "ore",
      series: COGGAN_ZONES.slice(0, 6).map((z, i) => ({
        label: z.label,
        data: rows.map((w) => Math.round(((w.zoneSecs[i] ?? 0) / 3600) * 10) / 10),
        color: z.color,
      })),
    };
  }, [weekly, today]);

  const fitnessTrend: CoachChartData = useMemo(() => {
    const points: { date: string; cp: number | null; ftp: number | null }[] = [];
    for (let k = 8; k >= 0; k--) {
      const end = addDaysIso(today, -k * 21);
      const best = bestMmp(done, { days: 42, today: end });
      const fit = fitCriticalPower(best);
      const p20 = best[MMP_WINDOWS.indexOf(1200)]?.watts ?? 0;
      points.push({ date: end, cp: fit?.cp ?? null, ftp: p20 ? Math.round(p20 * 0.95) : null });
    }
    return {
      kind: "trend",
      title: "Andamento CP e FTP stimata (finestre di 6 settimane)",
      x: points.map((p) => p.date),
      yLabel: "W",
      series: [
        { label: "CP", data: points.map((p) => p.cp), color: "var(--c-blue)" },
        { label: "FTP (95% 20')", data: points.map((p) => p.ftp), color: "var(--c-red)" },
      ],
    };
  }, [done, today]);

  const curveChart: CoachChartData | null = useMemo(() => {
    const periods = [
      { label: "30 g", days: 30, color: "var(--c-red)" },
      { label: "90 g", days: 90, color: "var(--c-yellow)" },
      { label: "12 mesi", days: 365, color: "var(--c-blue)" },
      { label: "Storico", days: 36500, color: "var(--c-grey)" },
    ];
    const rows = periods.map((p) => bestMmp(done, { days: p.days, today }).map((b) => b.watts));
    const idx = MMP_WINDOWS.map((_, i) => i).filter((i) => rows.some((r) => r[i] > 0));
    if (!idx.length) return null;
    return {
      kind: "power_curve",
      title: "Curva potenza-durata per periodo",
      x: idx.map((i) => MMP_LABELS[i]),
      yLabel: "W",
      series: [
        ...periods.map((p, k) => ({ label: p.label, data: idx.map((i) => rows[k][i] || null), color: p.color })),
        ...(model
          ? [
              {
                label: "Modello CP",
                data: idx.map((i) => (MMP_WINDOWS[i] >= 120 ? Math.round(model.cp + model.wPrime / MMP_WINDOWS[i]) : null)),
                color: "var(--c-green)",
              },
            ]
          : []),
      ],
    };
  }, [done, today, model]);

  function header(label: string, key: SortKey) {
    const active = sort.key === key;
    return (
      <th aria-sort={active ? (sort.dir === 1 ? "ascending" : "descending") : undefined}>
        <button type="button" onClick={() => setSort((s) => ({ key, dir: s.key === key ? (s.dir === 1 ? -1 : 1) : -1 }))}>
          {label}
          {active ? (sort.dir === 1 ? " ↑" : " ↓") : ""}
        </button>
      </th>
    );
  }

  // Il dettaglio (col .fit) sta sotto la tabella: portalo in vista appena si sceglie una seduta.
  useEffect(() => {
    if (selectedId) detailRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [selectedId]);

  const selectedWbal = selected && model ? wbalChart(selected, model.cp, model.wPrime) : null;
  const selectedBest5 = selected?.mmp?.[MMP_WINDOWS.indexOf(300)] ?? 0;
  const activeFilters = [source, typeFilter, sportFilter].filter((v) => v !== "all").length;
  const toggle = (id: string) => setSelectedId((p) => (p === id ? null : id));

  const detail = selected && (
    <div className="hist-detail" ref={detailRef}>
      <Card
        title={
          <>
            {selected.title} <span className="muted-copy num">{selected.date.split("-").reverse().join("/")}</span>
          </>
        }
      >
        <div className="hist-fit">
          <FitButton key={selected.id} entry={selected} />
        </div>
        <EntryMetricsGrid entry={selected} profile={profile} />
        {model && selectedBest5 > 0 && (
          <p className="muted-copy num">
            Miglior 5' {selectedBest5} W ({Math.round((selectedBest5 / model.ftp) * 100)}% FTP) · lattato stimato a fine sforzo ~
            {lactateAfter(selectedBest5, 300, model.params).toFixed(1)} mmol/l
          </p>
        )}
        {selected.coachComment && (
          <div className="cal-note">
            <h4>Il coach</h4>
            <RichText text={selected.coachComment} className="rich-text--prose" />
          </div>
        )}
        {(!!selected.zoneSecs?.length || selectedWbal) && (
          <div className="hist-grid">
            {!!selected.zoneSecs?.length && (
              <ZoneBars title="Tempo in zona" zones={zoneShares(selected.zoneSecs)} format={(z) => formatDuration(z.seconds)} />
            )}
            {selectedWbal && (
              <div className="hist-chart">
                <CoachChart chart={selectedWbal} height={200} />
              </div>
            )}
          </div>
        )}
        {selected.series && selected.series.length > 0 && (
          <div className="cal-series">
            <SessionSeriesChart series={selected.series} height={phone ? 220 : 260} />
          </div>
        )}
      </Card>
    </div>
  );

  return (
    <section className="page history-page">
      <PageHeader title="Storico" />

      <Tabs
        label="Vista storico"
        items={[
          { id: "sessions", label: "Sessioni" },
          { id: "trend", label: "Carico" },
          { id: "curve", label: "Potenza" },
        ]}
        value={tab}
        onChange={setTab}
      />

      {tab === "sessions" && (
        <>
          <div className="hist-filters">
            <input type="search" aria-label="Cerca titolo" placeholder="Cerca titolo…" value={query} onChange={(e) => setQuery(e.target.value)} />
            <select aria-label="Periodo" value={period} onChange={(e) => setPeriod(e.target.value)}>
              {PERIODS.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </select>
            {phone && (
              <button type="button" className={`btn${activeFilters ? " btn--active" : ""}`} aria-expanded={filtersOpen} onClick={() => setFiltersOpen((v) => !v)}>
                Filtri{activeFilters ? ` (${activeFilters})` : ""}
              </button>
            )}
            {(!phone || filtersOpen) && (
              <>
                <select aria-label="Fonte" value={source} onChange={(e) => setSource(e.target.value as typeof source)}>
                  <option value="all">Tutte le fonti</option>
                  <option value="completed">Rullo Amaro Lab</option>
                  <option value="imported">Importate</option>
                </select>
                <select aria-label="Tipo di seduta" value={typeFilter} onChange={(e) => setTypeFilter(e.target.value as SessionType | "all")}>
                  <option value="all">Tutti i tipi</option>
                  {SESSION_TYPE_KEYS.map((t) => (
                    <option key={t} value={t}>
                      {SESSION_TYPE_META[t].label}
                    </option>
                  ))}
                </select>
                <select aria-label="Sport" value={sportFilter} onChange={(e) => setSportFilter(e.target.value)}>
                  <option value="all">Tutti gli sport</option>
                  {Object.entries(SPORT_META).map(([id, meta]) => (
                    <option key={id} value={id}>
                      {meta.label}
                    </option>
                  ))}
                </select>
              </>
            )}
            {phone && filtersOpen && (
              <select
                aria-label="Ordina per"
                value={`${sort.key}:${sort.dir}`}
                onChange={(e) => {
                  const [key, dir] = e.target.value.split(":");
                  setSort({ key: key as SortKey, dir: dir === "1" ? 1 : -1 });
                }}
              >
                {(
                  [
                    ["date", "Data"],
                    ["durationSecs", "Durata"],
                    ["tss", "TSS"],
                    ["ifactor", "IF"],
                    ["np", "NP"],
                    ["avgHr", "FC"],
                    ["rpe", "RPE"],
                    ["compliance", "Sul piano"],
                  ] as [SortKey, string][]
                ).flatMap(([key, label]) => [
                  <option key={`${key}-d`} value={`${key}:-1`}>
                    {label} ↓
                  </option>,
                  <option key={`${key}-a`} value={`${key}:1`}>
                    {label} ↑
                  </option>,
                ])}
              </select>
            )}
          </div>

          <p className="hist-totals num">
            <span><strong>{totals.sessions}</strong> sessioni</span>
            <span><strong>{formatDuration(totals.secs)}</strong></span>
            <span><strong>{totals.tss}</strong> TSS</span>
            <span><strong>{totals.kj}</strong> kJ</span>
          </p>

          {filtered.length === 0 ? (
            <Card>
              <EmptyState title={done.length ? "Nessuna sessione con questi filtri" : "Ancora nessuna sessione"} />
            </Card>
          ) : phone ? (
            <ul className="hist-list">
              {filtered.map((e) => {
                const level = complianceLevel(e.compliance);
                const tss = Math.round(activityTss(e, profile));
                return (
                  <li key={e.id}>
                    <button type="button" className="hist-item" aria-expanded={selectedId === e.id} onClick={() => toggle(e.id)}>
                      <i className="cal-swatch" style={{ background: e.sport ? sportColor(e.sport) : sessionColor(e) }} />
                      <span className="hist-item__main">
                        <strong>{e.title}</strong>
                        <span className="list__sub num">
                          {[e.date.split("-").reverse().join("/"), e.sport ? sportLabel(e.sport) : "", e.durationSecs ? formatDuration(e.durationSecs) : "", tss ? `${tss} TSS` : ""]
                            .filter(Boolean)
                            .join(" · ")}
                        </span>
                      </span>
                      {e.compliance != null && <span className={`hist-plan hist-plan--${level} num`}>{e.compliance}%</span>}
                    </button>
                    {selectedId === e.id && detail}
                  </li>
                );
              })}
            </ul>
          ) : (
            <>
              <div className="card hist-table">
                <table className="history-table">
                  <thead>
                    <tr>
                      {header("Data", "date")}
                      <th>Sessione</th>
                      {header("Durata", "durationSecs")}
                      {header("TSS", "tss")}
                      {header("IF", "ifactor")}
                      {header("NP", "np")}
                      {header("FC", "avgHr")}
                      {header("RPE", "rpe")}
                      {header("Sul piano", "compliance")}
                    </tr>
                  </thead>
                  <tbody>
                    {filtered.map((e) => {
                      const level = complianceLevel(e.compliance);
                      return (
                        <tr
                          key={e.id}
                          tabIndex={0}
                          aria-selected={selectedId === e.id}
                          className={selectedId === e.id ? "is-selected" : ""}
                          onClick={() => toggle(e.id)}
                          onKeyDown={(ev) => {
                            if (ev.key === "Enter") toggle(e.id);
                          }}
                        >
                          <td>{e.date.split("-").reverse().join("/")}</td>
                          <td className="hist-table__title">
                            <i className="cal-swatch" style={{ background: e.sport ? sportColor(e.sport) : sessionColor(e) }} />
                            {e.sport ? `${sportLabel(e.sport)} · ` : ""}
                            {e.title}
                          </td>
                          <td>{e.durationSecs ? formatDuration(e.durationSecs) : "–"}</td>
                          <td>{activityTss(e, profile) ? Math.round(activityTss(e, profile)) : "–"}</td>
                          <td>{e.ifactor ? e.ifactor.toFixed(2) : "–"}</td>
                          <td>{e.np ?? e.avgPower ?? "–"}</td>
                          <td>{e.avgHr ?? "–"}</td>
                          <td>{e.rpe ?? "–"}</td>
                          <td>{e.compliance != null ? <span className={`hist-plan hist-plan--${level}`}>{e.compliance}%</span> : "–"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              {detail}
            </>
          )}
        </>
      )}

      {tab === "trend" && (
        <>
          <div className="metrics-grid hist-metrics">
            <Metric label="CTL fitness" value={String(load.ctl)} accent />
            <Metric label="ATL fatica" value={String(load.atl)} />
            <Metric label="TSB forma" value={String(load.tsb)} />
            <Metric label="Ramp rate" value={String(load.rampRate)} unit="/sett" />
            <Metric label="Monotonia" value={String(load.monotony)} />
            <Metric label="ACWR" value={String(load.acwr)} />
          </div>
          <p className="muted-copy">{load.summary}</p>
          <Card>
            <CoachChart chart={pmcChart} height={260} />
          </Card>
          <div className="hist-grid">
            <Card>
              <CoachChart chart={weeklyChart} height={220} />
            </Card>
            <Card>
              <CoachChart chart={zonesChart} height={220} />
            </Card>
            <Card>
              <CoachChart chart={fitnessTrend} height={220} />
            </Card>
            <Card title="Durabilità">
              {model?.durability && model.durability.sessions > 0 ? (
                <dl className="kv-list num">
                  <dt>Sessioni analizzate</dt>
                  <dd>{model.durability.sessions} (dopo {model.durability.kjThreshold} kJ)</dd>
                  <dt>Miglior 5' da affaticato</dt>
                  <dd>
                    {model.durability.p5Fatigued ?? "–"} W {model.durability.p5Pct ? `(${model.durability.p5Pct}% del fresco)` : ""}
                  </dd>
                  <dt>Miglior 20' da affaticato</dt>
                  <dd>
                    {model.durability.p20Fatigued ?? "–"} W {model.durability.p20Pct ? `(${model.durability.p20Pct}% del fresco)` : ""}
                  </dd>
                </dl>
              ) : (
                <p className="muted-copy">Servono uscite oltre 1500 kJ con la potenza.</p>
              )}
            </Card>
          </div>
        </>
      )}

      {tab === "curve" && (
        <>
          <Card>{curveChart ? <CoachChart chart={curveChart} height={300} /> : <p className="muted-copy">Nessuna sessione con potenza.</p>}</Card>
          {model && model.best.some((b) => b.watts > 0) && (
            <div className="card hist-table">
              <table className="history-table hist-table--best">
                <thead>
                  <tr>
                    <th>Durata</th>
                    <th>Watt (90 g)</th>
                    <th>W/kg</th>
                    <th>Data</th>
                  </tr>
                </thead>
                <tbody>
                  {model.best
                    .filter((b) => b.watts > 0)
                    .map((b) => (
                      <tr key={b.secs}>
                        <td>{MMP_LABELS[MMP_WINDOWS.indexOf(b.secs)]}</td>
                        <td>{b.watts}</td>
                        <td>{(b.watts / model.weightKg).toFixed(2)}</td>
                        <td>{b.date ? String(b.date).split("-").reverse().join("/") : "–"}</td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  );
}
