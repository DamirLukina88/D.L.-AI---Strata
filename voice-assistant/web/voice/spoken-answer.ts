/**
 * Reads an answer aloud while it is being written. It connects the two halves of the voice: the sentence stream, which
 * decides what to say, and the player, which says it.
 */
import type { VoicePlayer } from './player.ts';
import { SentenceStream } from './sentence-stream.ts';

export class SpokenAnswer {
  private readonly player: VoicePlayer;
  private readonly sentences: SentenceStream;
  private readonly timer: ReturnType<typeof setInterval>;
  private readonly round: number;

  constructor(player: VoicePlayer) {
    this.player = player;
    this.round = player.begin();
    this.sentences = new SentenceStream({
      say: (sentence) => this.isOurTurn && player.say(sentence),
      drop: (count) => this.isOurTurn && player.keepOnly(count),
    });
    this.timer = setInterval(() => this.sentences.tick(), 1000);
  }

  /** False when something else is being read by now, because the user has pressed the speaker button of a message. */
  private get isOurTurn(): boolean {
    return this.player.round === this.round;
  }

  add(text: string): void {
    this.sentences.add(text);
  }

  /** The model uses a tool: what it wrote before was only a note. */
  tool(): void {
    this.sentences.tool();
    if (this.isOurTurn) this.player.setMark();
  }

  /** The answer is complete. The voice goes on until everything has been said. */
  end(): void {
    clearInterval(this.timer);
    this.sentences.end();
    if (this.isOurTurn) this.player.finish();
  }

  /** The answer was stopped: say nothing more. */
  cancel(): void {
    clearInterval(this.timer);
    if (this.isOurTurn) this.player.stop();
  }
}
