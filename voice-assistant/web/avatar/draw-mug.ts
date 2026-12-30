/**
 * Draws the white mug of hot chocolate.
 *
 * The mug always sits exactly on the dots of the grid. Anything in between would make its edges flicker as it moves.
 */
import { COLOURS, type Colour } from './grid.ts';
import type { Mug } from './pose.ts';

/** The colour of the mug at one dot of the big grid, or null. */
export function mugColour(x: number, y: number, mug: Mug | null): Colour {
  if (!mug || mug.size < 0.08) return null;
  const column = Math.round((x - mug.x) / mug.size);
  const row = Math.round((y - mug.y) / mug.size);
  const colour = insideMug(column, row);
  if (colour) return colour;

  // In front of his white fur, a white mug would disappear. A dark line around it keeps it visible.
  const inFrontOfHim = mug.y < 33 && mug.size > 0.6;
  const touches =
    insideMug(column - 1, row) || insideMug(column + 1, row) || insideMug(column, row - 1) || insideMug(column, row + 1);
  return inFrontOfHim && touches ? COLOURS.edge : null;
}

/** The mug itself, 9 dots wide and 8 high, counted from its middle. */
function insideMug(column: number, row: number): Colour {
  const onHandle = (column === 5 && (row === -3 || row === 1)) || (column === 6 && row >= -2 && row <= 0);
  if (onHandle) return COLOURS.white;
  if (Math.abs(column) > 4 || row < -4 || row > 3) return null;
  if (row === 3 && Math.abs(column) === 4) return null; // rounded corners at the bottom
  if (row === -4) return Math.abs(column) <= 3 ? COLOURS.cocoa : COLOURS.mugRim; // hot chocolate up to the rim
  if (column === 4) return COLOURS.mugShade;
  if (column === -3 && row >= -3 && row <= -1) return COLOURS.mugGlint;
  return COLOURS.white;
}
