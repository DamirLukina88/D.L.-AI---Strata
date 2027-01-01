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
import { createServer, type IncomingMessage, type ServerResponse } from 'node:http';

import { Strata } from './chat.ts';
import { checkDictation, findDictation, LONGEST_SOUND, startDictation, writeRecording } from './dictation.ts';
import { webFile } from './files.ts';
import { loadOwnSettings, readSettings, type Settings } from './settings.ts';
import { installedVoices, speak } from './speech.ts';
import { WebError } from './web-errors.ts';

/** The longest text request: a long conversation fits easily. */
const LONGEST_JSON = 2_000_000;

/** A WAV file has a short header in front of its sound. */
const WAV_HEADER = 1000;

/** Creates the server. It does not listen yet, so that the tests can start it on a free port. */
export function createVoiceServer(settings: Settings) {
  const strata = new Strata(settings);
  return createServer(async (request, response) => {
    try {
      await answer(settings, strata, request, response);
    } catch (error) {
      sendError(response, error);
    }
  });
}

/** Decides who answers which address. */
async function answer(settings: Settings, strata: Strata, request: IncomingMessage, response: ServerResponse) {
  const address = new URL(request.url ?? '/', 'http://localhost');
  checkSender(request, address);
  const option = (name: string) => address.searchParams.get(name) ?? '';
  const dictationId = /^\/api\/dictation\/([\w-]+)$/.exec(address.pathname)?.[1];

  // The page was closed, or the user has pressed stop. Then nobody waits for the answer any more.
  const gone = new AbortController();
  response.on('close', () => gone.abort());

  if (request.method === 'GET') {
    if (address.pathname === '/api/status') return sendJson(response, await status(settings, strata));
    const file = await webFile(address.pathname);
    response.writeHead(200, {
      'Content-Type': file.kind,
      'Cache-Control': 'no-cache', // the browser asks every time, so a changed file is never served from memory
      'Content-Security-Policy': "frame-ancestors 'none'", // no other website may show our page inside its own
    });
    response.end(file.content);
    return;
  }
  if (request.method !== 'POST') throw new WebError(405, 'This is not possible here.');

  if (address.pathname === '/api/chat') {
    const { messages, spoken, onlyEnglish } = await readJson(request);
    const wishes = { spoken: spoken === true, onlyEnglish: onlyEnglish !== false };
    return strata.chat(messages, wishes, response, gone.signal);
  }
  if (address.pathname === '/api/speech') {
    const { text, voice, speed } = await readJson(request);
    const speech = { text: String(text ?? ''), voice: String(voice ?? ''), speed: Number(speed) };
    const sound = await speak(settings, speech, gone.signal);
    response.writeHead(200, { 'Content-Type': 'audio/wav' }).end(sound);
    return;
  }
  if (address.pathname === '/api/dictation') {
    const { language, names, conversation } = await readJson(request);
    const wishes = { language: String(language), names: String(names ?? ''), conversation: String(conversation ?? '') };
    const dictation = await startDictation(settings, wishes);
    return sendJson(response, { id: dictation.id });
  }
  if (address.pathname === '/api/recording') {
    const sound = await readBody(request, LONGEST_SOUND + WAV_HEADER);
    const recording = { sound, language: option('language'), names: option('names'), conversation: option('conversation') };
    return sendJson(response, await writeRecording(settings, recording, gone.signal));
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
async function status(settings: Settings, strata: Strata) {
  const [{ dictation, languages }, strataState] = await Promise.all([checkDictation(settings), strata.find()]);
  return { dictation, languages, voices: installedVoices(settings), voice: settings.voice, strata: strataState };
}

/**
 * Lets only our own page use the server.
 *
 * The server listens on this computer only. But any website open in the same browser could still try to send requests
 * to it, and start the microphone's recognizer or read answers. The browser tells us where a request comes from, so we
 * can refuse everybody else:
 *
 * - `Host` is the name that was used for this server. A website can point its own name at our address.
 * - `Origin` is the page that sends something. Browsers leave it out when something is only fetched.
 * - `Sec-Fetch-Site` then says whether that page is ours ("same-origin"), or whether the user has typed the address
 *   ("none"). Our page itself may be opened from anywhere, for example with a link in our guide.
 */
function checkSender(request: IncomingMessage, address: URL): void {
  const { host = '', origin, 'sec-fetch-site': from = 'none' } = request.headers;
  const rightName = /^(127\.0\.0\.1|localhost)(:\d+)?$/.test(host);
  const rightOrigin = origin === undefined || origin === `http://${host}`;
  const rightPage = from === 'same-origin' || from === 'none' || !address.pathname.startsWith('/api/');
  if (!rightName || !rightOrigin || !rightPage) throw new WebError(403, 'Only the page of this server may do that.');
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
  // When something was too long, the rest of it is still on its way. Then this connection cannot be used again.
  if (!response.req.complete) response.setHeader('Connection', 'close');
  response
    .writeHead(known ? error.status : 500, { 'Content-Type': 'application/json' })
    .end(JSON.stringify({ error: known ? error.message : 'Something went wrong. The log has the details.' }));
}

// Only when this file is started directly, not when a test imports it.
if (import.meta.main) {
  loadOwnSettings();
  const settings = readSettings();
  const server = createVoiceServer(settings);
  server.on('error', (problem: NodeJS.ErrnoException) => {
    if (problem.code !== 'EADDRINUSE') throw problem;
    console.error(`Port ${settings.port} is in use. Is the demo running already? VOICE_PORT chooses another port.`);
    process.exitCode = 1;
  });
  // The name "localhost" can also lead to another address of this computer ("::1"), where somebody else may listen.
  server.listen(settings.port, '127.0.0.1', () => {
    console.log(`The voice assistant is ready: http://127.0.0.1:${settings.port}`);
  });
}
