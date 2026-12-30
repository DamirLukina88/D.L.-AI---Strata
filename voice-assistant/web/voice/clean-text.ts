/**
 * Turns written text into text that sounds right when it is read aloud.
 *
 * A model writes for the eye: headings, bold words, links, code, symbols. Read aloud as it is, that becomes "asterisk
 * asterisk important asterisk asterisk". So we take the decoration away, leave out what makes no sense to hear, and
 * write symbols as words: "21 °C" becomes "21 degrees Celsius".
 *
 * The order matters. For example, a dollar sign in front of a number is money and must be found before we treat
 * dollar signs as the marks around a formula.
 */

type Rule = [find: RegExp, replaceWith: string];

/** What the listener hears instead of a block of code. */
const CODE = ' [Code block omitted.] ';

const RULES: Rule[] = [
  // The model's private thoughts, also when they are not finished yet.
  [/<think>[\s\S]*?<\/think>/gi, ''],
  [/<think>[\s\S]*$/gi, ''],

  // Blocks of code, also when the end is still missing.
  [/(?:^|\n)```[^\n`]*\n[\s\S]*?(?:^|\n)```[ \t]*(?:\n|$)/g, CODE],
  [/(?:^|\n)```[^\n`]*\n[\s\S]*$/g, CODE],

  // Markdown: headings, bold and italic, quotes, lists, inline code, links, lines.
  [/^#{1,6}\s+/gm, ''],
  [/[*_]{1,3}([^*_]+)[*_]{1,3}/g, '$1'],
  [/^>\s*/gm, ''],
  [/^[\s]*[-*+]\s+/gm, ''],
  [/^[\s]*\d+\.\s+/gm, ''],
  [/`([^`]+)`/g, '$1'],
  [/\[([^\]]+)\]\([^)]+\)/g, '$1'], // [the label](address) -> the label
  [/https?:\/\/[^\s]+/g, 'link'], // nobody wants to hear an address letter by letter
  [/^[-*_]{3,}\s*$/gm, ''],
  [/<[a-zA-Z/][^>]*>/g, ' '], // HTML

  // Money, percent, temperatures, "about".
  [/\$(\d+(?:\.\d+)?)/g, '$1 dollars'],
  [/(\d+)\s*%/g, '$1 percent'],
  [/%/g, ' percent '],
  [/(\d+)\s*°\s*C\b/gi, '$1 degrees Celsius'],
  [/(\d+)\s*°\s*F\b/gi, '$1 degrees Fahrenheit'],
  [/°/g, ' degrees '],
  [/~(\d+)/g, 'about $1'],

  // Symbols that have a name.
  [/&/g, ' and '],
  [/@([a-zA-Z0-9_]+)/g, 'at $1'],
  [/@/g, ' at '],
  [/->|→|=>|⇒/g, ', '],
  [/\s*\+\s*/g, ' plus '],
  [/\s*=\s*/g, ' equals '],

  // The dollar signs around a formula.
  [/\$\$([^$]+)\$\$/g, '$1'],
  [/\$([^$]+)\$/g, '$1'],

  // Emojis, then arrows, boxes, bullets and other drawn signs.
  [/[\p{Extended_Pictographic}\p{Emoji_Modifier}\uFE0E\uFE0F\u200D]+/gu, ''],
  [/[\u2190-\u21FF\u27F0-\u27FF\u2900-\u297F\u2500-\u25FF\u2600-\u26FF\u2B00-\u2BFF•★☆✓✔✕✖✗]/g, ' '],
  [/[~|^\\<>/#*_§©®™]/g, ' '],

  // A pause says more than the word "parenthesis", and the same goes for long dashes.
  [/\(([^)]+)\)/g, ', $1, '],
  [/\s*[\u2012\u2013\u2014\u2015\u2212]\s*/g, ', '],

  // Curly quotes and invisible characters, which some voices stumble over.
  [/[\u2018\u2019]/g, "'"],
  [/[\u201C\u201D]/g, '"'],
  [/\u2026/g, '...'],
  [/[\u200B-\u200D\uFEFF\u00AD]/g, ''],

  // Tidy up what the rules above have left behind.
  [/,\s*,+/g, ','],
  [/[ \t]+/g, ' '],
  [/\n\s*\n/g, '\n'],
];

/** The text as it should be spoken. It is empty when there is nothing to say. */
export function cleanForSpeech(text: string): string {
  return RULES.reduce((result, [find, replaceWith]) => result.replace(find, replaceWith), text).trim();
}
