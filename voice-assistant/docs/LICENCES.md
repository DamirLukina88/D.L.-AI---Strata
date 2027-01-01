# Licences

## What is ours

All files in this folder, Ray included, are under the [MIT licence](../LICENSE). You may use, change and sell them, as long as the
copyright notice stays.

## What you download yourself

Nothing below is stored in this folder. The installer (`install.sh`, or `install.bat` on Windows) or you fetch it.

| What | Used for | Licence | Fetched by |
|---|---|---|---|
| [TinyASR](https://github.com/dkaraush/tinyasr), with its [models](https://huggingface.co/TelegramMessenger/TinyASR) | dictation | Apache-2.0 | the installer |
| [Silero VAD](https://github.com/snakers4/silero-vad) (a model that comes with TinyASR) | telling speech from silence | MIT | the installer |
| [spellbook](https://github.com/helix-editor/spellbook) | reading word lists | MPL-2.0 | the installer |
| hashbrown, foldhash | used by spellbook | MIT or Apache-2.0; Zlib | the installer |
| [Rust](https://www.rust-lang.org) with the MinGW-w64 linker | building the recognizer, only on Windows | MIT or Apache-2.0; the linker is GPL 3 | the installer, which deletes it after building |
| Hunspell list, English | noticing the wrong language | several free licences, see the package | your Linux distribution, or LibreOffice on Windows |
| Hunspell list, German | the same | GPL 2 or 3 | your Linux distribution, or LibreOffice on Windows |
| Hunspell list, Croatian | the same | GPL 2, LGPL 2.1 or MPL 1.1 | your Linux distribution, or LibreOffice on Windows |
| [Piper](https://github.com/rhasspy/piper) 1.2.0 | speaking | MIT, but it contains espeak-ng (GPL 3) | the installer |
| Ray's voice, [hfc_male](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/hfc_male/medium), made from the [Hi-Fi-CAPTAIN](https://ast-astrec.nict.go.jp/en/release/hi-fi-captain/) recordings | speaking | **CC BY-NC-SA 4.0: non-commercial use only** | the installer |
| The voice [john](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/john/medium) | speaking | public domain (free for everything) | the installer, with `--free-voice` (Windows: `-FreeVoice`) |

Three things to know:

- **Piper stays a separate program.** We start it and talk to it through its input and output. None of its code is in ours. The old Piper
  project is archived. Its successor, [piper1-gpl](https://github.com/OHF-Voice/piper1-gpl), is under the GPL, and we have not tested it.
  The newest versions of some voices ask for a newer Piper. The installer takes the versions that we have tested.
- **Ray's voice is not for commercial use.** The demo uses it because it suits him best. It was made from the voice "lessac", which has
  [its own terms](https://www.cstr.ed.ac.uk/projects/blizzard/2013/lessac_blizzard2013/license.html). For commercial use, install
  "john" instead: he and the voice he was made from are in the public domain. The MIT licence of this folder does not change the
  licence of any voice.
- **The word lists are only read, never included.** If a program such as Strata wants to ship them, it has to follow their licences.
  Without the lists, everything works except the word check.
