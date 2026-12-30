/** A small round knob for Ray's control panels: 3 by 3 dots, with a dark dot that shows where it points. */
import { dotAt } from '../grid.ts';
import type { WorkFrame } from './activity.ts';

/** The eight directions, clockwise from the top. */
const DIRECTIONS = [[0, -1], [1, -1], [1, 0], [1, 1], [0, 1], [-1, 1], [-1, 0], [-1, -1]] as const;

/** Draws a knob that points in one of eight directions. Numbers beyond 7 go around again. */
export function drawKnob(frame: WorkFrame, x: number, y: number, direction: number): void {
  for (let down = -1; down <= 1; down++) {
    for (let right = -1; right <= 1; right++) {
      frame.behind.set(dotAt(x + right, y + down), right && down ? '#94a3b8' : '#e2e8f0');
    }
  }
  const [right, down] = DIRECTIONS[((Math.round(direction) % 8) + 8) % 8]!;
  frame.behind.set(dotAt(x + right, y + down), '#0f172a');
}
