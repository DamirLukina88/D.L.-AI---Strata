/**
 * Finds words in the conversation that may be names, so that dictation can spell them.
 *
 * Nobody can write "Mikrotik" correctly who has never seen it. But if the conversation is about it, the word is already on
 * the screen. We only collect candidates here. The recognizer then keeps the few that are in none of its dictionaries
 * (see `Models::expect_names` in recognizer/src/models.rs).
 */

/** Only the newest messages count: older ones are seldom what somebody talks about now. */
const MESSAGES = 12;
const LETTERS_OF_A_MESSAGE = 6000;
/** More candidates than this are not sent. */
const MOST = 40;

/** The candidates, oldest first and separated by spaces. */
export function namesIn(messages: string[]): string {
  const found: string[] = [];
  for (const message of messages.slice(-MESSAGES)) {
    const text = message.slice(-LETTERS_OF_A_MESSAGE);
    // whole words of 4 to 24 letters, and not parts of something like "my_Folder2"
    for (const match of text.matchAll(/(?<![\p{Letter}\p{Number}_])\p{Letter}{4,24}(?![\p{Letter}\p{Number}_])/gu)) {
      const word = match[0];
      const capitalInside = /^\p{Letter}+\p{Lu}/u.test(word); // "SolidCraft"
      // The first word of a sentence has a capital too, so a name needs a word or a comma in front of it.
      const insideSentence = /[\p{Letter}\p{Number},;)] $/u.test(text.slice(Math.max(0, match.index - 2), match.index));
      if (capitalInside || (/^\p{Lu}/u.test(word) && insideSentence)) found.push(word);
    }
  }
  const newestFirst = [...new Set(found.reverse())];
  return newestFirst.slice(0, MOST).reverse().join(' ');
}
