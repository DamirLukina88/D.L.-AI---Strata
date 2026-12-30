/**
 * Switching on a light: a small control panel with a lamp on it. Ray turns a knob and presses a button, and the lamp
 * goes on. Then he dims it, and changes its light from warm to cool. For lights in a smart home.
 */
import { dotAt, type Point } from '../grid.ts';
import type { Face } from '../pose.ts';
import {
  APPEAR, DISAPPEAR, emptyFrame, fillBox, isOver, LET_GO, movePaws, nod, sizeAt, TAKE,
  type Activity, type Moment, type WorkFrame,
} from './activity.ts';
import { drawKnob } from './knob.ts';

const PANEL = { left: 32, right: 45, top: 31, bottom: 39 };

export const lamp: Activity = {
  beginning: [[APPEAR, 0.6], [TAKE, 0.5]],
  middle: [['turn knob', 1.3], ['press on', 0.7], ['look', 1.0], ['dim', 1.6], ['press cool', 0.7], ['proud', 0.9]],
  end: [[LET_GO, 0.5], [DISAPPEAR, 0.5]],
  repeats: 1,

  frame(moment) {
    const frame = emptyFrame();
    const { step, progress } = moment;
    // Each button does its work in the middle of being pressed.
    const has = (button: string) => isOver(lamp, moment, button) || (step === button && progress > 0.45);
    const isDown = (button: string) => step === button && progress > 0.35 && progress < 0.6;
    const isOn = has('press on');
    const isCool = has('press cool');
    const dimming = Math.sin(Math.PI * progress); // down and up again
    const brightness = step === 'dim' ? 1 - 0.6 * dimming : isOn ? 1 : 0;
    const size = sizeAt(moment);

    fillBox(frame, PANEL, size, (x, y) => {
      if (y === PANEL.top) return '#64748b';
      return x === PANEL.left || x === PANEL.right || y === PANEL.bottom ? '#1e293b' : '#334155';
    });
    if (size > 0.9) {
      const turned = step === 'turn knob' ? moment.smooth * 3 : isOver(lamp, moment, 'turn knob') ? 3 : 0;
      drawKnob(frame, 35, 34, turned);
      drawKnob(frame, 40, 34, step === 'dim' ? 6 - 3 * dimming : 6);
      drawButton(frame, 34, isDown('press on') ? '#14532d' : isOn ? '#4ade80' : '#166534');
      drawButton(frame, 38, isDown('press cool') ? '#1e3a8a' : isCool ? '#93c5fd' : '#1e40af');
      drawButton(frame, 42, '#7f1d1d'); // a red one that he wisely leaves alone
    }
    if (size > 0.5) drawLamp(frame, brightness, isCool);

    movePaws(frame, moment, null, pawAt(step, isDown('press on') || isDown('press cool')));
    frame.face = faceAt(moment);
    return frame;
  },
};

/** A button is two dots wide. */
function drawButton(frame: WorkFrame, left: number, colour: string): void {
  frame.behind.set(dotAt(left, 37), colour);
  frame.behind.set(dotAt(left + 1, 37), colour);
}

/** The lamp: a stand, a shade, and when it is on, a glow in the air around it. */
function drawLamp(frame: WorkFrame, brightness: number, isCool: boolean): void {
  const isLit = brightness > 0.1;
  for (let y = 27; y <= 30; y++) frame.behind.set(dotAt(43, y), '#94a3b8');
  const shade = isLit ? (isCool ? '#e0f2fe' : '#fde68a') : '#64748b';
  for (const [y, from, to] of [[23, 42, 44], [24, 41, 45], [25, 41, 45]] as const) {
    for (let x = from; x <= to; x++) frame.behind.set(dotAt(x, y), shade);
  }
  if (!isLit) return;
  frame.behind.set(dotAt(43, 26), isCool ? '#ffffff' : '#facc15');
  for (let y = 20; y <= 30; y++) {
    for (let x = 37; x <= 45; x++) {
      const distance = Math.hypot(x - 43, (y - 25) * 1.2);
      const inGlow = distance >= 2.6 && distance <= 5.2 && (x + y) % 2 === 0; // every second dot looks like light
      if (!inGlow || frame.behind.has(dotAt(x, y))) continue;
      const alpha = brightness * 0.5 * (1 - (distance - 2.6) / 2.6); // weaker farther away
      frame.floating.push({ x, y, rgb: isCool ? [224, 242, 254] : [250, 204, 21], alpha });
    }
  }
}

/** Where his paw is: at a knob, or on a button. */
function pawAt(step: string, isDown: boolean): Point {
  const pressed = isDown ? 0.6 : 0;
  switch (step) {
    case TAKE: case 'turn knob': return { x: 35.6, y: 32.6 };
    case 'press on': return { x: 34.8, y: 35.8 + pressed };
    case 'press cool': return { x: 38.8, y: 35.8 + pressed };
    case 'look': return { x: 34.8, y: 35.4 };
    default: return { x: 40.6, y: 32.6 };
  }
}

function faceAt({ step, progress }: Moment): Face | null {
  switch (step) {
    case APPEAR: return { lookX: 0.9, lookY: 0.8, ears: 0.4 };
    case TAKE: return { lookX: 0.9, lookY: 0.8 };
    case 'turn knob': case 'dim': return { lookX: 0.9, lookY: 0.8, tongue: 1 };
    case 'press on': case 'press cool':
      return { lookX: 0.8, lookY: 0.9, tongue: progress < 0.5 ? 1 : 0, happy: progress > 0.5 ? 0.4 : 0 };
    case 'look': return { lookX: 1, lookY: -0.2, happy: 0.75, glow: 0.8, ears: 0.5 };
    case 'proud': return { happy: 0.8, glow: 1, headDown: nod(progress), ears: 0.3 };
    default: return null;
  }
}
