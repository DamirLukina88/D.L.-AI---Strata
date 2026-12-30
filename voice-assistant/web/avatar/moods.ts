/**
 * Ray's moods, and how he chooses one.
 *
 * While he speaks, every sentence gets a mood from a few simple rules: an apology makes him worried, a question makes
 * him curious. No language model is asked. That would take too long, and simple rules are right often enough.
 */

export type Mood = 'neutral' | 'happy' | 'excited' | 'surprised' | 'curious' | 'thinking' | 'concerned' | 'warm';

/** What a mood does to his face. The meaning of the numbers is explained in pose.ts. */
export interface Expression {
  eyes: number;
  happy: number;
  ears: number;
  tilt: number;
  lookX: number;
  lookY: number;
}

export const EXPRESSIONS: Record<Mood, Expression> = {
  neutral: { eyes: 1, happy: 0.1, ears: 0, tilt: 0, lookX: 0, lookY: 0 },
  happy: { eyes: 1, happy: 0.6, ears: 0.3, tilt: 0, lookX: 0, lookY: 0 },
  excited: { eyes: 1.12, happy: 0.35, ears: 0.6, tilt: 0, lookX: 0, lookY: -0.2 },
  surprised: { eyes: 1.25, happy: 0, ears: 0.8, tilt: 0, lookX: 0, lookY: -0.2 },
  curious: { eyes: 1.06, happy: 0.05, ears: 0.3, tilt: 0.09, lookX: 0.4, lookY: -0.2 },
  thinking: { eyes: 0.95, happy: 0, ears: 0.1, tilt: -0.05, lookX: -0.6, lookY: -0.6 },
  concerned: { eyes: 0.92, happy: 0, ears: -0.6, tilt: 0, lookX: 0, lookY: 0.4 },
  /** Only for his goodbye. */
  warm: { eyes: 1, happy: 1, ears: 0.2, tilt: 0, lookX: 0, lookY: 0.1 },
};

/** The first rule that fits decides, so bad news comes first: "Great, but the build failed" is not a happy sentence. */
const RULES: Array<[Mood, RegExp]> = [
  ['concerned', /\b(error|errors|fail|fails|failed|failing|sorry|unfortunately|can't|cannot|couldn't|won't|warning|problem|broken|crash(ed)?|denied|refused|missing|lost|wrong|issue)\b/i],
  ['surprised', /\b(wow|whoa|huh)\b|\boh\b.*!/i],
  ['excited', /!\s*$/],
  ['curious', /\?\s*$/],
  ['happy', /\b(done|great|success(ful(ly)?)?|works|worked|fixed|passed|ready|nice|glad|perfect|thanks|thank you|hello|hi|hey|awesome|welcome)\b|[😊🎉✅🙂]/iu],
  ['thinking', /\b(maybe|perhaps|let me|hmm|probably|might|not sure|i think|wonder)\b/i],
];

/** The mood of a sentence. */
export function moodOf(sentence: string): Mood {
  return RULES.find(([, rule]) => rule.test(sentence))?.[0] ?? 'neutral';
}

/** Moods are shown at this strength. At full strength he looked like a cartoon. */
const STRENGTH = 0.6;

/** The expression for a mood, softened. */
export function expressionFor(mood: Mood): Expression {
  const from = EXPRESSIONS.neutral;
  const to = EXPRESSIONS[mood];
  const soften = (part: keyof Expression) => from[part] + (to[part] - from[part]) * STRENGTH;
  return {
    eyes: soften('eyes'), happy: soften('happy'), ears: soften('ears'),
    tilt: soften('tilt'), lookX: soften('lookX'), lookY: soften('lookY'),
  };
}
