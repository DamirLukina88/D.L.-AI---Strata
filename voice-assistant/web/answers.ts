/**
 * Where answers come from.
 *
 * An answer is a row of events: the model thinks, writes some text, uses a tool, and so on. The rest of the page only
 * knows these events. It does not matter to the voice or to Ray whether they come from a real model or from the
 * sample answer below.
 */

export type AnswerEvent =
  | { type: 'thinking' }
  | { type: 'text'; text: string }
  | { type: 'tool'; name: string; input: unknown }
  | { type: 'tool failed' };

export interface Message {
  role: 'user' | 'assistant';
  content: string;
}

/** What the model should know about the answer we want. */
export interface Wishes {
  /** It will be read aloud. */
  spoken: boolean;
  /** It should be in English, whatever language the question is in. */
  onlyEnglish: boolean;
}

/** Asks the Strata server. */
export async function* askStrata(messages: Message[], wishes: Wishes, stop: AbortSignal): AsyncGenerator<AnswerEvent> {
  yield { type: 'thinking' };
  const response = await fetch('/api/chat', {
    method: 'POST',
    body: JSON.stringify({ messages, ...wishes }),
    signal: stop,
  });
  if (!response.ok || !response.body) throw new Error((await response.json()).error);

  // The answer arrives as lines that begin with "data:". A line can be cut in two on its way, so the last, unfinished
  // one waits for the next piece.
  let unfinished = '';
  let complete = false;
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  for (let piece = await reader.read(); !piece.done; piece = await reader.read()) {
    const lines = (unfinished + piece.value).split('\n');
    unfinished = lines.pop()!;
    for (const line of lines) {
      complete ||= isLastLine(line);
      const event = readLine(line);
      if (event) yield event;
    }
  }
  // Half an answer can say the opposite of the whole one, so nobody should take it for complete.
  if (!complete && !isLastLine(unfinished)) throw new Error('The answer breaks off here: Strata has stopped.');
}

/** Every complete answer ends with this line. */
function isLastLine(line: string): boolean {
  return /^data:\s*\[DONE\]\s*$/.test(line);
}

/** Reads one line of the answer. Lines without anything for us give null. */
export function readLine(line: string): AnswerEvent | null {
  if (!line.startsWith('data:')) return null;
  const data = line.slice('data:'.length).trim();
  if (!data || data === '[DONE]') return null;
  const answer = JSON.parse(data);
  if (answer.error) throw new Error(answer.error.message ?? 'Strata stopped with an error.');
  const news = answer.choices?.[0]?.delta;
  if (news?.content) return { type: 'text', text: news.content };
  if (news?.reasoning_content) return { type: 'thinking' }; // the model's private thoughts are not shown
  return null;
}

/**
 * A made-up answer, to try everything without a model.
 *
 * It behaves like an assistant with tools: it says what it is going to do, uses a tool, and only then answers. Real
 * assistants do this many times in a row, and that is what makes speaking difficult (see voice/sentence-stream.ts).
 */
export async function* sampleAnswer(stop: AbortSignal): AsyncGenerator<AnswerEvent> {
  yield { type: 'thinking' };
  await wait(2500, stop);
  yield* write('Let me look at the printer first. Then I will check the light. ', stop);
  yield { type: 'tool', name: 'printer__status', input: {} };
  await wait(5000, stop);
  yield* write('The printer has finished. Now I switch on the light. ', stop);
  yield { type: 'tool', name: 'homeassistant__turn_on', input: { entity_id: 'light.desk' } };
  await wait(9000, stop);
  yield* write(
    '**Done!** The print is ready, and the light on your desk is on. The part took 3.5 hours and used ~40 g of ' +
      'filament. It is 21 °C in the room, so you can take it off right away.\n\n' +
      'Sorry, one thing went wrong: the camera did not answer. Should I try it again?',
    stop,
  );
}

/** Writes a text in small pieces, about as fast as a model does. */
async function* write(text: string, stop: AbortSignal): AsyncGenerator<AnswerEvent> {
  for (const word of text.split(/(?<=\s)/)) {
    yield { type: 'text', text: word };
    await wait(45, stop);
  }
}

/** Waits, unless somebody presses stop. */
function wait(ms: number, stop: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    stop.throwIfAborted(); // somebody has pressed it already
    const timer = setTimeout(resolve, ms);
    stop.addEventListener('abort', () => {
      clearTimeout(timer);
      reject(stop.reason);
    });
  });
}
