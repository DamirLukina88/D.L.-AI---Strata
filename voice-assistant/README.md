# Voice assistant for Strata

Talk to Strata, and hear its answers. Everything runs on your own computer: no cloud service hears you, and the graphics
card stays free for the model.

![A spoken question becomes text, two tools run, and the answer is read aloud](docs/pictures/demo.gif)

This is a small working demo beside a normal Strata server. It shows three things that could become part of Strata's app.
Each one works without the others.

| Part | What it does |
|---|---|
| **Dictation** | Writes while you speak, and corrects earlier words as it hears more. Knows by itself whether you speak English, Croatian or German. In English, it can spell unusual names from the conversation. Stops when you are silent. |
| **Voice** | Reads the answer aloud while it is still being written. Says "21 degrees Celsius" for "21 °C", and leaves out code and symbols. |
| **Ray** | A little red panda who shows what is going on: he listens, thinks, speaks, works on long tasks, and falls asleep when nobody needs him. |

Why? Strata's microphone button uses the speech service of the browser. On Linux the app's window has none, and on
Windows some people report that it never connects
([#4765](https://github.com/Niko1221/Strata/issues/4765), [#9312](https://github.com/Niko1221/Strata/issues/9312)).

## Try it

These steps are for Linux. For Windows, see [the next section](#windows-new-please-test).

You need [Node](https://nodejs.org) 24.12 or newer (Strata needs it too), and [Rust](https://rustup.rs) 1.89 or newer. Many Linux
distributions bring an older Rust, so take it from there. Then it is three steps.

**1. Get this folder:**

```bash
git clone --depth 1 https://github.com/DamirLukina88/D.L.-AI---Strata.git
cd D.L.-AI---Strata/voice-assistant
```

**2. Install everything.** This tells you first if something is missing.

```bash
./install.sh
```

It downloads about 200 MB (speech recognition, Piper and Ray's voice), checks every file, and builds a small program. Everything
stays in the folder `downloads`. Delete that folder, and it is all gone.

> **Ray's voice is for non-commercial use only** (its licence is CC BY-NC-SA 4.0). For any other use, install the voice "john",
> which is in the public domain: `./install.sh --free-voice`

**3. Start it**, and open <http://127.0.0.1:8600>:

```bash
npm start
```

If Strata is running, it answers your questions. The demo finds both kinds by itself: the Terminal version (port 8080), and the
desktop app (port 47831), which needs to have a model loaded. Without Strata, every question gets a made-up sample answer, so
you can try everything without a model. The page tells you when that is the case.

Have you created an API key in Strata? Then the demo needs it too: see `STRATA_API_KEY` in the
[settings](#settings-of-the-server).

### Windows (new, please test)

I mainly use Linux. This is a port of the Linux version, and a few things work differently on Windows (see below). **It needs
testing: please [tell me](https://github.com/Niko1221/Strata/issues/12631) whether it works for you, and what does not.**

You need a 64-bit Windows 10 or 11, and [Node](https://nodejs.org) 24.12 or newer. Rust is not needed.

**1. Get this folder**, as in step 1 above. Or download the
[ZIP file](https://github.com/DamirLukina88/D.L.-AI---Strata/archive/refs/heads/main.zip), unpack it, and open the folder
`voice-assistant` in it.

**2. Double-click `install.bat`.** It downloads about 360 MB, checks every file, and builds a small program. Everything stays in the
folder `downloads`. (If the path to it is long or has special letters, the program is built in another place, which is removed
afterwards.) For the voice "john", which is free for every use, open a terminal in the folder and type
`.\install.bat -FreeVoice`.

> Windows may warn you about files from the internet that it does not know. You can read both files first, they are plain text.
> Then choose "More info" and "Run anyway".

**3. Double-click `start.bat`**, and open <http://127.0.0.1:8600>.

What is different from Linux:

| | Linux | Windows |
|---|---|---|
| Building the recognizer | with your own Rust | the installer fetches Rust for it, and deletes it afterwards |
| Processor | one thread on each real core | half as many threads as Windows shows, and Windows places them |
| Word lists for automatic language | from your distribution | from LibreOffice, if it is installed |

If the page says that dictation does not start, a virus scanner has probably blocked `downloads\bin\voice-recognizer.exe`. It was
built on your own computer a moment ago, so no scanner knows it yet.

If something fails, please send me the last lines of the window, your Windows version, and the browser you use.

### How to use it

- **Tap** the microphone (or F9) to start, and tap again to stop. Or just stop speaking.
- **Hold** it to speak for as long as you hold it, like a walkie-talkie.
- **Escape** stops everything. So does a click on Ray.
- A spoken question gets a spoken answer. Every answer also has a "Read aloud" button.
- The page "Ray's animations" has a button for each thing he can do.

## Settings of the server

All of them are optional. To keep a setting, write it into a file named `.env` in this folder, for example
`PIPER_VOICE=en_US-john-medium`. On Windows, open a terminal in this folder and type `notepad .env`. Then start the server again.

| Variable | Meaning | Default |
|---|---|---|
| `STRATA_URL` | where Strata runs | it looks at `http://127.0.0.1:8080` and `http://127.0.0.1:47831` |
| `STRATA_API_KEY` | Strata's key, if you have created one (in the desktop app: "Serving"). The web page never sees it | |
| `VOICE_PORT` | the port of this demo | `8600` |
| `PIPER` | the Piper program | the one from the installer, else the installed `piper` |
| `PIPER_VOICES` | the folder with voices | the one from the installer, else `~/.local/share/piper/voices` |
| `PIPER_VOICE` | the voice to begin with | `en_US-hfc_male-medium` (non-commercial use only), else `en_US-john-medium`, else any voice that is installed |

**Other voices:** put the two files of a voice from [Piper's collection](https://huggingface.co/rhasspy/piper-voices) (`.onnx` and
`.onnx.json`) into `downloads/voices`. Not all of them work with the version of Piper that the installer fetches
(`en_US-joe-medium` does not, for example). If a voice stays silent, choose another one.

**Tip for automatic language:** install the Hunspell word lists of your languages from your Linux distribution (for example
`hunspell-en_us` and `hunspell-de`), and then run `./install.sh` again. On Windows, install LibreOffice with these languages, and
then run `install.bat` again. With them, the program notices when it has heard the wrong language. This matters if you speak with an accent (see [the example](docs/BENCHMARK.md#an-accent-and-how-the-word-check-helps)).

## Meet Ray

![Ray's moods](../docs/media/ray/moods.png)

| Waking up | A cocoa break during a long think | Solving a hard problem | Switching on a light |
|---|---|---|---|
| ![](../docs/media/ray/waking.gif) | ![](../docs/media/ray/cocoa-classic.gif) | ![](../docs/media/ray/work-cube.gif) | ![](../docs/media/ray/home-lamp.gif) |

He is drawn by the code, dot by dot. There are no picture files, and he costs nothing while he is not on the screen.

## What it cannot do yet

- It was tested by one person, on one Linux computer. **The Windows version has only been tested automatically**, without a
  microphone, loudspeakers or Strata. **macOS is not tested**, and has no installer.
- It runs in a web browser, and was tried in Chrome. Edge works the same way. In Firefox, only automatic tests have run so far, with
  an imitated microphone. (Firefox needs a loudspeaker or headphones, even to listen.) **It has not been tried inside the window of
  Strata's desktop app.**
- It has no password. Other websites cannot use it, and other computers cannot reach it. But somebody else who is logged in on the
  same computer at the same time could.
- Three languages. TinyASR has models for more, but we only offer what we could check with our own ears.
- The voice only speaks English. So Ray answers in English, whatever language you use. You can switch that off ("Reply only in
  English"), but then an English voice reads the foreign words.
- The voice cannot be interrupted by speaking. Press Escape first.

## For developers

```bash
npm test
cargo test --release --manifest-path recognizer/Cargo.toml
```

The tests need no graphics card, no model and no Strata server. The second one needs the source that the installer
has downloaded, and Rust.

- [How it works](docs/HOW_IT_WORKS.md): the way from your voice to the answer, and where to find each part.
- [Benchmark](docs/BENCHMARK.md): how well it understands, and how we measured that.
- [Licences](docs/LICENCES.md): what is ours, and what is not.

The code is under the [MIT licence](LICENSE), and so is Ray's picture. His voice is not ours, and it is for non-commercial use only.
