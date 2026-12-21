// Tipi di execution.mjs (analisi dell'esecuzione di un allenamento).

export interface ExecutionInput {
  /** Punti serie { t: secondi, power?, hr?, cadence?, target? }, anche sottocampionati. */
  points: any[];
  /** Blocchi workout (step / ramp / repeat). Assenti = uscita libera. */
  blocks?: any[] | null;
  ftp: number;
  /** Risultato di athleteModel (usati cp, wPrime, lt1, lt2). */
  model?: any;
  lthr?: number;
  outdoor?: boolean;
}

export interface ExecutionInterval {
  index: number;
  label: string;
  kind: string;
  startSec: number;
  durationSecs: number;
  targetW: number;
  avgW: number | null;
  deltaPct: number | null;
  avgHr: number | null;
  avgCadence: number | null;
  /** Calo % tra primo e ultimo terzo (intervalli >= 60 s). */
  fadePct: number | null;
  done: boolean;
}

export interface ExecutionEffort {
  startSec: number;
  durationSecs: number;
  avgW: number;
  pctFtp: number;
  zone: string;
  avgHr: number | null;
}

export interface ExecutionSummary {
  np: number;
  avgW: number;
  if: number;
  variabilityIndex: number;
  decouplingPct: number | null;
  wbalMinPct: number | null;
  zonePct: Record<"Z1" | "Z2" | "Z3" | "Z4" | "Z5" | "Z6" | "Z7", number>;
  firstHalfW: number;
  secondHalfW: number;
  workIntervalsDone: number;
  workIntervalsPlanned: number;
  qualityAvgDeltaPct: number | null;
  kj: number;
}

export type ExecutionFindingCode =
  | "partenza_forte"
  | "calo_finale"
  | "intervalli_mancati"
  | "sopra_target"
  | "sotto_target"
  | "recuperi_alti"
  | "esecuzione_precisa"
  | "z2_troppo_alta"
  | "deriva_fc"
  | "pacing_negativo"
  | "pacing_calante"
  | "wbal_a_fondo"
  | "variabilita_alta"
  | "cadenza_bassa";

export interface ExecutionFinding {
  code: ExecutionFindingCode;
  severity: "good" | "info" | "warn";
  text: string;
  data: Record<string, unknown>;
}

export interface ExecutionResult {
  mode: "structured" | "free";
  durationSecs: number;
  intervals: ExecutionInterval[];
  efforts: ExecutionEffort[];
  summary: ExecutionSummary;
  findings: ExecutionFinding[];
}

export const MAX_OFFSET_SECS: number;
export function analyzeExecution(input: ExecutionInput): ExecutionResult;
export function describeExecution(result: ExecutionResult): string;
