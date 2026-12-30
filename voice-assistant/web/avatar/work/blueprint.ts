/**
 * Drawing a plan: Ray has a blue sheet on his lap. He draws a box with its size beside it, wipes it out, and draws a
 * gear wheel. For programming, and for designing things.
 */
import { dotAt, limit, move, type Point } from '../grid.ts';
import {
  APPEAR, DISAPPEAR, drawnLines, drawPencil, emptyFrame, LET_GO, movePaws, nod, PENCIL_GRIP, sizeAt, TAKE,
  type Activity, type WorkFrame,
} from './activity.ts';

const SHEET = { left: 12, right: 30, top: 28, bottom: 38 };

/** A box seen at an angle, and a line beside it with a small bar at each end, as in a technical drawing. */
const BOX = drawnLines([
  [15, 31, 21, 31], [21, 31, 21, 37], [21, 37, 15, 37], [15, 37, 15, 31], // the front
  [15, 31, 18, 29], [18, 29, 24, 29], [24, 29, 21, 31], // the top
  [24, 29, 24, 35], [24, 35, 21, 37], // the side
  [27, 29, 27, 35], [26, 29, 28, 29], [26, 35, 28, 35], // the size
]);

const GEAR = drawGear();

/** A gear wheel with eight teeth, a hole for its axle, and a dashed line through the middle. */
function drawGear(): Point[] {
  const dots = new Map<number, Point>();
  for (let angle = -Math.PI / 2; angle < Math.PI * 1.5; angle += 0.04) {
    const radius = Math.cos(angle * 8) > 0.2 ? 3.4 + 1.1 : 3.4; // farther out where a tooth is
    const x = Math.round(20 + radius * Math.cos(angle));
    const y = Math.round(33 + radius * Math.sin(angle) * 0.9);
    if (!dots.has(dotAt(x, y))) dots.set(dotAt(x, y), { x, y });
  }
  const hole = [{ x: 20, y: 32 }, { x: 21, y: 33 }, { x: 20, y: 34 }, { x: 19, y: 33 }];
  const dashes = [13, 27].map((x) => ({ x, y: 33 }));
  return [...dots.values(), ...hole, ...dashes];
}

export const blueprint: Activity = {
  beginning: [[APPEAR, 0.6], [TAKE, 0.5]],
  middle: [['draw box', 4.5], ['admire box', 1.2], ['wipe box', 0.6], ['draw gear', 4.2], ['admire gear', 1.0], ['wipe gear', 0.6]],
  end: [[LET_GO, 0.5], [DISAPPEAR, 0.5]],
  repeats: 2,

  frame(moment) {
    const frame = emptyFrame();
    drawSheet(frame, sizeAt(moment));

    const [action, subject] = moment.step.split(' ');
    const drawing = subject === 'gear' ? GEAR : BOX;
    const visible = {
      draw: Math.floor(drawing.length * moment.progress),
      admire: drawing.length,
      wipe: Math.floor(drawing.length * (1 - moment.smooth)),
    }[action!] ?? 0;
    for (const dot of drawing.slice(0, visible)) frame.behind.set(dotAt(dot.x, dot.y), '#e0f2fe');

    // The pencil is where the line grows. Otherwise it waits above the sheet.
    const tip = action === 'draw' ? drawing[Math.max(0, visible - 1)]! : { x: 24, y: 27 };
    movePaws(frame, moment, { x: 12.6, y: 33 }, move(tip, PENCIL_GRIP));
    if (frame.rightPaw && moment.step !== LET_GO) drawPencil(frame, tip);

    if (action === 'draw') frame.face = { lookX: limit((tip.x - 21) / 9, -1, 1), lookY: 0.95, tongue: 1, happy: 0.1 };
    else if (action === 'admire') frame.face = { happy: 0.75, glow: 0.8, headDown: nod(moment.progress), ears: 0.3 };
    else if (moment.step !== LET_GO && moment.step !== DISAPPEAR) frame.face = { lookY: 0.9, ears: 0.3 };
    return frame;
  },
};

/** The blue sheet with its faint pattern of dots. It grows from its middle in all directions. */
function drawSheet(frame: WorkFrame, size: number): void {
  const middleX = (SHEET.left + SHEET.right) / 2;
  const middleY = (SHEET.top + SHEET.bottom) / 2;
  for (let y = SHEET.top; y <= SHEET.bottom; y++) {
    for (let x = SHEET.left; x <= SHEET.right; x++) {
      if (Math.abs(x - middleX) > (SHEET.right - middleX) * size + 0.01) continue;
      if (Math.abs(y - middleY) > (SHEET.bottom - middleY) * size + 0.01) continue;
      const atEdge = x === SHEET.left || x === SHEET.right || y === SHEET.top || y === SHEET.bottom;
      const onPattern = x % 3 === 0 && y % 3 === 0;
      frame.behind.set(dotAt(x, y), atEdge ? '#0b4a75' : onPattern ? '#2b7fb8' : '#16629a');
    }
  }
}
