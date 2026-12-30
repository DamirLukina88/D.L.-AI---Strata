/**
 * One dictation from start to end. This is the part that the rest of a page talks to.
 *
 *     const dictation = new Dictation({ language: 'auto', onText: (text) => (box.value = text), ... });
 *     await dictation.start();
 *     dictation.stop();          // or let it stop by itself when the speaker is silent
 *
 * It only hands out text. What happens with the text is the page's decision.
 */
import { LiveText, type Heard } from './live-text.ts';
import { closeMicrophone, openMicrophone } from './microphone.ts';
import { watchForSilence } from './silence.ts';
import { SAMPLES_PER_SECOND } from './sound.ts';

/** starting: opening the microphone. listening: speak now. finishing: writing the last words. finished: over. */
export type DictationState = 'starting' | 'listening' | 'finishing' | 'finished';

/** Why a dictation failed, for pages that want to react to it. */
export type DictationProblem = 'not-allowed' | 'no-microphone' | 'no-sound' | 'server';

export interface DictationOptions {
  /** A language code such as "en", or "auto". */
  language: string;
  /** Unusual words to expect, separated by spaces. They help in English only. */
  names?: string;
  /** The id of a microphone, or nothing for the best one. */
  microphone?: string;
  /** Whether to stop by itself when the speaker is silent. */
  stopOnSilence?: boolean;
  onState?: (state: DictationState) => void;
  /** The whole text so far, many times a dictation. Earlier words can still change. */
  onText: (text: string) => void;
  /** The final text, once. It is empty when nobody said anything. */
  onFinished: (heard: Heard) => void;
  onProblem: (problem: DictationProblem, message: string) => void;
  /** Somebody begins to speak, or pauses. */
  onSpeech?: () => void;
  onPause?: () => void;
}

/** A dictation ends after a minute, so that a forgotten microphone does not listen all day. */
const LONGEST_MS = 60_000;

export class Dictation {
  private readonly options: DictationOptions;
  private readonly liveText: LiveText;
  private state: DictationState = 'finished';
  private microphone: MediaStream | null = null;
  private audio: AudioContext | null = null;
  private stopWatching: (() => void) | null = null;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private listeningSince = 0;

  constructor(options: DictationOptions) {
    this.options = options;
    this.liveText = new LiveText({
      language: options.language,
      names: options.names ?? '',
      onText: (heard) => options.onText(heard.text),
    });
  }

  /** Whether the dictation is running. */
  get active(): boolean {
    return this.state !== 'finished';
  }

  /** Opens the microphone and begins to listen. A dictation can be used once. */
  async start(): Promise<void> {
    this.setState('starting');
    this.liveText.start(); // the server loads its models while the browser asks for the microphone
    try {
      this.audio = new AudioContext({ sampleRate: SAMPLES_PER_SECOND });
      const tapReady = this.audio.audioWorklet.addModule(new URL('./sound-tap.ts', import.meta.url));
      this.microphone = await openMicrophone(this.options.microphone);
      await tapReady;
      await this.audio.resume(); // some browsers begin with the sound switched off
    } catch (error) {
      return this.fail(error);
    }
    if (this.state !== 'starting') return this.closeAll(); // it was stopped while the microphone was opening

    const tap = new AudioWorkletNode(this.audio, 'sound-tap', { numberOfOutputs: 0 });
    tap.port.onmessage = (message: MessageEvent<Float32Array>) => this.liveText.hear(message.data);
    this.audio.createMediaStreamSource(this.microphone).connect(tap);

    this.listeningSince = performance.now();
    this.timer = setTimeout(() => void this.stop(), LONGEST_MS);
    this.stopWatching = watchForSilence(this.microphone, (change) => {
      if (change === 'speech') this.options.onSpeech?.();
      if (change === 'pause') this.options.onPause?.();
      if (change === 'end' && this.options.stopOnSilence) void this.stop();
    });
    this.setState('listening');
  }

  /** The speaker has finished: writes the last words and reports the final text. */
  async stop(): Promise<void> {
    if (this.state === 'starting') return this.cancel();
    if (this.state !== 'listening') return;
    this.setState('finishing');
    const expected = (performance.now() - this.listeningSince) / 1000;
    this.closeAll();

    // A browser can keep the sound switched off without telling us. "Nobody said anything" would then be wrong.
    if (this.liveText.seconds < expected * 0.8 - 0.5) {
      this.end();
      return this.options.onProblem('no-sound', 'The browser gave us no sound. Please try again.');
    }
    try {
      const heard = await this.liveText.finish();
      if (!this.active) return; // cancelled meanwhile
      this.end();
      this.options.onFinished({ ...heard, text: heard.text.trim() });
    } catch (error) {
      if (!this.active) return;
      this.end();
      this.options.onProblem('server', error instanceof Error ? error.message : String(error));
    }
  }

  /** Stops at once and forgets what was said. */
  cancel(): void {
    this.liveText.cancel();
    this.closeAll();
    this.end();
  }

  /** The microphone could not be opened. */
  private fail(error: unknown): void {
    if (!this.active) return this.closeAll(); // cancelled meanwhile
    this.cancel();
    const name = error instanceof Error ? error.name : '';
    if (name === 'NotAllowedError') {
      this.options.onProblem('not-allowed', 'The microphone is blocked. Allow it in the browser and try again.');
    } else {
      this.options.onProblem('no-microphone', 'No microphone could be opened. Is one connected?');
    }
  }

  private setState(state: DictationState): void {
    this.state = state;
    this.options.onState?.(state);
  }

  private end(): void {
    if (this.active) this.setState('finished');
  }

  private closeAll(): void {
    clearTimeout(this.timer);
    this.stopWatching?.();
    this.stopWatching = null;
    closeMicrophone(this.microphone);
    this.microphone = null;
    if (this.audio && this.audio.state !== 'closed') void this.audio.close();
  }
}
