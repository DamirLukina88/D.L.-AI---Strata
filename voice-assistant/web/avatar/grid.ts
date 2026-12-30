/**
 * The paper that Ray is drawn on: a grid of 46 by 40 dots, his colours, and a little geometry.
 *
 * Ray is not a picture file. For every dot of the grid, the drawing code answers one question: "which colour is here?"
 * That is why he can move so freely: change a number, ask again for every dot, and he looks different.
 *
 * Positions are counted in dots, from the top left corner: x to the right, y down.
 */

export const COLUMNS = 46;
export const ROWS = 40;

/** The colour of a dot, or null where nothing is drawn. */
export type Colour = string | null;

export interface Point {
  x: number;
  y: number;
}

/** Ray's colours: oranges and browns, a warm white, and a dark blue for his eyes and nose. */
export const COLOURS = {
  orange: '#e8834e',
  light: '#f4a46e',
  shade: '#c8673a',
  paw: '#9a6038',
  brown: '#7a4a2e',
  dark: '#4a2c1d',
  white: '#f6efe4',
  navy: '#17213b',
  blush: '#e9967a',
  tongue: '#f08a9a',
  /** The dark line around him on light pages, and around his mug. */
  edge: '#3a2216',
  cocoa: '#5a3220',
  mugShade: '#d8c9b6',
  mugRim: '#fffaf2',
  mugGlint: '#ffffff',
} as const;

/** One number for each dot, to look it up in a list or a map. */
export function dotAt(x: number, y: number): number {
  return y * COLUMNS + x;
}

/**
 * How far a point lies from the middle of an ellipse: below 1 is inside, 1 is the edge, above 1 is outside.
 * Nearly everything about Ray is made of ellipses.
 */
export function ellipse(x: number, y: number, centerX: number, centerY: number, radiusX: number, radiusY: number): number {
  return ((x - centerX) / radiusX) ** 2 + ((y - centerY) / radiusY) ** 2;
}

/** Keeps a number between two limits. */
export function limit(value: number, lowest: number, highest: number): number {
  return Math.max(lowest, Math.min(highest, value));
}

/** Turns steady progress (0 to 1) into natural movement: a slow start, a fast middle, a slow end. */
export function ease(progress: number): number {
  return progress * progress * (3 - 2 * progress);
}

/** The value on the way from one number to another. 0 is the start, 1 the end. */
export function between(from: number, to: number, progress: number): number {
  return from + (to - from) * progress;
}

/** The place on the straight way from one point to another. */
export function betweenPoints(from: Point, to: Point, progress: number): Point {
  return { x: between(from.x, to.x, progress), y: between(from.y, to.y, progress) };
}

/** The place on a curved way, which bends towards a third point without touching it. */
export function alongCurve(from: Point, bend: Point, to: Point, progress: number): Point {
  const left = 1 - progress;
  const weigh = (a: number, b: number, c: number) => left ** 2 * a + 2 * left * progress * b + progress * progress * c;
  return { x: weigh(from.x, bend.x, to.x), y: weigh(from.y, bend.y, to.y) };
}

/** A point moved by some distance. */
export function move(point: Point, by: Point): Point {
  return { x: point.x + by.x, y: point.y + by.y };
}

/** Like `ease`, but it goes a little too far and comes back. Things that pop up look lively this way. */
export function overshoot(progress: number): number {
  const t = progress - 1;
  return t * t * (2.9 * t + 1.9) + 1;
}
