import { useEffect, useState } from "react";
import {
  connectSensor,
  disconnectSensor,
  startSensorScan,
  stopSensorScan,
  useSensors,
} from "../hooks/useBle";
import type { SensorKind, SensorScanResult, SensorState } from "../types";
import "../styles/sensors.css";

const STORAGE_KEY = "wattlab.sensors.known";

const KIND_LABELS: Record<SensorKind, string> = {
  hr: "Cardio",
  cadence: "Cadenza",
  power: "Potenza",
};

function loadKnown(): SensorScanResult[] {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "[]");
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (s): s is SensorScanResult =>
        typeof s?.id === "string" && typeof s?.name === "string" && Array.isArray(s?.kinds),
    );
  } catch {
    return [];
  }
}

function kindsText(kinds: SensorKind[]) {
  return kinds.map((k) => KIND_LABELS[k]).join(" · ");
}

function liveValues(sensor: SensorState) {
  const values: string[] = [];
  if (sensor.kinds.includes("hr")) values.push(`${sensor.heartRate ?? "--"} bpm`);
  if (sensor.kinds.includes("cadence")) {
    values.push(`${sensor.cadence != null ? Math.round(sensor.cadence) : "--"} rpm`);
  }
  if (sensor.kinds.includes("power")) values.push(`${sensor.power ?? "--"} W`);
  return values.join(" · ");
}

export function SensorsPanel({ trainerId }: { trainerId?: string }) {
  const { sensors, results, scanning, usePowerMeter, choosePowerMeter, clearResults } =
    useSensors();
  const [known, setKnown] = useState<SensorScanResult[]>(loadKnown);
  const [error, setError] = useState<string | null>(null);

  // Ricorda i sensori che si sono collegati davvero.
  useEffect(() => {
    setKnown((prev) => {
      let next = prev;
      for (const { id, name, kinds, status } of sensors) {
        if (status !== "connected") continue;
        const old = next.find((k) => k.id === id);
        if (old && old.name === name && old.kinds.join() === kinds.join()) continue;
        next = [...next.filter((k) => k.id !== id), { id, name, kinds }];
      }
      if (next !== prev) localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
      return next;
    });
  }, [sensors]);

  async function run(action: () => Promise<void>) {
    setError(null);
    try {
      await action();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg.replace(/^error,\s*/i, ""));
    }
  }

  function forget(id: string) {
    const next = known.filter((k) => k.id !== id);
    localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    setKnown(next);
  }

  const active = new Set(sensors.map((s) => s.id));
  const remembered = known.filter((k) => !active.has(k.id));
  const rememberedIds = new Set(remembered.map((k) => k.id));
  const found = results.filter(
    (r) => !active.has(r.id) && !rememberedIds.has(r.id) && r.id !== trainerId,
  );
  const hasPowerMeter = sensors.some((s) => s.kinds.includes("power"));

  return (
    <div className="connect-panel sensors-panel">
      <h2>Cardio e sensori</h2>
      <div className="connect-panel__actions">
        <button
          type="button"
          className="btn btn--primary"
          disabled={scanning}
          onClick={() => {
            clearResults();
            void run(startSensorScan);
          }}
        >
          {scanning ? "Ricerca in corso..." : "Cerca sensori"}
        </button>
        {scanning && (
          <button type="button" className="btn btn--ghost" onClick={() => void run(stopSensorScan)}>
            Ferma ricerca
          </button>
        )}
      </div>

      {error && <p className="error-banner">{error}</p>}

      {sensors.length > 0 && (
        <ul className="device-list">
          {sensors.map((sensor) => (
            <li key={sensor.id} className="device-item">
              <div>
                <strong>{sensor.name}</strong>
                <span>
                  {sensor.status === "connecting" && "Collegamento in corso..."}
                  {sensor.status === "reconnecting" && "Segnale perso, mi ricollego..."}
                  {sensor.status === "connected" && kindsText(sensor.kinds)}
                  {sensor.battery != null && ` · batteria ${sensor.battery}%`}
                </span>
              </div>
              <div className="sensors-panel__side">
                {sensor.status === "connected" && (
                  <span className="sensors-panel__value">{liveValues(sensor)}</span>
                )}
                <button
                  type="button"
                  className="btn btn--small"
                  onClick={() => void run(() => disconnectSensor(sensor.id))}
                >
                  Scollega
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}

      {hasPowerMeter && (
        <label className="sensors-panel__switch">
          <input
            type="checkbox"
            checked={usePowerMeter}
            onChange={(e) => {
              const enabled = e.target.checked;
              void run(() => choosePowerMeter(enabled));
            }}
          />
          <span>
            Usa la potenza del misuratore al posto di quella del rullo. In ERG il rullo continua a
            regolarsi sulla propria misura.
          </span>
        </label>
      )}

      {remembered.length > 0 && (
        <>
          <h3>Già usati</h3>
          <ul className="device-list">
            {remembered.map((device) => (
              <li key={device.id} className="device-item">
                <div>
                  <strong>{device.name}</strong>
                  <span>{kindsText(device.kinds)}</span>
                </div>
                <div className="sensors-panel__side">
                  <button
                    type="button"
                    className="btn btn--small"
                    onClick={() => void run(() => connectSensor(device.id, device.name))}
                  >
                    Collega
                  </button>
                  <button
                    type="button"
                    className="btn btn--small btn--ghost"
                    onClick={() => forget(device.id)}
                  >
                    Dimentica
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </>
      )}

      {(found.length > 0 || scanning) && (
        <ul className="device-list">
          {found.length === 0 && <li className="device-list__empty">Cerco sensori...</li>}
          {found.map((device) => (
            <li key={device.id} className="device-item">
              <div>
                <strong>{device.name}</strong>
                <span>{kindsText(device.kinds)}</span>
              </div>
              <button
                type="button"
                className="btn btn--small"
                onClick={() => void run(() => connectSensor(device.id, device.name))}
              >
                Collega
              </button>
            </li>
          ))}
        </ul>
      )}

      <p className="sensors-panel__note">
        Puoi collegare fascia cardio, sensore di cadenza e misuratore di potenza Bluetooth, anche
        senza rullo. Con l'orologio: molti Garmin, Polar, Coros e Suunto vanno di solito messi in
        modalità "trasmetti frequenza cardiaca" (dipende dal modello). Apple Watch da solo in genere
        non trasmette il battito in Bluetooth standard: serve un'app apposta.
      </p>
    </div>
  );
}
