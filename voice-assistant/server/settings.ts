/**
 * All settings of the server, in one place.
 *
 * Every setting has a working default. To change one, set the environment variable named beside it, for example:
 *
 *     STRATA_URL=http://127.0.0.1:9000 npm start
 *
 * To keep a setting, write it into a file named ".env" in the project folder. `npm start` reads it.
 */
import { accessSync, constants, existsSync, readdirSync } from 'node:fs';
import { homedir } from 'node:os';
import { delimiter, join } from 'node:path';

/** The folder that holds this project. */
export const PROJECT_FOLDER = join(import.meta.dirname, '..');

/** Programs have names like "piper.exe" on Windows, and just "piper" everywhere else. */
const PROGRAM_ENDING = process.platform === 'win32' ? '.exe' : '';

export interface Settings {
  /** Where this server listens. Only this computer can reach it. */
  port: number;
  /** The Strata server that writes the answers. */
  strataUrl: string;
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

/** Reads the settings from the environment. */
export function readSettings(environment: NodeJS.ProcessEnv = process.env): Settings {
  const downloads = join(PROJECT_FOLDER, 'downloads');
  const voices = environment.PIPER_VOICES || voicesFolder(join(downloads, 'voices'));
  return {
    port: Number(environment.VOICE_PORT) || 8600,
    strataUrl: (environment.STRATA_URL || 'http://127.0.0.1:8080').replace(/\/+$/, ''),
    strataKey: environment.STRATA_API_KEY || '',
    recognizer: environment.VOICE_RECOGNIZER || join(downloads, 'bin', `voice-recognizer${PROGRAM_ENDING}`),
    models: environment.VOICE_MODELS || join(downloads, 'models'),
    piper: environment.PIPER || installedPiper(join(downloads, 'piper', `piper${PROGRAM_ENDING}`)) || findProgram('piper', environment),
    voices,
    voice: environment.PIPER_VOICE || standardVoice(voices),
  };
}

/** Ray's own voice. NOT FOR COMMERCIAL USE: its licence is CC BY-NC-SA 4.0. See docs/LICENCES.md. */
const RAYS_VOICE = 'en_US-hfc_male-medium';

/** A voice that is free for every use, commercial use too (public domain). */
const FREE_VOICE = 'en_US-john-medium';

/** Ray's own voice, or the free one when only that is installed. */
function standardVoice(folder: string): string {
  const installed = (voice: string) => existsSync(join(folder, `${voice}.onnx`));
  return !installed(RAYS_VOICE) && installed(FREE_VOICE) ? FREE_VOICE : RAYS_VOICE;
}

/** The voices that the installer has fetched. Without them, the folder where many people keep their Piper voices. */
function voicesFolder(ours: string): string {
  const hasVoices = existsSync(ours) && readdirSync(ours).some((file) => file.endsWith('.onnx'));
  return hasVoices ? ours : join(homedir(), '.local', 'share', 'piper', 'voices');
}

/** The Piper that the installer has fetched, if it is there. */
function installedPiper(ours: string): string | undefined {
  return canRun(ours) ? ours : undefined;
}

/** Looks for a program where the system looks for programs, and in the user's own program folder. */
function findProgram(name: string, environment: NodeJS.ProcessEnv): string | undefined {
  const folders = [...(environment.PATH ?? '').split(delimiter), join(homedir(), '.local', 'bin')];
  return folders.filter(Boolean).map((folder) => join(folder, name + PROGRAM_ENDING)).find(canRun);
}

/** Whether there is a file here that we may run. Windows has no such permission: there, this only says that the file exists. */
export function canRun(file: string): boolean {
  try {
    accessSync(file, constants.X_OK);
    return true;
  } catch {
    return false;
  }
}
