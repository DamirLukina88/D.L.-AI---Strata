/**
 * Live text: sends the sound to the server while somebody speaks, and receives the text.
 *
 * About three times a second the newest sound goes out, and the whole text so far comes back. Earlier words may have
 * changed, because the recognizer understands a word better once it has heard what follows.
 *
 * All sound is also kept here until the end. If anything goes wrong on the way, the complete recording is sent in one
 * go instead, so nobody has to say it all again.
 */
import { SAMPLES_PER_SECOND, to16Bit, toWav } from './sound.ts';

/** What the server has understood. */
export interface Heard {
  language: string;
  text: string;
}

/** How much sound to collect before it is sent: 0.32 seconds, the step in which the recognizer works. */
const PIECE = 5120;

/** How long one answer may take before we count it as failed. */
const PATIENCE_MS = 10_000;
/** A whole minute takes 3 seconds on a fast processor. Older ones should get their chance too. */
const PATIENCE_FOR_RECORDING_MS = 60_000;

export class LiveText {
  /** What the recognizer should know: the language, and names to expect. */
  private readonly wishes: { language: string; names: string; conversation: string };
  private readonly onText: (heard: Heard) => void;

  /** The dictation's id on the server. Empty until the server is ready. */
  private id = '';
  /** Everything recorded, and how much of it (in pieces) has been sent. */
  private readonly recording: Float32Array[] = [];
  private sent = 0;
  /** Samples that are not sent yet. */
  private waiting = 0;
  /** The request on its way. There is only one at a time, so that the sound arrives in the right order. */
  private request: Promise<Heard | null> | null = null;
  private failed = false;
  private finished = false;
  private cancelled = false;

  constructor(options: { language: string; names: string; conversation: string; onText: (heard: Heard) => void }) {
    const { language, names, conversation, onText } = options;
    this.wishes = { language, names, conversation };
    this.onText = onText;
  }

  /** Gets the server ready. Sound that comes in meanwhile is kept and sent afterwards: no word is lost. */
  start(): void {
    this.request = this.attempt(async () => {
      const answer = await post('/api/dictation', JSON.stringify(this.wishes), PATIENCE_MS);
      this.id = answer.id;
      return null;
    });
  }

  /** Takes the newest sound from the microphone. */
  hear(sound: Float32Array): void {
    if (this.finished) return;
    this.recording.push(sound);
    this.waiting += sound.length;
    if (this.waiting >= PIECE && !this.request && !this.failed) this.request = this.sendNext(false);
  }

  /** How many seconds have been recorded. */
  get seconds(): number {
    return this.recording.reduce((sum, piece) => sum + piece.length, 0) / SAMPLES_PER_SECOND;
  }

  /** The speaker has finished: returns the final text. Falls back to the whole recording when live text failed. */
  async finish(): Promise<Heard> {
    this.finished = true;
    while (this.request) await this.request;
    if (this.cancelled) return { language: '', text: '' }; // nobody wants it any more
    const heard = this.failed ? null : await this.sendNext(true);
    return heard ?? this.sendRecording();
  }

  /** Forgets everything. The server ends its side by itself when no more sound comes. */
  cancel(): void {
    this.finished = this.cancelled = true;
    this.recording.length = 0;
  }

  /** Sends the sound that is waiting. With `last`, the server also finishes the text. */
  private sendNext(last: boolean): Promise<Heard | null> {
    const sound = to16Bit(this.recording.slice(this.sent));
    this.sent = this.recording.length;
    this.waiting = 0;
    return this.attempt(async () => {
      const heard: Heard = await post(`/api/dictation/${this.id}${last ? '?finished=yes' : ''}`, sound, PATIENCE_MS);
      if (!this.finished) this.onText(heard);
      return heard;
    });
  }

  /** Runs a request. If it fails, live text ends quietly: the recording goes on and is sent at the end. */
  private async attempt(send: () => Promise<Heard | null>): Promise<Heard | null> {
    try {
      return await send();
    } catch (problem) {
      console.warn('Live text stopped, the recording goes on:', problem);
      this.failed = true;
      return null;
    } finally {
      this.request = null;
    }
  }

  /** The safety net: everything that was said, in one request. An error here is a real one, and the user sees it. */
  private sendRecording(): Promise<Heard> {
    const options = new URLSearchParams(this.wishes);
    return post(`/api/recording?${options}`, toWav(to16Bit(this.recording)), PATIENCE_FOR_RECORDING_MS);
  }
}

/** Sends something to our server and returns its answer. */
async function post(address: string, body: BodyInit, patience: number) {
  const response = await fetch(address, { method: 'POST', body, signal: AbortSignal.timeout(patience) });
  const answer = await response.json();
  if (!response.ok) throw new Error(answer.error);
  return answer;
}
