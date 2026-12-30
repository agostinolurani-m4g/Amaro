/** Incitamenti di Amaralta: a schermo mentre si pedala e dipinti sull'asfalto. */

const ANYTIME = [
  "Vai cavallo!!",
  "Pippo is on fire! LALALALALA",
  "Vai Piga!",
  "A tutta!!",
  "Dai dai dai!",
  "Mena! Mena!",
  "Auuuuu! Il branco è con te",
  "Non si molla un watt!",
  "Che gamba, oh!",
];
const STEEP = ["Su, in piedi sui pedali!", "È dura? Sì. Vai lo stesso!", "Vai cavallo, che spiana!", "Vai Piga, mangiati la salita!"];
const HARD = ["Pippo is on fire! LALALALALA", "Chi ti tiene più!", "Stai fondendo il rullo!"];
const DOWN = ["Giù come un lupo!", "Respira, che scende!"];
const WHEEL = ["Succhia la ruota, lupo!", "In scia si mangia gratis!"];
const RECORD = ["Il fantasma è dietro: non voltarti!", "Stai battendo il tuo record!"];

export const FINISH_CHEER = "Cavallo vero!!";
export const RECORD_CHEER = "Nuovo record, lupo!";
export const ROAD_PAINT = ["VAI\nCAVALLO!!", "VAI PIGA!", "A TUTTA!!", "PIPPO IS\nON FIRE", "LALALALA", "DAI DAI\nDAI!", "AMARO", "AUUUUU!"];

export interface CheerMoment {
  gradePercent: number;
  leftM: number;
  /** watt attuali rispetto alla soglia */
  effort: number;
  /** a ruota del branco */
  drafting?: boolean;
  /** davanti al proprio record */
  chasingRecord?: boolean;
}

/** Sceglie una frase adatta al momento, mai la stessa due volte di fila. */
export function pickCheer(m: CheerMoment, previous: string | null): string {
  if (m.leftM < 1000 && previous !== "Ultimo chilometro: a tutta!!") return "Ultimo chilometro: a tutta!!";
  // metà delle volte la frase del momento, altrimenti una qualsiasi
  const special = m.drafting
    ? WHEEL
    : m.chasingRecord
      ? RECORD
      : m.effort > 1.1
        ? HARD
        : m.gradePercent >= 9
          ? STEEP
          : m.gradePercent <= -3
            ? DOWN
            : ANYTIME;
  const list = (Math.random() < 0.5 ? special : ANYTIME).filter((t) => t !== previous);
  return list[Math.floor(Math.random() * list.length)];
}
