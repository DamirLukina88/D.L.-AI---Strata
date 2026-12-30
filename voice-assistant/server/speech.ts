/**
 * The voice on the server: turns a piece of text into sound with Piper (https://github.com/OHF-Voice/piper1-gpl).
 *
 * Piper is a separate program that the user installs. It runs on the processor and needs no internet. We start it once
 * for each piece of text: about a sentence, so that an answer can be heard while it is still being written.
 */
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { readdir } from 'node:fs/promises';
import { join } from 'node:path';

import type { Settings } from './settings.ts';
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

/** The names of the installed voices. Each one is two files: the voice itself and its description. */
export async function installedVoices(settings: Settings): Promise<string[]> {
  if (!settings.piper) return [];
  const files = await readdir(settings.voices).catch(() => [] as string[]);
  return files
    .filter((file) => file.endsWith('.onnx') && files.includes(`${file}.json`))
    .map((file) => file.slice(0, -'.onnx'.length))
    .sort();
}

/** Speaks a text and returns a WAV file. A `speed` of 1 is the voice's own pace, and 2 is twice as fast. */
export async function speak(settings: Settings, text: string, voice: string, speed: number): Promise<Buffer> {
  // Piper makes a new sound file for every line, and a player would stop after the first: so it gets only one line.
  const line = text.replace(/\s+/g, ' ').trim();
  if (!line) throw new WebError(400, 'There is no text to speak.');
  if (line.length > LONGEST_TEXT) throw new WebError(413, 'The text is too long. Send it in smaller pieces.');
  if (!settings.piper) throw new WebError(503, 'Piper is not installed. See the README.');

  const name = voice || settings.voice;
  const file = join(settings.voices, `${name}.onnx`);
  // The name becomes part of a path, so nothing but a plain file name is allowed.
  if (!/^[\w.-]+$/.test(name) || !existsSync(file)) throw new WebError(404, `The voice "${name}" is not installed.`);

  const pace = Math.min(3, Math.max(0.3, speed || 1));
  const options = [
    '--quiet',
    '--model', file,
    '--output_file', '-', // "-" means: give the sound back to us instead of writing a file
    '--length_scale', (1 / pace).toFixed(3),
    '--sentence_silence', (PAUSE_AFTER_SENTENCE / pace).toFixed(3),
  ];

  await takeTurn();
  try {
    return await runPiper(settings.piper, options, line);
  } finally {
    giveTurn();
  }
}

/** Runs Piper once and collects the sound. */
async function runPiper(program: string, options: string[], line: string): Promise<Buffer> {
  const piper = spawn(program, options);
  const patience = setTimeout(() => piper.kill(), PATIENCE_MS);
  try {
    let problem = '';
    piper.on('error', (error) => (problem = error.message));
    piper.stderr.setEncoding('utf8').on('data', (text) => (problem += text));
    piper.stdin.on('error', () => {}); // it stopped early: the check below reports that
    piper.stdin.end(line);

    const pieces: Buffer[] = [];
    for await (const piece of piper.stdout) pieces.push(piece);
    const sound = Buffer.concat(pieces);
    if (sound.subarray(0, 4).toString() !== 'RIFF') { // every WAV file begins with these letters
      console.error(`piper: ${problem.trim() || 'no sound came back'}`);
      throw new WebError(500, 'Piper could not speak this text.');
    }
    return sound;
  } finally {
    clearTimeout(patience);
  }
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
