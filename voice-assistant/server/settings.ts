/**
 * All settings of the server, in one place.
 *
 * Every setting has a working default. To change one, set the environment variable named beside it, for example:
 *
 *     STRATA_URL=http://127.0.0.1:9000 npm start
 *
 * To keep a setting, write it into a file named ".env" in the project folder. `npm start` reads it.
 */
import { accessSync, constants, existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { homedir } from 'node:os';
import { delimiter, join, resolve } from 'node:path';
import { parseEnv } from 'node:util';

/** The folder that holds this project. */
export const PROJECT_FOLDER = join(import.meta.dirname, '..');

/** Programs have names like "piper.exe" on Windows, and just "piper" everywhere else. */
const PROGRAM_ENDING = process.platform === 'win32' ? '.exe' : '';

/**
 * Where a Strata server usually is. The Terminal version uses port 8080. The desktop app answers other programs on port
 * 47831. (It also starts a server for each model, on port 18500 and up. But those want a key that is new every time.)
 */
const USUAL_ADDRESSES = ['http://127.0.0.1:8080', 'http://127.0.0.1:47831'];

export interface Settings {
  /** Where this server listens. Only this computer can reach it. */
  port: number;
  /** Where the Strata server may be that writes the answers. */
  strataUrls: string[];
  /** Strata's API key, if it has one. It stays in this server and is never sent to the web page. */
  strataKey: string;
  /** The dictation program, built by the installer. */
  recognizer: string;
  /** The folder with the speech recognition models. */
  models: string;
  /** The Piper program that speaks, or nothing when it is not installed. */
  piper: string | undefined;
  /** The folder with Piper's voices. */
  voices: string;
  /** The voice used until somebody picks another one. */
  voice: string;
}

/**
 * Takes the user's own settings from the file ".env" into the environment. What is already set there wins.
 *
 * Node has `process.loadEnvFile` for this, but that does not understand every file that Windows writes. PowerShell
 * saves text in another form (UTF-16), and some programs put an invisible mark in front of it. Notepad also likes to
 * name the file ".env.txt", and Windows then hides the last part of the name.
 */
export function loadOwnSettings(folder = PROJECT_FOLDER, environment: NodeJS.ProcessEnv = process.env): void {
  const file = [join(folder, '.env'), join(folder, '.env.txt')].find((name) => existsSync(name));
  if (!file) return;
  const bytes = readFileSync(file);
  const isWide = bytes[0] === 0xff && bytes[1] === 0xfe;
  const text = new TextDecoder(isWide ? 'utf-16le' : 'utf-8').decode(bytes); // this also takes the mark away
  for (const [name, value] of Object.entries(parseEnv(text))) environment[name] ??= value;
}

/** Reads the settings from the environment. */
export function readSettings(environment: NodeJS.ProcessEnv = process.env): Settings {
  const downloads = join(PROJECT_FOLDER, 'downloads');
  const voices = environment.PIPER_VOICES || voicesFolder(join(downloads, 'voices'));
  return {
    port: Number(environment.VOICE_PORT) || 8600,
    // Strata shows its address with "/v1" at the end, and we add that ourselves
    strataUrls: environment.STRATA_URL ? [environment.STRATA_URL.replace(/(\/v1)?\/*$/, '')] : USUAL_ADDRESSES,
    strataKey: environment.STRATA_API_KEY || '',
    recognizer: environment.VOICE_RECOGNIZER || join(downloads, 'bin', `voice-recognizer${PROGRAM_ENDING}`),
    models: environment.VOICE_MODELS || join(downloads, 'models'),
    piper:
      namedProgram(environment.PIPER, environment) ||
      installedPiper(join(downloads, 'piper', `piper${PROGRAM_ENDING}`)) ||
      findProgram('piper', environment),
    voices,
    voice: environment.PIPER_VOICE || standardVoice(voices),
  };
}

/** Ray's own voice. NOT FOR COMMERCIAL USE: its licence is CC BY-NC-SA 4.0. See docs/LICENCES.md. */
const RAYS_VOICE = 'en_US-hfc_male-medium';

/** A voice that is free for every use, commercial use too (public domain). */
const FREE_VOICE = 'en_US-john-medium';

/** Ray's own voice, or else the free one, or else any voice that is installed. An English one, if there is one. */
function standardVoice(folder: string): string {
  const voices = voicesIn(folder);
  const ours = [RAYS_VOICE, FREE_VOICE].find((voice) => voices.includes(voice));
  return ours ?? voices.find((voice) => voice.startsWith('en_')) ?? voices[0] ?? RAYS_VOICE;
}

/** The names of the voices in a folder. Each one is two files: the voice itself and its description. */
export function voicesIn(folder: string): string[] {
  if (!existsSync(folder)) return [];
  const files = readdirSync(folder);
  return files
    .filter((file) => file.endsWith('.onnx') && files.includes(`${file}.json`))
    .map((file) => file.slice(0, -'.onnx'.length))
    .sort();
}

/** The voices that the installer has fetched. Without them, the folder where many people keep their Piper voices. */
function voicesFolder(ours: string): string {
  return voicesIn(ours).length > 0 ? ours : join(homedir(), '.local', 'share', 'piper', 'voices');
}

/** The Piper that the installer has fetched, if it is there. */
function installedPiper(ours: string): string | undefined {
  return canRun(ours) ? ours : undefined;
}

/** The full path of a program that the user has named, with a path or just as "piper". It is started elsewhere. */
function namedProgram(name: string | undefined, environment: NodeJS.ProcessEnv): string | undefined {
  if (!name) return undefined;
  return /[\\/]/.test(name) ? resolve(name) : findProgram(name, environment);
}

/** Looks for a program where the system looks for programs, and in the user's own program folder. */
function findProgram(name: string, environment: NodeJS.ProcessEnv): string | undefined {
  const folders = [...(environment.PATH ?? '').split(delimiter), join(homedir(), '.local', 'bin')];
  return folders.filter(Boolean).map((folder) => join(folder, name + PROGRAM_ENDING)).find(canRun);
}

/** Whether there is a file here that we may run. Windows has no such permission: this then only says that it exists. */
export function canRun(file: string): boolean {
  try {
    accessSync(file, constants.X_OK);
    return statSync(file).isFile(); // a folder has this permission too
  } catch {
    return false;
  }
}
