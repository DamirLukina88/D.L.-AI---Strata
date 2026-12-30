/**
 * Solving an equation: Ray writes 2x+1=7 on a notepad, taps the pencil on his chin, and then a light bulb goes on. On a
 * new page he writes x=3 and underlines it. For mathematics.
 */
import { dotAt, limit, move, type Point } from '../grid.ts';
import type { Face } from '../pose.ts';
import {
  APPEAR, DISAPPEAR, drawnLines, drawPencil, emptyFrame, fillBox, LET_GO, movePaws, nod, PENCIL_GRIP, sizeAt, TAKE,
  writtenText, type Activity, type Moment, type WorkFrame,
} from './activity.ts';

const PAD = { left: 13, right: 29, top: 26, bottom: 39 };
const INK = '#1e3a8a';

const QUESTION = writtenText('2x+1', 14, 28);
const QUESTION_2 = writtenText('=7', 14, 34);
const ANSWER = writtenText('x=3', 15, 29);
const UNDERLINE = drawnLines([[15, 35, 25, 35]]);

/** y: yellow, h: highlight, g: grey socket, r: rays that flicker. */
const BULB = ['..r.r..', 'r.yyy.r', '.yyhyy.', '.yyyyy.', '.yyyyy.', '..yyy..', '..ggg..', '..ggg..'];
const BULB_COLOURS: Record<string, readonly [number, number, number]> = {
  y: [250, 204, 21], h: [255, 255, 255], g: [148, 163, 184], r: [253, 224, 71],
};

export const maths: Activity = {
  beginning: [[APPEAR, 0.5], [TAKE, 0.5]],
  middle: [
    ['write question', 2.4], ['write question 2', 1.2], ['ponder', 1.6], ['aha', 1.1], ['turn page', 0.5],
    ['write answer', 1.8], ['underline', 0.5], ['proud', 1.1], ['turn last page', 0.5],
  ],
  end: [[LET_GO, 0.5], [DISAPPEAR, 0.5]],
  repeats: 2,

  frame(moment) {
    const frame = emptyFrame();
    drawPad(frame, sizeAt(moment));
    const writingAt = drawWriting(frame, moment);

    // The pencil writes, taps his chin while he ponders, or waits above the pad.
    const tapping = { x: 24.5, y: 21.5 + (Math.floor(moment.progress * 8) % 2) };
    const tip = writingAt ?? (moment.step === 'ponder' ? tapping : { x: 24, y: 25 });
    movePaws(frame, moment, { x: 13.2, y: 32 }, move(tip, PENCIL_GRIP));
    if (frame.rightPaw && moment.step !== LET_GO) drawPencil(frame, tip);

    if (moment.step === 'aha') drawBulb(frame, moment, Math.min(1, moment.progress * 3));
    if (moment.step === 'turn page') drawBulb(frame, moment, 1 - moment.progress);
    frame.face = faceAt(moment, writingAt);
    return frame;
  },
};

/** A white notepad with a row of rings along the top. */
function drawPad(frame: WorkFrame, size: number): void {
  fillBox(frame, PAD, size, (x, y) => {
    if (y === PAD.top) return x % 2 ? '#64748b' : '#cbd5e1';
    return x === PAD.right ? '#e2d6c6' : '#fbf7f0';
  });
}

/** Draws what is written at this moment. Returns the place where he writes, or null when he does not. */
function drawWriting(frame: WorkFrame, { step, progress, smooth }: Moment): Point | null {
  // When a page turns, the writing disappears from the top down.
  const hiddenAbove = step.startsWith('turn') ? PAD.top + 1 + smooth * 13 : 0;
  /** Shows a part (0 to 1) of some writing, and returns the last dot of it. */
  const show = (writing: Point[], part: number, colour = INK): Point => {
    const count = Math.floor(writing.length * part);
    for (const dot of writing.slice(0, count)) if (dot.y >= hiddenAbove) frame.behind.set(dotAt(dot.x, dot.y), colour);
    return writing[Math.max(0, count - 1)]!;
  };

  switch (step) {
    case 'write question':
      return show(QUESTION, progress);
    case 'write question 2':
      show(QUESTION, 1);
      return show(QUESTION_2, progress);
    case 'ponder': case 'aha': case 'turn page':
      show(QUESTION, 1);
      show(QUESTION_2, 1);
      return null;
    case 'write answer':
      return show(ANSWER, progress);
    case 'underline':
      show(ANSWER, 1);
      return show(UNDERLINE, smooth, '#2563eb');
    case 'proud': case 'turn last page':
      show(ANSWER, 1);
      show(UNDERLINE, 1, '#2563eb');
      return null;
    default:
      return null;
  }
}

/** The light bulb above his head. */
function drawBulb(frame: WorkFrame, { progress }: Moment, alpha: number): void {
  BULB.forEach((row, y) =>
    [...row].forEach((sign, x) => {
      const rgb = BULB_COLOURS[sign];
      const flickersOff = sign === 'r' && Math.floor(progress * 6) % 2 === 1;
      if (rgb && !flickersOff) frame.floating.push({ x: 37 + x, y: 1 + y, rgb, alpha });
    }),
  );
}

function faceAt({ step, progress }: Moment, writingAt: Point | null): Face | null {
  if (writingAt) return { lookX: limit((writingAt.x - 21) / 9, -1, 1), lookY: 0.95, tongue: 1 };
  switch (step) {
    case APPEAR: case TAKE: return { lookY: 0.9, ears: 0.3 };
    case 'ponder': return { lookX: 0.7, lookY: -0.75, tilt: -0.05, ears: 0.15 };
    case 'aha': return {
      eyes: 1.25, ears: 0.9, mouth: progress < 0.5 ? 0.5 : 0, lookX: 0.6, lookY: -0.6,
      headDown: -0.8 * Math.sin(Math.PI * Math.min(1, progress * 2)),
    };
    case 'turn page': case 'turn last page': return { lookY: 0.9, happy: 0.3 };
    case 'proud': return { happy: 0.8, glow: 1, headDown: nod(progress), ears: 0.3 };
    default: return null;
  }
}
