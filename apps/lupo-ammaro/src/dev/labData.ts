/** Dati finti del banco (dev/lab.tsx): socio, calendario, coach, sensori e un server che risponde in memoria. */
import { PRESET_WORKOUTS } from "../lib/presetWorkouts";

interface Options {
  web: boolean;
  screen: string;
  empty: boolean;
  trainer: boolean;
  memory: Map<string, string>;
}

function iso(offset: number): string {
  const d = new Date();
  d.setDate(d.getDate() + offset);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

const member = { id: 1, email: "prova@example.test", firstName: "Maria", lastName: "Prova", membershipStatus: "active" };

export function seed({ web, screen, empty, trainer, memory }: Options): void {
  const now = new Date().toISOString();
  const session = { token: "banco", expiresAt: "2099-01-01T00:00:00Z", member };
  const profile = { name: "Maria Prova", heightCm: 170, weightKg: 62, ftpWatts: 230, hrMax: 186, hrRest: 52 };
  const workouts = PRESET_WORKOUTS.map((w) => ({ ...w, id: `preset-${w.presetId}`, createdAt: now, updatedAt: now }));
  const series = Array.from({ length: 240 }, (_, i) => ({
    t: i * 15,
    power: Math.round(175 + 60 * Math.sin(i / 14) + (i % 7) * 4),
    hr: Math.round(138 + 14 * Math.sin(i / 30)),
    cadence: 85 + (i % 5),
  }));
  const outing = (offset: number, title: string, tss: number, extra: object = {}) => ({
    id: `u${-offset}`,
    date: iso(offset),
    entryType: "completed",
    title,
    durationSecs: 3600 + tss * 20,
    avgPower: 180 + (tss % 30),
    np: 195 + (tss % 30),
    maxPower: 640,
    tss,
    ifactor: 0.8,
    kj: tss * 9,
    avgHr: 141,
    series,
    ...extra,
  });
  const calendar = empty
    ? []
    : [
        { id: "p1", date: iso(0), entryType: "planned", title: "Sweet spot 3×12", workoutId: workouts[0]?.id, durationSecs: 3900, plannedTss: 72, sessionType: "sst", coachPlan: true },
        { id: "g1", date: iso(0), entryType: "planned", title: "Core e gambe", workoutId: "gym-1", sport: "strength", durationSecs: 1800 },
        { id: "p2", date: iso(2), entryType: "planned", title: "Fondo lungo", plannedTss: 110, durationSecs: 9000, sessionType: "z2" },
        outing(-1, "Giro del Ticino", 88, { sport: "ride", coachComment: "Buona tenuta: potenza costante fino in fondo e battito sotto controllo." }),
        outing(-3, "Ripetute VO2", 79, { sessionType: "vo2" }),
        outing(-6, "Fondo facile", 45, { sessionType: "z2" }),
        outing(-10, "Lungo collinare", 140, { sport: "gravel" }),
        outing(-15, "Soglia 2×20", 91, { sessionType: "threshold" }),
      ];
  const gymWorkouts = [
    {
      id: "gym-1",
      name: "Core e gambe",
      exercises: [
        { id: "a", name: "Squat", figure: "squat", sets: 3, reps: 10, restSecs: 60 },
        { id: "b", name: "Plank", figure: "plank", sets: 3, durationSecs: 40, restSecs: 30 },
      ],
      createdAt: now,
      updatedAt: now,
    },
  ];
  const coachMemory = empty
    ? null
    : {
        pains: [{ id: "d1", zone: "ginocchio", severity: 2, since: iso(-4), status: "active", updatedAt: now }],
        notes: [],
        morning: { date: iso(0), text: "Gambe riposate: oggi si può spingere sul medio-alto." },
        analyses: {
          u1: {
            entryId: "u1",
            analyzedAt: now,
            findings: [
              { code: "a", severity: "good", text: "Potenza costante: seconda metà uguale alla prima." },
              { code: "b", severity: "warn", text: "Cadenza bassa nelle salite lunghe." },
            ],
          },
        },
        updatedAt: now,
      };
  const lifeBlocks = empty ? [] : [{ id: "l1", label: "Riunione fino alle 19", date: iso(0), slot: "afternoon", kind: "busy", createdAt: now, updatedAt: now }];
  const docs: Record<string, unknown> = { gym_workouts: gymWorkouts, coach_memory: coachMemory, life_blocks: lifeBlocks };
  const auth = screen === "login" ? null : session;

  const api = (path: string): { status: number; body: unknown } => {
    const ok = (body: unknown) => ({ status: 200, body });
    if (path.endsWith("/login")) return ok(session);
    if (path.endsWith("/me")) return ok({ member });
    if (path.endsWith("/sync")) return ok({ calendar: [], workouts: [] });
    if (path.includes("/leaderboard")) {
      return ok({
        period: "week",
        entries: ["Maria Prova", "Anna Rossi", "Marco Bianchi", "Giulia Ferri"].map((n, i) => ({
          memberId: i + 1,
          firstName: n.split(" ")[0],
          lastName: n.split(" ")[1],
          sessions: 5 - i,
          durationSecs: 20000 - i * 3000,
          distanceM: 160000 - i * 25000,
          workKj: 4200 - i * 600,
          maxPower: 720 - i * 40,
          best20min: 235 - i * 8,
        })),
      });
    }
    if (path.endsWith("/coach/health")) return ok({ provider: "anthropic", model: "finto", activeModel: "finto", fallbackModel: null, ok: true, models: [], error: null });
    if (path.endsWith("/strava/status")) return ok({ connected: false, canRead: false, configured: false });
    return { status: 404, body: { detail: "Non disponibile nel banco." } };
  };

  const realFetch = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const url = new URL(input instanceof Request ? input.url : String(input), location.href);
    if (!url.pathname.startsWith("/api/")) return realFetch(input, init);
    const { status, body } = api(url.pathname);
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  };

  if (web) {
    const put = (k: string, v: unknown) => memory.set(k, JSON.stringify(v));
    if (auth) put("wattlab.auth", auth);
    put("wattlab.profile", profile);
    put("wattlab.calendar", calendar);
    put("wattlab.workouts", workouts.filter((w) => w.presetId === PRESET_WORKOUTS[0]?.presetId));
    for (const [name, value] of Object.entries(docs)) put(`wattlab.doc.${name}`, value);
    return;
  }

  // Desktop: finti comandi Tauri (archivio, rullo, sensori, eventi, rete).
  const callbacks = new Map<number, (e: unknown) => void>();
  const listeners = new Map<string, number[]>();
  let next = 1;
  const emit = (event: string, payload: unknown) =>
    listeners.get(event)?.forEach((id) => callbacks.get(id)?.({ event, id, payload }));
  const responses = new Map<number, { body: Uint8Array; sent: boolean; status: number; url: string }>();
  let telemetry = 0;
  const connectTrainer = () => {
    window.setTimeout(() => emit("connection-state", { status: "connected", deviceId: "finto", deviceName: "Rullo finto" }), 50);
    window.clearInterval(telemetry);
    telemetry = window.setInterval(
      () => emit("telemetry", { timestampMs: Date.now(), power: 205 + Math.round(Math.random() * 20), cadence: 88, heartRate: 142, speedKmh: 31 }),
      1000,
    );
  };
  const list = <T extends { id: string }>(items: T[], item: T) => {
    const saved = { ...item, id: item.id || crypto.randomUUID() };
    const i = items.findIndex((x) => x.id === saved.id);
    if (i >= 0) items[i] = saved;
    else items.push(saved);
    return saved;
  };

  async function invoke(cmd: string, args: Record<string, any> = {}): Promise<unknown> {
    switch (cmd) {
      case "plugin:event|listen":
        listeners.set(args.event, [...(listeners.get(args.event) ?? []), args.handler]);
        if (args.event === "telemetry" && trainer) connectTrainer();
        return args.handler;
      case "plugin:http|fetch": {
        const rid = next++;
        const { status, body } = api(new URL(args.clientConfig.url).pathname);
        responses.set(rid, { status, url: args.clientConfig.url, body: new TextEncoder().encode(JSON.stringify(body)), sent: false });
        return rid;
      }
      case "plugin:http|fetch_send": {
        const r = responses.get(args.rid)!;
        return { status: r.status, statusText: "", url: r.url, headers: [["content-type", "application/json"]], rid: args.rid };
      }
      case "plugin:http|fetch_read_body": {
        const r = responses.get(args.rid)!;
        if (r.sent) return [1];
        r.sent = true;
        return [...r.body, 0];
      }
      case "get_auth": return auth;
      case "get_profile": return profile;
      case "list_calendar": return [...calendar];
      case "save_calendar_entry": return list(calendar as any[], args.entry);
      case "list_workouts": return [...workouts];
      case "save_workout": return list(workouts as any[], args.workout);
      case "get_doc": return docs[args.name] ?? null;
      case "save_doc_cmd": docs[args.name] = args.value; return null;
      case "get_personal_records": return { bests: {}, maxDurationSecs: 0, maxDistanceM: 0, maxWorkKj: 0 };
      case "list_sensors":
        return {
          sensors: trainer ? [{ id: "fc", name: "Fascia cardio", status: "connected", kinds: ["hr"], battery: 80, heartRate: 142 }] : [],
          usePowerMeter: false,
          scanning: false,
        };
      case "start_scan":
        emit("connection-state", { status: "scanning" });
        window.setTimeout(() => emit("scan-result", { id: "finto", name: "Rullo finto", hasFtms: true }), 300);
        return null;
      case "stop_scan":
      case "disconnect_trainer":
        window.clearInterval(telemetry);
        emit("connection-state", { status: "disconnected" });
        return null;
      case "connect_trainer": connectTrainer(); return null;
      case "end_session": return { durationSecs: 3600, sampleCount: series.length, avgPower: 190, maxPower: 620 };
      case "get_last_session_samples": return series.map((p) => ({ timestampMs: p.t * 1000, power: p.power, heartRate: p.hr, cadence: p.cadence }));
      case "strava_get_status": return { connected: false, configured: false };
      default: return null;
    }
  }

  Object.assign(window, {
    isTauri: true,
    __TAURI_INTERNALS__: {
      metadata: { currentWindow: { label: "main" }, currentWebview: { label: "main", windowLabel: "main" } },
      invoke,
      transformCallback: (cb: (e: unknown) => void) => {
        const id = next++;
        callbacks.set(id, cb);
        return id;
      },
      unregisterCallback: (id: number) => callbacks.delete(id),
    },
    __TAURI_EVENT_PLUGIN_INTERNALS__: { unregisterListener: () => undefined },
  });
}
