//! The speech models: which files there are, loading them when they are needed, and turning sound into text.
//!
//! The recognition itself is TinyASR (<https://github.com/dkaraush/tinyasr>). It always listens in exactly one
//! language, so "automatic" is our own work: see `language.rs`.

use std::path::{Path, PathBuf};

use tinyasr::{DEFAULT_BEAM, Session, Transcription, lid};

use crate::cores;
use crate::sound::short_silence;
use crate::words::WordList;

/// One language that can be dictated, and its files.
struct Language {
    /// The short code used everywhere else, such as "en".
    code: &'static str,
    /// TinyASR's model. One file holds several related languages.
    model: &'static str,
    /// The word list that tells real words from misheard ones.
    words: &'static str,
}

/// The languages we have tested with real speakers. "Automatic" begins with the first one that is installed.
///
/// TinyASR has models for many more. To add one, put its file here, in both installers (`install.sh`, `install.ps1`),
/// and on the web page's list.
const LANGUAGES: [Language; 3] = [
    Language { code: "en", model: "en-ru-uk.tzf", words: "en_US" },
    Language { code: "hr", model: "bg-sr-hr-bs-sl-mk.tzf", words: "hr_HR" },
    Language { code: "de", model: "fr-de.tzf", words: "de_DE" },
];

/// Tells speech from silence and noise (Silero VAD).
const SPEECH_DETECTOR: &str = "silero_vad.onnx";
/// Hears which language somebody speaks (tinylid, part of TinyASR).
const LANGUAGE_DETECTOR: &str = "tinylid.bin";

/// How strongly the given names are preferred over ordinary words.
///
/// Tried with 40 spoken commands on 2026-12-30: at 3, "SolidCraft" and "ROCm" were still missed. At 5, names were
/// sometimes written twice. At 8, the text was ruined.
const NAME_STRENGTH: f32 = 4.0;

/// The same when names from the conversation join in, and how many of them may.
///
/// Tried on 2027-01-01 with 10 names in 40 spoken sentences: 12 were right without this, and 32 with it. At 4, some names
/// were written where nobody had said them: "Show me" became "Xiaomi". At 3, that never happened, in 64 recordings.
const CONVERSATION_STRENGTH: f32 = 3.0;
const MOST_FROM_CONVERSATION: usize = 12;

/// What people call the assistant. It is said all the time and is in no dictionary, so the word check skips it. It is not
/// one of the preferred names: with "Ray" among them, it was written into recordings where nobody had said it.
const ASSISTANT: &str = "Ray";

/// Everything needed to write down speech. Models are loaded when they are first used: about 40 MB for each language.
pub struct Models {
    folder: PathBuf,
    /// Unusual words to expect, separated by spaces.
    names: String,
    name_strength: f32,
    /// How many threads to use: one for each real core.
    threads: usize,
    languages: Vec<Loaded>,
    language_detector: Option<lid::Model>,
}

/// One installed language and what has been loaded of it so far.
struct Loaded {
    about: &'static Language,
    /// The model. It is never freed: this program ends with the dictation, and "for as long as the program runs"
    /// (`'static`) lets a running recognition simply hold on to it.
    model: Option<&'static tinyasr::Models>,
    /// The word list. The outer Option says whether we have looked for it, the inner one whether there is one.
    words: Option<Option<WordList>>,
}

/// The codes of the installed languages.
pub fn installed(folder: &Path) -> Vec<&'static str> {
    installed_languages(folder).map(|language| language.code).collect()
}

/// The languages whose model is in the folder. None can be used without the speech detector.
fn installed_languages(folder: &Path) -> impl Iterator<Item = &'static Language> {
    let has = |file: &str| folder.join(file).is_file();
    LANGUAGES.iter().filter(move |language| has(SPEECH_DETECTOR) && has(language.model))
}

impl Models {
    /// Looks at what is installed and picks the processor cores. Nothing is loaded yet.
    pub fn new(folder: &Path, names: &str) -> Result<Models, String> {
        let languages: Vec<Loaded> =
            installed_languages(folder).map(|about| Loaded { about, model: None, words: None }).collect();
        if languages.is_empty() {
            return Err(format!("no speech models in {}: run the installer first", folder.display()));
        }
        Ok(Models {
            folder: folder.to_path_buf(),
            names: names.to_string(),
            name_strength: NAME_STRENGTH,
            threads: cores::use_real_cores(),
            languages,
            language_detector: None,
        })
    }

    /// Adds names from the conversation. `words` are candidates, oldest first. Only words that are in none of the
    /// dictionaries count, because a name that sounds like an everyday word would be written in its place.
    pub fn expect_names(&mut self, words: &str) {
        let mut rare: Vec<&str> = Vec::new();
        for word in words.split_whitespace().filter(|word| word.chars().count() >= 4) {
            let known = rare.contains(&word) || self.names.split_whitespace().any(|name| name.eq_ignore_ascii_case(word));
            if !known && self.is_rare(word) {
                rare.push(word);
            }
        }
        let newest = &rare[rare.len().saturating_sub(MOST_FROM_CONVERSATION)..];
        if !newest.is_empty() {
            self.names = format!("{} {}", self.names, newest.join(" ")).trim().to_string();
            self.name_strength = CONVERSATION_STRENGTH;
        }
    }

    /// Whether no dictionary has this word. Without any dictionary we cannot know, and then no word is rare.
    fn is_rare(&mut self, word: &str) -> bool {
        let shares: Vec<f32> = self.languages().into_iter().filter_map(|code| self.real_words(word, code)).collect();
        !shares.is_empty() && shares.iter().all(|&share| share == 0.0)
    }

    /// The language that "automatic" begins with.
    pub fn first_language(&self) -> &'static str {
        self.languages[0].about.code
    }

    /// All installed languages.
    pub fn languages(&self) -> Vec<&'static str> {
        self.languages.iter().map(|language| language.about.code).collect()
    }

    /// The installed language with this code, or a message that it is missing.
    pub fn installed_language(&self, code: &str) -> Result<&'static str, String> {
        self.languages().into_iter().find(|&known| known == code).ok_or_else(|| format!("{code} is not installed"))
    }

    /// Begins to listen live in one language. Feed the returned session with sound and it reports words.
    pub fn start_session(&mut self, language: &'static str) -> Result<Session<'static>, String> {
        let mut session = Session::new(self.model(language)?, language, Default::default())?;
        if self.uses_names(language) {
            session.set_context(&[(&self.names, 2.0)], self.name_strength);
        }
        Ok(session)
    }

    /// Writes down all of the sound at once. This hears every word together with what comes after it.
    pub fn write_all(&mut self, sound: &[f32], language: &'static str) -> Result<String, String> {
        let mut transcription = Transcription::new(self.model(language)?, language, DEFAULT_BEAM)?;
        if self.uses_names(language) {
            transcription.set_context(&[(&self.names, 2.0)], self.name_strength);
        }
        transcription.push(sound);
        transcription.push(&short_silence());
        transcription.finish();
        // the text comes in pieces of about a sentence, each a list of words
        let words: Vec<String> = transcription.flatten().map(|word| word.text).collect();
        Ok(words.join(" "))
    }

    /// Which installed language the sound is most like, and how sure that is (0 to 1). Nothing when nobody speaks, or
    /// when there is no detector or only one language to choose from.
    pub fn sounds_like(&mut self, sound: &[f32]) -> Result<Option<(&'static str, f32)>, String> {
        let languages = self.languages();
        if languages.len() < 2 {
            return Ok(None);
        }
        let answer = self.language_detector()?.and_then(|detector| detector.detect(sound, &languages));
        Ok(answer.and_then(|(code, sure)| Some((languages.into_iter().find(|&known| known == code)?, sure))))
    }

    /// Whether somebody speaks in this sound. Without a detector we cannot know, so we assume it.
    pub fn hears_speech(&mut self, sound: &[f32]) -> Result<bool, String> {
        let speech = self.language_detector()?.and_then(|detector| detector.speech_ranges(sound));
        Ok(speech.is_none_or(|ranges| !ranges.is_empty()))
    }

    /// The language detector, loaded on first use. Nothing when it is not installed.
    fn language_detector(&mut self) -> Result<Option<&lid::Model>, String> {
        let file = self.folder.join(LANGUAGE_DETECTOR);
        if self.language_detector.is_none() && file.is_file() {
            let speech_detector = std::fs::read(self.folder.join(SPEECH_DETECTOR)).map_err(|e| e.to_string())?;
            let mut detector = lid::Model::from_file(&file)?;
            detector.set_vad(&speech_detector)?; // so that it judges the speech and not the pauses
            detector.set_threads(self.threads);
            self.language_detector = Some(detector);
        }
        Ok(self.language_detector.as_ref())
    }

    /// How much of the text is real words of the language, from 0 to 1. Nothing when it has no word list, or when there
    /// is no word to judge.
    pub fn real_words(&mut self, text: &str, language: &'static str) -> Option<f32> {
        let folder = self.folder.join("words");
        let names: Vec<&str> = self.names.split_whitespace().chain([ASSISTANT]).collect();
        let loaded = self.languages.iter_mut().find(|known| known.about.code == language)?;
        let words = loaded.words.get_or_insert_with(|| WordList::load(&folder, loaded.about.words));
        words.as_ref().and_then(|list| list.real_share(text, &names))
    }

    /// The names are English or international words, and only the English model knows how to spell those.
    fn uses_names(&self, language: &str) -> bool {
        language == "en" && !self.names.trim().is_empty()
    }

    /// The model of a language, loaded on first use.
    fn model(&mut self, language: &str) -> Result<&'static tinyasr::Models, String> {
        let loaded = self
            .languages
            .iter_mut()
            .find(|known| known.about.code == language)
            .ok_or_else(|| format!("{language} is not installed"))?;
        if let Some(model) = loaded.model {
            return Ok(model);
        }
        let mut model =
            tinyasr::Models::load_file(self.folder.join(loaded.about.model), self.folder.join(SPEECH_DETECTOR))
                .map_err(|problem| format!("could not load the {language} model: {problem}"))?;
        model.set_threads(self.threads);
        // "leak" means: keep it until the program ends (see the field's description)
        Ok(*loaded.model.insert(Box::leak(Box::new(model))))
    }
}
