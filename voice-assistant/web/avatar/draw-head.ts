/**
 * Draws Ray's head: ears, eyes, nose, mouth and cheeks.
 *
 * The head has its own coordinates, in which it always sits straight, with its middle at (22, 14.6) and the chin near
 * y = 24. Nodding and turning happen outside, in draw-body.ts.
 *
 * The many numbers are places and sizes that were found by eye, by trying until he looked right. `bow` is how far he
 * has curled up to sleep: his head then sinks forward, gets narrower, and his face disappears into the fur.
 */
import { between, COLOURS, ellipse, type Colour } from './grid.ts';
import type { Pose } from './pose.ts';

/** From here on, he counts as curled up: his ears are drawn in front, and his fur gets the stripes of his forehead. */
const CURLED = 0.35;

const SIDES = [-1, 1] as const; // left and right, as we see them

/** The colour of one dot of the head, or null if the head is not there. */
export function headColour(x: number, y: number, pose: Pose): Colour {
  const bow = pose.curl;
  if (bow > CURLED) {
    const ear = earColour(x, y, pose);
    if (ear) return ear;
  }
  const fromMiddle = ellipse(x, y, 22, 14.6, 14 - 2.6 * bow, 9.6 - 0.1 * bow);
  if (fromMiddle < 1) {
    const faceY = bow ? y - 10.2 * bow ** 1.15 : y; // the face slides down while he bows
    return (
      (bow < 0.75 ? featureColour(x, faceY, pose) : null) ??
      cheekColour(x, faceY, pose) ??
      (bow > CURLED ? curledFur(x, y, fromMiddle) : fur(faceY, fromMiddle))
    );
  }
  if (bow > CURLED) return null;
  // a small tuft of darker hair on top of the head, a little to the right
  const inTuft = y > 3.6 && y < 5.4 && x > 24.2 && x < 28.4;
  if (inTuft && (x - 24.2) % 1.4 < 0.9 - (5.4 - y) * 0.25) return COLOURS.shade;
  return earColour(x, y, pose);
}

/** His ears: big, white, rounded triangles that lean outward, with orange fur at the bottom. */
export function earColour(x: number, y: number, pose: Pose): Colour {
  const bow = pose.curl;
  for (const side of SIDES) {
    const left = side < 0;
    const lift = pose.ears + (left ? pose.leftEar : pose.rightEar);
    // where the ear grows out of the head, and how far it leans
    const rootX = 22 + side * between(10.4, left ? 6.8 : 5.8, bow);
    const rootY = between(7.8, left ? 12.6 : 14.0, bow);
    const angle = side * (between(0.55, left ? 0.68 : 0.9, bow) - lift * 0.2);
    // the same dot, seen from the ear: across it, and along it (less than 0 is towards the tip)
    const across = (x - rootX) * Math.cos(angle) + (y - rootY) * Math.sin(angle);
    const along = -(x - rootX) * Math.sin(angle) + (y - rootY) * Math.cos(angle);
    const height = 7 - 0.8 * bow + lift * 0.8;
    if (along >= 1.5 || along <= -height) continue;
    const halfWidth = (4.1 - 0.6 * bow) * Math.sqrt(Math.max(0, 1 + along / height)) + 0.3;
    if (Math.abs(across) >= halfWidth) continue;

    if (bow <= CURLED) return along > -2.2 ? COLOURS.orange : COLOURS.white;
    if (along > 0.4) return COLOURS.shade;
    if (along > -0.8 && Math.abs(across) < 1.25) return along > -0.1 ? COLOURS.paw : COLOURS.light;
    return COLOURS.white;
  }
  return null;
}

/** Eyebrows, eyes, nose and mouth. */
function featureColour(x: number, y: number, pose: Pose): Colour {
  return eyeColour(x, y, pose, -1) ?? eyeColour(x, y, pose, 1) ?? noseAndMouth(x, y, pose);
}

/** One eye, with the white mark above it that looks like an eyebrow. */
function eyeColour(x: number, y: number, pose: Pose, side: -1 | 1): Colour {
  const bow = pose.curl;
  const eyeX = 22 + side * (7.6 - 1.6 * bow) + pose.lookX * 0.8;
  const eyeY = 13.6 + pose.lookY * 0.6;

  // The brow slants, with the outer end higher, and goes up together with the ears.
  const browX = 22 + side * (7.4 - 1.8 * bow);
  const browY = 9.4 + 2.5 * bow - pose.ears * 0.5 - (side > 0 ? pose.rightEar : pose.leftEar) * 0.4;
  if (bow < 0.65 && ellipse(x, y + (x - browX) * side * 0.3, browX, browY, 2, 1.1) < 1) return COLOURS.white;

  // Asleep: an arc that hangs down, like a "u".
  if (pose.asleep) {
    const arc = Math.hypot((x - eyeX) / 2.2, (y - (eyeY - 0.7)) / 1.85);
    return y > eyeY - 0.6 && Math.abs(arc - 1) < 0.38 ? COLOURS.navy : null;
  }
  // Happy: an arc that stands up, like an "n".
  if (pose.happy > 0.55 && pose.blink < 0.5) {
    const arc = Math.hypot((x - eyeX) / 2.2, (y - (eyeY + 1.2)) / 1.9);
    return y < eyeY + 1.1 && Math.abs(arc - 1) < 0.38 ? COLOURS.navy : null;
  }
  // Otherwise a large round eye with a small light in it. Blinking and smiling make it flatter.
  const radius = 2.15 * pose.eyes;
  const height = Math.max(0.4, radius * (1 - pose.blink) * (1 - 0.5 * pose.happy));
  if (ellipse(x, y, eyeX, eyeY + pose.happy * 0.5, radius, height) >= 1) return null;
  const inLight = ellipse(x, y, eyeX - 0.8 + pose.lookX * 0.3, eyeY - 0.9, 0.6, 0.6) < 1;
  return inLight && pose.blink < 0.5 && pose.eyes > 0.6 ? COLOURS.white : COLOURS.navy;
}

/** The nose, a short line below it, and the mouth: yawning, speaking, or closed. */
function noseAndMouth(x: number, y: number, pose: Pose): Colour {
  const fromMiddle = Math.abs(x - 22);
  const lineTo = (end: number) => y > 16.8 && y < end && fromMiddle < 0.6;
  if (ellipse(x, y, 22, 16.1, 1.55, 0.85) < 1) return COLOURS.navy;

  if (pose.yawn > 0.1) {
    const width = 1.2 + pose.yawn * 1.6;
    const height = 0.7 + pose.yawn * 1.6;
    const middle = 19.3 + pose.yawn * 0.5;
    if (ellipse(x, y, 22, middle, width, height) < 1) {
      const onTongue = y > middle + 0.2 && ellipse(x, y, 22, middle + height * 0.45, width * 0.75, height * 0.6) < 1;
      return onTongue ? COLOURS.tongue : COLOURS.navy;
    }
    if (lineTo(18.2)) return COLOURS.navy;
  } else if (pose.mouth > 0.15) {
    if (ellipse(x, y, 22, 19.3, 1.1 + pose.mouth * 0.5, 0.6 + pose.mouth * 0.7) < 1) return COLOURS.navy;
    if (lineTo(18.4)) return COLOURS.navy;
  } else {
    if (lineTo(18.9)) return COLOURS.navy;
    if (y >= 18.9 && y < 20 && Math.abs(fromMiddle - 1.5) < 0.6) return COLOURS.navy; // the corners of his small mouth
  }
  // the tip of his tongue, in the corner of the mouth
  return pose.tongue > 0.5 && ellipse(x, y, 23.6, 20.6, 0.95, 0.8) < 1 ? COLOURS.tongue : null;
}

/** The white around his mouth, the white patches at the sides, and a little red between them and the eyes. */
function cheekColour(x: number, y: number, pose: Pose): Colour {
  const bow = pose.curl;
  if (ellipse(x, y, 22, 18.7, 5.6, 4.5) < 1) return COLOURS.white;
  for (const side of SIDES) {
    const left = side < 0;
    const cheekX = 22 + side * between(12.4, left ? 8.6 : 8.0, bow);
    const cheekY = 18.6 - (left ? 5.0 : 2.5) * bow;
    if (ellipse(x, y, cheekX, cheekY, 3.6 + 0.2 * bow, 4.2 + 0.4 * bow) < 1) return COLOURS.white;
    const inBlush = ellipse(x, y, 22 + side * 10.6, 16.4, 1.6 + pose.glow * 0.5, 0.8 + pose.glow * 0.3) < 1;
    if (bow < 0.6 && inBlush) return COLOURS.blush;
  }
  return null;
}

/** Orange fur, lighter on top where the light falls, and darker along the bottom. */
function fur(y: number, fromMiddle: number): Colour {
  if (fromMiddle > 0.72 && y > 19) return COLOURS.shade;
  if (fromMiddle < 0.45 && y < 9.5) return COLOURS.light;
  return COLOURS.orange;
}

/** The fur of the bowed head. We look at it from above, so its stripes and the bridge of his nose show. */
function curledFur(x: number, y: number, fromMiddle: number): Colour {
  if (y < 9.6 && fromMiddle < 0.65) return COLOURS.light;
  if (y > 19 && Math.abs(x - 21.5) < 4.5) return y > 20.4 ? COLOURS.white : COLOURS.light;
  const fromStripes = Math.abs(x - 21.8);
  if (y > 12 && y < 20 && fromStripes < 5.2 && Math.floor(fromStripes * 1.6 + (y - 12) * 0.7) % 3 === 0) {
    return COLOURS.shade;
  }
  if (fromMiddle > 0.78 && y > 14.5) return COLOURS.shade;
  return COLOURS.orange;
}
