/**
 * Banco di prova senza login né rullo: `npm run dev`, poi /world.html. Non entra in nessuna build.
 * Il "rullo finto" risponde ai comandi Tauri in memoria: si provano registrazione, ERG, record e maglie.
 */
import { useEffect, useState } from "react";
import ReactDOM from "react-dom/client";
import { WorldPage, type WorldChoice } from "../pages/WorldPage";
import { WorldRidePage } from "../pages/WorldRidePage";
import type { Telemetry, Workout } from "../types";
import "../styles/global.css";

const profile = { name: "Prova", heightCm: 175, weightKg: 70, ftpWatts: 230 };
const DOCS = "banco_amaralta";

const bench = window as unknown as {
  isTauri: boolean;
  __TAURI_INTERNALS__: { invoke: (cmd: string, args?: Record<string, unknown>) => Promise<unknown> };
  __rulloFinto: boolean;
  /** Watt del rullo finto, se non è in ERG. */
  __watts: number;
  __comandi: unknown[];
};

const docs = (): Record<string, unknown> => JSON.parse(localStorage.getItem(DOCS) ?? "{}");
let erg: number | null = null;
bench.isTauri = true;
bench.__rulloFinto = false;
bench.__watts = 210;
bench.__comandi = [];
bench.__TAURI_INTERNALS__ = {
  async invoke(cmd, args = {}) {
    if (cmd === "get_doc") return docs()[args.name as string] ?? null;
    if (cmd === "save_doc_cmd") {
      localStorage.setItem(DOCS, JSON.stringify({ ...docs(), [args.name as string]: args.value }));
      return null;
    }
    if (cmd === "list_calendar") return [];
    if (cmd === "get_personal_records") return null;
    if (cmd === "set_control_mode") erg = args.mode === "erg" ? (args.targetPower as number) : null;
    bench.__comandi.push([cmd, args]);
    if (cmd === "end_session") return { durationSecs: 60, sampleCount: 60 };
    return null;
  },
};

const WORKOUT: Workout = {
  id: "banco",
  name: "Soglia di prova",
  createdAt: "",
  updatedAt: "",
  blocks: [
    { type: "step", id: "a", kind: "warmup", durationSecs: 40, targetPctFtp: 60, label: "Riscaldamento" },
    {
      type: "repeat",
      id: "r",
      count: 2,
      steps: [
        { id: "i", kind: "interval", durationSecs: 60, targetPctFtp: 100 },
        { id: "o", kind: "recovery", durationSecs: 30, targetPctFtp: 50 },
      ],
    },
  ],
};

/** Un record sugli ultimi 5 km dello Stelvio, tenuto a 2,6 m/s. */
function fakeRecord() {
  const splits: [number, number][] = [];
  for (let m = 0; m <= 5000; m += 100) splits.push([m, m / 2.6]);
  const world_progress = { records: { "stelvio-5": { seconds: 5000 / 2.6, date: "2026-01-01T00:00:00.000Z", splits } } };
  localStorage.setItem(DOCS, JSON.stringify({ ...docs(), world_progress }));
  location.reload();
}

function Bench() {
  const [choice, setChoice] = useState<WorldChoice | null>(null);
  const [trainer, setTrainer] = useState(false);
  const [workout, setWorkout] = useState(false);
  const [telemetry, setTelemetry] = useState<Telemetry | null>(null);
  bench.__rulloFinto = trainer;

  useEffect(() => {
    if (!trainer) return;
    const id = window.setInterval(() => {
      const power = bench.__watts > 0 ? (erg ?? bench.__watts) : 0;
      setTelemetry({ timestampMs: Date.now(), power, cadence: power > 0 ? 86 : 0, heartRate: 142, speedKmh: 25 });
    }, 500);
    return () => window.clearInterval(id);
  }, [trainer]);

  if (!choice) {
    return (
      <main style={{ padding: 28 }}>
        <p style={{ display: "flex", gap: 16 }}>
          <label>
            <input type="checkbox" checked={trainer} onChange={(e) => setTrainer(e.target.checked)} /> Rullo finto
          </label>
          <label>
            <input type="checkbox" checked={workout} onChange={(e) => setWorkout(e.target.checked)} /> Allenamento finto
          </label>
          <button type="button" onClick={fakeRecord}>
            Record finto (Stelvio 5 km)
          </button>
          <button type="button" onClick={() => (localStorage.removeItem(DOCS), location.reload())}>
            Azzera
          </button>
        </p>
        <WorldPage
          connected={trainer}
          riderKg={70}
          workout={workout ? WORKOUT : null}
          onConnect={() => undefined}
          onStart={setChoice}
        />
      </main>
    );
  }
  return (
    <WorldRidePage
      choice={choice}
      connection={trainer ? { status: "connected", deviceId: "finto" } : { status: "disconnected" }}
      telemetry={telemetry}
      profile={profile}
      onExit={() => setChoice(null)}
      onSessionEnd={(summary, result) => {
        bench.__comandi.push(["fine", { summary, result }]);
        setChoice(null);
      }}
    />
  );
}

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(<Bench />);
