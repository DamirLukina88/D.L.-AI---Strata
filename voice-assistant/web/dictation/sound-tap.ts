/**
 * Hands us the microphone's sound while it is being recorded, a few milliseconds at a time.
 *
 * Browsers run this small file in a thread of its own (an "audio worklet"), so that a busy page never loses any sound.
 * That thread knows some names that a normal page does not, and that is what the declarations below are for.
 */
declare class AudioWorkletProcessor {
  readonly port: MessagePort;
}
declare function registerProcessor(name: string, processor: new () => AudioWorkletProcessor): void;

registerProcessor(
  'sound-tap',
  class extends AudioWorkletProcessor {
    /** The browser calls this about 125 times a second with the newest sound. */
    process(inputs: Float32Array[][]): boolean {
      const sound = inputs[0]?.[0]; // the first channel of the first input, and nothing until the microphone is on
      // A copy, because the browser uses the same memory again for the next piece.
      if (sound) this.port.postMessage(sound.slice());
      return true; // "true" means: keep going
    }
  },
);
