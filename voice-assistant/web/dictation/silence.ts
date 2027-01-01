/**
 * Notices when somebody stops speaking, so that a dictation can end without touching anything.
 *
 * This does not need to understand speech. It measures how loud the microphone is, waits until it was loud once, and
 * then looks for a long quiet moment.
 */

/** Louder than this counts as speaking. The browser measures from 0 to 255; a quiet room stays below 6. */
const SPEAKING = 6;

/** So much silence ends the dictation. People often think for two seconds in the middle of a sentence. */
export const END_AFTER_MS = 3200;

/** How often the loudness is measured. */
const MEASURE_EVERY_MS = 150;

/** The decision, separate from the microphone so that it can be tested. */
export class SilenceDetector {
  private speaking = false;
  private quietSince: number | null = null;

  /** Takes a measurement and says what has changed: speech began, a pause began, or it has been quiet for long. */
  measure(loudness: number, now: number): 'speech' | 'pause' | 'end' | null {
    if (loudness > SPEAKING) {
      const began = !this.speaking || this.quietSince !== null;
      this.speaking = true;
      this.quietSince = null;
      return began ? 'speech' : null;
    }
    if (!this.speaking) return null; // nobody has said anything yet: wait
    if (this.quietSince === null) {
      this.quietSince = now;
      return 'pause';
    }
    if (now - this.quietSince <= END_AFTER_MS) return null;
    this.speaking = false;
    this.quietSince = null;
    return 'end';
  }
}

/** Watches a microphone and reports the changes. Call the returned function to stop watching. */
export function watchForSilence(microphone: MediaStream, onChange: (change: 'speech' | 'pause' | 'end') => void): () => void {
  const audio = new AudioContext();
  void audio.resume(); // some browsers begin with the sound switched off
  const meter = audio.createAnalyser();
  meter.fftSize = 512;
  meter.smoothingTimeConstant = 0.3; // a little smoothing, so that a short click does not count as speech
  audio.createMediaStreamSource(microphone).connect(meter);

  const pitches = new Uint8Array(meter.frequencyBinCount);
  const detector = new SilenceDetector();
  const timer = setInterval(() => {
    meter.getByteFrequencyData(pitches); // how strong each pitch is, from 0 to 255
    const loudness = pitches.reduce((sum, strength) => sum + strength, 0) / pitches.length;
    const change = detector.measure(loudness, performance.now());
    if (change) onChange(change);
  }, MEASURE_EVERY_MS);

  return () => {
    clearInterval(timer);
    void audio.close();
  };
}
