import { useEffect, useState } from "react";
import { Alert, Card, PageHeader, Switch, ThemeSwitch } from "../components/ui";
import { getProfile, saveProfile } from "../hooks/useStorage";
import {
  connectStrava,
  disconnectStrava,
  getStravaStatus,
  setStravaAutoUpload,
} from "../hooks/useStrava";
import { syncStrava } from "../lib/stravaSync";
import { amaroJson } from "../lib/amaroAuth";
import type { StravaStatus } from "../hooks/useStrava";
import type { AmaroMember, UserProfile } from "../types";
import "../styles/progress.css";

interface ProfilePageProps {
  member?: AmaroMember;
  onLogout?: () => void;
}

export function ProfilePage({ member, onLogout }: ProfilePageProps) {
  const [profile, setProfile] = useState<UserProfile>({
    name: "",
    heightCm: 175,
    weightKg: 70,
    ftpWatts: 200,
  });
  const [stravaStatus, setStravaStatus] = useState<StravaStatus | null>(null);
  const [saved, setSaved] = useState(false);
  const [stravaBusy, setStravaBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [stravaError, setStravaError] = useState<string | null>(null);
  const [syncNote, setSyncNote] = useState<string | null>(null);

  useEffect(() => {
    void Promise.all([getProfile(), getStravaStatus()])
      .then(([loadedProfile, status]) => {
        setProfile(loadedProfile);
        setStravaStatus(status);
      })
      .catch((e) => setError(String(e)));
  }, []);

  async function handleSave() {
    setError(null);
    try {
      await saveProfile(profile);
      setSaved(true);
      window.setTimeout(() => setSaved(false), 2000);
    } catch (e) {
      setError(String(e));
    }
  }

  async function handleConnectStrava() {
    setStravaError(null);
    setStravaBusy(true);
    try {
      const status = await connectStrava();
      setStravaStatus(status);
    } catch (e) {
      setStravaError(String(e));
    } finally {
      setStravaBusy(false);
    }
  }

  async function handleDisconnectStrava() {
    setStravaError(null);
    setStravaBusy(true);
    try {
      const status = await disconnectStrava();
      setStravaStatus(status);
    } catch (e) {
      setStravaError(String(e));
    } finally {
      setStravaBusy(false);
    }
  }

  async function handleToggleAutoUpload(enabled: boolean) {
    setStravaError(null);
    try {
      const status = await setStravaAutoUpload(enabled);
      setStravaStatus(status);
    } catch (e) {
      setStravaError(String(e));
    }
  }

  function numberField(key: "birthYear" | "hrMax" | "hrRest" | "lthr" | "lthrRun", label: string, min: number, max: number) {
    return (
      <label className="field">
        <span>{label}</span>
        <input
          type="number"
          inputMode="numeric"
          min={min}
          max={max}
          value={profile[key] ?? ""}
          placeholder="opzionale"
          onChange={(e) => setProfile({ ...profile, [key]: e.target.value ? Number(e.target.value) : undefined })}
        />
      </label>
    );
  }

  return (
    <section className="page profile-page">
      <PageHeader title="Profilo" sub={member?.email} />

      <div className="profile-grid">
        <form
          className="card"
          onSubmit={(e) => {
            e.preventDefault();
            void handleSave();
          }}
          noValidate
        >
          <div className="card__head">
            <h3>I tuoi dati</h3>
            <span className="profile-derived num">
              {(profile.ftpWatts / profile.weightKg).toFixed(2)} W/kg · BMI {(profile.weightKg / Math.pow(profile.heightCm / 100, 2)).toFixed(1)}
            </span>
          </div>

          <div className="profile-fields">
            <label className="field profile-fields__wide">
              <span>Nome</span>
              <input type="text" value={profile.name} onChange={(e) => setProfile({ ...profile, name: e.target.value })} placeholder="Il tuo nome" />
            </label>
            <label className="field">
              <span>FTP (W)</span>
              <input type="number" inputMode="numeric" min={50} max={500} step={5} value={profile.ftpWatts} onChange={(e) => setProfile({ ...profile, ftpWatts: Number(e.target.value) })} />
            </label>
            <label className="field">
              <span>Peso (kg)</span>
              <input type="number" inputMode="decimal" min={30} max={200} step={0.1} value={profile.weightKg} onChange={(e) => setProfile({ ...profile, weightKg: Number(e.target.value) })} />
            </label>
            <label className="field">
              <span>Altezza (cm)</span>
              <input type="number" inputMode="numeric" min={120} max={230} value={profile.heightCm} onChange={(e) => setProfile({ ...profile, heightCm: Number(e.target.value) })} />
            </label>
            <label className="field">
              <span>Sesso</span>
              <select value={profile.sex ?? ""} onChange={(e) => setProfile({ ...profile, sex: (e.target.value || undefined) as UserProfile["sex"] })}>
                <option value="">Non indicato</option>
                <option value="m">Uomo</option>
                <option value="f">Donna</option>
              </select>
            </label>
            {numberField("birthYear", "Anno di nascita", 1930, 2020)}
            {numberField("hrMax", "FC massima (bpm)", 120, 230)}
            {numberField("hrRest", "FC a riposo (bpm)", 30, 100)}
            {numberField("lthr", "LTHR bici (bpm)", 100, 210)}
            {numberField("lthrRun", "Soglia corsa (bpm)", 100, 220)}
          </div>

          <details className="lab-more">
            <summary>Cos'è la LTHR</summary>
            <p>
              La FC media degli ultimi 20' di un test di 30' da solo: serve per le zone FC e il TSS da frequenza cardiaca. I test del
              lattato si inseriscono in Analisi.
            </p>
          </details>

          <button type="submit" className="btn btn--primary profile-save">
            Salva profilo
          </button>
          {saved && <Alert tone="ok">Profilo salvato</Alert>}
          {error && <Alert>{error}</Alert>}
        </form>

        <div>
          <Card
            title="Strava"
            actions={stravaStatus?.connected && <span className="chip chip--ok">Collegato</span>}
          >
            <div className="profile-actions">
              {stravaStatus?.connected ? (
                <>
                  {!stravaStatus.canRead && (
                    <button type="button" className="btn btn--tonal" disabled={stravaBusy} onClick={() => void handleConnectStrava()}>
                      Ricollega per la lettura
                    </button>
                  )}
                  {stravaStatus.canRead && (
                    <button
                      type="button"
                      className="btn btn--tonal"
                      disabled={stravaBusy}
                  onClick={() => {
                    setStravaBusy(true);
                    setSyncNote(null);
                    void syncStrava({ force: true, onProgress: setSyncNote })
                      .then(async (r) => {
                        setSyncNote(`Importate ${r.imported} attività.${r.note ? ` ${r.note}` : ""}`);
                        setStravaStatus(await getStravaStatus());
                      })
                      .catch((e) => setStravaError(String(e)))
                      .finally(() => setStravaBusy(false));
                  }}
                >
                      {stravaBusy ? "Sincronizzo…" : "Sincronizza ora"}
                    </button>
                  )}
                  {stravaStatus.canRead && (
                    <button
                      type="button"
                      className="btn"
                      disabled={stravaBusy}
            onClick={() => {
              setStravaBusy(true);
              void amaroJson<{ athlete?: { weight?: number; ftp?: number } }>("/api/wattlab/strava/athlete")
                .then((data) => {
                  const w = data.athlete?.weight;
                  const ftp = data.athlete?.ftp;
                  const next = { ...profile };
                  const notes: string[] = [];
                  if (w && w > 30 && (profile.weightKg === 70 || !profile.weightKg)) {
                    next.weightKg = Math.round(w * 10) / 10;
                    notes.push(`peso ${next.weightKg} kg`);
                  } else if (w && Math.abs(w - profile.weightKg) >= 1 && window.confirm(`Strava indica ${w} kg. Sostituire ${profile.weightKg} kg?`)) {
                    next.weightKg = Math.round(w * 10) / 10;
                    notes.push(`peso ${next.weightKg} kg`);
                  }
                  if (ftp && ftp > 50 && (profile.ftpWatts === 200 || !profile.ftpWatts)) {
                    next.ftpWatts = ftp;
                    notes.push(`FTP ${ftp} W`);
                  } else if (ftp && ftp !== profile.ftpWatts && window.confirm(`Strava indica FTP ${ftp} W. Sostituire ${profile.ftpWatts} W?`)) {
                    next.ftpWatts = ftp;
                    notes.push(`FTP ${ftp} W`);
                  }
                  setProfile(next);
                  setSyncNote(notes.length ? `Da Strava: ${notes.join(", ")}. Premi Salva profilo.` : "Nessun dato nuovo da Strava.");
                })
                .catch((e) => setStravaError(String(e)))
                .finally(() => setStravaBusy(false));
            }}
          >
                      Importa peso e FTP
                    </button>
                  )}
                  <button type="button" className="btn btn--ghost" disabled={stravaBusy} onClick={() => void handleDisconnectStrava()}>
                    Disconnetti
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  className="btn btn--tonal"
                  disabled={stravaBusy || stravaStatus?.configured === false}
                  onClick={() => void handleConnectStrava()}
                >
                  {stravaBusy ? "In attesa di autorizzazione…" : "Collega Strava"}
                </button>
              )}
            </div>

            {stravaStatus?.connected && !stravaStatus.canRead && (
              <Alert>Strava è collegato solo in scrittura. Premi «Ricollega per la lettura» e autorizza le attività.</Alert>
            )}
            {stravaStatus?.configured === false && <Alert>Strava non è ancora configurato sul server Amaro. Contatta la segreteria.</Alert>}

            {stravaStatus?.connected && (
              <Switch
                checked={!!stravaStatus.autoUpload}
                onChange={(on) => void handleToggleAutoUpload(on)}
                label="Carica a fine sessione"
                hint={stravaStatus.athleteId ? `Atleta #${stravaStatus.athleteId}` : undefined}
              />
            )}
            {syncNote && <Alert tone="ok">{syncNote}</Alert>}
            {stravaError && <Alert>{stravaError}</Alert>}
          </Card>

          <Card title="Aspetto">
            <ThemeSwitch />
          </Card>

          {onLogout && (
            <button type="button" className="btn btn--ghost btn--block" onClick={onLogout}>
              Esci dall&apos;account
            </button>
          )}
        </div>
      </div>
    </section>
  );
}
