/**
 * Follows the voice while Ray speaks: how loud is it now, and which sentence is it in?
 *
 * The voice only tells us how long a whole piece of text takes. To find the current sentence we estimate how long each
 * letter takes: vowels are long, other letters shorter, and a full stop is a pause. That is not exact, but close
 * enough for a face.
 */
import { limit } from './grid.ts';
import { moodOf, type Mood } from './moods.ts';

/** What Ray needs to know about a piece of speech that has just begun to play. */
export interface Speech {
  text: string;
  /** Measures the sound of the voice. */
  meter: AnalyserNode;
  audio: AudioContext;
  /** How long this piece takes. */
  seconds: number;
}

/** A sentence with its mood, and the time at which it ends, as a part of the whole piece (0 to 1). */
interface TimedMood {
  mood: Mood;
  endsAt: number;
}

export class VoiceFollower {
  private readonly speech: Speech;
  private readonly startedAt: number;
  private readonly moods: TimedMood[];
  private readonly samples: Float32Array<ArrayBuffer>;

  constructor(speech: Speech) {
    this.speech = speech;
    this.startedAt = speech.audio.currentTime;
    this.moods = timeMoods(speech.text);
    this.samples = new Float32Array(speech.meter.fftSize);
  }

  /** How loud the voice is now, from 0 to 1. */
  loudness(): number {
    this.speech.meter.getFloatTimeDomainData(this.samples);
    const energy = this.samples.reduce((sum, value) => sum + value * value, 0) / this.samples.length;
    // Speech usually measures 0.02 to 0.2. Anything below 0.012 is only noise.
    return limit((Math.sqrt(energy) - 0.012) / 0.14, 0, 1);
  }

  /** The mood of the sentence that is spoken now, or nothing after the last one. */
  mood(): Mood | undefined {
    const part = (this.speech.audio.currentTime - this.startedAt) / this.speech.seconds;
    return this.moods.find(({ endsAt }) => part < endsAt)?.mood;
  }
}

/** Splits a text into sentences, with the mood and the estimated end of each. */
export function timeMoods(text: string): TimedMood[] {
  const moods: TimedMood[] = [];
  let seconds = 0;
  let sentence = '';
  const finishSentence = () => {
    moods.push({ mood: moodOf(sentence.trim()), endsAt: seconds });
    sentence = '';
  };
  for (const letter of text) {
    sentence += letter;
    seconds += secondsFor(letter);
    if (/[.!?\n]/.test(letter)) finishSentence();
  }
  if (sentence) finishSentence();
  return moods.map(({ mood, endsAt }) => ({ mood, endsAt: endsAt / seconds }));
}

/** About how long a voice needs for a letter. */
function secondsFor(letter: string): number {
  if (/[aeiouy]/i.test(letter)) return 0.085;
  if (/[a-z0-9]/i.test(letter)) return 0.06;
  if (/[.!?]/.test(letter)) return 0.42;
  if (/[,;:]/.test(letter)) return 0.22;
  return 0.04;
}
