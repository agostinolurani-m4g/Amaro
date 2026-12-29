import assert from "node:assert/strict";
import { test } from "node:test";
import { buildFit } from "./fitWriter.mjs";

const points = Array.from({ length: 721 }, (_, i) => ({ t: i * 5, power: 200, hr: i ? 140 : undefined, cadence: 85 }));
const fit = buildFit({ startMs: Date.UTC(2026, 11, 20, 11), durationSecs: 3600, distanceM: 30000, points });

test("intestazione e lunghezza secondo il formato FIT", () => {
  assert.equal(fit[0], 14);
  assert.equal(String.fromCharCode(...fit.slice(8, 12)), ".FIT");
  const size = new DataView(fit.buffer).getUint32(4, true);
  assert.equal(fit.length, 14 + size + 2);
});

test("il controllo finale torna: il CRC dell'intero file vale zero", () => {
  let crc = 0;
  for (const b of fit) {
    crc ^= b;
    for (let i = 0; i < 8; i += 1) crc = crc & 1 ? (crc >> 1) ^ 0xa001 : crc >> 1;
  }
  assert.equal(crc, 0);
});

test("un'uscita di molte ore non manda in errore lo stack", () => {
  const long = Array.from({ length: 40000 }, (_, i) => ({ t: i, power: 150 }));
  assert.ok(buildFit({ startMs: 0, points: long }).length > 300000);
});
