/** Fisica dei Percorsi: dai watt alla velocità su strada, e dalla strada alla pendenza per il rullo. */

const G = 9.80665;
const CRR = 0.0045;
const CDA = 0.32;
const DRIVETRAIN = 0.975;
const BIKE_KG = 8;
/** Le ruote che girano pesano un po' di più in accelerazione. */
const INERTIA = 1.03;
const LATERAL_MS2 = 3.6;
const BRAKE_MS2 = 2.4;
export const MAX_SPEED_MS = 80 / 3.6;

/** Densità dell'aria alla quota data: a 2.750 m manca più di un quarto della resistenza. */
export function airDensity(elevationM) {
  return 1.225 * Math.exp(-Math.max(0, elevationM) / 8500);
}

/** Velocità massima in una curva di raggio dato (Infinity in rettilineo). */
export function cornerSpeed(radiusM) {
  return Math.min(MAX_SPEED_MS, Math.sqrt(LATERAL_MS2 * Math.max(4, radiusM)));
}

/** Velocità a cui si può andare adesso per arrivare a `cornerMs` fra `distanceM` metri. */
export function approachSpeed(cornerMs, distanceM) {
  return Math.min(MAX_SPEED_MS, Math.sqrt(cornerMs * cornerMs + 2 * BRAKE_MS2 * Math.max(0, distanceM)));
}

/**
 * Avanza la velocità di `dt` secondi. Mai all'indietro: senza watt in salita ci si ferma.
 * @param {number} v velocità attuale, m/s
 * @param {{ watts: number, gradePercent: number, riderKg: number, elevationM: number, draft?: number, limitMs?: number }} s
 *   draft: quota di resistenza dell'aria risparmiata a ruota (0 = da soli)
 * @param {number} dt
 * @returns {number}
 */
export function stepSpeed(v, s, dt) {
  const mass = Math.max(35, s.riderKg) + BIKE_KG;
  const theta = Math.atan(s.gradePercent / 100);
  const draft = Math.min(0.3, Math.max(0, s.draft || 0));
  const drag = 0.5 * CDA * (1 - draft) * airDensity(s.elevationM);
  const resist = mass * G * (Math.sin(theta) + CRR * Math.cos(theta));
  const limit = s.limitMs ?? MAX_SPEED_MS;
  let left = Math.max(0, dt);
  let speed = Math.max(0, v);
  while (left > 1e-9) {
    const h = Math.min(0.05, left);
    left -= h;
    const push = (Math.max(0, s.watts) * DRIVETRAIN) / Math.max(1.2, speed);
    const a = (push - resist - drag * speed * speed) / (mass * INERTIA);
    speed = Math.max(0, speed + a * h);
    if (speed > limit) speed = Math.max(limit, speed - (BRAKE_MS2 + Math.max(0, a)) * h);
  }
  return speed;
}

/** Velocità a regime, m/s. */
export function steadySpeed(s) {
  let v = 5;
  for (let i = 0; i < 600; i += 1) v = stepSpeed(v, s, 1);
  return v;
}

/**
 * Pendenza da mandare al rullo. Il realismo (0–1) alleggerisce solo ciò che si sente;
 * in discesa si dimezza ancora, per non girare a vuoto.
 */
export function trainerGrade(gradePercent, realism) {
  const g = gradePercent * Math.min(1, Math.max(0, realism)) * (gradePercent < 0 ? 0.5 : 1);
  return Math.round(Math.min(20, Math.max(-10, g)) * 10) / 10;
}
