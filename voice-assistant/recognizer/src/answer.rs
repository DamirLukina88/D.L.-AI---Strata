//! The answer that goes back to the server: one line of JSON.
//!
//! JSON for three pieces of text is short enough to write by hand, which saves a whole library.

use std::io::Write;

/// What has been recognized so far.
pub struct Answer<'a> {
    /// The language the text is written in, such as "de".
    pub language: &'a str,
    /// Everything said since the beginning, not only the newest words: words can still change while somebody speaks.
    pub text: &'a str,
    /// Why this language was chosen, for the server's log, such as "de 0.91; words de 0.97". Empty if nobody asked.
    pub heard: &'a str,
}

impl Answer<'_> {
    /// Sends the answer as one line, at once. An error means that the server has gone.
    pub fn send(&self) -> Result<(), String> {
        let line = format!(
            "{{\"language\":{},\"text\":{},\"heard\":{}}}\n",
            quoted(self.language),
            quoted(self.text),
            quoted(self.heard)
        );
        let mut output = std::io::stdout().lock();
        output.write_all(line.as_bytes()).and_then(|()| output.flush()).map_err(|e| format!("could not answer: {e}"))
    }
}

/// Text as a JSON string: in quotes, with the few characters escaped that JSON does not allow as they are.
fn quoted(text: &str) -> String {
    let mut result = String::from("\"");
    for character in text.chars() {
        match character {
            '"' => result.push_str("\\\""),
            '\\' => result.push_str("\\\\"),
            c if (c as u32) < 0x20 => result.push_str(&format!("\\u{:04x}", c as u32)), // line breaks, tabs and so on
            c => result.push(c),
        }
    }
    result.push('"');
    result
}

#[cfg(test)]
mod tests {
    use super::quoted;

    #[test]
    fn quotes_line_breaks_and_croatian_letters() {
        assert_eq!(quoted("Čekaj, \"malo\""), "\"Čekaj, \\\"malo\\\"\"");
        assert_eq!(quoted("one\ntwo\\"), "\"one\\u000atwo\\\\\"");
    }
}
