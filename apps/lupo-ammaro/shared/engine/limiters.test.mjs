import test from "node:test";
import assert from "node:assert/strict";
import { findLimiters, powerProfile, POWER_PROFILE_REFERENCE } from "./limiters.mjs";
import { SESSION_TYPES } from "./workoutGen.mjs";
import { MMP_WINDOWS } from "./load.mjs";

const TODAY = "2026-12-21";
const W = 70;

/** Curva best nel formato di bestMmp, da W/kg per finestra chiave. */
function curve(map) {
  return MMP_WINDOWS.map((s) => ({ watts: map[s] ? Math.round(map[s] * W) : 0, date: map[s] ? "2026-12-01" : null }));
}
const acts = (n) =>
  Array.from({ length: n }, (_, i) => ({ date: `2026-12-${String(20 - i).padStart(2, "0")}`, sport: "ride", durationSecs: 3600 }));
const baseModel = { weightKg: W, ftp: 250, lt1: 190, lt2: 245, wPrime: 20000, vlamax: 0.4, confidence: { cp: "alta" }, warnings: [] };
const load = { ctl: 60 };

test("5' forte e 20' debole -> soglia", () => {
  const best = curve({ 5: 14, 60: 7.5, 300: 5.0, 1200: 3.1 });
  const r = findLimiters({ model: baseModel, best, activities: acts(14), load, settings: { focus: "ftp" }, sex: "M", today: TODAY });
  assert.ok(r.limiters.some((l) => l.code === "soglia"), JSON.stringify(r.limiters));
});

test("sprinter con obiettivo granfondo -> non sprint", () => {
  const best = curve({ 5: 9, 60: 8.4, 300: 4.6, 1200: 4.3 });
  const r = findLimiters({ model: baseModel, best, activities: acts(14), load, settings: { focus: "granfondo" }, sex: "M", today: TODAY });
  assert.ok(!r.limiters.some((l) => l.code === "sprint"));
  const rs = findLimiters({ model: baseModel, best: curve({ 5: 9, 60: 8.4, 300: 4.6, 1200: 4.3 }), activities: acts(14), load, settings: { focus: "vo2" }, today: TODAY });
  assert.ok(rs.profile.length === 4);
});

test("dati scarsi -> confidenza bassa con nota test", () => {
  const r = findLimiters({ model: baseModel, best: curve({ 300: 4 }), activities: acts(1), load, settings: {}, today: TODAY });
  assert.equal(r.confidence, "bassa");
  assert.ok(r.notes.some((n) => /test/i.test(n)));
});

test("sessionTypes esistono in SESSION_TYPES", () => {
  const cases = [
    { best: curve({ 5: 14, 60: 7.5, 300: 5.0, 1200: 3.1 }), load: { ctl: 20 }, model: { ...baseModel, lt1: 140, vlamax: 0.7, durability: { sessions: 3, kjThreshold: 1500, p5Pct: 80, p20Pct: 82 } } },
    { best: curve({ 5: 8, 60: 5, 300: 4.5, 1200: 4.1 }), load, model: { ...baseModel, wPrime: 9000 } },
  ];
  for (const c of cases) for (const focus of ["granfondo", "vo2", "ftp", "climb", "mixed"]) {
    const r = findLimiters({ ...c, activities: acts(2), settings: { focus }, today: TODAY });
    assert.ok(r.limiters.length <= 2);
    for (const l of r.limiters) {
      assert.ok(l.sessionTypes.length >= 1 && l.sessionTypes.length <= 3);
      for (const t of l.sessionTypes) assert.ok(t in SESSION_TYPES, t);
      assert.ok(l.why.length > 10);
    }
  }
});

test("powerProfile: livelli e sesso", () => {
  const p = powerProfile({ best: curve({ 300: 5.0 }), weightKg: W, sex: "M" });
  assert.equal(p[0].level, "Buono");
  const f = powerProfile({ best: curve({ 300: 5.0 }), weightKg: W, sex: "F" });
  assert.ok(f[0].score > p[0].score);
  assert.equal(POWER_PROFILE_REFERENCE.M.ftp.length, 8);
});

test("e' deterministica", () => {
  const args = { model: baseModel, best: curve({ 5: 14, 60: 7.5, 300: 5.0, 1200: 3.1 }), activities: acts(10), load, settings: {}, today: TODAY };
  assert.deepEqual(findLimiters(args), findLimiters(args));
});
