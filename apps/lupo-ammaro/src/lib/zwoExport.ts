import { isTauri } from "./runtime";
// Esportazione allenamenti in formato Zwift (.zwo).
// Formato: <workout_file> con author, name, description, sportType, tags, workout; la potenza è frazione di FTP.
import type { CoachWorkoutDraft, Workout, WorkoutStepKind } from "../types";

interface Step {
  kind?: WorkoutStepKind | string;
  durationSecs: number;
  targetPctFtp: number;
  label?: string;
}

type AnyBlock = Record<string, unknown>;

function esc(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;")
    // caratteri di controllo non ammessi in XML 1.0
    .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, "");
}

function frac(pct: unknown): string {
  const n = Number(pct);
  return (Math.max(0, Number.isFinite(n) ? n : 0) / 100).toFixed(2);
}

function secs(v: unknown): number {
  return Math.max(1, Math.round(Number(v) || 0));
}

function textEvent(label?: string): string {
  const msg = label?.trim();
  return msg ? `<textevent timeoffset="0" message="${esc(msg)}"/>` : "";
}

function element(name: string, attrs: Record<string, string | number>, label?: string): string {
  const a = Object.entries(attrs)
    .map(([k, v]) => `${k}="${v}"`)
    .join(" ");
  const ev = textEvent(label);
  return ev ? `<${name} ${a}>${ev}</${name}>` : `<${name} ${a}/>`;
}

function stepXml(s: Step): string {
  const d = secs(s.durationSecs);
  return element("SteadyState", { Duration: d, Power: frac(s.targetPctFtp) }, s.label);
}

function rampXml(b: AnyBlock): string {
  const d = secs(b.durationSecs);
  const lo = frac(b.targetPctFtp);
  const hi = frac(b.targetEndPctFtp);
  const label = typeof b.label === "string" ? b.label : undefined;
  const kind = b.kind;
  if (lo !== hi && kind === "warmup") return element("Warmup", { Duration: d, PowerLow: lo, PowerHigh: hi }, label);
  if (lo !== hi && kind === "cooldown") return element("Cooldown", { Duration: d, PowerLow: lo, PowerHigh: hi }, label);
  return element("Ramp", { Duration: d, PowerLow: lo, PowerHigh: hi }, label);
}

function blockXml(raw: AnyBlock): string[] {
  const steps = raw.steps as Step[] | undefined;
  if (raw.type === "repeat" || (Array.isArray(steps) && raw.count)) {
    const count = Math.max(1, Math.round(Number(raw.count) || 1));
    const list = (steps ?? []).filter((s) => Number(s.durationSecs) > 0);
    if (list.length === 2) {
      return [
        element(
          "IntervalsT",
          {
            Repeat: count,
            OnDuration: secs(list[0].durationSecs),
            OffDuration: secs(list[1].durationSecs),
            OnPower: frac(list[0].targetPctFtp),
            OffPower: frac(list[1].targetPctFtp),
          },
          list[0].label,
        ),
      ];
    }
    const out: string[] = [];
    for (let n = 0; n < count; n++) for (const s of list) out.push(stepXml(s));
    return out;
  }
  if (!(Number(raw.durationSecs) > 0)) return [];
  if (raw.type === "ramp") return [rampXml(raw)];
  const label = typeof raw.label === "string" ? raw.label : undefined;
  const d = secs(raw.durationSecs);
  return [element("SteadyState", { Duration: d, Power: frac(raw.targetPctFtp) }, label)];
}

export function workoutToZwo(
  workout: Workout | CoachWorkoutDraft,
  opts: { author?: string; description?: string } = {},
): string {
  const blocks = (workout.blocks ?? []) as unknown as AnyBlock[];
  const body = blocks.flatMap(blockXml).map((l) => `    ${l}`).join("\n");
  const description = opts.description ?? workout.description ?? "";
  return [
    `<?xml version="1.0" encoding="UTF-8"?>`,
    `<workout_file>`,
    `  <author>${esc(opts.author ?? "Lupo Ammaro")}</author>`,
    `  <name>${esc(workout.name || "Allenamento")}</name>`,
    `  <description>${esc(description)}</description>`,
    `  <sportType>bike</sportType>`,
    `  <tags/>`,
    `  <workout>`,
    body,
    `  </workout>`,
    `</workout_file>`,
    ``,
  ].join("\n");
}

export function zwoFileName(name: string): string {
  const clean = name
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/[^a-zA-Z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60);
  return `${clean || "allenamento"}.zwo`;
}

/**
 * Esporta l'allenamento per Zwift. Desktop: "Salva con nome" che parte dalla cartella
 * degli allenamenti di Zwift (comando Rust `save_zwo`). Web: scarica il file.
 * Ritorna il percorso salvato (desktop), "download" (web) o null se annullato.
 */
export async function downloadZwo(
  workout: Workout | CoachWorkoutDraft,
  opts?: { author?: string; description?: string },
): Promise<string | null> {
  const content = workoutToZwo(workout, opts);
  const fileName = zwoFileName(workout.name);
  if (isTauri()) {
    const { invoke } = await import("@tauri-apps/api/core");
    return (await invoke<string | null>("save_zwo", { fileName, content })) ?? null;
  }
  const blob = new Blob([content], { type: "application/xml;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = fileName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
  return "download";
}
