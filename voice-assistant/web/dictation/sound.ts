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
