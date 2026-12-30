/**
 * Ray's small habits: blinking, looking around, twitching an ear, and nodding on strong syllables.
 *
 * Each one is hardly noticed, but without them he would look like a statue between two sentences. They follow rules
 * that animators use. For example, people blink when a thought ends, and they like to look somewhere else during a
 * blink. Ray does the same after a sentence.
 */
import type { Point } from './grid.ts';

/** Louder than this is a strong syllable. The loudness goes from 0 to 1. */
const STRONG = 0.72;
/** Louder than this counts as speaking at all. */
const AUDIBLE = 0.08;
/** So long a pause means that a sentence is over. */
const PAUSE_MS = 280;

const LONG_AGO = -1e9;
const STRAIGHT: Point = { x: 0, y: 0 };

/** What his habits do at one moment. */
export interface HabitSigns {
  /** 0: eyes open, 1: closed. */
  blink: number;
  /** Where he looks, added to the direction that his mood asks for. */
  glance: Point;
  /** 1 right at a strong syllable, then fading quickly. */
  emphasis: number;
  /** 1 for a moment after a sentence: his head settles. */
  settle: number;
  /** The twitch of each ear, 0 to 1. */
  leftEar: number;
  rightEar: number;
  /** The same as `emphasis`, but a little later and slower. His tail follows his head this way. */
  tail: number;
}

export class Habits {
  private loudnessBefore = 0;
  private emphasisAt = LONG_AGO;
  private settleAt = LONG_AGO;
  private lastHeardAt = 0;
  private wasSpeaking = false;

  private blinkAt = LONG_AGO;
  private nextBlinkAt = 0;
  private glance = STRAIGHT;
  private nextGlance = STRAIGHT;

  private twitchAt = LONG_AGO;
  private nextTwitchAt = 0;
  private twitchesLeft = false;

  /** He has just appeared: nothing has happened yet. */
  reset(now: number): void {
    this.emphasisAt = this.settleAt = this.twitchAt = LONG_AGO;
    this.lastHeardAt = now;
    this.wasSpeaking = false;
    this.blinkAt = now - 2000;
    this.nextBlinkAt = this.nextTwitchAt = now + 2500;
    this.glance = this.nextGlance = STRAIGHT;
  }

  /** Makes him nod, as on a strong syllable. */
  nod(now: number): void {
    this.emphasisAt = now;
  }

  /** Twitches an ear now, for example because somebody has touched him. */
  twitch(now: number): void {
    this.twitchAt = now;
  }

  step(loudness: number, now: number): HabitSigns {
    this.followVoice(loudness, now);

    // When nothing happens for a while, he blinks anyway, and now and then an ear twitches.
    if (now > this.nextBlinkAt && now - this.blinkAt > 4200) {
      this.blinkAt = now;
      this.nextBlinkAt = now + 4500 + Math.random() * 3000;
    }
    if (now > this.nextTwitchAt) {
      this.nextTwitchAt = now + 3500 + Math.random() * 4000;
      this.twitchesLeft = Math.random() < 0.5;
      this.twitchAt = now;
    }

    const sinceBlink = now - this.blinkAt;
    if (sinceBlink > 120 && sinceBlink < 180) this.glance = this.nextGlance; // look away while the eyes are closed

    const sinceTwitch = now - this.twitchAt;
    const twitch = sinceTwitch >= 0 && sinceTwitch < 260 ? Math.sin((sinceTwitch / 260) * Math.PI) : 0;
    const sinceEmphasis = now - this.emphasisAt;
    return {
      blink: blinkAfter(sinceBlink),
      glance: this.glance,
      emphasis: Math.exp(-sinceEmphasis / 220),
      settle: now - this.settleAt < 260 ? 1 : 0,
      leftEar: this.twitchesLeft ? twitch : 0,
      rightEar: this.twitchesLeft ? 0 : twitch,
      tail: sinceEmphasis > 120 ? Math.exp(-(sinceEmphasis - 120) / 300) : 0,
    };
  }

  /** Notices strong syllables and the end of a sentence. */
  private followVoice(loudness: number, now: number): void {
    const becameStrong = loudness > STRONG && this.loudnessBefore <= STRONG;
    if (becameStrong && now - this.emphasisAt > 260) this.emphasisAt = now;
    this.loudnessBefore = loudness;

    if (loudness > AUDIBLE) {
      this.lastHeardAt = now;
      this.wasSpeaking = true;
    }
    if (!this.wasSpeaking || now - this.lastHeardAt <= PAUSE_MS) return;
    this.wasSpeaking = false;
    this.settleAt = now;
    if (now - this.blinkAt <= 900) return;
    this.blinkAt = now;
    // Sometimes he uses the blink to look somewhere else, or straight ahead again.
    if (Math.random() < 0.45) {
      this.nextGlance =
        Math.random() < 0.5 ? STRAIGHT : { x: (Math.random() - 0.5) * 0.9, y: -Math.random() * 0.3 };
    }
  }
}

/** A blink: 120 ms to close, 60 ms closed, 180 ms to open. Large eyes blink slowly. */
function blinkAfter(ms: number): number {
  if (ms < 120) return ms / 120;
  if (ms < 180) return 1;
  if (ms < 360) return 1 - (ms - 180) / 180;
  return 0;
}
