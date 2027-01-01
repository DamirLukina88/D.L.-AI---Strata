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
import { RateConverter, SAMPLES_PER_SECOND } from './sound.ts';

/** starting: opening the microphone. listening: speak now. finishing: writing the last words. finished: over. */
export type DictationState = 'starting' | 'listening' | 'finishing' | 'finished';

/** Why a dictation failed, for pages that want to react to it. */
export type DictationProblem = 'not-allowed' | 'no-microphone' | 'no-sound' | 'server';

export interface DictationOptions {
  /** A language code such as "en", or "auto". */
  language: string;
  /** Unusual words to expect, separated by spaces. They help in English only. */
  names?: string;
  /** Words of the conversation that may be names (see conversation-names.ts). */
  conversation?: string;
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

/** The browser may take this long to switch its sound on. A wireless headset can need some seconds. */
const SOUND_PATIENCE_MS = 8000;

/** The browser has not switched its sound on. */
class SoundIsOff extends Error {}

export class Dictation {
  private readonly options: DictationOptions;
  private readonly liveText: LiveText;
  private state: DictationState = 'finished';
  private microphone: MediaStream | null = null;
  private audio: AudioContext | null = null;
  private stopWatching: (() => void) | null = null;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private listeningSince = 0;
  /** The work after `stop`, once it has begun. It becomes true when the final text was reported. */
  private ending: Promise<boolean> | null = null;

  constructor(options: DictationOptions) {
    this.options = options;
    this.liveText = new LiveText({
      language: options.language,
      names: options.names ?? '',
      conversation: options.conversation ?? '',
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
      const soundIsReady = this.openAudio(SAMPLES_PER_SECOND);
      soundIsReady.catch(() => {}); // it is reported below, after the microphone has answered
      this.microphone = await openMicrophone(this.options.microphone);
      await soundIsReady;
      if (this.active) await this.connect(this.microphone);
      if (!this.active) return this.closeAll(); // it was stopped while the microphone was opening

      // Somebody pulls out the microphone, or a wireless headset is lost: then we write down what we have got.
      for (const track of this.microphone.getTracks()) track.addEventListener('ended', () => void this.stop());
      this.stopWatching = watchForSilence(this.microphone, (change) => {
        if (change === 'speech') this.options.onSpeech?.();
        if (change === 'pause') this.options.onPause?.();
        if (change === 'end' && this.options.stopOnSilence) void this.stop();
      });
    } catch (error) {
      return this.fail(error);
    }
    this.listeningSince = performance.now();
    this.timer = setTimeout(() => void this.stop(), LONGEST_MS);
    this.setState('listening');
  }

  /**
   * The speaker has finished: writes the last words and reports the final text.
   *
   * Whoever wants to do something with that text can wait for this. It becomes false when there was a problem, or when
   * the dictation was cancelled. It does no harm to call it twice.
   */
  stop(): Promise<boolean> {
    if (this.state === 'starting') this.cancel(); // nobody has said anything yet
    if (this.state === 'listening') this.ending = this.finish();
    return this.ending ?? Promise.resolve(true);
  }

  private async finish(): Promise<boolean> {
    this.setState('finishing');
    const expected = (performance.now() - this.listeningSince) / 1000;
    this.closeAll();

    // A browser can keep the sound switched off without telling us. "Nobody said anything" would then be wrong.
    if (this.liveText.seconds < expected * 0.8 - 0.5) {
      this.liveText.cancel();
      this.end();
      this.options.onProblem('no-sound', 'The browser gave us no sound. Please try again.');
      return false;
    }
    try {
      const heard = await this.liveText.finish();
      if (!this.active) return false; // cancelled meanwhile
      this.end();
      this.options.onFinished({ ...heard, text: heard.text.trim() });
      return true;
    } catch (error) {
      if (!this.active) return false;
      this.end();
      this.options.onProblem('server', error instanceof Error ? error.message : String(error));
      return false;
    }
  }

  /** Stops at once and forgets what was said. */
  cancel(): void {
    this.liveText.cancel();
    this.closeAll();
    this.end();
  }

  /** Opens the browser's sound system. Without a number of samples per second, it uses the one of this computer. */
  private async openAudio(samplesPerSecond?: number): Promise<void> {
    this.closeAudio();
    this.audio = new AudioContext({ sampleRate: samplesPerSecond });
    await this.audio.audioWorklet.addModule(new URL('./sound-tap.ts', import.meta.url));
  }

  /** Leads the sound of the microphone to the live text. */
  private async connect(microphone: MediaStream): Promise<void> {
    let convert = (sound: Float32Array) => sound;
    let source: MediaStreamAudioSourceNode;
    try {
      source = this.audio!.createMediaStreamSource(microphone);
    } catch {
      // Older versions of Firefox refuse a microphone with another number of samples per second than we have asked for,
      // and nearly all have another (https://bugzilla.mozilla.org/show_bug.cgi?id=1674892). So we take its sound as it
      // is, and change it ourselves.
      await this.openAudio();
      const converter = new RateConverter(this.audio!.sampleRate);
      convert = (sound) => converter.convert(sound);
      source = this.audio!.createMediaStreamSource(microphone);
    }
    const tap = new AudioWorkletNode(this.audio!, 'sound-tap', { numberOfOutputs: 0 });
    tap.port.onmessage = (message: MessageEvent<Float32Array>) => this.liveText.hear(convert(message.data));
    source.connect(tap);

    // Some browsers begin with the sound switched off. On a computer without any loudspeaker, Firefox never switches it
    // on, not even for a microphone. We would wait for ever.
    const tooLate = new Promise<never>((_, reject) => setTimeout(() => reject(new SoundIsOff()), SOUND_PATIENCE_MS));
    await Promise.race([this.audio!.resume(), tooLate]);
  }

  /** The microphone could not be opened. */
  private fail(error: unknown): void {
    if (!this.active) return this.closeAll(); // cancelled meanwhile
    this.cancel();
    const name = error instanceof Error ? error.name : '';
    if (name === 'NotAllowedError') {
      this.options.onProblem('not-allowed', 'The microphone is blocked. Allow it in the browser and try again.');
    } else if (error instanceof SoundIsOff) {
      const hint = 'Firefox needs a loudspeaker or headphones for that, even to listen.';
      this.options.onProblem('no-sound', `The browser does not switch its sound on. ${hint}`);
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
    this.closeAudio();
  }

  private closeAudio(): void {
    void this.audio?.close();
    this.audio = null;
  }
}
