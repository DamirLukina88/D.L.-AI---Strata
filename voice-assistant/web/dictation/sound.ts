/**
 * Small helpers for sound.
 *
 * Inside the page, sound is a list of numbers from -1 to 1. The server wants it as 16-bit numbers, two bytes each,
 * which is also how a WAV file stores it.
 */

/** Samples per second. The speech models were trained on this rate. */
export const SAMPLES_PER_SECOND = 16_000;

/** Joins pieces of sound into one row of 16-bit numbers. */
export function to16Bit(pieces: Float32Array[]): ArrayBuffer {
  const samples = pieces.reduce((sum, piece) => sum + piece.length, 0);
  const result = new DataView(new ArrayBuffer(samples * 2));
  let place = 0;
  for (const piece of pieces) {
    for (const value of piece) {
      const limited = Math.max(-1, Math.min(1, value)); // a loud sound can go beyond 1, and would wrap around
      result.setInt16(place, limited * 32767, true);
      place += 2;
    }
  }
  return result.buffer;
}

/**
 * Changes the sound of a microphone to the 16,000 samples per second that the recognizer wants, piece by piece.
 *
 * Only older versions of Firefox need this, other browsers do it themselves (see dictation.ts). Simply taking every third
 * sample of 48,000 would be wrong. Tones that are too high for 16,000 samples do not disappear that way: they come back as lower
 * tones that nobody has made. So every new sample is a mean of the samples around it, with weights that keep speech and
 * hold back those high tones. This is called a "windowed sinc" filter.
 */
export class RateConverter {
  /** So many original samples become one new sample. */
  private readonly step: number;
  /** The highest tone we keep. 1 would be the highest one that the original samples can hold. */
  private readonly highest: number;
  /** How far we look to each side, in original samples. */
  private readonly reach: number;
  /** The weights for each place between two original samples. These places repeat, so we work them out only once. */
  private readonly weights = new Map<number, Float32Array>();
  /** The original samples that later ones still need. */
  private recent = new Float32Array(0);
  /** Where the next new sample lies, counted in `recent`. */
  private place = 0;

  constructor(samplesPerSecond: number) {
    this.step = samplesPerSecond / SAMPLES_PER_SECOND;
    this.highest = 0.94 * Math.min(1, 1 / this.step); // a little lower than possible, because no filter is perfect
    this.reach = Math.ceil(16 / this.highest); // farther makes the filter sharper, and costs more time
  }

  /** Takes the next piece of the original sound, and returns all new samples that can be worked out by now. */
  convert(sound: Float32Array): Float32Array {
    const all = new Float32Array(this.recent.length + sound.length);
    all.set(this.recent);
    all.set(sound, this.recent.length);

    const result: number[] = [];
    for (; this.place + this.reach < all.length; this.place += this.step) result.push(this.sampleAt(all));

    const done = Math.max(0, Math.floor(this.place) - this.reach); // nobody will look at these again
    this.recent = all.slice(done);
    this.place -= done;
    return Float32Array.from(result);
  }

  /** The new sample at the current place. */
  private sampleAt(sound: Float32Array): number {
    const before = Math.floor(this.place);
    const weights = this.weightsFor(this.place - before);
    let sample = 0;
    for (let n = 0; n < weights.length; n++) {
      const original = sound[before - this.reach + 1 + n] ?? 0; // before the very first sample, there was silence
      sample += weights[n]! * original;
    }
    return sample;
  }

  /** The weights for a place that lies this far (0 to 1) behind an original sample. Together they make 1. */
  private weightsFor(fraction: number): Float32Array {
    const name = Math.round(fraction * 1000);
    const known = this.weights.get(name);
    if (known) return known;
    const raw = Array.from({ length: 2 * this.reach }, (_, n) => this.weightAt(n - this.reach + 1 - fraction));
    const sum = raw.reduce((total, weight) => total + weight, 0);
    const weights = Float32Array.from(raw, (weight) => weight / sum);
    this.weights.set(name, weights);
    return weights;
  }

  /** How much an original sample counts that is this far away: a wave that fades to nothing at the end of our reach. */
  private weightAt(distance: number): number {
    const angle = Math.PI * this.highest * distance;
    const wave = angle === 0 ? 1 : Math.sin(angle) / angle;
    return wave * (0.5 + 0.5 * Math.cos((Math.PI * distance) / this.reach));
  }
}

/** Puts a WAV header in front of 16-bit sound. The recognizer then knows what it gets. */
export function toWav(sound: ArrayBuffer): Blob {
  const header = new DataView(new ArrayBuffer(44));
  const text = (place: number, letters: string) =>
    [...letters].forEach((letter, n) => header.setUint8(place + n, letter.charCodeAt(0)));

  text(0, 'RIFF');
  header.setUint32(4, 36 + sound.byteLength, true); // the size of everything that follows
  text(8, 'WAVE');
  text(12, 'fmt ');
  header.setUint32(16, 16, true); // the size of this block
  header.setUint16(20, 1, true); // plain sound, not compressed
  header.setUint16(22, 1, true); // one channel
  header.setUint32(24, SAMPLES_PER_SECOND, true);
  header.setUint32(28, SAMPLES_PER_SECOND * 2, true); // bytes per second
  header.setUint16(32, 2, true); // bytes per sample
  header.setUint16(34, 16, true); // bits per sample
  text(36, 'data');
  header.setUint32(40, sound.byteLength, true);
  return new Blob([header, sound], { type: 'audio/wav' });
}
