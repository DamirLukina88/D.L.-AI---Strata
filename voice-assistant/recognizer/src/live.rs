//! Live text: words appear while somebody speaks, and are corrected when more has been heard.
//!
//! The server sends the sound in small pieces on standard input: four bytes with the length of the piece, then the
//! sound itself (16 kHz, one channel, 16-bit). A length of zero means that the speaker has finished. We answer once
//! when everything is loaded, and once after each piece, always with the whole text so far.

use std::io::Read;

use tinyasr::{Event, Session, Word};

use crate::answer::Answer;
use crate::language::{self, CHECK_WORDS_AT, LISTEN_FROM};
use crate::models::Models;
use crate::sound::{from_16_bit, samples, short_silence};

/// The longest piece we accept, in bytes: 65 seconds of sound, as in `server/dictation.ts`. Anything longer is a
/// mistake in the input.
const LONGEST_PIECE: usize = 65 * 16_000 * 2;

/// At least so many seconds are kept while nobody speaks. The first word may begin in them.
const BEFORE_SPEECH: f32 = 1.0;

/// The recognition takes this many samples at a time (320 ms). Silence is only cut off in whole blocks: then the text
/// is exactly the same as it would be without the cut.
const BLOCK: usize = 5120;

/// Listens until the speaker has finished. `language` is a code, or "auto" to find out.
///
/// With "auto", we begin in the first installed language and keep the sound. If another language turns out to be right,
/// a new recognition hears everything again from the first word, so nothing is lost.
pub fn listen(models: &mut Models, language: &str) -> Result<(), String> {
    let automatic = language == "auto";
    let first = if automatic { models.first_language() } else { models.installed_language(language)? };

    let mut writer = Writer::start(models, first)?;
    let mut chooser = automatic.then(Chooser::default);
    let mut heard = String::new();
    writer.answer(&heard)?; // "loaded, you can start"

    while let Some(piece) = next_piece()? {
        let finished = piece.is_empty();
        let changed = match &mut chooser {
            Some(chooser) => chooser.hear(models, &piece, finished, &writer, &mut heard)?,
            None => None,
        };

        match changed {
            // the last piece showed another language: write everything down in one go, which is also the best text
            Some(new) if finished => {
                let everything = chooser.as_ref().map_or(&[][..], |chooser| &chooser.sound);
                let text = models.write_all(everything, new)?;
                return Answer { language: new, text: &text, heard: &heard }.send();
            }
            // another language: start again and hear everything from the beginning
            Some(new) => {
                writer = Writer::start(models, new)?;
                writer.hear(chooser.as_ref().map_or(&piece, |chooser| &chooser.sound));
            }
            None => writer.hear(&piece),
        }

        if chooser.as_ref().is_some_and(Chooser::is_done) {
            chooser = None; // the language is settled: stop checking and forget the sound
        }
        if finished {
            writer.finish();
            return writer.answer(&heard);
        }
        writer.answer(&heard)?;
    }
    Ok(()) // the server closed the connection: nobody is waiting for an answer
}

/// The next piece of sound; an empty one is the end of the dictation. Nothing when the server has gone.
fn next_piece() -> Result<Option<Vec<f32>>, String> {
    let mut input = std::io::stdin().lock();
    let mut length = [0; 4];
    if input.read_exact(&mut length).is_err() {
        return Ok(None);
    }
    let length = u32::from_le_bytes(length) as usize;
    if length > LONGEST_PIECE {
        return Err("a piece of sound is too long".to_string());
    }
    let mut bytes = vec![0; length];
    if input.read_exact(&mut bytes).is_err() {
        return Ok(None);
    }
    Ok(Some(from_16_bit(&bytes)))
}

/// Decides on the language while the sound comes in.
#[derive(Default)]
struct Chooser {
    /// All the sound since somebody began to speak, and the second before that.
    sound: Vec<f32>,
    /// Whether anybody has spoken yet.
    somebody_spoke: bool,
    /// How many of the planned word checks (`CHECK_WORDS_AT`) are behind us.
    checks_done: usize,
}

impl Chooser {
    /// Hears one more piece. Returns the new language if it should change from the one that is being written.
    fn hear(
        &mut self,
        models: &mut Models,
        piece: &[f32],
        finished: bool,
        writer: &Writer,
        heard: &mut String,
    ) -> Result<Option<&'static str>, String> {
        self.sound.extend_from_slice(piece);

        // People press the button and then think about what to say. That time must not count: with all checks used up
        // in silence, the language would stay the first one, whatever somebody says afterwards.
        self.somebody_spoke = self.somebody_spoke || writer.has_words() || models.hears_speech(&self.sound)?;
        if !self.somebody_spoke {
            self.forget_silence();
            return Ok(None);
        }

        let (judge_sound, check_words) = what_to_do(self.sound.len(), self.checks_done, finished);
        if !judge_sound {
            return Ok(None);
        }
        let mut language = language::by_sound(models, &self.sound, writer.language, heard)?;
        if check_words {
            match language::by_words(models, &self.sound, language, heard)? {
                Some(checked) => language = checked,
                // the live text has words, so somebody has spoken, and nothing of this sound may be lost
                None if writer.has_words() => language = writer.language,
                None => {
                    self.forget_silence(); // it was only a cough, or some other noise
                    return Ok(None);
                }
            }
            self.checks_done = CHECK_WORDS_AT.iter().filter(|&&at| samples(at) <= self.sound.len()).count();
        }
        Ok((language != writer.language).then_some(language))
    }

    /// Nobody has said a word yet: keeps only the newest sound.
    fn forget_silence(&mut self) {
        self.somebody_spoke = false;
        let blocks = self.sound.len().saturating_sub(samples(BEFORE_SPEECH)) / BLOCK;
        self.sound.drain(..blocks * BLOCK);
    }

    /// After the last planned check the language stays as it is.
    fn is_done(&self) -> bool {
        self.checks_done == CHECK_WORDS_AT.len()
    }
}

/// What to do after so much sound: (judge the sound?, check the words too?).
///
/// Before the first word check, the sound is judged with every piece, so that the right language shows up quickly.
/// After that the language may only change at a word check. Otherwise the text could jump back and forth when sound and
/// words disagree. The end is always checked: it is the only chance for a very short dictation.
fn what_to_do(heard: usize, checks_done: usize, finished: bool) -> (bool, bool) {
    let check_words = finished || CHECK_WORDS_AT.get(checks_done).is_some_and(|&at| heard >= samples(at));
    let early = checks_done == 0 && heard >= samples(LISTEN_FROM);
    (check_words || early, check_words)
}

/// Writes down one language live.
struct Writer {
    language: &'static str,
    session: Session<'static>,
    /// Words that will not change any more.
    fixed: Vec<String>,
    /// The newest words. They may still change when more is heard.
    open: Vec<String>,
}

impl Writer {
    fn start(models: &mut Models, language: &'static str) -> Result<Writer, String> {
        Ok(Writer { language, session: models.start_session(language)?, fixed: Vec::new(), open: Vec::new() })
    }

    /// Whether anything has been written yet.
    fn has_words(&self) -> bool {
        !self.fixed.is_empty() || !self.open.is_empty()
    }

    /// Hears more sound and updates the words.
    fn hear(&mut self, sound: &[f32]) {
        if !sound.is_empty() {
            let events = self.session.push(sound);
            self.update(events);
        }
    }

    /// The speaker has finished.
    ///
    /// A little silence first brings out the last word. The recognition is told about the end only if words are still
    /// open: in Croatian, ending after silence made it invent a "Hvala." ("Thank you.") every time.
    fn finish(&mut self) {
        self.hear(&short_silence());
        if !self.open.is_empty() {
            let events = self.session.finish();
            self.update(events);
        }
    }

    /// Takes over what the recognition reports.
    fn update(&mut self, events: Vec<Event>) {
        let texts = |words: Vec<Word>| words.into_iter().map(|word| word.text);
        for event in events {
            match event {
                Event::Commit(words) => {
                    self.fixed.extend(texts(words));
                    self.open.clear();
                }
                Event::Partial { open, tail } => self.open = texts(open).chain(texts(tail)).collect(),
                // only sent when a paragraph model is loaded, or to explain a decision: we use neither
                Event::Replace(_) | Event::Eou { .. } => {}
            }
        }
    }

    /// Sends the whole text so far.
    fn answer(&self, heard: &str) -> Result<(), String> {
        let words: Vec<&str> = self.fixed.iter().chain(&self.open).map(String::as_str).collect();
        Answer { language: self.language, text: &words.join(" "), heard }.send()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn listens_first_and_checks_words_at_the_planned_times() {
        assert_eq!(what_to_do(samples(1.0), 0, false), (false, false)); // too early for anything
        assert_eq!(what_to_do(samples(2.0), 0, false), (true, false)); // judge the sound
        assert_eq!(what_to_do(samples(3.0), 0, false), (true, true)); // the first word check
        assert_eq!(what_to_do(samples(4.0), 1, false), (false, false)); // wait for the second one
        assert_eq!(what_to_do(samples(6.0), 1, false), (true, true));
        assert_eq!(what_to_do(samples(0.8), 0, true), (true, true)); // a very short dictation has only its end
        assert_eq!(what_to_do(samples(20.0), 4, false), (false, false)); // settled
    }
}
