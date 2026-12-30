import assert from "node:assert/strict";
import { test } from "node:test";
import { draftSaving, PACERS, pacerWatts } from "./worldPack.mjs";
import { steadySpeed, stepSpeed } from "./worldPhysics.mjs";

test("tre compagni con ritmi crescenti e colori distinti dal ciclista", () => {
  assert.deepEqual(PACERS.map((p) => [p.name, p.wkg]), [["Facile", 1.5], ["Medio", 2.2], ["Forte", 3]]);
  assert.equal(new Set(PACERS.map((p) => p.color)).size, 3);
  assert.ok(PACERS.every((p) => p.color !== 0xff0a54));
});

test("la scia è massima a ruota, nulla davanti e oltre 6 m, continua", () => {
  assert.equal(draftSaving(-1, 10), 0);
  assert.equal(draftSaving(0, 10), 0);
  assert.equal(draftSaving(6, 10), 0);
  assert.equal(draftSaving(30, 10), 0);
  for (const g of [0.5, 1, 2]) assert.equal(draftSaving(g, 10), 0.3);
  let prev = 0;
  for (let g = -1; g <= 8; g += 0.01) {
    const s = draftSaving(g, 10);
    assert.ok(s >= 0 && s <= 0.3);
    assert.ok(Math.abs(s - prev) < 0.02, `salto a ${g}`);
    prev = s;
  }
});

test("la scia vale molto in piano e quasi niente in salita ripida", () => {
  const base = { watts: 180, riderKg: 70, elevationM: 1500 };
  const gain = (gradePercent) =>
    (steadySpeed({ ...base, gradePercent, draft: 0.3 }) - steadySpeed({ ...base, gradePercent })) * 3.6;
  assert.ok(gain(0) > 2);
  assert.ok(gain(10) < 0.2, String(gain(10)));
});

test("la scia di stepSpeed resta tra 0 e 0,3", () => {
  const s = { watts: 200, gradePercent: 0, riderKg: 70, elevationM: 1000 };
  assert.equal(stepSpeed(9, { ...s, draft: 2 }, 1), stepSpeed(9, { ...s, draft: 0.3 }, 1));
  assert.equal(stepSpeed(9, { ...s, draft: -1 }, 1), stepSpeed(9, s, 1));
  assert.equal(stepSpeed(9, { ...s, draft: NaN }, 1), stepSpeed(9, s, 1));
});

test("il compagno spinge un poco di più in salita e meno in discesa", () => {
  const medio = PACERS[1];
  assert.equal(pacerWatts(medio, 0, 70), 2.2 * 70);
  assert.ok(pacerWatts(medio, 8, 70) > pacerWatts(medio, 0, 70));
  assert.ok(pacerWatts(medio, 8, 70) < pacerWatts(medio, 0, 70) * 1.1);
  assert.ok(pacerWatts(medio, -6, 70) < pacerWatts(medio, 0, 70) * 0.8);
});
