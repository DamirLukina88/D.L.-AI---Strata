/**
 * The demo page. It connects the three parts:
 *
 *     dictation  ->  question  ->  answer  ->  voice
 *                                    \-> Ray shows what is going on
 *
 * The parts do not know each other. All connections are in this file, so it also shows how another program would use
 * them, and how it could leave one of them out.
 */
import { askStrata, sampleAnswer, type AnswerEvent, type Message } from './answers.ts';
import { Ray } from './avatar/ray.ts';
import { ChatView, type Bubble } from './chat-view.ts';
import { namesIn } from './dictation/conversation-names.ts';
import { Dictation } from './dictation/dictation.ts';
import { listMicrophones } from './dictation/microphone.ts';
import { listenToButton, listenToKey } from './dictation/push-to-talk.ts';
import { connectForm, loadSettings, showSettings } from './settings.ts';
import { VoicePlayer } from './voice/player.ts';
import { SpokenAnswer } from './voice/spoken-answer.ts';

/** Finds an element of the page, and complains loudly when it is missing. */
function find<Kind extends HTMLElement>(selector: string): Kind {
  const element = document.querySelector<Kind>(selector);
  if (!element) throw new Error(`The page has no ${selector}.`);
  return element;
}

const form = find<HTMLFormElement>('#ask');
const box = find<HTMLTextAreaElement>('#question');
const microphoneButton = find<HTMLButtonElement>('#microphone');
const stopButton = find<HTMLButtonElement>('#stop');
const statusLine = find('#status');
const settingsForm = find<HTMLFormElement>('#settings');

const settings = loadSettings();
const conversation: Message[] = [];
let strataIsThere = false;
/** After a real answer there are no made-up ones any more, even if Strata is closed: that could not be told apart. */
let strataHasAnswered = false;

// ---------------------------------------------------------------------------------------------------------------------
// Voice and Ray
// ---------------------------------------------------------------------------------------------------------------------

const ray = new Ray(find('#ray'), {
  onStop: () => stopEverything(),
  onWake: () => ray.wake('say goodbye'),
});

const player = new VoicePlayer(() => settings, {
  onPiece: (piece) => settings.showRay && ray.speak(piece),
  onWaiting: () => ray.mode === 'speaking' && ray.think(true), // all is said, but more is being written
  onEnd: (completely) => {
    ray.sayGoodbye(completely);
    showStopButton();
  },
  onProblem: (message) => chat.addNote(message, 'error'),
});

const chat = new ChatView(find('#messages'), (text) => {
  player.unlock();
  player.speak(text);
  showStopButton();
});

/** After so long without anything to do, Ray falls asleep. */
const SLEEPY_AFTER_MS = 3 * 60_000;
let sleepTimer: ReturnType<typeof setTimeout> | undefined;

function somethingHappened(): void {
  clearTimeout(sleepTimer);
  sleepTimer = setTimeout(() => {
    if (answering || player.speaking || dictation?.active) return somethingHappened(); // not yet: wait again
    if (settings.showRay) ray.sleep();
  }, SLEEPY_AFTER_MS);
}

// ---------------------------------------------------------------------------------------------------------------------
// Dictation
// ---------------------------------------------------------------------------------------------------------------------

let dictation: Dictation | null = null;
/** What was in the box before the dictation. New words go behind it, and a cancelled dictation brings it back. */
let textBefore = '';

function startDictation(): void {
  if (dictation?.active || microphoneButton.disabled) return;
  player.unlock(); // this is a click or a key: from now on the browser lets us play sound
  keepQuestion();
  player.stop(); // otherwise the microphone would hear Ray's own voice
  somethingHappened();

  textBefore = box.value.trim();
  dictation = new Dictation({
    ...settings,
    conversation: namesIn(conversation.map((message) => message.content)),
    onState: (state) => {
      microphoneButton.dataset.state = state;
      microphoneButton.setAttribute('aria-pressed', String(state === 'listening'));
      const texts = { starting: 'Opening the microphone…', listening: 'Listening…', finishing: 'Writing…', finished: '' };
      statusLine.textContent = texts[state];
      if (state === 'listening' && settings.showRay && !answering) ray.listen();
    },
    onText: showDictated,
    onFinished: ({ text }) => {
      showDictated(text);
      void showMicrophones(); // the browser tells us their names now
      questionWasSpoken = Boolean(text);
      if (text && settings.sendAutomatically) return void ask(true);
      if (!text) statusLine.textContent = 'I did not hear anything.';
      ray.leave();
    },
    onProblem: (_, message) => {
      statusLine.textContent = message;
      ray.leave();
    },
  });
  void dictation.start();
}

function showDictated(text: string): void {
  box.value = [textBefore, text].filter(Boolean).join(' ');
  fitBox();
}

/** Whether the text in the box was dictated, for when the user presses "send". */
let questionWasSpoken = false;

const talk = {
  start: startDictation,
  stop: () => void dictation?.stop(),
  toggle: () => (dictation?.active ? talk.stop() : talk.start()),
};
listenToButton(microphoneButton, talk);
listenToKey('F9', talk);

// ---------------------------------------------------------------------------------------------------------------------
// Question and answer
// ---------------------------------------------------------------------------------------------------------------------

/** Exists while an answer is being written. Aborting it stops the answer. */
let answering: AbortController | null = null;

/** Whether the question in the box is sent by itself as soon as the current answer is complete. */
let sendWhenAnswered = false;

/** The question stays in the box after all: the user changes it, adds to it, or wants everything to stop. */
function keepQuestion(): void {
  if (sendWhenAnswered) statusLine.textContent = '';
  sendWhenAnswered = false;
}

/** The "Send" button. A dictation that is still running is finished first, so that the question is complete. */
async function send(): Promise<void> {
  player.unlock();
  if (dictation?.active && !(await dictation.stop())) return; // it did not work, and the status line says why
  await ask(questionWasSpoken);
}

/** Sends the text in the box. A spoken question gets a spoken answer, if the user wants that. */
async function ask(spokenQuestion: boolean): Promise<void> {
  sendWhenAnswered = false;
  const question = box.value.trim();
  if (!question) return;
  if (answering) {
    sendWhenAnswered = true;
    questionWasSpoken = spokenQuestion;
    statusLine.textContent = 'This question is sent when the answer is complete.';
    return;
  }
  box.value = '';
  fitBox();
  questionWasSpoken = false;
  statusLine.textContent = '';
  somethingHappened();
  player.stop();

  conversation.push({ role: 'user', content: question });
  chat.add('user').show(question);
  answering = new AbortController();
  chat.busy = true;
  showStopButton();

  const speakAnswer = spokenQuestion && settings.speakAnswers;
  const spoken = speakAnswer ? new SpokenAnswer(player) : null;
  ray.taskStarts(question);
  try {
    const answer = (await findStrata()) || strataHasAnswered
      ? askStrata(conversation, { spoken: speakAnswer, onlyEnglish: settings.onlyEnglish }, answering.signal)
      : sampleAnswer(answering.signal);
    const text = await follow(answer, spoken);
    // a model can use up all of its time with thinking
    if (!text.trim()) throw new Error('The model has not written an answer. Please ask again.');
    conversation.push({ role: 'assistant', content: text });
    strataHasAnswered ||= strataIsThere;
    spoken?.end();
  } catch (problem) {
    spoken?.cancel();
    conversation.pop(); // a question without an answer would confuse the model next time
    if (!answering.signal.aborted) {
      chat.addNote(problem instanceof Error ? problem.message : String(problem), 'error');
      strataIsThere = false; // perhaps it has been closed: look again before the next question
    }
  }
  answering = null;
  chat.busy = false;
  showStopButton();
  if (sendWhenAnswered) return ask(questionWasSpoken);
  if (!player.speaking) ray.leave();
}

/** Shows an answer while it is written, and lets the voice and Ray follow it. Returns the whole text. */
async function follow(answer: AsyncGenerator<AnswerEvent>, spoken: SpokenAnswer | null): Promise<string> {
  let whole = '';
  // Text before and after a tool goes into bubbles of its own, so that everything stands in the order it happened.
  let part = '';
  let bubble: Bubble | null = null;
  for await (const event of answer) {
    switch (event.type) {
      case 'thinking':
        if (settings.showRay) ray.think();
        break;
      case 'text':
        whole += event.text;
        part += event.text;
        bubble ??= chat.add('assistant');
        bubble.show(part);
        spoken?.add(event.text);
        if (!player.speaking) ray.leave(); // nobody will read it aloud, so he makes room for the text
        break;
      case 'tool':
        chat.addNote(`Tool: ${event.name}`, 'tool');
        part = '';
        bubble = null;
        spoken?.tool();
        ray.toolRuns(event.name, event.input);
        if (settings.showRay) ray.think();
        break;
      case 'tool failed':
        ray.toolFails();
        break;
    }
  }
  return whole;
}

/** Stops the answer, the voice and the dictation. */
function stopEverything(): void {
  keepQuestion();
  answering?.abort();
  player.stop();
  if (dictation?.active) {
    dictation.cancel();
    showDictated('');
  }
  if (!answering) ray.leave();
}

function showStopButton(): void {
  stopButton.hidden = !answering && !player.speaking;
}

// ---------------------------------------------------------------------------------------------------------------------
// The rest of the page
// ---------------------------------------------------------------------------------------------------------------------

form.addEventListener('submit', (event) => {
  event.preventDefault();
  void send();
});
box.addEventListener('keydown', (event) => {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
  event.preventDefault();
  form.requestSubmit();
});
box.addEventListener('input', () => {
  fitBox();
  keepQuestion();
  somethingHappened();
  // The box is empty, or a first new letter has replaced everything: this is not the spoken question any more.
  if (box.value.length <= 1) questionWasSpoken = false;
});
stopButton.addEventListener('click', stopEverything);
document.addEventListener('keydown', (event) => {
  // In the settings, Escape only closes a list.
  if (event.key === 'Escape' && !settingsForm.contains(event.target as Node)) stopEverything();
});

/** Lets the text box grow with its text. */
function fitBox(): void {
  box.style.height = 'auto';
  const border = box.offsetHeight - box.clientHeight;
  box.style.height = `${box.scrollHeight + border}px`;
}

connectForm(settingsForm, settings, () => {
  if (!settings.showRay) ray.vanish();
});

/** Fills a list in the settings. */
function fillList(name: string, choices: Array<[value: string, text: string]>): void {
  const list = settingsForm.querySelector<HTMLSelectElement>(`select[name=${name}]`)!;
  list.replaceChildren(...choices.map(([value, text]) => new Option(text, value)));
}

async function showMicrophones(): Promise<void> {
  const microphones = await listMicrophones().catch(() => []);
  const named = microphones.filter((microphone) => microphone.label);
  const choices: Array<[string, string]> = [['', 'Best one']];
  // The chosen one can be unplugged, or its name still hidden. It stays chosen, so it should be in the list.
  const isListed = named.some((microphone) => microphone.deviceId === settings.microphone);
  if (settings.microphone && !isListed) choices.push([settings.microphone, 'The one you have chosen']);
  fillList('microphone', [...choices, ...named.map(({ deviceId, label }): [string, string] => [deviceId, label])]);
  showSettings(settingsForm, settings);
}

/** Whether Strata can answer. As long as it could not, we look again before each question: it may be running by now. */
async function findStrata(): Promise<boolean> {
  if (!strataIsThere) await showWhatWorks();
  return strataIsThere;
}

/** Asks the server what works on this computer, and shows it. */
async function showWhatWorks(): Promise<void> {
  const works: { dictation: string; languages: string[]; voices: string[]; voice: string; strata: string } =
    await (await fetch('/api/status')).json();
  strataIsThere = works.strata === 'ready';

  const nameOf = new Intl.DisplayNames(['en'], { type: 'language' });
  fillList('language', works.languages.map((code) => [code, code === 'auto' ? 'Automatic' : (nameOf.of(code) ?? code)]));
  fillList('voice', [['', `Standard (${works.voice})`], ...works.voices.map((name): [string, string] => [name, name])]);
  // Something that was chosen earlier can be gone by now.
  const isGone = (choice: string, choices: string[]) => choices.length > 0 && !choices.includes(choice);
  if (isGone(settings.language, works.languages)) settings.language = works.languages[0]!;
  if (isGone(settings.voice, works.voices)) settings.voice = '';
  await showMicrophones();

  microphoneButton.disabled = works.languages.length === 0;
  const missing = [
    works.dictation === 'not installed' && 'Dictation is not installed.',
    works.dictation === 'cannot start' &&
      'Dictation is installed, but it does not start. Perhaps a virus scanner has blocked it: see the README.',
    !works.voices.length && 'No voice is installed.',
    works.strata === 'not found' && 'No Strata server found.',
    works.strata === 'no model' && 'Strata is running, but no model is loaded.',
    works.strata === 'wrong key' && 'Strata wants its API key (see STRATA_API_KEY in the README).',
    !strataIsThere && !strataHasAnswered && 'Until Strata can answer, every question gets a made-up sample answer.',
  ];
  find('#missing').textContent = missing.filter(Boolean).join(' ');
}

void showWhatWorks();
somethingHappened();
