/** Il branco di Amaralta: lupi che tengono il passo, scia e ritmo. */

/** `color` è un numero RGB (come le maglie), diverso dal rosso #ff0a54 del ciclista. */
export const PACERS = Object.freeze([
  Object.freeze({ id: "lupetto", name: "Lupetto", wkg: 1.5, color: 0x2ecc71 }),
  Object.freeze({ id: "lupo", name: "Lupo", wkg: 2.2, color: 0x1e90ff }),
  Object.freeze({ id: "capobranco", name: "Capobranco", wkg: 3.0, color: 0xf5b301 }),
]);

const MAX_DRAFT = 0.3;
const smooth = (t) => {
  const x = Math.min(1, Math.max(0, t));
  return x * x * (3 - 2 * x);
};

/**
 * Quota (0–0,3) di resistenza dell'aria risparmiata stando a `gapM` metri da chi è davanti.
 * Negativo = sei tu davanti. La quota non dipende dalla velocità: a bassa velocità in salita
 * il vantaggio è quasi nullo da sé, perché la resistenza dell'aria cresce col quadrato.
 * @param {number} gapM
 * @param {number} speedMs
 * @returns {number}
 */
export function draftSaving(gapM, speedMs) {
  if (!Number.isFinite(gapM) || !(speedMs > 0) || gapM <= 0 || gapM >= 6) return 0;
  if (gapM < 0.5) return MAX_DRAFT * smooth(gapM / 0.5);
  if (gapM <= 2) return MAX_DRAFT;
  return MAX_DRAFT * smooth((6 - gapM) / 4);
}

/**
 * Watt del lupo: ritmo costante, un poco di più in salita e meno in discesa.
 * @param {{ wkg: number }} pacer
 * @param {number} gradePercent
 * @param {number} riderKg peso a cui si rapporta il wkg
 * @returns {number}
 */
export function pacerWatts(pacer, gradePercent, riderKg) {
  const grade = Number.isFinite(gradePercent) ? gradePercent : 0;
  const factor = grade >= 0 ? 1 + 0.008 * Math.min(10, grade) : 1 + 0.05 * Math.max(-10, grade);
  const kg = Number.isFinite(riderKg) ? Math.max(35, riderKg) : 70;
  return pacer.wkg * kg * factor;
}
