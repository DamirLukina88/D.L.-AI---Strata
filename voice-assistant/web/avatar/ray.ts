/**
 * Ray, the little red panda. This is the only file of the avatar that a page needs to know.
 *
 *     const ray = new Ray(document.querySelector('#ray'));
 *     ray.think();            // the model is working
 *     ray.speak(playing);     // a piece of speech begins to play
 *     ray.sayGoodbye();       // the answer is over: he smiles, nods and fades away
 *
 * He knows nothing about chats, models or microphones. The page tells him what happens, and he does the rest.
 */
import type { CocoaStyle } from './cocoa.ts';
import type { Speech } from './follow-voice.ts';
import { Motion, type Mode } from './motion.ts';
import { Painter } from './painter.ts';
import type { ActivityName } from './work/choose.ts';

/** How long he takes to fade away. The same time stands in style.css. */
const FADE_MS = 700;
/** How long he smiles before that. */
const SMILE_MS = 1800;
/** His springs were tuned for 60 steps a second. */
const STEP_MS = 1000 / 60;

export interface RayEvents {
  /** Somebody has clicked on him while he was busy: stop reading aloud. */
  onStop?: () => void;
  /** Somebody has clicked on him while he was asleep. */
  onWake?: () => void;
  /** He has appeared, or he is gone. The page can make room for him. */
  onVisible?: (visible: boolean) => void;
}

type AfterWaking = 'think' | 'listen' | 'leave' | 'say goodbye';

export class Ray {
  private readonly element: HTMLElement;
  private readonly events: RayEvents;
  private readonly painter: Painter;
  private readonly motion: Motion;
  private visible = false;
  private nextFrame = 0;
  /** The frame in which he begins to fade in. */
  private firstFrame = 0;
  private lastStepAt = 0;
  private leaveTimer: ReturnType<typeof setTimeout> | undefined;
  /** What he does when he has woken up. */
  private afterWaking: AfterWaking = 'think';

  /** `element` is an empty box in the page. Its size decides how large he is. */
  constructor(element: HTMLElement, events: RayEvents = {}) {
    this.element = element;
    this.events = events;
    const canvas = document.createElement('canvas');
    canvas.setAttribute('aria-hidden', 'true'); // screen readers read the label of the box instead
    element.append(canvas);
    element.hidden = true;
    element.tabIndex = 0;
    element.setAttribute('role', 'button');
    element.addEventListener('click', () => this.touched());
    element.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      event.preventDefault(); // the space bar would scroll the page
      this.touched();
    });
    this.painter = new Painter(canvas);
    this.motion = new Motion(() => this.awake());
  }

  get mode(): Mode {
    return this.motion.mode;
  }

  // --- what he can do ---

  /**
   * The model is working. While he speaks this is ignored, because the end of his speech is more important. With
   * `evenIfSpeaking` he goes back to thinking: he has said everything so far, and the answer is still being written.
   */
  think(evenIfSpeaking = false): void {
    if (this.mode === 'speaking' && !evenIfSpeaking) return;
    if (this.visible && this.mode === 'sleeping') return this.wake('think');
    if (this.visible && this.mode === 'waking') return this.wakeInto('think');
    if (this.visible && this.mode === 'thinking') return;
    this.show();
    this.changeMode(() => this.motion.think(performance.now()));
  }

  /** The user is speaking: he pays attention, with a curious tilt of the head. */
  listen(): void {
    if (this.visible && this.mode === 'sleeping') return this.wake('listen');
    if (this.visible && this.mode === 'waking') return this.wakeInto('listen');
    this.motion.interrupt(performance.now());
    this.show();
    this.changeMode(() => this.motion.listen(performance.now()));
  }

  /** A piece of speech has just begun to play. */
  speak(speech: Speech): void {
    this.motion.interrupt(performance.now());
    this.show();
    this.changeMode(() => this.motion.speak(speech));
  }

  /** Everything has been said: he smiles, nods, and fades away. A little faster when he was interrupted. */
  sayGoodbye(completely = true): void {
    if (!this.visible || this.mode === 'leaving' || this.mode === 'sleeping') return;
    if (this.mode === 'waking') return this.wakeInto('say goodbye');
    this.motion.interrupt(performance.now());
    this.changeMode(() => this.motion.sayGoodbye(performance.now()));
    clearTimeout(this.leaveTimer);
    this.leaveTimer = setTimeout(() => this.fadeAway(), completely ? SMILE_MS : SMILE_MS / 2);
  }

  /** The answer appears as text and is not read aloud: he goes at once. */
  leave(): void {
    if (!this.visible) return;
    if (this.mode === 'waking') return this.wakeInto('leave');
    if (this.mode !== 'thinking' && this.mode !== 'listening') return;
    this.vanish();
  }

  /** He goes at once, even if he sleeps or speaks: the user does not want to see him. */
  vanish(): void {
    if (!this.visible) return;
    this.motion.interrupt(performance.now());
    this.changeMode(() => this.motion.leave());
    this.fadeAway();
  }

  /** He curls up and sleeps. With `immediately` he is already asleep when he appears. */
  sleep(immediately = false): void {
    if (this.visible && this.mode === 'sleeping') return;
    if (this.mode === 'speaking' && !immediately) return;
    this.motion.interrupt(performance.now());
    this.show(false);
    this.changeMode(() => this.motion.fallAsleep(performance.now(), immediately));
  }

  /** He wakes up, stretches and yawns. */
  wake(next: AfterWaking = 'think'): void {
    this.wakeInto(next);
    if (this.visible && this.mode === 'waking') return;
    this.motion.interrupt(performance.now());
    this.show(false);
    this.changeMode(() => this.motion.wakeUp(performance.now()));
  }

  // --- what he should know about the task, so that his work fits it ---

  /** A new question. */
  taskStarts(question: string): void {
    this.motion.work.taskStarts(question, performance.now());
  }

  /** The model uses a tool. */
  toolRuns(name: string, input: unknown): void {
    this.motion.work.toolRuns(name, input);
  }

  toolFails(): void {
    this.motion.work.toolFails();
  }

  // --- for trying things out (see animations.html) ---

  /** Begins a cocoa break now. He must be thinking. */
  playCocoa(style?: CocoaStyle): void {
    if (this.mode !== 'thinking') return;
    this.motion.work.stop();
    this.motion.cocoa.start(performance.now(), style);
  }

  /** Begins an activity now. He must be thinking. */
  playWork(name: ActivityName): void {
    if (this.mode !== 'thinking') return;
    this.motion.cocoa.putAway(performance.now());
    this.motion.work.start(name, performance.now());
  }

  // --- behind the scenes ---

  private touched(): void {
    if (this.mode === 'sleeping') {
      this.motion.twitch(performance.now());
      this.events.onWake?.();
    } else if (this.mode !== 'waking') {
      this.events.onStop?.();
    }
  }

  private wakeInto(next: AfterWaking): void {
    this.afterWaking = next;
    this.motion.willThink = next === 'think';
  }

  /** The yawn is over. */
  private awake(): void {
    if (this.afterWaking === 'think') return this.changeMode(() => this.motion.think(performance.now()));
    this.motion.mode = 'thinking'; // awake, and free to do anything
    if (this.afterWaking === 'listen') this.listen();
    else if (this.afterWaking === 'leave') this.leave();
    else this.sayGoodbye();
  }

  private changeMode(change: () => void): void {
    change();
    const label = this.mode === 'sleeping' ? 'Wake Ray up' : 'Stop reading aloud';
    this.element.title = label;
    this.element.setAttribute('aria-label', label);
  }

  private show(awake = true): void {
    clearTimeout(this.leaveTimer);
    if (this.visible && this.element.classList.contains('is-here')) return;
    this.motion.appear(performance.now(), awake);
    this.lastStepAt = performance.now() - STEP_MS; // the first step is due at once
    this.element.hidden = false;
    this.visible = true;
    this.events.onVisible?.(true);
    this.painter.fit();
    // One frame later, so that the browser sees a change and fades him in.
    this.firstFrame = requestAnimationFrame(() => this.element.classList.add('is-here'));
    if (!this.nextFrame) this.nextFrame = requestAnimationFrame((now) => this.drawFrame(now));
  }

  private fadeAway(): void {
    cancelAnimationFrame(this.firstFrame); // a hidden window draws no frames, and would fade him in much later
    this.element.classList.remove('is-here');
    clearTimeout(this.leaveTimer);
    this.leaveTimer = setTimeout(() => {
      this.element.hidden = true;
      this.visible = false;
      this.motion.mode = 'idle';
      this.events.onVisible?.(false);
    }, FADE_MS);
  }

  /**
   * Draws him, and asks the browser to call again for the next frame. When he is gone, no more work is done.
   *
   * Screens differ: some show 60 pictures a second, others 144. So we count how many steps of his motion are due, and
   * he moves at the same speed everywhere.
   */
  private drawFrame(now: number): void {
    this.nextFrame = 0;
    if (!this.visible) return;
    const stepsDue = Math.round((now - this.lastStepAt) / STEP_MS);
    if (stepsDue > 0) {
      // After a long pause, for example in a hidden window, a few steps are enough.
      for (let step = 0; step < Math.min(stepsDue, 20); step++) this.motion.step(now);
      this.lastStepAt = stepsDue > 20 ? now : this.lastStepAt + stepsDue * STEP_MS;
      this.painter.fit();
      this.painter.paint(this.motion, now);
    }
    this.nextFrame = requestAnimationFrame((next) => this.drawFrame(next));
  }
}
