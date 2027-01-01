//! The dictation program of the voice assistant: sound goes in, text comes out.
//!
//! The Node server (`server/dictation.ts`) starts this program once for every dictation and stops it afterwards. That
//! costs about 0.2 s of loading, and buys safety: if speech recognition ever crashes on some sound, only this small
//! program ends, never the server.
//!
//! How to run it:
//!
//! ```text
//! voice-recognizer <models folder> <language> live          [names]   sound arrives on standard input, piece by piece
//! voice-recognizer <models folder> <language> recording     [names]   a finished WAV recording on standard input
//! voice-recognizer <models folder> <language> some-file.wav [names]   the same, from a file
//! voice-recognizer <models folder> list                               which languages are installed
//! ```
//!
//! Words of the conversation can follow as one more argument: those that are in no dictionary are expected as names too.
//! `<language>` is `en`, `hr`, `de`, or `auto` to find out by listening. `[names]` are unusual words to expect,
//! separated by spaces, such as "ROCm Zagreb".
//!
//! Where to read on:
//! - `live.rs`       text while somebody is still speaking
//! - `language.rs`   which language is it? (by sound first, then by checking the words)
//! - `models.rs`     loading the speech models and using them
//! - `words.rs`      "is this a real word?"
//! - `cores.rs`      using the processor's real cores
//! - `sound.rs`      reading sound
//! - `answer.rs`     the one line of text that is sent back

mod answer;
mod cores;
mod language;
mod live;
mod models;
mod sound;
mod words;

use std::path::Path;
use std::process::ExitCode;

use answer::Answer;
use models::Models;

/// What to print when the program is started with the wrong arguments.
const USAGE: &str = "usage: voice-recognizer <models folder> list | <language or auto> <live, recording or a WAV file> \
     [names] [words of the conversation]";

/// Starts here. A problem is written to standard error in one line, and the exit code says that it failed.
fn main() -> ExitCode {
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    match run(&arguments) {
        Ok(()) => ExitCode::SUCCESS,
        Err(problem) => {
            eprintln!("{problem}");
            ExitCode::FAILURE
        }
    }
}

/// Does what the arguments ask for.
fn run(arguments: &[String]) -> Result<(), String> {
    let argument = |place: usize| arguments.get(place).map(String::as_str);
    let folder = Path::new(argument(0).ok_or(USAGE)?);

    if argument(1) == Some("list") {
        println!("{}", models::installed(folder).join(" "));
        return Ok(());
    }

    let (Some(language), Some(source)) = (argument(1), argument(2)) else {
        return Err(USAGE.to_string());
    };
    let names = argument(3).unwrap_or("");
    let mut models = Models::new(folder, names)?;
    models.expect_names(argument(4).unwrap_or(""));

    if source == "live" {
        live::listen(&mut models, language)
    } else {
        let sound = if source == "recording" { sound::read_wav_input()? } else { sound::read_wav(Path::new(source))? };
        write_recording(&mut models, language, &sound)
    }
}

/// Writes down a finished recording in one go.
///
/// The server uses this as the safety net: when live text fails halfway, the web page still has the whole recording.
fn write_recording(models: &mut Models, language: &str, sound: &[f32]) -> Result<(), String> {
    let mut heard = String::new();

    let language = if language == "auto" {
        let by_sound = language::by_sound(models, sound, models.first_language(), &mut heard)?;
        language::by_words(models, sound, by_sound, &mut heard)?.unwrap_or(by_sound)
    } else {
        models.installed_language(language)?
    };

    let text = models.write_all(sound, language)?;
    Answer { language, text: &text, heard: &heard }.send()
}
