# How it works

```mermaid
flowchart LR
    you([You speak]) --> dictation
    subgraph browser [Web page]
        dictation[Dictation] -->|question| chat[Chat]
        chat -->|answer, word by word| voice[Voice]
        chat -.->|what is going on| ray[Ray]
        voice -.->|the sound| ray
    end
    subgraph server [Small Node server]
        api[server/]
    end
    dictation <-->|sound, text| api
    chat <--> api
    voice <-->|sentence, sound| api
    api <--> recognizer[Recognizer<br>TinyASR]
    api <--> piper[Piper]
    api <--> strata[Strata]
    voice --> ear([You hear])
```

Three programs do the hard work, and all of them run on your computer: the recognizer turns sound into text, Strata writes
the answer, and Piper turns text into sound. The Node server connects them with the page. It only accepts connections
from this computer, and only from its own page.

## 1. Dictation: from sound to text

1. The page opens the microphone. If [Easy Effects](https://github.com/wwmm/easyeffects) is running, it takes the cleaned
   microphone from there, and switches the browser's own cleaning off.
2. About three times a second, the newest sound goes to the server, and from there to the recognizer.
3. The recognizer answers with the **whole** text so far. That is why words can still change: "Is my printer" becomes "Is my
   print finished" once more has been heard.
4. When you are silent for 3.2 seconds, the last words are written, and the question is sent.

The page keeps the recording until the end. If something fails on the way, it sends the whole recording in one go, so you
never have to say it twice.

**Which language?** One question is not enough, so the recognizer asks two:

- *What does it sound like?* This is quick, but an accent can mislead it.
- *Are the written words real words?* Speech that was written in the wrong language is mostly nonsense, and a dictionary
  notices that.

The sound makes the first choice, and the words can overrule it. Two things do not count. A text of nothing but numbers fits every
language, so it proves nothing. And the time before the first word is forgotten, so you may think as long as you like. The code is
in [language.rs](../recognizer/src/language.rs) and [live.rs](../recognizer/src/live.rs).

**Unusual names.** Nobody can spell "Mikrotik" who has never seen it. But if the conversation is about it, the word is already on
the screen. So the page sends words that may be names ([conversation-names.ts](../web/dictation/conversation-names.ts)), and the
recognizer expects those that are in none of its dictionaries ([models.rs](../recognizer/src/models.rs)). In a test with computer
voices, 32 of 40 names were right instead of 12. This works in English only, and needs the word lists from the README.

**How fast?** The recognizer uses one thread for each real core of the processor. A second thread on the same core did not make it
faster (53 ms for a short command on 6 real cores, 59 ms on all 12 threads). It does not use the graphics card.

## 2. Voice: from text to sound

The answer comes in small bits of text. Three steps turn them into speech:

1. **Choose what to say** ([sentence-stream.ts](../web/voice/sentence-stream.ts)). Whole sentences are spoken as soon as they
   are complete. An assistant with tools also writes many short notes such as "Let me look at the log". Of those, you hear at
   most one every 15 seconds. The real answer is always read in full.
2. **Make it speakable** ([clean-text.ts](../web/voice/clean-text.ts)). "**Done!** ~40 g at 21 °C" becomes "Done! about 40 g at
   21 degrees Celsius", and "$1.5M" becomes "1.5 million dollars". Code, links and emojis are left out.
3. **Play without gaps** ([player.ts](../web/voice/player.ts)). While one piece plays, Piper already makes the next one.

The voice only speaks English. So every question goes to Strata with the instruction to answer in English, whatever language you
used ([chat.ts](../server/chat.ts)). The switch "Reply only in English" turns this off.

Piper cannot speak higher or lower. But sound that is played faster is also higher. So for Ray's voice, Piper speaks slowly,
and the page plays it 1.5 times faster. The pace comes out normal, and the voice is higher.

## 3. Ray

[ray.ts](../web/avatar/ray.ts) is the only file that a page needs. It has functions such as `think()`, `listen()`, `speak()`
and `sayGoodbye()`.

Sixty times a second, three things happen:

1. [motion.ts](../web/avatar/motion.ts) works out his **pose**. A pose is a list of numbers: how far his head is turned, how
   wide his eyes are open, where his paws are. Springs pull these numbers towards their goals, so he never jumps.
2. `draw-*.ts` answer one question for each of the 1,840 dots of his grid: **which colour is here?**
3. [painter.ts](../web/avatar/painter.ts) puts the dots on the screen.

While he speaks, he listens to the loudness of the voice. Strong syllables make him nod. Simple rules choose his mood for each
sentence: an apology makes him worried, and a question makes him curious. No model is asked for this.

The rest is for fun, and it is rare on purpose: a mug of cocoa during a long think, and small jobs during long tasks. He guesses
from the question and the tools which job fits. People who have asked their system for less motion do not get these extras.

## Where to find things

| Folder | What is in it | Language |
|---|---|---|
| `recognizer/src` | sound in, text out: the only part that uses TinyASR | Rust |
| `server` | connects the page with the recognizer, Piper and Strata | TypeScript |
| `web/dictation` | microphone, live text, silence, push-to-talk | TypeScript |
| `web/voice` | choosing, cleaning, cutting and playing speech | TypeScript |
| `web/avatar` | Ray | TypeScript |
| `web/app.ts` | the demo page: the only file that knows all three parts | TypeScript |

There is no build step for the page. Node removes the types from the TypeScript files when the browser asks for them.

## How it could fit into Strata

- **Dictation.** Strata's microphone button works with anything that behaves like the browser's speech recognition.
  [strata-recognizer.ts](../web/dictation/strata-recognizer.ts) makes our dictation behave like that. The button and its messages
  could stay as they are. We tried it with Strata's own `createDictation` in a test browser, and it wrote, stopped and finished as
  it should. It has not been tried inside the app.
- **Voice.** It needs the text of the answer while it is written, and a message when a tool runs.
- **Ray.** He needs one empty box in the page and those same messages.

Nothing here touches the engine, and nothing uses ggml or llama.cpp code.
