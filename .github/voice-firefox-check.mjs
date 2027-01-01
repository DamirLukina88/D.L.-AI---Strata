// The dictation in a real Firefox with its built-in imitation of a microphone, which hums one tone. The recognizer is played by this
// script: it collects the sound that the page sends, so that we can see whether it is complete and has the right speed.
import { pathToFileURL } from 'node:url'; import { join } from 'node:path'; import assert from 'node:assert/strict';
// the folder of the demo, the browser, and what we expect: "sound", or "no speaker" when the computer has none
const name = process.argv[3] ?? 'firefox'; const expected = process.argv[4] ?? 'sound'; const browserType = (await import('playwright'))[name];
const load = (file) => import(pathToFileURL(join(process.argv[2], file)));
const { createVoiceServer } = await load('server/main.ts'); const { readSettings } = await load('server/settings.ts');
const server = createVoiceServer(readSettings({})); await new Promise((ready) => server.listen(0, '127.0.0.1', ready));
const browser = await browserType.launch(name === 'firefox' ? { firefoxUserPrefs: { 'media.navigator.streams.fake': true, 'media.navigator.permission.disabled': true } } : { args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'] });
const page = await browser.newPage(); const errors = []; page.on('pageerror', (error) => errors.push(error.message)); page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
const json = (body) => (route) => route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) }); const sound = [];
await page.route('**/api/status', json({ dictation: 'ready', languages: ['en'], voices: [], voice: '', strata: 'not found' }));
await page.route('**/api/dictation', json({ id: 'x' }));
await page.route('**/api/dictation/x*', (route) => { sound.push(route.request().postDataBuffer() ?? Buffer.alloc(0)); return json({ language: 'en', text: 'it works', heard: '' })(route); });
await page.addInitScript(() => {
  const began = performance.now(); window.steps = []; window.contexts = []; window.rates = []; const note = (text) => window.steps.push(`${Math.round(performance.now() - began)} ${text}`);
  const Real = window.AudioContext; window.AudioContext = class extends Real { constructor(options) { super(options); window.contexts.push(this); note(`context ${window.contexts.length} at ${this.sampleRate}, ${this.state}`); const n = window.contexts.length; this.addEventListener('statechange', () => note(`context ${n} is ${this.state}`)); const resume = this.resume.bind(this); this.resume = () => { note(`context ${n} resume`); const done = resume(); done.then(() => note(`context ${n} resumed`), (e) => note(`context ${n} resume failed ${e}`)); return done; }; }
    createMediaStreamSource(stream) { window.rates.push(this.sampleRate); try { const made = super.createMediaStreamSource(stream); note(`source at ${this.sampleRate}`); return made; } catch (e) { note(`source at ${this.sampleRate} refused: ${e.name} ${e.message}`); throw e; } } };
  const add = AudioWorklet.prototype.addModule; AudioWorklet.prototype.addModule = function (url) { const done = add.call(this, url); done.then(() => note('worklet ready'), (e) => note(`worklet failed ${e}`)); return done; };
  const get = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices); navigator.mediaDevices.getUserMedia = async (wish) => { note('microphone asked'); try { const stream = await get(wish); note(`microphone open ${JSON.stringify(stream.getAudioTracks()[0].getSettings())}`); return stream; } catch (e) { note(`microphone failed ${e.name} ${e.message}`); throw e; } };
  localStorage.setItem('voice-assistant-settings', JSON.stringify({ stopOnSilence: false, sendAutomatically: false, language: 'en' }));
});
await page.goto(`http://127.0.0.1:${server.address().port}`); await page.waitForTimeout(1500);
await page.click('#microphone'); await page.waitForFunction(() => document.querySelector('#status').textContent === 'Listening…', null, { timeout: 11000 }).catch(() => console.log('It does not listen.'));
await page.waitForTimeout(500); console.log((await page.evaluate(() => window.steps)).join('\n'), '\nnow:', await page.evaluate(() => window.contexts.map((c) => `${c.sampleRate} ${c.state}`)), 'status', await page.textContent('#status'), errors);
if (expected === 'no speaker') {
  const state = await page.getAttribute('#microphone', 'data-state'); const status = await page.textContent('#status');
  console.log(`${name} ${browser.version()} without a loudspeaker: state ${state}, status "${status}", errors ${JSON.stringify(errors)}`);
  assert.equal(state, 'finished', 'it waits for ever'); assert.match(status, /loudspeaker/); assert.deepEqual(errors, []);
  await browser.close(); process.exit(0);
}
await page.waitForTimeout(5000); await page.click('#microphone'); await page.waitForTimeout(1500);
const all = Buffer.concat(sound); const samples = new Int16Array(all.buffer.slice(all.byteOffset, all.byteOffset + all.length)); const seconds = samples.length / 16000;
let crossings = 0, loudest = 0; for (let n = 1; n < samples.length; n++) { if (samples[n - 1] < 0 && samples[n] >= 0) crossings++; loudest = Math.max(loudest, Math.abs(samples[n])); }
console.log(`${name} ${browser.version()}: rates tried ${JSON.stringify(await page.evaluate(() => window.rates))}, ${seconds.toFixed(2)} s of sound, loudest ${loudest}, about ${Math.round(crossings / seconds)} Hz, text "${await page.inputValue('#question')}", status "${await page.textContent('#status')}", errors ${JSON.stringify(errors)}`);
assert.ok(seconds > 4.3 && seconds < 6.5, 'the sound has the wrong length'); assert.ok(loudest > 300, 'there is only silence'); assert.equal(await page.inputValue('#question'), 'it works'); assert.deepEqual(errors, []);
await browser.close(); process.exit(0);
