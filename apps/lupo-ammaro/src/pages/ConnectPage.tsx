import { useState } from "react";
import {
  connectTrainer,
  disconnectTrainer,
  startScan,
  stopScan,
} from "../hooks/useBle";
import { SensorsPanel } from "../components/SensorsPanel";
import { Alert, Card, EmptyState, PageHeader } from "../components/ui";
import { openDownloadPortal } from "../lib/amaroAuth";
import { isTauri } from "../lib/runtime";
import type { ConnectionState, ScanResult } from "../types";

interface ConnectPageProps {
  scanResults: ScanResult[];
  connection: ConnectionState;
  onConnected: () => void;
  onClearScan: () => void;
}

export function ConnectPage({
  scanResults,
  connection,
  onConnected,
  onClearScan,
}: ConnectPageProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleScan() {
    setError(null);
    onClearScan();
    setBusy(true);
    try {
      await startScan();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg.replace(/^error,\s*/i, ""));
    } finally {
      setBusy(false);
    }
  }

  async function handleStopScan() {
    setBusy(true);
    try {
      await stopScan();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg.replace(/^error,\s*/i, ""));
    } finally {
      setBusy(false);
    }
  }

  async function handleConnect(deviceId: string) {
    setError(null);
    setBusy(true);
    try {
      await connectTrainer(deviceId);
      onConnected();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg.replace(/^error,\s*/i, ""));
    } finally {
      setBusy(false);
    }
  }

  async function handleDisconnect() {
    setBusy(true);
    try {
      await disconnectTrainer();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg.replace(/^error,\s*/i, ""));
    } finally {
      setBusy(false);
    }
  }

  if (!isTauri()) {
    return (
      <section className="page page--narrow connect-page">
        <PageHeader title="Rullo" />
        <Card>
          <EmptyState
            title="Il rullo si collega dall'app per Windows"
            text="Dal browser hai calendario, allenamenti, coach e storico."
          >
            <button type="button" className="btn btn--primary" onClick={() => void openDownloadPortal()}>
              Scarica l'app desktop
            </button>
          </EmptyState>
        </Card>
      </section>
    );
  }

  const connected = connection.status === "connected";
  const scanning = connection.status === "scanning";
  const connecting = connection.status === "connecting";
  const failure = error || connection.error;

  return (
    <section className="page page--narrow connect-page">
      <PageHeader title="Rullo" />

      <Card>
        <div className="trainer-status">
          <span
            className={`trainer-status__dot${connected ? " trainer-status__dot--on" : scanning || connecting ? " trainer-status__dot--busy" : ""}`}
            aria-hidden
          />
          <div aria-live="polite">
            <strong>
              {connected
                ? connection.deviceName
                : connecting
                  ? "Connessione in corso…"
                  : scanning
                    ? "Cerco dispositivi FTMS…"
                    : "Nessun rullo collegato"}
            </strong>
            <span>
              {connected
                ? "Collegato"
                : connecting
                  ? "Pedala sul rullo per tenerlo sveglio via Bluetooth."
                  : "Rullo smart Bluetooth (FTMS)"}
            </span>
          </div>
        </div>

        <div className="connect-actions">
          {connected ? (
            <>
              <button type="button" className="btn btn--primary btn--large" onClick={onConnected}>
                Vai alla sessione live
              </button>
              <button
                type="button"
                className="btn btn--ghost btn--large"
                disabled={busy}
                onClick={() => void handleDisconnect()}
              >
                Disconnetti
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                className="btn btn--primary btn--large"
                disabled={busy || scanning}
                onClick={() => void handleScan()}
              >
                {scanning ? "Scansione..." : "Cerca rulli"}
              </button>
              {scanning && (
                <button
                  type="button"
                  className="btn btn--ghost btn--large"
                  disabled={busy}
                  onClick={() => void handleStopScan()}
                >
                  Ferma
                </button>
              )}
            </>
          )}
        </div>

        {failure && <Alert>{failure}</Alert>}

        {!connected && scanResults.length > 0 && (
          <ul className="list">
            {scanResults.map((device) => (
              <li key={device.id} className="list__item">
                <div className="list__main">
                  <strong>{device.name}</strong>
                  <span className="list__sub">{device.hasFtms ? "FTMS" : "No FTMS"}</span>
                </div>
                <button
                  type="button"
                  className="btn btn--tonal btn--small"
                  disabled={busy || connecting}
                  onClick={() => void handleConnect(device.id)}
                >
                  Connetti
                </button>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <SensorsPanel trainerId={connected ? connection.deviceId : undefined} />
    </section>
  );
}
