/**
 * The server of the voice assistant. Start it with `npm start` and open the address it prints.
 *
 * It gives the browser the web page, and connects the page with the three programs that do the work:
 *
 *     microphone -> page -> /api/dictation -> the recognizer (recognizer/)    -> text
 *                   page -> /api/chat      -> a Strata server                 -> an answer
 *                   page -> /api/speech    -> Piper                           -> sound
 *
 * Everything stays on this computer.
 */
import { existsSync } from 'node:fs';
import { createServer, type IncomingMessage, type ServerResponse } from 'node:http';
import { join } from 'node:path';

import { chat, findStrata } from './chat.ts';
import { dictationLanguages, findDictation, LONGEST_SOUND, startDictation, writeRecording } from './dictation.ts';
import { webFile } from './files.ts';
import { PROJECT_FOLDER, readSettings, type Settings } from './settings.ts';
import { installedVoices, speak } from './speech.ts';
import { WebError } from './web-errors.ts';

/** The longest text request: a long conversation fits easily. */
const LONGEST_JSON = 2_000_000;

/** A WAV file has a short header in front of its sound. */
const WAV_HEADER = 1000;

/** Creates the server. It does not listen yet, so that the tests can start it on a free port. */
export function createVoiceServer(settings: Settings) {
  return createServer(async (request, response) => {
    try {
      checkSender(request);
      await answer(settings, request, response);
    } catch (error) {
      sendError(response, error);
    }
  });
}

/** Decides who answers which address. */
async function answer(settings: Settings, request: IncomingMessage, response: ServerResponse): Promise<void> {
  const address = new URL(request.url ?? '/', 'http://localhost');
  const option = (name: string) => address.searchParams.get(name) ?? '';
  const dictationId = /^\/api\/dictation\/([\w-]+)$/.exec(address.pathname)?.[1];

  if (request.method === 'GET') {
    if (address.pathname === '/api/status') return sendJson(response, await status(settings));
    const file = await webFile(address.pathname);
    // "no-cache" lets the browser ask every time, so a changed file is never served from memory
    response.writeHead(200, { 'Content-Type': file.kind, 'Cache-Control': 'no-cache' }).end(file.content);
    return;
  }
  if (request.method !== 'POST') throw new WebError(405, 'This is not possible here.');

  if (address.pathname === '/api/chat') {
    const { messages, spoken, onlyEnglish } = await readJson(request);
    return chat(settings, messages, { spoken: spoken === true, onlyEnglish: onlyEnglish !== false }, response);
  }
  if (address.pathname === '/api/speech') {
    const { text, voice, speed } = await readJson(request);
    const sound = await speak(settings, String(text ?? ''), String(voice ?? ''), Number(speed));
    response.writeHead(200, { 'Content-Type': 'audio/wav' }).end(sound);
    return;
  }
  if (address.pathname === '/api/dictation') {
    const { language, names } = await readJson(request);
    const dictation = await startDictation(settings, String(language), String(names ?? ''));
    return sendJson(response, { id: dictation.id });
  }
  if (address.pathname === '/api/recording') {
    const recording = await readBody(request, LONGEST_SOUND + WAV_HEADER);
    return sendJson(response, await writeRecording(settings, recording, option('language'), option('names')));
  }
  if (dictationId) {
    const sound = await readBody(request, LONGEST_SOUND);
    const finished = option('finished') === 'yes';
    if (sound.length % 2 || (!sound.length && !finished)) throw new WebError(400, 'This is not a piece of sound.');
    const heard = await findDictation(dictationId).hear(sound, finished);
    if (finished) console.log(`dictation in "${heard.language}" (${heard.heard || 'language was set'})`);
    return sendJson(response, heard);
  }
  throw new WebError(404, 'There is no such address.');
}

/** What works on this computer. The page shows only what is there. */
async function status(settings: Settings) {
  const [languages, voices, strata] = await Promise.all([
    dictationLanguages(settings),
    installedVoices(settings),
    findStrata(settings),
  ]);
  return { languages, voices, voice: settings.voice, strata };
}

/**
 * Lets only our own page use the server.
 *
 * The server listens on this computer only. But any website open in the same browser could still try to send requests
 * to it, and start the microphone's recognizer or read answers. The browser tells us where a request comes from
 * (`Origin`) and which name was used for this server (`Host`), so we can refuse everybody else.
 */
function checkSender(request: IncomingMessage): void {
  const host = request.headers.host ?? '';
  const origin = request.headers.origin;
  if (!/^(127\.0\.0\.1|localhost)(:\d+)?$/.test(host) || (origin && origin !== `http://${host}`)) {
    throw new WebError(403, 'Only the page of this server may do that.');
  }
}

/** Reads what the page sent, up to a limit. */
async function readBody(request: IncomingMessage, limit: number): Promise<Buffer> {
  const pieces: Buffer[] = [];
  let size = 0;
  for await (const piece of request) {
    size += piece.length;
    if (size > limit) throw new WebError(413, 'That is too much at once.');
    pieces.push(piece);
  }
  return Buffer.concat(pieces);
}

async function readJson(request: IncomingMessage): Promise<Record<string, unknown>> {
  const body = await readBody(request, LONGEST_JSON);
  try {
    const value: unknown = JSON.parse(body.toString('utf8'));
    if (value && typeof value === 'object') return value as Record<string, unknown>;
  } catch {
    // not JSON: the message below says so
  }
  throw new WebError(400, 'The request is not valid JSON.');
}

function sendJson(response: ServerResponse, value: unknown): void {
  response.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' }).end(JSON.stringify(value));
}

/** Tells the page what went wrong. Details of our own mistakes stay in the log. */
function sendError(response: ServerResponse, error: unknown): void {
  const known = error instanceof WebError;
  if (!known) console.error(error);
  if (response.headersSent) return void response.end();
  response
    .writeHead(known ? error.status : 500, { 'Content-Type': 'application/json' })
    .end(JSON.stringify({ error: known ? error.message : 'Something went wrong. The log has the details.' }));
}

// Only when this file is started directly, not when a test imports it.
if (import.meta.main) {
  const ownSettings = join(PROJECT_FOLDER, '.env');
  if (existsSync(ownSettings)) process.loadEnvFile(ownSettings);
  const settings = readSettings();
  const server = createVoiceServer(settings);
  server.on('error', (problem: NodeJS.ErrnoException) => {
    if (problem.code !== 'EADDRINUSE') throw problem;
    console.error(`Port ${settings.port} is in use. Is the demo running already? VOICE_PORT chooses another port.`);
    process.exitCode = 1;
  });
  server.listen(settings.port, '127.0.0.1', () => {
    console.log(`The voice assistant is ready: http://localhost:${settings.port}`);
  });
}
