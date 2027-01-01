/**
 * The cocoa break.
 *
 * Now and then, during a long think, a mug of hot chocolate appears beside Ray. He picks it up, drinks, enjoys it and
 * puts it back. It happens rarely and never twice in a row: a surprise is only nice while it stays one.
 *
 * A break is a list of small steps, each with a name and a length. For every step, `frameOf` says where the mug and his
 * paws are, and what his face does.
 */
import { alongCurve, betweenPoints, ease, limit, move, overshoot, type Point } from './grid.ts';
import { CHIN } from './draw-body.ts';
import type { Face, Mug } from './pose.ts';

/** A break may begin after so long a think... */
const AFTER_MS = 8000;
/** ...in one of three thinks. */
const CHANCE = 1 / 3;
/** A break that is interrupted ends quickly: the mug shrinks away. */
const PUT_AWAY_MS = 250;

// Places on the grid where the mug can be.
const TABLE: Point = { x: 37.5, y: 36.5 }; // beside him, on the edge of the input box
const CHEST: Point = { x: 21.5, y: 28.5 };
const SNUG: Point = { x: 21.5, y: 26.5 }; // right under his chin
const MOUTH: Point = { x: 21.5, y: 22.5 };
const BEND: Point = { x: 33, y: 25 }; // the mug is lifted in a curve towards this point

/** Where his right paw rests when it has nothing to do. */
export const RIGHT_PAW_RESTS: Point = { x: 27.4, y: 31.4 };

// Where a paw touches the mug, counted from the middle of the mug.
const BESIDE: Point = { x: -5, y: 0.5 };
const UNDERNEATH: Point = { x: 0.3, y: 4.8 };
const LEFT_SIDE: Point = { x: -5.3, y: 0.6 };
const RIGHT_SIDE: Point = { x: 5.3, y: 0.6 };

type StepName =
  | 'appear' | 'reach' | 'lift' | 'hold' | 'raise' | 'sip' | 'lower' | 'enjoy' | 'cosy' | 'smell' | 'sigh'
  | 'blow' | 'taste' | 'too hot' | 'ponder' | 'one hand' | 'put down' | 'let go' | 'disappear';

type Step = [name: StepName, seconds: number];

const START: Step[] = [['appear', 0.6], ['reach', 0.7], ['lift', 0.9], ['hold', 0.5]];
const END: Step[] = [['one hand', 0.45], ['put down', 0.8], ['let go', 0.5], ['disappear', 0.5]];

interface Style {
  steps: Step[];
  /** Where the mug goes after a sip, if not to his chest. */
  lowerTo?: Point;
  /** He sways gently with pleasure. */
  sways?: boolean;
}

export type CocoaStyle = 'classic' | 'savour' | 'hot' | 'thinking';

/** Four ways to drink hot chocolate. */
const STYLES: Record<CocoaStyle, Style> = {
  classic: { steps: [...START, ['raise', 0.6], ['sip', 1.4], ['lower', 0.5], ['enjoy', 0.7], ['cosy', 1.1], ...END] },
  // slowly, with all senses
  savour: {
    lowerTo: SNUG,
    sways: true,
    steps: [
      ['appear', 0.8], ['reach', 1.0], ['lift', 1.3], ['hold', 0.6], ['smell', 1.8],
      ['raise', 0.8], ['sip', 1.6], ['lower', 0.6], ['sigh', 1.3],
      ['raise', 0.8], ['sip', 1.2], ['lower', 0.6], ['cosy', 1.4],
      ['one hand', 0.6], ['put down', 1.0], ['let go', 0.6], ['disappear', 0.7],
    ],
  },
  // too hot! He has to blow on it first
  hot: {
    steps: [
      ...START, ['blow', 1.0], ['taste', 0.35], ['too hot', 0.8], ['blow', 1.0],
      ['raise', 0.6], ['sip', 1.3], ['lower', 0.5], ['enjoy', 0.7], ['cosy', 0.6], ...END,
    ],
  },
  // small sips, with his thoughts elsewhere
  thinking: {
    steps: [
      ...START, ['ponder', 1.6], ['raise', 0.5], ['sip', 0.9], ['lower', 0.5],
      ['ponder', 1.8], ['raise', 0.5], ['sip', 0.9], ['lower', 0.5], ['ponder', 1.2], ...END,
    ],
  },
};

/** In these steps the mug is on its way somewhere. */
const MOVING = new Set<StepName>(['lift', 'raise', 'taste', 'lower', 'put down', 'too hot', 'smell']);
/** In these steps he holds it with both paws. */
const BOTH_PAWS = new Set<StepName>([
  'blow', 'raise', 'sip', 'taste', 'too hot', 'lower', 'enjoy', 'cosy', 'smell', 'sigh', 'ponder',
]);

/** One step of a running break: when it is, and where the mug starts and ends. */
interface PlannedStep {
  name: StepName;
  from: number;
  to: number;
  start: Point;
  end: Point;
}

/** One moment of a break. */
export interface CocoaFrame {
  mug: Mug;
  leftPaw: Point;
  rightPaw: Point | null;
  /** Null: he keeps his thinking face. */
  face: Face | null;
  /** How strongly he blows on the mug, which bends the steam (0 to 1). */
  wind: number;
  /** Extra steam, when it is too hot (0 to 1). */
  puff: number;
  /** He thinks while he drinks, so question marks may rise. */
  ponders: boolean;
}

/** Decides when a break happens, and plays it. */
export class CocoaBreaks {
  private dueAt = Infinity;
  private hadOne = false;
  private lastStyle: CocoaStyle | '' = '';
  private playing: { style: Style; steps: PlannedStep[]; startedAt: number } | null = null;
  private puttingAway: { mug: Mug; since: number } | null = null;

  /** The current moment of the break, or null. */
  frame: CocoaFrame | null = null;

  get running(): boolean {
    return this.playing !== null;
  }

  /** The mug of an interrupted break is still disappearing. */
  get isPuttingAway(): boolean {
    return this.puttingAway !== null;
  }

  /** He begins to think: decides by chance whether there will be a break this time. */
  plan(now: number, allowed: boolean): void {
    this.dueAt = !this.hadOne && allowed && Math.random() < CHANCE ? now + AFTER_MS : Infinity;
    this.hadOne = false;
  }

  isDue(now: number): boolean {
    return !this.playing && now >= this.dueAt;
  }

  /** Begins a break, in another style than last time unless one is given. */
  start(now: number, wanted?: CocoaStyle): void {
    const others = (Object.keys(STYLES) as CocoaStyle[]).filter((name) => name !== this.lastStyle);
    const name = wanted ?? others[Math.floor(Math.random() * others.length)]!;
    this.playing = { style: STYLES[name], steps: planSteps(STYLES[name]), startedAt: now };
    this.lastStyle = name;
    this.hadOne = true;
    this.dueAt = Infinity;
  }

  /** Something more important comes: the mug is put away quickly. A break that has not begun may still come. */
  putAway(now: number): void {
    if (this.playing && this.frame) this.puttingAway = { mug: this.frame.mug, since: now };
    this.playing = null;
    this.frame = null;
  }

  /** No break any more in this think. */
  cancel(now: number): void {
    this.dueAt = Infinity;
    this.putAway(now);
  }

  /** Works out the current moment. */
  step(now: number): void {
    // The browser gives each picture the time at which it began. A click can be a few milliseconds later than that, and
    // a break that has not begun yet would count as over.
    const seconds = this.playing ? Math.max(0, now - this.playing.startedAt) / 1000 : 0;
    this.frame = this.playing && frameOf(this.playing.style, this.playing.steps, seconds, now);
    if (!this.frame) this.playing = null;
  }

  /** The disappearing mug of an interrupted break. */
  shrinkingMug(now: number): Mug | null {
    if (!this.puttingAway) return null;
    const { mug, since } = this.puttingAway;
    const left = 1 - (now - since) / PUT_AWAY_MS;
    if (left > 0) return { ...mug, size: mug.size * left };
    this.puttingAway = null;
    return null;
  }
}

/** Works out the times of all steps, and the way of the mug. */
function planSteps(style: Style): PlannedStep[] {
  let time = 0;
  let mugAt = TABLE;
  return style.steps.map(([name, seconds]) => {
    const start = mugAt;
    mugAt = mugAfter(name, style) ?? mugAt;
    const step = { name, from: time, to: time + seconds, start, end: mugAt };
    time += seconds;
    return step;
  });
}

/** Where the mug is at the end of a step, or nothing if the step does not move it. */
function mugAfter(step: StepName, style: Style): Point | undefined {
  switch (step) {
    case 'lift': case 'hold': return CHEST;
    case 'raise': case 'taste': return MOUTH;
    case 'lower': return style.lowerTo ?? CHEST;
    case 'too hot': return { x: CHEST.x, y: CHEST.y + 1 };
    case 'smell': return SNUG;
    case 'put down': return TABLE;
    default: return undefined;
  }
}

/** The moment that is `seconds` into the break, or null when it is over. */
function frameOf(style: Style, steps: PlannedStep[], seconds: number, now: number): CocoaFrame | null {
  const step = steps.find(({ from, to }) => seconds >= from && seconds < to);
  if (!step) return null;
  const progress = (seconds - step.from) / (step.to - step.from);
  const smooth = ease(progress);
  const sway = style.sways ? 0.05 * Math.sin(now / 650) : 0;

  let mug = step.end;
  if (step.name === 'lift' || step.name === 'put down') mug = alongCurve(step.start, BEND, step.end, smooth);
  else if (step.name === 'too hot') mug = betweenPoints(step.start, step.end, Math.min(1, progress * 4)); // quickly!
  else if (MOVING.has(step.name)) mug = betweenPoints(step.start, step.end, smooth);

  const frame = { size: 1, leftPaw: CHIN, rightPaw: null as Point | null, face: null as Face | null, wind: 0, puff: 0, ponders: false };
  switch (step.name) {
    case 'appear':
      frame.size = Math.max(0, overshoot(progress));
      frame.face = { lookX: 0.9, lookY: 0.8, ears: 0.45, happy: 0.2 };
      break;
    case 'reach':
      frame.rightPaw = betweenPoints(RIGHT_PAW_RESTS, move(TABLE, BESIDE), smooth);
      frame.face = { lookX: 0.9, lookY: 0.8, ears: 0.3, happy: 0.2, tilt: 0.05 };
      break;
    case 'lift': // his eyes follow the mug
      frame.rightPaw = move(mug, betweenPoints(BESIDE, UNDERNEATH, smooth));
      frame.face = { lookX: limit((mug.x - 21) / 12, -1, 1), lookY: limit((mug.y - 20) / 10, -1, 1), happy: 0.25 };
      break;
    case 'hold': // the second paw comes to help
      frame.rightPaw = move(CHEST, betweenPoints(UNDERNEATH, RIGHT_SIDE, smooth));
      frame.leftPaw = betweenPoints(CHIN, move(CHEST, LEFT_SIDE), smooth);
      frame.face = { lookY: 0.7, happy: 0.4, ears: 0.2 };
      break;
    case 'blow':
      frame.face = { lookY: 0.7, happy: 0.3, mouth: progress > 0.15 && progress < 0.85 ? 0.35 : 0 };
      frame.wind = Math.sin(Math.PI * progress);
      break;
    case 'raise':
      frame.face = { happy: 1, lookY: 0.2 };
      break;
    case 'sip': // the mug goes up by one dot in the middle of the sip
      mug = { x: step.end.x, y: step.end.y - (progress > 0.25 && progress < 0.75 ? 1 : 0) };
      frame.face = { happy: 1, headDown: -0.6, tilt: -0.03 + sway };
      break;
    case 'taste':
      frame.face = { lookY: 0.4, headDown: -0.3 };
      break;
    case 'too hot': // big eyes, ears up, and he shakes his head
      frame.face = {
        eyes: 1.3, happy: 0, ears: 0.9, headDown: -1.1 * (1 - progress), mouth: progress < 0.6 ? 0.45 : 0,
        tilt: 0.06 * Math.sin(progress * 30) * (1 - progress),
      };
      frame.puff = 1 - progress;
      break;
    case 'lower':
      frame.face = { happy: 1, tilt: sway };
      break;
    case 'enjoy':
      frame.face = { happy: 0.95, mouth: progress < 0.55 ? 0.6 : 0, wiggle: Math.sin(Math.PI * 2 * progress), glow: 1 };
      break;
    case 'cosy':
      frame.face = { happy: 0.7, lookY: 0.5, glow: 0.6, tilt: sway };
      break;
    case 'smell':
      frame.face = { happy: 1, ears: -0.25, glow: 0.6, tilt: sway };
      break;
    case 'sigh':
      frame.face = {
        happy: 0.9, ears: -0.35, glow: 1, mouth: progress > 0.2 && progress < 0.7 ? 0.3 : 0,
        headDown: 0.5 * Math.sin(Math.PI * progress), tilt: sway,
      };
      break;
    case 'ponder':
      frame.ponders = true;
      break;
    case 'one hand': // the left paw goes back to his chin
      frame.rightPaw = move(step.end, betweenPoints(RIGHT_SIDE, UNDERNEATH, smooth));
      frame.leftPaw = betweenPoints(move(step.end, LEFT_SIDE), CHIN, smooth);
      break;
    case 'put down':
      frame.rightPaw = move(mug, betweenPoints(UNDERNEATH, BESIDE, smooth));
      break;
    case 'let go':
      frame.rightPaw = betweenPoints(move(TABLE, BESIDE), RIGHT_PAW_RESTS, smooth);
      break;
    case 'disappear':
      frame.size = 1 - smooth;
      break;
  }
  if (BOTH_PAWS.has(step.name)) {
    frame.leftPaw = move(mug, LEFT_SIDE);
    frame.rightPaw = move(mug, RIGHT_SIDE);
  }
  const { size, ...rest } = frame;
  // the middle of the mug goes to the middle of a dot (see draw-mug.ts)
  const onDot = (value: number) => Math.round(value - 0.5) + 0.5;
  return { ...rest, mug: { x: onDot(mug.x), y: onDot(mug.y), size } };
}
