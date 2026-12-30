/** Tests for the parts of the dictation that need no microphone: silence, tap or hold, and the sound format. */
import assert from 'node:assert/strict';
import { mock, test } from 'node:test';

import { TapOrHold } from '../web/dictation/push-to-talk.ts';
import { SilenceDetector } from '../web/dictation/silence.ts';
import { to16Bit, toWav } from '../web/dictation/sound.ts';

test('silence only ends a dictation after somebody has spoken', () => {
  const detector = new SilenceDetector();
  assert.equal(detector.measure(1, 0), null);
  assert.equal(detector.measure(1, 60_000), null); // a minute of nothing: still waiting for the first word
  assert.equal(detector.measure(30, 60_150), 'speech');
  assert.equal(detector.measure(2, 60_300), 'pause');
  assert.equal(detector.measure(2, 63_400), null); // 3.1 seconds: a pause for thought
  assert.equal(detector.measure(2, 63_600), 'end');
});

test('speaking again after a pause starts the waiting anew', () => {
  const detector = new SilenceDetector();
  detector.measure(30, 0);
  detector.measure(2, 100);
  assert.equal(detector.measure(30, 3000), 'speech');
  assert.equal(detector.measure(2, 3100), 'pause');
  assert.equal(detector.measure(2, 6000), null);
});

test('a tap switches, holding talks for as long as it is held', () => {
  mock.timers.enable({ apis: ['setTimeout'] });
  const done: string[] = [];
  const press = new TapOrHold({
    start: () => done.push('start'),
    stop: () => done.push('stop'),
    toggle: () => done.push('toggle'),
  });
  press.press();
  mock.timers.tick(200);
  press.release();
  assert.deepEqual(done.splice(0), ['toggle']);

  press.press();
  press.press(); // a held key repeats
  mock.timers.tick(500);
  press.release();
  assert.deepEqual(done.splice(0), ['start', 'stop']);

  press.press();
  mock.timers.tick(500);
  press.giveUp(); // the window lost the focus while the key was down
  press.release();
  assert.deepEqual(done, ['start', 'stop']);
  mock.timers.reset();
});

test('sound becomes a WAV file, and too loud sound is limited', async () => {
  const sound = to16Bit([new Float32Array([0, 0.5]), new Float32Array([2, -2])]);
  assert.deepEqual([...new Int16Array(sound)], [0, 16383, 32767, -32767]);
  const file = Buffer.from(await toWav(sound).arrayBuffer());
  assert.equal(file.length, 44 + 8);
  assert.equal(file.toString('latin1', 0, 4) + file.toString('latin1', 8, 12), 'RIFFWAVE');
  assert.equal(file.readUInt32LE(24), 16_000);
  assert.equal(file.readUInt32LE(40), 8);
});
