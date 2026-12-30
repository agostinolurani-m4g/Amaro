import { invoke } from "@tauri-apps/api/core";
import { listen, UnlistenFn } from "@tauri-apps/api/event";
import { useEffect, useState } from "react";
import type {
  ConnectionState,
  ScanResult,
  SensorList,
  SensorScanResult,
  SensorState,
  Telemetry,
} from "../types";
import { isTauri } from "../lib/runtime";

const defaultConnection: ConnectionState = { status: "disconnected" };

function isKnownTrainerName(name: string): boolean {
  const trimmed = name.trim();
  if (!trimmed) return false;
  const lower = trimmed.toLowerCase();
  return !["unknown", "unknown trainer", "(unknown)", "n/a", "unnamed"].includes(lower);
}

export function useBleEvents() {
  const [scanResults, setScanResults] = useState<ScanResult[]>([]);
  const [connection, setConnection] = useState<ConnectionState>(defaultConnection);
  const [telemetry, setTelemetry] = useState<Telemetry | null>(null);

  useEffect(() => {
    if (!isTauri()) return;
    const unlisteners: UnlistenFn[] = [];

    void (async () => {
      unlisteners.push(
        await listen<ScanResult>("scan-result", (event) => {
          if (!isKnownTrainerName(event.payload.name)) return;
          setScanResults((prev) => {
            if (prev.some((d) => d.id === event.payload.id)) return prev;
            return [...prev, event.payload];
          });
        }),
      );

      unlisteners.push(
        await listen<ConnectionState>("connection-state", (event) => {
          setConnection(event.payload);
        }),
      );

      unlisteners.push(
        await listen<Telemetry>("telemetry", (event) => {
          setTelemetry(event.payload);
        }),
      );
    })();

    return () => {
      unlisteners.forEach((u) => void u());
    };
  }, []);

  return { scanResults, connection, telemetry, setScanResults, setConnection };
}

export async function startScan() {
  await invoke("start_scan");
}

export async function stopScan() {
  await invoke("stop_scan");
}

export async function connectTrainer(deviceId: string) {
  await invoke("connect_trainer", { deviceId });
}

export async function disconnectTrainer() {
  await invoke("disconnect_trainer");
}

export async function setControlMode(
  mode: "erg" | "resistance" | "sim",
  options: {
    targetPower?: number;
    resistance?: number;
    simulation?: { gradePercent: number; windSpeedMs: number };
  } = {},
) {
  await invoke("set_control_mode", { mode, ...options });
}

export async function setTargetPower(watts: number) {
  await invoke("set_target_power", { watts });
}

export async function startSession() {
  await invoke("start_session");
}

/** Velocità, distanza e quota del mondo 3D per la registrazione (scade dopo 5 s); `null` lo spegne. */
export async function setVirtualState(
  state: { speedKmh: number; distanceM: number; elevationM: number } | null,
): Promise<void> {
  await invoke("set_virtual_state", { state });
}

export async function pauseSession() {
  await invoke("pause_session");
}

export async function resumeSession() {
  await invoke("resume_session");
}

export async function endSession() {
  return invoke<import("../types").SessionSummary>("end_session");
}

export async function exportFit() {
  return invoke<string | null>("export_fit");
}

export async function getLastSessionSamples() {
  return invoke<import("../types").SessionSample[]>("get_last_session_samples");
}

const POWER_METER_KEY = "wattlab.sensors.powerMeter";

/** Stato dei sensori aggiuntivi. La riconnessione la gestisce il lato Rust. */
export function useSensors() {
  const [sensors, setSensors] = useState<SensorState[]>([]);
  const [results, setResults] = useState<SensorScanResult[]>([]);
  const [scanning, setScanning] = useState(false);
  const [usePowerMeter, setUsePowerMeter] = useState(false);

  useEffect(() => {
    if (!isTauri()) return;
    let active = true;
    const unlisteners: UnlistenFn[] = [];
    const keep = (unlisten: UnlistenFn) => {
      if (active) unlisteners.push(unlisten);
      else unlisten();
    };

    void (async () => {
      keep(
        await listen<SensorScanResult>("sensor-scan-result", ({ payload }) => {
          setResults((prev) => [...prev.filter((r) => r.id !== payload.id), payload]);
        }),
      );
      keep(await listen<boolean>("sensor-scan-state", ({ payload }) => setScanning(payload)));
      keep(
        await listen<SensorState>("sensor-state", ({ payload }) => {
          setSensors((prev) => {
            if (payload.status === "disconnected") {
              return prev.filter((s) => s.id !== payload.id);
            }
            return prev.some((s) => s.id === payload.id)
              ? prev.map((s) => (s.id === payload.id ? payload : s))
              : [...prev, payload];
          });
        }),
      );

      const list = await invoke<SensorList>("list_sensors");
      if (!active) return;
      setSensors(list.sensors);
      setScanning(list.scanning);
      const enabled = localStorage.getItem(POWER_METER_KEY) === "1";
      setUsePowerMeter(enabled);
      await invoke("set_power_meter_enabled", { enabled });
    })();

    return () => {
      active = false;
      unlisteners.forEach((u) => void u());
    };
  }, []);

  async function choosePowerMeter(enabled: boolean) {
    await invoke("set_power_meter_enabled", { enabled });
    localStorage.setItem(POWER_METER_KEY, enabled ? "1" : "0");
    setUsePowerMeter(enabled);
  }

  function clearResults() {
    setResults([]);
  }

  return { sensors, results, scanning, usePowerMeter, choosePowerMeter, clearResults };
}

export async function startSensorScan() {
  await invoke("start_sensor_scan");
}

export async function stopSensorScan() {
  await invoke("stop_sensor_scan");
}

export async function connectSensor(deviceId: string, name: string) {
  await invoke("connect_sensor", { deviceId, name });
}

export async function disconnectSensor(deviceId: string) {
  await invoke("disconnect_sensor", { deviceId });
}
