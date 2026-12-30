# Licences

## What is ours

All files in this folder, Ray included, are under the [MIT licence](../LICENSE). You may use, change and sell them, as long as the
copyright notice stays.

## What you download yourself

Nothing below is stored in this folder. `install.sh` or you fetch it.

| What | Used for | Licence | Fetched by |
|---|---|---|---|
| [TinyASR](https://github.com/dkaraush/tinyasr), with its [models](https://huggingface.co/TelegramMessenger/TinyASR) | dictation | Apache-2.0 | `install.sh` |
| [Silero VAD](https://github.com/snakers4/silero-vad) (a model that comes with TinyASR) | telling speech from silence | MIT | `install.sh` |
| [spellbook](https://github.com/helix-editor/spellbook) | reading word lists | MPL-2.0 | `install.sh` |
| hashbrown, foldhash | used by spellbook | MIT or Apache-2.0; Zlib | `install.sh` |
| Hunspell list, English | noticing the wrong language | several free licences, see the package | your Linux distribution |
| Hunspell list, German | the same | GPL 2 or 3 | your Linux distribution |
| Hunspell list, Croatian | the same | GPL 2, LGPL 2.1 or MPL 1.1 | your Linux distribution |
| [Piper](https://github.com/rhasspy/piper) 1.2.0 | speaking | MIT, but it contains espeak-ng (GPL 3) | `install.sh` |
| Ray's voice, [hfc_male](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/hfc_male/medium), made from the [Hi-Fi-CAPTAIN](https://ast-astrec.nict.go.jp/en/release/hi-fi-captain/) recordings | speaking | **CC BY-NC-SA 4.0: non-commercial use only** | `install.sh` |
| The voice [john](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/john/medium) | speaking | public domain (free for everything) | `install.sh --free-voice` |

Three things to know:

- **Piper stays a separate program.** We start it and talk to it through its input and output. None of its code is in ours. The old Piper
  project is archived. Its successor, [piper1-gpl](https://github.com/OHF-Voice/piper1-gpl), is under the GPL, and we have not tested it.
  The newest versions of some voices ask for a newer Piper. `install.sh` takes the versions that we have tested.
- **Ray's voice is not for commercial use.** The demo uses it because it suits him best. It was made from the voice "lessac", which has
  [its own terms](https://www.cstr.ed.ac.uk/projects/blizzard/2013/lessac_blizzard2013/license.html). For commercial use, install
  "john" instead: he and the voice he was made from are in the public domain. The MIT licence of this folder does not change the
  licence of any voice.
- **The word lists are only read, never included.** If a program such as Strata wants to ship them, it has to follow their licences.
  Without the lists, everything works except the word check.
