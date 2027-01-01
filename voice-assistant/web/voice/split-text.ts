/**
 * Cuts a long text into pieces that can be spoken one after the other.
 *
 * Turning text into sound takes time. With short pieces the first one plays while the next is being made, so the voice
 * begins quickly and never has to wait. We cut where a speaker would breathe: after sentences, else after commas, and
 * between two words only when nothing else is left.
 */

/** The longest piece, in letters: about 15 seconds of speech. */
const LONGEST = 240;

/** Stands in for a full stop that does not end a sentence. This character never appears in normal text. */
const HIDDEN_STOP = '\u2024';

export function splitForSpeech(text: string, longest = LONGEST): string[] {
  const whole = text.trim();
  if (!whole) return [];
  if (whole.length <= longest) return [whole];

  // "e.g. this" and "3.5" contain full stops that do not end a sentence. Hide them while we cut.
  const hidden = whole
    .replace(/\b(e\.g\.|i\.e\.|vs\.|dr\.|mr\.|mrs\.|ms\.)/gi, (word) => word.replaceAll('.', HIDDEN_STOP))
    .replace(/(\d+)\.(\d+)/g, `$1${HIDDEN_STOP}$2`);
  const sentences = hidden.split(/(?<=[.!?;\n])\s+/).map((sentence) => sentence.replaceAll(HIDDEN_STOP, '.').trim());

  const pieces: string[] = [];
  for (const sentence of sentences.filter(Boolean)) {
    if (sentence.length <= longest) {
      addTo(pieces, sentence, longest);
    } else {
      pieces.push(...splitSentence(sentence, longest));
    }
  }
  return pieces;
}

/** Adds a sentence to the last piece if it still fits, so that short sentences are spoken together. */
function addTo(pieces: string[], sentence: string, longest: number): void {
  const last = pieces.at(-1);
  if (last !== undefined && last.length + 1 + sentence.length <= longest) pieces[pieces.length - 1] = `${last} ${sentence}`;
  else pieces.push(sentence);
}

/** Cuts one very long sentence at its commas and dashes. A part that is still too long is cut between words. */
function splitSentence(sentence: string, longest: number): string[] {
  const parts = sentence.split(/(?<=[,:\-–—])\s+/);
  return fill(parts, longest, (part) => fill(part.split(/\s+/), longest, (word) => cutWord(word, longest)));
}

/** Cuts something that has no gap at all, such as a very long number, or Chinese text. */
function cutWord(word: string, longest: number): string[] {
  return word.match(new RegExp(`.{1,${longest}}`, 'gsu')) ?? [];
}

/** Puts parts together until a piece is full. `cut` divides a part that is too long all by itself. */
function fill(parts: string[], longest: number, cut: (part: string) => string[]): string[] {
  const pieces: string[] = [];
  let current = '';
  for (const part of parts.filter(Boolean)) {
    const longer = `${current} ${part}`.trim();
    if (longer.length <= longest) {
      current = longer;
      continue;
    }
    if (current) pieces.push(current);
    const smaller = part.length > longest ? cut(part) : [part];
    current = smaller.pop() ?? '';
    pieces.push(...smaller);
  }
  if (current) pieces.push(current);
  return pieces;
}
