/**
 * What all of Ray's activities have in common.
 *
 * On a long task he does not only think, he works: he draws a plan, solves a cube, measures something. Each activity is
 * a small film made of named steps. It has a beginning, a middle that can repeat, and an end:
 *
 *     beginning: the thing appears, he takes it      middle: he works with it      end: he lets go, it disappears
 *
 * Each activity has a file of its own with a function `frame`. It gets one moment of the film and returns what to draw.
 */
import { COLUMNS, betweenPoints, dotAt, ease, overshoot, type Point } from '../grid.ts';
import { CHIN } from '../draw-body.ts';
import { RIGHT_PAW_RESTS } from '../cocoa.ts';
import type { Face, FloatingDot, Props } from '../pose.ts';

/** One step of the film: its name, and how many seconds it takes. */
export type Step = [name: string, seconds: number];

/** One moment of the film. */
export interface Moment {
  /** The name of the current step. */
  step: string;
  /** How much of the step is over, from 0 to 1. */
  progress: number;
  /** The same, with a slow start and a slow end. */
  smooth: number;
}

/** What to draw at one moment. */
export interface WorkFrame extends Props {
  floating: FloatingDot[];
  /** Null: he keeps his thinking face. */
  face: Face | null;
  leftPaw: Point | null;
  rightPaw: Point | null;
}

export interface Activity {
  beginning: Step[];
  middle: Step[];
  end: Step[];
  /** How often the middle is played. */
  repeats: number;
  frame: (moment: Moment, now: number) => WorkFrame;
}

/** Beginning and end are nearly the same everywhere. */
export const APPEAR = 'appear';
export const TAKE = 'take';
export const LET_GO = 'let go';
export const DISAPPEAR = 'disappear';

/** The moment that is `seconds` into an activity, or null when it is over. */
export function momentAt(activity: Activity, seconds: number): Moment | null {
  const lengthOf = (steps: Step[]) => steps.reduce((sum, [, length]) => sum + length, 0);
  const beginning = lengthOf(activity.beginning);
  const middle = lengthOf(activity.middle);
  const middleEnds = beginning + activity.repeats * middle;

  let steps = activity.beginning;
  let time = seconds;
  if (seconds >= middleEnds) {
    steps = activity.end;
    time = seconds - middleEnds;
  } else if (seconds >= beginning) {
    steps = activity.middle;
    time = (seconds - beginning) % middle;
  }
  for (const [step, length] of steps) {
    if (time < length) return { step, progress: time / length, smooth: ease(time / length) };
    time -= length;
  }
  return null;
}

/** An empty frame to draw into. */
export function emptyFrame(): WorkFrame {
  return { behind: new Map(), front: new Map(), floating: [], face: null, leftPaw: null, rightPaw: null };
}

/** The size of the thing he works with: it pops up at the beginning and shrinks away at the end. */
export function sizeAt(moment: Moment): number {
  if (moment.step === APPEAR) return Math.min(1.15, Math.max(0, overshoot(moment.progress)));
  if (moment.step === DISAPPEAR) return 1 - moment.smooth;
  return 1;
}

/** Whether a step lies behind us. For activities that play their middle only once. */
export function isOver(activity: Activity, moment: Moment, step: string): boolean {
  const names = [...activity.beginning, ...activity.middle, ...activity.end].map(([name]) => name);
  return names.indexOf(step) < names.indexOf(moment.step);
}

/**
 * Moves his paws to the thing and back. Without a place for the left paw, that one stays at his chin.
 * "Left" and "right" are as we see them.
 */
export function movePaws(frame: WorkFrame, moment: Moment, left: Point | null, right: Point): void {
  if (moment.step === TAKE) {
    frame.leftPaw = left && betweenPoints(CHIN, left, moment.smooth);
    frame.rightPaw = betweenPoints(RIGHT_PAW_RESTS, right, moment.smooth);
  } else if (moment.step === LET_GO) {
    frame.leftPaw = left && betweenPoints(left, CHIN, moment.smooth);
    frame.rightPaw = betweenPoints(right, RIGHT_PAW_RESTS, moment.smooth);
  } else if (moment.step !== APPEAR && moment.step !== DISAPPEAR) {
    frame.leftPaw = left;
    frame.rightPaw = right;
  }
}

/** Fills a rectangle that grows from the middle of its bottom edge. `colour` may leave dots empty. */
export function fillBox(
  frame: WorkFrame,
  box: { left: number; right: number; top: number; bottom: number },
  size: number,
  colour: (x: number, y: number) => string | null,
): void {
  const middle = (box.left + box.right) / 2;
  for (let y = box.top; y <= box.bottom; y++) {
    for (let x = box.left; x <= box.right; x++) {
      const tooWide = Math.abs(x - middle) > (box.right - middle) * size + 0.01;
      const tooHigh = box.bottom - y > (box.bottom - box.top) * size + 0.01;
      const found = tooWide || tooHigh ? null : colour(x, y);
      if (found) frame.behind.set(dotAt(x, y), found);
    }
  }
}

/** Two satisfied nods. */
export function nod(progress: number): number {
  return progress < 0.66 ? 0.7 * Math.sin(Math.PI * 2 * Math.min(1, progress * 1.5)) : 0;
}

// --- writing and drawing with a pencil ---

/** The few letters he needs, 3 dots wide and 5 high. */
const LETTERS: Record<string, string[]> = {
  '0': ['###', '# #', '# #', '# #', '###'],
  '1': [' # ', '## ', ' # ', ' # ', '###'],
  '2': ['###', '  #', '###', '#  ', '###'],
  '3': ['###', '  #', '###', '  #', '###'],
  '7': ['###', '  #', ' # ', ' # ', ' # '],
  '9': ['###', '# #', '###', '  #', '###'],
  x: ['   ', '# #', ' # ', '# #', '   '],
  '+': ['   ', ' # ', '###', ' # ', '   '],
  '=': ['   ', '###', '   ', '###', '   '],
  '.': ['   ', '   ', '   ', '   ', ' # '],
};

/** The dots of a small text, letter by letter, in the order in which a pencil would write them. */
export function writtenText(text: string, left: number, top: number): Point[] {
  return [...text].flatMap((letter, place) => dotsOf(LETTERS[letter]!, left + place * 4, top));
}

/** The places of all "#" in a small drawing. */
export function dotsOf(drawing: string[], left: number, top: number): Point[] {
  return drawing.flatMap((row, y) => [...row].flatMap((sign, x) => (sign === '#' ? [{ x: left + x, y: top + y }] : [])));
}

/** The dots of straight lines, in the order in which they are drawn, each one only once. */
export function drawnLines(lines: Array<[fromX: number, fromY: number, toX: number, toY: number]>): Point[] {
  const dots = new Map<number, Point>();
  for (const [fromX, fromY, toX, toY] of lines) {
    const steps = Math.max(Math.abs(toX - fromX), Math.abs(toY - fromY)) * 2 || 1;
    for (let step = 0; step <= steps; step++) {
      const x = Math.round(fromX + ((toX - fromX) * step) / steps);
      const y = Math.round(fromY + ((toY - fromY) * step) / steps);
      if (!dots.has(dotAt(x, y))) dots.set(dotAt(x, y), { x, y });
    }
  }
  return [...dots.values()];
}

/** Where his paw holds the pencil, counted from its tip. */
export const PENCIL_GRIP: Point = { x: 2.3, y: -1.6 };

/** A tiny pencil, from the dark tip to the pink rubber at the other end. */
export function drawPencil(frame: WorkFrame, tip: Point): void {
  const colours = ['#334155', '#facc15', '#eab308', '#f9a8d4'];
  colours.forEach((colour, n) => frame.front.set((Math.round(tip.y) - n) * COLUMNS + Math.round(tip.x) + n, colour));
}
