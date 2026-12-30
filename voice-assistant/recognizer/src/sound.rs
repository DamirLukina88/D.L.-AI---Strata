//! Reading sound.
//!
//! Everywhere in this program sound is a list of numbers from -1 to 1, 16,000 of them for each second, in one channel.
//! That is what the speech models were trained on.

use std::io::Read;
use std::path::Path;

/// How many numbers ("samples") make one second of sound.
pub const SAMPLES_PER_SECOND: usize = 16_000;

/// A number of seconds as a number of samples.
pub fn samples(seconds: f32) -> usize {
    (seconds * SAMPLES_PER_SECOND as f32) as usize
}

/// Half a second of silence.
///
/// The models write the last word only after they have heard a little silence behind it. People stop the recording
/// right after their last word, so we add the silence ourselves.
pub fn short_silence() -> Vec<f32> {
    vec![0.0; samples(0.5)]
}

/// Turns 16-bit sound, as microphones and WAV files store it (two bytes per sample), into numbers from -1 to 1.
pub fn from_16_bit(bytes: &[u8]) -> Vec<f32> {
    bytes.chunks_exact(2).map(|pair| i16::from_le_bytes([pair[0], pair[1]]) as f32 / 32768.0).collect()
}

/// Reads a WAV file.
pub fn read_wav(file: &Path) -> Result<Vec<f32>, String> {
    wav_or_message(std::fs::read(file))
}

/// Reads a WAV recording from standard input, until its end. No file has to be written to the disk for this.
pub fn read_wav_input() -> Result<Vec<f32>, String> {
    let mut bytes = Vec::new();
    wav_or_message(std::io::stdin().lock().read_to_end(&mut bytes).map(|_| bytes))
}

/// Only the one format that the web page sends is accepted: 16 kHz, one channel, 16-bit.
fn wav_or_message(bytes: std::io::Result<Vec<u8>>) -> Result<Vec<f32>, String> {
    let bytes = bytes.map_err(|e| format!("could not read the recording: {e}"))?;
    parse_wav(&bytes).ok_or_else(|| "the recording is not a 16 kHz, one-channel, 16-bit WAV file".to_string())
}

/// The sound inside a WAV file, or nothing when it is damaged or in another format.
///
/// A WAV file is a 12-byte header and then a row of named blocks: four letters, four bytes with the length, the
/// contents. "fmt " describes the sound and "data" holds it. Any other block (a title, for example) is skipped.
fn parse_wav(bytes: &[u8]) -> Option<Vec<f32>> {
    if bytes.get(0..4)? != b"RIFF" || bytes.get(8..12)? != b"WAVE" {
        return None;
    }
    let mut right_format = false;
    let mut place = 12;
    loop {
        let name = bytes.get(place..place + 4)?;
        let length = u32::from_le_bytes(bytes.get(place + 4..place + 8)?.try_into().ok()?) as usize;
        let start = place + 8;
        // a recording that was cut off is shorter than its header says: take what is there
        let contents = &bytes[start..start.saturating_add(length).min(bytes.len())];

        if name == b"fmt " {
            let channels = u16::from_le_bytes(contents.get(2..4)?.try_into().ok()?);
            let rate = u32::from_le_bytes(contents.get(4..8)?.try_into().ok()?);
            let bits = u16::from_le_bytes(contents.get(14..16)?.try_into().ok()?);
            right_format = (channels, rate as usize, bits) == (1, SAMPLES_PER_SECOND, 16);
        } else if name == b"data" {
            return right_format.then(|| from_16_bit(contents));
        }
        // blocks begin at even places: one with an odd length is followed by a filler byte
        place = start.checked_add(length)?.checked_add(length % 2)?;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A small WAV file with three samples and an extra block in front of the sound.
    fn wav(rate: u32) -> Vec<u8> {
        let mut file = b"RIFF\0\0\0\0WAVEfmt \x10\0\0\0\x01\0\x01\0".to_vec();
        file.extend(rate.to_le_bytes());
        file.extend((rate * 2).to_le_bytes());
        file.extend(b"\x02\0\x10\0LIST\x03\0\0\0abc\0data\x06\0\0\0\0\0\0\x40\0\x80");
        file
    }

    #[test]
    fn reads_the_sound_and_skips_other_blocks() {
        assert_eq!(parse_wav(&wav(16_000)), Some(vec![0.0, 0.5, -1.0]));
    }

    #[test]
    fn refuses_other_formats_and_damaged_files() {
        assert_eq!(parse_wav(&wav(44_100)), None);
        assert_eq!(parse_wav(b"RIFF"), None);
        assert_eq!(parse_wav(b"this is not a sound file at all"), None);
    }
}
