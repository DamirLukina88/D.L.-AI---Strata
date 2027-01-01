/**
 * Paints Ray onto a canvas, dot by dot.
 *
 * Every dot is a circle. The gaps between the circles get a darker shade of the same colour. Without that, a white
 * page would shine through him and he would look pale.
 */
import { COLOURS, COLUMNS, dotAt, ROWS } from './grid.ts';
import { rayColour } from './draw-body.ts';
import { questionMark } from './floating.ts';
import type { Motion } from './motion.ts';

/** The faint blue of a question mark that is fading. At its brightest it is white, or a strong blue on a light page. */
const FADED_BLUE = 'rgba(56,189,248,0.45)';
const STRONG_BLUE = 'rgb(2,132,199)';

/** How often we look whether the page has become light or dark. */
const CHECK_PAGE_MS = 500;

export class Painter {
  private readonly canvas: HTMLCanvasElement;
  private readonly paper: CanvasRenderingContext2D;
  /** The colour of every dot in the current picture. */
  private readonly dots: Array<string | null> = [];
  private readonly darkerShades = new Map<string, string>();

  /** The size of one dot, and where the grid begins on the canvas. */
  private dotSize = 3;
  private left = 0;
  private top = 0;
  private width = 0;
  private height = 0;

  private onLightPage = false;
  private pageCheckedAt = -Infinity;

  constructor(canvas: HTMLCanvasElement) {
    this.canvas = canvas;
    this.paper = canvas.getContext('2d')!;
  }

  /** Fits the grid into the canvas: as large as possible, and standing on its lower edge. */
  fit(): void {
    const { width, height } = this.canvas.getBoundingClientRect();
    if (!width || !height || (width === this.width && height === this.height)) return;
    this.width = width;
    this.height = height;
    const sharpness = Math.min(window.devicePixelRatio || 1, 2); // more would cost time without looking better
    this.canvas.width = Math.round(width * sharpness);
    this.canvas.height = Math.round(height * sharpness);
    this.dotSize = Math.min(this.canvas.width / COLUMNS, this.canvas.height / ROWS);
    this.left = (this.canvas.width - COLUMNS * this.dotSize) / 2;
    this.top = this.canvas.height - ROWS * this.dotSize;
  }

  paint(motion: Motion, now: number): void {
    this.checkPage(now);
    this.paper.clearRect(0, 0, this.canvas.width, this.canvas.height);
    for (let y = 0; y < ROWS; y++) {
      for (let x = 0; x < COLUMNS; x++) this.dots[dotAt(x, y)] = rayColour(x + 0.5, y + 0.5, motion.pose);
    }

    this.paintBackground();
    const radius = this.dotSize * 0.47;
    this.forEachDot((x, y, colour) => this.circle(x, y, radius, colour));
    if (this.onLightPage) this.paintOutline();

    for (const { x, y, rgb, alpha } of motion.floatingDots(now, this.onLightPage)) {
      this.circle(x, y, radius * 0.88, `rgba(${rgb.join(',')},${alpha.toFixed(3)})`);
    }
    this.paintQuestionMark(motion.questionMark(now), radius);
  }

  /** Dark text means a light page. This way it works on any page, without asking for its theme. */
  private checkPage(now: number): void {
    if (now - this.pageCheckedAt <= CHECK_PAGE_MS) return;
    this.pageCheckedAt = now;
    const [red = 0, green = 0, blue = 0] = (getComputedStyle(this.canvas).color.match(/[\d.]+/g) ?? []).map(Number);
    this.onLightPage = 0.299 * red + 0.587 * green + 0.114 * blue < 128; // how bright the eye finds each colour
  }

  /** Fills the gaps between the dots. */
  private paintBackground(): void {
    const { paper, dotSize } = this;
    this.forEachDot((x, y, colour) => {
      paper.fillStyle = this.darker(colour);
      // half a pixel more on each side, so that no thin lines stay between them
      paper.fillRect(this.left + x * dotSize - 0.5, this.top + y * dotSize - 0.5, dotSize + 1, dotSize + 1);
    });
  }

  /** On a light page, his white fur needs a dark line around it to be seen. */
  private paintOutline(): void {
    const { paper, dotSize } = this;
    const isRay = (x: number, y: number) => x >= 0 && x < COLUMNS && y >= 0 && y < ROWS && !!this.dots[dotAt(x, y)];
    paper.strokeStyle = COLOURS.edge;
    paper.lineWidth = Math.max(2.5, dotSize * 0.78);
    paper.lineCap = 'square';
    paper.beginPath();
    this.forEachDot((x, y) => {
      const left = this.left + x * dotSize;
      const top = this.top + y * dotSize;
      const right = left + dotSize;
      const bottom = top + dotSize;
      const line = (fromX: number, fromY: number, toX: number, toY: number) => {
        paper.moveTo(fromX, fromY);
        paper.lineTo(toX, toY);
      };
      if (!isRay(x, y - 1)) line(left, top, right, top);
      if (!isRay(x, y + 1)) line(left, bottom, right, bottom);
      if (!isRay(x - 1, y)) line(left, top, left, bottom);
      if (!isRay(x + 1, y)) line(right, top, right, bottom);
    });
    paper.stroke();
  }

  /** It rises by two dots, and is brightest in the middle of its way. */
  private paintQuestionMark(risen: number | null, radius: number): void {
    if (risen === null) return;
    const brightness = Math.sin(Math.PI * risen);
    if (brightness <= 0.25) return;
    const brightest = this.onLightPage ? STRONG_BLUE : COLOURS.white;
    const colour = brightness > 0.6 ? brightest : FADED_BLUE;
    const top = Math.ceil(3 - risen * 2 - 0.5);
    for (const { x, y } of questionMark(39, top)) this.circle(x, y, radius, colour);
  }

  private circle(x: number, y: number, radius: number, colour: string): void {
    const { paper, dotSize } = this;
    paper.fillStyle = colour;
    paper.beginPath();
    paper.arc(this.left + (x + 0.5) * dotSize, this.top + (y + 0.5) * dotSize, radius, 0, Math.PI * 2);
    paper.fill();
  }

  private forEachDot(paint: (x: number, y: number, colour: string) => void): void {
    for (let y = 0; y < ROWS; y++) {
      for (let x = 0; x < COLUMNS; x++) {
        const colour = this.dots[dotAt(x, y)];
        if (colour) paint(x, y, colour);
      }
    }
  }

  /** The same colour with 80 % of its light. */
  private darker(colour: string): string {
    let shade = this.darkerShades.get(colour);
    if (!shade) {
      const parts = [1, 3, 5].map((place) => Math.floor(parseInt(colour.slice(place, place + 2), 16) * 0.8));
      shade = `rgb(${parts.join(',')})`;
      this.darkerShades.set(colour, shade);
    }
    return shade;
  }
}
