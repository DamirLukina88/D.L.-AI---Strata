/**
 * Dictation on the server: starts the recognizer program, sends it sound, and reads back the text.
 *
 * One recognizer program runs for each dictation. The web page sends a piece of sound about three times a second, and
 * every time gets the whole text so far as the answer. The recognizer's side of this is in recognizer/src/live.rs.
 */
import { execFile, spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { createInterface } from 'node:readline';
import { promisify } from 'node:util';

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

/**
 * The longest dictation in one go. The web page stops by itself after a minute, but in a hidden tab its clock can be
 * late. Without some room for that, a whole minute of speech would be refused.
 */
export const LONGEST_SOUND = 65 * BYTES_PER_SECOND;

/** How many dictations may run at once. A new one ends the oldest: a closed browser tab never says goodbye. */
const MOST_DICTATIONS = 2;

/** A dictation ends when nothing arrives for this long. It is also the longest we wait for one answer. */
const PATIENCE_MS = 20_000;
/** A whole recording takes longer. The web page gives up at the same time (see web/dictation/live-text.ts). */
const PATIENCE_FOR_RECORDING_MS = 60_000;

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
  constructor(settings: Settings, wishes: Wishes) {
    this.program = startRecognizer(settings, wishes, 'live');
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

/** How something should be written down. */
export interface Wishes {
  /** A code such as "en", or "auto". */
  language: string;
  /** Unusual words to expect. */
  names: string;
  /** Words of the conversation that may be names. The recognizer keeps those that are in no dictionary. */
  conversation: string;
}

/** Starts a dictation. */
export async function startDictation(settings: Settings, wishes: Wishes): Promise<LiveDictation> {
  const dictation = new LiveDictation(settings, wishes);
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

/** A finished recording (a WAV file), and how it should be written down. */
export interface Recording extends Wishes {
  sound: Buffer;
}

/**
 * Writes down a finished recording. This is the safety net for when live text fails halfway. `gone` ends the work when
 * nobody is waiting for it any more.
 */
export async function writeRecording(settings: Settings, recording: Recording, gone: AbortSignal): Promise<Heard> {
  const program = startRecognizer(settings, recording, 'recording');
  const patience = setTimeout(() => program.kill(), PATIENCE_FOR_RECORDING_MS);
  gone.addEventListener('abort', () => program.kill());
  try {
    program.stdin.on('error', () => {});
    program.stdin.end(recording.sound);
    let answer = '';
    for await (const piece of program.stdout.setEncoding('utf8')) answer += piece;
    if (!answer) throw new WebError(422, 'The recording could not be written down.');
    return JSON.parse(answer) as Heard;
  } finally {
    clearTimeout(patience);
  }
}

/** Whether dictation works on this computer. 'cannot start': it is installed, but the system refuses to run it. */
export type DictationState = 'ready' | 'not installed' | 'cannot start';

/** Starts a program, waits for its end, and returns what it has written. Every kind of failure becomes an error. */
const run = promisify(execFile);

/**
 * Finds out whether dictation works, and in which languages. "auto" comes first when there is more than one to choose
 * from.
 *
 * A virus scanner can block the recognizer, because it was built on this very computer and nobody else knows it. Then
 * the page should say so, and everything else should go on working.
 */
export async function checkDictation(settings: Settings): Promise<{ dictation: DictationState; languages: string[] }> {
  if (!canRun(settings.recognizer)) return { dictation: 'not installed', languages: [] };
  try {
    const options = { env: EMPTY_ENVIRONMENT, timeout: PATIENCE_MS };
    const { stdout } = await run(settings.recognizer, [settings.models, 'list'], options);
    const languages = stdout.split(/\s+/).filter(Boolean);
    if (languages.length > 1) languages.unshift('auto');
    return { dictation: languages.length > 0 ? 'ready' : 'not installed', languages };
  } catch (problem) {
    console.error(`The recognizer does not start: ${problem instanceof Error ? problem.message : problem}`);
    return { dictation: 'cannot start', languages: [] };
  }
}

/** Starts the recognizer program. */
function startRecognizer(settings: Settings, wishes: Wishes, source: string) {
  if (!canRun(settings.recognizer)) {
    throw new WebError(503, 'Dictation is not installed yet. Run the installer first (see README.md).');
  }
  const words = [checkNames(wishes.names), checkNames(wishes.conversation)];
  const options = [settings.models, checkLanguage(wishes.language), source, ...words];
  const program = spawn(settings.recognizer, options, { env: EMPTY_ENVIRONMENT });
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
  return names.replace(/[^\p{Letter}\p{Number}]+/gu, ' ').trim().slice(0, 1000);
}
