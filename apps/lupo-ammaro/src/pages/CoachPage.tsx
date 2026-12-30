import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { buildCoachContext, chatWithCoach, fetchCoachAdjust, fetchCoachHealth, streamCoachChat } from "../hooks/useCoach";
import { getProfile, listCalendar, listWorkouts, saveWorkout, todayIso } from "../hooks/useStorage";
import {
  applyCoachPlan,
  applyCoachResponse,
  applyPlanPatch,
  briefingArtifacts,
  ensureWeeklyReview,
  modelFromContext,
  type AthleteModel,
} from "../lib/coachBriefing";
import { adjustPlanByRules, calendarToPlanSessions } from "../lib/coachPlanAdjust";
import { clearedChat, loadChatMessages, newMessage, saveChatMessages, type ChatMessage } from "../lib/chatStore";
import { saveLifeBlock, upsertLifeBlockFromMessage } from "../lib/lifeBlockStore";
import { workoutFromCoachDraft } from "../lib/coachWorkouts";
import { detectDirectIntent } from "../lib/coachCharts";
import { loadSnapshotFromContext } from "../lib/sessionEvaluation";
import { focusLabel, loadAthleteProfile, loadBriefing, loadLastEval, saveCoachGoal } from "../lib/coachStore";
import {
  addSettingsConstraint,
  listCheckins,
  loadPlanPhases,
  loadPlanSettings,
  savePlanSettings,
  saveCheckin,
} from "../lib/athleteStore";
import { SESSION_TYPE_META } from "../lib/sessionTypes";
import { CoachArtifactCanvas } from "../components/CoachArtifactCanvas";
import { AthleteSettingsForm } from "../components/AthleteSettingsForm";
import { DailyCheckinCard } from "../components/DailyCheckinCard";
import { LimitersCard } from "../components/LimitersCard";
import { CoachMemoryCard } from "../components/CoachMemoryCard";
import { ZwiftButton } from "../components/ZwiftButton";
import { ZoneBars } from "../components/ZoneBars";
import { RichText } from "../components/RichText";
import { Alert, Card, PageHeader, Skeleton } from "../components/ui";
import { isTauri } from "../lib/runtime";
import { coachHealthLabel, toolsUsedLabel } from "../lib/coachLabels";
import { getStravaStatus, type StravaStatus } from "../hooks/useStrava";
import { adaptSession, readinessScore } from "../../shared/engine/planner.mjs";
import { mondayOfIso } from "../../shared/engine/dates.mjs";
import type {
  AthletePlanSettings,
  CoachArtifact,
  CoachBriefing,
  CoachContext,
  CoachHealth,
  CoachPlanSession,
  CoachWorkoutDraft,
  DailyCheckin,
  LoadSnapshot,
  PlanPhaseWeek,
  SessionEvaluation,
  SessionType,
  Workout,
} from "../types";
import "../styles/coach.css";

interface CoachPageProps {
  onStartWorkout?: (workout: Workout) => void;
  onOpenProfile?: () => void;
  compact?: boolean;
}

interface PendingPlan {
  mode: "replace" | "merge";
  workouts: CoachWorkoutDraft[];
  phases?: PlanPhaseWeek[];
}

type Adaptation = ReturnType<typeof adaptSession>;

const PHASE_COLORS: Record<PlanPhaseWeek["phase"], string> = {
  base: "var(--c-blue)",
  build: "var(--c-yellow)",
  peak: "var(--c-orange)",
  taper: "var(--c-green)",
  race: "var(--c-red)",
  recovery: "var(--c-grey)",
};

const QUICK_PROMPTS = [
  "Com'è andata l'ultima sessione?",
  "Qual è il mio profilo fisiologico? Mostrami la curva del lattato",
  "Crea un allenamento VO2max da 60 minuti",
  "Quanti carboidrati per un lungo di 3 ore in Z2?",
  "Grafico del carico CTL/ATL/TSB",
  "Rigenera il piano delle prossime 4 settimane",
];

const QUICK_ADJUST = ["Oggi non posso allenarmi", "Sono stanco, alleggerisci oggi", "Ho solo 45 minuti oggi", "Sposta il lungo a domenica"];

/** La conversazione riempie lo schermo: il campo resta in vista, anche con la tastiera del telefono. */
function useFillHeight(active: boolean) {
  const [node, setNode] = useState<HTMLElement | null>(null);
  const [keyboard, setKeyboard] = useState(false);
  useLayoutEffect(() => {
    if (!node || !active) return;
    const viewport = window.visualViewport;
    const fit = () => {
      const visible = viewport?.height ?? window.innerHeight;
      const open = window.innerHeight - visible > 150;
      const main = node.parentElement;
      const reserve = main ? parseFloat(getComputedStyle(main).paddingBottom) || 0 : 0;
      const top = node.getBoundingClientRect().top + window.scrollY;
      setKeyboard(open);
      node.style.height = `${Math.max(260, Math.floor(open ? visible - 16 : visible - top - reserve))}px`;
      if (open) node.scrollIntoView({ block: "start" });
    };
    fit();
    window.addEventListener("resize", fit);
    viewport?.addEventListener("resize", fit);
    return () => {
      window.removeEventListener("resize", fit);
      viewport?.removeEventListener("resize", fit);
      node.style.height = "";
      setKeyboard(false);
    };
  }, [node, active]);
  return { ref: setNode, keyboard };
}

export function CoachPage({ onStartWorkout, onOpenProfile, compact }: CoachPageProps) {
  const today = todayIso();
  const [settings, setSettings] = useState<AthletePlanSettings | null>(null);
  const [editingSettings, setEditingSettings] = useState(false);
  const [briefing, setBriefing] = useState<CoachBriefing | null>(loadBriefing);
  const [lastEval] = useState<SessionEvaluation | null>(loadLastEval);
  const [phases, setPhases] = useState<PlanPhaseWeek[]>([]);
  const [checkin, setCheckin] = useState<DailyCheckin | null>(null);
  const [load, setLoad] = useState<LoadSnapshot | null>(null);
  const [model, setModel] = useState<AthleteModel | null>(null);
  const [coachCtx, setCoachCtx] = useState<CoachContext | null>(null);
  const [todaySession, setTodaySession] = useState<CoachPlanSession | null>(null);
  const [adaptation, setAdaptation] = useState<Adaptation | null>(null);
  const [health, setHealth] = useState<CoachHealth | null>(null);
  const [strava, setStrava] = useState<StravaStatus | null>(null);
  const [artifacts, setArtifacts] = useState<CoachArtifact[]>([]);
  const [chat, setMessages] = useState<ChatMessage[]>([]);
  const messages = useMemo(() => chat.filter((m) => !m.cleared), [chat]);
  const [input, setInput] = useState("");
  const [chatBusy, setChatBusy] = useState(false);
  const [toolStatus, setToolStatus] = useState<string | null>(null);
  const chatAbort = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [profileFtp, setProfileFtp] = useState(200);
  const [savedWorkouts, setSavedWorkouts] = useState<Map<string, Workout>>(new Map());
  const pendingPlans = useRef(new WeakMap<CoachPlanSession[], PendingPlan>());
  const logRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const [view, setView] = useState<"chat" | "piano">("chat");
  /** Schede nate nella conversazione: stanno sotto i messaggi; quelle del piano nella vista Piano. */
  const [chatArtifacts, setChatArtifacts] = useState<CoachArtifact[]>([]);

  const savedWorkoutNames = useMemo(() => new Set([...savedWorkouts.keys()]), [savedWorkouts]);

  const refreshState = useCallback(async () => {
    const [s, checkins, ph, profile, calendar, workouts] = await Promise.all([
      loadPlanSettings(),
      listCheckins(),
      loadPlanPhases(),
      getProfile(),
      listCalendar().catch(() => []),
      listWorkouts().catch(() => []),
    ]);
    setSettings(s);
    setProfileFtp(profile.ftpWatts || 200);
    setPhases(ph);
    const ci = checkins.find((c) => c.date === today) ?? null;
    setCheckin(ci);
    const map = new Map<string, Workout>();
    for (const w of workouts) map.set(w.name.toLowerCase(), w);
    setSavedWorkouts(map);

    const context = await buildCoachContext(s.goal);
    const m = modelFromContext(context);
    const l = loadSnapshotFromContext(context);
    setModel(m);
    setCoachCtx(context);
    setLoad(l);
    const planned = calendar.find((e) => e.entryType === "planned" && e.date === today);
    const session: CoachPlanSession | null = planned
      ? {
          date: planned.date,
          name: planned.title,
          durationMin: Math.max(20, Math.round((planned.durationSecs ?? 3600) / 60)),
          description: planned.notes,
          plannedTss: planned.plannedTss,
          sessionType: planned.sessionType as SessionType | undefined,
          workoutId: planned.workoutId,
        }
      : null;
    setTodaySession(session);
    setAdaptation(session && ci ? adaptSession(session, { readiness: readinessScore(ci, l.tsb), model: m }) : null);
    return { context, settings: s };
  }, [today]);

  const hydrateBriefing = useCallback(async (next: CoachBriefing | null) => {
    if (!next) return;
    const context = await buildCoachContext(next.goal).catch(() => undefined);
    setArtifacts(briefingArtifacts(next, context));
  }, []);

  useEffect(() => {
    void fetchCoachHealth().then(setHealth);
    void getStravaStatus().then(setStrava).catch(() => setStrava(null));
    void (async () => {
      try {
        const { settings: s } = await refreshState();
        if (!s.onboarded && !s.goal) {
          setEditingSettings(true);
          return;
        }
        setBusy(true);
        const next = await ensureWeeklyReview();
        setBriefing(next);
        await hydrateBriefing(next);
        setPhases(await loadPlanPhases());
        await refreshState();
      } catch (e) {
        setError(String(e));
      } finally {
        setBusy(false);
      }
    })();
  }, [refreshState, hydrateBriefing]);

  useEffect(() => {
    void loadChatMessages().then((list) => {
      if (list.length) setMessages(list);
    });
  }, []);

  useEffect(() => {
    if (chat.length) void saveChatMessages(chat);
  }, [chat]);

  async function applyLifeBlocks(blocks?: { id: string; label: string; date?: string; weekday?: string; slot: string; kind: string }[]) {
    if (!blocks?.length) return;
    for (const b of blocks) {
      await saveLifeBlock({
        id: b.id,
        label: b.label,
        date: b.date,
        weekday: b.weekday as import("../types").Weekday | undefined,
        slot: (b.slot as import("../types").LifeSlot) ?? "all",
        kind: (b.kind as import("../types").LifeBlockKind) ?? "busy",
        source: "chat",
        createdAt: new Date().toISOString(),
        updatedAt: new Date().toISOString(),
      });
    }
  }

  async function regenerate(goal?: string) {
    setBusy(true);
    setError(null);
    try {
      const next = await ensureWeeklyReview({ force: true, goal });
      setBriefing(next);
      await hydrateBriefing(next);
      await refreshState();
      setNote("Piano rigenerato e scritto sul calendario.");
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveSettings(next: AthletePlanSettings) {
    const saved = await savePlanSettings(next);
    saveCoachGoal(saved.goal);
    setSettings(saved);
    setEditingSettings(false);
    await regenerate(saved.goal);
  }

  async function handleCheckin(c: DailyCheckin) {
    await saveCheckin(c);
    setCheckin(c);
    if (todaySession && model && load) {
      setAdaptation(adaptSession(todaySession, { readiness: readinessScore(c, load.tsb), model }));
    }
    setNote("Check-in salvato.");
  }

  async function applyAdaptation() {
    if (!adaptation?.changed || !adaptation.session) return;
    await applyPlanPatch([adaptation.session as CoachPlanSession], adaptation.draft ? [adaptation.draft as CoachWorkoutDraft] : []);
    setNote(`Oggi: ${adaptation.session.name}. Calendario aggiornato.`);
    await refreshState();
  }

  async function handleSaveWorkout(draft: CoachWorkoutDraft): Promise<Workout> {
    const existing = savedWorkouts.get(draft.name.toLowerCase());
    const workout = await saveWorkout({ ...workoutFromCoachDraft(draft), id: existing?.id ?? "", createdAt: existing?.createdAt ?? new Date().toISOString() });
    setSavedWorkouts((prev) => new Map(prev).set(draft.name.toLowerCase(), workout));
    return workout;
  }

  async function handleSavePlan(sessions: CoachPlanSession[]) {
    const pending = pendingPlans.current.get(sessions);
    if (pending) {
      await applyCoachResponse({ planUpdate: sessions, planMode: pending.mode, workouts: pending.workouts, phases: pending.phases });
      if (pending.phases?.length) setPhases(pending.phases);
    } else if (briefing && sessions === briefing.plan) {
      await applyCoachPlan(sessions, briefing.workouts);
    } else {
      await applyPlanPatch(sessions);
    }
    setNote(`Calendario aggiornato: ${sessions.length} sessioni.`);
    await refreshState();
  }

  async function rememberConstraint(constraint?: string) {
    if (!constraint) return;
    const next = await addSettingsConstraint(constraint);
    setSettings(next);
  }

  async function send(text: string) {
    const message = text.trim();
    if (!message || chatBusy) return;
    const history = messages.slice(-10).map((m) => ({ role: m.role, content: m.content }));
    setMessages((prev) => [...prev, newMessage("user", message), newMessage("assistant", "")]);
    setInput("");
    setNote(null);
    setChatBusy(true);
    setToolStatus(null);
    setError(null);
    const ctrl = new AbortController();
    chatAbort.current = ctrl;
    const apply = async (res: Awaited<ReturnType<typeof chatWithCoach>>) => {
      for (const a of res.artifacts ?? []) {
        if (a.type === "plan") {
          pendingPlans.current.set(a.sessions, { mode: res.planMode ?? "merge", workouts: res.workouts ?? [], phases: res.phases });
        }
      }
      if (res.artifacts?.length) setChatArtifacts((prev) => [...prev, ...res.artifacts!]);
      await rememberConstraint(res.persistentConstraint);
      await applyLifeBlocks(res.lifeBlocks);
      setMessages((prev) => {
        const next = [...prev];
        const last = next[next.length - 1];
        if (last?.role === "assistant") next[next.length - 1] = { ...last, content: res.reply || last.content || "(nessuna risposta)", tools: res.toolsUsed };
        return next;
      });
    };
    try {
      await upsertLifeBlockFromMessage(message, { source: "chat" });
      const context = await buildCoachContext(settings?.goal);
      try {
        await streamCoachChat(
          message,
          history,
          context,
          detectDirectIntent(message),
          {
            onDelta: (text) =>
              setMessages((prev) => {
                const next = [...prev];
                const last = next[next.length - 1];
                if (last?.role === "assistant") next[next.length - 1] = { ...last, content: last.content + text };
                return next;
              }),
            onTool: setToolStatus,
            onDone: (res) => void apply(res),
          },
          ctrl.signal,
        );
      } catch (streamErr) {
        if (ctrl.signal.aborted) return;
        const res = await chatWithCoach(message, history, context, detectDirectIntent(message));
        await apply(res);
        void streamErr;
      }
    } catch (e) {
      setMessages((prev) => {
        const next = [...prev];
        const last = next[next.length - 1];
        const msg = `Coach non disponibile: ${String(e instanceof Error ? e.message : e)}`;
        if (last?.role === "assistant") next[next.length - 1] = { ...last, content: msg };
        else next.push(newMessage("assistant", msg));
        return next;
      });
    } finally {
      setChatBusy(false);
      setToolStatus(null);
      chatAbort.current = null;
    }
  }

  async function quickAdjust(text: string) {
    if (chatBusy) return;
    setNote(null);
    setChatBusy(true);
    setMessages((prev) => [...prev, newMessage("user", text)]);
    try {
      const context = await buildCoachContext(settings?.goal);
      let reply: string;
      try {
        const res = await fetchCoachAdjust({ message: text, context, constraints: settings?.constraints ?? [] });
        reply = res.reply;
        await rememberConstraint(res.persistentConstraint);
        await applyLifeBlocks(res.lifeBlocks);
        if (res.plan.length) await applyCoachResponse({ plan: res.plan, planMode: res.planMode ?? "merge", workouts: res.workouts });
      } catch {
        const calendar = await listCalendar().catch(() => []);
        const fallback = adjustPlanByRules(text, calendarToPlanSessions(calendar, today), today);
        reply = `${fallback.reply} (regole locali: coach AI non raggiungibile)`;
        await rememberConstraint(fallback.persistentConstraint);
        await upsertLifeBlockFromMessage(text, { source: "chat" });
        const changed = fallback.plan.filter((s) => s.date >= today);
        if (changed.length) await applyPlanPatch(changed);
      }
      setMessages((prev) => [...prev, newMessage("assistant", reply)]);
      await refreshState();
    } finally {
      setChatBusy(false);
    }
  }

  const readiness = load ? readinessScore(checkin, load.tsb) : null;
  const athleteProfile = briefing?.athleteProfile ?? loadAthleteProfile();
  const currentWeek = mondayOfIso(today);
  const nextEvent = settings?.events.filter((e) => e.date >= today).sort((a, b) => a.date.localeCompare(b.date))[0];
  const loading = !settings && !error;
  const configuring = !!settings && (editingSettings || (!settings.onboarded && !settings.goal));
  // Sul telefono (web) il rullo non c'è: niente "Avvia".
  const startRide = compact && !isTauri() ? undefined : onStartWorkout;
  const fill = useFillHeight(view === "chat" && !loading && !configuring);

  // La conversazione segue l'ultimo messaggio.
  useEffect(() => {
    const log = logRef.current;
    if (log) log.scrollTop = messages.length ? log.scrollHeight : 0;
  }, [messages, chatArtifacts, chatBusy, view, fill.keyboard]);

  // Il campo cresce con il testo.
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    if (input) el.style.height = `${Math.min(140, el.scrollHeight + 2)}px`;
  }, [input, view]);

  if (loading) {
    return (
      <section className="page page--narrow coach-page">
        <PageHeader title="Coach" />
        <Skeleton rows={4} />
      </section>
    );
  }

  if (configuring && settings) {
    return (
      <section className="page page--narrow coach-page">
        <PageHeader title={settings.onboarded ? "Obiettivi" : "Il tuo coach"} sub="Da qui parte il piano." />
        <AthleteSettingsForm
          initial={settings}
          busy={busy}
          onSave={(s) => void handleSaveSettings(s)}
          onCancel={settings.onboarded ? () => setEditingSettings(false) : undefined}
        />
        {error && <Alert>{error}</Alert>}
      </section>
    );
  }

  const stravaBlocked = !!strava?.connected && !strava.canRead;
  const sessionWorkout = todaySession?.workoutId
    ? [...savedWorkouts.values()].find((w) => w.id === todaySession.workoutId)
    : undefined;
  const focusNote = phases.find((p) => p.weekStart === currentWeek)?.focusNote;
  const sub = [settings?.goal || "Nessun obiettivo", nextEvent ? `${nextEvent.name} il ${nextEvent.date.slice(8)}/${nextEvent.date.slice(5, 7)}` : ""]
    .filter(Boolean)
    .join(" · ");

  const artifactProps = {
    profileFtp,
    savedWorkoutNames,
    savedWorkouts,
    applied: false,
    onSaveWorkout: handleSaveWorkout,
    onStartWorkout: startRide,
    onSavePlan: (sessions: CoachPlanSession[]) => handleSavePlan(sessions),
  };

  const feedback = (
    <>
      {note && (
        <button type="button" className="coach-note coach-note--ok" onClick={() => setNote(null)} title="Chiudi">
          {note}
        </button>
      )}
      {error && (
        <button type="button" className="coach-note coach-note--error" onClick={() => setError(null)} title="Chiudi">
          {error}
        </button>
      )}
    </>
  );

  const adaptationCard = adaptation?.changed ? (
    <div className="card card--accent coach-adapt" role="group" aria-label="Proposta del coach">
      <h3>Oggi: {adaptation.session?.name}</h3>
      <p className="muted-copy">{adaptation.reason}</p>
      <button type="button" className="btn btn--tonal btn--small" onClick={() => void applyAdaptation()}>
        Applica
      </button>
    </div>
  ) : null;

  const prompts = (
    <>
      {QUICK_ADJUST.map((q) => (
        <button key={q} type="button" className="chip-toggle" disabled={chatBusy} onClick={() => void quickAdjust(q)}>
          {q}
        </button>
      ))}
      {QUICK_PROMPTS.map((q) => (
        <button key={q} type="button" className="chip-toggle" disabled={chatBusy} onClick={() => void send(q)}>
          {q}
        </button>
      ))}
    </>
  );

  return (
    <section
      ref={fill.ref}
      className={`page coach-page${view === "chat" ? " coach-page--chat" : ""}${fill.keyboard ? " coach-page--keyboard" : ""}`}
    >
      <PageHeader
        title="Coach"
        sub={<span className="coach-sub" title={sub}>{sub}</span>}
        actions={
          <>
            <div className="seg coach-views" role="group" aria-label="Vista">
              <button type="button" aria-pressed={view === "chat"} onClick={() => setView("chat")}>
                Chat
              </button>
              <button type="button" aria-pressed={view === "piano"} onClick={() => setView("piano")}>
                Piano
              </button>
            </div>
            <button type="button" className="btn btn--ghost btn--small" onClick={() => setEditingSettings(true)}>
              Obiettivi
            </button>
          </>
        }
      />

      {stravaBlocked && (
        <div className="coach-strava alert alert--error" role="alert">
          <span>Strava non è collegato in lettura. Vai su Profilo → Strava → Ricollega.</span>
          {onOpenProfile && (
            <button type="button" className="btn btn--ghost btn--small" onClick={onOpenProfile}>
              Apri Profilo
            </button>
          )}
        </div>
      )}

      {view === "chat" ? (
        <div className="coach-chat">
          {health && !health.ok && (
            <p className="coach-health coach-health--ko">
              {coachHealthLabel(health.activeModel, health.provider, health.ok)}
              {health.error ? ` · ${health.error}` : ""}
            </p>
          )}
          <div className="coach-chat__log" ref={logRef} role="log" aria-label="Conversazione con il coach">
            {messages.length === 0 && chatArtifacts.length === 0 && (
              <div className="coach-welcome">
                <h2>Come posso aiutarti?</h2>
                <div className="coach-welcome__list">{prompts}</div>
              </div>
            )}
            {messages.map((m, i) => {
              const tools = toolsUsedLabel(m.tools);
              // la risposta ancora vuota è sostituita dall'indicatore di attesa
              if (!m.content && m.role === "assistant") return null;
              return (
                <div key={i} className={`cc-msg cc-msg--${m.role}`}>
                  {m.role === "assistant" ? <RichText text={m.content} /> : <p className="rich-text__p">{m.content}</p>}
                  {tools ? (
                    <details className="cc-tools">
                      <summary>Dati usati</summary>
                      <p>{tools}</p>
                    </details>
                  ) : null}
                </div>
              );
            })}
            {chatBusy && (
              <p className="cc-status" role="status">
                {toolStatus ? `${toolStatus}…` : "Il coach sta analizzando i tuoi dati…"}
              </p>
            )}
            {chatArtifacts.length > 0 && <CoachArtifactCanvas artifacts={chatArtifacts} {...artifactProps} />}
            {adaptationCard}
          </div>

          <div className="coach-composer">
            {feedback}
            {!checkin && messages.length === 0 && (
              <button type="button" className="btn btn--ghost btn--small coach-composer__checkin" onClick={() => setView("piano")}>
                Fai il check-in di oggi
              </button>
            )}
            {(messages.length > 0 || chatArtifacts.length > 0) && (
              <div className="coach-composer__chips" aria-label="Richieste rapide">
                <button type="button" className="chip-toggle" disabled={chatBusy} onClick={() => {
                    setMessages(clearedChat());
                    setChatArtifacts([]);
                  }}>
                  Pulisci
                </button>
                {prompts}
              </div>
            )}
            <form
              className="coach-composer__form"
              onSubmit={(e) => {
                e.preventDefault();
                void send(input);
              }}
            >
              <textarea
                ref={inputRef}
                rows={1}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (!compact && e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    void send(input);
                  }
                }}
                aria-label="Scrivi al coach"
                placeholder="Scrivi al coach…"
                maxLength={2000}
              />
              {chatBusy && chatAbort.current ? (
                <button type="button" className="btn" onClick={() => chatAbort.current?.abort()}>
                  Stop
                </button>
              ) : (
                <button type="submit" className="btn btn--primary" disabled={chatBusy || !input.trim()}>
                  Invia
                </button>
              )}
            </form>
          </div>
        </div>
      ) : (
        <>
          {feedback}
          <div className="coach-plan">
            <div>
              <Card title="Oggi" tone={todaySession ? "accent" : undefined}>
                {todaySession ? (
                  <>
                    <p className="coach-today__title">{todaySession.name}</p>
                    <p className="coach-today__meta num">
                      {todaySession.durationMin} min
                      {todaySession.plannedTss ? ` · ${Math.round(todaySession.plannedTss)} TSS previsti` : ""}
                      {todaySession.sessionType && todaySession.sessionType in SESSION_TYPE_META
                        ? ` · ${SESSION_TYPE_META[todaySession.sessionType as SessionType].label}`
                        : ""}
                    </p>
                    {todaySession.description && (
                      <details className="coach-more">
                        <summary>Dettagli</summary>
                        <p>{todaySession.description.replace(/^Coach WattLab · /, "")}</p>
                      </details>
                    )}
                    {adaptation && <p className={adaptation.changed ? "coach-adapt__why" : "muted-copy"}>{adaptation.reason}</p>}
                    <div className="coach-actions">
                      {adaptation?.changed && (
                        <button type="button" className="btn btn--primary" onClick={() => void applyAdaptation()}>
                          Applica: {adaptation.session?.name}
                        </button>
                      )}
                      {sessionWorkout && startRide && (
                        <button type="button" className="btn" onClick={() => startRide(sessionWorkout)}>
                          Avvia
                        </button>
                      )}
                      {todaySession.workoutId && <ZwiftButton workout={sessionWorkout} />}
                    </div>
                  </>
                ) : (
                  <p className="muted-copy">Riposo o giornata libera.</p>
                )}
              </Card>

              <DailyCheckinCard date={today} initial={checkin} readiness={readiness} onSave={(c) => void handleCheckin(c)} />

              {load && (
                <Card title="Carico">
                  <dl className="coach-stats">
                    {[
                      ["Focus", briefing ? focusLabel(briefing.focus) : "–"],
                      ["Stato", load.status],
                      ["CTL", load.ctl],
                      ["ATL", load.atl],
                      ["TSB", load.tsb],
                      ["Ramp", load.rampRate],
                      ["ACWR", load.acwr],
                      ...(model
                        ? [
                            ["FTP", `${model.ftp} W`],
                            ["CP", `${model.cp} W`],
                            ["LT1", `${model.lt1} W`],
                          ]
                        : []),
                    ].map(([label, value]) => (
                      <div key={label}>
                        <dt>{label}</dt>
                        <dd className="num">{value}</dd>
                      </div>
                    ))}
                  </dl>
                </Card>
              )}

              <CoachMemoryCard />
            </div>

            <div>
              <LimitersCard
                context={coachCtx}
                disabled={chatBusy}
                onAsk={(t) => {
                  setView("chat");
                  void send(t);
                }}
              />

              <Card
                title="Macrociclo"
                actions={
                  <button type="button" className="btn btn--small" disabled={busy} onClick={() => void regenerate(settings?.goal)}>
                    {busy ? "Calcolo piano…" : "Rigenera piano"}
                  </button>
                }
              >
                {phases.length ? (
                  <div className="coach-phases">
                    {phases.map((p) => (
                      <div
                        key={p.weekStart}
                        className={`coach-phase${p.weekStart === currentWeek ? " coach-phase--current" : ""}`}
                        style={{ ["--phase-color" as string]: PHASE_COLORS[p.phase] }}
                        title={p.focusNote}
                      >
                        <strong>{p.label}</strong>
                        <span className="num">
                          {p.weekStart.slice(8)}/{p.weekStart.slice(5, 7)}
                        </span>
                        <span className="num">
                          {p.plannedTss} / {p.targetTss} TSS
                        </span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="muted-copy">Nessun piano ancora generato.</p>
                )}
                {focusNote && <p className="coach-phase__note">Questa settimana: {focusNote}</p>}
                {briefing?.planSummary && (
                  <details className="coach-more">
                    <summary>Riassunto del piano</summary>
                    <p>{briefing.planSummary}</p>
                  </details>
                )}
              </Card>

              {briefing && (briefing.recommendations.length > 0 || briefing.weekReview) && (
                <Card title="Consigli">
                  <ul className="coach-recs">
                    {briefing.recommendations.map((line) => (
                      <li key={line}>{line}</li>
                    ))}
                  </ul>
                  {briefing.weekReview && (
                    <details className="coach-more">
                      <summary>Bilancio settimanale</summary>
                      <RichText text={briefing.weekReview} className="rich-text--prose" />
                    </details>
                  )}
                </Card>
              )}

              {artifacts.length > 0 && (
                <details className="card coach-briefing">
                  <summary>Piano sul calendario e schede · {artifacts.length}</summary>
                  <CoachArtifactCanvas artifacts={artifacts} {...artifactProps} />
                </details>
              )}

              {lastEval && (
                <Card title="Ultima sessione">
                  <p className="coach-today__title">{lastEval.title}</p>
                  <p className="coach-today__meta num">
                    IF {lastEval.intensityFactor.toFixed(2)} · TSS {lastEval.tss} · {lastEval.verdict}
                  </p>
                  <details className="coach-more">
                    <summary>Analisi e zone</summary>
                    <RichText text={lastEval.summary} className="rich-text--prose" />
                    <div className="coach-zones">
                      <ZoneBars title="Zone potenza (Coggan)" zones={lastEval.powerZones} />
                      <ZoneBars title="Zone cardiache" zones={lastEval.hrZones} />
                    </div>
                  </details>
                </Card>
              )}

              {athleteProfile && (athleteProfile.strengths.length > 0 || athleteProfile.weaknesses.length > 0 || athleteProfile.consistency) && (
                <Card title="Profilo atleta">
                  {athleteProfile.strengths.length > 0 && (
                    <p>
                      <strong>Punti forti:</strong> {athleteProfile.strengths.join(", ")}
                    </p>
                  )}
                  {athleteProfile.weaknesses.length > 0 && (
                    <p>
                      <strong>Da migliorare:</strong> {athleteProfile.weaknesses.join(", ")}
                    </p>
                  )}
                  {athleteProfile.consistency && <p>{athleteProfile.consistency}</p>}
                </Card>
              )}

              {briefing?.docs?.length ? (
                <Card title="Schede scientifiche">
                  {briefing.docs.map((doc) => (
                    <details key={doc.id} className="coach-more">
                      <summary>{doc.title}</summary>
                      <p className="muted-copy">{doc.source}</p>
                      <RichText text={doc.body} className="rich-text--prose" />
                    </details>
                  ))}
                </Card>
              ) : null}
            </div>
          </div>
          <p className="coach-foot">
            {health && (
              <span className={`coach-health coach-health--${health.ok ? "ok" : "ko"}`}>
                {coachHealthLabel(health.activeModel, health.provider, health.ok)}
                {health.error ? ` · ${health.error}` : ""}
              </span>
            )}
            {strava?.canRead && (
              <span>
                Strava: {strava.imported ?? 0} attività sincronizzate
                {strava.lastSyncAt ? ` · ultimo sync ${strava.lastSyncAt.slice(11, 16)}` : ""}
              </span>
            )}
          </p>
        </>
      )}
    </section>
  );
}
