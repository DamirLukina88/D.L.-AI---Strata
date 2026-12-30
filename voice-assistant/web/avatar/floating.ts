/**
 * The things that float around Ray: steam from his mug, the "z" of his sleep, question marks, and whatever his work
 * shows in the air.
 */
import { COLUMNS, limit, ROWS } from './grid.ts';
import type { FloatingDot, Mug } from './pose.ts';
import { dotsOf } from './work/activity.ts';

const QUESTION_MARK = [' ### ', '#   #', '    #', '  ## ', '  #  ', '     ', '  #  '];

/** Small, medium and large: the letter grows as it rises. */
const SLEEP_LETTERS = [
  ['###', ' # ', '###'],
  ['####', '  # ', ' #  ', '####'],
  ['#####', '   # ', '  #  ', ' #   ', '#####'],
];

/** The dots of a question mark with its top left corner here. */
export function questionMark(left: number, top: number) {
  return dotsOf(QUESTION_MARK, left, top);
}

/**
 * Two wisps of steam that rise from the mug, sway, and fade as they get higher.
 * `wind` bends them away (he blows), and `puff` makes them thicker (too hot!).
 */
export function steam(mug: Mug, now: number, wind: number, puff: number, onLightPage: boolean): FloatingDot[] {
  if (mug.size <= 0.3) return [];
  const seconds = now / 1000;
  const top = mug.y - 5 * mug.size;
  const strength = Math.min(1, (mug.size - 0.3) / 0.7) * (1 + 0.6 * puff);
  const rgb = onLightPage ? ([150, 130, 115] as const) : ([246, 239, 228] as const); // white would be invisible
  const dots: FloatingDot[] = [];
  for (const wisp of [0, 1]) {
    for (let height = 0; height < 9; height++) {
      // Each wisp is a row of dashes that travels upwards.
      const inDash = (height + seconds * 3.2 + wisp * 1.7) % 3.4;
      if (inDash > 2.1) continue;
      const sway = Math.sin(height * 0.8 - seconds * 2.6 + wisp * 2) * (0.5 + height * 0.08);
      const x = Math.floor(mug.x + (wisp ? 1 : -1) + sway + wind * height * 0.9);
      const alpha = Math.min(0.9, strength * 0.62) * (1 - height / 9) * Math.min(1, inDash / 0.4);
      dots.push({ x, y: Math.floor(top - height), rgb, alpha });
    }
  }
  return dots;
}

/** Two "z" that rise in turn while he sleeps. `since` is when they began, and `strength` fades them in and out. */
export function sleepLetters(now: number, since: number, strength: number, onLightPage: boolean): FloatingDot[] {
  if (strength <= 0.02) return [];
  const CYCLE = 4.2; // seconds
  const seconds = (now - since) / 1000;
  const rgb = onLightPage ? ([2, 132, 199] as const) : ([56, 189, 248] as const);
  return [0, CYCLE / 2].flatMap((delay) => {
    const inCycle = ((((seconds + delay) % CYCLE) + CYCLE) % CYCLE) / CYCLE;
    if (inCycle > 0.88) return []; // a short pause before the next one
    const rise = inCycle / 0.88;
    const alpha = Math.min(1, rise / 0.18) * limit((1 - rise) / 0.25, 0, 1) * 0.88 * strength;
    if (alpha < 0.05) return [];
    const letter = SLEEP_LETTERS[rise < 0.33 ? 0 : rise < 0.66 ? 1 : 2]!;
    const left = Math.floor(34.5 + rise * 6 + Math.sin(rise * Math.PI * 2) * 0.8);
    return dotsOf(letter, left, Math.floor(11.5 - rise * 11.5)).map((dot) => ({ ...dot, rgb, alpha }));
  });
}

/** Keeps the dots that can be seen: inside the grid, and not too faint. */
export function visibleDots(dots: FloatingDot[]): FloatingDot[] {
  return dots.filter(({ x, y, alpha }) => alpha >= 0.05 && x >= 0 && x < COLUMNS && y >= 0 && y < ROWS);
}

/** White and pale yellow cannot be seen on a light page, so they become a darker yellow there. */
export function forLightPage(dots: FloatingDot[]): FloatingDot[] {
  return dots.map((dot) => (dot.rgb[0] > 240 && dot.rgb[1] > 240 ? { ...dot, rgb: [180, 140, 20] as const } : dot));
}
