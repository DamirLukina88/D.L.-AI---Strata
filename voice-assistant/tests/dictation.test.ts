/** Tests for the parts of the dictation that need no microphone: silence, tap or hold, and the sound format. */
import assert from 'node:assert/strict';
import { mock, test } from 'node:test';

import { namesIn } from '../web/dictation/conversation-names.ts';
import { TapOrHold } from '../web/dictation/push-to-talk.ts';
import { SilenceDetector } from '../web/dictation/silence.ts';
import { RateConverter, to16Bit, toWav } from '../web/dictation/sound.ts';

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

test('sound with other rates becomes 16,000 samples a second, and high tones do not come back as low ones', () => {
  const tone = (rate: number, pitch: number) =>
    Float32Array.from({ length: rate / 2 }, (_, n) => Math.sin((2 * Math.PI * pitch * n) / rate));
  for (const rate of [48_000, 44_100]) {
    const convert = (pitch: number) => {
      const converter = new RateConverter(rate);
      const sound = tone(rate, pitch);
      const pieces: number[] = [];
      for (let at = 0; at < sound.length; at += 128) pieces.push(...converter.convert(sound.subarray(at, at + 128)));
      return pieces;
    };
    const speech = convert(1000);
    assert.ok(Math.abs(speech.length - 8000) < 30); // half a second, without the last moment
    const wanted = tone(16_000, 1000);
    const worst = Math.max(...speech.slice(100).map((value, n) => Math.abs(value - wanted[n + 100]!)));
    assert.ok(worst < 0.001, `1,000 Hz stays as it is, but it is off by ${worst}`);
    const ghost = Math.max(...convert(12_000).slice(100).map(Math.abs)); // would otherwise come back as 4,000 Hz
    assert.ok(ghost < 0.001, `12,000 Hz should disappear, but it is still at ${ghost}`);
  }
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

test('words that may be names are found in the newest messages', () => {
  assert.equal(namesIn(['The film is on Jellyfin, or ask Mikrotik. Then we go to Graz.']), 'Jellyfin Mikrotik Graz');
  assert.equal(namesIn(['Turn it off. Please open SolidCraft and my_Folder2 or the PC.']), 'SolidCraft');
  assert.equal(namesIn(['we use Hyprland', 'is Hyprland or Jellyfin on']), 'Hyprland Jellyfin'); // each one once
  assert.equal(namesIn(['in Tuchlauben', ...Array(12).fill('nothing')]), ''); // too long ago
});
