/**
 * A page with a button for everything that Ray can do. In a real conversation most of this happens by chance or only
 * during long tasks, so this page is the easy way to see it all.
 */
import { Ray } from './avatar/ray.ts';
import { VoicePlayer } from './voice/player.ts';

const status = document.querySelector<HTMLElement>('#status')!;
const ray = new Ray(document.querySelector<HTMLElement>('#ray')!, {
  onStop: () => (player.speaking ? player.stop() : ray.sayGoodbye()),
  onWake: () => ray.wake(),
});
const player = new VoicePlayer(() => ({ voice: '', speed: 1.05, pitch: 1.5 }), {
  onPiece: (piece) => ray.speak(piece),
  onEnd: (completely) => ray.sayGoodbye(completely),
  onProblem: (message) => (status.textContent = message),
});

/** Stops the voice first. */
function quietly(action: () => void): () => void {
  return () => {
    player.stop();
    action();
  };
}

/** Cocoa and work only happen while he thinks, so he begins with that. */
function whileThinking(action: () => void): () => void {
  return quietly(() => {
    if (ray.mode === 'sleeping' || ray.mode === 'waking') {
      status.textContent = 'Shh, he is sleeping. Wake him up first.';
      return;
    }
    ray.think();
    action();
  });
}

const say = (text: string) => () => player.speak(text);

const BUTTONS: Record<string, Record<string, () => void>> = {
  'What he does': {
    Think: whileThinking(() => {}),
    Listen: quietly(() => ray.listen()),
    Sleep: quietly(() => ray.sleep()),
    'Wake up': quietly(() => ray.wake()),
    Goodbye: quietly(() => ray.sayGoodbye()),
  },
  'Moods while he speaks (needs a voice)': {
    Neutral: say('The meeting is at ten, in the large room on the second floor.'),
    Happy: say('The build passed and everything works, thanks to you.'),
    Excited: say('We are going to the moon!'),
    Surprised: say('Wow, that is a very large file.'),
    Curious: say('Which of the two colours do you like better?'),
    Thoughtful: say('Maybe we could try the other way around, I think.'),
    Worried: say('Sorry, the camera is offline and I cannot reach it.'),
  },
  'Cocoa breaks': {
    Classic: whileThinking(() => ray.playCocoa('classic')),
    Slowly: whileThinking(() => ray.playCocoa('savour')),
    'Too hot': whileThinking(() => ray.playCocoa('hot')),
    'While thinking': whileThinking(() => ray.playCocoa('thinking')),
  },
  'Work on long tasks': {
    'Draw a plan': whileThinking(() => ray.playWork('blueprint')),
    Measure: whileThinking(() => ray.playWork('measure')),
    'Puzzle cube': whileThinking(() => ray.playWork('cube')),
    Equation: whileThinking(() => ray.playWork('maths')),
  },
  'Smart home': {
    Lamp: whileThinking(() => ray.playWork('lamp')),
    'Mixing desk': whileThinking(() => ray.playWork('mixer')),
  },
};

const groups = document.querySelector<HTMLElement>('#buttons')!;
for (const [title, choices] of Object.entries(BUTTONS)) {
  const heading = document.createElement('h2');
  heading.textContent = title;
  const row = document.createElement('div');
  row.className = 'choices';
  for (const [text, action] of Object.entries(choices)) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = text;
    button.addEventListener('click', () => {
      status.textContent = '';
      player.unlock();
      action();
    });
    row.append(button);
  }
  groups.append(heading, row);
}
ray.think();
