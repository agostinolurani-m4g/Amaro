import assert from "node:assert/strict";
import { test } from "node:test";
import {
  formatGap,
  nearest,
  nextDelay,
  startTrack,
  feedTrack,
  stepRoster,
  stepTrack,
  syncRoster,
} from "./worldTogether.mjs";

test("le attese crescono da 3 a 30 secondi", () => {
  assert.deepEqual([0, 1, 2, 3, 4, 20].map(nextDelay), [3000, 6000, 12000, 24000, 30000, 30000]);
});

test("il socio prosegue alla velocità ricevuta, tenendo conto dell'età del dato", () => {
  const t = startTrack({ positionM: 100, speedMs: 5, ageS: 2 }, 0);
  assert.equal(t.pos, 110);
  for (let i = 1; i <= 30; i += 1) stepTrack(t, i / 10, 0.1);
  assert.ok(Math.abs(t.pos - 125) < 0.5, String(t.pos));
});

test("un aggiornamento più indietro rallenta, senza mai arretrare", () => {
  const t = startTrack({ positionM: 100, speedMs: 6, ageS: 0 }, 0);
  let now = 0;
  const run = (secs) => {
    for (let i = 0; i < secs * 20; i += 1) {
      const before = t.pos;
      now += 0.05;
      assert.equal(stepTrack(t, now, 0.05), false);
      assert.ok(t.pos >= before);
    }
  };
  run(3);
  feedTrack(t, { positionM: 108, speedMs: 3, ageS: 0 }, now);
  run(6);
  assert.ok(Math.abs(t.pos - 126) < 1.5, String(t.pos));
  // si ferma: resta dov'è
  feedTrack(t, { positionM: 110, speedMs: 0, ageS: 0 }, now);
  run(8);
  assert.ok(t.speed < 0.05);
});

test("un errore enorme fa ricomparire al posto giusto", () => {
  const t = startTrack({ positionM: 100, speedMs: 5, ageS: 0 }, 0);
  feedTrack(t, { positionM: 900, speedMs: 5, ageS: 0 }, 1);
  assert.equal(stepTrack(t, 1.05, 0.05), true);
  assert.ok(Math.abs(t.pos - 900.25) < 0.01);
});

test("chi sparisce dall'elenco o resta senza notizie va in dissolvenza", () => {
  const roster = new Map();
  const a = { id: "a", name: "Anna R.", jersey: "amaro", positionM: 10, speedMs: 4, ageS: 0 };
  syncRoster(roster, [a, { ...a, id: "b" }, { id: "c" }], 0);
  assert.equal(roster.size, 2);
  stepRoster(roster, 1, 1);
  assert.equal(roster.get("a").opacity, 1);
  syncRoster(roster, [a], 3);
  stepRoster(roster, 3.5, 0.5);
  assert.equal(roster.get("b").opacity, 0.5);
  stepRoster(roster, 4, 0.6);
  assert.equal(roster.has("b"), false);
  // nessuna risposta per oltre 15 s
  stepRoster(roster, 19, 1.5);
  assert.equal(roster.size, 0);
});

test("si disegnano solo i più vicini entro 400 m", () => {
  const roster = new Map();
  const list = Array.from({ length: 20 }, (_, i) => ({ id: `r${i}`, positionM: 1000 + i * 30, speedMs: 0, ageS: 0 }));
  syncRoster(roster, list, 0);
  const near = nearest(roster, 1000);
  assert.equal(near.length, 12);
  assert.equal(near[0].id, "r0");
  assert.equal(nearest(roster, 2000).length, 0);
});

test("distacchi leggibili", () => {
  assert.equal(formatGap(35.4), "+35 m");
  assert.equal(formatGap(-12), "−12 m");
  assert.equal(formatGap(1240), "+1,2 km");
});
