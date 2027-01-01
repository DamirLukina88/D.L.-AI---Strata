# Ray: upstream syncs and benchmarks

How this fork follows upstream Strata releases, what was ported, and the community benchmark of 2026-11-01.

[← Back to the README](../README.md)

The inference engine is Strata, configured and optimized for AMD RDNA3 (ROCm/HIP). This fork last merged upstream as a
whole at v0.1.44.1 (2026-10-15). Later upstream releases are reviewed against this PC (AMD Ryzen 5 3600, 32 GB RAM,
Radeon RX 7600 XT 16 GB `gfx1102`, CachyOS, ROCm) and only the fixes that apply are ported by hand, so the engine read
`0.1.44.1+0.2.12-fixes` until 2026-11-23; since then the engine is upstream's own tree with this fork's few
changes on top (v0.2.21 on branch `ray-engine-67` since 2026-11-24, below). The reviews live in the shared memory store (project `strata`, pages
named `upstream-v0-2-*-review-*`); they are not part of this repository.

## Models on this PC

- **2026-12-30: the coder removed.** Ray runs Qwen4-35B-A3B Compact only. Qwen3.8-Flash-Next Coder IQ1_M left the model
  menu, and its model, pack, MTP files, picture file, saved conversation states and engines were deleted (97 GB). The
  start script is `run-ray.sh`. The server code, the model profile in `tools/model-profiles/`, the tests and the engine
  branches (`ray-engine-67*`) stay. The coder's sections below are history.

## Three audits of the charts, the diagrams and the fixes of 0.2.49, 2027-01-01

Claude, Gemini 4 Neon and DeepSeek V4 Pro read the two changes below; DeepSeek read the corrections too, but gave no answer for
saving, copying and redrawing (its connection broke off each time). What they found was tried in a browser or a test before
it was changed:

- **A diagram could load a picture or a style sheet from another address**, without a click, and the address could carry away
  what Ray knows (a web page that he reads could make him write such a diagram). 7 of 9 tries reached a listener on this PC.
  Now the page's Content-Security-Policy takes pictures, style sheets and fonts only from this server, and the page takes
  settings and addresses out of a diagram. Each of the two alone stops all 9.
- **Numbers were rounded:** 12.99 was shown as 13, 0.003 as 0, and the steps of an axis as 0.03, 0.05, 0.08. Every number is
  shown as Ray wrote it now; only a label without room is short ("1.45B"), and the table has the whole number.
- **"Read aloud" and "Copy" took the drawn picture:** the steps of the axis were read one by one. Ray's text is read now, as while
  he writes it, and a chart is copied as its table. After two blocks that follow each other the rest of an answer was not
  read at all.
- **Size:** at 360 px, four of ten drawings from Ray's own answers had letters of 5 to 8 px. Diagrams keep letters of at least
  8 px now and move sideways, and "Larger" shows them in full size. A chart that was drawn while another tab was shown had
  letters twice as large; charts are redrawn when the width changes. Bars of many series had a negative width.
- **Saved pictures** lost the end of a long title or legend and the total. The phone app could not save them at all: from its
  next build on it can, and until then the page says so.
- **Diagrams:** wrong colours after a change of the theme while one was drawn, a frozen page with more than 100 of them, and a
  failed download of Mermaid that stayed until the page was loaded again.
- **Dictation** took words of a diagram's style sheet as names ("arrowheadPath"). It reads Ray's text and the labels now.
- **Terminal:** a chart was its JSON, without the sum that Ray leaves to the page. Now it is a table with bars and the sum
  (`tools/dl_chart_text.py`). `DL_CHARTS=0` takes the blocks out of spoken prompts too, and in the phone's voice
  drawer, which shows plain text, Ray is told to say the numbers instead.
- **The end of the thinking** (upstream's #10440 and the rest of #12756): `</think>` written as text no longer ends it, and the one
  that the server writes at the thinking budget is not held back with the start of a tool call, which left the answer empty.
- **Markdown:** code blocks below an item of a list are shown as blocks, and numbered lists go on counting after them.
- **Tests:** `tools/test_web_pictures.js` does the above in Chromium (skipped where Playwright is missing).

## Charts and diagrams in the answers, 2027-01-01

- **Charts:** Ray writes the numbers as JSON in a `chart` block; the page (`serve/web/app-12-chart.js`) draws bars, lines or a
  ring, adds up the total itself and offers the numbers as a table and the chart as a PNG. Text that is not a valid chart
  (also one with numbers of more than 15 digits) is shown as the code block it was before.
- **Diagrams:** a `mermaid` block is drawn by Mermaid 11.17.2 (MIT, `serve/web/mermaid.min.js`, 3.6 MB, the file of the npm
  package, served from this PC and loaded with the first diagram only). It runs in its strict mode without the diagram's
  own settings, and scripts, pictures, HTML and outside links are taken out of the result. A missing arrow (`A | yes | B`) and brackets in a label are repaired;
  what still fails is shown as text.
- **The rule for Ray** (`CHART_RULE` in `tools/dl_prompt.py`): only numbers that the user gave or a tool returned, no sums of his
  own beside a chart, no picture where a sentence does. `DL_CHARTS=0` takes it out.
- **Measured** on Qwen4-35B-A3B Compact with Ray's full instructions, 20 requests, one run: 10 of the 12 that wanted a picture
  got one, and all 10 were drawn in the browser; none of the 8 others got one. The two without wanted to call a tool
  first, which this test did not offer. Before the line about sums, one answer had a wrong total (1160 for 1410); after it,
  4 requests had none.
- **Read aloud** a chart is "Here is a chart" with its title, and a diagram "Here is a diagram". The Android app says so, and
  saves them as pictures, from its next build on.

## Newer engine: upstream v0.2.49, 2027-01-01

- **Change:** at the user's request Qwen4 runs on upstream's engine 0.1.101 as released, built for gfx1102 with
  `-DSTRATA_GEOMETRY=q4_lite`. It contains this fork's fix for short chats beside a long one (upstream commit `64b74b56d`),
  so no engine with changes of our own is needed any more.
- **`STRATA_HC_Q8=1` is set:** upstream turned it off for RDNA3 in 0.2.48 (#8345). On this RX 7600 XT, seven requests like
  Ray's, two rounds: 0.1.99 with the fix 67.4 tok/s, 0.1.101 with the switch 67.4 and the same answers (14 of 14, word
  for word), without it 64.4. Prompts of 16K and 60K 2.7 % faster (without the switch), agent cache hit 67.2 %, pictures right.
- **Way back:** `ray-engine fixed` (0.1.99 with our fix); `ray-engine official` switches forward again.

## Server fixes of upstream 0.2.49, 2027-01-01

Most of the release is for other models. Ported, with upstream's tests:

- **The end of the thinking** (#12756): when the thinking had the start of a tool call in it, the real `</think>` after it could
  be missed, and the answer stayed in the thinking.
- **Numbers that are not JSON** (#11144): NaN or 1e999 inside a list or object of a tool call stays text.
- **Numbered lists** (#11203, in this page's own code): with blank lines between the items, every item showed "1."; the list
  goes on counting now, also when the model writes "1." each time.

## Dictation knows the conversation's names, 2027-01-01

- **Change:** the web app sends the capitalised words of the newest messages with a dictation (to this server only). Of
  these, up to 12 that are in none of the English, German and Croatian word lists join TinyASR's names, in English.
- **Measured** with 10 names (Jellyfin, Mikrotik, CachyOS, ...) in 40 sentences from four Piper voices: 13 right without,
  36 with. In those and in 48 other clips no name was made up at strength 3; at 4, the strength of the fixed names, some
  were. So 3 is used when names of the conversation join in, and 4 without them.
- `STRATA_STT_HINT=""` turns this off with the fixed names.

## Server fixes of upstream 0.2.47 and 0.2.48, 2027-01-01

54 commits touch upstream's server; most are for other models, cards or Windows. Ported, with upstream's tests:

- **Shortened tool names** (#11406): Qwen4 sometimes writes `run` for `run_command`, or `run_command=command`. Such a call
  stayed text in the conversation, and the model copied it. A name that fits exactly one tool is now read as that tool.
- **The turn goes to the request that waited longest** (#11411); a later one could go first.
- **Progress** (#12108): a request in the queue no longer shows how far another one's prompt is read.
- **Pictures** (#12005): a check for known pictures no longer hides that the work folder is gone, so the reader restarts.
- **The engine's own words** are in the error when it does not start; before only "exited before it was ready".
- `/v1/responses` (#11839): text between a tool call and its result stays in the same turn.

**DFlash-2 tried, not used** (`RadixArk/Qwen4-35B-A3B-Dflash2`, engine 0.1.100, `--spec 6 --draft-conf 0.35`), RX 7600 XT, seven
requests like Ray's, two rounds, tok/s: code 76 to 93, but tool calls 66 to 62, house commands 63 to 54, the mean 65 to 62. A
list of likely words for the draft layer he has (`--mtp-draft-vocab`, upstream's `draft_vocab_latin.bin`) gives 65 to 69 on
his current engine (on since 2027-01-01), faster in each of the seven, and 19 of 19 answers were the same, word for word.

## Dictation, voice and avatar: the demo's faults were Ray's too, 2027-01-01

The voice assistant demo ([voice-assistant/](../voice-assistant/README.md)) was made from Ray's own code. Three audits of
it found faults that Ray had as well:

- **Waiting before the first word** (`serve/tinyasr.py`): the checks for the language counted from the start of the
  recording. After 15 s of quiet all were used up, and German or Croatian came out as English nonsense or not at all.
  They now count from when somebody begins to speak. Tried with 2, 4, 8, 12, 16 and 25 s of quiet before German: right
  each time (before: not at 16 and 25 s). 44 older recordings give the same text as before, live and as a whole.
- **Only numbers:** TinyASR writes them as digits, which counted as "no real words", so "Seven, eight, nine, ten." once
  became "Sedam, osam, devet, deset.". A text without any word now says nothing about the language.
- **Lists were cut off after their first line:** Piper's WAV output is one file per line, and a player stops at the end
  of the first. "You need: milk, eggs, bread", a line each, was 1.4 s of sound in the browser and is 5.2 s now. The
  server takes Piper's raw samples and writes one header (`serve/speech.py`), as the phone's Opus already did.
- **Numbers read wrong**, on the server, in the web app and on the phone: "−5 °C" lost its minus, "$5 million" was "5
  dollars million", "1,500 files" was "1, 500 files", "10–15" was "10, 15". Formulas, fractions, names such as
  `turn_on_light` and types such as `List<String>` are read better too. `tools/test_speech_text.py` holds the server and
  the web app to one list of examples; the phone gets it with its next installed app.
- **Microphone** (`app-03-stt.js`): two quick taps opened two microphones and one stayed on, and a hold that ended before
  the microphone was open left it on.
- **Send while he still listens** sent half the message, and all of it came back into the box (with auto-send it went
  twice). Now it goes once, with its last words.
- **Smaller ones:** a dictated question with one corrected word is answered aloud again; a list number ("1.") no longer
  ends a spoken piece; Stop holds while the browser switches its sound on; his question mark is blue on a light page,
  where white could not be seen; the cube keeps its colours in the pause after a turn.

## Newer engine: upstream v0.2.47, 2026-12-31

- **Change:** at the user's request Qwen4 runs on upstream's engine 0.1.99 (v0.2.47, built for gfx1102 with
  `-DSTRATA_GEOMETRY=q4_lite`) and its picture reader, instead of 0.1.92 (v0.2.40). Model and settings are the same.
- **Measured** (RX 7600 XT, 2 alternating rounds, the picture reader loaded):

  | | 0.1.92 | 0.1.99 |
  |---|---|---|
  | Writing, all requests | 55.2 tok/s | 57.5 tok/s |
  | Reading 4K / 16K / 60K tokens | 1381 / 1788 / 1782 tok/s | 1367 / 1745 / 1767 tok/s |
  | Free video memory, everything loaded | 1350 MiB | 3332 MiB |
  | Picture question, two turns | 3.7 s, 1.8 s, both right | 3.7 s, 1.8 s, both right |

  The two engines word their answers differently, so part of the writing gain can come from the text itself.
- `--prefill auto`, new upstream, gave no clear gain (16K prompts 5 % slower) and is not used.
- **Watch:** upstream #12604 (answers break off with NaN logits on an RX 7900 XTX, engine 0.1.98) and #12662 (Qwen4
  stops thinking on long prompts with tools, also on 0.1.99). Neither came with the new engine here, see the next point.
- **Longer test, 2026-12-31** (same card and settings, 0.1.92 / 0.1.99): two tool conversations up to 88,000 tokens with
  known answers, 34 / 35 of 36 right, nothing cut off; 75 quality questions at low effort, 59 / 59 right (0.1.92: the run
  of 2026-12-30); the same fixed tool conversation asked 96 times per engine, no thinking in 23 / 24 answers, all of them
  before a simple file read, none before a puzzle. `tools/strata_bench.py`: chat 54.0 / 55.0 tok/s, agent 51.4 / 54.8
  tok/s, 32K prompt 1,810 / 1,763 tok/s, 4 clients 43.2 / 45.4 tok/s.
- **One step back, cause found 2026-12-31:** while a chat of 4,096 tokens or more is live, 0.1.99 answers a short unrelated
  request beside it and then puts the long chat back, without keeping the short one. A short conversation that grows turn
  by turn is therefore read again in full each time (3,027-token turn: 1.8 s instead of 0.7 s; benchmark cache hit 58.5 %
  instead of 67.2 %). It applies only when prompt plus reply limit stay within 4,064 tokens, so not to Ray's own
  conversations (about 6,100 tokens and up). `STRATA_SIDE_REQ_INPLACE=0` turns it off (cache hit 67.3 %); it is not set here.
- **Fixed in this fork's engine, 2026-12-31:** the short chat is now stored before the long one comes back (commit
  `18ffc50aa` on branch `fix/side-request-park`; upstream issue #12734, draft pull request #12762). Ray runs on it. Measured
  0.1.99 / fixed: 3,027-token turn 1.84 / 0.74 s, benchmark cache hit 58.5 / 67.2 %, next request in the long chat
  0.28 / 0.34 s; 40 of 40 answers the same as with the hold off. Like the problem, it does not touch Ray's own conversations.
- **Way back:** `ray-engine new` (0.1.99 as released) or `ray-engine old` (0.1.92), a small command on this PC that changes
  only the engine in the settings file and restarts the server; `ray-engine fixed` switches forward again and `ray-engine`
  shows which one runs.

## Ray speaks only English, 2026-12-30

- **Why:** he understands Croatian and German, but the local model writes them badly and his voice is English. Asked in
  German to speak German, he had DeepL translate his reply; once he began a reply in broken Croatian by himself.
- **Change:** his instructions and the note on every spoken prompt say that his replies are always English, whatever
  language is used, also when asked for another. A text the user asks for in another language (a translation, an email, a
  document) still goes through DeepL (`tools/dl_prompt.py`).
- He mentions it only when asked to speak another language: at first he began every such answer with it.
- An open conversation keeps its earlier instructions until `/new`; the spoken note applies at once.

## Automatic language in dictation, 2026-12-30

- **Change:** *Speech recognition language* has "Automatic", which detects which of TinyASR's installed languages is
  spoken (Telegram's `tinylid`, 4.4 MB, in the same library). It is used without a choice when the browser's language is
  one of them. German came with it (pack `fr-de.tzf`, 37 MB).
- **How:** a dictation starts in English. From 1.5 s to 15 s of sound (since 2027-01-01 counted from when somebody begins
  to speak), and at the end of a shorter one, the detector hears all of it again (9 ms, slowest 28 ms). When it hears another language, a new session takes all the sound from
  the start, so the first words are written again. Under 5 s of sound it must be 30 % certain; after that the likeliest
  language is enough, because sound from a room can leave every language under 10 %.
- **Measured:** 80 English commands (half with noise) were all heard as English, from 1 s on. Made to start in Croatian,
  30 of 30 English ones changed to English at 1.6 s. With all three languages installed, 42 real clips of just "Okay, Ray" and 20 noisy commands all ended in English.
- **Real speech:** talks played on speakers into the microphone, up to 60 s each, against the videos' written captions:
  German 5.5 % word errors (9 of 164), Croatian 21.7 % (36 of 166; not checked by ear, so it may include words the
  captions changed), English 5.1 % and 7.8 % (two runs). One run each for German and Croatian. An earlier Croatian run
  of 18.7 s stayed in English, when 30 % certainty was still needed at any length.
- **Accents:** the detector goes by the sound, and three German sentences of a Croatian speaker were heard as Croatian (up
  to 77 % sure) and written as nonsense. So after 3, 6, 10 and 15 s and at the end the words are checked too: when less
  than 70 % of the text (by letters) is real words, the other languages write the sound as well, and one with clearly
  more real words wins. The words alone cannot decide, as the Croatian model writes some English sentences in good
  Croatian. It needs the Hunspell library and word lists (`en_US`, `hr_HR`, `de_DE`, each `.dic` and `.aff`) in
  `~/.local/share/tinyasr/words/`; without them only the detector decides.
- **Measured:** logged texts in the right language were 81 to 100 % real words, the misheard ones 0 to 52 %. 51 English
  clips all stayed English. The last answer takes about 0.3 s, up to 1 s when all three languages write. Two
  German sentences by the same speaker then came out in German (91 and 100 % real words), though the detector was 77 and
  96 % sure of Croatian.
- The server's log names the setting, what the detector heard, the shares of real words, the language and the
  length of each live dictation, not its text.

## Live text while dictating, 2026-12-30

- **Change:** in TinyASR's languages the web app shows the words while the user speaks and corrects them as more is
  heard, through TinyASR's live sessions. Before, it sent the whole recording again every 2.5 s or at a pause. Other
  languages still do that.
- **How:** an audio worklet (`serve/web/stt-worklet.js`) takes the microphone's sound at 16 kHz and `LiveText`
  (`app-03-stt.js`) sends it in pieces of 320 ms or more to `POST /v1/audio/live`, one request at a time.
  `serve/stt_live.py` keeps one TinyASR process per dictation: at most two, ended after 20 s without sound.
- **The way back:** the recording runs beside it. If the worklet, a request or TinyASR fails, or the browser gives no
  sound, the recording goes to `/v1/audio/transcriptions` as before.
- **Measured** on the Ryzen 5 3600, the same 40 English commands: 4.2 % word errors, with noise 6.2 %, fewer than the
  finished recording gives (5.5 % and 8.1 %), so the live text is also the final one. A session starts in 0.23 s and a
  piece takes about 80 ms. Croatian is not measured, as below.
- **"Hvala." out of nothing:** a Croatian session that ended on silence always added "Hvala.". So half a second of
  silence goes in first, and the end adds words only when some were in progress. Of 14 clips without speech, 12 now
  give nothing; faint noise and taps still give "Hvala.". English gives nothing on all 14.

## TinyASR for English and Croatian dictation, 2026-12-30

- **Change:** at the user's request the web app's microphone and audio files go to TinyASR (Telegram, Apache-2.0, INT4)
  in English and Croatian; Whisper keeps every other language and steps in when TinyASR is missing or fails.
  `serve/tinyasr.py` runs it as one short process per request, without the server's environment;
  `tools/install_tinyasr.sh` downloads the pinned source and packs, checks their SHA-256 and builds the library.
  `STRATA_STT_ENGINE=whisper` goes back.
- **Processor only, one thread per real core** (the user's choice), read from the system's CPU topology. On the Ryzen 5
  3600: 53 ms per command on the 6 real cores, 58 ms on 4 unpinned threads, 59 ms on all 12 hardware threads. A whole
  request takes 0.34-0.37 s, most of it start and loading, against about 1.1 s for Whisper.
- **English** (40 commands from four Piper voices, not a real speaker): word errors 5.5 %, with noise 8.1 %. Whisper with
  its hint makes fewer: 1.3 % and 4.9 %.
- **Names** go through TinyASR's context biasing, at strength 4 and with rare words only. The ten names Whisper gets put
  "Claude", "Piper" or a repeated "Ray" into 9 of 42 real wake-word clips; the five in `NAMES` put none in, and all 24
  names in the clean commands were right. Silence, noise, hum and taps give no text.
- **Croatian is not measured:** there is no Croatian recording here, and TinyASR hears nothing in espeak-ng's voice, in
  English either. Telegram's own figure is 8.7 % word errors on FLEURS. It gets no names: they replaced unclear words.

## Whisper gets a names hint, 2026-12-30

- **Why:** Whisper base wrote "rock conversion" for "ROCm version" and "solid craft" for SolidCraft.
- **Change** (`names_hint`, `serve/transcribe.py`): a transcription in English without its own prompt gives whisper-cli a
  list of ten names as its prompt. `STRATA_STT_HINT` replaces the list or, empty, turns it off. Other languages get no
  hint: it was not tested with them.
- **Measured** (Ryzen 5 3600, 40 English commands from four Piper voices, not a real speaker; the list holds the names
  in the commands): word errors 6.2 % -> 1.3 %, with noise 5 dB below the voice 10.7 % -> 4.9 %; names right 14 -> 23 of
  24. On 14 clips of silence, noise, hum and taps no name was made up. On 42 real wake-word clips "Ray" was heard more
  often; one "Here we go" became "Here, Ray".
- **TinyASR** (Telegram, INT4, English pack) on the same clips: 0.06 s against Whisper's 1.1 s per command, but 8.6 %
  and 8.3 % word errors at its best hint strength. Taken later the same day (above).

## A failed edit shows the file's current lines, 2026-12-30

- **Why:** when `replace_file_content` did not find its TargetContent, Ray got the path and nothing else. In his saved
  history about 60 of about 1,090 edits ended so.
- **Change** (`nearest_lines`, `tools/dl_tools_impl.py`): the error now says that the replacement is already in the file
  and at which line, or shows the closest current lines with their numbers (at most 40 lines or 4,000 characters), or
  says that nothing similar is there. The comparison ignores spacing, curly quotes and line numbers copied from
  `view_file`. The file is not touched, and lines that look like they hold a key are not shown.
- The idea is upstream's `strata-edit-recovery` (its desktop agent, v0.2.46), written anew in Python. The search for a
  single line remembered slightly wrong is this fork's.
- **Checked:** six failed edits from the saved history, with the file rebuilt from the conversation: five showed the
  right place and one said the change was already made. Nine new tests (`FailedEditShowsTheFile`,
  `tools/test_dl_run_command.py`); Ray's fast suite passes (887). On an isolated daemon with a fake engine the three
  answers reached the model as written. Whether Ray needs fewer tries was not measured.

## Releases reviewed and ported

- **0.2.0-beta, 0.2.1 (2026-10-20):** reviewed, nothing merged.
- **0.2.2, 0.2.3 / 0.2.3.1 (2026-10-21 to 10-23):** crucial engine, vision and spec fixes ported, and 8-bit
  hyper-connection weights (`STRATA_HC_Q8=1`) enabled after an A/B benchmark.
- **0.2.5, 0.2.6 (2026-10-25):** CommonMark soft linebreaks, direct screenshot clipboard paste (`Ctrl+V`),
  window-level drag-and-drop, dynamic model load timeout scaling, safe shard removal guards,
  `require_messages(messages)` OpenAI-spec validation, 1-token health check speed guards, and stable GPU hardware
  telemetry IDs.
- **0.2.7 (2026-10-27)**, four fixes, engine `0.1.44.1+0.2.7-fixes`, each checked with tests and a short smoke test
  (no benchmark):
  - a failed read of the per-layer table no longer hangs the next request (#3602);
  - a checkpoint copy that runs out of memory is skipped instead of ending the engine (#3350);
  - no restore is attempted on a card too full to create its copy stream (#2409);
  - an MCP tool name written with `__` collapsed to `_` is read as the declared tool (#3796).
- **0.2.8, 0.2.9 (2026-10-29 to 10-31):** tool-call parser fixes and the parser code-fence fix ported; much of the
  rest is for Mac, DGX Spark, Intel, Strix Halo or the desktop app, which this install does not use.
- **0.2.10 (2026-11-03):** parser and server fixes first, then the HIP #4677 and #4350 engine fixes, with an A/B
  benchmark.
- **0.2.11 (2026-11-05):** server robustness ports and the Q5_0 dot precision fix in the C++/HIP engine, with a 4-leg
  paired A/B benchmark on the RX 7600 XT.
- **0.2.12 (2026-11-07):** the C++/HIP engine guards (MMQ row margin and Flag-B ordering), with a 4-leg A/B benchmark.
  Pull request #5477 (`GET /v1/models/{id}`) was submitted upstream and an AMD benchmark was posted to issue #4677.
- **0.2.13 (2026-11-09):** audited; nothing applies to this install and the release was skipped. Four small optional
  ports are noted.
- **0.2.14 / 0.2.14.1 (2026-11-15):** three server fixes ported: a request that ends early while the engine restarts
  no longer raises, `GGML_NO_BACKTRACE=1` keeps gdb out of a crashing engine or picture reader, and the server binds
  without a host-name lookup. Upstream's 0.1.60 engine (its own prompt kernels) was A/B'd against ours on this PC
  with the Coder IQ1_M: built here it read a 21,087-token prompt in 58.4 s against our 59.1 s and a 245-token prompt
  in 2.42 s against 2.12 s; upstream's prebuilt package was 3-6% slower on long prompts; output speed was the same
  within the run-to-run spread. The engine was not switched; both upstream builds are kept on the data disk for
  comparison with later releases. Also ported: the picture reader's start waits for READY or ERR and logs any other line
  instead of killing the reader on it (`4cce1ee4d`). Upstream's GPU-to-processor reader fallback (`c53e45a35`,
  `78eaaf1b0`) does not apply: this install's picture reader already runs on the processor.
- **0.2.15 (2026-11-16):** mostly fixes for upstream's desktop app, installer and Terminal; upstream's engine stays 0.1.60 (ours is unchanged).
  Ported: a declared boolean tool argument written `True` / `False` is the boolean (#5979). Not ported: the stop
  that refuses new requests (#6055; this server has no drain) and the monitor's MTP line (#5080; this engine does not
  report its drafter, so nothing would change).
- **0.2.16 (2026-11-17), parser part, ported 2026-11-18:** upstream moved its tree into `app/`, `engine/` and
  `terminal/`, so nothing cherry-picks. `serve/frontend.py`'s output parser (from `# --- output parser` to the end) is
  upstream's v0.2.16 copy, with this fork's one change kept (a tool given in the OpenAI `{"function": {...}}` shape is
  read by its name). That brings the tool-call recovery series (#6032 R1-R6), Claude's `<invoke>` dialect (#5969), types
  through `anyOf` / `oneOf` (#2371), a non-string parameter written twice counts once (#5493), linear streamed arguments
  and string values over 4 KB (#4686). In `serve/service.py`: a rejected undeclared call names the closest declared
  tool (#5904), a reply that ends in tool-call markup that is no call is written again once (`e05e6e0cc`,
  `"tool_markup_retry"`), and a reply cut inside a call carries `strata_unread_tool_markup` (`483778931`). Upstream's
  tests came with it (`serve/test_parser_*.py`, `test_tool_call_invoke.py`, `test_tool_markup_retry.py`,
  `test_tool_call_cutoff.py`); `test_tool_call_unclosed.py` is upstream's newer copy (prose after a call without its
  `</tool_call>` no longer confirms the call).
- **0.2.16, server part, ported 2026-11-18:** every socket operation of a request handler is bounded at 120 s
  (`STRATA_PEER_STALL_S`, 0 = unbounded), so a client that connects and sends nothing, or stops reading, no longer holds
  a handler or the engine's turn (#4759; the fork's own long waits, `/v1/ray/chat` and the event proxy, wait on the
  session daemon's socket, not the client's, and the proxy pings every 15 s). A stream's role chunk goes out with its
  first data, not before the prompt is read (#4758). `response_format` is allowed with tools on chat completions; from
  the first call on, the stream goes out unchecked (#4756). `max_tokens` / `max_completion_tokens` must be a whole number
  (`true`, `2.5` and other strings are a 400; `4096.0` and `"1024"` are taken), and `max_output_tokens` on
  `/v1/responses` takes `4096.0` and, as upstream's earlier #4036, -1 and 0 for no cap (#4037). `/v1/responses` honours
  `tool_choice` `"required"` and a named function (#4835). `POST /load` answers an engine that dies, sticks or is still
  starting with a 503 instead of closing the connection (`5205fc8bb`). Upstream's tests came with each
  (`test_connection_deadline.py`, `test_first_chunk.py`, `test_token_limit.py`, `test_load_answers.py`, and additions to
  `test_structured.py` and `test_responses.py`).
- **0.2.16, last two, ported 2026-11-18:** a tool call that max tokens cut short is replayed from a client's history
  with the parameters it already has, not as one parameter called `arguments` that teaches the model to write such
  calls (`0c99fcf85`; chat, Messages and Responses histories; `serve/test_cut_arguments.py`). `MALLOC_ARENA_MAX=2` on
  Linux for the server's own process (`mallopt`, as it is started by hand) and for the engine it starts, unless the
  variable is already set (`aeecf0f5d`, `serve/childenv.py`, `serve/test_childenv_arenas.py`). Upstream measured the
  server only (2-hour soak: RSS 312 MiB and +4.5 %/h by default, 252 MiB and +0.69 %/h with it; engine RSS the same
  band). Engine speed on this PC (2026-11-19, live server, coder IQ1_M, `tools/strata_bench.py --clients 4 --long`, one
  run each, 96 first, then 2): `MALLOC_ARENA_MAX=96` (glibc's limit for 12 threads) against 2: chat decode 27.4 / 28.6
  tok/s, prompt 4K 325.8 / 329.8, 16K 359.2 / 360.2, 32K 356.3 / 358.1 tok/s, agent decode 31.9 / 31.8, 4 clients 20.9 /
  20.7 tok/s. No difference beyond the run-to-run spread, so the cap stays. The server's memory was not measured here.
- **Audit, 2026-11-18:** the HIP ctest here failed `hip_q2_zero` (128 of 1024 Q2_0 half values +0 instead of -0 on
  this RX 7600 XT, gfx1102, ROCm 7.2.4): the signed-zero guard in `dq_q2_0` covered only gfx1012 on HIP < 7, gfx1151
  and gfx1200 / gfx1201. Upstream's `719b733e0` (#1540, in v0.1.45 and later), which keeps it on every HIP target, is
  ported.
- **0.2.17 (2026-11-20), parser and server part, ported 2026-11-21:** `serve/frontend.py`'s output parser is
  upstream's v0.2.17 copy again, with the fork's OpenAI-shape schema lookup kept. New in it: one stray backtick no longer
  hides the tool calls after it (#4923, #5183); a call whose opener lost its `<` (`function=NAME>`) is recovered (#5648);
  `<function_calls>`, bare `<invoke>` calls and a JSON object body are read for declared tools (#6022); a bare
  `<function=NAME>` call in the reasoning is read (#5804); a quote right before `</think>` ends the thinking (#5605,
  #5640, #6218); a value that holds `</parameter>` then `</function>` and more of a file stays whole (#5883); a nested
  parameter pair survives a missing closer (#5756); a streamed indented `<function=` opener is held (#6138); a declared
  number written `+10`, `010` or `.5` is the number (#4754). Above the parser: a `chat_template_kwargs` that is not an
  object, a content or text part that is not a string or array, and a non-string Anthropic `thinking` are a 400 naming
  the field (#6097, #6098, #6112); an Anthropic content block that is not an object is skipped (#6101). In the server:
  an unexpected error in a request handler is a 500, not a dropped connection (#4757); a stop string on the token cap's
  own token ends as `"stop"` (#4035); a non-streamed reply with no text and no call has content `""` (#5249); a JSON
  array reply is not taken for the object inside it (#4755); the thinking budget is also read from
  `thinking_token_budget` and `thinking_budget` (#3340); `GET /v1/models/{id}` answers one model or a 404
  `model_not_found` (#5477, #5460) and the model row carries `max_model_len`, `context_length` and
  `max_context_length` (#1882, #6116); the engine's ERR lines from the protocol pipe go into the engine log (#4197); the
  cache figures drop to zero after the engine's #879 recovery clears every parked conversation (#3337); the picture
  reader's work folder is made again when a temp cleaner removed it, and a running reader is restarted then (#3370,
  #5755; systemd-tmpfiles can remove an old `/tmp/strata-vision-*` folder). Upstream's tests came with each; two are
  adapted: the `all_cached` test is left out (this server has no such read), and a streamed structured failure before
  the first data may be the fork's plain 502 instead of upstream's SSE error (#5633 is not ported). Not ported: a refused
  tool call is not declared again from the history (#6120; it builds on #4663's history tools, which this server does
  not have). The engine, setup, app and Terminal changes of 0.2.17 are not taken; the HIP fixes #6188 and #4408 apply to
  this engine and wait for a rebuild with an A/B run.
- **0.2.18 (2026-11-21):** reviewed: Tencent Hy4-Flash (a new engine program, `strata-hy4`); nothing for Qwen.
- **0.2.19 / 0.2.20 (2026-11-22), engine, switched 2026-11-23:** the engine now comes from upstream's own tree, not
  from `src/`. Branch `ray-engine-66` is upstream v0.2.20 with four commits on top: `--session-state-codec bf16`
  (ported onto upstream's background checkpoint copies), a STOP read between two requests is no longer lost, two
  Qwen3.6 fixes, and the codec test starting from the right conversation. The context check before GENI's image
  positions and the control-vector bounds came back from upstream as #6493. Built for gfx1102 against ROCm 10.1 with
  Arch's `libamdhip64`, installed as the data disk's `engines/ray-0.1.66/strata` (`0.1.66+ray`). Measured
  against 0.1.44.1 on the live Coder IQ1_M config (RX 7600 XT at 2500 MHz / 150 W / -50 mV, the A/B in
  the data disk's `ab-0.2.19` and `ab-0.2.20`): prompt reading 358 → 830-854 tok/s from 21K to 30K tokens,
  `tools/strata_bench.py --long` 32K first token 87.2 → 37.3 s and agent turn first token 10.0 → 5.5 s, decode the same
  (31-35 tok/s). Quality against 0.1.44.1: 94.9 % top-1, KL 0.019 (the route tail skip in use moves it more: 91.2 %,
  0.060); 0.1.66 against 0.1.65: 95.2 %, KL 0.021, perplexity 5.238 vs 5.249. Both repeat bit for bit. Upstream's new
  gfx11 matrix-core defaults are what make the prompt faster: with them off (`STRATA_GFX11_WMMA_DEFAULTS=0`) the old
  speed comes back and the quality does not change. 20 of 20 starts per arm, 10 of 10 for each installed build, a
  30-minute soak (278 and 267 requests) with no error, no amdgpu error. Known upstream test failures on this PC, also
  on untouched upstream: `conversation_snapshot_test` "six more restores allocate nothing on the card" (the ROCm
  runtime takes 14 MiB against a 4 MiB slack) and, new in 0.1.66, `pool_determinism` for Q4_K gate/up with Q4_0 down
  on the CPU path (Ryzen 5 3600). The old engine and config stay as the way back
  (`engines/ray-0.1.44.1`, the data disk's `config-backups/strata-coder-iq1_m.json.bak-20261122-pre0165`).
- **0.2.21 (2026-11-24), engine, switched 2026-11-24:** branch `ray-engine-67` is upstream v0.2.21 with the same five
  commits as `ray-engine-66` on top (the bf16 state codec, the GENI / `--cvec` / STOP fixes, the two Qwen3.6 fixes and
  two test / build fixes); all five applied unchanged. Upstream's #6833 (an agent's older conversation snapshot, a prefix
  of the newer one, is dropped instead of written to the SSD tier) sits next to the codec in the conversation cache;
  the codec, file, spill and cache tests pass with both (59, 223, 150 and 14,408 checks). Upstream's fix of our report
  #6754 makes `pool_determinism` pass on the Ryzen 5 3600 again. Installed as `engines/ray-0.1.67/strata`
  (`0.1.67+ray`), same build options. Against 0.1.66 on the live config (data disk `ab-0.2.21/run-1636`): the same
  answers (4,995 positions, 100.00 % top-1, KL 0, perplexity 5.193 for both), prompt reading the same (623 / 844 against
  627 / 839 tok/s at 4K / 16K), decode within the round-to-round spread (chats +3 to +4 %, 4K -7 %, 16K -4 %, medians of
  4 rounds; the rounds spread 27-32 and 34-42 tok/s), 10 of 10 starts. On HIP, 0.1.67 goes back to 0.1.65's adaptive
  expert values for a cache holding 15-65 % of the experts (#6791, `STRATA_ADAPT_MID=1` keeps 0.1.66's); measured on
  0.1.66 here at 26.9 %, the two sets are level (+0.4 % over five requests, data disk `adapt-20261124/run-1451`).
  Known upstream failures on this PC: `conversation_copy_streams_test` (the card's first copy stream takes 148 MiB
  against 16 MiB; the test is unchanged since v0.2.20) and four side programs that do not link (`pinned_shared_test`,
  `strata-concurrent`, `strata-load`, `strata-overlap`: `expert_layout()` missing; upstream builds only `strata`). The
  way back: the data disk's `config-backups/strata-coder-iq1_m.json.bak-20261124-0166`.
- **Qwen4-35B-A3B in the model menu (2026-12-05), serve part of 0.2.26-0.2.28:** the web app's model menu lists the
  coder and Qwen4-35B-A3B Compact, and a switch runs each with its own settings.
  - Ported from v0.2.28, same names: `serve/qwen4_dialect.py` unchanged; `serve/qwen4_kind.py` and
    `serve/qwen4_family.py`, the parts of upstream's `serve/qwen4_kind.py` and `strata_control/qwen4_family.py` used
    here. The hooks: the engine's own start (only the flags `strata-q4-lite --serve` takes, then `--mtp FILE --spec 2`)
    and request keys (temperature, top_p, top_k, min_p, the penalties, seed: any other key is `ERR unsupported key`),
    Qwen4's effort words (medium is high, max is xhigh: its template raises on both), the thinking state, its end
    tokens, logprobs and logit bias refused with a reason, and upstream's model-card sampling (thinking 1.0 / 0.95 /
    20; thinking off 0.7 / 0.8 / 20 with presence penalty 1.5). The card table holds only Qwen4, so the coder's
    sampling does not change.
  - Shortened, because upstream's read the install checks of `strata_control`, which this fork does not have: the
    engine's start takes the config's flags as written. Not ported: Qwen4's GGUF route, Loop, parallel requests,
    pictures, and upstream's mapping of a `--kv` word the engine does not take.
  - The engine is `engines/q4lite-0.2.28-local/strata-q4-lite` on the data disk: upstream v0.2.28 with the local fixes
    of the Qwen4 trial (branch `qwen4-local-fixes-0228` in the data disk's `wt-qwen4`, dff799e2f); replaced on
    2026-12-06 by the checkpoint engines below. The config
    `strata-qwen4-35b-a3b-compact.json` (git-ignored) is the trial's measured setup: MTP, `--kv int8`, `--elastic kv`,
    the int8 and GDN prompt switches, effort high, no loop recovery. That setup scored 34/40 on the 40 problems on
    upstream's server, against the coder's 38/40 (shared memory store, `decisions/qwen4-compact-trial-2026-12-05.md`).
  - A switch now applies the new config's sampling, thinking level, effort position (`--tail-role-token`), thinking
    budget, loop recovery and its own Chat settings file, all checked before the old model is unloaded (a missing
    model file too; a missing draft layer file starts Qwen4 without it, with one line in the log, as upstream does).
    Before, a switch kept the start config's, and a switch back to the coder lost its effort-at-the-end argument.
    `main()` and `switch_model` share `Service.config_settings`.
  - Hy4-Flash (about 1.3 tok/s here) and Q2_0 General, both unused, left the menu: their configs and `run-q2_0.sh`
    moved to the data disk's `configs-off/`. The models stay; moving a config back lists it again. The menu's own
    fallback options (`serve/web/index.html`, shown until the list is read) are the two models.
  - Ray names the model that runs. His persona said "Qwen3.8-Flash-Next Coder" while Qwen4 ran: the name was fixed
    text. It is now `DL_MODEL_NAME` in the running model's settings profile (`~/.config/dl-ai/models/<id>.json`), else
    the id from `/health`; the prompt is built again at each request, so a switch shows at the next one. For the coder
    the persona stays byte for byte the old text. The same name is used by the Android app's Ray chat when the session
    daemon is down, the identity tool (`tools/ray_identity_mcp.py`, which now also reads the engine settings of the
    config that runs after a switch), and the chat export header.
  - The web app no longer saves its own copy of the Chat settings for a model that has none. On each page load and
    each time the drawer opened, a server with no Chat settings got the browser's copy; after the switch that copy (the
    coder's temperature 0.6) was saved for Qwen4, whose model card says 1.0. `GET /settings` now also returns
    `model_defaults`, what the running model uses while nothing is saved (its model card, then its config's
    `sampling`); the drawer shows those, and only Apply saves. "Reset to defaults" removes the settings saved for the
    running model (`{"defaults": null}`) instead of saving the coder's values, and a model switch reads the new
    model's settings into the page.
  - Tests: upstream's `test_qwen4_dialect.py`, `test_qwen4_render.py` and `test_qwen4_serve_e2e.py` (with
    `tools/q4s_mock_engine.py`, `tools/qwen4_tok_intake.py` and `tests/data/qwen4/`), skipping 18 cases of what is not
    ported; a new `test_qwen4_switch.py`; `test_family_name.py` expects the new arch, as upstream's does. The way
    back: remove `strata-qwen4-35b-a3b-compact.json` from the repo root.
- **Qwen4 re-reads less (2026-12-06):** on 2026-12-06 before these changes, 13 requests read their whole prompt again
  (492 s) and 5 replies paused at their thinking budget (253 s).
  - Server: at the thinking budget the follow-up continues the engine's state. The engine makes a few tokens past the
    server's cut (an MTP window, a late STOP); the follow-up left them out and read the whole prompt again (29K tokens,
    40 s). The STOP drain keeps them (`StrataEngine.overrun`) and they go into the reply before the wrap-up
    (`serve/test_wrap_up_overrun.py`). The `done:` log line names each pass's reused tokens; `tools/q4_reuse_report.py`
    sums them per request and day.
  - Ray: Qwen4's profile keeps the top of the prompt the same through a conversation (thinking off at the end of the
    prompt, a level that only goes up, a fixed MCP set, a frozen system prompt; docs/RAY_SETUP.md). Thinking off at the
    end was measured on 16 easy prompts against true off: same answers, median 0.55 s.
  - Engine: `engines/q4lite-main-ckpt4a/strata-q4-lite` on the data disk, built from upstream main (209be8e61) with
    this fork's KV-room commit and prompt checkpoints (branch `qwen4-ckpt` in the data disk's `wt-qwen4-ckpt`,
    `src/q4lite/q4_ckpt.hpp`). A checkpoint is the engine's whole sequence state copied to RAM bit for bit, at the end
    of the tools message and of the system prompt (with their attention cells), at the last `<|im_start|>` and every
    8,192 tokens, and for a conversation another one interrupts (parked, with its cells). A prompt that starts with a
    checkpoint's tokens reads from there. Flags: `--prompt-cache N` (0: off, the engine as before), `--ckpt-ram-mib`,
    `--prompt-cache-every`; the server passes them (`STRATA_SERVE_FLAGS`). Measured greedy against a fresh read with
    the same chunk splits: identical answers; a new message in the same conversation 5.0 -> 2.9 s, a retry 5.0 -> 2.6 s.
    Saving takes 14-30 ms, restoring 5.5-15 ms. Chunks now end at the checkpoint points, so a fresh answer's wording
    can differ from the old engine's, as with any change of chunking.
  - Context 65,536 -> 131,072 (`--max-ctx`), `--prompt-cache 64 --ckpt-ram-mib 4096` (2048 since 2026-12-06 22:07, when a global out-of-memory kill took the
    engine at an 85K conversation). All 10,240 experts stay on the
    card up to 262,144; the packed int8 speed copies (1.44 GiB) stay up to 147,456 and are dropped from 163,840 (chat
    decode 64 -> 52 tok/s). Chat decode at 131,072: 64.6 tok/s, as at 65,536. A 123K prompt reads at 549 tok/s
    (737 at 10K), decode 52.9 tok/s. Ray's profile caps what a compaction or handoff keeps at 40,000 tokens
    (`DL_CONTEXT_TARGET`; 60% of 115,072 would be 69K, a 90-120 s first turn). The way back:
    the data disk's `config-backups/strata-qwen4-35b-a3b-compact.json.bak-20261206-pre-ckpt` (engine
    `q4lite-0.2.28-local`, 65,536). The measurements are in the data disk's `qwen4-ckpt-REPORT-20261206.md`.
  - A prompt near the full context (2026-12-07): at 131,072 a 128,201-token prompt worked, and the card peaked at
    16,283 of 16,368 MiB. At 147,456 the copies still load, but a 139K prompt failed: "the KV cannot grow to 132096
    cells: out of device memory". What the engine allocates after it decides on the copies (the MTP drafter, graphs,
    workspace) is about 250 MiB more on this card than the reserve plans for; 131,072 only fits because its start
    had about 300 MiB to spare.
    - First try: a fixed slack on top of the reserve (`STRATA_Q4_KV_SLACK_MIB`, 256; `engines/q4lite-main-ckpt4c-slack`,
      d2925b2fc). With the live flags it cost the copies at 131,072: the eval's load on 2026-12-07 logged "packed S8
      copies 0.00 GiB", so that run decoded about 20% slower.
    - Now (2026-12-07, `engines/q4lite-main-ckpt4d-giveway`, branch `qwen4-ckpt` 0b065eade; live until ckpt4e-pics):
      the copies give way. When the KV cannot get a chunk from the driver, the engine drops its captured graphs and the
      MTP drafter's, frees the copies (every kernel falls back to the file form) and tries again, once, with one line
      in the log. Decode is then as without the copies until the engine starts again. The slack defaults to 0.
      Measured with the live flags (MTP `--spec 2`, `--prompt-cache 64 --ckpt-ram-mib 2048`):
      - 131,072: the copies load and are never dropped; prompts of 102,767 and 128,201 tokens work; chat decode
        67.1 / 67.5 / 59.2 tok/s before them, 67.5 / 67.6 / 59.1 after.
      - 147,456: the copies load; 102,767 tokens work with them; a 139,109-token prompt (it failed before) drops them
        and works; chat decode 66.9 / 67.7 / 59.3 tok/s before, 54.7 / 53.1 / 47.3 after.
      The live context stays 131,072 (the user's choice). Raw data: the data disk's `copiesfix-20261207/`.
    The data disk's `kv-262k-REPORT-20261206.md` has the numbers.
- **Qwen4 pictures (2026-12-07), the serve part of upstream main 209be8e61:**
  - Running Qwen4 with pictures:
    - `--vision`, `--vision-device` and `--vision-max-pixels` reach `strata-q4-lite` only when the program answers
      `vision=1` to `--features` (`serve/qwen4_kind.py`: `features`, `engine_reads_pictures`, copied from upstream).
      An engine without the picture reader starts without them, with one line in the log.
    - A request's pictures go to the engine as `image=<path>` keys after the sampling keys (`serve/engine.py`).
    - The server says it reads images only when the engine started with its reader (`Service.has_vision`). Otherwise
      a picture request gets the same refusal as Hy4's.
    - Tests: `serve/test_qwen4_pictures.py`.
  - The vision file is the data disk's `models/qwen4-35b-a3b/Qwen4-35B-A3B-Vision.strata` (893 MB, sha256 checked).
    Measured with the live config plus `--vision`:
    - The engine keeps 1,137 MiB of the card free for the encoder, so the packed copies are dropped. Chat decode
      falls from 67.0 / 67.7 / 59.2 to 54.5 / 53.2 / 47.5 tok/s.
    - A 128K prompt still works.
    - A 640×400 picture is 260 picture rows, encoded in 0.4-1.5 s. It was described correctly (shapes, colours, the
      text "HARBOUR 42") apart from one invented detail.
    - The reply's `prompt_tokens` counts the picture rows: the engine expands each `<|image_pad|>` and says the whole
      length in DONE (`qwen4_kind.picture_prompt_tokens`).
  - The live config does not have `--vision`.
- **Qwen4 pictures on demand (2026-12-07, this fork):** the reader costs every chat about 19%, so it is started only
  for a picture (`serve/qwen4_vision_demand.py`).
  - The run config says `"vision_on_demand": "<Qwen4-35B-A3B-Vision.strata>"` (or `{"model", "device",
    "max_pixels", "idle_s"}`) in place of `--vision` in `args`. The server then says it reads images.
  - The first request with a picture restarts the engine with `--vision`; the engine cannot add the reader while it
    runs. After `idle_s` (default 600) with no picture and no request running or waiting, the engine is started
    again without it, lazy config or not (2026-12-16; before, a lazy config left it unloaded, so the web app showed
    the model unloaded and the next message waited about 7 s for the load). An engine unloaded meanwhile stays
    unloaded and loads without the reader at the next request.
  - `StrataEngine.restart` now passes the run config to `__init__` again. Before, a reload of an unloaded engine
    left `engine.cfg` empty, and the first picture after it was refused.
  - Measured on the RX 7600 XT, idle 90 s: text before 66.8 / 67.6 / 59.2 tok/s with the copies; the first picture
    took 11.2 s (8.6 s of it the restart), answered right, `prompt_tokens` 300; its follow-up 1.0 s with no restart;
    90 s later the engine unloaded, and the next text request loaded it without the reader (66.5 / 67.1 / 58.9
    tok/s).
  - `"answered_pictures": "note"` in the run config: the engine reuses no cached prompt and runs no MTP for a request
    with a picture (upstream's `q4_serve.hpp`), and a picture stays in every later request of its conversation, so
    each later message read the whole conversation again. With the setting, a picture the model has answered (an
    assistant message comes after it) is sent as a short note instead; the pictures after the last assistant message
    are always sent. Measured: picture question 16.6 s (with the restart), 1,206 prompt tokens; the first text
    follow-up read its 1,012 tokens again once (the picture became the note), the next one reused 1,038 of 1,058
    and decoded at 62.0 tok/s with MTP.
    Off since 2026-12-07 10:50 (the setting stays, unset in the live config): the engine now continues a prompt past
    pictures (below).
  - **Picture prefix reuse in the engine (2026-12-07):** the patch SageBilt posted on upstream #8507 (against
    209be8e): the engine remembers each resident picture's start, length and a hash of its rows and M-RoPE
    positions, and continues the state only when the pictures below the resident position are the same. Applied to
    `qwen4-ckpt` with one addition: a resident state with pictures is not parked as a prompt checkpoint (only a
    picture request could continue it, and a picture request restores none). Branch `qwen4-ckpt-pics` (c6e0cb0a9),
    installed as `engines/q4lite-main-ckpt4e-pics`; live until ckpt5-disk (below). Measured on the live config with the
    note off: text follow-ups in a picture chat reused 1,224-1,307 of 1.2-1.3K tokens and 30,261-30,294 of 30.3K
    (38.5 s -> 0.7-0.9 s); a different picture of the same size was read again and answered from the new picture; a
    text-only chat afterwards saved checkpoints and reused as before. With the note on it gained nothing: the first
    picture restarts the engine for the reader, and the note makes the next request differ from the resident
    state. The cost of the note off: a conversation with a picture decodes without MTP (about 52 tok/s against
    about 65). Raw data: the data disk's `sagepics-20261207/`, `picslive-20261207/`, `picsnote-20261207/`.
  - Tests: `serve/test_qwen4_vision_demand.py`.
- **Qwen4 checkpoints on disk (2026-12-07, this fork) and the live engine's branch:**
  - Engine (branch `qwen4-ckpt-disk`, e29412625, on `qwen4-ckpt-pics`): picture conversations keep checkpoints and are
    parked too; checkpoints also go to disk (`--ckpt-dir`, `--ckpt-disk-mib` 8192, `--ckpt-disk-idle-ms` 2000,
    `--ckpt-disk-min` 1024), written on a writer thread after 2 s idle and at exit; with checkpoints on, prompt chunks
    also end at every `<|im_start|>`, so a restore equals a full read. The engine deletes files of another build,
    model file or KV format at start. Server: `serve/qwen4_family.py` passes the four flags (13d4dea29); the live
    config sets `--prompt-cache 64 --ckpt-ram-mib 1024 --ckpt-dir` (a folder on the data disk). Live since
    2026-12-07 19:04 as `engines/q4lite-main-ckpt5-disk`.
  - Measured on the RX 7600 XT, Compact, int8 KV, `--elastic kv`, 131,072 context, MTP K=2, greedy 48 tokens (data
    disk `ckpt-disk-20261207/`), tokens equal to a full read in every case: a 21,678-token text prompt after QUIT and
    a restart reused 19,505 from disk, first token 3.86 s against 31.73 s; a 7,588-token picture prompt after a
    restart reused 7,581, 2.20 s against 12.15 s. Files are about 14 KiB per token (149-332 MiB for 7.6-24K tokens).
    The chunk ends cost full reads 1-3% (21,678 tokens 31.7 s against 30.7 s).
  - Since 2026-12-10 18:36 the live engine is `engines/q4lite-main-ckpt6-hipgrow`: `qwen4-ckpt-disk` plus upstream
    5173db096 (on HIP the elastic K/V maps a pool's chunks before it zeroes any; a start race seen on an R9700),
    picked with `-x`. 30 cold starts with the live flags: 20/20 with it, 10/10 without (the race never showed on
    this gfx1102), MTP output identical to plain in all 60, the same speed (plain 51.6, MTP 70.7 tok/s median; data
    disk `hipgrow-20261210/`).
  - Branch `ray-qwen4-engine` (2026-12-11) names that build's commit, d31201f3f; the steps before it
    (`qwen4-ckpt`, `qwen4-ckpt-pics`, `qwen4-ckpt-disk`) are in its history. Of the trial's four local fixes on
    `qwen4-local-fixes-0228`, three are replaced or not needed: the KV room by 8d3f46f1a, `--elastic` reaching the
    engine by `serve/qwen4_family.py` (the live config passes `--elastic kv`, so the engine's own `auto` does not
    matter), and loop recovery by the server's port of upstream PR #8215; the `STRATA_Q4_ELASTIC_TRACE` print was
    for debugging. Not in the live engine nor upstream main (7db50583b): the MTP drafter taking its card memory
    before the experts are placed (d9d30c13e). It matters only when the experts do not all fit on the card (a card
    held to 10 GiB, or the Balanced tier on 16 GB); the live Compact puts all of them on the card
    (its start on 2026-12-11 10:00: "experts: 10240 in VRAM (8.00 GiB), 0 in pinned host memory").
  - Since 2026-12-15 01:05 the live engine is `engines/q4lite-53f58154d-packs8`, from branch `ray-qwen4-engine-2`:
    the eight fork commits of `ray-qwen4-engine` picked with `-x` onto upstream main 53f58154d (d31201f3f is upstream
    already). Conflicts in `q4_main.cpp`, `q4_mixers.hpp`, `q4_serve.hpp`, `q4_model.cu` and `q4_model.hpp` were
    side-by-side additions, kept both. One change in the give-way commit: with `STRATA_Q4_PACK_S8` the trunk is
    packed in place and `packed_bytes` counts it too, so the hook acts only on real copies (`has_packed_copies()`;
    `drop_packed_s8()` frees and subtracts only those). The old engine stays installed as the way back (config
    backup `config-backups/strata-qwen4-35b-a3b-compact.json.bak-20261215-pre-packs8`).
  - `STRATA_Q4_MTP_KV_PROMPT=1` (2026-12-18, this fork, opt-in; live since 2026-12-18 18:11): the draft layer ran its whole layer
    (queries, attention, output, experts) over every row of every prompt chunk, though later drafts read only its K/V
    cells and indexer keys from those positions. With the switch, every chunk but the last writes just those
    (`Q4Mtp::step_kv`, mode 3; `AttnOptions::kv_only` stops `attn_run` after the appends); the last chunk runs the full
    pass for the first draft. Branch `ray-qwen4-engine-2` (b1f93ed25, dfa97693b), installed as
    `engines/q4lite-53f58154d-packs8-mtpkv`. Measured on the RX 7600 XT with the live flags (data disk
    `mtpkv-20261218/`): engine alone, the draft layer's share of a prompt went from 0.42 / 1.70 / 6.64 s to 0.16 /
    0.35 / 1.12 s at 4K / 16K / 60K, with the same acceptance and rounds on all 11 prompts in 4 runs and every answer
    the plain one; through the server against the live engine, 2 rounds, prompts 1011 -> 1107, 985 -> 1081 and
    923 -> 1014 tok/s (x1.095-1.098), decode 66.1 tok/s both, all 24 answers identical. Live: the Qwen4 config's `exe`
    is that folder and its `env` has the switch (old config kept in `config-backups/`); a first 19.6K-token prompt
    after the restart read at 1022 tok/s.
- **The menu's model survives a restart (2026-12-07, this fork):** the server's unit starts the run script's model
  (the coder), so a restart by the watchdog, a test or a reboot dropped the model picked in the web app's menu. With
  `STRATA_REMEMBER_MODEL=1` (`serve/model_pick.py`; set in `tools/systemd/strata-server.service`) a switch that worked
  saves the config's file name in `~/.local/state/strata/last-model.json`, and the next start uses it instead of
  `--config`, while it is still a model config in the same folder. Without the variable nothing is read or written,
  so test servers started by hand do not change it. Checked on a lazy server on another port: a switch to Qwen4,
  then a restart came up on Qwen4. Tests: `serve/test_model_pick.py`.
- **Qwen4 thinking that filled with "hmm" (2026-12-06):** Ray's lean budgets (1024 / 2048 / 4096) cut Qwen4's
  rounds, and the server ended each cut round with its wrap-up sentence. Qwen4 keeps its thinking in the
  conversation, so later rounds copied the pattern and filled their thinking with "hmm" until the cut came again.
  - `tools/dl_effort.py`: `DL_THINKING_BUDGET` (a model's profile) is one budget for every thinking level, the
    sticky "none" case included; Qwen4's profile sets 16384. The coder keeps the tiers.
  - Measured on an isolated daemon with the live Qwen4 config, two coding tasks in act mode (166 s and 56 s, 11 tool
    calls, both done): 0 budget cuts, 5 "hmm" in 1,144 words of thinking.
  - Tests: `tools/test_dl_thinking_budget.py`.
- **A turn that looped on `echo` (2026-12-06):** on Qwen4 Ray asked for Playwright and Proton in one `mcp` call;
  Proton took the tool list over the 45-tool cap, which turned Playwright off again while Ray was told it was on. His
  next enable was refused for want of a reason, and he ran `echo "loop257"` and the like for 17 minutes (190
  rounds); the edit-first watchdog's two notes did not stop it.
  - `tools/dl_mcp.py`: the cap never turns off a server turned on or used in the same turn (a default server is still
    a candidate, the last one); the `enable` answer names what the cap turned off; a server on earlier in the turn
    passes the reason check.
  - `tools/dl_cli.py`: rounds whose commands only print (`echo`, `printf`, `true`, `:`) get a note after 4 in a row
    (`DL_NOOP_NOTE_AT`) and end the request after 8 (`DL_NOOP_STOP_AT`), yolo included. Tests:
    `tools/test_dl_noop_guard.py`, `tools/test_dl_mcp.py`; checked on an isolated daemon with a stub engine that
    answers with echo commands for ever (stopped after 8 requests).
- **The DeepSeek helper failed silently (2026-12-06):** every DeepSeek call of the day failed, and Ray never said
  so. `tools/deepseek_mcp.py` ran on the system `python3` through the `openai` package, which loads the system's
  pydantic; a system update left `python-pydantic` 2.14.4 (Arch `extra`) with `python-pydantic-core` 2.50.2
  (`cachyos-extra-v3`, which lags), so the server stopped at its first import. The helper logged that and went on.
  It was also never asked when Ray was stuck: the loop guard's retry skipped the round-end check, two thinking loops
  needed a failed result as well, and the done check's "nothing changed" stop never asked.
  - `tools/deepseek_mcp.py`: on the standard library (urllib), with the same tool, ladder, retries (2, on connection
    errors and 408 / 409 / 429 / 5xx, honouring Retry-After) and error texts. `--check`: the key is set and `GET
    /user/balance` answers (free), one line, exit 0 or 1. `--models`: what the account lists and the order each call
    tries. Tests: `tools/test_deepseek_mcp.py`, a fake API on 127.0.0.1 with the server under `python3 -I -S`.
  - Every failure is told: a server that does not start gives a warn notice ("DeepSeek helper unavailable: ...");
    the daemon runs `--check` at start and every 6 h (after a failure again in 1, 2, 4, 8, 16 min, then every 30 min), and a failed check gives each session
    one warn notice; `/status` has a DeepSeek line (off, paused, ready with the balance, or unavailable since when).
  - The helper steps in: two thinking loops are enough on their own (repeated calls still need a failure), the loop
    guard's retry runs the same check as the round end, and the done check asks DeepSeek (Flash) once before its
    stop, with one more send-back for the advice. Tests in `tools/test_dl_advisor.py`; checked on an isolated
    daemon with a stub engine (the check's warning came once per session, and `/status` showed it).
  - Checked live with the key: balance answered, the account lists `deepseek-flash` and `deepseek-v4-pro`, and a
    call through the server answered from `deepseek-flash`.
- **Tools turned on mid-conversation read the whole conversation again (2026-12-07):** Qwen4's template writes the
  tool list right after its first sentence, and its engine reuses a prompt only while the next one extends it. On
  12-06 and 12-07, 14 requests right after a server came on or was pushed out (pc_music 4, Playwright 3 and one
  push-out at the 45-tool cap, Proton 3, DeepSeek 3) read the conversation again: about 173K tokens, 10-60 s each, the
  worst 46K (`tools/q4_reuse_report.py`, matched against Ray's transcripts).
  - Server (`serve/qwen4_dialect.py`, `serve/frontend.py`, `serve/service.py`): `chat_template_kwargs
    {"prompt_tools": [names]}` for Qwen4 lists only those tools in the system header; every declared tool stays
    callable with typed arguments. Without the key the prompt is byte for byte as before.
  - Ray (`tools/dl_prompt.py` `conversation_tools`, used in `dl_cli.chat_turn_in_context`), with `DL_TOOLS_AT_END`
    in a model's profile (Qwen4's): the tools a conversation starts with are its header, kept with the frozen system
    prompt; a tool that comes on later is shown once as a `<new_tools>` note on the newest user or tool message, and
    stays declared after its server goes off. The header starts again when the system prompt is rebuilt (mode,
    workspace, compaction, handoff).
  - Tests: `serve/test_qwen4_render.py` (`PromptTools`), `tools/test_dl_tools_at_end.py`, including a check on the
    vendored Qwen4 template that the prompt from before a server came on is an exact prefix of the one after (and is
    not without the setting). Checked on an isolated daemon with a stub engine: the header stayed at 15 tools on every
    request and after a daemon restart, the fake server's tools were shown once on the enable's result, and the
    model's call to one of them ran.
  - Live from 17:12 with `DL_MCP_FIXED` emptied (every MCP server on demand). `tools/ray_toolchoice_bench.py`, one
    run per case on the live Qwen4 (RX 7600 XT): before (fixed set of five on) 12/12 asks reached a right server and
    0/15 stayed without one (the fixed set counts); after, with `DL_MCP_AUTO_ROUTE=0`, 15/15 and 12/12; with
    `=1`, 15/15 and 12/12. After an enable the engine read only what was new (for example 1,251 of 12,174 tokens). With
    routing off, a new conversation at the same thinking level reuses the shared first 5,444 tokens (the start was
    about 10.8K tokens and read in full before); with routing on, the servers the router picks go into the header, so
    7 of the 15 new conversations were read in full (5.6-8.9K tokens, 8-12 s). Full re-reads: 6 (64 s) in the
    routing-off run (the restart, two thinking levels, three after the engine restarted with its picture reader for
    a Playwright screenshot), 12 (102 s) in the routing-on run.
- **The coder gets the same (2026-12-07):** the coder's template (Qwen3.8-Flash-Next IQ1_M) also writes the tool list
  into its first system block. The server takes `prompt_tools` for every family but Hy4 and Inkling, and the Qwen
  form's renders use it: the plain one and #458's effort-at-the-end parts (history, full, mine), and `strata_prefix`'s
  `head_ids`. The coder's profile turns on `DL_SYSTEM_PROMPT_FROZEN` and `DL_TOOLS_AT_END` and empties `DL_MCP_FIXED`;
  routing and idling stay at their defaults.
  - Tests: `serve/test_coder_prompt_tools.py` on the coder's template (vendored in
    `tests/data/qwen3next-coder/`), at the default effort and at low with the effort at the end: only the named tools
    are in the header, without the key every render is as before, the template never gets the key, a call to a tool
    left out of the header is parsed with typed arguments, and `head_ids` agrees with the prompt.
    `tools/test_dl_tools_at_end.py` checks on the same template that the prompt from before a server came on is an
    exact prefix of the one after (up to the effort turn at low) and is not without the setting.
  - Checked on an isolated daemon with a stub engine that names the coder's model and the coder's profile: the
    header was the same 15 tools on all 4 requests, and the fake server enabled mid-turn was shown once as a
    `<new_tools>` note on the enable's result; the model's call to its tool ran. Measured live below ("Live on the
    coder").
- **Every new conversation starts the same, and a thinking level change is a note (2026-12-07):** the other causes
  of a full re-read on Qwen4 after tools at the end.
  - Routed tools at the end: the servers the router or a prompt's origin turns on at a conversation's start are shown
    at the prompt's end too (`McpRegistry.late_names`), so the header no longer depends on the first prompt's words.
    A normal turn now routes with its client's origin (before, only a queued one did, so the phone's server did not
    come on for a phone prompt).
  - MCP idle shutdown back on in Qwen4's profile (`DL_MCP_IDLE_TURNS` taken out): with tools at the end a server
    that goes off changes nothing in the prompt; its tools stay declared and a call starts it again.
  - `DL_EFFORT_AT_END` with `DL_EFFORT_START high` (`dl_effort.noted_effort`): every request's first sentence is
    "Reasoning effort is set to high.", and a turn that wants another level gets the template's own sentence at the
    end of its newest user or tool message, once per change (medium is high's sentence, off is the template's
    thinking-off at the end). Measured on a test server with the live config, 6 arithmetic and counting questions,
    2 runs each (12 answers per arm): header high 12/12 right, mean 541 completion tokens; header low 10/12, 203;
    header high with a low note 12/12, 193; header low with a high note 12/12, 330. A low note lowers fully; a high
    note raises only part of the way, so the header is high. One-turn questions only: not measured on notes after a
    tool result, several level changes in one conversation, or a note after a picture.
  - Fixed from an audit of the plan (Antigravity, three models): the in-session handoff's prompt stayed in the
    conversation once a level note changed its text (now removed by identity); the context-overflow retry built a
    compaction's new header from the tools shown before, servers gone off included, and dropped the level note; a
    rebuilt system prompt now keeps the tools whose `<new_tools>` notes are still in the conversation declared and
    out of the header (`dl_prompt.noted_tools`); `/rewind`, `/edit` and `/branch` keep a frozen system prompt and its
    header instead of building them again (the kept part was read again), unless a memory note was cut; quotes of
    the user's prompt (a handoff's task line, the finish review, `/sessions` search) leave Ray's notes out
    (`dl_prompt.without_notes`).
  - Checked on an isolated daemon with a stub engine, Qwen4's profile and a fake server tied to the phone's origin:
    the phone prompt turned the server on by its origin and showed it at the end; the system message was the same on
    every request across `/rewind`; a real in-session handoff sent the low note under the high header and the next
    request had no handoff prompt in it.
- **Live on the coder, routing off, and its note lists tools bare (2026-12-07):** the coder's template prints each
  header tool as the bare function object (the server unwraps the tools it is sent), while Ray's `<new_tools>` note
  wrote the wrapped `{"type": "function", ...}` form, so a tool shown later looked different from the header's.
  `DL_TOOLS_NOTE_FORM=bare` in the coder's profile writes the note bare; `dl_prompt.noted_tools` reads both forms back
  as Ray's tool with the same hash (Qwen4 keeps the wrapped default, which its template uses). The coder's profile
  also gains `DL_MCP_AUTO_ROUTE=0` (as on Qwen4) and its `DL_MODEL_NAME`, and went live with tools at the end.
  `DL_EFFORT_AT_END` stays Qwen4's: its level words and its thinking-off at the end are Qwen4's template's; the
  coder's server already puts a low level at the prompt's end (`effort_position`).
  - Tests: `tools/test_dl_tools_at_end.py` renders through the server on both real templates that a tool's line in a
    note equals its line in the header (and that the wrapped note differs on the coder's), and that a bare note reads
    back as the declared tool and is not shown again.
  - Measured on the live coder with `tools/ray_toolchoice_bench.py` (27 cases) and `tools/q4_reuse_report.py` over each
    run. Before (routing on, the old profile, 1 run per case): 15/15 no-server and 12/12 server runs right; 55
    requests read 119,694 of 389,764 prompt tokens, 15 of them from the start (155 s), 8.3 s of prompt reading per
    request. After (3 runs per case): 45/45 and 36/36 right; 252 requests read 148,106 of 2,069,944 prompt tokens, 1
    from the start (8 s, right after an unrelated 3,382-token request), 1.8 s per request. A server turned on
    mid-conversation read only the new part (3,101 tokens: the note and the tool's result).
  - The engine's conversation disk tier is now kept across restarts (`--conversation-spill-persist` in the coder's
    run config, not in git) but did nothing in these runs: the engine turns its RAM conversation cache off when free
    RAM is short ("not enough free RAM to park conversations", both starts of 2026-12-07 evening), and the disk tier
    only takes what that cache pushes out. Not measured.
  - In the before run the coder's engine froze reading an 8,726-token prompt (5 tokens from its end, no CPU or disk
    for 180 s); the server's stall check ended it and it started again in about a minute. Cause not known.
- **0.2.30, 0.2.31 (2026-12-12, 2026-12-13), ported 2026-12-14:** one fix, upstream #8545 (`3da252681`,
  `f9fe657af`, `c1fb2a037`, same names). The web Monitor took a one-token request's decode rate at face value: its
  first token comes with the prefill, so the decode time is a few milliseconds of bookkeeping and the rate read
  thousands of tokens a second (upstream saw 6,666.7 t/s on Compact). The Decode card and the state line now skip a
  last request of one token (`lastDecode`), and the totals line gives no rate when every request gave one token.
  This web app has no run average on its cards (upstream's community patch is not here), so the guard went onto
  `renderTotals` instead; `serve/test_speed_average.py` is upstream's test cut to what applies (3 of its 5 checks fail
  without the change). Nothing else applies to this PC: the releases are mostly Intel Arc (SYCL), the Qwen4 .strata v3
  files and their main-engine route (NVIDIA and Intel only; v3 measured slower here on 2026-12-13), and upstream's
  installer and desktop app. The engine changes since the live engine's base were reviewed on 2026-12-11; none
  changes the HIP default path.

  Two opt-in engine switches measured on 2026-12-14 (RX 7600 XT gfx1102, Compact v2, live flags; arms alternated,
  each run twice; nothing live changed):
  - `STRATA_HIP_WMMA=1` (Qwen4's prompt attention on the matrix cores, already in the live engine): prompts +18% at
    4K and +21% from 16K to 64K engine alone (64K: 780 -> 943 tok/s), +16% / +21-22% through the server (64K: 672
    -> 821). Decode unchanged (plain 55.3, MTP 73.3 tok/s; MTP identical to plain 8/8). Not bit for bit:
    teacher-forced KL 2.6e-3, same top-1 token 98.1% (1024 positions), about what the int8 KV costs against fp16
    KV (3.6e-3 / 98.1%, 2026-12-06).
  - `STRATA_Q4_PACK_S8=1` (upstream ba3f128c5, the S8_K trunk packed in place), on upstream main 53f58154d built for
    gfx1102: the trunk takes about 1.4 GiB less (2.11 GiB + 1.44 GiB of packed copies -> 2.16 GiB, the engine's
    load lines), prompts +6-7%, decode -3% plain and -2% with MTP, and not exact on HIP (KL 3.1e-3, top-1 98.0%),
    though upstream registers it as not lossy. Upstream main without the switch gives the live engine's answers bit
    for bit.

  Both are live since 2026-12-15 (the user's yes): `STRATA_HIP_WMMA=1` in the Qwen4 config's `env` since 00:19, and
  since 01:05 the engine `engines/q4lite-53f58154d-packs8` with `STRATA_Q4_PACK_S8=1` (branch `ray-qwen4-engine-2`,
  below). Checked before the switch (data disk `packs8-20261215/`), arms with WMMA on:
  - Without the pack the rebased engine gives the old live engine's answers bit for bit (KL 0, 1024/1024). With it:
    KL 3.4e-3, same top-1 98.0%; prompts engine alone 947-1026 -> 1015-1097 tok/s (+7%, two runs each); decode plain
    55.4 -> 53.5 (-3%), MTP 73.4 -> 72.4 tok/s (-1.4%), MTP identical to plain 8/8. The trunk loads "packed S8 in-place
    1.52 GiB" with no copies; the KV reserve at load 1.80 -> 2.78 GiB.
  - ctest 6/6; 20/20 cold starts with the live flags, identical output; through the server prompts of 4K-64K at
    869-963 tok/s (821-899 on 2026-12-14 with WMMA alone); two conversations parked and restored answer as straight
    through (4/4); a restart restores a conversation's turn point from disk (3,798 tokens in 60 ms); a two-turn picture
    conversation reuses 336 of 358 tokens. A 125,774-token prompt fills the 131,072 context with no KV fallback on
    either engine (old 766 tok/s, new 813; the decode after it 65.6 against 59.7 with MTP, one run each, not
    repeated). No amdgpu errors.
- **0.2.29 (2026-12-08), serve part and the Qwen4 draft layer:** one fix, from `a16119dac` (same names and bodies).
  Three or more backticks right before `</think>` are a code fence the model closed, not an inline quote of the tag,
  so the answer after it is no longer kept as reasoning (an empty reply); the quote-span parity is taken from the
  parser's tracked state, so a delta that carries the fence, the tag and the answer at once (MTP drafts) ends the
  thinking too. Upstream measured empty answers on GSQ-RCO IQ3_XXS 16 of 60 before, 0 of 220 after; not measured
  here. It is in `OutputParser`, so the coder and Qwen4 both have it. Its 3 new tests fail without the change;
  `serve/` 1500 passed, 45 skipped. Live since the 2026-12-08 15:49 server restart.

  Qwen4's MTP draft layer is Qwen's 2026-12-07 file (`Qwen4-35B-A3B-MTP.strata`, same name and size, SHA-256
  `33251c4b...`). Engine alone on the live engine and flags, greedy, 8 chat prompts of 512 tokens, order old, new,
  old, new: both layers gave the plain answers on 8 of 8 prompts; MTP decode 68.0 / 70.4 against 72.8 / 72.9 tok/s
  (+3.6% on the second pair), 2.19 against 2.27 tokens per verify round, the same 31 ms verify round. The earlier
  file is kept beside it as `Qwen4-35B-A3B-MTP.strata.bak-20261204-cotrained`. The rest of 0.2.29 is NVIDIA
  engines, DFlash2 (NVIDIA only), the GSQ-RCO builds and the desktop app.
- **0.2.25-0.2.27 (2026-12-03 to 2026-12-05), ported 2026-12-05:** two fixes. Engine: upstream's CPU expert pool fix
  `af34ea030` (0.2.25), cherry-picked unchanged onto `ray-engine-67`. A worker that slept through a prefetch could wake
  after the host had moved on and spin in the prefetch's barrier for ever; `wait_parked` now also waits until every
  worker has finished the prefetch's epoch. `pool_tasks_test` passes 5 of 5 runs and `pool_test` has no failures.
  Installed as `engines/ray-0.1.67b/strata` (`0.1.67+ray.b`), same build options. Measured with `strata_bench.py
  --long --clients 4` on the live config, the speed is the same as 0.1.67's on 2026-12-03:
  - chat decode 31.1 against 30.1 tok/s;
  - prompt reading at 4K / 16K / 32K: 713 / 867 / 868 against 712 / 868 / 863 tok/s;
  - agent decode 32.9 against 34.2 tok/s;
  - 4 clients 23.7 against 23.4 tok/s.

  Serve: a NaN or Infinity sampling value is a 400 that names the field (`0703867d1`, 0.2.26). Python's json reads
  them, and before this they reached the engine. The rest of the three releases is Qwen4-35B-A3B on a separate engine
  program (`strata-q4-lite`), other cards and the desktop app. Qwen4 Compact was tried on this PC and not made the
  default (shared memory store, `decisions/qwen4-compact-trial-2026-12-05.md`); it is the model menu's second entry
  since (above). The way back: the data disk's `config-backups/strata-coder-iq1_m.json.bak-20261205-pre0167b`.
- **0.2.24 (2026-12-02), serve part (2026-12-03):** one fix, from `a0fb0aa89`. A JSON `<tool_call>` that the parser
  cannot read as a call is counted as unread markup and keeps the newline in front of it, the names in JSON openers are
  read, and the one retry for a call that names an undeclared tool names it and the closest declared one (before, the
  note said only "not in a form that can be read"); the note shows the call form of the model's own parser. Upstream's
  tests came with it, and one more for the Qwen template. Not ported: `strata_min_completion_tokens`, which needs the
  context error of #4838 and the reply floor of #5924 (this server has neither; Ray keeps 16,000 tokens free). The rest
  of 0.2.24 does not run here (Hy4-Flash GGUF on NVIDIA, Inkling, other cards, two-GPU mode, the desktop app). Engine
  0.1.72 rewrites the CPU, HIP IQ3/IQ2 and dequant code without the llama.cpp tree, said to give the same bits; the
  `iq_avx2.cpp` kernels are unchanged and `--deterministic` only sets three settings 0.1.67 has, so the engine stays
  on `ray-engine-67`.
- **0.2.22, 0.2.23 (2026-11-25, 2026-11-27), serve part (2026-11-27):** two fixes. `/v1/responses` sends a keep-alive
  while a custom tool call (Codex `apply_patch`) is written; before, the stream was silent for the whole call (#7132,
  upstream's test: longest gap under 2 s on a 4.8 s call). The note written when the engine dies no longer blames RAM
  for a crash the system reports (SIGSEGV, SIGILL, SIGBUS, SIGFPE, a Windows crash code); RAM is named only when the
  engine's log says so or the kernel killed it (#7245). Nothing else applies to this PC: almost all of both releases is
  Inkling-2-Mini, other cards and the desktop app. The GGUF stage-pool overrun fix (`34cf13848`) is for a Windows-only
  start-up path, and the 4-row CPU dot kernels (`5bafbe3bc`) exist only for Q8_0, Q4_K and IQ4_XS experts. The engine
  stays on `ray-engine-67`.
- **0.2.21, serve part (2026-11-24):** three changes. An engine that dies three times in ten minutes is not started
  again for a while, and the 503 names its last error line and its log (#6896 #6830 #6849, with upstream's plain
  "could not be started" for a missing engine program, #735). A request's pictures stay in the encoder's cache from
  encoding until the combined file is copied, and a picture the reader cannot open is converted and tried once more
  (PR #4264); this server's `prepare()` is older than upstream's, so the same change was made by hand. Not ported:
  per-key API limits (#5004), the DSpark slot choice and Inkling's own changes (not used here).
- **0.2.18-0.2.20, serve part (2026-11-23):** Inkling-2-Mini and Hy4-Flash run through this server and the web app's
  model menu: upstream's `serve/hy4_kind.py`, `hy4_dialect.py`, `inkling_kind.py`, `inkling_dialect.py` and
  `toolformat.py`, the output parser picked by the chat template, pictures handed to the engine as files, each
  family's thinking words, Inkling's turn opener (#6612), logprobs refused with a reason, and the tokenizer folder's
  pre-tokenizer read (o200k for Inkling, DeepSeek-v3 for Hy4). A model switch now also changes the end tokens, the
  literal tags and the parser (before, they stayed the first model's). From v0.2.20's parser: a tool parameter named
  `function` (#6461) and `mcp__server__tool` name spellings. Not ported: upstream's installer for these models and
  multi-GPU roles.

## The coder's output heads packed in place, and upstream after 0.2.31, 2026-12-15

- **The coder's engine is `engines/ray-0.1.67c/strata` (`0.1.67+ray.c`) since 2026-12-15, with
  `STRATA_Q6_PACKED_IN_PLACE=1` in its config's `env` (the user's yes).** With `STRATA_Q6_PACKED=1` (a gfx11 default),
  the output head and the MTP draft head kept their Q6_K blocks and a packed copy of the same bytes: 497 + 213 MiB of
  VRAM twice. The new switch writes the packed planes over the blocks and frees the copy. Every read of such a matrix
  then takes the planes: the head's MMVQ never falls back to the block kernels, the dense INT8 and interleaved paths
  step aside (neither runs on HIP), and the MTP and DFlash2 row gathers rebuild block rows from the planes. Branch
  `ray-engine-67-q6inplace` (`8fe71a08d` on `ray-engine-67`, worktree `Strata-data/wt-engine-67`), off by default.
  Measured on the RX 7600 XT with the live coder config (data disk `q6inplace-20261215/`):
  - 4096 rows gathered from the planes equal the block rows, for both heads (`STRATA_Q6P_INPLACE_CHECK=1`).
  - `tools/quant_quality.py` with the same expert slots in every arm (one VRAM slot, then 1,942): the new engine with
    the switch on and with it off scores byte for byte as the old live engine (4,995 positions, KL 0). With
    `--gpu-experts auto` the freed VRAM gives the new engine more slots (4,045 against 3,789), and the scores then
    differ (top-1 94.85%, KL 0.022): an expert not in the cache is computed on the CPU, whose sums are not the
    card's. The live engine's scores move the same way with the VRAM free at its start.
  - Speed, 4 rounds alternating, one start each: the expert cache 3,245 -> 3,498 slots; prompt reading at 4K
    625 -> 654 tok/s (+4.5%) and at 16K 821 -> 857 (+4.4%), every new start above every old one; decode within the
    run-to-run spread (medians -3.9% to +3.4% per request). 5 of 5 cold starts.
  - Two runs of the switch-off arm with one VRAM slot ended on the engine's 5 s GPU-wait timeout (#267, six times in
    the live log since 2026-11-27) while the kernel was short of free pages; the third, with 1,942 slots, passed.

  The way back: the data disk's `config-backups/strata-coder-iq1_m.json.bak-20261215-pre-q6inplace` (engine
  `ray-0.1.67b`).

  The VRAM reserve stays at 3072 MiB. On the new engine, two starts each with chats and 4K / 16K / 60K prompts and
  the card's memory sampled every 0.5 s: 3072 gives 3,556 slots and at least 954 MiB free; 2560 gives 3,817 slots
  and 197-691 MiB free; 2048 gives 4,082 slots and 174-248 MiB free (the card about 99% full, the desktop's share
  included). The speeds were the same within the run-to-run spread at all three.
- **Upstream after 0.2.31 (to main `a88dd1868`, 2026-12-14), reviewed 2026-12-15:** 76 commits; Qwen4's engine
  already is 0.2.31. Nothing ported. #9510 (wave32 IQ2/IQ3 expert decode kernels for RDNA, a build option, off; on
  an RX 6700 XT decode +1.0-1.4%, identical tokens; on gfx11 compile-checked only) fits the coder, whose experts
  are IQ2_S, IQ3_XXS and IQ3_S in 47 of 48 layers, but it changes kernels that the coder's engine (v0.2.21, 31
  upstream commits of `iq_kernels.cu` behind) does not have yet: a cherry-pick gives 9 conflicts in that file. The
  web chat's Qwen4 follow-up cache (#9728) is for upstream's chat, which this web app does not have; the prefill fix
  `53a96334b` undoes a slowdown from #9141, which neither engine here contains; the rest is CUDA, RDNA2, SYCL,
  Metal and the installer.
- **0.2.32 (2026-12-15), reviewed and measured the same day:** nothing ported. The release runs Qwen4 on the main
  `strata` engine on NVIDIA, Intel and the Mac; AMD keeps `strata-q4-lite`, and `STRATA_QWEN4_ON_MAIN=1` moves a
  tier to the main engine there. Measured on the RX 7600 XT with v0.2.32's engine (0.1.81) built for gfx1102, Qwen4
  Compact converted by upstream's own setup code, through the server, two rounds alternating (data disk
  `main0232-20261215/`):
  - Qwen4 on the main engine, all 10,240 experts on the card: decode 39-58 tok/s against 58-90 on the live
    `strata-q4-lite`, prompts of 4K to 60K tokens 495-554 tok/s against 916-1,004. Qwen4 stays on `strata-q4-lite`.
  - The coder on 0.1.81: the same answers byte for byte at 1,500 expert slots (4,995 positions) and the same speed
    within the run-to-run spread, with 3,245 expert slots against `ray-0.1.67c`'s 3,498 (it has no in-place heads).
    The coder stays on `ray-0.1.67c`. Upstream's engine refuses this fork's `--session-state-codec`.

  The rest does not apply here: the K-quant Qwen4 builds need more RAM than 32 GB for the sizes better than Compact,
  `STRATA_PCIE_FAST_LINK` needs a link of 20 GB/s or more (this card's PCIe 4.0 x8 gives 14), and the R9700, RDNA2,
  NVIDIA, Intel and Mac changes are for other hardware.

## Qwen4 Plan Mode loops, a review before an email goes out, the coder's 32K recheck, 2026-12-10

- **0.2.33 (2026-12-16), reviewed and measured the same day:** nothing ported. Qwen4 Compact on 0.1.83's main engine
  (upstream's own conversion and arguments for gfx11: `--spec 4`, no `--kv-grow`, the WMMA prompt-expert tile) against
  the live `strata-q4-lite`, RX 7600 XT, 2 rounds: decode 65.1 against 49.2 tok/s over all requests (x0.70-0.81),
  prompts x0.97 at 4K, x1.24 at 16K and x1.34 at 60K. Qwen4 stays on `strata-q4-lite`.
  - The coder's batched verify-window router (upstream 24fb09686 turns it on by default on HIP) is already in
    `ray-0.1.67c` behind `STRATA_ROUTE_WIN=1`; the coder's 256 experts take that path. Decode +6.7% over all requests
    (31.2 against 33.3 tok/s, every request faster; the spread between starts is about 10%), and the engine's
    `route_window_parity` test is bit-identical on the card. Live since 2026-12-16 (`STRATA_ROUTE_WIN=1` in the coder's
    run config).
- **0.2.34 (2026-12-18), ported the same day:** four server fixes, each with upstream's test.
  - #9850 (`bae172aab`, `serve/engine.py`): an engine that ends with SIGABRT and no memory error in its log is
    reported as an abort with a pointer to the engine log, not as running out of RAM.
  - #9995 (`bddbfcd54`, `serve/vision.py`, `serve/test_vision_stop_broken_pipe.py`): stopping the picture reader no
    longer fails when the reader died first and its pipe is already broken.
  - #10010 (`7a88132c5`, `serve/web/app-07-monitor.js`): the Monitor's "Experts in VRAM" bar is the share of the
    model's experts held in VRAM, as `strata monitor` draws it, where the engine reports its expert count (the coder's
    engine does). An engine without the count keeps the cache's share of the card's memory; Qwen4's engine reports
    neither, so its row stays empty as before. The bar stays empty while the model is unloaded, as before.
  - #9837 (`56bb97765`, `serve/engine.py`): a start that fails on an unknown argument names it in the error, before the
    engine's long usage text pushes it out of the log tail. Upstream returns its `commit_failure_hint` otherwise; this
    server has none, so every other failure still gives no hint.
  - Measured the same day on the RX 7600 XT (CachyOS kernel 7.3.9), nothing changed live. Qwen4 Compact on 0.1.84's
    main engine (upstream's conversion and Control arguments for gfx11: `--spec 4`, `--kv-grow`, lane-cell off by
    default) against the live `strata-q4-lite`, 2 rounds: decode 52.7 against 66.0 tok/s over all requests,
    prompts x0.96 at 4K, x1.19 at 16K and x1.27 at 60K. Each engine gave the same answers in both rounds. Qwen4 stays
    on `strata-q4-lite`.
  - The coder with `STRATA_ATTN_LANECELL=0` (upstream b95b863df takes lane-cell off for Qwen4 on HIP; the coder's
    `ray-0.1.67c` has it on by default on gfx11), 4 rounds: decode 34.9 against 34.3 tok/s over all requests, each
    arm faster in 2 of 4 rounds; prompts 667 against 645 tok/s at 4K and 862 against 856 at 16K. The engine's
    `qsa_parity` passes with it on and off. No clear gain, so the coder keeps the default.
- **0.2.35 to 0.2.38 (2026-12-19 to 2026-12-22), server fixes ported 2026-12-22**, each with upstream's tests. Nothing
  measured on the card; the Qwen4 engine 0.1.89 (0.2.37) waits until its open crash with experts in RAM (#10724) is
  fixed.
  - #10174 and PR #10195 (`6a134bcc2`, `serve/frontend.py`): a tool call written right behind prose in the thinking,
    with no `</think>`, is a call (it came back as an empty answer); a call glued to `</think>` after a quote ends the
    thinking. #10203 (`18c528b4f`): a call with no `</parameter>` closers is read. The corpus cases (`74ddb58e3`) are in
    `serve/test_tool_corpus.py`. Both need `tool_call_recovery`, which this server keeps off by default (upstream: on
    since 0.2.8) and both live configs turn on; `serve/test_tool_calls_issues_10174_10203.py` turns it on.
  - The thinking-to-code fix (`046799b28`, 0.2.38): one or two backticks after `</think>` are held until a third shows
    whether a code block opens, and a code block right after the tag is the answer. Qwen4's own `</think>` token
    (248069) always ends the thinking (`OutputParser.feed_token`, `serve/service.py`). It builds on the closing-quote
    rule of 0.2.37 (#8084, in `642d27b6a`), so `_quoted_think_end` and `serve/test_parser_think_end_quotes.py` are
    upstream's 0.2.38 ones whole.
  - `c65f7f2e4` (`serve/engine.py`): an explicit `min_p` of 0 reaches the engine (the GEN key was dropped for 0).
  - #10201 (`dbab76d41`, `9a9d0c94f`): the `done:` line says who ended a cancelled request (the client hung up, or a
    write to it failed) and when; a request that waited 2 s or more for the engine says so; the engine's "VRAM free
    ... LOW" start line is repeated in the server window. This server keeps no request ids, so the lines carry the
    time only (`Service.note_client_disconnect` keeps upstream's name; it only cancels and records why), and
    `serve/test_cancel_in_prefill_10201.py` checks the time without the id.
  - Measured 2026-12-22 on the RX 7600 XT, nothing changed live. Qwen4 Compact (the v2 `.strata`; upstream's
    default is now v3) on v0.2.38's main engine (Qwen4 code 0.1.89; upstream's own conversion and gfx11 arguments:
    `--kv-grow`, `--mtp <rt> --spec 4`, `STRATA_PREFILL_CPU_SHARE=auto`, plus `STRATA_HIP_WMMA=1` as on 12-18)
    against the live `strata-q4-lite` (`q4lite-53f58154d-packs8-mtpkv`), 2 rounds. The card was slightly
    downclocked (shader clock limit 2300 MHz, power cap 150 W) and Orca Slicer held about a fifth of the VRAM, the
    same for both arms. Decode 54.7 against 62.4 tok/s over all requests (x0.88; 0.1.84 was x0.80); prompts x1.31
    at 4K (1369 against 1044 tok/s), x1.73 at 16K (1764 against 1017) and x1.88 at 60K (1793 against 954). The
    main engine held all 10240 experts on the card (8.00 GiB), so #10724's crash path (experts spilled to RAM) was
    not reached. Each engine gave the same answers in both rounds; the two differ after the first chat (the main
    engine quantizes the hyper-connection weights by default on gfx11, "answers can differ slightly"). Qwen4 stays
    on `strata-q4-lite` until the user decides.
  - Ray's own benches on both engines (2026-12-22/23, an isolated server and session daemon, same downclock):
    tool choice 37/37 twice on the main engine, 36/37 on q4-lite (one thinking loop); Stackfall graded 12/13 and
    0/13 on the main engine, 12/13 on q4-lite, none reaching the report and email. Over the trial the main engine
    decoded a median 57.8 against 64.1 tok/s per request, with 96% of prompt tokens reused on both, so its faster
    prompt reading saved little. No crash on either.
- **Switching to Qwen4 in the model menu works again (2026-12-29).** The pack Qwen4 has run from since 2026-12-23 names
  its splitting rule `qwen4` in `tokenizer.json`, and `load_tokenizer_from_path` (`serve/textcore.py`), which a switch
  uses, refused the name; the server's start did not read the name, so it worked. Upstream's rule is ported
  (`5ddb28095`, `tools/strata_tokenizer.py`): `qwen4` splits as `qwen35`, and a piece that is a whole token is taken
  without merges, as llama.cpp does. The start now loads through the same function, so both read a prompt the same way.
  Checked on an isolated server with copies of both live configs, no model loaded: the switch failed with the old rule
  and works both ways with the new one. Six files of this repository (docs, code) and a line of Croatian give the same
  tokens as before; of the 248,320 vocabulary entries, 201 encode differently when written alone (the ones looked at are
  Chinese). The coder's rule (`qwen35`) is unchanged.
- **0.2.45 and 0.2.46 (2026-12-29), three server fixes ported 2026-12-29**, with upstream's tests where there are any
  (paths under upstream's `terminal/serve/` are `serve/` here). Not measured on the card. The rest of both releases
  is mostly Hy4.1-Flash, the desktop app and downloads; the new main engine (0.1.98) is not built or measured here yet.
  - #8649 (`9d176d9d7`; `serve/frontend.py`, `serve/service.py`, `serve/server.py`, `serve/responses.py`,
    `serve/api_formats.py`, the Hy4 and Inkling dialects): `tool_choice: "none"` keeps the request's tools in the
    prompt, so the prompt is the one of "auto" and the conversation's cached prefix stays. No call is read
    (`parse_tools=False`), and an engine whose INFO says `logit_bias=1` (both live engines) gets the opener token
    banned. Checked with both models' own tokenizers and templates behind a stub engine: the same prompt tokens for
    "auto" and "none", and the banned id 248058 is `<tool_call>`. Ray does not send "none" yet. Not here: the
    `/tokenize` route, the other model families, and upstream's MCP final answer after `max_rounds`.
  - #11596 and #11587 (`40caa7f12`), `72c380c14` (`serve/service.py`): the hold for a tool call that cannot be read
    also takes a `<tool_call>` in the middle of a line, outside code fences and inline backticks.
  - `7d69cd00e` (`serve/vision.py`): a CPU picture reader without `threads` in its config gets 70% of the CPUs, and
    every CPU reader runs at nice +5. The coder's reader keeps its 6 threads; started alone here, all its threads
    ran at nice 5. Qwen4's reader runs on the GPU and is not changed.
  - Not ported: the reasoning restore (#11466, #11459, #11656), which builds on upstream's 0.2.37
    `_restore_reasoning` that this server lacks, and Ray sends his thinking back himself; `b0bda3219` (config `env`
    in the drafting slot checks), as there is no `serve/drafting.py` here. The other parts of `40caa7f12` (tool-name
    prefix aliases #11406, string arrays #11031, the budget per effort #11594) were not taken.
- **0.2.41 to 0.2.44 (2026-12-23/25), four server fixes ported 2026-12-27**, each with upstream's tests (paths under
  upstream's `terminal/serve/` are `serve/` here). Nothing measured on the card; the full server suite passes (1607,
  45 skipped as before).
  - #11220 (`765a276b2`, `serve/frontend.py`): a string argument that holds XML `<parameter ...>` elements is no
    longer cut at its first `</parameter>`. It builds on two parts of `param_end_strict` that upstream brought in
    with 0.2.37 (`642d27b6a`) and this fork lacked: the quoted openers counted once (bisect), and a close held
    where an unclosed quote would keep the call open (`_ends_call`). The function is now upstream's whole;
    `serve/test_parser_followers.py` and `serve/test_value_closer_pair.py` are upstream's.
  - #11216 (`a01307683`, `serve/service.py`): a template that already closed the thinking (`<think></think>` at
    the prompt's end), or a JSON-call template with no thinking markers, starts the parser in the answer, so the
    reply is content, not reasoning, and a forced call follows the prompt. This fork has no `continue_final_message`,
    so the check is not skipped for one.
  - `8f301fa62` (#11144, #11150; `serve/frontend.py`, `serve/server.py`): a declared number argument written `NaN`,
    `Infinity` or `1e999` stays text, so the call's JSON stays valid; JSON and SSE replies say `charset=utf-8`.
    The Muse part (`muse_dialect.py`) is not here.
  - #10350 (`564d85431`, `96d5c5ee2`; `serve/server.py`): streams are HTTP/1.1 with chunked framing and end with
    the zero chunk, so a client can tell a finished stream from a cut one; other replies stay HTTP/1.0. A write
    that fails marks the stream finished, so no end is written to a dead socket. Checked on a mock server: Ray's
    reader (urllib) gets every event.
  - Not ported: #11266 (`f7ab8eb4d`, engine): on Linux HIP, host KV pinned for long contexts is taken off the 85%
    `ttm.pages_limit` cap of the pinned arena and the expert complement. Neither engine here pins host KV at 131072
    tokens (logs 2026-12-27): Qwen4 (`main-0.1.92-q4_lite`) keeps the KV in VRAM and page-locks 1.42 GiB of experts
    against a 13.3 GiB cap (`pages_limit` 4094247 pages, 31 GiB RAM); the coder runs with `STRATA_RESIDENT_PIN=0`,
    its complement pageable, and its 0.2.21-based engine has no TTM cap to subtract from (upstream added it in
    0.2.37, `642d27b6a`). With nothing pinned for KV the fixed code subtracts 0. It matters only when the KV
    streams to the host (a context past what VRAM holds).
- **0.2.39 and 0.2.40 (2026-12-22/23), three server fixes ported 2026-12-23**, each with upstream's tests. The Qwen4
  engine's code (`engine/src/q4lite`) is unchanged since 0.2.38; the rest is mostly DeepSeek-V4.1-Flash-1214
  (`strata-dsv41`), NemoChonk and Muse-Glimmer. The server fixes were not measured on the card.
  - #10785 (`71ccbcd01`, `serve/frontend.py`): a tool name with an invisible character in it (zero-width space,
    byte-order mark, any Unicode format character) still reaches the declared tool (`_AliasMap`).
  - #10623 (`71ccbcd01`, `serve/server.py`): a Chat Completions request with `grammar` is a 400 that points to
    `response_format`; the engines have no grammar decoder, so it used to be answered with the grammar ignored.
    `serve/test_serve_0239_fixes.py` is upstream's, whole.
  - #10715 (`b8aeaff3d`, `50c9dc11c`; `serve/vision.py`, `serve/service.py`): a picture encoded before, sent again
    on a later turn in a user message or a tool result, starts no picture reader, and an unreadable one is refused
    before the reader starts. This server had no `Vision.all_cached` (upstream added it on 2026-11-01 with its
    on-demand reader, 9f0794e99); it is ported with the key `encode()` files a picture under, of the shrunk picture
    (this fork shrinks before hashing). It matters for the coder, whose reader is elastic and stops after 120 s
    without a picture; Qwen4 reads pictures in its engine (`vision_on_demand`).
  - Measured 2026-12-23 on the RX 7600 XT with the same downclock as on 12-22, nothing changed live. Qwen4 Compact on
    v0.2.40's main engine (it reports 0.1.92; the code is 0.1.91; same arguments as on 12-22, still upstream's for
    gfx11) against the live `strata-q4-lite`, 2 rounds: decode 55.1 against 63.1 tok/s over all requests (x0.87, as
    0.1.89), prompts x1.30 at 4K, x1.75 at 16K and x1.88 at 60K. Pictures, converted with upstream's own setup this
    time (the 12-22 run passed no picture file): one screenshot, two turns, all three setups answered both right.
    The main engine with upstream's GPU reader (951 MiB, resident, all 10,240 experts still on the card) took 3.7 s
    and then 1.8 s; with its CPU reader 13.1 s and 1.8 s; the live q4-lite 16.0 s (the engine restarts with its
    reader) and 5.7 s (it encoded the picture again).
  - **Switched live at the user's request, 2026-12-23 12:05.** The Qwen4 config runs
    `engines/main-0.1.92-q4_lite/strata` (v0.2.40, built for gfx1102 with `-DSTRATA_GEOMETRY=q4_lite`) on upstream's
    conversion in `models/qwen4-35b-a3b/main/`, with upstream's gfx11 arguments (`--kv-grow`, `--mtp rt --spec 4`,
    `STRATA_PREFILL_CPU_SHARE=auto`, plus `STRATA_HIP_WMMA=1`) and `--vision` with upstream's GPU picture reader
    resident (a `vision` section; 951 MiB, all 10,240 experts still on the card). Checked before the switch as it runs
    (chats, 4K / 16K / 60K prompts with the reader loaded, the picture check) and after it through live Ray (tool choice
    N1, W4, S1: 9 of 9). Left behind: q4-lite's disk checkpoints and its draft pass over prompts; the main engine keeps
    its own conversation cache (96% of prompt tokens reused in the 12-22 trial). The way back is the q4-lite config in
    `config-backups/strata-qwen4-35b-a3b-compact.json.bak-20261223-pre-main`.
- **Why:** both Stackfall (Tetris) runs on Qwen4 on 2026-12-08 stalled while planning, the thinking full of "Hmm,
  hmm". Qwen4's model card thinks with no presence penalty (`serve/config.py`; non-thinking has 1.5). The loop guard
  for short repeats came the same evening, after those runs; in the tool-choice bench it fired, but the loop came back
  on 2 of 2 retries, which sent the same request with the same sampling.
- **Measured:** the Stackfall planning turn replayed on a test server (live Qwen4 config, effort high, stop at the plan
  card or 10 minutes), 5 runs per presence penalty for thinking. A good plan has all 8 steps and 20 of 20 fixed design
  details:

  | Penalty | Good plans | Failures | Median minutes, good ones |
  |---|---|---|---|
  | 0 (before) | 2 of 5 | 2 stalls, 1 plan with 10 of 20 details | 2.2 |
  | 0.5 | 4 of 5 | 1 stall | 2.5 |
  | 1.0 | 4 of 5 | 1 empty plan | 3.6 |
  | 1.5 | 4 of 5 | 1 empty plan | 2.6 |

  Any penalty doubles the good plans; 5 runs cannot tell 0.5, 1.0 and 1.5 apart, so the Qwen4 profile takes the
  lowest, `DL_THINKING_PRESENCE_PENALTY` 0.5. Data: the data disk's `qwen4-loop-20261210/`.
- **Changes:**
  - Ray sends a `presence_penalty` while the model thinks when the profile sets `DL_THINKING_PRESENCE_PENALTY`
    (`thinking_presence_penalty`, `tools/dl_engine.py`); unset, nothing is sent and the server's card applies.
  - After a loop the rest of the request thinks with at least `DL_LOOP_RETRY_PRESENCE_PENALTY` (1.5, the value the
    server's own loop recovery uses).
  - The guard also reads the answer: in one replay the thinking had no loop, but the answer worked through one test in
    the open and wrote the same two paragraphs 158 times each (120,000 characters). `answer_loops` uses only the
    long-sentence rules; on the 42 saved answers over 3,000 characters it flags none.
  - The same word 40 times in a row is a loop (`LOOP_SAME_WORD`): one replay wrote "hmm hmm hmm" with no full stop
    after 40,000 characters of real thinking, which neither rule counted. Of 9,120 saved thinking blocks, 16 have a
    word 40 times in a row, all "hmm".
  - Plan Mode shows no "Execute this plan?" card for an empty answer (two replays ended so); a warning says so.
- **Review before an email (the user's choice):** on 2026-12-09 Ray mailed `weather-hourly.html`, the end-of-turn
  review then found a mismatch, and a corrected second email followed. A `send_mail` / `send_gmail_message` that
  attaches a file changed in this request now waits for the review (`review_before_send`, `tools/dl_finish.py`, called
  from `dispatch_dl_tool` in YOLO too); findings hold the email until fixed, at most twice per request. The end review
  skips changes a pre-send review already read. On an isolated daemon with a stub engine: the first send was held with
  the finding, the fix was reviewed again, and the email went out once.
- **Coder 32K recheck:** the 12-09 run read 32K prompts at 484 tok/s while the PC swapped (swap 2.7 to 15 GiB). With
  25 GiB available at start, the same suite read them at 860 tok/s (859.8-863.8, n=3; 11-30: 854.3), and the engine
  kept all 1,530 lendable slots in RAM (12-09: 825 read from the pack). So it was the swapping. Swap peaked at 7.6 GiB
  while the model loaded, then stayed about 2.5 GiB. Data: the data disk's `bench-20261210-coder32k/`.
- **Live** since the 21:39 `dl-ai-sessiond` restart (Qwen4 profile backup `.bak-20261210-pre-presence-penalty`).
  Tool-choice bench, 3 runs per case: no-server 45/45, server 66/66, specialist 30/30, as on 12-08; the guard stopped
  3 real loops (two "Hmm, wait, hmm" circles, one word spelt backwards letter by letter) and those cases then passed.
- **Stackfall type 1 on Qwen4 (22:14):** the plan card came after 5.0 minutes (one loop stopped while planning; both
  12-08 runs never reached it). In Act Mode it wrote no game: four thinking loops in 17 minutes, each re-deriving the
  spec (the T4 wall-kick test, the rotation formula) or "hmm hmm wait hmm"; the guard stopped each, and after its 3
  retries the turn ended with only PLAN.md. Planning is fixed; building a long spec still talks Qwen4 into circles.
- **10 more runs per penalty, loop guard off (2026-12-11):** the same replay with `DL_LOOP_GUARD=0`, to see the
  penalty alone. Good plans: 0: 6 of 10, 0.5: 6 of 10, 1.0: 8 of 10, 1.5: 5 of 10; every other run was still
  thinking at 10 minutes (one 1.5 plan had 19 of 20 details). Medians of the good ones 5.3, 4.7, 4.8 and 3.2 minutes.
  Without the guard the penalty helps little and 10 runs cannot rank the values; the guard does most of the work, so
  the profile keeps 0.5. Data: `batch2-no-guard/`.
- **The server's own recovery on Qwen4:** upstream's opt-in `reasoning_loop_recovery: "recover"` looks for Qwen 3.8's
  xhigh sentence, which Qwen4's prompt never has, so it did nothing. `serve/tunables.py` now also lowers Qwen4's
  `Reasoning effort is set to xhigh.` or `high.` to `low.`, but only the sentence that opens the system message
  (upstream PR Niko1221/Strata#8215, 2026-12-05; the looser #9316 opened on 12-11 duplicated it and was closed, and the
  replays below ran with its looser match). Same replay,
  guard off, penalty 0, recovery on: 8 of 10 good plans and 1 still thinking at 10 minutes (against 6 and 4 without
  it); one answer was a 683-character plan without the design. It fired 11 times, at 2,560 to 15,872 thinking tokens.
  The live config leaves recovery off; Ray's guard covers it. Data: `batch3-recover/`.
- **Checks:** Ray's fast tests pass (865 and the new ones).

## Specialist servers used for their topics, 2026-12-08

- **Why:** in the tool audit Ray (Qwen4) answered questions that one of his own servers covers from memory or a web
  search: 0 of 8 used the server, and four answers were wrong (the DJI Mini 4 Pro "390 g", it is 249 g; STEP "ISO
  10422", it is ISO 10303; Game Programming Patterns by "Bob Naley", it is Bob Nystrom). Two causes: the `mcp` tool's
  description told him a question he "can answer yourself: arithmetic, general knowledge, wording" needs no server,
  and a drone's weight reads like general knowledge; and its server list showed only a category for most of them
  ("drones: Drones & Regulations"), cut at 48 characters.
- **Changes:** the `mcp` description now says first that a question whose topic a listed server covers (specs, a
  code, standard, part, paint, filament or law, live or local data) is answered from that server, not from memory or
  the web, and then which questions need none (a greeting, a question about himself, arithmetic, a word's meaning,
  wording). 21 servers got a `short` line in `~/.config/dl-ai/mcp.json` that says what their data is ("drones: DJI
  drone specs (weight, EASA class, camera) and Croatian/EASA drone rules"); the description grew from 2,118 to about
  3,400 characters. `weather` and `croatia_live` lines were adjusted once more after the first run: weather's cut line
  never said "forecast", and a forecast question went to the DHMZ station readings first.
- **A tool name as a shell command:** in the tool audit, right after turning solidcraft on, Qwen4 ran
  `run_command solidcraft_status` and then echoed a made-up status line. A `run_command` whose first word is the name
  of an MCP tool that is on is not run; the answer names the tool to call. The enable message and the late-tool note no
  longer say "the same way you call run_command"; each tool is "a tool call of its own (not a shell command)".
- **Bench:** `tools/ray_toolchoice_bench.py` has 10 specialist cases (S1-S10) and reports them on their own line.
  One run per case on live Qwen4 (2026-12-08): before, no-server 15/15, server 12/12, specialist 2/10, loop guard 3
  hits; after, 15/15, 12/12, 10/10, 0 hits, and the specialist answers were right (249 g and C0, 4.7 kOhm, ISO 10303).
  After the weather line, W1 and W7 three times each: 6/6, weather alone 7-21 s (63 s with four servers before).
- **Checks:** a test for the guard and one for the wording; on an isolated daemon with a stub engine, `get_weather`
  run as a command was refused with the tool's name and the real `weather__get_weather` call then answered. Ray's fast
  tests pass (869).

## Audit of every tool Ray can call, 2026-12-08

- **How:** all 40 MCP servers turned on through Ray's registry (135 tools), one real read-only call of 86 of them
  (nothing that sends, writes, plays or switches), the failed calls of every saved conversation since 2026-11-25
  counted per tool, and one live request per server through Ray on Qwen4 (cards refused).
- **Broken or wrong, fixed:**
  - `europepmc`: both tools failed on every call ("Failed to spawn"): they ran a script of an Antigravity plugin that
    was renamed and then uninstalled. The server now calls Europe PMC's REST API itself (standard library), lists
    which results have open-access full text, and reads the full text from its XML. Europe PMC itself answered 503 or
    timed out now and then that evening: a 5xx or a timeout is tried once more, then the answer says the service is
    down and not to retry.
  - `rfc`: every non-digit was stripped from the number, so "HTTP/2" fetched RFC 2 (a 1969 memo). A number ("9113",
    "RFC 9113") is fetched; other words search RFC titles in the IETF datatracker ("HTTP/2": RFC 9113 and 7540).
  - `zagreb` bikes: 3 of 3 real calls failed with "Too Many Requests": `api.nextbike.net/maps/` is a redirect limited
    to one request a second per address. The tool calls `maps2.nextbike.net` directly; station names match without
    diacritics, and a place with no station of its name gets the three closest stations with distances.
  - `croatia_live` exchange rates: asked for today's rate in the evening, the tool gave the next day's list (HNB
    publishes it the evening before), and Ray spent 240 s looking for today's in HNB's API. It now gives the list that
    applies today (or on `date`), and names tomorrow's in one line when it is out.
  - `pubchem`: SMILES was always `N/A` (PubChem renamed the property). `print3d`: the standard G-codes (M104, M109,
    G28), the examples in its own description, were "not found": they are list lines in Klipper's document, not
    headings. `minipaint`: "Citadel Mephiston Red" was not found (brand and name together), "pin wash" could match
    "wash", and the technique guide had no drybrushing, washing, layering, edge highlighting, wet blending or
    zenithal priming.
  - Built-in tools: a parameter written in another case (`commandline` for `CommandLine`, 4 saved conversations)
    was "Error: CommandLine required"; it is now mapped to the schema's name before any check reads the arguments.
  - `pc_music`: a play that does not start (YouTube Music window not signed in) now tells Ray not to call it again in
    the request; one conversation had called it 7 times.
- **Thinking-loop guard:** it never caught loops of short sentences ("Hmm, hmm, hmm. Hmm, hmm."): the sentence rules
  count only sentences of 30 characters or more. Qwen4 ran such loops until the thinking budget (40,174 characters in
  the Stackfall bench, 240 s with no answer in the tool-choice bench's osv case). A third rule: in the latest 3,000
  characters, at least 150 words of letters, at most 12 different ones, in at most 12 different sentences. On the 691
  saved thinking blocks over 3,000 characters it flags 7 more, all loops (38 with the old rules); a grid of digits or
  an enumeration ("Item 7: ok.") is not flagged.
- **Checked and left:** `homeassistant` template errors (4 of 12) are Ray's Jinja mistakes, with clear errors;
  `zagreb_pharmacies` matches zagreb.hr's page, which is itself dated 2025-10-20 (the site sends no intermediate
  certificate, so curl and Python refuse it unless the GeoTrust intermediate is added). The `pc_play_music` failures
  were one conversation on 2026-12-07 before the user signed in to YouTube Music; every play since worked.
- **Checks:** 10 server tests (`tools/test_small_mcp_servers.py`), 2 loop-guard tests, 2 parameter tests; Ray's fast
  tests pass (865). Live, one request per server (Qwen4): 26 of 40 called the right tool with no placeholder, error,
  workaround or loop; Europe PMC was down at the time; the other 13 answered without the server they needed, which
  is a tool-choice problem (the section above).

## Claude as Ray's helper, 2026-12-08

- **Why:** the user wanted Anthropic's Claude as a second helper next to Antigravity, through the Claude Code CLI
  already signed in on this PC (the user's subscription, no API key): Sonnet for quick help, Opus for hard help and
  reviews.
- **The tool:** a new built-in server, `claude` (`tools/dl_claude.py`), with `ask_easy` (`claude-sonnet-5-5`, low
  effort) and `ask_hard` (`claude-opus-5-5`, high effort); `DL_CLAUDE_EASY_MODEL`, `DL_CLAUDE_EASY_EFFORT`,
  `DL_CLAUDE_HARD_MODEL`, `DL_CLAUDE_HARD_EFFORT`, `DL_CLAUDE_TIMEOUT` (300 s) and `DL_CLAUDE_BIN` change them. Each
  call runs one `claude -p` in a new empty folder with every tool off (`--tools ""`), no MCP servers
  (`--strict-mcp-config`), no user or local settings (so no hooks) and no saved session: Claude cannot read files, run
  commands or browse, and sees only the text sent. Every call shows a card with the whole question and Anthropic's
  name outside YOLO, none in YOLO. A signed-out CLI answers with the steps for the user (`claude setup-token`, the
  token as `CLAUDE_CODE_OAUTH_TOKEN` in `~/.config/dl-ai/secrets.env`); there is no sign-in tool. `mcp.json` entry
  `claude`, turned on by the words "claude" and "anthropic".
- **The automatic helper:** `DL_ADVISOR_HELPER` is now an order, `antigravity,claude,deepseek` in `_default.json`
  (DeepSeek is always last; the code's default stays `deepseek`). Each helper that fails hands the same consult to the
  next; a refused card is not retried; a sign-in, quota or usage-limit failure pauses that helper for
  `DL_ADVISOR_PAUSE_S`. With `DL_ADVISOR_AUDITOR=claude`, Plan Mode's reviews have a second stage: Neon's plan review
  is audited by Claude Opus together with Neon's notes, and Ray gets both in one note; the final review runs with Neon
  each round until it passes, then Opus reviews too and sends Ray back while it finds problems
  (`DL_ADVISOR_FINAL_MAX` rounds in all).
- **Measured** (one run each, 2026-12-08): a five-line JavaScript question, Sonnet low 3.2 s, Sonnet medium 3.0 s,
  Opus high 4.5 s; all three named the bug. Through Ray's registry with `agy` missing, the stuck consult went to
  Claude Sonnet and was answered in 2.6 s; a plan review took Neon 25.1 s and Opus's audit 12.9 s.
- **Checks:** 7 tests against a fake `claude` (`tools/test_dl_claude.py`) and 10 for the helper order and the
  two-stage reviews (`tools/test_dl_advisor.py`); Ray's fast tests pass with the placeholder-loop fix (852). On an
  isolated daemon with a stub engine and the Qwen4 profile, Ray turned `claude` on, the next request had both tools in
  the prompt's tool list, the card showed the whole question, and the real CLI answered in 2 s; a refused card ended
  the call, and a CLI with no sign-in returned the sign-in steps. Live tool-choice bench afterwards (Qwen4, one run
  per case): 15/15 without a server, 12/12 right server with no placeholder command.

## Qwen4: a tool turned on mid-conversation goes in the tool list at once, 2026-12-08

- **Why:** asked for tomorrow's weather, Ray turned the weather server on and then ran `true` and `echo ok` eight
  times until the empty-command guard stopped him, twice in a row. His thinking said "call weather__get_weather"
  each round; the call he wrote was `run_command`. With `DL_TOOLS_AT_END` (2026-12-07) a tool turned on later is
  only shown in a `<new_tools>` note at the prompt's end, not in the tool list at its start. Rescored with the
  bench's new rule, the four Qwen4 tool-choice runs since then had 5 of 48 server cases like this (pubchem twice,
  rfc, zagreb, weather), every one starting in a round with no thinking. The coder had 0 of 51.
- **Measured** on the live Qwen4 (RX 7600 XT), replaying the request right after `mcp enable`, 12 times each:
  the note alone got the new tool called 9/12 (weather) and 4/12 (zagreb); the tool in the header 12/12 and 12/12;
  a system turn with the tools at the end 12/12 and 10/12. Moving the tool into the header after one wasted round
  was too late (3/6): the round in the history keeps pulling him back.
- **Change:** `DL_NEW_TOOLS_IN_HEADER` (a model's profile, on for Qwen4, off by default): a tool shown in a note joins
  the header at once, so the conversation is read again once per server turned on (about 13 s at 10K tokens,
  7 s per 5,500 tokens on this card). The enable result and the `mcp` tool no longer say the tools come "from your
  next step". At the first empty round after an enable, tools shown and not called yet move into the header and a
  note names them (`DL_LATE_TOOL_RESCUE=0` turns that off).
- **Bench:** `tools/ray_toolchoice_bench.py` passed a server case once the server was turned on, so the weather
  case counted as a pass with eight placeholder commands. A server case now passes when a wanted tool was called
  with no placeholder command first; the report also gives the old count and the empty-command watchdog's hits.
- **Result** (3 runs per case, an isolated daemon against the live server): before 29/36 server cases (5 with
  placeholder commands, weather 0/3); after 35/36 (0 with placeholder commands, weather 3/3), no-server cases 45/45.
  The one miss after is W3 picking the 3D-printer lookup server instead of Home Assistant, as before.
- **Checks:** 17 new tests (`test_dl_noop_guard.py`, `test_dl_new_tools_in_header.py`,
  `test_ray_toolchoice_bench.py`); Ray's fast tests pass (835); on an isolated daemon with a stub engine the recovery
  moved the tool into the header and the next call used it.

## Antigravity as Ray's helper, 2026-12-08

- **Why:** the DeepSeek helper was slow: V4 Pro took 50-187 s a consult (plan reviews, final reviews, the follow-up
  when Ray stays stuck). The user asked for Google's Antigravity CLI (`agy`, already signed in on this PC) instead,
  Gemini 4 Hydrogen for quick help and Gemini 4 Neon for hard help, with DeepSeek kept as the fallback.
- **The tool:** a new built-in server, `antigravity` (`tools/dl_antigravity.py`), with `ask_easy` (Hydrogen, model
  `gemini-4-hydrogen-low`) and `ask_hard` (Neon, `gemini-4-neon-high`); `DL_AGY_EASY_MODEL`, `DL_AGY_HARD_MODEL` and
  `DL_AGY_TIMEOUT` (300 s) change them. Each call runs one `agy -p ... --output-format json --sandbox
  --disable-slash-commands` in a new empty folder with the agent `ray-helper`, whose tool list is empty: the helper
  cannot read files, run commands or browse, and sees only the text sent. An agent file that gives it tools is
  refused before anything is sent. Like DeepSeek, every call shows a card with the whole question outside YOLO, and
  none in YOLO; a stop by the user ends the `agy` process (built-ins now get the turn's stop signal).
- **The automatic helper:** with `DL_ADVISOR_HELPER=antigravity` (set in `_default.json`; the code's default stays
  `deepseek`) every consult asks Antigravity first: the first consult on a problem goes to Hydrogen, the Pro-level ones
  (the follow-up, plan review, final review, patches asked as Pro) to Neon. When Antigravity is missing or the call
  fails, the same consult goes to DeepSeek; a refused card is not retried there. A sign-in or quota failure pauses
  Antigravity for an hour, and the consults go straight to DeepSeek meanwhile. The notes to Ray and the notices name
  which helper answered.
- **Measured** (one run each, 2026-12-08): on a five-line JavaScript question through the no-tools agent, Hydrogen
  18.0 and 18.2 s, Neon high 22.2 s, Neon medium 51.1 s; all four named the bug. Through Ray's registry: a stuck
  consult answered by Hydrogen in 16.4 s, a plan review by Neon in 25.3 s; with `agy` missing, DeepSeek Flash
  answered the same consult in 6.3 s.
- **Checks:** 9 tests against a fake `agy` (`tools/test_dl_antigravity.py`) and 9 for the advisor's order and
  fallback (`tools/test_dl_advisor.py`); Ray's fast tests pass (821). On an isolated daemon with a stub engine, the
  word "antigravity" turned the server on, the card showed the whole question and Google's name, and the real `agy`
  answered in 27.5 s; in YOLO there was no card (15.3 s).

## Proton Drive in, Google services out, 2026-12-08

- **Why:** Ray's Gmail, Google Drive and Google Docs servers share one Google sign-in. On 2026-12-08 Google refused
  its refresh token (`invalid_grant`); it had last been renewed on 2026-11-20, so every Google call asked for a new
  sign-in. The user chose not to keep signing in again: the three servers are gone from Ray's MCP catalogue, and
  email goes through Proton Mail (its `send_mail` takes workspace files as attachments).
- **Proton Drive:** a new built-in server, `protondrive` (`tools/dl_proton_drive.py`), runs Proton's own
  `proton-drive` program (release 0.9.0, checked against the SHA-512 on Proton's download page) with `--json` for each
  call: `list_files`, `file_info`, `share_status`, `download` (into the workspace), `upload` (from the workspace),
  `create_folder`, `trash` (restorable) and `share` (invitations). Local files outside the workspace are refused before
  the program runs. There is no sign-in tool and no permanent delete; the user signs in once in a terminal
  (`proton-drive auth login`), and the program keeps the session in the system keyring.
- **Checks:** 12 tests against a fake `proton-drive` (`tools/test_dl_proton_drive.py`); Ray's fast tests pass (803).
  On an isolated daemon with a stub engine, Ray turned the server on, listed, uploaded a workspace file after a card,
  was refused an upload from outside the workspace, and a denied `share` card stopped the invitation. Ray's prompt
  and identity text name Proton Drive instead of Gmail and Google Drive.
- **Live (Qwen4-35B-A3B Compact, RX 7600 XT):** in a new session, "Which folders are at the top of My files in my
  Proton Drive?" made Ray turn `protondrive` on himself and call `list_files` for folders only; answer after 10.6 s
  (the listing itself 1.7 s). Tool-choice bench, one run per case: 15/15 cases that need no server stayed without one
  and 12/12 that need one reached a right one, the same as the last Qwen4 run (2026-12-07); loop guard hits 1 -> 0.

## Community benchmark, 2026-11-01

An official community benchmark was run with `tools/strata_bench.py --long` against the live 64K context server:
- **Chat Speed & Latency**: 24.7 tok/s decode, 1.54 s time-to-first-token (10.1% latency improvement over baseline).
- **Prompt Prefill Throughput**: 308 tok/s at 4K, 337 tok/s at 16K, and 335 tok/s at 32K.
- **Agent Conversation Caching**: 68.5% cache hit rate with only 4 re-read tokens/session (94.4% reduction from 72
  tokens), delivering 27.5 tok/s decode across multi-turn sessions.

These numbers were measured with the GPU set to 2800 MHz / 198 W / -50 mV. After GPU crashes on 2026-11-14 the card
runs at 2500 MHz / 150 W / -50 mV. Re-run at that setting on 2026-11-16 (two runs): chat decode 22.6 and 25.9 tok/s,
32K prompt 339.8 and 362.3 tok/s, agent decode 28.9 and 33.5 tok/s, cache hit 67.3% (table in
[RAY_SPEED.md](RAY_SPEED.md)).

## Ray's tool choice, 2026-11-16

`tools/ray_toolchoice_bench.py` sends Ray 27 fixed prompts three times each: 15 that need no MCP server (arithmetic, a
definition, a conversion) and 12 that need one (weather, a page to open, a translation, the smart home).

- Before any change: every prompt that needs a server reached a right one (36 of 36 runs); of the prompts that need
  none, one turned on a server in all 3 runs (a trigger of the user's own catalog matched "in 45 minutes" in a speed
  question).
- The `mcp` tool now lists each server with a few words (about 5.4k characters down to about 2.1k; `mcp` action
  `list` has the whole descriptions). After it: 36 of 36 again, and the median time to the first text fell from 4.6 s
  to 3.1 s on the prompts without a server and from 39.8 s to 34.8 s on those with one.
- A model that asks for a server that acts outside or starts slowly (the browser, mail, the smart home) for a request
  with no link to it is told to answer directly or to give a reason. A live check on 2026-11-15 had seen "17 times
  23" turn on the browser; that did not happen again in 16 tries, so the cause is not known and the rule is a guard.

## Upstream pull request candidates

Fixes made here to code that came from upstream, kept small so a later port still finds upstream's version. Each one
could go upstream as its own pull request.

- `serve/test_server.py`: two classes were both named `VisionTempFiles`, so the first one's test (a refused request
  leaves no combined image file) never ran. Renamed to `VisionRequestFiles`; it then failed because the file had moved
  to `/dev/shm` with #874, so the test now looks there as well. Same in upstream v0.2.15.
- `tools/test_setup_golden.py`: the name lookarounds were `(?<![w.-])`, a literal `w` where `\w` was meant (same in
  upstream v0.2.9 to v0.2.15). No current baseline value changes with `\w`; a value such as `libstrata_x` would.
- Not changed here (Windows only, cannot be run on this PC): `tools/hip/build_windows.bat` configures only when
  `build.ninja` is missing, so on an existing build folder the `tests` argument, a new `STRATA_HIP_ARCHS` or a new
  ROCm root is ignored and the zip can be packaged for the old architectures. Always running the configure step
  would fix it.
- `src/program/generate.cpp` (same in upstream v0.2.15), three fixes in the serve loop, found by reading and built
  for HIP here; they matter only to a client that writes the engine's stdin protocol itself (serve/service.py never
  sends such requests), or to a damaged control-vector file:
  - the prompt + max_new check ran after a GENI request's image positions were written, into a table of
    max_context + 64 cells, so a longer GENI prompt wrote past it; and `n + max_new + 8` overflowed for a huge
    max_new. The check comes first now, written without the sum.
  - `--cvec` read each `direction.<layer>` tensor without checking its offset against the file.
  - a STOP read between the stdin thread queueing a GEN line and the main loop popping it was cleared as stale; the
    reader now clears it as it queues a GEN / GENI line (a BGEN is still cleared by the main loop, as before).
- `src/qwen35/q36_engine.cu` and `src/prefill/gemm.cu` (Qwen3.6 and the opt-in `STRATA_DENSE_MMQ=1`, neither used on
  this PC; built for HIP, not run): the MMQ row tables lacked upstream #5108's over-read margin (prefill.cpp has it);
  `--hybrid-rows` below 8 sent a hybrid layer's 2-8 token batch to `k_group` over the slot-sized blob array; an
  all-NaN logits row picked token id 0x7fffffff, which then indexed the embedding table.
