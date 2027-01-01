// Real German from a German voice: is it recognised, in which language, and are the word lists used?
import assert from 'node:assert/strict'; import os from 'node:os';
const base = `http://127.0.0.1:${process.argv[2] ?? 8600}`; const voice = process.argv[3] ?? 'de_DE-thorsten-high';
const post = async (path, body) => { const a = await fetch(base + path, { method: 'POST', body }); if (!a.ok) throw new Error(`${path}: ${a.status} ${await a.text()}`); return a; };
let status; for (let i = 0; i < 60 && !status; i++) { status = await fetch(`${base}/api/status`).then((a) => a.json()).catch(() => undefined); if (!status) await new Promise((r) => setTimeout(r, 500)); }
console.log(os.platform(), '|', os.cpus()[0].model, '|', os.cpus().length, 'threads |', JSON.stringify(status));
const words = (text) => text.toLowerCase().replace(/[^\p{L} ]/gu, ' ').split(/\s+/).filter(Boolean);
const sentences = ['Guten Morgen, heute ist das Wetter sehr schön.', 'Ich möchte wissen, ob der Drucker schon fertig ist.', 'Danach gehe ich in den Garten und trinke einen Kaffee.', 'Bitte mach das Licht in der Küche aus, und schließ die Tür.', 'Wie viel Uhr ist es, und wann fährt der nächste Zug nach Berlin?'];
const wav = (pcm) => { const h = Buffer.alloc(44); h.write('RIFF', 0); h.writeUInt32LE(36 + pcm.byteLength, 4); h.write('WAVEfmt ', 8); h.writeUInt32LE(16, 16); h.writeUInt16LE(1, 20); h.writeUInt16LE(1, 22); h.writeUInt32LE(16000, 24); h.writeUInt32LE(32000, 28); h.writeUInt16LE(2, 32); h.writeUInt16LE(16, 34); h.write('data', 36); h.writeUInt32LE(pcm.byteLength, 40); return Buffer.concat([h, Buffer.from(pcm.buffer)]); };
const score = { de: [0, 0], auto: [0, 0], live: [0, 0] }; let german = 0, checked = 0;
for (const text of sentences) {
  const sound = Buffer.from(await (await post('/api/speech', JSON.stringify({ text, voice, speed: 1 }))).arrayBuffer()); const rate = sound.readUInt32LE(24);
  const from = new Int16Array(sound.buffer.slice(sound.byteOffset + 44, sound.byteOffset + sound.length - (sound.length % 2))); const to = new Int16Array(Math.floor((from.length * 16000) / rate) + 8000);
  for (let i = 0; i < to.length - 8000; i++) { const at = (i * rate) / 16000, left = Math.floor(at); to[i] = from[left] * (1 - at + left) + (from[left + 1] ?? 0) * (at - left); }
  const heard = {}; for (const language of ['de', 'auto']) heard[language] = await (await post(`/api/recording?language=${language}&names=`, wav(to))).json();
  const { id } = await (await post('/api/dictation', JSON.stringify({ language: 'auto', names: '' }))).json(); const pcm = Buffer.from(to.buffer);
  for (let at = 0; at < pcm.length; at += 10240) await post(`/api/dictation/${id}`, pcm.subarray(at, at + 10240)); heard.live = await (await post(`/api/dictation/${id}?finished=yes`, Buffer.alloc(0))).json();
  for (const [how, { language, text: got }] of Object.entries(heard)) { const set = new Set(words(got)); score[how][0] += words(text).filter((w) => set.has(w)).length; score[how][1] += words(text).length; if (how !== 'de' && language === 'de') german++; }
  if (/de \d/.test(heard.auto.heard.replace(/^.*words/, ''))) checked++;
  console.log(`  "${text}"\n     de:   ${heard.de.text}\n     auto: ${heard.auto.text}   [${heard.auto.heard}]\n     live: ${heard.live.text}   [${heard.live.heard}]`);
}
console.log('words right:', Object.entries(score).map(([how, [a, b]]) => `${how} ${a}/${b}`).join(', '), `| recognised as German ${german}/${sentences.length * 2} | German word list used ${checked}/${sentences.length}`);
assert.ok(score.de[0] / score.de[1] > 0.8, 'German is not written down correctly'); assert.ok(german >= 9, 'German is not recognised as German'); assert.ok(checked >= 4, 'the German word list is not used');
