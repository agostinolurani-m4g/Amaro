import assert from "node:assert/strict";
import { test } from "node:test";
import { airDensity, approachSpeed, cornerSpeed, MAX_SPEED_MS, steadySpeed, stepSpeed, trainerGrade } from "./worldPhysics.mjs";

const kmh = (s) => steadySpeed({ riderKg: 70, elevationM: 1200, ...s }) * 3.6;

test("in piano 200 W portano sopra i 33 km/h", () => {
  const v = kmh({ watts: 200, gradePercent: 0 });
  assert.ok(v > 33 && v < 38, String(v));
});

test("all'8% 250 W valgono circa 13 km/h", () => {
  const v = kmh({ watts: 250, gradePercent: 8 });
  assert.ok(v > 12 && v < 14.5, String(v));
});

test("chi pesa meno sale più veloce a pari watt", () => {
  assert.ok(kmh({ watts: 250, gradePercent: 8, riderKg: 60 }) > kmh({ watts: 250, gradePercent: 8, riderKg: 85 }));
});

test("in quota l'aria è più sottile e in piano si va più forte", () => {
  assert.ok(airDensity(2750) < airDensity(1200) * 0.86);
  assert.ok(kmh({ watts: 200, gradePercent: 0, elevationM: 2750 }) > kmh({ watts: 200, gradePercent: 0 }));
});

test("a ruota si va più forte", () => {
  assert.ok(kmh({ watts: 200, gradePercent: 0, draft: 0.3 }) > kmh({ watts: 200, gradePercent: 0 }) + 2);
});

test("senza watt in salita ci si ferma e non si torna indietro", () => {
  assert.equal(steadySpeed({ watts: 0, gradePercent: 6, riderKg: 70, elevationM: 1500 }), 0);
});

test("in discesa non si superano mai gli 80 km/h", () => {
  assert.ok(steadySpeed({ watts: 400, gradePercent: -14, riderKg: 90, elevationM: 2500 }) <= MAX_SPEED_MS + 1e-9);
});

test("si parte da fermi anche in salita", () => {
  let v = 0;
  for (let i = 0; i < 100; i += 1) v = stepSpeed(v, { watts: 180, gradePercent: 9, riderKg: 75, elevationM: 1500 }, 0.1);
  assert.ok(v > 1.5, String(v));
});

test("il risultato non dipende da come si divide il tempo", () => {
  const s = { watts: 220, gradePercent: 3, riderKg: 70, elevationM: 1300 };
  let a = 0, b = 0;
  for (let i = 0; i < 600; i += 1) a = stepSpeed(a, s, 1 / 60);
  for (let i = 0; i < 10; i += 1) b = stepSpeed(b, s, 1);
  assert.ok(Math.abs(a - b) < 0.05, `${a} ${b}`);
});

test("nel tornante si rallenta, e si comincia prima", () => {
  assert.ok(cornerSpeed(9) * 3.6 < 22);
  assert.ok(approachSpeed(cornerSpeed(9), 40) > cornerSpeed(9));
  assert.equal(cornerSpeed(Infinity), MAX_SPEED_MS);
});

test("il realismo cambia la pendenza sentita, dimezzata in discesa", () => {
  assert.equal(trainerGrade(10, 0.5), 5);
  assert.equal(trainerGrade(-8, 0.5), -2);
  assert.equal(trainerGrade(10, 1), 10);
});
