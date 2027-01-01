// Speaks sentences with the demo's voice, and gives the sound back to its dictation: live and as a whole recording.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
const list = (name) => new TextDecoder('utf-8', { fatal: true }).decode(readFileSync(`${process.env.FOLDER}/downloads/models/words/${name}`));
assert.match(list('de_DE.aff'), /^SET UTF-8/m);
assert.match(list('de_DE.dic'), /^Übung/m);
assert.match(list('hr_HR.dic'), /č/);
console.log('word lists: readable as UTF-8');
const base = `http://127.0.0.1:${process.argv[2] ?? 8600}`;
const post = async (path, body) => {
  const answer = await fetch(base + path, { method: 'POST', body });
  if (!answer.ok) throw new Error(`${path}: ${answer.status} ${await answer.text()}`);
  return answer;
};
let status;
for (let i = 0; i < 60 && !status; i++) {
  status = await fetch(`${base}/api/status`).then((a) => a.json()).catch(() => undefined);
  if (!status) await new Promise((r) => setTimeout(r, 500));
}
console.log('status', status);
assert.equal(status.dictation, 'ready');
assert.deepEqual(status.languages, ['auto', 'en', 'hr', 'de']);
assert.equal(status.voices.length, 1);

const page = await (await fetch(base)).text();
assert.match(page, /microphone/);
for (const [, file] of page.matchAll(/(?:src|href)="(\/?[\w./-]+\.(?:ts|css))"/g)) {
  assert.equal((await fetch(`${base}/${file.replace(/^\//, '')}`)).status, 200, file);
}

const words = (text) => text.toLowerCase().replace(/[^a-z ]/g, '').split(/\s+/).filter(Boolean);
const sentence = 'Good morning. This is a test of the spoken answers, and the weather is very nice today.';
let began = Date.now();
const wav = Buffer.from(await (await post('/api/speech', JSON.stringify({ text: sentence, voice: '', speed: 1 }))).arrayBuffer());
const rate = wav.readUInt32LE(24);
const sound = new Int16Array(wav.buffer.slice(wav.byteOffset + 44, wav.byteOffset + wav.length - (wav.length % 2)));
console.log(`spoken: ${(sound.length / rate).toFixed(1)} s of sound at ${rate} in ${Date.now() - began} ms`);

// To 16,000 samples a second, as the web page does it.
const to16k = new Int16Array(Math.floor((sound.length * 16000) / rate) + 16000);
for (let i = 0; i < to16k.length - 16000; i++) {
  const at = (i * rate) / 16000, left = Math.floor(at);
  to16k[i] = sound[left] * (1 - at + left) + (sound[left + 1] ?? 0) * (at - left);
}
const check = (how, heard, ms) => {
  const expected = words(sentence), got = new Set(words(heard.text));
  const found = expected.filter((word) => got.has(word)).length;
  console.log(`${how}: "${heard.text}" (${heard.language}; ${heard.heard}) ${found}/${expected.length} words, ${ms} ms`);
  assert.equal(heard.language, 'en');
  assert.match(heard.heard, /words en [01]\./); // the word list was used
  assert.ok(found >= expected.length - 2, how);
};
const header = Buffer.from(wav.subarray(0, 44));
header.writeUInt32LE(16000, 24); header.writeUInt32LE(32000, 28);
header.writeUInt32LE(36 + to16k.byteLength, 4); header.writeUInt32LE(to16k.byteLength, 40);
began = Date.now();
check('recording', await (await post('/api/recording?language=auto&names=', Buffer.concat([header, Buffer.from(to16k.buffer)]))).json(), Date.now() - began);

began = Date.now();
const { id } = await (await post('/api/dictation', JSON.stringify({ language: 'auto', names: 'Ray Čedo' }))).json();
console.log(`dictation ready after ${Date.now() - began} ms`);
const pcm = Buffer.from(to16k.buffer);
let slowest = 0;
for (let at = 0; at < pcm.length; at += 9600) {
  began = Date.now();
  await post(`/api/dictation/${id}`, pcm.subarray(at, at + 9600));
  slowest = Math.max(slowest, Date.now() - began);
}
began = Date.now();
const last = await (await post(`/api/dictation/${id}?finished=yes`, Buffer.alloc(0))).json();
check('live', last, Date.now() - began);
console.log(`slowest piece of live text: ${slowest} ms`);

// Nonsense makes the recognizer look into its word lists. Each of the three has to be used at least once.
const seen = new Set();
for (const speed of [1, 0.8, 1.2, 0.9, 1.1, 0.7, 1.3, 1.4, 0.6]) {
  if (seen.size === 3) break;
  for (const text of ['Blorf snee wugdax florpy zibble, quandle mip grozzle fendlewurt, brivven tosk plumfree snarp.', 'Zvrk prtlj grmlj skvrc, brnj tvrz smrk frkn, vrt krmp svrlj drndalo.', 'Xyloph brzt kwongle fnurd, splat zorbit gleep norb, wumpf traxil bogglewort zneed.']) {
    const spoken = Buffer.from(await (await post('/api/speech', JSON.stringify({ text, voice: '', speed }))).arrayBuffer());
    const other = new Int16Array(spoken.buffer.slice(spoken.byteOffset + 44, spoken.byteOffset + spoken.length - (spoken.length % 2)));
    const at16k = new Int16Array(Math.floor((other.length * 16000) / rate)); for (let i = 0; i < at16k.length; i++) at16k[i] = other[Math.floor((i * rate) / 16000)];
    header.writeUInt32LE(36 + at16k.byteLength, 4); header.writeUInt32LE(at16k.byteLength, 40);
    const { heard } = await (await post('/api/recording?language=auto&names=', Buffer.concat([header, Buffer.from(at16k.buffer)]))).json();
    for (const [, name] of heard.replace(/^.*words/, '').matchAll(/(en|hr|de) \d/g)) seen.add(name);
  }
}
console.log('word lists used:', [...seen].join(', '));
assert.equal(seen.size, 3);
