/**
 * Draws Ray's bushy tail with its dark rings.
 *
 * The tail is a row of circles along a curve. Sitting, the curve goes from his hip out to the right and up, and sways.
 * Asleep, it wraps around his front like a blanket. In between, every circle is somewhere on the way.
 */
import { between, COLOURS, type Colour } from './grid.ts';
import type { Pose } from './pose.ts';

/** The nearest circle to a dot: how far outside its edge the dot is (less than 0: inside), and where on the tail. */
interface Nearest {
  outside: number;
  /** 0 is where the tail begins, 1 is its tip. */
  place: number;
}

/** A dot this close to the edge still belongs to the tail. */
const EDGE = 0.15;

/** The tail while he sits, and while it is not yet wrapped around him. */
export function tailColour(x: number, y: number, pose: Pose): Colour {
  return pose.curl ? curledTail(x, y, pose) : sittingTail(x, y, pose);
}

/** The part of the tail that lies in front of him while he sleeps. */
export function tailInFront(x: number, y: number, pose: Pose): Colour {
  return pose.curl < 0.25 ? null : curledTail(x, y, pose);
}

function sittingTail(x: number, y: number, pose: Pose): Colour {
  const nearest = findNearest(24, (place) => {
    const middle = sittingCurve(place, pose);
    // a wavy edge looks like fur
    const fur = 0.35 * Math.sin(Math.atan2(y - middle.y, x - middle.x) * 5 + place * 9);
    return Math.hypot(x - middle.x, y - middle.y) - (thickness(place) + fur);
  });
  if (nearest.outside > EDGE) return null;
  return nearest.place > 0.9 ? COLOURS.dark : rings(nearest.place);
}

function curledTail(x: number, y: number, pose: Pose): Colour {
  const { curl } = pose;
  const nearest = findNearest(34, (place) => {
    const sitting = sittingCurve(place, pose);
    // the blanket: a wide half circle around his front
    const angle = 0.22 + (Math.PI + 0.4 - 0.22) * place;
    const asleepX = 23.3 - 13.5 * Math.cos(angle);
    const asleepY = 24.4 - pose.breath * 0.12 + 8.6 * Math.sin(angle);
    const middleX = between(sitting.x, asleepX, curl);
    // on its way, the tail swings down a little instead of moving in a straight line
    const middleY = between(sitting.y, asleepY, curl) + Math.sin(curl * Math.PI) * 2 * (1 - place);
    const radius = between(thickness(place), 4.45 - 0.55 * (place - 0.45) ** 2, curl);
    const fur = 0.35 * Math.sin(Math.atan2(y - middleY, x - middleX) * 6 + place * 11);
    return Math.hypot(x - middleX, y - middleY) - (radius + fur);
  });
  const { outside, place } = nearest;
  if (outside > EDGE) return null;
  if (curl <= 0.25) return place > 0.89 ? COLOURS.dark : rings(place);

  // Wrapped around him, the tail is right in front of us, so it gets a dark edge, a lit middle and softer rings.
  const besideHisBody = x > 13.5 && x < 33.8 && y < 29;
  if (outside > -0.38) return besideHisBody ? COLOURS.shade : COLOURS.dark;
  if (Math.sin(place * Math.PI * 6.5 - 0.3) > 0.22 && place < 0.9) return outside > -1.6 ? COLOURS.brown : COLOURS.shade;
  return outside < -1.7 ? COLOURS.light : COLOURS.orange;
}

/** The middle line of the tail while he sits, turned by the sway. The tip sways the most. */
function sittingCurve(place: number, pose: Pose) {
  const sway = pose.tail * place;
  const outX = 11 * place;
  const outY = -5.5 * place ** 1.4;
  return {
    x: 27.5 + outX * Math.cos(sway) - outY * Math.sin(sway),
    y: 34.5 + outX * Math.sin(sway) + outY * Math.cos(sway),
  };
}

/** Half the width of the tail: it gets a little thinner towards the tip. */
function thickness(place: number): number {
  return 3.9 - 0.6 * place;
}

/** Orange and dark rings in turn. */
function rings(place: number): Colour {
  return Math.floor(place * 5 + 0.5) % 2 ? COLOURS.dark : COLOURS.orange;
}

/** Tries places along the tail and keeps the one that the dot is closest to. */
function findNearest(steps: number, outsideAt: (place: number) => number): Nearest {
  const best: Nearest = { outside: Infinity, place: 0 };
  for (let step = 0; step <= steps; step++) {
    const outside = outsideAt(step / steps);
    if (outside < best.outside) {
      best.outside = outside;
      best.place = step / steps;
    }
  }
  return best;
}
