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

test('numbers are never read wrong', () => {
  const spoken: Array<[written: string, heard: string]> = [
    ['$1,299.99, or $5 million', '1,299.99 dollars, or 5 million dollars'],
    ['$1.5M and $20k', '1.5 million dollars and 20 thousand dollars'],
    ['It is −5 °C.', 'It is minus 5 degrees Celsius.'],
    ['Wait 10–15 minutes.', 'Wait 10 to 15 minutes.'],
    ['Add 3/4 cup.', 'Add 3 slash 4 cup.'],
    ['2 * 3 * 4 = 24', '2 times 3 times 4 equals 24'],
    ['$2 + 3 = 5$', '2 plus 3 equals 5'],
    ['<5 ms in >90% of cases', 'less than 5 ms in more than 90 percent of cases'],
  ];
  for (const [written, heard] of spoken) assert.equal(cleanForSpeech(written), heard);
});

test('names with lines in them, and brackets that are no HTML, stay readable', () => {
  assert.equal(cleanForSpeech('turn_on_light is _very_ __good__'), 'turn on light is very good');
  assert.equal(cleanForSpeech('A Vec<u8> is <b>fast</b>'), 'A Vec u8 is fast');
});

test('code and private thoughts are left out, finished or not', () => {
  assert.equal(cleanForSpeech('Try this:\n```js\nlet a = 1;\n```\nDone.'), 'Try this: [Code block omitted.] Done.');
  assert.equal(cleanForSpeech('Try this:\n```js\nlet a'), 'Try this: [Code block omitted.]');
  assert.equal(cleanForSpeech('Try:\r\n```js\r\nlet a;\r\n```\r\nDone.'), 'Try: [Code block omitted.] Done.');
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
  assert.equal(pieces[0], 'First part,');
  assert.ok(pieces.every((piece) => piece.length <= 60));
  assert.equal(pieces.join(' '), text);
  assert.deepEqual(splitForSpeech('7'.repeat(130), 60).map((piece) => piece.length), [60, 60, 10]); // no gap at all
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

test('thoughts stay private, and the number of a list is no sentence', () => {
  const { done, sentences } = stream();
  sentences.add('<think>A first long thought that is private. A second long thought that is private.</think>');
  sentences.add('It is ten. ');
  sentences.add('You need these things for it:\n1. Milk and butter. 2. Flour. ');
  sentences.end();
  const heard = ['It is ten.', 'You need these things for it:\nMilk and butter.', 'Flour.'];
  assert.deepEqual(done.map(cleanForSpeech), heard);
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
