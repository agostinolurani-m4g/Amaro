import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import { logout, restoreSession } from "./lib/amaroAuth";
import { getLastSessionSamples } from "./hooks/useBle";
import { MembershipBlockedPage } from "./pages/MembershipBlockedPage";
import { useBleEvents } from "./hooks/useBle";
import { buildCoachContext, fetchCoachComment } from "./hooks/useCoach";
import {
  getPersonalRecords,
  getProfile,
  listCalendar,
  saveCalendarEntry,
  savePersonalRecords,
  saveProfile,
  todayIso,
} from "./hooks/useStorage";
import { applyPersonalRecords, computeSessionStats, emptyPersonalRecords } from "./lib/sessionStats";
import {
  evaluateSession,
  metricsFromPoints,
  plannedCompliance,
  pointsFromSamples,
  storageSeries,
  type EntryMetrics,
} from "./lib/sessionEvaluation";
import { loadAthleteProfile, loadCoachGoal, saveLastEval } from "./lib/coachStore";
import { ensureWeeklyReview } from "./lib/coachBriefing";
import { submitClubSession } from "./hooks/useLeaderboard";
import { AppNav, SectionTabs } from "./components/AppNav";
import { Card, Skeleton, ThemeSwitch } from "./components/ui";
import { ConnectPage } from "./pages/ConnectPage";
import { LiveRidePage } from "./pages/LiveRidePage";
import { LoginPage } from "./pages/LoginPage";
import { SessionEndPage } from "./pages/SessionEndPage";
import { ProfilePage } from "./pages/ProfilePage";
import { WorkoutBuilderPage } from "./pages/WorkoutBuilderPage";
import { CalendarPage } from "./pages/CalendarPage";
import { HistoryPage } from "./pages/HistoryPage";
import { LabPage } from "./pages/LabPage";
import { LeaderboardPage } from "./pages/LeaderboardPage";
import { CoachPage } from "./pages/CoachPage";
import { TodayPage } from "./pages/TodayPage";
import { MobileCalendarPage } from "./pages/MobileCalendarPage";
import { GymPage, type GymStartRequest } from "./pages/GymPage";
import { useMobileShell } from "./hooks/useMobileShell";
import { pullMemberSync } from "./lib/syncClient";
import { isTauri } from "./lib/runtime";
import { WORLD_ENABLED } from "./lib/worldFlag";
import type { WorldChoice } from "./pages/WorldPage";
import type { WorldRideResult } from "./pages/WorldRidePage";
import type {
  AuthSession,
  CalendarEntry,
  GymWorkout,
  PersonalRecordHit,
  Screen,
  SessionSeriesPoint,
  SessionStats,
  SessionSummary,
  SessionEvaluation,
  UserProfile,
  Workout,
} from "./types";

// Three.js e la mappa si caricano solo entrando nel mondo; nella build web non ci sono proprio.
const WorldPage = WORLD_ENABLED
  ? lazy(() => import("./pages/WorldPage").then((m) => ({ default: m.WorldPage })))
  : null;
const WorldRidePage = WORLD_ENABLED
  ? lazy(() => import("./pages/WorldRidePage").then((m) => ({ default: m.WorldRidePage })))
  : null;

function App() {
  const mobileShell = useMobileShell();
  const { scanResults, connection, telemetry, setScanResults } = useBleEvents();
  const [auth, setAuth] = useState<AuthSession | null>(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [membershipError, setMembershipError] = useState<string | null>(null);
  const [screen, setScreen] = useState<Screen>(() =>
    typeof window !== "undefined" &&
    window.matchMedia("(max-width: 720px)").matches &&
    !isTauri()
      ? "today"
      : "connect",
  );
  const [summary, setSummary] = useState<SessionSummary | null>(null);
  const [sessionStats, setSessionStats] = useState<SessionStats | null>(null);
  const [newRecords, setNewRecords] = useState<PersonalRecordHit[]>([]);
  const [profile, setProfile] = useState<UserProfile>({
    name: "",
    heightCm: 175,
    weightKg: 70,
    ftpWatts: 200,
  });
  const [activeWorkout, setActiveWorkout] = useState<Workout | null>(null);
  const [worldChoice, setWorldChoice] = useState<WorldChoice | null>(null);
  const [gymStart, setGymStart] = useState<GymStartRequest | null>(null);
  const [sessionEval, setSessionEval] = useState<SessionEvaluation | null>(null);
  const [coachComment, setCoachComment] = useState<string | null>(null);
  const [coachCommentPending, setCoachCommentPending] = useState(false);
  const [lastSavedEntry, setLastSavedEntry] = useState<CalendarEntry | null>(null);

  useEffect(() => {
    void (async () => {
      try {
        const session = await restoreSession();
        setAuth(session);
      } finally {
        setAuthLoading(false);
      }
    })();
  }, []);

  useEffect(() => {
    if (!auth) return;
    const cycle = () => void import("./lib/coachCycle").then((m) => m.runCoachCycle()).catch(() => undefined);
    const synced = pullMemberSync().catch(() => undefined);
    if (!mobileShell || isTauri()) {
      void ensureWeeklyReview().catch(() => undefined);
      // il coach commenta le uscite nuove dopo il sync Strava
      void synced
        .then(() => import("./lib/stravaSync"))
        .then((m) => m.maybeAutoSync())
        .then(cycle, cycle);
    } else {
      void synced.then(cycle);
    }
  }, [auth, mobileShell]);

  useEffect(() => {
    if (!auth || !mobileShell || isTauri()) return;
    if (screen === "connect") {
      setScreen("today");
    }
  }, [auth, mobileShell, screen]);

  useEffect(() => {
    if (!auth) return;
    void getProfile().then((stored) => {
      const fullName = `${auth.member.firstName} ${auth.member.lastName}`.trim();
      if (!stored.name && fullName) {
        const next = { ...stored, name: fullName };
        setProfile(next);
        void saveProfile(next);
        return;
      }
      setProfile(stored);
    });
  }, [auth]);

  async function handleLogin(session: AuthSession) {
    setMembershipError(null);
    setAuth(session);
    const fullName = `${session.member.firstName} ${session.member.lastName}`.trim();
    if (fullName) {
      const stored = await getProfile();
      if (!stored.name) {
        const next = { ...stored, name: fullName };
        setProfile(next);
        await saveProfile(next);
      }
    }
  }

  async function handleLogout() {
    await logout();
    setAuth(null);
    setScreen("connect");
  }

  async function handleSessionEnd(s: SessionSummary, world?: WorldRideResult) {
    // Nel mondo vale l'allenamento solo se è stato scelto lì; altrimenti l'uscita prende il nome del percorso.
    const workout = world ? world.workout : activeWorkout;
    const title = world?.title ?? workout?.name ?? "Sessione libera";
    setSummary(s);
    setSessionStats(null);
    setNewRecords([]);
    setSessionEval(null);
    setCoachComment(null);
    setCoachCommentPending(false);
    setLastSavedEntry(null);
    setScreen("summary");
    let series: SessionSeriesPoint[] | undefined;
    let stats: SessionStats | null = null;
    let evaluation: SessionEvaluation | null = null;
    let metrics: EntryMetrics | null = null;
    const today = todayIso();
    const calendarBefore = await listCalendar().catch(() => []);
    const plannedToday =
      calendarBefore.find(
        (e) =>
          e.entryType === "planned" &&
          e.date === today &&
          (!!workout?.id && e.workoutId === workout.id),
      ) ??
      // Una seduta di palestra in programma non va agganciata a un'uscita sui rulli.
      calendarBefore.find((e) => e.entryType === "planned" && e.date === today && e.sport !== "strength");
    try {
      const samples = await getLastSessionSamples();
      const points = pointsFromSamples(samples);
      metrics = metricsFromPoints(points, profile);
      const downsampled = storageSeries(points);
      if (downsampled.length > 0) series = downsampled;
      stats = computeSessionStats(samples, s);
      if (world) stats = { ...stats, distanceM: world.distanceM };
      setSessionStats(stats);
      const stored = await getPersonalRecords().catch(() => emptyPersonalRecords());
      const { records, hits } = applyPersonalRecords(stored, stats);
      setNewRecords(hits);
      await savePersonalRecords(records);
      await submitClubSession(stats, title).catch(
        () => undefined,
      );
      evaluation = evaluateSession({
        title,
        samples,
        stats,
        ftp: profile.ftpWatts,
        profile,
        workout,
        plannedTss: plannedToday?.plannedTss,
      });
      setSessionEval(evaluation);
      saveLastEval(evaluation);
    } catch {
      // non-blocking
    }
    try {
      const done = {
        durationSecs: metrics?.durationSecs ?? s.durationSecs,
        tss: metrics?.tss,
      };
      const saved = await saveCalendarEntry({
        id: "",
        date: today,
        entryType: "completed",
        title,
        workoutId: workout?.id,
        ...metrics,
        durationSecs: done.durationSecs,
        avgPower: metrics?.avgPower ?? s.avgPower,
        maxPower: metrics?.maxPower ?? s.maxPower,
        distanceM: stats?.distanceM,
        ...(world ? { elevationM: Math.round(world.climbedM), sport: "virtual_ride" } : {}),
        series,
        plannedEntryId: plannedToday?.id,
        plannedTss: plannedToday?.plannedTss,
        sessionType: plannedToday?.sessionType,
        compliance: plannedCompliance(done, plannedToday),
      });
      setLastSavedEntry(saved);

      setCoachCommentPending(true);
      void (async () => {
        try {
          const goal = loadCoachGoal();
          const context = await buildCoachContext(goal);
          const planned = plannedToday;
          const { comment } = await fetchCoachComment({
            context,
            session: {
              id: saved.id,
              date: saved.date,
              title: saved.title,
              durationSecs: saved.durationSecs,
              avgPower: saved.avgPower,
              maxPower: saved.maxPower,
              np: saved.np,
              tss: saved.tss,
              ifactor: saved.ifactor,
              kj: saved.kj,
              avgHr: saved.avgHr,
              decoupling: saved.decoupling,
              compliance: saved.compliance,
            },
            planned: planned
              ? {
                  id: planned.id,
                  date: planned.date,
                  title: planned.title,
                  entryType: planned.entryType,
                  durationSecs: planned.durationSecs,
                  avgPower: planned.avgPower,
                  hasSeries: false,
                  plannedTss: planned.plannedTss,
                  sessionType: planned.sessionType,
                  notes: planned.notes,
                }
              : null,
            evaluation,
            athleteProfile: loadAthleteProfile(),
          });
          setCoachComment(comment);
          const latest = (await listCalendar().catch(() => [])).find((e) => e.id === saved.id);
          const next = { ...(latest ?? saved), coachComment: comment };
          await saveCalendarEntry(next);
          setLastSavedEntry(next);
        } catch {
          // rules eval only
        } finally {
          setCoachCommentPending(false);
        }
      })();
    } catch {
      // non-blocking
    }
  }

  async function handleSessionFeedback(rpe: number, feel: string) {
    if (!lastSavedEntry) return;
    const latest = (await listCalendar().catch(() => [])).find((e) => e.id === lastSavedEntry.id);
    const next = { ...(latest ?? lastSavedEntry), rpe, feel: feel || undefined };
    await saveCalendarEntry(next);
    setLastSavedEntry(next);
  }

  const startGym = useCallback((workout: GymWorkout, entry?: CalendarEntry) => {
    setGymStart({ workout, entry });
    setScreen("gym");
  }, []);
  const clearGymStart = useCallback(() => setGymStart(null), []);

  if (authLoading) {
    return (
      <div className="login-shell">
        <div className="login-page">
          <Skeleton rows={4} />
        </div>
      </div>
    );
  }

  if (!auth) {
    if (membershipError) {
      return (
        <MembershipBlockedPage
          message={membershipError}
          onBackToLogin={() => setMembershipError(null)}
        />
      );
    }

    return (
      <LoginPage
        onLogin={(session) => void handleLogin(session)}
        onMembershipBlocked={(message) => setMembershipError(message)}
      />
    );
  }

  if (screen === "worldRide" && worldChoice && WorldRidePage) {
    return (
      <Suspense fallback={<p className="muted-copy">Caricamento...</p>}>
        <WorldRidePage
          choice={worldChoice}
          connection={connection}
          telemetry={telemetry}
          profile={profile}
          onExit={() => setScreen("world")}
          onSessionEnd={(s, result) => void handleSessionEnd(s, result)}
        />
      </Suspense>
    );
  }

  const navigate = (next: Screen) => {
    if (next === "live" && connection.status === "connected") {
      setScreen("live");
    } else if (next !== "live") {
      setScreen(next);
    }
  };
  // La finestra stretta dell'app desktop tiene la colonna: lì servono Pedala, Storico e Progressi.
  const phone = mobileShell && !isTauri();
  const navProps = {
    current: screen,
    connected: connection.status === "connected",
    mobile: phone,
    onNavigate: navigate,
  };

  return (
    <div className={`app-shell${phone ? " app-shell--mobile" : ""}`}>
      <AppNav {...navProps} />

      <main className="app-main">
        <SectionTabs {...navProps} />

        {screen === "connect" && (
          <ConnectPage
            scanResults={scanResults}
            connection={connection}
            onClearScan={() => setScanResults([])}
            onConnected={() => setScreen("live")}
          />
        )}

        {screen === "world" && WorldPage && (
          <Suspense fallback={<p className="muted-copy">Caricamento...</p>}>
            <WorldPage
              connected={connection.status === "connected"}
              riderKg={profile.weightKg}
              workout={activeWorkout}
              onConnect={() => setScreen("connect")}
              onStart={(choice) => {
                setWorldChoice(choice);
                setScreen("worldRide");
              }}
            />
          </Suspense>
        )}

        {screen === "live" && (
          <LiveRidePage
            connection={connection}
            telemetry={telemetry}
            profile={profile}
            activeWorkout={activeWorkout}
            onClearWorkout={() => setActiveWorkout(null)}
            onBack={() => setScreen("connect")}
            onSessionEnd={(s) => void handleSessionEnd(s)}
          />
        )}

        {screen === "summary" && summary && (
          <SessionEndPage
            summary={summary}
            stats={sessionStats}
            records={newRecords}
            evaluation={sessionEval}
            coachComment={coachComment}
            coachCommentPending={coachCommentPending}
            savedEntry={lastSavedEntry}
            onSaveFeedback={handleSessionFeedback}
            onOpenLeaderboard={() => setScreen("leaderboard")}
            onDone={() => {
              setSummary(null);
              setSessionStats(null);
              setNewRecords([]);
              setSessionEval(null);
              setCoachComment(null);
              setCoachCommentPending(false);
              setScreen(connection.status === "connected" ? "live" : "connect");
            }}
          />
        )}

        {screen === "profile" && (
          <>
            <ProfilePage member={auth.member} onLogout={() => void handleLogout()} />
            <Card title="Aspetto" className="page">
              <ThemeSwitch />
            </Card>
          </>
        )}

        {screen === "workouts" && (
          <WorkoutBuilderPage
            onStartWorkout={
              // sul telefono (web) non c'è il rullo: si consultano, si creano e si esportano
              mobileShell && !isTauri()
                ? undefined
                : (workout) => {
                    setActiveWorkout(workout);
                    setScreen(connection.status === "connected" ? "live" : "connect");
                  }
            }
          />
        )}

        {screen === "today" && (
          <TodayPage
            onStartGym={startGym}
            onOpenGym={() => setScreen("gym")}
            onStartWorkout={
              // sul telefono (web) il rullo non c'è
              mobileShell && !isTauri()
                ? undefined
                : (workout) => {
                    setActiveWorkout(workout);
                    setScreen(connection.status === "connected" ? "live" : "connect");
                  }
            }
          />
        )}

        {screen === "gym" && <GymPage startRequest={gymStart} onStartHandled={clearGymStart} />}

        {screen === "calendar" &&
          (mobileShell ? (
            <MobileCalendarPage onStartGym={startGym} onOpenGym={() => setScreen("gym")} />
          ) : (
            <CalendarPage
              onStartGym={startGym}
              onOpenGym={() => setScreen("gym")}
              onStartWorkout={(workout) => {
                setActiveWorkout(workout);
                setScreen(connection.status === "connected" ? "live" : "connect");
              }}
            />
          ))}

        {screen === "coach" && (
          <CoachPage
            compact={mobileShell}
            onOpenProfile={() => setScreen("profile")}
            onStartWorkout={(workout) => {
              setActiveWorkout(workout);
              setScreen(connection.status === "connected" ? "live" : "connect");
            }}
          />
        )}

        {screen === "history" && <HistoryPage />}

        {screen === "lab" && <LabPage />}

        {screen === "leaderboard" && <LeaderboardPage member={auth.member} />}

      </main>
    </div>
  );
}

export default App;
