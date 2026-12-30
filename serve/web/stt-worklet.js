// serve/web/stt-worklet.js - gives the microphone's sound to app-03-stt.js for live text (LiveText), 8 ms at a time.
"use strict";

registerProcessor("ray-stt-tap", class extends AudioWorkletProcessor {
  process(inputs) {
    const sound = inputs[0][0];                       // the first channel; none before the microphone is connected
    if (sound) this.port.postMessage(sound.slice());
    return true;
  }
});
