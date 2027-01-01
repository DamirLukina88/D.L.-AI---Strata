/**
 * Makes our dictation look like the browser's own speech recognition.
 *
 * Strata's app already has a microphone button. It works with anything that behaves like the browser's
 * `SpeechRecognition`: see `Recognizer` in Strata's app/host/src/lib/dictation.ts. This class behaves like that, so
 * Strata could use local dictation by creating a `LocalRecognizer` where the browser has nothing to offer. The button,
 * its states and its messages stay as they are.
 *
 * The demo page does not use this file. It is here to show how small the connection is.
 */
import { Dictation, type DictationProblem } from './dictation.ts';

interface Result {
  isFinal: boolean;
  [index: number]: { transcript: string };
}

/** The names that browsers use for our problems. */
const BROWSER_NAMES: Record<DictationProblem, string> = {
  'not-allowed': 'not-allowed',
  'no-microphone': 'audio-capture',
  'no-sound': 'no-speech',
  server: 'network',
};

export class LocalRecognizer {
  /** Part of the browser's interface. We always do both. */
  continuous = true;
  interimResults = true;
  /** "auto", or a language as browsers write it, such as "de-DE". */
  lang = 'auto';

  onstart: (() => void) | null = null;
  onspeechstart: (() => void) | null = null;
  onspeechend: (() => void) | null = null;
  onresult: ((event: { results: ArrayLike<Result> }) => void) | null = null;
  onerror: ((event: { error: string }) => void) | null = null;
  onend: (() => void) | null = null;

  private dictation: Dictation | null = null;
  /** The text we have reported last. */
  private reported = '';

  start(): void {
    this.dictation?.cancel();
    this.reported = '';
    const dictation = new Dictation({
      language: this.lang.split('-')[0]!.toLowerCase() || 'auto', // "de-DE" -> "de"
      stopOnSilence: false, // Strata has its own rule for silence
      onState: (state) => {
        if (state === 'listening') this.onstart?.();
        // Every dictation ends with this, whatever has happened. The last text or the error comes right before it. Only
        // when a new one has begun meanwhile, nobody wants to hear about the old one.
        if (state === 'finished') queueMicrotask(() => this.dictation === dictation && this.onend?.());
      },
      onSpeech: () => this.onspeechstart?.(),
      onPause: () => this.onspeechend?.(),
      onText: (text) => this.report(text, false),
      onFinished: (heard) => this.report(heard.text, true),
      onProblem: (problem) => this.onerror?.({ error: BROWSER_NAMES[problem] }),
    });
    this.dictation = dictation;
    void dictation.start();
  }

  stop(): void {
    void this.dictation?.stop();
  }

  abort(): void {
    this.dictation?.cancel();
  }

  /**
   * One result that always holds the whole text: browsers allow a result to be replaced.
   *
   * We only report news. Strata takes every report as a sign that somebody is still speaking, and would never stop.
   */
  private report(text: string, isFinal: boolean): void {
    if (!text || (text === this.reported && !isFinal)) return;
    this.reported = text;
    this.onresult?.({ results: [{ isFinal, 0: { transcript: text } }] });
  }
}
