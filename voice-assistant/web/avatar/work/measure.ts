/**
 * Measuring a printed part: a blue cube stands on the input box. Ray closes his callipers on it, squints, and reads
 * 20.0. Perfect! He measures again, and reads 19.9. Hmm. For 3D printing.
 */
import { between, COLUMNS, dotAt } from '../grid.ts';
import { questionMark } from '../floating.ts';
import type { Face } from '../pose.ts';
import {
  APPEAR, DISAPPEAR, emptyFrame, LET_GO, movePaws, sizeAt, TAKE, writtenText,
  type Activity, type Moment, type WorkFrame,
} from './activity.ts';

const PART = { left: 35, right: 40, top: 34, bottom: 39 };
/** The jaw on the right stays where it is, and the left one slides. This is where it touches the part. */
const FIXED_JAW = 41;
const CLOSED = 34;
const DISPLAY_BLUE = [56, 189, 248] as const;

export const measure: Activity = {
  beginning: [[APPEAR, 0.7], [TAKE, 0.5]],
  middle: [
    ['open', 0.6], ['close', 1.1], ['squint', 0.8], ['read 20.0', 1.4],
    ['open again', 0.5], ['close again', 0.8], ['read 19.9', 1.2], ['hmm', 1.0],
  ],
  end: [[LET_GO, 0.5], [DISAPPEAR, 0.6]],
  repeats: 2,

  frame(moment) {
    const frame = emptyFrame();
    drawPart(frame, sizeAt(moment));
    const jaw = jawAt(moment);
    drawCallipers(frame, moment, jaw);
    movePaws(frame, moment, null, { x: jaw + 1.2, y: 28.2 }); // his other paw stays at his chin
    drawReading(frame, moment);
    frame.face = faceAt(moment);
    return frame;
  },
};

/** The printed cube, with the fine lines that every 3D print has. */
function drawPart(frame: WorkFrame, size: number): void {
  const middle = (PART.left + PART.right) / 2;
  for (let y = PART.top; y <= PART.bottom; y++) {
    for (let x = PART.left; x <= PART.right; x++) {
      if (Math.abs(x - middle) > 3 * size || PART.bottom - y > 6 * size - 0.5) continue;
      const side = y % 2 ? '#38bdf8' : '#0ea5e9';
      frame.behind.set(dotAt(x, y), y === PART.top ? '#7dd3fc' : x === PART.right ? '#0369a1' : side);
    }
  }
}

/** Where the sliding jaw is. */
function jawAt({ step, smooth }: Moment): number {
  const opened = step === 'open' ? 30 : 31; // the first time he opens it a little wider
  if (step.startsWith('open')) return Math.round(between(CLOSED, opened, smooth));
  if (step.startsWith('close')) return Math.round(between(opened, CLOSED, smooth));
  return CLOSED;
}

/** The callipers: a bar with small marks, and two jaws. They come in from the right and leave that way. */
function drawCallipers(frame: WorkFrame, { step, smooth }: Moment, jaw: number): void {
  const away = step === APPEAR ? Math.round((1 - smooth) * 14) : step === DISAPPEAR ? Math.round(smooth * 14) : 0;
  const dot = (x: number, y: number, colour: string) => {
    if (x + away < COLUMNS) frame.front.set(dotAt(x + away, y), colour);
  };
  for (let x = jaw; x <= 44; x++) {
    dot(x, 30, '#e2e8f0');
    if (x % 2 === 0 && x > jaw + 2) dot(x, 29, '#94a3b8');
  }
  for (let y = 31; y <= 37; y++) {
    dot(FIXED_JAW, y, '#cbd5e1');
    dot(jaw, y, '#cbd5e1');
  }
  for (let x = jaw; x <= jaw + 2; x++) dot(x, 29, '#64748b');
}

/** The number on the display, which blinks when it is new, and a question mark for the strange second one. */
function drawReading(frame: WorkFrame, { step, progress }: Moment): void {
  const reading = step.startsWith('read') ? step.slice('read '.length) : step === 'hmm' ? '19.9' : null;
  const blinkedOff = step !== 'hmm' && progress < 0.3 && Math.floor(progress * 13) % 2 === 1;
  if (reading && !blinkedOff) {
    for (const dot of writtenText(reading, 30, 22)) frame.floating.push({ ...dot, rgb: DISPLAY_BLUE, alpha: 0.95 });
  }
  if (step === 'hmm') {
    for (const dot of questionMark(39, Math.round(4 - progress * 2))) {
      frame.floating.push({ ...dot, rgb: DISPLAY_BLUE, alpha: Math.sin(Math.PI * progress) });
    }
  }
}

function faceAt({ step, progress }: Moment): Face | null {
  switch (step) {
    case APPEAR: return { lookX: 0.9, lookY: 0.9, ears: 0.4 };
    case TAKE: case 'open': case 'open again': return { lookX: 0.9, lookY: 0.9, ears: 0.15 };
    case 'close': case 'close again': return { lookX: 0.9, lookY: 0.9, tongue: 1 };
    case 'squint': return { lookX: 0.9, lookY: 0.9, happy: 0.45, eyes: 0.85, tongue: 1 };
    case 'read 20.0': { // it takes him a moment to see that it is exactly right
      const pleased = progress > 0.4;
      const nodding = pleased ? 0.6 * Math.sin((Math.PI * 2 * (progress - 0.4)) / 0.6) : 0;
      return { lookX: 0.8, lookY: 0.4, happy: pleased ? 0.7 : 0.2, glow: 0.6, headDown: nodding };
    }
    case 'read 19.9': return { lookX: 0.8, lookY: 0.4, eyes: 1.1 };
    case 'hmm': return { lookX: 0.5, lookY: -0.3, tilt: 0.09, mouth: 0.25, ears: 0.3 };
    default: return null;
  }
}
