/**
 * Decides when Ray works at something, and what fits the task.
 *
 * The page tells him about the task: the question, every tool that runs, and every tool that fails. From this he
 * guesses the kind of work with a few simple rules. A wrong guess does no harm: he then draws a plan instead of
 * measuring a part.
 */
import { blueprint } from './blueprint.ts';
import { cube } from './cube.ts';
import { lamp } from './lamp.ts';
import { maths } from './maths.ts';
import { measure } from './measure.ts';
import { mixer } from './mixer.ts';
import { momentAt, type Activity, type WorkFrame } from './activity.ts';

const ACTIVITIES = { blueprint, measure, cube, maths, lamp, mixer } satisfies Record<string, Activity>;
export type ActivityName = keyof typeof ACTIVITIES;

/** He begins to work when a task takes this long, or uses this many tools. */
const AFTER_MS = 30_000;
const AFTER_TOOLS = 6;
/** Between two rounds of work he only thinks for a while. */
const REST_MS = 20_000;
/** So many failed tools make a task a hard one. */
const FAILURES_OF_A_HARD_TASK = 3;
/** So many smart home calls in one task are a big change, and need the mixing desk. */
const CALLS_OF_A_BIG_CHANGE = 3;

type Kind = 'code' | 'model' | 'print' | 'maths';

/** What he may do for each kind of work. A higher number is chosen more often. */
const CHOICES: Record<Kind | 'hard' | 'unknown', Partial<Record<ActivityName, number>>> = {
  code: { blueprint: 3, maths: 1, cube: 1 },
  model: { blueprint: 3, measure: 1 },
  print: { measure: 3, blueprint: 1 },
  maths: { maths: 3, cube: 1 },
  hard: { cube: 3 },
  unknown: { cube: 1 },
};
/** What fits each kind best. A hard task of that kind may also use it. */
const BEST: Record<Kind, ActivityName> = { code: 'blueprint', model: 'blueprint', print: 'measure', maths: 'maths' };

// Words that give away the kind of work. The first one that fits decides.
const PRINTING =
  /\b(3d[- ]?print\w*|printer|printing|bambu|prusa|octoprint|klipper|moonraker|g-?code|filament|slicer|nozzle)\b|\.(gcode|3mf)\b/i;
const MODELLING =
  /\b(solidcraft|cad|3d model\w*|mesh|openscad|build123d|cadquery|fillet|extrude|stl)\b|\.(stl|step|stp|scad|obj)\b/i;
const MATHS =
  /\b(math\w*|equations?|integral|derivative|algebra|calculus|matri(x|ces)|proof|solve for|probability|statistics?)\b|\d\s*[+*/^=]\s*\d/i;
/** Tools that change files or run commands, and files that contain code. */
const CODE_TOOL = /^(write_to_file|replace_file_content|multi_replace\w*|create_file|edit_file|run_command)$/;
const CODE_FILE =
  /\.(py|js|mjs|ts|tsx|jsx|rs|go|c|cc|cpp|h|hpp|java|kt|swift|rb|php|cs|sh|html|css|cu|hip|json|toml|yaml|yml)\b/i;
/** Tools of Home Assistant, a smart home system. */
const SMART_HOME_TOOL = /^(homeassistant|home_assistant|hass)__/i;

/** The kind of work that a text points to. `tool` is the tool that it came from, if any. */
export function kindOf(text: string, tool?: string): Kind | null {
  const words = text.replace(/_+/g, ' '); // tool names look like "printer__print_status"
  if (PRINTING.test(words)) return 'print';
  if (MODELLING.test(words)) return 'model';
  if (MATHS.test(words)) return 'maths';
  if (tool !== undefined && (CODE_TOOL.test(tool) || CODE_FILE.test(words))) return 'code';
  return null;
}

/** Follows a task and plays the activities. */
export class WorkRounds {
  // --- what we know about the task ---
  private taskSince = 0;
  private tools = 0;
  private failures = 0;
  private kind: Kind | null = null;
  private smartHomeCalls = 0;
  private panelShown = false;

  // --- what he does ---
  private panelDue: 'lamp' | 'mixer' | null = null;
  private restUntil = 0;
  private last: ActivityName | '' = '';
  private timesInARow = 0;
  private playing: { name: ActivityName; startedAt: number } | null = null;

  /** The current moment of the activity, or null. */
  frame: WorkFrame | null = null;

  get running(): boolean {
    return this.playing !== null;
  }

  /** A new task begins with this question. */
  taskStarts(question: string, now: number): void {
    this.taskSince = now;
    this.tools = this.failures = this.smartHomeCalls = 0;
    this.kind = kindOf(question);
    this.panelShown = false;
    this.panelDue = null;
    this.restUntil = 0;
  }

  /** A tool runs. `input` is what it was given. */
  toolRuns(tool: string, input: unknown): void {
    this.tools += 1;
    const text = JSON.stringify(input ?? {});
    const panel = this.panelFor(tool, text);
    if (panel) {
      this.smartHomeCalls += 1;
      // A control panel appears in about half of these tasks, and only once.
      if (!this.panelShown && Math.random() < 0.5) {
        this.panelDue = panel;
        this.panelShown = true;
      } else if (this.panelDue) {
        this.panelDue = panel; // the panel is still to come: let it fit the newest call
      }
    }
    this.kind = kindOf(`${tool} ${text.slice(0, 400)}`, tool) ?? this.kind;
  }

  toolFails(): void {
    this.failures += 1;
  }

  /** Begins an activity now. For trying them out. */
  start(name: ActivityName, now: number): void {
    this.playing = { name, startedAt: now };
  }

  /** Whether a control panel waits to be shown. */
  get panelIsDue(): boolean {
    return this.panelDue !== null;
  }

  startPanel(now: number): void {
    if (this.panelDue) this.start(this.panelDue, now);
    this.panelDue = null;
  }

  /** Whether the task is long enough, and his last round long enough ago. */
  roundIsDue(now: number): boolean {
    const isLong = this.taskSince > 0 && (now - this.taskSince >= AFTER_MS || this.tools >= AFTER_TOOLS);
    return isLong && !this.playing && now >= this.restUntil;
  }

  startRound(now: number): void {
    const name = this.choose();
    if (name) this.start(name, now);
    else this.restUntil = now + REST_MS;
  }

  /** Ends the current activity at once. */
  stop(): void {
    this.playing = null;
    this.frame = null;
  }

  /** He does something else now: also forget the panel that was waiting. */
  cancel(): void {
    this.stop();
    this.panelDue = null;
  }

  /** Works out the current moment. */
  step(now: number): void {
    this.frame = null;
    if (!this.playing) return;
    const activity = ACTIVITIES[this.playing.name];
    const moment = momentAt(activity, Math.max(0, now - this.playing.startedAt) / 1000); // see CocoaBreaks.step
    if (moment) {
      this.frame = activity.frame(moment, now);
    } else {
      this.playing = null;
      this.restUntil = now + REST_MS;
    }
  }

  /** The panel for a smart home call: the lamp for a single light, the mixing desk for scenes and many devices. */
  private panelFor(tool: string, input: string): 'lamp' | 'mixer' | null {
    if (!SMART_HOME_TOOL.test(tool)) return null;
    const manyThings = /\b(scene|script|automation)\b/i.test(input) || /"entity_id":\s*\[/.test(input);
    if (manyThings || this.smartHomeCalls >= CALLS_OF_A_BIG_CHANGE) return 'mixer';
    if (/\b(light|switch|lamp)\b/i.test(input) || /^\w+__toggle$/.test(tool)) return 'lamp';
    return Math.random() < 0.5 ? 'lamp' : 'mixer';
  }

  /** Picks an activity that fits the task, by chance, but never the same one three times in a row. */
  private choose(): ActivityName | null {
    const kind = this.failures >= FAILURES_OF_A_HARD_TASK ? 'hard' : (this.kind ?? 'unknown');
    // When we don't know what the task is about, he mostly just thinks.
    if (kind === 'unknown' && Math.random() >= 1 / 3) return null;

    const choices = { ...CHOICES[kind] };
    if (kind === 'hard' && this.kind) choices[BEST[this.kind]] = 1;
    if (this.timesInARow >= 2 && this.last && Object.keys(choices).length > 1) delete choices[this.last];

    // Imagine a strip of paper on which each activity has as much room as its number. We point at it blindly.
    const names = Object.keys(choices) as ActivityName[];
    let place = Math.random() * names.reduce((sum, name) => sum + choices[name]!, 0);
    const chosen = names.find((name) => (place -= choices[name]!) < 0) ?? names.at(-1)!;

    this.timesInARow = chosen === this.last ? this.timesInARow + 1 : 1;
    this.last = chosen;
    return chosen;
  }
}
