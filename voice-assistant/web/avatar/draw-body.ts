/**
 * Draws all of Ray: which colour does each dot of the grid have?
 *
 * The parts are asked from front to back. The first one that covers the dot decides, so things in front hide things
 * behind them: what he holds, his raised paw, his head, feet and arms, his body, and last his tail.
 */
import { COLOURS, dotAt, ease, ellipse, limit, type Colour, type Point } from './grid.ts';
import { earColour, headColour } from './draw-head.ts';
import { mugColour } from './draw-mug.ts';
import { tailColour, tailInFront } from './draw-tail.ts';
import type { Pose } from './pose.ts';

/** Where his arms begin. */
const LEFT_SHOULDER: Point = { x: 14.6, y: 29.6 };
const RIGHT_SHOULDER: Point = { x: 27.4, y: 29.6 };

/** Where his paw rests when he thinks. */
export const CHIN: Point = { x: 18.2, y: 23 };

/** The colour of Ray at the middle of a dot, or null where he is not. */
export function rayColour(x: number, y: number, pose: Pose): Colour {
  return (
    heldThings(x, y, pose) ??
    raisedPaw(x, y, pose) ??
    headAndSleepingTail(x, y, pose) ??
    feetAndArms(x, y, pose) ??
    bodyAndTail(x, y, pose)
  );
}

/** His paws with a mug, a pencil or anything else in them. */
function heldThings(x: number, y: number, pose: Pose): Colour {
  const { leftPaw, rightPaw, mug, props } = pose;
  if (!rightPaw && !mug && !props) return null;

  for (const paw of [leftPaw, rightPaw]) {
    if (!paw) continue;
    const inPaw = ellipse(x, y, paw.x, paw.y + pose.headDown * 0.3, 2.4, 2.1);
    if (inPaw < 1) return inPaw > 0.5 ? COLOURS.dark : COLOURS.brown;
  }

  const dot = dotAt(Math.floor(x), Math.floor(y));
  const armWidth = props ? 1.8 : 2.2; // thinner while he works, so that we can see his work
  const found =
    props?.front.get(dot) ??
    mugColour(x, y, mug) ??
    (leftPaw && armColour(x, y, LEFT_SHOULDER, leftPaw, armWidth)) ??
    (rightPaw && armColour(x, y, RIGHT_SHOULDER, rightPaw, armWidth)) ??
    props?.behind.get(dot);
  if (found) return found;

  // When only one paw works, the other stays at his chin.
  return props && !leftPaw ? thinkingPaw(x, y, CHIN.x, CHIN.y + 0.8 + pose.headDown * 0.5) : null;
}

/** The paw that goes up to his chin while he thinks, or covers his mouth when he yawns. */
function raisedPaw(x: number, y: number, pose: Pose): Colour {
  const { leftPaw, rightPaw, mug, props } = pose;
  const yawning = leftPaw && !mug && !props && !rightPaw;
  if (!yawning && (pose.pawAtChin <= 0.05 || leftPaw)) return null;

  const paw = yawning ? leftPaw : { x: 15.6 + pose.pawAtChin * 2.6, y: 31.8 - pose.pawAtChin * 8.8 };
  const found = thinkingPaw(x, y, paw.x, paw.y + pose.headDown * 0.5);
  if (found) return found;

  const fromArm = distanceToLine(x, y, { x: 14.6, y: 30 }, paw);
  if (fromArm >= 2.3) return null;
  return yawning && fromArm > 1.7 ? COLOURS.dark : COLOURS.paw;
}

function thinkingPaw(x: number, y: number, pawX: number, pawY: number): Colour {
  const inPaw = ellipse(x, y, pawX, pawY, 2.8, 2.2);
  if (inPaw >= 1) return null;
  return inPaw > 0.6 ? COLOURS.brown : COLOURS.paw;
}

/** An arm from the shoulder to the paw, with a dark edge. */
function armColour(x: number, y: number, shoulder: Point, paw: Point, width: number): Colour {
  const fromArm = distanceToLine(x, y, shoulder, paw);
  if (fromArm >= width) return null;
  return fromArm > width - 0.7 ? COLOURS.dark : COLOURS.paw;
}

/** How far a dot is from the line between two points. */
function distanceToLine(x: number, y: number, from: Point, to: Point): number {
  const wayX = to.x - from.x;
  const wayY = to.y - from.y;
  const lengthSquared = wayX * wayX + wayY * wayY || 1;
  const nearest = limit(((x - from.x) * wayX + (y - from.y) * wayY) / lengthSquared, 0, 1);
  return Math.hypot(x - from.x - wayX * nearest, y - from.y - wayY * nearest);
}

/** The head. While he sleeps, his ears and then his tail lie in front of it. */
function headAndSleepingTail(x: number, y: number, pose: Pose): Colour {
  const { curl } = pose;
  // From the grid to the head's own coordinates: undo the nod, the turn and the stretching, all about his neck.
  const fromNeckX = x - (21 + 3.2 * curl);
  const fromNeckY = y - (24.9 + 5.6 * curl) - pose.headDown + pose.breath * (0.25 + 0.25 * curl);
  const turn = -(pose.headTurn + 0.25 * curl);
  const headX = (fromNeckX * Math.cos(turn) - fromNeckY * Math.sin(turn)) / pose.headWidth + 22;
  const headY = (fromNeckX * Math.sin(turn) + fromNeckY * Math.cos(turn)) / pose.headHeight + 24;

  if (curl > 0.35) {
    const ear = earColour(headX, headY, pose);
    if (ear) return ear;
  }
  if (y > 25.5 || x > 32 || x < 13.5) {
    const tail = tailInFront(x, y, pose);
    if (tail) return tail;
  }
  return headColour(headX, headY, pose);
}

/** His feet with their pink pads, and the arms that hang down. They slip into the ball of fur when he curls up. */
function feetAndArms(x: number, y: number, pose: Pose): Colour {
  if (pose.curl >= 0.55) return null;
  const tuck = pose.curl ? ease(pose.curl / 0.55) : 0;
  for (const side of [-1, 1]) {
    const footX = 21 + side * (5.6 - 1.5 * tuck);
    const footY = 37.4 - 4.2 * tuck;
    if (ellipse(x, y, footX, footY, 3.4, 2.3) >= 1) continue;
    const onPad = ellipse(x, y, footX, footY + 0.6, 1.4, 0.8) < 1;
    const onToe = ellipse(x, y, footX + side * 1.6, footY - 0.7, 0.6, 0.5) < 1;
    return onPad || onToe ? COLOURS.light : COLOURS.paw;
  }
  for (const side of [-1, 1]) {
    // an arm that does something else is drawn elsewhere
    if (side < 0 ? pose.pawAtChin > 0.05 || pose.leftPaw : pose.rightPaw) continue;
    const inArm = ellipse(x, y, 21 + side * (6.4 - 1.5 * tuck), 30.4 - 1.5 * tuck + pose.breath * 0.1, 2.5, 3.6);
    if (inArm < 1) return inArm > 0.62 ? COLOURS.dark : COLOURS.paw;
  }
  return null;
}

/** The body: a brown belly while he sits, a round orange back while he sleeps. The tail is behind it. */
function bodyAndTail(x: number, y: number, pose: Pose): Colour {
  const { curl, breath } = pose;
  const middleX = 21 - 2.2 * curl;
  const middleY = 31.2 - 8.4 * curl - breath * (0.15 + 0.35 * curl);
  const width = (10.2 + 1.2 * curl) * (1 + breath * 0.03 * curl);
  const height = (7 + 2.8 * curl) * (1 + breath * (0.02 + 0.03 * curl));
  const inBody = ellipse(x, y, middleX, middleY, width, height);
  const fur = 0.07 * Math.sin(Math.atan2(y - middleY, x - middleX) * 11); // a wavy edge
  if (inBody >= 1 + fur) return tailColour(x, y, pose);

  if (inBody > (curl ? 0.84 : 0.82) + fur) return COLOURS.dark;
  if (curl <= 0.35) return COLOURS.brown;
  const inShoulder = ellipse(x, y, middleX - 1.4, middleY - 0.2, 4.6, 5.8);
  if (inShoulder < 1 && inBody < 0.62) return inShoulder < 0.6 ? COLOURS.dark : COLOURS.brown;
  if ((x < middleX + 1.5 || y < middleY - 2.5) && inBody > 0.45) {
    return y < middleY - 3.8 || x < middleX - 6 ? COLOURS.light : COLOURS.orange;
  }
  return inBody > 0.25 ? COLOURS.orange : COLOURS.shade;
}
