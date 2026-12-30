import { buildFit } from "../../shared/engine/fitWriter.mjs";
import type { CalendarEntry } from "../types";
import { isTauri } from "./runtime";

/** Serve la serie dei dati: senza, il file sarebbe vuoto. */
export function canExportFit(entry: CalendarEntry): boolean {
  return Boolean(entry.series?.length);
}

function fitFileName(entry: CalendarEntry): string {
  const title = entry.title
    .normalize("NFKD")
    .replace(/[^a-zA-Z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 50);
  return `${entry.date}_${title || "uscita"}.fit`;
}

/**
 * Salva in .fit un'uscita dello Storico. Desktop: "Salva con nome"; browser: scarica il file.
 * Nello Storico c'è solo il giorno, non l'ora: l'inizio è messo a mezzogiorno.
 * Ritorna il percorso salvato, "download" oppure null se annullato.
 */
export async function downloadEntryFit(entry: CalendarEntry): Promise<string | null> {
  const bytes = buildFit({
    startMs: new Date(`${entry.date.slice(0, 10)}T12:00:00`).getTime(),
    durationSecs: entry.durationSecs,
    distanceM: entry.distanceM,
    sport: entry.sport,
    elevationM: entry.elevationM,
    // le uscite nel mondo 3D si riconoscono dal titolo (con un allenamento, il suo nome viene prima)
    virtual: entry.title.includes("Percorso · ") || entry.title.includes("Amaralta · "),
    points: entry.series ?? [],
  });
  const fileName = fitFileName(entry);
  if (isTauri()) {
    const { invoke } = await import("@tauri-apps/api/core");
    return (await invoke<string | null>("save_fit", { fileName, content: Array.from(bytes) })) ?? null;
  }
  const url = URL.createObjectURL(new Blob([bytes.slice().buffer], { type: "application/octet-stream" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = fileName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
  return "download";
}
