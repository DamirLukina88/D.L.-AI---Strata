// The dictation in a real Firefox with its built-in imitation of a microphone, which hums one tone. The recognizer is played by this
// script: it collects the sound that the page sends, so that we can see whether it is complete and has the right speed.
import { pathToFileURL } from 'node:url'; import { join } from 'node:path'; import assert from 'node:assert/strict';
const name = process.argv[3] ?? 'firefox'; const browserType = (await import('playwright'))[name];
const load = (file) => import(pathToFileURL(join(process.argv[2], file)));
const { createVoiceServer } = await load('server/main.ts'); const { readSettings } = await load('server/settings.ts');
const server = createVoiceServer(readSettings({})); await new Promise((ready) => server.listen(0, '127.0.0.1', ready));
const browser = await browserType.launch(name === 'firefox' ? { firefoxUserPrefs: { 'media.navigator.streams.fake': true, 'media.navigator.permission.disabled': true } } : { args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'] });
const page = await browser.newPage(); const errors = []; page.on('pageerror', (error) => errors.push(error.message)); page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
const json = (body) => (route) => route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) }); const sound = [];
await page.route('**/api/status', json({ dictation: 'ready', languages: ['en'], voices: [], voice: '', strata: 'not found' }));
await page.route('**/api/dictation', json({ id: 'x' }));
await page.route('**/api/dictation/x*', (route) => { sound.push(route.request().postDataBuffer() ?? Buffer.alloc(0)); return json({ language: 'en', text: 'it works', heard: '' })(route); });
await page.addInitScript(() => { window.rates = []; const create = AudioContext.prototype.createMediaStreamSource; AudioContext.prototype.createMediaStreamSource = function (stream) { window.rates.push(this.sampleRate); return create.call(this, stream); }; localStorage.setItem('voice-assistant-settings', JSON.stringify({ stopOnSilence: false, sendAutomatically: false, language: 'en' })); });
await page.goto(`http://127.0.0.1:${server.address().port}`); await page.waitForTimeout(1500);
await page.click('#microphone'); await page.waitForFunction(() => document.querySelector('#status').textContent === 'Listening…', null, { timeout: 15000 });
await page.waitForTimeout(5000); await page.click('#microphone'); await page.waitForTimeout(1500);
const all = Buffer.concat(sound); const samples = new Int16Array(all.buffer.slice(all.byteOffset, all.byteOffset + all.length)); const seconds = samples.length / 16000;
let crossings = 0, loudest = 0; for (let n = 1; n < samples.length; n++) { if (samples[n - 1] < 0 && samples[n] >= 0) crossings++; loudest = Math.max(loudest, Math.abs(samples[n])); }
console.log(`${name} ${browser.version()}: rates tried ${JSON.stringify(await page.evaluate(() => window.rates))}, ${seconds.toFixed(2)} s of sound, loudest ${loudest}, about ${Math.round(crossings / seconds)} Hz, text "${await page.inputValue('#question')}", status "${await page.textContent('#status')}", errors ${JSON.stringify(errors)}`);
assert.ok(seconds > 4.3 && seconds < 6.5, 'the sound has the wrong length'); assert.ok(loudest > 300, 'there is only silence'); assert.equal(await page.inputValue('#question'), 'it works'); assert.deepEqual(errors, []);
await browser.close(); process.exit(0);
