/**
 * Passes the conversation on to a Strata server and streams its answer back.
 *
 * The web page could talk to Strata directly. Going through this server keeps Strata's API key out of the page, and the
 * page needs only one address.
 *
 * It works with every server that understands OpenAI's chat format.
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
 * What the model is told unless "Reply only in English" is switched off in the page. Dictation understands three
 * languages, but the voice can only speak English. Without this rule, the model answers a Croatian question in
 * Croatian, and an English voice reads that out.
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

/** What we have found out about Strata, with the best news first. 'no model': it is running, but has loaded nothing. */
const STATES = ['ready', 'no model', 'wrong key', 'not found'] as const;
export type StrataState = (typeof STATES)[number];

/** The Strata server that answers the questions. */
export class Strata {
  private readonly settings: Settings;
  /** Where we have found it. */
  private address: string;

  constructor(settings: Settings) {
    this.settings = settings;
    this.address = settings.strataUrls[0]!;
  }

  /** Looks for Strata at all places where it may be, and remembers the best one. */
  async find(): Promise<StrataState> {
    const places = this.settings.strataUrls;
    const states = await Promise.all(places.map((place) => this.stateAt(place)));
    const best = STATES.find((state) => states.includes(state))!;
    this.address = places[states.indexOf(best)]!;
    return best;
  }

  private async stateAt(place: string): Promise<StrataState> {
    try {
      const answer = await fetch(`${place}/v1/models`, { headers: this.headers(), signal: AbortSignal.timeout(2000) });
      if (answer.status === 401) return 'wrong key';
      const models = await answer.json(); // another kind of server sends something else, which is an error here
      if (!answer.ok) return 'not found';
      return models.data?.length === 0 ? 'no model' : 'ready';
    } catch {
      return 'not found';
    }
  }

  /**
   * Asks for an answer and passes every piece on to the page as soon as it arrives. `gone` stops Strata too when the
   * user closes the page or presses stop.
   */
  async chat(messages: unknown, wishes: Wishes, response: ServerResponse, gone: AbortSignal): Promise<void> {
    if (!isConversation(messages)) throw new WebError(400, 'The messages are not in the right format.');

    const answer = await fetch(`${this.address}/v1/chat/completions`, {
      method: 'POST',
      headers: this.headers(),
      body: JSON.stringify({ messages: withInstructions(messages, wishes), stream: true }),
      signal: gone,
    }).catch(() => {
      throw new WebError(502, `No Strata server answers at ${this.address}.`);
    });
    if (!answer.ok || !answer.body) throw new WebError(502, await reason(answer));

    response.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store' });
    try {
      for await (const piece of answer.body) response.write(piece);
    } catch {
      // The connection has ended in the middle. The page notices that the last line is missing, and tells the user.
    }
    response.end();
  }

  private headers(): Record<string, string> {
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    if (this.settings.strataKey) headers.Authorization = `Bearer ${this.settings.strataKey}`;
    return headers;
  }
}

/** Why Strata has refused a question. It explains that itself, for example that the conversation is too long by now. */
async function reason(answer: Response): Promise<string> {
  const message = await answer.json().then((body) => body.error?.message).catch(() => undefined);
  return message ? `Strata says: ${message}` : `Strata answered with an error (${answer.status}).`;
}

/** Adds our instructions to the conversation. The page never sees them. */
function withInstructions(messages: Message[], { spoken, onlyEnglish }: Wishes) {
  const instructions = [onlyEnglish && ONLY_ENGLISH, spoken && SPOKEN_ANSWER].filter(Boolean).join('\n\n');
  const conversation: Array<{ role: string; content: string }> = [...messages];
  if (onlyEnglish) {
    const newest = messages.at(-1)!;
    conversation[conversation.length - 1] = { ...newest, content: newest.content + REMINDER };
  }
  return instructions ? [{ role: 'system', content: instructions }, ...conversation] : conversation;
}

/** Checks what the page sent. The page may not send system messages: those are ours. */
function isConversation(messages: unknown): messages is Message[] {
  return (
    Array.isArray(messages) &&
    messages.length > 0 &&
    messages.every((m) => (m?.role === 'user' || m?.role === 'assistant') && typeof m.content === 'string')
  );
}
