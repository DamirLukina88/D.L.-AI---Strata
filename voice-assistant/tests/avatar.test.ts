/** Tests for Ray: his moods, what he works on, and that he draws every pose without holes or mistakes. */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { rayColour } from '../web/avatar/draw-body.ts';
import { timeMoods } from '../web/avatar/follow-voice.ts';
import { COLUMNS, ROWS } from '../web/avatar/grid.ts';
import { moodOf } from '../web/avatar/moods.ts';
import { Motion } from '../web/avatar/motion.ts';
import { calmPose } from '../web/avatar/pose.ts';
import { kindOf } from '../web/avatar/work/choose.ts';
import { cube } from '../web/avatar/work/cube.ts';

// The avatar asks the browser whether the user wants less motion. A test has no browser, so we answer for it.
let lessMotion = false;
globalThis.matchMedia = () => ({ matches: lessMotion }) as MediaQueryList;

// Much of what Ray does happens by chance. With this "random" number he never takes a cocoa break on his own.
Math.random = () => 0.99;

/** Lets Ray think for some seconds, 60 steps each, and calls `look` after every step. */
function run(motion: Motion, from: number, seconds: number, look: () => void): number {
  let now = from;
  for (; now < from + seconds * 1000; now += 1000 / 60) {
    motion.step(now);
    look();
  }
  return now;
}

/** A Ray who has just begun to think. */
function thinkingRay(): Motion {
  const motion = new Motion(() => {});
  motion.appear(1000, true);
  motion.think(1000);
  return motion;
}

test('a sentence gets the mood that a person would expect', () => {
  assert.equal(moodOf('The build passed.'), 'happy');
  assert.equal(moodOf('Great, but the test failed.'), 'concerned'); // bad news comes first
  assert.equal(moodOf('Should I try again?'), 'curious');
  assert.equal(moodOf('It is ten.'), 'neutral');
});

test('longer sentences keep their mood for longer', () => {
  const [first, second] = timeMoods('Hi! This sentence is a good deal longer than the first one was.');
  assert.ok(first!.endsAt < 0.3);
  assert.equal(second!.endsAt, 1);
});

test('the kind of work is guessed from the task and its tools', () => {
  assert.equal(kindOf('How is my 3D print doing?'), 'print');
  assert.equal(kindOf('solve for x'), 'maths');
  assert.equal(kindOf('edit_file {"path":"main.py"}', 'edit_file'), 'code');
  assert.equal(kindOf('Tell me a story'), null);
});

test('Ray is drawn in one piece', () => {
  const pose = calmPose();
  let dots = 0;
  for (let y = 0; y < ROWS; y++) for (let x = 0; x < COLUMNS; x++) if (rayColour(x + 0.5, y + 0.5, pose)) dots += 1;
  assert.ok(dots > 700 && dots < 1100, `${dots} dots`);
  assert.equal(rayColour(0.5, 0.5, pose), null); // the corner stays empty
});

test('in every pose, each dot is empty or has a proper colour', () => {
  const look = (motion: Motion) => {
    for (let y = 0; y < ROWS; y++) {
      for (let x = 0; x < COLUMNS; x++) {
        const colour = rayColour(x + 0.5, y + 0.5, motion.pose);
        assert.ok(colour === null || /^#[0-9a-f]{6}$/.test(colour), `${colour} at ${x}, ${y}`);
      }
    }
  };
  const begin: Array<(motion: Motion) => void> = [
    (motion) => motion.fallAsleep(1000, false),
    (motion) => motion.wakeUp(1000),
    (motion) => motion.sayGoodbye(1000),
    ...(['classic', 'savour', 'hot', 'thinking'] as const).map(
      (style) => (motion: Motion) => motion.cocoa.start(1000, style),
    ),
    ...(['blueprint', 'measure', 'cube', 'maths', 'lamp', 'mixer'] as const).map(
      (name) => (motion: Motion) => motion.work.start(name, 1000),
    ),
  ];
  for (const action of begin) {
    const motion = thinkingRay();
    action(motion);
    let steps = 0;
    run(motion, 1000, 18, () => steps++ % 20 === 0 && look(motion)); // three times a second is enough to see every step
  }
});

test('the cube keeps its colours between two turns, and is solved after the last one', () => {
  const blueDots = (progress: number) => {
    const { behind } = cube.frame({ step: 'solve', progress, smooth: progress }, 0);
    return [...behind.values()].filter((colour) => colour === '#38bdf8').length;
  };
  assert.equal(blueDots(0.999), 9 * 4); // nine fields of four dots
  let most = 0;
  for (let progress = 0.6; progress < 1; progress += 0.01) { // only blue rows are added from here on
    most = Math.max(most, blueDots(progress));
    assert.ok(blueDots(progress) >= most - 8, `it jumps back at ${progress}`);
  }
});

test('a cocoa break that was started by a click is not over before it has begun', () => {
  const motion = thinkingRay();
  motion.cocoa.start(1005, 'classic'); // the click came 5 ms after the browser had begun with this picture
  motion.step(1000);
  assert.ok(motion.cocoa.running);
});

test('every activity runs to its end, and he goes back to thinking', () => {
  for (const name of ['blueprint', 'measure', 'cube', 'maths', 'lamp', 'mixer'] as const) {
    const motion = thinkingRay();
    motion.work.start(name, 1000);
    let shown = 0;
    run(motion, 1000, 40, () => (shown += motion.work.frame ? 1 : 0));
    assert.ok(shown > 5 * 60, `${name} is shown for more than five seconds`);
    assert.equal(motion.work.running, false, `${name} ends`);
    assert.equal(motion.pose.rightPaw, null);
  }
});

test('the four cocoa breaks end with an empty paw', () => {
  for (const style of ['classic', 'savour', 'hot', 'thinking'] as const) {
    const motion = thinkingRay();
    motion.cocoa.start(1000, style);
    let mugSeen = false;
    run(motion, 1000, 25, () => (mugSeen ||= motion.pose.mug !== null));
    assert.ok(mugSeen);
    assert.equal(motion.pose.mug, null, style);
  }
});

test('he works on a long task, but not when the user wants less motion', () => {
  for (const less of [false, true]) {
    lessMotion = less;
    const motion = thinkingRay();
    motion.work.taskStarts('Please fix the bug in main.py', 1000);
    motion.work.toolRuns('edit_file', { path: 'main.py' });
    let worked = false;
    run(motion, 1000, 35, () => (worked ||= motion.work.running));
    assert.equal(worked, !less);
  }
  lessMotion = false;
});

test('he falls asleep and wakes up again', () => {
  let awake = false;
  const motion = new Motion(() => (awake = true));
  motion.appear(1000, false);
  motion.fallAsleep(1000, false);
  const now = run(motion, 1000, 3, () => {});
  assert.equal(motion.pose.asleep, true);
  assert.equal(motion.pose.curl, 1);
  motion.wakeUp(now);
  motion.willThink = false;
  run(motion, now, 2.5, () => assert.equal(awake, false));
  run(motion, now + 2500, 0.3, () => {});
  assert.equal(awake, true);
  assert.equal(motion.pose.curl, 0);
});
