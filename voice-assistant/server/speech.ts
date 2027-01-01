/**
 * The voice on the server: turns a piece of text into sound with Piper (https://github.com/OHF-Voice/piper1-gpl).
 *
 * Piper is a separate program that the user installs. It runs on the processor and needs no internet. We start it once
 * for each piece of text: about a sentence, so that an answer can be heard while it is still being written.
 */
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { dirname, join, relative } from 'node:path';
import { buffer } from 'node:stream/consumers';

import { voicesIn, type Settings } from './settings.ts';
import { WebError } from './web-errors.ts';

/** The longest text in one request. The web page sends much shorter pieces. */
const LONGEST_TEXT = 4000;

/** Seconds of silence after each sentence at normal speed. */
const PAUSE_AFTER_SENTENCE = 0.25;

/** One piece may take this long before we give up on it. */
const PATIENCE_MS = 60_000;

/** How many Piper programs may run at once: one speaks the current sentence, one prepares the next. */
const MOST_AT_ONCE = 2;

let busy = 0;
const waiting: Array<() => void> = [];

/** The names of the voices that can be used. */
export function installedVoices(settings: Settings): string[] {
  return settings.piper ? voicesIn(settings.voices) : [];
}

/** What to say, and how. */
export interface Speech {
  text: string;
  /** The name of a voice, or empty for the standard one. */
  voice: string;
  /** 1 is the voice's own pace, and 2 is twice as fast. */
  speed: number;
}

/** Speaks a text and returns a WAV file. `gone` ends the work when nobody is waiting for it any more. */
export async function speak(settings: Settings, { text, voice, speed }: Speech, gone: AbortSignal): Promise<Buffer> {
  // Piper makes a pause after every line, so the things on a list do not run together. Empty lines would only be silence.
  const lines = text.split('\n').map((line) => line.replace(/\s+/g, ' ').trim()).filter(Boolean).join('\n');
  if (!lines) throw new WebError(400, 'There is no text to speak.');
  if (lines.length > LONGEST_TEXT) throw new WebError(413, 'The text is too long. Send it in smaller pieces.');
  if (!settings.piper) throw new WebError(503, 'Piper is not installed. See the README.');

  const name = voice || settings.voice;
  // The name becomes part of a path, so only names that we have found ourselves are allowed.
  if (!installedVoices(settings).includes(name)) throw new WebError(404, `The voice "${name}" is not installed.`);
  const file = join(settings.voices, `${name}.onnx`);

  const pace = Math.min(3, Math.max(0.3, speed || 1));
  const options = [
    '--quiet',
    ...voiceOptions(settings.piper, file),
    '--output_raw', // give the bare sound back to us instead of writing a file (see `wavFile`)
    '--length_scale', (1 / pace).toFixed(3),
    '--sentence_silence', (PAUSE_AFTER_SENTENCE / pace).toFixed(3),
  ];

  await takeTurn();
  try {
    if (gone.aborted) throw new WebError(408, 'Nobody is waiting for this any more.');
    const sound = await runPiper(settings.piper, options, lines, gone);
    return wavFile(sound, await samplesPerSecond(file));
  } finally {
    giveTurn();
  }
}

/**
 * Tells Piper which voice to use.
 *
 * On Windows, Piper cannot open files whose path has letters from another alphabet, such as a Chinese user name. So we
 * start it in its own folder (see `runPiper`) and describe the way from there, which has only plain letters.
 */
function voiceOptions(program: string, voiceFile: string): string[] {
  if (process.platform !== 'win32') return ['--model', voiceFile];
  const folder = dirname(program);
  // what Piper knows about pronunciation lies beside it, and it would look for that with the full path as well
  const pronunciation = existsSync(join(folder, 'espeak-ng-data')) ? ['--espeak_data', 'espeak-ng-data'] : [];
  return ['--model', relative(folder, voiceFile), ...pronunciation];
}

/** Runs Piper once and collects the bare sound. */
async function runPiper(program: string, options: string[], text: string, gone: AbortSignal): Promise<Buffer> {
  let problem = '';
  try {
    const piper = spawn(program, options, {
      cwd: process.platform === 'win32' ? dirname(program) : undefined,
      env: { ...process.env, STRATA_API_KEY: undefined }, // the key is none of its business
      signal: gone,
      timeout: PATIENCE_MS,
    });
    piper.stderr.setEncoding('utf8').on('data', (words) => (problem += words));
    piper.stdin.on('error', () => {}); // it stopped early: the check below reports that
    piper.stdin.end(text);

    // "close" comes when Piper has ended and all of its sound has arrived. Only then we know that nothing is missing.
    const [sound, [code]] = await Promise.all([buffer(piper.stdout), once(piper, 'close')]);
    if (code === 0 && sound.length > 0) return sound;
    problem ||= code === null ? 'it took too long' : `it ended with code ${code}, after ${sound.length} bytes of sound`;
  } catch (error) {
    problem = error instanceof Error ? error.message : String(error);
  }
  if (!gone.aborted) console.error(`piper: ${problem.trim()}`);
  // Piper's own words are in the window of the server. A usual reason: some voice files need another version of Piper.
  throw new WebError(500, 'Piper could not speak this text. If that happens with every text, choose another voice.');
}

/** How many samples make one second of this voice. Its description says so, and most voices use 22,050. */
async function samplesPerSecond(voiceFile: string): Promise<number> {
  const about = JSON.parse(await readFile(`${voiceFile}.json`, 'utf8'));
  return Number(about.audio?.sample_rate) || 22_050;
}

/**
 * Puts the header of a WAV file in front of the bare sound, so that the browser can play it.
 *
 * Piper could write the header itself, but not on Windows: there, its WAV output passes through a layer meant for text.
 * That puts an extra byte in front of every byte that looks like the end of a line, and the voice turns into noise. Its
 * bare output has no such problem. On Linux both give exactly the same sound, so we do it the same way everywhere.
 */
export function wavFile(sound: Buffer, samplesPerSecond: number): Buffer {
  const header = Buffer.alloc(44);
  header.write('RIFF', 0);
  header.writeUInt32LE(36 + sound.length, 4); // everything that follows this number
  header.write('WAVEfmt ', 8);
  header.writeUInt32LE(16, 16); // the length of the description that follows
  header.writeUInt16LE(1, 20); // plain samples, not compressed
  header.writeUInt16LE(1, 22); // one channel
  header.writeUInt32LE(samplesPerSecond, 24);
  header.writeUInt32LE(samplesPerSecond * 2, 28); // bytes for each second
  header.writeUInt16LE(2, 32); // bytes for each sample
  header.writeUInt16LE(16, 34); // bits for each sample
  header.write('data', 36);
  header.writeUInt32LE(sound.length, 40);
  return Buffer.concat([header, sound]);
}

/** Waits until one of the places is free. */
async function takeTurn(): Promise<void> {
  if (busy >= MOST_AT_ONCE) await new Promise<void>((ready) => waiting.push(ready));
  else busy += 1;
}

/** Hands the place to the next one waiting, or frees it. */
function giveTurn(): void {
  const next = waiting.shift();
  if (next) next();
  else busy -= 1;
}
