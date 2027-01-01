/**
 * Dictation on the server: starts the recognizer program, sends it sound, and reads back the text.
 *
 * One recognizer program runs for each dictation. The web page sends a piece of sound about three times a second, and
 * every time gets the whole text so far as the answer. The recognizer's side of this is in recognizer/src/live.rs.
 */
import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { createInterface } from 'node:readline';

import { canRun, type Settings } from './settings.ts';
import { WebError } from './web-errors.ts';

/** What the recognizer has understood so far. */
export interface Heard {
  /** The language it writes in, such as "de". */
  language: string;
  /** Everything said since the start. Words can still change while somebody speaks. */
  text: string;
  /** Why this language was chosen. Only for the log. */
  heard: string;
}

/** Sound is 16 kHz, one channel, 16-bit: two bytes for each of the 16,000 samples of a second. */
const BYTES_PER_SECOND = 16_000 * 2;

/** The longest dictation in one go. The web page stops by itself after a minute. */
export const LONGEST_SOUND = 60 * BYTES_PER_SECOND;

/** How many dictations may run at once. A new one ends the oldest: a closed browser tab never says goodbye. */
const MOST_DICTATIONS = 2;

/** A dictation ends when nothing arrives for this long. It is also the longest we wait for one answer. */
const PATIENCE_MS = 20_000;

/**
 * The recognizer needs nothing from our environment, so it does not get to see any keys or passwords in it. On Windows,
 * Node adds the few variables without which no program can start there, such as SYSTEMROOT.
 */
const EMPTY_ENVIRONMENT = { LANG: 'C.UTF-8' };

/** The dictations that are running now, oldest first. */
const running = new Map<string, LiveDictation>();

/** One dictation while somebody speaks. */
export class LiveDictation {
  readonly id = randomUUID();
  private readonly program: ChildProcessWithoutNullStreams;
  private readonly lines: AsyncIterator<string>;
  private patience: NodeJS.Timeout | undefined;
  /** The request being answered. The next one waits for it, so that the sound stays in order. */
  private last: Promise<unknown> = Promise.resolve();

  /** Use `startDictation`, which also waits until the models are loaded. */
  constructor(settings: Settings, language: string, names: string) {
    this.program = startRecognizer(settings, language, 'live', names);
    this.program.stdin.on('error', () => {}); // it stopped while we were writing: reading the answer reports that
    this.lines = createInterface({ input: this.program.stdout })[Symbol.asyncIterator]();
    this.waitAgain();
  }

  /** Waits for the next answer. The recognizer sends one when it is ready, and one after each piece of sound. */
  async answer(): Promise<Heard> {
    const line = await this.lines.next();
    if (line.done) {
      this.close();
      throw new WebError(500, 'The speech recognizer stopped.');
    }
    return JSON.parse(line.value) as Heard;
  }

  /** Sends the next piece of sound and returns the text so far. With `finished`, it is the last piece. */
  hear(sound: Buffer, finished: boolean): Promise<Heard> {
    const next = this.last.then(async () => {
      this.waitAgain();
      if (!finished) return this.send(sound);
      if (sound.length > 0) await this.send(sound);
      const heard = await this.send(Buffer.alloc(0)); // an empty piece tells the recognizer "that was all"
      this.close();
      return heard;
    });
    this.last = next.catch(() => {}); // one failed request must not block the next one from reporting its own error
    return next;
  }

  /** Ends the dictation. It does no harm to call this twice. */
  close(): void {
    clearTimeout(this.patience);
    running.delete(this.id);
    this.program.kill();
  }

  /** One piece on its way to the recognizer: four bytes that say how long it is, then the sound. */
  private send(sound: Buffer): Promise<Heard> {
    const length = Buffer.alloc(4);
    length.writeUInt32LE(sound.length);
    this.program.stdin.write(Buffer.concat([length, sound]));
    return this.answer();
  }

  /** Starts the waiting time again, because something happened. */
  private waitAgain(): void {
    clearTimeout(this.patience);
    this.patience = setTimeout(() => this.close(), PATIENCE_MS);
  }
}

/** Starts a dictation. `language` is a code such as "en", or "auto". `names` are unusual words to expect. */
export async function startDictation(settings: Settings, language: string, names: string): Promise<LiveDictation> {
  const dictation = new LiveDictation(settings, checkLanguage(language), checkNames(names));
  running.set(dictation.id, dictation);
  const tooMany = [...running.values()].slice(0, -MOST_DICTATIONS);
  for (const old of tooMany) old.close();
  await dictation.answer(); // "loaded, you can start"
  return dictation;
}

/** The running dictation with this id. */
export function findDictation(id: string): LiveDictation {
  const dictation = running.get(id);
  if (!dictation) throw new WebError(404, 'This dictation has ended.');
  return dictation;
}

/** Writes down a finished recording (a WAV file). This is the safety net for when live text fails halfway. */
export async function writeRecording(settings: Settings, recording: Buffer, language: string, names: string): Promise<Heard> {
  const program = startRecognizer(settings, checkLanguage(language), 'recording', checkNames(names));
  const patience = setTimeout(() => program.kill(), PATIENCE_MS);
  try {
    program.stdin.on('error', () => {});
    program.stdin.end(recording);
    let answer = '';
    for await (const piece of program.stdout.setEncoding('utf8')) answer += piece;
    if (!answer) throw new WebError(422, 'The recording could not be written down.');
    return JSON.parse(answer) as Heard;
  } finally {
    clearTimeout(patience);
  }
}

/** The languages that can be dictated here, with "auto" in front when there is more than one to choose from. */
export async function dictationLanguages(settings: Settings): Promise<string[]> {
  if (!canRun(settings.recognizer)) return [];
  const program = spawn(settings.recognizer, [settings.models, 'list'], { env: EMPTY_ENVIRONMENT });
  let answer = '';
  for await (const piece of program.stdout.setEncoding('utf8')) answer += piece;
  const languages = answer.split(/\s+/).filter(Boolean);
  return languages.length > 1 ? ['auto', ...languages] : languages;
}

/** Starts the recognizer program. */
function startRecognizer(settings: Settings, language: string, source: string, names: string) {
  if (!canRun(settings.recognizer)) {
    throw new WebError(503, 'Dictation is not installed yet. Run the installer first (see README.md).');
  }
  const program = spawn(settings.recognizer, [settings.models, language, source, names], { env: EMPTY_ENVIRONMENT });
  program.stderr.setEncoding('utf8').on('data', (problem) => console.error(`recognizer: ${problem.trim()}`));
  program.on('error', (problem) => console.error(`recognizer: ${problem.message}`));
  return program;
}

/** Only a short language code may reach the command line. */
function checkLanguage(language: string): string {
  if (!/^(auto|[a-z]{2,3})$/.test(language)) throw new WebError(400, 'Unknown language.');
  return language;
}

/** Names are plain words. Everything else is turned into spaces, and the list is kept short. */
function checkNames(names: string): string {
  return names.replace(/[^\p{Letter}\p{Number}]+/gu, ' ').trim().slice(0, 500);
}
