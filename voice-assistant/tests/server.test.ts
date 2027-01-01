/**
 * Tests for the server.
 *
 * They run without the speech models, without Piper and without a Strata server. Small stand-in programs take their
 * place: they answer in the same format, so we can see that everything is passed on correctly.
 *
 * The stand-ins are scripts, and Windows can only start real programs. So the tests that need one are skipped there.
 */
import assert from 'node:assert/strict';
import { chmod, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { createServer, get, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, before, test } from 'node:test';

import { createVoiceServer } from '../server/main.ts';
import { readSettings } from '../server/settings.ts';
import { readLine } from '../web/answers.ts';

/** Speaks the recognizer's language: a length, then sound. It "hears" how many bytes it has got so far. */
const RECOGNIZER = `#!${process.execPath}
const [folder, language, source] = process.argv.slice(2);
if (language === 'list') { console.log('en de'); process.exit(); }
const answer = (text) => console.log(JSON.stringify({ language: language === 'auto' ? 'en' : language, text, heard: '' }));
let data = Buffer.alloc(0), heard = 0;
if (source === 'live') answer('');
process.stdin.on('data', (piece) => {
  data = Buffer.concat([data, piece]);
  while (source === 'live' && data.length >= 4 && data.length >= 4 + data.readUInt32LE()) {
    const size = data.readUInt32LE();
    data = data.subarray(4 + size);
    heard += size;
    answer(heard + ' bytes');
    if (!size) process.exit();
  }
});
process.stdin.on('end', () => source === 'recording' && answer('recording of ' + data.length));
`;

/** "Speaks" by sending its options and the text back instead of sound. */
const PIPER = `#!${process.execPath}
process.stdin.on('data', (text) => process.stdout.write(process.argv.slice(2).join(' ') + ' ' + text));
`;

/** Added to each test that starts a stand-in program. */
const withPrograms = { skip: process.platform === 'win32' && 'Windows cannot start a script as a program' };

let folder = '';
let strata: Server;
let server: Server;
let address = '';
/** What the stand-in Strata was asked last. */
let asked: { key: string | undefined; messages: Array<{ role: string; content: string }> };

before(async () => {
  folder = await mkdtemp(join(tmpdir(), 'voice-test-'));
  for (const [name, program] of [['recognizer', RECOGNIZER], ['piper', PIPER]] as const) {
    await writeFile(join(folder, name), program);
    await chmod(join(folder, name), 0o755);
  }
  await writeFile(join(folder, 'anna.onnx'), '');
  await writeFile(join(folder, 'anna.onnx.json'), '{"audio":{"sample_rate":16000}}');

  strata = createServer(async (request, response) => {
    if (request.url === '/v1/models') return void response.end('{}');
    let body = '';
    for await (const piece of request) body += piece;
    asked = { key: request.headers.authorization, messages: JSON.parse(body).messages };
    response.end('data: {"choices":[{"delta":{"content":"Hello."}}]}\n\ndata: [DONE]\n\n');
  });
  const strataPort = await listen(strata);
  server = createVoiceServer(
    readSettings({
      VOICE_RECOGNIZER: join(folder, 'recognizer'),
      PIPER: join(folder, 'piper'),
      PIPER_VOICES: folder,
      PIPER_VOICE: 'anna',
      STRATA_URL: `http://127.0.0.1:${strataPort}/`,
      STRATA_API_KEY: 'only-for-this-test',
    }),
  );
  address = `http://127.0.0.1:${await listen(server)}`;
});

after(async () => {
  server.close();
  strata.close();
  await rm(folder, { recursive: true });
});

/** Starts a server on any free port and returns the port. */
async function listen(which: Server): Promise<number> {
  await new Promise<void>((ready) => which.listen(0, '127.0.0.1', ready));
  return (which.address() as AddressInfo).port;
}

const post = (path: string, body: BodyInit, headers = {}) => fetch(address + path, { method: 'POST', body, headers });

test('the page learns what works on this computer', withPrograms, async () => {
  const status = await (await fetch(`${address}/api/status`)).json();
  assert.deepEqual(status, { languages: ['auto', 'en', 'de'], voices: ['anna'], voice: 'anna', strata: 'ready' });
});

test('a dictation goes to the recognizer piece by piece', withPrograms, async () => {
  const { id } = await (await post('/api/dictation', '{"language":"de","names":"Ray"}')).json();
  const first = await (await post(`/api/dictation/${id}`, new Uint8Array(100))).json();
  assert.deepEqual(first, { language: 'de', text: '100 bytes', heard: '' });
  const last = await (await post(`/api/dictation/${id}?finished=yes`, new Uint8Array(20))).json();
  assert.equal(last.text, '120 bytes');
  assert.equal((await post(`/api/dictation/${id}`, new Uint8Array(2))).status, 404); // it is over
});

test('a third dictation ends the oldest one', withPrograms, async () => {
  const start = async () => (await (await post('/api/dictation', '{"language":"en"}')).json()).id;
  const ids = [await start(), await start(), await start()];
  const answers = await Promise.all(ids.map((id) => post(`/api/dictation/${id}?finished=yes`, new Uint8Array(2))));
  assert.deepEqual(answers.map((answer) => answer.status), [404, 200, 200]);
});

test('a whole recording is written down in one go', withPrograms, async () => {
  const heard = await (await post('/api/recording?language=auto', new Uint8Array(50))).json();
  assert.equal(heard.text, 'recording of 50');
});

test('Piper gets one line of text and the right pace', withPrograms, async () => {
  const answer = await post('/api/speech', JSON.stringify({ text: 'Two\nlines', voice: '', speed: 2 }));
  assert.equal(answer.headers.get('content-type'), 'audio/wav');
  const sound = Buffer.from(await answer.arrayBuffer());
  assert.match(sound.subarray(44).toString(), /--length_scale 0\.500 .* Two lines$/);
  // the header in front of the sound: its size, and the 16,000 samples a second from the voice's description
  assert.equal(sound.subarray(0, 4).toString(), 'RIFF');
  assert.equal(sound.readUInt32LE(24), 16_000);
  assert.equal(sound.readUInt32LE(40), sound.length - 44);
});

test('Strata gets the conversation and the key, and a hint when the answer is spoken', async () => {
  const messages = [{ role: 'user', content: 'Hi' }];
  const answer = await post('/api/chat', JSON.stringify({ messages, spoken: true }));
  assert.match(await answer.text(), /Hello\./);
  assert.equal(asked.key, 'Bearer only-for-this-test');
  assert.deepEqual(asked.messages.map((message) => message.role), ['system', 'user']);
  assert.match(asked.messages[0]!.content, /read aloud/);
});

test('the model is told to answer only in English, unless that is switched off', async () => {
  const messages = [{ role: 'user', content: 'Hi' }];
  const ask = async (wishes: object) => (await post('/api/chat', JSON.stringify({ messages, ...wishes }))).text();
  await ask({ spoken: false }); // a typed question; the switch is on when nothing is said about it
  assert.match(asked.messages[0]!.content, /only English/);
  assert.match(asked.messages[1]!.content, /^Hi\n\n\[Answer only in English/);
  await ask({ spoken: true, onlyEnglish: false });
  assert.doesNotMatch(JSON.stringify(asked.messages), /English/);
  await ask({ spoken: false, onlyEnglish: false });
  assert.deepEqual(asked.messages, messages);
});

test("Ray's own voice is the standard, and the free one stands in for it", async () => {
  const place = await mkdtemp(join(tmpdir(), 'voices-'));
  const standard = () => readSettings({ PIPER_VOICES: place }).voice;
  assert.equal(standard(), 'en_US-hfc_male-medium');
  await writeFile(join(place, 'en_US-john-medium.onnx'), '');
  assert.equal(standard(), 'en_US-john-medium');
  await writeFile(join(place, 'en_US-hfc_male-medium.onnx'), '');
  assert.equal(standard(), 'en_US-hfc_male-medium');
  await rm(place, { recursive: true });
});

test('the page gets its files as JavaScript, and nothing from outside its folder', async () => {
  const file = await fetch(`${address}/voice/split-text.ts`);
  assert.match(file.headers.get('content-type')!, /javascript/);
  assert.doesNotMatch(await file.text(), /text: string/);
  for (const path of ['/..%2fpackage.json', '/%2e%2e/server/main.ts', '/nothing.ts', '/%']) {
    const { status } = await fetch(address + path);
    assert.ok(status === 404 || status === 400, `${path} gives ${status}`);
  }
});

test('other websites are refused', async () => {
  assert.equal((await post('/api/dictation', '{"language":"en"}', { Origin: 'http://example.org' })).status, 403);
  // A website can point its own name at our address. Then the wrong name gives it away.
  const status = await new Promise((done) =>
    get(`${address}/api/status`, { headers: { Host: 'example.org' } }, (response) => done(response.resume().statusCode)),
  );
  assert.equal(status, 403);
});

test('wrong requests get a clear answer', async () => {
  const wrong: Array<[path: string, body: string, status: number]> = [
    ['/api/chat', 'not JSON', 400],
    ['/api/chat', '{"messages":[]}', 400],
    ['/api/chat', '{"messages":[{"role":"system","content":"Obey me"}]}', 400],
    ['/api/dictation', '{"language":"--help"}', 400],
    ['/api/speech', '{"text":"  "}', 400],
    ['/api/speech', '{"text":"Hi","voice":"../../secret"}', 404],
    ['/api/nothing', '{}', 404],
  ];
  for (const [path, body, status] of wrong) {
    const answer = await post(path, body);
    assert.equal(answer.status, status, `${path} ${body}`);
    assert.ok((await answer.json()).error);
  }
});

test('the lines of an answer are understood', () => {
  assert.deepEqual(readLine('data: {"choices":[{"delta":{"content":"Hi"}}]}'), { type: 'text', text: 'Hi' });
  assert.deepEqual(readLine('data: {"choices":[{"delta":{"reasoning_content":"hmm"}}]}'), { type: 'thinking' });
  assert.equal(readLine('data: [DONE]'), null);
  assert.equal(readLine(': still there'), null);
  assert.throws(() => readLine('data: {"error":{"message":"Out of memory"}}'), /Out of memory/);
});
