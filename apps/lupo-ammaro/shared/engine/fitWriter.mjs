/** File FIT di un'uscita dello Storico. Stessa struttura di `src-tauri/src/session/fit_writer.rs`. */

const FIT_EPOCH = 631065600;
const ENUM = 0x00, U8 = 0x02, U16 = 0x84, U32 = 0x86;
const SIZE = { [ENUM]: 1, [U8]: 1, [U16]: 2, [U32]: 4 };

/** sport e sotto-sport FIT per gli sport dell'app */
const SPORTS = {
  ride: [2, 0], mtb: [2, 8], gravel: [2, 46], virtual_ride: [2, 6], ebike: [21, 0],
  run: [1, 0], trail_run: [1, 3], walk: [11, 0], hike: [17, 0], swim: [5, 0], strength: [10, 20], other: [0, 0],
};

function crc16(bytes) {
  let crc = 0;
  for (const byte of bytes) {
    crc ^= byte;
    for (let i = 0; i < 8; i += 1) crc = crc & 1 ? (crc >> 1) ^ 0xa001 : crc >> 1;
  }
  return crc;
}

const le = (value, size) => Array.from({ length: size }, (_, i) => Math.floor(value / 2 ** (8 * i)) & 255);

/**
 * @param {{
 *   startMs: number, durationSecs?: number, distanceM?: number, sport?: string,
 *   elevationM?: number, virtual?: boolean,
 *   points: { t: number, power?: number, hr?: number, cadence?: number }[],
 * }} activity `t` in secondi dall'inizio; senza `sport` l'uscita è sul rullo;
 *   `elevationM` è il dislivello positivo, `virtual` un'uscita nel mondo 3D (senza coordinate)
 * @returns {Uint8Array}
 */
export function buildFit({ startMs, durationSecs, distanceM, sport, elevationM, virtual, points }) {
  const data = [];
  const defined = new Set();
  const message = (local, global, fields) => {
    if (!defined.has(local)) {
      defined.add(local);
      data.push(0x40 | local, 0, 0, ...le(global, 2), fields.length);
      for (const [number, type] of fields) data.push(number, SIZE[type], type);
    }
    data.push(local);
    for (const [, type, value] of fields) {
      const max = 2 ** (8 * SIZE[type]) - 1;
      // tutti i bit a 1 = valore assente
      const ok = typeof value === "number" && Number.isFinite(value) && value >= 0;
      data.push(...le(ok ? Math.min(max - 1, Math.round(value)) : max, SIZE[type]));
    }
  };
  const list = (key) => points.map((p) => p[key]).filter((v) => typeof v === "number" && v >= 0);
  const avg = (v) => (v.length ? v.reduce((a, b) => a + b, 0) / v.length : undefined);
  const max = (v) => (v.length ? v.reduce((a, b) => Math.max(a, b)) : undefined);

  const start = Math.floor(startMs / 1000) - FIT_EPOCH;
  const lastT = points.length ? points[points.length - 1].t : 0;
  const elapsed = Math.max(lastT, durationSecs ?? 0);
  const timer = durationSecs || elapsed;
  const end = start + Math.round(elapsed);
  const power = list("power"), hr = list("hr").filter((v) => v > 0), cadence = list("cadence");
  // 58 = attività virtuale
  const [sportId, subSport] = virtual ? [2, 58] : (SPORTS[sport ?? "virtual_ride"] ?? SPORTS.other);
  // total_ascent ha numero diverso in giro e sessione; il campo c'è solo se il dislivello è noto
  const ascent = (number) => (Number.isFinite(elevationM) && elevationM >= 0 ? [[number, U16, elevationM]] : []);

  message(0, 0, [[0, ENUM, 4], [1, U16, 255], [2, U16, 0], [4, U32, start]]);
  message(1, 21, [[253, U32, start], [0, ENUM, 0], [1, ENUM, 0]]);
  for (const p of points) {
    message(2, 20, [[253, U32, start + p.t], [3, U8, p.hr || undefined], [4, U8, p.cadence], [7, U16, p.power]]);
  }
  message(1, 21, [[253, U32, end], [0, ENUM, 0], [1, ENUM, 4]]);
  const totals = [
    [253, U32, end], [2, U32, start], [7, U32, elapsed * 1000], [8, U32, timer * 1000],
    [9, U32, distanceM ? distanceM * 100 : undefined],
  ];
  message(3, 19, [...totals, [15, U8, avg(hr)], [16, U8, max(hr)], [17, U8, avg(cadence)], [19, U16, avg(power)], [20, U16, max(power)], ...ascent(21)]);
  message(4, 18, [
    ...totals, [16, U8, avg(hr)], [17, U8, max(hr)], [18, U8, avg(cadence)], [20, U16, avg(power)], [21, U16, max(power)],
    [5, ENUM, sportId], [6, ENUM, subSport], [25, U16, 0], [26, U16, 1], ...ascent(22),
  ]);
  message(5, 34, [[253, U32, end], [0, U32, timer * 1000], [1, U16, 1], [2, ENUM, 0], [3, ENUM, 26], [4, ENUM, 1]]);

  const header = [14, 0x20, ...le(2132, 2), ...le(data.length, 4), 0x2e, 0x46, 0x49, 0x54];
  const file = [...header, ...le(crc16(header), 2)];
  for (const byte of data) file.push(byte);
  const crc = crc16(file);
  file.push(...le(crc, 2));
  return Uint8Array.from(file);
}
