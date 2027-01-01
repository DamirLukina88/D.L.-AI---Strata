/**
 * One button, two ways to use it:
 *
 * - a short tap starts the dictation, and another tap stops it;
 * - holding it down listens for as long as it is held, like a walkie-talkie.
 *
 * The same works with a key on the keyboard.
 */

/** Holding longer than this counts as "hold", anything shorter as a tap. */
const HOLD_AFTER_MS = 400;

export interface TalkActions {
  start: () => void;
  stop: () => void;
  /** Starts when nothing runs, and stops otherwise. */
  toggle: () => void;
}

/** Tells a tap from a hold. Separate from buttons and keys, because both use it. */
export class TapOrHold {
  private readonly actions: TalkActions;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private down = false;
  private holding = false;

  constructor(actions: TalkActions) {
    this.actions = actions;
  }

  press(): void {
    if (this.down) return; // a held key sends "down" again and again
    this.down = true;
    this.timer = setTimeout(() => {
      this.holding = true;
      this.actions.start();
    }, HOLD_AFTER_MS);
  }

  release(): void {
    if (!this.down) return;
    this.down = false;
    clearTimeout(this.timer);
    if (this.holding) this.actions.stop();
    else this.actions.toggle();
    this.holding = false;
  }

  /** The press ended in some other way, for example because the window lost the focus. */
  giveUp(): void {
    clearTimeout(this.timer);
    if (this.holding) this.actions.stop();
    this.down = this.holding = false;
  }
}

/** Connects a button. */
export function listenToButton(button: HTMLElement, actions: TalkActions): void {
  const press = new TapOrHold(actions);
  button.addEventListener('pointerdown', (event) => {
    if (event.button !== 0) return; // only the main mouse button
    button.setPointerCapture(event.pointerId); // we also hear about it when the finger slides off the button
    press.press();
  });
  button.addEventListener('pointerup', () => press.release());
  button.addEventListener('pointercancel', () => press.giveUp());
  // Space or Enter on the focused button arrive as a click that no pointer has made.
  button.addEventListener('click', (event) => {
    if (event.detail === 0) actions.toggle();
  });
}

/** Connects a key, such as "F9". The names are the ones browsers use in `KeyboardEvent.code`. */
export function listenToKey(code: string, actions: TalkActions): void {
  const press = new TapOrHold(actions);
  document.addEventListener('keydown', (event) => {
    if (event.code !== code || event.ctrlKey || event.altKey || event.shiftKey || event.metaKey) return;
    event.preventDefault();
    press.press();
  });
  document.addEventListener('keyup', (event) => {
    if (event.code === code) press.release();
  });
  window.addEventListener('blur', () => press.giveUp());
}
