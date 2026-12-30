/**
 * Pedalare insieme in Amaralta: preferenza e chiamate al server.
 * Con la scelta spenta chi usa questo file non deve chiamare niente (tranne le cancellazioni).
 * Si importa solo da src/world e src/pages/World*: la build web non include il mondo.
 */
import { nextDelay, TIMEOUT_MS } from "../../shared/engine/worldTogether.mjs";
import { amaroJson } from "./amaroAuth";

export interface MemberPresence {
  id: string;
  name: string;
  positionM: number;
  speedMs: number;
  jersey: string;
  ageS: number;
}

/** Un socio visto dalla pagina dei percorsi. */
export interface OnlineMember extends MemberPresence {
  road: string;
}

export interface MyPresence {
  /** La strada, non il percorso: chi fa solo il finale incontra chi la fa intera. */
  road: string;
  /** Metri dall'inizio della strada. */
  positionM: number;
  speedMs: number;
  jersey: string;
}

export interface TimeEntry {
  name: string;
  seconds: number;
  date: string;
  me: boolean;
}

const PREF = "lupo_world_together";
const BASE = "/api/wattlab/world";

/** Spenta finché non la si accende. */
export function loadTogether(): boolean {
  try {
    return localStorage.getItem(PREF) === "1";
  } catch {
    return false;
  }
}

export function saveTogether(on: boolean): void {
  try {
    localStorage.setItem(PREF, on ? "1" : "0");
  } catch {
    // senza memoria locale resta spenta alla prossima apertura
  }
}

/** Il banco di prova (src/world/dev.tsx) lo sostituisce con un server finto. */
export const transport: { json: <T>(path: string, init?: RequestInit) => Promise<T> } = { json: amaroJson };

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const abort = new AbortController();
  let timer = 0;
  const late = new Promise<never>((_, reject) => {
    timer = window.setTimeout(() => {
      abort.abort();
      reject(new Error("Il server non risponde."));
    }, TIMEOUT_MS);
  });
  try {
    return await Promise.race([transport.json<T>(path, { ...init, signal: abort.signal }), late]);
  } finally {
    window.clearTimeout(timer);
  }
}

/** Le chiamate di presenza vanno in fila: mai due insieme, e la cancellazione arriva per ultima. */
let queue: Promise<unknown> = Promise.resolve();

function queued<T>(job: () => Promise<T>): Promise<T> {
  const run = queue.then(job);
  queue = run.catch(() => undefined);
  return run;
}

export function leavePresence(): Promise<void> {
  return queued(() => call(`${BASE}/presence`, { method: "DELETE" })).then(
    () => undefined,
    // se non arriva, sul server scade da sola dopo 15 s
    () => undefined,
  );
}

/** Si fa presente ogni 3 s e riceve gli altri sulla stessa strada. Torna la funzione che smette e si cancella. */
export function startPresence(link: {
  read: () => MyPresence | null;
  onRiders: (riders: MemberPresence[]) => void;
  onReach: (reachable: boolean) => void;
}): () => void {
  let stopped = false;
  let timer = 0;
  let failures = 0;
  const tick = async () => {
    const started = performance.now();
    try {
      const res = await queued(async () => {
        const me = stopped ? null : link.read();
        return me ? call<{ riders?: MemberPresence[] }>(`${BASE}/presence`, { method: "POST", body: JSON.stringify(me) }) : null;
      });
      if (stopped) return;
      if (res) {
        failures = 0;
        link.onReach(true);
        link.onRiders(res.riders ?? []);
      }
    } catch {
      if (stopped) return;
      failures += 1;
      // un giro perso non è una notizia: si avvisa dal secondo di fila
      link.onReach(failures < 2);
    }
    timer = window.setTimeout(() => void tick(), Math.max(500, nextDelay(failures) - (performance.now() - started)));
  };
  void tick();
  return () => {
    stopped = true;
    window.clearTimeout(timer);
    void leavePresence();
  };
}

/** Chi sta pedalando adesso, su tutte le strade. */
export async function fetchOnline(): Promise<OnlineMember[]> {
  return (await call<{ riders?: OnlineMember[] }>(`${BASE}/online`)).riders ?? [];
}

export async function submitTime(routeId: string, seconds: number): Promise<void> {
  await call(`${BASE}/times`, { method: "POST", body: JSON.stringify({ routeId, seconds }) });
}

export async function fetchTimes(routeId: string): Promise<TimeEntry[]> {
  return (await call<{ entries?: TimeEntry[] }>(`${BASE}/times/${encodeURIComponent(routeId)}`)).entries ?? [];
}

export async function deleteTimes(): Promise<void> {
  await call(`${BASE}/times`, { method: "DELETE" });
}
