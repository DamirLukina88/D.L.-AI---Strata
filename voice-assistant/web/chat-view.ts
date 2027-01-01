/**
 * Shows the conversation: one bubble for each message.
 *
 * It understands three things of Markdown: **bold**, `code` and blocks of code. A real chat program does much more, but
 * this page is about the voice.
 */

/** A bubble whose text can still grow. */
export interface Bubble {
  /** Replaces the whole text. */
  show: (text: string) => void;
}

export class ChatView {
  private readonly list: HTMLElement;
  private readonly onSpeak: (text: string) => void;

  /** `onSpeak` is called when somebody presses the speaker button of an answer. */
  constructor(list: HTMLElement, onSpeak: (text: string) => void) {
    this.list = list;
    this.onSpeak = onSpeak;
  }

  /**
   * Whether an answer is being written. A screen reader then waits until it is complete. Otherwise it would begin to
   * read the whole message again with every new word.
   */
  set busy(busy: boolean) {
    this.list.setAttribute('aria-busy', String(busy));
  }

  /** Adds a message. An answer gets a speaker button, a question does not. */
  add(role: 'user' | 'assistant'): Bubble {
    const bubble = document.createElement('div');
    bubble.className = `message ${role}`;
    const content = document.createElement('div');
    bubble.append(content);
    this.list.append(bubble);

    let current = '';
    if (role === 'assistant') {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'speak';
      button.textContent = '🔊 Read aloud';
      button.addEventListener('click', () => this.onSpeak(current));
      bubble.append(button);
    }
    return {
      show: (text) => {
        current = text;
        content.replaceChildren(...format(text));
        this.scrollDown();
      },
    };
  }

  /** Adds a small line for things that are not part of the conversation, such as a tool or an error. */
  addNote(text: string, kind: 'tool' | 'error'): void {
    const note = document.createElement('p');
    note.className = `note ${kind}`;
    note.textContent = text;
    this.list.append(note);
    this.scrollDown();
  }

  private scrollDown(): void {
    this.list.scrollTop = this.list.scrollHeight;
  }
}

/** Turns the text into elements. It never creates HTML from text, so an answer cannot smuggle anything into the page. */
function format(text: string): Node[] {
  // The brackets keep the separators in the list, so the marked parts are at every second place.
  const parts = text.split(/(```[\s\S]*?(?:```|$)|`[^`\n]+`|\*\*[^*]+\*\*)/);
  return parts.filter(Boolean).map((part) => {
    if (part.startsWith('```')) return element('pre', part.replace(/^```[^\n]*\n?|```$/g, ''));
    if (part.length > 2 && part.startsWith('`') && part.endsWith('`')) return element('code', part.slice(1, -1));
    if (part.length > 4 && part.startsWith('**') && part.endsWith('**')) return element('strong', part.slice(2, -2));
    return document.createTextNode(part);
  });
}

function element(kind: string, text: string): HTMLElement {
  const result = document.createElement(kind);
  result.textContent = text;
  return result;
}
