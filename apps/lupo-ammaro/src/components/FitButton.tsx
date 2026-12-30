import { useState } from "react";
import { canExportFit, downloadEntryFit } from "../lib/fitExport";
import type { CalendarEntry } from "../types";

/** "Salva .fit" per un'uscita dello Storico. */
export function FitButton({ entry }: { entry: CalendarEntry }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ text: string; error?: boolean } | null>(null);

  if (!canExportFit(entry)) {
    return <p className="muted-copy">Questa uscita non ha i dati secondo per secondo: non si può salvare in .fit.</p>;
  }

  async function save() {
    setBusy(true);
    setMsg(null);
    try {
      const res = await downloadEntryFit(entry);
      if (res) setMsg({ text: res === "download" ? "File scaricato." : `Salvato: ${res}` });
    } catch (e) {
      setMsg({ text: `Salvataggio non riuscito: ${e instanceof Error ? e.message : String(e)}`, error: true });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="fit-button">
      <button type="button" className="btn" disabled={busy} onClick={() => void save()}>
        {busy ? "Salvo…" : "Salva .fit"}
      </button>
      <p className={msg?.error ? "error-banner" : "muted-copy"} role="status">
        {msg?.text ?? "L'ora di inizio non è nello Storico: nel file risulta mezzogiorno."}
      </p>
    </div>
  );
}
