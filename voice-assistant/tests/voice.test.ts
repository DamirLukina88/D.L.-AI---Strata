/** Tests for the voice: cleaning text, cutting it into pieces, and choosing what to say while an answer is written. */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { cleanForSpeech } from '../web/voice/clean-text.ts';
import { SentenceStream } from '../web/voice/sentence-stream.ts';
import { splitForSpeech } from '../web/voice/split-text.ts';

test('decoration is not read aloud', () => {
  assert.equal(cleanForSpeech('## Result\n**All** tests `pass` 🎉'), 'Result\nAll tests pass');
  assert.equal(cleanForSpeech('See [the guide](https://example.org/a) or https://example.org'), 'See the guide or link');
  assert.equal(cleanForSpeech('- one\n- two\n3. three'), 'one\ntwo\nthree');
});

test('symbols and units become words', () => {
  assert.equal(cleanForSpeech('It is 21 °C & 40% humid.'), 'It is 21 degrees Celsius and 40 percent humid.');
  assert.equal(cleanForSpeech('~5 parts cost $3.50'), 'about 5 parts cost 3.50 dollars');
});

test('code and private thoughts are left out, finished or not', () => {
  assert.equal(cleanForSpeech('Try this:\n```js\nlet a = 1;\n```\nDone.'), 'Try this: [Code block omitted.] Done.');
  assert.equal(cleanForSpeech('Try this:\n```js\nlet a'), 'Try this: [Code block omitted.]');
  assert.equal(cleanForSpeech('<think>hmm</think>Yes.'), 'Yes.');
  assert.equal(cleanForSpeech('<think>still thinking'), '');
});

test('a long text is cut at sentences, and nothing is lost', () => {
  const text = 'Version 3.5 is out, e.g. for Linux. '.repeat(20).trim();
  const pieces = splitForSpeech(text, 100);
  assert.ok(pieces.every((piece) => piece.length <= 100 && piece.endsWith('Linux.')));
  assert.equal(pieces.join(' '), text);
});

test('an endless sentence is cut at commas, then between words', () => {
  const text = `First part, ${'word '.repeat(40)}end`;
  const pieces = splitForSpeech(text, 60);
  assert.ok(pieces.every((piece) => piece.length <= 60));
  assert.equal(pieces.join(' '), text);
});

/** A sentence stream with a clock we can turn, and a list of what it did. */
function stream() {
  const done: string[] = [];
  let time = 0;
  const sentences = new SentenceStream({
    say: (sentence) => done.push(sentence),
    drop: (count) => done.push(`keep ${count}`),
    now: () => time,
  });
  return { done, sentences, wait: (ms: number) => { time += ms; sentences.tick(); } };
}

test('a sentence is spoken as soon as the next one begins', () => {
  const { done, sentences } = stream();
  sentences.add('The kitchen light is on now.');
  assert.deepEqual(done, []); // it could still go on: "now.5"
  sentences.add(' Anything');
  assert.deepEqual(done, ['The kitchen light is on now.']);
  sentences.add(' else?');
  sentences.end();
  assert.deepEqual(done, ['The kitchen light is on now.', 'Anything else?']);
});

test('short sentences are spoken together, abbreviations do not end one', () => {
  const { done, sentences } = stream();
  sentences.add('Sure! Done. Use a light colour, e.g. warm white at 3.5 W per bulb. And');
  assert.deepEqual(done, ['Sure! Done. Use a light colour, e.g. warm white at 3.5 W per bulb.']);
});

test('of a note before a tool, only the first sentence is spoken', () => {
  const { done, sentences } = stream();
  sentences.add('Let me check the printer first. Then I will look at the camera and its settings. ');
  sentences.tool();
  assert.deepEqual(done.at(-1), 'keep 1');
});

test('notes in quick succession stay silent, the answer does not', () => {
  const { done, sentences, wait } = stream();
  sentences.add('Let me check the printer first.');
  sentences.tool();
  done.length = 0;
  wait(2000);
  sentences.add('Now I look at the log file.');
  sentences.tool();
  assert.deepEqual(done, []);
  sentences.add('The printer is fine and has finished its last job. ');
  assert.deepEqual(done, []); // it might be a note again
  wait(15_000);
  assert.deepEqual(done, ['The printer is fine and has finished its last job.']);
});
