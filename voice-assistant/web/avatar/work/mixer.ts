/**
 * Working a mixing desk: Ray pushes up the sliders with both paws, and the windows of a little house above him light up
 * one after the other. In the end he moves to the rhythm. For smart home scenes that change many things at once.
 */
import { dotAt, type Point } from '../grid.ts';
import type { Face } from '../pose.ts';
import {
  APPEAR, DISAPPEAR, emptyFrame, fillBox, isOver, LET_GO, movePaws, sizeAt, TAKE,
  type Activity, type Moment, type WorkFrame,
} from './activity.ts';
import { drawKnob } from './knob.ts';

const DESK = { left: 12, right: 30, top: 29, bottom: 38 };
/** The columns of the three sliders. */
const SLIDERS = [15, 18, 21] as const;

/** o: walls and roof. 1 to 4: windows. d: the door. */
const HOUSE = ['...o...', '..o.o..', '.o...o.', 'o.....o', '.o1.2o.', '.o...o.', '.o3d4o.'];

/** How far the sliders and the knob are, from 0 to 1. */
interface Levels {
  sliders: [number, number, number];
  knob: number;
}

export const mixer: Activity = {
  beginning: [[APPEAR, 0.5], [TAKE, 0.5]],
  middle: [['slider 1', 0.9], ['slider 2', 0.9], ['knob', 1.0], ['slider 3', 0.9], ['dance', 1.8]],
  end: [[LET_GO, 0.5], [DISAPPEAR, 0.5]],
  repeats: 1,

  frame(moment, now) {
    const frame = emptyFrame();
    const { step } = moment;
    const level = (name: string) => (step === name ? moment.smooth : isOver(mixer, moment, name) ? 1 : 0);
    const levels: Levels = { sliders: [level('slider 1'), level('slider 2'), level('slider 3')], knob: level('knob') };

    const size = sizeAt(moment);
    fillBox(frame, DESK, size, (x, y) => {
      if (y === DESK.top) return '#94a3b8';
      return x === DESK.left || x === DESK.right || y === DESK.bottom ? '#334155' : '#64748b';
    });
    if (size > 0.9) {
      drawControls(frame, moment, levels, now);
      drawHouse(frame, levels);
    }

    // The left paw does the first two sliders, the right one the knob and the third slider.
    const onSlider = (n: 0 | 1 | 2): Point => ({ x: SLIDERS[n] - 0.2, y: sliderRow(levels.sliders[n]) + 1.4 });
    const left = [APPEAR, TAKE, 'slider 1'].includes(step) ? onSlider(0) : onSlider(1);
    const right = step === 'slider 3' || step === 'dance' ? onSlider(2) : { x: 25.6, y: 34.6 };
    movePaws(frame, moment, left, right);
    if (step === 'dance') {
      const beat = Math.round(Math.abs(Math.sin(now / 320)) * 0.8);
      frame.leftPaw = { x: left.x, y: left.y + beat };
      frame.rightPaw = { x: right.x, y: right.y + beat };
    }
    frame.face = faceAt(moment, now);
    return frame;
  },
};

/** The row of a slider's handle: at the bottom for 0, at the top for 1. */
function sliderRow(level: number): number {
  return Math.round(36 - level * 5);
}

/** The sliders, two knobs, and the row of lights that shows how much is on. */
function drawControls(frame: WorkFrame, { step, progress }: Moment, { sliders, knob }: Levels, now: number): void {
  SLIDERS.forEach((column, n) => {
    for (let y = 31; y <= 36; y++) frame.behind.set(dotAt(column, y), '#1e293b');
    const row = sliderRow(sliders[n]!);
    for (let x = column - 1; x <= column + 1; x++) frame.behind.set(dotAt(x, row), x === column ? '#ffffff' : '#e2e8f0');
  });
  const dancing = step === 'dance';
  drawKnob(frame, 25, 33, knob * 4);
  drawKnob(frame, 28, 33, dancing ? Math.floor(progress * 10) % 3 : 2);

  const total = (sliders[0] + sliders[1] + sliders[2] + knob) / 4;
  const lit = Math.round(total * 5 + (dancing ? Math.abs(Math.sin(now / 160)) * 1.5 : 0));
  const lights = ['#4ade80', '#4ade80', '#4ade80', '#fbbf24', '#fbbf24', '#f87171']; // green, amber, red
  lights.forEach((colour, n) => frame.behind.set(dotAt(24 + n, 36), n < lit ? colour : '#1e293b'));
}

/** The little house in the air. Each slider lights its windows, and the knob the door. */
function drawHouse(frame: WorkFrame, { sliders, knob }: Levels): void {
  const isLit: Record<string, boolean> = {
    '1': sliders[0] > 0.6, '2': sliders[1] > 0.6, '3': sliders[2] > 0.6, '4': sliders[2] > 0.6, d: knob > 0.6,
  };
  HOUSE.forEach((row, y) =>
    [...row].forEach((sign, x) => {
      if (sign === '.') return;
      const alpha = sign === 'o' ? 0.85 : isLit[sign] ? 1 : 0.25;
      frame.floating.push({ x: 37 + x, y: 1 + y, rgb: isLit[sign] ? [250, 204, 21] : [56, 189, 248], alpha });
    }),
  );
}

function faceAt({ step, progress }: Moment, now: number): Face | null {
  const beat = now / 320;
  if (step === APPEAR || step === TAKE) return { lookY: 0.9, ears: 0.3 };
  if (step === LET_GO || step === DISAPPEAR) return null;
  if (step === 'dance') {
    return { happy: 0.9, glow: 1, headDown: 0.7 * Math.abs(Math.sin(beat)), tilt: 0.05 * Math.sin(beat), ears: 0.4 };
  }
  // He looks at his paws, and at the end of each step up to the house: did it work?
  const checking = progress > 0.7;
  return {
    lookX: step === 'knob' ? 0.4 : step === 'slider 3' ? 0 : -0.4,
    lookY: checking ? -0.6 : 0.9,
    tongue: checking ? 0 : 1, happy: checking ? 0.4 : 0, ears: 0.2,
  };
}
