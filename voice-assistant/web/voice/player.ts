/**
 * Speaks: gets the sound for each piece of text from the server and plays the pieces one after the other.
 *
 * While one piece plays, the next one is already being made, so there is no gap between them. The player also tells
 * everybody who wants to know what it is doing. That is how Ray moves with the voice. Without Ray it works the same.
 */
import { cleanForSpeech } from './clean-text.ts';
import { splitForSpeech } from './split-text.ts';

/** How the voice should sound. */
export interface VoiceSettings {
  /** The name of a Piper voice, or empty for the server's default. */
  voice: string;
  /** 1 is the voice's own pace. */
  speed: number;
  /** 1 is the voice's own pitch, higher numbers sound higher. */
  pitch: number;
}

/** A piece that has just begun to play. */
export interface Playing {
  text: string;
  /** Measures the sound. It hears everything a moment before the listener does. */
  meter: AnalyserNode;
  audio: AudioContext;
  /** How long this piece takes, in seconds. */
  seconds: number;
}

export interface PlayerEvents {
  onPiece?: (piece: Playing) => void;
  onPieceEnd?: () => void;
  /** Everything has been said, but the answer is still being written. */
  onWaiting?: () => void;
  /** It is over. `completely` is false when somebody stopped it. */
  onEnd?: (completely: boolean) => void;
  onProblem?: (message: string) => void;
}

/** One piece in the queue. */
interface Piece {
  text: string;
  /** Which sentence it belongs to. A long sentence becomes several pieces. */
  sentence: number;
  sound: Promise<AudioBuffer> | null;
  /** The settings the sound was made with. */
  settings: VoiceSettings | null;
}

/**
 * The listener hears the voice this much later than the meter does, in seconds. A movement that starts together with
 * a sound looks late, so Ray gets a small head start.
 */
const HEAD_START = 0.05;

export class VoicePlayer {
  private readonly settings: () => VoiceSettings;
  private readonly events: PlayerEvents;
  private audio: AudioContext | null = null;
  private meter: AnalyserNode | null = null;

  private queue: Piece[] = [];
  private current = 0;
  private source: AudioBufferSourceNode | null = null;
  private sentences = 0;
  /** The first sentence of the current note or answer. See `keepOnly`. */
  private mark = 0;
  /** `writing`: more text may come. */
  private writing = false;
  private waiting = false;
  /** Grows with every new text. Whoever began an older one can see that it is not their turn any more. */
  round = 0;
  /** The requests for sound of this round. Nobody needs them any more when the voice has been stopped. */
  private requests = new AbortController();

  speaking = false;

  constructor(settings: () => VoiceSettings, events: PlayerEvents = {}) {
    this.settings = settings;
    this.events = events;
  }

  /**
   * Browsers only play sound after the user has clicked or typed something. Call this during such a moment, and the
   * answer may speak later.
   */
  unlock(): void {
    void this.openAudio().resume();
  }

  /** Reads a complete text aloud. */
  speak(text: string): void {
    this.begin();
    this.say(text);
    this.finish();
  }

  /**
   * Begins an answer that is still being written. Follow with `say` for each sentence, and `finish` at the end.
   * Returns the number of this round.
   */
  begin(): number {
    this.stop();
    this.round += 1;
    this.requests = new AbortController();
    this.queue = [];
    this.current = this.sentences = this.mark = 0;
    this.speaking = this.writing = this.waiting = true;
    return this.round;
  }

  /** Says this after everything else. */
  say(text: string): void {
    if (!this.speaking) return; // the user has stopped the voice: stay quiet for the rest of the answer
    this.sentences += 1;
    for (const piece of splitForSpeech(cleanForSpeech(text))) {
      this.queue.push({ text: piece, sentence: this.sentences, sound: null, settings: null });
    }
    this.prepare(this.current + 1);
    if (this.waiting && this.current < this.queue.length) {
      this.waiting = false;
      void this.playNext();
    }
  }

  /** Remembers this place: `keepOnly` counts from here. */
  setMark(): void {
    this.mark = this.sentences;
  }

  /** Takes back all but the first `count` sentences since the mark. What is playing already is never cut off. */
  keepOnly(count: number): void {
    const last = this.mark + count;
    this.queue = this.queue.filter((piece, place) => piece.sentence <= last || place <= this.current);
  }

  /** The answer is complete. The voice ends when everything has been said. */
  finish(): void {
    this.writing = false;
    if (this.waiting) this.end(true);
  }

  /** Stops at once. */
  stop(): void {
    if (this.speaking) this.end(false);
  }

  private end(completely: boolean): void {
    this.speaking = this.writing = this.waiting = false;
    this.requests.abort();
    const source = this.source;
    this.source = null; // first: the source's own "ended" message must not start the next piece
    source?.stop();
    this.events.onEnd?.(completely);
  }

  /** Plays the piece whose turn it is. */
  private async playNext(): Promise<void> {
    const round = this.round;
    const piece = this.queue[this.current];
    if (!piece) {
      if (!this.writing) return this.end(true);
      this.waiting = true;
      this.events.onWaiting?.();
      return;
    }

    this.prepare(this.current);
    let sound: AudioBuffer;
    try {
      sound = await piece.sound!;
    } catch (error) {
      if (round !== this.round || !this.speaking) return;
      this.end(false);
      this.events.onProblem?.(error instanceof Error ? error.message : String(error));
      return;
    }
    const audio = this.openAudio();
    if (audio.state === 'suspended') await audio.resume();
    if (round !== this.round || !this.speaking) return; // stopped while the sound was on its way

    const pitch = piece.settings!.pitch;
    const source = audio.createBufferSource();
    source.buffer = sound;
    source.playbackRate.value = pitch; // see `fetchSound`
    source.connect(this.meter!);
    source.onended = () => {
      if (this.source !== source) return; // it was stopped, or something else is playing by now
      this.source = null;
      this.events.onPieceEnd?.();
      this.current += 1;
      void this.playNext();
    };
    this.source = source;
    source.start();
    this.events.onPiece?.({ text: piece.text, meter: this.meter!, audio, seconds: sound.duration / pitch });
    this.prepare(this.current + 1);
  }

  /** Asks for the sound of a piece, unless we have it. It is made again if the settings have changed since. */
  private prepare(place: number): void {
    const piece = this.queue[place];
    if (!piece) return;
    const now = this.settings();
    const before = piece.settings;
    if (before && before.voice === now.voice && before.speed === now.speed && before.pitch === now.pitch) return;
    piece.settings = { ...now };
    piece.sound = this.fetchSound(piece.text, now);
    piece.sound.catch(() => {}); // `playNext` reports it when the piece's turn comes
  }

  /**
   * Gets the sound for a text.
   *
   * Piper cannot change its pitch. But a recording that is played faster sounds higher. So for a higher pitch we ask
   * Piper to speak slower by the same amount and play the result faster: the pace comes out as the user has set it.
   */
  private async fetchSound(text: string, { voice, speed, pitch }: VoiceSettings): Promise<AudioBuffer> {
    const response = await fetch('/api/speech', {
      method: 'POST',
      body: JSON.stringify({ text, voice, speed: speed / pitch }),
      signal: this.requests.signal,
    });
    if (!response.ok) throw new Error((await response.json()).error);
    return this.openAudio().decodeAudioData(await response.arrayBuffer());
  }

  /** Creates the way that the sound takes: piece -> meter -> small delay -> loudspeaker. */
  private openAudio(): AudioContext {
    if (!this.audio) {
      this.audio = new AudioContext();
      this.meter = this.audio.createAnalyser();
      this.meter.fftSize = 1024;
      const delay = this.audio.createDelay(0.2);
      delay.delayTime.value = HEAD_START;
      this.meter.connect(delay).connect(this.audio.destination);
    }
    return this.audio;
  }
}
