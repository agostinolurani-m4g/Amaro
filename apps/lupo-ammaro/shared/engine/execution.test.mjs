import { test } from "node:test";
import assert from "node:assert/strict";
import { analyzeExecution, describeExecution } from "./execution.mjs";

const FTP = 250;
const MODEL = { cp: 260, wPrime: 15000, lt1: 170, lt2: 235 };

// 10' @55%, 5 x (5' @110% + 3' @50%), 5' @45%
const BLOCKS = [
  { type: "step", label: "Scaldamento", kind: "warmup", durationSecs: 600, targetPctFtp: 55 },
  {
    type: "repeat",
    count: 5,
    steps: [
      { label: "Lavoro", kind: "interval", durationSecs: 300, targetPctFtp: 110 },
      { label: "Recupero", kind: "recovery", durationSecs: 180, targetPctFtp: 50 },
    ],
  },
  { type: "step", label: "Defaticamento", kind: "cooldown", durationSecs: 300, targetPctFtp: 45 },
];
const PLAN_SECS = 600 + 5 * 480 + 300;

/** Serie sintetica: `mult(workIndex)` scala i soli intervalli; lead = secondi di partenza ritardata. */
function build({ mult = () => 1, recMult = 1, lead = 0, step = 1, cutAt = Infinity, withTarget = false } = {}) {
  const pts = [];
  const total = lead + PLAN_SECS;
  for (let t = 0; t < total; t += step) {
    if (t >= cutAt) break;
    const k = t - lead;
    let w = 0;
    let target = 0;
    if (k >= 0) {
      if (k < 600) w = target = 0.55 * FTP;
      else if (k >= PLAN_SECS - 300) w = target = 0.45 * FTP;
      else {
        const r = k - 600;
        const idx = Math.floor(r / 480);
        const inWork = r % 480 < 300;
        target = (inWork ? 1.1 : 0.5) * FTP;
        w = inWork ? target * mult(idx) : target * recMult;
      }
    }
    w += 2 * Math.sin(t / 3); // rumore deterministico
    const p = { t, power: Math.max(0, Math.round(w)), hr: 120 + Math.round(w / 8), cadence: 90 };
    if (withTarget) p.target = Math.round(target);
    pts.push(p);
  }
  return pts;
}

const codes = (r) => r.findings.map((f) => f.code);
const input = (points, extra = {}) => ({ points, blocks: BLOCKS, ftp: FTP, model: MODEL, ...extra });

test("esecuzione perfetta di 5x5' al 110%", () => {
  const r = analyzeExecution(input(build()));
  assert.equal(r.mode, "structured");
  const work = r.intervals.filter((i) => i.kind === "interval");
  assert.equal(work.length, 5);
  for (const i of work) {
    assert.equal(i.targetW, 275);
    assert.ok(i.done);
    assert.ok(Math.abs(i.deltaPct) < 1.5, `delta ${i.deltaPct}`);
    assert.ok(Math.abs(i.fadePct) < 3);
  }
  assert.equal(r.summary.workIntervalsPlanned, 5);
  assert.equal(r.summary.workIntervalsDone, 5);
  assert.deepEqual(codes(r), ["esecuzione_precisa"]);
  assert.equal(r.findings[0].severity, "good");
  assert.ok(r.efforts.length >= 5);
  assert.ok(describeExecution(r).length <= 900);
});

test("partenza troppo forte e calo finale", () => {
  const m = [1.12, 1.1, 1.0, 0.94, 0.9];
  const r = analyzeExecution(input(build({ mult: (i) => m[i] })));
  assert.ok(codes(r).includes("partenza_forte"));
  assert.ok(codes(r).includes("calo_finale"));
  assert.ok(!codes(r).includes("esecuzione_precisa"));
  assert.equal(r.findings[0].severity, "warn");
  assert.ok(r.findings.length <= 4);
});

test("seduta interrotta al 3° intervallo", () => {
  const r = analyzeExecution(input(build({ cutAt: 600 + 2 * 480 + 150 })));
  const work = r.intervals.filter((i) => i.kind === "interval");
  assert.deepEqual(
    work.map((i) => i.done),
    [true, true, false, false, false],
  );
  assert.equal(r.summary.workIntervalsDone, 2);
  assert.equal(r.summary.workIntervalsPlanned, 5);
  assert.ok(codes(r).includes("intervalli_mancati"));
  assert.equal(r.findings[0].code, "intervalli_mancati");
});

test("serie sfasata di 45 s: allineamento trovato", () => {
  const r = analyzeExecution(input(build({ lead: 45 })));
  const w1 = r.intervals.filter((i) => i.kind === "interval")[0];
  assert.ok(Math.abs(w1.startSec - 645) <= 2, `start ${w1.startSec}`);
  assert.ok(Math.abs(w1.deltaPct) < 2);
  assert.deepEqual(codes(r), ["esecuzione_precisa"]);
});

test("serie con target registrato (ERG) sfasata", () => {
  const r = analyzeExecution(input(build({ lead: 30, withTarget: true })));
  const w1 = r.intervals.filter((i) => i.kind === "interval")[0];
  assert.ok(Math.abs(w1.startSec - 630) <= 2);
  assert.equal(r.summary.workIntervalsDone, 5);
});

test("serie sottocampionata a 5 s", () => {
  const r = analyzeExecution(input(build({ step: 5 })));
  const work = r.intervals.filter((i) => i.kind === "interval");
  assert.equal(work.length, 5);
  for (const i of work) assert.ok(Math.abs(i.deltaPct) < 2, `delta ${i.deltaPct}`);
  assert.deepEqual(codes(r), ["esecuzione_precisa"]);
});

test("recuperi troppo alti e lavoro sotto target", () => {
  const r = analyzeExecution(input(build({ mult: () => 0.9, recMult: 1.5 })));
  assert.ok(codes(r).includes("recuperi_alti"));
  assert.ok(codes(r).includes("sotto_target"));
  assert.ok(r.summary.qualityAvgDeltaPct < -8);
});

test("uscita libera di 2 h con tre salite e deriva FC", () => {
  const pts = [];
  const climbs = [
    [1500, 2700],
    [3600, 4500],
    [5400, 6300],
  ];
  for (let t = 0; t < 7200; t += 1) {
    const inClimb = climbs.some(([a, b]) => t >= a && t < b);
    const w = inClimb ? 265 : 150;
    pts.push({ t, power: w, hr: Math.round(125 + 25 * (t / 7200) + (inClimb ? 12 : 0)), cadence: 85 });
  }
  const r = analyzeExecution({ points: pts, ftp: FTP, model: MODEL });
  assert.equal(r.mode, "free");
  assert.deepEqual(r.intervals, []);
  assert.equal(r.efforts.length, 3);
  for (const e of r.efforts) assert.ok(e.avgW >= 250 && e.avgW <= 270);
  assert.ok(Math.abs(r.efforts[0].startSec - 1500) <= 20);
  assert.ok(r.efforts[0].durationSecs >= 1100);
  assert.ok(codes(r).includes("deriva_fc"), codes(r).join());
  assert.ok(r.summary.decouplingPct > 0);
  assert.ok(!codes(r).includes("z2_troppo_alta"));
});

test("Z2 fatta troppo alta", () => {
  const blocks = [{ type: "step", label: "Fondo", kind: "steady", durationSecs: 3600, targetPctFtp: 65 }];
  const pts = [];
  for (let t = 0; t < 3600; t++) pts.push({ t, power: 212 + Math.round(2 * Math.sin(t / 7)), hr: 150, cadence: 88 });
  const r = analyzeExecution({ points: pts, blocks, ftp: FTP, model: MODEL });
  assert.equal(r.mode, "structured");
  assert.ok(codes(r).includes("z2_troppo_alta"), codes(r).join());
  assert.equal(r.summary.workIntervalsPlanned, 0);
  assert.equal(r.findings[0].severity, "warn");
});

test("cadenza bassa sugli sforzi", () => {
  const pts = build({ mult: () => 1 }).map((p) => ({ ...p, cadence: 62 }));
  const r = analyzeExecution(input(pts));
  assert.ok(codes(r).includes("cadenza_bassa"));
});

test("senza FC niente deriva_fc", () => {
  const pts = [];
  for (let t = 0; t < 4800; t++) pts.push({ t, power: 150 });
  const r = analyzeExecution({ points: pts, ftp: FTP, model: MODEL });
  assert.ok(!codes(r).includes("deriva_fc"));
});

test("input vuoto o senza potenza", () => {
  for (const args of [
    { points: [], ftp: FTP },
    { points: [], blocks: BLOCKS, ftp: FTP },
    { points: [{ t: 0, hr: 100 }, { t: 1, hr: 101 }], ftp: FTP },
    { points: null, ftp: 0 },
    undefined,
  ]) {
    const r = analyzeExecution(args);
    assert.deepEqual(r.findings, []);
    assert.ok(r.mode === "free" || r.mode === "structured");
    assert.ok(typeof describeExecution(r) === "string");
  }
  const s = analyzeExecution({ points: [], blocks: BLOCKS, ftp: FTP });
  assert.equal(s.mode, "structured");
  assert.equal(s.intervals.length, 12);
  assert.ok(s.intervals.every((i) => i.done === false));
});
