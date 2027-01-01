//! Which language is being spoken?
//!
//! Two questions are asked, because each one alone gets it wrong:
//!
//! 1. **What does it sound like?** Fast, but an accent misleads it: German spoken by somebody from Croatia was heard as
//!    Croatian, once with 77 % certainty.
//! 2. **Are the written words real?** Speech written in the wrong language is mostly nonsense, so a dictionary catches
//!    that mistake. But words alone cannot decide either: the Croatian model writes some English sentences down as good
//!    Croatian.
//!
//! So the sound makes the first choice, and the words can overrule it when they are clearly against it.
//!
//! The numbers below come from recordings of real and synthetic speech, made on 2026-12-30.

use crate::models::Models;
use crate::sound::samples;

/// The sound of the language is judged from this many seconds on. Less is not enough to go by.
pub const LISTEN_FROM: f32 = 1.5;

/// In the first seconds, the sound has to be this certain (0 to 1) to change the language. Short calls like "Okay, Ray"
/// often sounded a little like Croatian, but never with much certainty.
const CERTAIN: f32 = 0.3;

/// From this many seconds on, the most likely language is enough, however uncertain. A speaker in a room, away from the
/// microphone, can leave every language below 0.1; and none of 80 English commands sounded most like another language.
const SETTLED: f32 = 5.0;

/// The words are checked after this many seconds of sound, and once more at the end.
pub const CHECK_WORDS_AT: [f32; 4] = [3.0, 6.0, 10.0, 15.0];

/// A text is in the right language when at least this share of it is real words. In the right language it was 0.81 to 1,
/// in a wrong one mostly 0 to 0.5.
const REAL_ENOUGH: f32 = 0.7;

/// Another language must have this much more real words to win. It keeps close calls with the language we already have.
const CLEARLY_MORE: f32 = 0.2;

/// Up to this many words prove nothing: a word or two can be real in any language by chance.
const TOO_FEW_WORDS: usize = 2;

/// The first question: what does it sound like? Keeps `current` when nobody speaks or the answer is too uncertain.
/// What was heard is written into `heard`, for the server's log.
pub fn by_sound(
    models: &mut Models,
    sound: &[f32],
    current: &'static str,
    heard: &mut String,
) -> Result<&'static str, String> {
    let Some((language, certainty)) = models.sounds_like(sound)? else {
        return Ok(current);
    };
    *heard = format!("{language} {certainty:.2}");
    Ok(if certainty >= CERTAIN || sound.len() >= samples(SETTLED) { language } else { current })
}

/// The second question: are the written words real? Returns `language`, or another one whose text of the same sound has
/// clearly more real words. Nothing when there is no text in any language: then nobody has said a word.
///
/// Writing the sound down again in every language takes time, so that only happens when the first text looks wrong.
pub fn by_words(
    models: &mut Models,
    sound: &[f32],
    language: &'static str,
    heard: &mut String,
) -> Result<Option<&'static str>, String> {
    let text = models.write_all(sound, language)?;
    let real = match models.real_words(&text, language) {
        Some(real) => real,
        None if text.is_empty() => 0.0, // the English model, for example, can miss a whole German sentence
        None => return Ok(Some(language)), // no word list, or only numbers: we have nothing but the sound to go by
    };
    heard.push_str(&format!("; words {language} {real:.2}"));
    if real >= REAL_ENOUGH {
        return Ok(Some(language));
    }

    let mut somebody_spoke = !text.is_empty();
    let mut others = Vec::new();
    for other in models.languages() {
        if other == language {
            continue;
        }
        let text = models.write_all(sound, other)?;
        somebody_spoke |= !text.is_empty();
        let Some(real) = models.real_words(&text, other) else { continue };
        let real = if text.split_whitespace().count() > TOO_FEW_WORDS { real } else { 0.0 };
        heard.push_str(&format!(", {other} {real:.2}"));
        others.push((other, real));
    }
    Ok(somebody_spoke.then(|| choose(language, real, &others)))
}

/// The other language with the most real words, if that is enough of them and clearly more than now. Else the same one.
fn choose(language: &'static str, real: f32, others: &[(&'static str, f32)]) -> &'static str {
    let mut best = (language, real);
    for &(other, share) in others {
        if share > best.1 {
            best = (other, share);
        }
    }
    if best.1 >= REAL_ENOUGH && best.1 >= real + CLEARLY_MORE { best.0 } else { language }
}

#[cfg(test)]
mod tests {
    use super::choose;

    #[test]
    fn another_language_needs_clearly_more_real_words() {
        // German with a Croatian accent: the Croatian text is nonsense, the German one is fine
        assert_eq!(choose("hr", 0.31, &[("en", 0.42), ("de", 0.97)]), "de");
        // both unsure: stay
        assert_eq!(choose("hr", 0.40, &[("en", 0.65)]), "hr");
        // a little better is not enough
        assert_eq!(choose("en", 0.65, &[("de", 0.80)]), "en");
        // nothing to compare with
        assert_eq!(choose("en", 0.10, &[]), "en");
    }
}
