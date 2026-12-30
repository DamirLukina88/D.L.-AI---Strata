/**
 * Ray's pose: all the numbers that describe how he looks at one moment.
 *
 * The motion code (motion.ts) changes these numbers 60 times a second. The drawing code (draw-*.ts) only reads them.
 */
import type { Colour, Point } from './grid.ts';

/** A dot that floats around Ray without being part of him: steam, sparkles, the light of a lamp. */
export interface FloatingDot {
  x: number;
  y: number;
  /** Red, green and blue, from 0 to 255. */
  rgb: readonly [number, number, number];
  /** How visible it is, from 0 to 1. */
  alpha: number;
}

/** His mug of cocoa. `size` is 1 at full size, and smaller while it appears or disappears. */
export interface Mug extends Point {
  size: number;
}

/** Things he works with. Each map tells the colour of the dots that they cover. */
export interface Props {
  /** Behind his arms: a sheet of paper, a cube, a control panel. */
  behind: Map<number, Exclude<Colour, null>>;
  /** In front of his paws: a pencil, a measuring tool. */
  front: Map<number, Exclude<Colour, null>>;
}

export interface Pose {
  // --- the head, moved about his neck ---
  /** Down (more than 0) or up. A nod. */
  headDown: number;
  /** Turned sideways, as an angle. */
  headTurn: number;
  /** Stretched in width and height. Together they squash him a little on loud sounds. */
  headWidth: number;
  headHeight: number;

  // --- the face ---
  /** 0: eyes open, 1: closed. */
  blink: number;
  /** The size of his eyes. 1 is normal. */
  eyes: number;
  /** 0 to 1. From about a half, his eyes become happy little arcs. */
  happy: number;
  /** Where he looks: -1 is left or up, 1 is right or down. */
  lookX: number;
  lookY: number;
  /** 0: closed, 1: open. */
  mouth: number;
  /** 0 to 1, the open mouth of a yawn. */
  yawn: number;
  /** Above a half, the tip of his tongue shows: he concentrates. */
  tongue: number;
  /** 0 to 1, warmer cheeks. */
  glow: number;
  /** The tilt of the head that goes with his mood. The head follows it a moment later. */
  tilt: number;

  // --- the ears: more than 0 is up, less is drooping ---
  ears: number;
  /** Extra lift for each ear alone. */
  leftEar: number;
  rightEar: number;

  // --- the body ---
  /** 0 to 1: the paw goes up to his chin. */
  pawAtChin: number;
  /** -1 to 1: breathing out and in. */
  breath: number;
  /** The swing of his tail, as an angle. */
  tail: number;
  /** 0: sitting, 1: curled up asleep. */
  curl: number;
  /** Closed, sleeping eyes. */
  asleep: boolean;

  // --- what he holds ---
  mug: Mug | null;
  /** Where his paws are while he holds something, and null for their usual place. Left and right as we see them. */
  leftPaw: Point | null;
  rightPaw: Point | null;
  props: Props | null;
}

/** Ray sitting calmly. */
export function calmPose(): Pose {
  return {
    headDown: 0, headTurn: 0, headWidth: 1, headHeight: 1,
    blink: 0, eyes: 1, happy: 0.1, lookX: 0, lookY: 0, mouth: 0, yawn: 0, tongue: 0, glow: 0, tilt: 0,
    ears: 0, leftEar: 0, rightEar: 0,
    pawAtChin: 0, breath: 0, tail: 0, curl: 0, asleep: false,
    mug: null, leftPaw: null, rightPaw: null, props: null,
  };
}

/** The parts of a pose that are numbers, and can therefore move smoothly. */
export type MovingPart = { [Key in keyof Pose]: Pose[Key] extends number ? Key : never }[keyof Pose];

/**
 * What an activity asks of his face. Anything left out stays as it is in a calm moment.
 *
 * `headDown` is added to his nodding. `wiggle` makes his ears go up in turns: more than 0 for the left, less for the
 * right one.
 */
export type Face = Partial<
  Pick<Pose, 'eyes' | 'happy' | 'ears' | 'tilt' | 'lookX' | 'lookY' | 'mouth' | 'tongue' | 'glow' | 'headDown'>
> & { wiggle?: number };

/**
 * Moves parts of a pose the way a spring would.
 *
 * Nothing alive moves at an even speed. A spring starts slowly, gets faster, and goes a tiny bit too far before it
 * rests. That small detail is most of what makes Ray look alive.
 */
export class Springs {
  private readonly speeds = new Map<MovingPart, number>();

  /**
   * One step towards a goal. `strength` is how hard the spring pulls. `ease` (below 1) is how much of the speed is
   * left after each step: a small number moves stiffly, a large one swings.
   */
  pull(pose: Pose, part: MovingPart, goal: number, strength: number, ease: number): void {
    const speed = ((this.speeds.get(part) ?? 0) + (goal - pose[part]) * strength) * ease;
    this.speeds.set(part, speed);
    pose[part] += speed;
  }

  /** Takes all speed out of one part. */
  rest(part: MovingPart): void {
    this.speeds.set(part, 0);
  }
}
