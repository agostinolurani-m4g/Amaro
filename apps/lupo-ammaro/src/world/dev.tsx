/**
 * Banco di prova senza login né rullo: `npm run dev`, poi /world.html. Non entra in nessuna build.
 * Il "rullo finto" risponde ai comandi Tauri in memoria: si provano registrazione, ERG, record e maglie.
 */
import { useEffect, useState } from "react";
import ReactDOM from "react-dom/client";
import { WorldPage, type WorldChoice } from "../pages/WorldPage";
import { WorldRidePage } from "../pages/WorldRidePage";
import { transport } from "../lib/worldTogether";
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

/**
 * Server finto di "pedalare insieme": risposte con ritardi, un giro perso ogni tanto, velocità variabile,
 * un socio che sparisce dopo 40 s e, a richiesta, la rete assente.
 */
const fake = { riders: 12, offline: false, close: true, calls: 0, log: [] as unknown[][] };
(window as unknown as { __soci: typeof fake }).__soci = fake;
const NAMES = ["Anna R.", "Marco B.", "Giulia F.", "Pippo C.", "Piga M.", "Luca T.", "Sara V.", "Davide L.", "Elena P.", "Franco S.", "Marta G.", "Nico D."];
const JERSEY_IDS = ["amaro", "stelvio", "gavia", "fiandre", "salite", "everest", "costanza"];
const times: { name: string; seconds: number; date: string; me: boolean }[] = [];
let mine: number | null = null;
let origin: { m: number; at: number; road: string } | null = null;

transport.json = async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
  const method = init.method ?? "GET";
  const body = init.body ? (JSON.parse(String(init.body)) as { road?: string; positionM?: number; seconds?: number }) : {};
  fake.log.push([Math.round(performance.now()), method, path, body]);
  await new Promise((r) => setTimeout(r, 100 + Math.random() * 1200));
  if (fake.offline) throw new TypeError("rete assente (finta)");
  fake.calls += 1;
  const reply = (data: unknown) => data as T;
  if (path.endsWith("/presence") && method === "DELETE") return reply(undefined);
  if (path.endsWith("/presence")) {
    if (fake.calls % 7 === 0) throw new TypeError("giro perso (finto)");
    const now = performance.now() / 1000;
    const at = body.positionM ?? 0;
    if (!origin || origin.road !== body.road) origin = { m: at, at: now, road: body.road ?? "" };
    const t = now - origin.at;
    const riders = NAMES.slice(0, fake.riders)
      .map((name, i) => {
        const offset = [8, -6, 3, 25, 1, -20, 40, 60, -45, 90, 150, 260][i];
        const pace = 3.4 + (i % 5) * 0.25;
        const wave = Math.sin(t / 7 + i);
        // "vicini": restano attorno al ciclista (serve per misurare i fotogrammi)
        const position = fake.close ? at + offset + wave * 4 : origin!.m + offset + pace * t + wave * 5;
        const speed = Math.max(0, (fake.close ? 3.5 : pace) + Math.cos(t / 7 + i) * 0.8);
        const ageS = Math.random() * 2;
        return { id: `s${i}`, name, jersey: JERSEY_IDS[i % JERSEY_IDS.length], positionM: Math.max(0, position - speed * ageS), speedMs: speed, ageS };
      })
      // il terzo sparisce dopo 40 s
      .filter((r) => !(r.id === "s2" && t > 40));
    return reply({ riders });
  }
  if (path.endsWith("/online")) {
    const t = performance.now() / 1000;
    const at = (i: number, road: string, m: number, speedMs: number) => ({ id: `s${i}`, name: NAMES[i], road, positionM: m, speedMs, jersey: JERSEY_IDS[i], ageS: 1 });
    // il primo si muove davvero: chi lo raggiunge deve trovarlo più avanti
    return reply({ riders: [at(0, "stelvio-bormio", 12_000 + t * 4, 4), at(1, "stelvio-bormio", 21_050, 3), at(2, "cancano", 4200, 0)] });
  }
  if (path.endsWith("/times") && method === "POST") {
    mine = body.seconds ?? null;
    return reply(undefined);
  }
  if (path.endsWith("/times") && method === "DELETE") {
    mine = null;
    times.length = 0;
    return reply(undefined);
  }
  const route = path.split("/").pop()!;
  const base = route.startsWith("stelvio-bormio") ? 4900 : route === "paterberg" ? 70 : 1500;
  const rows = NAMES.slice(0, 11).map((name, i) => ({ name, seconds: base * (1 + i * 0.04), date: "2026-11-02T10:00:00Z", me: false }));
  if (mine != null) rows.push({ name: "Prova P.", seconds: mine, date: new Date().toISOString(), me: true });
  else if (route.startsWith("stelvio")) rows.push({ name: "Prova P.", seconds: base * 1.09, date: "2026-10-01T10:00:00Z", me: true });
  return reply({ entries: rows.sort((a, b) => a.seconds - b.seconds) });
};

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
          <label>
            <input type="checkbox" defaultChecked onChange={(e) => (fake.close = e.target.checked)} /> Soci vicini
          </label>
          <label>
            <input type="checkbox" onChange={(e) => (fake.offline = e.target.checked)} /> Rete assente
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
