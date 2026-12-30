import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ExerciseFigure } from "./ExerciseFigure";
import { listCalendar, saveCalendarEntry, todayIso } from "../hooks/useStorage";
import { openExternalUrl } from "../lib/amaroAuth";
import { videoSearchUrl } from "../lib/gymLibrary";
import { GYM_SPORT, exerciseDose, hasLoad, gymPlannedTss, saveGymWorkout } from "../lib/gymStore";
import type { CalendarEntry, GymExercise, GymWorkout } from "../types";

// Sessione guidata: Play → conto alla rovescia → serie → recupero a tempo → serie successiva.
// Le serie a ripetizioni si chiudono con un tocco, quelle a tempo da sole.

const PREP_SECS = 10;
const SIDE_SWITCH_SECS = 5;
const SESSION_KEY = "lupo.gym.session";
const VOICE_KEY = "lupo.gym.voice";

type Phase = "ready" | "prep" | "work" | "rest" | "finished";

interface Item {
  ex: number;
  set: number;
  /** 1 = primo lato, 2 = secondo lato (solo serie a tempo per lato) */
  side?: 1 | 2;
}

interface SetLog {
  done: boolean;
  reps?: number;
  durationSecs?: number;
  loadKg?: number;
}

interface State {
  phase: Phase;
  idx: number;
  /** Scadenza della fase a tempo (ms epoch); null = si aspetta il tocco */
  endsAt: number | null;
  /** Secondi rimasti quando è in pausa */
  pausedLeft: number | null;
  logs: Record<string, SetLog>;
  /** Carico e ripetizioni cambiati durante la seduta, per esercizio */
  tweaks: Record<number, { loadKg?: number; reps?: number }>;
  startedAt: number;
}

export interface SavedGymSession {
  workoutId: string;
  entryId?: string;
  idx: number;
  logs: Record<string, SetLog>;
  tweaks: Record<number, { loadKg?: number; reps?: number }>;
  startedAt: number;
}

export function loadSavedGymSession(): SavedGymSession | null {
  try {
    const raw = localStorage.getItem(SESSION_KEY);
    const s = raw ? (JSON.parse(raw) as SavedGymSession) : null;
    // Una seduta lasciata a metà da più di 12 ore non si riprende.
    return s && s.workoutId && Date.now() - s.startedAt < 12 * 3600 * 1000 ? s : null;
  } catch {
    return null;
  }
}

export function clearSavedGymSession(): void {
  localStorage.removeItem(SESSION_KEY);
}

function buildItems(workout: GymWorkout): Item[] {
  const out: Item[] = [];
  workout.exercises.forEach((e, ex) => {
    for (let set = 1; set <= e.sets; set += 1) {
      if (e.durationSecs && e.perSide) out.push({ ex, set, side: 1 }, { ex, set, side: 2 });
      else out.push({ ex, set });
    }
  });
  return out;
}

const logKey = (it: Item) => `${it.ex}:${it.set}`;

let audioCtx: AudioContext | null = null;

function beep(freq: number, ms: number) {
  try {
    audioCtx ??= new AudioContext();
    if (audioCtx.state === "suspended") void audioCtx.resume();
    const osc = audioCtx.createOscillator();
    const gain = audioCtx.createGain();
    osc.frequency.value = freq;
    gain.gain.setValueAtTime(0.25, audioCtx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + ms / 1000);
    osc.connect(gain).connect(audioCtx.destination);
    osc.start();
    osc.stop(audioCtx.currentTime + ms / 1000);
  } catch {
    // niente audio: la seduta va avanti lo stesso
  }
}

function say(text: string, enabled: boolean) {
  if (!enabled || typeof speechSynthesis === "undefined") return;
  try {
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text);
    u.lang = "it-IT";
    u.rate = 1.05;
    speechSynthesis.speak(u);
  } catch {
    // voce non disponibile
  }
}

function clock(secs: number): string {
  const s = Math.max(0, Math.round(secs));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

interface Props {
  workout: GymWorkout;
  plannedEntry?: CalendarEntry;
  resume?: SavedGymSession | null;
  onExit: () => void;
  onSaved: (entry: CalendarEntry) => void;
}

export function GymPlayer({ workout, plannedEntry, resume, onExit, onSaved }: Props) {
  const items = useMemo(() => buildItems(workout), [workout]);
  const [st, setSt] = useState<State>(() => ({
    phase: "ready",
    idx: Math.min(resume?.idx ?? 0, Math.max(0, items.length - 1)),
    endsAt: null,
    pausedLeft: null,
    logs: resume?.logs ?? {},
    tweaks: resume?.tweaks ?? {},
    startedAt: resume?.startedAt ?? 0,
  }));
  const stRef = useRef(st);
  stRef.current = st;
  const [left, setLeft] = useState(0);
  const [voice, setVoice] = useState(() => localStorage.getItem(VOICE_KEY) !== "0");
  const voiceRef = useRef(voice);
  voiceRef.current = voice;
  const [showList, setShowList] = useState(false);
  const [rpe, setRpe] = useState(6);
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [finishedSecs, setFinishedSecs] = useState(0);
  const lastBeep = useRef(-1);

  const item = items[st.idx];
  const exercise = workout.exercises[item?.ex ?? 0];

  const current = useCallback(
    (ex: number, s: State = stRef.current): GymExercise => {
      const base = workout.exercises[ex];
      const t = s.tweaks[ex];
      return t ? { ...base, loadKg: t.loadKg ?? base.loadKg, reps: t.reps ?? base.reps } : base;
    },
    [workout],
  );

  const announce = useCallback(
    (it: Item, lead: string) => {
      const e = current(it.ex);
      const amount = e.durationSecs ? `${e.durationSecs} secondi` : `${e.reps ?? 10} ripetizioni`;
      const side = it.side ? (it.side === 1 ? ", primo lato" : ", secondo lato") : e.perSide ? " per lato" : "";
      const load = e.loadKg ? `, ${String(e.loadKg).replace(".", " virgola ")} chili` : "";
      say(`${lead}${e.name}, serie ${it.set} di ${e.sets}: ${amount}${side}${load}.`, voiceRef.current);
    },
    [current],
  );

  /** Fa partire il lavoro della voce `idx`: a tempo parte il conto, a ripetizioni aspetta il tocco. */
  const beginWork = useCallback(
    (s: State, idx: number): State => {
      const e = current(items[idx].ex, s);
      return { ...s, phase: "work", idx, endsAt: e.durationSecs ? Date.now() + e.durationSecs * 1000 : null, pausedLeft: null };
    },
    [current, items],
  );

  const beginPrep = useCallback(
    (s: State, idx: number, secs: number, lead: string): State => {
      announce(items[idx], lead);
      return { ...s, phase: "prep", idx, endsAt: Date.now() + secs * 1000, pausedLeft: null, startedAt: s.startedAt || Date.now() };
    },
    [announce, items],
  );

  /** Chiude la serie in corso e passa a recupero, cambio lato o fine. */
  const completeWork = useCallback(
    (s: State): State => {
      const it = items[s.idx];
      const e = current(it.ex, s);
      const next = items[s.idx + 1];
      if (it.side === 1 && next) return beginPrep(s, s.idx + 1, SIDE_SWITCH_SECS, "Cambia lato. ");
      const logs = { ...s.logs, [logKey(it)]: { done: true, reps: e.durationSecs ? undefined : e.reps, durationSecs: e.durationSecs, loadKg: e.loadKg } };
      if (!next) {
        say("Seduta finita. Ottimo lavoro.", voiceRef.current);
        return { ...s, logs, phase: "finished", endsAt: null, pausedLeft: null };
      }
      if (e.restSecs <= 0) {
        announce(next, "");
        return beginWork({ ...s, logs }, s.idx + 1);
      }
      const ne = current(next.ex, s);
      say(next.ex !== it.ex ? `Recupero. Poi ${ne.name}.` : "Recupero.", voiceRef.current);
      return { ...s, logs, phase: "rest", endsAt: Date.now() + e.restSecs * 1000, pausedLeft: null };
    },
    [announce, beginPrep, beginWork, current, items],
  );

  const onTimerEnd = useCallback(
    (s: State): State => {
      beep(1320, 450);
      if (navigator.vibrate) navigator.vibrate(300);
      if (s.phase === "prep") {
        say("Via!", voiceRef.current);
        return beginWork(s, s.idx);
      }
      if (s.phase === "work") return completeWork(s);
      if (s.phase === "rest") {
        announce(items[s.idx + 1], "");
        return beginWork(s, s.idx + 1);
      }
      return s;
    },
    [announce, beginWork, completeWork, items],
  );

  useEffect(() => {
    const timer = setInterval(() => {
      const s = stRef.current;
      if (s.endsAt == null) {
        if (s.pausedLeft != null) setLeft(s.pausedLeft);
        return;
      }
      const remaining = Math.ceil((s.endsAt - Date.now()) / 1000);
      setLeft(Math.max(0, remaining));
      if (remaining <= 0) {
        lastBeep.current = -1;
        setSt(onTimerEnd(s));
      } else if (remaining <= 3 && lastBeep.current !== remaining) {
        lastBeep.current = remaining;
        beep(880, 120);
      }
    }, 200);
    return () => clearInterval(timer);
  }, [onTimerEnd]);

  // Schermo acceso durante la seduta (telefono appoggiato sulla panca).
  useEffect(() => {
    let lock: { release: () => Promise<void> } | null = null;
    const nav = navigator as Navigator & { wakeLock?: { request: (t: "screen") => Promise<{ release: () => Promise<void> }> } };
    const acquire = () => {
      if (document.visibilityState === "visible") void nav.wakeLock?.request("screen").then((l) => (lock = l)).catch(() => undefined);
    };
    acquire();
    document.addEventListener("visibilitychange", acquire);
    return () => {
      document.removeEventListener("visibilitychange", acquire);
      void lock?.release().catch(() => undefined);
      if (typeof speechSynthesis !== "undefined") speechSynthesis.cancel();
    };
  }, []);

  // Salva l'avanzamento: se si cambia pagina o si ricarica, la seduta si riprende.
  useEffect(() => {
    if (st.phase === "ready" && !st.startedAt) return;
    if (st.phase === "finished") return;
    const saved: SavedGymSession = {
      workoutId: workout.id,
      entryId: plannedEntry?.id,
      idx: st.idx,
      logs: st.logs,
      tweaks: st.tweaks,
      startedAt: st.startedAt,
    };
    localStorage.setItem(SESSION_KEY, JSON.stringify(saved));
  }, [st, workout.id, plannedEntry?.id]);

  useEffect(() => {
    if (st.phase === "finished" && !finishedSecs) {
      setFinishedSecs(Math.max(60, Math.min(4 * 3600, Math.round((Date.now() - st.startedAt) / 1000))));
    }
  }, [st.phase, st.startedAt, finishedSecs]);

  const paused = st.pausedLeft != null;
  const waitingTap = st.phase === "work" && st.endsAt == null && !paused;

  function play() {
    beep(660, 80);
    setSt((s) => beginPrep(s, s.idx, PREP_SECS, s.startedAt ? "Riprendiamo. " : "Preparati. "));
  }

  function togglePause() {
    setSt((s) => {
      if (s.pausedLeft != null) return { ...s, endsAt: Date.now() + s.pausedLeft * 1000, pausedLeft: null };
      if (s.endsAt == null) return s;
      return { ...s, pausedLeft: Math.max(1, Math.ceil((s.endsAt - Date.now()) / 1000)), endsAt: null };
    });
  }

  function goTo(idx: number) {
    if (idx < 0 || idx >= items.length) return;
    lastBeep.current = -1;
    setSt((s) => {
      const e = current(items[idx].ex, s);
      const base = { ...s, startedAt: s.startedAt || Date.now() };
      if (e.durationSecs) return beginPrep(base, idx, SIDE_SWITCH_SECS, "");
      announce(items[idx], "");
      return beginWork(base, idx);
    });
    setShowList(false);
  }

  function skip() {
    setSt((s) => {
      if (s.phase === "rest") {
        announce(items[s.idx + 1], "");
        return beginWork(s, s.idx + 1);
      }
      if (s.phase === "prep") return beginWork(s, s.idx);
      return s;
    });
  }

  function tweak(field: "loadKg" | "reps", delta: number) {
    setSt((s) => {
      const e = current(item.ex, s);
      const value = Math.max(field === "reps" ? 1 : 0, (e[field] ?? 0) + delta);
      return { ...s, tweaks: { ...s.tweaks, [item.ex]: { ...s.tweaks[item.ex], [field]: value || undefined } } };
    });
  }

  function toggleSet(ex: number, set: number) {
    setSt((s) => {
      const key = `${ex}:${set}`;
      const e = current(ex, s);
      const done = !s.logs[key]?.done;
      return { ...s, logs: { ...s.logs, [key]: { done, reps: e.durationSecs ? undefined : e.reps, durationSecs: e.durationSecs, loadKg: e.loadKg } } };
    });
  }

  const totalSets = workout.exercises.reduce((n, e) => n + e.sets, 0);
  const doneSets = Object.values(st.logs).filter((l) => l.done).length;
  const volumeKg = Math.round(
    Object.entries(st.logs).reduce((sum, [key, l]) => {
      if (!l.done || !l.loadKg || !l.reps) return sum;
      const e = workout.exercises[Number(key.split(":")[0])];
      return sum + l.loadKg * l.reps * (e?.perSide ? 2 : 1);
    }, 0),
  );

  async function save() {
    setSaving(true);
    try {
      const today = todayIso();
      const calendar = await listCalendar().catch(() => []);
      const planned =
        calendar.find((e) => e.id === plannedEntry?.id && e.entryType === "planned") ??
        calendar.find((e) => e.entryType === "planned" && e.date === today && e.sport === GYM_SPORT && e.workoutId === workout.id);
      const lines = workout.exercises
        .map((_, ex) => {
          const e = current(ex);
          const n = Array.from({ length: e.sets }, (_x, i) => st.logs[`${ex}:${i + 1}`]).filter((l) => l?.done).length;
          return n > 0 ? `${e.name} ${exerciseDose({ ...e, sets: n })}` : null;
        })
        .filter(Boolean);
      const durationSecs = finishedSecs || 60;
      const entry = await saveCalendarEntry({
        id: "",
        date: today,
        entryType: "completed",
        title: workout.name,
        workoutId: workout.id,
        sport: GYM_SPORT,
        durationSecs,
        rpe,
        feel: note.trim() || undefined,
        notes: `${doneSets}/${totalSets} serie${volumeKg ? ` · ${volumeKg} kg sollevati` : ""} · ${lines.join(" · ")}`.slice(0, 600),
        plannedEntryId: planned?.id,
        plannedTss: planned?.plannedTss ?? gymPlannedTss(durationSecs),
        compliance: totalSets ? Math.round((doneSets / totalSets) * 100) : undefined,
      });
      // I carichi usati oggi diventano quelli proposti la prossima volta.
      if (Object.keys(st.tweaks).length > 0) {
        await saveGymWorkout({ ...workout, exercises: workout.exercises.map((_, ex) => current(ex)) });
      }
      clearSavedGymSession();
      onSaved(entry);
    } finally {
      setSaving(false);
    }
  }

  if (!item || !exercise) {
    return (
      <div className="card">
        <p className="muted-copy">Questa scheda non ha esercizi.</p>
        <button type="button" className="btn btn--ghost" onClick={onExit}>
          Indietro
        </button>
      </div>
    );
  }

  if (st.phase === "finished") {
    return (
      <div className="card gym-player gym-player--finished">
        <div>
          <h2>Seduta finita</h2>
          <p className="muted-copy">{workout.name}</p>
        </div>
        <div className="gym-finish-stats num">
          <div>
            <strong>
              {doneSets}/{totalSets}
            </strong>
            <span>serie</span>
          </div>
          <div>
            <strong>{Math.round(finishedSecs / 60)}′</strong>
            <span>durata</span>
          </div>
          {volumeKg > 0 && (
            <div>
              <strong>{volumeKg}</strong>
              <span>kg sollevati</span>
            </div>
          )}
        </div>
        <p className="gym-label" id="gym-rpe">
          Quanto è stata dura? 1 facile, 10 massimo
        </p>
        <div className="gym-rpe num" role="group" aria-labelledby="gym-rpe">
          {Array.from({ length: 10 }, (_, i) => i + 1).map((n) => (
            <button
              key={n}
              type="button"
              className={`gym-rpe__btn${rpe === n ? " gym-rpe__btn--on" : ""}`}
              aria-pressed={rpe === n}
              onClick={() => setRpe(n)}
            >
              {n}
            </button>
          ))}
        </div>
        <label className="field">
          <span>Note (facoltative)</span>
          <input type="text" value={note} placeholder="Es. squat pesante, ginocchio ok" onChange={(e) => setNote(e.target.value)} />
        </label>
        <div className="gym-player__actions">
          <button type="button" className="btn btn--primary btn--large" disabled={saving} onClick={() => void save()}>
            {saving ? "Salvo…" : "Salva nel calendario"}
          </button>
          <button
            type="button"
            className="btn btn--ghost btn--large"
            onClick={() => {
              clearSavedGymSession();
              onExit();
            }}
          >
            Esci senza salvare
          </button>
        </div>
      </div>
    );
  }

  const e = current(item.ex);
  const next = items[st.idx + 1];
  const upcoming = st.phase === "rest" && next ? current(next.ex) : null;
  const shown = upcoming ?? e;
  const shownItem = upcoming && next ? next : item;
  const timed = st.endsAt != null || paused;
  const phaseLabel =
    st.phase === "ready" ? (st.startedAt ? "In pausa" : "Pronto?") : st.phase === "prep" ? "Preparati" : st.phase === "rest" ? "Recupero" : "Lavoro";
  const sideLabel = shownItem.side ? (shownItem.side === 1 ? " · primo lato" : " · secondo lato") : shown.perSide ? " per lato" : "";

  return (
    <div className={`card gym-player gym-player--${st.phase}`}>
      <div className="gym-player__top">
        <button type="button" className="btn btn--ghost btn--small" onClick={onExit}>
          ← Esci
        </button>
        <span className="gym-player__progress num">
          {doneSets}/{totalSets} serie
        </span>
        <button
          type="button"
          className={`btn btn--ghost btn--small${voice ? " btn--active" : ""}`}
          aria-pressed={voice}
          onClick={() => {
            const v = !voice;
            setVoice(v);
            localStorage.setItem(VOICE_KEY, v ? "1" : "0");
            if (!v && typeof speechSynthesis !== "undefined") speechSynthesis.cancel();
          }}
        >
          Voce {voice ? "sì" : "no"}
        </button>
      </div>
      <div className="gym-player__bar">
        <i style={{ width: `${(doneSets / Math.max(1, totalSets)) * 100}%` }} />
      </div>

      <p className="gym-player__phase">
        {phaseLabel}
        {upcoming ? ", poi" : ""}
      </p>
      <h2 className="gym-player__name">{shown.name}</h2>
      <p className="gym-player__set num">
        Serie {shownItem.set} di {shown.sets} · {shown.durationSecs ? `${shown.durationSecs}″` : `${shown.reps ?? 10} ripetizioni`}
        {sideLabel}
        {shown.loadKg ? ` · ${shown.loadKg} kg` : shown.loadNote ? ` · ${shown.loadNote}` : ""}
      </p>

      <div className="gym-player__stage">
        <ExerciseFigure figure={shown.figure} loaded={hasLoad(shown)} size={180} still={st.phase === "rest"} />
        {timed ? (
          <div className={`gym-player__clock num${left <= 3 && !paused ? " gym-player__clock--hot" : ""}`}>{clock(left)}</div>
        ) : waitingTap ? (
          <div className="gym-player__clock gym-player__clock--reps num">{e.reps ?? 10}×</div>
        ) : null}
      </div>

      {st.phase === "ready" && (
        <button type="button" className="btn btn--primary gym-player__main" onClick={play}>
          {st.startedAt ? "Riprendi" : "Inizia"}
        </button>
      )}
      {waitingTap && (
        <button type="button" className="btn btn--primary gym-player__main" onClick={() => setSt((s) => completeWork(s))}>
          Serie fatta
        </button>
      )}
      {timed && (
        <div className="gym-player__actions">
          <button type="button" className="btn btn--primary" onClick={togglePause}>
            {paused ? "Riprendi" : "Pausa"}
          </button>
          {st.phase === "rest" && (
            <button type="button" className="btn btn--ghost" onClick={() => setSt((s) => (s.endsAt ? { ...s, endsAt: s.endsAt + 15000 } : s))}>
              +15″
            </button>
          )}
          {st.phase !== "work" && (
            <button type="button" className="btn btn--ghost" onClick={skip}>
              Salta l'attesa
            </button>
          )}
          {st.phase === "work" && (
            <button type="button" className="btn btn--ghost" onClick={() => setSt((s) => completeWork(s))}>
              Fatta
            </button>
          )}
        </div>
      )}

      {st.phase !== "rest" && (
        <div className="gym-tweaks num">
          {!e.durationSecs && (
            <div className="gym-stepper">
              <button type="button" onClick={() => tweak("reps", -1)} aria-label="Meno ripetizioni">−</button>
              <span>{e.reps ?? 10} rip.</span>
              <button type="button" onClick={() => tweak("reps", 1)} aria-label="Più ripetizioni">+</button>
            </div>
          )}
          <div className="gym-stepper">
            <button type="button" onClick={() => tweak("loadKg", -2.5)} aria-label="Meno carico">−</button>
            <span>{e.loadKg ? `${e.loadKg} kg` : e.loadNote ?? "senza carico"}</span>
            <button type="button" onClick={() => tweak("loadKg", 2.5)} aria-label="Più carico">+</button>
          </div>
        </div>
      )}

      {shown.description && <p className="gym-player__how">{shown.description}</p>}
      <div className="gym-player__links">
        <button type="button" className="btn btn--ghost btn--small" onClick={() => void openExternalUrl(shown.videoUrl ?? videoSearchUrl(shown.name))}>
          {shown.videoUrl ? "Guarda il video" : "Cerca un video"}
        </button>
        <button type="button" className="btn btn--ghost btn--small" aria-expanded={showList} onClick={() => setShowList((v) => !v)}>
          {showList ? "Nascondi la scheda" : "Tutta la scheda"}
        </button>
      </div>

      <div className="gym-player__nav">
        <button type="button" className="btn btn--ghost btn--small" disabled={st.idx === 0} onClick={() => goTo(st.idx - 1)}>
          ‹ Precedente
        </button>
        <button type="button" className="btn btn--ghost btn--small" disabled={!next} onClick={() => goTo(st.idx + 1)}>
          Successiva ›
        </button>
        <button type="button" className="btn btn--ghost btn--small" onClick={() => setSt((s) => ({ ...s, phase: "finished", endsAt: null, pausedLeft: null, startedAt: s.startedAt || Date.now() }))}>
          Termina
        </button>
      </div>

      {showList && (
        <ol className="gym-checklist num">
          {workout.exercises.map((_, ex) => {
            const ce = current(ex);
            const firstIdx = items.findIndex((it) => it.ex === ex && !st.logs[logKey(it)]?.done);
            return (
              <li key={ce.id} className={ex === item.ex ? "gym-checklist__row gym-checklist__row--current" : "gym-checklist__row"}>
                <button type="button" className="gym-checklist__name" onClick={() => goTo(firstIdx >= 0 ? firstIdx : items.findIndex((it) => it.ex === ex))}>
                  <strong>{ce.name}</strong>
                  <span>{exerciseDose(ce)}</span>
                </button>
                <div className="gym-checklist__sets">
                  {Array.from({ length: ce.sets }, (_x, i) => i + 1).map((set) => (
                    <button
                      key={set}
                      type="button"
                      className={`gym-check${st.logs[`${ex}:${set}`]?.done ? " gym-check--on" : ""}`}
                      aria-label={`Serie ${set}`}
                      onClick={() => toggleSet(ex, set)}
                    >
                      {st.logs[`${ex}:${set}`]?.done ? "✓" : set}
                    </button>
                  ))}
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}
