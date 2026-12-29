import { useEffect, useMemo, useRef, useState } from "react";
import { getPersonalRecords, listCalendar, todayIso } from "./useStorage";
import { athleteModel } from "../../shared/engine/physiology.mjs";
import type { CalendarEntry, Telemetry, UserProfile } from "../types";

/** W' residuo durante la pedalata, 0–1. `null` finché il modello dell'atleta non è pronto. */
export function useWBalance(profile: UserProfile, telemetry: Telemetry | null, active: boolean): number | null {
  const [entries, setEntries] = useState<CalendarEntry[] | null>(null);
  const [records, setRecords] = useState<Awaited<ReturnType<typeof getPersonalRecords>> | null>(null);
  const [left, setLeft] = useState<number | null>(null);
  const state = useRef({ joules: null as number | null, lastMs: null as number | null });

  useEffect(() => {
    void listCalendar().then(setEntries).catch(() => setEntries([]));
    void getPersonalRecords().then(setRecords).catch(() => setRecords(null));
  }, []);

  const model = useMemo(
    () => (entries ? athleteModel(profile, entries, { records, today: todayIso() }) : null),
    [profile, entries, records],
  );

  useEffect(() => {
    if (!active) state.current.lastMs = null;
  }, [active]);

  useEffect(() => {
    if (!model || !active || !telemetry) return;
    const st = state.current;
    const { cp, wPrime } = model;
    st.joules ??= wPrime;
    const dt = st.lastMs == null ? 0 : Math.min(3, Math.max(0, (telemetry.timestampMs - st.lastMs) / 1000));
    st.lastMs = telemetry.timestampMs;
    const power = Math.max(0, telemetry.power ?? 0);
    st.joules += power > cp ? -(power - cp) * dt : ((cp - power) * (wPrime - st.joules) * dt) / wPrime;
    st.joules = Math.min(wPrime, Math.max(0, st.joules));
    setLeft(st.joules / wPrime);
  }, [model, active, telemetry]);

  return left;
}
