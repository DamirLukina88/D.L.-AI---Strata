# How well does it understand?

Short answer: in English and German about 5 to 8 words of 100 were wrong, in a hard test: a loudspeaker
played the talk, and a microphone recorded it. In Croatian it was about 22 of 100.

## The test

We wanted something closer to real life than a clean sound file, and something that others can repeat. So we played talks
from YouTube **on loudspeakers**, recorded them with **the microphone on the desk**, and let the dictation write along for a minute.
Then we compared the text with the captions that people had written for the talk.

A "word error" is a word that is wrong, missing, or too much. Capital letters and punctuation do not count.

| Language | Talk | Part of the video | Word errors |
|---|---|---|---|
| English | [Richard St. John, TED](https://www.youtube.com/watch?v=Y6bbMQXQ180) | 0:25 to 1:21 | 5.1 % (10 of 195) |
| English, again | the same | 0:29 to 1:29 | 7.8 % (16 of 205) |
| German | [Leonie Müller, TEDxKoeln](https://www.youtube.com/watch?v=UmNG4B2IYWI) | 1:14 to 2:14 | 5.5 % (9 of 164) |
| Croatian | [Ivan Stamenković, TEDxZagreb](https://www.youtube.com/watch?v=oh1ybURSZk4) | 1:47 to 2:44 | 21.7 % (36 of 166) |

Please read these numbers with care:

- The talks were measured in the web app of our fork, which uses the same recognizer. This demo is a rewrite of it. On 192 test
  recordings, both wrote exactly the same text.
- It is one speaker for each language, and one minute of speech. That shows that it works. It is not a scientific study.
- Captions are not always word for word. We did not correct them, so some "errors" may be right. The Croatian result was not
  checked by ear.
- We tested these three languages because they are the ones we understand.

**What went wrong first.** In the very first Croatian test, the dictation stayed in English for the whole 19 seconds. The
speaker was far from the microphone, and no language reached the certainty we had asked for. Since then, the most likely language
wins after 5 seconds, even when it is uncertain.

## Short commands

We also used 40 English commands with technical names, such as "Check the ROCm version, then restart Home Assistant". They were
spoken by computer voices.

| Recording | Word errors |
|---|---|
| clean | 4.2 % |
| with background noise | 6.2 % |

## An accent, and how the word check helps

One of us speaks German with a slight Croatian accent. The language detector, which only listens to the sound, heard Croatian, once
with a certainty of 0.96. So good German was written down as nonsense in Croatian.

The word check solves this. Written as German, 91 to 100 % of the letters belonged to real German words, so German won. It needs
the Hunspell word lists (see the [README](../README.md#settings-of-the-server)).

## Speed

Measured on a Ryzen 5 3600, a processor from 2019 with 6 cores. The graphics card was not used.

| | |
|---|---|
| Time until it is ready to listen | 0.2 s |
| Work for each 0.32 s of sound | 0.04 to 0.08 s on average |
| From the end of the dictation to the final text | 0.2 to 0.3 s, up to 1 s when it checks all three languages |
| Memory while dictating | 77 to 93 MB with one language, up to 215 MB when it checks all three |
| Ray's voice: a short sentence (25 letters) | 0.32 s for 1.6 s of speech |
| Ray's voice: a longer sentence (91 letters) | 0.64 s for 5.4 s of speech |

## The equipment

- AMD Ryzen 5 3600, 32 GB of memory, Radeon RX 7600 XT (not used for the voice), CachyOS Linux
- Microphone: Blue Snowball
- [Easy Effects](https://github.com/wwmm/easyeffects) 8.3.3 cleaned the sound of the microphone, in this order: high-pass filter at
  80 Hz, noise reduction (RNNoise, with voice detection), compressor (3:1 from −18 dB), equalizer with 4 bands, limiter at −1 dB

Easy Effects is optional and only exists for Linux. We did not measure how much it helps, so your result without it may differ.
All measurements were made on 30 December 2026, with TinyASR at commit `c2e03f2`.
