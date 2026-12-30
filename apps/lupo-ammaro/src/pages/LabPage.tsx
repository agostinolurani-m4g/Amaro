import { useEffect, useMemo, useState, type ReactNode } from "react";
import { getPersonalRecords, getProfile, listCalendar, saveProfile, todayIso } from "../hooks/useStorage";
import { CoachChart } from "../components/CoachChart";
import { Alert, Card, PageHeader, Skeleton } from "../components/ui";
import { emptyPersonalRecords } from "../lib/sessionStats";
import { athleteModel, fuelingPlan, lactateAfter, substrateAt } from "../../shared/engine/physiology.mjs";
import type { CalendarEntry, CoachChartData, LactateTestPoint, PersonalRecords, UserProfile } from "../types";
import "../styles/progress.css";

function Confidence({ level }: { level: string }) {
  return (
    <span className={`lab-confidence lab-confidence--${level}`} title={`Affidabilità della stima: ${level}`}>
      {level}
    </span>
  );
}

function Stat({ label, level, value, unit, sub, accent }: { label: string; level?: string; value: ReactNode; unit?: string; sub?: ReactNode; accent?: boolean }) {
  return (
    <div className={accent ? "metric metric--accent" : "metric"}>
      <span className="metric__label">{label}</span>
      <div className="metric__row">
        <strong className="metric__value">{value}</strong>
        {unit && <span className="metric__unit">{unit}</span>}
      </div>
      {sub && <span className="lab-stat__sub num">{sub}</span>}
      {level && <Confidence level={level} />}
    </div>
  );
}

type ZoneView = "power" | "three" | "hr";

export function LabPage() {
  const today = todayIso();
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [entries, setEntries] = useState<CalendarEntry[]>([]);
  const [records, setRecords] = useState<PersonalRecords>(emptyPersonalRecords());
  const [draft, setDraft] = useState({ watts: "", mmol: "", hr: "", date: today });
  const [simWatts, setSimWatts] = useState(200);
  const [simMin, setSimMin] = useState(60);
  const [saving, setSaving] = useState(false);
  const [zoneView, setZoneView] = useState<ZoneView>("power");

  useEffect(() => {
    void Promise.all([getProfile(), listCalendar().catch(() => []), getPersonalRecords().catch(() => emptyPersonalRecords())]).then(
      ([p, cal, rec]) => {
        setProfile(p);
        setEntries(cal.filter((e) => e.entryType !== "planned"));
        setRecords(rec);
      },
    );
  }, []);

  const model = useMemo(() => (profile ? athleteModel(profile, entries, { records, today }) : null), [profile, entries, records, today]);
  const tests = profile?.lactateTests ?? [];

  const lactateChart: CoachChartData | null = useMemo(() => {
    if (!model) return null;
    const curve = model.curve.filter((p) => p.lactate <= 14);
    const measured = curve.map(() => null as number | null);
    for (const t of tests) {
      let best = 0;
      curve.forEach((p, i) => {
        if (Math.abs(p.watts - t.watts) < Math.abs(curve[best].watts - t.watts)) best = i;
      });
      if (curve[best] && Math.abs(curve[best].watts - t.watts) <= 10) measured[best] = t.mmol;
    }
    return {
      kind: "lactate",
      title: `Curva lattato ${model.calibration ? "calibrata sui tuoi test" : "modellata (Mader)"}`,
      x: curve.map((p) => p.watts),
      yLabel: "mmol/l · g/h ÷ 10 (x = watt)",
      series: [
        { label: "Lattato mmol/l", data: curve.map((p) => p.lactate), color: "var(--c-red)" },
        ...(tests.length ? [{ label: "Test misurato", data: measured, color: "var(--text)" }] : []),
        { label: "CHO g/h ÷10", data: curve.map((p) => Math.round(p.choGh) / 10), color: "var(--c-yellow)" },
        { label: "Grassi g/h ÷10", data: curve.map((p) => Math.round(p.fatGh * 10) / 100), color: "var(--c-green)" },
      ],
    };
  }, [model, tests]);

  async function persistTests(next: LactateTestPoint[]) {
    if (!profile) return;
    setSaving(true);
    try {
      const updated = { ...profile, lactateTests: next };
      await saveProfile(updated);
      setProfile(updated);
    } finally {
      setSaving(false);
    }
  }

  function addPoint() {
    const watts = Number(draft.watts);
    const mmol = Number(String(draft.mmol).replace(",", "."));
    if (!(watts > 0) || !(mmol > 0)) return;
    const point: LactateTestPoint = { watts: Math.round(watts), mmol: Math.round(mmol * 10) / 10, date: draft.date || today };
    if (Number(draft.hr) > 0) point.hr = Math.round(Number(draft.hr));
    const next = [...tests, point].sort((a, b) => (a.date ?? "").localeCompare(b.date ?? "") || a.watts - b.watts);
    void persistTests(next);
    setDraft({ watts: "", mmol: "", hr: "", date: draft.date });
  }

  if (!profile || !model) {
    return (
      <section className="page lab-page">
        <PageHeader title="Analisi" />
        <Skeleton rows={4} />
      </section>
    );
  }

  const sim = {
    lactate: lactateAfter(simWatts, simMin * 60, model.params),
    sub: substrateAt(simWatts, model.params),
    fuel: fuelingPlan(model, { durationMin: simMin, avgWatts: simWatts }),
  };

  const zoneTabs: { id: ZoneView; label: string }[] = [
    { id: "power", label: "Potenza" },
    { id: "three", label: "3 zone" },
    ...(model.zones.hr.length > 0 ? [{ id: "hr" as const, label: "FC" }] : []),
  ];
  const view = zoneTabs.some((t) => t.id === zoneView) ? zoneView : "power";
  const zoneRows: { label: string | number | null; range: string; note?: string | number | null }[] =
    view === "power"
      ? model.zones.coggan.map((z) => ({ label: z.label, range: `${z.fromW}–${z.toW ?? "max"} W`, note: z.pct }))
      : view === "three"
        ? model.zones.three.map((z) => ({ label: z.label, range: `${z.fromW}–${z.toW ?? "max"} W`, note: z.note }))
        : model.zones.hr.map((z) => ({ label: z.label, range: `${z.fromBpm}–${z.toBpm ?? "max"} bpm` }));

  return (
    <section className="page lab-page">
      <PageHeader title="Analisi" sub={`Stime dai tuoi dati di potenza · ${entries.length} sessioni`} />

      <div className="lab-metrics">
        <Stat
          label="FTP"
          accent
          value={model.ftp}
          unit="W"
          sub={`${(model.ftp / model.weightKg).toFixed(2)} W/kg${model.ftpEstimated ? ` · dati ${model.ftpEstimated} W` : ""}`}
        />
        <Stat label="CP" level={model.confidence.cp} value={model.cp} unit="W" sub={`W' ${(model.wPrime / 1000).toFixed(1)} kJ`} />
        <Stat label="VO2max" level={model.confidence.vo2max} value={model.vo2max} unit="ml/kg/min" sub={`MAP ${model.mapWatts} W`} />
        <Stat label="LT1" level={model.confidence.lactate} value={model.lt1} unit="W" />
        <Stat label="LT2" level={model.confidence.lactate} value={model.lt2} unit="W" sub={`MLSS ${model.mlss} W`} />
        <Stat label="VLamax" level={model.confidence.vlamax} value={model.vlamax} unit="mmol/l/s" />
        <Stat label="FatMax" value={model.fatMax.watts} unit="W" sub={`${model.fatMax.fatGh} g/h di grassi`} />
        <Stat label="Pmax" value={model.pmax ?? "–"} unit="W" />
      </div>

      {model.warnings.length > 0 && (
        <Alert tone="warn">
          <ul className="lab-warnings">
            {model.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </Alert>
      )}

      {lactateChart && (
        <Card className="lab-chart">
          <CoachChart chart={lactateChart} height={300} />
        </Card>
      )}

      <div className="lab-grid">
        <Card
          title="Zone"
          actions={
            <div className="seg" role="group" aria-label="Tipo di zone">
              {zoneTabs.map((t) => (
                <button key={t.id} type="button" aria-pressed={view === t.id} onClick={() => setZoneView(t.id)}>
                  {t.label}
                </button>
              ))}
            </div>
          }
        >
          {view === "hr" && <p className="lab-note">LTHR {profile.lthr} bpm</p>}
          <ul className="lab-rows">
            {zoneRows.map((z) => (
              <li key={String(z.label)}>
                <span>
                  {z.label}
                  {z.note && <small>{z.note}</small>}
                </span>
                <strong className="num">{z.range}</strong>
              </li>
            ))}
          </ul>
        </Card>

        <Card title="Simulatore">
          <div className="lab-fields lab-fields--two">
            <label className="field">
              <span>Watt</span>
              <input type="number" inputMode="numeric" value={simWatts} onChange={(e) => setSimWatts(Math.max(30, Number(e.target.value) || 0))} />
            </label>
            <label className="field">
              <span>Minuti</span>
              <input type="number" inputMode="numeric" value={simMin} onChange={(e) => setSimMin(Math.max(1, Number(e.target.value) || 0))} />
            </label>
          </div>
          <ul className="lab-rows">
            <li>
              <span>% FTP</span>
              <strong className="num">{Math.round((simWatts / model.ftp) * 100)}%</strong>
            </li>
            <li>
              <span>
                Lattato stimato
                {simWatts > model.mlss && <small>sopra MLSS: accumulo</small>}
              </span>
              <strong className="num">{sim.lactate.toFixed(1)} mmol/l</strong>
            </li>
            <li>
              <span>Carboidrati ossidati</span>
              <strong className="num">{sim.sub.choGh} g/h</strong>
            </li>
            <li>
              <span>Grassi ossidati</span>
              <strong className="num">{sim.sub.fatGh} g/h</strong>
            </li>
            <li>
              <span>Spesa energetica</span>
              <strong className="num">{sim.sub.kcalH} kcal/h</strong>
            </li>
            <li>
              <span>Da assumere</span>
              <strong className="num">
                {sim.fuel.intakeGh ? `${sim.fuel.intakeGh} g/h CHO (${sim.fuel.totalIntake} g totali)` : "non necessario sotto 75'"}
                {sim.fuel.fluidsMlH ? ` · ${sim.fuel.fluidsMlH} ml/h liquidi` : ""}
                {sim.fuel.sodiumMgH ? ` · ${sim.fuel.sodiumMgH} mg/h sodio` : ""}
              </strong>
            </li>
            {simWatts > model.cp && (
              <li>
                <span>Tempo limite stimato</span>
                <strong className="num">{Math.round(model.wPrime / (simWatts - model.cp) / 6) / 10} min</strong>
              </li>
            )}
          </ul>
        </Card>
      </div>

      <Card title="Test del lattato">
        <div className="lab-fields">
          <label className="field">
            <span>Watt</span>
            <input type="number" inputMode="numeric" value={draft.watts} onChange={(e) => setDraft({ ...draft, watts: e.target.value })} />
          </label>
          <label className="field">
            <span>mmol/l</span>
            <input type="text" inputMode="decimal" value={draft.mmol} onChange={(e) => setDraft({ ...draft, mmol: e.target.value })} />
          </label>
          <label className="field">
            <span>FC</span>
            <input type="number" inputMode="numeric" value={draft.hr} onChange={(e) => setDraft({ ...draft, hr: e.target.value })} />
          </label>
          <label className="field">
            <span>Data</span>
            <input type="date" value={draft.date} onChange={(e) => setDraft({ ...draft, date: e.target.value })} />
          </label>
          <button type="button" className="btn btn--primary" disabled={saving} onClick={addPoint}>
            Aggiungi
          </button>
        </div>
        {tests.length > 0 && (
          <ul className="list">
            {tests.map((t, i) => (
              <li key={`${t.date}-${t.watts}-${i}`} className="list__item lab-test">
                <div className="list__main num">
                  <strong>
                    {t.watts} W · {t.mmol} mmol/l
                  </strong>
                  <span className="list__sub">
                    {t.date ?? "–"}
                    {t.hr ? ` · ${t.hr} bpm` : ""} · modello {lactateAfter(t.watts, 240, model.params).toFixed(1)}
                  </span>
                </div>
                <button
                  type="button"
                  className="icon-btn"
                  aria-label={`Togli il punto a ${t.watts} W`}
                  onClick={() => void persistTests(tests.filter((_, k) => k !== i))}
                >
                  ✕
                </button>
              </li>
            ))}
          </ul>
        )}
        {model.calibration && (
          <p className="lab-note">
            Calibrazione su {model.calibration.points} punti · errore medio {model.calibration.rmse} mmol/l
          </p>
        )}
        <details className="lab-more">
          <summary>Come fare il test</summary>
          <p>Step da 4' (+20–30 W), prelievo a fine step. Servono almeno 3 punti, idealmente da sotto LT1 a sopra LT2: la curva viene calibrata sui tuoi valori.</p>
        </details>
      </Card>
    </section>
  );
}
