import test from "node:test";
import assert from "node:assert/strict";
import { painRestrictions, describeRestrictions, PAIN_ZONES } from "./painRules.mjs";
import { SESSION_TYPES } from "./workoutGen.mjs";

const TODAY = "2026-12-21";
const pain = (zone, severity, extra = {}) => ({ id: zone + severity, zone, severity, since: "2026-12-19", status: "active", updatedAt: TODAY, ...extra });

test("ginocchio severità 2: tetto LT2, niente forza", () => {
  const r = painRestrictions([pain("ginocchio", 2)], TODAY);
  assert.equal(r.maxIntensity, "lt2");
  assert.ok(r.avoidTypes.includes("lowcadence"));
  assert.equal(r.stopQuality, false);
  assert.equal(r.seeDoctor, false);
  assert.ok(r.gymAvoid.includes("squat"));
});

test("ginocchio severità 3: tetto LT1, stop qualità", () => {
  const r = painRestrictions([pain("ginocchio", 3)], TODAY);
  assert.equal(r.maxIntensity, "lt1");
  assert.equal(r.stopQuality, true);
  assert.ok(r.avoidTypes.includes("vo2"));
});

test("severità 4: medico", () => {
  const r = painRestrictions([pain("ginocchio", 4)], TODAY);
  assert.equal(r.seeDoctor, true);
  assert.equal(r.maxIntensity, "lt1");
});

test("dolore vecchio di 10 giorni: medico", () => {
  const r = painRestrictions([pain("lombare", 1, { since: "2026-12-11" })], TODAY);
  assert.equal(r.seeDoctor, true);
});

test("risolto ignorato; improving riduce di 1", () => {
  const r = painRestrictions([pain("ginocchio", 4, { status: "resolved" })], TODAY);
  assert.deepEqual(r.active, []);
  assert.equal(r.maxIntensity, null);
  const i = painRestrictions([pain("ginocchio", 3, { status: "improving" })], TODAY);
  assert.equal(i.maxIntensity, "lt2");
  assert.equal(i.stopQuality, false);
});

test("due dolori: unione e tetto più basso", () => {
  const r = painRestrictions([pain("ginocchio", 3), pain("anca", 2)], TODAY);
  assert.equal(r.maxIntensity, "lt1");
  assert.ok(r.avoidTypes.includes("lowcadence"));
  assert.ok(r.gymAvoid.includes("squat") && r.gymAvoid.includes("lunge"));
  assert.equal(r.active.length, 2);
});

test("tipi validi, zone e descrizione", () => {
  for (const z of PAIN_ZONES) {
    const r = painRestrictions([pain(z.id, 3)], TODAY);
    for (const t of r.avoidTypes) assert.ok(t in SESSION_TYPES, t);
  }
  assert.equal(PAIN_ZONES.length, 12);
  assert.match(describeRestrictions(painRestrictions([pain("ginocchio", 3)], TODAY)), /Ginocchio/);
  assert.match(describeRestrictions(painRestrictions([], TODAY)), /Nessun/);
});
