/**
 * Falling asleep and waking up.
 *
 * Ray sleeps while no model is loaded, or when nobody has written for a long time. He curls up into a ball, with his
 * bushy tail around him. When he wakes, he uncurls, stretches and yawns, and puts a paw in front of his mouth, a
 * little too late, as one does.
 */
import { betweenPoints, ease, type Point } from './grid.ts';
import type { HabitSigns } from './habits.ts';
import type { Pose } from './pose.ts';

const FALL_ASLEEP_SECONDS = 1;
const UNCURL_SECONDS = 1.1;
const STRETCH_SECONDS = 1.5;

const LEFT_PAW_RESTS: Point = { x: 14.6, y: 30.4 };
const IN_FRONT_OF_MOUTH: Point = { x: 21.2, y: 20 };
const AT_CHIN: Point = { x: 18.2, y: 23 };

/** The pose while he falls asleep and sleeps. `seconds` is the time since he began. */
export function sleepingPose(pose: Pose, seconds: number, signs: HabitSigns): void {
  const curl = ease(Math.min(1, seconds / FALL_ASLEEP_SECONDS));
  putEverythingDown(pose);
  Object.assign(pose, {
    curl,
    asleep: curl > 0.2,
    ears: -0.2 * curl,
    leftEar: 0.35 * signs.leftEar, // his ears still twitch in his dreams
    rightEar: 0.35 * signs.rightEar,
  });
}

/** The pose while he wakes up. Returns false when he is awake. `willThink`: his paw then goes on to his chin. */
export function wakingPose(pose: Pose, seconds: number, willThink: boolean): boolean {
  if (seconds < UNCURL_SECONDS) {
    uncurl(pose, seconds / UNCURL_SECONDS);
    return true;
  }
  if (seconds < UNCURL_SECONDS + STRETCH_SECONDS) {
    stretchAndYawn(pose, (seconds - UNCURL_SECONDS) / STRETCH_SECONDS, willThink);
    return true;
  }
  Object.assign(pose, { curl: 0, asleep: false, yawn: 0, leftPaw: null });
  return false;
}

/** He lifts his head out of his tail, and opens his sleepy eyes. */
function uncurl(pose: Pose, progress: number): void {
  const smooth = ease(progress);
  const eyesOpen = progress >= 0.35;
  putEverythingDown(pose);
  Object.assign(pose, {
    curl: 1 - smooth,
    asleep: !eyesOpen,
    blink: eyesOpen ? Math.sin(progress * Math.PI) * 0.5 : 0,
    eyes: 0.7 + 0.2 * smooth,
    happy: 0.5 - 0.25 * smooth,
    ears: -0.2 * (1 - smooth),
  });
}

function stretchAndYawn(pose: Pose, progress: number, willThink: boolean): void {
  const stretch = ease(progress < 0.55 ? progress / 0.55 : (1 - progress) / 0.45);
  const yawn = progress < 0.28 ? ease(progress / 0.28) : progress < 0.68 ? 1 : ease((1 - progress) / 0.32);
  putEverythingDown(pose);
  Object.assign(pose, {
    curl: 0,
    asleep: false,
    blink: 0,
    headDown: -0.8 * stretch,
    headHeight: 1 + 0.07 * stretch,
    headWidth: 1 / (1 + 0.07 * stretch),
    yawn,
    happy: 0.88 * yawn + 0.1 * (1 - yawn), // his eyes narrow
    eyes: 0.95 - 0.2 * yawn,
    ears: 0.3 * stretch,
    leftPaw: yawningPaw(progress, willThink),
  });
}

/** The paw goes to his mouth, stays there, and goes on to his chin or back down. */
function yawningPaw(progress: number, willThink: boolean): Point | null {
  if (progress < 0.2) return null;
  if (progress < 0.46) return betweenPoints(LEFT_PAW_RESTS, IN_FRONT_OF_MOUTH, ease((progress - 0.2) / 0.26));
  if (progress < 0.72) return IN_FRONT_OF_MOUTH;
  return betweenPoints(IN_FRONT_OF_MOUTH, willThink ? AT_CHIN : LEFT_PAW_RESTS, ease((progress - 0.72) / 0.28));
}

/** Nothing in his paws, and his head straight. */
function putEverythingDown(pose: Pose): void {
  Object.assign(pose, {
    headDown: 0, headTurn: 0, headWidth: 1, headHeight: 1, yawn: 0,
    pawAtChin: 0, leftPaw: null, rightPaw: null, mug: null, props: null,
  });
}
