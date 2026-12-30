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

/** Campi del messaggio `global`: numero del campo → valore grezzo. */
function firstMessage(file, global) {
  const view = new DataView(file.buffer);
  const definitions = new Map();
  let at = 14;
  while (at < file.length - 2) {
    const header = file[at++];
    const local = header & 15;
    if (header & 0x40) {
      const fields = Array.from({ length: file[at + 4] }, (_, i) => [file[at + 5 + i * 3], file[at + 6 + i * 3]]);
      definitions.set(local, { global: view.getUint16(at + 2, true), fields });
      at += 5 + fields.length * 3;
      continue;
    }
    const definition = definitions.get(local);
    const values = {};
    for (const [number, size] of definition.fields) {
      values[number] = size === 4 ? view.getUint32(at, true) : size === 2 ? view.getUint16(at, true) : file[at];
      at += size;
    }
    if (definition.global === global) return values;
  }
  return undefined;
}

test("uscita dei Percorsi: dislivello, attività virtuale e nessuna coordinata", () => {
  const world = buildFit({ startMs: 0, distanceM: 12345, elevationM: 640.4, virtual: true, points });
  const lap = firstMessage(world, 19);
  const session = firstMessage(world, 18);
  assert.equal(lap[21], 640);
  assert.equal(session[22], 640);
  assert.equal(session[9], 1234500);
  assert.deepEqual([session[5], session[6]], [2, 58]);
  // 0 e 1 sono latitudine e longitudine del record
  const record = firstMessage(world, 20);
  assert.equal(record[0], undefined);
  assert.equal(record[1], undefined);
});

test("senza dislivello e fuori dal mondo il file non cambia", () => {
  const session = firstMessage(fit, 18);
  assert.equal(session[22], undefined);
  assert.equal(firstMessage(fit, 19)[21], undefined);
  assert.deepEqual([session[5], session[6]], [2, 6]);
});
