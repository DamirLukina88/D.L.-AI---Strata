/**
 * Solving a puzzle cube: rows and columns turn until the whole side is blue. A little hop, some sparkles, and he mixes
 * it up again. For hard problems.
 */
import { dotAt } from '../grid.ts';
import {
  APPEAR, DISAPPEAR, emptyFrame, LET_GO, movePaws, sizeAt, TAKE,
  type Activity, type Moment, type WorkFrame,
} from './activity.ts';

/** Red, orange, yellow, green, blue, white. A side of the cube holds the places of colours in this list. */
const COLOURS = ['#ef4444', '#fb923c', '#facc15', '#22c55e', '#38bdf8', '#f6efe4'];
const BLUE = 4;

/** The nine fields that we see, as three rows. */
type Side = number[][];

/** One turn: a row or a column (0 to 2), to one direction or the other. */
interface Turn {
  column: boolean;
  line: number;
  direction: -1 | 1;
}

/** How long one turn takes, and how long he looks before the next one. Uneven pauses look like thinking. */
const TURN_SECONDS = 0.34;
const PAUSES = [0.5, 0.3, 0.7, 0.35, 0.45, 0.3, 0.25];

const { sides: SIDES, turns: TURNS } = planSolution();
const SOLVED = SIDES.at(-1)!;
const SOLVING_SECONDS = TURNS.length * TURN_SECONDS + PAUSES.reduce((sum, pause) => sum + pause, 0);

/**
 * Plans all turns in advance: four that change something, and three that bring out the blue rows.
 *
 * It is a trick and not real solving: we only ever see one side, so a turning line may show any colours it likes.
 */
function planSolution(): { sides: Side[]; turns: Turn[] } {
  // Simple made-up numbers that are the same every time, so that the cube always plays the same well-tested film.
  let seed = 7;
  const chance = () => (seed = (seed * 9301 + 49297) % 233280) / 233280;
  const anyColour = () => Math.floor(chance() * 6);

  const sides: Side[] = [[[0, 3, 4], [5, 4, 1], [2, 4, 0]]];
  const turns: Turn[] = [];
  const copyLast = () => sides.at(-1)!.map((row) => [...row]);

  for (let n = 0; n < 4; n++) {
    const side = copyLast();
    const column = n % 2 === 1;
    const line = Math.floor(chance() * 3);
    for (let place = 0; place < 3; place++) {
      if (column) side[place]![line] = anyColour();
      else side[line]![place] = anyColour();
    }
    turns.push({ column, line, direction: chance() < 0.5 ? -1 : 1 });
    sides.push(side);
  }
  for (let line = 0; line < 3; line++) {
    const side = copyLast();
    side[line] = [BLUE, BLUE, BLUE];
    turns.push({ column: false, line, direction: line % 2 ? 1 : -1 });
    sides.push(side);
  }
  return { sides, turns };
}

/** What the cube looks like at one moment. */
interface CubeState {
  side: Side;
  /** The turn that is happening now, only in its first half. */
  turning: Turn | null;
  /** Whether any turn is happening. */
  busy: boolean;
  lookX: number;
}

export const cube: Activity = {
  beginning: [[APPEAR, 0.5], [TAKE, 0.4]],
  middle: [['solve', SOLVING_SECONDS], ['solved', 1.8], ['mix', 0.6]],
  end: [[LET_GO, 0.5], [DISAPPEAR, 0.5]],
  repeats: 2,

  frame(moment) {
    const frame = emptyFrame();
    const { step, progress } = moment;
    const state = stateAt(moment);
    const hop = step === 'solved' ? Math.round(-2 * Math.sin(Math.PI * Math.min(1, progress * 1.4))) : 0;
    const shake = step === 'mix' ? (Math.floor(progress * 8) % 2 ? 1 : -1) : 0;

    drawCube(frame, state, 17 + shake, 26 + hop, sizeAt(moment));
    movePaws(frame, moment, { x: 16.2 + shake, y: 31 + hop }, { x: 27.6 + shake, y: 31 + hop });
    if (step === 'solved') drawSparkles(frame, progress, hop);

    if (step === APPEAR || step === TAKE || step === 'mix') frame.face = { lookY: 0.8, ears: 0.3 };
    else if (step === 'solve') frame.face = { lookX: state.lookX, lookY: 0.8, tongue: 1, ears: state.busy ? 0.35 : 0.15 };
    else if (step === 'solved') { // first surprised, then happy
      const surprised = progress < 0.25;
      frame.face = {
        happy: surprised ? 0 : 0.8, eyes: surprised ? 1.25 : 1, ears: 0.8, glow: 1,
        headDown: -1.2 * Math.sin(Math.PI * Math.min(1, progress * 2.5)), mouth: progress < 0.3 ? 0.5 : 0,
      };
    }
    return frame;
  },
};

/** Finds the turn or the pause that belongs to this moment. */
function stateAt({ step, progress }: Moment): CubeState {
  const still = (side: Side): CubeState => ({ side, turning: null, busy: false, lookX: 0 });
  if (step === 'solved' || (step === 'mix' && progress < 0.5)) return still(SOLVED);
  if (step !== 'solve') return still(SIDES[0]!);

  let time = progress * SOLVING_SECONDS;
  for (const [n, turn] of TURNS.entries()) {
    const lookX = turn.column ? (turn.line - 1) * 0.5 : 0; // he looks at the column that turns
    if (time < TURN_SECONDS) {
      const secondHalf = time / TURN_SECONDS >= 0.5;
      return { side: SIDES[secondHalf ? n + 1 : n]!, turning: secondHalf ? null : turn, busy: true, lookX };
    }
    time -= TURN_SECONDS;
    // In the pause after a turn, the last colours are shown until the next turn begins.
    if (time < PAUSES[n]!) return { side: SIDES[n]!, turning: null, busy: false, lookX };
    time -= PAUSES[n]!;
  }
  return { ...still(SOLVED), lookX: TURNS.at(-1)!.column ? (TURNS.at(-1)!.line - 1) * 0.5 : 0 };
}

/** The cube is 10 dots wide: three fields of two dots, with dark lines between and around them. */
function drawCube(frame: WorkFrame, { side, turning }: CubeState, left: number, top: number, size: number): void {
  const isLine = (place: number) => place < 0 || place > 7 || place % 3 === 2;
  for (let y = 0; y < 10; y++) {
    for (let x = 0; x < 10; x++) {
      if (Math.abs(x - 4.5) > 5 * size || Math.abs(y - 4.5) > 5 * size) continue;
      let colour = '#111827';
      if (!isLine(x - 1) && !isLine(y - 1)) {
        let row = Math.floor((y - 1) / 3);
        let column = Math.floor((x - 1) / 3);
        // A line that turns is shown one dot farther, which is enough to see it move.
        let shifted = 0;
        if (turning && !turning.column && row === turning.line) {
          shifted = x - 1 - turning.direction;
          column = Math.floor(shifted / 3);
        } else if (turning?.column && column === turning.line) {
          shifted = y - 1 - turning.direction;
          row = Math.floor(shifted / 3);
        }
        if (!isLine(shifted)) colour = COLOURS[side[row]![column]!]!;
      }
      frame.behind.set(dotAt(left + x, top + y), colour);
    }
  }
}

/** Four little stars that twinkle one after the other. */
function drawSparkles(frame: WorkFrame, progress: number, hop: number): void {
  const stars = [[14, 24, 0], [30, 25, 0.3], [12, 31, 0.55], [32, 31, 0.8]] as const;
  const shape = [[0, 0], [1, 0], [-1, 0], [0, 1], [0, -1]] as const;
  for (const [x, y, delay] of stars) {
    const alpha = Math.max(0, Math.sin(Math.PI * 2 * (progress * 2 + delay)));
    if (alpha <= 0.2) continue;
    for (const [right, down] of shape) {
      const isMiddle = !right && !down;
      frame.floating.push({ x: x + right, y: y + down + hop, rgb: isMiddle ? [255, 255, 255] : [250, 204, 21], alpha });
    }
  }
}
