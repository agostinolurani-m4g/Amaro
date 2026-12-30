import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import {
  applyRide,
  chooseJersey,
  ghostDistance,
  mergeWorldProgress,
  normalizeProgress,
  routeSplits,
  SALITE_AMARO,
} from "./worldPackProgress.mjs";

const ride = (routeId, over = {}) => ({
  routeId,
  seconds: 600,
  distanceM: 3000,
  climbedM: 200,
  finished: true,
  splits: [[0, 0], [1500, 300], [3000, 600]],
  ...over,
});
const day = (n) => `2026-12-${String(n).padStart(2, "0")}T10:00:00.000Z`;

test("gli id delle Salite Amaro coincidono con quelli della pagina di scelta", () => {
  const src = fs.readFileSync(new URL("../../src/world/data.ts", import.meta.url), "utf8");
  const group = src.slice(src.indexOf('title: "Salite Amaro"'), src.indexOf("export const WORLD_ROUTES"));
  const ids = [...group.matchAll(/(?:climb|bormio)\("([^"]+)"/g)].map((m) => m[1]);
  assert.deepEqual(ids.sort(), [...SALITE_AMARO].sort());
});

test("documento assente o guasto: progressi vuoti con la maglia Amaro", () => {
  for (const raw of [null, 5, "x", [], { records: { a: { seconds: -1 } }, devices: { d: { rides: "3" } }, unlocked: 4 }]) {
    const p = normalizeProgress(raw);
    assert.equal(p.rides, 0);
    assert.equal(p.jersey, "amaro");
    assert.deepEqual(p.records, {});
    assert.deepEqual(Object.keys(p.unlocked), ["amaro"]);
  }
});

test("il record migliora solo con un tempo migliore, finito dall'inizio", () => {
  const a = applyRide(null, ride("gavia"), "d1", day(1));
  assert.equal(a.newRecord, true);
  assert.equal(a.previousSecs, null);
  const b = applyRide(a.progress, ride("gavia", { seconds: 700 }), "d1", day(2));
  assert.equal(b.newRecord, false);
  assert.equal(b.previousSecs, 600);
  assert.equal(b.progress.records.gavia.seconds, 600);
  assert.equal(b.progress.finished.gavia, 2);
  const c = applyRide(b.progress, ride("gavia", { seconds: 100, splits: [[2000, 0], [3000, 100]] }), "d1", day(3));
  assert.equal(c.newRecord, false);
  assert.equal(c.progress.finished.gavia, 2);
  const d = applyRide(c.progress, ride("gavia", { seconds: 100, finished: false }), "d1", day(4));
  assert.equal(d.newRecord, false);
  assert.equal(d.progress.rides, 4);
});

test("le uscite cortissime non contano fra le 20", () => {
  const p = applyRide(null, ride("gavia", { distanceM: 100, finished: false }), "d1", day(1)).progress;
  assert.equal(p.rides, 0);
  assert.equal(p.totalDistanceM, 100);
});

test("sblocchi: Stelvio, Fiandre, Everest, costanza e tutte le salite", () => {
  const s = applyRide(null, ride("stelvio-prato"), "d1", day(1));
  assert.deepEqual(s.unlockedIds, ["stelvio"]);
  let p = applyRide(null, ride("kwaremont"), "d1", day(1)).progress;
  const f = applyRide(p, ride("paterberg"), "d1", day(2));
  assert.deepEqual(f.unlockedIds, ["fiandre"]);
  assert.deepEqual(applyRide(null, ride("piana", { climbedM: 8848 }), "d1", day(1)).unlockedIds, ["everest"]);
  p = null;
  for (let i = 0; i < 19; i += 1) p = applyRide(p, ride("piana", { climbedM: 0 }), "d1", day(1)).progress;
  assert.deepEqual(applyRide(p, ride("piana", { climbedM: 0 }), "d1", day(2)).unlockedIds, ["costanza"]);
  p = null;
  for (const id of SALITE_AMARO) p = applyRide(p, ride(id, { climbedM: 0 }), "d1", day(3)).progress;
  assert.ok(p.unlocked.salite);
});

test("fusione ripetuta e nei due versi: niente doppioni né dimezzamenti", () => {
  const common = applyRide(null, ride("gavia"), "tel", day(1)).progress;
  const a = applyRide(common, ride("kwaremont", { seconds: 500, climbedM: 5000 }), "pc", day(2)).progress;
  const b = applyRide(common, ride("paterberg", { climbedM: 4000 }), "tel", day(3)).progress;
  const ab = mergeWorldProgress(a, b);
  assert.deepEqual(ab, mergeWorldProgress(b, a));
  assert.deepEqual(mergeWorldProgress(ab, a), ab);
  assert.deepEqual(mergeWorldProgress(b, ab), ab);
  assert.deepEqual(mergeWorldProgress(ab, ab), ab);
  assert.equal(ab.rides, 3);
  assert.equal(ab.totalClimbM, 9200);
  assert.equal(ab.totalDistanceM, 9000);
  assert.deepEqual(ab.finished, { gavia: 1, kwaremont: 1, paterberg: 1 });
  // meritate solo mettendo insieme i due dispositivi
  assert.ok(ab.unlocked.fiandre && ab.unlocked.everest);
});

test("fusione: record migliore, maglia scelta per ultima, sblocco più vecchio", () => {
  const a = applyRide(null, ride("stelvio-prato", { seconds: 900 }), "pc", day(1)).progress;
  const b = applyRide(null, ride("stelvio-prato", { seconds: 800 }), "tel", day(5)).progress;
  const picked = chooseJersey(a, "stelvio", day(6));
  const m = mergeWorldProgress(picked, b);
  assert.equal(m.records["stelvio-prato"].seconds, 800);
  assert.equal(m.jersey, "stelvio");
  assert.equal(m.unlocked.stelvio, day(1));
  assert.deepEqual(m, mergeWorldProgress(b, picked));
});

test("fusione con un lato assente", () => {
  assert.equal(mergeWorldProgress(null, undefined), null);
  const a = applyRide(null, ride("gavia"), "d1", day(1)).progress;
  assert.deepEqual(mergeWorldProgress(a, null), a);
  assert.deepEqual(mergeWorldProgress(undefined, a), a);
});

test("una maglia non sbloccata non si può scegliere", () => {
  assert.equal(chooseJersey(null, "everest", day(1)).jersey, "amaro");
  assert.equal(chooseJersey(null, "toString", day(1)).jersey, "amaro");
});

test("il fantasma interpola e si ferma all'arrivo", () => {
  const rec = { seconds: 100, date: day(1), splits: [[0, 0], [100, 20], [500, 100]] };
  assert.equal(ghostDistance(rec, 0), 0);
  assert.equal(ghostDistance(rec, 10), 50);
  assert.equal(ghostDistance(rec, 60), 300);
  assert.equal(ghostDistance(rec, 999), 500);
  assert.equal(ghostDistance({ ...rec, splits: [] }, 10), 0);
});

test("i parziali si assottigliano a 200 punti tenendo gli estremi", () => {
  const long = Array.from({ length: 5000 }, (_, i) => [i * 5, i]);
  const thin = routeSplits(long);
  assert.equal(thin.length, 200);
  assert.deepEqual(thin[0], [0, 0]);
  assert.deepEqual(thin.at(-1), [24995, 4999]);
  assert.deepEqual(routeSplits([[0, 0], [NaN, 1], [5, 2]]), [[0, 0], [5, 2]]);
});
