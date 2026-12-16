import type { ReactNode } from "react";
import type { GymFigure } from "../types";

// Omino stilizzato visto di lato: ogni esercizio ha una posa di partenza e una di arrivo,
// il disegno passa dall'una all'altra in continuo (SMIL, niente JavaScript).

type Pt = [number, number];

interface Pose {
  head: Pt;
  sh: Pt;
  hip: Pt;
  knee: Pt;
  foot: Pt;
  elb: Pt;
  hand: Pt;
  /** Seconda gamba / secondo braccio (se mancano seguono i primi) */
  knee2?: Pt;
  foot2?: Pt;
  elb2?: Pt;
  hand2?: Pt;
}

interface FigureDef {
  a: Pose;
  b: Pose;
  /** Giunto a cui è attaccato il peso */
  plate?: keyof Pose;
  /** Attrezzi fermi (panca, gradino, sbarra) */
  props?: ReactNode;
  /** Posa mostrata quando il disegno è fermo (default: arrivo) */
  rest?: "a";
  /** Durata di un ciclo in secondi */
  dur?: number;
}

const GROUND = 90;
const STAND: Pose = { head: [60, 18], sh: [60, 28], hip: [60, 55], knee: [60, 72], foot: [62, GROUND], elb: [63, 42], hand: [64, 55] };

const FIGURES: Record<GymFigure, FigureDef> = {
  squat: {
    a: { ...STAND, elb: [67, 36], hand: [65, 27] },
    b: { head: [63, 36], sh: [58, 45], hip: [46, 68], knee: [68, 68], foot: [62, GROUND], elb: [66, 52], hand: [63, 44] },
    plate: "hand",
  },
  deadlift: {
    a: { head: [79, 45], sh: [70, 52], hip: [48, 60], knee: [64, 74], foot: [60, GROUND], elb: [69, 64], hand: [68, 76] },
    b: { ...STAND, hip: [58, 55], elb: [61, 42], hand: [62, 56] },
    plate: "hand",
    rest: "a",
  },
  lunge: {
    a: { head: [62, 18], sh: [62, 28], hip: [62, 55], knee: [76, 72], foot: [78, GROUND], knee2: [50, 74], foot2: [40, GROUND], elb: [63, 42], hand: [64, 54] },
    b: { head: [62, 31], sh: [62, 41], hip: [62, 68], knee: [80, 70], foot: [78, GROUND], knee2: [52, 86], foot2: [36, 85], elb: [63, 55], hand: [64, 66] },
  },
  stepup: {
    a: { head: [64, 18], sh: [63, 28], hip: [62, 55], knee: [76, 62], foot: [80, 78], knee2: [61, 72], foot2: [60, GROUND], elb: [64, 42], hand: [66, 54] },
    b: { head: [80, 7], sh: [80, 17], hip: [80, 43], knee: [80, 61], foot: [80, 78], knee2: [86, 58], foot2: [80, 72], elb: [82, 30], hand: [86, 40] },
    props: <rect x="70" y="78" width="34" height="12" rx="2" />,
    rest: "a",
  },
  bridge: {
    a: { head: [20, 84], sh: [30, 85], hip: [60, 85], knee: [78, 66], foot: [90, GROUND], elb: [42, 88], hand: [54, 88] },
    b: { head: [20, 84], sh: [30, 85], hip: [60, 68], knee: [80, 64], foot: [90, GROUND], elb: [42, 88], hand: [54, 88] },
  },
  calf: {
    a: { ...STAND, foot: [64, 82], knee: [60, 66], hip: [60, 49], sh: [60, 22], head: [60, 12], elb: [63, 36], hand: [64, 49] },
    b: { head: [60, 6], sh: [60, 16], hip: [60, 43], knee: [60, 60], foot: [64, 80], elb: [63, 30], hand: [64, 43] },
    props: <rect x="56" y="82" width="40" height="8" rx="2" />,
  },
  legpress: {
    a: { head: [24, 42], sh: [30, 52], hip: [44, 76], knee: [58, 52], foot: [72, 60], elb: [38, 66], hand: [48, 74] },
    b: { head: [24, 42], sh: [30, 52], hip: [44, 76], knee: [66, 60], foot: [90, 46], elb: [38, 66], hand: [48, 74] },
    plate: "foot",
    props: <path d="M22 54 L40 84 L58 84" fill="none" />,
  },
  plank: {
    a: { head: [25, 60], sh: [34, 68], hip: [66, 73], knee: [84, 80], foot: [102, 88], elb: [34, 88], hand: [46, 88] },
    b: { head: [25, 61], sh: [34, 69], hip: [66, 75], knee: [84, 81], foot: [102, 88], elb: [34, 88], hand: [46, 88] },
    dur: 4,
  },
  sideplank: {
    a: { head: [28, 54], sh: [36, 63], hip: [66, 71], knee: [84, 80], foot: [102, 88], elb: [36, 88], hand: [48, 88], elb2: [38, 49], hand2: [40, 36] },
    b: { head: [28, 55], sh: [36, 64], hip: [66, 79], knee: [84, 84], foot: [102, 88], elb: [36, 88], hand: [48, 88], elb2: [38, 50], hand2: [40, 37] },
    dur: 4,
  },
  pushup: {
    a: { head: [25, 54], sh: [34, 61], hip: [66, 69], knee: [84, 78], foot: [102, 88], elb: [35, 75], hand: [36, 88] },
    b: { head: [25, 73], sh: [34, 78], hip: [66, 80], knee: [84, 84], foot: [102, 88], elb: [23, 72], hand: [36, 88] },
  },
  row: {
    a: { head: [86, 45], sh: [76, 50], hip: [50, 58], knee: [62, 74], foot: [60, GROUND], elb: [77, 62], hand: [78, 74] },
    b: { head: [86, 45], sh: [76, 50], hip: [50, 58], knee: [62, 74], foot: [60, GROUND], elb: [66, 46], hand: [73, 58] },
    plate: "hand",
  },
  press: {
    a: { ...STAND, head: [60, 22], sh: [60, 32], elb: [70, 42], hand: [68, 30] },
    b: { ...STAND, head: [60, 22], sh: [60, 32], elb: [67, 19], hand: [66, 6] },
    plate: "hand",
  },
  pullup: {
    a: { head: [64, 28], sh: [60, 37], hip: [60, 63], knee: [60, 79], foot: [56, 94], elb: [60, 23], hand: [60, 9] },
    b: { head: [65, 6], sh: [60, 20], hip: [60, 46], knee: [60, 62], foot: [56, 77], elb: [72, 24], hand: [60, 9] },
    props: <path d="M36 8 H84" fill="none" />,
  },
  crunch: {
    a: { head: [21, 83], sh: [32, 86], hip: [60, 86], knee: [76, 68], foot: [90, GROUND], elb: [24, 76], hand: [22, 80] },
    b: { head: [31, 63], sh: [38, 74], hip: [60, 86], knee: [76, 68], foot: [90, GROUND], elb: [36, 58], hand: [32, 60] },
  },
  superman: {
    a: { head: [95, 81], sh: [84, 85], hip: [60, 85], knee: [42, 86], foot: [24, 86], elb: [97, 86], hand: [110, 86] },
    b: { head: [95, 70], sh: [84, 77], hip: [60, 85], knee: [42, 81], foot: [24, 72], elb: [97, 72], hand: [110, 67] },
  },
  stretch: {
    a: { head: [58, 34], sh: [58, 44], hip: [60, 72], knee: [80, 70], foot: [82, GROUND], knee2: [50, 88], foot2: [30, 86], elb: [52, 58], hand: [60, 66] },
    b: { head: [65, 37], sh: [65, 47], hip: [67, 75], knee: [84, 70], foot: [82, GROUND], knee2: [50, 88], foot2: [30, 86], elb: [59, 61], hand: [67, 69] },
    dur: 5,
  },
};

function Anim({ attr, from, to, dur }: { attr: string; from: number; to: number; dur: number }) {
  if (from === to) return null;
  return (
    <animate
      attributeName={attr}
      values={`${from};${to};${to};${from};${from}`}
      keyTimes="0;0.4;0.5;0.9;1"
      dur={`${dur}s`}
      repeatCount="indefinite"
    />
  );
}

function Bone({ a1, a2, b1, b2, dur, back }: { a1: Pt; a2: Pt; b1: Pt; b2: Pt; dur: number; back?: boolean }) {
  return (
    <line x1={a1[0]} y1={a1[1]} x2={a2[0]} y2={a2[1]} opacity={back ? 0.45 : 1}>
      <Anim attr="x1" from={a1[0]} to={b1[0]} dur={dur} />
      <Anim attr="y1" from={a1[1]} to={b1[1]} dur={dur} />
      <Anim attr="x2" from={a2[0]} to={b2[0]} dur={dur} />
      <Anim attr="y2" from={a2[1]} to={b2[1]} dur={dur} />
    </line>
  );
}

function Dot({ a, b, r, dur, filled }: { a: Pt; b: Pt; r: number; dur: number; filled?: boolean }) {
  return (
    <circle cx={a[0]} cy={a[1]} r={r} fill={filled ? "currentColor" : "none"}>
      <Anim attr="cx" from={a[0]} to={b[0]} dur={dur} />
      <Anim attr="cy" from={a[1]} to={b[1]} dur={dur} />
    </circle>
  );
}

interface FigureProps {
  figure?: GymFigure;
  size?: number;
  still?: boolean;
  /** Disegna il peso (bilanciere, manubrio): falso per gli esercizi a corpo libero */
  loaded?: boolean;
}

export function ExerciseFigure({ figure, size = 120, still = false, loaded = true }: FigureProps) {
  const def = figure ? FIGURES[figure] : undefined;
  if (!def) return null;
  const a = still && def.rest !== "a" ? def.b : def.a;
  const b = still ? a : def.b;
  const dur = def.dur ?? 2.8;
  const offset = (p: Pt): Pt => [p[0] + 3, p[1]];
  const leg2 = (p: Pose) => ({ knee: p.knee2 ?? offset(p.knee), foot: p.foot2 ?? offset(p.foot) });
  const arm2 = (p: Pose) => (p.elb2 && p.hand2 ? { elb: p.elb2, hand: p.hand2 } : null);
  const a2 = leg2(a);
  const b2 = leg2(b);
  const armA = arm2(a);
  const armB = arm2(b);

  return (
    <svg
      className="gym-figure"
      viewBox="0 0 120 100"
      width={size}
      height={(size * 100) / 120}
      role="img"
      aria-label="Disegno dell'esercizio"
      stroke="currentColor"
      strokeWidth={3.2}
      strokeLinecap="round"
      strokeLinejoin="round"
      fill="none"
    >
      <path d={`M8 ${GROUND + 2} H112`} className="gym-figure__ground" strokeWidth={1.5} />
      {def.props && (
        <g className="gym-figure__props" strokeWidth={2.4}>
          {def.props}
        </g>
      )}
      <Bone a1={a.hip} a2={a2.knee} b1={b.hip} b2={b2.knee} dur={dur} back />
      <Bone a1={a2.knee} a2={a2.foot} b1={b2.knee} b2={b2.foot} dur={dur} back />
      {armA && armB && (
        <>
          <Bone a1={a.sh} a2={armA.elb} b1={b.sh} b2={armB.elb} dur={dur} back />
          <Bone a1={armA.elb} a2={armA.hand} b1={armB.elb} b2={armB.hand} dur={dur} back />
        </>
      )}
      <Bone a1={a.sh} a2={a.hip} b1={b.sh} b2={b.hip} dur={dur} />
      <Bone a1={a.hip} a2={a.knee} b1={b.hip} b2={b.knee} dur={dur} />
      <Bone a1={a.knee} a2={a.foot} b1={b.knee} b2={b.foot} dur={dur} />
      <Bone a1={a.sh} a2={a.elb} b1={b.sh} b2={b.elb} dur={dur} />
      <Bone a1={a.elb} a2={a.hand} b1={b.elb} b2={b.hand} dur={dur} />
      <Dot a={a.head} b={b.head} r={6.5} dur={dur} />
      {def.plate && loaded && (
        <g className="gym-figure__plate">
          <Dot a={a[def.plate] as Pt} b={b[def.plate] as Pt} r={5} dur={dur} filled />
        </g>
      )}
    </svg>
  );
}
