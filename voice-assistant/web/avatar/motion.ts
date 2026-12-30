/**
 * Moves Ray: works out his pose for every moment.
 *
 * `step` runs 60 times a second (ray.ts sees to that). It collects what everybody wants from him (the voice, his mood, his habits, what he
 * holds) and lets springs pull his pose there. Nothing jumps, and nothing is ever completely still.
 *
 * He speaks with his whole body and hardly with his mouth. Earlier versions moved the mouth with every sound, and that
 * looked eerie. Now it only opens on the strongest syllables.
 */
import { CocoaBreaks } from './cocoa.ts';
import { VoiceFollower, type Speech } from './follow-voice.ts';
import { sleepLetters, steam, forLightPage, visibleDots } from './floating.ts';
import { limit } from './grid.ts';
import { Habits, type HabitSigns } from './habits.ts';
import { EXPRESSIONS, expressionFor, type Expression, type Mood } from './moods.ts';
import { calmPose, Springs, type Face, type FloatingDot, type Pose } from './pose.ts';
import { sleepingPose, wakingPose } from './sleep.ts';
import { WorkRounds } from './work/choose.ts';

/** What Ray is doing. */
export type Mode = 'idle' | 'listening' | 'thinking' | 'speaking' | 'goodbye' | 'leaving' | 'sleeping' | 'waking';

/** A mood stays for at least this long, so that his face does not change with every short sentence. */
const MOOD_LASTS_MS = 2000;

/** One question mark rises and fades in this time. */
const QUESTION_MARK_SECONDS = 2.6;

/** The user has asked for less movement in the system settings: no surprises, then. */
const wantsLessMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

export class Motion {
  readonly pose: Pose = calmPose();
  readonly cocoa = new CocoaBreaks();
  readonly work = new WorkRounds();
  mode: Mode = 'idle';
  /** What he does after waking up. */
  willThink = true;

  private readonly onAwake: () => void;
  private readonly springs = new Springs();
  private readonly habits = new Habits();
  private voice: VoiceFollower | null = null;
  /** The loudness of the voice, smoothed. */
  private loudness = 0;
  private mood: Mood = 'neutral';
  private moodSince = 0;
  private expression: Expression = expressionFor('neutral');
  private thinkingSince = 0;
  private asleepSince = 0;
  private wakingSince = 0;
  /** When the first "z" of his sleep rose. */
  private sleepLettersSince = 0;

  constructor(onAwake: () => void) {
    this.onAwake = onAwake;
  }

  /** He appears. Awake, he arrives a little stretched and then settles, like after a small jump. */
  appear(now: number, awake: boolean): void {
    Object.assign(this.pose, calmPose());
    if (awake) {
      const height = 1.06;
      Object.assign(this.pose, { headDown: -1.2, headHeight: height, headWidth: 1 / height, leftEar: 0.4, rightEar: 0.4 });
    }
    this.setMood('neutral', 0);
    this.habits.reset(now);
  }

  // --- what he should do now ---

  think(now: number): void {
    this.mode = 'thinking';
    this.thinkingSince = now;
    this.expression = expressionFor('neutral');
    this.cocoa.plan(now, !wantsLessMotion());
  }

  speak(speech: Speech): void {
    this.mode = 'speaking';
    this.voice = new VoiceFollower(speech);
  }

  listen(now: number): void {
    this.mode = 'listening';
    this.setMood('curious', now);
  }

  /** Happy eyes and a small nod. This is the only time that a mood is shown at full strength. */
  sayGoodbye(now: number): void {
    this.mode = 'goodbye';
    this.mood = 'warm';
    this.expression = EXPRESSIONS.warm;
    this.habits.nod(now);
  }

  leave(): void {
    this.mode = 'leaving';
    this.expression = expressionFor('neutral');
  }

  /** `immediately`: he is asleep already when we first see him. */
  fallAsleep(now: number, immediately: boolean): void {
    this.mode = 'sleeping';
    this.asleepSince = immediately ? -Infinity : now;
    this.sleepLettersSince = now - 600;
  }

  wakeUp(now: number): void {
    this.mode = 'waking';
    this.wakingSince = now;
    this.sleepLettersSince ||= now - 1800;
  }

  /** Puts down what he holds and stops listening to the voice. Everything new begins with this. */
  interrupt(now: number): void {
    this.voice = null;
    this.cocoa.cancel(now);
    this.work.cancel();
    Object.assign(this.pose, { curl: 0, asleep: false, yawn: 0 });
  }

  /** Somebody has touched him while he sleeps. */
  twitch(now: number): void {
    this.habits.twitch(now);
  }

  // --- one moment ---

  step(now: number): void {
    const loudness = this.followVoice(now);
    // The smoothed loudness rises quickly and falls slowly, like a real body that follows a voice.
    this.loudness += (loudness - this.loudness) * (loudness > this.loudness ? 0.3 : 0.1);

    const signs = this.habits.step(this.loudness, now);
    this.pose.blink = signs.blink;
    this.pose.breath = Math.sin(((now / 1000) * Math.PI * 2) / 4.2); // one breath takes 4.2 seconds

    if (this.mode === 'sleeping') return sleepingPose(this.pose, (now - this.asleepSince) / 1000, signs);
    if (this.mode === 'waking') {
      if (wakingPose(this.pose, (now - this.wakingSince) / 1000, this.willThink)) return;
      this.onAwake(); // this chooses the next mode
      if (!this.willThink) return;
      this.pose.pawAtChin = 1; // the yawn has left it there
      this.springs.rest('pawAtChin');
    }

    this.chooseOccupation(now);
    const face = this.holdThings(now);
    this.moveSmoothly(face, signs, now);
  }

  /** Reads the voice: returns its loudness, and changes his mood with the sentence. */
  private followVoice(now: number): number {
    if (this.mode !== 'speaking' || !this.voice) return 0;
    const mood = this.voice.mood();
    if (mood && mood !== this.mood && now - this.moodSince >= MOOD_LASTS_MS) this.setMood(mood, now);
    return this.voice.loudness();
  }

  private setMood(mood: Mood, now: number): void {
    this.mood = mood;
    this.moodSince = now;
    this.expression = expressionFor(mood);
  }

  /** While he thinks: is it time for a control panel, a round of work, or a cocoa break? */
  private chooseOccupation(now: number): void {
    const { cocoa, work } = this;
    const mayPlay = !wantsLessMotion();
    if (this.mode !== 'thinking') {
      work.stop();
    } else if (mayPlay && work.panelIsDue) {
      cocoa.putAway(now);
      work.startPanel(now);
    } else if (mayPlay && !cocoa.running && work.roundIsDue(now)) {
      work.startRound(now);
    }
    work.step(now);
    if (this.mode === 'thinking' && !work.running && cocoa.isDue(now)) cocoa.start(now);
    cocoa.step(now);
  }

  /** Puts the mug or the work into his paws. Returns the face that goes with it. */
  private holdThings(now: number): Face | null {
    const { pose, cocoa, work } = this;
    pose.props = work.frame;
    if (cocoa.frame) {
      pose.mug = cocoa.frame.mug;
      pose.leftPaw = cocoa.frame.leftPaw;
      pose.rightPaw = cocoa.frame.rightPaw;
      return cocoa.frame.face;
    }
    if (cocoa.isPuttingAway) {
      pose.mug = cocoa.shrinkingMug(now);
      pose.leftPaw = pose.rightPaw = null;
      return null;
    }
    pose.mug = null;
    pose.leftPaw = work.frame?.leftPaw ?? null;
    pose.rightPaw = work.frame?.rightPaw ?? null;
    return work.frame?.face ?? null;
  }

  /** Lets the springs pull his pose to where it should be. */
  private moveSmoothly(face: Face | null, signs: HabitSigns, now: number): void {
    const { pose, springs, loudness } = this;
    const { emphasis } = signs;
    const thinking = this.mode === 'thinking';
    const speaking = this.mode === 'speaking';
    const goal = this.goalFor(face, now);

    pose.tongue = face?.tongue ?? 0;
    springs.pull(pose, 'pawAtChin', thinking ? 1 : 0, 0.08, 0.75);

    // Loud sounds press his head down a little. It gets wider by as much as it loses in height, as a soft ball would.
    springs.pull(pose, 'headHeight', 1 - 0.035 * loudness, 0.25, 0.62);
    pose.headWidth = 1 / pose.headHeight;
    springs.pull(pose, 'headDown', 0.7 * emphasis + 0.55 * signs.settle + (face?.headDown ?? 0), 0.14, 0.74);

    // His face changes slowly. The head follows the tilt of his mood, and the ears come last.
    springs.pull(pose, 'eyes', goal.eyes, 0.05, 0.8);
    springs.pull(pose, 'happy', goal.happy + (speaking ? 0.25 * emphasis : 0), 0.05, 0.8);
    springs.pull(pose, 'tilt', goal.tilt, 0.05, 0.8);
    if (face?.eyes) springs.pull(pose, 'eyes', face.eyes, 0.2, 0.65); // a surprise is quick
    springs.pull(pose, 'glow', face?.glow ?? 0, 0.05, 0.8);
    springs.pull(pose, 'headTurn', pose.tilt, 0.06, 0.8);
    springs.pull(pose, 'ears', goal.ears, 0.04, 0.82);

    // The two ears never do exactly the same.
    const wiggle = face?.wiggle ?? 0;
    const left = 0.18 * emphasis + 0.5 * signs.leftEar + 0.5 * Math.max(0, wiggle);
    const right = 0.25 * emphasis + (thinking ? 0.2 : 0) + 0.5 * signs.rightEar + 0.5 * Math.max(0, -wiggle);
    springs.pull(pose, 'leftEar', left, 0.18, 0.68);
    springs.pull(pose, 'rightEar', right, 0.18, 0.68);

    springs.pull(pose, 'tail', 0.1 * Math.sin(now / 1600) - 0.12 * signs.tail, 0.05, 0.85);
    springs.pull(pose, 'lookX', goal.lookX + signs.glance.x, 0.08, 0.8);
    springs.pull(pose, 'lookY', goal.lookY + signs.glance.y, 0.08, 0.8);

    const strongSyllable = speaking && loudness > 0.8;
    springs.pull(pose, 'mouth', strongSyllable ? 0.4 + 0.6 * emphasis : (face?.mouth ?? 0), 0.3, 0.6);
  }

  /** The expression he is moving towards. */
  private goalFor(face: Face | null, now: number): Expression {
    if (face) return { ...expressionFor('neutral'), ears: 0.15, ...face };
    if (this.mode !== 'thinking') return this.expression;
    // Thinking: he looks up and to the side, and his eyes and head wander slowly.
    const seconds = (now - this.thinkingSince) / 1000;
    return {
      ...this.expression,
      lookX: 0.7 + 0.25 * Math.sin(seconds / 2.4),
      lookY: -0.75,
      tilt: -0.06 + 0.03 * Math.sin(seconds / 3.1),
    };
  }

  // --- what floats around him ---

  floatingDots(now: number, onLightPage: boolean): FloatingDot[] {
    const { mug } = this.pose;
    const { frame } = this.cocoa;
    const work = this.work.frame?.floating ?? [];
    return visibleDots([
      ...sleepLetters(now, this.sleepLettersSince, this.sleepLettersStrength(now), onLightPage),
      ...(mug ? steam(mug, now, frame?.wind ?? 0, frame?.puff ?? 0, onLightPage) : []),
      ...(onLightPage ? forLightPage(work) : work),
    ]);
  }

  /** The "z" appear when he is nearly asleep, and fade when he wakes up. */
  private sleepLettersStrength(now: number): number {
    if (this.mode === 'sleeping') return limit(((now - this.asleepSince) / 1000 - 0.7) / 0.3, 0, 1);
    if (this.mode === 'waking') return Math.max(0, 1 - (now - this.wakingSince) / 900);
    return 0;
  }

  /** The question mark beside his head: how far it has risen, from 0 to 1. Null when there is none. */
  questionMark(now: number): number | null {
    const { cocoa } = this;
    if (this.mode !== 'thinking' || this.pose.pawAtChin <= 0.5 || this.work.frame) return null;
    if (cocoa.frame ? !cocoa.frame.ponders : cocoa.isPuttingAway) return null;
    return (((now - this.thinkingSince) / 1000) % QUESTION_MARK_SECONDS) / QUESTION_MARK_SECONDS;
  }
}
