/**
 * Decides what to say while an answer is still being written.
 *
 * The model writes a few letters at a time. Waiting for the whole answer would mean a long silence, and speaking every
 * few letters would sound chopped. So this class collects the letters and hands out whole sentences.
 *
 * An assistant that uses tools makes this harder. It writes short notes in between: "Let me check the printer", then
 * a tool runs, then "Now I'll look at the log", and so on. Hearing one such note is pleasant. Hearing twenty is not.
 * Therefore:
 *
 * - only the first sentence of a note is spoken;
 * - at most one note is spoken every 15 seconds;
 * - the real answer is always spoken in full.
 *
 * We only know that a text was a note when a tool runs after it. This is why `drop` exists: it takes back sentences
 * that are waiting to be spoken.
 *
 * This class knows nothing about sound, which makes it easy to test.
 */

export interface SentenceStreamOptions {
  /** Say this next. */
  say: (sentence: string) => void;
  /** Of the sentences handed out since the last tool, keep only the first `count`, unless they were already spoken. */
  drop: (count: number) => void;
  /** The time in milliseconds. The tests bring their own clock. */
  now?: () => number;
}

/** Shorter sentences wait for the next one: starting the voice for a lone "Okay." is not worth it. */
const SHORTEST = 40;
/** The first sentence may be shorter, because somebody is waiting to hear something. */
const SHORTEST_FIRST = 24;
/** The least time between two spoken notes. */
const TIME_BETWEEN_NOTES_MS = 15_000;

/** The end of a sentence (with closing quotes or brackets, and more text behind it), or an empty line. */
const SENTENCE_END = /([.!?]["')\]]*)(\s)|(\n\s*\n)/g;
/** A full stop after one of these does not end a sentence. */
const ABBREVIATION = /\b(e\.g|i\.e|vs|dr|mr|mrs|ms|etc|approx)\.$/i;

export class SentenceStream {
  private readonly say: (sentence: string) => void;
  private readonly drop: (count: number) => void;
  private readonly now: () => number;

  /** Text that is not a complete sentence yet. */
  private unfinished = '';
  /** Complete sentences that wait, because a note was spoken only a moment ago. */
  private held: string[] = [];
  /** How many sentences were handed out since the last tool. */
  private saidSinceTool = 0;
  private lastNoteAt = -Infinity;
  private ended = false;

  constructor(options: SentenceStreamOptions) {
    this.say = options.say;
    this.drop = options.drop;
    this.now = options.now ?? (() => performance.now());
  }

  /** The model has written more. */
  add(text: string): void {
    if (this.ended || !text) return;
    this.unfinished += text;
    this.collect(false);
    if (this.maySpeak()) this.release();
  }

  /** A tool is running now, so the text before it was only a note. */
  tool(): void {
    if (this.ended) return;
    if (this.saidSinceTool === 0) {
      // A note often ends right before the tool, without any text behind its full stop. It is complete now.
      const note = this.unfinished.trim();
      if (note) this.held.push(note);
      if (this.maySpeak()) this.release();
    }
    if (this.saidSinceTool > 0) {
      this.drop(1);
      this.lastNoteAt = this.now();
    }
    this.unfinished = '';
    this.held = [];
    this.saidSinceTool = 0;
  }

  /** The model has finished: everything that is left belongs to the answer. */
  end(): void {
    if (this.ended) return;
    this.collect(true);
    this.release();
    this.ended = true;
  }

  /** Call this now and then: held sentences may be spoken once enough time has passed, even if no new text comes. */
  tick(): void {
    if (!this.ended && this.held.length > 0 && this.maySpeak()) this.release();
  }

  /** Whether enough time has passed since the last note. */
  private maySpeak(): boolean {
    return this.now() - this.lastNoteAt >= TIME_BETWEEN_NOTES_MS;
  }

  /** Moves complete sentences from the unfinished text to the waiting ones. */
  private collect(everything: boolean): void {
    for (let sentence = this.takeSentence(); sentence; sentence = this.takeSentence()) this.held.push(sentence);
    if (everything && this.unfinished.trim()) {
      this.held.push(this.unfinished.trim());
      this.unfinished = '';
    }
  }

  /** Hands out the waiting sentences. */
  private release(): void {
    for (const sentence of this.held) {
      this.say(sentence);
      this.saidSinceTool += 1;
    }
    this.held = [];
  }

  /** Takes the first complete sentence out of the unfinished text. Empty when there is none yet. */
  private takeSentence(): string {
    const shortest = this.saidSinceTool + this.held.length === 0 ? SHORTEST_FIRST : SHORTEST;
    for (const match of this.unfinished.matchAll(SENTENCE_END)) {
      const mark = match[1]; // the full stop and what belongs to it, or nothing for an empty line
      const end = match.index + (mark ?? match[0]).length;
      const sentence = this.unfinished.slice(0, end);
      const rest = this.unfinished.slice(end);

      const insideCode = sentence.split('```').length % 2 === 0; // an odd number of marks: the block is still open
      const insideThoughts = sentence.lastIndexOf('<think>') > sentence.lastIndexOf('</think>'); // they stay private
      const abbreviation = mark && ABBREVIATION.test(sentence);
      const insideNumber = mark && /\d\.$/.test(sentence) && /^\s*\d/.test(rest); // "3. 5"
      const listNumber = mark && /\n\s*\d+\.$/.test(sentence); // "You need:\n1. Milk": its text is still to come
      if (insideCode || insideThoughts || abbreviation || insideNumber || listNumber) continue;
      if (sentence.trim().length < shortest) continue;

      this.unfinished = rest;
      return sentence.trim();
    }
    return '';
  }
}
