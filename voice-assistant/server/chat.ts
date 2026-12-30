/**
 * Passes the conversation on to a Strata server and streams its answer back.
 *
 * The web page could talk to Strata directly. Going through this server keeps Strata's API key out of the page, and the
 * page needs only one address.
 */
import type { ServerResponse } from 'node:http';

import type { Settings } from './settings.ts';
import { WebError } from './web-errors.ts';

/** One message of the conversation, in the format that Strata and most other servers use. */
interface Message {
  role: 'user' | 'assistant';
  content: string;
}

/**
 * What the model is told unless "Reply only in English" is switched off in the page. Dictation understands three languages, but the voice can only speak English. Without
 * this rule, the model answers a Croatian question in Croatian, and an English voice reads that out.
 */
const ONLY_ENGLISH =
  'You speak only English. You understand other languages, but whatever language someone uses, every word you say to ' +
  'them is English. Just answer what they said, without a word about the language. Only when they ask you to speak ' +
  'another language, say that you understand it but only speak English.';

/**
 * Added to the end of the newest question. The instructions above are far away in a long conversation, and earlier
 * answers in another language would invite more of them.
 */
const REMINDER = '\n\n[Answer only in English, and do not mention this note.]';

/** What the page asks for, besides an answer. */
export interface Wishes {
  /** The answer will be read aloud. */
  spoken: boolean;
  /** Answer in English, whatever language the question is in. */
  onlyEnglish: boolean;
}

/** What the model is told when its answer will be read aloud. A list or a table is hard to follow by ear. */
const SPOKEN_ANSWER =
  'Your answer will be read aloud. Answer in short, natural sentences. Avoid tables, lists and code unless asked.';

/** Whether a Strata server is there to answer, and whether it accepts our key. */
export async function findStrata(settings: Settings): Promise<'ready' | 'wrong key' | 'not found'> {
  try {
    const answer = await fetch(`${settings.strataUrl}/v1/models`, {
      headers: headers(settings),
      signal: AbortSignal.timeout(2000),
    });
    if (answer.status === 401) return 'wrong key';
    return answer.ok ? 'ready' : 'not found';
  } catch {
    return 'not found';
  }
}

/** Asks Strata for an answer and passes every piece on to the page as soon as it arrives. */
export async function chat(settings: Settings, messages: unknown, wishes: Wishes, response: ServerResponse): Promise<void> {
  if (!isConversation(messages)) throw new WebError(400, 'The messages are not in the right format.');

  // If the user closes the page or presses stop, Strata should stop writing too.
  const stop = new AbortController();
  response.on('close', () => stop.abort());

  const answer = await fetch(`${settings.strataUrl}/v1/chat/completions`, {
    method: 'POST',
    headers: headers(settings),
    body: JSON.stringify({ messages: withInstructions(messages, wishes), stream: true }),
    signal: stop.signal,
  }).catch(() => {
    throw new WebError(502, `No Strata server answers at ${settings.strataUrl}.`);
  });
  if (!answer.ok || !answer.body) throw new WebError(502, `Strata answered with an error (${answer.status}).`);

  response.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store' });
  try {
    for await (const piece of answer.body) response.write(piece);
  } catch {
    // The connection ended in the middle, on one side or the other. The page keeps what it already has.
  }
  response.end();
}

/** Adds our instructions to the conversation. The page never sees them. */
function withInstructions(messages: Message[], { spoken, onlyEnglish }: Wishes): Array<{ role: string; content: string }> {
  const instructions = [onlyEnglish && ONLY_ENGLISH, spoken && SPOKEN_ANSWER].filter(Boolean).join('\n\n');
  const conversation: Array<{ role: string; content: string }> = [...messages];
  if (onlyEnglish) {
    const newest = messages.at(-1)!;
    conversation[conversation.length - 1] = { ...newest, content: newest.content + REMINDER };
  }
  return instructions ? [{ role: 'system', content: instructions }, ...conversation] : conversation;
}

function headers(settings: Settings): Record<string, string> {
  const result: Record<string, string> = { 'Content-Type': 'application/json' };
  if (settings.strataKey) result.Authorization = `Bearer ${settings.strataKey}`;
  return result;
}

/** Checks what the page sent. The page may not send system messages: those are ours. */
function isConversation(messages: unknown): messages is Message[] {
  return (
    Array.isArray(messages) &&
    messages.length > 0 &&
    messages.every((m) => (m?.role === 'user' || m?.role === 'assistant') && typeof m.content === 'string')
  );
}
